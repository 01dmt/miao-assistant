#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
LABEL="com.miao-assistant.hourly-sync"
PLIST="$HOME/Library/LaunchAgents/$LABEL.plist"
RUNNER="$ROOT/scripts/run_scheduled.sh"
LOG_FILE="$ROOT/data/logs/hourly-sync.log"
UID_NUM="$(id -u)"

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
    for h in 9 12; do
      cat <<EOF
    <dict>
      <key>Hour</key>
      <integer>$h</integer>
      <key>Minute</key>
      <integer>5</integer>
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
    echo "已安装并启用喵助理调度：${LABEL}（01:00~23:00 整点；09:05、12:05 日结）"
    ;;
  uninstall)
    launchctl bootout "gui/$UID_NUM/$LABEL" 2>/dev/null || true
    rm -f "$PLIST"
    echo "已卸载喵助理整点调度：$LABEL"
    ;;
  status)
    if launchctl print "gui/$UID_NUM/$LABEL" >/dev/null 2>&1; then
      echo "状态：已启用 ($LABEL) · 01:00~23:00 整点；09:05、12:05 日结"
    else
      echo "状态：未启用 ($LABEL)"
    fi
    [[ -f "$LOG_FILE" ]] && { echo "--- 最近日志 ---"; tail -n 20 "$LOG_FILE"; }
    ;;
  logs)
    [[ -f "$LOG_FILE" ]] && tail -n 60 "$LOG_FILE" || echo "暂无日志：${LOG_FILE}"
    ;;
  run-now)
    echo "正在立即执行一次整点调度任务（写入 ${LOG_FILE}）..."
    "$RUNNER"
    tail -n 20 "$LOG_FILE"
    ;;
  *)
    echo "用法: ./scripts/schedule.sh <install|uninstall|status|logs|run-now>"; exit 1 ;;
esac
