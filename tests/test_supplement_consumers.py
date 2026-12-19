"""Regression tests for supplement consumers: daily notifications and A/B views."""
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from miao import ab_test, collector, notify, query
from miao.schema import ensure_miao_schema


SHOP = "QA-CONSUMER"
ITEM = "300000000001"
DAY = "2026-11-27"
LIVE_ITEMS = "sycm.live_item_overview"


def ts(hm, day=DAY):
    return f"{day}T{hm}:00+08:00"


class SupplementConsumerTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.db_path = Path(tmp.name) / "offline.sqlite3"
        self.conn = sqlite3.connect(self.db_path)
        self.conn.row_factory = sqlite3.Row
        self.addCleanup(self.conn.close)
        ensure_miao_schema(self.conn)
        self.conn.execute(
            "INSERT INTO watched_items (shop, item_id, alias, title, added_at) VALUES (?, ?, ?, ?, ?)",
            (SHOP, ITEM, "样本", "样本商品", ts("00:00")),
        )
        self.conn.commit()

    def batch(self, dataset, hm, rows, *, day=DAY, status="matched_count"):
        collector._save_wh_batch(
            self.conn, SHOP, dataset, day, ts(hm, day), ts(hm, day), rows, status=status,
        )

    def daily_item(self, day, metrics):
        collector._save_wh_batch(
            self.conn, SHOP, "sycm.daily_items", day, "rank", ts("12:00", day),
            [(ITEM, "样本商品", {}, metrics)],
        )

    def daily_campaign(self, day, *, spend, gmv):
        collector._save_wh_batch(
            self.conn, SHOP, "alimama.campaigns", day, "15d", ts("12:00", day),
            [("plan1", "直通车计划", {"bizCode": "onebpSearch"}, {
                "charge": spend, "alipayInshopAmt": gmv,
            })],
        )
        mapped_at = f"{day}T08:00:00+08:00"
        collector._save_wh_batch(
            self.conn, SHOP, "alimama.promo_units", day, mapped_at, mapped_at,
            [("unit1", "", {"campaign_id": "plan1", "item_id": ITEM}, {})],
        )

    def supplement(self, order_id, paid_at, amount, *, units=1, buyers=0, uv=0):
        self.conn.execute(
            """
            INSERT INTO supplement_orders
                (shop, item_id, order_id, paid_at, amount, units, buyers, uv)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (SHOP, ITEM, order_id, paid_at, amount, units, buyers, uv),
        )
        self.conn.commit()

    def hourly_snapshot(self, hm, metrics):
        self.batch(
            LIVE_ITEMS, hm,
            [(ITEM, "样本商品", {}, metrics)],
        )

    def hourly_row(self, result, hour):
        entry = next(item for item in result["link_hourly_board"] if item["item_id"] == ITEM)
        return next(row for row in entry["rows"] if row["hour"] == hour)

    def test_daily_notification_hides_conversion_when_buyers_clamped(self):
        self.daily_item(DAY, {"payAmt": 100, "itmUv": 2, "payItmCnt": 1, "payByrCnt": 0})
        self.daily_campaign(DAY, spend=20, gmv=40)
        self.supplement("N1", f"{DAY}T09:00", 20, units=1, buyers=1, uv=0)

        _, subtitle, body, _ = notify.build_daily_summary_message(
            self.db_path, DAY, shop=SHOP,
        )

        self.assertIn("2访", subtitle)
        self.assertIn("(转化—)", body)
        self.assertNotIn("-50.0%", body)
        self.assertIn("费比25.0% · 综合ROI 2.00", body)
        self.assertIn("费¥20 · 费比25.0% · ROI 2.00", subtitle)

    def test_daily_notification_hides_negative_buyer_conversion_like_page(self):
        metrics = {
            "pay_amt": 80.0, "uv": 2, "pay_buyers": -1,
            "ztc_active": True, "ztc_spend": 20, "ztc_gmv": 40,
        }
        board = {
            "link_daily_board": [{
                "item_id": ITEM, "watched": True, "alias": "样本",
                "rows": [{"date": DAY, "metrics": metrics}],
            }],
        }
        plans = {"spend": 20, "attributed_gmv": 40, "coverage": "complete", "channels": {}}
        with patch.object(notify.mq, "get_watched_daily", return_value=board), \
                patch.object(notify.mq, "query_watched_daily_ad_totals", return_value=plans):
            _, subtitle, body, _ = notify.build_daily_summary_message(
                self.db_path, DAY, shop=SHOP,
            )

        self.assertIn("2访 · -1付(转化—)", body)
        self.assertNotIn("-50.0%", body)
        self.assertIn("费比25.0% · ROI 2.00", subtitle)

    def test_daily_notification_keeps_fee_ratio_blank_when_deducted_to_zero(self):
        self.daily_item(DAY, {"payAmt": 100, "itmUv": 2, "payItmCnt": 1, "payByrCnt": 1})
        self.daily_campaign(DAY, spend=20, gmv=40)
        self.supplement("Z1", f"{DAY}T09:00", 100, units=1, buyers=0, uv=0)

        _, subtitle, body, _ = notify.build_daily_summary_message(
            self.db_path, DAY, shop=SHOP,
        )

        self.assertIn("费比— · ROI 2.00", subtitle)
        self.assertIn("费比— · 综合ROI 2.00", body)
        self.assertNotIn("0.0%", subtitle)

    def test_ab_hourly_report_and_live_curve_use_business_deduction(self):
        self.hourly_snapshot("08:00", {"payAmt": 100, "itmUv": 10, "payItmCnt": 2, "payByrCnt": 1})
        self.hourly_snapshot("09:00", {"payAmt": 200, "itmUv": 20, "payItmCnt": 3, "payByrCnt": 2})
        self.hourly_snapshot("10:00", {"payAmt": 400, "itmUv": 40, "payItmCnt": 6, "payByrCnt": 5})
        self.supplement("S1", f"{DAY}T09:30", 30, units=1, buyers=1, uv=1)

        hourly = query.get_hourly_live(self.conn, SHOP, DAY)
        business_10 = self.hourly_row(hourly, "10:00")
        self.assertEqual(business_10["cumulative"]["pay_amt"], 370)
        self.assertEqual(business_10["delta"]["pay_amt"], 170)

        saved = ab_test.save_ab_test(self.db_path, {
            "shop": SHOP,
            "item_id": ITEM,
            "name": "补单小时口径",
            "change_type": "主图",
            "start_at": f"{DAY}T00:00",
            "end_at": f"{DAY}T10:00",
        })
        report = ab_test.get_ab_test_report(self.conn, saved["test_id"], shop=SHOP)
        self.assertEqual(report["windows"]["test"]["totals"]["pay_amt"], 370.0)
        self.assertEqual(
            report["windows"]["test"]["totals"]["pay_amt"],
            business_10["cumulative"]["pay_amt"],
        )
        slot_10 = next(slot for slot in report["day_curve"] if slot["hour"] == 10)
        self.assertEqual(slot_10["test"]["pay_amt"], 170.0)

        curve = ab_test.get_item_overview_curve(
            self.conn, ITEM, SHOP, granularity="live", report_date=DAY,
        )
        self.assertEqual(curve["kpis"]["totals"]["pay_amt"], 370.0)
        curve_10 = next(slot for slot in curve["series"] if slot["hour"] == 10)
        self.assertEqual(curve_10["test"]["pay_amt"], 170.0)

    def test_ab_daily_curve_deducts_supplements_once(self):
        self.daily_item(DAY, {"payAmt": 100, "itmUv": 10, "payItmCnt": 2, "payByrCnt": 1})
        self.supplement("D1", f"{DAY}T09:00", 20, units=1, buyers=0, uv=0)

        curve = ab_test.get_item_overview_curve(
            self.conn, ITEM, SHOP, granularity="daily", days=14,
        )
        self.assertEqual(curve["kpis"]["totals"]["pay_amt"], 80.0)
        point = next(slot for slot in curve["series"] if slot["date"] == DAY)
        self.assertEqual(point["test"]["pay_amt"], 80.0)

    def test_ab_hourly_keeps_twenty_minute_snapshot_tolerance(self):
        self.hourly_snapshot("08:10", {"payAmt": 100, "itmUv": 10, "payItmCnt": 2, "payByrCnt": 1})
        self.hourly_snapshot("09:10", {"payAmt": 200, "itmUv": 20, "payItmCnt": 3, "payByrCnt": 2})

        hourly = query.get_hourly_live(self.conn, SHOP, DAY, max_delay_minutes=20)
        row_09 = self.hourly_row(hourly, "09:00")
        self.assertEqual(row_09["cumulative"]["pay_amt"], 200)
        self.assertEqual(row_09["delta"]["pay_amt"], 100)

        saved = ab_test.save_ab_test(self.db_path, {
            "shop": SHOP,
            "item_id": ITEM,
            "name": "20 分钟容差",
            "change_type": "主图",
            "start_at": f"{DAY}T08:00",
            "end_at": f"{DAY}T09:00",
        })
        report = ab_test.get_ab_test_report(self.conn, saved["test_id"], shop=SHOP)
        self.assertFalse(report["windows"]["test"]["missing"])
        self.assertEqual(report["windows"]["test"]["totals"]["pay_amt"], 100.0)

        curve = ab_test.get_item_overview_curve(
            self.conn, ITEM, SHOP, granularity="live", report_date=DAY,
        )
        self.assertEqual(curve["kpis"]["totals"]["pay_amt"], 200.0)
        curve_09 = next(slot for slot in curve["series"] if slot["hour"] == 9)
        self.assertEqual(curve_09["test"]["pay_amt"], 100.0)

    def test_ab_window_does_not_treat_over_deducted_start_as_zero(self):
        self.hourly_snapshot("08:00", {"payAmt": 100, "itmUv": 10, "payItmCnt": 2, "payByrCnt": 1})
        self.hourly_snapshot("09:00", {"payAmt": 200, "itmUv": 20, "payItmCnt": 3, "payByrCnt": 2})
        self.supplement("OVER", f"{DAY}T07:30", 150, units=1, buyers=0, uv=0)

        hourly = query.get_hourly_live(self.conn, SHOP, DAY)
        self.assertIsNone(self.hourly_row(hourly, "08:00")["cumulative"]["pay_amt"])
        self.assertEqual(self.hourly_row(hourly, "09:00")["cumulative"]["pay_amt"], 50)
        self.assertEqual(self.hourly_row(hourly, "09:00")["delta"]["pay_amt"], 100)

        saved = ab_test.save_ab_test(self.db_path, {
            "shop": SHOP,
            "item_id": ITEM,
            "name": "过量扣减期初",
            "change_type": "主图",
            "start_at": f"{DAY}T08:00",
            "end_at": f"{DAY}T09:00",
        })
        report = ab_test.get_ab_test_report(self.conn, saved["test_id"], shop=SHOP)
        self.assertIsNone(report["windows"]["test"]["totals"]["pay_amt"])
        slot_09 = next(slot for slot in report["day_curve"] if slot["hour"] == 9)
        self.assertEqual(slot_09["test"]["pay_amt"], 100.0)


if __name__ == "__main__":
    unittest.main()
