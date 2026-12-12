"""喵助理统一语义查询层（看板与 MCP 共用，严格只读）。"""
from __future__ import annotations

from datetime import date, datetime, timedelta
import json
from pathlib import Path
import re
import sqlite3
from typing import Any

from . import _base_query as _bq
from .config import ALIMAMA_FIELDS_PATH, CN, DEFAULT_ALERT_THRESHOLDS, DEFAULT_DB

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

        def hourly_window(row, source, channel=None):
            if channel and channel in (row.get("ad_channel_windows") or {}):
                window = row["ad_channel_windows"][channel] or {}
                span = window.get("span_hours")
                return span is not None and 0 < span <= 1.35
            key = f"{source}_span_hours"
            if key not in row:
                return True  # Stored or synthetic payloads predating per-source windows.
            span = row[key]
            return span is not None and 0 < span <= 1.35

        # 1. 高花费零直接成交（直通车 / 人群 / 全站）
        for ch_key, ch_name in (("ztc", "直通车"), ("crowd", "人群推广"), ("site", "全站推广")):
            if not hourly_window(latest, "ad", ch_key):
                continue
            spend = d.get(f"{ch_key}_spend")
            orders = d.get(f"{ch_key}_dir_orders")
            if spend is not None and spend >= cfg["high_spend_zero_dir_orders"] and orders == 0:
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
            if prev and hourly_window(prev, "ad", ch_key) and spend is not None and spend >= cfg["spend_spike_min_spend"]:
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
        if hourly_window(latest, "flow") and ((s_pay is not None and s_pay > 0) or (s_uv is not None and s_uv >= cfg["search_uv_spike"])):
            search_uv = f"+{int(s_uv)}" if s_uv is not None else "未知"
            search_pay = f"+{int(s_pay)} 人" if s_pay is not None else "未知"
            alerts.append({
                "level": "good",
                "code": "search_positive",
                "item_id": iid,
                "label": label,
                "hour": hr,
                "title": f"{label} · {hr} 手淘搜索-商品及其他起量",
                "detail": f"本小时搜索访客 {search_uv}，搜索成交 {search_pay}",
            })

        # 4. 高访客零支付转化预警
        uv = d.get("uv")
        pay_byr = d.get("pay_buyers")
        if hourly_window(latest, "rank") and uv is not None and uv >= cfg["low_cvr_min_uv"] and pay_byr == 0:
            cart = d.get("cart_cnt")
            alerts.append({
                "level": "warn",
                "code": "low_cvr",
                "item_id": iid,
                "label": label,
                "hour": hr,
                "title": f"{label} · {hr} 进店访客偏高但零支付",
                "detail": f"本小时单品访客 +{int(uv)}，支付人数 0" + (f"（加购 +{int(cart)}）" if cart is not None else ""),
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


def _classify_ad_channel(scene: str, biz: str, title: str) -> str | None:
    is_site = ("全站" in scene) or (biz == "onebpSite") or ("全站" in title)
    if scene == "关键词推广" or biz == "onebpSearch":
        return "ztc"
    if "人群" in scene or biz == "onebpDisplay":
        return "crowd"
    if is_site:
        return "site"
    return None


def get_watched_daily(
    conn: sqlite3.Connection,
    shop: str | None = None,
    start_date: str | None = None,
    end_date: str | None = None,
) -> dict[str, Any]:
    """Build per-link daily operating board strictly from settled daily datasets.

    Uses only settled `sycm.daily_items` + `alimama.campaigns` (never mixes intraday
    hourly live snapshots into the daily table).
    """
    active_shop = _default_shop(conn, shop)

    # 1. Load watched items & catalog metadata
    watched_order: dict[str, int] = {}
    watched_alias: dict[str, str] = {}
    watched_pict: dict[str, str] = {}
    link_titles: dict[str, str] = {}
    try:
        for r in conn.execute("SELECT item_id, title FROM latest_qn_catalog WHERE shop = ?", (active_shop,)):
            if r["item_id"]:
                link_titles[str(r["item_id"])] = r["title"] or str(r["item_id"])
    except sqlite3.OperationalError:
        pass
    try:
        for idx, r in enumerate(
            conn.execute(
                "SELECT item_id, alias, title, pict_url FROM watched_items WHERE shop = ? AND enabled = 1 ORDER BY added_at ASC",
                (active_shop,),
            )
        ):
            iid = str(r["item_id"])
            watched_order[iid] = idx
            if r["alias"]:
                watched_alias[iid] = str(r["alias"])
            if r["pict_url"]:
                watched_pict[iid] = str(r["pict_url"])
            if r["title"] and iid not in link_titles:
                link_titles[iid] = str(r["title"])
    except sqlite3.OperationalError:
        pass

    # Campaign -> item_ids mapping from alimama.promo_units
    camp_to_items: dict[str, set[str]] = {}
    try:
        for r in conn.execute(
            """
            SELECT json_extract(attrs, '$.campaign_id') AS cid,
                   json_extract(attrs, '$.item_id') AS iid
            FROM warehouse_entities
            WHERE shop = ? AND dataset = 'alimama.promo_units'
            """,
            (active_shop,),
        ):
            if r["cid"] and r["iid"]:
                camp_to_items.setdefault(str(r["cid"]), set()).add(str(r["iid"]))
    except sqlite3.OperationalError:
        pass

    # Discover all settled daily dates
    daily_dates: set[str] = set()
    try:
        for r in conn.execute(
            """
            SELECT DISTINCT report_date
            FROM warehouse_batch
            WHERE shop = ? AND dataset IN ('sycm.daily_items', 'alimama.campaigns') AND row_count > 0
            """,
            (active_shop,),
        ):
            daily_dates.add(str(r["report_date"]))
    except sqlite3.OperationalError:
        pass

    all_dates_full = sorted(daily_dates)
    min_date = all_dates_full[0] if all_dates_full else None
    max_date = all_dates_full[-1] if all_dates_full else None

    settled_dates = [
        d for d in all_dates_full
        if (not start_date or d >= start_date) and (not end_date or d <= end_date)
    ]

    # Per-item per-date metrics map: item_id -> date -> row dict
    per_item_days: dict[str, dict[str, dict[str, Any]]] = {iid: {} for iid in watched_order}

    # 2. Load settled daily dates from sycm.daily_items + alimama.campaigns
    if settled_dates:
        placeholders = ",".join("?" for _ in settled_dates)
        # 2a. sycm.daily_items
        item_metrics_by_day: dict[tuple[str, str], dict[str, float]] = {}
        try:
            for r in conn.execute(
                f"""
                SELECT report_date, entity_id, metric, value
                FROM warehouse_metric
                WHERE shop = ? AND dataset = 'sycm.daily_items' AND report_date IN ({placeholders})
                  AND metric IN ('payAmt', 'itmUv', 'payItmCnt', 'payByrCnt', 'itemCartCnt', 'itemCltByrCnt', 'seGuideUv', 'seGuidePayByrCnt')
                """,
                (active_shop, *settled_dates),
            ):
                iid = str(r["entity_id"])
                if watched_order and iid not in watched_order:
                    continue
                item_metrics_by_day.setdefault((iid, str(r["report_date"])), {})[str(r["metric"])] = float(r["value"])
        except sqlite3.OperationalError:
            pass

        # 2b. alimama.campaigns -> mapped to items by channel
        camp_meta: dict[tuple[str, str], dict[str, str]] = {}
        try:
            for r in conn.execute(
                f"""
                SELECT report_date, entity_id, title, attrs
                FROM warehouse_row
                WHERE shop = ? AND dataset = 'alimama.campaigns' AND report_date IN ({placeholders})
                """,
                (active_shop, *settled_dates),
            ):
                attrs = {}
                try:
                    attrs = json.loads(r["attrs"] or "{}")
                except ValueError:
                    pass
                camp_meta[(str(r["report_date"]), str(r["entity_id"]))] = {
                    "title": str(r["title"] or ""),
                    "scene": str(attrs.get("originalSceneName") or attrs.get("scene1Name") or ""),
                    "biz": str(attrs.get("bizCode") or ""),
                }
        except sqlite3.OperationalError:
            pass

        camp_metrics: dict[tuple[str, str], dict[str, float]] = {}
        try:
            for r in conn.execute(
                f"""
                SELECT report_date, entity_id, metric, value
                FROM warehouse_metric
                WHERE shop = ? AND dataset = 'alimama.campaigns' AND report_date IN ({placeholders})
                  AND metric IN ('charge', 'adPv', 'click', 'alipayDirNum', 'alipayInshopAmt', 'cartInshopNum', 'itemColInshopNum')
                """,
                (active_shop, *settled_dates),
            ):
                camp_metrics.setdefault((str(r["report_date"]), str(r["entity_id"])), {})[str(r["metric"])] = float(r["value"])
        except sqlite3.OperationalError:
            pass

        # Aggregate campaigns per (item_id, date, channel)
        ad_by_item_day: dict[tuple[str, str], dict[str, dict[str, float]]] = {}
        candidate_iids = list(watched_order.keys()) or list({k[0] for k in item_metrics_by_day})
        for (dt, cid), cm in camp_metrics.items():
            meta = camp_meta.get((dt, cid), {})
            ch = _classify_ad_channel(meta.get("scene", ""), meta.get("biz", ""), meta.get("title", ""))
            if not ch:
                continue
            mapped_iids = set(camp_to_items.get(cid, ()))
            if ch == "site":
                for iid in candidate_iids:
                    if len(iid) >= 9 and iid[:9] in meta.get("title", ""):
                        mapped_iids.add(iid)
            for iid in mapped_iids:
                if watched_order and iid not in watched_order:
                    continue
                bucket = ad_by_item_day.setdefault((iid, dt), {}).setdefault(
                    ch, {"spend": 0.0, "gmv": 0.0, "impressions": 0.0, "clicks": 0.0, "dir_orders": 0.0, "carts": 0.0, "collects": 0.0}
                )
                bucket["spend"] += cm.get("charge", 0.0)
                bucket["gmv"] += cm.get("alipayInshopAmt", 0.0)
                bucket["impressions"] += cm.get("adPv", 0.0)
                bucket["clicks"] += cm.get("click", 0.0)
                bucket["dir_orders"] += cm.get("alipayDirNum", 0.0)
                bucket["carts"] += cm.get("cartInshopNum", 0.0)
                bucket["collects"] += cm.get("itemColInshopNum", 0.0)

        # 2c. sycm.daily_item_flow -> exact 无线端「手淘搜索-商品及其他」settled daily UV & payByrCnt
        flow_fetched: set[tuple[str, str]] = set()
        flow_empty: set[tuple[str, str]] = set()
        flow_search_item: dict[tuple[str, str], dict[str, float]] = {}
        try:
            for r in conn.execute(
                f"""
                SELECT report_date, scope, row_count, status
                FROM warehouse_batch
                WHERE shop = ? AND dataset = 'sycm.daily_item_flow' AND report_date IN ({placeholders})
                """,
                (active_shop, *settled_dates),
            ):
                if r["status"] in ("matched_count", "returned", "empty"):
                    parts = str(r["scope"] or "").split(":")
                    if len(parts) >= 3 and parts[0] == "day":
                        key = (parts[2], str(r["report_date"]))
                        flow_fetched.add(key)
                        if r["status"] == "empty" and r["row_count"] == 0:
                            flow_empty.add(key)
            for r in conn.execute(
                f"""
                SELECT r.report_date,
                       json_extract(r.attrs, '$.item_id') AS item_id,
                       m.metric,
                       m.value
                FROM warehouse_row r
                JOIN warehouse_batch b USING (shop, dataset, report_date, scope)
                LEFT JOIN warehouse_metric m
                  ON m.shop = r.shop AND m.dataset = r.dataset
                 AND m.report_date = r.report_date AND m.scope = r.scope
                 AND m.entity_id = r.entity_id
                 AND m.metric IN ('uv', 'payByrCnt')
                WHERE r.shop = ? AND r.dataset = 'sycm.daily_item_flow'
                  AND r.report_date IN ({placeholders})
                  AND json_extract(r.attrs, '$.pageName') = '手淘搜索-商品及其他'
                  AND b.status IN ('matched_count', 'returned', 'empty')
                """,
                (active_shop, *settled_dates),
            ):
                iid = str(r["item_id"] or "").strip()
                if not iid:
                    continue
                if watched_order and iid not in watched_order:
                    continue
                flow = flow_search_item.setdefault((iid, str(r["report_date"])), {})
                if r["metric"] is not None:
                    flow[str(r["metric"])] = float(r["value"])
        except sqlite3.OperationalError:
            pass

        for iid in candidate_iids:
            for dt in settled_dates:
                im = item_metrics_by_day.get((iid, dt))
                am = ad_by_item_day.get((iid, dt))
                fm = flow_search_item.get((iid, dt))
                has_flow_day = (iid, dt) in flow_fetched
                if not im and not am and not has_flow_day:
                    continue
                im = im or {}
                am = am or {}
                ztc = am.get("ztc")
                crw = am.get("crowd")
                sit = am.get("site")
                confirmed_empty = (iid, dt) in flow_empty and fm is None
                search_uv = 0.0 if confirmed_empty else (fm or {}).get("uv")
                search_pay = 0.0 if confirmed_empty else (fm or {}).get("payByrCnt")
                per_item_days.setdefault(iid, {})[dt] = {
                    "date": dt,
                    "source": "daily",
                    "snapshot_time": None,
                    "metrics": {
                        "pay_amt": im.get("payAmt"),
                        "uv": im.get("itmUv"),
                        "pay_units": im.get("payItmCnt"),
                        "pay_buyers": im.get("payByrCnt"),
                        "cart_cnt": im.get("itemCartCnt"),
                        "collect_cnt": im.get("itemCltByrCnt"),
                        "search_item_uv": search_uv,
                        "search_item_pay_buyers": search_pay,
                        "ztc_spend": round(ztc["spend"], 2) if ztc else None,
                        "ztc_gmv": round(ztc["gmv"], 2) if ztc else None,
                        "ztc_roi": round(ztc["gmv"] / ztc["spend"], 2) if (ztc and ztc["spend"] > 0) else None,
                        "ztc_impressions": ztc["impressions"] if ztc else None,
                        "ztc_clicks": ztc["clicks"] if ztc else None,
                        "ztc_dir_orders": ztc["dir_orders"] if ztc else None,
                        "ztc_carts": ztc["carts"] if ztc else None,
                        "ztc_collects": ztc["collects"] if ztc else None,
                        "crowd_spend": round(crw["spend"], 2) if crw else None,
                        "crowd_gmv": round(crw["gmv"], 2) if crw else None,
                        "crowd_roi": round(crw["gmv"] / crw["spend"], 2) if (crw and crw["spend"] > 0) else None,
                        "crowd_impressions": crw["impressions"] if crw else None,
                        "crowd_clicks": crw["clicks"] if crw else None,
                        "crowd_dir_orders": crw["dir_orders"] if crw else None,
                        "crowd_carts": crw["carts"] if crw else None,
                        "crowd_collects": crw["collects"] if crw else None,
                        "site_spend": round(sit["spend"], 2) if sit else None,
                        "site_gmv": round(sit["gmv"], 2) if sit else None,
                        "site_roi": round(sit["gmv"] / sit["spend"], 2) if (sit and sit["spend"] > 0) else None,
                        "site_impressions": sit["impressions"] if sit else None,
                        "site_clicks": sit["clicks"] if sit else None,
                        "site_dir_orders": sit["dir_orders"] if sit else None,
                        "site_carts": sit["carts"] if sit else None,
                        "site_collects": sit["collects"] if sit else None,
                    },
                }

    ordered_iids = sorted(
        per_item_days.keys(),
        key=lambda iid: (0 if iid in watched_order else 1, watched_order.get(iid, 999999), iid),
    )
    board: list[dict[str, Any]] = []
    for iid in ordered_iids:
        day_map = per_item_days[iid]
        rows = [day_map[d] for d in sorted(day_map.keys())]
        board.append({
            "item_id": iid,
            "title": link_titles.get(iid, iid),
            "alias": watched_alias.get(iid, ""),
            "pict_url": watched_pict.get(iid, ""),
            "watched": iid in watched_order,
            "rows": rows,
        })

    # Compute missing settled daily dates over recent 30 days (up to yesterday)
    yesterday = datetime.now(CN).date() - timedelta(days=1)
    recent_30 = [(yesterday - timedelta(days=i)).isoformat() for i in range(29, -1, -1)]
    settled_sycm: set[str] = set()
    settled_ad: set[str] = set()
    settled_flow: set[tuple[str, str]] = set()
    try:
        for r in conn.execute(
            """
            SELECT dataset, report_date, scope, row_count, status
            FROM warehouse_batch
            WHERE shop = ? AND dataset IN ('sycm.daily_items', 'alimama.campaigns', 'sycm.daily_item_flow')
            """,
            (active_shop,),
        ):
            ds = str(r["dataset"])
            if ds == "sycm.daily_items" and (r["row_count"] or 0) > 0:
                settled_sycm.add(str(r["report_date"]))
            elif ds == "alimama.campaigns" and (r["row_count"] or 0) > 0:
                settled_ad.add(str(r["report_date"]))
            elif ds == "sycm.daily_item_flow" and r["status"] in ("matched_count", "returned", "empty"):
                parts = str(r["scope"] or "").split(":")
                if len(parts) >= 3 and parts[0] == "day":
                    settled_flow.add((parts[2], str(r["report_date"])))
    except sqlite3.OperationalError:
        pass
    watched_iids_list = list(watched_order.keys())
    missing_daily_dates = [
        d for d in recent_30
        if (d not in settled_sycm)
        or (d not in settled_ad)
        or any((iid, d) not in settled_flow for iid in watched_iids_list)
    ]

    return {
        "shop": active_shop,
        "date_range": {"min_date": min_date, "max_date": max_date},
        "available_dates": all_dates_full,
        "missing_daily_dates": missing_daily_dates,
        "link_daily_board": board,
    }


def get_watched_sku(
    conn: sqlite3.Connection,
    shop: str | None = None,
    item_id: str | None = None,
    *,
    mode: str = "live",
    start_date: str | None = None,
    end_date: str | None = None,
) -> dict[str, Any]:
    """Read cached SKU sales/inventory rows from `sycm.sku_sales` for a watched item and window."""
    active_shop = _default_shop(conn, shop)
    watched = list_watched_items(conn, active_shop).get("items") or []
    target_iid = str(item_id or "").strip()
    if not target_iid and watched:
        target_iid = str(watched[0]["item_id"])

    mode_clean = "live" if str(mode or "live").strip().lower() == "live" else "range"
    yesterday_iso = (datetime.now(CN).date() - timedelta(days=1)).isoformat()
    s_str = str(start_date or yesterday_iso).strip() if mode_clean != "live" else datetime.now(CN).date().isoformat()
    e_str = str(end_date or s_str).strip() if mode_clean != "live" else s_str

    if mode_clean == "live":
        scope = f"live:{target_iid}"
    elif s_str == e_str:
        scope = f"day:{s_str}:{target_iid}"
    else:
        scope = f"range:{s_str}_{e_str}:{target_iid}"

    batch = None
    rows_out: list[dict[str, Any]] = []
    if target_iid:
        try:
            batch = conn.execute(
                """
                SELECT report_date, observed_at, row_count, status, note
                FROM warehouse_batch
                WHERE shop = ? AND dataset = 'sycm.sku_sales' AND scope = ?
                ORDER BY observed_at DESC LIMIT 1
                """,
                (active_shop, scope),
            ).fetchone()
        except sqlite3.OperationalError:
            batch = None

        if batch is not None:
            r_date = str(batch["report_date"])
            meta_map: dict[str, dict[str, Any]] = {}
            for r in conn.execute(
                """
                SELECT entity_id, title, attrs
                FROM warehouse_row
                WHERE shop = ? AND dataset = 'sycm.sku_sales' AND report_date = ? AND scope = ?
                """,
                (active_shop, r_date, scope),
            ):
                attrs = {}
                try:
                    attrs = json.loads(r["attrs"] or "{}")
                except ValueError:
                    pass
                meta_map[str(r["entity_id"])] = {
                    "sku_id": str(attrs.get("sku_id") or r["entity_id"]),
                    "sku_name": str(attrs.get("sku_name") or r["title"] or r["entity_id"]),
                    "update_time": str(attrs.get("update_time") or ""),
                    "fetch_mode": str(attrs.get("mode") or mode_clean),
                }

            metrics_map: dict[str, dict[str, float]] = {}
            for r in conn.execute(
                """
                SELECT entity_id, metric, value
                FROM warehouse_metric
                WHERE shop = ? AND dataset = 'sycm.sku_sales' AND report_date = ? AND scope = ?
                """,
                (active_shop, r_date, scope),
            ):
                metrics_map.setdefault(str(r["entity_id"]), {})[str(r["metric"])] = float(r["value"])

            for eid, meta in meta_map.items():
                mm = metrics_map.get(eid, {})
                pay_amt = mm.get("payAmt")
                pay_units = mm.get("payItmCnt")
                pay_buyers = mm.get("payByrCnt")
                cart_cnt = mm.get("cartCnt")
                unit_price = (pay_amt / pay_units) if (pay_amt is not None and pay_units and pay_units > 0) else None
                rows_out.append({
                    "sku_id": meta["sku_id"],
                    "sku_name": meta["sku_name"],
                    "pay_amt": round(pay_amt, 2) if pay_amt is not None else None,
                    "pay_units": pay_units,
                    "pay_buyers": pay_buyers,
                    "cart_cnt": cart_cnt,
                    "unit_price": round(unit_price, 2) if unit_price is not None else None,
                    "current_stock": mm.get("currentStockCnt"),
                    "recent7_pay_cnt": mm.get("recent7PayCnt"),
                    "sell_rate": mm.get("sellRate"),
                    "stock_days": mm.get("stockDays"),
                })

    total_pay_amt = round(sum(r["pay_amt"] or 0.0 for r in rows_out), 2)
    total_pay_units = sum(r["pay_units"] or 0.0 for r in rows_out)
    total_pay_buyers = sum(r["pay_buyers"] or 0.0 for r in rows_out)
    total_cart_cnt = sum(r["cart_cnt"] or 0.0 for r in rows_out)
    total_stock = sum(r["current_stock"] or 0.0 for r in rows_out) if any(r["current_stock"] is not None for r in rows_out) else None
    total_recent7 = sum(r["recent7_pay_cnt"] or 0.0 for r in rows_out) if any(r["recent7_pay_cnt"] is not None for r in rows_out) else None

    for r in rows_out:
        r["amt_share"] = (r["pay_amt"] / total_pay_amt) if (r["pay_amt"] is not None and total_pay_amt > 0) else None
        r["unit_share"] = (r["pay_units"] / total_pay_units) if (r["pay_units"] is not None and total_pay_units > 0) else None

    rows_out.sort(key=lambda r: (-(r["pay_amt"] or 0.0), -(r["pay_units"] or 0.0), -(r["cart_cnt"] or 0.0), r["sku_id"]))

    return {
        "shop": active_shop,
        "item_id": target_iid,
        "mode": mode_clean,
        "start_date": s_str,
        "end_date": e_str,
        "scope": scope,
        "has_data": batch is not None,
        "observed_at": str(batch["observed_at"]) if batch is not None else None,
        "note": str(batch["note"]) if batch is not None else "",
        "totals": {
            "sku_count": len(rows_out),
            "pay_amt": total_pay_amt,
            "pay_units": total_pay_units,
            "pay_buyers": total_pay_buyers,
            "cart_cnt": total_cart_cnt,
            "current_stock": total_stock,
            "recent7_pay_cnt": total_recent7,
        },
        "rows": rows_out,
    }


def _dedupe_roots(items: list[str] | None) -> list[str]:
    out: list[str] = []
    seen: set[str] = set()
    for item in items or []:
        rw = str(item or "").strip()
        if rw and rw.lower() not in seen:
            seen.add(rw.lower())
            out.append(rw)
    return out


def get_title_analysis_roots(conn: sqlite3.Connection, shop: str, item_id: str) -> list[str] | None:
    iid = str(item_id or "").strip()
    if not iid:
        return None
    key = f"title_analysis_roots:{shop}:{iid}"
    try:
        row = conn.execute("SELECT value_json FROM miao_settings WHERE key = ?", (key,)).fetchone()
        if row:
            saved = json.loads(row["value_json"])
            if isinstance(saved, list):
                return _dedupe_roots([x for x in saved if isinstance(x, str)])
    except (sqlite3.OperationalError, ValueError, TypeError):
        pass
    return None


def compute_root_word_analysis(
    words: list[dict[str, Any]],
    se_keywords: list[dict[str, Any]],
    extra_roots: list[str] | None = None,
    custom_roots: list[str] | None = None,
) -> dict[str, Any]:
    """Pivot-table style root-word analysis: aggregate se_keyword metrics per root word."""
    default_words = _dedupe_roots([str(w.get("word") or "") for w in (words or [])])
    title_word_set = {w.lower() for w in default_words}
    roots: list[tuple[str, bool]] = []
    seen: set[str] = set()
    base_roots = _dedupe_roots(custom_roots) if custom_roots is not None else default_words
    for rw in base_roots:
        low = rw.lower()
        if low not in seen:
            seen.add(low)
            roots.append((rw, low in title_word_set))
    for rw in _dedupe_roots(extra_roots):
        low = rw.lower()
        if low not in seen:
            seen.add(low)
            roots.append((rw, low in title_word_set))

    rows: list[dict[str, Any]] = []
    for root_word, in_title in roots:
        needle = root_word.lower()
        uv_sum = 0.0
        pay_sum = 0.0
        clt_sum = 0.0
        cart_sum = 0.0
        matched: list[dict[str, Any]] = []
        for sk in se_keywords or []:
            kw = str(sk.get("keyword") or "")
            if needle in kw.lower():
                u = float(sk.get("uv") or 0.0)
                p = float(sk.get("pay_buyers") or 0.0)
                c = float(sk.get("collect_buyers") or 0.0)
                ca = float(sk.get("cart_cnt") or 0.0)
                uv_sum += u
                pay_sum += p
                clt_sum += c
                cart_sum += ca
                matched.append({
                    "keyword": kw,
                    "uv": u,
                    "pay_buyers": p,
                    "pay_rate": sk.get("pay_rate"),
                    "cart_cnt": ca,
                })
        matched.sort(key=lambda x: (-x["uv"], -x["pay_buyers"]))
        rows.append({
            "root": root_word,
            "in_title": in_title,
            "matched_count": len(matched),
            "uv": uv_sum,
            "pay_buyers": pay_sum,
            "pay_rate": (pay_sum / uv_sum) if uv_sum > 0 else None,
            "collect_buyers": clt_sum,
            "cart_cnt": cart_sum,
            "matched_keywords": matched,
        })

    rows.sort(key=lambda r: (-r["uv"], -r["pay_buyers"], r["root"]))

    # Grand total across all search keywords (deduplicated at search-term level)
    total_uv = sum(float(sk.get("uv") or 0.0) for sk in (se_keywords or []))
    total_pay = sum(float(sk.get("pay_buyers") or 0.0) for sk in (se_keywords or []))
    total_clt = sum(float(sk.get("collect_buyers") or 0.0) for sk in (se_keywords or []))
    total_cart = sum(float(sk.get("cart_cnt") or 0.0) for sk in (se_keywords or []))

    # Sum of roots (Excel pivot table style)
    root_uv_sum = sum(r["uv"] for r in rows)
    root_pay_sum = sum(r["pay_buyers"] for r in rows)

    return {
        "rows": rows,
        "totals": {
            "search_term_count": len(se_keywords or []),
            "uv": total_uv,
            "pay_buyers": total_pay,
            "pay_rate": (total_pay / total_uv) if total_uv > 0 else None,
            "collect_buyers": total_clt,
            "cart_cnt": total_cart,
            "root_uv_sum": root_uv_sum,
            "root_pay_sum": root_pay_sum,
            "root_pay_rate": (root_pay_sum / root_uv_sum) if root_uv_sum > 0 else None,
        },
    }


def get_watched_title(
    conn: sqlite3.Connection,
    shop: str | None = None,
    item_id: str | None = None,
    *,
    start_date: str | None = None,
    end_date: str | None = None,
    extra_roots: list[str] | None = None,
    custom_roots: list[str] | None = None,
) -> dict[str, Any]:
    """Read cached title analysis & keyword lists from `sycm.title_analysis`."""
    active_shop = _default_shop(conn, shop)
    watched = list_watched_items(conn, active_shop).get("items") or []
    target_iid = str(item_id or "").strip()
    if not target_iid and watched:
        target_iid = str(watched[0]["item_id"])

    yesterday_iso = (datetime.now(CN).date() - timedelta(days=1)).isoformat()
    s_str = str(start_date or (datetime.now(CN).date() - timedelta(days=7)).isoformat()).strip()
    e_str = str(end_date or yesterday_iso).strip()
    scope = f"{s_str}_{e_str}:{target_iid}"

    batch = None
    bundle: dict[str, Any] = {}
    if target_iid:
        try:
            batch = conn.execute(
                """
                SELECT report_date, observed_at, note
                FROM warehouse_batch
                WHERE shop = ? AND dataset = 'sycm.title_analysis' AND scope = ?
                ORDER BY observed_at DESC LIMIT 1
                """,
                (active_shop, scope),
            ).fetchone()
        except sqlite3.OperationalError:
            batch = None

        if batch is not None:
            row = conn.execute(
                """
                SELECT attrs FROM warehouse_row
                WHERE shop = ? AND dataset = 'sycm.title_analysis' AND report_date = ? AND scope = ?
                LIMIT 1
                """,
                (active_shop, str(batch["report_date"]), scope),
            ).fetchone()
            if row and row["attrs"]:
                try:
                    bundle = json.loads(row["attrs"])
                except ValueError:
                    bundle = {}

    words_list = bundle.get("words") or []
    se_list = bundle.get("se_keyword") or []
    has_search_export = bundle.get("se_keyword_source") == "sycm_export"
    default_roots = _dedupe_roots([str(w.get("word") or "") for w in words_list])
    saved_roots = get_title_analysis_roots(conn, active_shop, target_iid) if custom_roots is None else _dedupe_roots(custom_roots)
    effective_roots = list(saved_roots) if saved_roots is not None else list(default_roots)
    if extra_roots:
        effective_roots = _dedupe_roots(effective_roots + list(extra_roots))
    root_analysis = {"rows": [], "totals": {}}
    if has_search_export:
        root_analysis = compute_root_word_analysis(
            words_list,
            se_list,
            extra_roots=extra_roots,
            custom_roots=saved_roots,
        )

    # Collect cached historical title analysis snapshots and single-day dates for this item
    history_records: list[dict[str, Any]] = []
    avail_single_dates_set: set[str] = set()
    if target_iid:
        try:
            suffix = f":{target_iid}"
            seen_scopes: set[str] = set()
            for r in conn.execute(
                """
                SELECT b.scope, b.report_date, b.observed_at, b.note, r.attrs
                FROM warehouse_batch b
                LEFT JOIN warehouse_row r
                  ON r.shop = b.shop AND r.dataset = b.dataset
                 AND r.report_date = b.report_date AND r.scope = b.scope
                WHERE b.shop = ? AND b.dataset = 'sycm.title_analysis'
                  AND b.row_count > 0 AND b.scope LIKE ?
                ORDER BY b.observed_at DESC
                """,
                (active_shop, f"%{suffix}"),
            ):
                sc = str(r["scope"] or "")
                if not sc.endswith(suffix) or sc in seen_scopes:
                    continue
                rng = sc[:-len(suffix)]
                if "_" not in rng:
                    continue
                hs, he = rng.split("_", 1)
                if len(hs) != 10 or len(he) != 10:
                    continue
                seen_scopes.add(sc)
                try:
                    d_days = (date.fromisoformat(he) - date.fromisoformat(hs)).days + 1
                except ValueError:
                    d_days = 0
                if hs == he:
                    avail_single_dates_set.add(hs)
                rec_bundle: dict[str, Any] = {}
                if r["attrs"]:
                    try:
                        rec_bundle = json.loads(r["attrs"])
                    except ValueError:
                        rec_bundle = {}
                history_records.append({
                    "scope": sc,
                    "start_date": hs,
                    "end_date": he,
                    "days": d_days,
                    "observed_at": str(r["observed_at"] or ""),
                    "word_count": len(rec_bundle.get("words") or []),
                    "search_term_count": len(rec_bundle.get("se_keyword") or []),
                    "has_search_export": rec_bundle.get("se_keyword_source") == "sycm_export",
                })
        except sqlite3.OperationalError:
            pass
    avail_single_dates = sorted(avail_single_dates_set, reverse=True)

    # Load latest cached market search rank for this item's category (or shop fallback)
    today_iso = datetime.now(CN).date().isoformat()
    item_cate_id = ""
    if target_iid:
        try:
            crow = conn.execute(
                """
                SELECT attrs FROM warehouse_row
                WHERE shop = ? AND dataset = 'sycm.daily_items' AND entity_id = ?
                ORDER BY report_date DESC LIMIT 1
                """,
                (active_shop, target_iid),
            ).fetchone()
            if crow and crow["attrs"]:
                cattrs = json.loads(crow["attrs"])
                cid_val = cattrs.get("cateId") or cattrs.get("cateLevel2Id")
                if cid_val:
                    item_cate_id = str(cid_val).strip()
            if not item_cate_id:
                srow = conn.execute(
                    "SELECT value_json FROM miao_settings WHERE key = ?",
                    (f"item_cate:{active_shop}:{target_iid}",),
                ).fetchone()
                if srow and srow["value_json"]:
                    saved_c = json.loads(srow["value_json"])
                    if isinstance(saved_c, dict) and saved_c.get("cate_id"):
                        item_cate_id = str(saved_c["cate_id"]).strip()
        except (sqlite3.OperationalError, ValueError, TypeError):
            pass

    rank_batch = None
    rank_bundle: dict[str, Any] = {}
    try:
        if item_cate_id:
            rank_batch = conn.execute(
                """
                SELECT report_date, scope, observed_at, note
                FROM warehouse_batch
                WHERE shop = ? AND dataset = 'sycm.market_search_rank' AND scope = ? AND row_count > 0
                ORDER BY report_date DESC, observed_at DESC LIMIT 1
                """,
                (active_shop, item_cate_id),
            ).fetchone()
        elif not target_iid:
            rank_batch = conn.execute(
                """
                SELECT report_date, scope, observed_at, note
                FROM warehouse_batch
                WHERE shop = ? AND dataset = 'sycm.market_search_rank' AND row_count > 0
                ORDER BY report_date DESC, observed_at DESC LIMIT 1
                """,
                (active_shop,),
            ).fetchone()
        if rank_batch is not None:
            rrow = conn.execute(
                """
                SELECT attrs FROM warehouse_row
                WHERE shop = ? AND dataset = 'sycm.market_search_rank'
                  AND report_date = ? AND scope = ?
                LIMIT 1
                """,
                (active_shop, str(rank_batch["report_date"]), str(rank_batch["scope"])),
            ).fetchone()
            if rrow and rrow["attrs"]:
                try:
                    rank_bundle = json.loads(rrow["attrs"])
                except ValueError:
                    rank_bundle = {}
    except sqlite3.OperationalError:
        rank_batch = None

    has_today_rank = bool(
        rank_batch is not None
        and rank_bundle
        and (
            str(rank_batch["report_date"]) == yesterday_iso
            or str(rank_batch["observed_at"] or "")[:10] == today_iso
        )
        and (not item_cate_id or str(rank_batch["scope"]) == item_cate_id)
    )
    market_search_rank = {
        "cate_id": item_cate_id or str(rank_bundle.get("cate_id") or (rank_batch["scope"] if rank_batch else "")),
        "cate_name": str(rank_bundle.get("cate_name") or ""),
        "has_data": bool(rank_bundle),
        "has_today_data": has_today_rank,
        "data_date": str(rank_bundle.get("data_date") or (rank_batch["report_date"] if rank_batch else "")),
        "observed_at": str(rank_batch["observed_at"]) if rank_batch is not None else None,
        "windows": rank_bundle.get("windows") or {},
    }

    return {
        "shop": active_shop,
        "item_id": target_iid,
        "start_date": s_str,
        "end_date": e_str,
        "scope": scope,
        "has_data": batch is not None and bool(bundle),
        "available_single_dates": avail_single_dates,
        "history_records": history_records,
        "observed_at": str(batch["observed_at"]) if batch is not None else None,
        "note": str(batch["note"]) if batch is not None else "",
        "words": words_list,
        "default_roots": default_roots,
        "analysis_roots": effective_roots,
        "has_custom_roots": saved_roots is not None,
        "recommend": bundle.get("recommend") or {},
        "se_keyword": se_list,
        "has_search_export": has_search_export,
        "core_keyword": bundle.get("core_keyword") or [],
        "prop_keyword": bundle.get("prop_keyword") or [],
        "root_analysis": root_analysis,
        "market_search_rank": market_search_rank,
    }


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


def _normalize_ad_scene(scene: str | None, biz: str | None, title: str | None) -> str:
    s = (scene or "").strip()
    b = (biz or "").strip()
    t = (title or "").strip()
    if "全站" in s or b in ("wholesite", "onebpSite") or "全站" in t:
        return "货品全站推广"
    if "人群" in s or b in ("crowd", "onebpDisplay") or "人群" in t:
        return "精准人群推广"
    if "关键词" in s or b in ("keyword", "onebpSearch") or "关键词" in t:
        return "关键词推广"
    return s or b or "其他推广"


def get_watched_campaigns(
    conn: sqlite3.Connection,
    shop: str | None = None,
    start_date: str | None = None,
    end_date: str | None = None,
    hourly_date: str | None = None,
) -> dict[str, Any]:
    """Return watched products grouped with all mapped Alimama campaigns (historical + latest live + hourly)."""
    active_shop = _default_shop(conn, shop)
    min_d, max_d = _bq._date_bounds(conn, active_shop)
    # Also consider alimama.campaigns bounds if wider than default bounds
    camp_bounds = conn.execute(
        "SELECT MIN(report_date) AS min_d, MAX(report_date) AS max_d FROM warehouse_batch WHERE shop = ? AND dataset = 'alimama.campaigns'",
        (active_shop,),
    ).fetchone()
    if camp_bounds:
        if camp_bounds["min_d"] and (not min_d or camp_bounds["min_d"] < min_d):
            min_d = camp_bounds["min_d"]
        if camp_bounds["max_d"] and (not max_d or camp_bounds["max_d"] > max_d):
            max_d = camp_bounds["max_d"]
    s = start_date or min_d or ""
    e = end_date or max_d or ""

    # Load watched items (including pict_url & qn_state)
    watched_list: list[dict[str, Any]] = []
    try:
        for r in conn.execute(
            """
            SELECT w.item_id, w.alias,
                   COALESCE(NULLIF(w.title, ''), c.title, w.item_id) AS title,
                   w.pict_url, w.added_at, c.state AS qn_state
            FROM watched_items w
            LEFT JOIN latest_qn_catalog c ON c.shop = w.shop AND c.item_id = w.item_id
            WHERE w.shop = ? AND w.enabled = 1
            ORDER BY w.added_at ASC, w.item_id ASC
            """,
            (active_shop,),
        ):
            watched_list.append(dict(r))
    except sqlite3.OperationalError:
        watched_info = list_watched_items(conn, active_shop)
        watched_list = watched_info.get("items", [])

    # Latest live snapshot timestamp & available hourly/daily dates
    avail_daily_dates = [
        r["report_date"]
        for r in conn.execute(
            """
            SELECT DISTINCT report_date
            FROM warehouse_batch
            WHERE shop = ? AND dataset = 'alimama.campaigns' AND row_count > 0
            ORDER BY report_date DESC
            """,
            (active_shop,),
        )
    ]
    avail_hourly_dates = [
        r["report_date"]
        for r in conn.execute(
            """
            SELECT DISTINCT report_date
            FROM warehouse_batch
            WHERE shop = ? AND dataset = 'alimama.live_campaigns' AND status = 'matched_count'
            ORDER BY report_date DESC
            """,
            (active_shop,),
        )
    ]
    target_hourly_date = hourly_date if (hourly_date in avail_hourly_dates) else (avail_hourly_dates[0] if avail_hourly_dates else "")

    latest_live_row = conn.execute(
        """
        SELECT MAX(scope) AS scope
        FROM warehouse_batch
        WHERE shop = ? AND dataset = 'alimama.live_campaigns' AND status = 'matched_count'
        """,
        (active_shop,),
    ).fetchone()
    latest_live_scope = latest_live_row["scope"] if latest_live_row else None

    # Hourly snapshots for target_hourly_date
    hourly_slots: list[tuple[str, str]] = []
    hourly_snap_data: dict[str, dict[str, dict[str, Any]]] = {}
    hourly_budget_map: dict[str, dict[str, float | None]] = {}
    if target_hourly_date:
        # Load hourly campaign budget snapshots from alimama.campaign_status on target_hourly_date
        for r in conn.execute(
            """
            SELECT e.observed_at, e.entity_id AS campaign_id,
                   json_extract(e.attrs, '$.dayBudget') AS day_budget
            FROM warehouse_entities e
            WHERE e.shop = ? AND e.dataset = 'alimama.campaign_status'
              AND e.report_date = ?
            ORDER BY e.observed_at ASC
            """,
            (active_shop, target_hourly_date),
        ):
            obs = str(r["observed_at"] or "")
            if len(obs) >= 13:
                hr_key = obs[11:13] + ":00"
                val = r["day_budget"]
                if val is not None:
                    try:
                        hourly_budget_map.setdefault(hr_key, {})[str(r["campaign_id"])] = float(val)
                    except (TypeError, ValueError):
                        pass
        day_scopes = [
            r["scope"]
            for r in conn.execute(
                """
                SELECT scope FROM warehouse_batch
                WHERE shop = ? AND dataset = 'alimama.live_campaigns'
                  AND report_date = ? AND status = 'matched_count'
                ORDER BY scope
                """,
                (active_shop, target_hourly_date),
            )
        ]
        hourly_slots = _bq._pick_hourly_slots(day_scopes)
        if hourly_slots:
            chosen = [ts for _, ts in hourly_slots]
            ph = ",".join("?" for _ in chosen)
            for r in conn.execute(
                f"""
                SELECT e.scope, e.entity_id AS campaign_id, e.title,
                       json_extract(e.attrs, '$.originalSceneName') AS scene,
                       json_extract(e.attrs, '$.bizCode') AS biz_code,
                       MAX(CASE WHEN v.metric = 'charge' THEN v.value END) AS spend,
                       MAX(CASE WHEN v.metric = 'adPv' THEN v.value END) AS impressions,
                       MAX(CASE WHEN v.metric = 'click' THEN v.value END) AS clicks,
                       MAX(CASE WHEN v.metric = 'cartInshopNum' THEN v.value END) AS carts,
                       MAX(CASE WHEN v.metric = 'itemColInshopNum' THEN v.value END) AS collects,
                       MAX(CASE WHEN v.metric = 'alipayDirNum' THEN v.value END) AS dir_orders,
                       MAX(CASE WHEN v.metric = 'alipayInshopAmt' THEN v.value END) AS attributed_amount,
                       MAX(CASE WHEN v.metric = 'alipayInshopNum' THEN v.value END) AS attributed_orders
                FROM warehouse_entities e
                LEFT JOIN warehouse_metric v USING (shop, dataset, report_date, scope, entity_id)
                WHERE e.shop = ? AND e.dataset = 'alimama.live_campaigns'
                  AND e.report_date = ? AND e.scope IN ({ph})
                GROUP BY e.scope, e.entity_id, e.title, e.attrs
                """,
                [active_shop, target_hourly_date, *chosen],
            ):
                cid = str(r["campaign_id"])
                hourly_snap_data.setdefault(r["scope"], {})[cid] = {
                    "campaign_id": cid,
                    "title": r["title"] or cid,
                    "scene": _normalize_ad_scene(r["scene"], r["biz_code"], r["title"]),
                    "spend": float(r["spend"] or 0),
                    "impressions": float(r["impressions"] or 0),
                    "clicks": float(r["clicks"] or 0),
                    "carts": float(r["carts"] or 0),
                    "collects": float(r["collects"] or 0),
                    "dir_orders": float(r["dir_orders"] or 0),
                    "attributed_amount": float(r["attributed_amount"] or 0),
                    "attributed_orders": float(r["attributed_orders"] or 0),
                }

    # Historical daily campaign rollup
    hist_map: dict[str, dict[str, Any]] = {}
    for r in conn.execute(
        """
        SELECT entity_id AS campaign_id, MAX(title) AS title,
               COUNT(DISTINCT report_date) AS active_days,
               SUM(CASE WHEN metric = 'charge' THEN value ELSE 0 END) AS spend,
               SUM(CASE WHEN metric = 'adPv' THEN value ELSE 0 END) AS impressions,
               SUM(CASE WHEN metric = 'click' THEN value ELSE 0 END) AS clicks,
               SUM(CASE WHEN metric = 'cartInshopNum' THEN value ELSE 0 END) AS carts,
               SUM(CASE WHEN metric = 'itemColInshopNum' THEN value ELSE 0 END) AS collects,
               SUM(CASE WHEN metric = 'alipayDirNum' THEN value ELSE 0 END) AS dir_orders,
               SUM(CASE WHEN metric = 'alipayInshopAmt' THEN value ELSE 0 END) AS attributed_amount,
               SUM(CASE WHEN metric = 'alipayInshopNum' THEN value ELSE 0 END) AS attributed_orders
        FROM warehouse_values
        WHERE shop = ? AND dataset = 'alimama.campaigns' AND report_date BETWEEN ? AND ?
        GROUP BY entity_id
        """,
        (active_shop, s, e),
    ):
        hist_map[str(r["campaign_id"])] = dict(r)

    # Latest campaign status & budget
    status_map: dict[str, dict[str, Any]] = {}
    for r in conn.execute(
        """
        SELECT e.entity_id AS campaign_id, e.title,
               json_extract(e.attrs, '$.originalSceneName') AS scene,
               json_extract(e.attrs, '$.displayStatus') AS display_status,
               json_extract(e.attrs, '$.dayBudget') AS day_budget,
               e.observed_at AS status_observed_at
        FROM warehouse_entities e
        WHERE e.shop = ? AND e.dataset = 'alimama.campaign_status'
          AND e.scope IN (
            SELECT MAX(scope) FROM warehouse_batch
            WHERE shop = ? AND dataset = 'alimama.campaign_status' AND status IN ('matched_count', 'empty')
            GROUP BY substr(scope, 1, instr(scope, '/') - 1)
          )
        """,
        (active_shop, active_shop),
    ):
        status_map[str(r["campaign_id"])] = dict(r)

    # Latest live campaign snapshot
    live_map: dict[str, dict[str, Any]] = {}
    if latest_live_scope:
        for r in conn.execute(
            """
            SELECT e.entity_id AS campaign_id, e.title, e.observed_at AS live_observed_at,
                   json_extract(e.attrs, '$.originalSceneName') AS scene,
                   json_extract(e.attrs, '$.bizCode') AS biz_code,
                   MAX(CASE WHEN v.metric = 'charge' THEN v.value END) AS live_spend,
                   MAX(CASE WHEN v.metric = 'adPv' THEN v.value END) AS live_impressions,
                   MAX(CASE WHEN v.metric = 'click' THEN v.value END) AS live_clicks,
                   MAX(CASE WHEN v.metric = 'cartInshopNum' THEN v.value END) AS live_carts,
                   MAX(CASE WHEN v.metric = 'itemColInshopNum' THEN v.value END) AS live_collects,
                   MAX(CASE WHEN v.metric = 'alipayDirNum' THEN v.value END) AS live_dir_orders,
                   MAX(CASE WHEN v.metric = 'alipayInshopAmt' THEN v.value END) AS live_attributed,
                   MAX(CASE WHEN v.metric = 'alipayInshopNum' THEN v.value END) AS live_orders
            FROM warehouse_entities e
            LEFT JOIN warehouse_metric v USING (shop, dataset, report_date, scope, entity_id)
            WHERE e.shop = ? AND e.dataset = 'alimama.live_campaigns' AND e.scope = ?
            GROUP BY e.entity_id, e.title, e.observed_at, e.attrs
            """,
            (active_shop, latest_live_scope),
        ):
            live_map[str(r["campaign_id"])] = dict(r)

    # Item -> campaigns mapping from latest promo_units snapshot (deduplicated across scopes)
    latest_pu_row = conn.execute(
        "SELECT MAX(scope) AS scope FROM warehouse_batch WHERE shop = ? AND dataset = 'alimama.promo_units'",
        (active_shop,),
    ).fetchone()
    latest_pu_scope = latest_pu_row["scope"] if latest_pu_row else None

    item_to_camps: dict[str, dict[str, dict[str, Any]]] = {}
    pu_sql = """
        SELECT json_extract(attrs, '$.item_id') AS item_id,
               json_extract(attrs, '$.campaign_id') AS campaign_id,
               json_extract(attrs, '$.biz') AS biz,
               json_extract(attrs, '$.campaignName') AS campaign_name,
               json_extract(attrs, '$.on') AS unit_on
        FROM warehouse_entities
        WHERE shop = ? AND dataset = 'alimama.promo_units'
    """
    pu_params: list[Any] = [active_shop]
    if latest_pu_scope:
        pu_sql += " AND scope = ?"
        pu_params.append(latest_pu_scope)
    for r in conn.execute(pu_sql, pu_params):
        iid = str(r["item_id"] or "").strip()
        cid = str(r["campaign_id"] or "").strip()
        if not iid or not cid:
            continue
        rec = item_to_camps.setdefault(iid, {}).setdefault(
            cid,
            {"biz": "", "campaign_name": "", "unit_count": 0, "unit_on": False},
        )
        rec["unit_count"] += 1
        if r["biz"]:
            rec["biz"] = str(r["biz"])
        if r["campaign_name"]:
            rec["campaign_name"] = str(r["campaign_name"])
        if r["unit_on"]:
            rec["unit_on"] = True

    all_known_cids = set(hist_map.keys()) | set(status_map.keys()) | set(live_map.keys())

    def _build_campaign_row(cid: str, unit_meta: dict[str, Any] | None) -> dict[str, Any]:
        h = hist_map.get(cid)
        st = status_map.get(cid)
        lv = live_map.get(cid)
        title = (
            (st and st.get("title"))
            or (lv and lv.get("title"))
            or (h and h.get("title"))
            or (unit_meta and unit_meta.get("campaign_name"))
            or cid
        )
        scene = _normalize_ad_scene(
            (st and st.get("scene")) or (lv and lv.get("scene")),
            (lv and lv.get("biz_code")) or (unit_meta and unit_meta.get("biz")),
            title,
        )
        h_spend = h["spend"] if h else None
        h_imp = h["impressions"] if h else None
        h_clk = h["clicks"] if h else None
        h_attr = h["attributed_amount"] if h else None
        h_ord = h["attributed_orders"] if h else None

        l_spend = lv["live_spend"] if lv else None
        l_imp = lv["live_impressions"] if lv else None
        l_clk = lv["live_clicks"] if lv else None
        l_attr = lv["live_attributed"] if lv else None
        l_ord = lv["live_orders"] if lv else None

        return {
            "campaign_id": cid,
            "title": title,
            "scene": scene,
            "display_status": st["display_status"] if st else None,
            "day_budget": _bq._round(st["day_budget"], 2) if (st and st.get("day_budget") is not None) else None,
            "status_observed_at": st["status_observed_at"] if st else None,
            "unit_count": unit_meta["unit_count"] if unit_meta else 0,
            "active_days": int(h["active_days"]) if h else 0,
            "spend": _bq._round(h_spend, 2),
            "impressions": int(round(h_imp)) if h_imp is not None else None,
            "clicks": int(round(h_clk)) if h_clk is not None else None,
            "ctr": _bq._round(_bq._safe_div(h_clk, h_imp), 4),
            "cpc": _bq._round(_bq._safe_div(h_spend, h_clk), 2),
            "cvr": _bq._round(_bq._safe_div(h_ord, h_clk), 4),
            "carts": int(round(h["carts"])) if (h and h["carts"] is not None) else None,
            "collects": int(round(h["collects"])) if (h and h["collects"] is not None) else None,
            "dir_orders": int(round(h["dir_orders"])) if (h and h["dir_orders"] is not None) else None,
            "attributed_amount": _bq._round(h_attr, 2),
            "attributed_orders": int(round(h_ord)) if h_ord is not None else None,
            "roi": _bq._round(_bq._safe_div(h_attr, h_spend), 2),
            "live_observed_at": lv["live_observed_at"] if lv else None,
            "live_spend": _bq._round(l_spend, 2),
            "live_impressions": int(round(l_imp)) if l_imp is not None else None,
            "live_clicks": int(round(l_clk)) if l_clk is not None else None,
            "live_ctr": _bq._round(_bq._safe_div(l_clk, l_imp), 4),
            "live_cpc": _bq._round(_bq._safe_div(l_spend, l_clk), 2),
            "live_carts": int(round(lv["live_carts"])) if (lv and lv["live_carts"] is not None) else None,
            "live_collects": int(round(lv["live_collects"])) if (lv and lv["live_collects"] is not None) else None,
            "live_dir_orders": int(round(lv["live_dir_orders"])) if (lv and lv["live_dir_orders"] is not None) else None,
            "live_attributed": _bq._round(l_attr, 2),
            "live_orders": int(round(l_ord)) if l_ord is not None else None,
            "live_roi": _bq._round(_bq._safe_div(l_attr, l_spend), 2),
        }

    items_out: list[dict[str, Any]] = []
    for w in watched_list:
        iid = str(w["item_id"])
        mapped = dict(item_to_camps.get(iid, {}))
        if len(iid) >= 9:
            prefix = iid[:9]
            for cid in all_known_cids:
                if cid in mapped:
                    continue
                st = status_map.get(cid)
                lv = live_map.get(cid)
                h = hist_map.get(cid)
                title = (st and st.get("title")) or (lv and lv.get("title")) or (h and h.get("title")) or ""
                scene_raw = (st and st.get("scene")) or (lv and lv.get("scene")) or ""
                biz_raw = (lv and lv.get("biz_code")) or ""
                if ("全站" in scene_raw or biz_raw == "onebpSite" or "全站" in title) and prefix in title:
                    mapped[cid] = {"biz": "wholesite", "campaign_name": title, "unit_count": 0, "unit_on": True}

        camp_rows = [_build_campaign_row(cid, mapped[cid]) for cid in mapped]
        camp_rows.sort(
            key=lambda x: (
                float(x["live_spend"] or 0),
                float(x["spend"] or 0),
                1 if x["display_status"] == "start" else 0,
                x["campaign_id"],
            ),
            reverse=True,
        )

        hist_has = any(c["spend"] is not None for c in camp_rows)
        live_has = any(c["live_spend"] is not None for c in camp_rows)
        h_spend = sum(float(c["spend"] or 0) for c in camp_rows) if hist_has else None
        h_imp = sum(int(c["impressions"] or 0) for c in camp_rows) if hist_has else None
        h_clk = sum(int(c["clicks"] or 0) for c in camp_rows) if hist_has else None
        h_carts = sum(int(c["carts"] or 0) for c in camp_rows) if hist_has else None
        h_cols = sum(int(c["collects"] or 0) for c in camp_rows) if hist_has else None
        h_dir = sum(int(c["dir_orders"] or 0) for c in camp_rows) if hist_has else None
        h_attr = sum(float(c["attributed_amount"] or 0) for c in camp_rows) if hist_has else None
        h_ord = sum(int(c["attributed_orders"] or 0) for c in camp_rows) if hist_has else None

        l_spend = sum(float(c["live_spend"] or 0) for c in camp_rows) if live_has else None
        l_imp = sum(int(c["live_impressions"] or 0) for c in camp_rows) if live_has else None
        l_clk = sum(int(c["live_clicks"] or 0) for c in camp_rows) if live_has else None
        l_carts = sum(int(c["live_carts"] or 0) for c in camp_rows) if live_has else None
        l_cols = sum(int(c["live_collects"] or 0) for c in camp_rows) if live_has else None
        l_dir = sum(int(c["live_dir_orders"] or 0) for c in camp_rows) if live_has else None
        l_attr = sum(float(c["live_attributed"] or 0) for c in camp_rows) if live_has else None
        l_ord = sum(int(c["live_orders"] or 0) for c in camp_rows) if live_has else None

        scene_buckets: dict[str, dict[str, Any]] = {}
        for c in camp_rows:
            sc = c["scene"]
            b = scene_buckets.setdefault(
                sc,
                {
                    "scene": sc,
                    "campaign_count": 0,
                    "active_count": 0,
                    "spend": 0.0,
                    "attributed_amount": 0.0,
                    "live_spend": 0.0,
                    "live_attributed": 0.0,
                },
            )
            b["campaign_count"] += 1
            if c["display_status"] == "start":
                b["active_count"] += 1
            b["spend"] += float(c["spend"] or 0)
            b["attributed_amount"] += float(c["attributed_amount"] or 0)
            b["live_spend"] += float(c["live_spend"] or 0)
            b["live_attributed"] += float(c["live_attributed"] or 0)
        scene_summary = []
        for b in scene_buckets.values():
            b["spend"] = _bq._round(b["spend"], 2)
            b["attributed_amount"] = _bq._round(b["attributed_amount"], 2)
            b["roi"] = _bq._round(_bq._safe_div(b["attributed_amount"], b["spend"]), 2)
            b["live_spend"] = _bq._round(b["live_spend"], 2)
            b["live_attributed"] = _bq._round(b["live_attributed"], 2)
            b["live_roi"] = _bq._round(_bq._safe_div(b["live_attributed"], b["live_spend"]), 2)
            scene_summary.append(b)
        scene_summary.sort(key=lambda x: (x["live_spend"] or 0, x["spend"] or 0), reverse=True)

        # Build per-item hourly campaign series for target_hourly_date
        mapped_cids = set(mapped.keys())
        item_hourly: list[dict[str, Any]] = []
        prev_ts: str | None = None
        prev_map: dict[str, dict[str, Any]] = {}
        for hour_label, ts in hourly_slots:
            snap_all = hourly_snap_data.get(ts, {})
            cur_map = {cid: snap_all[cid] for cid in mapped_cids if cid in snap_all}
            slot_cids = set(cur_map.keys()) | set(prev_map.keys())
            span_hours = (
                round((_bq._parse_iso_seconds(ts) - _bq._parse_iso_seconds(prev_ts)) / 3600, 2)
                if prev_ts
                else None
            )
            tot_c_sp = tot_c_imp = tot_c_clk = tot_c_cart = tot_c_col = tot_c_dir = tot_c_attr = tot_c_ord = 0.0
            tot_d_sp = tot_d_imp = tot_d_clk = tot_d_cart = tot_d_col = tot_d_dir = tot_d_attr = tot_d_ord = 0.0
            hr_budgets = hourly_budget_map.get(hour_label, {})
            tot_budget_vals: list[float] = []
            slot_camps: list[dict[str, Any]] = []
            for cid in slot_cids:
                cur = cur_map.get(cid)
                prv = prev_map.get(cid)
                b_val = hr_budgets.get(cid)
                if b_val is not None:
                    tot_budget_vals.append(b_val)
                c_sp = cur["spend"] if cur else 0.0
                c_imp = cur["impressions"] if cur else 0.0
                c_clk = cur["clicks"] if cur else 0.0
                c_cart = cur["carts"] if cur else 0.0
                c_col = cur["collects"] if cur else 0.0
                c_dir = cur["dir_orders"] if cur else 0.0
                c_attr = cur["attributed_amount"] if cur else 0.0
                c_ord = cur["attributed_orders"] if cur else 0.0

                p_sp = prv["spend"] if prv else 0.0
                p_imp = prv["impressions"] if prv else 0.0
                p_clk = prv["clicks"] if prv else 0.0
                p_cart = prv["carts"] if prv else 0.0
                p_col = prv["collects"] if prv else 0.0
                p_dir = prv["dir_orders"] if prv else 0.0
                p_attr = prv["attributed_amount"] if prv else 0.0
                p_ord = prv["attributed_orders"] if prv else 0.0

                d_sp = c_sp - p_sp
                d_imp = c_imp - p_imp
                d_clk = c_clk - p_clk
                d_cart = c_cart - p_cart
                d_col = c_col - p_col
                d_dir = c_dir - p_dir
                d_attr = c_attr - p_attr
                d_ord = c_ord - p_ord

                tot_c_sp += c_sp; tot_c_imp += c_imp; tot_c_clk += c_clk; tot_c_cart += c_cart
                tot_c_col += c_col; tot_c_dir += c_dir; tot_c_attr += c_attr; tot_c_ord += c_ord
                tot_d_sp += d_sp; tot_d_imp += d_imp; tot_d_clk += d_clk; tot_d_cart += d_cart
                tot_d_col += d_col; tot_d_dir += d_dir; tot_d_attr += d_attr; tot_d_ord += d_ord

                meta_src = cur or prv
                slot_camps.append(
                    {
                        "campaign_id": cid,
                        "title": meta_src["title"],
                        "scene": meta_src["scene"],
                        "day_budget": _bq._round(b_val, 2) if b_val is not None else None,
                        "cum_spend": _bq._round(c_sp, 2),
                        "cum_impressions": int(round(c_imp)),
                        "cum_clicks": int(round(c_clk)),
                        "cum_ctr": _bq._round(_bq._safe_div(c_clk, c_imp), 4) if c_imp > 0 else None,
                        "cum_cpc": _bq._round(_bq._safe_div(c_sp, c_clk), 2) if c_clk > 0 else None,
                        "cum_carts": int(round(c_cart)),
                        "cum_collects": int(round(c_col)),
                        "cum_dir_orders": int(round(c_dir)),
                        "cum_attributed": _bq._round(c_attr, 2),
                        "cum_orders": int(round(c_ord)),
                        "cum_roi": _bq._round(_bq._safe_div(c_attr, c_sp), 2) if c_sp > 0 else None,
                        "delta_spend": _bq._round(d_sp, 2),
                        "delta_impressions": int(round(d_imp)),
                        "delta_clicks": int(round(d_clk)),
                        "delta_ctr": _bq._round(_bq._safe_div(d_clk, d_imp), 4) if d_imp > 0 else None,
                        "delta_cpc": _bq._round(_bq._safe_div(d_sp, d_clk), 2) if d_clk > 0 else None,
                        "delta_carts": int(round(d_cart)),
                        "delta_collects": int(round(d_col)),
                        "delta_dir_orders": int(round(d_dir)),
                        "delta_attributed": _bq._round(d_attr, 2),
                        "delta_orders": int(round(d_ord)),
                        "delta_roi": _bq._round(_bq._safe_div(d_attr, d_sp), 2) if d_sp > 0 else None,
                    }
                )
            slot_camps.sort(key=lambda x: (x["delta_spend"] or 0, x["cum_spend"] or 0), reverse=True)
            slot_budget_sum = _bq._round(sum(tot_budget_vals), 2) if tot_budget_vals else None
            if slot_camps:
                item_hourly.append(
                    {
                        "hour": hour_label,
                        "window": f"{prev_ts[11:16]} → {ts[11:16]}" if prev_ts else f"00:00 → {ts[11:16]}",
                        "snapshot_at": ts,
                        "span_hours": span_hours,
                        "day_budget": slot_budget_sum,
                        "cumulative": {
                            "day_budget": slot_budget_sum,
                            "spend": _bq._round(tot_c_sp, 2),
                            "impressions": int(round(tot_c_imp)),
                            "clicks": int(round(tot_c_clk)),
                            "ctr": _bq._round(_bq._safe_div(tot_c_clk, tot_c_imp), 4) if tot_c_imp > 0 else None,
                            "cpc": _bq._round(_bq._safe_div(tot_c_sp, tot_c_clk), 2) if tot_c_clk > 0 else None,
                            "carts": int(round(tot_c_cart)),
                            "collects": int(round(tot_c_col)),
                            "dir_orders": int(round(tot_c_dir)),
                            "attributed_amount": _bq._round(tot_c_attr, 2),
                            "attributed_orders": int(round(tot_c_ord)),
                            "roi": _bq._round(_bq._safe_div(tot_c_attr, tot_c_sp), 2) if tot_c_sp > 0 else None,
                        },
                        "delta": {
                            "day_budget": slot_budget_sum,
                            "spend": _bq._round(tot_d_sp, 2),
                            "impressions": int(round(tot_d_imp)),
                            "clicks": int(round(tot_d_clk)),
                            "ctr": _bq._round(_bq._safe_div(tot_d_clk, tot_d_imp), 4) if tot_d_imp > 0 else None,
                            "cpc": _bq._round(_bq._safe_div(tot_d_sp, tot_d_clk), 2) if tot_d_clk > 0 else None,
                            "carts": int(round(tot_d_cart)),
                            "collects": int(round(tot_d_col)),
                            "dir_orders": int(round(tot_d_dir)),
                            "attributed_amount": _bq._round(tot_d_attr, 2),
                            "attributed_orders": int(round(tot_d_ord)),
                            "roi": _bq._round(_bq._safe_div(tot_d_attr, tot_d_sp), 2) if tot_d_sp > 0 else None,
                        },
                        "campaigns": slot_camps,
                    }
                )
            prev_ts = ts
            prev_map = cur_map

        items_out.append(
            {
                "item_id": iid,
                "alias": w.get("alias") or "",
                "title": w.get("title") or iid,
                "pict_url": w.get("pict_url") or "",
                "qn_state": w.get("qn_state"),
                "added_at": w.get("added_at"),
                "summary": {
                    "campaign_count": len(camp_rows),
                    "active_campaign_count": sum(1 for c in camp_rows if c["display_status"] == "start"),
                    "spend": _bq._round(h_spend, 2),
                    "impressions": h_imp,
                    "clicks": h_clk,
                    "ctr": _bq._round(_bq._safe_div(h_clk, h_imp), 4),
                    "cpc": _bq._round(_bq._safe_div(h_spend, h_clk), 2),
                    "carts": h_carts,
                    "collects": h_cols,
                    "dir_orders": h_dir,
                    "attributed_amount": _bq._round(h_attr, 2),
                    "attributed_orders": h_ord,
                    "roi": _bq._round(_bq._safe_div(h_attr, h_spend), 2),
                    "live_spend": _bq._round(l_spend, 2),
                    "live_impressions": l_imp,
                    "live_clicks": l_clk,
                    "live_ctr": _bq._round(_bq._safe_div(l_clk, l_imp), 4),
                    "live_cpc": _bq._round(_bq._safe_div(l_spend, l_clk), 2),
                    "live_carts": l_carts,
                    "live_collects": l_cols,
                    "live_dir_orders": l_dir,
                    "live_attributed": _bq._round(l_attr, 2),
                    "live_orders": l_ord,
                    "live_roi": _bq._round(_bq._safe_div(l_attr, l_spend), 2),
                },
                "scenes": scene_summary,
                "campaigns": camp_rows,
                "hourly": item_hourly,
            }
        )

    return {
        "shop": active_shop,
        "period": {"start_date": s, "end_date": e},
        "latest_live_observed_at": latest_live_scope,
        "available_daily_dates": avail_daily_dates,
        "hourly_date": target_hourly_date,
        "available_hourly_dates": avail_hourly_dates,
        "watched_count": len(items_out),
        "items": items_out,
        "warnings": [
            "商品与计划归属优先取自万相台推广单元映射（alimama.promo_units），全站推广在未同步单元时按计划名中商品 ID 前缀补充匹配。",
            "上方投放总览支持「盘中实时快照」与「历史区间汇总」切换；下方小时粒度明细按整点展示所属计划的当日累计或小时增量（缺失整点不填 0）。",
        ],
    }
