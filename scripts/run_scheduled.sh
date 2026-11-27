#!/usr/bin/env bash
set -euo pipefail
umask 077

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
export PYTHONPATH="$ROOT"
export PATH="$HOME/.local/bin:/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin"
export PYTHONUTF8=1
export PYTHONIOENCODING=utf-8

LOG_DIR="$ROOT/data/logs"
LOG_FILE="$LOG_DIR/hourly-sync.log"
LOCK_DIR="$LOG_DIR/.hourly-sync.lock"
mkdir -p "$LOG_DIR"
chmod 700 "$LOG_DIR"

if ! mkdir "$LOCK_DIR" 2>/dev/null; then
  printf '[%s] SKIP: 上一次采集仍在运行中\n' "$(date '+%Y-%m-%d %H:%M:%S %z')" >> "$LOG_FILE"
  exit 0
fi
trap 'rmdir "$LOCK_DIR" 2>/dev/null || true' EXIT

{
  printf '\n[%s] START: 喵助理整点调度任务\n' "$(date '+%Y-%m-%d %H:%M:%S %z')"
  if /usr/bin/python3 -c "import sys; from miao.collector import run_scheduled_jobs; sys.exit(run_scheduled_jobs())"; then
    printf '[%s] DONE: 整点任务执行完成\n' "$(date '+%Y-%m-%d %H:%M:%S %z')"
  else
    rc=$?
    printf '[%s] FAIL: 退出码 %d\n' "$(date '+%Y-%m-%d %H:%M:%S %z')" "$rc"
    exit "$rc"
  fi
} >> "$LOG_FILE" 2>&1
