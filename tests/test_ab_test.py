"""Unit and HTTP API tests for A/B testing module."""
from __future__ import annotations

from http.server import ThreadingHTTPServer
import json
from pathlib import Path
import sqlite3
import tempfile
import threading
import unittest
from urllib.request import Request, urlopen

from miao import ab_test, server
from miao.schema import ensure_miao_schema


def _seed_hourly_snapshot(
    conn: sqlite3.Connection,
    *,
    shop: str,
    report_date: str,
    hour: int,
    item_id: str,
    item_title: str,
    uv: float,
    pay_amt: float,
    pay_buyers: float,
    pay_units: float,
    cart_cnt: float,
    collect_cnt: float,
    search_item_uv: float,
    search_item_pay: float,
    ztc_spend: float,
    ztc_imp: float,
    ztc_clicks: float,
    ztc_gmv: float,
    ztc_dir_orders: float,
) -> None:
    scope = f"{report_date}T{hour:02d}:00:10+08:00"

    # 1. sycm.live_item_overview
    conn.execute(
        "INSERT OR REPLACE INTO warehouse_batch (shop, dataset, report_date, observed_at, scope, row_count, source_count, status, note) VALUES (?, 'sycm.live_item_overview', ?, ?, ?, 1, 1, 'matched_count', '')",
        (shop, report_date, scope, scope),
    )
    conn.execute(
        "INSERT OR REPLACE INTO warehouse_row VALUES (?, 'sycm.live_item_overview', ?, ?, ?, ?, '{}')",
        (shop, report_date, scope, item_id, item_title),
    )
    for m, v in (
        ("itmUv", uv),
        ("payAmt", pay_amt),
        ("payByrCnt", pay_buyers),
        ("payItmCnt", pay_units),
        ("itemCartCnt", cart_cnt),
        ("itemCltByrCnt", collect_cnt),
    ):
        conn.execute(
            "INSERT OR REPLACE INTO warehouse_metric VALUES (?, 'sycm.live_item_overview', ?, ?, ?, ?, ?, NULL, NULL, NULL)",
            (shop, report_date, scope, item_id, m, v),
        )

    # 2. sycm.live_item_flow (手淘搜索-商品及其他)
    conn.execute(
        "INSERT OR REPLACE INTO warehouse_batch (shop, dataset, report_date, observed_at, scope, row_count, source_count, status, note) VALUES (?, 'sycm.live_item_flow', ?, ?, ?, 1, 1, 'matched_count', '')",
        (shop, report_date, scope, scope),
    )
    flow_eid = f"{item_id}:search_item"
    flow_attrs = json.dumps(
        {
            "item_id": item_id,
            "item_title": item_title,
            "pageId": "search_item",
            "pPageId": "search",
            "pageLevel": 2,
            "pageName": "手淘搜索-商品及其他",
            "path": "手淘搜索 > 手淘搜索-商品及其他",
        },
        ensure_ascii=False,
    )
    conn.execute(
        "INSERT OR REPLACE INTO warehouse_row VALUES (?, 'sycm.live_item_flow', ?, ?, ?, ?, ?)",
        (shop, report_date, scope, flow_eid, "手淘搜索-商品及其他", flow_attrs),
    )
    for m, v in (("uv", search_item_uv), ("payByrCnt", search_item_pay)):
        conn.execute(
            "INSERT OR REPLACE INTO warehouse_metric VALUES (?, 'sycm.live_item_flow', ?, ?, ?, ?, ?, NULL, NULL, NULL)",
            (shop, report_date, scope, flow_eid, m, v),
        )

    # 3. alimama.live_campaigns (直通车)
    cid = "camp_ztc_1"
    conn.execute(
        "INSERT OR REPLACE INTO warehouse_batch (shop, dataset, report_date, observed_at, scope, row_count, source_count, status, note) VALUES (?, 'alimama.live_campaigns', ?, ?, ?, 1, 1, 'matched_count', '')",
        (shop, report_date, scope, scope),
    )
    camp_attrs = json.dumps({"originalSceneName": "关键词推广", "bizCode": "onebpSearch"}, ensure_ascii=False)
    conn.execute(
        "INSERT OR REPLACE INTO warehouse_row VALUES (?, 'alimama.live_campaigns', ?, ?, ?, ?, ?)",
        (shop, report_date, scope, cid, "直通车主推计划", camp_attrs),
    )
    for m, v in (
        ("charge", ztc_spend),
        ("adPv", ztc_imp),
        ("click", ztc_clicks),
        ("alipayInshopAmt", ztc_gmv),
        ("alipayDirNum", ztc_dir_orders),
        ("alipayInshopNum", ztc_dir_orders),
        ("cartInshopNum", ztc_dir_orders * 2),
        ("itemColInshopNum", ztc_dir_orders),
    ):
        conn.execute(
            "INSERT OR REPLACE INTO warehouse_metric VALUES (?, 'alimama.live_campaigns', ?, ?, ?, ?, ?, NULL, NULL, NULL)",
            (shop, report_date, scope, cid, m, v),
        )


class TestAbTestModule(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.db_path = Path(self.tmp.name) / "test.sqlite3"
        self.shop = "测试店铺"
        self.item_id = "100200300400"
        with sqlite3.connect(self.db_path) as conn:
            ensure_miao_schema(conn)
            conn.execute(
                "INSERT INTO watched_items (shop, item_id, alias, title, pict_url, enabled, added_at) VALUES (?, ?, ?, ?, '', 1, '2026-12-01T00:00:00+08:00')",
                (self.shop, self.item_id, "主推爆款A", "夏季清凉防晒衣女款"),
            )
            # The same promotion mapping is effective before both comparison days.
            pu_scope = "2026-12-08T00:00:00+08:00"
            conn.execute(
                "INSERT INTO warehouse_batch (shop, dataset, report_date, observed_at, scope, row_count, source_count, status, note) VALUES (?, 'alimama.promo_units', '2026-12-08', ?, ?, 1, 1, 'matched_count', '')",
                (self.shop, pu_scope, pu_scope),
            )
            conn.execute(
                "INSERT INTO warehouse_row VALUES (?, 'alimama.promo_units', '2026-12-08', ?, 'u1', 'unit', ?)",
                (self.shop, pu_scope, json.dumps({"campaign_id": "camp_ztc_1", "item_id": self.item_id})),
            )

            # Yesterday (2026-12-08): 06:00, 12:00, 18:00, 23:00 cumulative snapshots
            _seed_hourly_snapshot(
                conn, shop=self.shop, report_date="2026-12-08", hour=6,
                item_id=self.item_id, item_title="夏季清凉防晒衣女款",
                uv=80, pay_amt=400, pay_buyers=4, pay_units=4, cart_cnt=10, collect_cnt=5,
                search_item_uv=30, search_item_pay=2,
                ztc_spend=50, ztc_imp=1000, ztc_clicks=40, ztc_gmv=150, ztc_dir_orders=1,
            )
            _seed_hourly_snapshot(
                conn, shop=self.shop, report_date="2026-12-08", hour=12,
                item_id=self.item_id, item_title="夏季清凉防晒衣女款",
                uv=200, pay_amt=1000, pay_buyers=10, pay_units=12, cart_cnt=24, collect_cnt=12,
                search_item_uv=80, search_item_pay=4,
                ztc_spend=120, ztc_imp=2500, ztc_clicks=100, ztc_gmv=360, ztc_dir_orders=3,
            )
            _seed_hourly_snapshot(
                conn, shop=self.shop, report_date="2026-12-08", hour=18,
                item_id=self.item_id, item_title="夏季清凉防晒衣女款",
                uv=350, pay_amt=1800, pay_buyers=18, pay_units=20, cart_cnt=40, collect_cnt=20,
                search_item_uv=130, search_item_pay=6,
                ztc_spend=200, ztc_imp=4000, ztc_clicks=160, ztc_gmv=600, ztc_dir_orders=5,
            )
            _seed_hourly_snapshot(
                conn, shop=self.shop, report_date="2026-12-08", hour=23,
                item_id=self.item_id, item_title="夏季清凉防晒衣女款",
                uv=420, pay_amt=2100, pay_buyers=21, pay_units=24, cart_cnt=46, collect_cnt=23,
                search_item_uv=160, search_item_pay=8,
                ztc_spend=240, ztc_imp=5000, ztc_clicks=200, ztc_gmv=720, ztc_dir_orders=6,
            )

            # Today (2026-12-09): 06:00, 12:00, 18:00 cumulative snapshots (after main image change at 00:00)
            _seed_hourly_snapshot(
                conn, shop=self.shop, report_date="2026-12-09", hour=6,
                item_id=self.item_id, item_title="夏季清凉防晒衣女款",
                uv=120, pay_amt=700, pay_buyers=7, pay_units=8, cart_cnt=18, collect_cnt=9,
                search_item_uv=50, search_item_pay=3,
                ztc_spend=60, ztc_imp=1000, ztc_clicks=60, ztc_gmv=240, ztc_dir_orders=2,
            )
            _seed_hourly_snapshot(
                conn, shop=self.shop, report_date="2026-12-09", hour=12,
                item_id=self.item_id, item_title="夏季清凉防晒衣女款",
                uv=300, pay_amt=1800, pay_buyers=18, pay_units=20, cart_cnt=45, collect_cnt=21,
                search_item_uv=120, search_item_pay=8,
                ztc_spend=150, ztc_imp=2500, ztc_clicks=150, ztc_gmv=600, ztc_dir_orders=5,
            )
            _seed_hourly_snapshot(
                conn, shop=self.shop, report_date="2026-12-09", hour=18,
                item_id=self.item_id, item_title="夏季清凉防晒衣女款",
                uv=500, pay_amt=3000, pay_buyers=30, pay_units=34, cart_cnt=75, collect_cnt=35,
                search_item_uv=200, search_item_pay=14,
                ztc_spend=250, ztc_imp=4500, ztc_clicks=270, ztc_gmv=1050, ztc_dir_orders=9,
            )

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_midnight_to_noon_comparison_and_ctr(self) -> None:
        """00:00 -> 12:00 main image test: compares vs yesterday 12:00->23:00 (adjacent) and yesterday 00:00->12:00."""
        saved = ab_test.save_ab_test(
            self.db_path,
            {
                "shop": self.shop,
                "item_id": self.item_id,
                "name": "0点换场景主图",
                "change_type": "主图",
                "start_at": "2026-12-09T00:00",
                "end_at": "2026-12-09T12:00",
                "note": "白底换场景图",
            },
        )
        with sqlite3.connect(self.db_path) as conn:
            conn.row_factory = sqlite3.Row
            rep = ab_test.get_ab_test_report(conn, saved["test_id"], shop=self.shop)

        w_test = rep["windows"]["test"]
        w_adj = rep["windows"]["adjacent_prev"]
        w_yest = rep["windows"]["yesterday_same"]

        # Test window 12-09 00:00~12:00 -> exact 12h cumulative
        self.assertEqual(w_test["covered_hours"], 12)
        self.assertEqual(w_test["totals"]["uv"], 300)
        self.assertEqual(w_test["totals"]["pay_amt"], 1800.0)
        self.assertAlmostEqual(w_test["totals"]["pay_rate"], 18 / 300, places=4)
        self.assertAlmostEqual(w_test["totals"]["ad_ctr"], 150 / 2500, places=4)  # 6.00%
        self.assertEqual(w_test["totals"]["ad_dir_orders"], 5)

        # Yesterday same window 12-08 00:00~12:00 -> exact 12h cumulative
        self.assertEqual(w_yest["covered_hours"], 12)
        self.assertEqual(w_yest["totals"]["uv"], 200)
        self.assertEqual(w_yest["totals"]["pay_amt"], 1000.0)
        self.assertAlmostEqual(w_yest["totals"]["ad_ctr"], 100 / 2500, places=4)  # 4.00%

        # Adjacent previous window 12-08 12:00~24:00 -> last slot is 23:00 (11h covered: cum(23) - cum(12))
        self.assertEqual(w_adj["planned_hours"], 12)
        self.assertEqual(w_adj["covered_hours"], 11)
        self.assertTrue(w_adj["partial"])
        self.assertEqual(w_adj["totals"]["uv"], 420 - 200)
        self.assertEqual(w_adj["totals"]["pay_amt"], 2100.0 - 1000.0)
        self.assertAlmostEqual(w_adj["totals"]["ad_ctr"], (200 - 100) / (5000 - 2500), places=4)

        # Comparisons vs yesterday same window
        vs_y = rep["comparisons"]["vs_yesterday_same"]["totals"]
        self.assertEqual(vs_y["uv"]["diff"], 100.0)
        self.assertAlmostEqual(vs_y["uv"]["pct"], 0.5, places=4)
        self.assertAlmostEqual(vs_y["ad_ctr"]["pp"], 2.0, places=2)  # 6% - 4% = +2.00pp

        # Hourly series has 12 points (01:00 .. 12:00)
        self.assertEqual(len(rep["hourly_series"]), 12)
        self.assertTrue(len(rep["insights"]) >= 1)

    def test_midday_window_same_day_adjacent(self) -> None:
        """12:00 -> 18:00 test: adjacent previous window is same day 06:00 -> 12:00."""
        saved = ab_test.save_ab_test(
            self.db_path,
            {
                "shop": self.shop,
                "item_id": self.item_id,
                "name": "午间调价测试",
                "change_type": "价格/促销",
                "start_at": "2026-12-09T12:00",
                "end_at": "2026-12-09T18:00",
            },
        )
        with sqlite3.connect(self.db_path) as conn:
            conn.row_factory = sqlite3.Row
            rep = ab_test.get_ab_test_report(conn, saved["test_id"], shop=self.shop)

        # Test window: cum(18) - cum(12) on 12-09
        self.assertEqual(rep["windows"]["test"]["totals"]["uv"], 500 - 300)
        self.assertEqual(rep["windows"]["test"]["totals"]["pay_amt"], 3000.0 - 1800.0)
        # Adjacent previous: cum(12) - cum(06) on 12-09
        self.assertEqual(rep["windows"]["adjacent_prev"]["start_at"], "2026-12-09T06:00")
        self.assertEqual(rep["windows"]["adjacent_prev"]["end_at"], "2026-12-09T12:00")
        self.assertEqual(rep["windows"]["adjacent_prev"]["totals"]["uv"], 300 - 120)
        # Yesterday same: cum(18) - cum(12) on 12-08
        self.assertEqual(rep["windows"]["yesterday_same"]["totals"]["uv"], 350 - 200)

    def test_ongoing_test_auto_resolves_latest_snapshot_and_missing_data_is_null(self) -> None:
        """Running test with empty end_at auto-resolves to latest snapshot (18:00); missing dates stay None."""
        saved = ab_test.save_ab_test(
            self.db_path,
            {
                "shop": self.shop,
                "item_id": self.item_id,
                "name": "持续进行中的主图测试",
                "change_type": "主图",
                "start_at": "2026-12-09T00:00",
                "end_at": "",
            },
        )
        self.assertEqual(saved["status"], "running")
        with sqlite3.connect(self.db_path) as conn:
            conn.row_factory = sqlite3.Row
            rep = ab_test.get_ab_test_report(conn, saved["test_id"], shop=self.shop)
        self.assertTrue(rep["test"]["auto_resolved_end"])
        self.assertEqual(rep["test"]["effective_end_at"], "2026-12-09T18:00")
        self.assertEqual(rep["windows"]["test"]["totals"]["uv"], 500)

        # Missing future date -> strictly None, never 0
        future = ab_test.save_ab_test(
            self.db_path,
            {
                "shop": self.shop,
                "item_id": self.item_id,
                "name": "无数据日期测试",
                "change_type": "标题",
                "start_at": "2026-12-20T00:00",
                "end_at": "2026-12-20T12:00",
            },
        )
        with sqlite3.connect(self.db_path) as conn:
            conn.row_factory = sqlite3.Row
            frep = ab_test.get_ab_test_report(conn, future["test_id"], shop=self.shop)
        self.assertTrue(frep["windows"]["test"]["missing"])
        self.assertIsNone(frep["windows"]["test"]["totals"]["uv"])
        self.assertIsNone(frep["windows"]["test"]["totals"]["pay_amt"])

    def test_http_api_crud_and_verdict(self) -> None:
        handler = server.make_handler(self.db_path)
        httpd = ThreadingHTTPServer(("127.0.0.1", 0), handler)
        port = httpd.server_address[1]
        th = threading.Thread(target=httpd.serve_forever, daemon=True)
        th.start()
        try:
            def _req(method: str, path: str, body: dict | None = None) -> dict:
                data = json.dumps(body).encode("utf-8") if body is not None else None
                req = Request(f"http://127.0.0.1:{port}{path}", data=data, method=method)
                if data is not None:
                    req.add_header("Content-Type", "application/json")
                with urlopen(req, timeout=5) as resp:
                    return json.loads(resp.read().decode("utf-8"))

            # Create
            created = _req("POST", "/api/ab_tests", {
                "action": "save",
                "shop": self.shop,
                "item_id": self.item_id,
                "name": "API 测试主图",
                "change_type": "主图",
                "start_at": "2026-12-09T00:00",
                "end_at": "2026-12-09T12:00",
            })
            tid = created["saved"]["test_id"]
            self.assertEqual(len(created["tests"]), 1)

            # Report
            rep = _req("GET", f"/api/ab_tests/report?test_id={tid}")
            self.assertEqual(rep["windows"]["test"]["totals"]["uv"], 300)

            # Update verdict
            v_res = _req("POST", "/api/ab_tests", {
                "action": "verdict",
                "test_id": tid,
                "verdict": "positive",
                "conclusion": "点击率提升 2pp，保留新图",
            })
            self.assertTrue(v_res["ok"])
            self.assertEqual(v_res["test"]["verdict"], "positive")

            # Delete
            d_res = _req("POST", "/api/ab_tests", {"action": "delete", "test_id": tid, "shop": self.shop})
            self.assertEqual(len(d_res["tests"]), 0)

            # Live overview curve works even with zero test records
            live_curve = _req("GET", f"/api/ab_tests/curve?item_id={self.item_id}&granularity=live")
            self.assertEqual(live_curve["granularity"], "live")
            self.assertEqual(live_curve["target_date"], "2026-12-09")
            self.assertEqual(live_curve["kpis"]["totals"]["uv"], 500)
            self.assertEqual(live_curve["kpis"]["baseline"]["uv"], 350)
            self.assertEqual(len(live_curve["series"]), 23)

            # Daily overview curve endpoint returns cleanly
            daily_curve = _req("GET", f"/api/ab_tests/curve?item_id={self.item_id}&granularity=daily&days=14")
            self.assertEqual(daily_curve["granularity"], "daily")
            self.assertEqual(daily_curve["days"], 14)
        finally:
            httpd.shutdown()
            httpd.server_close()


if __name__ == "__main__":
    unittest.main()
