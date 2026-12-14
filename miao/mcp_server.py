"""喵助理本地 MCP 服务（stdio）：让 AI Agent 直接秒查喵助理本地 SQLite 数据库（严格只读、零风控）。

启动方式：
  uv run --no-project --with 'mcp~=2.3' python -m miao.mcp_server
"""
from __future__ import annotations

import sqlite3

import json
from pathlib import Path
import sys
from typing import Any

from mcp.server import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations

from .db import read_connection
from . import query as mq
from .config import DEFAULT_DB

INSTRUCTIONS = (
    "喵助理本地店铺数据库（只读、毫秒级响应、无风控限制）。"
    "查询关注商品小时累计/增量数据优先用 miao_watched_hourly；"
    "查今日异动提醒用 miao_alerts；查店铺历史大盘/商品/广告分别用 miao_shop_overview / miao_products / miao_campaigns；"
    "需要自由下钻时用 miao_query_sql（仅支持只读 SELECT）。"
    "注意：缺失整点为 null 不等于 0；广告成交默认指万相台直接成交笔数 (alipayDirNum)；搜索渠道聚焦手淘搜索-商品及其他。"
)


def _dump(obj: Any) -> str:
    return json.dumps(obj, ensure_ascii=False, indent=2)


def build(db_path: Path = DEFAULT_DB) -> MCPServer:
    mcp = MCPServer(name="miao-assistant", title="喵助理（本地店铺数据库）", instructions=INSTRUCTIONS)
    ro = ToolAnnotations(read_only_hint=True, destructive_hint=False, open_world_hint=False)

    @mcp.tool(
        description="查询关注商品的小时粒度实时数据（含累计与单小时增量：访客、支付人数、加购、收藏、手淘搜索-商品及其他访客与成交、直通车/人群/全站花费、点击、直接成交笔数、加购、收藏）及异动提醒。",
        annotations=ro,
    )
    def miao_watched_hourly(item_id: str = "", date: str = "", mode: str = "both") -> str:
        with read_connection(db_path, row_factory=sqlite3.Row) as conn:
            data = mq.get_hourly_live(conn, report_date=date or None)
        board = data.get("link_hourly_board") or []
        if item_id:
            board = [b for b in board if b["item_id"] == item_id.strip()]
        else:
            board = [b for b in board if b.get("watched")] or board[:5]
        if mode in ("cumulative", "delta"):
            for b in board:
                b["rows"] = [{"hour": r["hour"], "span_hours": r["span_hours"], mode: r[mode]} for r in b["rows"]]
        return _dump({
            "shop": data["shop"],
            "report_date": data["report_date"],
            "available_dates": data["available_dates"],
            "alerts": data.get("alerts", []),
            "items": board,
            "warnings": data.get("warnings", []),
        })

    @mcp.tool(
        description="获取今日关注商品的小时异动提醒（高花费零直接成交、花费突增、手淘搜索起量、高访客零支付）。",
        annotations=ro,
    )
    def miao_alerts(date: str = "") -> str:
        with read_connection(db_path, row_factory=sqlite3.Row) as conn:
            data = mq.get_hourly_live(conn, report_date=date or None)
        return _dump({
            "shop": data["shop"],
            "report_date": data["report_date"],
            "thresholds": data.get("thresholds", {}),
            "alerts": data.get("alerts", []),
        })

    @mcp.tool(
        description="查询店铺历史经营大盘（支付额、万相台总花费、综合 ROAS、访客、订单、退款、上期环比及每日趋势）。",
        annotations=ro,
    )
    def miao_shop_overview(start_date: str = "", end_date: str = "") -> str:
        with read_connection(db_path, row_factory=sqlite3.Row) as conn:
            return _dump(mq.get_overview(conn, start_date=start_date or None, end_date=end_date or None))

    @mcp.tool(
        description="查询商品历史经营与推广联表（千牛主档、生意参谋销售、万相台单品花费与归因成交、退款、今日实时）。",
        annotations=ro,
    )
    def miao_products(start_date: str = "", end_date: str = "") -> str:
        with read_connection(db_path, row_factory=sqlite3.Row) as conn:
            return _dump(mq.get_products(conn, start_date=start_date or None, end_date=end_date or None))

    @mcp.tool(
        description="查询广告计划历史表现、场景汇总及最新盘中消耗。",
        annotations=ro,
    )
    def miao_campaigns(start_date: str = "", end_date: str = "") -> str:
        with read_connection(db_path, row_factory=sqlite3.Row) as conn:
            return _dump(mq.get_campaigns(conn, start_date=start_date or None, end_date=end_date or None))

    @mcp.tool(
        description="检查喵助理本地库的数据覆盖区间、关注商品列表、采集任务配置及最近采集运行记录。",
        annotations=ro,
    )
    def miao_data_status() -> str:
        with read_connection(db_path, row_factory=sqlite3.Row) as conn:
            return _dump({
                "meta": {k: v for k, v in mq.get_meta(conn).items() if k != "metric_catalog"},
                "watched": mq.list_watched_items(conn)["items"],
                "jobs": mq.list_sync_jobs(conn),
                "recent_runs": mq.list_sync_runs(conn, limit=10),
            })

    @mcp.tool(
        description="兜底只读 SQL 查询（仅允许 SELECT / WITH，最多返回 500 行），用于临时自由下钻分析。",
        annotations=ro,
    )
    def miao_query_sql(sql: str, limit: int = 100) -> str:
        try:
            with read_connection(db_path, row_factory=sqlite3.Row) as conn:
                return _dump(mq.execute_readonly_sql(conn, sql, limit=limit))
        except Exception as exc:
            raise ToolError(str(exc)) from None

    return mcp


def main(argv: list[str] | None = None) -> int:
    args = argv if argv is not None else sys.argv[1:]
    if args[:1] == ["--check"]:
        build()
        print(f"喵助理 MCP 服务就绪（数据库：{DEFAULT_DB}）")
        return 0
    build().run()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
