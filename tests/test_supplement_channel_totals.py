"""日报广告汇总、通知 ROI 与单品明细的统一口径测试。"""
from datetime import datetime
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from miao import _base_query, collector, notify, query, supplements
from miao.config import CN
from miao.report_metrics import calculate_paid_metrics
from miao.schema import ensure_miao_schema

SHOP = "QA-TOTAL"
OTHER_SHOP = "QA-TOTAL-OTHER"
ITEM = "100000000001"
ITEM2 = "100000000002"
DAY = "2026-11-27"
PREV_DAY = "2026-11-26"


def ts(hm, day=DAY):
    return f"{day}T{hm}:00+08:00"


def item(iid=ITEM, **metrics):
    return iid, iid, {}, metrics


def plan(cid="plan", *, biz="onebpSearch", **metrics):
    return cid, cid, {"bizCode": biz}, metrics


class FixedClock(datetime):
    current = datetime(2026, 11, 28, 11, 0, tzinfo=CN)

    @classmethod
    def now(cls, tz=None):
        return cls.current.astimezone(tz) if tz else cls.current.replace(tzinfo=None)


class SupplementChannelTotalsTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.db_path = Path(tmp.name) / "offline.sqlite3"
        self.conn = sqlite3.connect(self.db_path)
        self.conn.row_factory = sqlite3.Row
        self.addCleanup(self.conn.close)
        ensure_miao_schema(self.conn)
        self.watch(ITEM)
        for module in (_base_query, query, collector, notify):
            clock = patch.object(module, "datetime", FixedClock)
            clock.start()
            self.addCleanup(clock.stop)
        self.addCleanup(setattr, FixedClock, "current", datetime(2026, 11, 28, 11, 0, tzinfo=CN))

    def watch(self, iid):
        self.conn.execute(
            "INSERT INTO watched_items (shop, item_id, title, enabled, added_at)"
            " VALUES (?, ?, ?, 1, ?)",
            (SHOP, iid, iid, ts("00:00")),
        )
        self.conn.commit()

    def batch(self, dataset, hm, rows, *, day=DAY, scope=None, status="matched_count"):
        collector._save_wh_batch(
            self.conn, SHOP, dataset, day, scope or ts(hm, day), ts(hm, day),
            rows, status=status,
        )

    def map_plan(self, cid, *ids, day=DAY):
        self.batch("alimama.promo_units", "00:00", [
            (f"{cid}:{iid}:{index}", "", {"campaign_id": cid, "item_id": iid}, {})
            for index, iid in enumerate(ids)
        ], day=day, scope=f"map:{cid}")

    def daily_item(self, day=DAY, iid=ITEM, **metrics):
        self.batch(
            "sycm.daily_items", "12:00", [item(iid, **metrics)], day=day, scope="rank",
        )

    def daily_ad(self, day=DAY, *plans, status="matched_count"):
        self.batch(
            "alimama.campaigns", "12:00", list(plans), day=day, scope="15d", status=status,
        )

    def daily_flow(self, day=DAY, iid=ITEM, *, uv=10, buyers=3):
        self.batch(
            "sycm.daily_item_flow", "12:00",
            [("node", "", {
                "item_id": iid, "pageName": "手淘搜索-商品及其他", "pageId": "node",
            }, {"uv": uv, "payByrCnt": buyers})],
            day=day, scope=f"day:{day}:{iid}",
        )

    def add_order(self, order_id, channel, *, amount=30, day=DAY, item_id=ITEM, shop=SHOP):
        return supplements.add_order(self.db_path, {
            "shop": shop, "item_id": item_id, "order_id": order_id,
            "paid_at": f"{day}T09:30", "amount": amount, "units": 1,
            "buyers": 1, "uv": 1, "channel": channel,
        })

    def setup_single_plan_day(self, *, day=DAY, plan_metrics=None):
        self.map_plan("plan", ITEM, day=day)
        self.daily_item(
            day, payAmt=500, payItmCnt=10, itmUv=20, payByrCnt=5,
        )
        self.daily_ad(day, plan(**({
            "charge": 20, "alipayInshopAmt": 100, "alipayDirNum": 4,
            "alipayInshopNum": 6, "click": 50,
        } if plan_metrics is None else plan_metrics)))
        self.daily_flow(day)

    def daily_row(self, result, day=DAY, iid=ITEM):
        entry = next(row for row in result["link_daily_board"] if row["item_id"] == iid)
        return next(row for row in entry["rows"] if row["date"] == day)["metrics"]

    def summary(self, day=DAY):
        return notify.build_daily_summary_message(self.db_path, day, shop=SHOP)

    def test_daily_ad_totals_and_notify_match_deducted_item_detail(self):
        self.setup_single_plan_day()
        self.add_order("O1", "ztc")

        result = query.get_watched_daily(self.conn, SHOP, DAY, DAY)
        row = self.daily_row(result)
        totals = result["daily_ad_totals"][DAY]
        query_totals = query.query_watched_daily_ad_totals(self.conn, DAY, SHOP)

        self.assertEqual(row["pay_amt"], 470)
        self.assertEqual(
            (row["ztc_spend"], row["ztc_gmv"], row["ztc_dir_orders"],
             row["ztc_attributed_orders"], row["ztc_roi"]),
            (20, 70, 3, 5, 3.5),
        )
        self.assertEqual(totals["channels"]["ztc"]["gmv"], 70)
        self.assertEqual(totals["channels"]["ztc"]["spend"], 20)
        self.assertEqual(totals["channels"]["ztc"]["dir_orders"], 3)
        self.assertEqual(totals["channels"]["ztc"]["attributed_orders"], 5)
        self.assertEqual(totals["channels"]["ztc"]["clicks"], 50)
        self.assertEqual((totals["spend"], totals["attributed_gmv"], totals["plan_count"]),
                         (20, 70, 1))
        self.assertEqual(query_totals["channels"], totals["channels"])
        self.assertEqual(
            (query_totals["spend"], query_totals["attributed_gmv"], query_totals["plan_count"]),
            (totals["spend"], totals["attributed_gmv"], totals["plan_count"]),
        )

        _, subtitle, body, _ = self.summary()
        self.assertIn("· ROI 3.50", subtitle)
        self.assertIn("直通车ROI 3.50", subtitle)
        self.assertIn("综合ROI 3.50", body)
        self.assertIn("直通车ROI 3.50", body)
        self.assertNotIn("5.00", subtitle)
        self.assertNotIn("5.00", body)
        self.assertEqual(calculate_paid_metrics(row)["roi"], 3.5)

    def test_channel_switches_keep_totals_board_and_notify_aligned(self):
        self.setup_single_plan_day()
        self.add_order("O1", "ztc")

        for channel, expected_ztc, expected_search in (
            ("ztc", (70, 3, 5, 3.5), (10, 3)),
            ("search", (100, 4, 6, 5.0), (9, 2)),
            ("none", (100, 4, 6, 5.0), (10, 3)),
        ):
            with self.subTest(channel=channel):
                supplements.set_channel(self.db_path, {
                    "shop": SHOP, "item_id": ITEM, "order_id": "O1", "channel": channel,
                })
                result = query.get_watched_daily(self.conn, SHOP, DAY, DAY)
                row = self.daily_row(result)
                totals = result["daily_ad_totals"][DAY]
                query_totals = query.query_watched_daily_ad_totals(self.conn, DAY, SHOP)

                self.assertEqual(
                    (row["pay_amt"], row["pay_units"], row["uv"], row["pay_buyers"],
                     row["supplement_count"]),
                    (470, 9, 19, 4, 1),
                )
                self.assertEqual(
                    (row["ztc_gmv"], row["ztc_dir_orders"],
                     row["ztc_attributed_orders"], row["ztc_roi"]),
                    expected_ztc,
                )
                self.assertEqual(
                    (row["search_item_uv"], row["search_item_pay_buyers"]), expected_search,
                )
                self.assertEqual(totals["channels"]["ztc"]["gmv"], expected_ztc[0])
                self.assertEqual(totals["channels"]["ztc"]["dir_orders"], expected_ztc[1])
                self.assertEqual(totals["channels"]["ztc"]["attributed_orders"], expected_ztc[2])
                self.assertEqual(totals["spend"], 20)
                self.assertEqual(totals["attributed_gmv"], expected_ztc[0])
                self.assertEqual(query_totals["channels"], totals["channels"])
                self.assertEqual(query_totals["attributed_gmv"], totals["attributed_gmv"])

                _, subtitle, body, _ = self.summary()
                roi = f"{expected_ztc[3]:.2f}"
                self.assertIn(f"· ROI {roi}", subtitle)
                self.assertIn(f"直通车ROI {roi}", subtitle)
                self.assertIn(f"综合ROI {roi}", body)
                self.assertIn(f"直通车ROI {roi}", body)

    def test_unspecified_channel_only_deducts_base_metrics(self):
        self.setup_single_plan_day()
        self.add_order("O1", "none")

        result = query.get_watched_daily(self.conn, SHOP, DAY, DAY)
        row = self.daily_row(result)
        totals = result["daily_ad_totals"][DAY]
        query_totals = query.query_watched_daily_ad_totals(self.conn, DAY, SHOP)

        self.assertEqual(row["pay_amt"], 470)
        self.assertEqual(row["supplement_count"], 1)
        self.assertEqual(
            (row["ztc_gmv"], row["ztc_dir_orders"], row["ztc_attributed_orders"], row["ztc_roi"]),
            (100, 4, 6, 5.0),
        )
        self.assertEqual(totals["channels"]["ztc"]["gmv"], 100)
        self.assertEqual(totals["channels"]["ztc"]["dir_orders"], 4)
        self.assertEqual(totals["channels"]["ztc"]["attributed_orders"], 6)
        self.assertEqual((totals["spend"], totals["attributed_gmv"]), (20, 100))
        self.assertEqual(query_totals["channels"], totals["channels"])

        _, subtitle, body, _ = self.summary()
        self.assertIn("· ROI 5.00", subtitle)
        self.assertIn("直通车ROI 5.00", subtitle)
        self.assertIn("综合ROI 5.00", body)
        self.assertIn("直通车ROI 5.00", body)

    def test_missing_channel_gmv_stays_missing_in_totals_and_notify(self):
        self.setup_single_plan_day(plan_metrics={
            "charge": 20, "alipayDirNum": 4, "alipayInshopNum": 6, "click": 50,
        })
        self.add_order("O1", "ztc")

        result = query.get_watched_daily(self.conn, SHOP, DAY, DAY)
        row = self.daily_row(result)
        totals = result["daily_ad_totals"][DAY]
        query_totals = query.query_watched_daily_ad_totals(self.conn, DAY, SHOP)

        self.assertIsNone(row["ztc_gmv"])
        self.assertIsNone(row["ztc_roi"])
        self.assertEqual((row["ztc_dir_orders"], row["ztc_attributed_orders"]), (3, 5))
        self.assertIsNone(totals["channels"]["ztc"]["gmv"])
        self.assertEqual(totals["channels"]["ztc"]["spend"], 20)
        self.assertEqual((totals["channels"]["ztc"]["dir_orders"],
                          totals["channels"]["ztc"]["attributed_orders"]), (3, 5))
        self.assertIsNone(totals["attributed_gmv"])
        self.assertEqual(totals["spend"], 20)
        self.assertEqual(query_totals["channels"], totals["channels"])
        self.assertIsNone(query_totals["attributed_gmv"])

        _, subtitle, body, _ = self.summary()
        self.assertIn("ROI —", subtitle)
        self.assertIn("直通车ROI —", subtitle)
        self.assertIn("综合ROI —", body)
        self.assertIn("直通车ROI —", body)

    def test_over_deduction_becomes_missing_instead_of_negative(self):
        self.setup_single_plan_day()
        self.add_order("O1", "ztc", amount=70)
        self.add_order("O2", "ztc", amount=50)

        result = query.get_watched_daily(self.conn, SHOP, DAY, DAY)
        row = self.daily_row(result)
        totals = result["daily_ad_totals"][DAY]
        query_totals = query.query_watched_daily_ad_totals(self.conn, DAY, SHOP)

        self.assertIsNone(row["ztc_gmv"])
        self.assertEqual((row["ztc_dir_orders"], row["ztc_attributed_orders"]), (2, 4))
        self.assertIsNone(totals["channels"]["ztc"]["gmv"])
        self.assertEqual((totals["channels"]["ztc"]["dir_orders"],
                          totals["channels"]["ztc"]["attributed_orders"]), (2, 4))
        self.assertIsNone(totals["attributed_gmv"])
        self.assertEqual(query_totals["channels"], totals["channels"])

    def test_multi_channel_totals_keep_per_channel_and_total_roi_aligned(self):
        self.map_plan("z", ITEM)
        self.map_plan("c", ITEM)
        self.daily_item(payAmt=500, payItmCnt=10, itmUv=20, payByrCnt=5)
        self.daily_ad(
            DAY,
            plan("z", charge=20, alipayInshopAmt=100, alipayDirNum=4, alipayInshopNum=6),
            plan("c", biz="onebpDisplay", charge=10, alipayInshopAmt=50,
                 alipayDirNum=2, alipayInshopNum=3),
        )
        self.daily_flow()
        self.add_order("O1", "ztc")

        result = query.get_watched_daily(self.conn, SHOP, DAY, DAY)
        row = self.daily_row(result)
        totals = result["daily_ad_totals"][DAY]
        query_totals = query.query_watched_daily_ad_totals(self.conn, DAY, SHOP)

        self.assertEqual((row["ztc_gmv"], row["crowd_gmv"], row["ztc_roi"], row["crowd_roi"]),
                         (70, 50, 3.5, 5.0))
        self.assertEqual(calculate_paid_metrics(row)["roi"], 4.0)
        self.assertEqual((totals["channels"]["ztc"]["gmv"],
                          totals["channels"]["crowd"]["gmv"]), (70, 50))
        self.assertEqual((totals["spend"], totals["attributed_gmv"], totals["plan_count"]),
                         (30, 120, 2))
        self.assertEqual(query_totals["channels"], totals["channels"])

        _, subtitle, body, _ = self.summary()
        self.assertIn("· ROI 4.00", subtitle)
        self.assertIn("直通车ROI 3.50 / 人群ROI 5.00", subtitle)
        self.assertIn("综合ROI 4.00", body)
        self.assertIn("直通车ROI 3.50 / 人群ROI 5.00", body)

    def test_duplicate_plan_mapping_and_shared_plan_count_once(self):
        # 同一计划重复映射到同一商品：只算一个计划，补单只扣一次。
        self.map_plan("plan", ITEM, ITEM, ITEM)
        self.daily_item(payAmt=500, payItmCnt=10, itmUv=20, payByrCnt=5)
        self.daily_ad(DAY, plan(charge=20, alipayInshopAmt=100, alipayDirNum=4, alipayInshopNum=6))
        self.daily_flow()
        self.add_order("O1", "ztc")

        result = query.get_watched_daily(self.conn, SHOP, DAY, DAY)
        row = self.daily_row(result)
        totals = result["daily_ad_totals"][DAY]
        query_totals = query.query_watched_daily_ad_totals(self.conn, DAY, SHOP)
        self.assertEqual(totals["plan_count"], 1)
        self.assertEqual(totals["channels"]["ztc"]["gmv"], 70)
        self.assertEqual((totals["channels"]["ztc"]["dir_orders"],
                          totals["channels"]["ztc"]["attributed_orders"]), (3, 5))
        self.assertEqual(row["ztc_gmv"], 70)
        self.assertEqual(query_totals["channels"], totals["channels"])

        # 同一计划映射到两个关注商品：计划仍只计一次，缺失归属时不重复扣减。
        self.watch(ITEM2)
        self.daily_item(iid=ITEM2, payAmt=300, payItmCnt=5, itmUv=10, payByrCnt=2)
        self.daily_flow(iid=ITEM2)
        self.map_plan("plan", ITEM, ITEM2)
        shared = query.get_watched_daily(self.conn, SHOP, DAY, DAY)
        shared_totals = shared["daily_ad_totals"][DAY]
        self.assertEqual(shared_totals["plan_count"], 1)
        self.assertEqual((shared_totals["spend"], shared_totals["attributed_gmv"]), (20, 100))
        self.assertEqual(shared_totals["channels"]["ztc"]["gmv"], 100)
        self.assertEqual(shared_totals["shop_channels"]["ztc"]["gmv"], 100)
        for iid in (ITEM, ITEM2):
            self.assertIsNone(self.daily_row(shared, iid=iid)["ztc_gmv"])

    def test_daily_totals_are_scoped_to_each_day_and_shop(self):
        self.setup_single_plan_day(day=PREV_DAY)
        self.setup_single_plan_day(day=DAY)
        self.add_order("O1", "ztc", day=DAY)
        self.add_order("OTHER", "ztc", amount=999, day=PREV_DAY, shop=OTHER_SHOP)

        result = query.get_watched_daily(self.conn, SHOP, PREV_DAY, DAY)
        prev = result["daily_ad_totals"][PREV_DAY]
        day = result["daily_ad_totals"][DAY]
        self.assertEqual((prev["channels"]["ztc"]["gmv"], prev["attributed_gmv"]), (100, 100))
        self.assertEqual((day["channels"]["ztc"]["gmv"], day["attributed_gmv"]), (70, 70))
        self.assertEqual(
            query.query_watched_daily_ad_totals(self.conn, PREV_DAY, SHOP)["channels"],
            prev["channels"],
        )
        self.assertEqual(
            query.query_watched_daily_ad_totals(self.conn, DAY, SHOP)["channels"],
            day["channels"],
        )


if __name__ == "__main__":
    unittest.main()
