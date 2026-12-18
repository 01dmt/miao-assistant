"""离线 QA：评价 AI 自动识别（triage）与平台默认模板（schema v6 / is_default）。

覆盖本轮统一契约里 AI worker 负责的部分：

* 平台默认模板是**精确**匹配（真实样例「该用户未填写评价内容」/「此用户没有填写评价。」）；
  只是包含类似字样的真实短评 / 反馈不算，不能过滤；
* 平台默认模板（无媒体）不进 AI、不算待处理（sentiment='empty'，is_default=1，保留原文）；
  带图/视频的默认文案不送 AI 但仍是待复核（pending + media 事件）；
* 每次采集后（含首次基线手动拉取、监控关闭时的手动拉取），主评和追评的所有有效文字
  （无图或带图/视频）都自动送现有 review_sentiment 模型识别——**只送文字，不送媒体**；
* AI 未配置 / 失败 → 仍留待识别，可手动「AI 补识别」；
* 正面带图仍是 media 待复核；非正面带图优先非正面（sentiment=non_positive / alert_reason
  media_and_non_positive），且不重复提醒（同一条事件不新增、不二次投递）；正向纯文本静默；
* 历史 schema v5 → v6 迁移：is_default 用同一精确判定回填；历史 not_applicable 且有有效文字的
  未处理行 → pending 并排队（历史 51 条媒体文字可被下一次正常拉取自动判定或手动补），
  保留已有真实判定 / 处理状态 / 通知去重，迁移本身不调用模型；
* 首扫（首次基线）不补发通知；AI 判定也不会把首次基线的历史行变成提醒；
* 首扫和大量记录能排队、分批（每批 ≤ REVIEW_BATCH_SIZE），可取消（TaskCancelled）；
* v6 迁移 / 同版本缺列幂等。
"""
from contextlib import contextmanager
from datetime import datetime, timedelta
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer
import json
from pathlib import Path
import tempfile
import threading
import time
import unittest
from unittest.mock import patch
from urllib.parse import urlencode

from miao import ai, review_text, reviews, schema, server
from miao.collection_lock import collection_is_busy
from miao.config import CN
from miao.db import immediate_transaction, read_connection, write_connection

SHOP = "shop-a"
ITEM = "1001"


def row(feed, item=ITEM, *, at=None, append=None, content="合成评价"):
    return {
        "itemInfo": {"itemId": item, "title": "合成商品", "link": "https://example.invalid/"},
        "orderInfo": {"mainOrderId": 1234567890123456789, "orderId": "9988"},
        "userInfo": {"userName": "a***b"},
        "rateContent": {"mainRate": {"feedId": feed, "content": content, "date": at}, "appendRate": append},
        "emotionType": {"status": None},
        "private_field": "should never be saved",
    }


def append(feed, *, content="合成追评", media=None):
    return {"feedId": feed, "content": content, "days": "2", "mediaList": media or []}


def with_media(record, media=None):
    record["rateContent"]["mainRate"]["mediaList"] = media or [{"thumbnail": "https://example.invalid/image"}]
    return record


def envelope(page, rows, total=None):
    return {"ret": ["SUCCESS::调用成功"], "data": {"data": {
        "dataSource": rows,
        "pagination": {"current": page, "pageSize": 20, "total": len(rows) if total is None else total},
    }}}


class MockTransport:
    def __init__(self, tenant="tenant-a", instance="chrome-a"):
        self.evidence = reviews.Identity(tenant, instance, "shared-operator")
        self.pages = []
        self.calls = []
        self.opens = []

    def identity(self):
        return self.evidence

    def page(self, current):
        self.calls.append(current)
        return self.pages[current - 1]

    def load(self, pages):
        self.calls.clear()
        self.pages = [reviews.PageReply(envelope(i, rows), self.evidence, self.evidence, {})
                      for i, rows in enumerate(pages, 1)]

    @contextmanager
    def open(self, binding):
        self.opens.append(binding)
        yield self


class DefaultTemplateTextTests(unittest.TestCase):
    """平台默认模板是精确匹配：真实样例命中，包含类似字样的真实反馈不命中。"""

    def test_real_samples_and_typical_templates_match(self):
        for text in ("该用户未填写评价内容", "此用户没有填写评价。", "此用户没有填写评价",
                     " 该用户未填写评价内容。 ", "该用户未填写评价内容！", "系统默认评价"):
            self.assertTrue(review_text.is_default_review_text(text), text)

    def test_buyer_short_comments_and_feedback_containing_similar_wording_do_not_match(self):
        for text in (
            "该用户未填写评价内容，但是物流很快",  # 包含类似字样但还有真实反馈
            "此用户没有填写评价。质量很好",  # 模板句 + 真实反馈
            "好评", "物流很快，包装完好", "该用户未填写评价内容的商品很好用",
            "没有填写评价", "", "   ", "；",
        ):
            self.assertFalse(review_text.is_default_review_text(text), repr(text))

    def test_template_with_trailing_punctuation_still_matches_but_extra_text_does_not(self):
        self.assertTrue(review_text.is_default_review_text("此用户没有填写评价。"))
        self.assertTrue(review_text.is_default_review_text("此用户没有填写评价"))
        self.assertFalse(review_text.is_default_review_text("此用户没有填写评价。谢谢"))

    def test_has_effective_text_is_blank_only(self):
        self.assertTrue(review_text.has_effective_text(" 好评 "))
        self.assertTrue(review_text.has_effective_text("该用户未填写评价内容"))
        self.assertFalse(review_text.has_effective_text("   \t\n　"))
        self.assertFalse(review_text.has_effective_text(""))
        self.assertFalse(review_text.has_effective_text(None))
        self.assertFalse(review_text.has_effective_text(12))


class ReviewAiTriageTests(unittest.TestCase):
    def setUp(self):
        tmp = self.enterContext(tempfile.TemporaryDirectory())
        self.path = Path(tmp) / "triage.sqlite"
        self.now = datetime.now(CN) + timedelta(seconds=5)
        self.bridge = MockTransport()
        self.service = reviews.ReviewService(
            self.path, transport_factory=self.bridge.open, clock=lambda: self.now,
        )
        with write_connection(self.path) as conn:
            schema.ensure_miao_schema(conn)
            conn.executemany(
                "INSERT INTO watched_items(shop, item_id, enabled, added_at) VALUES (?, ?, 1, ?)",
                [(SHOP, ITEM, self.time(hours=-120)), (SHOP, "1002", self.time(hours=-120))],
            )
        reviews.bind_shop(self.path, shop=SHOP, tenant_id="tenant-a", instance_id="chrome-a")
        self.addCleanup(self.wait_idle)

    def time(self, *, hours=0, minutes=0):
        return (self.now + timedelta(hours=hours, minutes=minutes)).isoformat()

    def sql(self, query, params=()):
        with read_connection(self.path) as conn:
            return conn.execute(query, params).fetchall()

    def wait_idle(self):
        deadline = time.monotonic() + 4
        while collection_is_busy(self.path):
            if time.monotonic() >= deadline:
                self.fail("review worker stayed busy")
            time.sleep(0.01)

    def run_fetch(self):
        # _worker 在 lease.close 之后才执行 process_pending / AI 识别，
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
            started = self.service.start(SHOP)
            self.assertIsNotNone(started, "review fetch was not accepted")
            run_id = started["run_id"]
            self.assertTrue(done.wait(5), "review worker did not finish")
        self.wait_idle()
        return run_id

    def enable(self):
        return reviews.set_config(self.path, SHOP, True)

    def configure_ai(self):
        return ai.save_ai_config(self.path, {
            "provider_instances": [{"id": "review-ai", "type": "deepseek", "enabled": True,
                                    "config": {"api_key": "synthetic-classifier-key", "model": "fixture-model"}}],
            "scene_bindings": {"review_sentiment": "review-ai"},
        })

    def classify_runtime(self):
        return {"ai_ready": True, "effective_model": "fixture-model"}

    def events(self):
        return self.sql("SELECT feed_id, rate_type, silent_reason, alert_reason FROM review_alert_events "
                        "ORDER BY feed_id, rate_type")

    # ---- 自动识别的触发时机 -------------------------------------------

    def test_first_baseline_manual_fetch_auto_classifies_every_effective_text(self):
        """首次基线手动拉取时（刚开监控 → 没有基线）也要把所有有效文字自动识别。"""
        self.enable()
        self.configure_ai()
        page = [row("base-main", content="基线主评文字"),
                with_media(row("base-media", content="基线带图文字")),
                row("base-append-parent", content="基线主评文字（追评父）", append=append("base-append", content="基线追评文字"))]
        self.bridge.load([page])
        with patch.object(ai, "get_review_sentiment_runtime", return_value=self.classify_runtime()), \
                patch.object(ai, "classify_review_sentiment",
                             side_effect=lambda _db, texts, _rt: dict.fromkeys(range(len(texts)), "positive")) as classify:
            self.run_fetch()
        classify.assert_called_once()
        sent = classify.call_args.args[1]
        self.assertEqual(sorted(sent), sorted(["基线主评文字", "基线主评文字（追评父）", "基线带图文字", "基线追评文字"]))
        # 只送文字，不送媒体
        self.assertTrue(all("http" not in text for text in sent))
        self.assertEqual(self.sql("SELECT feed_id, sentiment FROM watched_reviews ORDER BY feed_id"),
                         [("base-append", "positive"), ("base-append-parent", "positive"),
                          ("base-main", "positive"), ("base-media", "positive")])
        # 首次基线仍静默 : 正向带图仍是待复核媒体事件，但不会在首次基线补发通知（基线静默）
        self.assertEqual(self.sql("SELECT feed_id, silent_reason FROM review_alert_events ORDER BY feed_id"),
                         [("base-media", "baseline")])

    def test_monitoring_disabled_manual_fetch_still_classifies(self):
        """监控关闭（无基线）手动拉取也能分类；不产生任何提醒。"""
        self.configure_ai()
        self.bridge.load([[row("disabled-1", content="关闭监控时的文字评价")]])
        with patch.object(ai, "get_review_sentiment_runtime", return_value=self.classify_runtime()), \
                patch.object(ai, "classify_review_sentiment", return_value={0: "non_positive"}) as classify:
            self.run_fetch()
        classify.assert_called_once()
        self.assertEqual(self.sql("SELECT sentiment FROM watched_reviews WHERE feed_id='disabled-1'"),
                         [("non_positive",)])
        self.assertEqual(self.events(), [])

    def test_unconfigured_ai_leaves_pending_and_manual_reclassify_works(self):
        """未配置 AI → 有效文字留待识别；配置后可手动「AI 补识别」补上。"""
        self.enable()
        self.bridge.load([[row("base", content="基线评价")]])
        self.run_fetch()  # 未配置 AI → 待识别
        self.assertEqual(self.sql("SELECT sentiment FROM watched_reviews WHERE feed_id='base'"), [("pending",)])
        self.configure_ai()
        with patch.object(ai, "get_review_sentiment_runtime", return_value=self.classify_runtime()), \
                patch.object(ai, "classify_review_sentiment", return_value={0: "positive"}):
            result = self.service.reclassify({"shop": SHOP})
        self.assertEqual(result["classified"], 1)
        self.assertEqual(self.sql("SELECT sentiment FROM watched_reviews WHERE feed_id='base'"), [("positive",)])

    def test_ai_failure_leaves_pending_for_manual_retry(self):
        self.enable()
        self.configure_ai()
        self.bridge.load([[row("flaky", content="失败也要留待识别")]])
        with patch.object(ai, "get_review_sentiment_runtime", return_value=self.classify_runtime()), \
                patch.object(ai, "classify_review_sentiment", side_effect=TimeoutError):
            self.run_fetch()
        self.assertEqual(self.sql("SELECT sentiment, ai_error_code FROM watched_reviews WHERE feed_id='flaky'"),
                         [("pending", "ai_request_failed")])
        with patch.object(ai, "get_review_sentiment_runtime", return_value=self.classify_runtime()), \
                patch.object(ai, "classify_review_sentiment", return_value={0: "positive"}):
            self.service.reclassify({"shop": SHOP})
        self.assertEqual(self.sql("SELECT sentiment FROM watched_reviews WHERE feed_id='flaky'"), [("positive",)])

    # ---- 媒体 / 非正面 / 提醒 -------------------------------

    def test_positive_with_media_stays_media_review(self):
        self.enable()
        self.configure_ai()
        self.bridge.load([[row("base", content="基线评价")]])
        with patch.object(ai, "get_review_sentiment_runtime", return_value=self.classify_runtime()), \
                patch.object(ai, "classify_review_sentiment",
                             side_effect=lambda _db, texts, _rt: dict.fromkeys(range(len(texts)), "positive")):
            self.run_fetch()
        self.now += timedelta(minutes=10)
        self.bridge.load([[row("base", content="基线评价"), with_media(row("media-pos", content="带图好评文字"))]])
        with patch.object(ai, "get_review_sentiment_runtime", return_value=self.classify_runtime()), \
                patch.object(ai, "classify_review_sentiment", return_value={0: "positive"}):
            self.run_fetch()
        self.assertEqual(self.sql("SELECT sentiment, alert_reason FROM watched_reviews WHERE feed_id='media-pos'"),
                         [("positive", "media")])
        # 待复核（media_review）里能看到它
        listed = reviews.list_reviews(self.path, {"shop": [SHOP], "filter": ["media_review"], "limit": ["50"]})
        self.assertIn("media-pos", [item["feed_id"] for item in listed["items"]])

    def test_non_positive_with_media_is_non_positive_and_never_double_notifies(self):
        self.enable()
        self.configure_ai()
        self.bridge.load([[row("base", content="基线评价")]])
        with patch.object(ai, "get_review_sentiment_runtime", return_value=self.classify_runtime()), \
                patch.object(ai, "classify_review_sentiment",
                             side_effect=lambda _db, texts, _rt: dict.fromkeys(range(len(texts)), "positive")):
            self.run_fetch()
        self.now += timedelta(minutes=10)
        self.bridge.load([[row("base", content="基线评价"),
                           with_media(row("media-neg", content="带图差评文字，质量不好"))]])
        with patch.object(ai, "get_review_sentiment_runtime", return_value=self.classify_runtime()), \
                patch.object(ai, "classify_review_sentiment", return_value={0: "non_positive"}):
            self.run_fetch()
        self.assertEqual(self.sql("SELECT sentiment, alert_reason FROM watched_reviews WHERE feed_id='media-neg'"),
                         [("non_positive", "media_and_non_positive")])
        # 只有一条事件（先 media 后升级为 media_and_non_positive），没有重复提醒
        self.assertEqual(self.sql("SELECT COUNT(*) FROM review_alert_events WHERE feed_id='media-neg'"), [(1,)])
        self.assertEqual(self.sql("SELECT alert_reason FROM review_alert_events WHERE feed_id='media-neg'"),
                         [("media_and_non_positive",)])
        # 不再属于待复核（带图非正面归非正面）
        listed = reviews.list_reviews(self.path, {"shop": [SHOP], "filter": ["media_review"], "limit": ["50"]})
        self.assertNotIn("media-neg", [item["feed_id"] for item in listed["items"]])
        negative = reviews.list_reviews(self.path, {"shop": [SHOP], "filter": ["negative"], "limit": ["50"]})
        self.assertIn("media-neg", [item["feed_id"] for item in negative["items"]])

    def test_media_without_text_stays_media_review_and_never_goes_to_ai(self):
        self.enable()
        self.configure_ai()
        self.bridge.load([[row("base", content="基线评价")]])
        with patch.object(ai, "get_review_sentiment_runtime", return_value=self.classify_runtime()), \
                patch.object(ai, "classify_review_sentiment",
                             side_effect=lambda _db, texts, _rt: dict.fromkeys(range(len(texts)), "positive")):
            self.run_fetch()
        self.now += timedelta(minutes=10)
        blank = with_media(row("media-blank", content="   ", at=self.time()))
        self.bridge.load([[row("base", content="基线评价"), blank]])
        with patch.object(ai, "get_review_sentiment_runtime", return_value=self.classify_runtime()), \
                patch.object(ai, "classify_review_sentiment", return_value={}) as classify:
            self.run_fetch()
        classify.assert_not_called()
        self.assertEqual(self.sql("SELECT sentiment, alert_reason FROM watched_reviews WHERE feed_id='media-blank'"),
                         [("not_applicable", "media")])
        self.assertEqual(self.sql("SELECT silent_reason FROM review_alert_events WHERE feed_id='media-blank'"),
                         [(None,)])

    def test_positive_pure_text_is_silent(self):
        self.enable()
        self.configure_ai()
        self.bridge.load([[row("base", content="基线评价")]])
        with patch.object(ai, "get_review_sentiment_runtime", return_value=self.classify_runtime()), \
                patch.object(ai, "classify_review_sentiment",
                             side_effect=lambda _db, texts, _rt: dict.fromkeys(range(len(texts)), "positive")):
            self.run_fetch()
        self.now += timedelta(minutes=10)
        self.bridge.load([[row("base", content="基线评价"), row("pure-good", content="很好，很满意")]])
        with patch.object(ai, "get_review_sentiment_runtime", return_value=self.classify_runtime()), \
                patch.object(ai, "classify_review_sentiment", return_value={0: "positive"}):
            self.run_fetch()
        self.assertEqual(self.sql("SELECT sentiment, alert_reason FROM watched_reviews WHERE feed_id='pure-good'"),
                         [("positive", None)])
        self.assertEqual(self.sql("SELECT COUNT(*) FROM review_alert_events WHERE feed_id='pure-good'"), [(0,)])

    # ---- 平台默认模板 -------------------------------------------------

    def test_default_template_is_hidden_from_ai_and_actionable_and_keeps_text(self):
        self.enable()
        self.configure_ai()
        self.bridge.load([[row("base", content="基线评价")]])
        with patch.object(ai, "get_review_sentiment_runtime", return_value=self.classify_runtime()), \
                patch.object(ai, "classify_review_sentiment",
                             side_effect=lambda _db, texts, _rt: dict.fromkeys(range(len(texts)), "positive")):
            self.run_fetch()
        self.now += timedelta(minutes=10)
        self.bridge.load([[row("base", content="基线评价"),
                           row("default-plain", content="该用户未填写评价内容"),
                           row("real-short", content="很好用")]])
        with patch.object(ai, "get_review_sentiment_runtime", return_value=self.classify_runtime()), \
                patch.object(ai, "classify_review_sentiment", return_value={0: "positive"}) as classify:
            self.run_fetch()
        # 默认模板不进 AI：只有真实短评那条送识别
        self.assertEqual(classify.call_args.args[1], ["很好用"])
        self.assertEqual(self.sql("SELECT feed_id, sentiment, is_default, content FROM watched_reviews "
                                  "WHERE feed_id='default-plain'"),
                         [("default-plain", "empty", 1, "该用户未填写评价内容")])
        self.assertEqual(self.sql("SELECT is_default FROM watched_reviews WHERE feed_id='real-short'"), [(0,)])
        listed = reviews.list_reviews(self.path, {"shop": [SHOP], "filter": ["actionable"], "limit": ["50"]})
        self.assertNotIn("default-plain", [item["feed_id"] for item in listed["items"]])
        counts = listed["counts"]
        self.assertEqual(counts["unhandled_default"], 1)

    def test_default_template_with_media_is_media_review_but_not_sent_to_ai(self):
        self.enable()
        self.configure_ai()
        self.bridge.load([[row("base", content="基线评价")]])
        with patch.object(ai, "get_review_sentiment_runtime", return_value=self.classify_runtime()), \
                patch.object(ai, "classify_review_sentiment",
                             side_effect=lambda _db, texts, _rt: dict.fromkeys(range(len(texts)), "positive")):
            self.run_fetch()
        self.now += timedelta(minutes=10)
        self.bridge.load([[row("base", content="基线评价"),
                           with_media(row("default-media", content="此用户没有填写评价。"))]])
        with patch.object(ai, "get_review_sentiment_runtime", return_value=self.classify_runtime()), \
                patch.object(ai, "classify_review_sentiment", return_value={0: "positive"}) as classify:
            self.run_fetch()
        classify.assert_not_called()
        self.assertEqual(self.sql("SELECT is_default, sentiment, alert_reason FROM watched_reviews "
                                  "WHERE feed_id='default-media'"),
                         [(1, "not_applicable", "media")])
        # 待复核里能看到（带图默认文案仍保留待复核），不是隐藏的
        listed = reviews.list_reviews(self.path, {"shop": [SHOP], "filter": ["media_review"], "limit": ["50"]})
        self.assertIn("default-media", [item["feed_id"] for item in listed["items"]])

    # ---- 分批 / 取消 ----------------------------------------------------

    def test_large_backlog_is_batched(self):
        self.enable()
        self.configure_ai()
        with write_connection(self.path) as conn, immediate_transaction(conn):
            for index in range(40):
                conn.execute("""
                    INSERT INTO watched_reviews(shop, feed_id, rate_type, item_id, labels_json, media_json,
                        content, first_seen_at, last_seen_at, sort_at, sentiment, ai_queued_at, notify_eligible_at)
                    VALUES (?, ?, 'main', ?, '[]', '[]', ?, ?, ?, ?, 'pending', ?, ?)
                """, (SHOP, f"bulk-{index:02}", ITEM, f"批量待识别文字 {index}", self.time(), self.time(),
                      self.time(minutes=-1), self.time(minutes=-1), self.time(minutes=-1)))

        def classify(_db, texts, _rt):
            return dict.fromkeys(range(len(texts)), "positive")

        with patch.object(ai, "get_review_sentiment_runtime", return_value=self.classify_runtime()), \
                patch.object(ai, "classify_review_sentiment", side_effect=classify) as mock:
            self.service.process_pending(SHOP)
        sizes = [len(call.args[1]) for call in mock.call_args_list]
        self.assertEqual(sizes, [16, 16, 8])  # REVIEW_BATCH_SIZE=16，3 批
        self.assertEqual(self.sql("SELECT COUNT(*) FROM watched_reviews WHERE sentiment='pending'"), [(0,)])

    def test_cancelled_pending_task_keeps_claim_settled(self):
        self.enable()
        self.configure_ai()
        with write_connection(self.path) as conn, immediate_transaction(conn):
            conn.execute("""
                INSERT INTO watched_reviews(shop, feed_id, rate_type, item_id, labels_json, media_json,
                    content, first_seen_at, last_seen_at, sort_at, sentiment, ai_queued_at, notify_eligible_at)
                VALUES (?, 'cancel-1', 'main', ?, '[]', '[]', ?, ?, ?, ?, 'pending', ?, ?)
            """, (SHOP, ITEM, "取消的待识别文字", self.time(), self.time(), self.time(minutes=-1),
                  self.time(minutes=-1), self.time(minutes=-1)))

        from miao.task_control import TaskCancelled

        def classify(_db, texts, _rt):
            raise TaskCancelled("cancelled")

        with patch.object(ai, "get_review_sentiment_runtime", return_value=self.classify_runtime()), \
                patch.object(ai, "classify_review_sentiment", side_effect=classify):
            with self.assertRaises(TaskCancelled):
                self.service.process_pending(SHOP)
        # 被取消时认领已回滚（ai_attempted_at 清掉），行仍是待识别，可下一次重试
        self.assertEqual(self.sql("SELECT sentiment, ai_attempted_at FROM watched_reviews WHERE feed_id='cancel-1'"),
                         [("pending", None)])

    # ---- 通知：首次基线不补发 / 不重复 --------------------------------

    def test_first_baseline_text_is_classified_but_never_notified(self):
        self.enable()
        self.configure_ai()
        self.bridge.load([[row("base-text", content="首次基线主评文字")]])
        with patch.object(ai, "get_review_sentiment_runtime", return_value=self.classify_runtime()), \
                patch.object(ai, "classify_review_sentiment", return_value={0: "non_positive"}):
            self.run_fetch()
        self.assertEqual(self.sql("SELECT sentiment FROM watched_reviews WHERE feed_id='base-text'"),
                         [("non_positive",)])
        self.assertEqual(self.events(), [])

    def test_existing_notification_dedupe_is_preserved_through_classification(self):
        self.enable()
        self.configure_ai()
        self.bridge.load([[row("base", content="基线评价")]])
        with patch.object(ai, "get_review_sentiment_runtime", return_value=self.classify_runtime()), \
                patch.object(ai, "classify_review_sentiment",
                             side_effect=lambda _db, texts, _rt: dict.fromkeys(range(len(texts)), "positive")):
            self.run_fetch()
        self.now += timedelta(minutes=10)
        self.bridge.load([[row("base", content="基线评价"),
                           with_media(row("media-neg-2", content="带图差评文字，质量不好"))]])
        with patch.object(ai, "get_review_sentiment_runtime", return_value=self.classify_runtime()), \
                patch.object(ai, "classify_review_sentiment", return_value={0: "non_positive"}):
            self.run_fetch()
        # 再来一次同样的采集：不新增事件、不重复投递
        with patch.object(ai, "get_review_sentiment_runtime", return_value=self.classify_runtime()), \
                patch.object(ai, "classify_review_sentiment", return_value={}):
            self.run_fetch()
        self.assertEqual(self.sql("SELECT COUNT(*) FROM review_alert_events WHERE feed_id='media-neg-2'"), [(1,)])


class ReviewTriageMigrationTests(unittest.TestCase):
    """schema v5 → v6 迁移：is_default 回填、历史 not_applicable 转 pending 排队、不调模型。"""

    def test_v6_star_templates_are_context_only_and_never_hide_append(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "v6.sqlite"
            with write_connection(path) as conn:
                schema.ensure_miao_schema(conn)
                conn.execute("PRAGMA user_version=6")
                conn.execute("INSERT INTO watched_items(shop,item_id,enabled,added_at) VALUES('s','i',1,'2026-01-01')")
                conn.executemany("""
                    INSERT INTO watched_reviews(shop,item_id,feed_id,rate_type,content,parent_feed_id,
                        first_seen_at,last_seen_at,sort_at,labels_json,media_json,sentiment)
                    VALUES ('s','i',?,?,?,?, 'a','b','2026-12-13','[]','[]','pending')
                """, [('1','main','该用户觉得商品非常好，给出5星好评',None),
                      ('1','append','风力很大','1'),
                      ('2','main','该用户觉得商品还不错',None),
                      ('3','main','该用户觉得商品还不错，但声音有点大',None)])
                conn.commit()
                schema.ensure_miao_schema(conn)
                schema.ensure_miao_schema(conn)
            page = reviews.list_reviews(path, {"shop": ["s"], "filter": ["all"]})
            self.assertEqual(page["counts"]["unhandled_default"], 2)
            self.assertEqual(page["counts"]["unhandled_pending"], 2)
            self.assertEqual(len(page["items"]), 2)
            followup = next(r for r in page["items"] if r["rate_type"] == "append")
            self.assertEqual(followup["content"], "风力很大")
            self.assertTrue(followup["parent_review"]["is_default"])

    def test_incomplete_v6_upgrades_in_one_call(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "incomplete.sqlite"
            with write_connection(path) as conn:
                schema.ensure_miao_schema(conn)
                conn.execute("PRAGMA user_version=6")
                conn.execute("INSERT INTO review_sync_state(shop,enabled) VALUES('s',1)")
                conn.execute("INSERT INTO watched_items(shop,item_id,enabled,added_at) VALUES('s','i',1,'2026-01-01')")
                conn.execute("""
                    INSERT INTO watched_reviews(shop,item_id,feed_id,rate_type,content,
                        first_seen_at,last_seen_at,sort_at,labels_json,media_json,sentiment)
                    VALUES ('s','i','f','main','该用户觉得商品还不错','a','b','2026-12-13','[]','[]','pending')
                """)
                conn.execute("DROP INDEX watched_reviews_default")
                conn.execute("ALTER TABLE watched_reviews DROP COLUMN is_default")
                conn.execute("ALTER TABLE watched_reviews DROP COLUMN alias_feed_id")
                conn.execute("ALTER TABLE review_sync_state DROP COLUMN taobao_cursor")
                conn.execute("ALTER TABLE review_sync_state DROP COLUMN last_error_source")
                conn.commit()
                schema.ensure_miao_schema(conn)
                self.assertEqual(conn.execute("SELECT is_default,alias_feed_id FROM watched_reviews").fetchone(), (1,None))
                self.assertEqual(conn.execute("SELECT taobao_cursor,last_error_source FROM review_sync_state").fetchone(),
                                 (0,None))
            self.assertEqual(reviews.list_reviews(path, {"shop":["s"]})["counts"]["unhandled_default"], 1)

    def make_v5(self, path):
        with write_connection(path) as conn:
            with immediate_transaction(conn):
                schema._migrate_initial(conn)
                schema._run_schema(conn, schema.REVIEW_SCHEMA)
                schema._run_schema(conn, schema.REVIEW_BINDING_SCHEMA)
                schema._run_schema(conn, schema.REVIEW_SENTIMENT_SCHEMA)
                schema._run_schema(conn, schema.REVIEW_SOURCE_SCHEMA)
                conn.execute("PRAGMA user_version=5")

    def test_v6_migration_backfills_is_default_and_requeues_historical_media_text(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "v5.sqlite"
            self.make_v5(path)
            with write_connection(path) as conn:
                conn.execute("INSERT INTO watched_items(shop, item_id, enabled, added_at) "
                             "VALUES ('shop-a', '1001', 1, '2026-01-01T00:00:00+08:00')")
                conn.executemany("""
                    INSERT INTO watched_reviews(shop, feed_id, rate_type, item_id, labels_json, media_json,
                        content, first_seen_at, last_seen_at, sort_at, sentiment, alert_reason,
                        ai_queued_at, ai_attempted_at, notify_eligible_at, handled_at)
                    VALUES ('shop-a', ?, 'main', '1001', '[]', ?, ?, 't', 't', 't', ?, ?, ?, ?, ?, ?)
                """, [
                    ("media-text", '[{"thumbnail":"https://example.invalid/i"}]', "带图差评文字",
                     "not_applicable", "media", None, None, "2026-01-05T10:00:00.000000+08:00", None),
                    ("default-plain", "[]", "该用户未填写评价内容",
                     "empty", None, None, None, None, None),
                    ("known-verdict", "[]", "已判定的文字", "non_positive", "non_positive",
                     "2026-01-01T00:00:00.000000+08:00", "2026-01-01T00:00:00.000000+08:00",
                     "2026-01-05T10:00:00.000000+08:00", None),
                    ("handled-media-text", '[{"thumbnail":"https://example.invalid/i"}]', "已处理的带图文字",
                     "not_applicable", "media", None, None, None, "2026-01-05T10:00:00.000000+08:00"),
                    ("blank-media", '[{"thumbnail":"https://example.invalid/i"}]', "   ",
                     "not_applicable", "media", None, None, None, None),
                ])
                conn.commit()
            with write_connection(path) as conn:
                schema.ensure_miao_schema(conn)
            with read_connection(path) as conn:
                self.assertEqual(conn.execute("PRAGMA user_version").fetchone()[0], schema.SCHEMA_VERSION)
                columns = {row[1] for row in conn.execute("PRAGMA table_info(watched_reviews)")}
                self.assertIn("is_default", columns)
                rows = {r[0]: tuple(r[1:]) for r in conn.execute("SELECT feed_id, sentiment, alert_reason, "
                                                                 "is_default, ai_queued_at IS NOT NULL, "
                                                                 "handled_at FROM watched_reviews")}
            # 默认模板被精确判定回填 is_default；其它行不是
            self.assertEqual(rows["default-plain"], ("empty", None, 1, False, None))
            self.assertEqual(rows["media-text"][2], 0)
            # 历史 not_applicable 且有有效文字 + 未处理 → pending 并排队（有 ai_queued_at）
            self.assertEqual(rows["media-text"][0], "pending")
            self.assertEqual(rows["media-text"][3], True)
            # 有真实判定不动
            self.assertEqual(rows["known-verdict"][0], "non_positive")
            # 已处理的保持原决策（不转 pending、不排队）
            self.assertEqual(rows["handled-media-text"][0], "not_applicable")
            self.assertIsNotNone(rows["handled-media-text"][4])
            # 无有效文字（空白）不考虑
            self.assertEqual(rows["blank-media"][0], "not_applicable")

    def test_v6_migration_keeps_notification_dedupe_and_does_not_call_model(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "v5-notify.sqlite"
            self.make_v5(path)
            with write_connection(path) as conn:
                conn.execute("INSERT INTO watched_items(shop, item_id, enabled, added_at) "
                             "VALUES ('shop-a', '1001', 1, '2026-01-01T00:00:00+08:00')")
                conn.execute("""
                    INSERT INTO watched_reviews(shop, feed_id, rate_type, item_id, labels_json, media_json,
                        content, first_seen_at, last_seen_at, sort_at, sentiment, alert_reason, notify_eligible_at)
                    VALUES ('shop-a', 'media-text', 'main', '1001', '[]',
                        '[{"thumbnail":"https://example.invalid/i"}]', '带图差评文字', 't', 't', 't',
                        'not_applicable', 'media', '2026-01-05T10:00:00.000000+08:00')
                """)
                conn.execute("INSERT INTO review_alert_events(shop, feed_id, rate_type, detected_at, "
                             "silent_reason, batch_key, alert_reason) "
                             "VALUES ('shop-a', 'media-text', 'main', '2026-01-05T10:00:00.000000+08:00', "
                             "NULL, 'run-1', 'media')")
                conn.commit()
            with patch.object(ai, "classify_review_sentiment") as classify, \
                    patch.object(ai, "get_review_sentiment_runtime") as runtime:
                with write_connection(path) as conn:
                    schema.ensure_miao_schema(conn)
                # 迁移不调用模型
                classify.assert_not_called()
                runtime.assert_not_called()
            with read_connection(path) as conn:
                self.assertEqual(conn.execute("SELECT COUNT(*) FROM review_alert_events").fetchone()[0], 1)
                self.assertEqual(conn.execute("SELECT alert_reason FROM review_alert_events").fetchone()[0],
                                 "media")
                self.assertEqual(conn.execute("SELECT sentiment, ai_attempted_at FROM watched_reviews").fetchone(),
                                 ("pending", None))

    def test_v6_missing_is_default_column_is_added_idempotently(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "v6.sqlite"
            with write_connection(path) as conn:
                schema.ensure_miao_schema(conn)
            with write_connection(path) as conn:
                conn.execute("INSERT INTO watched_reviews(shop, feed_id, rate_type, item_id, labels_json, "
                             "media_json, content, first_seen_at, last_seen_at, sort_at) "
                             "VALUES ('s', 'm1', 'main', '1001', '[]', '[]', 'x', 't', 't', 't')")
                conn.execute("DROP INDEX watched_reviews_default")
                conn.execute("ALTER TABLE watched_reviews DROP COLUMN is_default")
                conn.commit()
            with write_connection(path) as conn:
                schema.ensure_miao_schema(conn)
                schema.ensure_miao_schema(conn)
            with read_connection(path) as conn:
                columns = {row[1] for row in conn.execute("PRAGMA table_info(watched_reviews)")}
                self.assertIn("is_default", columns)
                self.assertEqual(conn.execute("PRAGMA user_version").fetchone()[0], schema.SCHEMA_VERSION)
                self.assertEqual(conn.execute("SELECT is_default FROM watched_reviews").fetchone()[0], 0)

    def test_v6_migration_is_idempotent(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "v5-idem.sqlite"
            self.make_v5(path)
            with write_connection(path) as conn:
                conn.execute("INSERT INTO watched_items(shop, item_id, enabled, added_at) "
                             "VALUES ('shop-a', '1001', 1, '2026-01-01T00:00:00+08:00')")
                conn.execute("""
                    INSERT INTO watched_reviews(shop, feed_id, rate_type, item_id, labels_json, media_json,
                        content, first_seen_at, last_seen_at, sort_at, sentiment, alert_reason)
                    VALUES ('shop-a', 'media-text', 'main', '1001', '[]',
                        '[{"thumbnail":"https://example.invalid/i"}]', '带图差评文字', 't', 't', 't',
                        'not_applicable', 'media')
                """)
                conn.commit()
            with write_connection(path) as conn:
                schema.ensure_miao_schema(conn)
                schema.ensure_miao_schema(conn)
            with read_connection(path) as conn:
                self.assertEqual(conn.execute("SELECT sentiment FROM watched_reviews").fetchone()[0], "pending")
                self.assertEqual(conn.execute("PRAGMA user_version").fetchone()[0], schema.SCHEMA_VERSION)


if __name__ == "__main__":
    unittest.main()
