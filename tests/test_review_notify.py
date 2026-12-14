"""关注商品新差评（negative_review）通知的离线 QA。

昵称、订单号、评价原文与图片地址全部是合成数据；不联网、不发任何真实推送。
"""
import json
from contextlib import ExitStack, contextmanager
from datetime import datetime, timedelta
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer
from pathlib import Path
import sqlite3
import tempfile
import threading
import time
import unittest
from unittest.mock import Mock, patch
from urllib.parse import quote

from miao import notify, reviews, server
from miao.collection_lock import collection_is_busy
from miao.config import CN
from miao.db import read_connection, write_connection
from miao.schema import ensure_miao_schema

SHOP = "合成店铺"
OTHER_SHOP = "第二合成店铺"
ITEM = "1001"
ITEM_B = "1002"
NOW = datetime(2026, 12, 14, 15, 32, tzinfo=CN)
BATCH = "run-a"
LONG = "尺码偏小，洗一次就变形了。" * 20          # 260 字，用来验证 120 字截断
PRIVATE_ORDER = "99887766554433"
PRIVATE_NICK = "a***b"


def stamp(value: datetime) -> str:
    return value.astimezone(CN).isoformat(timespec="microseconds")


def review_row(feed, *, item=ITEM, rate_type="main", content="合成差评原文", media=None,
               occurred_at=None, parent=None, emotion="negative", title="合成商品甲",
               order_id=PRIVATE_ORDER, buyer=PRIVATE_NICK):
    return {
        "shop": SHOP, "feed_id": feed, "rate_type": rate_type, "item_id": item, "item_title": title,
        "parent_feed_id": parent, "order_id": order_id, "main_order_id": order_id,
        "buyer_masked": buyer, "emotion": emotion, "emotion_code": "13",
        "labels_json": "[]", "content": content,
        "media_json": json.dumps(media if media is not None else [
            {"type": "image", "thumbnail_url": "https://img.example.invalid/a.jpg",
             "url": "https://img.example.invalid/a.jpg"},
            {"type": "image", "thumbnail_url": "https://img.example.invalid/b.jpg",
             "url": "https://img.example.invalid/b.jpg"},
        ], ensure_ascii=False),
        "occurred_at": occurred_at, "append_days": 2 if rate_type == "append" else None,
        "first_seen_at": occurred_at, "last_seen_at": occurred_at,
        "negative_first_seen_at": occurred_at, "handled_at": None,
        "sort_at": occurred_at or stamp(NOW), "seller_replied": None,
    }


REVIEW_COLUMNS = (
    "shop, feed_id, rate_type, item_id, item_title, parent_feed_id, order_id, main_order_id, buyer_masked, "
    "emotion, emotion_code, labels_json, content, media_json, occurred_at, append_days, first_seen_at, "
    "last_seen_at, negative_first_seen_at, handled_at, sort_at, seller_replied"
)


class MockTransport:
    """PR-B 的取数接口替身：按页回放合成回包。"""

    def __init__(self, tenant="tenant-a", instance="chrome-a"):
        self.evidence = reviews.Identity(tenant, instance, "shared-operator")
        self.pages = []
        self.calls = []

    def identity(self):
        return self.evidence

    def page(self, current):
        self.calls.append(current)
        return self.pages[current - 1]

    def load(self, pages, *, total=None, facts=None):
        self.calls.clear()
        self.pages = [reviews.PageReply(self.envelope(i, rows, total), self.evidence, self.evidence, facts or {})
                      for i, rows in enumerate(pages, 1)]

    @contextmanager
    def open(self, binding):
        yield self

    @staticmethod
    def envelope(page, rows, total=None):
        return {"ret": ["SUCCESS::调用成功"], "data": {"data": {
            "dataSource": rows,
            "pagination": {"current": page, "pageSize": 20, "total": len(rows) if total is None else total},
        }}}


def source_row(feed, *, item=ITEM, at=None, content="合成差评原文", title="合成商品甲"):
    return {
        "itemInfo": {"itemId": item, "title": title, "link": "https://example.invalid/"},
        "orderInfo": {"mainOrderId": int(PRIVATE_ORDER), "orderId": PRIVATE_ORDER},
        "userInfo": {"userName": PRIVATE_NICK},
        "rateContent": {"mainRate": {"feedId": feed, "content": content, "date": at}, "appendRate": None},
        "emotionType": {"status": "13"},
    }


class ReviewNotifyTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.db = Path(tmp.name) / "test.sqlite"
        self.now = NOW
        self.deliveries = []
        self.outcomes = []
        self.fail_next = 0
        test = self

        class Clock(datetime):
            @classmethod
            def now(cls, tz=None):
                return test.now.astimezone(tz) if tz else test.now.replace(tzinfo=None)

        stack = ExitStack()
        self.addCleanup(stack.close)
        for module in (notify, server, reviews):
            stack.enter_context(patch.object(module, "datetime", Clock))
        stack.enter_context(patch.object(notify, "urlopen", side_effect=AssertionError("network is disabled")))
        self.sender = stack.enter_context(patch.object(notify, "_send_instance", side_effect=self.send))

        with write_connection(self.db) as conn:
            ensure_miao_schema(conn)
            conn.executemany(
                "INSERT INTO watched_items(shop, item_id, alias, title, enabled, added_at) VALUES(?,?,?,?,1,?)",
                [(SHOP, ITEM, "主推款", "合成商品甲", self.time(hours=-120)),
                 (SHOP, ITEM_B, "", "合成商品乙", self.time(hours=-120)),
                 (OTHER_SHOP, ITEM, "另一店", "合成商品甲", self.time(hours=-120))],
            )
            for shop in (SHOP, OTHER_SHOP):
                conn.execute("INSERT OR IGNORE INTO review_sync_state(shop) VALUES(?)", (shop,))
                conn.execute(
                    "UPDATE review_sync_state SET enabled=1, enabled_at=?, baseline_at=NULL WHERE shop=?",
                    (self.time(hours=-48), shop),
                )

    # ---- 夹具 ----

    def time(self, *, hours=0, minutes=0, seconds=0):
        return stamp(self.now + timedelta(hours=hours, minutes=minutes, seconds=seconds))

    def send(self, instance, title, body, **kwargs):
        if self.fail_next:
            self.fail_next -= 1
            return {"ok": False, "error": "合成渠道错误"}
        self.deliveries.append((instance["id"], title, body, kwargs.get("subtitle")))
        return {"ok": True}

    def configure(self, *instances):
        notify.save_notify_config(self.db, {"enabled": True, "channel_instances": [
            {"id": instance_id, "type": "bark", "scenes": scenes, "config": {"device_key": "synthetic"}}
            for instance_id, scenes in instances
        ]})

    def seed(self, rows, *, batch=BATCH, shop=SHOP, detected=None):
        with write_connection(self.db) as conn:
            for row in rows:
                conn.execute(
                    f"INSERT OR REPLACE INTO watched_reviews({REVIEW_COLUMNS}) "
                    "VALUES(:shop,:feed_id,:rate_type,:item_id,:item_title,:parent_feed_id,:order_id,"
                    ":main_order_id,:buyer_masked,:emotion,:emotion_code,:labels_json,:content,:media_json,"
                    ":occurred_at,:append_days,:first_seen_at,:last_seen_at,:negative_first_seen_at,:handled_at,"
                    ":sort_at,:seller_replied)",
                    row,
                )
                conn.execute(
                    "INSERT OR REPLACE INTO review_alert_events(shop, feed_id, rate_type, detected_at, silent_reason, batch_key) "
                    "VALUES(?,?,?,?,NULL,?)",
                    (row["shop"], row["feed_id"], row["rate_type"], detected or row["occurred_at"] or self.time(), batch),
                )
        return rows

    def ledger(self):
        with read_connection(self.db) as conn:
            return conn.execute(
                "SELECT shop, business_date, scene, event_key, instance_id, state, attempts "
                "FROM notification_delivery ORDER BY instance_id"
            ).fetchall()

    def notify_batch(self, batch=BATCH, shop=SHOP):
        outcome = notify.notify_review_batch(self.db, shop=shop, batch_key=batch)
        self.outcomes.append(outcome)
        return outcome

    # ---- 场景注册 ----

    def test_scene_registered_off_by_default(self):
        meta = next(item for item in notify.NOTIFY_SCENES if item["id"] == "negative_review")
        self.assertEqual(meta["name"], "关注商品新差评")
        self.assertEqual([item["id"] for item in notify.NOTIFY_SCENES][-1], "negative_review")
        self.assertEqual(len(notify.NOTIFY_SCENES), 5)
        self.assertNotIn("negative_review", notify.DEFAULT_INSTANCE_SCENES)
        # 新建渠道实例默认不勾选
        cfg = notify.save_notify_config(self.db, {"enabled": True, "channel_instances": [
            {"id": "fresh", "type": "bark", "config": {"device_key": "synthetic"}},
        ]})
        self.assertNotIn("negative_review", cfg["channel_instances"][0]["scenes"])
        # 显式勾选后保留
        cfg = notify.save_notify_config(self.db, {"enabled": True, "channel_instances": [
            {"id": "fresh", "type": "bark", "scenes": ["negative_review"], "config": {"device_key": "synthetic"}},
        ]})
        self.assertEqual(cfg["channel_instances"][0]["scenes"], ["negative_review"])

    # ---- 文案 ----

    def test_single_review_keeps_original_text_and_media_count(self):
        self.configure(("bark-main", ["negative_review"]))
        self.seed([review_row("f-1", content="实物与描述不符，做工粗糙", occurred_at=self.time())])
        self.notify_batch()
        self.assertEqual(len(self.deliveries), 1)
        _, title, body, subtitle = self.deliveries[0]
        self.assertIn("主推款", title)
        self.assertIn("新负面评价", subtitle)
        self.assertIn("商品：主推款", body)
        self.assertIn("类型：新负面评价", body)
        self.assertIn("含 2 张图", body)
        self.assertIn("实物与描述不符，做工粗糙", body)
        self.assertNotIn("…", body)
        self.assertIn("12-14 15:32", body)
        self.assertIn("看板：", body)

    def test_append_review_is_labelled_as_append(self):
        self.configure(("bark-main", ["negative_review"]))
        self.seed([review_row("f-2", rate_type="append", parent="f-1", content="追评：还是有问题",
                              occurred_at=self.time())])
        self.notify_batch()
        _, _, body, subtitle = self.deliveries[0]
        self.assertIn("新负面追评", subtitle)
        self.assertIn("追评：还是有问题", body)

    def test_long_review_truncated_at_120_chars_with_ellipsis(self):
        self.configure(("bark-main", ["negative_review"]))
        self.seed([review_row("f-3", content=LONG, occurred_at=self.time())])
        self.notify_batch()
        body = self.deliveries[0][2]
        excerpt = body.split("—— 买家原文 ——\n", 1)[1].split("\n看板：", 1)[0]
        self.assertTrue(excerpt.endswith("…"))
        self.assertEqual(len(excerpt), 121)
        self.assertEqual(excerpt[:-1], LONG[:120])
        self.assertNotIn(LONG[120:], body)

    def test_empty_content_uses_gentle_placeholder(self):
        self.configure(("bark-main", ["negative_review"]))
        self.seed([review_row("f-4", content=None, occurred_at=self.time())])
        self.notify_batch()
        self.assertIn("（买家未填写文字评价）", self.deliveries[0][2])

    def test_batch_groups_by_item_and_shows_at_most_five_excerpts(self):
        self.configure(("bark-main", ["negative_review"]))
        rows = [review_row(f"f-{index}", content=f"第{index}条合成差评",
                           occurred_at=self.time(minutes=index)) for index in range(1, 5)]
        rows += [review_row(f"g-{index}", item=ITEM_B, title="合成商品乙", content=f"乙店第{index}条",
                            occurred_at=self.time(minutes=index)) for index in range(1, 4)]
        self.seed(rows)
        self.notify_batch()
        _, title, body, subtitle = self.deliveries[0]
        self.assertIn("本批 7 条", title)
        self.assertIn("2 个商品", subtitle)
        self.assertIn("主推款：4 条", body)
        self.assertIn("合成商品乙：3 条", body)
        self.assertEqual(len([line for line in body.splitlines() if line[:1].isdigit()]), 5)
        self.assertIn("另有 2 条差评", body)

    def test_message_never_leaks_buyer_order_or_media_urls(self):
        self.configure(("bark-main", ["negative_review"]))
        self.seed([review_row("f-5", content="合成差评原文", occurred_at=self.time()),
                   review_row("f-6", item=ITEM_B, title="合成商品乙", content="第二条合成差评",
                              occurred_at=self.time(minutes=1))])
        self.notify_batch()
        title, body, subtitle = self.deliveries[0][1], self.deliveries[0][2], self.deliveries[0][3]
        for text in (title, body, subtitle):
            self.assertNotIn(PRIVATE_ORDER, text)
            self.assertNotIn(PRIVATE_NICK, text)
            self.assertNotIn("img.example.invalid", text)
            self.assertNotIn("http", text.replace("看板：http://127.0.0.1:4320/", ""))

    def test_video_media_counted_separately(self):
        self.configure(("bark-main", ["negative_review"]))
        self.seed([review_row("f-7", occurred_at=self.time(), media=[
            {"type": "video", "thumbnail_url": "https://img.example.invalid/v.jpg",
             "url": "https://img.example.invalid/v.mp4"},
            {"type": "image", "thumbnail_url": "https://img.example.invalid/i.jpg",
             "url": "https://img.example.invalid/i.jpg"},
        ])])
        self.notify_batch()
        self.assertIn("含 1 张图、1 个视频", self.deliveries[0][2])

    # ---- 批次、去重、窗口 ----

    def test_one_delivery_per_instance_per_batch(self):
        self.configure(("bark-a", ["negative_review"]), ("feishu-b", ["negative_review"]),
                       ("bark-c", ["hourly_report"]))
        self.seed([review_row("f-8", occurred_at=self.time())])
        self.notify_batch()
        self.notify_batch()
        self.assertEqual([row[0] for row in self.deliveries], ["bark-a", "feishu-b"])
        self.assertEqual(self.ledger(), [
            (SHOP, "2026-12-14", "negative_review", BATCH, "bark-a", "sent", 1),
            (SHOP, "2026-12-14", "negative_review", BATCH, "feishu-b", "sent", 1),
        ])

    def test_unsubscribed_or_globally_disabled_stays_silent(self):
        self.configure(("bark-a", ["hourly_report"]))
        self.seed([review_row("f-9", occurred_at=self.time())])
        outcome = self.notify_batch()
        self.assertTrue(outcome["skipped"])
        self.assertIn("关注商品新差评", outcome["reason"])
        self.assertEqual(self.deliveries, [])
        self.assertEqual(self.ledger(), [])
        notify.save_notify_config(self.db, {"enabled": False})
        self.assertIsNone(self.notify_batch())

    def test_retry_inside_window_then_stops_after_90_minutes(self):
        self.configure(("bark-a", ["negative_review"]))
        self.seed([review_row("f-10", occurred_at=self.time())])
        self.fail_next = 1
        self.notify_batch()
        self.assertEqual(self.ledger()[0][5], "failed")

        self.now += timedelta(minutes=89)          # 89 分钟：仍在窗口内，允许重试
        self.notify_batch()
        self.assertEqual(self.ledger()[0][5], "sent")
        self.assertEqual(len(self.deliveries), 1)

        # 另一个批次检测于 89 分钟前，投递失败；再过 2 分钟就超过 90 分钟，必须停止补发
        self.seed([review_row("f-11", occurred_at=self.time(minutes=-89))],
                  batch="run-late", detected=self.time(minutes=-89))
        self.fail_next = 1
        self.notify_batch(batch="run-late")
        self.now += timedelta(minutes=2)
        outcome = self.notify_batch(batch="run-late")
        self.assertTrue(outcome["skipped"])
        self.assertIn("90 分钟", outcome["reason"])
        self.assertEqual(len(self.deliveries), 1)
        self.assertEqual([(row[3], row[5]) for row in self.ledger()], [(BATCH, "sent"), ("run-late", "failed")])

    def test_restart_drains_pending_batch_inside_window(self):
        self.configure(("bark-a", ["negative_review"]))
        self.seed([review_row("f-12", occurred_at=self.time())])
        self.fail_next = 1
        self.notify_batch()                        # 第一次失败，账本留在 failed
        self.assertEqual(self.ledger()[0][5], "failed")

        self.now += timedelta(minutes=10)          # 模拟服务重启：新批次、旧批次还在窗口内
        self.notify_batch(batch="run-b")
        self.assertEqual([row[3] for row in self.ledger()], [BATCH])
        self.assertEqual(self.ledger()[0][5], "sent")
        self.assertEqual(len(self.deliveries), 1)

    def test_uncertain_delivery_is_not_retried(self):
        self.configure(("bark-a", ["negative_review"]))
        self.seed([review_row("f-13", occurred_at=self.time())])

        def explode(instance, title, body, **kwargs):
            raise RuntimeError("合成异常")

        self.sender.side_effect = explode
        self.notify_batch()
        self.assertEqual(self.ledger()[0][5], "uncertain")
        self.sender.side_effect = self.send
        self.now += timedelta(minutes=5)
        self.notify_batch()
        self.assertEqual(self.ledger()[0][5], "uncertain")
        self.assertEqual(self.deliveries, [])

    def test_other_shop_and_disabled_item_are_never_notified(self):
        self.configure(("bark-a", ["negative_review"]))
        self.seed([review_row("f-14", occurred_at=self.time())], shop=OTHER_SHOP)
        with write_connection(self.db) as conn:
            conn.execute("UPDATE watched_items SET enabled=0 WHERE shop=? AND item_id=?", (SHOP, ITEM))
        self.seed([review_row("f-15", occurred_at=self.time())])
        outcome = self.notify_batch()
        self.assertTrue(outcome["skipped"])
        self.assertEqual(self.deliveries, [])

    # ---- 采集完成钩子 ----

    def test_baseline_run_is_silent_then_new_review_notifies(self):
        self.configure(("bark-a", ["negative_review"]))
        bridge = MockTransport()
        service = reviews.ReviewService(
            self.db, transport_factory=bridge.open, clock=lambda: self.now,
            on_run_complete=server._notify_review_run_complete,
        )
        reviews.bind_shop(self.db, shop=SHOP, tenant_id="tenant-a", instance_id="chrome-a")

        # 首次建基线：只落基线，不产生可投递事件
        baseline = source_row("base-1", at=int(self.now.timestamp() * 1000))
        bridge.load([[baseline]])
        service.start(SHOP)
        self.wait_idle()
        self.assertEqual(
            self.sql("SELECT silent_reason FROM review_alert_events ORDER BY feed_id"), [("baseline",)],
        )
        self.assertEqual(self.deliveries, [])
        self.assertEqual(self.ledger(), [])

        # 第二次采集出现新差评：立刻推送
        self.now += timedelta(minutes=5)
        bridge.load([[source_row("new-1", at=int(self.now.timestamp() * 1000), content="新差评：掉色严重"), baseline]])
        service.start(SHOP)
        self.wait_idle()
        self.assertEqual(len(self.deliveries), 1)
        self.assertIn("新差评：掉色严重", self.deliveries[0][2])
        self.assertIn("时间：12-14 15:37", self.deliveries[0][2])
        self.assertEqual(self.sql("SELECT occurred_at FROM watched_reviews WHERE feed_id='new-1'"), [(self.time(),)])
        self.assertEqual([(row[3], row[5]) for row in self.ledger()], [(self.last_run(), "sent")])

    def test_row_level_negative_alerts_once_for_each_mixed_review(self):
        self.configure(("bark-a", ["negative_review"]))
        bridge = MockTransport()
        service = reviews.ReviewService(
            self.db, transport_factory=bridge.open, clock=lambda: self.now,
            on_run_complete=server._notify_review_run_complete,
        )
        reviews.bind_shop(self.db, shop=SHOP, tenant_id="tenant-a", instance_id="chrome-a")
        old_time = self.now - timedelta(hours=72)
        original = source_row("known-main", at=int(old_time.timestamp() * 1000), content="较早主评")
        original["emotionType"]["status"] = "11"
        recent_time = self.now - timedelta(hours=2)
        recent = source_row("known-mixed", at=int(recent_time.timestamp() * 1000), content="短期转负主评")
        recent["emotionType"]["status"] = "11"
        recent["rateContent"]["appendRate"] = {"feedId": "known-append", "content": "较早追评"}
        bridge.load([[original, recent]], facts={("known-mixed", "main"): reviews.ReviewFacts("positive")})
        service.start(SHOP)
        self.wait_idle()
        self.assertEqual(self.deliveries, [])

        self.now += timedelta(minutes=5)
        changed = source_row("known-main", at=int(old_time.timestamp() * 1000), content="较早主评")
        changed["rateContent"]["appendRate"] = {"feedId": "new-append", "days": 3, "content": "新追评原文"}
        fresh = source_row("new-main", at=int(self.now.timestamp() * 1000), content="新主评原文")
        fresh["rateContent"]["appendRate"] = {"feedId": "unattributed-append", "content": "归因未知的追评"}
        undated = source_row("no-date", content="缺失时间的评价")
        undated["rateContent"]["appendRate"] = {"feedId": "no-date-append"}
        recent["emotionType"]["status"] = "13"
        batch = [fresh, undated, changed, recent]
        bridge.load([batch])
        service.start(SHOP)
        self.wait_idle()
        self.assertEqual(len(self.deliveries), 1)
        title, body = self.deliveries[0][1:3]
        self.assertIn("本批 3 条", title)
        self.assertIn("新追评原文", body)
        self.assertIn("新主评原文", body)
        self.assertIn("短期转负主评", body)
        for excluded in ("较早主评", "较早追评", "归因未知的追评", "缺失时间的评价", PRIVATE_ORDER, PRIVATE_NICK):
            self.assertNotIn(excluded, body)
        self.assertEqual(self.sql(
            "SELECT feed_id, rate_type, silent_reason FROM review_alert_events ORDER BY feed_id"), [
                ("known-mixed", "main", None), ("new-append", "append", None), ("new-main", "main", None),
                ("no-date", "main", "historical_or_unproven"),
            ])

        self.now += timedelta(minutes=5)
        changed["rateContent"]["appendRate"] = None
        bridge.load([batch])
        service.start(SHOP)
        self.wait_idle()
        self.assertEqual(len(self.deliveries), 1)
        self.assertEqual(self.sql("SELECT COUNT(*) FROM review_alert_events"), [(4,)])

    def test_duplicate_collection_of_same_batch_delivers_once(self):
        self.configure(("bark-a", ["negative_review"]))
        bridge = MockTransport()
        service = reviews.ReviewService(
            self.db, transport_factory=bridge.open, clock=lambda: self.now,
            on_run_complete=server._notify_review_run_complete,
        )
        reviews.bind_shop(self.db, shop=SHOP, tenant_id="tenant-a", instance_id="chrome-a")
        bridge.load([[source_row("base-2", at=self.time())]],
                    facts={("base-2", "main"): reviews.ReviewFacts("negative")})
        service.start(SHOP)
        self.wait_idle()

        self.now += timedelta(minutes=5)
        bridge.load([[source_row("new-2", at=self.time(), content="重复采集验证"), source_row("base-2", at=self.time())]],
                    facts={("new-2", "main"): reviews.ReviewFacts("negative"),
                           ("base-2", "main"): reviews.ReviewFacts("negative")})
        service.start(SHOP)
        self.wait_idle()
        first = self.last_run()
        notify.notify_review_batch(self.db, shop=SHOP, batch_key=first)
        self.assertEqual(len(self.deliveries), 1)
        self.assertEqual(len(self.ledger()), 1)

    # ---- 预览与试推 ----

    def test_preview_uses_recent_real_review(self):
        self.seed([review_row("f-16", content="真实差评预览原文", occurred_at=self.time())])
        self.configure(("bark-a", ["negative_review"]))
        preview = notify.build_scene_preview(self.db, "negative_review", SHOP)
        self.assertEqual(preview["scene"], "negative_review")
        self.assertEqual(preview["meta"]["name"], "关注商品新差评")
        self.assertIn("真实差评预览原文", preview["body"])
        self.assertIn("已去掉买家昵称与订单号", preview["body"])
        self.assertEqual([item["id"] for item in preview["subscribers"]], ["bark-a"])
        self.assertNotIn(PRIVATE_ORDER, preview["body"])
        self.assertNotIn(PRIVATE_NICK, preview["body"])

    def test_preview_falls_back_to_labelled_demo(self):
        preview = notify.build_scene_preview(self.db, "negative_review", SHOP)
        self.assertIn("演示样例", preview["body"])
        self.assertIn("示例商品", preview["title"])

    def test_preview_and_test_endpoints(self):
        self.configure(("bark-a", ["negative_review"]))
        self.seed([review_row("f-17", content="接口预览原文", occurred_at=self.time())])
        http = ThreadingHTTPServer(("127.0.0.1", 0), server.make_handler(self.db))
        worker = threading.Thread(target=http.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True)
        worker.start()
        self.addCleanup(http.server_close)
        self.addCleanup(worker.join, 2)
        self.addCleanup(http.shutdown)

        def request(path, body=None):
            conn = HTTPConnection("127.0.0.1", http.server_port, timeout=3)
            try:
                if body is None:
                    conn.request("GET", path)
                else:
                    conn.request("POST", path, body=json.dumps(body), headers={"Content-Type": "application/json"})
                response = conn.getresponse()
                return response.status, json.load(response)
            finally:
                conn.close()

        status, preview = request(f"/api/notify/preview?scene=negative_review&shop={quote(SHOP)}")
        self.assertEqual(status, 200)
        self.assertEqual(set(preview), {"scene", "meta", "title", "subtitle", "body", "level", "subscribers"})
        self.assertIn("接口预览原文", preview["body"])

        status, tested = request("/api/notify/test", {
            "mode": "scene", "channel_id": "bark-a", "scene": "negative_review", "shop": SHOP,
        })
        self.assertEqual(status, 200)
        self.assertTrue(tested["ok"])
        self.assertEqual([row[0] for row in self.deliveries], ["bark-a"])
        self.assertIn("接口预览原文", self.deliveries[0][2])
        self.assertEqual(self.ledger(), [])          # 试推独立于自动投递账本

    # ---- 辅助 ----

    def sql(self, query, params=()):
        with read_connection(self.db) as conn:
            return conn.execute(query, params).fetchall()

    def last_run(self):
        return self.sql("SELECT last_run_id FROM review_sync_state WHERE shop=?", (SHOP,))[0][0]

    def wait_idle(self):
        deadline = time.monotonic() + 5
        while collection_is_busy(self.db):
            if time.monotonic() >= deadline:
                self.fail("评价采集线程没有在时限内结束")
            time.sleep(0.01)


if __name__ == "__main__":
    unittest.main()
