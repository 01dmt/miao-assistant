"""回归：被排除过的历史评价移出名单后不得补发提醒，但仍恢复正常 AI/待办。

覆盖主控实测场景：名单内入库的新媒体与纯文本（当初没有事件），移出后重新采集
并由 AI 判成非正面，只能恢复 AI 结果和待办，不能补发通知；同时验证新 feed 正常
通知、单纯 awaiting_order 经千牛补号后仍按新鲜度通知、清空名单不补发旧缺号记录，
以及旧库补列后的 alert_hold 回填。

全部使用离线合成数据，复用集成测试的假千牛/假 AI/假通知 fixture。
"""
from __future__ import annotations

from contextlib import contextmanager
from datetime import timedelta
import unittest
from unittest.mock import patch

from miao import notify, review_exclusions, reviews, schema
from miao.db import write_connection

from tests.test_review_exclusions_integration import (
    ITEM,
    SHOP,
    ReviewExclusionIntegrationTests as _Integration,
    qn_row,
)


class _ReplayFixture:
    """Reuse the integration fixture methods without inheriting its test methods."""

    setUp = _Integration.setUp
    time = _Integration.time
    sql = _Integration.sql
    wait_idle = _Integration.wait_idle
    run_fetch = _Integration.run_fetch
    bind = _Integration.bind
    configure_ai = _Integration.configure_ai
    configure_notify = _Integration.configure_notify
    ai_patches = _Integration.ai_patches
    send = _Integration.send
    _on_run_complete = _Integration._on_run_complete
    http = _Integration.http
    get_exclusions = _Integration.get_exclusions
    post_exclusions = _Integration.post_exclusions
    add_exclusions = _Integration.add_exclusions
    remove_exclusions = _Integration.remove_exclusions
    list_reviews = _Integration.list_reviews
    statuses = _Integration.statuses
    ledger = _Integration.ledger


# 防止 unittest 把导入的集成测试类当作本模块的测试一起收集。
del _Integration


class ReviewExclusionReplayTests(_ReplayFixture, unittest.TestCase):
    def baseline(self):
        self.bind(SHOP, "tenant-a", "chrome-a")
        reviews.set_config(self.path, SHOP, True)
        self.configure_notify()
        self.qn.load([[qn_row("baseline", order="222", content="该用户未填写评价内容", at=self.time())]])
        self.run_fetch(SHOP)
        self.assertEqual(self.deliveries, [])

    def event_feeds(self, shop=SHOP):
        return [row[0] for row in self.sql(
            "SELECT feed_id FROM review_alert_events WHERE shop=? ORDER BY feed_id", (shop,),
        )]

    def test_excluded_media_and_text_ingest_do_not_replay_after_remove_but_new_feed_notifies(self):
        self.baseline()
        self.now += timedelta(minutes=10)
        self.add_exclusions(SHOP, "444")
        rows = [
            qn_row("hist-media", order="444", content="历史图片", at=self.time(),
                   media=["https://example.invalid/h.jpg"]),
            qn_row("hist-text", order="444", content="历史纯文字", at=self.time()),
        ]
        self.qn.load([rows])
        excluded_run, _ = self.run_fetch(SHOP)
        self.assertEqual(self.deliveries, [])
        self.assertEqual(self.event_feeds(), [])

        # 移出名单后直接派发旧批次也不得补发。
        self.remove_exclusions(SHOP, "444")
        notify.notify_review_batch(self.path, shop=SHOP, batch_key=excluded_run)
        self.assertEqual(self.deliveries, [])
        self.assertEqual(self.event_feeds(), [])

        # 重新采集完全相同的两条并启用 AI：AI 与待办恢复，但历史评价仍不能通知。
        self.now += timedelta(minutes=2)
        self.configure_ai()
        calls = []
        patch_runtime, patch_classify = self.ai_patches("non_positive", calls)
        self.qn.load([rows])
        with patch_runtime, patch_classify:
            replay_run, _ = self.run_fetch(SHOP)
        self.assertEqual(self.deliveries, [])
        self.assertEqual(self.event_feeds(), [])
        self.assertEqual({text for call in calls for text in call}, {"历史图片", "历史纯文字"})

        page = self.list_reviews(SHOP, filter="all", handled="all", hide_default=0)
        by_id = {item["feed_id"]: item for item in page["items"]}
        for feed_id in ("hist-media", "hist-text"):
            self.assertEqual(by_id[feed_id]["order_status"], "normal")
            self.assertEqual(by_id[feed_id]["sentiment"], "non_positive")
        counts = self.list_reviews(SHOP, filter="all", handled="unhandled")["counts"]
        self.assertEqual(counts["unhandled_actionable"], 2)
        self.assertEqual(counts["unhandled_non_positive"], 2)
        notify.notify_review_batch(self.path, shop=SHOP, batch_key=replay_run)
        self.assertEqual(self.deliveries, [])

        # 移出后新出现的 feed 照常通知。
        self.now += timedelta(minutes=2)
        patch_runtime, patch_classify = self.ai_patches("non_positive")
        self.qn.load([[qn_row("after-media", order="444", content="移出后新媒体", at=self.time(),
                              media=["https://example.invalid/n.jpg"])]])
        with patch_runtime, patch_classify:
            self.run_fetch(SHOP)
        self.assertEqual(len(self.deliveries), 1)
        body = self.deliveries[-1][2]
        self.assertIn("移出后新媒体", body)
        self.assertNotIn("历史图片", body)
        self.assertNotIn("历史纯文字", body)

    def test_manual_reclassify_after_remove_restores_ai_without_replay(self):
        self.baseline()
        self.now += timedelta(minutes=10)
        self.add_exclusions(SHOP, "111")
        self.qn.load([[qn_row("manual-hist", order="111", content="被排除待识别文字", at=self.time())]])
        self.run_fetch(SHOP)
        self.assertEqual(self.statuses(SHOP)[("manual-hist", "main")], "excluded")
        self.assertEqual(self.event_feeds(), [])
        self.assertEqual(self.deliveries, [])

        self.remove_exclusions(SHOP, "111")
        self.assertEqual(self.statuses(SHOP)[("manual-hist", "main")], "normal")
        self.configure_ai()
        calls = []
        patch_runtime, patch_classify = self.ai_patches("non_positive", calls)
        with patch_runtime, patch_classify:
            status, result = self.http()("/api/reviews/reclassify", {"shop": SHOP})
        self.assertEqual(status, 200, result)
        self.assertEqual((result["scanned"], result["classified"], result["non_positive"]), (1, 1, 1))
        self.assertEqual({text for call in calls for text in call}, {"被排除待识别文字"})
        self.assertEqual(self.event_feeds(), [])
        self.assertEqual(self.deliveries, [])
        page = self.list_reviews(SHOP, filter="all", handled="all", hide_default=0)
        item = next(row for row in page["items"] if row["feed_id"] == "manual-hist")
        self.assertEqual((item["order_status"], item["sentiment"]), ("normal", "non_positive"))
        counts = self.list_reviews(SHOP, filter="all", handled="unhandled")["counts"]
        self.assertEqual(counts["unhandled_non_positive"], 1)

    def test_awaiting_order_backfill_normal_still_notifies_when_fresh(self):
        self.baseline()
        self.now += timedelta(minutes=10)
        self.add_exclusions(SHOP, "999")
        self.qn.load([[qn_row("backfill-fresh", main_order=None, order=None,
                              content="缺号后补正常", at=self.time(),
                              media=["https://example.invalid/f.jpg"])]])
        self.run_fetch(SHOP)
        self.assertEqual(self.statuses(SHOP)[("backfill-fresh", "main")], "awaiting_order")
        self.assertEqual(self.event_feeds(), [])
        self.assertEqual(self.deliveries, [])

        self.now += timedelta(minutes=2)
        self.qn.load([[qn_row("backfill-fresh", main_order="777", order="888",
                              content="缺号后补正常", at=self.time(),
                              media=["https://example.invalid/f.jpg"])]])
        self.run_fetch(SHOP)
        self.assertEqual(self.statuses(SHOP)[("backfill-fresh", "main")], "normal")
        self.assertEqual(len(self.deliveries), 1)
        self.assertIn("缺号后补正常", self.deliveries[0][2])

    def test_awaiting_order_backfill_still_respects_delivery_freshness(self):
        self.baseline()
        self.now += timedelta(minutes=10)
        self.add_exclusions(SHOP, "999")
        self.qn.load([[qn_row("backfill-stale", main_order=None, order=None,
                              content="缺号旧提醒", at=self.time(),
                              media=["https://example.invalid/s.jpg"])]])
        self.run_fetch(SHOP)
        self.assertEqual(self.statuses(SHOP)[("backfill-stale", "main")], "awaiting_order")
        self.assertEqual(self.event_feeds(), [])

        # 超过 90 分钟投递窗口后再补号：恢复 normal 并生成事件，但事件静默不推送。
        self.now += timedelta(minutes=95)
        self.qn.load([[qn_row("backfill-stale", main_order="777", order="888",
                              content="缺号旧提醒", at=self.time(),
                              media=["https://example.invalid/s.jpg"])]])
        self.run_fetch(SHOP)
        self.assertEqual(self.statuses(SHOP)[("backfill-stale", "main")], "normal")
        self.assertEqual(self.deliveries, [])
        events = self.sql(
            "SELECT feed_id, silent_reason FROM review_alert_events WHERE shop=? AND feed_id=?",
            (SHOP, "backfill-stale"),
        )
        self.assertEqual([(row[0], row[1]) for row in events], [("backfill-stale", "review_expired")])

    def test_clearing_exclusion_list_does_not_replay_old_missing_order_records(self):
        self.baseline()
        self.now += timedelta(minutes=10)
        self.add_exclusions(SHOP, "999")
        old_rows = [
            qn_row("old-missing-media", main_order=None, order=None, content="旧缺号媒体",
                   at=self.time(), media=["https://example.invalid/old.jpg"]),
            qn_row("old-missing-text", main_order=None, order=None, content="旧缺号文字",
                   at=self.time()),
        ]
        self.qn.load([old_rows])
        self.run_fetch(SHOP)
        self.assertEqual(self.statuses(SHOP)[("old-missing-media", "main")], "awaiting_order")
        self.assertEqual(self.statuses(SHOP)[("old-missing-text", "main")], "awaiting_order")
        self.assertEqual(self.event_feeds(), [])
        self.assertEqual(self.deliveries, [])

        self.remove_exclusions(SHOP, "999")
        self.assertEqual(self.statuses(SHOP)[("old-missing-media", "main")], "normal")
        self.assertEqual(self.statuses(SHOP)[("old-missing-text", "main")], "normal")
        self.assertEqual(self.event_feeds(), [])
        self.assertEqual(self.deliveries, [])

        # 名单清空后重新采集 / AI 判非正面：待办与 AI 恢复，但旧缺号记录不补发。
        self.now += timedelta(minutes=2)
        self.configure_ai()
        calls = []
        patch_runtime, patch_classify = self.ai_patches("non_positive", calls)
        self.qn.load([old_rows])
        with patch_runtime, patch_classify:
            self.run_fetch(SHOP)
        self.assertEqual(self.event_feeds(), [])
        self.assertEqual(self.deliveries, [])
        self.assertEqual({text for call in calls for text in call}, {"旧缺号媒体", "旧缺号文字"})
        counts = self.list_reviews(SHOP, filter="all", handled="unhandled")["counts"]
        self.assertEqual(counts["unhandled_actionable"], 2)
        self.assertEqual(counts["unhandled_non_positive"], 2)

        # 清空名单后新出现的缺号媒体评价仍按旧逻辑（名单为空 = normal）正常通知。
        self.now += timedelta(minutes=2)
        self.qn.load([[qn_row("after-clear-new", main_order=None, order=None, content="",
                              at=self.time(), media=["https://example.invalid/new.jpg"])]])
        self.run_fetch(SHOP)
        self.assertEqual(len(self.deliveries), 1)
        body = self.deliveries[-1][2]
        self.assertNotIn("旧缺号媒体", body)
        self.assertNotIn("旧缺号文字", body)

    def test_parent_refetch_syncs_unfetched_append_hold_and_silences_old_event(self):
        self.baseline()
        self.add_exclusions(SHOP, "999")
        self.now += timedelta(minutes=3)
        self.qn.load([[qn_row(
            "baseline", order="222", content="该用户未填写评价内容", at=self.time(minutes=-3),
            append={"content": "追评图片", "media": ["https://example.invalid/a.jpg"]},
        )]])
        self.fail_next = 1
        batch, _ = self.run_fetch(SHOP)
        self.assertEqual(self.statuses(SHOP), {
            ("baseline", "main"): "normal",
            ("baseline-append", "append"): "normal",
        })
        self.assertEqual([(row["state"], row["attempts"]) for row in self.ledger()],
                         [("failed", 1)])
        self.assertEqual(self.deliveries, [])

        # 本轮只重抓主评，把主评订单改成名单内的 999；追评未出现，但动态状态已变为 excluded。
        self.now += timedelta(minutes=2)
        self.qn.load([[qn_row("baseline", order="999", content="该用户未填写评价内容",
                              at=self.time(minutes=-5))]])
        self.run_fetch(SHOP)
        self.assertEqual(self.statuses(SHOP), {
            ("baseline", "main"): "excluded",
            ("baseline-append", "append"): "excluded",
        })
        holds = {row[0]: row[1] for row in self.sql(
            "SELECT feed_id, alert_hold FROM watched_reviews WHERE shop=?", (SHOP,),
        )}
        self.assertEqual(holds, {"baseline": "excluded", "baseline-append": "excluded"})
        events = {row[0]: row[1] for row in self.sql(
            "SELECT feed_id, silent_reason FROM review_alert_events WHERE shop=?", (SHOP,),
        )}
        self.assertEqual(events.get("baseline-append"), "excluded")

        # 移出名单后旧批次也不得重试发送，账本保持 failed/1。
        self.remove_exclusions(SHOP, "999")
        self.assertEqual(self.statuses(SHOP), {
            ("baseline", "main"): "normal",
            ("baseline-append", "append"): "normal",
        })
        notify.notify_review_batch(self.path, shop=SHOP, batch_key=batch)
        self.assertEqual(self.deliveries, [])
        self.assertEqual([(row["state"], row["attempts"]) for row in self.ledger()],
                         [("failed", 1)])

        # 之后主评订单改成另一个正常号：追评曾排除的 hold 仍保持 excluded，旧事件不补发。
        self.now += timedelta(minutes=1)
        self.qn.load([[qn_row("baseline", order="777", content="该用户未填写评价内容",
                              at=self.time(minutes=-6))]])
        self.run_fetch(SHOP)
        self.assertEqual(self.statuses(SHOP), {
            ("baseline", "main"): "normal",
            ("baseline-append", "append"): "normal",
        })
        holds = {row[0]: row[1] for row in self.sql(
            "SELECT feed_id, alert_hold FROM watched_reviews WHERE shop=?", (SHOP,),
        )}
        self.assertEqual(holds, {"baseline": "excluded", "baseline-append": "excluded"})
        events = {row[0]: row[1] for row in self.sql(
            "SELECT feed_id, silent_reason FROM review_alert_events WHERE shop=?", (SHOP,),
        )}
        self.assertEqual(events.get("baseline-append"), "excluded")
        self.assertEqual(self.deliveries, [])

    def _classify_cleared_awaiting_text(self, feed_id="old"):
        self.baseline()
        self.now += timedelta(minutes=3)
        self.add_exclusions(SHOP, "999")
        when = self.time()
        self.qn.load([[qn_row(feed_id, main_order=None, order=None, at=when,
                              content="旧缺号纯文字差评")]])
        self.run_fetch(SHOP)
        self.assertEqual(self.statuses(SHOP)[(feed_id, "main")], "awaiting_order")
        self.remove_exclusions(SHOP, "999")
        self.configure_ai()
        patch_runtime, patch_classify = self.ai_patches("non_positive")
        self.qn.load([[qn_row(feed_id, main_order=None, order=None, at=when,
                              content="旧缺号纯文字差评")]])
        with patch_runtime, patch_classify:
            self.run_fetch(SHOP)
        row = self.sql(
            "SELECT sentiment, alert_hold FROM watched_reviews WHERE shop=? AND feed_id=?",
            (SHOP, feed_id),
        )[0]
        self.assertEqual((row[0], row[1]), ("non_positive", "awaiting_order"))
        self.assertEqual(self.event_feeds(), [])
        self.assertEqual(self.deliveries, [])
        return when

    def test_cleared_awaiting_text_backfill_notifies_once_when_fresh(self):
        when = self._classify_cleared_awaiting_text()
        self.now += timedelta(minutes=2)
        patch_runtime, patch_classify = self.ai_patches("non_positive")
        self.qn.load([[qn_row("old", main_order="777", order="888", at=when,
                              content="旧缺号纯文字差评")]])
        with patch_runtime, patch_classify:
            self.run_fetch(SHOP)
        row = self.sql(
            "SELECT sentiment, alert_hold FROM watched_reviews WHERE shop=? AND feed_id='old'",
            (SHOP,),
        )[0]
        self.assertEqual((row[0], row[1]), ("non_positive", None))
        self.assertEqual(len(self.deliveries), 1)
        self.assertIn("旧缺号纯文字差评", self.deliveries[0][2])
        self.assertEqual(self.event_feeds(), ["old"])

        # 再采集同一条：hold 已释放且事件已存在，不能重复通知。
        self.now += timedelta(minutes=1)
        patch_runtime, patch_classify = self.ai_patches("non_positive")
        self.qn.load([[qn_row("old", main_order="777", order="888", at=when,
                              content="旧缺号纯文字差评")]])
        with patch_runtime, patch_classify:
            self.run_fetch(SHOP)
        self.assertEqual(len(self.deliveries), 1)
        self.assertEqual(self.event_feeds(), ["old"])

    def test_cleared_awaiting_text_backfill_expired_stays_silent(self):
        when = self._classify_cleared_awaiting_text()
        self.now += timedelta(minutes=95)
        patch_runtime, patch_classify = self.ai_patches("non_positive")
        self.qn.load([[qn_row("old", main_order="777", order="888", at=when,
                              content="旧缺号纯文字差评")]])
        with patch_runtime, patch_classify:
            self.run_fetch(SHOP)
        self.assertEqual(self.deliveries, [])
        events = self.sql(
            "SELECT feed_id, silent_reason FROM review_alert_events WHERE shop=? AND feed_id='old'",
            (SHOP,),
        )
        self.assertEqual([(row[0], row[1]) for row in events], [("old", "review_expired")])

    def test_cleared_awaiting_text_backfill_skips_handled_and_disabled(self):
        when = self._classify_cleared_awaiting_text()
        status, handled = self.http()("/api/reviews/handle", {
            "shop": SHOP, "feed_id": "old", "rate_type": "main", "handled": True,
        })
        self.assertEqual(status, 200, handled)
        self.assertTrue(handled["handled"])
        self.now += timedelta(minutes=2)
        patch_runtime, patch_classify = self.ai_patches("non_positive")
        self.qn.load([[qn_row("old", main_order="777", order="888", at=when,
                              content="旧缺号纯文字差评")]])
        with patch_runtime, patch_classify:
            self.run_fetch(SHOP)
        self.assertEqual(self.deliveries, [])
        self.assertEqual(self.event_feeds(), [])

        # 另一条已判非正面的缺号文本，在提醒监控停用时补号也不通知。
        self.now += timedelta(minutes=1)
        self.add_exclusions(SHOP, "999")
        when2 = self.time()
        self.qn.load([[qn_row("old-disabled", main_order=None, order=None, at=when2,
                              content="停用后补号纯文字")]])
        self.run_fetch(SHOP)
        self.remove_exclusions(SHOP, "999")
        patch_runtime, patch_classify = self.ai_patches("non_positive")
        self.qn.load([[qn_row("old-disabled", main_order=None, order=None, at=when2,
                              content="停用后补号纯文字")]])
        with patch_runtime, patch_classify:
            self.run_fetch(SHOP)
        with write_connection(self.path) as conn:
            conn.execute("UPDATE review_sync_state SET enabled=0 WHERE shop=?", (SHOP,))
        self.now += timedelta(minutes=2)
        patch_runtime, patch_classify = self.ai_patches("non_positive")
        self.qn.load([[qn_row("old-disabled", main_order="777", order="888", at=when2,
                              content="停用后补号纯文字")]])
        with patch_runtime, patch_classify:
            self.run_fetch(SHOP)
        self.assertEqual(self.deliveries, [])
        self.assertEqual(self.event_feeds(), [])

    def test_cleared_awaiting_append_text_backfill_with_parent_in_same_fetch_notifies_once(self):
        self.baseline()
        self.now += timedelta(minutes=3)
        self.add_exclusions(SHOP, "999")
        when = self.time()
        self.qn.load([[qn_row(
            "append-parent", main_order=None, order=None, content="该用户未填写评价内容",
            at=when, append={"content": "缺号追评文字"},
        )]])
        self.run_fetch(SHOP)
        self.assertEqual(self.statuses(SHOP), {
            ("baseline", "main"): "normal",
            ("append-parent", "main"): "awaiting_order",
            ("append-parent-append", "append"): "awaiting_order",
        })
        self.remove_exclusions(SHOP, "999")
        self.configure_ai()
        patch_runtime, patch_classify = self.ai_patches("non_positive")
        self.qn.load([[qn_row(
            "append-parent", main_order=None, order=None, content="该用户未填写评价内容",
            at=when, append={"content": "缺号追评文字"},
        )]])
        with patch_runtime, patch_classify:
            self.run_fetch(SHOP)
        row = self.sql(
            "SELECT sentiment, alert_hold FROM watched_reviews "
            "WHERE shop=? AND feed_id='append-parent-append' AND rate_type='append'",
            (SHOP,),
        )[0]
        self.assertEqual((row[0], row[1]), ("non_positive", "awaiting_order"))
        self.assertEqual(self.deliveries, [])
        self.assertEqual(self.event_feeds(), [])
        with write_connection(self.path) as conn:
            conn.execute(
                "UPDATE watched_reviews SET notify_eligible_at=? "
                "WHERE shop=? AND feed_id='append-parent-append' AND rate_type='append'",
                (self.time(), SHOP),
            )

        self.now += timedelta(minutes=2)
        patch_runtime, patch_classify = self.ai_patches("non_positive")
        self.qn.load([[qn_row(
            "append-parent", main_order="777", order="888", content="该用户未填写评价内容",
            at=when, append={"content": "缺号追评文字"},
        )]])
        with patch_runtime, patch_classify:
            self.run_fetch(SHOP)
        self.assertEqual(self.statuses(SHOP), {
            ("baseline", "main"): "normal",
            ("append-parent", "main"): "normal",
            ("append-parent-append", "append"): "normal",
        })
        self.assertEqual(len(self.deliveries), 1)
        self.assertIn("缺号追评文字", self.deliveries[0][2])
        self.assertEqual(self.event_feeds(), ["append-parent-append"])

    def _prepare_parent_only_append_awaiting(self, content="新鲜纯文字追评", media=None):
        self.bind(SHOP, "tenant-a", "chrome-a")
        reviews.set_config(self.path, SHOP, True)
        self.configure_notify()
        self.qn.load([[qn_row("baseline", main_order=None, order=None,
                              at=self.time(), content="")]])
        self.run_fetch(SHOP)
        self.add_exclusions(SHOP, "999")
        self.now += timedelta(minutes=2)
        when = self.time(minutes=-2)
        append = {"content": content}
        if media:
            append["media"] = media
        self.qn.load([[qn_row("baseline", main_order=None, order=None, at=when,
                              content="", append=append)]])
        self.run_fetch(SHOP)
        self.assertEqual(self.statuses(SHOP), {
            ("baseline", "main"): "awaiting_order",
            ("baseline-append", "append"): "awaiting_order",
        })
        self.remove_exclusions(SHOP, "999")
        self.configure_ai()
        patch_runtime, patch_classify = self.ai_patches("non_positive")
        with patch_runtime, patch_classify:
            self.run_fetch(SHOP)
        row = self.sql(
            "SELECT sentiment, alert_hold, notify_eligible_at FROM watched_reviews "
            "WHERE shop=? AND feed_id='baseline-append' AND rate_type='append'", (SHOP,),
        )[0]
        self.assertEqual((row[0], row[1]), ("non_positive", "awaiting_order"))
        self.assertIsNotNone(row[2])
        self.assertEqual(self.event_feeds(), [])
        self.assertEqual(self.deliveries, [])
        return when

    def _backfill_parent_only(self, when):
        self.qn.load([[qn_row("baseline", main_order="777", order="888",
                              at=when, content="")]])
        patch_runtime, patch_classify = self.ai_patches("non_positive")
        with patch_runtime, patch_classify:
            self.run_fetch(SHOP)

    def test_parent_only_backfill_notifies_unfetched_append_text_once(self):
        when = self._prepare_parent_only_append_awaiting()
        self.now += timedelta(minutes=2)
        self._backfill_parent_only(when)
        self.assertEqual(self.statuses(SHOP), {
            ("baseline", "main"): "normal",
            ("baseline-append", "append"): "normal",
        })
        row = self.sql(
            "SELECT sentiment, alert_hold FROM watched_reviews "
            "WHERE shop=? AND feed_id='baseline-append' AND rate_type='append'", (SHOP,),
        )[0]
        self.assertEqual((row[0], row[1]), ("non_positive", None))
        self.assertEqual(len(self.deliveries), 1)
        self.assertIn("新鲜纯文字追评", self.deliveries[0][2])
        self.assertEqual(self.event_feeds(), ["baseline-append"])

        # 同一主评再次补号结果未变：不重复建事件、不重复提醒。
        self.now += timedelta(minutes=1)
        self._backfill_parent_only(when)
        self.assertEqual(len(self.deliveries), 1)
        self.assertEqual(self.event_feeds(), ["baseline-append"])

    def test_parent_only_backfill_notifies_unfetched_append_media_once(self):
        when = self._prepare_parent_only_append_awaiting(
            content="新鲜媒体追评", media=["https://example.invalid/append.jpg"],
        )
        self.now += timedelta(minutes=2)
        self._backfill_parent_only(when)
        self.assertEqual(self.statuses(SHOP), {
            ("baseline", "main"): "normal",
            ("baseline-append", "append"): "normal",
        })
        row = self.sql(
            "SELECT alert_hold FROM watched_reviews "
            "WHERE shop=? AND feed_id='baseline-append' AND rate_type='append'", (SHOP,),
        )[0]
        self.assertIsNone(row[0])
        self.assertEqual(len(self.deliveries), 1)
        self.assertIn("新鲜媒体追评", self.deliveries[0][2])
        self.assertEqual(self.event_feeds(), ["baseline-append"])

        self.now += timedelta(minutes=1)
        self._backfill_parent_only(when)
        self.assertEqual(len(self.deliveries), 1)
        self.assertEqual(self.event_feeds(), ["baseline-append"])

    def test_parent_only_backfill_skips_handled_unfetched_append(self):
        when = self._prepare_parent_only_append_awaiting()
        status, handled = self.http()("/api/reviews/handle", {
            "shop": SHOP, "feed_id": "baseline-append", "rate_type": "append", "handled": True,
        })
        self.assertEqual(status, 200, handled)
        self.now += timedelta(minutes=2)
        self._backfill_parent_only(when)
        self.assertEqual(self.deliveries, [])
        self.assertEqual(self.event_feeds(), [])

    def test_parent_only_backfill_skips_when_monitoring_disabled(self):
        when = self._prepare_parent_only_append_awaiting()
        with write_connection(self.path) as conn:
            conn.execute("UPDATE review_sync_state SET enabled=0 WHERE shop=?", (SHOP,))
        self.now += timedelta(minutes=2)
        self._backfill_parent_only(when)
        self.assertEqual(self.deliveries, [])
        self.assertEqual(self.event_feeds(), [])

    def test_parent_only_backfill_expired_unfetched_append_stays_silent(self):
        when = self._prepare_parent_only_append_awaiting()
        self.now += timedelta(minutes=95)
        self._backfill_parent_only(when)
        self.assertEqual(self.deliveries, [])
        events = self.sql(
            "SELECT silent_reason FROM review_alert_events "
            "WHERE shop=? AND feed_id='baseline-append'", (SHOP,),
        )
        self.assertEqual([row[0] for row in events], ["review_expired"])

    def test_parent_refetch_with_coalesced_null_order_skips_append_maintenance(self):
        self.baseline()
        self.qn.load([[qn_row(
            "baseline", order="222", content="该用户未填写评价内容", at=self.time(),
            append={"content": "追评文字"},
        )]])
        self.run_fetch(SHOP)
        self.assertEqual(self.statuses(SHOP)[("baseline-append", "append")], "normal")

        traces: list[str] = []

        @contextmanager
        def traced_write(*args, **kwargs):
            with write_connection(*args, **kwargs) as conn:
                conn.set_trace_callback(traces.append)
                yield conn

        with patch.object(reviews, "write_connection", traced_write):
            self.qn.load([[qn_row(
                "baseline", main_order=None, order=None,
                content="该用户未填写评价内容", at=self.time(),
            )]])
            self.run_fetch(SHOP)
        self.assertEqual(self.statuses(SHOP)[("baseline", "main")], "normal")
        statements = [" ".join(sql.split()) for sql in traces]
        self.assertFalse(
            any("parent_feed_id=? AND rate_type='append'" in sql for sql in statements), traces,
        )
        self.assertFalse(any("SET alert_hold=?" in sql for sql in statements), traces)

    def test_schema_upgrade_backfills_alert_hold_for_existing_exclusions(self):
        self.add_exclusions(SHOP, "111")
        at = self.time()
        with write_connection(self.path) as conn:
            conn.executemany("""
                INSERT INTO watched_reviews
                    (shop, feed_id, rate_type, item_id, order_id, main_order_id, content,
                     labels_json, media_json, first_seen_at, last_seen_at, sort_at)
                VALUES (?, ?, 'main', ?, ?, ?, ?, '[]', '[]', ?, ?, ?)
            """, [
                (SHOP, "mig-excluded", ITEM, "111", "111", "合成已排除", at, at, at),
                (SHOP, "mig-awaiting", ITEM, None, None, "合成待补单号", at, at, at),
            ])
            conn.execute("ALTER TABLE watched_reviews DROP COLUMN alert_hold")
        with write_connection(self.path) as conn:
            schema.ensure_miao_schema(conn)
            schema.ensure_miao_schema(conn)
        holds = {row[0]: row[1] for row in self.sql(
            "SELECT feed_id, alert_hold FROM watched_reviews WHERE shop=? ORDER BY feed_id", (SHOP,),
        )}
        self.assertEqual(holds, {"mig-excluded": "excluded", "mig-awaiting": "awaiting_order"})
        self.assertEqual(self.sql("PRAGMA user_version")[0][0], schema.SCHEMA_VERSION)

    def test_duplicate_exclusion_updates_skip_hold_and_event_update_statements(self):
        traces: list[str] = []

        @contextmanager
        def traced_write(*args, **kwargs):
            with write_connection(*args, **kwargs) as conn:
                conn.set_trace_callback(traces.append)
                yield conn

        with patch.object(review_exclusions, "write_connection", traced_write):
            added = review_exclusions.update_exclusions(
                self.path, {"shop": SHOP, "action": "add", "order_ids": ["444"]},
            )
            self.assertEqual(added["changed"], 1)
            traces.clear()
            repeated = review_exclusions.update_exclusions(
                self.path, {"shop": SHOP, "action": "add", "order_ids": ["444"]},
            )
            self.assertEqual(repeated["changed"], 0)
            self.assertFalse(any(sql.lstrip().upper().startswith("UPDATE ") for sql in traces), traces)
            traces.clear()
            removed = review_exclusions.update_exclusions(
                self.path, {"shop": SHOP, "action": "remove", "order_ids": ["999"]},
            )
            self.assertEqual(removed["changed"], 0)
            self.assertFalse(any(sql.lstrip().upper().startswith("UPDATE ") for sql in traces), traces)


if __name__ == "__main__":
    unittest.main()
