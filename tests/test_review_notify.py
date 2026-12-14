"""评价待审提醒（场景 ID 仍是 negative_review）通知的离线 QA。

V1.1：按后端 alert_reason（media / non_positive / media_and_non_positive）渲染触发标签，
正文内手机号与长订单号遮盖，切换前的遗留批次不再补发。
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
        self.tmp = tmp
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
        self.db = self.make_db()

    # ---- 夹具 ----

    def make_db(self, *, alert_reason_column=True, stand_in_writer=False):
        """造一个标准库。

        alert_reason_column=False：模拟 V1.1 迁移前的旧库（没有这一列）。
        stand_in_writer=True：装一个替身触发器，代替 PR-1 的写入方补 alert_reason，
        让走真实采集链路（ReviewService）的用例也能带上原因。
        """
        folder = Path(tempfile.mkdtemp(dir=self.tmp.name))
        db = folder / "test.sqlite"
        with write_connection(db) as conn:
            ensure_miao_schema(conn)
            if alert_reason_column:
                conn.execute("ALTER TABLE review_alert_events ADD COLUMN alert_reason TEXT")
            # 替身：V1.1 的写入方（miao/reviews.py，PR-1）会在写事件时给出 alert_reason。
            # 本分支只改通知侧，所以用触发器按「有没有图 + 是否负面」补上，让真实采集链路也能跑通。
            if stand_in_writer:
                conn.execute("""
                    CREATE TRIGGER IF NOT EXISTS test_v11_alert_reason
                    AFTER INSERT ON review_alert_events
                    WHEN NEW.alert_reason IS NULL
                    BEGIN
                        UPDATE review_alert_events SET alert_reason = (
                            SELECT CASE
                                WHEN COALESCE(json_array_length(r.media_json), 0) > 0 AND r.emotion = 'negative'
                                    THEN 'media_and_non_positive'
                                WHEN COALESCE(json_array_length(r.media_json), 0) > 0 THEN 'media'
                                ELSE 'non_positive'
                            END
                            FROM watched_reviews r
                            WHERE r.shop = NEW.shop AND r.feed_id = NEW.feed_id AND r.rate_type = NEW.rate_type
                        )
                        WHERE shop = NEW.shop AND feed_id = NEW.feed_id AND rate_type = NEW.rate_type;
                    END
                """)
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
        return db

    def time(self, *, hours=0, minutes=0, seconds=0):
        return stamp(self.now + timedelta(hours=hours, minutes=minutes, seconds=seconds))

    def send(self, instance, title, body, **kwargs):
        if self.fail_next:
            self.fail_next -= 1
            return {"ok": False, "error": "合成渠道错误"}
        self.deliveries.append((instance["id"], title, body, kwargs.get("subtitle")))
        return {"ok": True}

    def configure(self, *instances, db=None):
        notify.save_notify_config(db or self.db, {"enabled": True, "channel_instances": [
            {"id": instance_id, "type": "bark", "scenes": scenes, "config": {"device_key": "synthetic"}}
            for instance_id, scenes in instances
        ]})

    def seed(self, rows, *, batch=BATCH, shop=SHOP, detected=None, reason="media", reasons=None, db=None):
        """reasons 按 feed_id 覆盖原因；reason=None 表示遗留行（alert_reason 为空）。"""
        target = db or self.db
        with write_connection(target) as conn:
            has_reason = "alert_reason" in {row[1] for row in conn.execute("PRAGMA table_info(review_alert_events)")}
            for row in rows:
                conn.execute(
                    f"INSERT OR REPLACE INTO watched_reviews({REVIEW_COLUMNS}) "
                    "VALUES(:shop,:feed_id,:rate_type,:item_id,:item_title,:parent_feed_id,:order_id,"
                    ":main_order_id,:buyer_masked,:emotion,:emotion_code,:labels_json,:content,:media_json,"
                    ":occurred_at,:append_days,:first_seen_at,:last_seen_at,:negative_first_seen_at,:handled_at,"
                    ":sort_at,:seller_replied)",
                    row,
                )
                value = (reasons or {}).get(row["feed_id"], reason)
                params = (row["shop"], row["feed_id"], row["rate_type"],
                          detected or row["occurred_at"] or self.time())
                if has_reason:
                    conn.execute(
                        "INSERT OR REPLACE INTO review_alert_events"
                        "(shop, feed_id, rate_type, detected_at, silent_reason, batch_key, alert_reason) "
                        "VALUES(?,?,?,?,NULL,?,?)",
                        (*params, batch, value),
                    )
                else:
                    conn.execute(
                        "INSERT OR REPLACE INTO review_alert_events"
                        "(shop, feed_id, rate_type, detected_at, silent_reason, batch_key) "
                        "VALUES(?,?,?,?,NULL,?)",
                        (*params, batch),
                    )
        return rows

    def ledger(self, db=None):
        with read_connection(db or self.db) as conn:
            return conn.execute(
                "SELECT shop, business_date, scene, event_key, instance_id, state, attempts "
                "FROM notification_delivery ORDER BY instance_id"
            ).fetchall()

    def notify_batch(self, batch=BATCH, shop=SHOP, db=None):
        outcome = notify.notify_review_batch(db or self.db, shop=shop, batch_key=batch)
        self.outcomes.append(outcome)
        return outcome

    # ---- 场景注册 ----

    def test_scene_registered_off_by_default(self):
        meta = next(item for item in notify.NOTIFY_SCENES if item["id"] == "negative_review")
        self.assertEqual(meta["name"], "评价待审提醒")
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
        self.assertIn("评价待审提醒", title)
        self.assertEqual(subtitle, "带图/视频 · 需人工审图 · 12-14 15:32")
        self.assertIn("商品：主推款", body)
        self.assertIn("类型：新评价", body)
        self.assertIn("触发：带图/视频 · 需人工审图", body)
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
        self.assertIn("类型：新追评", body)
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
        self.assertIn("含 7 条带图待审", subtitle)
        self.assertIn("主推款：4 条", body)
        self.assertIn("合成商品乙：3 条", body)
        self.assertEqual(len([line for line in body.splitlines() if line[:1].isdigit()]), 5)
        self.assertIn("另有 2 条评价", body)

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
        self.assertIn("评价待审提醒", outcome["reason"])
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
        self.db = self.make_db(stand_in_writer=True)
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
        self.db = self.make_db(stand_in_writer=True)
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
        self.db = self.make_db(stand_in_writer=True)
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
        self.assertEqual(preview["meta"]["name"], "评价待审提醒")
        self.assertIn("真实差评预览原文", preview["body"])
        self.assertIn("已去掉买家昵称与订单号", preview["body"])
        self.assertEqual([item["id"] for item in preview["subscribers"]], ["bark-a"])
        self.assertNotIn(PRIVATE_ORDER, preview["body"])
        self.assertNotIn(PRIVATE_NICK, preview["body"])

    def test_preview_falls_back_to_labelled_demo(self):
        preview = notify.build_scene_preview(self.db, "negative_review", SHOP)
        self.assertIn("演示样例", preview["body"])
        self.assertIn("本批 2 条", preview["title"])
        # 演示样例要同时展示「带图待审」与「非正面」，并演示纯带图无字的温和占位
        self.assertIn("含 1 条带图待审、1 条非正面", preview["subtitle"])
        self.assertIn("1. [带图/视频 · 需人工审图] （买家未填写文字评价）", preview["body"])
        self.assertIn("2. [非正面] 追评：用了一周就开线了", preview["body"])
        self.assertIn("示例商品 A", preview["body"])
        self.assertNotIn("http", preview["body"].replace(f"看板：{notify.BOARD_URL}", ""))

    # ---- V1.1：alert_reason 三种触发原因 ----

    def test_each_alert_reason_renders_its_own_label(self):
        cases = {
            "media": "带图/视频 · 需人工审图",
            "non_positive": "非正面",
            "media_and_non_positive": "带图/视频 + 非正面",
        }
        for reason, label in cases.items():
            with self.subTest(reason=reason):
                self.setUp()                      # 每种原因一个干净库
                self.configure(("bark-a", ["negative_review"]))
                self.seed([review_row(f"f-{reason}", occurred_at=self.time())], reason=reason)
                self.notify_batch()
                self.assertEqual(len(self.deliveries), 1)
                _, _, body, subtitle = self.deliveries[0]
                self.assertEqual(subtitle, f"{label} · 12-14 15:32")
                self.assertIn(f"触发：{label}", body)

    def test_mixed_batch_counts_each_reason_and_labels_every_excerpt(self):
        self.configure(("bark-a", ["negative_review"]))
        rows = [
            review_row("m-1", content="带图一", occurred_at=self.time(minutes=1)),
            review_row("m-2", content="带图二", occurred_at=self.time(minutes=2)),
            review_row("n-1", content="非正面一", occurred_at=self.time(minutes=3)),
            review_row("b-1", item=ITEM_B, title="合成商品乙", content="两者都有",
                       occurred_at=self.time(minutes=4)),
        ]
        self.seed(rows, reasons={"m-1": "media", "m-2": "media", "n-1": "non_positive",
                                 "b-1": "media_and_non_positive"})
        self.notify_batch()
        _, title, body, subtitle = self.deliveries[0]
        self.assertIn("本批 4 条", title)
        self.assertIn("含 2 条带图待审、1 条非正面、1 条带图且非正面", subtitle)
        self.assertIn("[带图/视频 · 需人工审图] 带图一", body)
        self.assertIn("[非正面] 非正面一", body)
        self.assertIn("[带图/视频 + 非正面] 两者都有", body)

    def test_media_only_review_without_text_uses_placeholder(self):
        self.configure(("bark-a", ["negative_review"]))
        self.seed([review_row("img-1", content=None, occurred_at=self.time())], reason="media")
        self.notify_batch()
        body = self.deliveries[0][2]
        self.assertIn("触发：带图/视频 · 需人工审图", body)
        self.assertIn("含 2 张图", body)
        self.assertIn("（买家未填写文字评价）", body)

    def test_body_masks_mobile_and_long_order_number(self):
        self.configure(("bark-a", ["negative_review"]))
        self.seed([review_row(
            "priv-1",
            content="联系我 13812345678，订单 123456789012345678，货不对板",
            occurred_at=self.time(),
        )], reason="non_positive")
        self.notify_batch()
        body = self.deliveries[0][2]
        self.assertIn("138****5678", body)
        self.assertIn("（订单号已隐藏）", body)
        self.assertNotIn("13812345678", body)
        self.assertNotIn("123456789012345678", body)
        self.assertIn("货不对板", body)

    def test_unmaskable_long_number_falls_back_to_board_hint(self):
        self.configure(("bark-a", ["negative_review"]))
        self.seed([review_row("priv-2", content="卡号 6222021234567890123456789 转错了",
                              occurred_at=self.time())], reason="non_positive")
        self.notify_batch()
        body = self.deliveries[0][2]
        self.assertIn("（正文含敏感信息，请打开看板查看）", body)
        self.assertNotIn("622202", body)
        self.assertNotIn("转错了", body)

    # ---- V1.1：旧规则遗留批次阻断 ----

    def test_legacy_batch_with_empty_reason_is_not_delivered(self):
        self.configure(("bark-a", ["negative_review"]))
        self.seed([review_row("old-1", occurred_at=self.time())], reason=None)
        outcome = self.notify_batch()
        self.assertTrue(outcome["skipped"])
        self.assertIn("切换前的旧规则", outcome["reason"])
        self.assertEqual(self.deliveries, [])
        self.assertEqual(self.ledger(), [])

    def test_unknown_legacy_marker_is_blocked_but_new_rows_in_same_batch_deliver(self):
        self.configure(("bark-a", ["negative_review"]))
        rows = [
            review_row("mix-old", content="旧官方情感判定的差评", occurred_at=self.time(minutes=1)),
            review_row("mix-new", content="新规则该提醒的差评", occurred_at=self.time(minutes=2)),
        ]
        self.seed(rows, reasons={"mix-old": "official_negative", "mix-new": "non_positive"})
        self.notify_batch()
        self.assertEqual(len(self.deliveries), 1)
        body = self.deliveries[0][2]
        self.assertIn("新规则该提醒的差评", body)
        self.assertNotIn("旧官方情感判定的差评", body)

    def test_pending_legacy_batch_is_not_retried(self):
        self.configure(("bark-a", ["negative_review"]))
        # 切换前留下的 pending 批次：账本里还有一行没投出去
        self.seed([review_row("legacy-1", occurred_at=self.time(minutes=-30))],
                  batch="run-legacy", detected=self.time(minutes=-30), reason=None)
        with write_connection(self.db) as conn:
            conn.execute(
                "INSERT INTO notification_delivery"
                "(shop, business_date, scene, event_key, instance_id, payload_json, state, updated_at) "
                "VALUES(?,?,?,?,?,?,'pending',?)",
                (SHOP, "2026-12-14", "negative_review", "run-legacy", "bark-a",
                 json.dumps(["旧标题", "旧副标题", "旧正文", "timeSensitive"], ensure_ascii=False), self.time()),
            )
        # 新批次正常推送时，重领投递也不能把这条旧批次补出去
        self.seed([review_row("new-1", occurred_at=self.time())], batch="run-new", reason="media")
        self.notify_batch(batch="run-new")
        self.assertEqual(len(self.deliveries), 1)
        self.assertIn("评价待审提醒 · 主推款", self.deliveries[0][1])   # 只推了新批次
        self.assertNotIn("旧标题", self.deliveries[0][1])
        states = {row[3]: row[5] for row in self.ledger()}
        self.assertEqual(states["run-legacy"], "pending")     # 没被重领，也没被补发
        self.assertEqual(states["run-new"], "sent")

    def test_database_without_alert_reason_column_still_delivers(self):
        old = self.make_db(alert_reason_column=False)          # V1.1 迁移前的旧库
        self.configure(("bark-a", ["negative_review"]), db=old)
        self.seed([review_row("pre-1", occurred_at=self.time())], db=old)
        self.notify_batch(db=old)
        self.assertEqual(len(self.deliveries), 1)
        self.assertIn("触发：待人工审阅", self.deliveries[0][2])
        self.assertEqual([row[5] for row in self.ledger(db=old)], ["sent"])

    def test_preview_uses_real_alert_reason(self):
        self.configure(("bark-a", ["negative_review"]))
        self.seed([review_row("pv-1", content="预览用的非正面原文", occurred_at=self.time())],
                  reason="non_positive")
        preview = notify.build_scene_preview(self.db, "negative_review", SHOP)
        self.assertIn("触发：非正面", preview["body"])
        self.assertIn("预览用的非正面原文", preview["body"])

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
