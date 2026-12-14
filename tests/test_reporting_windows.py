"""Offline regression fixtures for report source coverage and observation windows."""
from datetime import datetime
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from miao import _base_query, collector, notify, query
from miao.config import CN
from miao.report_metrics import calculate_paid_metrics
from miao.schema import ensure_miao_schema


SHOP = "QA"
ITEM = "100000000001"
OTHER = "200000000001"
DAY = "2026-11-27"
AD = "alimama.live_campaigns"
ITEMS = "sycm.live_item_overview"
FLOW = "sycm.live_item_flow"
JOB_NOTE = "QA [实时任务时槽]"


def ts(hm, day=DAY):
    return f"{day}T{hm}:00+08:00" if len(hm) == 5 else f"{day}T{hm}+08:00"


def item(**metrics):
    return ITEM, "样本", {}, metrics


def plan(cid="plan", **metrics):
    return cid, cid, {"bizCode": "onebpSearch"}, metrics


class FixedClock(datetime):
    current = datetime(2026, 11, 28, 11, 0, tzinfo=CN)

    @classmethod
    def now(cls, tz=None):
        return cls.current.astimezone(tz) if tz else cls.current.replace(tzinfo=None)


class ReportingWindowTests(unittest.TestCase):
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

    def batch(self, dataset, hm, rows, *, observed=None, day=DAY, status="matched_count", job=False):
        collector._save_wh_batch(
            self.conn, SHOP, dataset, day, ts(hm, day), ts(observed or hm, day), rows,
            status=status, note=JOB_NOTE if job else "QA",
        )

    def map_plan(self, cid, *ids):
        self.batch("alimama.promo_units", "00:00", [
            (f"{cid}:{iid}", "", {"campaign_id": cid, "item_id": iid}, {}) for iid in ids
        ])

    def hourly(self, day=DAY, **kwargs):
        return query.get_hourly_live(self.conn, SHOP, day, **kwargs)

    def row_at(self, result, hour, iid=ITEM):
        entry = next(item for item in result["link_hourly_board"] if item["item_id"] == iid)
        return next(row for row in entry["rows"] if row["hour"] == hour)

    def test_strict_gap_uses_independent_windows_and_shared_roi_rounding(self):
        self.map_plan("plan", ITEM)
        self.batch(AD, "08:00", [plan(charge=120, alipayInshopAmt=250)])
        self.batch(ITEMS, "09:00", [item(payAmt=300)])
        self.batch(ITEMS, "10:00", [item(payAmt=1000)])
        self.batch(AD, "10:00", [plan(charge=200, alipayInshopAmt=500)])
        data = self.hourly()
        r09, r10 = (self.row_at(data, hm) for hm in ("09:00", "10:00"))
        self.assertEqual(r09["source_availability"]["ad"], "missing")
        self.assertIsNone(r09["delta"]["ztc_spend"])
        self.assertEqual(r10["rank_window"], "09:00 → 10:00")
        self.assertEqual(r10["ad_window"], "08:00 → 10:00")
        self.assertEqual((r10["rank_span_hours"], r10["ad_span_hours"], r10["span_hours"]), (1, 2, 2))
        self.assertEqual((r10["delta"]["ztc_spend"], r10["delta"]["ztc_gmv"], r10["delta"]["ztc_roi"]), (80, 250, 3.13))
        self.assertEqual(data["ad_hourly"][-1]["delta"]["roi"], 3.13)
        self.assertIn("09:00", data["source_availability"]["ad"]["missing_hours"])
        self.assertEqual(data["source_availability"]["ad"]["first_hour"], "08:00")

    def test_full_alignment_nearest_boundary_and_duplicate_minute_labels(self):
        self.map_plan("plan", ITEM)
        self.batch(ITEMS, "09:00:50", [item(payAmt=300)])
        self.batch(ITEMS, "09:04:00", [item(payAmt=400)])
        self.batch(ITEMS, "09:04:07", [item(payAmt=500)])
        self.batch(AD, "08:59:20", [plan(charge=10)])
        self.batch(AD, "09:05:38", [plan(charge=20)])
        self.batch(FLOW, "09:04:05", [("search", "", {"item_id": ITEM, "pageName": "手淘搜索"}, {"uv": 2})])
        data = self.hourly(all_snapshots=True)
        nearest = self.row_at(data, "09:00")
        self.assertEqual(nearest["source_observations"]["ad"]["observed_at"], ts("08:59:20"))
        self.assertIsNone(self.row_at(data, "09:04:00")["ad_window"])
        self.assertIsNone(self.row_at(data, "09:04:07")["ad_window"])
        self.assertEqual(self.row_at(data, "09:05")["cumulative"]["ztc_spend"], 20)
        self.assertEqual(self.row_at(data, "09:04:07")["cumulative"]["search_uv"], 2)
        self.assertEqual([s["hour"] for s in self.hourly()["item_hourly"]], ["09:00"])

    def test_explicit_job_scope_wins_over_real_observations_and_other_jobs(self):
        self.map_plan("plan", ITEM)
        self.batch(ITEMS, "08:00", [item(payAmt=300)], observed="08:01", job=True)
        self.batch(AD, "08:00", [plan(charge=10)], observed="09:01:00", job=True)
        self.batch(ITEMS, "09:00", [item(payAmt=450)], observed="09:01:01", job=True)
        self.batch(FLOW, "09:01", [("search", "", {"item_id": ITEM}, {"uv": 2})], observed="09:01:05", job=True)
        full = self.hourly(all_snapshots=True)
        r08 = self.row_at(full, "08:00")
        self.assertEqual(r08["source_observations"]["ad"]["observed_at"], ts("09:01:00"))
        self.assertEqual(r08["source_observations"]["ad"]["logical_slot"], ts("08:00"))
        self.assertIsNone(self.row_at(full, "09:00")["source_observations"]["ad"])
        self.assertIsNone(self.row_at(full, "09:00")["source_observations"]["flow"])
        self.assertEqual(self.row_at(self.hourly(), "08:00")["cumulative"]["ztc_spend"], 10)

    def test_missing_field_row_and_endpoint_never_become_zero(self):
        self.batch("alimama.promo_units", "00:00", [
            (cid, "", {"campaign_id": cid, "item_id": ITEM}, {}) for cid in ("plan", "other")
        ])
        self.batch(ITEMS, "08:00", [item(payAmt=100, itmUv=50, payByrCnt=10)])
        self.batch(ITEMS, "09:00", [item(payAmt=100, itmUv=150)])
        self.batch(ITEMS, "10:00", [], status="empty")
        self.batch(ITEMS, "11:00", [item(payAmt=100, itmUv=160, payByrCnt=10)])
        self.batch(AD, "08:00", [plan(charge=80, alipayInshopAmt=250), plan("other", charge=0, alipayInshopAmt=0)])
        self.batch(AD, "09:00", [plan(charge=180)])
        self.batch(AD, "10:00", [], status="empty")
        data = self.hourly()
        r09, r10, r11 = (self.row_at(data, hm) for hm in ("09:00", "10:00", "11:00"))
        self.assertIsNone(r09["cumulative"]["ztc_gmv"])
        self.assertIsNone(r09["delta"]["ztc_spend"])
        self.assertTrue(r09["delta"]["ztc_active"])
        self.assertFalse(r09["delta"]["crowd_active"])
        self.assertIsNone(r09["delta"]["pay_buyers"])
        lost = next(c for c in data["ad_hourly"][1]["campaigns"] if c["campaign_id"] == "other")
        self.assertFalse(lost["present"])
        self.assertIsNone(lost["cum_spend"])
        self.assertIsNone(lost["delta_spend"])
        self.assertIsNone(r10["delta"]["pay_amt"])
        self.assertEqual(r10["source_availability"]["ad"], "empty")
        self.assertEqual(data["ad_hourly"][2]["cumulative"]["spend"], 0)
        self.assertIsNone(data["ad_hourly"][2]["delta"]["spend"])
        self.assertIsNone(r11["delta"]["pay_amt"])
        self.assertIsNone(r11["delta"]["ztc_active"])
        self.assertEqual(r11["cumulative"]["pay_amt"], 100)

    def test_shared_campaign_and_signed_revision(self):
        self.watch(OTHER)
        self.batch("alimama.promo_units", "00:00", [
            (str(i), "", attrs, {}) for i, attrs in enumerate((
                {"campaign_id": "plan", "item_id": ITEM},
                {"campaign_id": "shared", "item_id": ITEM},
                {"campaign_id": "shared", "item_id": OTHER},
            ))
        ])
        for hm, spend, value in (("08:00", 100, 400), ("09:00", 70, 380)):
            self.batch(AD, hm, [plan(charge=spend, alipayInshopAmt=value), plan("shared", charge=20, alipayInshopAmt=40)])
        data = self.hourly()
        campaign = next(c for c in data["ad_hourly"][-1]["campaigns"] if c["campaign_id"] == "plan")
        self.assertEqual((campaign["delta_spend"], campaign["delta_attributed"], campaign["delta_roi"]), (-30, -20, None))
        for iid in (ITEM, OTHER):
            row = self.row_at(data, "09:00", iid)
            self.assertTrue(row["delta"]["ztc_active"])
            self.assertIsNone(row["delta"]["ztc_spend"])

    def test_item_delta_keeps_negative_attribution_and_valid_positive_spend(self):
        self.map_plan("plan", ITEM)
        for hm, spend, value in (("08:00", 100, 400), ("09:00", 150, 380)):
            self.batch(AD, hm, [plan(charge=spend, alipayInshopAmt=value)])
        delta = self.row_at(self.hourly(), "09:00")["delta"]
        self.assertEqual((delta["ztc_spend"], delta["ztc_gmv"], delta["ztc_roi"]), (50, -20, None))

    def test_date_fallback_is_explicit_and_midnight_resets_deltas(self):
        prev_day = "2026-11-26"
        self.batch(ITEMS, "23:00", [item(payAmt=900)], day=prev_day)
        self.batch(ITEMS, "00:00:10", [item(payAmt=10)])
        self.batch(ITEMS, "01:00", [item(payAmt=40)])
        data = self.hourly("2026-11-25")
        self.assertEqual(data["requested_report_date"], "2026-11-25")
        self.assertEqual(data["report_date"], DAY)
        self.assertEqual(data["available_dates"], [DAY, prev_day])
        self.assertEqual(self.row_at(data, "00:00")["delta"]["pay_amt"], 10)
        self.assertEqual(self.row_at(data, "01:00")["delta"]["pay_amt"], 30)
        self.assertIsNone(data["item_hourly"][0]["prev_snapshot_at"])

    def test_rank_fallback_uses_its_own_previous_observation(self):
        for hm, pay in (("08:00:20", 100), ("09:00:20", 250)):
            observed = ts(hm)
            self.conn.execute("INSERT INTO live_item_batch VALUES (?, ?, ?, ?, ?, ?, ?)",
                              ("shop-id", SHOP, observed, observed, DAY, 1, 1))
            self.conn.execute("INSERT INTO live_item VALUES (?, ?, ?, ?, ?)", ("shop-id", observed, ITEM, "rank", 1))
            self.conn.execute("INSERT INTO live_item_metric VALUES (?, ?, ?, ?, ?, ?)",
                              ("shop-id", observed, ITEM, "payAmt", pay, None))
        self.conn.commit()
        self.batch(ITEMS, "08:01", [item(payAmt=150)])
        data = self.hourly(all_snapshots=True)
        r08 = self.row_at(data, "08:00")
        r09 = self.row_at(data, "09:00")
        self.assertEqual(r08["cumulative"]["pay_amt"], 150)
        self.assertEqual(r09["rank_window"], "08:00:20 → 09:00:20")
        self.assertEqual(r09["delta"]["pay_amt"], 150)

    def test_legacy_late_capture_in_full_mode_stays_on_its_recorded_day(self):
        self.map_plan("plan", ITEM)
        self.batch(ITEMS, "23:59:40", [item(payAmt=300)])
        late = ts("00:00:10", "2026-11-28")
        collector._save_wh_batch(self.conn, SHOP, AD, DAY, late, late, [plan(charge=15)])
        self.batch(AD, "00:01", [plan(charge=5)], day="2026-11-28")
        row = self.row_at(self.hourly(all_snapshots=True), "23:59")
        self.assertEqual(row["source_observations"]["ad"]["observed_at"], late)
        self.assertEqual(row["delta"]["ztc_spend"], 15)
        next_day = self.row_at(self.hourly("2026-11-28"), "00:00")
        self.assertEqual(next_day["delta"]["ztc_spend"], 5)
        self.assertIsNone(next_day["source_observations"]["ad"]["prev_snapshot_at"])

    def test_partial_ad_source_preserves_confirmed_channel_values(self):
        self.map_plan("plan", ITEM)
        collector._save_wh_batch(
            self.conn, SHOP, AD, DAY, ts("10:00"), ts("10:00"), [plan(charge=10, alipayInshopAmt=25)],
            note=f"{JOB_NOTE} [全站实时缺失]",
        )
        result = self.hourly()
        row = self.row_at(result, "10:00")
        self.assertEqual(row["source_availability"]["ad"], "partial")
        self.assertEqual(result["source_availability"]["ad"]["partial_hours"], ["10:00"])
        self.assertIsNone(result["ad_hourly"][0]["cumulative"]["spend"])
        self.assertEqual(row["cumulative"]["ztc_roi"], 2.50)
        self.assertIsNone(row["cumulative"]["site_active"])
        self.assertIsNone(row["cumulative"]["site_spend"])

    def test_identical_observations_do_not_prove_a_delta(self):
        self.map_plan("plan", ITEM)
        self.batch(AD, "08:00", [plan(charge=120)], observed="12:00")
        self.batch(AD, "10:00", [plan(charge=200)], observed="12:00")
        row = self.row_at(self.hourly(), "10:00")
        self.assertEqual(row["source_observations"]["ad"]["prev_logical_slot"], ts("08:00"))
        self.assertEqual(row["ad_span_hours"], 0)
        self.assertEqual(row["cumulative"]["ztc_spend"], 200)
        self.assertIsNone(row["delta"]["ztc_spend"])

    def test_later_mapping_does_not_promote_unallocated_hourly_ad_to_zero(self):
        self.batch(AD, "08:00", [plan(charge=120, alipayInshopAmt=250)])
        self.batch(AD, "10:00", [plan(charge=200, alipayInshopAmt=500)])
        self.batch(ITEMS, "10:00", [item(payAmt=1000)])
        self.batch("alimama.promo_units", "12:00", [
            ("unit", "", {"campaign_id": "plan", "item_id": ITEM}, {}),
        ])
        result = self.hourly()
        row = self.row_at(result, "10:00")
        paid = calculate_paid_metrics(row["delta"])
        self.assertEqual(row["ad_window"], "08:00 → 10:00")
        self.assertIsNone(paid["spend"])
        self.assertIsNone(paid["attributed_gmv"])
        self.assertIsNone(paid["roi"])
        shop_delta = result["ad_hourly"][-1]["delta"]
        self.assertEqual((shop_delta["spend"], shop_delta["attributed_amount"], shop_delta["roi"]), (80, 250, 3.13))

    def test_daily_flow_missing_field_record_and_confirmed_empty(self):
        for day, flow in (
            ("2026-11-24", "missing"), ("2026-11-25", "field"),
            ("2026-11-26", "empty"), (DAY, "row"),
        ):
            collector._save_wh_batch(self.conn, SHOP, "sycm.daily_items", day, "rank", ts("12:00", day), [item(payAmt=100)])
            if flow == "missing":
                continue
            rows = [] if flow == "empty" else [("page", "", {
                "item_id": ITEM, "pageName": "手淘搜索-商品及其他" if flow == "field" else "其他",
            }, {"uv": 0})]
            collector._save_wh_batch(
                self.conn, SHOP, "sycm.daily_item_flow", day, f"day:{day}:{ITEM}", ts("12:00", day),
                rows, status="empty" if not rows else "returned",
            )
        metrics = [r["metrics"] for r in query.get_watched_daily(self.conn, SHOP)["link_daily_board"][0]["rows"]]
        self.assertEqual([(m["search_item_uv"], m["search_item_pay_buyers"]) for m in metrics],
                         [(None, None), (0, None), (0, 0), (None, None)])

    def test_null_fields_do_not_trigger_zero_alerts(self):
        row = {
            "hour": "10:00", "rank_span_hours": 1, "ad_span_hours": 1, "flow_span_hours": 1,
            "delta": {"ztc_spend": 100, "uv": 75, "search_item_uv": 3},
        }
        payload = {"link_hourly_board": [{"item_id": ITEM, "watched": True, "rows": [row]}]}
        alerts = query.compute_hourly_alerts(payload)
        self.assertEqual([a["code"] for a in alerts], ["search_positive"])
        self.assertIn("搜索成交 未知", alerts[0]["detail"])
        row["delta"].update(ztc_dir_orders=0, pay_buyers=0)
        self.assertEqual({a["code"] for a in query.compute_hourly_alerts(payload)},
                         {"search_positive", "high_spend_zero_dir_orders", "low_cvr"})
        row["ad_span_hours"] = 2
        self.assertNotIn("high_spend_zero_dir_orders", [a["code"] for a in query.compute_hourly_alerts(payload)])

    def test_collection_preserves_job_scope_and_each_observation_over_midnight(self):
        self.map_plan("plan", ITEM)
        FixedClock.current = datetime(2026, 11, 27, 23, 0, 2, 123456, tzinfo=CN)
        collector.save_sync_job(self.db_path, {
            "job_id": "qa_window", "name": "QA window", "target_mode": "watched",
            "capabilities": ["sycm.item_overview", "sycm.item_flow", AD],
        })

        def fetch(platform, args, **kwargs):
            if args[1] == "/cc/live/item/sale/overview.json":
                FixedClock.current = datetime(2026, 11, 27, 23, 2, tzinfo=CN)
                return {"code": 0, "data": {"updateTime": "23:01", "data": {"payAmt": 100}}}
            if args[1] == "/flow/v6/live/item/source/v3.json":
                FixedClock.current = datetime(2026, 11, 27, 23, 4, tzinfo=CN)
                return {"code": 0, "data": []}
            if args[0] == "report-realtime":
                FixedClock.current = datetime(2026, 11, 28, 0, 1, tzinfo=CN)
                self.assertEqual(args[2], DAY)
                return {"data": {"count": 1, "list": [{"campaignId": "plan", "charge": 10, "bizCode": "onebpSearch"}]}}
            self.assertIn("onebpSite", args[1])
            FixedClock.current = datetime(2026, 11, 28, 0, 2, tzinfo=CN)
            return {"data": {"count": 0, "list": []}}

        with patch.object(collector, "_call_json_cli", side_effect=fetch) as get_source, patch.object(
            notify, "notify_hourly_sync_result", return_value={"skipped": True},
        ) as send:
            result = collector.run_sync_job(self.db_path, "qa_window", shop=SHOP, delay=0)
        self.assertEqual(result["status"], "ok")
        self.assertEqual(get_source.call_count, 4)
        send.assert_called_once()
        row = self.row_at(self.hourly(), "23:00")
        sources = row["source_observations"]
        self.assertEqual({s["logical_slot"] for s in sources.values()}, {ts("23:00:02.123456")})
        self.assertEqual(sources["rank"]["observed_at"], ts("23:02"))
        self.assertEqual(sources["ad"]["observed_at"], ts("00:01", "2026-11-28"))
        self.assertEqual(row["ad_window"], "00:00 → 11-28 00:01")
        self.assertEqual(row["source_availability"]["flow"], "empty")
        self.assertEqual(row["cumulative"]["search_uv"], 0)
