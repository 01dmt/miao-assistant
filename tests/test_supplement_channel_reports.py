"""Offline regression tests for supplement channel deductions in daily/hourly reports."""
from datetime import datetime
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from miao import _base_query, collector, query
from miao.config import CN
from miao.schema import ensure_miao_schema


SHOP = "QA-CHANNEL"
ITEM = "100000000001"
OTHER_ITEM = "200000000001"
DAY = "2026-11-27"
PREV_DAY = "2026-11-26"
ITEMS = "sycm.live_item_overview"
FLOW = "sycm.live_item_flow"
AD = "alimama.live_campaigns"


def ts(hm, day=DAY):
    return f"{day}T{hm}:00+08:00" if len(hm) == 5 else f"{day}T{hm}+08:00"


def item(**metrics):
    return ITEM, "样本", {}, metrics


def plan(cid="plan", *, observed_at=None, **metrics):
    attrs = {"bizCode": "onebpSearch", "campaign_id": cid}
    if observed_at:
        attrs["observed_at"] = observed_at
    return cid, cid, attrs, metrics


def flow_row(*, uv=None, pay=None, empty=False):
    attrs = {"item_id": ITEM}
    if empty:
        attrs["empty_response"] = True
        metrics = {}
    else:
        attrs["pageName"] = "手淘搜索-商品及其他"
        metrics = {}
        if uv is not None:
            metrics["uv"] = uv
        if pay is not None:
            metrics["payByrCnt"] = pay
    return "page-search-item", "搜索", attrs, metrics


class FixedClock(datetime):
    current = datetime(2026, 11, 28, 11, 0, tzinfo=CN)

    @classmethod
    def now(cls, tz=None):
        return cls.current.astimezone(tz) if tz else cls.current.replace(tzinfo=None)


class SupplementChannelReportTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.db_path = Path(tmp.name) / "offline.sqlite3"
        self.conn = sqlite3.connect(self.db_path)
        self.conn.row_factory = sqlite3.Row
        self.addCleanup(self.conn.close)
        ensure_miao_schema(self.conn)
        self.watch(ITEM)
        self.records = []
        loader = patch.object(
            query, "list_orders",
            side_effect=lambda conn, shop: [dict(r) for r in self.records if r["shop"] == shop],
        )
        loader.start()
        self.addCleanup(loader.stop)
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

    def supplement(self, order_id, paid_at, amount, *, channel="none", units=1, buyers=0, uv=0,
                   item_id=ITEM, shop=SHOP):
        record = {
            "shop": shop, "item_id": item_id, "order_id": order_id,
            "paid_at": paid_at, "amount": amount, "units": units,
            "buyers": buyers, "uv": uv, "channel": channel,
        }
        self.records.append(record)
        return record

    def batch(self, dataset, hm, rows, *, observed=None, day=DAY, status="matched_count"):
        collector._save_wh_batch(
            self.conn, SHOP, dataset, day, ts(hm, day), ts(observed or hm, day), rows,
            status=status,
        )

    def map_plans(self, *entries, day=DAY):
        rows = [
            (f"{cid}:{iid}", "", {"campaign_id": cid, "item_id": iid}, {})
            for cid, iid in entries
        ]
        self.batch("alimama.promo_units", "00:00", rows, day=day)

    def daily_item(self, day, metrics):
        collector._save_wh_batch(
            self.conn, SHOP, "sycm.daily_items", day, "rank", ts("12:00", day),
            [item(**metrics)],
        )

    def daily_campaign(self, day=DAY, *, spend=50, gmv=200, dir_orders=2, orders=3,
                       clicks=20, impressions=100, carts=1, collects=1):
        collector._save_wh_batch(
            self.conn, SHOP, "alimama.campaigns", day, "15d", ts("12:00", day),
            [("plan1", "直通车计划", {"bizCode": "onebpSearch", "campaign_id": "plan1"}, {
                "charge": spend, "alipayInshopAmt": gmv, "alipayDirNum": dir_orders,
                "alipayInshopNum": orders, "click": clicks, "adPv": impressions,
                "cartInshopNum": carts, "itemColInshopNum": collects,
            })],
        )
        self.map_plans(("plan1", ITEM), day=day)

    def daily_flow(self, day=DAY, *, uv=10, pay=2, status="returned"):
        rows = [] if status == "empty" else [(
            "page", "", {"item_id": ITEM, "pageName": "手淘搜索-商品及其他"},
            {"uv": uv, "payByrCnt": pay},
        )]
        collector._save_wh_batch(
            self.conn, SHOP, "sycm.daily_item_flow", day, f"day:{day}:{ITEM}",
            ts("12:00", day), rows, status=status,
        )

    def daily_row(self, result, day=DAY, iid=ITEM):
        entry = next(item for item in result["link_daily_board"] if item["item_id"] == iid)
        return next(row for row in entry["rows"] if row["date"] == day)

    def hourly_row(self, result, hour, iid=ITEM):
        entry = next(item for item in result["link_hourly_board"] if item["item_id"] == iid)
        return next(row for row in entry["rows"] if row["hour"] == hour)

    def test_daily_channel_deductions_keep_base_once_and_recompute_roi(self):
        self.daily_item(DAY, {"payAmt": 1000, "itmUv": 100, "payItmCnt": 5, "payByrCnt": 4})
        self.daily_campaign(DAY, spend=50, gmv=200, dir_orders=2, orders=3, clicks=20)
        self.daily_flow(DAY, uv=10, pay=2)
        self.supplement("Z", f"{DAY}T09:00", 100, channel="ztc", units=2, buyers=0, uv=0)
        self.supplement("S", f"{DAY}T09:30", 50, channel="search", units=1, buyers=1, uv=1)
        self.supplement("N", f"{DAY}T10:00", 10, channel="none", units=1, buyers=1, uv=1)

        metrics = self.daily_row(query.get_watched_daily(self.conn, SHOP))["metrics"]

        self.assertEqual(metrics["supplement_count"], 3)
        # Base total is deducted once for every channel, including none.
        self.assertEqual(metrics["pay_amt"], 840)
        self.assertEqual(metrics["pay_units"], 1)
        self.assertEqual(metrics["pay_buyers"], 2)
        self.assertEqual(metrics["uv"], 98)
        # 2 units / 1 order still deducts one direct order and one attributed order.
        self.assertEqual(metrics["ztc_dir_orders"], 1)
        self.assertEqual(metrics["ztc_attributed_orders"], 2)
        self.assertEqual(metrics["ztc_gmv"], 100)
        self.assertEqual(metrics["ztc_spend"], 50)
        self.assertEqual(metrics["ztc_clicks"], 20)
        self.assertEqual(metrics["ztc_roi"], 2.0)
        # Search deducts buyers/uv flags from 手淘搜索-商品及其他 only.
        self.assertEqual(metrics["search_item_uv"], 9)
        self.assertEqual(metrics["search_item_pay_buyers"], 1)

    def test_daily_missing_sources_over_deduction_and_zero_denominator_stay_empty(self):
        self.daily_item(DAY, {"payAmt": 100, "itmUv": 1, "payItmCnt": 1, "payByrCnt": 1})
        self.daily_campaign(DAY, spend=0, gmv=30, dir_orders=1, orders=1, clicks=5)
        self.daily_flow(DAY, status="empty")
        self.supplement("Z", f"{DAY}T09:00", 50, channel="ztc", units=1, buyers=1, uv=1)

        metrics = self.daily_row(query.get_watched_daily(self.conn, SHOP))["metrics"]
        self.assertEqual(metrics["supplement_count"], 1)
        self.assertIsNone(metrics["ztc_gmv"])
        self.assertEqual(metrics["ztc_dir_orders"], 0)
        self.assertEqual(metrics["ztc_attributed_orders"], 0)
        self.assertEqual((metrics["ztc_spend"], metrics["ztc_clicks"]), (0, 5))
        self.assertIsNone(metrics["ztc_roi"])
        self.assertEqual((metrics["search_item_uv"], metrics["search_item_pay_buyers"]), (0, 0))

        self.supplement("S", f"{DAY}T09:30", 0, channel="search", units=1, buyers=1, uv=1)
        metrics = self.daily_row(query.get_watched_daily(self.conn, SHOP))["metrics"]
        self.assertEqual(metrics["supplement_count"], 2)
        self.assertIsNone(metrics["search_item_uv"])
        self.assertIsNone(metrics["search_item_pay_buyers"])
        self.assertEqual(metrics["ztc_spend"], 0)

    def test_daily_missing_flow_leaves_search_metrics_empty(self):
        self.daily_item(PREV_DAY, {"payAmt": 100, "itmUv": 10, "payItmCnt": 2, "payByrCnt": 1})
        self.supplement("S", f"{PREV_DAY}T09:00", 20, channel="search", units=1, buyers=1, uv=1)

        metrics = self.daily_row(query.get_watched_daily(self.conn, SHOP), day=PREV_DAY)["metrics"]
        self.assertEqual(metrics["supplement_count"], 1)
        self.assertEqual((metrics["pay_amt"], metrics["pay_units"], metrics["pay_buyers"], metrics["uv"]),
                         (80, 1, 0, 9))
        self.assertIsNone(metrics["search_item_uv"])
        self.assertIsNone(metrics["search_item_pay_buyers"])

    def test_hourly_cumulative_and_delta_use_flow_and_channel_windows(self):
        self.map_plans(("plan", ITEM))
        self.batch(ITEMS, "08:00", [item(payAmt=100, itmUv=10, payItmCnt=2, payByrCnt=1)])
        self.batch(ITEMS, "10:00", [item(payAmt=400, itmUv=40, payItmCnt=8, payByrCnt=5)])
        self.batch(AD, "09:00", [plan(charge=50, alipayInshopAmt=100, alipayDirNum=1,
                                      alipayInshopNum=2, click=10)])
        self.batch(AD, "10:00", [plan(charge=80, alipayInshopAmt=200, alipayDirNum=3,
                                      alipayInshopNum=4, click=20)])
        self.batch(FLOW, "08:00", [flow_row(uv=10, pay=2)])
        self.batch(FLOW, "10:00", [flow_row(uv=25, pay=4)], observed="09:30")
        self.supplement("S-OLD", f"{DAY}T08:30", 10, channel="search", units=1, buyers=1, uv=1)
        self.supplement("S-LATE", f"{DAY}T09:45", 20, channel="search", units=1, buyers=1, uv=1)
        self.supplement("Z-OLD", f"{DAY}T08:30", 30, channel="ztc", units=1)
        self.supplement("Z-NEW", f"{DAY}T09:30", 40, channel="ztc", units=2)

        row = self.hourly_row(query.get_hourly_live(self.conn, SHOP, DAY), "10:00")
        self.assertEqual(row["source_observations"]["rank"]["prev_snapshot_at"], ts("08:00"))
        self.assertEqual(row["source_observations"]["flow"]["observed_at"], ts("09:30"))
        self.assertEqual(row["ad_channel_windows"]["ztc"]["prev_snapshot_at"], ts("09:00"))

        cumulative = row["cumulative"]
        self.assertEqual(cumulative["supplement_count"], 4)
        self.assertEqual(cumulative["pay_amt"], 300)
        self.assertEqual(cumulative["pay_units"], 3)
        self.assertEqual(cumulative["pay_buyers"], 3)
        self.assertEqual(cumulative["uv"], 38)
        # Flow cumulative is as of 09:30, so only S-OLD is inside its actual window.
        self.assertEqual(cumulative["search_item_uv"], 24)
        self.assertEqual(cumulative["search_item_pay_buyers"], 3)
        # Ztc cumulative is as of 10:00, so both ztc orders are inside its window.
        self.assertEqual(cumulative["ztc_dir_orders"], 1)
        self.assertEqual(cumulative["ztc_ad_orders"], 2)
        self.assertEqual(cumulative["ztc_gmv"], 130)
        self.assertEqual((cumulative["ztc_spend"], cumulative["ztc_clicks"]), (80, 20))
        self.assertEqual(cumulative["ztc_roi"], 1.63)

        delta = row["delta"]
        self.assertEqual(delta["supplement_count"], 4)
        self.assertEqual(delta["pay_amt"], 200)
        self.assertEqual(delta["pay_units"], 1)
        self.assertEqual(delta["pay_buyers"], 2)
        self.assertEqual(delta["uv"], 28)
        # Flow delta window is 08:00 -> 09:30; S-LATE at 09:45 is not deducted.
        self.assertEqual(delta["search_item_uv"], 14)
        self.assertEqual(delta["search_item_pay_buyers"], 1)
        # Ztc delta window is 09:00 -> 10:00; Z-OLD at 08:30 is not deducted.
        self.assertEqual(delta["ztc_dir_orders"], 1)
        self.assertEqual(delta["ztc_ad_orders"], 1)
        self.assertEqual(delta["ztc_gmv"], 60)
        self.assertEqual((delta["ztc_spend"], delta["ztc_clicks"]), (30, 10))
        self.assertEqual(delta["ztc_roi"], 2.0)

    def test_hourly_unreliable_channel_window_keeps_channel_deductions_empty(self):
        self.map_plans(("a", ITEM), ("b", ITEM))
        self.batch(AD, "08:00", [plan("a", charge=10, alipayInshopAmt=20, alipayDirNum=1,
                                      alipayInshopNum=1, click=5)])
        self.batch(AD, "10:00", [
            plan("a", observed_at=ts("10:00"), charge=20, alipayInshopAmt=40, alipayDirNum=2,
                 alipayInshopNum=2, click=10),
            plan("b", observed_at=ts("09:50"), charge=30, alipayInshopAmt=60, alipayDirNum=3,
                 alipayInshopNum=3, click=15),
        ])
        self.batch(ITEMS, "10:00", [item(payAmt=100, itmUv=10, payItmCnt=2, payByrCnt=1)])
        self.supplement("Z", f"{DAY}T09:30", 15, channel="ztc", units=1)

        row = self.hourly_row(query.get_hourly_live(self.conn, SHOP, DAY), "10:00")
        self.assertIsNone(row["ad_channel_windows"]["ztc"])
        self.assertEqual(row["cumulative"]["supplement_count"], 1)
        self.assertEqual(row["cumulative"]["pay_amt"], 85)
        self.assertIsNone(row["cumulative"]["ztc_gmv"])
        self.assertIsNone(row["cumulative"]["ztc_dir_orders"])
        self.assertIsNone(row["cumulative"]["ztc_ad_orders"])
        self.assertIsNone(row["cumulative"]["ztc_roi"])
        self.assertEqual((row["cumulative"]["ztc_spend"], row["cumulative"]["ztc_clicks"]), (50, 25))
        self.assertIsNone(row["delta"]["ztc_gmv"])

        # A future order has not reached the row's cutoff and must not empty an
        # already-known cumulative value even when the channel window is unknown.
        self.records[0]["paid_at"] = f"{DAY}T11:30"
        row = self.hourly_row(query.get_hourly_live(self.conn, SHOP, DAY), "10:00")
        self.assertEqual((row["cumulative"]["ztc_gmv"], row["cumulative"]["ztc_dir_orders"],
                          row["cumulative"]["ztc_ad_orders"], row["cumulative"]["ztc_roi"]),
                         (100, 5, 5, 2.0))
        self.assertEqual(row["cumulative"]["supplement_count"], 0)

    def test_hourly_confirmed_empty_search_and_zero_spend_stay_safe(self):
        self.map_plans(("plan", ITEM))
        self.batch(ITEMS, "08:00", [item(payAmt=100, itmUv=10, payItmCnt=2, payByrCnt=1)])
        self.batch(AD, "08:00", [plan(charge=0, alipayInshopAmt=40, alipayDirNum=1,
                                      alipayInshopNum=1, click=4)])
        self.batch(FLOW, "08:00", [flow_row(empty=True)])
        self.supplement("Z", f"{DAY}T07:30", 10, channel="ztc", units=1)
        self.supplement("S", f"{DAY}T07:40", 5, channel="search", units=1, buyers=1, uv=1)

        row = self.hourly_row(query.get_hourly_live(self.conn, SHOP, DAY), "08:00")
        for mode in ("cumulative", "delta"):
            metrics = row[mode]
            self.assertEqual(metrics["supplement_count"], 2)
            self.assertEqual(metrics["pay_amt"], 85)
            self.assertEqual(metrics["pay_units"], 0)
            self.assertEqual(metrics["pay_buyers"], 0)
            self.assertEqual(metrics["uv"], 9)
            self.assertEqual(metrics["ztc_dir_orders"], 0)
            self.assertEqual(metrics["ztc_ad_orders"], 0)
            self.assertEqual(metrics["ztc_gmv"], 30)
            self.assertEqual((metrics["ztc_spend"], metrics["ztc_clicks"]), (0, 4))
            self.assertIsNone(metrics["ztc_roi"])
            self.assertIsNone(metrics["search_item_uv"])
            self.assertIsNone(metrics["search_item_pay_buyers"])

    def test_hourly_missing_ad_and_flow_leave_channel_metrics_empty(self):
        self.batch(ITEMS, "08:00", [item(payAmt=100, itmUv=10, payItmCnt=2, payByrCnt=1)])
        self.supplement("Z", f"{DAY}T07:30", 10, channel="ztc", units=1)
        self.supplement("S", f"{DAY}T07:40", 5, channel="search", units=1, buyers=1, uv=1)

        row = self.hourly_row(query.get_hourly_live(self.conn, SHOP, DAY), "08:00")
        metrics = row["cumulative"]
        self.assertEqual(metrics["supplement_count"], 2)
        self.assertEqual(metrics["pay_amt"], 85)
        self.assertIsNone(metrics["ztc_gmv"])
        self.assertIsNone(metrics["ztc_dir_orders"])
        self.assertIsNone(metrics["search_item_uv"])
        self.assertIsNone(metrics["search_item_pay_buyers"])

    def test_switching_channel_moves_deduction_without_double_counting(self):
        self.daily_item(DAY, {"payAmt": 100, "itmUv": 10, "payItmCnt": 2, "payByrCnt": 1})
        self.daily_campaign(DAY, spend=10, gmv=50, dir_orders=2, orders=2, clicks=5)
        self.daily_flow(DAY, uv=5, pay=2)
        record = self.supplement("O", f"{DAY}T09:00", 20, channel="none", units=1, buyers=1, uv=1)

        metrics = self.daily_row(query.get_watched_daily(self.conn, SHOP))["metrics"]
        self.assertEqual(metrics["supplement_count"], 1)
        self.assertEqual((metrics["pay_amt"], metrics["pay_units"], metrics["pay_buyers"], metrics["uv"]),
                         (80, 1, 0, 9))
        self.assertEqual((metrics["ztc_gmv"], metrics["ztc_dir_orders"],
                          metrics["ztc_attributed_orders"], metrics["ztc_roi"]), (50, 2, 2, 5.0))
        self.assertEqual((metrics["search_item_uv"], metrics["search_item_pay_buyers"]), (5, 2))

        record["channel"] = "ztc"
        metrics = self.daily_row(query.get_watched_daily(self.conn, SHOP))["metrics"]
        self.assertEqual(metrics["supplement_count"], 1)
        self.assertEqual((metrics["pay_amt"], metrics["pay_units"], metrics["pay_buyers"], metrics["uv"]),
                         (80, 1, 0, 9))
        self.assertEqual((metrics["ztc_gmv"], metrics["ztc_dir_orders"],
                          metrics["ztc_attributed_orders"], metrics["ztc_roi"]), (30, 1, 1, 3.0))
        self.assertEqual((metrics["search_item_uv"], metrics["search_item_pay_buyers"]), (5, 2))

        record["channel"] = "search"
        metrics = self.daily_row(query.get_watched_daily(self.conn, SHOP))["metrics"]
        self.assertEqual(metrics["supplement_count"], 1)
        self.assertEqual((metrics["pay_amt"], metrics["pay_units"], metrics["pay_buyers"], metrics["uv"]),
                         (80, 1, 0, 9))
        self.assertEqual((metrics["ztc_gmv"], metrics["ztc_dir_orders"],
                          metrics["ztc_attributed_orders"], metrics["ztc_roi"]), (50, 2, 2, 5.0))
        self.assertEqual((metrics["search_item_uv"], metrics["search_item_pay_buyers"]), (4, 1))

        record["channel"] = "none"
        metrics = self.daily_row(query.get_watched_daily(self.conn, SHOP))["metrics"]
        self.assertEqual(metrics["supplement_count"], 1)
        self.assertEqual((metrics["pay_amt"], metrics["pay_units"], metrics["pay_buyers"], metrics["uv"]),
                         (80, 1, 0, 9))
        self.assertEqual((metrics["ztc_gmv"], metrics["ztc_dir_orders"],
                          metrics["ztc_attributed_orders"], metrics["ztc_roi"]), (50, 2, 2, 5.0))
        self.assertEqual((metrics["search_item_uv"], metrics["search_item_pay_buyers"]), (5, 2))

    def test_duplicate_order_channel_records_are_deducted_once(self):
        self.daily_item(DAY, {"payAmt": 100, "itmUv": 10, "payItmCnt": 2, "payByrCnt": 1})
        self.daily_campaign(DAY, spend=10, gmv=50, dir_orders=2, orders=2, clicks=5)
        self.daily_flow(DAY, uv=5, pay=2)
        self.supplement("DUP", f"{DAY}T09:00", 20, channel="ztc", units=1)
        self.supplement("DUP", f"{DAY}T09:00", 20, channel="search", units=1, buyers=1, uv=1)
        self.supplement("OTHER", f"{DAY}T09:00", 999, channel="search", units=1,
                        buyers=1, uv=1, item_id=OTHER_ITEM)

        metrics = self.daily_row(query.get_watched_daily(self.conn, SHOP))["metrics"]
        self.assertEqual(metrics["supplement_count"], 1)
        self.assertEqual(metrics["pay_amt"], 80)
        self.assertEqual(metrics["ztc_gmv"], 30)
        self.assertEqual(metrics["ztc_dir_orders"], 1)
        self.assertEqual((metrics["search_item_uv"], metrics["search_item_pay_buyers"]), (5, 2))

    def test_persisted_channel_reaches_report_and_switch_moves_deduction(self):
        self.daily_item(DAY, {"payAmt": 100, "itmUv": 10, "payItmCnt": 2, "payByrCnt": 1})
        self.daily_campaign(DAY, spend=10, gmv=50, dir_orders=2, orders=2, clicks=5)
        self.daily_flow(DAY, uv=5, pay=2)
        self.conn.execute(
            """
            INSERT INTO supplement_orders
                (shop, item_id, order_id, paid_at, amount, units, buyers, uv, channel)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (SHOP, ITEM, "PERSISTED", f"{DAY}T09:00", 20, 1, 1, 1, "ztc"),
        )
        self.conn.commit()

        with patch.object(query, "list_orders", None):
            metrics = self.daily_row(query.get_watched_daily(self.conn, SHOP))["metrics"]
        self.assertEqual(metrics["supplement_count"], 1)
        self.assertEqual((metrics["pay_amt"], metrics["pay_units"], metrics["uv"]), (80, 1, 9))
        self.assertEqual((metrics["ztc_gmv"], metrics["ztc_dir_orders"], metrics["ztc_roi"]),
                         (30, 1, 3.0))
        self.assertEqual((metrics["search_item_uv"], metrics["search_item_pay_buyers"]), (5, 2))

        self.conn.execute(
            "UPDATE supplement_orders SET channel = 'search' WHERE order_id = 'PERSISTED'",
        )
        self.conn.commit()
        with patch.object(query, "list_orders", None):
            metrics = self.daily_row(query.get_watched_daily(self.conn, SHOP))["metrics"]
        self.assertEqual(metrics["supplement_count"], 1)
        self.assertEqual((metrics["pay_amt"], metrics["pay_units"], metrics["uv"]), (80, 1, 9))
        self.assertEqual((metrics["ztc_gmv"], metrics["ztc_dir_orders"], metrics["ztc_roi"]),
                         (50, 2, 5.0))
        self.assertEqual((metrics["search_item_uv"], metrics["search_item_pay_buyers"]), (4, 1))

    def test_hourly_plan_observation_regression_keeps_its_own_clock(self):
        self.map_plans(("plan", ITEM))
        for hm, actual, gmv in (
            ("08:00", "08:00", 100),
            ("09:00", "10:00", 230),
            ("10:00", "09:00", 130),
            ("11:00", "11:00", 330),
        ):
            self.batch(AD, hm, [plan(
                observed_at=ts(actual),
                charge=20 + 10 * (int(hm[:2]) - 8),
                alipayInshopAmt=gmv,
                alipayDirNum=gmv // 10,
                alipayInshopNum=gmv // 10 + 10,
                click=50,
            )])
            self.batch(ITEMS, hm, [item(payAmt=gmv + 200, payItmCnt=10, itmUv=20, payByrCnt=5)])
        self.supplement("Z", f"{DAY}T09:30", 30, channel="ztc", units=1)

        for all_snapshots in (False, True):
            data = query.get_hourly_live(self.conn, SHOP, DAY, all_snapshots=all_snapshots)
            r09 = self.hourly_row(data, "09:00")
            r10 = self.hourly_row(data, "10:00")
            r11 = self.hourly_row(data, "11:00")
            self.assertEqual(r09["ad_channel_windows"]["ztc"]["prev_snapshot_at"], ts("08:00"))
            self.assertEqual((r09["cumulative"]["ztc_gmv"], r09["cumulative"]["ztc_dir_orders"],
                              r09["cumulative"]["ztc_ad_orders"], r09["cumulative"]["ztc_roi"]),
                             (200, 22, 32, 6.67))
            self.assertEqual((r09["delta"]["ztc_gmv"], r09["delta"]["ztc_dir_orders"],
                              r09["delta"]["ztc_ad_orders"], r09["delta"]["ztc_roi"]),
                             (100, 12, 12, 10.0))
            # The regressed 09:00 observation must not replace the accepted 10:00 baseline.
            self.assertEqual((r10["cumulative"]["ztc_gmv"], r10["cumulative"]["ztc_dir_orders"],
                              r10["cumulative"]["ztc_ad_orders"], r10["cumulative"]["ztc_roi"]),
                             (130, 13, 23, 3.25))
            self.assertIsNone(r10["delta"]["ztc_gmv"])
            self.assertEqual(r11["ad_channel_windows"]["ztc"]["prev_snapshot_at"], ts("10:00"))
            self.assertEqual((r11["cumulative"]["ztc_gmv"], r11["cumulative"]["ztc_dir_orders"],
                              r11["cumulative"]["ztc_ad_orders"], r11["cumulative"]["ztc_roi"]),
                             (300, 32, 42, 6.0))
            self.assertEqual((r11["delta"]["ztc_gmv"], r11["delta"]["ztc_dir_orders"],
                              r11["delta"]["ztc_ad_orders"], r11["delta"]["ztc_roi"]),
                             (100, 10, 10, 5.0))
            self.assertEqual(r11["delta"]["supplement_count"], 0)

    def test_hourly_channel_cumulative_uses_common_cutoff_despite_prev_difference(self):
        self.map_plans(("A", ITEM), ("B", ITEM))
        for hm, a_at, b_at, gmv in (
            ("08:00", "08:00", "08:01", 100),
            ("09:00", "09:00", "09:00", 150),
        ):
            self.batch(AD, hm, [
                plan("A", observed_at=ts(a_at), charge=20, alipayInshopAmt=gmv,
                     alipayDirNum=4, alipayInshopNum=6, click=50),
                plan("B", observed_at=ts(b_at), charge=20, alipayInshopAmt=gmv,
                     alipayDirNum=4, alipayInshopNum=6, click=50),
            ])
            self.batch(ITEMS, hm, [item(payAmt=400, payItmCnt=10, itmUv=20, payByrCnt=5)])

        data = query.get_hourly_live(self.conn, SHOP, DAY)
        row = self.hourly_row(data, "09:00")
        self.assertIsNotNone(row["ad_channel_windows"]["ztc"])
        self.assertEqual(row["ad_channel_windows"]["ztc"]["observed_at"], ts("09:00"))
        self.assertEqual((row["cumulative"]["ztc_gmv"], row["cumulative"]["ztc_dir_orders"],
                          row["cumulative"]["ztc_ad_orders"], row["cumulative"]["ztc_roi"]),
                         (300, 8, 12, 7.5))
        # The previous observation differs between plans, so delta remains unreliable.
        self.assertIsNone(row["delta"]["ztc_gmv"])

        record = self.supplement("Z", f"{DAY}T11:30", 30, channel="ztc", units=1)
        row = self.hourly_row(query.get_hourly_live(self.conn, SHOP, DAY), "09:00")
        self.assertEqual((row["cumulative"]["ztc_gmv"], row["cumulative"]["ztc_dir_orders"],
                          row["cumulative"]["ztc_ad_orders"], row["cumulative"]["ztc_roi"]),
                         (300, 8, 12, 7.5))
        self.assertEqual(row["cumulative"]["supplement_count"], 0)

        record["paid_at"] = f"{DAY}T08:30"
        row = self.hourly_row(query.get_hourly_live(self.conn, SHOP, DAY), "09:00")
        self.assertEqual((row["cumulative"]["ztc_gmv"], row["cumulative"]["ztc_dir_orders"],
                          row["cumulative"]["ztc_ad_orders"], row["cumulative"]["ztc_roi"]),
                         (270, 7, 11, 6.75))
        self.assertEqual(row["cumulative"]["pay_amt"], 370)
        self.assertEqual(row["cumulative"]["supplement_count"], 1)

    def test_hourly_dropped_plan_keeps_its_clock_and_protects_regression(self):
        self.map_plans(("plan", ITEM))
        self.batch(AD, "08:00", [plan(observed_at=ts("08:00"), charge=20,
                                      alipayInshopAmt=100, alipayDirNum=4,
                                      alipayInshopNum=6, click=50)])
        self.batch(ITEMS, "08:00", [item(payAmt=300, payItmCnt=10, itmUv=20, payByrCnt=5)])
        self.batch(AD, "09:00", [], status="empty")
        self.batch(ITEMS, "09:00", [item(payAmt=300, payItmCnt=10, itmUv=20, payByrCnt=5)])
        self.batch(AD, "10:00", [plan(observed_at=ts("07:00"), charge=20,
                                      alipayInshopAmt=80, alipayDirNum=3,
                                      alipayInshopNum=5, click=50)])
        self.batch(ITEMS, "10:00", [item(payAmt=300, payItmCnt=10, itmUv=20, payByrCnt=5)])
        self.batch(AD, "11:00", [plan(observed_at=ts("11:00"), charge=50,
                                      alipayInshopAmt=330, alipayDirNum=33,
                                      alipayInshopNum=43, click=50)])
        self.batch(ITEMS, "11:00", [item(payAmt=530, payItmCnt=10, itmUv=20, payByrCnt=5)])
        self.supplement("Z", f"{DAY}T08:30", 30, channel="ztc", units=1)

        data = query.get_hourly_live(self.conn, SHOP, DAY)
        r10 = self.hourly_row(data, "10:00")
        r11 = self.hourly_row(data, "11:00")
        self.assertIsNone(r10["delta"]["ztc_gmv"])
        self.assertEqual(r10["cumulative"]["ztc_gmv"], 80)
        # The accepted 08:00 clock survives both the dropped row and the regressed
        # 07:00 observation, so the 11:00 window still starts at 08:00.
        self.assertEqual(r11["ad_channel_windows"]["ztc"]["prev_snapshot_at"], ts("08:00"))
        self.assertEqual(r11["cumulative"]["ztc_gmv"], 300)
        self.assertIsNone(r11["delta"]["ztc_gmv"])


if __name__ == "__main__":
    unittest.main()
