#!/usr/bin/env python3
"""Gom mọi thứ KHÔNG nằm trong Git mà cần để dựng lại hệ thống trên máy mới, thành một file mã hóa.

    sudo python3 scripts/backup/backup-bundle.py [--out THƯ_MỤC] [--verify]

Chạy trên từng máy (mô hình 2 máy) hoặc trên máy duy nhất: script tự xem máy có gì thì gom thứ đó.
Dựng lại: deploy/ansible/site.yml. Nội dung trong file:
    db/restaurant_core.dump           pg_dump -Fc của rms-prod
    sealed-keys/<máy>.json            khóa riêng Sealed Secrets (giải mã được sealed-*.yaml trong Git)
    argocd/secrets.json               argocd-github-oauth, khóa webhook.github.secret của argocd-secret
    jenkins/home/...                  jenkins_home (bỏ workspace, cache, lịch sử build); jenkins/secrets/...
    seaweedfs/s3.json                 khóa truy cập S3
    monitoring/.env, monitoring/secrets/...
    letsencrypt/...                   chứng chỉ các tên miền RMS
    MANIFEST-<máy>.json               danh sách phần có trong gói

Mã hóa AES-256 (openssl, cùng cách và cùng khóa với offsite-backup.sh). Dữ liệu đi thẳng qua pipe vào openssl: không ghi
bản rõ ra đĩa, không in giá trị bí mật. Khóa: KEY_FILE (mặc định /home/coder/rms-backups/.offsite.key), hoặc biến môi
trường RMS_BUNDLE_KEY (máy không có file khóa). Chính khóa KHÔNG nằm trong gói: phải giữ ở nơi khác máy chủ.
"""
import argparse, datetime, hashlib, io, json, os, socket, subprocess, sys, tarfile

DOMAINS = [d + ".atlasplatform12.tech" for d in ("rms", "argocd", "grafana", "jenkins")]
JENKINS_HOME = "/home/ci/.local/share/docker/volumes/jenkins_jenkins_home/_data"
# Tên thư mục bỏ qua ở bất kỳ cấp nào; plugin giữ file .jpi, bỏ bản đã giải nén (Jenkins tự giải nén lại)
SKIP_DIRS = {"workspace", "caches", "builds", "war", "logs", ".cache", "fingerprints"}
KUBECTL = ["k3s", "kubectl"]
CIPHER = ["-aes-256-cbc", "-pbkdf2", "-iter", "200000"]


def kubectl(*args):
    return subprocess.run(KUBECTL + list(args), check=True, stdout=subprocess.PIPE).stdout


def exists(*args):
    return subprocess.run(KUBECTL + ["get", *args], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode == 0


def clean(secret, keys=None):
    """Bỏ metadata do cụm cũ sinh ra; keys: chỉ giữ các khóa này."""
    m = secret["metadata"]
    data = secret.get("data", {})
    if keys is not None:
        data = {k: v for k, v in data.items() if k in keys}
    return {"apiVersion": "v1", "kind": "Secret", "type": secret.get("type", "Opaque"), "data": data,
            "metadata": {"name": m["name"], "namespace": m["namespace"], "labels": m.get("labels", {})}}


class Bundle:
    def __init__(self, tar):
        self.tar, self.parts = tar, {}

    def blob(self, name, data, mode=0o600):
        ti = tarfile.TarInfo(name)
        ti.size, ti.mode, ti.mtime = len(data), mode, int(datetime.datetime.now().timestamp())
        self.tar.addfile(ti, io.BytesIO(data))

    def tree(self, src, dst, skip=lambda root, name: False):
        n = 0
        for root, dirs, files in os.walk(src):
            dirs[:] = sorted(d for d in dirs if not skip(root, d))
            rel = os.path.relpath(root, src)
            base = dst if rel == "." else os.path.join(dst, rel)
            self.tar.add(root, base, recursive=False)
            for f in sorted(files) + [d for d in dirs if os.path.islink(os.path.join(root, d))]:
                if skip(root, f):
                    continue
                p = os.path.join(root, f)
                try:
                    ti = self.tar.gettarinfo(p, os.path.join(base, f))
                    if ti is None:          # socket
                        continue
                    ti.type = tarfile.REGTYPE if ti.islnk() else ti.type   # hard link: chép nội dung
                    if ti.isreg():
                        # đọc trọn file trước: Jenkins có thể ghi tiếp trong lúc gom
                        data = open(p, "rb").read()
                        ti.size = len(data)
                        self.tar.addfile(ti, io.BytesIO(data))
                    else:
                        self.tar.addfile(ti)
                    n += 1
                except FileNotFoundError:   # file tạm của Jenkins vừa bị xóa
                    pass
        return n


def collect(b, host):
    if exists("ns", "rms-prod"):
        pod = kubectl("-n", "rms-prod", "get", "pod", "-l", "cnpg.io/cluster=rms-db,cnpg.io/instanceRole=primary",
                      "-o", "jsonpath={.items[0].metadata.name}").decode()
        dump = kubectl("-n", "rms-prod", "exec", pod, "-c", "postgres", "--", "pg_dump", "-U", "postgres", "-d", "restaurant_core", "-Fc")
        if not dump.startswith(b"PGDMP"):
            sys.exit("[bundle] LỖI: pg_dump không ra định dạng custom")
        b.blob("db/restaurant_core.dump", dump)
        b.parts["db"] = len(dump)

    items = json.loads(kubectl("-n", "kube-system", "get", "secret", "-l", "sealedsecrets.bitnami.com/sealed-secrets-key", "-o", "json"))["items"]
    if items:
        doc = {"apiVersion": "v1", "kind": "List", "items": [clean(s) for s in items]}
        b.blob(f"sealed-keys/{host}.json", json.dumps(doc).encode())
        b.parts["sealed-keys"] = len(items)

    if exists("ns", "argocd"):
        get = lambda n: json.loads(kubectl("-n", "argocd", "get", "secret", n, "-o", "json"))
        doc = {"oauth": clean(get("argocd-github-oauth")),
               "webhook": clean(get("argocd-secret"), {"webhook.github.secret"})["data"]}
        b.blob("argocd/secrets.json", json.dumps(doc).encode())
        b.parts["argocd"] = 1 + len(doc["webhook"])

    if os.path.isfile(JENKINS_HOME + "/config.xml"):
        def skip(root, name):
            in_plugins = root == JENKINS_HOME + "/plugins"
            return name in SKIP_DIRS or (in_plugins and os.path.isdir(os.path.join(root, name)))
        b.parts["jenkins"] = b.tree(JENKINS_HOME, "jenkins/home", skip)
        # kubeconfig-ci chứa token của cụm cũ: cụm mới sinh cái khác
        b.parts["jenkins-secrets"] = b.tree("/opt/jenkins/secrets", "jenkins/secrets", lambda r, n: n == "kubeconfig-ci")

    if os.path.isfile("/opt/seaweedfs/s3.json"):
        b.blob("seaweedfs/s3.json", open("/opt/seaweedfs/s3.json", "rb").read())
        b.parts["seaweedfs"] = 1

    mon = "/home/coder/rms-deploy/deploy/monitoring"
    # Máy 1 còn .env cũ từ trước khi Grafana chuyển sang máy 2: chỉ lấy ở máy đang thật sự chạy Grafana
    grafana = subprocess.run(["docker", "ps", "-q", "-f", "name=^monitoring-grafana-1$"], stdout=subprocess.PIPE).stdout.strip()
    if grafana and os.path.isfile(mon + "/.env"):
        b.blob("monitoring/.env", open(mon + "/.env", "rb").read())
        b.parts["monitoring"] = 1 + b.tree(mon + "/secrets", "monitoring/secrets")

    le = "/etc/letsencrypt"
    have = [d for d in DOMAINS if os.path.isfile(f"{le}/live/{d}/fullchain.pem")]
    for d in have:
        for sub in ("live", "archive"):
            b.tree(f"{le}/{sub}/{d}", f"letsencrypt/{sub}/{d}")
        b.blob(f"letsencrypt/renewal/{d}.conf", open(f"{le}/renewal/{d}.conf", "rb").read(), 0o644)
    if have:
        b.tree(le + "/accounts", "letsencrypt/accounts")
        for f in ("options-ssl-nginx.conf", "ssl-dhparams.pem"):
            b.blob("letsencrypt/" + f, open(f"{le}/{f}", "rb").read(), 0o644)
        b.parts["letsencrypt"] = have


def openssl_pass(key_file):
    if os.environ.get("RMS_BUNDLE_KEY"):
        return "env:RMS_BUNDLE_KEY"
    if os.path.isfile(key_file) and os.path.getsize(key_file):
        return "file:" + key_file
    sys.exit(f"[bundle] thiếu khóa {key_file} (hoặc biến RMS_BUNDLE_KEY)")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=os.environ.get("BACKUP_DIR", "/home/coder/rms-backups"))
    ap.add_argument("--verify", action="store_true", help="giải mã lại và đếm file (không ghi ra đĩa)")
    ap.add_argument("--keep", type=int, default=4)
    a = ap.parse_args()
    if os.geteuid() != 0:
        sys.exit("[bundle] cần root (đọc khóa k3s, chứng chỉ, dữ liệu Jenkins)")
    key = openssl_pass(os.environ.get("KEY_FILE", "/home/coder/rms-backups/.offsite.key"))
    os.umask(0o077)
    host = socket.gethostname()
    out = os.path.join(a.out, f"rms-bundle-{host}-{datetime.datetime.now(datetime.timezone.utc):%Y%m%d-%H%M%S}.tar.gz.enc")
    tmp = out + ".tmp"
    ok = False
    try:
        with open(tmp, "wb") as f:
            p = subprocess.Popen(["openssl", "enc", *CIPHER, "-salt", "-pass", key], stdin=subprocess.PIPE, stdout=f)
            with tarfile.open(fileobj=p.stdin, mode="w|gz") as tar:
                b = Bundle(tar)
                collect(b, host)
                b.blob(f"MANIFEST-{host}.json", json.dumps({"host": host, "parts": b.parts}, ensure_ascii=False).encode(), 0o644)
            p.stdin.close()
            ok = p.wait() == 0
    finally:
        if not ok and os.path.exists(tmp):
            os.remove(tmp)
    if not ok:
        sys.exit("[bundle] LỖI: openssl thất bại")
    os.rename(tmp, out)
    digest = hashlib.sha256(open(out, "rb").read()).hexdigest()
    with open(out + ".sha256", "w") as f:
        f.write(f"{digest}  {os.path.basename(out)}\n")
    # Trả file về chủ thư mục (coder) để chép đi được; nội dung đã mã hóa
    st = os.stat(a.out)
    for f in (out, out + ".sha256"):
        os.chown(f, st.st_uid, st.st_gid)
        os.chmod(f, 0o600)
    print(f"[bundle] {out} {os.path.getsize(out) / 1e6:.1f} MB")
    for k, v in b.parts.items():
        print(f"[bundle]   {k}: {v}")
    if a.verify:
        p = subprocess.Popen(["openssl", "enc", "-d", *CIPHER, "-pass", key, "-in", out], stdout=subprocess.PIPE)
        with tarfile.open(fileobj=p.stdout, mode="r|gz") as tar:
            n = sum(1 for _ in tar)
        if p.wait() != 0:
            sys.exit("[bundle] LỖI: giải mã lại thất bại")
        print(f"[bundle] giải mã lại được, {n} mục")
    old = sorted(f for f in os.listdir(a.out) if f.startswith(f"rms-bundle-{host}-") and f.endswith(".enc"))[:-a.keep]
    for f in old:
        for x in (f, f + ".sha256"):
            if os.path.exists(os.path.join(a.out, x)):
                os.remove(os.path.join(a.out, x))


if __name__ == "__main__":
    main()
