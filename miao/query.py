"""喵助理统一语义查询层（看板与 MCP 共用，严格只读）。"""
from __future__ import annotations

import json
from pathlib import Path
import re
import sqlite3
from typing import Any

from . import _base_query as _bq
from .config import ALIMAMA_FIELDS_PATH, DEFAULT_ALERT_THRESHOLDS, DEFAULT_DB

# Redirect base query defaults to 喵助理's own DB & alimama fields.json
_bq.DEFAULT_DB = DEFAULT_DB
_bq.ALIMAMA_FIELDS_PATH = ALIMAMA_FIELDS_PATH

connect_ro = _bq.connect_ro
get_meta = _bq.get_meta
get_overview = _bq.get_overview
get_live_overview = _bq.get_live_overview
get_products = _bq.get_products
get_product_detail = _bq.get_product_detail
get_campaigns = _bq.get_campaigns
get_dataset_explorer = _bq.get_dataset_explorer
get_data_health = _bq.get_data_health
list_watched_items = _bq.list_watched_items
_default_shop = _bq._default_shop


def get_alert_thresholds(conn: sqlite3.Connection) -> dict[str, float]:
    out = dict(DEFAULT_ALERT_THRESHOLDS)
    try:
        row = conn.execute("SELECT value_json FROM miao_settings WHERE key = 'alert_thresholds'").fetchone()
        if row:
            saved = json.loads(row["value_json"])
            if isinstance(saved, dict):
                for k in out:
                    if k in saved and saved[k] is not None:
                        out[k] = float(saved[k])
    except (sqlite3.OperationalError, ValueError, TypeError):
        pass
    return out


def compute_hourly_alerts(
    hourly_data: dict[str, Any],
    thresholds: dict[str, float] | None = None,
) -> list[dict[str, Any]]:
    """Detect actionable hourly anomalies across watched products."""
    cfg = dict(DEFAULT_ALERT_THRESHOLDS)
    if thresholds:
        cfg.update(thresholds)

    alerts: list[dict[str, Any]] = []
    board = hourly_data.get("link_hourly_board") or []
    for item in board:
        if not item.get("watched"):
            continue
        rows = [r for r in (item.get("rows") or []) if not r.get("missing")]
        if not rows:
            continue
        label = item.get("alias") or item.get("title") or item["item_id"]
        iid = item["item_id"]
        latest = rows[-1]
        prev = rows[-2] if len(rows) >= 2 else None
        d = latest.get("delta") or {}
        hr = latest.get("hour", "")

        # 1. 高花费零直接成交（直通车 / 人群 / 全站）
        for ch_key, ch_name in (("ztc", "直通车"), ("crowd", "人群推广"), ("site", "全站推广")):
            spend = d.get(f"{ch_key}_spend")
            orders = d.get(f"{ch_key}_dir_orders")
            if spend is not None and spend >= cfg["high_spend_zero_dir_orders"] and (orders is None or orders == 0):
                alerts.append({
                    "level": "danger",
                    "code": "high_spend_zero_dir_orders",
                    "item_id": iid,
                    "label": label,
                    "hour": hr,
                    "title": f"{label} · {hr} {ch_name}高花费零直接成交",
                    "detail": f"本小时花费 ¥{spend:.2f}，直接成交 0 笔（阈值 ¥{cfg['high_spend_zero_dir_orders']:.0f}）",
                })

            # 2. 花费突增
            if prev and spend is not None and spend >= cfg["spend_spike_min_spend"]:
                p_spend = (prev.get("delta") or {}).get(f"{ch_key}_spend")
                if p_spend is not None and p_spend > 0:
                    ratio = (spend - p_spend) / p_spend
                    if ratio >= cfg["spend_spike_ratio"]:
                        alerts.append({
                            "level": "warn",
                            "code": "spend_spike",
                            "item_id": iid,
                            "label": label,
                            "hour": hr,
                            "title": f"{label} · {hr} {ch_name}花费突增 +{ratio * 100:.0f}%",
                            "detail": f"从上小时 ¥{p_spend:.2f} 升至 ¥{spend:.2f}，注意排查出价或预算节奏",
                        })

        # 3. 手淘搜索-商品及其他 拉升 / 出单
        s_uv = d.get("search_item_uv")
        s_pay = d.get("search_item_pay_buyers")
        if (s_pay is not None and s_pay > 0) or (s_uv is not None and s_uv >= cfg["search_uv_spike"]):
            alerts.append({
                "level": "good",
                "code": "search_positive",
                "item_id": iid,
                "label": label,
                "hour": hr,
                "title": f"{label} · {hr} 手淘搜索-商品及其他起量",
                "detail": f"本小时搜索访客 +{int(s_uv or 0)}，搜索成交 +{int(s_pay or 0)} 人",
            })

        # 4. 高访客零支付转化预警
        uv = d.get("uv")
        pay_byr = d.get("pay_buyers")
        if uv is not None and uv >= cfg["low_cvr_min_uv"] and (pay_byr is None or pay_byr == 0):
            alerts.append({
                "level": "warn",
                "code": "low_cvr",
                "item_id": iid,
                "label": label,
                "hour": hr,
                "title": f"{label} · {hr} 进店访客偏高但零支付",
                "detail": f"本小时单品访客 +{int(uv)}，支付人数 0（加购 +{int(d.get('cart_cnt') or 0)}）",
            })

    rank = {"danger": 0, "warn": 1, "good": 2, "info": 3}
    alerts.sort(key=lambda a: (rank.get(a["level"], 9), a["item_id"], a["hour"]))
    return alerts


def get_hourly_live(
    conn: sqlite3.Connection,
    shop: str | None = None,
    report_date: str | None = None,
    *,
    all_snapshots: bool = False,
) -> dict[str, Any]:
    data = _bq.get_hourly_live(conn, shop, report_date, all_snapshots=all_snapshots)
    data.setdefault("link_hourly_board", [])
    data.setdefault("watched_items", [])
    thresholds = get_alert_thresholds(conn)
    data["thresholds"] = thresholds
    data["alerts"] = compute_hourly_alerts(data, thresholds)
    return data


def list_sync_jobs(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    try:
        rows = conn.execute(
            "SELECT * FROM sync_jobs ORDER BY schedule_hourly DESC, job_id ASC"
        ).fetchall()
    except sqlite3.OperationalError:
        return []
    out = []
    for r in rows:
        d = dict(r)
        try:
            d["capabilities"] = json.loads(d.pop("capabilities_json"))
        except ValueError:
            d["capabilities"] = []
        d["schedule_hourly"] = bool(d["schedule_hourly"])
        d["enabled"] = bool(d["enabled"])
        out.append(d)
    return out


def list_sync_runs(conn: sqlite3.Connection, limit: int = 20) -> list[dict[str, Any]]:
    try:
        rows = conn.execute(
            "SELECT * FROM sync_runs ORDER BY started_at DESC LIMIT ?",
            (max(1, min(int(limit), 100)),),
        ).fetchall()
        return [dict(r) for r in rows]
    except sqlite3.OperationalError:
        return []


_READONLY_SQL_RE = re.compile(r"^\s*(SELECT|WITH|PRAGMA\s+table_info)\b", re.I)
_FORBIDDEN_SQL_RE = re.compile(r"\b(INSERT|UPDATE|DELETE|DROP|ALTER|CREATE|REPLACE|ATTACH|DETACH|VACUUM)\b", re.I)


def execute_readonly_sql(
    conn: sqlite3.Connection,
    sql: str,
    limit: int = 200,
) -> dict[str, Any]:
    """Safely execute a read-only SQL query for Agent ad-hoc exploration."""
    clean = sql.strip().rstrip(";")
    if not clean or not _READONLY_SQL_RE.match(clean) or _FORBIDDEN_SQL_RE.search(clean):
        raise ValueError("仅允许只读 SELECT / WITH 查询语句。")
    limit = max(1, min(int(limit), 500))
    cur = conn.execute(clean)
    cols = [d[0] for d in (cur.description or [])]
    rows = [dict(zip(cols, r)) for r in cur.fetchmany(limit)]
    truncated = cur.fetchone() is not None
    return {"columns": cols, "row_count": len(rows), "truncated": truncated, "rows": rows}
