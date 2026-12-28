import json
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import unittest

from scripts.build_shop_dashboard import build_snapshot


SCHEMA = """
CREATE TABLE warehouse_values (
  dataset TEXT, report_date TEXT, scope TEXT, entity_id TEXT, metric TEXT, value NUMERIC,
  title TEXT, observed_at TEXT
);
CREATE TABLE latest_qn_catalog (item_id TEXT, title TEXT, state TEXT);
CREATE TABLE warehouse_coverage (
  dataset TEXT, source TEXT, grain TEXT, boundary TEXT, first_date TEXT, last_date TEXT,
  row_count INTEGER, counted_batches INTEGER, reported_batches INTEGER,
  empty_batches INTEGER, gap_batches INTEGER
);
"""


class ShopDashboardSnapshotTests(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root = Path(self.tmp.name)
        self.project = root / "project"
        (self.project / "src").mkdir(parents=True)
        (self.project / "src" / "data.json").write_text(
            json.dumps({"id": "dashboard:test", "title": "Test"}), encoding="utf-8"
        )

        self.db = root / "shop.sqlite3"
        with sqlite3.connect(self.db) as db:
            db.executescript(SCHEMA)
            values = []
            for day, revenue, spend in (("2026-10-26", 1000, 100), ("2026-10-27", 2000, 200)):
                values.extend([
                    ("sycm.daily_shop", day, "daily", "shop", "payAmt", revenue),
                    ("sycm.daily_shop", day, "daily", "shop", "uv", 10 if day.endswith("26") else 20),
                    ("sycm.daily_shop", day, "daily", "shop", "payByrCnt", 1 if day.endswith("26") else 2),
                    ("sycm.daily_shop", day, "daily", "shop", "payOrdCnt", 2 if day.endswith("26") else 3),
                    ("sycm.daily_shop", day, "daily", "shop", "sucRefundRate", .2),
                    ("alimama.daily_charge", day, "daily", "account", "totalCharge", spend),
                ])
            values.extend([
                ("alimama.daily_charge", "2026-10-26", "daily", "account", "searchCharge", 100),
                ("alimama.daily_charge", "2026-10-26", "daily", "account", "displayCharge", 0),
                ("alimama.daily_charge", "2026-10-26", "daily", "account", "siteSceneCharge", 0),
                ("alimama.daily_charge", "2026-10-26", "daily", "account", "contentSceneCharge", 0),
                ("alimama.daily_charge", "2026-10-27", "daily", "account", "searchCharge", 100),
                ("alimama.daily_charge", "2026-10-27", "daily", "account", "displayCharge", 100),
                ("alimama.daily_charge", "2026-10-27", "daily", "account", "siteSceneCharge", 0),
                ("alimama.daily_charge", "2026-10-27", "daily", "account", "contentSceneCharge", 0),
                ("sycm.daily_items", "2026-10-27", "item", "p1", "payAmt", 3000),
                ("sycm.daily_items", "2026-10-27", "item", "p1", "payItmCnt", 3),
                ("sycm.daily_items", "2026-10-27", "item", "p1", "itmUv", 30),
                ("sycm.daily_items", "2026-10-27", "item", "p1", "payByrCnt", 3),
                ("alimama.daily_items", "2026-10-27", "item", "11:p1", "charge", 500),
                ("alimama.daily_items", "2026-10-27", "item", "11:p1", "alipayInshopAmt", 2000),
                ("alimama.daily_items", "2026-10-27", "item", "11:p1", "click", 100),
                ("alimama.daily_items", "2026-10-27", "item", "11:p1", "adPv", 1000),
                ("sycm.daily_refund_items", "2026-10-27", "item", "p1", "itemCaseEndSucAmt", 300),
                ("sycm.daily_refund_items", "2026-10-27", "item", "p1", "itemCaseEndSucCnt", 1),
                ("alimama.campaigns", "2026-10-27", "campaign", "c1", "charge", 500),
                ("alimama.campaigns", "2026-10-27", "campaign", "c1", "alipayInshopAmt", 2000),
                ("alimama.campaigns", "2026-10-27", "campaign", "c1", "click", 100),
                ("alimama.campaigns", "2026-10-27", "campaign", "c1", "adPv", 1000),
                ("alimama.campaigns", "2026-10-27", "campaign", "c1", "alipayInshopNum", 2),
                ("sycm.daily_categories", "2026-10-27", "category", "cat1", "payAmt", 3000),
                ("sycm.daily_categories", "2026-10-27", "category", "cat1", "payItmCnt", 3),
                ("sycm.daily_categories", "2026-10-27", "category", "cat1", "itmUv", 30),
                ("sycm.live_shop", "2026-11-25", "live", "shop", "payAmt", 50),
                ("sycm.live_shop", "2026-11-25", "live", "shop", "payByrCnt", 1),
                ("sycm.live_shop", "2026-11-25", "live", "shop", "itmUv", 5),
                ("sycm.live_shop", "2026-11-25", "live", "shop", "payRate", .2),
                ("alimama.live_total", "2026-11-25", "live", "account", "charge", 20),
                ("alimama.live_total", "2026-11-25", "live", "account", "alipayInshopAmt", 30),
                ("alimama.live_total", "2026-11-25", "live", "account", "roi", 1.5),
            ])
            db.executemany("INSERT INTO warehouse_values (dataset, report_date, scope, entity_id, metric, value) VALUES (?,?,?,?,?,?)", values)
            db.executemany(
                "INSERT INTO latest_qn_catalog VALUES (?,?,?)",
                [("p1", "测试吹风机", "出售中")],
            )
            db.execute("INSERT INTO warehouse_coverage VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                       ("sycm.daily_shop", "测试源", "店铺 × 日期", "测试口径", "2026-10-26", "2026-10-27", 2, 2, 0, 0, 0))
            db.execute("UPDATE warehouse_values SET title = '关键词推广_测试' WHERE dataset = 'alimama.campaigns'")
            db.execute("UPDATE warehouse_values SET observed_at = '2026-11-25T16:44:12+08:00' WHERE dataset IN ('sycm.live_shop', 'alimama.live_total')")
            db.execute("UPDATE warehouse_values SET title = '电吹风' WHERE dataset = 'sycm.daily_categories'")

    def test_snapshot_is_reproducible_and_keeps_app_identity(self):
        snapshot = build_snapshot(self.db, self.project)
        self.assertEqual(snapshot["id"], "dashboard:test")
        self.assertEqual(snapshot["buildStatus"], "creating")
        daily = snapshot["queries"]["daily_performance"]["rows"]
        self.assertEqual(sum(row["revenue"] for row in daily), 3000)
        self.assertEqual(sum(row["ad_spend"] for row in daily), 300)
        product = snapshot["queries"]["product_performance"]["rows"][0]
        self.assertEqual(product["item_id"], "p1")
        self.assertEqual(product["group"], "吹风机")
        self.assertEqual(product["roas"], 4)
        self.assertEqual(product["refund_share"], .1)
        campaign = snapshot["queries"]["campaign_performance"]["rows"][0]
        self.assertEqual(campaign["type"], "关键词推广")
        self.assertEqual(snapshot["queries"]["live_snapshot"]["rows"][0]["key"], "shopPayAmt")
        self.assertEqual(snapshot["queries"]["coverage"]["rows"][0]["gap_batches"], 0)


if __name__ == "__main__":
    unittest.main()
