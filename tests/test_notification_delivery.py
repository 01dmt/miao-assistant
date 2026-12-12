import json
import sqlite3
from contextlib import ExitStack
from datetime import datetime, timedelta
from http.server import HTTPServer
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event, Thread
import unittest
from unittest.mock import patch
from urllib.request import Request, urlopen

from miao import collector, notify, query, server
from miao.config import CN
from miao.schema import ensure_miao_schema


SHOP = "隔离店铺"
DAY = "2026-11-26"
ITEM = "000000001"


class InlineThread:
    def __init__(self, *, target, **kwargs):
        self.target = target

    def start(self):
        self.target()


class NotificationDeliveryTests(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.db = Path(self.tmp.name) / "test.sqlite"
        self.now = datetime(2026, 11, 27, 9, 5, tzinfo=CN)
        self.deliveries = []
        self.fetches = []
        self.ad_available = True
        test = self

        class Clock(datetime):
            @classmethod
            def now(cls, tz=None):
                return test.now.astimezone(tz) if tz else test.now.replace(tzinfo=None)

        stack = ExitStack()
        self.addCleanup(stack.close)
        for module in (collector, notify, query, server):
            stack.enter_context(patch.object(module, "datetime", Clock))
        stack.enter_context(patch.object(collector, "_call_json_cli", side_effect=self.fetch))
        stack.enter_context(patch.object(collector.time, "sleep"))
        stack.enter_context(patch.object(notify, "urlopen", side_effect=AssertionError("network is disabled")))
        self.sender = stack.enter_context(patch.object(notify, "_send_instance", side_effect=self.send))

        with sqlite3.connect(self.db) as conn:
            ensure_miao_schema(conn)
            self.watch(conn, SHOP, ITEM)

    def watch(self, conn, shop, item_id):
        conn.execute(
            "INSERT INTO watched_items (shop, item_id, alias, title, enabled, added_at) VALUES (?, ?, ?, ?, 1, ?)",
            (shop, item_id, f"商品-{item_id}", item_id, self.now.isoformat()),
        )

    def configure(self, *instances):
        notify.save_notify_config(self.db, {"enabled": True, "channel_instances": [
            {"id": instance_id, "type": "bark", "scenes": scenes, "config": {"device_key": "synthetic"}}
            for instance_id, scenes in instances
        ]})

    def send(self, instance, title, body, **kwargs):
        self.deliveries.append((self.now, instance["id"], title, body))
        return {"ok": True}

    def fetch(self, platform, args, **kwargs):
        self.fetches.append((self.now, platform, args[0]))
        if args[0] == "item-list":
            return {"data": [{"item": {"itemId": ITEM}, "payAmt": 1000, "itmUv": 100, "payByrCnt": 5}], "recordCount": 1}
        if args[0] == "report-campaign":
            if not self.ad_available and self.now.hour == 9:
                raise RuntimeError("synthetic upstream unavailable")
            return {"data": {"list": [], "count": 0}}
        if args[0] == "api":
            return {"code": 0, "data": [], "recordCount": 0}
        raise AssertionError(args)

    def batch(self, conn, dataset, day, scope, rows, *, shop=SHOP, status="matched_count", observed_at=None):
        collector._save_wh_batch(
            conn, shop, dataset, day, scope, observed_at or self.now.isoformat(), rows, status=status, note="QA",
        )

    def settle(self, conn, day, *, shop=SHOP, items=(ITEM,), spend=None, attribution=None):
        self.batch(conn, "sycm.daily_items", day, "rank", [
            (item, item, {}, {"payAmt": 1000, "itmUv": 100, "payByrCnt": 5}) for item in items
        ], shop=shop)
        ad = [] if spend is None else [("plan1", "计划", {"bizCode": "onebpSearch"}, {
            "charge": spend, "alipayInshopAmt": attribution,
        })]
        self.batch(conn, "alimama.campaigns", day, "15d", ad, shop=shop, status="matched_count" if ad else "empty")
        for item in items:
            self.batch(conn, "sycm.daily_item_flow", day, f"day:{day}:{item}", [], shop=shop, status="empty")

    def historical(self, include_yesterday=False):
        with sqlite3.connect(self.db) as conn:
            for offset in range(1 if include_yesterday else 2, 8):
                self.settle(conn, (self.now.date() - timedelta(days=offset)).isoformat())

    def tick(self, *times):
        class Ticks:
            def __init__(self, test, values):
                self.test = test
                self.values = iter(values)

            def wait(self, _):
                value = next(self.values, None)
                if value is None:
                    return True
                self.test.now = self.test.now.replace(hour=value[0], minute=value[1])
                return False

        with patch.object(server.threading, "Thread", InlineThread):
            server._start_daily_auto_scheduler(self.db, Ticks(self, times))

    def ledger(self):
        with sqlite3.connect(self.db) as conn:
            return conn.execute(
                "SELECT shop, business_date, scene, event_key, instance_id, state, attempts "
                "FROM notification_delivery ORDER BY shop, business_date, scene, event_key, instance_id"
            ).fetchall()

    def test_live_sync_http_keeps_explicit_shop_in_collection_report_and_ledger(self):
        other_shop, other_item = "第二店铺", "000000002"
        self.now = self.now.replace(hour=10, minute=0)
        self.configure(("hourly", ["hourly_report"]))
        collector.save_sync_job(self.db, {
            "job_id": "qa_hourly", "name": "小时采集", "target_mode": "watched",
            "capabilities": ["sycm.item_overview"], "schedule_hourly": True,
        })
        with sqlite3.connect(self.db) as conn:
            self.watch(conn, other_shop, other_item)

        default_shop = collector._infer_shop(self.db)
        shop, item = (other_shop, other_item) if default_shop == SHOP else (SHOP, ITEM)
        with sqlite3.connect(self.db) as conn:
            conn.execute(
                "UPDATE watched_items SET alias = '目标商品' WHERE shop = ? AND item_id = ?", (shop, item),
            )
        fetched = []

        def fetch(platform, args, **kwargs):
            fetched.extend(arg for arg in args if arg.startswith("itemId="))
            return {"code": 0, "data": {"data": {"payAmt": 123}}}

        with HTTPServer(("127.0.0.1", 0), server.make_handler(self.db)) as httpd:
            http_thread = Thread(target=httpd.handle_request, daemon=True)
            http_thread.start()
            request = Request(
                f"http://127.0.0.1:{httpd.server_port}/api/sync/trigger",
                data=json.dumps({"job_id": "qa_hourly", "shop": shop}).encode(),
                headers={"Content-Type": "application/json"},
            )
            with patch.object(server.threading, "Thread", InlineThread), \
                 patch.dict(server._ACTIVE_SYNC, running=False), \
                 patch.object(collector, "_call_json_cli", side_effect=fetch):
                with urlopen(request, timeout=5) as response:
                    self.assertTrue(json.load(response)["accepted"])
            http_thread.join(timeout=5)

        self.assertEqual(fetched, [f"itemId={item}"])
        with sqlite3.connect(self.db) as conn:
            rows = conn.execute(
                "SELECT shop, entity_id FROM warehouse_row WHERE dataset='sycm.live_item_overview'"
            ).fetchall()
        self.assertEqual(rows, [(shop, item)])
        self.assertEqual(len(self.deliveries), 1)
        self.assertIn("「目标商品」", self.deliveries[0][3])
        self.assertEqual(self.ledger(), [
            (shop, self.now.date().isoformat(), "hourly_report", "10:00", "hourly", "sent", 1),
        ])

    def test_precompleted_yesterday_and_restart(self):
        self.configure(("daily", ["daily_summary"]))
        self.historical(include_yesterday=True)
        self.tick((9, 4), (9, 5), (9, 6), (12, 5))
        self.tick((12, 51))
        self.assertEqual(self.fetches, [])
        self.assertEqual([(when.hour, when.minute, title) for when, _, title, _ in self.deliveries],
                         [(9, 5, f"📅 {DAY} 日报总结")])
        self.assertEqual(self.ledger(), [(SHOP, DAY, "daily_summary", "daily", "daily", "sent", 1)])
        self.assertIn("费¥0 · 费比0.0% · ROI —", notify.get_last_notify_result(self.db)["subtitle"])

    def test_complete_at_0905_and_duplicate_external_daily_entry(self):
        self.configure(("daily", ["daily_summary"]))
        self.historical()
        self.tick((9, 5), (12, 5))
        self.assertEqual([operation for _, _, operation in self.fetches], ["item-list", "report-campaign", "api"])
        with patch.object(collector, "run_sync_job", side_effect=AssertionError("daily entry ran hourly collection")):
            self.assertEqual(collector.run_scheduled_jobs(self.db), 0)
        self.assertEqual([when.hour for when, _, _, _ in self.deliveries], [9])

    def test_legacy_external_hourly_trigger_waits_for_daily_slot(self):
        self.configure(("daily", ["daily_summary"]))
        self.historical(include_yesterday=True)
        self.now = self.now.replace(minute=0)

        def advance(seconds):
            self.now += timedelta(seconds=seconds)

        with (patch.object(collector, "run_sync_job", return_value={"status": "ok"}) as hourly,
              patch.object(collector.time, "sleep", side_effect=advance)):
            self.assertEqual(collector.run_scheduled_jobs(self.db), 0)
        hourly.assert_called()
        self.assertEqual([when.minute for when, _, _, _ in self.deliveries], [5])

    def test_partial_0905_retries_1205_and_sends_once(self):
        self.configure(("daily", ["daily_summary"]))
        self.historical()
        self.ad_available = False
        self.tick((9, 5), (9, 6), (12, 5))
        self.assertEqual([when.hour for when, _, _, _ in self.deliveries], [12])
        self.assertEqual([(when.hour, operation) for when, _, operation in self.fetches], [
            (9, "item-list"), (9, "report-campaign"), (9, "api"), (12, "report-campaign"),
        ])

    def test_report_date_and_source_scope_gate_daily_and_external_send(self):
        self.configure(("daily", ["daily_summary"]))
        self.historical(include_yesterday=True)
        with sqlite3.connect(self.db) as conn:
            conn.execute(
                "UPDATE warehouse_batch SET scope = ? WHERE dataset = 'sycm.daily_item_flow' AND report_date = ?",
                (f"day:2026-11-25:{ITEM}", DAY),
            )
            conn.execute(
                "UPDATE warehouse_batch SET status = 'partial', row_count = 1 WHERE dataset = 'alimama.campaigns' AND report_date = ?",
                (DAY,),
            )
        result = notify.notify_daily_ready(self.db, shop=SHOP, report_date=DAY)
        self.assertEqual(result["missing_sources"], ["alimama.campaigns/15d", f"sycm.daily_item_flow/day:{DAY}:{ITEM}"])
        self.assertFalse(self.deliveries)
        with patch.object(collector, "run_sync_job", side_effect=AssertionError("wrong entry")):
            self.assertEqual(collector.run_scheduled_jobs(self.db), 0)
        self.assertEqual([title for _, _, title, _ in self.deliveries], [f"📅 {DAY} 日报总结"])

    def test_daily_sums_all_watched_and_shared_plan_once(self):
        items = tuple(f"{i:09d}" for i in range(1, 9))
        with sqlite3.connect(self.db) as conn:
            for item in items[1:]:
                self.watch(conn, SHOP, item)
            self.settle(conn, "2026-11-25", items=items)
            self.settle(conn, DAY, items=items[1:], spend=80, attribution=250)
            mapped_at = f"{DAY}T08:00:00+08:00"
            self.batch(conn, "alimama.promo_units", DAY, mapped_at, [
                (f"unit{i}", "", {"campaign_id": "plan1", "item_id": item, "bizCode": "onebpSearch"}, {})
                for i, item in enumerate((items[1], items[1], items[2]))
            ], observed_at=mapped_at)
        title, total, body, _ = notify.build_daily_summary_message(self.db, DAY)
        self.assertIn(DAY, title)
        self.assertIn("合计 —", total)  # One watched item's settled data is missing for this date.
        self.assertIn("费¥80 · 费比— · ROI 3.13", total)
        self.assertIn("直通车ROI 3.13", total)
        self.assertIn("直通车ROI —", body)
        self.assertNotIn("直通车ROI 3.13", body)
        self.assertEqual(body.count("▸"), 5)
        self.assertNotIn(f"商品-{items[0]}", body)
        self.assertIn(f"商品-{items[5]}", body)
        self.assertIn("另有 2 款", body)
        self.assertIn("1 款关注商品缺少", body)
        with sqlite3.connect(self.db) as conn:
            conn.execute("UPDATE watched_items SET enabled = 0 WHERE item_id = ?", (items[0],))
        _, total, _, _ = notify.build_daily_summary_message(self.db, DAY)
        self.assertIn("合计 ¥7,000 · 700访 · 35付 · 费¥80 · 费比1.1% · ROI 3.13", total)

    def test_signed_daily_correction_uses_displayed_spend_as_denominator(self):
        with sqlite3.connect(self.db) as conn:
            self.settle(conn, DAY, spend=-80, attribution=-250)
            mapped_at = f"{DAY}T08:00:00+08:00"
            self.batch(conn, "alimama.promo_units", DAY, mapped_at, [
                ("unit", "", {"campaign_id": "plan1", "item_id": ITEM, "bizCode": "onebpSearch"}, {})
            ], observed_at=mapped_at)
        _, total, body, _ = notify.build_daily_summary_message(self.db, DAY)
        self.assertIn("费¥-80 · 费比-8.0% · ROI 3.13", total)
        self.assertIn("付费¥-80", body)

    def test_daily_channel_roi_keeps_known_plan_values_with_an_unknown_channel(self):
        with sqlite3.connect(self.db) as conn:
            self.settle(conn, DAY)
            self.batch(conn, "alimama.campaigns", DAY, "15d", [
                ("search", "直通车", {"bizCode": "onebpSearch"}, {"charge": 100, "alipayInshopAmt": 400}),
                ("crowd", "人群", {"bizCode": "onebpDisplay"}, {"charge": 100}),
            ])
            mapped_at = f"{DAY}T08:00:00+08:00"
            self.batch(conn, "alimama.promo_units", DAY, mapped_at, [
                (key, "", {"campaign_id": key, "item_id": ITEM}, {}) for key in ("search", "crowd")
            ], observed_at=mapped_at)
        _, total, body, _ = notify.build_daily_summary_message(self.db, DAY)
        self.assertIn("ROI — · 直通车ROI 4.00 / 人群ROI —", total)
        self.assertIn("综合ROI — · 直通车ROI 4.00 / 人群ROI —", body)
        self.assertNotIn("全站ROI", body)

    def hourly_data(self, alert=True):
        metrics = {"pay_amt": 1000, "ztc_spend": 80, "ztc_gmv": 250, "pay_buyers": 5}
        return {
            "shop": SHOP,
            "report_date": "2026-11-27",
            "link_hourly_board": [{"item_id": ITEM, "watched": True, "rows": [{
                "hour": "09:00", "span_hours": 2, "ad_window": "07:00 → 09:01",
                "rank_window": "08:00 → 09:03", "delta": metrics, "cumulative": metrics,
            }]}],
            "alerts": [{"hour": "09:00", "item_id": ITEM, "code": "spend_spike",
                        "title": "计划花费突增", "detail": "本小时花费"}] if alert else [],
        }

    def test_hourly_routes_dual_and_single_subscriptions(self):
        self.configure(("dual", ["hourly_report", "hourly_alert"]),
                       ("brief", ["hourly_report"]), ("alert", ["hourly_alert"]))
        with patch.object(query, "get_hourly_live", return_value=self.hourly_data()):
            result = notify.notify_hourly_sync_result(self.db, {"status": "ok"}, trigger="schedule")
            self.assertTrue(result["ok"])
            notify.notify_hourly_sync_result(self.db, {"status": "ok"}, trigger="schedule")
        self.assertCountEqual([(cid, "异动" in title) for _, cid, title, _ in self.deliveries],
                              [("dual", False), ("dual", True), ("brief", False), ("alert", True)])
        bodies = [body for _, cid, _, body in self.deliveries if cid == "dual"]
        self.assertTrue(any("推广 07:00 → 09:01" in body and "单品 08:00 → 09:03" in body and "ROI 3.13" in body
                            for body in bodies))
        self.assertTrue(any("来源 07:00 → 09:01" in body and "本小时" not in body for body in bodies))

    def test_hourly_channels_use_their_own_window_and_keep_zero_distinct_from_unknown(self):
        hourly = self.hourly_data(alert=False)
        row = hourly["link_hourly_board"][0]["rows"][0]
        row.update({
            "ad_window": "07:00 → 09:01 / 08:00 → 09:01",
            "ad_channel_windows": {
                "ztc": {"window": "07:00 → 09:01"},
                "crowd": {"window": "08:00 → 09:01"},
            },
            "delta": {"ztc_spend": 80, "ztc_gmv": 250, "crowd_spend": 100, "crowd_gmv": 0,
                      "site_spend": 0, "site_gmv": 0},
            "cumulative": {"ztc_spend": 100, "ztc_gmv": 400, "crowd_spend": 200,
                           "site_active": None},
        })
        _, _, body, _ = notify.build_hourly_report_message(self.db, hourly=hourly)
        _, increment, product, today = body.splitlines()
        self.assertIn("直通车ROI 3.13（07:00 → 09:01） / 人群ROI 0.00（08:00 → 09:01） / 全站ROI —", increment)
        self.assertIn("单品 08:00 → 09:03", product)
        self.assertIn("ROI — · 费比— · 直通车ROI 4.00 / 人群ROI — / 全站ROI —", today)

    def test_hourly_no_alert_and_partial_failure_routes(self):
        self.configure(("dual", ["hourly_alert", "hourly_report", "sync_failure"]), ("alert", ["hourly_alert"]))
        status = {"status": "ok", "started_at": self.now.isoformat()}
        with patch.object(query, "get_hourly_live", return_value=self.hourly_data(alert=False)):
            notify.notify_hourly_sync_result(self.db, status)
        with patch.object(query, "get_hourly_live", return_value=self.hourly_data()):
            notify.notify_hourly_sync_result(self.db, {**status, "status": "partial", "summary": "部分失败"})
        self.assertEqual([(cid, "部分失败" in title) for _, cid, title, _ in self.deliveries],
                         [("dual", False), ("dual", True)])
        self.assertEqual({row[2] for row in self.ledger()}, {"hourly_report", "sync_failure"})

    def test_alert_only_skips_empty_and_anomalies_from_previous_hour(self):
        self.configure(("alert", ["hourly_alert"]))
        self.now = self.now.replace(hour=10)
        status = {"status": "ok", "started_at": self.now.isoformat()}
        with patch.object(query, "get_hourly_live", return_value=self.hourly_data()):
            result = notify.notify_hourly_sync_result(self.db, status)
        self.assertTrue(result["skipped"])
        self.assertEqual(result["results"], [])
        self.assertEqual(self.deliveries, [])

    def test_failure_retries_only_failed_instance_with_original_payload(self):
        self.configure(("a", ["daily_summary"]), ("b", ["daily_summary"]))
        self.historical(include_yesterday=True)

        def reject_one(instance, title, body, **kwargs):
            self.send(instance, title, body, **kwargs)
            return {"ok": instance["id"] == "a", "error": "synthetic rejection"}

        self.sender.side_effect = reject_one
        result = notify.notify_daily_ready(self.db, shop=SHOP, report_date=DAY)
        self.assertTrue(result["partial"])
        self.assertEqual({row[-3]: row[-2:] for row in self.ledger()}, {"a": ("sent", 1), "b": ("failed", 1)})
        with sqlite3.connect(self.db) as conn:
            conn.execute("UPDATE warehouse_metric SET value=123 WHERE report_date=?", (DAY,))
        self.sender.side_effect = self.send
        result = notify.notify_daily_ready(self.db, shop=SHOP, report_date=DAY)
        self.assertTrue(result["ok"])
        self.assertEqual([instance for _, instance, _, _ in self.deliveries], ["a", "b", "b"])
        self.assertEqual(self.deliveries[1][2:], self.deliveries[2][2:])

    def test_concurrent_claim_and_crashed_sender_are_not_resent(self):
        self.configure(("daily", ["daily_summary"]))
        self.historical(include_yesterday=True)
        entered = Event()
        release = Event()
        errors = []

        def crash_after_send(instance, title, body, **kwargs):
            self.send(instance, title, body, **kwargs)
            entered.set()
            if not release.wait(5):
                raise RuntimeError("sender release timed out")
            raise SystemExit("synthetic stop after remote accepted")

        def run():
            try:
                notify.notify_daily_ready(self.db, shop=SHOP, report_date=DAY)
            except BaseException as exc:
                errors.append(exc)

        self.sender.side_effect = crash_after_send
        worker = Thread(target=run)
        worker.start()
        try:
            self.assertTrue(entered.wait(5))
            result = notify.notify_daily_ready(self.db, shop=SHOP, report_date=DAY)
            self.assertEqual([row["state"] for row in result["results"]], ["sending"])
        finally:
            release.set()
            worker.join(5)
        self.assertFalse(worker.is_alive())
        self.assertEqual(len(errors), 1)
        self.assertIsInstance(errors[0], SystemExit)
        self.sender.side_effect = self.send
        self.now += timedelta(minutes=3)
        result = notify.notify_daily_ready(self.db, shop=SHOP, report_date=DAY)
        self.assertTrue(result["uncertain"])
        self.assertEqual(len(self.deliveries), 1)
        self.assertEqual(self.ledger()[0][-2:], ("uncertain", 1))
        self.assertTrue(notify.get_last_notify_result(self.db)["uncertain"])

    def test_timeout_and_shop_and_day_boundaries(self):
        self.configure(("daily", ["daily_summary"]))
        second_shop = "另一店"
        with sqlite3.connect(self.db) as conn:
            self.watch(conn, second_shop, ITEM)
            self.settle(conn, DAY, shop=second_shop)
            self.settle(conn, DAY)
            self.settle(conn, "2026-11-25")
        self.sender.side_effect = TimeoutError
        first = notify.notify_daily_ready(self.db, shop=SHOP, report_date=DAY)
        self.assertTrue(first["uncertain"])
        self.sender.side_effect = self.send
        notify.notify_daily_ready(self.db, shop=SHOP, report_date=DAY)
        notify.notify_daily_ready(self.db, shop=second_shop, report_date=DAY)
        notify.notify_daily_ready(self.db, shop=SHOP, report_date="2026-11-25")
        self.assertEqual(len(self.deliveries), 2)
        self.assertEqual(len(self.ledger()), 3)

    def test_bark_timer_and_unconfirmed_response_are_uncertain(self):
        with patch.object(notify, "urlopen", side_effect=TimeoutError):
            timed_out = notify.send_bark({"device_key": "simulation"}, "title", "body")
        self.assertTrue(timed_out["uncertain"])

        class MissingReceipt:
            status = 200

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def read(self):
                return b"{}"

        with patch.object(notify, "urlopen", return_value=MissingReceipt()):
            missing = notify.send_bark({"device_key": "simulation"}, "title", "body")
        self.assertFalse(missing["ok"])
        self.assertTrue(missing["uncertain"])


if __name__ == "__main__":
    unittest.main()
