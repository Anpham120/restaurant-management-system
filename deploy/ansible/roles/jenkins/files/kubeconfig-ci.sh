#!/usr/bin/env bash
# Sinh kubeconfig chỉ đọc cho Jenkins từ token ServiceAccount argocd/jenkins-ci. In ra stdout, gọi kèm chuyển hướng.
set -euo pipefail
server=$1
ca=$(k3s kubectl -n argocd get secret jenkins-ci-token -o jsonpath='{.data.ca\.crt}')
token=$(k3s kubectl -n argocd get secret jenkins-ci-token -o jsonpath='{.data.token}' | base64 -d)
[ -n "$ca" ] && [ -n "$token" ] || { echo "chưa có token jenkins-ci" >&2; exit 1; }
cat <<EOF
apiVersion: v1
kind: Config
clusters:
  - name: rms
    cluster: {server: "$server", certificate-authority-data: "$ca"}
users:
  - name: jenkins-ci
    user: {token: "$token"}
contexts:
  - name: jenkins-ci
    context: {cluster: rms, user: jenkins-ci, namespace: argocd}
current-context: jenkins-ci
EOF
