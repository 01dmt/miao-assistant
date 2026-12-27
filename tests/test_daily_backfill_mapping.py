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
from miao.schema import ensure_miao_schema


SHOP = "隔离映射店"
DAY = "2026-12-10"
NEXT_DAY = "2026-12-11"
ITEM = "934622231301"
ITEM_B = "934622231302"


class FixedDateTime(datetime):
    @classmethod
    def now(cls, tz=None):
        current = cls(2026, 12, 12, 9, 5, tzinfo=CN)
        return current.astimezone(tz) if tz is not None else current.replace(tzinfo=None)


def report_row(day, cid, item_id, *, biz="onebpSearch", date_key="date"):
    return {
        date_key: day,
        "campaignId": cid,
        "campaignName": f"历史计划-{cid}",
        "originalBizCode": biz,
        "originalSceneName": "关键词推广",
        "promotions": [{
            "promotionId": item_id,
            "promotionName": f"商品-{item_id}",
            "subPromotionTypeStr": "ITEM",
            "linkUrl": f"http://detail.tmall.com/item.htm?id={item_id}",
        }],
    }


class DailyBackfillMappingTest(unittest.TestCase):
    def setUp(self):
        self.addCleanup(patch.stopall)
        patch.object(collector, "datetime", FixedDateTime).start()
        patch.object(collector.time, "sleep").start()
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.db = Path(directory.name) / "daily_mapping.sqlite"
        self.conn = sqlite3.connect(self.db)
        self.conn.row_factory = sqlite3.Row
        self.addCleanup(self.conn.close)
        ensure_miao_schema(self.conn)

    def watch(self, *item_ids):
        with self.conn:
            self.conn.executemany(
                "INSERT INTO watched_items(shop,item_id,title,enabled,added_at) VALUES(?,?,?,1,?)",
                [(SHOP, iid, f"商品-{iid}", DAY) for iid in item_ids],
            )

    def save_batch(self, dataset, scope, rows, day=DAY, status="matched_count", source_count=None):
        collector._save_wh_batch(
            self.conn, SHOP, dataset, day, scope, f"{day}T09:00:00+08:00", rows,
            status=status,
            source_count=len(rows) if source_count is None else source_count,
            note="隔离测试",
        )

    def daily_payloads(self, *, item_rows=1, campaigns=()):
        def fake(platform, argv, **_):
            if argv[0] == "item-list":
                return {"data": {"recordCount": item_rows, "data": [
                    {"item": {"itemId": ITEM if i == 0 else ITEM_B}, "payAmt": 1000}
                    for i in range(item_rows)
                ]}}
            if argv[0] == "report-campaign":
                return {"data": {"count": len(campaigns), "list": [
                    {"campaignId": cid, "campaignName": f"计划-{cid}", "originalBizCode": "onebpSearch",
                     "charge": charge, "alipayInshopAmt": amount}
                    for cid, charge, amount in campaigns
                ]}}
            if argv[0] == "api" and "/flow/" in argv[1]:
                return {"code": 0, "data": {"recordCount": 0, "data": []}}
            raise AssertionError(f"unexpected call: {platform} {argv}")
        return fake

    def test_daily_backfill_fetches_historical_mapping_and_attributes_spend(self):
        self.watch(ITEM)
        mapping_calls = []
        daily = self.daily_payloads(campaigns=[("9", 80, 240)])

        def fake(platform, argv, **kwargs):
            if argv[0] == "api" and "/report/query.json" in argv:
                mapping_calls.append(json.loads(argv[argv.index("--body") + 1]))
                return {"data": {"count": 1, "list": [report_row(DAY, 9, ITEM)]}}
            return daily(platform, argv, **kwargs)

        with patch.object(collector, "_call_json_cli", side_effect=fake):
            result = collector.backfill_daily_settled(self.db, shop=SHOP, dates=[DAY], delay=0)

        self.assertEqual(result["status"], "ok")
        self.assertEqual(result["filled_dates"], [DAY])
        self.assertEqual(len(mapping_calls), 1)
        self.assertEqual(mapping_calls[0]["splitType"], "day")
        self.assertEqual((mapping_calls[0]["startTime"], mapping_calls[0]["endTime"]), (DAY, DAY))
        batch = self.conn.execute(
            "SELECT report_date, status, row_count FROM warehouse_batch "
            "WHERE dataset='alimama.promo_units' AND report_date=?",
            (DAY,),
        ).fetchone()
        self.assertEqual(tuple(batch), (DAY, "matched_count", 1))
        board = query.get_watched_daily(self.conn, SHOP, DAY, DAY)["link_daily_board"]
        self.assertEqual(board[0]["rows"][0]["ad_channel_status"]["ztc"], "available")
        self.assertEqual(board[0]["rows"][0]["metrics"]["ztc_spend"], 80)

    def test_multi_day_report_rows_stay_on_actual_report_date(self):
        self.watch(ITEM, ITEM_B)
        for day, item_id, spend in ((DAY, ITEM, 80), (NEXT_DAY, ITEM_B, 50)):
            self.save_batch("sycm.daily_items", "rank", [
                (ITEM, ITEM, {}, {"payAmt": 100}),
                (ITEM_B, ITEM_B, {}, {"payAmt": 200}),
            ], day=day)
            self.save_batch("alimama.campaigns", "15d", collector._parse_alimama_daily_campaigns({
                "data": {"count": 1, "list": [{
                    "campaignId": "9", "campaignName": "共享计划", "originalBizCode": "onebpSearch",
                    "charge": spend, "alipayInshopAmt": spend * 3,
                }]},
            }), day=day)

        calls = []

        def fake(platform, argv, **kwargs):
            body = json.loads(argv[argv.index("--body") + 1])
            calls.append((body["startTime"], body["endTime"]))
            if body["startTime"] == DAY:
                row = report_row(DAY, 9, ITEM, date_key="statDate")
                row["statDate"] = 20261210
            else:
                row = report_row(NEXT_DAY, 9, ITEM_B, date_key="statDate")
            return {"data": {"count": 1, "list": [row]}}

        with patch.object(collector, "_call_json_cli", side_effect=fake):
            res = collector.backfill_historical_promo_units(self.db, DAY, NEXT_DAY, shop=SHOP, delay=0)
        self.assertEqual(calls, [(DAY, DAY), (NEXT_DAY, NEXT_DAY)])
        self.assertEqual(res["status"], "ok")
        self.assertEqual(res["row_count"], 2)
        self.assertEqual(res["dates"], [DAY, NEXT_DAY])
        batches = self.conn.execute(
            "SELECT report_date, row_count FROM warehouse_batch "
            "WHERE dataset='alimama.promo_units' ORDER BY report_date"
        ).fetchall()
        self.assertEqual([tuple(row) for row in batches], [(DAY, 1), (NEXT_DAY, 1)])
        rows = self.conn.execute(
            "SELECT report_date, entity_id, attrs FROM warehouse_row "
            "WHERE dataset='alimama.promo_units' ORDER BY report_date"
        ).fetchall()
        self.assertEqual([row["report_date"] for row in rows], [DAY, NEXT_DAY])
        self.assertEqual(len({row["entity_id"] for row in rows}), 2)
        self.assertEqual(json.loads(rows[0]["attrs"])["item_id"], ITEM)
        self.assertEqual(json.loads(rows[1]["attrs"])["item_id"], ITEM_B)

        day_board = query.get_watched_daily(self.conn, SHOP, DAY, DAY)["link_daily_board"]
        by_item = {row["item_id"]: row for row in day_board}
        self.assertEqual(by_item[ITEM]["rows"][0]["metrics"]["ztc_spend"], 80)
        self.assertEqual(by_item[ITEM_B]["rows"][0]["metrics"]["ztc_spend"], None)
        next_board = query.get_watched_daily(self.conn, SHOP, NEXT_DAY, NEXT_DAY)["link_daily_board"]
        next_by_item = {row["item_id"]: row for row in next_board}
        self.assertEqual(next_by_item[ITEM_B]["rows"][0]["metrics"]["ztc_spend"], 50)
        self.assertEqual(next_by_item[ITEM]["rows"][0]["metrics"]["ztc_spend"], None)

    def test_empty_or_failed_mapping_never_overwrites_existing_valid_rows(self):
        self.save_batch("alimama.promo_units", "live:snapshot", [
            ("unit", "商品", {"campaign_id": "9", "item_id": ITEM, "bizCode": "onebpSearch"}, {}),
        ])
        before = [tuple(row) for row in self.conn.execute(
            "SELECT entity_id, attrs FROM warehouse_row WHERE dataset='alimama.promo_units'"
        )]

        with patch.object(collector, "_call_json_cli", return_value={"data": {"count": 0, "list": []}}):
            empty = collector.backfill_historical_promo_units(self.db, DAY, DAY, shop=SHOP, delay=0)
        self.assertEqual(empty["status"], "empty")
        self.assertEqual([tuple(row) for row in self.conn.execute(
            "SELECT entity_id, attrs FROM warehouse_row WHERE dataset='alimama.promo_units'"
        )], before)

        with patch.object(collector, "_call_json_cli", side_effect=RuntimeError("隔离网络异常")):
            with self.assertRaisesRegex(RuntimeError, "隔离网络异常"):
                collector.backfill_historical_promo_units(self.db, DAY, DAY, shop=SHOP, delay=0)
        self.assertEqual([tuple(row) for row in self.conn.execute(
            "SELECT entity_id, attrs FROM warehouse_row WHERE dataset='alimama.promo_units'"
        )], before)

        with patch.object(collector, "_call_json_cli", return_value={
            "data": {"count": 2, "list": [report_row(DAY, 9, ITEM)]},
        }):
            partial = collector.backfill_historical_promo_units(self.db, DAY, DAY, shop=SHOP, delay=0)
        self.assertEqual(partial["status"], "partial")
        self.assertEqual([tuple(row) for row in self.conn.execute(
            "SELECT entity_id, attrs FROM warehouse_row WHERE dataset='alimama.promo_units'"
        )], before)

        with patch.object(collector, "_call_json_cli", return_value={
            "data": {"count": 1, "list": [{
                "date": DAY, "campaignId": "9", "originalBizCode": "onebpSearch", "promotions": [],
            }]},
        }):
            no_items = collector.backfill_historical_promo_units(self.db, DAY, DAY, shop=SHOP, delay=0)
        self.assertEqual(no_items["status"], "partial")
        self.assertEqual(no_items["row_count"], 0)
        self.assertEqual([tuple(row) for row in self.conn.execute(
            "SELECT entity_id, attrs FROM warehouse_row WHERE dataset='alimama.promo_units'"
        )], before)

    def test_empty_daily_refresh_does_not_overwrite_valid_settled_data(self):
        self.watch(ITEM)
        self.save_batch("sycm.daily_items", "rank", [
            (ITEM, ITEM, {}, {"payAmt": 1000}),
        ])
        self.save_batch("alimama.campaigns", "15d", collector._parse_alimama_daily_campaigns({
            "data": {"count": 1, "list": [{
                "campaignId": "9", "campaignName": "计划", "originalBizCode": "onebpSearch",
                "charge": 80, "alipayInshopAmt": 240,
            }]},
        }))
        before = self.conn.execute(
            "SELECT dataset, status, row_count FROM warehouse_batch "
            "WHERE dataset IN ('sycm.daily_items','alimama.campaigns') ORDER BY dataset"
        ).fetchall()
        before = [tuple(row) for row in before]
        daily = self.daily_payloads(item_rows=0, campaigns=())
        with patch.object(collector, "_call_json_cli", side_effect=daily):
            result = collector.backfill_daily_settled(self.db, shop=SHOP, dates=[DAY], delay=0)
        self.assertNotEqual(result["status"], "ok")
        self.assertEqual(result["filled_dates"], [])
        after = self.conn.execute(
            "SELECT dataset, status, row_count FROM warehouse_batch "
            "WHERE dataset IN ('sycm.daily_items','alimama.campaigns') ORDER BY dataset"
        ).fetchall()
        self.assertEqual([tuple(row) for row in after], before)
        self.assertEqual(self.conn.execute(
            "SELECT COUNT(*) FROM warehouse_row WHERE dataset='sycm.daily_items'"
        ).fetchone()[0], 1)

    def test_real_zero_delivery_is_empty_but_not_mapping_failure(self):
        self.watch(ITEM)
        mapping_calls = []
        daily = self.daily_payloads(item_rows=0, campaigns=[("9", 0, 0)])

        def fake(platform, argv, **kwargs):
            if argv[0] == "api" and "/report/query.json" in argv:
                mapping_calls.append(argv)
            return daily(platform, argv, **kwargs)

        with patch.object(collector, "_call_json_cli", side_effect=fake):
            result = collector.backfill_daily_settled(self.db, shop=SHOP, dates=[DAY], delay=0)
        self.assertEqual(result["status"], "ok")
        self.assertEqual(result["filled_dates"], [DAY])
        self.assertEqual(mapping_calls, [])
        batch = self.conn.execute(
            "SELECT status, row_count FROM warehouse_batch WHERE dataset='sycm.daily_items' AND report_date=?",
            (DAY,),
        ).fetchone()
        self.assertEqual(tuple(batch), ("empty", 0))
        board = query.get_watched_daily(self.conn, SHOP, DAY, DAY)["link_daily_board"]
        self.assertEqual(board[0]["rows"][0]["ad_channel_status"]["ztc"], "inactive")
        self.assertIsNone(board[0]["rows"][0]["metrics"]["ztc_spend"])
        totals = query.query_watched_daily_ad_totals(self.conn, DAY, SHOP)
        self.assertEqual(totals["coverage"], "complete")
        self.assertEqual(totals["spend"], 0)
        self.assertEqual(totals["unmapped_plan_count"], 0)

    def test_mapping_failure_marks_daily_backfill_partial(self):
        self.watch(ITEM)
        daily = self.daily_payloads(campaigns=[("9", 80, 240)])

        def fake(platform, argv, **kwargs):
            if argv[0] == "api" and "/report/query.json" in argv:
                raise RuntimeError("映射接口失败")
            return daily(platform, argv, **kwargs)

        with patch.object(collector, "_call_json_cli", side_effect=fake):
            result = collector.backfill_daily_settled(self.db, shop=SHOP, dates=[DAY], delay=0)
        self.assertEqual(result["status"], "partial")
        self.assertEqual(result["filled_dates"], [])
        self.assertTrue(any(f["platform"] == "alimama" for f in result["failures"]))
        self.assertIn("promo_units", result["summary"])

    def test_range_report_rejects_missing_or_unparseable_dates(self):
        row = report_row(DAY, 9, ITEM)
        undated = report_row(DAY, 9, ITEM)
        undated.pop("date")
        rows, invalid, duplicate = collector._parse_campaign_promotion_units_meta(
            {"data": {"list": [undated]}}, start_date=DAY, end_date=NEXT_DAY,
        )
        self.assertEqual((rows, invalid, duplicate), ([], 1, 0))
        single_rows, single_invalid, single_duplicate = collector._parse_campaign_promotion_units_meta(
            {"data": {"list": [row]}}, start_date=DAY, end_date=DAY,
        )
        self.assertEqual((len(single_rows), single_invalid, single_duplicate), (1, 0, 0))

        bad = report_row(DAY, 9, ITEM)
        bad["date"] = "not-a-date"
        rows, invalid, _ = collector._parse_campaign_promotion_units_meta(
            {"data": {"list": [bad]}}, start_date=DAY, end_date=DAY,
        )
        self.assertEqual((rows, invalid), ([], 1))

        calls = []

        def fake(platform, argv, **kwargs):
            calls.append(json.loads(argv[argv.index("--body") + 1])["startTime"])
            return {"data": {"count": 1, "list": [undated]}}

        with patch.object(collector, "_call_json_cli", side_effect=fake):
            res = collector.backfill_historical_promo_units(self.db, DAY, NEXT_DAY, shop=SHOP, delay=0)
        self.assertEqual(res["status"], "partial")
        self.assertEqual(res["row_count"], 0)
        self.assertEqual(calls, [DAY])
        self.assertEqual(self.conn.execute(
            "SELECT COUNT(*) FROM warehouse_row WHERE dataset='alimama.promo_units'"
        ).fetchone()[0], 0)

    def test_declared_count_duplicate_page_is_partial_and_preserves_rows(self):
        self.save_batch("alimama.promo_units", "live:snapshot", [
            ("unit", "商品", {"campaign_id": "9", "item_id": ITEM, "bizCode": "onebpSearch"}, {}),
        ])
        before = [tuple(row) for row in self.conn.execute(
            "SELECT entity_id, attrs FROM warehouse_row WHERE dataset='alimama.promo_units'"
        )]

        row = report_row(DAY, 9, ITEM)
        with patch.object(collector, "_call_json_cli", return_value={
            "data": {"count": 2, "list": [row, dict(row)]},
        }):
            res = collector.backfill_historical_promo_units(self.db, DAY, DAY, shop=SHOP, delay=0)
        self.assertEqual(res["status"], "partial")
        self.assertEqual(res["row_count"], 0)
        self.assertEqual([tuple(row) for row in self.conn.execute(
            "SELECT entity_id, attrs FROM warehouse_row WHERE dataset='alimama.promo_units'"
        )], before)

        with patch.object(collector, "_call_json_cli", return_value={
            "data": {"count": 2, "list": [row, {**row, "charge": 1}]},
        }):
            res = collector.backfill_historical_promo_units(self.db, DAY, DAY, shop=SHOP, delay=0)
        self.assertEqual(res["status"], "partial")
        self.assertEqual(res["row_count"], 0)
        self.assertEqual([tuple(row) for row in self.conn.execute(
            "SELECT entity_id, attrs FROM warehouse_row WHERE dataset='alimama.promo_units'"
        )], before)

    def test_mapping_failure_is_retried_without_refetching_daily_rows(self):
        self.watch(ITEM)
        mapping_calls = []
        daily = self.daily_payloads(campaigns=[("9", 80, 240)])

        def first_fake(platform, argv, **kwargs):
            if argv[0] == "api" and "/report/query.json" in argv:
                mapping_calls.append(json.loads(argv[argv.index("--body") + 1]))
                return {"data": {"count": 0, "list": []}}
            return daily(platform, argv, **kwargs)

        with patch.object(collector, "_call_json_cli", side_effect=first_fake):
            first = collector.backfill_daily_settled(
                self.db, shop=SHOP, dates=[NEXT_DAY], delay=0,
            )
        self.assertEqual(first["status"], "partial")
        self.assertEqual(first["filled_dates"], [])
        self.assertEqual(collector.find_missing_daily_dates(self.db, SHOP, 1), [
            (NEXT_DAY, False, True, []),
        ])

        def retry_fake(platform, argv, **kwargs):
            if argv[0] == "api" and "/report/query.json" in argv:
                mapping_calls.append(json.loads(argv[argv.index("--body") + 1]))
                return {"data": {"count": 1, "list": [report_row(NEXT_DAY, 9, ITEM)]}}
            raise AssertionError(f"daily rows should not be refetched: {platform} {argv}")

        with patch.object(collector, "_call_json_cli", side_effect=retry_fake):
            retry = collector.backfill_daily_settled(
                self.db, shop=SHOP, lookback_days=1, delay=0,
            )
        self.assertEqual(retry["status"], "ok")
        self.assertEqual(retry["filled_dates"], [NEXT_DAY])
        self.assertEqual(len(mapping_calls), 2)
        self.assertEqual(mapping_calls[-1]["startTime"], NEXT_DAY)
        self.assertEqual(mapping_calls[-1]["endTime"], NEXT_DAY)

    def test_yesterday_all_empty_is_pending_but_historical_empty_is_confirmed(self):
        self.watch(ITEM)
        empty = self.daily_payloads(item_rows=0, campaigns=())
        with patch.object(collector, "_call_json_cli", side_effect=empty):
            historical = collector.backfill_daily_settled(
                self.db, shop=SHOP, dates=[DAY], delay=0,
            )
        self.assertEqual(historical["status"], "ok")
        self.assertEqual(historical["filled_dates"], [DAY])
        self.assertNotIn(DAY, [
            row[0] for row in collector.find_missing_daily_dates(self.db, SHOP, 2)
        ])

        with patch.object(collector, "_call_json_cli", side_effect=empty):
            pending = collector.backfill_daily_settled(
                self.db, shop=SHOP, dates=[NEXT_DAY], delay=0,
            )
        self.assertEqual(pending["status"], "partial")
        self.assertEqual(pending["filled_dates"], [])
        self.assertIn(f"待出数:{NEXT_DAY}", pending["summary"])
        self.assertEqual(collector.find_missing_daily_dates(self.db, SHOP, 1), [
            (NEXT_DAY, True, True, [ITEM]),
        ])

        def ready_fake(platform, argv, **kwargs):
            if argv[0] == "api" and "/report/query.json" in argv:
                return {"data": {"count": 1, "list": [report_row(NEXT_DAY, 9, ITEM)]}}
            if argv[0] == "item-list":
                return {"data": {"recordCount": 1, "data": [
                    {"item": {"itemId": ITEM}, "payAmt": 1000},
                ]}}
            if argv[0] == "report-campaign":
                return {"data": {"count": 1, "list": [{
                    "campaignId": "9", "campaignName": "计划-9", "originalBizCode": "onebpSearch",
                    "charge": 80, "alipayInshopAmt": 240,
                }]}}
            return {"code": 0, "data": {"recordCount": 0, "data": []}}

        with patch.object(collector, "_call_json_cli", side_effect=ready_fake):
            retry = collector.backfill_daily_settled(
                self.db, shop=SHOP, lookback_days=1, delay=0,
            )
        self.assertEqual(retry["status"], "ok")
        self.assertEqual(retry["filled_dates"], [NEXT_DAY])

    def test_save_batch_savepoint_does_not_commit_outer_transaction(self):
        self.save_batch("alimama.campaigns", "15d", collector._parse_alimama_daily_campaigns({
            "data": {"count": 1, "list": [{
                "campaignId": "9", "campaignName": "计划", "originalBizCode": "onebpSearch",
                "charge": 80, "alipayInshopAmt": 240,
            }]},
        }))
        self.conn.execute("BEGIN")
        self.conn.execute(
            "INSERT INTO watched_items(shop,item_id,title,enabled,added_at) VALUES(?,?,?,1,?)",
            (SHOP, ITEM, "临时关注", DAY),
        )
        written = collector._save_wh_batch(
            self.conn, SHOP, "sycm.daily_items", DAY, "rank", f"{DAY}T09:00:00+08:00",
            [(ITEM, ITEM, {}, {"payAmt": 1000})],
            status="matched_count", source_count=1,
        )
        self.assertTrue(written)
        self.assertTrue(self.conn.in_transaction)
        self.conn.rollback()
        self.assertEqual(self.conn.execute(
            "SELECT COUNT(*) FROM warehouse_row WHERE dataset='sycm.daily_items'"
        ).fetchone()[0], 0)
        self.assertEqual(self.conn.execute(
            "SELECT COUNT(*) FROM watched_items WHERE item_id=?", (ITEM,),
        ).fetchone()[0], 0)
        self.assertEqual(self.conn.execute(
            "SELECT COUNT(*) FROM warehouse_row WHERE dataset='alimama.campaigns'"
        ).fetchone()[0], 1)

        self.conn.execute("BEGIN")
        self.conn.execute(
            "INSERT INTO watched_items(shop,item_id,title,enabled,added_at) VALUES(?,?,?,1,?)",
            (SHOP, ITEM, "临时关注", DAY),
        )
        preserved = collector._save_wh_batch(
            self.conn, SHOP, "alimama.campaigns", DAY, "15d", f"{DAY}T09:00:00+08:00", [],
            status="empty", source_count=0,
        )
        self.assertFalse(preserved)
        self.assertTrue(self.conn.in_transaction)
        self.conn.rollback()
        self.assertEqual(self.conn.execute(
            "SELECT COUNT(*) FROM watched_items WHERE item_id=?", (ITEM,),
        ).fetchone()[0], 0)
        self.assertEqual(self.conn.execute(
            "SELECT COUNT(*) FROM warehouse_row WHERE dataset='alimama.campaigns'"
        ).fetchone()[0], 1)

    def test_mapping_date_span_and_pagination_budget_are_bounded(self):
        with self.assertRaisesRegex(ValueError, "最多查询"):
            collector.backfill_historical_promo_units(
                self.db, "2026-11-01", "2026-12-10", shop=SHOP, delay=0,
            )
        with self.assertRaisesRegex(ValueError, "不能早于"):
            collector.backfill_historical_promo_units(
                self.db, NEXT_DAY, DAY, shop=SHOP, delay=0,
            )
        calls = []

        def endless(platform, argv, **kwargs):
            calls.append(json.loads(argv[argv.index("--body") + 1]))
            offset = calls[-1]["offset"]
            return {"data": {"count": 100000, "list": [
                report_row(DAY, f"{offset + i}", ITEM) for i in range(100)
            ]}}

        with patch.object(collector, "_call_json_cli", side_effect=endless):
            res = collector.backfill_historical_promo_units(self.db, DAY, DAY, shop=SHOP, delay=0)
        self.assertEqual(res["status"], "partial")
        self.assertEqual(len(calls), collector._PROMO_MAX_PAGES)
        self.assertEqual(res["row_count"], 0)

    def test_non_item_short_video_promotions_do_not_fail_mapping_backfill(self):
        short_video_row = {
            "date": DAY,
            "campaignId": "17103012731",
            "campaignName": "超级短视频_20261209",
            "originalBizCode": "onebpShortVideo",
            "promotionId": "277842058603430",
            "subPromotionTypeStr": "SHORT_VIDEO",
            "linkUrl": "https://market.m.taobao.com/app/tb-source-app/video-fullpage/pages/index?id=1339825352909284",
            "promotions": [{
                "promotionId": "1339825352909284",
                "promotionName": "短视频素材",
                "subPromotionTypeStr": "SHORT_VIDEO",
                "linkUrl": "https://market.m.taobao.com/app/tb-source-app/video-fullpage/pages/index?id=1339825352909284",
            }],
        }

        def mixed_fake(platform, argv, **kwargs):
            return {"data": {"count": 2, "list": [report_row(DAY, "9", ITEM), short_video_row]}}

        with patch.object(collector, "_call_json_cli", side_effect=mixed_fake):
            res = collector.backfill_historical_promo_units(self.db, DAY, DAY, shop=SHOP, delay=0)
        self.assertEqual(res["status"], "ok")
        self.assertTrue(res["verified"])
        self.assertEqual(res["row_count"], 1)


if __name__ == "__main__":
    unittest.main()
