# Dựng lại toàn bộ hệ thống trên một máy

Một máy Ubuntu 24.04 (x86_64, RAM từ 8 GB, đĩa trống từ 60 GB) chạy tất cả: production, staging, Argo CD, Jenkins, giám sát, SeaweedFS.

```
Git (công khai): cấu hình          ─┐
                                    ├─> ansible-playbook site.yml ─> hệ thống chạy
Gói sao lưu (mã hóa, ngoài Git)    ─┘
  + offsite.key (trình quản lý mật khẩu)
```

| File | Việc |
|---|---|
| `backup.yml` | gom gói sao lưu từ các máy nguồn (`scripts/backup/backup-bundle.py`) |
| `bootstrap.sh` | chạy trên máy mới: cài Ansible rồi gọi `site.yml` |
| `site.yml` | dựng hệ thống; chạy lại được, không ghi đè dữ liệu đang có |
| `verify.yml` | kiểm tra sau khi dựng, không cần DNS |
| `destroy.yml` | gỡ toàn bộ RMS khỏi máy; mặc định chỉ liệt kê |

## 1. Gói sao lưu

Mô hình 2 máy cần **2 gói** (máy 1: database, khóa Sealed Secrets, chứng chỉ rms; máy 2: phần còn lại). Mô hình 1 máy: 1 gói.

```bash
sudo python3 /home/coder/rms-deploy/scripts/backup/backup-bundle.py --verify
```

Máy không có `/home/coder/rms-backups/.offsite.key` thì đặt khóa vào biến `RMS_BUNDLE_KEY` (`backup.yml` tự làm).
Giữ ở nơi **ngoài máy chủ**: file `rms-bundle-*.tar.gz.enc` (kèm `.sha256`) và `offsite.key`. Mất khóa thì gói vô dụng.
Không để hai thứ cùng một chỗ, không đưa vào Git (repo công khai).

Trong gói: database, khóa Sealed Secrets, secret Argo CD, `jenkins_home` và secret Jenkins, khóa S3, `.env` và secret giám sát,
chứng chỉ Let's Encrypt. **Không có**: lịch sử build Jenkins, lịch sử số liệu Prometheus, log Loki, WAL cũ trên SeaweedFS
(máy mới bắt đầu chuỗi PITR mới bằng một bản sao lưu nền ngay khi dựng).

## 2. Dựng trên máy mới

```bash
# root trên máy mới
mkdir -p -m 700 /root/rms-bundles
# chép vào đó: rms-bundle-*.tar.gz.enc, rms-bundle-*.sha256, offsite.key
cd /root/rms-bundles && sha256sum -c *.sha256 && cd
curl -fsSLO https://raw.githubusercontent.com/Anpham120/restaurant-management-system/main/deploy/ansible/bootstrap.sh
bash bootstrap.sh
```

Sau đó trỏ bản ghi A của `rms`, `argocd`, `grafana`, `jenkins` (.atlasplatform12.tech) về IP máy mới. Chứng chỉ lấy từ gói nên
HTTPS chạy ngay; gia hạn thử: `certbot renew --dry-run`. GitHub OAuth, webhook GitHub và webhook SePay gắn với tên miền nên không phải sửa.
Xong thì xóa `/root/rms-bundles/offsite.key` (bản dùng hằng ngày nằm ở `/home/coder/rms-backups/.offsite.key`).

`site.yml` cấp cho user `coder` quyền sudo không mật khẩu như 2 máy cũ. Khóa SSH không nằm trong gói: thêm `authorized_keys` bằng tay.

## 3. Chuyển từ 2 máy về máy 2 (đang có sẵn k3s, Jenkins, giám sát)

Máy 2 đã có dữ liệu Jenkins, secret, chứng chỉ công cụ: playbook giữ nguyên, chỉ thêm production. Có gián đoạn; làm lúc vắng khách.

1. Tắt tự đồng bộ của `rms-prod` và `may1-traefik` trên Argo CD.
2. Máy 1: ngừng nhận ghi (scale app về 0), **rồi** gom gói trên cả 2 máy. Gom trước khi dừng thì mất đơn phát sinh sau đó.
3. Trên máy 2, chạy `bash bootstrap.sh -e k3s_node_name=may2-mgmt` (giữ tên node cũ, đổi tên là thành node khác). k3s khởi động lại.
4. `verify.yml` đạt thì trỏ DNS `rms` về IP máy 2.
5. Chưa hủy máy 1 cho tới khi chạy ổn vài ngày. Lùi lại: trỏ DNS về máy 1, scale app lên (mất dữ liệu phát sinh trên máy 2).
6. Xóa `may1-traefik` và secret cụm `cluster-may1-prod` khỏi Argo CD.

## 4. Tiết kiệm RAM (chỉ áp cho bản dựng này)

| Chỗ | Cấu hình |
|---|---|
| App production, staging | JVM `-Xmx224m`, SerialGC, chỉ C1, code cache 64 MB; giới hạn pod 576 Mi (`overlays/{prod,staging}-single`) |
| Jenkins | heap 768 MB, 1 executor, test chạy lần lượt (`deploy/jenkins/docker-compose.single.yml`, `casc-single/`) |
| Argo CD | tắt ApplicationSet (`platform/single/argocd-values.yaml`) |
| Máy | zram 2 GB và swap 4 GB (role `memory`) |
| Thiếu RAM | PriorityClass `rms-prod`: production bị đuổi sau cùng |

Không dựng `rms-baocao`, WireGuard, replica PostgreSQL.

## 5. Khác mô hình 2 máy

| | 2 máy | 1 máy |
|---|---|---|
| Overlay production | `overlays/prod` | `overlays/prod-single` (kế thừa, cùng tag image) |
| Argo CD | `deploy/k8s/argocd` | `deploy/k8s/argocd-single` |
| Cấu hình tiết kiệm RAM | không | mục 4 |
| Bản chạy | 2 app, 2 web, 2 DB | 1 app, 1 web, 1 DB |
| Nối nội bộ | WireGuard 10.10.0.x | card ảo `rms0` 10.10.1.1 |
| nginx | `may1`, `may2` | `single` |
| Prometheus | `prometheus.yml` | `prometheus-single.yml` |

Một máy hỏng là mất cả production lẫn WAL: bản offsite Telegram và gói sao lưu chép ra ngoài là lớp bảo vệ duy nhất.

## 6. Gỡ khỏi máy (không hoàn tác được)

```bash
ansible-playbook destroy.yml                            # chỉ liệt kê
ansible-playbook destroy.yml -e xac_nhan=$(hostname)    # gom gói sao lưu rồi xóa
```

Chạy ngay trên máy sắp xóa: lần đầu chỉ gom gói rồi dừng. Chép gói và khóa ra ngoài, chạy lại thêm `-e da_chep_ra_ngoai=true`
(gói phải mới trong 24 giờ). Nếu app vẫn nhận ghi thì dữ liệu sau lúc gom gói sẽ mất: chuyển DNS hoặc scale app về 0 trước.
Các tùy chọn khác ghi ở đầu `destroy.yml`. Không tự xóa: dự án khác trên máy, user `coder`, WireGuard, `rms-backups`,
swap, gói nginx, Docker.
