#!/usr/bin/env bash
# Chạy trên máy Ubuntu 24.04 mới, bằng root: cài Ansible, lấy mã nguồn rồi chạy site.yml ngay trên máy đó.
# Trước khi chạy, chép vào /root/rms-bundles/: rms-bundle-*.tar.gz.enc (kèm .sha256) và offsite.key
#   curl -fsSLO https://raw.githubusercontent.com/Anpham120/restaurant-management-system/main/deploy/ansible/bootstrap.sh
#   bash bootstrap.sh
set -euo pipefail
[ "$(id -u)" = 0 ] || { echo "Cần root"; exit 1; }
BUNDLES=${BUNDLES:-/root/rms-bundles}
BRANCH=${BRANCH:-main}
ls "$BUNDLES"/rms-bundle-*.tar.gz.enc >/dev/null 2>&1 && [ -s "$BUNDLES/offsite.key" ] \
  || { echo "Thiếu gói sao lưu hoặc offsite.key trong $BUNDLES"; exit 1; }
export DEBIAN_FRONTEND=noninteractive
apt-get update -q
apt-get install -yq git python3-venv openssl
[ -x /opt/rms-ansible/bin/ansible-playbook ] || python3 -m venv /opt/rms-ansible
/opt/rms-ansible/bin/pip install -q 'ansible-core==2.19.*'
SRC=/root/rms-src
[ -d "$SRC/.git" ] || git clone -q https://github.com/Anpham120/restaurant-management-system.git "$SRC"
git -C "$SRC" fetch -q origin "$BRANCH" && git -C "$SRC" checkout -q -f FETCH_HEAD
cd "$SRC/deploy/ansible"
export PATH=/opt/rms-ansible/bin:$PATH
ansible-galaxy collection install -r requirements.yml >/dev/null
[ -f inventory.ini ] || printf '[rms]\nlocalhost ansible_connection=local\n' > inventory.ini
exec ansible-playbook site.yml -e bundle_dir="$BUNDLES" -e repo_branch="$BRANCH" "$@"
