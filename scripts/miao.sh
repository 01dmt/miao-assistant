#!/usr/bin/env bash
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
export PYTHONPATH="$ROOT"

cmd="${1:-help}"
shift || true

case "$cmd" in
  start)
    exec /usr/bin/python3 -m miao.server "$@"
    ;;
  sync)
    job_id="${1:-watched_hourly}"
    exec /usr/bin/python3 -c "import sys; from miao.collector import run_sync_job; r = run_sync_job(job_id=sys.argv[1]); print(r['status'], r['summary']); sys.exit(0 if r['status']!='error' else 2)" "$job_id"
    ;;
  watch)
    action="${1:-list}"; shift || true
    case "$action" in
      list)
        exec /usr/bin/python3 -c "from miao import query as mq; c=mq.connect_ro(); d=mq.list_watched_items(c); print(f\"关注商品（{len(d['items'])} 款）：\"); [print(f\"  {x['item_id']}  {x['alias'] or x['title']}\") for x in d['items']]"
        ;;
      add)
        iid="${1:?请提供商品 ID}"; alias="${2:-}"
        exec /usr/bin/python3 -c "import sys; from miao.collector import watch_add; from miao.config import DEFAULT_DB; r=watch_add(DEFAULT_DB, None, sys.argv[1], sys.argv[2]); print('已添加关注：', r['item_id'], r['alias'] or r['title'])" "$iid" "$alias"
        ;;
      remove)
        iid="${1:?请提供商品 ID}"
        exec /usr/bin/python3 -c "import sys; from miao.collector import watch_remove; from miao.config import DEFAULT_DB; ok=watch_remove(DEFAULT_DB, None, sys.argv[1]); print('已移除' if ok else '未找到', sys.argv[1])" "$iid"
        ;;
      *)
        echo "用法: ./scripts/miao.sh watch <list|add <ID> [备注]|remove <ID>>"; exit 1 ;;
    esac
    ;;
  schedule)
    exec "$ROOT/scripts/schedule.sh" "$@"
    ;;
  mcp)
    exec uv run --python ">=3.10" --no-project --with 'mcp~=2.3' python -m miao.mcp_server "$@"
    ;;
  update)
    action="${1:-check}"; shift || true
    exec /usr/bin/python3 -m miao.updater "$action" "$@"
    ;;
  *)
    cat <<EOF
🐱 喵助理 (miao-assistant) 统一命令入口

用法:
  ./scripts/miao.sh start [--port 4320] [--open]   启动本地看板
  ./scripts/miao.sh sync [job_id]                  立即执行指定采集任务（默认 watched_hourly）
  ./scripts/miao.sh watch list                     查看关注商品
  ./scripts/miao.sh watch add <商品ID> [备注]      添加关注商品
  ./scripts/miao.sh watch remove <商品ID>          移除关注商品
  ./scripts/miao.sh schedule <install|status|logs|run-now|uninstall>
  ./scripts/miao.sh mcp [--check]                  启动或自检本地 MCP 服务
  ./scripts/miao.sh update [check|apply]           检查或一键更新代码（不覆盖 data/）
EOF
    ;;
esac
