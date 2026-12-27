"""Daily ad attribution date mapping and explicit-channel coverage tests.

All fixtures live in a TemporaryDirectory SQLite database; no real shop data,
browser or user profile is touched.
"""
from __future__ import annotations

from collections import Counter
from datetime import datetime
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from miao import _base_query, collector, query
from miao.config import CN
from miao.report_metrics import calculate_paid_metrics
from miao.schema import ensure_miao_schema

SHOP = "隔离映射店"
ITEM_A = "100000000011"
ITEM_B = "100000000012"
ITEM_C = "100000000013"
DAY = "2026-12-10"
BEFORE = "2026-12-09"
MID = "2026-12-11"
AFTER = "2026-12-12"
NEXT_DAY = "2026-12-13"


class FixedDateTime(datetime):
    @classmethod
    def now(cls, tz=None):
        current = cls(2026, 12, 14, 9, 5, tzinfo=CN)
        return current.astimezone(tz) if tz is not None else current.replace(tzinfo=None)


class DailyAdMappingTest(unittest.TestCase):
    def setUp(self):
        self.addCleanup(patch.stopall)
        patch.object(collector, "datetime", FixedDateTime).start()
        patch.object(query, "datetime", FixedDateTime).start()
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.db = Path(directory.name) / "mapping.sqlite"
        self.conn = sqlite3.connect(self.db)
        self.addCleanup(self.conn.close)
        self.conn.row_factory = sqlite3.Row
        ensure_miao_schema(self.conn)

    def watch(self, *item_ids):
        with self.conn:
            self.conn.executemany(
                "INSERT INTO watched_items(shop,item_id,title,enabled,added_at) VALUES(?,?,?,1,?)",
                [(SHOP, iid, iid, DAY) for iid in item_ids],
            )

    def save(self, dataset, scope, rows, day=DAY, at=None, **coverage):
        collector._save_wh_batch(
            self.conn, SHOP, dataset, day, scope,
            at or f"{day}T09:00:00+08:00", rows, **coverage,
        )

    def daily_item(self, day, item_id=ITEM_A):
        self.daily_items(day, item_id)

    def daily_items(self, day, *item_ids):
        self.save(
            "sycm.daily_items", "rank",
            [(item_id, item_id, {}, {"payAmt": 1000, "itmUv": 100}) for item_id in item_ids],
            day,
        )

    def campaign_row(self, campaign_id, spend, gmv, *, biz="onebpSearch", day=DAY):
        return (
            f"{day}:{campaign_id}",
            f"{biz}-{campaign_id}",
            {"campaign_id": campaign_id, "bizCode": biz, "originalBizCode": biz},
            {"charge": spend, "alipayInshopAmt": gmv},
        )

    def daily_ad(self, day, *rows):
        self.save("alimama.campaigns", "15d", list(rows), day)

    def live_mapping(self, day, entries, at=None):
        self.save(
            "alimama.promo_units", at or f"{day}T09:00:00+08:00",
            [(f"live:{day}:{i}", "", {"bizCode": ch, "campaign_id": cid, "item_id": iid}, {})
             for i, (ch, cid, iid) in enumerate(entries)],
            day,
            at=at or f"{day}T09:00:00+08:00",
            status="matched_count",
        )

    def official_mapping(
        self,
        report_day,
        entries,
        *,
        start=None,
        end=None,
        observed_at=None,
        per_day=False,
    ):
        start = start or report_day
        end = end or report_day
        rows = []
        for i, (ch, cid, iid) in enumerate(entries):
            attrs = {"bizCode": ch, "campaign_id": cid, "item_id": iid}
            if per_day:
                attrs["report_date"] = report_day
            rows.append((f"official:{report_day}:{i}", "", attrs, {}))
        self.save(
            "alimama.promo_units",
            f"report:campaign_promotion:{start}:{end}",
            rows,
            report_day,
            at=observed_at or f"{report_day}T00:00:00+08:00",
            status="matched_count",
        )

    def board_row(self, day, item_id=ITEM_A):
        board = query.get_watched_daily(self.conn, SHOP, day, day)["link_daily_board"]
        item = next(entry for entry in board if entry["item_id"] == item_id)
        return next(row for row in item["rows"] if row["date"] == day)

    def assert_mapping(self, day, expected, *, allow_future=True):
        expected_mapping = {
            key: Counter(items) for key, items in expected.items()
        }
        legacy = _base_query._promo_item_map(
            self.conn, SHOP, day, f"{day}T23:59:59.999999+08:00",
            allow_future_fallback=allow_future,
        )
        index = _base_query.PromoItemMapIndex(self.conn, SHOP)
        indexed = index.mapping_for(
            day, f"{day}T23:59:59.999999+08:00", allow_future_fallback=allow_future,
        )
        self.assertEqual(legacy, expected_mapping)
        self.assertEqual(indexed, expected_mapping)

    def test_legacy_official_range_only_applies_inside_its_dates(self):
        self.watch(ITEM_A)
        for day in (BEFORE, DAY, MID, AFTER):
            self.daily_item(day)
            self.daily_ad(day, self.campaign_row("c1", 100, 200, day=day))
        # Legacy range batch: one batch stored at range start, no per-row report_date.
        self.official_mapping(DAY, [("onebpSearch", "c1", ITEM_A)], start=DAY, end=MID)

        self.assert_mapping(BEFORE, {})
        for day in (DAY, MID):
            self.assert_mapping(day, {("ztc", "c1"): {ITEM_A: 1}})
        self.assert_mapping(AFTER, {})

        before = self.board_row(BEFORE)
        self.assertEqual(before["ad_channel_status"]["ztc"], "mapping_unknown")
        self.assertIsNone(before["metrics"]["ztc_spend"])
        self.assertEqual(before["metrics"]["ztc_active"], True)
        inside = self.board_row(MID)
        self.assertEqual(inside["ad_channel_status"]["ztc"], "available")
        self.assertEqual(inside["metrics"]["ztc_spend"], 100)
        self.assertEqual(inside["metrics"]["ztc_gmv"], 200)
        after = self.board_row(AFTER)
        self.assertEqual(after["ad_channel_status"]["ztc"], "mapping_unknown")
        self.assertIsNone(after["metrics"]["ztc_spend"])

        totals_before = query.get_watched_daily(self.conn, SHOP, BEFORE, BEFORE)["daily_ad_totals"][BEFORE]
        self.assertIsNone(totals_before["spend"])
        self.assertIsNone(totals_before["attributed_gmv"])
        self.assertEqual(totals_before["unmapped_plan_count"], 1)
        totals_inside = query.get_watched_daily(self.conn, SHOP, MID, MID)["daily_ad_totals"][MID]
        self.assertEqual(totals_inside["spend"], 100)
        self.assertEqual(totals_inside["attributed_gmv"], 200)
        self.assertEqual(totals_inside["unmapped_plan_count"], 0)

    def test_legacy_same_day_scope_without_report_date_applies_on_that_day(self):
        self.watch(ITEM_A)
        for day in (BEFORE, DAY, MID):
            self.daily_item(day)
            self.daily_ad(day, self.campaign_row("c1", 100, 200, day=day))
        # Old single-day batch shape: scope DAY:DAY, no attrs.report_date.
        self.official_mapping(DAY, [("onebpSearch", "c1", ITEM_A)], start=DAY, end=DAY)

        self.assert_mapping(DAY, {("ztc", "c1"): {ITEM_A: 1}})
        self.assert_mapping(BEFORE, {})
        self.assert_mapping(MID, {})
        self.assertEqual(self.board_row(DAY)["ad_channel_status"]["ztc"], "available")
        self.assertEqual(self.board_row(DAY)["metrics"]["ztc_spend"], 100)

    def test_legacy_cross_day_range_is_never_an_exact_single_day(self):
        self.watch(ITEM_A, ITEM_B)
        for day in (DAY, MID, AFTER):
            self.daily_items(day, ITEM_A, ITEM_B)
            self.daily_ad(day, self.campaign_row("c1", 100, 200, day=day))
        # Old cross-day range, no attrs.report_date; even if stored on MID it
        # covers the range and must lose to an exact-day official snapshot.
        self.official_mapping(MID, [("onebpSearch", "c1", ITEM_A)], start=DAY, end=AFTER)
        self.official_mapping(MID, [("onebpSearch", "c1", ITEM_B)], start=MID, end=MID, per_day=True)

        self.assert_mapping(DAY, {("ztc", "c1"): {ITEM_A: 1}})
        self.assert_mapping(MID, {("ztc", "c1"): {ITEM_B: 1}})
        self.assert_mapping(AFTER, {("ztc", "c1"): {ITEM_A: 1}})

    def test_per_day_official_batches_with_shared_scope_never_leak_across_days(self):
        self.watch(ITEM_A, ITEM_B)
        for day in (DAY, MID, AFTER):
            self.daily_items(day, ITEM_A, ITEM_B)
            self.daily_ad(day, self.campaign_row("c1", 100, 200, day=day))
        # New collector layout: one batch per day, same range scope, report_date attr.
        self.official_mapping(DAY, [("onebpSearch", "c1", ITEM_A)], start=DAY, end=AFTER, per_day=True)
        self.official_mapping(MID, [("onebpSearch", "c1", ITEM_B)], start=DAY, end=AFTER, per_day=True)

        self.assert_mapping(DAY, {("ztc", "c1"): {ITEM_A: 1}})
        self.assert_mapping(MID, {("ztc", "c1"): {ITEM_B: 1}})
        self.assert_mapping(AFTER, {})

        mid_a = self.board_row(MID, ITEM_A)
        mid_b = self.board_row(MID, ITEM_B)
        self.assertEqual(mid_a["ad_channel_status"]["ztc"], "inactive")
        self.assertIsNone(mid_a["metrics"]["ztc_spend"])
        self.assertEqual(mid_b["ad_channel_status"]["ztc"], "available")
        self.assertEqual(mid_b["metrics"]["ztc_spend"], 100)
        after_a = self.board_row(AFTER, ITEM_A)
        self.assertEqual(after_a["ad_channel_status"]["ztc"], "mapping_unknown")
        self.assertIsNone(after_a["metrics"]["ztc_spend"])

    def test_single_per_day_official_batch_does_not_cover_later_range_days(self):
        self.watch(ITEM_A)
        self.daily_item(MID)
        self.daily_ad(MID, self.campaign_row("c1", 100, 200, day=MID))
        # Only one batch exists for the range, but it explicitly carries a report_date,
        # so it must not be mistaken for a legacy whole-range snapshot.
        self.official_mapping(DAY, [("onebpSearch", "c1", ITEM_A)], start=DAY, end=AFTER, per_day=True)
        self.assert_mapping(DAY, {("ztc", "c1"): {ITEM_A: 1}})
        self.assert_mapping(MID, {})

    def test_exact_day_official_mapping_wins_over_range_and_live(self):
        self.official_mapping(
            DAY,
            [
                ("onebpSearch", "c1", ITEM_A),
                ("onebpSearch", "c3", ITEM_A),
                ("onebpSearch", "c4", ITEM_A),
            ],
            start=DAY,
            end=AFTER,
        )
        self.official_mapping(
            MID,
            [("onebpSearch", "c1", ITEM_B), ("onebpSearch", "c4", ITEM_B)],
            start=MID,
            end=MID,
            per_day=True,
        )
        self.live_mapping(DAY, [("onebpSearch", "c3", ITEM_C)])
        self.live_mapping(MID, [("onebpSearch", "c4", ITEM_C)])

        # c1: exact-day official beats legacy range; c4: exact-day official beats live;
        # c3: live snapshot beats legacy range, which is only a fallback.
        self.assert_mapping(DAY, {
            ("ztc", "c1"): {ITEM_A: 1},
            ("ztc", "c3"): {ITEM_C: 1},
            ("ztc", "c4"): {ITEM_A: 1},
        })
        self.assert_mapping(MID, {
            ("ztc", "c1"): {ITEM_B: 1},
            ("ztc", "c3"): {ITEM_C: 1},
            ("ztc", "c4"): {ITEM_B: 1},
        })
        self.assert_mapping(AFTER, {
            ("ztc", "c1"): {ITEM_A: 1},
            ("ztc", "c3"): {ITEM_C: 1},
            ("ztc", "c4"): {ITEM_C: 1},
        })

    def test_backfilled_official_day_mapping_restores_daily_attribution(self):
        self.watch(ITEM_A)
        self.daily_item(DAY)
        self.daily_ad(DAY, self.campaign_row("c1", 130, 260, day=DAY))

        before = self.board_row(DAY)
        self.assertEqual(before["ad_channel_status"]["ztc"], "mapping_unknown")
        self.assertIsNone(before["metrics"]["ztc_spend"])
        self.assertIsNone(before["metrics"]["ztc_gmv"])
        before_totals = query.query_watched_daily_ad_totals(self.conn, DAY, SHOP)
        self.assertIsNone(before_totals["spend"])
        self.assertEqual(before_totals["unmapped_plan_count"], 1)
        self.assertEqual(before_totals["unmapped_channels"], ["ztc"])

        self.official_mapping(DAY, [("onebpSearch", "c1", ITEM_A)], per_day=True)

        after = self.board_row(DAY)
        self.assertEqual(after["ad_channel_status"]["ztc"], "available")
        self.assertEqual(after["metrics"]["ztc_spend"], 130)
        self.assertEqual(after["metrics"]["ztc_gmv"], 260)
        self.assertEqual(after["metrics"]["ztc_active"], True)
        daily = query.get_watched_daily(self.conn, SHOP, DAY, DAY)
        after_totals = daily["daily_ad_totals"][DAY]
        self.assertEqual(after_totals["spend"], 130)
        self.assertEqual(after_totals["attributed_gmv"], 260)
        self.assertEqual(after_totals["unmapped_plan_count"], 0)
        self.assertEqual(after_totals["unmapped_channels"], [])
        self.assertEqual(
            query.query_watched_daily_ad_totals(self.conn, DAY, SHOP)["channels"],
            after_totals["channels"],
        )

    def test_unmapped_channel_keeps_other_explicit_channel_details_without_zero(self):
        self.watch(ITEM_A)
        self.daily_item(DAY)
        self.daily_ad(
            DAY,
            self.campaign_row("c1", 80, 160, biz="onebpSearch", day=DAY),
            self.campaign_row("c2", 50, 100, biz="onebpDisplay", day=DAY),
        )
        self.live_mapping(DAY, [("onebpSearch", "c1", ITEM_A)])

        row = self.board_row(DAY)
        self.assertEqual(row["ad_channel_status"], {
            "ztc": "available", "crowd": "mapping_unknown", "site": "inactive", "video": "inactive",
        })
        metrics = row["metrics"]
        self.assertEqual(metrics["ztc_spend"], 80)
        self.assertEqual(metrics["ztc_gmv"], 160)
        self.assertIsNone(metrics["crowd_spend"])
        self.assertIsNone(metrics["crowd_gmv"])
        self.assertIsNone(metrics["site_spend"])
        self.assertEqual(metrics["ztc_active"], True)
        self.assertEqual(metrics["crowd_active"], True)
        self.assertEqual(metrics["site_active"], False)
        paid = calculate_paid_metrics(metrics)
        self.assertIsNone(paid["spend"])
        self.assertIsNone(paid["attributed_gmv"])

        totals = query.get_watched_daily(self.conn, SHOP, DAY, DAY)["daily_ad_totals"][DAY]
        self.assertEqual(totals["coverage"], "complete")
        self.assertEqual(totals["channels"]["ztc"]["spend"], 80)
        self.assertEqual(totals["channels"]["ztc"]["gmv"], 160)
        self.assertNotIn("crowd", totals["channels"])
        self.assertEqual(totals["shop_channels"]["crowd"]["spend"], 50)
        self.assertEqual(totals["shop_channels"]["crowd"]["gmv"], 100)
        self.assertIsNone(totals["spend"])
        self.assertIsNone(totals["attributed_gmv"])
        self.assertEqual(totals["unmapped_plan_count"], 1)
        self.assertEqual(totals["unmapped_channels"], ["crowd"])

    def test_unknown_channel_plan_never_guesses_a_channel_or_zero(self):
        self.watch(ITEM_A)
        self.daily_item(DAY)
        row = (
            f"{DAY}:c9", "未知场景-c9",
            {"campaign_id": "c9", "bizCode": "onebpUnknownScene", "originalSceneName": "未知推广"},
            {"charge": 30, "alipayInshopAmt": 60},
        )
        self.daily_ad(DAY, row)
        self.live_mapping(DAY, [("onebpUnknownScene", "c9", ITEM_A)])

        board_row = self.board_row(DAY)
        self.assertEqual(board_row["ad_channel_status"], {
            "ztc": "mapping_unknown", "crowd": "mapping_unknown",
            "site": "mapping_unknown", "video": "mapping_unknown",
        })
        for channel in ("ztc", "crowd", "site", "video"):
            self.assertIsNone(board_row["metrics"][f"{channel}_spend"])
            self.assertIsNone(board_row["metrics"][f"{channel}_gmv"])
            self.assertEqual(board_row["metrics"][f"{channel}_active"], True)
        self.assertIsNone(calculate_paid_metrics(board_row["metrics"])["spend"])

        totals = query.get_watched_daily(self.conn, SHOP, DAY, DAY)["daily_ad_totals"][DAY]
        self.assertEqual(totals["channels"]["unknown"]["spend"], 30)
        for channel in ("ztc", "crowd", "site", "video"):
            self.assertNotIn(channel, totals["channels"])
        # The plan's spend is known, but its channel split is not guessed.
        self.assertEqual(totals["spend"], 30)
        self.assertEqual(totals["attributed_gmv"], 60)

    def test_official_day_mapping_combines_with_live_future_fallback(self):
        self.watch(ITEM_A)
        self.daily_item(DAY)
        self.daily_ad(
            DAY,
            self.campaign_row("c1", 50, 100, day=DAY),
            self.campaign_row("c2", 80, 160, day=DAY),
        )
        self.official_mapping(DAY, [("onebpSearch", "c1", ITEM_A)], per_day=True)
        self.live_mapping(NEXT_DAY, [("onebpSearch", "c2", ITEM_A)])

        self.assert_mapping(DAY, {
            ("ztc", "c1"): {ITEM_A: 1},
            ("ztc", "c2"): {ITEM_A: 1},
        })
        row = self.board_row(DAY)
        self.assertEqual(row["ad_channel_status"]["ztc"], "available")
        self.assertEqual(row["metrics"]["ztc_spend"], 130)
        totals = query.get_watched_daily(self.conn, SHOP, DAY, DAY)["daily_ad_totals"][DAY]
        self.assertEqual(totals["spend"], 130)
        self.assertEqual(totals["attributed_gmv"], 260)

    def test_latest_display_mapping_keeps_official_fallback_and_live_recency(self):
        self.official_mapping(
            DAY,
            [
                ("onebpSearch", "c1", ITEM_A),
                ("onebpSearch", "c2", ITEM_A),
                ("onebpSearch", "c3", ITEM_A),
            ],
            start=DAY,
            end=AFTER,
            per_day=True,
        )
        self.live_mapping(DAY, [("onebpSearch", "c1", ITEM_B)])
        self.live_mapping(NEXT_DAY, [("onebpSearch", "c2", ITEM_C)])

        index = _base_query.PromoItemMapIndex(self.conn, SHOP)
        day_mapping = index.mapping_for(DAY, f"{DAY}T23:59:59.999999+08:00")
        self.assertEqual(day_mapping[("ztc", "c1")], Counter({ITEM_A: 1}))
        self.assertEqual(day_mapping[("ztc", "c2")], Counter({ITEM_A: 1}))
        latest = index.latest_mapping()
        self.assertEqual(latest[("ztc", "c1")], Counter({ITEM_B: 1}))
        self.assertEqual(latest[("ztc", "c2")], Counter({ITEM_C: 1}))
        self.assertEqual(latest[("ztc", "c3")], Counter({ITEM_A: 1}))

    def test_campaigns_tab_keeps_official_only_mapping(self):
        self.watch(ITEM_A)
        self.daily_item(DAY)
        self.daily_ad(DAY, self.campaign_row("c1", 130, 260, day=DAY))
        self.official_mapping(DAY, [("onebpSearch", "c1", ITEM_A)], per_day=True)
        campaigns = query.get_watched_campaigns(self.conn, SHOP, DAY, DAY)
        item = next(row for row in campaigns["items"] if row["item_id"] == ITEM_A)
        self.assertIn("c1", {row["campaign_id"] for row in item["campaigns"]})

    def test_missing_daily_dates_flags_settled_day_with_missing_mapping(self):
        self.watch(ITEM_A)
        self.daily_item(DAY)
        self.daily_ad(DAY, self.campaign_row("c1", 130, 260, day=DAY))
        self.save(
            "sycm.daily_item_flow", f"day:{DAY}:{ITEM_A}",
            [(f"{DAY}:{ITEM_A}:search", "", {"item_id": ITEM_A}, {"uv": 10})],
            DAY,
            status="matched_count", source_count=1,
        )
        before = query.get_watched_daily(self.conn, SHOP)["missing_daily_dates"]
        self.assertIn(DAY, before)

        self.official_mapping(DAY, [("onebpSearch", "c1", ITEM_A)], per_day=True)
        after = query.get_watched_daily(self.conn, SHOP)["missing_daily_dates"]
        self.assertNotIn(DAY, after)

    def test_missing_daily_dates_flags_yesterday_all_empty_when_watched(self):
        self.watch(ITEM_A)
        self.save("sycm.daily_items", "rank", [], NEXT_DAY, status="empty", source_count=0)
        self.save("alimama.campaigns", "15d", [], NEXT_DAY, status="empty", source_count=0)
        self.save(
            "sycm.daily_item_flow", f"day:{NEXT_DAY}:{ITEM_A}", [],
            NEXT_DAY, status="empty", source_count=0,
        )
        missing = query.get_watched_daily(self.conn, SHOP)["missing_daily_dates"]
        self.assertIn(NEXT_DAY, missing)

    def test_empty_yesterday_without_watched_items_is_not_a_gap(self):
        self.save("sycm.daily_items", "rank", [], NEXT_DAY, status="empty", source_count=0)
        self.save("alimama.campaigns", "15d", [], NEXT_DAY, status="empty", source_count=0)
        missing = query.get_watched_daily(self.conn, SHOP)["missing_daily_dates"]
        self.assertNotIn(NEXT_DAY, missing)

    def test_historical_confirmed_empty_day_with_watched_items_is_not_flagged(self):
        self.watch(ITEM_A)
        for day in (DAY, MID, AFTER, NEXT_DAY):
            self.save("sycm.daily_items", "rank", [], day, status="empty", source_count=0)
            self.save("alimama.campaigns", "15d", [], day, status="empty", source_count=0)
            self.save(
                "sycm.daily_item_flow", f"day:{day}:{ITEM_A}", [],
                day, status="empty", source_count=0,
            )
        missing = query.get_watched_daily(self.conn, SHOP)["missing_daily_dates"]
        self.assertNotIn(DAY, missing)
        self.assertNotIn(MID, missing)
        self.assertNotIn(AFTER, missing)
        self.assertIn(NEXT_DAY, missing)

    def test_gap_plan_flags_mapping_gap_and_recovers_after_official_mapping(self):
        self.watch(ITEM_A)
        self.daily_item(DAY)
        self.daily_ad(DAY, self.campaign_row("c1", 130, 260, day=DAY))
        self.save(
            "sycm.daily_item_flow", f"day:{DAY}:{ITEM_A}",
            [(f"{DAY}:{ITEM_A}:search", "", {"item_id": ITEM_A}, {"uv": 10})],
            DAY,
            status="matched_count", source_count=1,
        )
        gap = {
            day: (missing_sycm, missing_ad, missing_flow)
            for day, missing_sycm, missing_ad, missing_flow
            in collector.find_missing_daily_dates(self.db, SHOP, 30)
        }
        self.assertIn(DAY, gap)
        self.assertTrue(gap[DAY][1])

        self.official_mapping(DAY, [("onebpSearch", "c1", ITEM_A)], per_day=True)
        gap_after = {
            day for day, *_ in collector.find_missing_daily_dates(self.db, SHOP, 30)
        }
        self.assertNotIn(DAY, gap_after)

    def test_gap_plan_flags_yesterday_all_empty_when_watched(self):
        self.watch(ITEM_A)
        self.save("sycm.daily_items", "rank", [], NEXT_DAY, status="empty", source_count=0)
        self.save("alimama.campaigns", "15d", [], NEXT_DAY, status="empty", source_count=0)
        self.save(
            "sycm.daily_item_flow", f"day:{NEXT_DAY}:{ITEM_A}", [],
            NEXT_DAY, status="empty", source_count=0,
        )
        gap = collector.find_missing_daily_dates(self.db, SHOP, 1)
        self.assertEqual(gap, [(NEXT_DAY, True, True, [ITEM_A])])


if __name__ == "__main__":
    unittest.main()
