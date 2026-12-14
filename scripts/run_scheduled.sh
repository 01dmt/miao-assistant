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
mkdir -p "$LOG_DIR"
chmod 700 "$LOG_DIR"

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
