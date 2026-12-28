#!/usr/bin/env bash
# 将 Mac 测试端已验证的代码一键同步到 Unraid NAS 生产端（严格不覆盖 NAS 的 data/ 数据库与日志）。
# 用法: ./scripts/deploy_nas.sh
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
DEFAULT_SYCM_ROOT="$ROOT/vendor/sycm-cli"
[[ -d "$DEFAULT_SYCM_ROOT" ]] || DEFAULT_SYCM_ROOT="$(dirname "$ROOT")/sycm-cli"
DEFAULT_ALIMAMA_ROOT="$ROOT/vendor/alimama"
[[ -d "$DEFAULT_ALIMAMA_ROOT" ]] || DEFAULT_ALIMAMA_ROOT="$(dirname "$ROOT")/alimama"
SYCM_ROOT="${MIAO_SYCM_ROOT:-$DEFAULT_SYCM_ROOT}"
ALIMAMA_ROOT="${MIAO_ALIMAMA_ROOT:-$DEFAULT_ALIMAMA_ROOT}"
NAS_HOST="${MIAO_NAS_HOST:-codex-unraid}"
NAS_DIR="${MIAO_NAS_DIR:-/mnt/user/appdata/miao-assistant}"
PYTHON_BIN="${MIAO_PYTHON:-$(command -v python3.12 || echo /opt/homebrew/bin/python3.12)}"
[[ -x "$PYTHON_BIN" ]] || PYTHON_BIN="python3"

if [[ ! -f "$SYCM_ROOT/scripts/tb.sh" ]]; then
  echo "未找到 sycm-cli：$SYCM_ROOT" >&2
  exit 1
fi
if [[ ! -f "$ALIMAMA_ROOT/extension/unpacked/manifest.json" ]]; then
  echo "未找到取数桥扩展：$ALIMAMA_ROOT/extension/unpacked" >&2
  exit 1
fi

echo "1/4 运行本地单元测试..."
(cd "$ROOT" && "$PYTHON_BIN" -m unittest discover -s tests)

echo "2/4 同步 sycm-cli、alimama 和取数桥，并检查标题导出命令..."
rsync -az \
  --exclude='.git' \
  --exclude='data' \
  --exclude='.cache' \
  --exclude='.runtime' \
  --exclude='.python-packages' \
  --exclude='reports' \
  --exclude='__pycache__' \
  --exclude='*.pyc' \
  --exclude='.DS_Store' \
  "$SYCM_ROOT/" "${NAS_HOST}:${NAS_DIR}/sycm-cli/"
rsync -az \
  --exclude='.git' \
  --exclude='data' \
  --exclude='.cache' \
  --exclude='.runtime' \
  --exclude='.python-packages' \
  --exclude='reports' \
  --exclude='__pycache__' \
  --exclude='*.pyc' \
  --exclude='.DS_Store' \
  "$ALIMAMA_ROOT/" "${NAS_HOST}:${NAS_DIR}/alimama/"
ssh "$NAS_HOST" "cd '${NAS_DIR}' && docker compose exec -T miao-assistant sh -ec '\"\$MIAO_SYCM_ROOT/scripts/tb.sh\" sycm item-title-export --help >/dev/null'"
bridge_changes="$(rsync -rc --out-format='%n' --exclude='.DS_Store' \
  "$ALIMAMA_ROOT/extension/unpacked/" "${NAS_HOST}:${NAS_DIR}/alimama/extension/unpacked/")"

echo "3/4 同步代码到 NAS 生产端（保留 data/）..."
rsync -az --delete \
  --exclude='.git' \
  --exclude='data' \
  --exclude='__pycache__' \
  --exclude='*.pyc' \
  --exclude='.DS_Store' \
  "$ROOT/" "${NAS_HOST}:${NAS_DIR}/miao-assistant/"

echo "4/4 重启 NAS 上的 miao-assistant 容器并验收..."
ssh "$NAS_HOST" "cd '${NAS_DIR}' && docker compose restart miao-assistant"
sleep 2
curl -fsS "http://10.10.10.3:4320/api/update/status"
echo ""
if [[ -n "$bridge_changes" ]]; then
  echo "取数桥文件已更新。请在 NAS Chrome 的 chrome://extensions/ 中重新加载取数桥，让新版后台脚本生效。"
fi
echo "✅ NAS 生产端更新完成！"
