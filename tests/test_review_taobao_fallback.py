"""离线 QA：千牛失败后回退淘宝官网（按本店启用关注商品）的编排与持久化。

全部走本地假 transport / 假官网 scan，不联网、不读真实凭证；样例 ID 与文本均为合成。
"""
from contextlib import contextmanager
from datetime import datetime, timedelta
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer
import json
from pathlib import Path
import sqlite3
import tempfile
import threading
import time
import unittest
from unittest.mock import Mock, patch

from miao import ai, notify, reviews, schema, server
from miao.collection_lock import collection_is_busy
from miao.config import CN
from miao.db import immediate_transaction, read_connection, write_connection


def _envelope(page, rows, total=None):
    return {"ret": ["SUCCESS::调用成功"], "data": {"data": {
        "dataSource": rows, "pagination": {"current": page, "pageSize": 20, "total": len(rows) if total is None else total},
    }}}


def qn_row(feed, item="1001", *, at=None, media=None):
    main = {"feedId": feed, "content": "合成评价", "date": at}
    if media:
        main["mediaList"] = [{"thumbnail": url} for url in media]
    return {
        "itemInfo": {"itemId": item, "title": "合成商品", "link": "https://example.invalid/"},
        "orderInfo": {"mainOrderId": 1234567890123456789, "orderId": "9988"},
        "userInfo": {"userName": "a***b"},
        "rateContent": {"mainRate": main, "appendRate": None},
        "emotionType": {"status": None},
    }


class FakeQianniu:
    """千牛全店取数替身：要么给页面，要么直接抛固定错误码。"""

    def __init__(self):
        self.evidence = reviews.Identity("tenant-a", "chrome-a", "shared-operator")
        self.pages = []
        self.error = None
        self.calls = []
        self.opens = []

    def load(self, pages):
        self.error = None
        self.pages = [reviews.PageReply(_envelope(i, rows), self.evidence, self.evidence, {})
                      for i, rows in enumerate(pages, 1)]
        self.calls.clear()

    def fail(self, code):
        self.error = reviews.ReviewFailure(code)
        self.calls.clear()

    def identity(self):
        return self.evidence

    def page(self, current):
        self.calls.append(current)
        if self.error is not None:
            raise self.error
        return self.pages[current - 1]

    @contextmanager
    def open(self, binding):
        self.opens.append(binding)
        yield self


def taobao_review(feed, item="1001", *, content="官网合成评价", occurred_at="2026-12-15T10:00:00+08:00",
                  media_json="[]", rate_type="main", parent_feed_id=None, emotion_code=None, date_only=False):
    """一条官网 Scan 记录：source 键集合与 _decode_row/_rate 输出一致。"""
    return reviews.Review({
        "item_id": item, "item_title": "合成商品", "order_id": "9988",
        "main_order_id": "1234567890123456789", "buyer_masked": "a***b",
        "feed_id": feed, "rate_type": rate_type, "parent_feed_id": parent_feed_id,
        "emotion_code": emotion_code, "labels_json": "[]", "content": content,
        "media_json": media_json, "occurred_at": occurred_at,
        "append_days": None,
    }, date_only=date_only)


class FakeTaobao:
    """淘宝官网 scan_taobao 替身。"""

    def __init__(self):
        self.calls = []
        self.result = None
        self.error = None
        self.before_return = None

    def __call__(self, item_ids, *, instance_id=None):
        self.calls.append((list(item_ids), instance_id))
        if self.before_return:
            self.before_return()
        if self.error is not None:
            raise self.error
        return self.result

    def load(self, reviews_, *, coverage="complete", anchors=None, scanned_first_page=True, empty_items=()):
        self.error = None
        self.result = reviews.Scan(coverage, anchors or [], list(reviews_), scanned_first_page,
                                   tuple(empty_items))

    def fail(self, code):
        self.error = reviews.ReviewFailure(code)


class TaobaoFallbackTests(unittest.TestCase):
    def setUp(self):
        tmp = self.enterContext(tempfile.TemporaryDirectory())
        self.path = Path(tmp) / "test.sqlite"
        self.now = datetime.now(CN) + timedelta(seconds=5)
        self.qn = FakeQianniu()
        self.tb = FakeTaobao()
        self.error_hook = Mock()
        self.service = reviews.ReviewService(
            self.path, transport_factory=self.qn.open, taobao_factory=self.tb,
            on_sync_failure=self.error_hook, clock=lambda: self.now,
        )
        with write_connection(self.path) as conn:
            schema.ensure_miao_schema(conn)
            conn.executemany("""
                INSERT INTO watched_items(shop, item_id, enabled, added_at) VALUES (?, ?, ?, ?)
            """, [("shop-a", "1001", 1, self.time(hours=-120)),
                  ("shop-a", "1002", 1, self.time(hours=-120)),
                  ("shop-b", "1003", 1, self.time(hours=-120))])
        self.addCleanup(self.wait_idle)

    def time(self, *, hours=0, minutes=0):
        return (self.now + timedelta(hours=hours, minutes=minutes)).isoformat()

    def sql(self, query, params=()):
        with read_connection(self.path, row_factory=sqlite3.Row) as conn:
            return [tuple(row) for row in conn.execute(query, params).fetchall()]

    def wait_idle(self):
        deadline = time.monotonic() + 4
        while collection_is_busy(self.path):
            if time.monotonic() >= deadline:
                self.fail("review worker stayed busy")
            time.sleep(0.01)

    def run_fetch(self, shop="shop-a"):
        run_id = self.service.start(shop)["run_id"]
        self.wait_idle()
        return run_id, reviews.get_config(self.path, shop)

    def bind(self, shop="shop-a", tenant="tenant-a", instance="chrome-a"):
        reviews.bind_shop(self.path, shop=shop, tenant_id=tenant, instance_id=instance)

    def state(self, shop="shop-a"):
        with read_connection(self.path, row_factory=sqlite3.Row) as conn:
            return conn.execute("SELECT * FROM review_sync_state WHERE shop=?", (shop,)).fetchall()

    # ---- 未绑千牛但有关注商品：手动与定时走官网 ----

    def test_unbound_shop_with_watched_items_collects_from_taobao(self):
        cfg = reviews.get_config(self.path, "shop-a")
        self.assertTrue(cfg["taobao_available"])
        self.assertFalse(cfg["bound"])
        self.assertIsNone(cfg["last_source"])
        self.assertIsNone(cfg["fallback_reason"])
        self.tb.load([taobao_review("tb-1")])
        run_id, after = self.run_fetch()
        self.assertEqual(self.tb.calls, [(["1001", "1002"], None)])
        self.assertEqual(self.qn.opens, [])  # 未绑千牛不碰千牛取数桥
        self.assertEqual(after["status"], "ok")
        self.assertEqual(after["coverage"], "complete")
        self.assertEqual(after["last_source"], "taobao")
        self.assertEqual(after["fallback_reason"], "binding_required")
        self.assertIsNone(after["paused_reason"])
        self.assertEqual(self.sql("SELECT feed_id FROM watched_reviews"), [("tb-1",)])
        self.assertEqual(self.error_hook.call_count, 0)

    def test_unbound_shop_without_watched_items_is_still_refused(self):
        cfg = reviews.get_config(self.path, "shop-c")
        self.assertFalse(cfg["taobao_available"])
        with self.assertRaises(reviews.BindingRequired):
            self.service.start("shop-c")
        self.assertEqual(self.sql("SELECT * FROM sync_runs"), [])
        self.assertEqual(self.tb.calls, [])

    def test_scheduler_runs_unbound_shop_with_watched_items(self):
        reviews.set_config(self.path, "shop-a", True)
        self.tb.load([taobao_review("tb-sched")])
        self.service.scheduler_tick(self.now.replace(minute=25))
        self.wait_idle()
        self.assertEqual(len(self.tb.calls), 1)
        self.assertEqual(self.tb.calls[0][0], ["1001", "1002"])
        row = self.state("shop-a")[0]
        self.assertEqual(row["last_source"], "taobao")
        self.assertEqual(self.sql("SELECT feed_id FROM watched_reviews"), [("tb-sched",)])
        # 同一时段不重复调度
        self.service.scheduler_tick(self.now.replace(minute=26))
        self.wait_idle()
        self.assertEqual(len(self.tb.calls), 1)

    def test_scheduler_skips_shop_with_neither_binding_nor_items(self):
        reviews.set_config(self.path, "shop-c", True)
        self.service.scheduler_tick(self.now.replace(minute=25))
        self.wait_idle()
        self.assertEqual(self.tb.calls, [])
        self.assertEqual(self.sql("SELECT * FROM sync_runs"), [])

    # ---- 已绑千牛：登录失效 / 普通取数失败自动回退官网 ----

    def test_login_failure_falls_back_to_taobao_and_does_not_pause(self):
        self.bind()
        self.qn.fail("login")
        self.tb.load([taobao_review("tb-login")])
        run_id, after = self.run_fetch()
        self.assertEqual(after["status"], "ok")
        self.assertEqual(after["last_source"], "taobao")
        self.assertEqual(after["fallback_reason"], "login")
        self.assertIsNone(after["paused_reason"])
        self.assertIsNone(after["last_error"])
        self.assertEqual(self.error_hook.call_count, 0)
        self.assertEqual(self.sql("SELECT feed_id FROM watched_reviews"), [("tb-login",)])
        # 官网只按本店启用的关注商品采集（不传店铺 B 的商品）
        self.assertEqual(self.tb.calls, [(["1001", "1002"], "chrome-a")])

    def test_fetch_failed_falls_back_and_reason_is_recorded(self):
        self.bind()
        self.qn.fail("fetch_failed")
        self.tb.load([taobao_review("tb-fetch")])
        _, after = self.run_fetch()
        self.assertEqual((after["last_source"], after["fallback_reason"]), ("taobao", "fetch_failed"))
        self.assertIsNone(after["paused_reason"])

    def test_bridge_unavailable_falls_back_to_taobao(self):
        self.bind()
        self.qn.fail("bridge_unavailable")
        self.tb.load([taobao_review("tb-bridge")])
        _, after = self.run_fetch()
        self.assertEqual((after["last_source"], after["fallback_reason"]), ("taobao", "bridge_unavailable"))

    def test_risk_failure_is_not_bypassed_by_taobao(self):
        self.bind()
        reviews.set_config(self.path, "shop-a", True)
        self.qn.fail("risk")
        self.tb.load([taobao_review("tb-should-not")])
        _, after = self.run_fetch()
        self.assertEqual(self.tb.calls, [])
        self.assertEqual(after["last_error"], "risk")
        self.assertEqual(self.sql("SELECT feed_id FROM watched_reviews"), [])
        self.assertIsNone(after["last_source"])
        self.assertEqual(after["paused_reason"], "risk")
        self.assertEqual(self.error_hook.call_count, 1)

    def test_identity_failure_is_not_bypassed_by_taobao(self):
        self.bind()
        self.qn.fail("identity_unverified")
        self.tb.load([taobao_review("tb-should-not")])
        _, after = self.run_fetch()
        self.assertEqual(self.tb.calls, [])
        self.assertEqual(after["last_error"], "identity_unverified")
        self.assertEqual(self.sql("SELECT feed_id FROM watched_reviews"), [])
        self.assertIsNone(after["last_source"])
        self.assertIsNone(after["paused_reason"])

    def test_qianniu_success_keeps_qianniu_source_and_clears_fallback(self):
        self.bind()
        self.qn.load([[qn_row("qn-1")]])
        _, after = self.run_fetch()
        self.assertEqual((after["last_source"], after["fallback_reason"]), ("qianniu", None))
        self.assertEqual(self.tb.calls, [])

    def test_taobao_success_clears_old_login_pause_and_scheduler_recovers(self):
        self.bind()
        reviews.set_config(self.path, "shop-a", True)
        self.qn.load([[qn_row("anchor")]])
        self.run_fetch()
        with write_connection(self.path) as conn, immediate_transaction(conn):
            conn.execute("UPDATE review_sync_state SET paused_reason='login', paused_at=? WHERE shop='shop-a'",
                         (self.time(),))
        self.qn.fail("login")
        self.tb.load([taobao_review("tb-recover")])
        self.service.scheduler_tick((self.now + timedelta(hours=2)).replace(minute=25))
        self.wait_idle()
        after = reviews.get_config(self.path, "shop-a")
        self.assertIsNone(after["paused_reason"])
        self.assertEqual(after["last_source"], "taobao")
        self.assertEqual(after["fallback_reason"], "login")
        self.assertEqual(self.tb.calls[0][0], ["1001", "1002"])

    def test_taobao_also_failing_clears_stale_fallback_and_reports_taobao_code(self):
        self.bind()
        self.qn.fail("login")
        self.tb.load([taobao_review("tb-ok")])
        self.run_fetch()
        self.assertEqual(reviews.get_config(self.path, "shop-a")["fallback_reason"], "login")
        self.tb.fail("fetch_failed")
        _, after = self.run_fetch()
        self.assertEqual(after["last_error"], "fetch_failed")
        self.assertIsNone(after["fallback_reason"])
        # last_source 只描述最近一次成功采集
        self.assertEqual(after["last_source"], "taobao")

    # ---- 锚点 / 基线 / 覆盖语义 ----

    def test_taobao_does_not_overwrite_qianniu_anchors_or_baseline(self):
        self.bind()
        self.qn.load([[qn_row("anchor-a")]])
        self.run_fetch()
        anchors_before = self.state("shop-a")[0]["anchors_json"]
        baseline_before = self.state("shop-a")[0]["baseline_at"]
        self.assertIn("anchor-a", anchors_before)
        self.assertIsNotNone(baseline_before)

        self.qn.fail("login")
        self.tb.load([taobao_review("tb-anchor")], anchors=[("1001", "tb-anchor")])
        self.run_fetch()
        row = self.state("shop-a")[0]
        self.assertEqual(row["anchors_json"], anchors_before)
        self.assertEqual(row["baseline_at"], baseline_before)
        self.assertIn("tb-anchor", row["taobao_anchors_json"])
        self.assertIsNotNone(row["taobao_baseline_at"])

    def test_taobao_only_shop_does_not_claim_shopwide_baseline(self):
        self.tb.load([taobao_review("tb-base")])
        _, after = self.run_fetch()
        row = self.state("shop-a")[0]
        self.assertIsNone(row["baseline_at"])
        self.assertIsNotNone(row["taobao_baseline_at"])
        self.assertEqual(after["coverage"], "complete")
        # 千牛全店路径下一次仍按“尚无全店基线”处理：首扫仍按覆盖规则建基线
        self.bind()
        self.qn.load([[qn_row("qn-base")]])
        _, after = self.run_fetch()
        self.assertEqual(after["last_source"], "qianniu")
        self.assertIsNotNone(self.state("shop-a")[0]["baseline_at"])
        self.assertEqual(self.sql("SELECT feed_id FROM watched_reviews ORDER BY feed_id"),
                         [("qn-base",), ("tb-base",)])

    def test_taobao_partial_coverage_with_valid_page_starts_baseline_silently(self):
        old = taobao_review("tb-part", occurred_at=(self.now - timedelta(hours=2)).isoformat(),
                            media_json='[{"thumbnail":"https://example.invalid/i"}]')
        self.tb.load([old], coverage="partial")
        _, after = self.run_fetch()
        self.assertEqual(after["status"], "partial")
        self.assertEqual(after["coverage"], "partial")
        # 首个有效覆盖（scanned_first_page=True）就建官网监控起始时间。
        self.assertIsNotNone(self.state("shop-a")[0]["taobao_baseline_at"])
        # 基线之前的老评价不补发（仍按基线静默）。
        self.assertEqual(self.sql("SELECT COUNT(*) FROM review_alert_events WHERE silent_reason IS NULL")[0][0], 0)
        self.assertEqual(after["last_source"], "taobao")

    def test_taobao_scan_without_any_valid_page_does_not_start_baseline(self):
        self.tb.load([taobao_review("tb-none")], coverage="partial", scanned_first_page=False)
        _, after = self.run_fetch()
        self.assertEqual(after["status"], "partial")
        self.assertIsNone(self.state("shop-a")[0]["taobao_baseline_at"])

    # ---- 跨源去重 / 保留丰富字段 / 不重发 ----

    def test_cross_source_taobao_observation_keeps_rich_fields_and_handled_state(self):
        self.bind()
        self.qn.load([[qn_row("shared-1", media=["https://example.invalid/image"])]])
        self.run_fetch()
        before = self.sql("""SELECT media_json, handled_at, content, review_version, sentiment
                             FROM watched_reviews WHERE feed_id='shared-1'""")[0]
        self.assertNotEqual(before[0], "[]")
        reviews.handle(self.path, "shop-a", "shared-1", "main", True)
        handled_at = self.sql("SELECT handled_at FROM watched_reviews WHERE feed_id='shared-1'")[0][0]

        self.qn.fail("login")
        self.tb.load([taobao_review("shared-1", media_json="[]", content="合成评价")])
        self.run_fetch()
        after = self.sql("""SELECT media_json, handled_at, content, sentiment
                            FROM watched_reviews WHERE feed_id='shared-1'""")
        self.assertEqual(len(after), 1)
        self.assertEqual(after[0][0], before[0])  # 官网空媒体不抹掉千牛实拍
        self.assertEqual(after[0][1], handled_at)  # 处理状态保留
        self.assertEqual(after[0][2], before[2])

    def test_cross_source_short_or_masked_taobao_text_does_not_overwrite_qianniu_content(self):
        self.bind()
        long_text = "合成评价（千牛原文，有更多细节）"
        self.qn.load([[qn_row("shared-3")]])  # qn_row 的 content 固定为 "合成评价"
        self.run_fetch()
        # 先让千牛原文是较长的一条（直接改库模拟千牛长原文）。
        with write_connection(self.path) as conn, immediate_transaction(conn):
            conn.execute("UPDATE watched_reviews SET content=? WHERE feed_id='shared-3'", (long_text,))
        before = self.sql("""SELECT content, review_version, sentiment, alert_reason
                             FROM watched_reviews WHERE feed_id='shared-3'""")[0]

        self.qn.fail("login")
        self.tb.load([taobao_review("shared-3", content="合成评价")])  # 官网更短（可能脱敏）
        self.run_fetch()
        after = self.sql("""SELECT content, review_version, sentiment, alert_reason
                            FROM watched_reviews WHERE feed_id='shared-3'""")[0]
        self.assertEqual(after[0], long_text)  # 官网短/脱敏内容不覆盖千牛原文
        self.assertEqual(after[1:], before[1:])  # 不视为内容变化 → 不重置 sentiment / 不反复触发 AI

    def test_cross_source_does_not_create_duplicate_alert_events(self):
        self.bind()
        self.qn.load([[qn_row("shared-2", media=["https://example.invalid/image"])]])
        self.run_fetch()
        events = self.sql("SELECT COUNT(*) FROM review_alert_events")[0][0]
        self.qn.fail("login")
        self.tb.load([taobao_review("shared-2", media_json="[]", content="合成评价")])
        self.run_fetch()
        self.assertEqual(self.sql("SELECT COUNT(*) FROM review_alert_events")[0][0], events)
        self.assertEqual(self.sql("SELECT COUNT(*) FROM watched_reviews WHERE feed_id='shared-2'")[0][0], 1)

    def test_shop_isolation_between_taobao_shops(self):
        self.tb.load([taobao_review("tb-a")])
        self.run_fetch("shop-a")
        self.assertEqual(self.sql("SELECT DISTINCT shop FROM watched_reviews"), [("shop-a",)])
        self.tb.calls.clear()
        self.tb.load([taobao_review("tb-b", item="1003")])
        self.run_fetch("shop-b")
        self.assertEqual(self.tb.calls[0][0], ["1003"])
        self.assertEqual(self.sql("SELECT shop, feed_id FROM watched_reviews ORDER BY feed_id"),
                         [("shop-a", "tb-a"), ("shop-b", "tb-b")])

    def test_config_generation_change_aborts_taobao_commit(self):
        self.tb.before_return = lambda: reviews.set_config(self.path, "shop-a", True)
        self.tb.load([taobao_review("tb-race")])
        _, after = self.run_fetch()
        self.assertEqual(after["last_error"], "config_changed")
        self.assertEqual(self.sql("SELECT * FROM watched_reviews"), [])
        self.assertIsNone(after["last_source"])

    def test_custom_transport_factory_without_taobao_factory_keeps_old_behavior(self):
        """自定义 transport_factory 的既有测试不启用官网路径，不会意外联网。"""
        self.bind()
        service = reviews.ReviewService(self.path, transport_factory=self.qn.open, clock=lambda: self.now)
        self.assertIsNone(service._taobao_scanner())
        self.qn.fail("login")
        run_id = service.start("shop-a")["run_id"]
        self.wait_idle()
        after = reviews.get_config(self.path, "shop-a")
        self.assertEqual(after["paused_reason"], "login")
        self.assertEqual(after["last_error"], "login")
        self.assertIsNone(after["last_source"])

    # ---- HTTP 视图 ----

    def start_http(self, service=None):
        http = ThreadingHTTPServer(
            ("127.0.0.1", 0), server.make_handler(self.path, review_service=service or self.service),
        )
        worker = threading.Thread(target=http.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True)
        worker.start()
        self.addCleanup(http.server_close)
        self.addCleanup(worker.join, 2)
        self.addCleanup(http.shutdown)

        def request(path, body=None):
            conn = HTTPConnection("127.0.0.1", http.server_port, timeout=3)
            try:
                if body is not None:
                    conn.request("POST", path, body=json.dumps(body), headers={"Content-Type": "application/json"})
                else:
                    conn.request("GET", path)
                response = conn.getresponse()
                return response.status, json.load(response)
            finally:
                conn.close()
        return request

    def test_http_sync_and_config_expose_source_fields(self):
        http = self.start_http()
        cfg = http("/api/reviews/config?shop=shop-a")[1]
        self.assertTrue(cfg["taobao_available"])
        self.assertIsNone(cfg["last_source"])
        self.assertIsNone(cfg["fallback_reason"])
        self.tb.load([taobao_review("tb-http")])
        status, accepted = http("/api/reviews/fetch", {"shop": "shop-a"})
        self.assertEqual(status, 202)
        self.wait_idle()
        listing = http("/api/reviews?shop=shop-a")[1]
        self.assertEqual(listing["sync"]["last_source"], "taobao")
        self.assertEqual(listing["sync"]["fallback_reason"], "binding_required")
        self.assertTrue(listing["sync"]["taobao_available"])
        cfg = http("/api/reviews/config?shop=shop-a")[1]
        self.assertEqual(cfg["last_source"], "taobao")
        self.assertEqual(cfg["fallback_reason"], "binding_required")
        # 无关注商品且未绑定：仍同步 409，并明确 taobao_available=false
        status, payload = http("/api/reviews/fetch", {"shop": "shop-c"})
        self.assertEqual(status, 409)
        self.assertEqual(payload["code"], "binding_required")
        self.assertEqual(payload["shop"], "shop-c")
        self.assertIs(payload["taobao_available"], False)
        self.assertIsInstance(payload["error"], str)
        self.assertFalse(http("/api/reviews/config?shop=shop-c")[1]["taobao_available"])

    def test_http_unbound_shop_has_optional_binding_banner_state(self):
        http = self.start_http()
        listing = http("/api/reviews?shop=shop-a")[1]
        self.assertFalse(listing["sync"]["bound"])
        self.assertTrue(listing["sync"]["taobao_available"])

    # ---- 复核修复的回归 ----

    def test_outage_context_reports_actual_source_and_fallback_attempt(self):
        self.bind()
        reviews.set_config(self.path, "shop-a", True)
        self.qn.fail("login")
        self.tb.fail("login")
        run_id, after = self.run_fetch()
        self.assertEqual(after["last_error"], "login")
        reason = self.error_hook.call_args.args[3]
        self.assertEqual(reason, "login")  # 仍与固定码字符串相等
        self.assertEqual((reason.source, reason.fallback_attempted, reason.fallback_reason),
                         ("taobao", True, "login"))

    def test_outage_context_qianniu_only_failure_has_no_fallback_attempt(self):
        self.bind()
        reviews.set_config(self.path, "shop-a", True)
        self.qn.fail("risk")
        _, after = self.run_fetch()
        self.assertEqual(after["last_error"], "risk")
        reason = self.error_hook.call_args.args[3]
        self.assertEqual((reason.source, reason.fallback_attempted, reason.fallback_reason),
                         ("qianniu", False, None))

    def test_outage_context_taobao_only_shop_is_not_a_fallback(self):
        # 未绑千牛的店直接走官网：失败来源是官网，但并没有“千牛失败後回退”。
        reviews.set_config(self.path, "shop-a", True)
        self.tb.fail("login")
        _, after = self.run_fetch()
        self.assertEqual(after["last_error"], "login")
        reason = self.error_hook.call_args.args[3]
        self.assertEqual((reason.source, reason.fallback_attempted), ("taobao", False))

    def test_risk_upgrades_old_login_pause_and_stops_scheduler_retry(self):
        self.bind()
        reviews.set_config(self.path, "shop-a", True)
        with write_connection(self.path) as conn, immediate_transaction(conn):
            conn.execute("UPDATE review_sync_state SET paused_reason='login', paused_at=? WHERE shop='shop-a'",
                         (self.time(hours=-1),))
        self.qn.fail("risk")
        run_id, after = self.run_fetch()
        self.assertEqual(after["paused_reason"], "risk")
        self.error_hook.assert_called_once_with(self.path, "shop-a", run_id, "risk")
        self.assertNotEqual(self.state("shop-a")[0]["paused_at"], self.time(hours=-1))
        runs = self.sql("SELECT COUNT(*) FROM sync_runs")[0][0]
        self.service.scheduler_tick(self.now.replace(minute=25))
        self.wait_idle()
        # 升级为 risk 后定时不再自动重试。
        self.assertEqual(self.sql("SELECT COUNT(*) FROM sync_runs")[0][0], runs)
        self.assertEqual(self.tb.calls, [])

    def test_qianniu_first_page_invalid_falls_back_to_taobao(self):
        self.bind()
        good = self.qn.evidence
        self.qn.error = None
        self.qn.pages = [reviews.PageReply({"ret": ["FAIL_SYS_UNKNOWN::synthetic"]}, good, good, {})]
        self.tb.load([taobao_review("tb-after-invalid")])
        _, after = self.run_fetch()
        self.assertEqual(after["status"], "ok")
        self.assertEqual(after["last_source"], "taobao")
        self.assertEqual(after["fallback_reason"], "fetch_failed")
        self.assertIsNone(after["paused_reason"])
        self.assertEqual(self.sql("SELECT feed_id FROM watched_reviews"), [("tb-after-invalid",)])

    def test_binding_appearing_during_taobao_scan_aborts_commit(self):
        def add_binding():
            with write_connection(self.path) as conn:
                conn.execute(
                    "INSERT INTO review_shop_bindings (shop, tenant_id, instance_id) "
                    "VALUES ('shop-a', 'tenant-a', 'chrome-a')")

        self.tb.before_return = add_binding
        self.tb.load([taobao_review("tb-race-bind")])
        _, after = self.run_fetch()
        self.assertEqual(after["last_error"], "binding_changed")
        self.assertEqual(self.sql("SELECT * FROM watched_reviews"), [])
        self.assertIsNone(after["last_source"])

    def test_target_set_change_during_taobao_scan_aborts_commit(self):
        def add_item():
            with write_connection(self.path) as conn:
                conn.execute("INSERT INTO watched_items(shop, item_id, enabled, added_at) VALUES "
                             "('shop-a', '1003', 1, ?)", (self.time(hours=-1),))

        self.tb.before_return = add_item
        self.tb.load([taobao_review("tb-race-target")])
        _, after = self.run_fetch()
        self.assertEqual(after["last_error"], "config_changed")
        self.assertEqual(self.sql("SELECT * FROM watched_reviews"), [])

    def test_collect_calls_taobao_factory_with_keyword_instance_id(self):
        seen = []

        def factory(item_ids, *, instance_id=None):
            seen.append((list(item_ids), instance_id))
            return reviews.Scan("complete", [], [taobao_review("tb-kw")], True)

        service = reviews.ReviewService(self.path, transport_factory=self.qn.open,
                                        taobao_factory=factory, clock=lambda: self.now)
        self.bind()
        self.qn.fail("login")
        service.start("shop-a")
        self.wait_idle()
        self.assertEqual(seen, [(["1001", "1002"], "chrome-a")])
        self.assertEqual(self.sql("SELECT feed_id FROM watched_reviews"), [("tb-kw",)])


class TaobaoRotationTests(unittest.TestCase):
    """官网单次 30 商品上限：服务层按游标轮转分批，避免持续 partial 建不起基线 / 超额商品永远采不到。"""

    def setUp(self):
        tmp = self.enterContext(tempfile.TemporaryDirectory())
        self.path = Path(tmp) / "rotation.sqlite"
        self.now = datetime.now(CN) + timedelta(seconds=5)
        self.tb = FakeTaobao()
        self.service = reviews.ReviewService(self.path, taobao_factory=self.tb, clock=lambda: self.now)
        with write_connection(self.path) as conn:
            schema.ensure_miao_schema(conn)
            conn.executemany(
                "INSERT INTO watched_items(shop, item_id, enabled, added_at) VALUES ('shop-a', ?, 1, ?)",
                [(str(100000 + i), (self.now - timedelta(hours=120)).isoformat()) for i in range(35)])
        reviews.set_config(self.path, "shop-a", True)
        self.addCleanup(self.wait_idle)

    def wait_idle(self):
        deadline = time.monotonic() + 4
        while collection_is_busy(self.path):
            if time.monotonic() >= deadline:
                self.fail("review worker stayed busy")
            time.sleep(0.01)

    def fetch(self):
        self.service.start("shop-a")
        self.wait_idle()
        return reviews.get_config(self.path, "shop-a")

    def sql(self, query, params=()):
        with read_connection(self.path, row_factory=sqlite3.Row) as conn:
            return conn.execute(query, params).fetchall()

    def test_rotation_scans_every_item_and_starts_baseline_on_first_valid_coverage(self):
        old = taobao_review("tb-old", item="100000", media_json='[{"thumbnail":"https://example.invalid/i"}]',
                            occurred_at=(self.now - timedelta(hours=5)).isoformat())
        self.tb.load([old], coverage="complete")
        first = self.fetch()
        batch1 = self.tb.calls[0][0]
        self.assertEqual(len(batch1), 30)
        self.assertEqual(batch1[0], "100000")
        self.assertEqual(self.sql("SELECT taobao_cursor FROM review_sync_state")[0][0], 30)
        # 只覆盖一批 → 不能谎称 complete；但首个有效覆盖已建立官网监控起始时间
        self.assertEqual(first["coverage"], "partial")
        self.assertIsNotNone(self.sql("SELECT taobao_baseline_at FROM review_sync_state")[0][0])
        self.assertEqual(self.sql("SELECT COUNT(*) FROM review_alert_events WHERE silent_reason IS NULL")[0][0], 0)

        self.tb.load([taobao_review("tb-new", item="100034", media_json='[{"thumbnail":"https://example.invalid/i"}]',
                                    occurred_at=self.now.isoformat())], coverage="complete")
        second = self.fetch()
        batch2 = self.tb.calls[1][0]
        self.assertEqual(len(batch2), 30)
        self.assertIn("100034", batch2)
        self.assertIn("100030", batch2)
        self.assertEqual(set(batch1) | set(batch2), {str(100000 + i) for i in range(35)})
        self.assertEqual(second["coverage"], "partial")
        # 轮转之后：新的评价能正常告警（不再是 perpetual before_baseline）
        self.assertEqual([row[0] for row in self.sql(
            "SELECT feed_id FROM review_alert_events WHERE silent_reason IS NULL")], ["tb-new"])
        # 基线之前的老评仍不补发
        self.assertIsNone(self.sql(
            "SELECT notify_eligible_at FROM watched_reviews WHERE feed_id='tb-old'")[0][0])

    def test_cursor_wraps_and_resets_with_config_toggle(self):
        self.tb.load([taobao_review("tb-x")], coverage="complete")
        for _ in range(4):
            self.fetch()
        self.assertEqual(self.sql("SELECT taobao_cursor FROM review_sync_state")[0][0], (4 * 30) % 35)
        self.assertEqual(len(self.tb.calls), 4)
        cfg = reviews.get_config(self.path, "shop-a")
        # 轮转进度独立表达：总量、单次上限、当前游标与是否在轮转。
        self.assertTrue(cfg["taobao_rotation"]["rotating"])
        self.assertEqual((cfg["taobao_rotation"]["total"], cfg["taobao_rotation"]["limit"],
                          cfg["taobao_rotation"]["cursor"]), (35, 30, (4 * 30) % 35))
        reviews.set_config(self.path, "shop-a", False)
        reviews.set_config(self.path, "shop-a", True)
        self.assertEqual(self.sql("SELECT taobao_cursor FROM review_sync_state")[0][0], 0)


class TaobaoGapTests(unittest.TestCase):
    """官网锚点读取：首页锚点与上次成功观测完全不重叠（≥20 新增 / 换页断档）→ coverage_gap。"""

    def setUp(self):
        tmp = self.enterContext(tempfile.TemporaryDirectory())
        self.path = Path(tmp) / "gap.sqlite"
        self.now = datetime.now(CN) + timedelta(seconds=5)
        self.tb = FakeTaobao()
        self.service = reviews.ReviewService(self.path, taobao_factory=self.tb, clock=lambda: self.now)
        with write_connection(self.path) as conn:
            schema.ensure_miao_schema(conn)
            conn.execute("INSERT INTO watched_items(shop, item_id, enabled, added_at) VALUES ('shop-a', '1001', 1, ?)",
                         ((self.now - timedelta(hours=120)).isoformat(),))
        reviews.set_config(self.path, "shop-a", True)
        self.addCleanup(self.wait_idle)

    def wait_idle(self):
        deadline = time.monotonic() + 4
        while collection_is_busy(self.path):
            if time.monotonic() >= deadline:
                self.fail("review worker stayed busy")
            time.sleep(0.01)

    def fetch(self):
        self.service.start("shop-a")
        self.wait_idle()
        return reviews.get_config(self.path, "shop-a")

    def test_gap_when_homepage_anchors_do_not_overlap_previous_observation(self):
        self.tb.load([taobao_review("tb-old", occurred_at=(self.now - timedelta(hours=5)).isoformat())],
                     anchors=[("1001", "tb-old")])
        self.fetch()
        # 下次首页锚点完全不同（首页 20 条全部换新 / 换页断档）→ coverage_gap，不是接上。
        self.now += timedelta(minutes=5)
        self.tb.load([taobao_review("tb-fresh", occurred_at=self.now.isoformat())],
                     anchors=[("1001", "tb-fresh")])
        after = self.fetch()
        self.assertEqual(after["coverage"], "coverage_gap")
        self.assertIsNotNone(after["coverage_gap"])
        # 有重叠（首页仍看得到旧锚点）就不算断档。
        self.now += timedelta(minutes=5)
        self.tb.load([taobao_review("tb-fresh", occurred_at=self.now.isoformat())],
                     anchors=[("1001", "tb-fresh")])
        self.assertEqual(self.fetch()["coverage"], "complete")


class TaobaoBaselineSilenceTests(unittest.TestCase):
    """官网基线/增量：首扫静默建基线，新出现的带图评价才产生提醒（不重发）。"""

    def setUp(self):
        tmp = self.enterContext(tempfile.TemporaryDirectory())
        self.path = Path(tmp) / "baseline.sqlite"
        self.now = datetime.now(CN) + timedelta(seconds=5)
        self.tb = FakeTaobao()
        self.service = reviews.ReviewService(self.path, taobao_factory=self.tb, clock=lambda: self.now)
        with write_connection(self.path) as conn:
            schema.ensure_miao_schema(conn)
            conn.execute("INSERT INTO watched_items(shop, item_id, enabled, added_at) VALUES ('shop-a', '1001', 1, ?)",
                         ((self.now - timedelta(hours=120)).isoformat(),))
        reviews.set_config(self.path, "shop-a", True)
        self.addCleanup(self.wait_idle)

    def wait_idle(self):
        deadline = time.monotonic() + 4
        while collection_is_busy(self.path):
            if time.monotonic() >= deadline:
                self.fail("review worker stayed busy")
            time.sleep(0.01)

    def fetch(self):
        self.service.start("shop-a")
        self.wait_idle()

    def sql(self, query, params=()):
        with read_connection(self.path) as conn:
            return conn.execute(query, params).fetchall()

    def test_first_taobao_baseline_is_silent_then_new_media_review_alerts_once(self):
        self.tb.load([taobao_review("old", media_json='[{"thumbnail":"https://example.invalid/i"}]',
                                    occurred_at=(self.now - timedelta(hours=3)).isoformat())])
        self.fetch()
        self.assertEqual(self.sql("SELECT COUNT(*) FROM review_alert_events")[0][0], 1)
        self.assertEqual(self.sql("SELECT silent_reason FROM review_alert_events")[0][0], "baseline")
        self.assertEqual(self.sql("SELECT COUNT(*) FROM review_alert_events WHERE silent_reason IS NULL")[0][0], 0)

        self.now += timedelta(minutes=5)
        self.tb.load([taobao_review("new", media_json='[{"thumbnail":"https://example.invalid/i"}]',
                                    occurred_at=self.now.isoformat())])
        self.fetch()
        self.assertEqual(self.sql("SELECT feed_id, silent_reason FROM review_alert_events WHERE silent_reason IS NULL"),
                         [("new", None)])
        self.fetch()  # 重复采集同一批：不重发
        self.assertEqual(self.sql("SELECT COUNT(*) FROM review_alert_events WHERE silent_reason IS NULL")[0][0], 1)


class TaobaoSameDayDateOnlyTests(unittest.TestCase):
    """官网 feedbackDate 只有年月日（当天零点）：同日的 date-only 新主评在能证明是本次新增时
    按发现时间（now）判断通知；首次、历史、无法证实时保持静默。不改真实评价日期。"""

    def setUp(self):
        tmp = self.enterContext(tempfile.TemporaryDirectory())
        self.path = Path(tmp) / "same-day.sqlite"
        self.now = datetime.now(CN) + timedelta(seconds=5)
        self.tb = FakeTaobao()
        self.service = reviews.ReviewService(self.path, taobao_factory=self.tb, clock=lambda: self.now)
        with write_connection(self.path) as conn:
            schema.ensure_miao_schema(conn)
            conn.execute("INSERT INTO watched_items(shop, item_id, enabled, added_at) VALUES ('shop-a', '1001', 1, ?)",
                         ((self.now - timedelta(hours=120)).isoformat(),))
        reviews.set_config(self.path, "shop-a", True)
        self.addCleanup(self.wait_idle)

    def wait_idle(self):
        deadline = time.monotonic() + 4
        while collection_is_busy(self.path):
            if time.monotonic() >= deadline:
                self.fail("review worker stayed busy")
            time.sleep(0.01)

    def fetch(self):
        self.service.start("shop-a")
        self.wait_idle()

    def sql(self, query, params=()):
        with read_connection(self.path) as conn:
            return conn.execute(query, params).fetchall()

    def midnight(self, days=0):
        day = (self.now.astimezone(CN).replace(hour=0, minute=0, second=0, microsecond=0)
               + timedelta(days=days))
        return reviews._stamp(day)

    def image(self):
        return '[{"thumbnail":"https://example.invalid/i"}]'

    def first_observation(self, anchor="old1"):
        self.tb.load([taobao_review("old1", media_json=self.image(),
                                    occurred_at=(self.now - timedelta(hours=3)).isoformat())],
                     anchors=[("1001", anchor)])
        self.fetch()
        self.assertEqual(self.sql("SELECT COUNT(*) FROM review_alert_events WHERE silent_reason IS NULL")[0][0], 0)

    def test_same_day_date_only_new_main_review_notifies_by_discovery_time(self):
        self.first_observation()
        self.now += timedelta(minutes=5)
        today = self.midnight()
        self.tb.load([taobao_review("new", date_only=True, occurred_at=today, media_json=self.image()),
                      taobao_review("old1", media_json=self.image(),
                                    occurred_at=(self.now - timedelta(hours=3)).isoformat())],
                     anchors=[("1001", "new"), ("1001", "old1")])
        self.fetch()
        self.assertEqual(self.sql("SELECT feed_id, silent_reason FROM review_alert_events WHERE silent_reason IS NULL"),
                         [("new", None)])
        # 不改真实评价日期：仍是当天零点
        row = self.sql("SELECT occurred_at, notify_eligible_at FROM watched_reviews WHERE feed_id='new'")[0]
        self.assertEqual(row[0], today)
        self.assertEqual(row[1], reviews._stamp(self.now))

    def test_first_observation_with_date_only_review_stays_silent(self):
        # 首次观测没有旧锚点可证明“新增”：即使带图也按基线静默。
        self.tb.load([taobao_review("new", date_only=True, occurred_at=self.midnight(),
                                    media_json=self.image())],
                     anchors=[("1001", "new")])
        self.fetch()
        self.assertEqual(self.sql("SELECT COUNT(*) FROM review_alert_events WHERE silent_reason IS NULL")[0][0], 0)

    def test_no_anchor_overlap_stays_silent(self):
        self.first_observation(anchor="old1")
        self.now += timedelta(minutes=5)
        self.tb.load([taobao_review("new", date_only=True, occurred_at=self.midnight(),
                                    media_json=self.image())],
                     anchors=[("1001", "new")])  # 与旧锚点没有重叠：无法证明连续
        self.fetch()
        self.assertEqual(self.sql("SELECT COUNT(*) FROM review_alert_events WHERE silent_reason IS NULL")[0][0], 0)

    def test_historical_date_only_review_stays_silent(self):
        self.first_observation()
        self.now += timedelta(minutes=5)
        self.tb.load([taobao_review("yesterday", date_only=True, occurred_at=self.midnight(-1),
                                    media_json=self.image()),
                      taobao_review("old1", media_json=self.image(),
                                    occurred_at=(self.now - timedelta(hours=3)).isoformat())],
                     anchors=[("1001", "yesterday"), ("1001", "old1")])
        self.fetch()
        self.assertEqual(self.sql("SELECT COUNT(*) FROM review_alert_events WHERE silent_reason IS NULL")[0][0], 0)

    def test_date_only_new_review_after_old_anchor_stays_silent(self):
        self.first_observation()
        self.now += timedelta(minutes=5)
        self.tb.load([taobao_review("old1", media_json=self.image(),
                                    occurred_at=(self.now - timedelta(hours=3)).isoformat()),
                      taobao_review("new", date_only=True, occurred_at=self.midnight(),
                                    media_json=self.image())],
                     anchors=[("1001", "old1"), ("1001", "new")])  # 新主评排在旧锚点之后：无法证明更新
        self.fetch()
        self.assertEqual(self.sql("SELECT COUNT(*) FROM review_alert_events WHERE silent_reason IS NULL")[0][0], 0)

    def test_previous_observation_before_enable_stays_silent(self):
        self.first_observation()
        # 上次观测时间早于启用时间（例如旧数据）：无法证明是启用后的新增。
        with write_connection(self.path) as conn, immediate_transaction(conn):
            state = conn.execute("SELECT taobao_anchors_json FROM review_sync_state WHERE shop='shop-a'").fetchone()
            anchors = json.loads(state[0])
            anchors["1001"]["seen_at"] = reviews._stamp(self.now - timedelta(hours=10))
            conn.execute("UPDATE review_sync_state SET taobao_anchors_json=? WHERE shop='shop-a'",
                         (json.dumps(anchors),))
        self.now += timedelta(minutes=5)
        self.tb.load([taobao_review("new", date_only=True, occurred_at=self.midnight(),
                                    media_json=self.image()),
                      taobao_review("old1", media_json=self.image(),
                                    occurred_at=(self.now - timedelta(hours=3)).isoformat())],
                     anchors=[("1001", "new"), ("1001", "old1")])
        self.fetch()
        self.assertEqual(self.sql("SELECT COUNT(*) FROM review_alert_events WHERE silent_reason IS NULL")[0][0], 0)

    def test_date_only_does_not_overwrite_precise_qianniu_time(self):
        # 千牛已有精确时间的同一条评价：官网 date-only（当天零点）不能覆盖。
        precise = "2026-12-15T10:23:45+08:00"
        with write_connection(self.path) as conn, immediate_transaction(conn):
            conn.execute("""
                INSERT INTO watched_reviews(shop, feed_id, rate_type, item_id, labels_json, media_json, content,
                    occurred_at, first_seen_at, last_seen_at, sort_at, sentiment)
                VALUES ('shop-a', 'both', 'main', '1001', '[]', ?, '原有正文', ?, ?, ?, ?, 'pending')
            """, (self.image(), precise, precise, precise, precise))
        self.tb.load([taobao_review("both", date_only=True, occurred_at=self.midnight(),
                                    media_json=self.image(), content="原有正文")],
                     anchors=[("1001", "both")])
        self.fetch()
        self.assertEqual(self.sql("SELECT occurred_at FROM watched_reviews WHERE feed_id='both'")[0][0], precise)

    def test_rotation_keeps_unscanned_item_anchors_and_seen_time(self):
        with write_connection(self.path) as conn:
            conn.execute("INSERT INTO watched_items(shop, item_id, enabled, added_at) VALUES ('shop-a', '1002', 1, ?)",
                         ((self.now - timedelta(hours=120)).isoformat(),))
        self.tb.load([taobao_review("old1", media_json=self.image(),
                                    occurred_at=(self.now - timedelta(hours=3)).isoformat()),
                      taobao_review("old2", item="1002", media_json=self.image(),
                                    occurred_at=(self.now - timedelta(hours=3)).isoformat())],
                     anchors=[("1001", "old1"), ("1002", "old2")])
        self.fetch()
        before = json.loads(self.sql("SELECT taobao_anchors_json FROM review_sync_state")[0][0])
        self.assertEqual(set(before), {"1001", "1002"})
        # 第二次只扫到 1001（轮转 / 1002 失败）：1002 的锚点与观测时间必须保留。
        self.now += timedelta(minutes=5)
        with patch.object(reviews, "_taobao_scan_limit", return_value=1):
            self.tb.load([taobao_review("old1", media_json=self.image(),
                                        occurred_at=(self.now - timedelta(hours=3)).isoformat())],
                         anchors=[("1001", "old1")])
            self.fetch()
        after = json.loads(self.sql("SELECT taobao_anchors_json FROM review_sync_state")[0][0])
        self.assertEqual(after["1002"], before["1002"])
        self.assertGreater(after["1001"]["seen_at"], before["1001"]["seen_at"])


class TaobaoErrorSourceTests(unittest.TestCase):
    """last_error_source：失败时按实际失败来源（千牛 / 官网）记录，成功清空。"""

    def setup_service(self):
        tmp = self.enterContext(tempfile.TemporaryDirectory())
        self.path = Path(tmp) / "err.sqlite"
        self.now = datetime.now(CN) + timedelta(seconds=5)
        self.qn = FakeQianniu()
        self.tb = FakeTaobao()
        self.service = reviews.ReviewService(self.path, transport_factory=self.qn.open,
                                             taobao_factory=self.tb, clock=lambda: self.now)
        with write_connection(self.path) as conn:
            schema.ensure_miao_schema(conn)
            conn.execute("INSERT INTO watched_items(shop, item_id, enabled, added_at) VALUES ('shop-a', '1001', 1, ?)",
                         ((self.now - timedelta(hours=120)).isoformat(),))
        self.bind()

    def bind(self):
        reviews.bind_shop(self.path, shop="shop-a", tenant_id="tenant-a", instance_id="chrome-a")

    def fetch(self):
        self.service.start("shop-a")
        deadline = time.monotonic() + 4
        while collection_is_busy(self.path):
            if time.monotonic() >= deadline:
                self.fail("review worker stayed busy")
            time.sleep(0.01)

    def test_error_source_tracks_actual_path_and_clears_on_success(self):
        self.setup_service()
        reviews.set_config(self.path, "shop-a", True)
        after = reviews.get_config(self.path, "shop-a")
        self.assertIsNone(after["last_error_source"])
        # 千牛失败 → 官网也失败：来源是淘宝官网
        self.qn.fail("login")
        self.tb.fail("login")
        self.fetch()
        after = reviews.get_config(self.path, "shop-a")
        self.assertEqual(after["last_error"], "login")
        self.assertEqual(after["last_error_source"], "taobao")
        # 千牛风控（不回退）→ 来源是千牛
        self.qn.error = None
        self.qn.fail("risk")
        self.fetch()
        after = reviews.get_config(self.path, "shop-a")
        self.assertEqual(after["last_error"], "risk")
        self.assertEqual(after["last_error_source"], "qianniu")
        # 成功清空
        self.qn.error = None
        self.tb.error = None
        self.qn.load([[qn_row("qn-good")]])
        self.fetch()
        after = reviews.get_config(self.path, "shop-a")
        self.assertIsNone(after["last_error"])
        self.assertIsNone(after["last_error_source"])


class TaobaoRecoveryPromotionTests(unittest.TestCase):
    """P1-1：官网先静默入库（date-only 证据不足），千牛恢复给出精确时间后单向提升为待投递；
    已通知 / 已处理 / 首扫历史 / 过期记录保持原决策。"""

    def setUp(self):
        tmp = self.enterContext(tempfile.TemporaryDirectory())
        self.path = Path(tmp) / "promote.sqlite"
        self.now = datetime.now(CN) + timedelta(seconds=5)
        self.qn = FakeQianniu()
        self.tb = FakeTaobao()
        self.service = reviews.ReviewService(self.path, transport_factory=self.qn.open,
                                             taobao_factory=self.tb, clock=lambda: self.now)
        with write_connection(self.path) as conn:
            schema.ensure_miao_schema(conn)
            conn.execute("INSERT INTO watched_items(shop, item_id, enabled, added_at) VALUES ('shop-a', '1001', 1, ?)",
                         ((self.now - timedelta(hours=120)).isoformat(),))
        reviews.bind_shop(self.path, shop="shop-a", tenant_id="tenant-a", instance_id="chrome-a")
        reviews.set_config(self.path, "shop-a", True)
        self.addCleanup(self.wait_idle)

    def wait_idle(self):
        deadline = time.monotonic() + 4
        while collection_is_busy(self.path):
            if time.monotonic() >= deadline:
                self.fail("review worker stayed busy")
            time.sleep(0.01)

    def fetch(self):
        run_id = self.service.start("shop-a")["run_id"]
        self.wait_idle()
        return run_id

    def sql(self, query, params=()):
        with read_connection(self.path, row_factory=sqlite3.Row) as conn:
            return [tuple(row) for row in conn.execute(query, params).fetchall()]

    def image(self):
        return '[{"thumbnail":"https://example.invalid/i"}]'

    def midnight(self):
        day = self.now.astimezone(CN).replace(hour=0, minute=0, second=0, microsecond=0)
        return reviews._stamp(day)

    def baseline_fetch(self):
        # 千牛首扫建立全店基线
        self.qn.load([[qn_row("base", at=self.time(hours=-1))]])
        self.fetch()
        self.assertEqual(self.sql("SELECT baseline_at IS NOT NULL FROM review_sync_state WHERE shop='shop-a'"),
                         [(1,)])

    def time(self, *, hours=0, minutes=0):
        return (self.now + timedelta(hours=hours, minutes=minutes)).isoformat()

    def taobao_first_sighting(self):
        # 千牛登录失效 → 官网首次看到同一 ID 的带图评价（只有当天零点）→ 静默 historical_or_unproven
        self.qn.fail("login")
        self.tb.load([taobao_review("target", date_only=True, occurred_at=self.midnight(),
                                    media_json=self.image())],
                     anchors=[("1001", "target")])
        run_id = self.fetch()
        self.assertEqual(self.sql("SELECT notify_eligible_at, occurred_at FROM watched_reviews WHERE feed_id='target'"),
                         [(None, self.midnight())])
        self.assertEqual(self.sql("SELECT silent_reason, batch_key FROM review_alert_events WHERE feed_id='target'"),
                         [("historical_or_unproven", run_id)])
        return run_id

    def qianniu_recovery_row(self):
        return [qn_row("base", at=self.time(hours=-1)),
                qn_row("target", at=self.time(minutes=-5), media=["https://example.invalid/i"])]

    def test_unproven_dated_only_row_is_promoted_when_qianniu_returns_precise_time(self):
        self.baseline_fetch()
        self.now += timedelta(minutes=10)
        first_run = self.taobao_first_sighting()

        self.now += timedelta(minutes=10)
        self.qn.load([self.qianniu_recovery_row()])
        recovered_run = self.fetch()
        precise = self.time(minutes=-5)
        self.assertEqual(self.sql("SELECT occurred_at, notify_eligible_at FROM watched_reviews WHERE feed_id='target'"),
                         [(precise, reviews._stamp(self.now))])
        # 稳定事件：旧事件提升为本次批次可投递，而不是新插一行 / 留着旧静默。
        self.assertEqual(self.sql("SELECT silent_reason, batch_key FROM review_alert_events WHERE feed_id='target'"),
                         [(None, recovered_run)])
        self.assertEqual(self.sql("SELECT COUNT(*) FROM review_alert_events WHERE feed_id='target'"), [(1,)])
        with read_connection(self.path, row_factory=sqlite3.Row) as conn:
            eligible = reviews.eligible_alert_events(conn, "shop-a", recovered_run)
        self.assertEqual([event["feed_id"] for event in eligible], ["target"])

    def test_already_delivered_unproven_event_is_not_promoted(self):
        self.baseline_fetch()
        self.now += timedelta(minutes=10)
        first_run = self.taobao_first_sighting()
        with write_connection(self.path) as conn, immediate_transaction(conn):
            conn.execute("""
                INSERT INTO notification_delivery
                    (shop, business_date, scene, event_key, instance_id, payload_json, state, updated_at)
                VALUES ('shop-a', '2026-12-16', 'negative_review', ?, 'inst', '{}', 'sent', ?)
            """, (first_run, reviews._stamp(self.now)))

        self.now += timedelta(minutes=10)
        self.qn.load([self.qianniu_recovery_row()])
        self.fetch()
        self.assertEqual(self.sql("SELECT notify_eligible_at FROM watched_reviews WHERE feed_id='target'"), [(None,)])
        self.assertEqual(self.sql("SELECT silent_reason FROM review_alert_events WHERE feed_id='target'"),
                         [("historical_or_unproven",)])

    def test_handled_row_is_not_promoted(self):
        self.baseline_fetch()
        self.now += timedelta(minutes=10)
        self.taobao_first_sighting()
        reviews.handle(self.path, "shop-a", "target", "main", True)

        self.now += timedelta(minutes=10)
        self.qn.load([self.qianniu_recovery_row()])
        self.fetch()
        self.assertEqual(self.sql("SELECT notify_eligible_at FROM watched_reviews WHERE feed_id='target'"), [(None,)])
        self.assertEqual(self.sql("SELECT silent_reason FROM review_alert_events WHERE feed_id='target'"),
                         [("historical_or_unproven",)])

    def test_baseline_or_expired_silent_events_are_not_promoted(self):
        self.baseline_fetch()
        self.now += timedelta(minutes=10)
        self.taobao_first_sighting()
        with write_connection(self.path) as conn, immediate_transaction(conn):
            conn.execute("UPDATE review_alert_events SET silent_reason='review_expired' WHERE feed_id='target'")

        self.now += timedelta(minutes=10)
        self.qn.load([self.qianniu_recovery_row()])
        self.fetch()
        self.assertEqual(self.sql("SELECT notify_eligible_at FROM watched_reviews WHERE feed_id='target'"), [(None,)])
        self.assertEqual(self.sql("SELECT silent_reason FROM review_alert_events WHERE feed_id='target'"),
                         [("review_expired",)])


class TaobaoPromotionDeliveryMemberTests(unittest.TestCase):
    """复核 #1：同批其它可投递事件已发送不阻拦目标 historical_or_unproven 的提升。

    投递按稳定评价事件核验成员（同批当时可投递的事件）；同批其它评价的通知不再误挡
    target 的提升，而「无法证实成员」（同批没有可投递事件 / 未知状态）仍保守静默。
    """

    def setUp(self):
        tmp = self.enterContext(tempfile.TemporaryDirectory())
        self.path = Path(tmp) / "mixed.sqlite"
        self.now = datetime.now(CN) + timedelta(seconds=5)
        self.qn = FakeQianniu()
        self.tb = FakeTaobao()
        self.service = reviews.ReviewService(self.path, transport_factory=self.qn.open, taobao_factory=self.tb,
                                             clock=lambda: self.now,
                                             on_run_complete=server._notify_review_run_complete)
        with write_connection(self.path) as conn:
            schema.ensure_miao_schema(conn)
            conn.execute("INSERT INTO watched_items(shop, item_id, enabled, added_at) VALUES ('shop-a', '1001', 1, ?)",
                         ((self.now - timedelta(hours=120)).isoformat(),))
        reviews.bind_shop(self.path, shop="shop-a", tenant_id="tenant-a", instance_id="chrome-a")
        reviews.set_config(self.path, "shop-a", True)
        notify.save_notify_config(self.path, {"enabled": True, "channel_instances": [
            {"id": "bark-a", "type": "bark", "scenes": ["negative_review"],
             "config": {"device_key": "synthetic"}},
        ]})
        self.deliveries = []

        def send(instance, title, body, **kwargs):
            self.deliveries.append((title, body))
            return {"ok": True}

        sender = patch.object(notify, "_send_instance", side_effect=send)
        sender.start()
        self.addCleanup(sender.stop)
        self.addCleanup(self.wait_idle)

    def wait_idle(self):
        deadline = time.monotonic() + 4
        while collection_is_busy(self.path):
            if time.monotonic() >= deadline:
                self.fail("review worker stayed busy")
            time.sleep(0.01)

    def fetch(self):
        run_id = self.service.start("shop-a")["run_id"]
        self.wait_idle()
        return run_id

    def sql(self, query, params=()):
        with read_connection(self.path, row_factory=sqlite3.Row) as conn:
            return [tuple(row) for row in conn.execute(query, params).fetchall()]

    def image(self):
        return '[{"thumbnail":"https://example.invalid/i","url":"https://example.invalid/i"}]'

    def midnight(self):
        day = self.now.astimezone(CN).replace(hour=0, minute=0, second=0, microsecond=0)
        return reviews._stamp(day)

    def time(self, *, hours=0, minutes=0):
        return (self.now + timedelta(hours=hours, minutes=minutes)).isoformat()

    def qn_with_content(self, feed, content):
        row = qn_row(feed, at=self.time(minutes=-5), media=["https://example.invalid/i"])
        row["rateContent"]["mainRate"]["content"] = content
        return row

    def baseline_fetch(self):
        self.qn.load([[qn_row("base", at=self.time(hours=-1))]])
        self.fetch()
        self.assertEqual(self.sql("SELECT baseline_at IS NOT NULL FROM review_sync_state WHERE shop='shop-a'"),
                         [(1,)])

    def test_delivery_of_other_member_in_same_batch_does_not_block_promotion(self):
        self.baseline_fetch()
        self.now += timedelta(minutes=10)
        # 官网回退的混合批次：带图 other 时间可信（可立即通知），带图 target 只有当天日期 → 静默
        self.qn.fail("login")
        self.tb.load([taobao_review("other", content="官网其它带图评价", occurred_at=self.time(minutes=-5),
                                    media_json=self.image()),
                      taobao_review("target", content="官网带图评价", date_only=True, occurred_at=self.midnight(),
                                    media_json=self.image())],
                     anchors=[("1001", "target"), ("1001", "other")])
        first_run = self.fetch()
        self.assertEqual(self.sql("SELECT feed_id, silent_reason FROM review_alert_events ORDER BY feed_id"),
                         [("other", None), ("target", "historical_or_unproven")])
        # 该批投递只含 other：同批批号存在不算 target 已送达
        self.assertEqual(len(self.deliveries), 1)
        self.assertIn("官网其它带图评价", self.deliveries[0][1])
        self.assertNotIn("官网带图评价", self.deliveries[0][1])
        self.assertEqual(self.sql("SELECT DISTINCT state FROM notification_delivery"), [("sent",)])

        # 千牛恢复，给出 target 的精确时间 → 应提升为待投递事件（同批 other 的已发送不阻拦）
        self.now += timedelta(minutes=10)
        self.qn.load([[qn_row("base", at=self.time(hours=-1)),
                       self.qn_with_content("other", "官网其它带图评价"),
                       self.qn_with_content("target", "官网带图评价")]])
        recovered_run = self.fetch()
        self.assertEqual(self.sql("SELECT notify_eligible_at IS NOT NULL FROM watched_reviews WHERE feed_id='target'"),
                         [(1,)])
        self.assertEqual(self.sql("SELECT silent_reason, batch_key FROM review_alert_events WHERE feed_id='target'"),
                         [(None, recovered_run)])
        self.assertEqual(len(self.deliveries), 2)
        self.assertIn("官网带图评价", self.deliveries[1][1])
        with read_connection(self.path, row_factory=sqlite3.Row) as conn:
            eligible = [event["feed_id"] for event in reviews.eligible_alert_events(conn, "shop-a", recovered_run)]
        self.assertIn("target", eligible)

    def test_unknown_delivery_state_without_members_still_blocks_promotion(self):
        # 同批没有任何可归因成员（旧数据 / 人工注入的 sent 记录）→ 保守当作可能已送达，不提升
        self.baseline_fetch()
        self.now += timedelta(minutes=10)
        self.qn.fail("login")
        self.tb.load([taobao_review("target", date_only=True, occurred_at=self.midnight(),
                                    media_json=self.image())], anchors=[("1001", "target")])
        first_run = self.fetch()
        self.assertEqual(self.deliveries, [])
        with write_connection(self.path) as conn, immediate_transaction(conn):
            conn.execute("""
                INSERT INTO notification_delivery
                    (shop, business_date, scene, event_key, instance_id, payload_json, state, updated_at)
                VALUES ('shop-a', '2026-12-16', 'negative_review', ?, 'inst', '{}', 'sent', ?)
            """, (first_run, reviews._stamp(self.now)))

        self.now += timedelta(minutes=10)
        self.qn.load([[qn_row("base", at=self.time(hours=-1)),
                       qn_row("target", at=self.time(minutes=-5), media=["https://example.invalid/i"])]])
        self.fetch()
        self.assertEqual(self.sql("SELECT notify_eligible_at FROM watched_reviews WHERE feed_id='target'"), [(None,)])
        self.assertEqual(self.sql("SELECT silent_reason FROM review_alert_events WHERE feed_id='target'"),
                         [("historical_or_unproven",)])

    def test_uncertain_delivery_with_other_member_does_not_block_promotion(self):
        # 未知状态（uncertain）但成员可归因为同批其它评估 → 本条没被送达，照常提升
        self.baseline_fetch()
        self.now += timedelta(minutes=10)
        self.qn.fail("login")
        self.tb.load([taobao_review("other", content="官网其它带图评价", occurred_at=self.time(minutes=-5),
                                    media_json=self.image()),
                      taobao_review("target", content="官网带图评价", date_only=True, occurred_at=self.midnight(),
                                    media_json=self.image())],
                     anchors=[("1001", "target"), ("1001", "other")])
        self.fetch()
        with write_connection(self.path) as conn, immediate_transaction(conn):
            conn.execute("UPDATE notification_delivery SET state='uncertain'")

        self.now += timedelta(minutes=10)
        self.qn.load([[qn_row("base", at=self.time(hours=-1)),
                       qn_row("other", at=self.time(minutes=-5), media=["https://example.invalid/i"]),
                       qn_row("target", at=self.time(minutes=-5), media=["https://example.invalid/i"])]])
        self.fetch()
        self.assertEqual(self.sql("SELECT notify_eligible_at IS NOT NULL FROM watched_reviews WHERE feed_id='target'"),
                         [(1,)])
        self.assertEqual(self.sql("SELECT silent_reason FROM review_alert_events WHERE feed_id='target'"),
                         [(None,)])

    def test_handled_member_still_counts_as_same_batch_member(self):
        # 同批其它成员已被处理（silent_reason='handled'）→ 仍可证明该批投递的成员不是 target
        self.baseline_fetch()
        self.now += timedelta(minutes=10)
        self.qn.fail("login")
        self.tb.load([taobao_review("other", content="官网其它带图评价", occurred_at=self.time(minutes=-5),
                                    media_json=self.image()),
                      taobao_review("target", content="官网带图评价", date_only=True, occurred_at=self.midnight(),
                                    media_json=self.image())],
                     anchors=[("1001", "target"), ("1001", "other")])
        self.fetch()
        reviews.handle(self.path, "shop-a", "other", "main", True)
        self.assertEqual(self.sql("SELECT silent_reason FROM review_alert_events WHERE feed_id='other'"),
                         [("handled",)])

        self.now += timedelta(minutes=10)
        self.qn.load([[qn_row("base", at=self.time(hours=-1)),
                       qn_row("other", at=self.time(minutes=-5), media=["https://example.invalid/i"]),
                       qn_row("target", at=self.time(minutes=-5), media=["https://example.invalid/i"])]])
        self.fetch()
        self.assertEqual(self.sql("SELECT notify_eligible_at IS NOT NULL FROM watched_reviews WHERE feed_id='target'"),
                         [(1,)])


class TaobaoNonPositiveTextPromotionTests(unittest.TestCase):
    """复核 #2：无图文本在回退期间已由 AI 判为非正面且没有事件；千牛给出精确时间后
    应提升资格并补建唯一事件（已判 non_positive、无图、此前事件为 0）。"""

    def setUp(self):
        tmp = self.enterContext(tempfile.TemporaryDirectory())
        self.path = Path(tmp) / "textpromo.sqlite"
        self.now = datetime.now(CN) + timedelta(seconds=5)
        self.qn = FakeQianniu()
        self.tb = FakeTaobao()
        self.service = reviews.ReviewService(self.path, transport_factory=self.qn.open, taobao_factory=self.tb,
                                             clock=lambda: self.now)
        with write_connection(self.path) as conn:
            schema.ensure_miao_schema(conn)
            conn.execute("INSERT INTO watched_items(shop, item_id, enabled, added_at) VALUES ('shop-a', '1001', 1, ?)",
                         ((self.now - timedelta(hours=120)).isoformat(),))
        reviews.bind_shop(self.path, shop="shop-a", tenant_id="tenant-a", instance_id="chrome-a")
        reviews.set_config(self.path, "shop-a", True)
        self.addCleanup(self.wait_idle)

    def wait_idle(self):
        deadline = time.monotonic() + 4
        while collection_is_busy(self.path):
            if time.monotonic() >= deadline:
                self.fail("review worker stayed busy")
            time.sleep(0.01)

    def fetch(self):
        run_id = self.service.start("shop-a")["run_id"]
        self.wait_idle()
        return run_id

    def sql(self, query, params=()):
        with read_connection(self.path, row_factory=sqlite3.Row) as conn:
            return [tuple(row) for row in conn.execute(query, params).fetchall()]

    def midnight(self):
        day = self.now.astimezone(CN).replace(hour=0, minute=0, second=0, microsecond=0)
        return reviews._stamp(day)

    def time(self, *, hours=0, minutes=0):
        return (self.now + timedelta(hours=hours, minutes=minutes)).isoformat()

    def baseline_fetch(self):
        self.qn.load([[qn_row("base", at=self.time(hours=-1))]])
        self.fetch()
        self.assertEqual(self.sql("SELECT baseline_at IS NOT NULL FROM review_sync_state WHERE shop='shop-a'"),
                         [(1,)])

    def classify_non_positive(self):
        runtime = {"ai_ready": True, "effective_model": "fixture-model"}
        with patch.object(ai, "get_review_sentiment_runtime", return_value=runtime), \
                patch.object(ai, "classify_review_sentiment",
                             side_effect=lambda _db, texts, _rt: dict.fromkeys(range(len(texts)), "non_positive")):
            self.service._classify_pending("shop-a")

    def qn_text_row(self, feed, content):
        row = qn_row(feed, at=self.time(minutes=-5))
        row["rateContent"]["mainRate"]["content"] = content
        return row

    def test_non_positive_text_row_classified_while_silent_gets_event_on_promotion(self):
        self.baseline_fetch()
        self.now += timedelta(minutes=10)
        # 官网回退：无图文本、只有当天日期（基线之前 → 无资格）→ AI 待识别
        self.qn.fail("login")
        self.tb.load([taobao_review("target", content="官网文本差评", date_only=True,
                                    occurred_at=self.midnight())],
                     anchors=[("1001", "target")])
        self.fetch()
        self.assertEqual(self.sql("SELECT sentiment, ai_queued_at IS NOT NULL, notify_eligible_at "
                                  "FROM watched_reviews WHERE feed_id='target'"), [("pending", 1, None)])

        # 采集期间离线 AI 已判为非正面（当时没有资格，不产生事件）
        self.classify_non_positive()
        self.assertEqual(self.sql("SELECT sentiment, alert_reason, notify_eligible_at FROM watched_reviews "
                                  "WHERE feed_id='target'"), [("non_positive", "non_positive", None)])
        self.assertEqual(self.sql("SELECT COUNT(*) FROM review_alert_events WHERE feed_id='target'"), [(0,)])

        # 千牛恢复同一内容 + 精确时间 → 提升资格，并补建唯一事件
        self.now += timedelta(minutes=10)
        self.qn.load([[qn_row("base", at=self.time(hours=-1)),
                       self.qn_text_row("target", "官网文本差评")]])
        recovered_run = self.fetch()
        self.assertEqual(self.sql("SELECT sentiment, notify_eligible_at IS NOT NULL FROM watched_reviews "
                                  "WHERE feed_id='target'"), [("non_positive", 1)])
        self.assertEqual(self.sql("SELECT silent_reason, batch_key, alert_reason FROM review_alert_events "
                                  "WHERE feed_id='target'"), [(None, recovered_run, "non_positive")])
        self.assertEqual(self.sql("SELECT COUNT(*) FROM review_alert_events WHERE feed_id='target'"), [(1,)])
        with read_connection(self.path, row_factory=sqlite3.Row) as conn:
            eligible = [event["feed_id"] for event in reviews.eligible_alert_events(conn, "shop-a", recovered_run)]
        self.assertEqual(eligible, ["target"])

    def test_text_promotion_does_not_create_duplicate_when_event_already_exists(self):
        # 已有 historical_or_unproven 事件的带图评价走原有 UPDATE 路径，不重复 INSERT
        self.baseline_fetch()
        self.now += timedelta(minutes=10)
        self.qn.fail("login")
        self.tb.load([taobao_review("target", content="官网带图评价", date_only=True,
                                    occurred_at=self.midnight(),
                                    media_json='[{"thumbnail":"https://example.invalid/i"}]')],
                     anchors=[("1001", "target")])
        self.fetch()
        self.assertEqual(self.sql("SELECT silent_reason FROM review_alert_events WHERE feed_id='target'"),
                         [("historical_or_unproven",)])
        self.now += timedelta(minutes=10)
        self.qn.load([[qn_row("base", at=self.time(hours=-1)),
                       qn_row("target", at=self.time(minutes=-5), media=["https://example.invalid/i"])]])
        self.fetch()
        self.assertEqual(self.sql("SELECT COUNT(*), MIN(silent_reason) FROM review_alert_events "
                                  "WHERE feed_id='target'"), [(1, None)])


class TaobaoEarliestBaselineAiTests(unittest.TestCase):
    """P1-2：千牛后建基线（晚于官网基线）后，官网已排队的待识别文本仍被 _claim_sentiment 认领。"""

    def setUp(self):
        tmp = self.enterContext(tempfile.TemporaryDirectory())
        self.path = Path(tmp) / "baseline.sqlite"
        self.now = datetime.now(CN) + timedelta(seconds=5)
        self.qn = FakeQianniu()
        self.tb = FakeTaobao()
        self.service = reviews.ReviewService(self.path, transport_factory=self.qn.open,
                                             taobao_factory=self.tb, clock=lambda: self.now)
        with write_connection(self.path) as conn:
            schema.ensure_miao_schema(conn)
            conn.execute("INSERT INTO watched_items(shop, item_id, enabled, added_at) VALUES ('shop-a', '1001', 1, ?)",
                         ((self.now - timedelta(hours=120)).isoformat(),))
        reviews.bind_shop(self.path, shop="shop-a", tenant_id="tenant-a", instance_id="chrome-a")
        reviews.set_config(self.path, "shop-a", True)
        self.addCleanup(self.wait_idle)

    def wait_idle(self):
        deadline = time.monotonic() + 4
        while collection_is_busy(self.path):
            if time.monotonic() >= deadline:
                self.fail("review worker stayed busy")
            time.sleep(0.01)

    def fetch(self):
        run_id = self.service.start("shop-a")["run_id"]
        self.wait_idle()
        return run_id

    def time(self, *, hours=0, minutes=0):
        return (self.now + timedelta(hours=hours, minutes=minutes)).isoformat()

    def sql(self, query, params=()):
        with read_connection(self.path, row_factory=sqlite3.Row) as conn:
            return [tuple(row) for row in conn.execute(query, params).fetchall()]

    def image(self):
        return '[{"thumbnail":"https://example.invalid/i"}]'

    def test_claim_sentiment_uses_earliest_baseline_after_qianniu_takeover(self):
        image = self.image()
        # t0：官网建基线
        self.qn.fail("login")
        self.tb.load([taobao_review("old", media_json=image, occurred_at=self.now.isoformat())],
                     anchors=[("1001", "old")])
        self.fetch()
        self.assertEqual(self.sql("SELECT taobao_baseline_at IS NOT NULL, baseline_at IS NULL "
                                  "FROM review_sync_state WHERE shop='shop-a'"), [(1, 1)])

        # t1：官网再来一条无图文本 → 待识别、已排队
        self.now += timedelta(minutes=5)
        self.tb.load([taobao_review("old", media_json=image, occurred_at=self.time(minutes=-5)),
                      taobao_review("txt", content="官网文本差评", occurred_at=self.now.isoformat())],
                     anchors=[("1001", "txt"), ("1001", "old")])
        self.fetch()
        self.assertEqual(self.sql("SELECT sentiment, ai_queued_at IS NOT NULL, notify_eligible_at IS NOT NULL "
                                  "FROM watched_reviews WHERE feed_id='txt'"), [("pending", 1, 1)])

        # t2：千牛恢复并第一次建立（更晚的）全店基线
        self.now += timedelta(minutes=5)
        self.qn.load([[qn_row("qn-anchor", at=self.now.isoformat())]])
        self.fetch()
        self.assertEqual(self.sql("SELECT baseline_at IS NOT NULL, taobao_baseline_at IS NOT NULL "
                                  "FROM review_sync_state WHERE shop='shop-a'"), [(1, 1)])

        claimed, _ = reviews._claim_sentiment(self.path, "shop-a", "fixture-model", self.now)
        self.assertIn("txt", [row["feed_id"] for row, _ in claimed])

    def test_claim_uses_earliest_baseline_only_when_earliest_is_taobao(self):
        # 反过来：千牛先建基线（早），官网后建（晚）时取最早的千牛基线。
        self.qn.load([[qn_row("qn-anchor", at=self.now.isoformat())]])
        self.fetch()
        self.now += timedelta(minutes=5)
        self.qn.fail("login")
        self.tb.load([taobao_review("txt", content="官网文本差评",
                                    occurred_at=self.now.isoformat())])
        self.fetch()
        self.assertEqual(self.sql("SELECT baseline_at IS NOT NULL, taobao_baseline_at IS NOT NULL "
                                  "FROM review_sync_state WHERE shop='shop-a'"), [(1, 1)])
        claimed, _ = reviews._claim_sentiment(self.path, "shop-a", "fixture-model", self.now)
        self.assertIn("txt", [row["feed_id"] for row, _ in claimed])


class TaobaoConfirmedEmptyTests(unittest.TestCase):
    """P1-3：官网确认空首页（empty_items）后，同日第一条带图 date-only 评价不能永久静默。"""

    def setUp(self):
        tmp = self.enterContext(tempfile.TemporaryDirectory())
        self.path = Path(tmp) / "empty.sqlite"
        self.now = datetime.now(CN) + timedelta(seconds=5)
        self.tb = FakeTaobao()
        self.service = reviews.ReviewService(self.path, taobao_factory=self.tb, clock=lambda: self.now)
        with write_connection(self.path) as conn:
            schema.ensure_miao_schema(conn)
            conn.execute("INSERT INTO watched_items(shop, item_id, enabled, added_at) VALUES ('shop-a', '1001', 1, ?)",
                         ((self.now - timedelta(hours=120)).isoformat(),))
        reviews.set_config(self.path, "shop-a", True)
        self.addCleanup(self.wait_idle)

    def wait_idle(self):
        deadline = time.monotonic() + 4
        while collection_is_busy(self.path):
            if time.monotonic() >= deadline:
                self.fail("review worker stayed busy")
            time.sleep(0.01)

    def fetch(self):
        self.service.start("shop-a")
        self.wait_idle()
        return reviews.get_config(self.path, "shop-a")

    def sql(self, query, params=()):
        with read_connection(self.path, row_factory=sqlite3.Row) as conn:
            return [tuple(row) for row in conn.execute(query, params).fetchall()]

    def image(self):
        return '[{"thumbnail":"https://example.invalid/i"}]'

    def midnight(self, days=0):
        day = (self.now.astimezone(CN).replace(hour=0, minute=0, second=0, microsecond=0)
               + timedelta(days=days))
        return reviews._stamp(day)

    def confirm_empty(self):
        self.tb.load([], coverage="complete", anchors=[], scanned_first_page=True, empty_items=("1001",))
        self.fetch()
        # 空首页也建官网基线，并留下“已验证空集合”的观测状态。
        anchors = json.loads(self.sql("SELECT taobao_anchors_json FROM review_sync_state")[0][0])
        self.assertEqual(anchors["1001"]["anchors"], [])
        self.assertTrue(anchors["1001"]["seen_at"])
        self.assertEqual(self.sql("SELECT COUNT(*) FROM review_alert_events"), [(0,)])

    def test_first_same_day_media_review_after_confirmed_empty_notifies_by_discovery_time(self):
        self.confirm_empty()
        self.now += timedelta(minutes=5)
        self.tb.load([taobao_review("first", date_only=True, occurred_at=self.midnight(),
                                    media_json=self.image())],
                     anchors=[("1001", "first")])
        self.fetch()
        self.assertEqual(self.sql("SELECT notify_eligible_at FROM watched_reviews WHERE feed_id='first'"),
                         [(reviews._stamp(self.now),)])
        self.assertEqual(self.sql("SELECT silent_reason FROM review_alert_events WHERE feed_id='first'"),
                         [(None,)])

    def test_confirmed_empty_yesterday_still_allows_next_day_dated_only_first_review(self):
        self.confirm_empty()
        self.now += timedelta(days=1)
        self.tb.load([taobao_review("next-day", date_only=True, occurred_at=self.midnight(),
                                    media_json=self.image())],
                     anchors=[("1001", "next-day")])
        self.fetch()
        self.assertEqual(self.sql("SELECT notify_eligible_at IS NOT NULL FROM watched_reviews "
                                  "WHERE feed_id='next-day'"), [(1,)])

    def test_confirmed_empty_on_a_different_day_does_not_allow_old_dated_review(self):
        # 空观测之后首页才出现“历史日期”的 date-only 评价：不是当日，保持静默。
        self.confirm_empty()
        self.now += timedelta(minutes=5)
        self.tb.load([taobao_review("old", date_only=True, occurred_at=self.midnight(-1),
                                    media_json=self.image())],
                     anchors=[("1001", "old")])
        self.fetch()
        self.assertEqual(self.sql("SELECT notify_eligible_at FROM watched_reviews WHERE feed_id='old'"), [(None,)])
        self.assertEqual(self.sql("SELECT silent_reason FROM review_alert_events WHERE feed_id='old'"),
                         [("historical_or_unproven",)])

    def test_rotation_keeps_confirmed_empty_item_observation(self):
        with write_connection(self.path) as conn:
            conn.execute("INSERT INTO watched_items(shop, item_id, enabled, added_at) VALUES ('shop-a', '1002', 1, ?)",
                         ((self.now - timedelta(hours=120)).isoformat(),))
        self.tb.load([], coverage="complete", anchors=[], scanned_first_page=True, empty_items=("1001", "1002"))
        self.fetch()
        before = json.loads(self.sql("SELECT taobao_anchors_json FROM review_sync_state")[0][0])
        # 下一轮只扫到 1001（1002 不在本批）：1002 的空观测状态被保留。
        self.now += timedelta(minutes=5)
        with patch.object(reviews, "_taobao_scan_limit", return_value=1):
            self.tb.load([], coverage="complete", anchors=[], scanned_first_page=True, empty_items=("1001",))
            self.fetch()
        after = json.loads(self.sql("SELECT taobao_anchors_json FROM review_sync_state")[0][0])
        self.assertEqual(after["1002"], before["1002"])
        self.assertGreater(after["1001"]["seen_at"], before["1001"]["seen_at"])


class TaobaoAppendAliasTests(unittest.TestCase):
    """无独立 ID 的追评（官网 主评ID + append 代用键）与千牛独立追评 ID 是同一条时归并，不重复入库/通知。"""

    def setUp(self):
        tmp = self.enterContext(tempfile.TemporaryDirectory())
        self.path = Path(tmp) / "append.sqlite"
        self.now = datetime.now(CN) + timedelta(seconds=5)
        self.qn = FakeQianniu()
        self.tb = FakeTaobao()
        self.service = reviews.ReviewService(self.path, transport_factory=self.qn.open,
                                             taobao_factory=self.tb, clock=lambda: self.now)
        with write_connection(self.path) as conn:
            schema.ensure_miao_schema(conn)
            conn.execute("INSERT INTO watched_items(shop, item_id, enabled, added_at) VALUES ('shop-a', '1001', 1, ?)",
                         ((self.now - timedelta(hours=120)).isoformat(),))
        reviews.bind_shop(self.path, shop="shop-a", tenant_id="tenant-a", instance_id="chrome-a")
        reviews.set_config(self.path, "shop-a", True)
        self.addCleanup(self.wait_idle)

    def wait_idle(self):
        deadline = time.monotonic() + 4
        while collection_is_busy(self.path):
            if time.monotonic() >= deadline:
                self.fail("review worker stayed busy")
            time.sleep(0.01)

    def fetch(self):
        self.service.start("shop-a")
        self.wait_idle()
        return reviews.get_config(self.path, "shop-a")

    def sql(self, query, params=()):
        with read_connection(self.path, row_factory=sqlite3.Row) as conn:
            return [tuple(row) for row in conn.execute(query, params).fetchall()]

    def image(self):
        return '[{"thumbnail":"https://example.invalid/i"}]'

    def qn_with_append(self, main_feed, append_feed=None, append_media=(), content="千牛追评"):
        record = qn_row(main_feed, at=self.now.isoformat())
        append = {"content": content, "days": "2", "mediaList": []}
        if append_feed is not None:
            append["feedId"] = append_feed
        if append_media:
            append["mediaList"] = [{"thumbnail": url} for url in append_media]
        record["rateContent"]["appendRate"] = append
        return record

    def test_qianniu_independent_append_id_merges_with_existing_taobao_alias_append(self):
        # 官网先用 主评ID+append 代用键入库存了追评
        self.qn.fail("login")
        self.tb.load([taobao_review("m1", media_json="[]"),
                      taobao_review("m1", rate_type="append", parent_feed_id="m1", content="官网追评",
                                    media_json=self.image())],
                     anchors=[("1001", "m1")])
        self.fetch()
        self.assertEqual(self.sql("SELECT feed_id, rate_type, parent_feed_id, content FROM watched_reviews "
                                  "ORDER BY feed_id, rate_type"),
                         [("m1", "append", "m1", "官网追评"), ("m1", "main", None, "官网合成评价")])
        before_events = self.sql("SELECT COUNT(*) FROM review_alert_events WHERE feed_id='m1' AND rate_type='append'")
        reviews.handle(self.path, "shop-a", "m1", "append", True)  # 人工已处理

        # 千牛恢复：同一追评带独立追评 ID → 应归并到已有行，不新增一条追评、不新增通知事件
        self.now += timedelta(minutes=5)
        self.qn.load([[self.qn_with_append("m1", "qn-append-1", append_media=["https://example.invalid/i"])]])
        self.fetch()
        self.assertEqual(self.sql("SELECT COUNT(*) FROM watched_reviews WHERE rate_type='append'"), [(1,)])
        self.assertEqual(self.sql("SELECT feed_id, parent_feed_id, handled_at IS NOT NULL FROM watched_reviews "
                                  "WHERE rate_type='append'"),
                         [("m1", "m1", 1)])
        self.assertEqual(self.sql("SELECT COUNT(*) FROM review_alert_events WHERE rate_type='append'"),
                         before_events)
        # 更全的数据保留（带图追评的媒体没被抹掉）
        self.assertIn("https://example.invalid/i",
                      json.loads(self.sql("SELECT media_json FROM watched_reviews WHERE rate_type='append'")[0][0])[0]["url"])

    def test_taobao_alias_append_merges_with_qianniu_independent_append(self):
        # 千牛先用独立追评 ID 入库
        self.qn.load([[self.qn_with_append("m1", "qn-append-1", append_media=["https://example.invalid/i"])]])
        self.fetch()
        self.assertEqual(self.sql("SELECT feed_id, rate_type FROM watched_reviews WHERE rate_type='append'"),
                         [("qn-append-1", "append")])
        events_before = self.sql("SELECT COUNT(*) FROM review_alert_events WHERE rate_type='append'")

        # 官网出现同一条追评（无独立 ID：主评 ID + append 代用键）→ 归并到千牛行
        self.now += timedelta(minutes=5)
        self.qn.fail("login")
        self.tb.load([taobao_review("m1", media_json="[]"),
                      taobao_review("m1", rate_type="append", parent_feed_id="m1", content="官网追评",
                                    media_json=self.image())],
                     anchors=[("1001", "m1")])
        self.fetch()
        self.assertEqual(self.sql("SELECT feed_id, rate_type FROM watched_reviews WHERE rate_type='append'"),
                         [("qn-append-1", "append")])
        self.assertEqual(self.sql("SELECT COUNT(*) FROM review_alert_events WHERE rate_type='append'"),
                         events_before)
        # 官网较短正文 / 子集媒体不覆盖已采到的千牛数据
        self.assertEqual(self.sql("SELECT content FROM watched_reviews WHERE rate_type='append'"),
                         [("千牛追评",)])
        self.assertEqual(self.sql("SELECT media_json FROM watched_reviews WHERE rate_type='append'"),
                         [(self.image(),)])

    def test_two_independent_appends_are_not_aliased(self):
        # 父主评下已有 2 条追评 → 不做猜测归并，独立追评 ID 仍按新行入库
        self.qn.load([[self.qn_with_append("m1", "qn-append-1")]])
        self.fetch()
        self.now += timedelta(minutes=5)
        self.qn.load([[self.qn_with_append("m1", "qn-append-2")]])
        self.fetch()
        self.now += timedelta(minutes=5)
        self.qn.fail("login")
        self.tb.load([taobao_review("m1", rate_type="append", parent_feed_id="m1", content="官网追评")],
                     anchors=[("1001", "m1")])
        self.fetch()
        self.assertEqual(self.sql("SELECT COUNT(*) FROM watched_reviews WHERE rate_type='append'"), [(3,)])

    def test_qianniu_second_independent_append_does_not_overwrite_the_aliased_first(self):
        # 复核 #3：官网代用键 m1 存 first → 千牛 A 归并（记下独立 ID）→ 千牛 B（不同 ID）不得覆盖 A
        self.qn.fail("login")
        self.tb.load([taobao_review("m1", media_json="[]"),
                      taobao_review("m1", rate_type="append", parent_feed_id="m1", content="官网追评 first",
                                    media_json=self.image())],
                     anchors=[("1001", "m1")])
        self.fetch()
        self.assertEqual(self.sql("SELECT feed_id, content, alias_feed_id FROM watched_reviews "
                                  "WHERE rate_type='append'"), [("m1", "官网追评 first", None)])

        self.now += timedelta(minutes=5)
        self.qn.load([[self.qn_with_append("m1", "qn-append-A", content="千牛追评 first")]])
        self.fetch()
        self.assertEqual(self.sql("SELECT feed_id, alias_feed_id FROM watched_reviews WHERE rate_type='append'"),
                         [("m1", "qn-append-A")])
        self.assertEqual(self.sql("SELECT content FROM watched_reviews WHERE rate_type='append'"),
                         [("千牛追评 first",)])

        # 千牛出现另一个独立追评 ID（B）→ 作为独立记录入库，不覆盖已归并的 A
        self.now += timedelta(minutes=5)
        self.qn.load([[self.qn_with_append("m1", "qn-append-B", content="千牛追评 second")]])
        self.fetch()
        self.assertEqual(self.sql("SELECT feed_id, content FROM watched_reviews WHERE rate_type='append' "
                                  "ORDER BY feed_id"),
                         [("m1", "千牛追评 first"), ("qn-append-B", "千牛追评 second")])
        # A 的同一条再来 → 仍归并到 m1 行（同一个独立 ID 才合并）
        self.now += timedelta(minutes=5)
        self.qn.load([[self.qn_with_append("m1", "qn-append-A", content="千牛追评 first")]])
        self.fetch()
        self.assertEqual(self.sql("SELECT feed_id, content FROM watched_reviews WHERE rate_type='append' "
                                  "ORDER BY feed_id"),
                         [("m1", "千牛追评 first"), ("qn-append-B", "千牛追评 second")])

    def test_taobao_alias_append_after_qianniu_first_does_not_steal_a_later_b(self):
        # 反方向：千牛 A 先入库 → 官网代用键 m1 归并到 A（记下 alias_feed_id=A）→ 千牛 B 独立入库
        self.qn.load([[self.qn_with_append("m1", "qn-append-A", content="千牛追评 first")]])
        self.fetch()
        self.assertEqual(self.sql("SELECT feed_id, alias_feed_id FROM watched_reviews WHERE rate_type='append'"),
                         [("qn-append-A", None)])
        self.now += timedelta(minutes=5)
        self.qn.fail("login")
        self.tb.load([taobao_review("m1", media_json="[]"),
                      taobao_review("m1", rate_type="append", parent_feed_id="m1", content="官网追评",
                                    media_json=self.image())],
                     anchors=[("1001", "m1")])
        self.fetch()
        self.assertEqual(self.sql("SELECT feed_id, content, alias_feed_id FROM watched_reviews "
                                  "WHERE rate_type='append'"),
                         [("qn-append-A", "千牛追评 first", "qn-append-A")])
        self.now += timedelta(minutes=5)
        self.qn.load([[self.qn_with_append("m1", "qn-append-B", content="千牛追评 second")]])
        self.fetch()
        self.assertEqual(self.sql("SELECT feed_id, content FROM watched_reviews WHERE rate_type='append' "
                                  "ORDER BY feed_id"),
                         [("qn-append-A", "千牛追评 first"), ("qn-append-B", "千牛追评 second")])
        # 官网代用键再来：多条追评时只认已确认过的那条（A），不新建重复行
        self.now += timedelta(minutes=5)
        self.qn.fail("login")
        self.tb.load([taobao_review("m1", media_json="[]"),
                      taobao_review("m1", rate_type="append", parent_feed_id="m1", content="官网追评",
                                    media_json=self.image())],
                     anchors=[("1001", "m1")])
        self.fetch()
        self.assertEqual(self.sql("SELECT feed_id, content FROM watched_reviews WHERE rate_type='append' "
                                  "ORDER BY feed_id"),
                         [("qn-append-A", "千牛追评 first"), ("qn-append-B", "千牛追评 second")])


class TaobaoScannerWiringTests(unittest.TestCase):
    """默认（真实千牛通道）下 _scan_taobao_live 延迟导入并调用 sibling 的 scan_taobao。"""

    def test_scan_taobao_live_passes_item_ids_and_instance_id(self):
        from miao import review_taobao
        scan = reviews.Scan("complete", [], [], True)
        with patch.object(review_taobao, "scan_taobao", return_value=scan) as fake:
            self.assertIs(reviews._scan_taobao_live(["1001", "1002"], instance_id="chrome-a"), scan)
            fake.assert_called_once_with(["1001", "1002"], instance_id="chrome-a")
            reviews._scan_taobao_live(["1001"])
            self.assertEqual(fake.call_args, unittest.mock.call(["1001"], instance_id=None))

    def test_scan_taobao_instance_id_is_keyword_only(self):
        """实测 scan_taobao 的 instance_id 是仅关键字参数：任何注入的官网工厂都按关键字调用。"""
        from miao import review_taobao
        import inspect
        params = inspect.signature(review_taobao.scan_taobao).parameters
        self.assertEqual(params["instance_id"].kind, inspect.Parameter.KEYWORD_ONLY)

        class KeywordOnlyFactory:
            calls = []

            def __call__(self, item_ids, *, instance_id=None):
                KeywordOnlyFactory.calls.append((tuple(item_ids), instance_id))
                return reviews.Scan("complete", [], [], True)

        factory = KeywordOnlyFactory()
        self.assertIs(reviews.ReviewService(Path("/nonexistent.sqlite"), taobao_factory=factory)
                      ._taobao_scanner(), factory)
        self.assertEqual(factory(["1"], instance_id="chrome-a").coverage, "complete")
        self.assertEqual(KeywordOnlyFactory.calls, [(("1",), "chrome-a")])

    def test_default_service_uses_live_scanner_only_with_default_transport(self):
        self.assertIs(reviews.ReviewService(Path("/nonexistent.sqlite"))._taobao_scanner(),
                      reviews._scan_taobao_live)
        custom = reviews.ReviewService(Path("/nonexistent.sqlite"), transport_factory=lambda b: None)
        self.assertIsNone(custom._taobao_scanner())


class TaobaoNotificationTextTests(unittest.TestCase):
    """暂停通知用通用描述：官网单独失败 / 无关注商品时不能说“千牛失败已回退官网”。"""

    def test_pause_notification_is_generic_and_never_claims_a_taobao_fallback(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "notify.sqlite"
            with write_connection(path) as conn:
                schema.ensure_miao_schema(conn)
            for reason in ("login", "risk"):
                with patch.object(server.notify, "dispatch_notification") as dispatch:
                    server._notify_review_sync_failure(path, "shop-a", "run-id", reason)
                self.assertEqual(dispatch.call_count, 1)
                args, kwargs = dispatch.call_args
                text = " ".join(str(part) for part in args[1:])
                self.assertEqual(kwargs["event"], "sync_failure")
                self.assertEqual(kwargs["scene"], "sync_failure")
                self.assertNotIn("淘宝官网", text)
                self.assertNotIn("千牛", text)
                self.assertNotIn("已回退", text)
                self.assertNotIn("回退官网", text)
                self.assertIn("评价采集已暂停", args[1])
                self.assertNotIn("shop-a", text)

    def test_pause_notification_text_follows_actual_source_and_attempt(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "notify.sqlite"
            with write_connection(path) as conn:
                schema.ensure_miao_schema(conn)
            cases = [
                (reviews.SyncFailure("login", source="qianniu", fallback_attempted=False),
                 ["千牛"], ["淘宝官网"]),
                (reviews.SyncFailure("login", source="taobao", fallback_attempted=True),
                 ["千牛", "淘宝官网", "已自动改用"], []),
                (reviews.SyncFailure("risk", source="taobao", fallback_attempted=False),
                 ["淘宝官网"], ["千牛"]),
                (reviews.SyncFailure("risk", source="qianniu", fallback_attempted=False),
                 ["千牛"], ["淘宝官网"]),
            ]
            for reason, must, must_not in cases:
                with self.subTest(reason=reason, source=reason.source):
                    with patch.object(server.notify, "dispatch_notification") as dispatch:
                        server._notify_review_sync_failure(path, "shop-a", "run-id", reason)
                    args = dispatch.call_args.args
                    text = args[1] + " " + args[2]
                    for part in must:
                        self.assertIn(part, text)
                    for part in must_not:
                        self.assertNotIn(part, text)


if __name__ == "__main__":
    unittest.main()
