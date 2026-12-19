"""Offline regression tests for supplement deductions in daily and hourly reports."""
from datetime import datetime
import json
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from miao import _base_query, collector, query
from miao.config import CN
from miao.report_metrics import calculate_paid_metrics
from miao.schema import ensure_miao_schema


SHOP = "QA"
OTHER_SHOP = "QA-OTHER"
ITEM = "100000000001"
OTHER_ITEM = "200000000001"
DAY = "2026-11-27"
PREV_DAY = "2026-11-26"
ITEMS = "sycm.live_item_overview"


def ts(hm, day=DAY):
    return f"{day}T{hm}:00+08:00" if len(hm) == 5 else f"{day}T{hm}+08:00"


def item(**metrics):
    return ITEM, "样本", {}, metrics


def item_at(observed_at, **metrics):
    return ITEM, "样本", {"observed_at": observed_at}, metrics


class FixedClock(datetime):
    current = datetime(2026, 11, 28, 11, 0, tzinfo=CN)

    @classmethod
    def now(cls, tz=None):
        return cls.current.astimezone(tz) if tz else cls.current.replace(tzinfo=None)


class SupplementReportTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.db_path = Path(tmp.name) / "offline.sqlite3"
        self.conn = sqlite3.connect(self.db_path)
        self.conn.row_factory = sqlite3.Row
        self.addCleanup(self.conn.close)
        ensure_miao_schema(self.conn)
        self.watch(ITEM)
        for module in (_base_query, query, collector):
            clock = patch.object(module, "datetime", FixedClock)
            clock.start()
            self.addCleanup(clock.stop)
        self.addCleanup(setattr, FixedClock, "current", datetime(2026, 11, 28, 11, 0, tzinfo=CN))

    def watch(self, iid):
        self.conn.execute(
            "INSERT INTO watched_items (shop, item_id, title, added_at) VALUES (?, ?, ?, ?)",
            (SHOP, iid, iid, ts("00:00")),
        )
        self.conn.commit()

    def supplement(self, order_id, paid_at, amount, *, units=1, buyers=0, uv=0,
                   item_id=ITEM, shop=SHOP):
        self.conn.execute(
            """
            INSERT INTO supplement_orders
                (shop, item_id, order_id, paid_at, amount, units, buyers, uv)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (shop, item_id, order_id, paid_at, amount, units, buyers, uv),
        )
        self.conn.commit()

    def daily_item(self, day, metrics):
        collector._save_wh_batch(
            self.conn, SHOP, "sycm.daily_items", day, "rank", ts("12:00", day),
            [item(**metrics)],
        )

    def batch(self, dataset, hm, rows, *, observed=None, day=DAY):
        collector._save_wh_batch(
            self.conn, SHOP, dataset, day, ts(hm, day), ts(observed or hm, day), rows,
        )

    def daily_row(self, result, iid=ITEM, day=DAY):
        entry = next(item for item in result["link_daily_board"] if item["item_id"] == iid)
        return next(row for row in entry["rows"] if row["date"] == day)

    def hourly_row(self, result, hour, iid=ITEM):
        entry = next(item for item in result["link_hourly_board"] if item["item_id"] == iid)
        return next(row for row in entry["rows"] if row["hour"] == hour)

    def test_daily_report_deducts_supplements_and_counts_unique_orders(self):
        self.daily_item("2026-11-25", {"payAmt": 1000, "itmUv": 100, "payItmCnt": 5, "payByrCnt": 4})
        self.daily_item(DAY, {"payAmt": 1000, "itmUv": 100, "payItmCnt": 5, "payByrCnt": 4})
        self.daily_item("2026-11-28", {"payAmt": 1000, "itmUv": 100, "payItmCnt": 5, "payByrCnt": 4})
        self.supplement("A", "2026-11-25T10:15", 200.5, units=2, buyers=1, uv=1)
        self.supplement("B", "2026-11-25T23:59", 50, units=1, buyers=1, uv=0)
        self.supplement("C", f"{DAY}T00:00", 10, units=1, buyers=0, uv=1)
        self.supplement("OTHER-SHOP", "2026-11-25T12:00", 999, units=1, buyers=1, uv=1, shop=OTHER_SHOP)
        self.supplement("OTHER-ITEM", "2026-11-25T12:00", 777, units=1, buyers=1, uv=1, item_id=OTHER_ITEM)

        result = query.get_watched_daily(self.conn, SHOP)
        day1 = self.daily_row(result, day="2026-11-25")["metrics"]
        day2 = self.daily_row(result, day=DAY)["metrics"]
        day3 = self.daily_row(result, day="2026-11-28")["metrics"]

        self.assertEqual(day1["supplement_count"], 2)
        self.assertEqual(day1["pay_amt"], 749.5)
        self.assertEqual((day1["pay_units"], day1["pay_buyers"], day1["uv"]), (2, 2, 99))
        self.assertEqual(day2["supplement_count"], 1)
        self.assertEqual(day2["pay_amt"], 990)
        self.assertEqual((day2["pay_units"], day2["pay_buyers"], day2["uv"]), (4, 4, 99))
        self.assertEqual(day3["supplement_count"], 0)
        self.assertEqual((day3["pay_amt"], day3["pay_units"], day3["pay_buyers"], day3["uv"]),
                         (1000, 5, 4, 100))

    def test_daily_report_keeps_missing_metrics_missing(self):
        collector._save_wh_batch(
            self.conn, SHOP, "sycm.daily_items", "2026-11-25", "rank", ts("12:00", "2026-11-25"),
            [item(payAmt=100, payItmCnt=2)],
        )
        collector._save_wh_batch(
            self.conn, SHOP, "sycm.daily_items", DAY, "rank", ts("12:00", DAY), [], status="empty",
        )
        collector._save_wh_batch(
            self.conn, SHOP, "sycm.daily_item_flow", DAY, f"day:{DAY}:{ITEM}", ts("12:00", DAY),
            [("page", "", {"item_id": ITEM, "pageName": "其他"}, {"uv": 0})],
            status="returned",
        )
        self.supplement("M1", "2026-11-25T09:00", 20, units=1, buyers=1, uv=1)
        self.supplement("M2", f"{DAY}T09:00", 7, units=1, buyers=1, uv=1)

        result = query.get_watched_daily(self.conn, SHOP)
        partial = self.daily_row(result, day="2026-11-25")["metrics"]
        flow_only = self.daily_row(result, day=DAY)["metrics"]
        self.assertEqual(partial["pay_amt"], 80)
        self.assertEqual(partial["pay_units"], 1)
        self.assertIsNone(partial["uv"])
        self.assertIsNone(partial["pay_buyers"])
        self.assertEqual(partial["supplement_count"], 1)
        self.assertIsNone(flow_only["pay_amt"])
        self.assertIsNone(flow_only["pay_units"])
        self.assertIsNone(flow_only["pay_buyers"])
        self.assertIsNone(flow_only["uv"])
        self.assertEqual(flow_only["supplement_count"], 0)

    def test_hourly_cumulative_and_delta_use_item_date_and_actual_windows(self):
        self.batch(ITEMS, "08:00", [item(payAmt=100, itmUv=10, payItmCnt=2, payByrCnt=1)])
        self.batch(ITEMS, "10:00", [item(payAmt=300, itmUv=30, payItmCnt=5, payByrCnt=4)])
        self.batch(ITEMS, "11:00", [item(payAmt=400, itmUv=40, payItmCnt=6, payByrCnt=5)])
        self.supplement("S0", f"{DAY}T07:30", 1, units=1, buyers=0, uv=0)
        self.supplement("S1", f"{DAY}T08:30", 10, units=1, buyers=1, uv=1)
        self.supplement("S2", f"{DAY}T09:30", 20, units=1, buyers=0, uv=1)
        self.supplement("S3", f"{DAY}T10:00", 5, units=1, buyers=1, uv=0)
        self.supplement("S4", f"{DAY}T10:01", 7, units=1, buyers=1, uv=1)
        self.supplement("PREV", f"{PREV_DAY}T10:00", 500, units=1, buyers=1, uv=1)

        result = query.get_hourly_live(self.conn, SHOP, DAY)
        r08 = self.hourly_row(result, "08:00")
        r09 = self.hourly_row(result, "09:00")
        r10 = self.hourly_row(result, "10:00")
        r11 = self.hourly_row(result, "11:00")

        self.assertEqual((r08["cumulative"]["pay_amt"], r08["cumulative"]["uv"],
                          r08["cumulative"]["supplement_count"]), (99, 10, 1))
        self.assertEqual((r08["delta"]["pay_amt"], r08["delta"]["supplement_count"]), (99, 1))

        self.assertIsNone(r09["cumulative"]["pay_amt"])
        self.assertIsNone(r09["delta"]["pay_amt"])
        self.assertEqual((r09["cumulative"]["supplement_count"], r09["delta"]["supplement_count"]), (0, 0))

        self.assertEqual(r10["cumulative"]["supplement_count"], 4)
        self.assertEqual((r10["cumulative"]["pay_amt"], r10["cumulative"]["pay_units"],
                          r10["cumulative"]["pay_buyers"], r10["cumulative"]["uv"]), (264, 1, 2, 28))
        self.assertEqual(r10["delta"]["supplement_count"], 3)
        self.assertEqual((r10["delta"]["pay_amt"], r10["delta"]["pay_units"],
                          r10["delta"]["pay_buyers"], r10["delta"]["uv"]), (165, 0, 1, 18))

        self.assertEqual(r11["cumulative"]["supplement_count"], 5)
        self.assertEqual((r11["cumulative"]["pay_amt"], r11["cumulative"]["pay_units"],
                          r11["cumulative"]["pay_buyers"], r11["cumulative"]["uv"]), (357, 1, 2, 37))
        self.assertEqual(r11["delta"]["supplement_count"], 1)
        self.assertEqual((r11["delta"]["pay_amt"], r11["delta"]["pay_units"],
                          r11["delta"]["pay_buyers"], r11["delta"]["uv"]), (93, 0, 0, 9))

    def test_hourly_uses_observed_snapshot_window_not_logical_hour(self):
        self.batch(ITEMS, "08:00", [item(payAmt=100, itmUv=10, payItmCnt=2, payByrCnt=1)])
        self.batch(ITEMS, "09:00", [item(payAmt=200, itmUv=20, payItmCnt=3, payByrCnt=2)],
                   observed="10:30")
        self.batch(ITEMS, "10:00", [item(payAmt=300, itmUv=30, payItmCnt=4, payByrCnt=3)],
                   observed="12:00")
        self.supplement("W1", f"{DAY}T09:45", 15, units=1, buyers=1, uv=1)
        self.supplement("W2", f"{DAY}T11:30", 25, units=1, buyers=1, uv=1)

        result = query.get_hourly_live(self.conn, SHOP, DAY)
        r09 = self.hourly_row(result, "09:00")
        r10 = self.hourly_row(result, "10:00")

        # Row 09 observed at 10:30: window (08:00, 10:30] contains 09:45 only.
        self.assertEqual(r09["source_observations"]["rank"]["observed_at"], ts("10:30"))
        self.assertEqual(r09["delta"]["supplement_count"], 1)
        self.assertEqual(r09["delta"]["pay_amt"], 85)
        self.assertEqual(r09["cumulative"]["supplement_count"], 1)
        self.assertEqual(r09["cumulative"]["pay_amt"], 185)

        # Row 10 observed at 12:00: delta window (10:30, 12:00] contains 11:30 only;
        # cumulative includes both, but 09:45 is not deducted twice.
        self.assertEqual(r10["source_observations"]["rank"]["prev_snapshot_at"], ts("10:30"))
        self.assertEqual(r10["delta"]["supplement_count"], 1)
        self.assertEqual(r10["delta"]["pay_amt"], 75)
        self.assertEqual(r10["cumulative"]["supplement_count"], 2)
        self.assertEqual(r10["cumulative"]["pay_amt"], 260)

    def test_hourly_identical_observations_keep_missing_delta(self):
        self.batch(ITEMS, "08:00", [item(payAmt=100, itmUv=10, payItmCnt=2, payByrCnt=1)],
                   observed="12:00")
        self.batch(ITEMS, "10:00", [item(payAmt=300, itmUv=30, payItmCnt=5, payByrCnt=4)],
                   observed="12:00")
        self.supplement("S1", f"{DAY}T09:30", 10, units=1, buyers=1, uv=1)

        result = query.get_hourly_live(self.conn, SHOP, DAY)
        row = self.hourly_row(result, "10:00")
        self.assertEqual(row["rank_span_hours"], 0)
        self.assertIsNone(row["delta"]["pay_amt"])
        self.assertEqual(row["delta"]["supplement_count"], 0)
        self.assertEqual(row["cumulative"]["supplement_count"], 1)
        self.assertEqual(row["cumulative"]["pay_amt"], 290)

    def test_hourly_out_of_order_observations_do_not_overlap_deductions(self):
        self.batch(ITEMS, "08:00", [item(payAmt=100, itmUv=10, payItmCnt=2, payByrCnt=1)],
                   observed="08:00")
        self.batch(ITEMS, "09:00", [item(payAmt=300, itmUv=30, payItmCnt=5, payByrCnt=4)],
                   observed="10:00")
        self.batch(ITEMS, "10:00", [item(payAmt=200, itmUv=20, payItmCnt=3, payByrCnt=2)],
                   observed="09:00")
        self.batch(ITEMS, "11:00", [item(payAmt=500, itmUv=50, payItmCnt=7, payByrCnt=6)],
                   observed="11:00")
        self.supplement("S", f"{DAY}T09:30", 30, units=1, buyers=1, uv=1)

        for all_snapshots in (False, True):
            with self.subTest(all_snapshots=all_snapshots):
                result = query.get_hourly_live(self.conn, SHOP, DAY, all_snapshots=all_snapshots)
                r09 = self.hourly_row(result, "09:00")
                r10 = self.hourly_row(result, "10:00")
                r11 = self.hourly_row(result, "11:00")

                self.assertEqual(r09["source_observations"]["rank"]["observed_at"], ts("10:00"))
                self.assertEqual(r09["delta"]["supplement_count"], 1)
                self.assertEqual(r09["delta"]["pay_amt"], 170)
                self.assertEqual(r09["cumulative"]["supplement_count"], 1)
                self.assertEqual(r09["cumulative"]["pay_amt"], 270)

                # Row 10 is a stale observation older than row 09's baseline.
                self.assertIsNone(r10["delta"]["pay_amt"])
                self.assertEqual(r10["delta"]["supplement_count"], 0)
                self.assertEqual(r10["cumulative"]["supplement_count"], 0)
                self.assertEqual(r10["cumulative"]["pay_amt"], 200)

                # Row 11 compares against row 09 (10:00), so 09:30 is not deducted twice.
                self.assertEqual(r11["source_observations"]["rank"]["prev_snapshot_at"], ts("10:00"))
                self.assertEqual(r11["delta"]["supplement_count"], 0)
                self.assertEqual(r11["delta"]["pay_amt"], 200)
                self.assertEqual(r11["cumulative"]["supplement_count"], 1)
                self.assertEqual(r11["cumulative"]["pay_amt"], 470)

    def test_hourly_item_level_observed_regression_keeps_baseline(self):
        self.batch(
            ITEMS, "08:00",
            [item_at(ts("08:00"), payAmt=100, itmUv=10, payItmCnt=2, payByrCnt=1)],
            observed="08:05",
        )
        self.batch(
            ITEMS, "09:00",
            [item_at(ts("10:00"), payAmt=300, itmUv=30, payItmCnt=5, payByrCnt=4)],
            observed="10:01",
        )
        self.batch(
            ITEMS, "10:00",
            [item_at(ts("09:00"), payAmt=200, itmUv=20, payItmCnt=3, payByrCnt=2)],
            observed="10:02",
        )
        self.batch(
            ITEMS, "11:00",
            [item_at(ts("11:00"), payAmt=400, itmUv=40, payItmCnt=6, payByrCnt=5)],
            observed="11:05",
        )
        self.supplement("S", f"{DAY}T09:30", 30, units=1, buyers=1, uv=1)

        for all_snapshots in (False, True):
            with self.subTest(all_snapshots=all_snapshots):
                result = query.get_hourly_live(self.conn, SHOP, DAY, all_snapshots=all_snapshots)
                r09 = self.hourly_row(result, "09:00")
                r10 = self.hourly_row(result, "10:00")
                r11 = self.hourly_row(result, "11:00")

                self.assertEqual(r09["delta"]["supplement_count"], 1)
                self.assertEqual(r09["delta"]["pay_amt"], 170)
                self.assertEqual(r10["delta"]["supplement_count"], 0)
                self.assertIsNone(r10["delta"]["pay_amt"])
                self.assertEqual(r10["cumulative"]["supplement_count"], 0)
                self.assertEqual(r10["cumulative"]["pay_amt"], 200)
                self.assertEqual(r11["source_observations"]["rank"]["prev_snapshot_at"], ts("10:00"))
                self.assertEqual(r11["delta"]["supplement_count"], 0)
                self.assertEqual(r11["delta"]["pay_amt"], 100)
                self.assertEqual(r11["cumulative"]["supplement_count"], 1)
                self.assertEqual(r11["cumulative"]["pay_amt"], 370)

    def test_hourly_item_gap_and_stale_return_keep_watermark(self):
        self.batch(
            ITEMS, "08:00",
            [item_at(ts("08:00"), payAmt=100, itmUv=10, payItmCnt=3, payByrCnt=2)],
            observed="08:05",
        )
        self.batch(
            ITEMS, "09:00",
            [item_at(ts("10:00"), payAmt=300, itmUv=10, payItmCnt=3, payByrCnt=2)],
            observed="10:01",
        )
        self.batch(
            ITEMS, "10:00",
            [("other", "Other", {}, {"payAmt": 42})],
            observed="10:02",
        )
        self.batch(
            ITEMS, "11:00",
            [item_at(ts("09:00"), payAmt=400, itmUv=10, payItmCnt=3, payByrCnt=2)],
            observed="11:05",
        )
        self.batch(
            ITEMS, "12:00",
            [item_at(ts("12:00"), payAmt=500, itmUv=10, payItmCnt=3, payByrCnt=2)],
            observed="12:05",
        )
        self.supplement("S", f"{DAY}T09:30", 30, units=1, buyers=1, uv=1)

        for all_snapshots in (False, True):
            with self.subTest(all_snapshots=all_snapshots):
                result = query.get_hourly_live(self.conn, SHOP, DAY, all_snapshots=all_snapshots)
                r09 = self.hourly_row(result, "09:00")
                r10 = self.hourly_row(result, "10:00")
                r11 = self.hourly_row(result, "11:00")
                r12 = self.hourly_row(result, "12:00")

                self.assertEqual(r09["delta"]["pay_amt"], 170)
                self.assertEqual(r09["delta"]["supplement_count"], 1)
                self.assertTrue(r10["missing"])
                self.assertIsNone(r10["cumulative"]["pay_amt"])
                self.assertIsNone(r10["delta"]["pay_amt"])
                self.assertEqual((r10["cumulative"]["supplement_count"], r10["delta"]["supplement_count"]), (0, 0))

                self.assertFalse(r11["missing"])
                self.assertEqual(r11["source_observations"]["rank"]["prev_snapshot_at"], ts("10:00"))
                self.assertEqual(r11["cumulative"]["pay_amt"], 400)
                self.assertEqual(r11["cumulative"]["supplement_count"], 0)
                self.assertIsNone(r11["delta"]["pay_amt"])
                self.assertEqual(r11["delta"]["supplement_count"], 0)

                # After the gap the stale row is not a baseline; the next valid row stays a missing delta.
                self.assertEqual(r12["source_observations"]["rank"]["prev_snapshot_at"], ts("10:00"))
                self.assertIsNone(r12["delta"]["pay_amt"])
                self.assertEqual(r12["delta"]["supplement_count"], 0)
                self.assertEqual(r12["cumulative"]["pay_amt"], 470)
                self.assertEqual(r12["cumulative"]["supplement_count"], 1)

    def test_missing_item_rank_data_has_no_supplement_deduction(self):
        self.watch("ABSENT")
        self.batch(ITEMS, "08:00", [item(payAmt=100, itmUv=10, payItmCnt=2, payByrCnt=1)])
        self.supplement("MISSING", f"{DAY}T08:30", 30, units=1, buyers=1, uv=1, item_id="ABSENT")

        result = query.get_hourly_live(self.conn, SHOP, DAY)
        absent = self.hourly_row(result, "08:00", iid="ABSENT")
        self.assertEqual(absent["source_availability"]["rank"], "missing")
        self.assertIsNone(absent["source_observations"]["rank"])
        self.assertIsNone(absent["cumulative"]["pay_amt"])
        self.assertIsNone(absent["delta"]["pay_amt"])
        self.assertEqual((absent["cumulative"]["supplement_count"], absent["delta"]["supplement_count"]), (0, 0))
        item_row = self.hourly_row(result, "08:00")
        self.assertEqual(item_row["cumulative"]["pay_amt"], 100)
        self.assertEqual(item_row["cumulative"]["supplement_count"], 0)

    def test_partial_fields_do_not_report_false_deduction_count(self):
        self.daily_item(DAY, {"itmUv": 3})
        self.supplement("NO-MATCH", f"{DAY}T09:00", 20, units=1, buyers=1, uv=0)

        metrics = self.daily_row(query.get_watched_daily(self.conn, SHOP))["metrics"]
        self.assertEqual(metrics["supplement_count"], 0)
        self.assertEqual(metrics["uv"], 3)
        self.assertIsNone(metrics["pay_amt"])
        self.assertIsNone(metrics["pay_units"])
        self.assertIsNone(metrics["pay_buyers"])

        self.supplement("UV-ONLY", f"{DAY}T09:30", 0, units=1, buyers=0, uv=1)
        metrics = self.daily_row(query.get_watched_daily(self.conn, SHOP))["metrics"]
        self.assertEqual(metrics["supplement_count"], 1)
        self.assertEqual(metrics["uv"], 2)
        self.assertIsNone(metrics["pay_amt"])
        self.assertIsNone(metrics["pay_units"])
        self.assertIsNone(metrics["pay_buyers"])

    def test_hourly_live_max_delay_minutes_passthrough(self):
        self.batch(
            ITEMS, "08:10",
            [item(payAmt=100, itmUv=10, payItmCnt=2, payByrCnt=1)],
        )
        default = query.get_hourly_live(self.conn, SHOP, DAY)
        entry = next(x for x in default["link_hourly_board"] if x["item_id"] == ITEM)
        self.assertEqual(entry["rows"], [])

        relaxed = query.get_hourly_live(self.conn, SHOP, DAY, max_delay_minutes=20)
        row = self.hourly_row(relaxed, "08:00")
        self.assertEqual(row["cumulative"]["pay_amt"], 100)

    def test_deducted_negative_values_become_null_but_original_negatives_survive(self):
        self.daily_item(DAY, {"payAmt": 100, "itmUv": 3, "payItmCnt": 2, "payByrCnt": 0})
        self.supplement("N1", f"{DAY}T10:00", 20, units=1, buyers=1, uv=1)

        metrics = self.daily_row(query.get_watched_daily(self.conn, SHOP))["metrics"]
        self.assertEqual(metrics["supplement_count"], 1)
        self.assertEqual((metrics["pay_amt"], metrics["uv"], metrics["pay_units"]), (80, 2, 1))
        self.assertIsNone(metrics["pay_buyers"])

        # A legitimate negative delta is preserved rather than nulled.
        self.batch(ITEMS, "08:00", [item(payAmt=300, itmUv=10, payItmCnt=2, payByrCnt=1)])
        self.batch(ITEMS, "09:00", [item(payAmt=280, itmUv=29, payItmCnt=4, payByrCnt=3)])
        self.supplement("N2", f"{DAY}T08:30", 10, units=1, buyers=1, uv=1)
        result = query.get_hourly_live(self.conn, SHOP, DAY)
        r09 = self.hourly_row(result, "09:00")
        self.assertEqual(r09["delta"]["pay_amt"], -20)
        self.assertEqual(r09["delta"]["uv"], 18)
        self.assertEqual(r09["cumulative"]["pay_amt"], 270)
        self.assertEqual(r09["delta"]["supplement_count"], 1)

    def test_huge_stored_amounts_keep_json_finite(self):
        self.daily_item(DAY, {"payAmt": 100, "itmUv": 10, "payItmCnt": 2, "payByrCnt": 1})
        self.supplement("BIG1", f"{DAY}T09:00", 1e308, units=10**18, buyers=1, uv=1)
        self.supplement("BIG2", f"{DAY}T09:01", 1e308, units=10**18, buyers=1, uv=1)

        metrics = self.daily_row(query.get_watched_daily(self.conn, SHOP))["metrics"]
        self.assertEqual(metrics["supplement_count"], 2)
        self.assertIsNone(metrics["pay_amt"])
        self.assertIsNone(metrics["pay_units"])
        self.assertIsNone(metrics["pay_buyers"])
        self.assertEqual(metrics["uv"], 8)
        json.dumps(metrics, allow_nan=False)

    def test_duplicate_order_ids_are_deducted_once(self):
        self.daily_item(DAY, {"payAmt": 100, "itmUv": 10, "payItmCnt": 2, "payByrCnt": 1})
        base = {
            "shop": SHOP, "item_id": ITEM, "order_id": "DUP",
            "paid_at": f"{DAY}T09:00", "amount": 30, "units": 1, "buyers": 1, "uv": 1,
        }
        records = [
            base,
            dict(base),
            {**base, "order_id": "OTHER-SHOP", "shop": OTHER_SHOP, "amount": 999},
            {**base, "order_id": "DUP2", "amount": 20, "units": 1, "buyers": 0, "uv": 0},
        ]
        with patch.object(query, "list_orders", return_value=records):
            result = query.get_watched_daily(self.conn, SHOP)
        metrics = self.daily_row(result)["metrics"]
        self.assertEqual(metrics["supplement_count"], 2)
        self.assertEqual(metrics["pay_amt"], 50)
        self.assertEqual((metrics["pay_units"], metrics["pay_buyers"], metrics["uv"]), (0, 0, 9))

    def test_no_supplement_table_or_empty_records_adds_zero_counts(self):
        raw = sqlite3.connect(":memory:")
        self.addCleanup(raw.close)
        self.assertEqual(query._supplement_records(raw, SHOP), [])

        self.daily_item(DAY, {"payAmt": 100, "itmUv": 10, "payItmCnt": 2, "payByrCnt": 1})
        result = query.get_watched_daily(self.conn, SHOP)
        metrics = self.daily_row(result)["metrics"]
        self.assertEqual(metrics["supplement_count"], 0)
        self.assertEqual((metrics["pay_amt"], metrics["pay_units"], metrics["pay_buyers"], metrics["uv"]),
                         (100, 2, 1, 10))

    def test_deduction_to_zero_keeps_zero_denominator_safe(self):
        self.daily_item(DAY, {"payAmt": 100, "itmUv": 1, "payItmCnt": 1, "payByrCnt": 1})
        self.supplement("Z1", f"{DAY}T10:00", 100, units=1, buyers=1, uv=1)

        metrics = self.daily_row(query.get_watched_daily(self.conn, SHOP))["metrics"]
        self.assertEqual(metrics["supplement_count"], 1)
        self.assertEqual((metrics["pay_amt"], metrics["pay_units"], metrics["pay_buyers"], metrics["uv"]),
                         (0.0, 0, 0, 0))
        paid = calculate_paid_metrics({
            "pay_amt": metrics["pay_amt"], "ztc_active": True, "ztc_spend": 10, "ztc_gmv": 20,
        })
        self.assertIsNone(paid["fee_ratio"])


if __name__ == "__main__":
    unittest.main()
