from datetime import date
import http.client
import json
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import threading
import unittest

from scripts import shop_dashboard, shop_query, sync_shop_data
from scripts.shop_data import init_schema
from scripts.shop_warehouse import LABELS, WAREHOUSE


def build_test_db(db_path: Path) -> None:
    with sqlite3.connect(db_path) as db:
        init_schema(db)
        db.executescript(WAREHOUSE)
        db.executemany("INSERT OR IGNORE INTO dataset_catalog VALUES(?,?,?,?)", LABELS)

        # Batches + rows + metrics
        db.executemany(
            "INSERT INTO warehouse_batch VALUES(?,?,?,?,?,?,?,?,?)",
            [
                ("测试店", "sycm.daily_shop", "2026-11-23", "2026-11-25T10:00:00+08:00", "daily", 1, 1, "matched_count", "ok"),
                ("测试店", "sycm.daily_shop", "2026-11-24", "2026-11-25T10:00:00+08:00", "daily", 1, 1, "matched_count", "ok"),
                ("测试店", "alimama.daily_charge", "2026-11-23", "2026-11-25T10:00:00+08:00", "daily", 1, 1, "matched_count", "ok"),
                ("测试店", "alimama.daily_charge", "2026-11-24", "2026-11-25T10:00:00+08:00", "daily", 1, 1, "matched_count", "ok"),
                ("测试店", "qn.item_catalog", "2026-11-25", "2026-11-25T10:00:00+08:00", "2026-11-25T10:00:00+08:00", 1, 1, "matched_count", "ok"),
                ("测试店", "sycm.daily_items", "2026-11-24", "2026-11-25T10:00:00+08:00", "daily", 1, 1, "matched_count", "ok"),
                ("测试店", "alimama.daily_items", "2026-11-24", "2026-11-25T10:00:00+08:00", "daily", 1, 1, "matched_count", "ok"),
                ("测试店", "alimama.campaigns", "2026-11-24", "2026-11-25T10:00:00+08:00", "daily", 1, 1, "matched_count", "ok"),
                ("测试店", "alimama.live_campaigns", "2026-11-25", "2026-11-25T16:49:19+08:00", "2026-11-25T16:49:19+08:00", 1, 1, "matched_count", "ok"),
                ("测试店", "alimama.promo_units", "2026-11-25", "2026-11-25T16:49:19+08:00", "promo_units", 1, 1, "returned", "ok"),
                ("测试店", "alimama.campaign_status", "2026-11-25", "2026-11-25T16:49:19+08:00", "keyword/2026-11-25T16:49:19+08:00", 1, 1, "matched_count", "ok"),
            ],
        )
        db.executemany(
            "INSERT INTO warehouse_row VALUES(?,?,?,?,?,?,?)",
            [
                ("测试店", "sycm.daily_shop", "2026-11-23", "daily", "shop", "测试店", "{}"),
                ("测试店", "sycm.daily_shop", "2026-11-24", "daily", "shop", "测试店", "{}"),
                ("测试店", "alimama.daily_charge", "2026-11-23", "daily", "account", "账户", "{}"),
                ("测试店", "alimama.daily_charge", "2026-11-24", "daily", "account", "账户", "{}"),
                ("测试店", "qn.item_catalog", "2026-11-25", "2026-11-25T10:00:00+08:00", "1001", "高速吹风机", json.dumps({"state": "出售中", "price": 299, "stock": 50, "sales_30d": 120}, ensure_ascii=False)),
                ("测试店", "sycm.daily_items", "2026-11-24", "daily", "1001", "高速吹风机", "{}"),
                ("测试店", "alimama.daily_items", "2026-11-24", "daily", "11:1001", "高速吹风机", "{}"),
                ("测试店", "alimama.campaigns", "2026-11-24", "daily", "c1", "关键词计划A", "{}"),
                ("测试店", "alimama.live_campaigns", "2026-11-25", "2026-11-25T16:49:19+08:00", "c1", "关键词计划A", json.dumps({"originalSceneName": "关键词推广"}, ensure_ascii=False)),
                ("测试店", "alimama.promo_units", "2026-11-25", "promo_units", "keyword:u1:1001", "高速吹风机", json.dumps({"item_id": "1001", "campaign_id": "c1", "biz": "keyword", "campaignName": "关键词计划A", "on": True}, ensure_ascii=False)),
                ("测试店", "alimama.campaign_status", "2026-11-25", "keyword/2026-11-25T16:49:19+08:00", "c1", "关键词计划A", json.dumps({"originalSceneName": "关键词推广", "displayStatus": "start", "dayBudget": 500}, ensure_ascii=False)),
            ],
        )
        db.executemany(
            "INSERT INTO warehouse_metric VALUES(?,?,?,?,?,?,?,?,?,?)",
            [
                ("测试店", "sycm.daily_shop", "2026-11-23", "daily", "shop", "payAmt", 1000, None, None, None),
                ("测试店", "sycm.daily_shop", "2026-11-23", "daily", "shop", "uv", 100, None, None, None),
                ("测试店", "sycm.daily_shop", "2026-11-24", "daily", "shop", "payAmt", 2000, None, None, None),
                ("测试店", "sycm.daily_shop", "2026-11-24", "daily", "shop", "uv", 200, None, None, None),
                ("测试店", "alimama.daily_charge", "2026-11-23", "daily", "account", "totalCharge", 200, None, None, None),
                ("测试店", "alimama.daily_charge", "2026-11-24", "daily", "account", "totalCharge", 400, None, None, None),
                ("测试店", "alimama.daily_charge", "2026-11-24", "daily", "account", "searchCharge", 400, None, None, None),
                ("测试店", "sycm.daily_items", "2026-11-24", "daily", "1001", "payAmt", 2000, None, None, None),
                ("测试店", "sycm.daily_items", "2026-11-24", "daily", "1001", "payItmCnt", 7, None, None, None),
                ("测试店", "alimama.daily_items", "2026-11-24", "daily", "11:1001", "charge", 400, None, None, None),
                ("测试店", "alimama.daily_items", "2026-11-24", "daily", "11:1001", "alipayInshopAmt", 1600, None, None, None),
                ("测试店", "alimama.campaigns", "2026-11-24", "daily", "c1", "charge", 400, None, None, None),
                ("测试店", "alimama.campaigns", "2026-11-24", "daily", "c1", "alipayInshopAmt", 1600, None, None, None),
                ("测试店", "alimama.live_campaigns", "2026-11-25", "2026-11-25T16:49:19+08:00", "c1", "charge", 88.5, None, None, None),
            ],
        )
        db.execute(
            "INSERT INTO live_item_batch VALUES(?,?,?,?,?,?,?)",
            ("0", "测试店", "2026-11-25T16:00:00+08:00", "2026-11-25T16:00:05+08:00", "2026-11-25", 1, 1),
        )
        db.execute(
            "INSERT INTO live_item VALUES(?,?,?,?,?)",
            ("0", "2026-11-25T16:00:00+08:00", "1001", "高速吹风机", 1),
        )
        db.execute(
            "INSERT INTO live_item_metric VALUES(?,?,?,?,?,?)",
            ("0", "2026-11-25T16:00:00+08:00", "1001", "payAmt", 598, None),
        )


class ShopQueryAndDashboardTests(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.db_path = Path(self.tmp.name) / "shop.sqlite3"
        build_test_db(self.db_path)

    def test_query_layer_endpoints(self):
        with shop_query.connect_ro(self.db_path) as conn:
            meta = shop_query.get_meta(conn)
            self.assertEqual(meta["active_shop"], "测试店")
            self.assertEqual(meta["history_range"], {"min_date": "2026-11-23", "max_date": "2026-11-24"})

            ov = shop_query.get_overview(conn, "测试店", "2026-11-23", "2026-11-24")
            self.assertEqual(ov["summary"]["revenue"], 3000)
            self.assertEqual(ov["summary"]["ad_spend"], 600)
            self.assertEqual(ov["summary"]["roas"], 5.0)

            prods = shop_query.get_products(conn, "测试店", "2026-11-23", "2026-11-24")
            self.assertEqual(prods["count"], 1)
            self.assertEqual(prods["rows"][0]["item_id"], "1001")
            self.assertEqual(prods["rows"][0]["ad_roi"], 4.0)
            self.assertEqual(prods["rows"][0]["live_revenue"], 598)

            live = shop_query.get_live_overview(conn, "测试店")
            self.assertEqual(live["sycm_live_items"]["rows"][0]["payAmt"], 598)
            self.assertEqual(live["alimama_live_campaigns"]["rows"][0]["spend"], 88.5)

            exp = shop_query.get_dataset_explorer(conn, "qn.item_catalog", "测试店")
            self.assertEqual(exp["total"], 1)
            self.assertEqual(exp["rows"][0]["attr.state"], "出售中")

            exp_live = shop_query.get_dataset_explorer(conn, "sycm.live_item_rank", "测试店")
            self.assertEqual(exp_live["total"], 1)
            self.assertEqual(exp_live["rows"][0]["payAmt"], 598)

            hourly = shop_query.get_hourly_live(conn, "测试店", "2026-11-25")
            self.assertEqual(hourly["report_date"], "2026-11-25")
            self.assertEqual(hourly["ad_hourly"][0]["delta"]["spend"], 88.5)
            self.assertEqual(hourly["item_hourly"][0]["delta"]["payAmt"], 598)

    def test_dashboard_http_server(self):
        server = shop_dashboard.ThreadingHTTPServer(("127.0.0.1", 0), shop_dashboard.make_handler(self.db_path))
        port = server.server_address[1]
        t = threading.Thread(target=server.serve_forever, daemon=True)
        t.start()
        self.addCleanup(server.shutdown)
        self.addCleanup(server.server_close)

        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
        self.addCleanup(conn.close)

        conn.request("GET", "/")
        r = conn.getresponse()
        body = r.read().decode("utf-8")
        self.assertEqual(r.status, 200)
        self.assertIn("店铺全量数据看板", body)
        self.assertIn("关注商品（投流）", body)

        sync_shop_data.watch_add(self.db_path, "测试店", "1001", "主推款")
        conn.request("GET", "/api/watched_campaigns?start=2026-11-23&end=2026-11-24")
        r = conn.getresponse()
        wa_data = json.loads(r.read().decode("utf-8"))
        self.assertEqual(r.status, 200)
        self.assertEqual(wa_data["watched_count"], 1)
        self.assertEqual(wa_data["items"][0]["item_id"], "1001")
        self.assertEqual(wa_data["items"][0]["alias"], "主推款")
        self.assertEqual(wa_data["items"][0]["summary"]["campaign_count"], 1)
        self.assertEqual(wa_data["items"][0]["summary"]["spend"], 400.0)
        self.assertEqual(wa_data["items"][0]["summary"]["live_spend"], 88.5)
        self.assertEqual(wa_data["items"][0]["campaigns"][0]["campaign_id"], "c1")
        self.assertEqual(wa_data["items"][0]["campaigns"][0]["display_status"], "start")
        self.assertEqual(wa_data["items"][0]["campaigns"][0]["day_budget"], 500.0)

        conn.request("GET", "/api/overview")
        r = conn.getresponse()
        data = json.loads(r.read().decode("utf-8"))
        self.assertEqual(r.status, 200)
        self.assertEqual(data["summary"]["revenue"], 3000)

        conn.request("GET", "/api/dataset.csv?dataset=sycm.daily_shop")
        r = conn.getresponse()
        csv_text = r.read().decode("utf-8-sig")
        self.assertEqual(r.status, 200)
        self.assertIn("2026-11-24", csv_text)

    def test_sync_cli_specs_and_dry_run(self):
        specs = sync_shop_data.history_specs("alimama", date(2026, 11, 23), date(2026, 11, 24), date(2026, 11, 25), False)
        names = [s[0] for s in specs]
        self.assertIn("adscene30", names)
        self.assertIn("plans-2026-11-24", names)
        self.assertIn("charges-2026-11-23", names)

        rc = sync_shop_data.main(["--db", str(self.db_path), "status"])
        self.assertEqual(rc, 0)
        rc = sync_shop_data.main(["--db", str(self.db_path), "live", "--dry-run"])
        self.assertEqual(rc, 0)

        rc = sync_shop_data.main(["--db", str(self.db_path), "watch", "add", "1001", "--alias", "主推款"])
        self.assertEqual(rc, 0)
        rc = sync_shop_data.main(["--db", str(self.db_path), "watch", "list"])
        self.assertEqual(rc, 0)
        rc = sync_shop_data.main(["--db", str(self.db_path), "link", "--dry-run"])
        self.assertEqual(rc, 0)
        rc = sync_shop_data.main(["--db", str(self.db_path), "watch", "remove", "1001"])
        self.assertEqual(rc, 0)


if __name__ == "__main__":
    unittest.main()
