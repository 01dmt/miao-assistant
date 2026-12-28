#!/usr/bin/env python3
"""Read-only semantic & full-data query layer for the local shop SQLite database.

Designed to be shared by both the local dashboard server and future Agent/MCP tools.
Uses only Python's standard library.
"""
from __future__ import annotations

from datetime import date, timedelta
import json
from pathlib import Path
import sqlite3
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_DB = ROOT / "data" / "shop_data.sqlite3"
ALIMAMA_FIELDS_PATH = ROOT / "tb" / "platforms" / "alimama" / "fields.json"

# Common SYCM & Alimama Chinese field labels (supplementing fields.json & metric_dictionary)
BUILTIN_METRIC_LABELS: dict[str, tuple[str, str]] = {
    # SYCM shop & item
    "payAmt": ("支付金额", "amt"),
    "netPaymentAmount": ("净支付金额", "amt"),
    "payByrCnt": ("支付买家数", "int"),
    "payOldByrCnt": ("支付老买家数", "int"),
    "newPayByrCnt": ("支付新买家数", "int"),
    "payItmCnt": ("支付件数", "int"),
    "payOrdCnt": ("支付子订单数", "int"),
    "payPct": ("客单价", "amt"),
    "payRate": ("支付转化率", "pct"),
    "uv": ("访客数", "int"),
    "pv": ("浏览量", "int"),
    "itmUv": ("商品访客数", "int"),
    "itmPv": ("商品浏览量", "int"),
    "miniDetailUv": ("微详情访客数", "int"),
    "uvAvgValue": ("UV 价值", "amt"),
    "cartCnt": ("加购件数", "int"),
    "cartItemCnt": ("加购件数", "int"),
    "cartByrCnt": ("加购人数", "int"),
    "itemCartCnt": ("商品加购件数", "int"),
    "itemCartByrCnt": ("商品加购人数", "int"),
    "cltItmCnt": ("收藏件数", "int"),
    "itemCltByrCnt": ("商品收藏人数", "int"),
    "visitCartRate": ("访问加购率", "pct"),
    "visitCltRate": ("访问收藏率", "pct"),
    "crtAmt": ("下单金额", "amt"),
    "crtByrCnt": ("下单买家数", "int"),
    "crtItmQty": ("下单件数", "int"),
    "crtRate": ("下单转化率", "pct"),
    "sucRefundAmt": ("成功退款金额", "amt"),
    "rfdSucAmt": ("成功退款金额", "amt"),
    "rfdSucGoodsAmt": ("商品成功退款额", "amt"),
    "sucRefundRate": ("退款率", "pct"),
    "ordRfdRate": ("订单退款率", "pct"),
    "payAmtRfdRate": ("支付金额退款率", "pct"),
    "stayTime": ("平均停留时长(s)", "num"),
    "stayTimeAvg": ("平均停留时长(s)", "num"),
    "itmStayTime": ("商品停留时长(s)", "num"),
    "itmBounceRate": ("商品跳出率", "pct"),
    "seGuideUv": ("搜索引导访客", "int"),
    "seGuidePayByrCnt": ("搜索引导买家", "int"),
    "seGuidePayRate": ("搜索引导转化率", "pct"),
    "taoSeUv": ("淘内搜索访客", "int"),
    "taoRecUv": ("淘内推荐访客", "int"),
    "p4pExpendAmt": ("直通车花费", "amt"),
    "zzExpendAmt": ("引力魔方花费", "amt"),
    "tkExpendAmt": ("淘宝客花费", "amt"),
    "admCostFamtQzt": ("全站推广花费", "amt"),
    "feedCharge": ("信息流花费", "amt"),
    "livePayAmt": ("直播支付金额", "amt"),
    "olderPayAmt": ("老客支付金额", "amt"),
    "rePurchasePayAmount": ("复购支付金额", "amt"),
    "visitedItemCnt": ("被访问商品数", "int"),
    "paidItemCnt": ("有支付商品数", "int"),
    "payAmtRatio": ("支付金额占比", "pct"),
    "mtdPayAmt": ("月累计支付额", "amt"),
    "mtdPayItmCnt": ("月累计支付件数", "int"),
    "ytdPayAmt": ("年累计支付额", "amt"),
    # SYCM refund / sales summaries
    "itemCaseCrtCnt": ("退款申请笔数", "int"),
    "itemCaseEndSucAmt": ("成功退款金额", "amt"),
    "itemCaseEndSucCnt": ("成功退款笔数", "int"),
    "itemCaseEndSucRate": ("退款成功率", "pct"),
    "itemOrdPayCnt1d": ("当日支付订单数", "int"),
    "itemPayAmt1d": ("当日支付金额", "amt"),
    "itemSlrResCnt": ("商家响应笔数", "int"),
    "shopPayAmt1d": ("店铺支付金额", "amt"),
    "shopPayItmCnt1d": ("店铺支付件数", "int"),
    "shopPayUsrCnt1d": ("店铺支付人数", "int"),
    "servPayAmt1d": ("客服询单支付额", "amt"),
    "servPayItmCnt1d": ("客服询单支付件数", "int"),
    "servPayUsrCnt1d": ("客服询单支付人数", "int"),
    "silentPayAmt1d": ("静默支付金额", "amt"),
    "silentPayItmCnt1d": ("静默支付件数", "int"),
    "silentPayUsrCnt1d": ("静默支付人数", "int"),
    # Alimama charge summary & extra
    "totalCharge": ("账户总花费", "amt"),
    "searchCharge": ("搜索推广花费", "amt"),
    "displayCharge": ("展示推广花费", "amt"),
    "siteSceneCharge": ("全站推广花费", "amt"),
    "onebpSiteCharge": ("全站(OneBP)花费", "amt"),
    "contentSceneCharge": ("内容推广花费", "amt"),
    "crowdSceneCharge": ("人群推广花费", "amt"),
    "itemSceneCharge": ("商品推广花费", "amt"),
    "shopSceneCharge": ("店铺推广花费", "amt"),
    "activitySceneCharge": ("活动推广花费", "amt"),
    "agencySceneCharge": ("代理推广花费", "amt"),
    "inshopUv": ("进店访客数", "int"),
    "inshopPotentialUv": ("引导潜客数", "int"),
    "newAlipayInshopUv": ("成交新客数", "int"),
    "itemColInshopNum": ("宝贝收藏数", "int"),
    "shopColDirNum": ("店铺收藏数", "int"),
    "cartDirNum": ("直接加购数", "int"),
    "cartIndirNum": ("间接加购数", "int"),
    "alipayDirAmt": ("直接成交金额", "amt"),
    "alipayIndirAmt": ("间接成交金额", "amt"),
    "alipayIndirNum": ("间接成交笔数", "int"),
}


def connect_ro(db_path: Path | str = DEFAULT_DB) -> sqlite3.Connection:
    """Open SQLite database in read-only mode."""
    path = Path(db_path).expanduser().resolve()
    if not path.is_file():
        raise FileNotFoundError(f"数据库不存在：{path}")
    conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    return conn


def load_metric_catalog(conn: sqlite3.Connection) -> dict[str, dict[str, str]]:
    """Merge builtin labels, alimama fields.json, and DB metric_dictionary."""
    catalog: dict[str, dict[str, str]] = {
        k: {"label": v[0], "fmt": v[1], "unit": ""} for k, v in BUILTIN_METRIC_LABELS.items()
    }
    if ALIMAMA_FIELDS_PATH.is_file():
        try:
            raw = json.loads(ALIMAMA_FIELDS_PATH.read_text(encoding="utf-8"))
            for k, info in raw.items():
                if k.startswith("_") or not isinstance(info, dict):
                    continue
                if info.get("cn"):
                    catalog[k] = {
                        "label": str(info["cn"]),
                        "fmt": str(info.get("fmt") or "num"),
                        "unit": "",
                    }
        except (OSError, ValueError):
            pass
    try:
        for r in conn.execute("SELECT metric_code, name, unit FROM metric_dictionary"):
            unit = r["unit"] or ""
            fmt = "amt" if "元" in unit else ("pct" if "比例" in unit or "%" in unit else "int")
            catalog[r["metric_code"]] = {"label": r["name"], "fmt": fmt, "unit": unit}
    except sqlite3.OperationalError:
        pass
    return catalog


def _safe_div(num: float | None, den: float | None) -> float | None:
    if num is None or den is None or den == 0:
        return None
    return num / den


def _round(val: float | None, digits: int = 2) -> float | None:
    return None if val is None else round(val, digits)


def _default_shop(conn: sqlite3.Connection, shop: str | None) -> str:
    if shop:
        return shop
    row = conn.execute("SELECT shop FROM warehouse_batch LIMIT 1").fetchone()
    if row:
        return row["shop"]
    row = conn.execute("SELECT shop_name FROM live_item_batch LIMIT 1").fetchone()
    return row["shop_name"] if row else ""


def _date_bounds(conn: sqlite3.Connection, shop: str) -> tuple[str | None, str | None]:
    row = conn.execute(
        """
        SELECT MIN(report_date) AS min_d, MAX(report_date) AS max_d
        FROM warehouse_batch
        WHERE shop = ? AND dataset IN ('sycm.daily_shop', 'alimama.daily_charge') AND row_count > 0
        """,
        (shop,),
    ).fetchone()
    if row and row["min_d"] and row["max_d"]:
        return row["min_d"], row["max_d"]
    row = conn.execute(
        "SELECT MIN(report_date) AS min_d, MAX(report_date) AS max_d FROM warehouse_batch WHERE shop = ? AND row_count > 0",
        (shop,),
    ).fetchone()
    return (row["min_d"], row["max_d"]) if row else (None, None)


def get_meta(conn: sqlite3.Connection, shop: str | None = None) -> dict[str, Any]:
    shops = [r["shop"] for r in conn.execute("SELECT DISTINCT shop FROM warehouse_batch ORDER BY shop")]
    for r in conn.execute("SELECT DISTINCT shop_name FROM live_item_batch ORDER BY shop_name"):
        if r["shop_name"] not in shops:
            shops.append(r["shop_name"])
    active_shop = _default_shop(conn, shop)
    min_d, max_d = _date_bounds(conn, active_shop)

    datasets = []
    for r in conn.execute("SELECT * FROM warehouse_coverage ORDER BY dataset"):
        datasets.append(dict(r))

    latest_observed = conn.execute(
        "SELECT MAX(observed_at) AS ts FROM warehouse_batch WHERE shop = ?", (active_shop,)
    ).fetchone()["ts"]
    latest_live = conn.execute(
        "SELECT MAX(snapshot_at) AS ts FROM live_item_batch WHERE shop_name = ?", (active_shop,)
    ).fetchone()["ts"]

    return {
        "shops": shops,
        "active_shop": active_shop,
        "history_range": {"min_date": min_d, "max_date": max_d},
        "latest_observed_at": max([x for x in (latest_observed, latest_live) if x], default=None),
        "datasets": datasets,
        "metric_catalog": load_metric_catalog(conn),
    }


def _period_summary(
    conn: sqlite3.Connection, shop: str, start_date: str, end_date: str
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    rows = conn.execute(
        """
        WITH shop_d AS (
          SELECT report_date,
                 MAX(CASE WHEN metric = 'payAmt' THEN value END) AS revenue,
                 MAX(CASE WHEN metric = 'netPaymentAmount' THEN value END) AS net_revenue,
                 MAX(CASE WHEN metric = 'uv' THEN value END) AS uv,
                 MAX(CASE WHEN metric = 'pv' THEN value END) AS pv,
                 MAX(CASE WHEN metric = 'payByrCnt' THEN value END) AS buyers,
                 MAX(CASE WHEN metric = 'payOrdCnt' THEN value END) AS orders,
                 MAX(CASE WHEN metric = 'payItmCnt' THEN value END) AS units,
                 MAX(CASE WHEN metric = 'payRate' THEN value END) AS pay_rate,
                 MAX(CASE WHEN metric = 'payPct' THEN value END) AS pay_pct,
                 MAX(CASE WHEN metric = 'sucRefundAmt' THEN value END) AS refund_amt,
                 MAX(CASE WHEN metric = 'rfdSucAmt' THEN value END) AS rfd_suc_amt,
                 MAX(CASE WHEN metric = 'sucRefundRate' THEN value END) AS refund_rate
          FROM warehouse_values
          WHERE shop = ? AND dataset = 'sycm.daily_shop' AND report_date BETWEEN ? AND ?
          GROUP BY report_date
        ), ad_d AS (
          SELECT report_date,
                 MAX(CASE WHEN metric = 'totalCharge' THEN value END) AS ad_spend,
                 MAX(CASE WHEN metric = 'searchCharge' THEN value END) AS search_spend,
                 MAX(CASE WHEN metric = 'displayCharge' THEN value END) AS display_spend,
                 MAX(CASE WHEN metric = 'siteSceneCharge' THEN value END) AS site_spend,
                 MAX(CASE WHEN metric = 'contentSceneCharge' THEN value END) AS content_spend
          FROM warehouse_values
          WHERE shop = ? AND dataset = 'alimama.daily_charge' AND report_date BETWEEN ? AND ?
          GROUP BY report_date
        ), dates AS (
          SELECT report_date FROM shop_d
          UNION
          SELECT report_date FROM ad_d
        )
        SELECT d.report_date,
               s.revenue, s.net_revenue, s.uv, s.pv, s.buyers, s.orders, s.units,
               s.pay_rate, s.pay_pct,
               COALESCE(s.refund_amt, s.rfd_suc_amt) AS refund_amt,
               s.refund_rate,
               a.ad_spend, a.search_spend, a.display_spend, a.site_spend, a.content_spend
        FROM dates d
        LEFT JOIN shop_d s USING (report_date)
        LEFT JOIN ad_d a USING (report_date)
        ORDER BY d.report_date
        """,
        (shop, start_date, end_date, shop, start_date, end_date),
    ).fetchall()

    daily = []
    tot_rev = tot_spend = tot_uv = tot_buyers = tot_orders = tot_units = tot_refund = 0.0
    has_rev = has_spend = has_refund = False
    for r in rows:
        rev = r["revenue"]
        spend = r["ad_spend"]
        ref = r["refund_amt"]
        if rev is not None:
            tot_rev += rev
            has_rev = True
        if spend is not None:
            tot_spend += spend
            has_spend = True
        if ref is not None:
            tot_refund += ref
            has_refund = True
        tot_uv += r["uv"] or 0
        tot_buyers += r["buyers"] or 0
        tot_orders += r["orders"] or 0
        tot_units += r["units"] or 0
        daily.append(
            {
                "report_date": r["report_date"],
                "revenue": _round(rev, 2),
                "net_revenue": _round(r["net_revenue"], 2),
                "ad_spend": _round(spend, 2),
                "roas": _round(_safe_div(rev, spend), 2),
                "ad_ratio": _round(_safe_div(spend, rev), 4),
                "uv": r["uv"],
                "pv": r["pv"],
                "buyers": r["buyers"],
                "orders": r["orders"],
                "units": r["units"],
                "pay_rate": _round(r["pay_rate"], 4),
                "pay_pct": _round(r["pay_pct"], 2),
                "refund_amt": _round(ref, 2),
                "refund_rate": _round(r["refund_rate"], 4),
                "search_spend": _round(r["search_spend"], 2),
                "display_spend": _round(r["display_spend"], 2),
                "site_spend": _round(r["site_spend"], 2),
                "content_spend": _round(r["content_spend"], 2),
            }
        )

    summary = {
        "days": len(daily),
        "revenue": _round(tot_rev, 2) if has_rev else None,
        "ad_spend": _round(tot_spend, 2) if has_spend else None,
        "roas": _round(_safe_div(tot_rev, tot_spend), 2) if (has_rev and has_spend) else None,
        "ad_ratio": _round(_safe_div(tot_spend, tot_rev), 4) if (has_rev and has_spend) else None,
        "uv_sum": int(tot_uv) if daily else None,
        "buyers_sum": int(tot_buyers) if daily else None,
        "orders": int(tot_orders) if daily else None,
        "units": int(tot_units) if daily else None,
        "avg_order_value": _round(_safe_div(tot_rev, tot_orders), 2) if (has_rev and tot_orders) else None,
        "refund_amt": _round(tot_refund, 2) if has_refund else None,
        "refund_ratio": _round(_safe_div(tot_refund, tot_rev), 4) if (has_rev and has_refund) else None,
    }
    return daily, summary


def get_overview(
    conn: sqlite3.Connection,
    shop: str | None = None,
    start_date: str | None = None,
    end_date: str | None = None,
) -> dict[str, Any]:
    active_shop = _default_shop(conn, shop)
    min_d, max_d = _date_bounds(conn, active_shop)
    s = start_date or min_d or ""
    e = end_date or max_d or ""
    daily, summary = _period_summary(conn, active_shop, s, e) if (s and e) else ([], {})

    # Previous period comparison (same length immediately before start_date)
    prev_summary = None
    prev_period = None
    if s and e:
        d1, d2 = date.fromisoformat(s), date.fromisoformat(e)
        span = (d2 - d1).days + 1
        p_end = d1 - timedelta(days=1)
        p_start = p_end - timedelta(days=span - 1)
        prev_daily, prev_sum = _period_summary(conn, active_shop, p_start.isoformat(), p_end.isoformat())
        if prev_daily:
            prev_summary = prev_sum
            prev_period = {"start_date": p_start.isoformat(), "end_date": p_end.isoformat(), "days": len(prev_daily)}

    # Channel breakdown from alimama.daily_charge
    channel_rows = conn.execute(
        """
        SELECT metric, ROUND(SUM(value), 2) AS spend
        FROM warehouse_values
        WHERE shop = ? AND dataset = 'alimama.daily_charge'
          AND report_date BETWEEN ? AND ?
          AND metric != 'totalCharge'
        GROUP BY metric
        HAVING SUM(value) > 0
        ORDER BY spend DESC
        """,
        (active_shop, s, e),
    ).fetchall()
    catalog = load_metric_catalog(conn)
    channels = [
        {
            "metric": r["metric"],
            "label": catalog.get(r["metric"], {}).get("label", r["metric"]),
            "spend": r["spend"],
        }
        for r in channel_rows
    ]

    # Top categories (note: parent/child coexist, returned as-is with warning)
    cat_rows = conn.execute(
        """
        SELECT entity_id AS category_id, MAX(title) AS title,
               ROUND(SUM(CASE WHEN metric = 'payAmt' THEN value ELSE 0 END), 2) AS revenue,
               SUM(CASE WHEN metric = 'payItmCnt' THEN value ELSE 0 END) AS units,
               SUM(CASE WHEN metric = 'itmUv' THEN value ELSE 0 END) AS uv
        FROM warehouse_values
        WHERE shop = ? AND dataset = 'sycm.daily_categories' AND report_date BETWEEN ? AND ?
        GROUP BY entity_id
        ORDER BY revenue DESC
        LIMIT 20
        """,
        (active_shop, s, e),
    ).fetchall()

    return {
        "shop": active_shop,
        "period": {"start_date": s, "end_date": e},
        "summary": summary,
        "previous_period": prev_period,
        "previous_summary": prev_summary,
        "daily": daily,
        "channels": channels,
        "categories": [dict(r) for r in cat_rows],
        "warnings": [
            "综合 ROAS = 生意参谋全店支付额 ÷ 万相台账户总花费，为跨平台经营指标，不等同于万相台 15 天归因 ROI。",
            "多日访客数/买家数为日度加总（未跨日去重），品类排行父子类目并存不可跨层级加总。",
        ],
    }


def get_live_overview(conn: sqlite3.Connection, shop: str | None = None) -> dict[str, Any]:
    active_shop = _default_shop(conn, shop)

    # 1. Latest sycm.live_shop
    sycm_batch = conn.execute(
        """
        SELECT report_date, scope, observed_at, status, note
        FROM warehouse_batch
        WHERE shop = ? AND dataset = 'sycm.live_shop'
        ORDER BY report_date DESC, observed_at DESC LIMIT 1
        """,
        (active_shop,),
    ).fetchone()
    sycm_live: dict[str, Any] = {"available": False}
    if sycm_batch:
        metrics = {
            r["metric"]: r["value"]
            for r in conn.execute(
                """
                SELECT metric, value FROM warehouse_metric
                WHERE shop = ? AND dataset = 'sycm.live_shop' AND report_date = ? AND scope = ?
                """,
                (active_shop, sycm_batch["report_date"], sycm_batch["scope"]),
            )
        }
        sycm_live = {
            "available": True,
            "report_date": sycm_batch["report_date"],
            "observed_at": sycm_batch["observed_at"],
            "status": sycm_batch["status"],
            "metrics": metrics,
        }

    # 2. Latest alimama.live_total
    ad_total_batch = conn.execute(
        """
        SELECT report_date, scope, observed_at, status
        FROM warehouse_batch
        WHERE shop = ? AND dataset = 'alimama.live_total'
        ORDER BY report_date DESC, observed_at DESC LIMIT 1
        """,
        (active_shop,),
    ).fetchone()
    ad_live_total: dict[str, Any] = {"available": False}
    if ad_total_batch:
        metrics = {
            r["metric"]: r["value"]
            for r in conn.execute(
                """
                SELECT metric, value FROM warehouse_metric
                WHERE shop = ? AND dataset = 'alimama.live_total' AND report_date = ? AND scope = ?
                """,
                (active_shop, ad_total_batch["report_date"], ad_total_batch["scope"]),
            )
        }
        ad_live_total = {
            "available": True,
            "report_date": ad_total_batch["report_date"],
            "observed_at": ad_total_batch["observed_at"],
            "metrics": metrics,
        }

    # 3. Latest alimama.live_hours
    hours_batch = conn.execute(
        """
        SELECT report_date, scope, observed_at
        FROM warehouse_batch
        WHERE shop = ? AND dataset = 'alimama.live_hours'
        ORDER BY report_date DESC, observed_at DESC LIMIT 1
        """,
        (active_shop,),
    ).fetchone()
    ad_hours = []
    if hours_batch:
        h_rows = conn.execute(
            """
            SELECT r.entity_id AS hour, r.title,
                   MAX(CASE WHEN m.metric = 'charge' THEN m.value END) AS spend,
                   MAX(CASE WHEN m.metric = 'adPv' THEN m.value END) AS impressions,
                   MAX(CASE WHEN m.metric = 'click' THEN m.value END) AS clicks,
                   MAX(CASE WHEN m.metric = 'alipayInshopAmt' THEN m.value END) AS attributed_amount,
                   MAX(CASE WHEN m.metric = 'roi' THEN m.value END) AS roi
            FROM warehouse_row r
            LEFT JOIN warehouse_metric m USING (shop, dataset, report_date, scope, entity_id)
            WHERE r.shop = ? AND r.dataset = 'alimama.live_hours' AND r.report_date = ? AND r.scope = ?
            GROUP BY r.entity_id, r.title
            ORDER BY CAST(r.entity_id AS INTEGER), r.entity_id
            """,
            (active_shop, hours_batch["report_date"], hours_batch["scope"]),
        ).fetchall()
        ad_hours = [dict(r) for r in h_rows]

    # 4. Latest alimama.live_campaigns + latest campaign_status
    camp_rows = conn.execute(
        """
        WITH status_latest AS (
          SELECT e.entity_id AS campaign_id,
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
        )
        SELECT l.report_date, l.observed_at, l.campaign_id, l.title, l.scene,
               l.spend, l.impressions, l.clicks, l.attributed_amount,
               s.display_status, s.day_budget, s.status_observed_at
        FROM latest_ad_campaign_live l
        LEFT JOIN status_latest s USING (campaign_id)
        WHERE l.shop = ?
        ORDER BY COALESCE(l.spend, 0) DESC, l.title
        """,
        (active_shop, active_shop, active_shop),
    ).fetchall()
    live_campaigns = []
    for r in camp_rows:
        d = dict(r)
        d["ctr"] = _round(_safe_div(d["clicks"], d["impressions"]), 4)
        d["cpc"] = _round(_safe_div(d["spend"], d["clicks"]), 2)
        d["roi"] = _round(_safe_div(d["attributed_amount"], d["spend"]), 2)
        live_campaigns.append(d)

    # 5. Latest live_item_snapshot
    live_item_batch = conn.execute(
        """
        SELECT snapshot_at, fetched_at, report_date, declared_count, row_count
        FROM live_item_batch
        WHERE shop_name = ?
        ORDER BY snapshot_at DESC LIMIT 1
        """,
        (active_shop,),
    ).fetchone()
    live_items = []
    live_items_meta = None
    if live_item_batch:
        live_items_meta = dict(live_item_batch)
        rows = conn.execute(
            """
            SELECT s.position, s.item_id, s.title,
                   c.state AS qn_state, c.price AS qn_price, c.stock AS qn_stock,
                   s.itmUv, s.itmPv, s.payAmt, s.payByrCnt, s.payItmCnt, s.payRate,
                   s.payPct, s.itemCartCnt, s.itemCartByrCnt, s.itemCltByrCnt,
                   s.visitCartRate, s.visitCltRate, s.taoSeUv, s.taoRecUv
            FROM live_item_snapshot s
            LEFT JOIN latest_qn_catalog c ON c.shop = s.shop_name AND c.item_id = s.item_id
            WHERE s.shop_name = ? AND s.snapshot_at = ?
            ORDER BY s.position
            """,
            (active_shop, live_item_batch["snapshot_at"]),
        ).fetchall()
        live_items = [dict(r) for r in rows]

    return {
        "shop": active_shop,
        "sycm_live_shop": sycm_live,
        "alimama_live_total": ad_live_total,
        "alimama_live_hours": {
            "observed_at": hours_batch["observed_at"] if hours_batch else None,
            "report_date": hours_batch["report_date"] if hours_batch else None,
            "rows": ad_hours,
        },
        "alimama_live_campaigns": {
            "observed_at": live_campaigns[0]["observed_at"] if live_campaigns else None,
            "rows": live_campaigns,
        },
        "sycm_live_items": {
            "meta": live_items_meta,
            "rows": live_items,
        },
        "warnings": [
            "各模块为独立盘中快照，采集时点不同，禁止跨快照或跨平台直接相加。",
            "生意参谋商品实时榜仅返回有上榜数据的商品，未上榜不等于 0；榜内汇总不等于全店大盘。",
        ],
    }


def get_products(
    conn: sqlite3.Connection,
    shop: str | None = None,
    start_date: str | None = None,
    end_date: str | None = None,
) -> dict[str, Any]:
    active_shop = _default_shop(conn, shop)
    min_d, max_d = _date_bounds(conn, active_shop)
    s = start_date or min_d or ""
    e = end_date or max_d or ""

    rows = conn.execute(
        """
        WITH catalog AS (
          SELECT item_id, title, state, price, stock, sales_30d, observed_at
          FROM latest_qn_catalog WHERE shop = ?
        ), sales AS (
          SELECT entity_id AS item_id, MAX(title) AS title,
                 COUNT(DISTINCT report_date) AS active_days,
                 SUM(CASE WHEN metric = 'payAmt' THEN value ELSE 0 END) AS revenue,
                 SUM(CASE WHEN metric = 'payItmCnt' THEN value ELSE 0 END) AS units,
                 SUM(CASE WHEN metric = 'itmUv' THEN value ELSE 0 END) AS uv,
                 SUM(CASE WHEN metric = 'payByrCnt' THEN value ELSE 0 END) AS buyers,
                 SUM(CASE WHEN metric = 'itemCartCnt' THEN value ELSE 0 END) AS cart_cnt
          FROM warehouse_values
          WHERE shop = ? AND dataset = 'sycm.daily_items' AND report_date BETWEEN ? AND ?
          GROUP BY entity_id
        ), ads AS (
          SELECT CASE WHEN instr(entity_id, ':') > 0
                      THEN substr(entity_id, instr(entity_id, ':') + 1)
                      ELSE entity_id END AS item_id,
                 MAX(title) AS title,
                 SUM(CASE WHEN metric = 'charge' THEN value ELSE 0 END) AS ad_spend,
                 SUM(CASE WHEN metric = 'alipayInshopAmt' THEN value ELSE 0 END) AS ad_revenue,
                 SUM(CASE WHEN metric = 'click' THEN value ELSE 0 END) AS ad_clicks,
                 SUM(CASE WHEN metric = 'adPv' THEN value ELSE 0 END) AS ad_impressions
          FROM warehouse_values
          WHERE shop = ? AND dataset = 'alimama.daily_items' AND report_date BETWEEN ? AND ?
          GROUP BY 1
        ), refunds AS (
          SELECT entity_id AS item_id,
                 SUM(CASE WHEN metric = 'itemCaseEndSucAmt' THEN value ELSE 0 END) AS refund_amt,
                 SUM(CASE WHEN metric = 'itemCaseEndSucCnt' THEN value ELSE 0 END) AS refund_cnt
          FROM warehouse_values
          WHERE shop = ? AND dataset = 'sycm.daily_refund_items' AND report_date BETWEEN ? AND ?
          GROUP BY entity_id
        ), live AS (
          SELECT item_id, snapshot_at, itmUv AS live_uv, payAmt AS live_revenue, payItmCnt AS live_units
          FROM live_item_snapshot
          WHERE shop_name = ? AND snapshot_at = (
            SELECT MAX(snapshot_at) FROM live_item_batch WHERE shop_name = ?
          )
        ), all_ids AS (
          SELECT item_id FROM catalog
          UNION SELECT item_id FROM sales
          UNION SELECT item_id FROM ads
          UNION SELECT item_id FROM refunds
          UNION SELECT item_id FROM live
        )
        SELECT a.item_id,
               COALESCE(c.title, s.title, ad.title, a.item_id) AS title,
               COALESCE(c.state, '未在主档') AS state,
               c.price, c.stock, c.sales_30d,
               s.active_days, s.revenue, s.units, s.uv, s.buyers, s.cart_cnt,
               ad.ad_spend, ad.ad_revenue, ad.ad_clicks, ad.ad_impressions,
               r.refund_amt, r.refund_cnt,
               l.live_uv, l.live_revenue, l.live_units, l.snapshot_at AS live_snapshot_at
        FROM all_ids a
        LEFT JOIN catalog c USING (item_id)
        LEFT JOIN sales s USING (item_id)
        LEFT JOIN ads ad USING (item_id)
        LEFT JOIN refunds r USING (item_id)
        LEFT JOIN live l USING (item_id)
        ORDER BY COALESCE(s.revenue, 0) DESC, COALESCE(ad.ad_spend, 0) DESC, a.item_id
        """,
        (active_shop, active_shop, s, e, active_shop, s, e, active_shop, s, e, active_shop, active_shop),
    ).fetchall()

    items = []
    for r in rows:
        d = dict(r)
        d["revenue"] = _round(d["revenue"], 2)
        d["ad_spend"] = _round(d["ad_spend"], 2)
        d["ad_revenue"] = _round(d["ad_revenue"], 2)
        d["refund_amt"] = _round(d["refund_amt"], 2)
        d["ad_roi"] = _round(_safe_div(d["ad_revenue"], d["ad_spend"]), 2)
        d["total_roas"] = _round(_safe_div(d["revenue"], d["ad_spend"]), 2)
        d["refund_share"] = _round(_safe_div(d["refund_amt"], d["revenue"]), 4)
        d["cvr_est"] = _round(_safe_div(d["buyers"], d["uv"]), 4)
        items.append(d)

    return {
        "shop": active_shop,
        "period": {"start_date": s, "end_date": e},
        "count": len(items),
        "rows": items,
    }


def get_product_detail(
    conn: sqlite3.Connection,
    item_id: str,
    shop: str | None = None,
    start_date: str | None = None,
    end_date: str | None = None,
) -> dict[str, Any]:
    active_shop = _default_shop(conn, shop)
    min_d, max_d = _date_bounds(conn, active_shop)
    s = start_date or min_d or ""
    e = end_date or max_d or ""

    daily = conn.execute(
        """
        WITH s_d AS (
          SELECT report_date,
                 MAX(CASE WHEN metric = 'payAmt' THEN value END) AS revenue,
                 MAX(CASE WHEN metric = 'payItmCnt' THEN value END) AS units,
                 MAX(CASE WHEN metric = 'itmUv' THEN value END) AS uv,
                 MAX(CASE WHEN metric = 'payByrCnt' THEN value END) AS buyers
          FROM warehouse_values
          WHERE shop = ? AND dataset = 'sycm.daily_items' AND entity_id = ? AND report_date BETWEEN ? AND ?
          GROUP BY report_date
        ), a_d AS (
          SELECT report_date,
                 SUM(CASE WHEN metric = 'charge' THEN value ELSE 0 END) AS ad_spend,
                 SUM(CASE WHEN metric = 'alipayInshopAmt' THEN value ELSE 0 END) AS ad_revenue,
                 SUM(CASE WHEN metric = 'click' THEN value ELSE 0 END) AS clicks
          FROM warehouse_values
          WHERE shop = ? AND dataset = 'alimama.daily_items'
            AND (entity_id = ? OR entity_id LIKE '%:' || ?)
            AND report_date BETWEEN ? AND ?
          GROUP BY report_date
        ), dates AS (
          SELECT report_date FROM s_d UNION SELECT report_date FROM a_d
        )
        SELECT d.report_date, s_d.revenue, s_d.units, s_d.uv, s_d.buyers,
               a_d.ad_spend, a_d.ad_revenue, a_d.clicks
        FROM dates d
        LEFT JOIN s_d USING (report_date)
        LEFT JOIN a_d USING (report_date)
        ORDER BY d.report_date
        """,
        (active_shop, item_id, s, e, active_shop, item_id, item_id, s, e),
    ).fetchall()

    skus = conn.execute(
        """
        SELECT entity_id AS sku_id, title, attrs, observed_at
        FROM warehouse_entities
        WHERE shop = ? AND dataset = 'qn.sku_catalog'
          AND json_extract(attrs, '$.item_id') = ?
        ORDER BY entity_id
        """,
        (active_shop, item_id),
    ).fetchall()

    units = conn.execute(
        """
        SELECT entity_id, title, attrs, observed_at
        FROM warehouse_entities
        WHERE shop = ? AND dataset = 'alimama.promo_units'
          AND (json_extract(attrs, '$.itemId') = ? OR entity_id LIKE '%:' || ?)
        ORDER BY entity_id
        """,
        (active_shop, item_id, item_id),
    ).fetchall()

    return {
        "shop": active_shop,
        "item_id": item_id,
        "period": {"start_date": s, "end_date": e},
        "daily": [dict(r) for r in daily],
        "skus": [{**dict(r), "attrs": json.loads(r["attrs"])} for r in skus],
        "promo_units": [{**dict(r), "attrs": json.loads(r["attrs"])} for r in units],
    }


def get_campaigns(
    conn: sqlite3.Connection,
    shop: str | None = None,
    start_date: str | None = None,
    end_date: str | None = None,
) -> dict[str, Any]:
    active_shop = _default_shop(conn, shop)
    min_d, max_d = _date_bounds(conn, active_shop)
    s = start_date or min_d or ""
    e = end_date or max_d or ""

    rows = conn.execute(
        """
        WITH hist AS (
          SELECT entity_id AS campaign_id, MAX(title) AS title,
                 COUNT(DISTINCT report_date) AS active_days,
                 SUM(CASE WHEN metric = 'charge' THEN value ELSE 0 END) AS spend,
                 SUM(CASE WHEN metric = 'adPv' THEN value ELSE 0 END) AS impressions,
                 SUM(CASE WHEN metric = 'click' THEN value ELSE 0 END) AS clicks,
                 SUM(CASE WHEN metric = 'cartInshopNum' THEN value ELSE 0 END) AS carts,
                 SUM(CASE WHEN metric = 'alipayInshopAmt' THEN value ELSE 0 END) AS attributed_amount,
                 SUM(CASE WHEN metric = 'alipayInshopNum' THEN value ELSE 0 END) AS attributed_orders
          FROM warehouse_values
          WHERE shop = ? AND dataset = 'alimama.campaigns' AND report_date BETWEEN ? AND ?
          GROUP BY entity_id
        ), status_latest AS (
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
        ), live AS (
          SELECT campaign_id, title, scene, spend AS live_spend, attributed_amount AS live_attributed, observed_at AS live_observed_at
          FROM latest_ad_campaign_live WHERE shop = ?
        ), all_ids AS (
          SELECT campaign_id FROM hist
          UNION SELECT campaign_id FROM status_latest
          UNION SELECT campaign_id FROM live
        )
        SELECT a.campaign_id,
               COALESCE(h.title, st.title, l.title, a.campaign_id) AS title,
               COALESCE(st.scene, l.scene, '') AS scene,
               st.display_status, st.day_budget,
               h.active_days, h.spend, h.impressions, h.clicks, h.carts,
               h.attributed_amount, h.attributed_orders,
               l.live_spend, l.live_attributed, l.live_observed_at
        FROM all_ids a
        LEFT JOIN hist h USING (campaign_id)
        LEFT JOIN status_latest st USING (campaign_id)
        LEFT JOIN live l USING (campaign_id)
        ORDER BY COALESCE(h.spend, 0) DESC, COALESCE(l.live_spend, 0) DESC, a.campaign_id
        """,
        (active_shop, s, e, active_shop, active_shop, active_shop),
    ).fetchall()

    campaigns = []
    for r in rows:
        d = dict(r)
        d["spend"] = _round(d["spend"], 2)
        d["attributed_amount"] = _round(d["attributed_amount"], 2)
        d["live_spend"] = _round(d["live_spend"], 2)
        d["ctr"] = _round(_safe_div(d["clicks"], d["impressions"]), 4)
        d["cpc"] = _round(_safe_div(d["spend"], d["clicks"]), 2)
        d["cvr"] = _round(_safe_div(d["attributed_orders"], d["clicks"]), 4)
        d["roi"] = _round(_safe_div(d["attributed_amount"], d["spend"]), 2)
        campaigns.append(d)

    # Scene daily summary
    scene_rows = conn.execute(
        """
        SELECT scope AS scene,
               COUNT(DISTINCT report_date) AS days,
               ROUND(SUM(CASE WHEN metric = 'charge' THEN value ELSE 0 END), 2) AS spend,
               ROUND(SUM(CASE WHEN metric = 'alipayInshopAmt' THEN value ELSE 0 END), 2) AS attributed_amount,
               SUM(CASE WHEN metric = 'click' THEN value ELSE 0 END) AS clicks,
               SUM(CASE WHEN metric = 'adPv' THEN value ELSE 0 END) AS impressions
        FROM warehouse_values
        WHERE shop = ? AND dataset = 'alimama.daily_scenes' AND report_date BETWEEN ? AND ?
        GROUP BY scope
        ORDER BY spend DESC
        """,
        (active_shop, s, e),
    ).fetchall()
    scenes = []
    for r in scene_rows:
        d = dict(r)
        d["roi"] = _round(_safe_div(d["attributed_amount"], d["spend"]), 2)
        scenes.append(d)

    return {
        "shop": active_shop,
        "period": {"start_date": s, "end_date": e},
        "count": len(campaigns),
        "rows": campaigns,
        "scenes": scenes,
    }


def get_dataset_explorer(
    conn: sqlite3.Connection,
    dataset: str,
    shop: str | None = None,
    start_date: str | None = None,
    end_date: str | None = None,
    scope: str | None = None,
    search: str | None = None,
    limit: int = 200,
    offset: int = 0,
) -> dict[str, Any]:
    """Return full pivoted wide rows for ANY dataset in the database."""
    active_shop = _default_shop(conn, shop)
    catalog = load_metric_catalog(conn)
    meta_row = conn.execute("SELECT * FROM dataset_catalog WHERE dataset = ?", (dataset,)).fetchone()
    meta = dict(meta_row) if meta_row else {"dataset": dataset, "source": "", "grain": "", "boundary": ""}
    limit = max(1, min(int(limit), 2000))
    offset = max(0, int(offset))

    if dataset == "sycm.live_item_rank":
        return _explore_live_item_rank(conn, meta, catalog, active_shop, start_date, end_date, scope, search, limit, offset)

    # Available scopes for this dataset
    scopes = [
        r["scope"]
        for r in conn.execute(
            "SELECT DISTINCT scope FROM warehouse_batch WHERE shop = ? AND dataset = ? ORDER BY scope DESC",
            (active_shop, dataset),
        )
    ]

    where = ["r.shop = ?", "r.dataset = ?"]
    params: list[Any] = [active_shop, dataset]
    if start_date:
        where.append("r.report_date >= ?")
        params.append(start_date)
    if end_date:
        where.append("r.report_date <= ?")
        params.append(end_date)
    if scope:
        where.append("r.scope = ?")
        params.append(scope)
    if search:
        where.append("(r.entity_id LIKE ? OR COALESCE(r.title, '') LIKE ? OR r.attrs LIKE ?)")
        like = f"%{search}%"
        params.extend([like, like, like])
    where_sql = " AND ".join(where)

    total = conn.execute(f"SELECT COUNT(*) AS c FROM warehouse_row r WHERE {where_sql}", params).fetchone()["c"]
    base_rows = conn.execute(
        f"""
        SELECT r.report_date, b.observed_at, r.scope, r.entity_id, r.title, r.attrs, b.status AS batch_status
        FROM warehouse_row r
        JOIN warehouse_batch b USING (shop, dataset, report_date, scope)
        WHERE {where_sql}
        ORDER BY r.report_date DESC, b.observed_at DESC, r.scope DESC, r.entity_id
        LIMIT ? OFFSET ?
        """,
        [*params, limit, offset],
    ).fetchall()

    # Fetch metrics for the returned page of rows
    row_keys = [(r["report_date"], r["scope"], r["entity_id"]) for r in base_rows]
    metrics_map: dict[tuple[str, str, str], dict[str, Any]] = {}
    metric_names: list[str] = []
    metric_set: set[str] = set()
    if row_keys:
        # Query metrics for matching dates/scopes in batch
        dates = sorted({k[0] for k in row_keys})
        scps = sorted({k[1] for k in row_keys})
        d_ph = ",".join("?" for _ in dates)
        s_ph = ",".join("?" for _ in scps)
        key_set = set(row_keys)
        for m in conn.execute(
            f"""
            SELECT report_date, scope, entity_id, metric, value
            FROM warehouse_metric
            WHERE shop = ? AND dataset = ?
              AND report_date IN ({d_ph}) AND scope IN ({s_ph})
            ORDER BY metric
            """,
            [active_shop, dataset, *dates, *scps],
        ):
            k = (m["report_date"], m["scope"], m["entity_id"])
            if k not in key_set:
                continue
            metrics_map.setdefault(k, {})[m["metric"]] = m["value"]
            if m["metric"] not in metric_set:
                metric_set.add(m["metric"])
                metric_names.append(m["metric"])

    # Collect attr keys across returned rows
    attr_keys: list[str] = []
    attr_set: set[str] = set()
    parsed_attrs: list[dict[str, Any]] = []
    for r in base_rows:
        try:
            obj = json.loads(r["attrs"]) if r["attrs"] else {}
        except ValueError:
            obj = {}
        if not isinstance(obj, dict):
            obj = {"raw": obj}
        parsed_attrs.append(obj)
        for k in obj.keys():
            if k not in attr_set:
                attr_set.add(k)
                attr_keys.append(k)

    columns = [
        {"key": "report_date", "label": "日期", "kind": "meta", "fmt": "text"},
        {"key": "scope", "label": "批次/范围", "kind": "meta", "fmt": "text"},
        {"key": "entity_id", "label": "实体 ID", "kind": "meta", "fmt": "text"},
        {"key": "title", "label": "名称", "kind": "meta", "fmt": "text"},
        {"key": "observed_at", "label": "采集时间", "kind": "meta", "fmt": "text"},
    ]
    for ak in attr_keys:
        columns.append({"key": f"attr.{ak}", "label": ak, "kind": "attr", "fmt": "text"})
    for mk in metric_names:
        info = catalog.get(mk, {})
        columns.append(
            {
                "key": mk,
                "label": info.get("label", mk),
                "raw_key": mk,
                "kind": "metric",
                "fmt": info.get("fmt", "num"),
            }
        )

    out_rows = []
    for r, attrs in zip(base_rows, parsed_attrs):
        k = (r["report_date"], r["scope"], r["entity_id"])
        rec: dict[str, Any] = {
            "report_date": r["report_date"],
            "scope": r["scope"],
            "entity_id": r["entity_id"],
            "title": r["title"] or "",
            "observed_at": r["observed_at"],
            "batch_status": r["batch_status"],
        }
        for ak in attr_keys:
            v = attrs.get(ak)
            rec[f"attr.{ak}"] = json.dumps(v, ensure_ascii=False) if isinstance(v, (dict, list)) else v
        mvals = metrics_map.get(k, {})
        for mk in metric_names:
            rec[mk] = mvals.get(mk)
        out_rows.append(rec)

    return {
        "shop": active_shop,
        "dataset": dataset,
        "meta": meta,
        "scopes": scopes,
        "total": total,
        "limit": limit,
        "offset": offset,
        "columns": columns,
        "rows": out_rows,
    }


def _explore_live_item_rank(
    conn: sqlite3.Connection,
    meta: dict[str, Any],
    catalog: dict[str, dict[str, str]],
    shop: str,
    start_date: str | None,
    end_date: str | None,
    scope: str | None,
    search: str | None,
    limit: int,
    offset: int,
) -> dict[str, Any]:
    scopes = [
        r["snapshot_at"]
        for r in conn.execute(
            "SELECT snapshot_at FROM live_item_batch WHERE shop_name = ? ORDER BY snapshot_at DESC",
            (shop,),
        )
    ]
    where = ["b.shop_name = ?"]
    params: list[Any] = [shop]
    if start_date:
        where.append("b.report_date >= ?")
        params.append(start_date)
    if end_date:
        where.append("b.report_date <= ?")
        params.append(end_date)
    if scope:
        where.append("b.snapshot_at = ?")
        params.append(scope)
    if search:
        where.append("(i.item_id LIKE ? OR i.title LIKE ?)")
        like = f"%{search}%"
        params.extend([like, like])
    where_sql = " AND ".join(where)

    total = conn.execute(
        f"SELECT COUNT(*) AS c FROM live_item i JOIN live_item_batch b USING (shop_id, snapshot_at) WHERE {where_sql}",
        params,
    ).fetchone()["c"]
    base_rows = conn.execute(
        f"""
        SELECT b.report_date, b.snapshot_at, b.fetched_at, i.shop_id, i.position, i.item_id, i.title
        FROM live_item i
        JOIN live_item_batch b USING (shop_id, snapshot_at)
        WHERE {where_sql}
        ORDER BY b.snapshot_at DESC, i.position ASC
        LIMIT ? OFFSET ?
        """,
        [*params, limit, offset],
    ).fetchall()

    metric_names: list[str] = []
    metric_set: set[str] = set()
    metrics_map: dict[tuple[str, str, str], dict[str, Any]] = {}
    if base_rows:
        snaps = sorted({r["snapshot_at"] for r in base_rows})
        ph = ",".join("?" for _ in snaps)
        for m in conn.execute(
            f"""
            SELECT shop_id, snapshot_at, item_id, metric_code, value
            FROM live_item_metric
            WHERE snapshot_at IN ({ph})
            ORDER BY metric_code
            """,
            snaps,
        ):
            k = (m["shop_id"], m["snapshot_at"], m["item_id"])
            metrics_map.setdefault(k, {})[m["metric_code"]] = m["value"]
            if m["metric_code"] not in metric_set:
                metric_set.add(m["metric_code"])
                metric_names.append(m["metric_code"])

    columns = [
        {"key": "report_date", "label": "日期", "kind": "meta", "fmt": "text"},
        {"key": "scope", "label": "快照时间", "kind": "meta", "fmt": "text"},
        {"key": "position", "label": "排名", "kind": "meta", "fmt": "int"},
        {"key": "entity_id", "label": "商品 ID", "kind": "meta", "fmt": "text"},
        {"key": "title", "label": "商品标题", "kind": "meta", "fmt": "text"},
    ]
    for mk in metric_names:
        info = catalog.get(mk, {})
        columns.append(
            {
                "key": mk,
                "label": info.get("label", mk),
                "raw_key": mk,
                "kind": "metric",
                "fmt": info.get("fmt", "num"),
            }
        )

    out_rows = []
    for r in base_rows:
        k = (r["shop_id"], r["snapshot_at"], r["item_id"])
        rec: dict[str, Any] = {
            "report_date": r["report_date"],
            "scope": r["snapshot_at"],
            "position": r["position"],
            "entity_id": r["item_id"],
            "title": r["title"],
        }
        mvals = metrics_map.get(k, {})
        for mk in metric_names:
            rec[mk] = mvals.get(mk)
        out_rows.append(rec)

    return {
        "shop": shop,
        "dataset": "sycm.live_item_rank",
        "meta": meta,
        "scopes": scopes,
        "total": total,
        "limit": limit,
        "offset": offset,
        "columns": columns,
        "rows": out_rows,
    }


def get_data_health(conn: sqlite3.Connection, shop: str | None = None) -> dict[str, Any]:
    active_shop = _default_shop(conn, shop)
    coverage = [dict(r) for r in conn.execute("SELECT * FROM warehouse_coverage ORDER BY dataset")]
    gaps = [
        dict(r)
        for r in conn.execute(
            """
            SELECT dataset, report_date, observed_at, scope, row_count, source_count, status, note
            FROM warehouse_batch
            WHERE shop = ? AND status IN ('partial', 'missing', 'error')
            ORDER BY dataset, report_date DESC
            """,
            (active_shop,),
        )
    ]
    recent_batches = [
        dict(r)
        for r in conn.execute(
            """
            SELECT dataset, report_date, observed_at, scope, row_count, source_count, status, note
            FROM warehouse_batch
            WHERE shop = ?
            ORDER BY observed_at DESC, report_date DESC
            LIMIT 60
            """,
            (active_shop,),
        )
    ]
    live_batches = [
        dict(r)
        for r in conn.execute(
            """
            SELECT shop_name, report_date, snapshot_at, fetched_at, declared_count, row_count
            FROM live_item_batch
            WHERE shop_name = ?
            ORDER BY snapshot_at DESC
            LIMIT 20
            """,
            (active_shop,),
        )
    ]
    return {
        "shop": active_shop,
        "coverage": coverage,
        "gaps": gaps,
        "recent_batches": recent_batches,
        "live_batches": live_batches,
    }


def _parse_iso_seconds(ts: str) -> float:
    from datetime import datetime
    return datetime.fromisoformat(ts.replace("Z", "+00:00")).timestamp()


def _pick_hourly_slots(timestamps: list[str]) -> list[tuple[str, str]]:
    """Group sorted ISO timestamps by HH:00 hour bucket, keeping the earliest (closest to :00) per hour."""
    seen: dict[str, str] = {}
    for ts in sorted(timestamps):
        # ts like '2026-11-26T02:00:14+08:00' -> hour key '02:00'
        hh = ts[11:13] if len(ts) >= 13 else "00"
        bucket = f"{hh}:00"
        if bucket not in seen:
            seen[bucket] = ts
    return sorted(seen.items(), key=lambda kv: kv[1])


def list_watched_items(conn: sqlite3.Connection, shop: str | None = None) -> dict[str, Any]:
    """Return watched products and candidate catalog items for the shop."""
    active_shop = _default_shop(conn, shop)
    watched: list[dict[str, Any]] = []
    try:
        rows = conn.execute(
            """
            SELECT w.item_id, w.alias, COALESCE(NULLIF(w.title, ''), c.title, w.item_id) AS title,
                   w.enabled, w.added_at, c.state AS qn_state
            FROM watched_items w
            LEFT JOIN latest_qn_catalog c ON c.shop = w.shop AND c.item_id = w.item_id
            WHERE w.shop = ? AND w.enabled = 1
            ORDER BY w.added_at ASC, w.item_id ASC
            """,
            (active_shop,),
        ).fetchall()
        watched = [dict(r) for r in rows]
    except sqlite3.OperationalError:
        watched = []

    candidates: list[dict[str, Any]] = []
    try:
        crows = conn.execute(
            """
            SELECT item_id, title, state, price, stock, sales_30d
            FROM latest_qn_catalog
            WHERE shop = ?
            ORDER BY CASE WHEN state = '出售中' THEN 0 ELSE 1 END,
                     COALESCE(CAST(sales_30d AS INTEGER), 0) DESC, item_id
            """,
            (active_shop,),
        ).fetchall()
        candidates = [dict(r) for r in crows]
    except sqlite3.OperationalError:
        candidates = []

    return {"shop": active_shop, "items": watched, "candidates": candidates}


def get_hourly_live(
    conn: sqlite3.Connection,
    shop: str | None = None,
    report_date: str | None = None,
) -> dict[str, Any]:
    """Compute hourly-granularity deltas from same-day cumulative on-the-hour snapshots."""
    active_shop = _default_shop(conn, shop)

    dates_set: set[str] = set()
    for r in conn.execute(
        "SELECT DISTINCT report_date FROM warehouse_batch WHERE shop = ? AND dataset = 'alimama.live_campaigns' AND status = 'matched_count'",
        (active_shop,),
    ):
        dates_set.add(r["report_date"])
    for r in conn.execute(
        "SELECT DISTINCT report_date FROM live_item_batch WHERE shop_name = ?",
        (active_shop,),
    ):
        dates_set.add(r["report_date"])
    for r in conn.execute(
        "SELECT DISTINCT report_date FROM warehouse_batch WHERE shop = ? AND dataset IN ('sycm.live_item_flow', 'sycm.live_item_overview')",
        (active_shop,),
    ):
        dates_set.add(r["report_date"])
    available_dates = sorted(dates_set, reverse=True)
    target_date = report_date if (report_date in dates_set) else (available_dates[0] if available_dates else "")

    if not target_date:
        return {
            "shop": active_shop,
            "report_date": "",
            "available_dates": [],
            "ad_hourly": [],
            "item_hourly": [],
            "warnings": ["当前尚无盘中实时快照数据。"],
        }

    # --- 1. Alimama live campaigns hourly deltas ---
    ad_scopes = [
        r["scope"]
        for r in conn.execute(
            """
            SELECT scope FROM warehouse_batch
            WHERE shop = ? AND dataset = 'alimama.live_campaigns'
              AND report_date = ? AND status = 'matched_count'
            ORDER BY scope
            """,
            (active_shop, target_date),
        )
    ]
    ad_slots = _pick_hourly_slots(ad_scopes)
    ad_snap_data: dict[str, dict[str, dict[str, Any]]] = {}
    if ad_slots:
        chosen = [ts for _, ts in ad_slots]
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
                   MAX(CASE WHEN v.metric = 'alipayInshopAmt' THEN v.value END) AS attributed_amount,
                   MAX(CASE WHEN v.metric = 'alipayInshopNum' THEN v.value END) AS attributed_orders,
                   MAX(CASE WHEN v.metric = 'alipayDirNum' THEN v.value END) AS dir_orders
            FROM warehouse_entities e
            LEFT JOIN warehouse_metric v USING (shop, dataset, report_date, scope, entity_id)
            WHERE e.shop = ? AND e.dataset = 'alimama.live_campaigns'
              AND e.report_date = ? AND e.scope IN ({ph})
            GROUP BY e.scope, e.entity_id, e.title, e.attrs
            """,
            [active_shop, target_date, *chosen],
        ):
            ad_snap_data.setdefault(r["scope"], {})[r["campaign_id"]] = {
                "campaign_id": r["campaign_id"],
                "title": r["title"] or r["campaign_id"],
                "scene": r["scene"] or "",
                "biz_code": r["biz_code"] or "",
                "spend": float(r["spend"] or 0),
                "impressions": float(r["impressions"] or 0),
                "clicks": float(r["clicks"] or 0),
                "carts": float(r["carts"] or 0),
                "collects": float(r["collects"] or 0),
                "attributed_amount": float(r["attributed_amount"] or 0),
                "attributed_orders": float(r["attributed_orders"] or 0),
                "dir_orders": float(r["dir_orders"] or 0),
            }

    ad_hourly = []
    prev_ad_ts: str | None = None
    prev_ad_map: dict[str, dict[str, Any]] = {}
    for hour_label, ts in ad_slots:
        cur_map = ad_snap_data.get(ts, {})
        all_cids = set(cur_map.keys()) | set(prev_ad_map.keys())
        span_hours = round((_parse_iso_seconds(ts) - _parse_iso_seconds(prev_ad_ts)) / 3600, 2) if prev_ad_ts else None

        tot_d_spend = tot_d_imp = tot_d_clk = tot_d_attr = 0.0
        tot_c_spend = tot_c_imp = tot_c_clk = tot_c_attr = 0.0
        camp_deltas = []
        for cid in all_cids:
            cur = cur_map.get(cid)
            prv = prev_ad_map.get(cid)
            c_spend = cur["spend"] if cur else 0.0
            c_imp = cur["impressions"] if cur else 0.0
            c_clk = cur["clicks"] if cur else 0.0
            c_cart = cur["carts"] if cur else 0.0
            c_col = cur["collects"] if cur else 0.0
            c_attr = cur["attributed_amount"] if cur else 0.0
            c_ord = cur["attributed_orders"] if cur else 0.0
            c_dir = cur["dir_orders"] if cur else 0.0
            p_spend = prv["spend"] if prv else 0.0
            p_imp = prv["impressions"] if prv else 0.0
            p_clk = prv["clicks"] if prv else 0.0
            p_cart = prv["carts"] if prv else 0.0
            p_col = prv["collects"] if prv else 0.0
            p_attr = prv["attributed_amount"] if prv else 0.0
            p_ord = prv["attributed_orders"] if prv else 0.0
            p_dir = prv["dir_orders"] if prv else 0.0

            d_spend = c_spend - p_spend
            d_imp = c_imp - p_imp
            d_clk = c_clk - p_clk
            d_cart = c_cart - p_cart
            d_col = c_col - p_col
            d_attr = c_attr - p_attr
            d_ord = c_ord - p_ord
            d_dir = c_dir - p_dir

            tot_d_spend += d_spend
            tot_d_imp += d_imp
            tot_d_clk += d_clk
            tot_d_attr += d_attr
            tot_c_spend += c_spend
            tot_c_imp += c_imp
            tot_c_clk += c_clk
            tot_c_attr += c_attr

            meta_src = cur or prv
            camp_deltas.append(
                {
                    "campaign_id": cid,
                    "title": meta_src["title"],
                    "scene": meta_src["scene"],
                    "biz_code": meta_src.get("biz_code", ""),
                    "delta_spend": _round(d_spend, 2),
                    "delta_impressions": int(round(d_imp)),
                    "delta_clicks": int(round(d_clk)),
                    "delta_carts": int(round(d_cart)),
                    "delta_collects": int(round(d_col)),
                    "delta_attributed": _round(d_attr, 2),
                    "delta_orders": int(round(d_ord)),
                    "delta_dir_orders": int(round(d_dir)),
                    "delta_ctr": _round(_safe_div(d_clk, d_imp), 4) if d_imp > 0 else None,
                    "delta_cpc": _round(_safe_div(d_spend, d_clk), 2) if d_clk > 0 else None,
                    "delta_roi": _round(_safe_div(d_attr, d_spend), 2) if d_spend > 0 else None,
                    "cum_spend": _round(c_spend, 2),
                    "cum_impressions": int(round(c_imp)),
                    "cum_clicks": int(round(c_clk)),
                    "cum_carts": int(round(c_cart)),
                    "cum_collects": int(round(c_col)),
                    "cum_ctr": _round(_safe_div(c_clk, c_imp), 4) if c_imp > 0 else None,
                    "cum_cpc": _round(_safe_div(c_spend, c_clk), 2) if c_clk > 0 else None,
                    "cum_attributed": _round(c_attr, 2),
                    "cum_orders": int(round(c_ord)),
                    "cum_dir_orders": int(round(c_dir)),
                    "cum_roi": _round(_safe_div(c_attr, c_spend), 2) if c_spend > 0 else None,
                }
            )
        camp_deltas.sort(key=lambda x: (x["delta_spend"] or 0, x["cum_spend"] or 0), reverse=True)
        ad_hourly.append(
            {
                "hour": hour_label,
                "window": f"{prev_ad_ts[11:16]} → {ts[11:16]}" if prev_ad_ts else f"00:00 → {ts[11:16]}",
                "snapshot_at": ts,
                "prev_snapshot_at": prev_ad_ts,
                "span_hours": span_hours,
                "delta": {
                    "spend": _round(tot_d_spend, 2),
                    "impressions": int(round(tot_d_imp)),
                    "clicks": int(round(tot_d_clk)),
                    "attributed_amount": _round(tot_d_attr, 2),
                    "ctr": _round(_safe_div(tot_d_clk, tot_d_imp), 4) if tot_d_imp > 0 else None,
                    "cpc": _round(_safe_div(tot_d_spend, tot_d_clk), 2) if tot_d_clk > 0 else None,
                    "roi": _round(_safe_div(tot_d_attr, tot_d_spend), 2) if tot_d_spend > 0 else None,
                },
                "cumulative": {
                    "spend": _round(tot_c_spend, 2),
                    "impressions": int(round(tot_c_imp)),
                    "clicks": int(round(tot_c_clk)),
                    "attributed_amount": _round(tot_c_attr, 2),
                    "ctr": _round(_safe_div(tot_c_clk, tot_c_imp), 4) if tot_c_imp > 0 else None,
                    "cpc": _round(_safe_div(tot_c_spend, tot_c_clk), 2) if tot_c_clk > 0 else None,
                    "roi": _round(_safe_div(tot_c_attr, tot_c_spend), 2) if tot_c_spend > 0 else None,
                    "campaign_count": len(cur_map),
                },
                "campaigns": camp_deltas,
            }
        )
        prev_ad_ts = ts
        prev_ad_map = cur_map

    # --- 2. SYCM live item rank + direct single-item overview hourly deltas ---
    item_snaps = [
        r["snapshot_at"]
        for r in conn.execute(
            "SELECT snapshot_at FROM live_item_batch WHERE shop_name = ? AND report_date = ? ORDER BY snapshot_at",
            (active_shop, target_date),
        )
    ]
    ov_scopes = [
        r["scope"]
        for r in conn.execute(
            "SELECT scope FROM warehouse_batch WHERE shop = ? AND dataset = 'sycm.live_item_overview' AND report_date = ? ORDER BY scope",
            (active_shop, target_date),
        )
    ]
    item_slots = _pick_hourly_slots([*item_snaps, *ov_scopes])
    item_snap_data: dict[str, dict[str, dict[str, Any]]] = {}
    if item_slots:
        chosen = [ts for _, ts in item_slots]
        ph = ",".join("?" for _ in chosen)
        for r in conn.execute(
            f"""
            SELECT snapshot_at, item_id, title,
                   payAmt, payByrCnt, payItmCnt, payRate, payPct,
                   itmPv, itmUv, itemCartCnt, itemCltByrCnt, taoSeUv, taoRecUv
            FROM live_item_snapshot
            WHERE shop_name = ? AND snapshot_at IN ({ph})
            """,
            [active_shop, *chosen],
        ):
            item_snap_data.setdefault(r["snapshot_at"], {})[r["item_id"]] = {
                "item_id": r["item_id"],
                "title": r["title"] or r["item_id"],
                "payAmt": float(r["payAmt"] or 0),
                "payByrCnt": float(r["payByrCnt"] or 0),
                "payItmCnt": float(r["payItmCnt"] or 0),
                "payRate": float(r["payRate"]) if r["payRate"] is not None else None,
                "payPct": float(r["payPct"]) if r["payPct"] is not None else None,
                "itmPv": float(r["itmPv"] or 0),
                "itmUv": float(r["itmUv"] or 0),
                "itemCartCnt": float(r["itemCartCnt"] or 0),
                "itemCltByrCnt": float(r["itemCltByrCnt"] or 0),
                "taoSeUv": float(r["taoSeUv"] or 0),
                "taoRecUv": float(r["taoRecUv"] or 0),
            }
        # Merge direct API single-item overview snapshots (sycm.live_item_overview)
        for r in conn.execute(
            f"""
            SELECT e.scope, e.entity_id AS item_id, e.title,
                   MAX(CASE WHEN v.metric = 'payAmt' THEN v.value END) AS payAmt,
                   MAX(CASE WHEN v.metric = 'payByrCnt' THEN v.value END) AS payByrCnt,
                   MAX(CASE WHEN v.metric = 'payItmCnt' THEN v.value END) AS payItmCnt,
                   MAX(CASE WHEN v.metric = 'payRate' THEN v.value END) AS payRate,
                   MAX(CASE WHEN v.metric = 'itmPv' THEN v.value END) AS itmPv,
                   MAX(CASE WHEN v.metric = 'itmUv' THEN v.value END) AS itmUv,
                   MAX(CASE WHEN v.metric = 'itemCartCnt' THEN v.value END) AS itemCartCnt,
                   MAX(CASE WHEN v.metric = 'itemCltByrCnt' THEN v.value END) AS itemCltByrCnt
            FROM warehouse_entities e
            LEFT JOIN warehouse_metric v USING (shop, dataset, report_date, scope, entity_id)
            WHERE e.shop = ? AND e.dataset = 'sycm.live_item_overview'
              AND e.report_date = ? AND e.scope IN ({ph})
            GROUP BY e.scope, e.entity_id, e.title
            """,
            [active_shop, target_date, *chosen],
        ):
            item_snap_data.setdefault(r["scope"], {})[r["item_id"]] = {
                "item_id": r["item_id"],
                "title": r["title"] or r["item_id"],
                "payAmt": float(r["payAmt"] or 0),
                "payByrCnt": float(r["payByrCnt"] or 0),
                "payItmCnt": float(r["payItmCnt"] or 0),
                "payRate": float(r["payRate"]) if r["payRate"] is not None else None,
                "payPct": _round(_safe_div(r["payAmt"], r["payByrCnt"]), 2) if (r["payAmt"] is not None and r["payByrCnt"]) else None,
                "itmPv": float(r["itmPv"] or 0),
                "itmUv": float(r["itmUv"] or 0),
                "itemCartCnt": float(r["itemCartCnt"] or 0),
                "itemCltByrCnt": float(r["itemCltByrCnt"] or 0),
                "taoSeUv": 0.0,
                "taoRecUv": 0.0,
            }

    item_hourly = []
    prev_it_ts: str | None = None
    prev_it_map: dict[str, dict[str, Any]] = {}
    for hour_label, ts in item_slots:
        cur_map = item_snap_data.get(ts, {})
        all_iids = set(cur_map.keys()) | set(prev_it_map.keys())
        span_hours = round((_parse_iso_seconds(ts) - _parse_iso_seconds(prev_it_ts)) / 3600, 2) if prev_it_ts else None

        tot_d_amt = tot_d_cnt = tot_d_pv = tot_d_cart = tot_d_uv = 0.0
        tot_c_amt = tot_c_cnt = tot_c_pv = tot_c_cart = tot_c_uv = 0.0
        item_deltas = []
        for iid in all_iids:
            cur = cur_map.get(iid)
            prv = prev_it_map.get(iid)
            c_amt = cur["payAmt"] if cur else 0.0
            c_byr = cur["payByrCnt"] if cur else 0.0
            c_cnt = cur["payItmCnt"] if cur else 0.0
            c_pv = cur["itmPv"] if cur else 0.0
            c_uv = cur["itmUv"] if cur else 0.0
            c_cart = cur["itemCartCnt"] if cur else 0.0
            c_clt = cur["itemCltByrCnt"] if cur else 0.0
            c_se = cur["taoSeUv"] if cur else 0.0
            c_rec = cur["taoRecUv"] if cur else 0.0
            p_amt = prv["payAmt"] if prv else 0.0
            p_byr = prv["payByrCnt"] if prv else 0.0
            p_cnt = prv["payItmCnt"] if prv else 0.0
            p_pv = prv["itmPv"] if prv else 0.0
            p_uv = prv["itmUv"] if prv else 0.0
            p_cart = prv["itemCartCnt"] if prv else 0.0
            p_clt = prv["itemCltByrCnt"] if prv else 0.0
            p_se = prv["taoSeUv"] if prv else 0.0
            p_rec = prv["taoRecUv"] if prv else 0.0

            d_amt = c_amt - p_amt
            d_byr = c_byr - p_byr
            d_cnt = c_cnt - p_cnt
            d_pv = c_pv - p_pv
            d_uv = c_uv - p_uv
            d_cart = c_cart - p_cart
            d_clt = c_clt - p_clt
            d_se = c_se - p_se
            d_rec = c_rec - p_rec

            tot_d_amt += d_amt
            tot_d_cnt += d_cnt
            tot_d_pv += d_pv
            tot_d_cart += d_cart
            tot_d_uv += d_uv
            tot_c_amt += c_amt
            tot_c_cnt += c_cnt
            tot_c_pv += c_pv
            tot_c_cart += c_cart
            tot_c_uv += c_uv

            meta_src = cur or prv
            item_deltas.append(
                {
                    "item_id": iid,
                    "title": meta_src["title"],
                    "present": cur is not None,
                    "delta_payAmt": _round(d_amt, 2),
                    "delta_payByrCnt": int(round(d_byr)),
                    "delta_payItmCnt": int(round(d_cnt)),
                    "delta_itmPv": int(round(d_pv)),
                    "delta_itemCartCnt": int(round(d_cart)),
                    "delta_itemCltByrCnt": int(round(d_clt)),
                    "delta_itmUv": int(round(d_uv)),
                    "delta_taoSeUv": int(round(d_se)),
                    "delta_taoRecUv": int(round(d_rec)),
                    "cum_payAmt": _round(c_amt, 2),
                    "cum_payByrCnt": int(round(c_byr)),
                    "cum_payItmCnt": int(round(c_cnt)),
                    "cum_payRate": _round(cur["payRate"], 4) if (cur and cur["payRate"] is not None) else None,
                    "cum_payPct": _round(cur["payPct"], 2) if (cur and cur["payPct"] is not None) else None,
                    "cum_itmPv": int(round(c_pv)),
                    "cum_itemCartCnt": int(round(c_cart)),
                    "cum_itemCltByrCnt": int(round(c_clt)),
                    "cum_itmUv": int(round(c_uv)),
                    "cum_taoSeUv": int(round(c_se)),
                    "cum_taoRecUv": int(round(c_rec)),
                }
            )
        item_deltas.sort(key=lambda x: (x["delta_payAmt"] or 0, x["delta_itmPv"] or 0), reverse=True)
        item_hourly.append(
            {
                "hour": hour_label,
                "window": f"{prev_it_ts[11:16]} → {ts[11:16]}" if prev_it_ts else f"00:00 → {ts[11:16]}",
                "snapshot_at": ts,
                "prev_snapshot_at": prev_it_ts,
                "span_hours": span_hours,
                "item_count": len(cur_map),
                "delta": {
                    "payAmt": _round(tot_d_amt, 2),
                    "payItmCnt": int(round(tot_d_cnt)),
                    "itmPv": int(round(tot_d_pv)),
                    "itemCartCnt": int(round(tot_d_cart)),
                    "itmUv_diff": int(round(tot_d_uv)),
                },
                "cumulative": {
                    "payAmt": _round(tot_c_amt, 2),
                    "payItmCnt": int(round(tot_c_cnt)),
                    "itmPv": int(round(tot_c_pv)),
                    "itemCartCnt": int(round(tot_c_cart)),
                    "itmUv_sum": int(round(tot_c_uv)),
                },
                "items": item_deltas,
            }
        )
        prev_it_ts = ts
        prev_it_map = cur_map

    # --- 3. SYCM single-link live traffic source tree hourly deltas ---
    flow_scopes = [
        r["scope"]
        for r in conn.execute(
            """
            SELECT scope FROM warehouse_batch
            WHERE shop = ? AND dataset = 'sycm.live_item_flow'
              AND report_date = ?
            ORDER BY scope
            """,
            (active_shop, target_date),
        )
    ]
    flow_slots = _pick_hourly_slots(flow_scopes)
    # flow_snap_data[scope][item_id][page_id] = {...}
    flow_snap_data: dict[str, dict[str, dict[str, dict[str, Any]]]] = {}
    flow_item_titles: dict[str, str] = {}
    if flow_slots:
        chosen = [ts for _, ts in flow_slots]
        ph = ",".join("?" for _ in chosen)
        for r in conn.execute(
            f"""
            SELECT e.scope, e.entity_id, e.attrs,
                   MAX(CASE WHEN v.metric = 'uv' THEN v.value END) AS uv,
                   MAX(CASE WHEN v.metric = 'uvRatio' THEN v.value END) AS uv_ratio,
                   MAX(CASE WHEN v.metric = 'payByrCnt' THEN v.value END) AS pay_byr,
                   MAX(CASE WHEN v.metric = 'payAmt' THEN v.value END) AS pay_amt,
                   MAX(CASE WHEN v.metric = 'payRate' THEN v.value END) AS pay_rate
            FROM warehouse_entities e
            LEFT JOIN warehouse_metric v USING (shop, dataset, report_date, scope, entity_id)
            WHERE e.shop = ? AND e.dataset = 'sycm.live_item_flow'
              AND e.report_date = ? AND e.scope IN ({ph})
            GROUP BY e.scope, e.entity_id, e.attrs
            """,
            [active_shop, target_date, *chosen],
        ):
            try:
                attrs = json.loads(r["attrs"]) if r["attrs"] else {}
            except ValueError:
                attrs = {}
            iid = str(attrs.get("item_id") or r["entity_id"].split(":")[0])
            pid = str(attrs.get("pageId") or r["entity_id"].split(":", 1)[-1])
            ititle = str(attrs.get("item_title") or iid)
            flow_item_titles[iid] = ititle
            flow_snap_data.setdefault(r["scope"], {}).setdefault(iid, {})[pid] = {
                "pageId": pid,
                "pPageId": str(attrs.get("pPageId") or ""),
                "pageLevel": attrs.get("pageLevel"),
                "pageName": str(attrs.get("pageName") or pid),
                "path": str(attrs.get("path") or attrs.get("pageName") or pid),
                "uv": float(r["uv"] or 0),
                "uvRatio": float(r["uv_ratio"]) if r["uv_ratio"] is not None else None,
                "payByrCnt": float(r["pay_byr"] or 0),
                "payAmt": float(r["pay_amt"] or 0),
                "payRate": float(r["pay_rate"]) if r["pay_rate"] is not None else None,
            }

    flow_hourly = []
    prev_fl_ts: str | None = None
    prev_fl_map: dict[str, dict[str, dict[str, Any]]] = {}
    for hour_label, ts in flow_slots:
        cur_items = flow_snap_data.get(ts, {})
        all_iids = set(cur_items.keys()) | set(prev_fl_map.keys())
        span_hours = round((_parse_iso_seconds(ts) - _parse_iso_seconds(prev_fl_ts)) / 3600, 2) if prev_fl_ts else None
        items_out: dict[str, Any] = {}
        for iid in all_iids:
            cur_ch = cur_items.get(iid, {})
            prv_ch = prev_fl_map.get(iid, {})
            all_pids = set(cur_ch.keys()) | set(prv_ch.keys())
            ch_list = []
            by_name: dict[str, dict[str, Any]] = {}
            for pid in all_pids:
                c = cur_ch.get(pid)
                p = prv_ch.get(pid)
                meta_src = c or p
                c_uv = c["uv"] if c else 0.0
                c_byr = c["payByrCnt"] if c else 0.0
                c_amt = c["payAmt"] if c else 0.0
                p_uv = p["uv"] if p else 0.0
                p_byr = p["payByrCnt"] if p else 0.0
                p_amt = p["payAmt"] if p else 0.0
                rec = {
                    "pageId": pid,
                    "pPageId": meta_src["pPageId"],
                    "pageLevel": meta_src["pageLevel"],
                    "pageName": meta_src["pageName"],
                    "path": meta_src["path"],
                    "cum_uv": int(round(c_uv)),
                    "cum_uvRatio": _round(c["uvRatio"], 4) if (c and c["uvRatio"] is not None) else None,
                    "cum_payByrCnt": int(round(c_byr)),
                    "cum_payAmt": _round(c_amt, 2),
                    "cum_payRate": _round(c["payRate"], 4) if (c and c["payRate"] is not None) else None,
                    "delta_uv": int(round(c_uv - p_uv)),
                    "delta_payByrCnt": int(round(c_byr - p_byr)),
                    "delta_payAmt": _round(c_amt - p_amt, 2),
                }
                ch_list.append(rec)
                by_name[rec["pageName"]] = rec
            ch_list.sort(key=lambda x: (x["path"].split(" > ")[0], -(x["cum_uv"] or 0), x["pageLevel"] or 9))

            def _pick(name: str) -> dict[str, int]:
                r = by_name.get(name)
                if not r:
                    return {"cum_uv": 0, "cum_payByrCnt": 0, "delta_uv": 0, "delta_payByrCnt": 0}
                return {
                    "cum_uv": r["cum_uv"],
                    "cum_payByrCnt": r["cum_payByrCnt"],
                    "delta_uv": r["delta_uv"],
                    "delta_payByrCnt": r["delta_payByrCnt"],
                }

            items_out[iid] = {
                "item_id": iid,
                "title": flow_item_titles.get(iid, iid),
                "summary": {
                    "search_all": _pick("手淘搜索"),
                    "search_item": _pick("手淘搜索-商品及其他"),
                    "search_video": _pick("手淘搜索-短视频"),
                    "keyword_ad": _pick("关键词推广"),
                    "crowd_ad": _pick("人群推广"),
                    "recommend": _pick("手淘推荐"),
                    "ad": _pick("广告流量"),
                    "platform": _pick("平台流量"),
                },
                "channels": ch_list,
            }
        flow_hourly.append(
            {
                "hour": hour_label,
                "window": f"{prev_fl_ts[11:16]} → {ts[11:16]}" if prev_fl_ts else f"00:00 → {ts[11:16]}",
                "snapshot_at": ts,
                "prev_snapshot_at": prev_fl_ts,
                "span_hours": span_hours,
                "items": items_out,
            }
        )
        prev_fl_ts = ts
        prev_fl_map = cur_items

    # --- 4. Unified per-link hourly operating board (combines rank + flow + keyword-ad campaigns) ---
    camp_to_items: dict[str, set[str]] = {}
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

    # Index slots by hour
    ad_by_hour = {s["hour"]: s for s in ad_hourly}
    item_by_hour = {s["hour"]: s for s in item_hourly}
    flow_by_hour = {s["hour"]: s for s in flow_hourly}
    all_hours = sorted(set(ad_by_hour.keys()) | set(item_by_hour.keys()) | set(flow_by_hour.keys()))

    # Collect all known links & titles
    link_titles: dict[str, str] = {}
    link_rank_score: dict[str, float] = {}
    for r in conn.execute("SELECT item_id, title FROM latest_qn_catalog WHERE shop = ?", (active_shop,)):
        link_titles[r["item_id"]] = r["title"] or r["item_id"]
    for s in item_hourly:
        for it in s["items"]:
            link_titles[it["item_id"]] = it["title"] or link_titles.get(it["item_id"], it["item_id"])
            link_rank_score[it["item_id"]] = max(link_rank_score.get(it["item_id"], 0.0), float(it.get("cum_payAmt") or 0) * 100 + float(it.get("cum_itmUv") or 0))
    for s in flow_hourly:
        for iid, it in s["items"].items():
            link_titles[iid] = it["title"] or link_titles.get(iid, iid)
            link_rank_score.setdefault(iid, 0.0)
    for iids in camp_to_items.values():
        for iid in iids:
            link_rank_score.setdefault(iid, 0.0)

    # Prioritize watched items at the top of link_hourly_board
    watched_order: dict[str, int] = {}
    watched_alias: dict[str, str] = {}
    try:
        for idx, r in enumerate(
            conn.execute(
                "SELECT item_id, alias, title FROM watched_items WHERE shop = ? AND enabled = 1 ORDER BY added_at ASC",
                (active_shop,),
            )
        ):
            iid = str(r["item_id"])
            watched_order[iid] = idx
            if r["alias"]:
                watched_alias[iid] = r["alias"]
            if r["title"] and iid not in link_titles:
                link_titles[iid] = r["title"]
            link_rank_score.setdefault(iid, 0.0)
    except sqlite3.OperationalError:
        pass

    ordered_links = sorted(
        link_rank_score.keys(),
        key=lambda iid: (0 if iid in watched_order else 1, watched_order.get(iid, 999999), -link_rank_score[iid], iid),
    )
    link_hourly_board: list[dict[str, Any]] = []
    for iid in ordered_links:
        rows_out = []
        for hr in all_hours:
            it_slot = item_by_hour.get(hr)
            it_rec = next((x for x in it_slot["items"] if x["item_id"] == iid), None) if it_slot else None
            fl_slot = flow_by_hour.get(hr)
            fl_rec = fl_slot["items"].get(iid) if fl_slot else None
            ad_slot = ad_by_hour.get(hr)
            # Match campaigns mapped to this link across 3 ad scenes: 关键词推广(直通车), 精准人群推广(人群), 全站推广(全站)
            ztc_camps = []
            crowd_camps = []
            site_camps = []
            if ad_slot:
                for c in ad_slot["campaigns"]:
                    mapped = iid in camp_to_items.get(c["campaign_id"], ())
                    scene = c.get("scene") or ""
                    biz = c.get("biz_code") or ""
                    is_site = ("全站" in scene) or (biz == "onebpSite") or ("全站" in (c.get("title") or ""))
                    # For wholesite campaigns, also allow prefix match on item_id if promo_units wasn't synced yet
                    if not mapped and is_site and len(iid) >= 9 and iid[:9] in (c.get("title") or ""):
                        mapped = True
                    if not mapped:
                        continue
                    if scene == "关键词推广" or biz == "onebpSearch":
                        ztc_camps.append(c)
                    elif "人群" in scene or biz == "onebpDisplay":
                        crowd_camps.append(c)
                    elif is_site:
                        site_camps.append(c)

            if not it_rec and not fl_rec and not ztc_camps and not crowd_camps and not site_camps:
                continue

            fl_sum = fl_rec["summary"] if fl_rec else None

            def _agg_camps(camps: list[dict[str, Any]], mode_prefix: str) -> dict[str, Any]:
                if not camps:
                    return {"spend": None, "clicks": None, "orders": None, "dir_orders": None, "carts": None, "collects": None}
                return {
                    "spend": _round(sum(c[f"{mode_prefix}_spend"] or 0 for c in camps), 2),
                    "clicks": sum(c[f"{mode_prefix}_clicks"] or 0 for c in camps),
                    "orders": sum(c[f"{mode_prefix}_orders"] or 0 for c in camps),
                    "dir_orders": sum(c[f"{mode_prefix}_dir_orders"] or 0 for c in camps),
                    "carts": sum(c[f"{mode_prefix}_carts"] or 0 for c in camps),
                    "collects": sum(c[f"{mode_prefix}_collects"] or 0 for c in camps),
                }

            ztc_c, ztc_d = _agg_camps(ztc_camps, "cum"), _agg_camps(ztc_camps, "delta")
            crw_c, crw_d = _agg_camps(crowd_camps, "cum"), _agg_camps(crowd_camps, "delta")
            sit_c, sit_d = _agg_camps(site_camps, "cum"), _agg_camps(site_camps, "delta")

            rows_out.append(
                {
                    "hour": hr,
                    "rank_window": it_slot["window"] if it_slot else None,
                    "ad_window": ad_slot["window"] if ad_slot else None,
                    "flow_window": fl_slot["window"] if fl_slot else None,
                    "span_hours": (it_slot["span_hours"] if it_slot else (ad_slot["span_hours"] if ad_slot else None)),
                    "cumulative": {
                        "uv": it_rec["cum_itmUv"] if it_rec else None,
                        "pay_buyers": it_rec["cum_payByrCnt"] if it_rec else None,
                        "cart_cnt": it_rec["cum_itemCartCnt"] if it_rec else None,
                        "collect_cnt": it_rec["cum_itemCltByrCnt"] if it_rec else None,
                        "search_uv": fl_sum["search_all"]["cum_uv"] if fl_sum else None,
                        "search_item_uv": fl_sum["search_item"]["cum_uv"] if fl_sum else None,
                        "search_video_uv": fl_sum["search_video"]["cum_uv"] if fl_sum else None,
                        "search_pay_buyers": fl_sum["search_all"]["cum_payByrCnt"] if fl_sum else None,
                        "search_item_pay_buyers": fl_sum["search_item"]["cum_payByrCnt"] if fl_sum else None,
                        "search_video_pay_buyers": fl_sum["search_video"]["cum_payByrCnt"] if fl_sum else None,
                        "ztc_flow_uv": fl_sum["keyword_ad"]["cum_uv"] if fl_sum else None,
                        "ztc_clicks": ztc_c["clicks"],
                        "ztc_spend": ztc_c["spend"],
                        "ztc_flow_pay_buyers": fl_sum["keyword_ad"]["cum_payByrCnt"] if fl_sum else None,
                        "ztc_ad_orders": ztc_c["orders"],
                        "ztc_dir_orders": ztc_c["dir_orders"],
                        "ztc_carts": ztc_c["carts"],
                        "ztc_collects": ztc_c["collects"],
                        "crowd_flow_uv": fl_sum["crowd_ad"]["cum_uv"] if fl_sum else None,
                        "crowd_clicks": crw_c["clicks"],
                        "crowd_spend": crw_c["spend"],
                        "crowd_flow_pay_buyers": fl_sum["crowd_ad"]["cum_payByrCnt"] if fl_sum else None,
                        "crowd_ad_orders": crw_c["orders"],
                        "crowd_dir_orders": crw_c["dir_orders"],
                        "crowd_carts": crw_c["carts"],
                        "crowd_collects": crw_c["collects"],
                        "site_clicks": sit_c["clicks"],
                        "site_spend": sit_c["spend"],
                        "site_ad_orders": sit_c["orders"],
                        "site_dir_orders": sit_c["dir_orders"],
                        "site_carts": sit_c["carts"],
                        "site_collects": sit_c["collects"],
                    },
                    "delta": {
                        "uv": it_rec["delta_itmUv"] if it_rec else None,
                        "pay_buyers": it_rec["delta_payByrCnt"] if it_rec else None,
                        "cart_cnt": it_rec["delta_itemCartCnt"] if it_rec else None,
                        "collect_cnt": it_rec["delta_itemCltByrCnt"] if it_rec else None,
                        "search_uv": fl_sum["search_all"]["delta_uv"] if fl_sum else None,
                        "search_item_uv": fl_sum["search_item"]["delta_uv"] if fl_sum else None,
                        "search_video_uv": fl_sum["search_video"]["delta_uv"] if fl_sum else None,
                        "search_pay_buyers": fl_sum["search_all"]["delta_payByrCnt"] if fl_sum else None,
                        "search_item_pay_buyers": fl_sum["search_item"]["delta_payByrCnt"] if fl_sum else None,
                        "search_video_pay_buyers": fl_sum["search_video"]["delta_payByrCnt"] if fl_sum else None,
                        "ztc_flow_uv": fl_sum["keyword_ad"]["delta_uv"] if fl_sum else None,
                        "ztc_clicks": ztc_d["clicks"],
                        "ztc_spend": ztc_d["spend"],
                        "ztc_flow_pay_buyers": fl_sum["keyword_ad"]["delta_payByrCnt"] if fl_sum else None,
                        "ztc_ad_orders": ztc_d["orders"],
                        "ztc_dir_orders": ztc_d["dir_orders"],
                        "ztc_carts": ztc_d["carts"],
                        "ztc_collects": ztc_d["collects"],
                        "crowd_flow_uv": fl_sum["crowd_ad"]["delta_uv"] if fl_sum else None,
                        "crowd_clicks": crw_d["clicks"],
                        "crowd_spend": crw_d["spend"],
                        "crowd_flow_pay_buyers": fl_sum["crowd_ad"]["delta_payByrCnt"] if fl_sum else None,
                        "crowd_ad_orders": crw_d["orders"],
                        "crowd_dir_orders": crw_d["dir_orders"],
                        "crowd_carts": crw_d["carts"],
                        "crowd_collects": crw_d["collects"],
                        "site_clicks": sit_d["clicks"],
                        "site_spend": sit_d["spend"],
                        "site_ad_orders": sit_d["orders"],
                        "site_dir_orders": sit_d["dir_orders"],
                        "site_carts": sit_d["carts"],
                        "site_collects": sit_d["collects"],
                    },
                }
            )
        if rows_out or iid in watched_order:
            link_hourly_board.append(
                {
                    "item_id": iid,
                    "title": link_titles.get(iid, iid),
                    "alias": watched_alias.get(iid, ""),
                    "watched": iid in watched_order,
                    "ztc_campaign_count": len([c for c, iids in camp_to_items.items() if iid in iids]),
                    "rows": rows_out,
                }
            )

    return {
        "shop": active_shop,
        "report_date": target_date,
        "available_dates": available_dates,
        "link_hourly_board": link_hourly_board,
        "ad_hourly": ad_hourly,
        "item_hourly": item_hourly,
        "flow_hourly": flow_hourly,
        "warnings": [
            "小时增量 = 本整点当日累计 − 上一整点当日累计；当日首个整点表示 00:00 至该时刻累计。缺失整点显示 —，不填 0。",
            "口径对照：访客/支付人数/加购/收藏来自生意参谋实时商品榜；搜索访客/搜索成交来自生意参谋单品实时流量来源（手淘搜索=商品及其他+短视频）；直通车花费/直通车加购/点击/成交笔数来自万相台「关键词推广」关联计划实时报表，直通车访客/直通车支付人数优先取生意参谋「关键词推广」来源 UV 与支付买家数。",
        ],
    }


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
) -> dict[str, Any]:
    """Return watched products grouped with all mapped Alimama campaigns (historical + latest live)."""
    active_shop = _default_shop(conn, shop)
    min_d, max_d = _date_bounds(conn, active_shop)
    s = start_date or min_d or ""
    e = end_date or max_d or ""

    watched_info = list_watched_items(conn, active_shop)
    watched_list = watched_info["items"]

    # Latest live snapshot timestamp for alimama.live_campaigns
    latest_live_row = conn.execute(
        """
        SELECT MAX(scope) AS scope
        FROM warehouse_batch
        WHERE shop = ? AND dataset = 'alimama.live_campaigns' AND status = 'matched_count'
        """,
        (active_shop,),
    ).fetchone()
    latest_live_scope = latest_live_row["scope"] if latest_live_row else None

    # Build full campaign catalog (history + status + latest live)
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

    # Item -> campaigns mapping from promo_units
    item_to_camps: dict[str, dict[str, dict[str, Any]]] = {}
    for r in conn.execute(
        """
        SELECT json_extract(attrs, '$.item_id') AS item_id,
               json_extract(attrs, '$.campaign_id') AS campaign_id,
               json_extract(attrs, '$.biz') AS biz,
               json_extract(attrs, '$.campaignName') AS campaign_name,
               json_extract(attrs, '$.on') AS unit_on
        FROM warehouse_entities
        WHERE shop = ? AND dataset = 'alimama.promo_units'
        """,
        (active_shop,),
    ):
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
            "day_budget": _round(st["day_budget"], 2) if (st and st.get("day_budget") is not None) else None,
            "status_observed_at": st["status_observed_at"] if st else None,
            "unit_count": unit_meta["unit_count"] if unit_meta else 0,
            "active_days": int(h["active_days"]) if h else 0,
            "spend": _round(h_spend, 2),
            "impressions": int(round(h_imp)) if h_imp is not None else None,
            "clicks": int(round(h_clk)) if h_clk is not None else None,
            "ctr": _round(_safe_div(h_clk, h_imp), 4),
            "cpc": _round(_safe_div(h_spend, h_clk), 2),
            "cvr": _round(_safe_div(h_ord, h_clk), 4),
            "carts": int(round(h["carts"])) if (h and h["carts"] is not None) else None,
            "collects": int(round(h["collects"])) if (h and h["collects"] is not None) else None,
            "dir_orders": int(round(h["dir_orders"])) if (h and h["dir_orders"] is not None) else None,
            "attributed_amount": _round(h_attr, 2),
            "attributed_orders": int(round(h_ord)) if h_ord is not None else None,
            "roi": _round(_safe_div(h_attr, h_spend), 2),
            "live_observed_at": lv["live_observed_at"] if lv else None,
            "live_spend": _round(l_spend, 2),
            "live_impressions": int(round(l_imp)) if l_imp is not None else None,
            "live_clicks": int(round(l_clk)) if l_clk is not None else None,
            "live_ctr": _round(_safe_div(l_clk, l_imp), 4),
            "live_cpc": _round(_safe_div(l_spend, l_clk), 2),
            "live_carts": int(round(lv["live_carts"])) if (lv and lv["live_carts"] is not None) else None,
            "live_collects": int(round(lv["live_collects"])) if (lv and lv["live_collects"] is not None) else None,
            "live_dir_orders": int(round(lv["live_dir_orders"])) if (lv and lv["live_dir_orders"] is not None) else None,
            "live_attributed": _round(l_attr, 2),
            "live_orders": int(round(l_ord)) if l_ord is not None else None,
            "live_roi": _round(_safe_div(l_attr, l_spend), 2),
        }

    items_out: list[dict[str, Any]] = []
    for w in watched_list:
        iid = str(w["item_id"])
        mapped = dict(item_to_camps.get(iid, {}))
        # Fallback: wholesite campaign title prefix match if not in promo_units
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

        # Aggregate item-level summary & per-scene breakdown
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
            b["spend"] = _round(b["spend"], 2)
            b["attributed_amount"] = _round(b["attributed_amount"], 2)
            b["roi"] = _round(_safe_div(b["attributed_amount"], b["spend"]), 2)
            b["live_spend"] = _round(b["live_spend"], 2)
            b["live_attributed"] = _round(b["live_attributed"], 2)
            b["live_roi"] = _round(_safe_div(b["live_attributed"], b["live_spend"]), 2)
            scene_summary.append(b)
        scene_summary.sort(key=lambda x: (x["live_spend"] or 0, x["spend"] or 0), reverse=True)

        items_out.append(
            {
                "item_id": iid,
                "alias": w.get("alias") or "",
                "title": w.get("title") or iid,
                "qn_state": w.get("qn_state"),
                "added_at": w.get("added_at"),
                "summary": {
                    "campaign_count": len(camp_rows),
                    "active_campaign_count": sum(1 for c in camp_rows if c["display_status"] == "start"),
                    "spend": _round(h_spend, 2),
                    "impressions": h_imp,
                    "clicks": h_clk,
                    "ctr": _round(_safe_div(h_clk, h_imp), 4),
                    "cpc": _round(_safe_div(h_spend, h_clk), 2),
                    "carts": h_carts,
                    "collects": h_cols,
                    "dir_orders": h_dir,
                    "attributed_amount": _round(h_attr, 2),
                    "attributed_orders": h_ord,
                    "roi": _round(_safe_div(h_attr, h_spend), 2),
                    "live_spend": _round(l_spend, 2),
                    "live_impressions": l_imp,
                    "live_clicks": l_clk,
                    "live_ctr": _round(_safe_div(l_clk, l_imp), 4),
                    "live_cpc": _round(_safe_div(l_spend, l_clk), 2),
                    "live_carts": l_carts,
                    "live_collects": l_cols,
                    "live_dir_orders": l_dir,
                    "live_attributed": _round(l_attr, 2),
                    "live_orders": l_ord,
                    "live_roi": _round(_safe_div(l_attr, l_spend), 2),
                },
                "scenes": scene_summary,
                "campaigns": camp_rows,
            }
        )

    return {
        "shop": active_shop,
        "period": {"start_date": s, "end_date": e},
        "latest_live_observed_at": latest_live_scope,
        "watched_count": len(items_out),
        "items": items_out,
        "candidates": watched_info["candidates"],
        "warnings": [
            "商品与计划归属优先取自万相台推广单元映射（alimama.promo_units），全站推广在未同步单元时按计划名中商品 ID 前缀补充匹配。",
            "历史区间指标采用万相台 15 天广告归因口径；盘中实时指标取自最新一次核对完整的实时计划快照，与历史日结不直接相加。",
        ],
    }
