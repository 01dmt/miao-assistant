#!/usr/bin/env python3
"""Build the reviewed data snapshot for the local shop dashboard.

The dashboard itself lives under the Git-ignored ``reports/`` directory. This
script only reads the local SQLite warehouse and writes reviewed aggregate rows
plus reproducible SQL into that dashboard project.
"""

from __future__ import annotations

import argparse
from datetime import datetime
import json
from pathlib import Path
import sqlite3


ROOT = Path(__file__).resolve().parents[1]
DEFAULT_DB = ROOT / "data" / "shop_data.sqlite3"
DEFAULT_PROJECT = ROOT / "reports" / "shop-dashboard"
CN = "+08:00"


DAILY_SQL = """
WITH shop AS (
  SELECT report_date,
         MAX(CASE WHEN metric = 'payAmt' THEN value END) AS revenue,
         MAX(CASE WHEN metric = 'uv' THEN value END) AS visits,
         MAX(CASE WHEN metric = 'payByrCnt' THEN value END) AS buyers,
         MAX(CASE WHEN metric = 'payOrdCnt' THEN value END) AS orders,
         MAX(CASE WHEN metric = 'sucRefundRate' THEN value END) AS refund_rate
  FROM warehouse_values
  WHERE dataset = 'sycm.daily_shop'
  GROUP BY report_date
), ads AS (
  SELECT report_date,
         MAX(CASE WHEN metric = 'totalCharge' THEN value END) AS ad_spend
  FROM warehouse_values
  WHERE dataset = 'alimama.daily_charge'
  GROUP BY report_date
)
SELECT s.report_date,
       ROUND(s.revenue, 2) AS revenue,
       ROUND(a.ad_spend, 2) AS ad_spend,
       ROUND(s.revenue / NULLIF(a.ad_spend, 0), 4) AS roas,
       s.visits, s.buyers, s.orders,
       ROUND(s.refund_rate, 6) AS refund_rate
FROM shop s
JOIN ads a USING (report_date)
ORDER BY s.report_date
""".strip()

CHANNEL_SQL = """
SELECT '搜索推广' AS channel,
       ROUND(SUM(CASE WHEN metric = 'searchCharge' THEN value ELSE 0 END), 2) AS spend
FROM warehouse_values WHERE dataset = 'alimama.daily_charge'
UNION ALL
SELECT '展示推广', ROUND(SUM(CASE WHEN metric = 'displayCharge' THEN value ELSE 0 END), 2)
FROM warehouse_values WHERE dataset = 'alimama.daily_charge'
UNION ALL
SELECT '全站推广', ROUND(SUM(CASE WHEN metric = 'siteSceneCharge' THEN value ELSE 0 END), 2)
FROM warehouse_values WHERE dataset = 'alimama.daily_charge'
UNION ALL
SELECT '内容推广', ROUND(SUM(CASE WHEN metric = 'contentSceneCharge' THEN value ELSE 0 END), 2)
FROM warehouse_values WHERE dataset = 'alimama.daily_charge'
""".strip()

PRODUCT_SQL = """
WITH sales AS (
  SELECT entity_id AS item_id,
         MAX(title) AS sales_title,
         SUM(CASE WHEN metric = 'payAmt' THEN value ELSE 0 END) AS revenue,
         SUM(CASE WHEN metric = 'payItmCnt' THEN value ELSE 0 END) AS units,
         SUM(CASE WHEN metric = 'itmUv' THEN value ELSE 0 END) AS visitors,
         SUM(CASE WHEN metric = 'payByrCnt' THEN value ELSE 0 END) AS buyers
  FROM warehouse_values
  WHERE dataset = 'sycm.daily_items'
  GROUP BY entity_id
), ads AS (
  SELECT CASE WHEN instr(entity_id, ':') > 0
              THEN substr(entity_id, instr(entity_id, ':') + 1)
              ELSE entity_id END AS item_id,
         MAX(title) AS ad_title,
         SUM(CASE WHEN metric = 'charge' THEN value ELSE 0 END) AS ad_spend,
         SUM(CASE WHEN metric = 'alipayInshopAmt' THEN value ELSE 0 END) AS attributed_amount,
         SUM(CASE WHEN metric = 'click' THEN value ELSE 0 END) AS clicks,
         SUM(CASE WHEN metric = 'adPv' THEN value ELSE 0 END) AS impressions
  FROM warehouse_values
  WHERE dataset = 'alimama.daily_items'
  GROUP BY 1
), refunds AS (
  SELECT entity_id AS item_id,
         SUM(CASE WHEN metric = 'itemCaseEndSucAmt' THEN value ELSE 0 END) AS refund_amount,
         SUM(CASE WHEN metric = 'itemCaseEndSucCnt' THEN value ELSE 0 END) AS refund_units
  FROM warehouse_values
  WHERE dataset = 'sycm.daily_refund_items'
  GROUP BY entity_id
), base AS (
  SELECT item_id FROM sales
  UNION SELECT item_id FROM ads
  UNION SELECT item_id FROM refunds
)
SELECT b.item_id,
       COALESCE(s.sales_title, a.ad_title, c.title, b.item_id) AS title,
       c.state AS status,
       ROUND(COALESCE(s.revenue, 0), 2) AS revenue,
       ROUND(COALESCE(s.units, 0), 0) AS units,
       ROUND(COALESCE(s.visitors, 0), 0) AS visitors,
       ROUND(COALESCE(s.buyers, 0), 0) AS buyers,
       ROUND(COALESCE(a.ad_spend, 0), 2) AS ad_spend,
       ROUND(COALESCE(a.attributed_amount, 0), 2) AS attributed_amount,
       ROUND(COALESCE(a.clicks, 0), 0) AS clicks,
       ROUND(COALESCE(a.impressions, 0), 0) AS impressions,
       ROUND(COALESCE(r.refund_amount, 0), 2) AS refund_amount,
       ROUND(COALESCE(r.refund_units, 0), 0) AS refund_units
FROM base b
LEFT JOIN sales s USING (item_id)
LEFT JOIN ads a USING (item_id)
LEFT JOIN refunds r USING (item_id)
LEFT JOIN latest_qn_catalog c ON c.item_id = b.item_id
""".strip()

CAMPAIGN_SQL = """
SELECT entity_id AS campaign_id,
       MAX(title) AS campaign,
       ROUND(SUM(CASE WHEN metric = 'charge' THEN value ELSE 0 END), 2) AS spend,
       ROUND(SUM(CASE WHEN metric = 'alipayInshopAmt' THEN value ELSE 0 END), 2) AS attributed_amount,
       ROUND(SUM(CASE WHEN metric = 'click' THEN value ELSE 0 END), 0) AS clicks,
       ROUND(SUM(CASE WHEN metric = 'adPv' THEN value ELSE 0 END), 0) AS impressions,
       ROUND(SUM(CASE WHEN metric = 'alipayInshopNum' THEN value ELSE 0 END), 0) AS orders,
       COUNT(DISTINCT report_date) AS active_days
FROM warehouse_values
WHERE dataset = 'alimama.campaigns'
GROUP BY entity_id
ORDER BY spend DESC
""".strip()

CATEGORY_SQL = """
SELECT entity_id AS category_id, MAX(title) AS category,
       ROUND(SUM(CASE WHEN metric = 'payAmt' THEN value ELSE 0 END), 2) AS revenue,
       ROUND(SUM(CASE WHEN metric = 'payItmCnt' THEN value ELSE 0 END), 0) AS units,
       ROUND(SUM(CASE WHEN metric = 'itmUv' THEN value ELSE 0 END), 0) AS visitors
FROM warehouse_values
WHERE dataset = 'sycm.daily_categories'
  AND title IN ('电吹风', '补差价/邮费', '蒸汽刷/手持挂烫机/美衣夹', '加湿器')
GROUP BY entity_id
ORDER BY revenue DESC
""".strip()

COVERAGE_SQL = """
SELECT dataset, source, grain, boundary, first_date, last_date,
       row_count, counted_batches, reported_batches, empty_batches, gap_batches
FROM warehouse_coverage
ORDER BY gap_batches DESC, dataset
""".strip()

LIVE_SQL = """
WITH shop AS (
  SELECT report_date, observed_at, metric, value
  FROM warehouse_values
  WHERE dataset = 'sycm.live_shop'
), ads AS (
  SELECT report_date, observed_at, metric, value
  FROM warehouse_values
  WHERE dataset = 'alimama.live_total'
)
SELECT 'shopPayAmt' AS key, '今日支付金额' AS label, value, 'CNY' AS unit,
       observed_at, report_date FROM shop WHERE metric = 'payAmt'
UNION ALL
SELECT 'shopBuyers', '今日支付买家数', value, '人', observed_at, report_date
FROM shop WHERE metric = 'payByrCnt'
UNION ALL
SELECT 'shopVisitors', '今日商品访客数', value, '人', observed_at, report_date
FROM shop WHERE metric = 'itmUv'
UNION ALL
SELECT 'shopPayRate', '今日支付转化率', value, 'ratio', observed_at, report_date
FROM shop WHERE metric = 'payRate'
UNION ALL
SELECT 'adSpendToday', '今日万相台花费', value, 'CNY', observed_at, report_date
FROM ads WHERE metric = 'charge'
UNION ALL
SELECT 'adAttributedToday', '今日广告归因支付额', value, 'CNY', observed_at, report_date
FROM ads WHERE metric = 'alipayInshopAmt'
UNION ALL
SELECT 'adRoasToday', '今日广告 ROAS', value, 'x', observed_at, report_date
FROM ads WHERE metric = 'roi'
""".strip()


def rows(conn: sqlite3.Connection, sql: str) -> list[dict]:
    cursor = conn.execute(sql)
    columns = [item[0] for item in cursor.description]
    return [dict(zip(columns, row)) for row in cursor.fetchall()]


def compact_number(value: float, digits: int = 2) -> float:
    return round(float(value), digits)


def infer_product_group(title: str) -> str:
    if "补差价" in title:
        return "补差价"
    if "挂烫机" in title or "熨烫机" in title or "熨斗" in title:
        return "挂烫机"
    if "立式" in title:
        return "立式吹风机"
    if "吹风" in title or "风筒" in title:
        return "吹风机"
    if "夜灯" in title or "灯" in title:
        return "灯具"
    return "其他"


def infer_campaign_type(title: str) -> str:
    for prefix, label in (
        ("关键词", "关键词推广"),
        ("人群", "人群推广"),
        ("货品", "货品全站推广"),
        ("相似品", "相似品跟投"),
        ("超级短视频", "超级短视频"),
    ):
        if title.startswith(prefix):
            return label
    return "其他"


def source(label: str, sql: str, executed_at: str, tables: list[str], filters: list[str],
           caveats: list[str], definitions: list[dict], methods: list[dict]) -> dict:
    return {
        "label": label,
        "sql": sql,
        "executedAt": executed_at,
        "tables": tables,
        "files": ["data/shop_data.sqlite3"],
        "filters": filters,
        "caveats": caveats,
        "metricDefinitions": definitions,
        "methods": methods,
    }


def build_snapshot(db_path: Path, project_dir: Path) -> dict:
    data_path = project_dir / "src" / "data.json"
    existing = json.loads(data_path.read_text(encoding="utf-8"))
    with sqlite3.connect(db_path) as conn:
        daily = rows(conn, DAILY_SQL)
        channels = rows(conn, CHANNEL_SQL)
        products = rows(conn, PRODUCT_SQL)
        campaigns = rows(conn, CAMPAIGN_SQL)
        categories = rows(conn, CATEGORY_SQL)
        coverage = rows(conn, COVERAGE_SQL)
        live = rows(conn, LIVE_SQL)

    channel_total = sum(float(row["spend"]) for row in channels)
    for row in channels:
        row["share"] = round(float(row["spend"]) / channel_total, 6) if channel_total else None

    for row in products:
        row["group"] = infer_product_group(str(row["title"]))
        row["roas"] = (round(float(row["attributed_amount"]) / float(row["ad_spend"]), 4)
                       if float(row["ad_spend"]) else None)
        row["refund_share"] = (round(float(row["refund_amount"]) / float(row["revenue"]), 6)
                               if float(row["revenue"]) else None)

    for row in campaigns:
        row["type"] = infer_campaign_type(str(row["campaign"]))
        row["roas"] = (round(float(row["attributed_amount"]) / float(row["spend"]), 4)
                       if float(row["spend"]) else None)

    category_total = sum(float(row["revenue"]) for row in categories)
    for row in categories:
        row["share"] = round(float(row["revenue"]) / category_total, 6) if category_total else None

    live_by_key = {row["key"]: row for row in live}
    observed_values = [row["observed_at"] for row in live if row.get("observed_at")]
    generated_at = max(observed_values) if observed_values else datetime.now().astimezone().isoformat(timespec="seconds")

    daily_source = source(
        "SQLite · 生意参谋店铺日报 + 万相台花费汇总",
        DAILY_SQL,
        generated_at,
        ["warehouse_values", "warehouse_batch"],
        ["report_date 2026-10-26 至 2026-11-24；历史日结，不含 11 月 25 日盘中口径"],
        [
            "支付额来自生意参谋店铺日报；万相台花费来自账户日报。",
            "综合 ROAS = 全店支付额 ÷ 万相台总花费，是跨平台近似经营指标，不等同于平台归因 ROI。",
        ],
        [
            {"label": "全店支付额", "field": "revenue", "definition": "生意参谋店铺日报 payAmt 的 30 天加总。", "formula": "SUM(payAmt)", "componentIds": ["shop-kpi-revenue", "shop-trend"]},
            {"label": "万相台花费", "field": "ad_spend", "definition": "万相台账户日报 totalCharge 的 30 天加总。", "formula": "SUM(totalCharge)", "componentIds": ["shop-kpi-spend", "shop-trend"]},
            {"label": "综合 ROAS", "field": "roas", "definition": "全店支付额除以万相台总花费；用于观察整体投放杠杆，不是平台归因 ROI。", "formula": "SUM(revenue) / SUM(ad_spend)", "componentIds": ["shop-kpi-roas"]},
            {"label": "成交订单", "field": "orders", "definition": "生意参谋店铺日报 payOrdCnt 的 30 天加总。", "formula": "SUM(payOrdCnt)", "componentIds": ["shop-kpi-orders"]},
        ],
        [
            {"language": "python", "code": "按 report_date 透视 sycm.daily_shop 与 alimama.daily_charge，计算每日 revenue、adSpend、roas。"},
            {"language": "javascript", "code": "KPI 使用全部 30 行加总；近 7 天与再前 7 天对比分别使用最后 7 行和其前 7 行。"},
        ],
    )

    snapshot_queries = {
        "daily_performance": {
            "rows": daily,
            "source": daily_source,
            "methods": daily_source["methods"],
        },
        "channel_performance": {
            "rows": channels,
            "source": source(
                "SQLite · 万相台账户花费分项",
                CHANNEL_SQL,
                generated_at,
                ["warehouse_values"],
                ["2026-10-26 至 2026-11-24，按互斥的账户花费分项求和"],
                ["只使用 searchCharge、displayCharge、siteSceneCharge、contentSceneCharge 四项；不把别名分项重复相加。"],
                [{"label": "渠道花费", "field": "spend", "definition": "万相台账户日报中对应渠道分项的 30 天加总。", "formula": "SUM(channel charge)"},
                 {"label": "渠道占比", "field": "share", "definition": "渠道花费除以四项合计。", "formula": "spend / SUM(spend)", "componentIds": ["shop-channel"]}],
                [{"language": "python", "code": "按四个互斥花费分项聚合，并计算 share。"}],
            ),
        },
        "product_performance": {
            "rows": products,
            "source": source(
                "SQLite · 生意参谋商品排行 + 万像台商品推广 + 退款汇总 + 千牛主档",
                PRODUCT_SQL,
                generated_at,
                ["warehouse_values", "latest_qn_catalog"],
                ["2026-10-26 至 2026-11-24；商品维度按可用报表覆盖"],
                [
                    "销售来自生意参谋历史商品排行；广告来自万相台商品推广，仅商品子类型的 promotionId 作为商品 ID。",
                    "退款额来自商品退款汇总 itemCaseEndSucAmt，退款额占支付额是比值，不是退款成功率。",
                    "千牛主档只用于状态，不代表商品一定在广告中出量。",
                ],
                [
                    {"label": "商品支付额", "field": "revenue", "definition": "对应商品在生意参谋商品排行中的 30 天支付金额。", "formula": "SUM(payAmt)"},
                    {"label": "推广花费", "field": "ad_spend", "definition": "对应商品在万相台商品推广报表中的 30 天花费。", "formula": "SUM(charge)"},
                    {"label": "广告 ROAS", "field": "roas", "definition": "万相台 15 天归因支付额除以推广花费。", "formula": "SUM(alipayInshopAmt) / SUM(charge)", "componentIds": ["shop-products"]},
                    {"label": "退款额占支付额", "field": "refund_share", "definition": "商品退款成功金额除以同商品生意参谋支付额；分母缺失时不计算。", "formula": "refund_amount / revenue", "componentIds": ["shop-products"]},
                ],
                [{"language": "python", "code": "按商品 ID 合并销售、广告、退款和千牛状态；广告 ID 去除“11:”前缀后匹配。"}],
            ),
        },
        "campaign_performance": {
            "rows": campaigns,
            "source": source(
                "SQLite · 万相台计划日报",
                CAMPAIGN_SQL,
                generated_at,
                ["warehouse_values"],
                ["2026-10-26 至 2026-11-24；15 天广告归因口径"],
                ["计划名按关键词、人群、货品全站、相似品、超级短视频归类；计划首日、末日出量天数不同。"],
                [{"label": "计划花费", "field": "spend", "definition": "计划维度 charge 的 30 天加总。", "formula": "SUM(charge)"},
                 {"label": "计划 ROAS", "field": "roas", "definition": "计划归因支付额除以计划花费。", "formula": "SUM(alipayInshopAmt) / SUM(charge)", "componentIds": ["shop-campaigns", "shop-kpi-roas"]}],
                [{"language": "python", "code": "按 campaign_id 聚合；从计划名称前缀推导计划类型。"}],
            ),
        },
        "category_performance": {
            "rows": categories,
            "source": source(
                "SQLite · 生意参谋品类排行（仅叶子类目）",
                CATEGORY_SQL,
                generated_at,
                ["warehouse_values"],
                ["2026-10-26 至 2026-11-24；只保留不重叠的叶子类目"],
                ["源报表父子类目并存；查询排除了个人护理/保健/按摩器材、其他、生活电器等父级，避免重复加总。"],
                [{"label": "品类支付额", "field": "revenue", "definition": "叶子品类 30 天支付额。", "formula": "SUM(payAmt)"}],
                [{"language": "sql", "code": "WHERE title IN ('电吹风', '补差价/邮费', '蒸汽刷/手持挂烫机/美衣夹', '加湿器')"}],
            ),
        },
        "coverage": {
            "rows": coverage,
            "source": source(
                "SQLite · 数据集覆盖视图",
                COVERAGE_SQL,
                generated_at,
                ["warehouse_coverage", "warehouse_batch"],
                ["截至 2026-11-25 本地数据库状态"],
                ["gap_batches 包含 missing、partial、error 批次；没有行不等于平台值为零。"],
                [{"label": "缺口批次", "field": "gap_batches", "definition": "数据集中 missing、partial、error 状态的批次数量。", "componentIds": ["shop-coverage"]}],
                [{"language": "sql", "code": "直接读取 warehouse_coverage 的覆盖与缺口汇总。"}],
            ),
        },
        "live_snapshot": {
            "rows": live,
            "source": source(
                "SQLite · 生意参谋实时概况 + 万相台实时合计",
                LIVE_SQL,
                generated_at,
                ["warehouse_values"],
                ["2026-11-25 盘中快照；两个来源的采集时间不同"],
                ["盘中累计不能与历史日结相加；生意参谋 16:26:38 与万相台 16:44:12 不是同一时点。"],
                [{"label": "今日实时支付额", "field": "value", "definition": "生意参谋实时概况在 16:26:38 的当日累计 payAmt。", "componentIds": ["shop-kpi-live"]},
                 {"label": "今日万相台花费", "field": "value", "definition": "万相台账户实时合计在 16:44:12 的当日累计 charge。", "componentIds": ["shop-live-strip"]}],
                [{"language": "python", "code": "将实时来源的指标行统一成 key、label、value、unit、observedAt。"}],
            ),
        },
    }

    snapshot = {
        **existing,
        "title": "索利诺旗舰店 · 店铺增长总览",
        "status": "reviewed",
        "generatedAt": generated_at,
        "surface": "dashboard",
        "buildStatus": "creating",
        "filters": [],
        "queries": snapshot_queries,
        "exportPreferences": existing.get("exportPreferences", {"selected": None, "destinations": []}),
    }
    return snapshot


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", type=Path, default=DEFAULT_DB)
    parser.add_argument("--project-dir", type=Path, default=DEFAULT_PROJECT)
    args = parser.parse_args()

    snapshot = build_snapshot(args.db.resolve(), args.project_dir.resolve())
    data_path = args.project_dir / "src" / "data.json"
    data_path.write_text(json.dumps(snapshot, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    sql_path = args.project_dir / "src" / "content" / "dashboard" / "reviewed-queries.sql"
    sql_path.parent.mkdir(parents=True, exist_ok=True)
    sql_text = "\n\n".join(
        f"-- {name}\n{sql}" for name, sql in (
            ("daily_performance", DAILY_SQL),
            ("channel_performance", CHANNEL_SQL),
            ("product_performance", PRODUCT_SQL),
            ("campaign_performance", CAMPAIGN_SQL),
            ("category_performance", CATEGORY_SQL),
            ("coverage", COVERAGE_SQL),
            ("live_snapshot", LIVE_SQL),
        )
    )
    sql_path.write_text(sql_text + "\n", encoding="utf-8")

    counts = {name: len(query["rows"]) for name, query in snapshot["queries"].items()}
    print(json.dumps({"data": str(data_path), "sql": str(sql_path), "rows": counts,
                      "generatedAt": snapshot["generatedAt"]}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
