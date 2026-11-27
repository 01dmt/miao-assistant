#!/usr/bin/env bash
# 喵助理发版助手：更新 version.json、跑单元测试，并可选自动提交推送。
# 用法:
#   scripts/publish.sh <版本号> "<更新说明>" [--repo <用户名/仓库名>] [--push]
# 示例:
#   scripts/publish.sh 1.0.1 "新增自动更新，优化小时监控表格" --push
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"

if [[ $# -lt 2 ]]; then
  echo "用法: scripts/publish.sh <版本号> \"<更新说明>\" [--repo <用户名/仓库名>] [--push]"
  echo "示例: scripts/publish.sh 1.0.1 \"优化小时监控表格\" --push"
  exit 1
fi

NEW_VERSION="$1"
NOTES="$2"
shift 2

REPO_ARG=""
DO_PUSH=0
while [[ $# -gt 0 ]]; do
  case "$1" in
    --repo)
      REPO_ARG="${2:-}"
      shift 2
      ;;
    --push)
      DO_PUSH=1
      shift
      ;;
    *)
      echo "未知参数: $1"
      exit 1
      ;;
  esac
done

python3 - "$ROOT/version.json" "$NEW_VERSION" "$NOTES" "$REPO_ARG" <<'PY'
import json
import sys
from datetime import date
from pathlib import Path

path = Path(sys.argv[1])
version = sys.argv[2].strip().lstrip("vV")
notes = sys.argv[3].strip()
repo_arg = sys.argv[4].strip().strip("/")

data = {}
if path.is_file():
    data = json.loads(path.read_text(encoding="utf-8"))

data["version"] = version
data["released_at"] = date.today().isoformat()
data["notes"] = notes
if repo_arg:
    data["repo"] = repo_arg
data.setdefault("branch", "main")
data.setdefault("mirrors", ["https://ghfast.top/", "https://gh-proxy.com/"])

path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
print(f"已更新 version.json -> v{version} (repo={data.get('repo') or '未设置'})")
PY

echo "运行单元测试..."
python3 -m unittest discover -s tests

if [[ "$DO_PUSH" -eq 1 ]]; then
  git add -A
  git commit -m "release: v${NEW_VERSION} ${NOTES}"
  git push
  echo "已推送到远端！朋友打开喵助理即可收到 v${NEW_VERSION} 更新提示。"
else
  echo ""
  echo "检查通过！如需立即发布给朋友，请执行："
  echo "  git add -A && git commit -m \"release: v${NEW_VERSION} ${NOTES}\" && git push"
  echo "或者下次直接带 --push 参数运行本脚本。"
fi
