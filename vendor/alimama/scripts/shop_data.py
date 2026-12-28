#!/usr/bin/env python3
"""Import previously fetched, read-only SYCM product-ranking snapshots."""

import argparse
import json
import math
import sqlite3
from datetime import datetime
from pathlib import Path

DEFAULT_DB = Path(__file__).resolve().parent.parent / "data" / "shop_data.sqlite3"
SOURCE = "生意参谋 / 商品排行 / 实时 / 全部商品"
# Source codes are retained. Ratios are stored as fractions (0.03 is 3%).
METRICS = (
    ("itmUv", "商品访客数", "人"), ("itmPv", "商品浏览量", "次"),
    ("payAmt", "支付金额", "元"), ("payByrCnt", "支付买家数", "人"),
    ("payItmCnt", "支付件数", "件"), ("payRate", "支付转化率", "比例"),
    ("itemCartCnt", "商品加购件数", "件"), ("itemCartByrCnt", "商品加购人数", "人"),
    ("itemCltByrCnt", "商品收藏人数", "人"), ("payPct", "支付客单价", "元/人"),
    ("visitCartRate", "访问加购率", "比例"), ("visitCltRate", "访问收藏率", "比例"),
    ("taoSeUv", "淘内搜索访客数（字段释义待核对）", "人"),
    ("taoRecUv", "淘内推荐访客数（字段释义待核对）", "人"),
)
RANK_OPTIONS = frozenset(code for code, _, _ in METRICS) - {"payPct", "taoSeUv", "taoRecUv"}
DATASETS = (
    ("sycm.live_item_rank", SOURCE, "店铺 × 统计时点 × 商品", "当天累计；榜单按访客数最多 500 款，不等于商品主档"),
    ("qn.item_catalog", "千牛 / 商品管理", "店铺 × 商品", "全店覆盖的对账基准；待验证翻页和在售范围"),
    ("sycm.daily_items", "生意参谋 / 商品排行 / 日期档", "店铺 × 日期 × 商品", "与实时榜不同；待验证可回补区间和商品覆盖"),
    ("sycm.daily_shop", "生意参谋 / 店铺大盘", "店铺 × 日期", "店铺访客不能用逐商品访客直接相加；未入库"),
    ("sycm.item_detail", "生意参谋 / 商品 360", "商品 × 统计档", "流量来源、退款、SKU 销售与库存；未上榜商品的当天指标待验证"),
    ("alimama.campaigns", "万相台 / 推广", "账户 × 计划 × 统计档", "花费、曝光、点击、广告归因成交；未入库，不能当作全店成交"),
    ("sycm.trade_refund", "生意参谋 / 交易与售后", "订单行或售后单", "待明确取数及脱敏范围；首批不含买家资料"),
    ("sycm.other_reports", "生意参谋 / 其他报表", "以各报表为准", "客服、内容、直播、品类等；只列为候选，未入库"),
)
SCHEMA = """
CREATE TABLE IF NOT EXISTS dataset_catalog (
    dataset TEXT PRIMARY KEY, source TEXT NOT NULL, grain TEXT NOT NULL, boundary TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS live_item_batch (
    shop_id TEXT NOT NULL, shop_name TEXT NOT NULL,
    snapshot_at TEXT NOT NULL, fetched_at TEXT, report_date TEXT NOT NULL,
    declared_count INTEGER NOT NULL, row_count INTEGER NOT NULL,
    PRIMARY KEY (shop_id, snapshot_at), CHECK (row_count >= 0 AND row_count <= declared_count)
);
CREATE TABLE IF NOT EXISTS live_item (
    shop_id TEXT NOT NULL, snapshot_at TEXT NOT NULL, item_id TEXT NOT NULL,
    title TEXT NOT NULL, position INTEGER NOT NULL, PRIMARY KEY (shop_id, snapshot_at, item_id),
    UNIQUE (shop_id, snapshot_at, position),
    FOREIGN KEY (shop_id, snapshot_at) REFERENCES live_item_batch(shop_id, snapshot_at)
);
CREATE TABLE IF NOT EXISTS live_item_metric (
    shop_id TEXT NOT NULL, snapshot_at TEXT NOT NULL, item_id TEXT NOT NULL,
    metric_code TEXT NOT NULL, value NUMERIC NOT NULL, comparison_raw NUMERIC,
    PRIMARY KEY (shop_id, snapshot_at, item_id, metric_code),
    FOREIGN KEY (shop_id, snapshot_at, item_id) REFERENCES live_item(shop_id, snapshot_at, item_id)
);
-- Keep the legacy price_observed_at column name; it now stores observation time for the ranking page.
CREATE TABLE IF NOT EXISTS live_item_rank_evidence (
    shop_id TEXT NOT NULL, snapshot_at TEXT NOT NULL,
    price_observed_at TEXT NOT NULL, display_time TEXT NOT NULL, options_json TEXT NOT NULL,
    PRIMARY KEY (shop_id, snapshot_at),
    FOREIGN KEY (shop_id, snapshot_at) REFERENCES live_item_batch(shop_id, snapshot_at) ON DELETE CASCADE
);
CREATE TABLE IF NOT EXISTS live_item_rank_pages (
    shop_id TEXT NOT NULL, snapshot_at TEXT NOT NULL, page_number INTEGER NOT NULL,
    source_at TEXT NOT NULL, observed_at TEXT NOT NULL, display_time TEXT NOT NULL, row_count INTEGER NOT NULL,
    PRIMARY KEY (shop_id, snapshot_at, page_number),
    FOREIGN KEY (shop_id, snapshot_at) REFERENCES live_item_rank_evidence(shop_id, snapshot_at) ON DELETE CASCADE
);
-- Retained for existing snapshots. New imports never write price evidence.
CREATE TABLE IF NOT EXISTS live_item_price_display (
    shop_id TEXT NOT NULL, snapshot_at TEXT NOT NULL, item_id TEXT NOT NULL,
    price_star_display TEXT NOT NULL, coupon_price_display TEXT NOT NULL,
    PRIMARY KEY (shop_id, snapshot_at, item_id),
    FOREIGN KEY (shop_id, snapshot_at, item_id) REFERENCES live_item(shop_id, snapshot_at, item_id) ON DELETE CASCADE
);
CREATE TABLE IF NOT EXISTS metric_dictionary (
    metric_code TEXT PRIMARY KEY, name TEXT NOT NULL, unit TEXT NOT NULL
);
CREATE VIEW IF NOT EXISTS collection_coverage AS
SELECT c.*, CASE WHEN dataset = 'sycm.live_item_rank' AND EXISTS (SELECT 1 FROM live_item_batch)
       THEN '已入库（实时榜快照）' ELSE '未入库' END AS status,
       CASE WHEN dataset = 'sycm.live_item_rank' THEN (SELECT MAX(snapshot_at) FROM live_item_batch) END AS latest_snapshot_at,
       CASE WHEN dataset = 'sycm.live_item_rank' THEN (SELECT COUNT(*) FROM live_item) END AS stored_item_snapshots
FROM dataset_catalog AS c;
"""


def number_or_none(value):
    if type(value) in (int, float) and math.isfinite(value):
        return value
    return None


def platform_id(value):
    if type(value) not in (str, int) or not str(value).isascii() or not str(value).isdigit():
        raise ValueError("商品或店铺标识缺失或无效")
    return str(value)


def parse_snapshot(response):
    if "code" in response:
        if response["code"] != 0:
            raise ValueError("平台请求未成功，禁止入库")
        response = response["data"]
    timestamp = datetime.strptime(response["updateTime"], "%Y-%m-%d %H:%M:%S")
    snapshot_at = timestamp.isoformat(timespec="seconds") + "+08:00"
    declared_count = response["data"]["recordCount"]
    entries = response["data"]["data"]
    if type(declared_count) is not int or not isinstance(entries, list) or not 0 < len(entries) <= declared_count:
        raise ValueError("未取得有效榜单；不能将缺失当作零")
    items, metrics, seen, shops = [], [], set(), set()
    for position, row in enumerate(entries, 1):
        item = row["item"]
        item_id = platform_id(item["itemId"])
        title = item["title"]
        if item_id in seen or not isinstance(title, str) or not title.strip():
            raise ValueError("商品重复或标题缺失；请检查源数据")
        seen.add(item_id)
        shops.add(platform_id(row["sellerId"]["value"]))
        items.append((item_id, title, position))
        row_metrics = []
        for code, _, _ in METRICS:
            raw = row.get(code) or {}
            value = number_or_none(raw.get("value"))
            if value is not None:
                row_metrics.append((item_id, code, value, number_or_none(raw.get("cycleCrc"))))
        if not any(metric[1] == "itmUv" for metric in row_metrics):
            raise ValueError("缺少实时榜核心指标商品访客数，不能入库")
        metrics.extend(row_metrics)
    if len(shops) != 1:
        raise ValueError("快照含多个店铺标识，不能作为单店数据入库")
    return shops.pop(), snapshot_at, timestamp.date().isoformat(), declared_count, items, metrics


def init_schema(db):
    columns = ",\n".join(f"MAX(CASE WHEN m.metric_code = '{code}' THEN m.value END) AS {code}" for code, *_ in METRICS)
    # Schema and catalog contain only constant, application-owned values.
    db.execute("PRAGMA foreign_keys = ON")
    db.executescript(SCHEMA + f"""
    CREATE VIEW IF NOT EXISTS live_item_snapshot AS
    SELECT b.shop_name, b.shop_id, b.report_date, b.snapshot_at, b.fetched_at,
           b.declared_count, b.row_count, (b.row_count = b.declared_count) AS covers_returned_rank,
           i.position, i.item_id, i.title,
           {columns}
    FROM live_item AS i JOIN live_item_batch AS b USING (shop_id, snapshot_at)
    LEFT JOIN live_item_metric AS m USING (shop_id, snapshot_at, item_id)
    GROUP BY i.shop_id, i.snapshot_at, i.item_id;
    """)
    with db:
        db.executemany("INSERT OR IGNORE INTO dataset_catalog VALUES (?,?,?,?)", DATASETS)
        db.executemany("INSERT OR IGNORE INTO metric_dictionary VALUES (?,?,?)", METRICS)


def save(db, response, shop_name, fetched_at=None):
    shop, at, day, count, items, metrics = parse_snapshot(response)
    evidence = None
    pages = []
    if "options" in response:
        options, display = response["options"], response["display"]
        if not isinstance(options, dict) or options.keys() != RANK_OPTIONS or not all(isinstance(v, str) and v for v in options.values()):
            raise ValueError("实时指标选择器覆盖未确认")
        observed_at = datetime.fromisoformat(display["observed_at"].replace("Z", "+00:00"))
        display_time = display["display_time"]
        if (observed_at.utcoffset() is None or not isinstance(display_time, str) or not display_time.strip()
                or len(items) != count or [x["id"] for x in display["rows"]] != [x[0] for x in items]):
            raise ValueError("页面时间或商品与完整榜单不符")
        fetched_at = observed_at.astimezone(datetime.fromisoformat(at).tzinfo).isoformat(timespec="seconds")
        evidence = (fetched_at, display_time, json.dumps(options, ensure_ascii=False))
        if "pages" in display:
            source_base = datetime.fromisoformat(at)
            previous = source_base
            covered = []
            if not isinstance(display["pages"], list) or len(display["pages"]) < 2:
                raise ValueError("分页证据不完整")
            for n, page in enumerate(display["pages"], 1):
                source = datetime.strptime(page["source_time"], "%Y-%m-%d %H:%M:%S").replace(tzinfo=source_base.tzinfo)
                observed = datetime.fromisoformat(page["observed_at"].replace("Z", "+00:00"))
                label = page["display_time"]
                page_ids = [x["id"] for x in page["rows"]]
                if ((n == 1 and source != source_base) or source.date() != source_base.date() or source < previous
                        or (source - source_base).total_seconds() > 60 or observed.utcoffset() is None
                        or not isinstance(label, str) or not label.strip() or not page_ids):
                    raise ValueError("分页统计时间或页面证据无效")
                covered.extend(page_ids)
                pages.append((shop, at, n, source.isoformat(timespec="seconds"),
                              observed.astimezone(source_base.tzinfo).isoformat(timespec="seconds"), label, len(page_ids)))
                previous = source
            if covered != [x[0] for x in items]:
                raise ValueError("分页商品顺序或数量与完整榜单不符")
    init_schema(db)
    with db:
        prior = db.execute("SELECT row_count, declared_count FROM live_item_batch WHERE shop_id=? AND snapshot_at=?", (shop, at)).fetchone()
        if prior:
            if prior[0] == prior[1] and len(items) < prior[0]:
                return f"{at}：保留已完整入库的榜单（{prior[0]} 条）"
            if evidence is None and db.execute("SELECT 1 FROM live_item_rank_evidence WHERE shop_id=? AND snapshot_at=?", (shop, at)).fetchone():
                return f"{at}：保留已核验可选指标的完整榜单"
            # Deleting/replacing this source timestamp would also delete its historical price evidence.
            if (db.execute("SELECT 1 FROM live_item_price_display WHERE shop_id=? AND snapshot_at=? LIMIT 1", (shop, at)).fetchone()
                    or db.execute("SELECT 1 FROM live_item_metric WHERE shop_id=? AND snapshot_at=? AND metric_code IN ('liveStarLevel','itmDstPrice') LIMIT 1", (shop, at)).fetchone()):
                return f"{at}：保留已有历史价格证据的榜单；后续新时间点不再写入价格指标"
            db.execute("DELETE FROM live_item_metric WHERE shop_id=? AND snapshot_at=?", (shop, at))
            db.execute("DELETE FROM live_item WHERE shop_id=? AND snapshot_at=?", (shop, at))
            db.execute("DELETE FROM live_item_batch WHERE shop_id=? AND snapshot_at=?", (shop, at))
        db.execute("INSERT INTO live_item_batch VALUES (?,?,?,?,?,?,?)", (shop, shop_name, at, fetched_at, day, count, len(items)))
        db.executemany("INSERT INTO live_item VALUES (?,?,?,?,?)", ((shop, at, *row) for row in items))
        db.executemany("INSERT INTO live_item_metric VALUES (?,?,?,?,?,?)", ((shop, at, *row) for row in metrics))
        if evidence:
            db.execute("INSERT INTO live_item_rank_evidence VALUES (?,?,?,?,?)", (shop, at, *evidence))
            db.executemany("INSERT INTO live_item_rank_pages VALUES (?,?,?,?,?,?,?)", pages)
    return f"{shop_name} {at}：{len(items)}/{count} 条，{len(metrics)} 个指标值（仅实时榜）"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("snapshot", type=Path, help="已授权的生意参谋全商品实时榜 JSON 文件")
    parser.add_argument("--shop-name", required=True)
    parser.add_argument("--db", type=Path, default=DEFAULT_DB)
    parser.add_argument("--fetched-at", help="可选：实际采集时间（ISO 8601，含时区）")
    args = parser.parse_args()
    response = json.loads(args.snapshot.read_text(encoding="utf-8"))
    fetched_at = None
    if args.fetched_at:
        captured = datetime.fromisoformat(args.fetched_at)
        if captured.utcoffset() is None:
            parser.error("--fetched-at 必须包含时区")
        fetched_at = captured.isoformat(timespec="seconds")
    parse_snapshot(response)  # Reject invalid input before creating a file.
    args.db.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    args.db.touch(mode=0o600, exist_ok=True)
    with sqlite3.connect(args.db) as db:
        print(save(db, response, args.shop_name, fetched_at))


if __name__ == "__main__":
    main()
