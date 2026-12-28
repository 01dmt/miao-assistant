#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
LABEL="com.alimama.shop-live-sync"
PLIST="$HOME/Library/LaunchAgents/$LABEL.plist"
RUNNER="$ROOT/scripts/run_live_scheduled.sh"
LOG_FILE="$ROOT/data/logs/live-sync.log"
UID_NUM="$(id -u)"

usage() {
  cat <<EOF
用法: ./scripts/schedule_live.sh <install|uninstall|status|logs|run-now>

定时规则: 每天 01:00 ~ 23:00 每整点执行一次实时采集（排除 00:00）
日志文件: $LOG_FILE
EOF
}

write_plist() {
  mkdir -p "$HOME/Library/LaunchAgents"
  {
    cat <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key>
  <string>$LABEL</string>
  <key>ProgramArguments</key>
  <array>
    <string>/bin/bash</string>
    <string>$RUNNER</string>
  </array>
  <key>WorkingDirectory</key>
  <string>$ROOT</string>
  <key>StartCalendarInterval</key>
  <array>
EOF
    for h in $(seq 1 23); do
      cat <<EOF
    <dict>
      <key>Hour</key>
      <integer>$h</integer>
      <key>Minute</key>
      <integer>0</integer>
    </dict>
EOF
    done
    cat <<EOF
  </array>
  <key>RunAtLoad</key>
  <false/>
  <key>StandardOutPath</key>
  <string>$ROOT/data/logs/launchd-stdout.log</string>
  <key>StandardErrorPath</key>
  <string>$ROOT/data/logs/launchd-stderr.log</string>
</dict>
</plist>
EOF
  } > "$PLIST"
}

cmd="${1:-status}"
case "$cmd" in
  install)
    mkdir -p "$ROOT/data/logs"
    chmod 700 "$ROOT/data/logs"
    chmod +x "$RUNNER"
    write_plist
    launchctl bootout "gui/$UID_NUM/$LABEL" 2>/dev/null || true
    launchctl bootstrap "gui/$UID_NUM" "$PLIST"
    echo "已安装并启用定时任务：$LABEL"
    echo "执行时间：每天 01:00 ~ 23:00 整点（已排除 00:00）"
    echo "Plist：$PLIST"
    echo "日志：$LOG_FILE"
    ;;
  uninstall)
    launchctl bootout "gui/$UID_NUM/$LABEL" 2>/dev/null || true
    rm -f "$PLIST"
    echo "已卸载定时任务：$LABEL"
    ;;
  status)
    if launchctl print "gui/$UID_NUM/$LABEL" >/dev/null 2>&1; then
      echo "状态：已启用 ($LABEL)"
      echo "规则：每天 01:00 ~ 23:00 整点（00:00 不执行）"
      echo "Plist：$PLIST"
    else
      echo "状态：未启用 ($LABEL)"
    fi
    if [[ -f "$LOG_FILE" ]]; then
      echo "--- 最近日志 ---"
      tail -n 20 "$LOG_FILE"
    fi
    ;;
  logs)
    if [[ -f "$LOG_FILE" ]]; then
      tail -n 50 "$LOG_FILE"
    else
      echo "暂无日志：$LOG_FILE"
    fi
    ;;
  run-now)
    echo "正在立即执行一次实时采集（输出写入 ${LOG_FILE}）..."
    "$RUNNER"
    tail -n 20 "$LOG_FILE"
    ;;
  *)
    usage
    exit 1
    ;;
esac
