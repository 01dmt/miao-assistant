"""Offline regression tests for merged-order (group_id) supplement reports."""
from datetime import datetime
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from miao import _base_query, collector, notify, query, supplements
from miao.config import CN
from miao.schema import ensure_miao_schema


SHOP = "QA-GROUP"
OTHER_SHOP = "QA-GROUP-OTHER"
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


def flow_row(*, uv=None, pay=None):
    attrs = {"item_id": ITEM, "pageName": "手淘搜索-商品及其他"}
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


class SupplementGroupReportTests(unittest.TestCase):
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
        for module in (_base_query, query, collector, notify):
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

    def supplement(self, order_id, paid_at, amount, *, channel="none", units=1,
                   buyers=0, uv=0, group_id=None, item_id=ITEM, shop=SHOP):
        record = {
            "shop": shop, "item_id": item_id, "order_id": order_id,
            "paid_at": paid_at, "amount": amount, "units": units,
            "buyers": buyers, "uv": uv, "channel": channel,
        }
        if group_id is not None:
            record["group_id"] = group_id
        self.records.append(record)
        return record

    def daily_item(self, day, metrics, iid=ITEM):
        collector._save_wh_batch(
            self.conn, SHOP, "sycm.daily_items", day, "rank", ts("12:00", day),
            [(iid, iid, {}, metrics)],
        )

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

    def daily_flow(self, day=DAY, *, uv=10, pay=2):
        collector._save_wh_batch(
            self.conn, SHOP, "sycm.daily_item_flow", day, f"day:{day}:{ITEM}",
            ts("12:00", day),
            [("page", "", {"item_id": ITEM, "pageName": "手淘搜索-商品及其他"},
              {"uv": uv, "payByrCnt": pay})],
            status="returned",
        )

    def daily_row(self, result, day=DAY, iid=ITEM):
        entry = next(item for item in result["link_daily_board"] if item["item_id"] == iid)
        return next(row for row in entry["rows"] if row["date"] == day)["metrics"]

    def hourly_row(self, result, hour, iid=ITEM):
        entry = next(item for item in result["link_hourly_board"] if item["item_id"] == iid)
        return next(row for row in entry["rows"] if row["hour"] == hour)

    def test_daily_group_counts_once_and_keeps_each_orders_amount_and_units(self):
        # Example: 4 orders x 164.27 / 1 unit, merged into 2 groups of 2 orders.
        self.daily_item(DAY, {"payAmt": 1000, "itmUv": 10, "payItmCnt": 5, "payByrCnt": 3})
        self.supplement("G1-B", f"{DAY}T10:00", 164.27, group_id="G1")
        self.supplement("G1-A", f"{DAY}T09:00", 164.27, buyers=1, uv=1, group_id="G1")
        self.supplement("G2-A", f"{DAY}T09:30", 164.27, buyers=1, uv=1, group_id="G2")
        self.supplement("G2-B", f"{DAY}T10:30", 164.27, group_id="G2")

        metrics = self.daily_row(query.get_watched_daily(self.conn, SHOP))

        self.assertEqual(metrics["supplement_count"], 2)
        self.assertAlmostEqual(metrics["pay_amt"], 342.92, places=2)
        self.assertEqual(metrics["pay_units"], 1)
        self.assertEqual(metrics["pay_buyers"], 1)
        self.assertEqual(metrics["uv"], 8)
        self.assertAlmostEqual(metrics["pay_amt"] + 657.08, 1000.0, places=2)

    def test_daily_same_buyer_group_sums_units_and_keeps_each_item_row(self):
        # Same buyer: two orders with 2 + 3 units -> one buyer/visitor, 5 units.
        self.watch(OTHER_ITEM)
        collector._save_wh_batch(
            self.conn, SHOP, "sycm.daily_items", DAY, "rank", ts("12:00", DAY),
            [
                (ITEM, ITEM, {}, {
                    "payAmt": 900, "itmUv": 60, "payItmCnt": 30, "payByrCnt": 18,
                }),
                (OTHER_ITEM, OTHER_ITEM, {}, {
                    "payAmt": 500, "itmUv": 20, "payItmCnt": 10, "payByrCnt": 6,
                }),
            ],
        )
        self.supplement("G1-A", f"{DAY}T08:30", 60.25, units=2, buyers=1, uv=1, group_id="G1")
        self.supplement("G1-B", f"{DAY}T09:30", 90.50, units=3, group_id="G1")
        # The same buyer's other-item group stays on that item's own report row.
        self.supplement("G2-A", f"{DAY}T08:30", 40, units=1, buyers=1, uv=1,
                        group_id="G2", item_id=OTHER_ITEM)
        self.supplement("G2-B", f"{DAY}T09:30", 60, units=2,
                        group_id="G2", item_id=OTHER_ITEM)

        result = query.get_watched_daily(self.conn, SHOP)
        item_metrics = self.daily_row(result)
        other_metrics = self.daily_row(result, iid=OTHER_ITEM)

        self.assertEqual(item_metrics["supplement_count"], 1)
        self.assertAlmostEqual(item_metrics["pay_amt"], 749.25, places=2)
        self.assertEqual(item_metrics["pay_units"], 25)
        self.assertEqual(item_metrics["pay_buyers"], 17)
        self.assertEqual(item_metrics["uv"], 59)
        self.assertEqual(other_metrics["supplement_count"], 1)
        self.assertEqual(other_metrics["pay_amt"], 400)
        self.assertEqual(other_metrics["pay_units"], 7)
        self.assertEqual(other_metrics["pay_buyers"], 5)
        self.assertEqual(other_metrics["uv"], 19)

    def test_daily_group_channel_totals_and_summary_match_item_detail(self):
        self.daily_item(DAY, {"payAmt": 1000, "itmUv": 100, "payItmCnt": 10, "payByrCnt": 5})
        self.daily_campaign(DAY, spend=50, gmv=200, dir_orders=2, orders=3, clicks=20)
        self.daily_flow(DAY, uv=10, pay=2)
        self.supplement("Z1", f"{DAY}T09:00", 60, channel="ztc", buyers=1, uv=1, group_id="GZ")
        self.supplement("Z2", f"{DAY}T10:00", 60, channel="ztc", group_id="GZ")
        self.supplement("S1", f"{DAY}T09:00", 30, channel="search", buyers=1, uv=1, group_id="GS")
        self.supplement("S2", f"{DAY}T10:00", 30, channel="search", group_id="GS")

        result = query.get_watched_daily(self.conn, SHOP, DAY, DAY)
        metrics = self.daily_row(result)
        totals = result["daily_ad_totals"][DAY]
        query_totals = query.query_watched_daily_ad_totals(self.conn, DAY, SHOP)

        self.assertEqual(metrics["supplement_count"], 2)
        self.assertEqual(
            (metrics["pay_amt"], metrics["pay_units"], metrics["pay_buyers"], metrics["uv"]),
            (820, 6, 3, 98),
        )
        # Each merged group is one ztc direct and one attributed order; gmv sums members.
        self.assertEqual(
            (metrics["ztc_gmv"], metrics["ztc_dir_orders"],
             metrics["ztc_attributed_orders"], metrics["ztc_spend"],
             metrics["ztc_clicks"], metrics["ztc_roi"]),
            (80, 1, 2, 50, 20, 1.6),
        )
        # Search buyers/visitors are deducted once per merged group.
        self.assertEqual((metrics["search_item_uv"], metrics["search_item_pay_buyers"]), (9, 1))
        self.assertEqual(totals["channels"]["ztc"]["gmv"], 80)
        self.assertEqual(totals["channels"]["ztc"]["dir_orders"], 1)
        self.assertEqual(totals["channels"]["ztc"]["attributed_orders"], 2)
        self.assertEqual(totals["attributed_gmv"], 80)
        self.assertEqual(query_totals["channels"], totals["channels"])
        self.assertEqual(query_totals["attributed_gmv"], totals["attributed_gmv"])

        _, subtitle, body, _ = notify.build_daily_summary_message(self.db_path, DAY, shop=SHOP)
        self.assertIn("ROI 1.60", subtitle)
        self.assertIn("直通车ROI 1.60", body)

    def test_hourly_cross_hour_group_keeps_amounts_and_counts_order_once(self):
        self.batch(ITEMS, "08:00", [item(payAmt=100, itmUv=10, payItmCnt=4, payByrCnt=1)])
        self.batch(ITEMS, "10:00", [item(payAmt=300, itmUv=30, payItmCnt=12, payByrCnt=4)])
        self.batch(ITEMS, "11:00", [item(payAmt=400, itmUv=40, payItmCnt=20, payByrCnt=5)])
        # Deliberately list the later member first; first is ordered by paid_at + order_id.
        self.supplement("G-B", f"{DAY}T10:30", 20, units=3, group_id="G")
        self.supplement("G-A", f"{DAY}T08:30", 10, units=2, buyers=1, uv=1, group_id="G")

        result = query.get_hourly_live(self.conn, SHOP, DAY)
        r08 = self.hourly_row(result, "08:00")
        r10 = self.hourly_row(result, "10:00")
        r11 = self.hourly_row(result, "11:00")

        self.assertEqual(r08["cumulative"]["supplement_count"], 0)
        self.assertEqual(r08["cumulative"]["pay_amt"], 100)
        self.assertEqual(r08["cumulative"]["supplement_followup_count"], 0)

        # 10:00 cumulative sees only the first member; its buyers/uv are deducted once.
        self.assertEqual(r10["cumulative"]["supplement_count"], 1)
        self.assertEqual(
            (r10["cumulative"]["pay_amt"], r10["cumulative"]["pay_units"],
             r10["cumulative"]["pay_buyers"], r10["cumulative"]["uv"]),
            (290, 10, 3, 29),
        )
        self.assertEqual(r10["cumulative"]["supplement_followup_count"], 0)
        self.assertEqual(r10["delta"]["supplement_count"], 1)
        self.assertEqual(
            (r10["delta"]["pay_amt"], r10["delta"]["pay_units"],
             r10["delta"]["pay_buyers"], r10["delta"]["uv"]),
            (190, 6, 2, 19),
        )
        self.assertEqual(r10["delta"]["supplement_followup_count"], 0)

        # 11:00 cumulative deducts both amounts but still counts the group as one order.
        self.assertEqual(r11["cumulative"]["supplement_count"], 1)
        self.assertEqual(
            (r11["cumulative"]["pay_amt"], r11["cumulative"]["pay_units"],
             r11["cumulative"]["pay_buyers"], r11["cumulative"]["uv"]),
            (370, 15, 4, 39),
        )
        self.assertEqual(r11["cumulative"]["supplement_followup_count"], 0)
        # 11:00 delta contains only the later member: deduct its amount and
        # 3 units, do not count an order, but flag the already-counted group.
        self.assertEqual(r11["delta"]["supplement_count"], 0)
        self.assertEqual(
            (r11["delta"]["pay_amt"], r11["delta"]["pay_units"],
             r11["delta"]["pay_buyers"], r11["delta"]["uv"]),
            (80, 5, 1, 10),
        )
        self.assertEqual(r11["delta"]["supplement_followup_count"], 1)

    def test_hourly_ztc_group_counts_orders_once_and_amounts_per_payment_time(self):
        self.map_plans(("plan", ITEM))
        self.batch(ITEMS, "08:00", [item(payAmt=100, itmUv=10, payItmCnt=2, payByrCnt=1)])
        self.batch(ITEMS, "10:00", [item(payAmt=300, itmUv=30, payItmCnt=8, payByrCnt=4)])
        self.batch(ITEMS, "11:00", [item(payAmt=400, itmUv=40, payItmCnt=10, payByrCnt=5)])
        self.batch(AD, "08:00", [plan(charge=20, alipayInshopAmt=100, alipayDirNum=1,
                                      alipayInshopNum=2, click=10)])
        self.batch(AD, "10:00", [plan(charge=50, alipayInshopAmt=200, alipayDirNum=3,
                                      alipayInshopNum=4, click=20)])
        self.batch(AD, "11:00", [plan(charge=60, alipayInshopAmt=260, alipayDirNum=4,
                                      alipayInshopNum=6, click=30)])
        self.supplement("Z-B", f"{DAY}T10:30", 40, channel="ztc", group_id="GZ")
        self.supplement("Z-A", f"{DAY}T08:30", 30, channel="ztc", buyers=1, uv=1, group_id="GZ")

        result = query.get_hourly_live(self.conn, SHOP, DAY)
        r10 = self.hourly_row(result, "10:00")
        r11 = self.hourly_row(result, "11:00")

        self.assertEqual(
            (r10["cumulative"]["ztc_gmv"], r10["cumulative"]["ztc_dir_orders"],
             r10["cumulative"]["ztc_ad_orders"], r10["cumulative"]["ztc_roi"]),
            (170, 2, 3, 3.4),
        )
        self.assertEqual(r10["cumulative"]["supplement_followup_count"], 0)
        self.assertEqual(
            (r10["delta"]["ztc_gmv"], r10["delta"]["ztc_dir_orders"],
             r10["delta"]["ztc_ad_orders"], r10["delta"]["ztc_roi"]),
            (70, 1, 1, 2.33),
        )
        self.assertEqual(r10["delta"]["supplement_followup_count"], 0)
        self.assertEqual(
            (r11["cumulative"]["ztc_gmv"], r11["cumulative"]["ztc_dir_orders"],
             r11["cumulative"]["ztc_ad_orders"], r11["cumulative"]["ztc_roi"]),
            (190, 3, 5, 3.17),
        )
        self.assertEqual(r11["cumulative"]["supplement_followup_count"], 0)
        # The later member's gmv is deducted in its own delta window, but the
        # group's direct/attributed order counts are not deducted a second time.
        self.assertEqual(
            (r11["delta"]["ztc_gmv"], r11["delta"]["ztc_dir_orders"],
             r11["delta"]["ztc_ad_orders"], r11["delta"]["ztc_roi"]),
            (20, 1, 2, 2.0),
        )
        self.assertEqual(r11["delta"]["supplement_followup_count"], 1)

    def test_hourly_group_respects_independent_rank_flow_and_ad_windows(self):
        self.map_plans(("plan", ITEM))
        self.batch(ITEMS, "08:00", [item(payAmt=100, itmUv=10, payItmCnt=2, payByrCnt=1)])
        self.batch(ITEMS, "10:00", [item(payAmt=300, itmUv=30, payItmCnt=8, payByrCnt=4)])
        self.batch(ITEMS, "11:00", [item(payAmt=400, itmUv=40, payItmCnt=10, payByrCnt=5)])
        self.batch(FLOW, "08:00", [flow_row(uv=10, pay=2)])
        self.batch(FLOW, "10:00", [flow_row(uv=25, pay=4)], observed="09:30")
        self.batch(FLOW, "11:00", [flow_row(uv=40, pay=6)])
        self.batch(AD, "08:00", [plan(charge=20, alipayInshopAmt=100, alipayDirNum=1,
                                      alipayInshopNum=2, click=10)])
        self.batch(AD, "10:00", [plan(charge=50, alipayInshopAmt=200, alipayDirNum=3,
                                      alipayInshopNum=4, click=20)], observed="09:30")
        self.batch(AD, "11:00", [plan(charge=60, alipayInshopAmt=260, alipayDirNum=4,
                                      alipayInshopNum=6, click=30)])
        # Search group: first 08:30 (inside the 09:30 flow cutoff), later 09:45 (outside it).
        self.supplement("S-B", f"{DAY}T09:45", 20, channel="search", group_id="GS")
        self.supplement("S-A", f"{DAY}T08:30", 10, channel="search", buyers=1, uv=1, group_id="GS")
        # Ztc group: first 08:30, later 09:45, while the ad window only reaches 09:30.
        self.supplement("Z-B", f"{DAY}T09:45", 40, channel="ztc", group_id="GZ")
        self.supplement("Z-A", f"{DAY}T08:30", 30, channel="ztc", group_id="GZ")

        result = query.get_hourly_live(self.conn, SHOP, DAY)
        row = self.hourly_row(result, "10:00")

        self.assertEqual(row["source_observations"]["flow"]["observed_at"], ts("09:30"))
        self.assertEqual(row["ad_channel_windows"]["ztc"]["observed_at"], ts("09:30"))
        # Base rank window reaches 10:00, so it includes both members' amounts,
        # while the group is still only one order.
        self.assertEqual(row["cumulative"]["supplement_count"], 2)
        self.assertEqual(row["cumulative"]["pay_amt"], 300 - 10 - 20 - 30 - 40)
        self.assertEqual(row["cumulative"]["pay_units"], 8 - 4)
        # Flow window ends at 09:30: only the first search member is inside it.
        self.assertEqual(row["cumulative"]["search_item_uv"], 25 - 1)
        self.assertEqual(row["cumulative"]["search_item_pay_buyers"], 4 - 1)
        # Ad window ends at 09:30: only the first ztc member's amount/order is inside.
        self.assertEqual(row["cumulative"]["ztc_gmv"], 200 - 30)
        self.assertEqual(row["cumulative"]["ztc_dir_orders"], 3 - 1)
        self.assertEqual(row["cumulative"]["ztc_ad_orders"], 4 - 1)
        self.assertEqual(row["cumulative"]["supplement_followup_count"], 0)
        self.assertEqual(row["delta"]["supplement_followup_count"], 0)

        # At 11:00 all windows reach 11:00; the group is still one order in
        # every channel, and the later member's gmv is deducted exactly once.
        row11 = self.hourly_row(result, "11:00")
        self.assertEqual(row11["cumulative"]["supplement_count"], 2)
        self.assertEqual(row11["cumulative"]["pay_amt"], 400 - 10 - 20 - 30 - 40)
        self.assertEqual(row11["cumulative"]["pay_units"], 10 - 4)
        self.assertEqual(row11["cumulative"]["search_item_uv"], 40 - 1)
        self.assertEqual(row11["cumulative"]["search_item_pay_buyers"], 6 - 1)
        self.assertEqual(row11["cumulative"]["ztc_gmv"], 260 - 30 - 40)
        self.assertEqual(row11["cumulative"]["ztc_dir_orders"], 4 - 1)
        self.assertEqual(row11["cumulative"]["ztc_ad_orders"], 6 - 1)
        self.assertEqual(row11["cumulative"]["supplement_followup_count"], 0)
        # The rank delta window (10:00, 11:00] has no group members, while the
        # ad delta window (09:30, 11:00] has only the later ztc member: its gmv
        # is deducted without counting an order again, but the row is flagged
        # as a follow-up deduction for the already-counted group.
        self.assertEqual(row11["delta"]["supplement_count"], 0)
        self.assertEqual(row11["delta"]["pay_amt"], 400 - 300)
        self.assertEqual(row11["delta"]["search_item_uv"], 40 - 25)
        self.assertEqual(row11["delta"]["search_item_pay_buyers"], 6 - 4)
        self.assertEqual(row11["delta"]["ztc_gmv"], (260 - 200) - 40)
        self.assertEqual(row11["delta"]["ztc_dir_orders"], 4 - 3)
        self.assertEqual(row11["delta"]["ztc_ad_orders"], 6 - 4)
        self.assertEqual(row11["delta"]["supplement_followup_count"], 1)

    def test_hourly_followup_count_counts_distinct_groups_once(self):
        self.batch(ITEMS, "08:00", [item(payAmt=100, itmUv=10, payItmCnt=4, payByrCnt=1)])
        self.batch(ITEMS, "10:00", [item(payAmt=200, itmUv=20, payItmCnt=10, payByrCnt=2)])
        self.batch(ITEMS, "11:00", [item(payAmt=400, itmUv=40, payItmCnt=20, payByrCnt=4)])
        self.supplement("G1-A", f"{DAY}T08:30", 10, units=1, buyers=1, uv=1, group_id="G1")
        self.supplement("G1-B", f"{DAY}T10:15", 20, units=2, group_id="G1")
        self.supplement("G1-C", f"{DAY}T10:45", 30, units=3, group_id="G1")
        self.supplement("G2-A", f"{DAY}T08:30", 5, units=1, buyers=1, uv=1, group_id="G2")
        self.supplement("G2-B", f"{DAY}T10:30", 15, units=2, group_id="G2")

        result = query.get_hourly_live(self.conn, SHOP, DAY)
        r10 = self.hourly_row(result, "10:00")
        r11 = self.hourly_row(result, "11:00")

        self.assertEqual(r10["delta"]["supplement_count"], 2)
        self.assertEqual(r10["delta"]["supplement_followup_count"], 0)
        self.assertEqual(r11["cumulative"]["supplement_count"], 2)
        self.assertEqual(r11["cumulative"]["supplement_followup_count"], 0)
        self.assertEqual(r11["cumulative"]["pay_amt"], 400 - (10 + 20 + 30 + 5 + 15))
        self.assertEqual(r11["cumulative"]["pay_units"], 20 - (1 + 2 + 3 + 1 + 2))
        # Three later members belong to two already-counted groups.
        self.assertEqual(r11["delta"]["supplement_count"], 0)
        self.assertEqual(r11["delta"]["supplement_followup_count"], 2)
        self.assertEqual(r11["delta"]["pay_amt"], (400 - 200) - (20 + 30 + 15))
        self.assertEqual(r11["delta"]["pay_units"], (20 - 10) - (2 + 3 + 2))

    def test_group_normalization_dedupe_and_item_scope(self):
        records = [
            {"shop": SHOP, "item_id": ITEM, "order_id": "A", "paid_at": f"{DAY}T09:00",
             "amount": 30, "units": 1, "buyers": 1, "uv": 1, "group_id": " G1 "},
            {"shop": SHOP, "item_id": ITEM, "order_id": "B", "paid_at": f"{DAY}T10:00",
             "amount": 20, "units": 1, "buyers": 1, "uv": 1, "group_id": "G1"},
            # Duplicate original order must not be deducted twice.
            {"shop": SHOP, "item_id": ITEM, "order_id": "A", "paid_at": f"{DAY}T09:00",
             "amount": 999, "units": 5, "buyers": 1, "uv": 1, "group_id": "G1"},
            # Same group_id on another item stays a separate group.
            {"shop": SHOP, "item_id": OTHER_ITEM, "order_id": "C", "paid_at": f"{DAY}T09:00",
             "amount": 7, "units": 1, "buyers": 1, "uv": 1, "group_id": "G1"},
            {"shop": SHOP, "item_id": ITEM, "order_id": "U1", "paid_at": f"{DAY}T09:00",
             "amount": 10, "units": 1, "buyers": 1, "uv": 1},
            {"shop": SHOP, "item_id": ITEM, "order_id": "U2", "paid_at": f"{DAY}T10:00",
             "amount": 5, "units": 1, "buyers": 1, "uv": 1, "group_id": "   "},
            {"shop": OTHER_SHOP, "item_id": ITEM, "order_id": "OTHER-SHOP",
             "paid_at": f"{DAY}T09:00", "amount": 500, "units": 1, "buyers": 1, "uv": 1,
             "group_id": "G1"},
        ]
        with patch.object(query, "list_orders", return_value=records):
            normalized = query._supplement_records(self.conn, SHOP)

        item_records = {rec["order_id"]: rec for rec in normalized if rec["item_id"] == ITEM}
        self.assertEqual(set(item_records), {"A", "B", "U1", "U2"})
        self.assertEqual(item_records["A"]["group_id"], "G1")
        self.assertEqual(item_records["B"]["group_id"], "G1")
        self.assertTrue(item_records["A"]["group_first"])
        self.assertFalse(item_records["B"]["group_first"])
        # Group buyers/uv are normalized once onto the first member.
        self.assertEqual((item_records["A"]["buyers"], item_records["A"]["uv"]), (1, 1))
        self.assertEqual((item_records["B"]["buyers"], item_records["B"]["uv"]), (0, 0))
        self.assertEqual(item_records["U1"]["group_id"], "")
        self.assertEqual(item_records["U2"]["group_id"], "")
        self.assertTrue(item_records["U1"]["group_first"])
        self.assertTrue(item_records["U2"]["group_first"])
        other_item = next(rec for rec in normalized if rec["item_id"] == OTHER_ITEM)
        self.assertTrue(other_item["group_first"])
        self.assertNotEqual(
            query._supplement_event_key(item_records["A"]),
            query._supplement_event_key(other_item),
        )

        self.daily_item(DAY, {"payAmt": 1000, "itmUv": 10, "payItmCnt": 10, "payByrCnt": 5})
        with patch.object(query, "list_orders", return_value=records):
            metrics = self.daily_row(query.get_watched_daily(self.conn, SHOP))
        # G1 (one order, 50/2 units, buyers/uv once) + U1 + U2.
        self.assertEqual(metrics["supplement_count"], 3)
        self.assertEqual(metrics["pay_amt"], 935)
        self.assertEqual(metrics["pay_units"], 6)
        self.assertEqual(metrics["pay_buyers"], 2)
        self.assertEqual(metrics["uv"], 7)

    def test_group_first_is_sorted_by_payment_time_then_order_id(self):
        records = [
            {"shop": SHOP, "item_id": ITEM, "order_id": "Z", "paid_at": f"{DAY}T09:00",
             "amount": 10, "units": 1, "buyers": 1, "uv": 1, "group_id": "G2"},
             {"shop": SHOP, "item_id": ITEM, "order_id": "A", "paid_at": f"{DAY}T09:00",
             "amount": 10, "units": 1, "buyers": 1, "uv": 1, "group_id": "G2"},
            {"shop": SHOP, "item_id": ITEM, "order_id": "C", "paid_at": f"{DAY}T09:00",
             "amount": 10, "units": 1, "buyers": 1, "uv": 1, "group_id": "G1"},
            {"shop": SHOP, "item_id": ITEM, "order_id": "B", "paid_at": f"{DAY}T08:00",
             "amount": 10, "units": 1, "buyers": 1, "uv": 1, "group_id": "G1"},
        ]
        with patch.object(query, "list_orders", return_value=records):
            normalized = query._supplement_records(self.conn, SHOP)

        g1 = sorted((rec for rec in normalized if rec["group_id"] == "G1"),
                    key=lambda rec: rec["order_id"])
        g2 = sorted((rec for rec in normalized if rec["group_id"] == "G2"),
                    key=lambda rec: rec["order_id"])
        self.assertEqual([rec["order_id"] for rec in g1], ["B", "C"])
        self.assertTrue(g1[0]["group_first"])   # B paid at 08:00 before C at 09:00
        self.assertFalse(g1[1]["group_first"])
        self.assertEqual((g1[0]["buyers"], g1[1]["buyers"]), (1, 0))
        self.assertTrue(g2[0]["group_first"])   # Same time: lower order_id "A" wins
        self.assertFalse(g2[1]["group_first"])
        self.assertEqual((g2[0]["buyers"], g2[1]["buyers"]), (1, 0))

    def test_persisted_add_group_is_read_by_reports(self):
        self.daily_item(DAY, {"payAmt": 1000, "itmUv": 10, "payItmCnt": 5, "payByrCnt": 3})
        supplements.add_group(self.db_path, {
            "shop": SHOP, "item_id": ITEM, "channel": "none", "buyers": 1, "uv": 1,
            "orders": [
                {"order_id": "P2", "paid_at": f"{DAY}T10:00", "amount": 164.27, "units": 1},
                {"order_id": "P1", "paid_at": f"{DAY}T09:00", "amount": 164.27, "units": 1},
            ],
        })

        with patch.object(query, "list_orders", None):
            metrics = self.daily_row(query.get_watched_daily(self.conn, SHOP))

        self.assertEqual(metrics["supplement_count"], 1)
        self.assertAlmostEqual(metrics["pay_amt"], 671.46, places=2)
        self.assertEqual(metrics["pay_units"], 3)
        self.assertEqual(metrics["pay_buyers"], 2)
        self.assertEqual(metrics["uv"], 9)


if __name__ == "__main__":
    unittest.main()
