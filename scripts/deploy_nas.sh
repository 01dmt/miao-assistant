#!/usr/bin/env bash
# 将 Mac 测试端已验证的代码一键同步到 Unraid NAS 生产端（严格不覆盖 NAS 的 data/ 数据库与日志）。
# 用法: ./scripts/deploy_nas.sh
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
NAS_HOST="${MIAO_NAS_HOST:-codex-unraid}"
NAS_DIR="${MIAO_NAS_DIR:-/mnt/user/appdata/miao-assistant}"

echo "1/3 运行本地单元测试..."
(cd "$ROOT" && python3 -m unittest discover -s tests)

echo "2/3 同步代码到 NAS 生产端（保留 data/）..."
rsync -az --delete \
  --exclude='.git' \
  --exclude='data' \
  --exclude='__pycache__' \
  --exclude='*.pyc' \
  --exclude='.DS_Store' \
  "$ROOT/" "${NAS_HOST}:${NAS_DIR}/miao-assistant/"

echo "3/3 重启 NAS 上的 miao-assistant 容器并验收..."
ssh "$NAS_HOST" "cd '${NAS_DIR}' && docker compose restart miao-assistant"
sleep 2
curl -fsS "http://10.10.10.3:4320/api/update/status"
echo ""
echo "✅ NAS 生产端更新完成！"
