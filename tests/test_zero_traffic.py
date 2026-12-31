"""Hourly overview checks with the all-device SYCM trend, without network or notifications."""
from datetime import datetime, timedelta
import json
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from miao import collector, notify, query
from miao.config import CN
from miao.schema import ensure_miao_schema


DAY = "2026-12-31"
NOW = datetime(2026, 12, 31, 3, 0, 9, tzinfo=CN)
ITEM = "10001"
OV = "sycm.live_item_overview"
EMPTY = {"code": 0, "data": {"updateTime": "2026-12-31 03:00:09", "data": {}}}
DATES = [int(NOW.replace(hour=h, second=0).timestamp() * 1000) for h in range(4)]


def trend(**overrides):
    today = {"statDate": DATES, **{key: [0] * 4 for key in (
        "itmUv", "itmPv", "payByrCnt", "payAmt", "payItmCnt", "itemCartCnt", "payRate",
    )}, **overrides}
    return {"code": 0, "data": {"updateTime": "2026-12-31 03:00:10",
                                "data": {"today": today, "yesterday": {"itmUv": [10] * 24}}}}


class HourlyZeroTrafficTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "hourly.sqlite3"
        self.conn = sqlite3.connect(self.path)
        self.conn.row_factory = sqlite3.Row
        self.addCleanup(self.conn.close)
        ensure_miao_schema(self.conn)
        with self.conn:
            self.conn.execute("INSERT INTO watched_items(shop,item_id,title,added_at) VALUES(?,?,?,?)",
                              ("QA", ITEM, "白色", DAY))

    def collect(self, responses, *extra, now=NOW):
        collector.save_sync_job(self.path, {
            "job_id": "qa_hour", "name": "QA", "schedule_hourly": True,
            "capabilities": ["sycm.item_overview", *extra],
        })
        with patch.object(collector, "datetime", wraps=datetime) as clock, \
                patch.object(collector, "_call_json_cli", side_effect=responses) as call, \
                patch.object(notify, "notify_hourly_sync_result", return_value={"skipped": True}):
            clock.now.return_value = now
            result = collector.run_sync_job(self.path, "qa_hour", shop="QA", trigger="schedule", delay=0)
        self.assertEqual(call.call_count, len(responses))
        self.calls = [c.args[1] for c in call.call_args_list]
        return result

    def test_verified_zero_is_reported_once_and_next_hour_has_a_baseline(self):
        result = self.collect([EMPTY, trend(), {"code": 0, "data": {"data": []}}],
                              "sycm.item_flow", "sycm.item_trend")
        self.assertEqual(result["status"], "ok")
        self.assertEqual(result["failures"], [])
        self.assertIn("全端分时确认今日零流量", "".join(result["logs"]))
        self.assertEqual(self.calls[1][1], "/cc/live/item/sale/trend.json")
        for param in ("device=0", f"itemId={ITEM}", f"dateRange={DAY}|{DAY}"):
            self.assertIn(param, self.calls[1])
        batch = self.conn.execute("SELECT status,row_count,failed_items_json FROM warehouse_batch WHERE dataset=?",
                                  (OV,)).fetchone()
        self.assertEqual(tuple(batch), ("matched_count", 1, "[]"))
        attrs = self.conn.execute("SELECT attrs FROM warehouse_row WHERE dataset=?", (OV,)).fetchone()[0]
        self.assertEqual(json.loads(attrs)["zero_traffic_source"], "sycm.live_item_trend")
        metrics = dict(self.conn.execute("SELECT metric,value FROM warehouse_metric WHERE dataset=?", (OV,)))
        self.assertEqual(metrics["itmUv"], 0)
        self.assertEqual(metrics["payAmt"], 0)
        self.assertNotIn("payRate", metrics)
        self.assertNotIn("itemCltByrCnt", metrics)
        report = query.get_hourly_live(self.conn, "QA", DAY)
        title, _, body, level = notify.build_hourly_report_message(self.path, result, hourly=report)
        self.assertNotIn("失败", title + body)
        self.assertIn("实付0人", body)
        self.assertIsNone(level)

        normal = {"code": 0, "data": {"data": {"itmUv": 3, "payAmt": 50}}}
        self.assertEqual(self.collect([normal], now=NOW + timedelta(hours=1))["status"], "ok")
        report = query.get_hourly_live(self.conn, "QA", DAY)
        row = next(row for row in report["link_hourly_board"][0]["rows"] if row["hour"] == "04:00")
        self.assertEqual((row["delta"]["uv"], row["delta"]["pay_amt"]), (3, 50))

    def test_empty_wireless_flow_does_not_hide_unverified_or_conflicting_overview(self):
        missing_uv = trend()
        del missing_uv["data"]["data"]["today"]["itmUv"]
        for name, response in {
            "earlier traffic": trend(itmUv=[1, 0, 0, 0]),
            "views": trend(itmPv=[0, 1, 0, 0]),
            "paid": trend(payAmt=[0, 0, 0, 10]),
            "missing": missing_uv,
            "null": trend(itmUv=[0, 0, None, 0]),
            "boolean": trend(itmUv=[0, 0, False, 0]),
            "truncated": trend(itmUv=[0, 0, 0]),
            "previous day": trend(statDate=[stamp - 86400000 for stamp in DATES]),
            "gap": trend(statDate=[DATES[0], DATES[1], DATES[1], DATES[3]]),
            "empty": trend(statDate=[]),
            "rejected": dict(trend(), success=False),
            "failure": {"code": 500, "data": {}},
        }.items():
            with self.subTest(name=name):
                result = self.collect([EMPTY, response, {"code": 0, "data": []}], "sycm.item_flow")
                self.assertEqual(result["status"], "partial")
                self.assertIn("overview:" + ITEM, result["summary"])
                self.assertEqual(result["failures"][0]["category"], "response")
                self.assertIsNone(self.conn.execute("SELECT 1 FROM warehouse_row WHERE dataset=?", (OV,)).fetchone())

    def test_only_successful_explicit_empty_object_is_eligible(self):
        for payload in (None, [], {}, {"code": 0}, {"code": 0, "data": {}}, dict(EMPTY, code=5810),
                        dict(EMPTY, success=False), {"code": 0, "data": {"data": None}},
                        {"code": 0, "data": {"data": []}}):
            with self.subTest(payload=payload):
                self.assertEqual(self.collect([payload])["status"], "error")
        failure = collector.CollectionError("sycm", "login", "/cc/live/item/sale/trend.json", "登录失效")
        result = self.collect([EMPTY, failure])
        self.assertEqual(result["failures"][0]["category"], "login")
        self.assertEqual(result["status"], "error")

    def test_no_reset_after_same_day_activity(self):
        self.collect([{"code": 0, "data": {"data": {"itmUv": 1}}}], now=NOW - timedelta(hours=1))
        result = self.collect([EMPTY])
        self.assertEqual(result["status"], "error")
        self.assertIn("与当日已有数据冲突", result["failures"][0]["detail"])
        self.assertIsNone(collector._zero_traffic_metrics(trend()["data"]["data"]["today"], "2026-12-30", NOW))

    def test_separate_item_failure_still_triggers_partial_alert(self):
        with self.conn:
            self.conn.execute("INSERT INTO watched_items(shop,item_id,title,added_at) VALUES(?,?,?,?)",
                              ("QA", "10002", "另一款", DAY))
        result = self.collect([EMPTY, trend(), {"code": 0, "data": {"data": None}}])
        self.assertEqual(result["status"], "partial")
        self.assertEqual(len(result["failures"]), 1)
        self.assertIn("overview:10002", result["summary"])
        self.assertNotIn("overview:" + ITEM, result["summary"])
        report = query.get_hourly_live(self.conn, "QA", DAY)
        title, _, body, level = notify.build_hourly_report_message(self.path, result, hourly=report)
        self.assertIn("部分失败", title)
        self.assertIn("实付0人", body)
        self.assertEqual(level, "timeSensitive")
