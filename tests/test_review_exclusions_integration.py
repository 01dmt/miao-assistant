"""离线集成回归：评价管理「按店铺订单号排除名单」端到端契约。

覆盖：排除名单 API（校验 / 去重 / 前导零 / 店铺隔离）、主单与子单精确匹配、
追评继承主评订单与排除状态、淘宝回退缺号进入待补单号及千牛补号后重判、
空名单保持旧逻辑、列表筛选 / 计数 / 游标 / hide_default、批量通过、AI 自动与手动、
已排除 / 待补单号保留 AI 结果与处理状态、媒体与负面提醒、失败重试与移出名单不补发历史。

全部使用临时 SQLite、假千牛 transport、假淘宝官网 scan、假 AI 分类与假通知渠道；
不联网、不访问真实店铺/数据库/推送服务，也不触碰 localhost:4320。
"""
from __future__ import annotations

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
from urllib.parse import urlencode

from miao import ai, notify, reviews, schema, server
from miao.collection_lock import collection_is_busy
from miao.config import CN
from miao.db import immediate_transaction, read_connection, write_connection

SHOP = "合成旗舰店"
SHOP_B = "另一合成店"
SHOP_TB = "官网回退合成店"
ITEM = "1001"
ITEM_B = "1002"
ORDER_19 = "1234567890123456789"
ORDER_32 = "9" * 32


def _envelope(page, rows, total=None):
    return {"ret": ["SUCCESS::调用成功"], "data": {"data": {
        "dataSource": rows,
        "pagination": {"current": page, "pageSize": 20, "total": len(rows) if total is None else total},
    }}}


def qn_row(feed, item=ITEM, *, at=None, main_order=ORDER_19, order="9988",
           content="合成评价", media=None, append=None):
    main = {"feedId": feed, "content": content, "date": at}
    if media:
        main["mediaList"] = [{"thumbnail": url} for url in media]
    order_info = {}
    if main_order is not None:
        order_info["mainOrderId"] = main_order
    if order is not None:
        order_info["orderId"] = order
    append_rate = None
    if append is not None:
        append_rate = {
            "feedId": append.get("feed_id", feed + "-append"),
            "content": append.get("content", "合成追评"),
            "days": append.get("days", "2"),
        }
        if append.get("media"):
            append_rate["mediaList"] = [{"thumbnail": url} for url in append["media"]]
    return {
        "itemInfo": {"itemId": item, "title": "合成商品", "link": "https://example.invalid/"},
        "orderInfo": order_info,
        "userInfo": {"userName": "a***b"},
        "rateContent": {"mainRate": main, "appendRate": append_rate},
        "emotionType": {"status": None},
    }


def tb_review(feed, item=ITEM, *, order_id=None, main_order_id=None, content="官网合成评价",
              occurred_at=None, media=None, rate_type="main", parent_feed_id=None):
    media_json = json.dumps([
        {"type": "image", "thumbnail_url": url, "url": url} for url in (media or [])
    ], ensure_ascii=False)
    return reviews.Review({
        "item_id": item, "item_title": "合成商品",
        "order_id": order_id, "main_order_id": main_order_id, "buyer_masked": "a***b",
        "feed_id": feed, "rate_type": rate_type, "parent_feed_id": parent_feed_id,
        "emotion_code": None, "labels_json": "[]", "content": content,
        "media_json": media_json, "occurred_at": occurred_at, "append_days": None,
    }, date_only=False)


class FakeQianniu:
    """千牛全店取数替身：按页回放；身份随 open(binding) 动态匹配，支持多店。"""

    def __init__(self):
        self.pages = []
        self.error = None
        self.calls = []
        self.opens = []
        self.evidence = reviews.Identity("tenant-a", "chrome-a", "shared-operator")

    def load(self, pages):
        self.error = None
        self.pages = [list(rows) for rows in pages]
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
        payload = _envelope(current, self.pages[current - 1])
        return reviews.PageReply(payload, self.evidence, self.evidence, {})

    @contextmanager
    def open(self, binding):
        self.opens.append(binding)
        self.evidence = reviews.Identity(binding.tenant_id or "tenant-a",
                                         binding.instance_id, "shared-operator")
        yield self


class FakeTaobao:
    """淘宝官网 scan_taobao 替身。"""

    def __init__(self):
        self.calls = []
        self.result = None
        self.error = None

    def __call__(self, item_ids, *, instance_id=None):
        self.calls.append((list(item_ids), instance_id))
        if self.error is not None:
            raise self.error
        return self.result

    def load(self, reviews_, *, coverage="complete", anchors=None,
             scanned_first_page=True, empty_items=()):
        self.error = None
        self.result = reviews.Scan(coverage, anchors or [], list(reviews_),
                                   scanned_first_page, tuple(empty_items))

    def fail(self, code):
        self.error = reviews.ReviewFailure(code)


class ReviewExclusionIntegrationTests(unittest.TestCase):
    def setUp(self):
        tmp = self.enterContext(tempfile.TemporaryDirectory())
        self.path = Path(tmp) / "exclusions.sqlite"
        self.now = datetime.now(CN) + timedelta(seconds=5)
        self.qn = FakeQianniu()
        self.tb = FakeTaobao()
        self.error_hook = Mock()
        self.deliveries = []
        self.fail_next = 0
        self.service = reviews.ReviewService(
            self.path, transport_factory=self.qn.open, taobao_factory=self.tb,
            on_sync_failure=self.error_hook, clock=lambda: self.now,
            on_run_complete=self._on_run_complete,
        )
        self.addCleanup(self.wait_idle)
        self.enterContext(patch.object(notify, "urlopen",
                                       side_effect=AssertionError("network is disabled")))
        self.sender = self.enterContext(patch.object(notify, "_send_instance", side_effect=self.send))
        with write_connection(self.path) as conn:
            schema.ensure_miao_schema(conn)
            conn.executemany("""
                INSERT INTO watched_items(shop, item_id, alias, title, enabled, added_at)
                VALUES (?, ?, ?, ?, 1, ?)
            """, [
                (SHOP, ITEM, "主推款", "合成商品甲", self.time(hours=-120)),
                (SHOP, ITEM_B, "", "合成商品乙", self.time(hours=-120)),
                (SHOP_B, ITEM, "另一店主推", "合成商品甲", self.time(hours=-120)),
                (SHOP_TB, ITEM, "官网款", "合成商品甲", self.time(hours=-120)),
            ])

    # ---- 夹具 ----

    def time(self, *, hours=0, minutes=0):
        return (self.now + timedelta(hours=hours, minutes=minutes)).isoformat()

    def sql(self, query, params=()):
        with read_connection(self.path, row_factory=sqlite3.Row) as conn:
            return conn.execute(query, params).fetchall()

    def wait_idle(self):
        deadline = time.monotonic() + 5
        while collection_is_busy(self.path):
            if time.monotonic() >= deadline:
                self.fail("review worker stayed busy")
            time.sleep(0.01)

    def run_fetch(self, shop=SHOP):
        # _worker 在 lease.close 之后才调用 _notify_batch / process_pending，
        # 仅等 collection_is_busy 消失可能提前返回，导致测试离开 mock 后后台仍在跑。
        # 短暂包装真实 _worker，用 Event 精确等待它完整返回（不靠 sleep 猜测）。
        done = threading.Event()
        original_worker = self.service._worker

        def wrapped_worker(*args, **kwargs):
            try:
                return original_worker(*args, **kwargs)
            finally:
                done.set()

        with patch.object(self.service, "_worker", wrapped_worker):
            started = self.service.start(shop)
            self.assertIsNotNone(started, "review fetch was not accepted")
            run_id = started["run_id"]
            self.assertTrue(done.wait(5), "review worker did not finish")
        self.wait_idle()
        return run_id, reviews.get_config(self.path, shop)

    def bind(self, shop=SHOP, tenant="tenant-a", instance="chrome-a"):
        reviews.bind_shop(self.path, shop=shop, tenant_id=tenant, instance_id=instance)

    def configure_ai(self):
        ai.save_ai_config(self.path, {
            "provider_instances": [{
                "id": "review-ai", "type": "deepseek", "enabled": True,
                "config": {"api_key": "synthetic-classifier-key", "model": "fixture-model"},
            }],
            "scene_bindings": {"review_sentiment": "review-ai"},
        })

    def configure_notify(self):
        notify.save_notify_config(self.path, {
            "enabled": True,
            "channel_instances": [{
                "id": "bark-main", "type": "bark", "scenes": ["negative_review"],
                "config": {"device_key": "synthetic"},
            }],
        })

    def ai_patches(self, labels="positive", calls=None):
        runtime = {"ai_ready": True, "effective_model": "fixture-model"}

        def classify(db, texts, runtime_):
            if calls is not None:
                calls.append(list(texts))
            return {i: labels for i in range(len(texts))}

        return (
            patch.object(ai, "get_review_sentiment_runtime", return_value=runtime),
            patch.object(ai, "classify_review_sentiment", side_effect=classify),
        )

    def send(self, instance, title, body, **kwargs):
        if self.fail_next:
            self.fail_next -= 1
            return {"ok": False, "error": "合成渠道错误"}
        self.deliveries.append((instance["id"], title, body, kwargs.get("subtitle")))
        return {"ok": True}

    def _on_run_complete(self, db_path, shop, batch_key, coverage):
        notify.notify_review_batch(db_path, shop=shop, batch_key=batch_key)

    def http(self):
        request = getattr(self, "_http_request", None)
        if request is not None:
            return request
        httpd = ThreadingHTTPServer(
            ("127.0.0.1", 0), server.make_handler(self.path, review_service=self.service),
        )
        worker = threading.Thread(target=httpd.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True)
        worker.start()
        self.addCleanup(httpd.server_close)
        self.addCleanup(worker.join, 2)
        self.addCleanup(httpd.shutdown)

        def request(path, body=None):
            conn = HTTPConnection("127.0.0.1", httpd.server_port, timeout=3)
            try:
                if body is not None:
                    conn.request("POST", path, body=json.dumps(body),
                                 headers={"Content-Type": "application/json"})
                else:
                    conn.request("GET", path)
                response = conn.getresponse()
                return response.status, json.load(response)
            finally:
                conn.close()

        self._http_request = request
        return request

    # ---- API 与列表查询辅助 ----

    def get_exclusions(self, shop):
        return self.http()("/api/reviews/exclusions?" + urlencode({"shop": shop}))

    def post_exclusions(self, shop, action, order_ids):
        return self.http()("/api/reviews/exclusions", {
            "shop": shop, "action": action, "order_ids": order_ids,
        })

    def add_exclusions(self, shop, *order_ids):
        status, data = self.post_exclusions(shop, "add", list(order_ids))
        self.assertEqual(status, 200, data)
        return data

    def remove_exclusions(self, shop, *order_ids):
        status, data = self.post_exclusions(shop, "remove", list(order_ids))
        self.assertEqual(status, 200, data)
        return data

    def list_reviews(self, shop=SHOP, **params):
        query = {"shop": shop, **{key: str(value) for key, value in params.items()}}
        status, data = self.http()("/api/reviews?" + urlencode(query))
        self.assertEqual(status, 200, data)
        return data

    def statuses(self, shop=SHOP):
        page = self.list_reviews(shop, filter="all", handled="all", hide_default=0, limit=100)
        return {(item["feed_id"], item["rate_type"]): item["order_status"] for item in page["items"]}

    def ledger(self):
        return self.sql(
            "SELECT shop, business_date, scene, event_key, instance_id, state, attempts, payload_json "
            "FROM notification_delivery ORDER BY event_key, instance_id"
        )

    # ---- 1. 排除名单 API ----

    def test_exclusions_api_validation_trim_dedupe_leading_zero_and_isolation(self):
        status, empty = self.get_exclusions(SHOP)
        self.assertEqual(status, 200)
        self.assertEqual(set(empty), {"shop", "order_ids"})
        self.assertEqual(empty, {"shop": SHOP, "order_ids": []})

        status, added = self.post_exclusions(
            SHOP, "add", [" 000123 ", "000123", ORDER_19, ORDER_32, "7"],
        )
        self.assertEqual(status, 200, added)
        self.assertEqual(set(added), {"shop", "order_ids", "changed"})
        self.assertEqual(added["shop"], SHOP)
        self.assertEqual(added["changed"], 4)
        self.assertEqual(added["order_ids"], sorted(["000123", ORDER_19, ORDER_32, "7"]))

        status, again = self.post_exclusions(SHOP, "add", ["000123", "999"])
        self.assertEqual((status, again["changed"]), (200, 1))
        self.assertIn("999", again["order_ids"])
        self.assertEqual(again["order_ids"], sorted(again["order_ids"]))

        status, removed = self.post_exclusions(SHOP, "remove", ["999", "999", "888"])
        self.assertEqual((status, removed["changed"]), (200, 1))
        self.assertNotIn("999", removed["order_ids"])

        # 店铺隔离：另一家店的名单互不影响。
        status, other = self.get_exclusions(SHOP_B)
        self.assertEqual((status, other), (200, {"shop": SHOP_B, "order_ids": []}))
        self.post_exclusions(SHOP_B, "add", ["555"])
        self.assertEqual(self.get_exclusions(SHOP_B)[1]["order_ids"], ["555"])
        self.assertEqual(self.get_exclusions(SHOP)[1]["order_ids"],
                         sorted(["000123", ORDER_19, ORDER_32, "7"]))

        before = self.get_exclusions(SHOP)[1]["order_ids"]
        invalid_bodies = [
            {"shop": SHOP, "action": "add", "order_ids": []},
            {"shop": SHOP, "action": "add", "order_ids": ["1"] * 501},
            {"shop": SHOP, "action": "add", "order_ids": ["1" * 33]},
            {"shop": SHOP, "action": "add", "order_ids": ["abc"]},
            {"shop": SHOP, "action": "add", "order_ids": ["１２３"]},
            {"shop": SHOP, "action": "add", "order_ids": [123]},
            {"shop": SHOP, "action": "add", "order_ids": ["  "]},
            {"shop": SHOP, "action": "add", "order_ids": ["ok", "bad"]},
            {"shop": SHOP, "action": "delete", "order_ids": ["1"]},
            {"shop": SHOP, "action": "add", "order_ids": ["1"], "extra": 1},
            {"shop": "", "action": "add", "order_ids": ["1"]},
            {"shop": " " + SHOP, "action": "add", "order_ids": ["1"]},
            {"shop": SHOP + "\n", "action": "add", "order_ids": ["1"]},
            {"shop": SHOP, "action": "add", "order_ids": "123"},
            {"shop": SHOP, "action": "add"},
            ["not", "a", "dict"],
        ]
        for body in invalid_bodies:
            with self.subTest(body=body):
                self.assertEqual(self.http()("/api/reviews/exclusions", body)[0], 400)
        self.assertEqual(self.get_exclusions(SHOP)[1]["order_ids"], before)

        for query in ("", "shop=", urlencode({"shop": SHOP, "bad": 1}),
                      urlencode([("shop", SHOP), ("shop", SHOP_B)])):
            with self.subTest(query=query):
                self.assertEqual(self.http()("/api/reviews/exclusions?" + query)[0], 400)

        # 500 条整批接受，32 位与 1 位边界均可用。
        ids500 = [f"{index:04d}" for index in range(500)]
        status, big = self.post_exclusions(SHOP_B, "add", ids500)
        self.assertEqual((status, big["changed"]), (200, 500))
        self.assertEqual(len(big["order_ids"]), 501)

    # ---- 2. 主单 / 子单精确匹配与跨店隔离 ----

    def test_main_and_sub_order_exact_match_and_cross_shop_isolation(self):
        self.bind(SHOP, "tenant-a", "chrome-a")
        self.bind(SHOP_B, "tenant-b", "chrome-b")
        self.add_exclusions(SHOP, ORDER_19, "000123")
        self.qn.load([[
            qn_row("main-match", main_order=ORDER_19, order="9988", content="主单命中",
                   at=self.time(minutes=-4)),
            qn_row("sub-match", main_order="4444444444444444444", order="000123", content="子单命中",
                   at=self.time(minutes=-3)),
            qn_row("prefix-nomatch", main_order=ORDER_19[:-1], order="123", content="前缀不算",
                   at=self.time(minutes=-2)),
            qn_row("other-order", item=ITEM_B, main_order="555", order="666", content="普通评价",
                   at=self.time(minutes=-1)),
        ]])
        self.run_fetch(SHOP)

        self.qn.load([[
            qn_row("other-shop", main_order=ORDER_19, order="000123", content="跨店不生效",
                   at=self.time(minutes=-1)),
        ]])
        self.run_fetch(SHOP_B)

        self.assertEqual(self.statuses(SHOP), {
            ("main-match", "main"): "excluded",
            ("sub-match", "main"): "excluded",
            ("prefix-nomatch", "main"): "normal",
            ("other-order", "main"): "normal",
        })
        self.assertEqual(self.statuses(SHOP_B), {("other-shop", "main"): "normal"})

        page = self.list_reviews(SHOP, filter="all", handled="all", hide_default=0)
        by_id = {item["feed_id"]: item for item in page["items"]}
        self.assertEqual(by_id["main-match"]["main_order_id"], ORDER_19)
        self.assertEqual(by_id["sub-match"]["order_id"], "000123")
        self.assertTrue(all("order_status" in item for item in page["items"]))

        excluded = self.list_reviews(SHOP, filter="excluded", handled="all", hide_default=0)
        self.assertEqual({item["feed_id"] for item in excluded["items"]}, {"main-match", "sub-match"})
        self.assertTrue(all(item["order_status"] == "excluded" for item in excluded["items"]))
        awaiting = self.list_reviews(SHOP, filter="awaiting_order", handled="all", hide_default=0)
        self.assertEqual(awaiting["items"], [])
        actionable = self.list_reviews(SHOP, filter="actionable", handled="unhandled", hide_default=0)
        self.assertEqual({item["feed_id"] for item in actionable["items"]},
                         {"prefix-nomatch", "other-order"})
        counts = self.list_reviews(SHOP, filter="all", handled="unhandled")["counts"]
        self.assertEqual(counts["unhandled_actionable"], 2)
        self.assertEqual(counts["unhandled_pending"], 2)
        self.assertNotIn("excluded", counts)
        self.assertNotIn("awaiting_order", counts)

        other_counts = self.list_reviews(SHOP_B, filter="all", handled="unhandled")["counts"]
        self.assertEqual(other_counts["unhandled_actionable"], 1)

    # ---- 3. 追评继承主评订单与排除状态 ----

    def test_append_inherits_parent_order_and_exclusion(self):
        self.add_exclusions(SHOP_TB, "1111111111111111111")
        at = self.time()
        self.tb.load([
            tb_review("p-excluded", order_id="222", main_order_id="1111111111111111111",
                      content="父主评已排除", occurred_at=at),
            tb_review("a-excluded", rate_type="append", parent_feed_id="p-excluded",
                      content="追评继承排除", occurred_at=at),
            tb_review("p-normal", order_id="333", main_order_id="444", content="父主评正常",
                      occurred_at=at),
            tb_review("a-normal", rate_type="append", parent_feed_id="p-normal",
                      content="追评继承正常", occurred_at=at),
            tb_review("p-missing", content="父主评缺号", occurred_at=at),
            tb_review("a-missing", rate_type="append", parent_feed_id="p-missing",
                      content="追评继承缺号", occurred_at=at),
            tb_review("a-orphan", rate_type="append", parent_feed_id="ghost",
                      content="无主评追评缺号", occurred_at=at),
        ])
        self.run_fetch(SHOP_TB)

        self.assertEqual(self.statuses(SHOP_TB), {
            ("p-excluded", "main"): "excluded",
            ("a-excluded", "append"): "excluded",
            ("p-normal", "main"): "normal",
            ("a-normal", "append"): "normal",
            ("p-missing", "main"): "awaiting_order",
            ("a-missing", "append"): "awaiting_order",
            ("a-orphan", "append"): "awaiting_order",
        })
        excluded = self.list_reviews(SHOP_TB, filter="excluded", handled="all", hide_default=0)
        self.assertEqual({item["feed_id"] for item in excluded["items"]},
                         {"p-excluded", "a-excluded"})
        awaiting = self.list_reviews(SHOP_TB, filter="awaiting_order", handled="all", hide_default=0)
        self.assertEqual({item["feed_id"] for item in awaiting["items"]},
                         {"p-missing", "a-missing", "a-orphan"})
        counts = self.list_reviews(SHOP_TB, filter="all", handled="unhandled")["counts"]
        self.assertEqual(counts["unhandled_actionable"], 2)
        self.assertEqual(counts["unhandled_pending"], 2)

    # ---- 4. 空名单保持旧逻辑，非空名单才进入待补单号 ----

    def test_empty_exclusion_list_keeps_missing_order_normal_until_list_added(self):
        at = self.time()
        self.tb.load([
            tb_review("empty-main", content="缺号主评", occurred_at=at),
            tb_review("empty-append", rate_type="append", parent_feed_id="empty-main",
                      content="缺号追评", occurred_at=at),
        ])
        self.run_fetch(SHOP_TB)
        self.assertEqual(self.statuses(SHOP_TB), {
            ("empty-main", "main"): "normal",
            ("empty-append", "append"): "normal",
        })
        self.assertEqual(self.list_reviews(SHOP_TB, filter="excluded", handled="all")["items"], [])
        self.assertEqual(self.list_reviews(SHOP_TB, filter="awaiting_order", handled="all")["items"], [])
        counts = self.list_reviews(SHOP_TB, filter="all", handled="unhandled")["counts"]
        self.assertEqual(counts["unhandled_actionable"], 2)

        self.add_exclusions(SHOP_TB, "999999")
        self.assertEqual(self.statuses(SHOP_TB), {
            ("empty-main", "main"): "awaiting_order",
            ("empty-append", "append"): "awaiting_order",
        })
        counts = self.list_reviews(SHOP_TB, filter="all", handled="unhandled")["counts"]
        self.assertEqual(counts["unhandled_actionable"], 0)

        self.remove_exclusions(SHOP_TB, "999999")
        self.assertEqual(self.statuses(SHOP_TB), {
            ("empty-main", "main"): "normal",
            ("empty-append", "append"): "normal",
        })

    # ---- 5. 淘宝回退缺号 → 待补单号；千牛补号后动态重判 ----

    def test_taobao_missing_order_awaiting_then_qianniu_backfill_reevaluates(self):
        self.add_exclusions(SHOP_TB, ORDER_19)
        at = self.time(minutes=-5)
        self.tb.load([
            tb_review("tb-main-excluded", content="缺号主评（后来命中）", occurred_at=at),
            tb_review("tb-append-excluded", rate_type="append", parent_feed_id="tb-main-excluded",
                      content="缺号追评（后来命中）", occurred_at=at),
            tb_review("tb-main-normal", content="缺号主评（补号后正常）", occurred_at=at),
        ])
        self.run_fetch(SHOP_TB)
        self.assertEqual(self.tb.calls, [(["1001"], None)])
        self.assertEqual(self.statuses(SHOP_TB), {
            ("tb-main-excluded", "main"): "awaiting_order",
            ("tb-append-excluded", "append"): "awaiting_order",
            ("tb-main-normal", "main"): "awaiting_order",
        })
        before = reviews.get_config(self.path, SHOP_TB)
        self.assertEqual(before["last_source"], "taobao")
        self.assertEqual(before["fallback_reason"], "binding_required")

        self.bind(SHOP_TB, "tenant-tb", "chrome-tb")
        at2 = self.time(minutes=-1)
        self.qn.load([[
            qn_row("tb-main-excluded", main_order=ORDER_19, order="777",
                   content="缺号主评（后来命中）", at=at2,
                   append={"feed_id": "tb-append-excluded", "content": "缺号追评（后来命中）"}),
            qn_row("tb-main-normal", main_order="8888888888888888888", order="999",
                   content="缺号主评（补号后正常）", at=at2),
        ]])
        self.run_fetch(SHOP_TB)
        self.assertEqual(self.qn.calls, [1])
        self.assertEqual(self.tb.calls, [(["1001"], None)])
        after = reviews.get_config(self.path, SHOP_TB)
        self.assertEqual((after["last_source"], after["fallback_reason"]), ("qianniu", None))
        self.assertEqual(self.statuses(SHOP_TB), {
            ("tb-main-excluded", "main"): "excluded",
            ("tb-append-excluded", "append"): "excluded",
            ("tb-main-normal", "main"): "normal",
        })
        rows = {row["feed_id"]: row for row in self.sql(
            "SELECT feed_id, main_order_id, order_id FROM watched_reviews WHERE shop=?", (SHOP_TB,),
        )}
        self.assertEqual(rows["tb-main-excluded"]["main_order_id"], ORDER_19)
        self.assertEqual(rows["tb-main-excluded"]["order_id"], "777")
        self.assertEqual(rows["tb-main-normal"]["main_order_id"], "8888888888888888888")
        excluded = self.list_reviews(SHOP_TB, filter="excluded", handled="all", hide_default=0)
        self.assertEqual({item["feed_id"] for item in excluded["items"]},
                         {"tb-main-excluded", "tb-append-excluded"})
        self.assertEqual(self.list_reviews(SHOP_TB, filter="awaiting_order", handled="all")["items"], [])

    # ---- 6. 列表筛选 / 计数 / hide_default / 游标 ----

    def test_filters_counts_hide_default_and_cursor_with_exclusions(self):
        self.bind(SHOP, "tenant-a", "chrome-a")
        self.qn.load([[
            qn_row("n-text", order="222", content="正常待识别评价", at=self.time(minutes=-7)),
            qn_row("n-media", order="333", content="   ", at=self.time(minutes=-6),
                   media=["https://example.invalid/n.jpg"]),
            qn_row("e-text", order="111", content="已排除待识别评价", at=self.time(minutes=-5)),
            qn_row("e-media", order="111", content="已排除带图文字", at=self.time(minutes=-4),
                   media=["https://example.invalid/e.jpg"]),
            qn_row("n-default", item=ITEM_B, order="444", content="此用户没有填写评价。",
                   at=self.time(minutes=-3)),
            qn_row("a-media", main_order=None, order=None, content="待补单号带图文字",
                   at=self.time(minutes=-2), media=["https://example.invalid/a.jpg"]),
            qn_row("h-excluded", order="111", content="已通过后排除", at=self.time(minutes=-1)),
        ]])
        self.run_fetch(SHOP)
        status, handled = self.http()("/api/reviews/handle", {
            "shop": SHOP, "feed_id": "h-excluded", "rate_type": "main", "handled": True,
        })
        self.assertEqual(status, 200, handled)
        self.assertTrue(handled["handled"])
        self.add_exclusions(SHOP, "111")

        self.assertEqual(self.statuses(SHOP), {
            ("n-text", "main"): "normal",
            ("n-media", "main"): "normal",
            ("e-text", "main"): "excluded",
            ("e-media", "main"): "excluded",
            ("n-default", "main"): "normal",
            ("a-media", "main"): "awaiting_order",
            ("h-excluded", "main"): "excluded",
        })

        counts = self.list_reviews(SHOP, filter="all", handled="unhandled")["counts"]
        self.assertEqual(counts["unhandled_actionable"], 2)
        self.assertEqual(counts["unhandled_pending"], 1)
        self.assertEqual(counts["unhandled_media"], 1)
        self.assertEqual(counts["unhandled_media_review"], 1)
        self.assertEqual(counts["unhandled_non_positive"], 0)
        self.assertEqual(counts["unhandled_default"], 1)
        self.assertEqual(counts["by_item"][ITEM]["unhandled_actionable"], 2)
        self.assertEqual(counts["by_item"][ITEM_B]["unhandled_actionable"], 0)

        def ids(**params):
            params.setdefault("hide_default", 0)
            params.setdefault("limit", 100)
            return [item["feed_id"] for item in
                    self.list_reviews(SHOP, **params)["items"]]

        self.assertEqual(set(ids(filter="actionable", handled="unhandled")), {"n-text", "n-media"})
        self.assertEqual(ids(filter="pending", handled="unhandled"), ["n-text"])
        self.assertEqual(ids(filter="media_review", handled="unhandled"), ["n-media"])
        self.assertEqual(ids(filter="negative", handled="unhandled"), [])
        self.assertEqual(ids(filter="excluded", handled="all"),
                         ["h-excluded", "e-media", "e-text"])
        self.assertEqual(ids(filter="excluded", handled="unhandled"), ["e-media", "e-text"])
        self.assertEqual(ids(filter="awaiting_order", handled="all"), ["a-media"])

        hidden = ids(filter="all", handled="all", hide_default=1)
        self.assertNotIn("n-default", hidden)
        self.assertEqual(set(hidden), {"n-text", "n-media", "e-text", "e-media", "a-media", "h-excluded"})
        shown = ids(filter="all", handled="all", hide_default=0)
        self.assertIn("n-default", shown)
        self.assertEqual(len(shown), 7)
        unhandled_all = ids(filter="all", handled="unhandled", hide_default=1)
        self.assertEqual(set(unhandled_all), {"n-text", "n-media", "e-text", "e-media", "a-media"})

        # 专属筛选分页：limit=1 连续翻页不漏不重。
        seen = []
        cursor = None
        for _ in range(3):
            params = {"filter": "excluded", "handled": "all", "hide_default": 0, "limit": 1}
            if cursor:
                params["cursor"] = cursor
            page = self.list_reviews(SHOP, **params)
            seen.extend(item["feed_id"] for item in page["items"])
            cursor = page.get("next_cursor")
        self.assertEqual(seen, ["h-excluded", "e-media", "e-text"])
        self.assertIsNone(cursor)

        # 游标绑定筛选 / handled / hide_default：换筛选串用必须 400。
        first = self.list_reviews(SHOP, filter="all", handled="all", hide_default=0, limit=1)
        self.assertTrue(first["next_cursor"])
        status, data = self.http()("/api/reviews?" + urlencode({
            "shop": SHOP, "filter": "excluded", "handled": "all", "hide_default": 0,
            "limit": 1, "cursor": first["next_cursor"],
        }))
        self.assertEqual(status, 400, data)

    # ---- 7. 批量通过跳过已排除 / 待补单号 ----

    def test_handle_all_skips_excluded_and_awaiting(self):
        self.bind(SHOP, "tenant-a", "chrome-a")
        self.qn.load([[
            qn_row("normal", order="222", content="正常待处理", at=self.time(minutes=-3)),
            qn_row("excluded", order="111", content="已排除待处理", at=self.time(minutes=-2)),
            qn_row("awaiting", main_order=None, order=None, content="待补单号待处理",
                   at=self.time(minutes=-1)),
        ]])
        self.run_fetch(SHOP)
        self.add_exclusions(SHOP, "111")

        page = self.list_reviews(SHOP, filter="all", handled="unhandled", hide_default=0)
        keys = [{"feed_id": item["feed_id"], "rate_type": item["rate_type"],
                 "review_version": item["review_version"]} for item in page["items"]]
        self.assertEqual({key["feed_id"] for key in keys}, {"normal", "excluded", "awaiting"})
        status, result = self.http()("/api/reviews/handle_all", {
            "shop": SHOP, "filter": "all", "keys": keys,
        })
        self.assertEqual(status, 200, result)
        self.assertEqual((result["requested"], result["updated"], result["already_handled"]), (3, 1, 0))
        self.assertEqual({item["feed_id"] for item in result["skipped"]}, {"excluded", "awaiting"})
        self.assertTrue(all(item.get("code") for item in result["skipped"]))
        handled = {row["feed_id"]: row["handled_at"] for row in self.sql(
            "SELECT feed_id, handled_at FROM watched_reviews WHERE shop=?", (SHOP,),
        )}
        self.assertIsNotNone(handled["normal"])
        self.assertIsNone(handled["excluded"])
        self.assertIsNone(handled["awaiting"])
        counts = self.list_reviews(SHOP, filter="all", handled="unhandled")["counts"]
        self.assertEqual(counts["unhandled_actionable"], 0)

        # 移出名单（名单清空）后恢复 normal 与批量处理资格。
        self.remove_exclusions(SHOP, "111")
        self.assertEqual(self.statuses(SHOP), {
            ("normal", "main"): "normal",
            ("excluded", "main"): "normal",
            ("awaiting", "main"): "normal",
        })
        page = self.list_reviews(SHOP, filter="actionable", handled="unhandled", hide_default=0)
        self.assertEqual({item["feed_id"] for item in page["items"]}, {"excluded", "awaiting"})
        keys = [{"feed_id": item["feed_id"], "rate_type": item["rate_type"],
                 "review_version": item["review_version"]} for item in page["items"]]
        status, result = self.http()("/api/reviews/handle_all", {
            "shop": SHOP, "filter": "actionable", "keys": keys,
        })
        self.assertEqual(status, 200, result)
        self.assertEqual((result["requested"], result["updated"]), (2, 2))
        self.assertEqual(result["skipped"], [])

    # ---- 8. AI 自动 / 手动跳过，移出名单后恢复 ----

    def test_auto_and_manual_ai_skip_excluded_and_awaiting_then_resume_after_removal(self):
        self.bind(SHOP, "tenant-a", "chrome-a")
        self.configure_ai()
        self.add_exclusions(SHOP, "111")
        self.qn.load([[
            qn_row("ai-normal", order="222", content="正常评价文字", at=self.time(minutes=-3)),
            qn_row("ai-excluded", order="111", content="已排除评价文字", at=self.time(minutes=-2)),
            qn_row("ai-awaiting", main_order=None, order=None, content="待补单号评价文字",
                   at=self.time(minutes=-1)),
        ]])
        calls = []
        patch_runtime, patch_classify = self.ai_patches("positive", calls)
        with patch_runtime, patch_classify:
            self.run_fetch(SHOP)
        self.assertEqual(calls, [["正常评价文字"]])
        rows = {row["feed_id"]: row for row in self.sql(
            "SELECT feed_id, sentiment, ai_attempted_at, ai_error_code, ai_classified_at "
            "FROM watched_reviews WHERE shop=?", (SHOP,),
        )}
        self.assertEqual(rows["ai-normal"]["sentiment"], "positive")
        self.assertIsNotNone(rows["ai-normal"]["ai_attempted_at"])
        for feed_id in ("ai-excluded", "ai-awaiting"):
            self.assertEqual(rows[feed_id]["sentiment"], "pending")
            self.assertIsNone(rows[feed_id]["ai_attempted_at"])
            self.assertIsNone(rows[feed_id]["ai_error_code"])
        counts = self.list_reviews(SHOP, filter="all", handled="unhandled")["counts"]
        self.assertEqual(counts["unhandled_actionable"], 0)
        self.assertEqual(counts["unhandled_pending"], 0)

        calls = []
        patch_runtime, patch_classify = self.ai_patches("positive", calls)
        with patch_runtime, patch_classify:
            status, result = self.http()("/api/reviews/reclassify", {"shop": SHOP})
        self.assertEqual(status, 200, result)
        self.assertEqual((result["scanned"], result["classified"]), (0, 0))
        self.assertEqual(calls, [])

        self.remove_exclusions(SHOP, "111")
        self.assertEqual(self.statuses(SHOP), {
            ("ai-normal", "main"): "normal",
            ("ai-excluded", "main"): "normal",
            ("ai-awaiting", "main"): "normal",
        })
        calls = []
        patch_runtime, patch_classify = self.ai_patches("positive", calls)
        with patch_runtime, patch_classify:
            status, result = self.http()("/api/reviews/reclassify", {"shop": SHOP})
        self.assertEqual(status, 200, result)
        self.assertEqual((result["scanned"], result["classified"], result["positive"]), (2, 2, 2))
        self.assertEqual(len(calls), 1)
        self.assertEqual(set(calls[0]), {"已排除评价文字", "待补单号评价文字"})
        rows = {row["feed_id"]: row for row in self.sql(
            "SELECT feed_id, sentiment FROM watched_reviews WHERE shop=?", (SHOP,),
        )}
        self.assertEqual(rows["ai-excluded"]["sentiment"], "positive")
        self.assertEqual(rows["ai-awaiting"]["sentiment"], "positive")
        counts = self.list_reviews(SHOP, filter="all", handled="unhandled")["counts"]
        self.assertEqual(counts["unhandled_actionable"], 0)

    # ---- 9. 排除 / 待补单号保留 AI 结果与处理状态 ----

    def test_excluded_and_awaiting_preserve_ai_result_and_handled_state(self):
        self.bind(SHOP, "tenant-a", "chrome-a")
        reviews.set_config(self.path, SHOP, True)
        self.configure_ai()
        self.qn.load([[
            qn_row("kept", order="111", content="带图待识别文字", at=self.time(),
                   media=["https://example.invalid/kept.jpg"]),
        ]])
        patch_runtime, patch_classify = self.ai_patches("non_positive")
        with patch_runtime, patch_classify:
            self.run_fetch(SHOP)

        query = """
            SELECT sentiment, alert_reason, review_version, ai_classified_at, ai_model,
                   content, media_json, handled_at
            FROM watched_reviews WHERE shop=? AND feed_id=? AND rate_type='main'
        """
        initial = dict(self.sql(query, (SHOP, "kept"))[0])
        self.assertEqual(initial["sentiment"], "non_positive")
        self.assertEqual(initial["alert_reason"], "media_and_non_positive")
        self.assertIsNotNone(initial["ai_classified_at"])
        self.assertEqual(initial["ai_model"], "fixture-model")
        self.assertIsNone(initial["handled_at"])

        status, handled = self.http()("/api/reviews/handle", {
            "shop": SHOP, "feed_id": "kept", "rate_type": "main", "handled": True,
        })
        self.assertEqual(status, 200, handled)
        after_handle = dict(self.sql(query, (SHOP, "kept"))[0])
        self.assertIsNotNone(after_handle["handled_at"])
        for key in ("sentiment", "alert_reason", "review_version", "ai_classified_at",
                    "ai_model", "content", "media_json"):
            self.assertEqual(after_handle[key], initial[key])

        self.add_exclusions(SHOP, "111")
        self.assertEqual(self.statuses(SHOP), {("kept", "main"): "excluded"})
        self.assertEqual(dict(self.sql(query, (SHOP, "kept"))[0]), after_handle)
        page = self.list_reviews(SHOP, filter="excluded", handled="all", hide_default=0)
        self.assertEqual([item["feed_id"] for item in page["items"]], ["kept"])
        self.assertTrue(page["items"][0]["handled"])
        self.assertEqual(page["items"][0]["sentiment"], "non_positive")
        self.assertEqual(
            self.list_reviews(SHOP, filter="excluded", handled="unhandled")["items"], [],
        )
        counts = self.list_reviews(SHOP, filter="all", handled="unhandled")["counts"]
        self.assertEqual(counts["unhandled_actionable"], 0)

        self.remove_exclusions(SHOP, "111")
        self.assertEqual(self.statuses(SHOP), {("kept", "main"): "normal"})
        self.assertEqual(dict(self.sql(query, (SHOP, "kept"))[0]), after_handle)
        page = self.list_reviews(SHOP, filter="all", handled="all", hide_default=0)
        self.assertEqual(page["items"][0]["order_status"], "normal")
        self.assertTrue(page["items"][0]["handled"])

    # ---- 10. 媒体 / 负面通知跳过已排除与待补单号 ----

    def test_media_and_negative_notifications_skip_excluded_and_awaiting(self):
        self.bind(SHOP, "tenant-a", "chrome-a")
        reviews.set_config(self.path, SHOP, True)
        self.configure_notify()
        self.qn.load([[qn_row("baseline", order="222", content="该用户未填写评价内容", at=self.time())]])
        self.run_fetch(SHOP)
        self.assertEqual(self.deliveries, [])

        self.now = self.now + timedelta(minutes=10)
        self.add_exclusions(SHOP, "111")
        self.configure_ai()
        at = self.time()
        self.qn.load([[
            qn_row("media-normal", order="222", content="", at=at,
                   media=["https://example.invalid/m1.jpg"]),
            qn_row("media-excluded", order="111", content="已排除带图文字", at=at,
                   media=["https://example.invalid/m2.jpg"]),
            qn_row("media-awaiting", main_order=None, order=None, content="待补单号带图文字",
                   at=at, media=["https://example.invalid/m3.jpg"]),
            qn_row("text-normal", order="333", content="正常差评文字", at=at),
            qn_row("text-excluded", order="111", content="已排除差评文字", at=at),
        ]])
        calls = []
        patch_runtime, patch_classify = self.ai_patches("non_positive", calls)
        with patch_runtime, patch_classify:
            self.run_fetch(SHOP)

        self.assertEqual(calls, [["正常差评文字"]])
        self.assertEqual(len(self.deliveries), 2)
        bodies = [body for _, _, body, _ in self.deliveries]
        joined = "\n".join(bodies)
        for forbidden in ("已排除带图文字", "待补单号带图文字", "已排除差评文字"):
            self.assertNotIn(forbidden, joined)
        self.assertTrue(any("（买家未填写文字评价）" in body and "含 1 张图" in body
                            for body in bodies))
        self.assertTrue(any("正常差评文字" in body for body in bodies))
        ledger = self.ledger()
        self.assertEqual(len(ledger), 2)
        self.assertTrue(all(row["state"] == "sent" for row in ledger))

        counts = self.list_reviews(SHOP, filter="all", handled="unhandled")["counts"]
        self.assertEqual(counts["unhandled_actionable"], 2)
        self.assertEqual(counts["unhandled_media"], 1)
        self.assertEqual(counts["unhandled_media_review"], 1)
        self.assertEqual(counts["unhandled_non_positive"], 1)
        self.assertEqual(counts["unhandled_pending"], 0)
        self.assertEqual(
            {item["feed_id"] for item in
             self.list_reviews(SHOP, filter="negative", handled="unhandled")["items"]},
            {"text-normal"},
        )
        self.assertEqual(
            {item["feed_id"] for item in
             self.list_reviews(SHOP, filter="media", handled="unhandled")["items"]},
            {"media-normal"},
        )

    # ---- 11. 失败重试刷新内容；移出名单不补发历史提醒 ----

    def test_notification_retry_omits_excluded_and_removal_does_not_replay_history(self):
        self.bind(SHOP, "tenant-a", "chrome-a")
        reviews.set_config(self.path, SHOP, True)
        self.configure_notify()
        self.qn.load([[qn_row("baseline", order="222", content="基线评价", at=self.time())]])
        self.run_fetch(SHOP)
        self.assertEqual(self.deliveries, [])

        self.now = self.now + timedelta(minutes=10)
        self.add_exclusions(SHOP, "111")
        at = self.time()
        self.qn.load([[
            qn_row("retry-a", order="222", content="重试正常评价A", at=at,
                   media=["https://example.invalid/a.jpg"]),
            qn_row("retry-b", order="333", content="重试排除评价B", at=at,
                   media=["https://example.invalid/b.jpg"]),
            qn_row("retry-missing", main_order=None, order=None, content="待补单号媒体",
                   at=at, media=["https://example.invalid/m.jpg"]),
        ]])
        self.fail_next = 1
        run_id, _ = self.run_fetch(SHOP)
        self.assertEqual(self.deliveries, [])
        ledger = self.ledger()
        self.assertEqual(len(ledger), 1)
        self.assertEqual((ledger[0]["state"], ledger[0]["attempts"]), ("failed", 1))
        payload = ledger[0]["payload_json"]
        self.assertIn("重试正常评价A", payload)
        self.assertIn("重试排除评价B", payload)
        self.assertNotIn("待补单号媒体", payload)

        self.add_exclusions(SHOP, "333")
        notify.notify_review_batch(self.path, shop=SHOP, batch_key=run_id)
        self.assertEqual(len(self.deliveries), 1)
        retried_body = self.deliveries[0][2]
        self.assertIn("重试正常评价A", retried_body)
        self.assertNotIn("重试排除评价B", retried_body)
        self.assertNotIn("待补单号媒体", retried_body)
        ledger = self.ledger()
        self.assertEqual(len(ledger), 1)
        self.assertEqual((ledger[0]["state"], ledger[0]["attempts"]), ("sent", 2))
        payload = ledger[0]["payload_json"]
        self.assertIn("重试正常评价A", payload)
        self.assertNotIn("重试排除评价B", payload)
        self.assertNotIn("待补单号媒体", payload)

        # 排除期间采集到的媒体评价不建可投递事件；移出名单后也不补发历史批次。
        self.add_exclusions(SHOP, "444")
        self.qn.load([[
            qn_row("hist-excluded", order="444", content="历史已排除媒体评价", at=self.time(),
                   media=["https://example.invalid/h.jpg"]),
        ]])
        hist_run_id, _ = self.run_fetch(SHOP)
        self.assertEqual(len(self.deliveries), 1)
        self.assertEqual(len(self.ledger()), 1)

        self.remove_exclusions(SHOP, "444")
        self.assertEqual(self.statuses(SHOP)[("hist-excluded", "main")], "normal")
        notify.notify_review_batch(self.path, shop=SHOP, batch_key=hist_run_id)
        self.assertEqual(len(self.deliveries), 1)
        self.assertEqual(len(self.ledger()), 1)

        # 移出后新采集到的评价照常提醒。
        self.qn.load([[
            qn_row("after-remove", order="444", content="移出后新评价", at=self.time(),
                   media=["https://example.invalid/n.jpg"]),
        ]])
        self.run_fetch(SHOP)
        self.assertEqual(len(self.deliveries), 2)
        latest_body = self.deliveries[-1][2]
        self.assertIn("移出后新评价", latest_body)
        self.assertNotIn("历史已排除媒体评价", latest_body)
        self.assertEqual(len(self.ledger()), 2)


if __name__ == "__main__":
    unittest.main()
