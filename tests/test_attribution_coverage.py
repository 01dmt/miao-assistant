from __future__ import annotations

from datetime import datetime
import json
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from miao import collector, query
from miao.config import CN
from miao.report_metrics import calculate_paid_metrics
from miao.schema import ensure_miao_schema


SHOP = "隔离店"
DAY = "2026-12-10"
NEXT_DAY = "2026-12-11"


class FixedDateTime(datetime):
    @classmethod
    def now(cls, tz=None):
        current = cls(2026, 12, 11, 9, 5, tzinfo=CN)
        return current.astimezone(tz) if tz is not None else current.replace(tzinfo=None)


class AttributionCoverageTest(unittest.TestCase):
    def setUp(self):
        self.addCleanup(patch.stopall)
        patch.object(collector, "datetime", FixedDateTime).start()
        patch.object(query, "datetime", FixedDateTime).start()
        patch.object(collector.time, "sleep").start()
        patch.object(collector, "_call_json_cli", side_effect=AssertionError("需要隔离采集替身")).start()
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        tmp = directory.name
        self.db = Path(tmp) / "coverage.sqlite"
        self.conn = sqlite3.connect(self.db)
        self.addCleanup(self.conn.close)
        self.conn.row_factory = sqlite3.Row
        ensure_miao_schema(self.conn)

    def save(self, dataset, scope, rows, day=DAY, at=None, **coverage):
        collector._save_wh_batch(
            self.conn, SHOP, dataset, day, scope, at or f"{day}T09:00:00+08:00", rows, **coverage,
        )

    def watch(self, *item_ids):
        with self.conn:
            self.conn.executemany(
                "INSERT INTO watched_items(shop,item_id,title,enabled,added_at) VALUES(?,?,?,1,?)",
                [(SHOP, iid, iid, DAY) for iid in item_ids],
            )

    def mapping(self, entries, day=DAY, at=None):
        at = at or f"{day}T09:00:00+08:00"
        self.save(
            "alimama.promo_units", at,
            [(str(i), iid, {"biz": ch, "campaign_id": cid, "item_id": iid}, {})
             for i, (ch, cid, iid) in enumerate(entries)],
            day, at=at, status="returned" if entries else "empty",
        )

    def plans(self, day, scope, entries):
        self.save("alimama.campaigns", scope, collector._parse_alimama_daily_campaigns(
            {"data": {"list": entries, "count": len(entries)}},
        ), day)

    @staticmethod
    def campaign(cid, biz, spend, amount):
        return {"campaignId": cid, "campaignName": f"{biz}-{cid}", "bizCode": biz,
                "charge": spend, "alipayInshopAmt": amount}

    def backfill(self, call):
        with patch.object(collector, "_call_json_cli", side_effect=call):
            return collector.backfill_daily_settled(self.db, dates=[DAY], shop=SHOP, delay=0)

    def fake_page(self, totals, requests):
        def call(platform, argv, **_):
            limit = int(argv[argv.index("--limit") + 1])
            total = totals[platform]
            if platform == "sycm":
                start = (int(argv[argv.index("--page") + 1]) - 1) * limit
                requests[platform].append(start)
                return {"data": {"recordCount": total, "data": [
                    {"item": {"itemId": str(i + 1)}, "payAmt": i + 1}
                    for i in range(start, min(start + limit, total))
                ]}}
            start = int(argv[argv.index("--offset") + 1])
            self.assertEqual(argv[argv.index("--window") + 1], "15")
            requests[platform].append(start)
            return {"data": {"count": total, "list": [
                self.campaign(i + 1, "onebpSearch", 80, 250)
                for i in range(start, min(start + limit, total))
            ]}}
        return call

    def test_backfill_page_boundaries_and_empty_batches(self):
        # Confirmed empty is verified on a fresh day; later refreshes with real rows
        # must not be blocked, while an empty refresh cannot replace existing rows.
        for sycm_total, ad_total in ((0, 0), (49, 99), (50, 100), (51, 101)):
            with self.subTest(sycm=sycm_total, ad=ad_total):
                requests = {"sycm": [], "alimama": []}
                result = self.backfill(self.fake_page({"sycm": sycm_total, "alimama": ad_total}, requests))
                self.assertEqual(result["filled_dates"], [DAY])
                self.assertEqual(requests["sycm"], [0, 50] if sycm_total > 50 else [0])
                self.assertEqual(requests["alimama"], [0, 100] if ad_total > 100 else [0])
                rows = self.conn.execute(
                    "SELECT dataset, row_count, source_count, status FROM warehouse_batch ORDER BY dataset"
                )
                self.assertEqual([tuple(r) for r in rows], [
                    ("alimama.campaigns", ad_total, ad_total, "matched_count" if ad_total else "empty"),
                    ("sycm.daily_items", sycm_total, sycm_total, "matched_count" if sycm_total else "empty"),
                ])
                self.assertEqual(collector.find_missing_daily_dates(self.db, SHOP, 1), [])

        # A later empty refresh cannot replace those real rows nor claim completion.
        empty = self.backfill(self.fake_page({"sycm": 0, "alimama": 0}, {"sycm": [], "alimama": []}))
        self.assertNotEqual(empty["status"], "ok")
        self.assertEqual(empty["filled_dates"], [])
        rows = self.conn.execute(
            "SELECT dataset, row_count, source_count, status FROM warehouse_batch ORDER BY dataset"
        )
        self.assertEqual([tuple(r) for r in rows], [
            ("alimama.campaigns", 101, 101, "matched_count"),
            ("sycm.daily_items", 51, 51, "matched_count"),
        ])

    def test_duplicate_page_stops_and_failures_remain_eligible(self):
        calls = []

        def call(platform, argv, **_):
            if platform == "alimama":
                return None
            calls.append(argv[-1])
            return {"data": {"recordCount": 51, "data": [
                {"item": {"itemId": str(i + 1)}} for i in range(50)
            ]}}

        result = self.backfill(call)
        self.assertEqual(result["filled_dates"], [])
        self.assertEqual(calls, ["1", "2"])
        batches = self.conn.execute("SELECT dataset, row_count, source_count, status FROM warehouse_batch")
        self.assertEqual([tuple(r) for r in batches], [
            ("alimama.campaigns", 0, None, "missing"), ("sycm.daily_items", 50, 51, "partial"),
        ])
        self.assertEqual(collector.find_missing_daily_dates(self.db, SHOP, 1), [(DAY, True, True, [])])

        def failed_second_page(platform, argv, **kwargs):
            if platform == "alimama" and argv[argv.index("--offset") + 1] == "100":
                raise TimeoutError("隔离分片失败")
            return self.fake_page({"sycm": 51, "alimama": 101}, {"sycm": [], "alimama": []})(platform, argv, **kwargs)

        result = self.backfill(failed_second_page)
        self.assertEqual(result["filled_dates"], [])
        self.assertEqual(query.query_watched_daily_ad_totals(self.conn, DAY, SHOP)["coverage"], "failed")
        self.assertEqual(collector.find_missing_daily_dates(self.db, SHOP, 1), [(DAY, False, True, [])])

    def test_legacy_cap_evidence_and_failed_refresh_preserves_verified_data(self):
        self.save("sycm.daily_items", "rank", [("item", "item", {}, {"payAmt": 100})],
                  source_count=51)
        self.save("alimama.campaigns", "7d", [("plan", "plan", {}, {"charge": 100})])
        self.assertEqual(collector.find_missing_daily_dates(self.db, SHOP, 1), [(DAY, True, True, [])])
        self.assertEqual(query.query_watched_daily_ad_totals(self.conn, DAY, SHOP)["coverage"], "unavailable")

        ready = self.fake_page({"sycm": 1, "alimama": 1}, {"sycm": [], "alimama": []})
        self.assertEqual(self.backfill(ready)["filled_dates"], [DAY])

        def failed(*_args, **_kwargs):
            raise TimeoutError("隔离分片失败")

        self.assertEqual(self.backfill(failed)["filled_dates"], [])
        self.assertEqual(collector.find_missing_daily_dates(self.db, SHOP, 1), [])
        self.assertEqual(query.query_watched_daily_ad_totals(self.conn, DAY, SHOP)["coverage"], "complete")

    def test_daily_flow_root_pagination_keeps_child_search_metrics(self):
        self.watch("item")
        pages = []

        def fetch(platform, argv, **kwargs):
            if argv[0] != "api":
                return self.fake_page({"sycm": 0, "alimama": 0}, {"sycm": [], "alimama": []})(platform, argv, **kwargs)
            page = next(int(arg[5:]) for arg in argv if arg.startswith("page="))
            pages.append(page)
            roots = [{"pageId": str(i), "pageName": str(i)} for i in range(50)] if page == 1 else [{
                "pageId": "search", "pageName": "手淘搜索", "children": [
                    {"pageId": "item", "pageName": "手淘搜索-商品及其他", "uv": 16, "payByrCnt": 4},
                ],
            }]
            return {"code": 0, "data": {"recordCount": 51, "data": roots}}

        self.assertEqual(self.backfill(fetch)["filled_dates"], [DAY])
        self.assertEqual(pages, [1, 2])
        board = query.get_watched_daily(self.conn, SHOP, DAY, DAY)["link_daily_board"]
        self.assertEqual(board[0]["rows"][0]["metrics"]["search_item_uv"], 16)

    def test_missing_count_and_bounded_scan_cannot_verify_coverage(self):
        def short(_):
            return {"data": {"list": [self.campaign("a", "onebpSearch", 1, 2)]}}

        rows, count, status, _ = collector._collect_pages(
            short, collector._parse_alimama_daily_campaigns, platform="alimama", page_size=100,
        )
        self.assertEqual((len(rows), count, status), (1, None, "partial"))
        requested = []

        def always_more(page):
            requested.append(page)
            return {"data": {"list": [self.campaign(str(page), "onebpSearch", 1, 2)]}}

        rows, _, status, _ = collector._collect_pages(
            always_more, collector._parse_alimama_daily_campaigns, platform="alimama", page_size=1, max_pages=2,
        )
        self.assertEqual((requested, len(rows), status), ([1, 2], 2, "partial"))

    def test_realtime_shards_page_independently_and_keep_cross_channel_id(self):
        collector.save_sync_job(self.db, {
            "job_id": "isolated", "name": "隔离分页", "capabilities": ["alimama.live_campaigns"],
            "target_mode": "shop",
        })
        requests = []

        def realtime(platform, argv, **_):
            self.assertEqual(platform, "alimama")
            if argv[0] == "report-realtime":
                offset = int(argv[argv.index("--offset") + 1])
                requests.append(("universal", offset))
                return {"data": {"count": 101, "list": [
                    self.campaign(i + 1, "onebpSearch", 1, 2) for i in range(offset, min(offset + 100, 101))
                ]}}
            body = json.loads(argv[argv.index("--body") + 1])
            requests.append(("site", body["offset"]))
            return {"data": {"count": 1, "list": [self.campaign(101, "onebpSite", 3, 6)]}}

        with patch.object(collector, "_call_json_cli", side_effect=realtime):
            result = collector.run_sync_job(self.db, "isolated", shop=SHOP, delay=0)
        self.assertEqual(result["status"], "ok")
        self.assertEqual(requests, [("universal", 0), ("universal", 100), ("site", 0)])
        live = query.get_hourly_live(self.conn, SHOP, NEXT_DAY)
        self.assertEqual(live["ad_hourly"][0]["cumulative"]["spend"], 104)
        plans = query.get_campaigns(self.conn, SHOP)["rows"]
        self.assertEqual({p["channel"] for p in plans if p["campaign_id"] == "101"}, {"ztc", "site"})

    def test_window_effective_mapping_and_shared_plan(self):
        self.watch("a", "b")
        self.mapping([("keyword", "9", "a"), ("keyword", "9", "b"), ("keyword", "9", "a"),
                      ("crowd", "9", "a")])
        self.mapping([("keyword", "9", "b"), ("crowd", "9", "a")], NEXT_DAY)
        self.plans(DAY, "15d", [self.campaign("9", "onebpSearch", 50, 200),
                                self.campaign("9", "onebpDisplay", 80, 250)])
        self.plans(DAY, "7d", [self.campaign("9", "onebpSearch", 250, 700)])
        self.plans(NEXT_DAY, "15d", [self.campaign("9", "onebpSearch", -10, -20)])
        self.save("sycm.daily_items", "rank", [("a", "a", {}, {"payAmt": 1_000}), ("b", "b", {}, {"payAmt": 500})])

        totals = query.query_watched_daily_ad_totals(self.conn, DAY, SHOP)
        self.assertEqual((totals["scope"], totals["plan_count"], totals["spend"], totals["attributed_gmv"]),
                         ("15d", 2, 130, 450))
        self.assertEqual(totals["unallocated_plan_count"], 1)
        self.assertEqual(totals["shop_channels"]["ztc"]["spend"], 50)
        next_totals = query.query_watched_daily_ad_totals(self.conn, NEXT_DAY, SHOP)
        self.assertEqual((next_totals["spend"], next_totals["attributed_gmv"]), (-10, -20))
        daily = query.get_watched_daily(self.conn, SHOP)["link_daily_board"]
        a, b = (item["rows"][0] for item in daily)
        self.assertEqual(a["metrics"]["crowd_roi"], 3.13)
        self.assertEqual(a["ad_channel_status"]["ztc"], "unallocated")
        self.assertIsNone(calculate_paid_metrics(a["metrics"])["spend"])
        self.assertIsNone(b["metrics"]["ztc_gmv"])

        historical = query.get_watched_campaigns(self.conn, SHOP, DAY, DAY)
        a_campaigns = {p["channel"]: p for p in historical["items"][0]["campaigns"]}
        self.assertEqual(a_campaigns["ztc"]["attributed_amount"], 200)
        self.assertIsNone(historical["items"][0]["summary"]["spend"])
        shop = query.get_campaigns(self.conn, SHOP, DAY, DAY)
        self.assertEqual({p["channel"]: p["attributed_amount"] for p in shop["rows"]},
                         {"ztc": 200, "crowd": 250})

    def test_missing_active_field_and_ambiguous_legacy_mapping(self):
        self.watch("a")
        self.mapping([("", "9", "a")])
        self.plans(DAY, "15d", [self.campaign("9", "onebpSearch", 80, None)])
        daily = query.get_watched_daily(self.conn, SHOP)["link_daily_board"][0]["rows"][0]
        self.assertEqual(daily["ad_channel_status"]["ztc"], "missing_fields")
        self.assertTrue(daily["metrics"]["ztc_active"])
        self.assertIsNone(daily["metrics"]["ztc_roi"])
        self.assertEqual(daily["metrics"]["ztc_spend"], 80)
        self.plans(DAY, "15d", [self.campaign("9", "onebpSearch", 80, None),
                                self.campaign("9", "onebpDisplay", 10, 20)])
        totals = query.query_watched_daily_ad_totals(self.conn, DAY, SHOP)
        self.assertEqual(totals["unmapped_plan_count"], 2)
        self.assertIsNone(totals["spend"])
        self.assertEqual(totals["shop_channels"]["crowd"]["spend"], 10)

    def test_daily_metrics_feed_shared_roi_and_fee_ratio(self):
        self.watch("a")
        self.mapping([("keyword", "9", "a")])
        self.save("sycm.daily_items", "rank", [("a", "a", {}, {"payAmt": 1_000})])
        for spend, attributed, roi, fee_ratio in (
            (80, 250, 3.13, 0.08),
            (0, 0, None, None),
            (-30, -20, None, None),
            (50, -20, None, 0.05),
            (80, None, None, 0.08),
        ):
            with self.subTest(spend=spend, attributed=attributed):
                self.plans(DAY, "15d", [self.campaign("9", "onebpSearch", spend, attributed)])
                board = query.get_watched_daily(self.conn, SHOP)["link_daily_board"]
                metrics = board[0]["rows"][0]["metrics"]
                totals = calculate_paid_metrics(metrics)
                self.assertEqual(metrics["ztc_roi"], roi)
                self.assertEqual(totals["roi"], roi)
                self.assertEqual(totals["attributed_gmv"], attributed)
                self.assertEqual(totals["fee_ratio"], fee_ratio)

    def test_product_ad_roi_and_operating_roas_use_their_own_rounding(self):
        self.save("sycm.daily_items", "rank", [("a", "a", {}, {"payAmt": 250})])
        for attributed, expected in ((250, 3.13), (-250, None), (0, 0), (None, None)):
            with self.subTest(attributed=attributed):
                ad = {"charge": 80}
                if attributed is not None:
                    ad["alipayInshopAmt"] = attributed
                self.save("alimama.daily_items", "15d", [("a", "a", {}, ad)])
                product = next(row for row in query.get_products(self.conn, SHOP)["rows"] if row["item_id"] == "a")
                self.assertEqual(product["ad_roi"], expected)
                self.assertEqual(product["total_roas"], 3.12)

    def test_same_time_live_mapping_and_unique_shop_totals(self):
        self.watch("a", "b")
        self.mapping([("keyword", "9", "a"), ("keyword", "9", "b"), ("crowd", "9", "a")])
        self.mapping([("keyword", "9", "b"), ("crowd", "9", "a")], at=f"{DAY}T11:00:00+08:00")
        for hour in (10, 12):
            stamp = f"{DAY}T{hour}:00:00+08:00"
            plans = collector._parse_alimama_daily_campaigns({"data": {"count": 2, "list": [
                self.campaign("9", "onebpSearch", 50, 200), self.campaign("9", "onebpDisplay", 80, 250),
            ]}})
            self.save("alimama.live_campaigns", stamp, plans, at=stamp)
        live = query.get_hourly_live(self.conn, SHOP, DAY, all_snapshots=True)
        self.assertEqual(live["ad_hourly"][-1]["cumulative"]["spend"], 130)
        b = next(p for p in live["link_hourly_board"] if p["item_id"] == "b")
        self.assertIsNone(b["rows"][0]["cumulative"]["ztc_spend"])
        self.assertEqual(b["rows"][-1]["cumulative"]["ztc_spend"], 50)
        self.assertIsNone(b["rows"][-1]["delta"]["ztc_spend"])
        watched_campaigns = query.get_watched_campaigns(self.conn, SHOP, DAY, DAY, DAY)
        b_hours = next(item for item in watched_campaigns["items"] if item["item_id"] == "b")["hourly"]
        self.assertIsNone(b_hours[0]["cumulative"]["spend"])
        self.assertEqual(b_hours[-1]["cumulative"]["spend"], 50)
        self.assertIsNone(b_hours[-1]["delta"]["spend"])

    def test_paused_zero_impact_and_untracked_channel_do_not_wipe_other_products(self):
        self.watch("a", "b")
        # 10:00 snapshot has both plans; 11:00 snapshot drops paused plan "10".
        self.mapping([("keyword", "9", "a"), ("keyword", "10", "b")], at=f"{DAY}T10:00:00+08:00")
        self.mapping([("keyword", "9", "a")], at=f"{DAY}T11:00:00+08:00")
        for hour, s9, s10 in ((10, 50, 10), (11, 80, 10)):
            stamp = f"{DAY}T{hour}:00:00+08:00"
            plans = collector._parse_alimama_daily_campaigns({"data": {"count": 3, "list": [
                self.campaign("9", "onebpSearch", s9, s9 * 3),
                self.campaign("10", "onebpSearch", s10, s10 * 2),
                {"campaignId": "77", "campaignName": "人群_零花费停投", "bizCode": "onebpDisplay",
                 "charge": 0, "adPv": 0, "click": 0},
            ]}})
            self.save("alimama.live_campaigns", stamp, plans, at=stamp)
        live = query.get_hourly_live(self.conn, SHOP, DAY, all_snapshots=True)
        row_a = next(p for p in live["link_hourly_board"] if p["item_id"] == "a")["rows"][-1]
        row_b = next(p for p in live["link_hourly_board"] if p["item_id"] == "b")["rows"][-1]
        self.assertEqual(row_a["ad_unallocated_channels"], {"cumulative": [], "delta": []})
        self.assertEqual((row_a["cumulative"]["ztc_spend"], row_a["delta"]["ztc_spend"]), (80, 30))
        self.assertEqual((row_b["cumulative"]["ztc_spend"], row_b["delta"]["ztc_spend"]), (10, 0))

        # Daily settled: untracked short-video plan (onebpShortVideo) must not wipe out ztc/crowd/site.
        self.save("sycm.daily_items", "rank", [("a", "a", {}, {"payAmt": 1_000})])
        self.plans(DAY, "15d", [
            self.campaign("9", "onebpSearch", 80, 240),
            self.campaign("10", "onebpSearch", 10, 20),
            self.campaign("1710", "onebpShortVideo", 260.8, 980),
        ])
        daily = query.get_watched_daily(self.conn, SHOP, DAY, DAY)["link_daily_board"]
        a_daily = next(p for p in daily if p["item_id"] == "a")["rows"][0]
        self.assertEqual(a_daily["ad_channel_status"]["ztc"], "available")
        self.assertEqual(a_daily["metrics"]["ztc_spend"], 80)

    def test_historical_daily_falls_back_to_earliest_mapping_and_official_promotion_backfill(self):
        self.watch("934622231301")
        # Day before first promo_units snapshot: falls back to earliest future snapshot.
        self.mapping([("keyword", "9", "934622231301")], day=NEXT_DAY, at=f"{NEXT_DAY}T09:00:00+08:00")
        self.save("sycm.daily_items", "rank", [("934622231301", "188", {}, {"payAmt": 1_000})], day=DAY)
        self.plans(DAY, "15d", [
            self.campaign("9", "onebpSearch", 80, 240),
            self.campaign("85471262692", "onebpSearch", 50, 150),
        ])
        # Plan 85471262692 is still unmapped before official campaign x promotion backfill.
        before = query.get_watched_daily(self.conn, SHOP, DAY, DAY)["link_daily_board"][0]["rows"][0]
        self.assertEqual(before["ad_channel_status"]["ztc"], "mapping_unknown")

        fake_report = {
            "data": {
                "count": 1,
                "list": [{
                    "campaignId": 85471262692,
                    "campaignName": "已删计划",
                    "originalBizCode": "onebpSearch",
                    "originalSceneName": "关键词推广",
                    "promotions": [{
                        "promotionId": 934622231301,
                        "promotionName": "188主推",
                        "subPromotionTypeStr": "ITEM",
                        "linkUrl": "http://detail.tmall.com/item.htm?id=934622231301",
                    }],
                }],
            },
        }
        with patch.object(collector, "_call_json_cli", return_value=fake_report):
            res = collector.backfill_historical_promo_units(self.db, DAY, DAY, shop=SHOP, delay=0)
        self.assertEqual(res["row_count"], 1)
        after = query.get_watched_daily(self.conn, SHOP, DAY, DAY)["link_daily_board"][0]["rows"][0]
        self.assertEqual(after["ad_channel_status"]["ztc"], "available")
        self.assertEqual(after["metrics"]["ztc_spend"], 130)


if __name__ == "__main__":
    unittest.main()
