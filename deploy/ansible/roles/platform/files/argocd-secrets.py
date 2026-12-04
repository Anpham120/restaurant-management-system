#!/usr/bin/env python3
"""Ghi secret của Argo CD từ gói sao lưu nếu cụm chưa có. Không in giá trị."""
import json
import subprocess
import sys

doc = json.load(open(sys.argv[1]))
K = ["k3s", "kubectl", "-n", "argocd"]


def run(args, data):
    subprocess.run(K + args, input=json.dumps(data).encode(), check=True, stdout=subprocess.DEVNULL)


if subprocess.run(K + ["get", "secret", "argocd-github-oauth"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode:
    run(["create", "-f", "-"], doc["oauth"])
    print("đã ghi argocd-github-oauth")
r = subprocess.run(K + ["get", "secret", "argocd-secret", "-o", "json"], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
if r.returncode:      # chart chưa cài: lần gọi sau sẽ ghi khóa HMAC
    sys.exit(0)
cur = json.loads(r.stdout)
if doc["webhook"] and "webhook.github.secret" not in cur.get("data", {}):
    run(["patch", "secret", "argocd-secret", "--type", "merge", "--patch-file", "/dev/stdin"], {"data": doc["webhook"]})
    print("đã ghi webhook.github.secret")
