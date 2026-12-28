#!/usr/bin/env bash
set -euo pipefail
umask 077

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
export PATH="$HOME/.local/bin:/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin"
export PYTHONUTF8=1
export PYTHONIOENCODING=utf-8

LOG_DIR="$ROOT/data/logs"
LOG_FILE="$LOG_DIR/live-sync.log"
LOCK_DIR="$LOG_DIR/.live-sync.lock"
mkdir -p "$LOG_DIR"
chmod 700 "$LOG_DIR"

# Prevent overlapping runs
if ! mkdir "$LOCK_DIR" 2>/dev/null; then
  printf '[%s] SKIP: 上一次实时采集仍在运行中\n' "$(date '+%Y-%m-%d %H:%M:%S %z')" >> "$LOG_FILE"
  exit 0
fi
trap 'rmdir "$LOCK_DIR" 2>/dev/null || true' EXIT

{
  printf '\n[%s] START: 整点关注商品实时采集\n' "$(date '+%Y-%m-%d %H:%M:%S %z')"
  if [[ $# -gt 0 ]]; then
    cmd=(/usr/bin/python3 "$ROOT/scripts/sync_shop_data.py" "$@")
  elif [[ -n "${SYNC_ITEMS:-}" ]]; then
    cmd=(/usr/bin/python3 "$ROOT/scripts/sync_shop_data.py" link --items "$SYNC_ITEMS")
  else
    cmd=(/usr/bin/python3 "$ROOT/scripts/sync_shop_data.py" link)
  fi
  if "${cmd[@]}"; then
    printf '[%s] DONE: 采集成功\n' "$(date '+%Y-%m-%d %H:%M:%S %z')"
  else
    rc=$?
    printf '[%s] FAIL: 退出码 %d\n' "$(date '+%Y-%m-%d %H:%M:%S %z')" "$rc"
    exit "$rc"
  fi
} >> "$LOG_FILE" 2>&1
