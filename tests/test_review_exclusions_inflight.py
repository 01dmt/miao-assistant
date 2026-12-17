"""离线回归：AI 领取后订单进入排除名单 / 待补单号时，丢弃在途写回。

覆盖自动与手动补识别的成功 / 错误：完成时已 excluded / awaiting_order 的行不得
写回 sentiment、alert_reason、ai_classified_at、ai_error_code 或 review_version，
也不计入统计或生成提醒；本次领取前的尝试信息（ai_attempted_at / ai_model /
ai_prompt_version）恢复原值，移出名单后可再次处理。并验证并发更新不被覆盖。

全部使用临时 SQLite、假千牛 transport、假 AI 分类与假通知渠道；不联网、不访问
真实店铺 / 数据库 / 推送服务，也不触碰 localhost:4320。
"""
from __future__ import annotations

from datetime import timedelta
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

_REPO_ROOT = Path(__file__).resolve().parents[1]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from tests import test_review_exclusions_integration as integration
from miao import ai, reviews
from miao.db import write_connection
from miao.review_exclusions import order_status_sql, update_exclusions

SHOP = integration.SHOP
qn_row = integration.qn_row

_FIXTURE_METHODS = (
    "setUp", "time", "sql", "wait_idle", "run_fetch", "bind", "configure_ai",
    "configure_notify", "ai_patches", "send", "_on_run_complete", "ledger",
)


class _Fixture:
    pass


for _name in _FIXTURE_METHODS:
    setattr(_Fixture, _name, getattr(integration.ReviewExclusionIntegrationTests, _name))
del _name

_ROW_FIELDS = (
    "sentiment, alert_reason, review_version, ai_attempted_at, ai_model, "
    "ai_prompt_version, ai_error_code, ai_classified_at, content, media_json, handled_at"
)


class ReviewExclusionInflightTests(_Fixture, unittest.TestCase):
    def _prepare(self):
        self.bind(SHOP, "tenant-a", "chrome-a")
        reviews.set_config(self.path, SHOP, True)
        self.configure_notify()
        self.qn.load([[qn_row("baseline", order="222", at=self.time(), content="")]])
        self.run_fetch()
        self.now = self.now + timedelta(minutes=3)

    def _row(self, feed_id="ai", rate_type="main"):
        rows = self.sql(
            f"SELECT {_ROW_FIELDS} FROM watched_reviews WHERE shop=? AND feed_id=? AND rate_type=?",
            (SHOP, feed_id, rate_type),
        )
        return dict(rows[0]) if rows else None

    def _order_status(self, feed_id="ai", rate_type="main"):
        rows = self.sql(
            f"SELECT {order_status_sql('r')} FROM watched_reviews r "
            "WHERE r.shop=? AND r.feed_id=? AND r.rate_type=?",
            (SHOP, feed_id, rate_type),
        )
        return rows[0][0] if rows else None

    def _event(self, feed_id="ai", rate_type="main"):
        rows = self.sql(
            "SELECT alert_reason, silent_reason, batch_key FROM review_alert_events "
            "WHERE shop=? AND feed_id=? AND rate_type=?",
            (SHOP, feed_id, rate_type),
        )
        return dict(rows[0]) if rows else None

    def _add(self, *order_ids):
        return update_exclusions(self.path, {"shop": SHOP, "action": "add", "order_ids": list(order_ids)})

    def _remove(self, *order_ids):
        return update_exclusions(self.path, {"shop": SHOP, "action": "remove", "order_ids": list(order_ids)})

    def _assert_pending_untouched(self, row, *, version=1, alert_reason=None):
        self.assertEqual(row["sentiment"], "pending")
        self.assertEqual(row["alert_reason"], alert_reason)
        self.assertEqual(row["review_version"], version)
        self.assertIsNone(row["ai_attempted_at"])
        self.assertIsNone(row["ai_model"])
        self.assertIsNone(row["ai_prompt_version"])
        self.assertIsNone(row["ai_error_code"])
        self.assertIsNone(row["ai_classified_at"])
        self.assertIsNone(row["handled_at"])

    # ---- 自动领取 ----

    def test_auto_success_discarded_after_exclusion_inflight_and_reprocessable(self):
        self._prepare()
        self.configure_ai()
        self.qn.load([[qn_row("ai", order="444", at=self.time(), content="进行中的差评")]])

        def classify(*_):
            self._add("444")
            return {0: "non_positive"}

        runtime_patch, _ = self.ai_patches()
        with runtime_patch, patch.object(ai, "classify_review_sentiment", side_effect=classify):
            self.run_fetch()

        self.assertEqual(self._order_status(), "excluded")
        self._assert_pending_untouched(self._row())
        self.assertEqual(self.deliveries, [])
        self.assertEqual(self.ledger(), [])
        self.assertIsNone(self._event())

        self._remove("444")
        self.assertEqual(self._order_status(), "normal")
        runtime_patch, classify_patch = self.ai_patches("positive")
        with runtime_patch, classify_patch:
            self.service.process_pending(SHOP)
        row = self._row()
        self.assertEqual(row["sentiment"], "positive")
        self.assertEqual(row["review_version"], 2)
        self.assertIsNotNone(row["ai_attempted_at"])
        self.assertEqual(row["ai_model"], "fixture-model")
        self.assertEqual(row["ai_prompt_version"], ai.REVIEW_SENTIMENT_PROMPT_VERSION)
        self.assertIsNone(row["ai_error_code"])

    def test_auto_error_discarded_after_exclusion_inflight(self):
        self._prepare()
        self.configure_ai()
        self.qn.load([[qn_row("ai", order="444", at=self.time(), content="进行中失败的评价")]])

        def classify(*_):
            self._add("444")
            raise RuntimeError("synthetic classifier failure")

        runtime_patch, _ = self.ai_patches()
        with runtime_patch, patch.object(ai, "classify_review_sentiment", side_effect=classify):
            self.run_fetch()

        self.assertEqual(self._order_status(), "excluded")
        self._assert_pending_untouched(self._row())
        self.assertEqual(self.deliveries, [])
        self.assertEqual(self.ledger(), [])

        self._remove("444")
        runtime_patch, classify_patch = self.ai_patches("positive")
        with runtime_patch, classify_patch:
            self.service.process_pending(SHOP)
        row = self._row()
        self.assertEqual(row["sentiment"], "positive")
        self.assertEqual(row["review_version"], 2)
        self.assertIsNone(row["ai_error_code"])

    def test_auto_awaiting_order_discarded_and_reprocessable(self):
        self._prepare()
        self.configure_ai()
        # 名单为空时缺号行仍是 normal，可被自动领取；识别期间加入任意名单后变成待补单号。
        self.qn.load([[qn_row("ai", main_order=None, order=None, at=self.time(), content="缺号进行中的评价")]])

        def classify(*_):
            self._add("999")
            return {0: "non_positive"}

        runtime_patch, _ = self.ai_patches()
        with runtime_patch, patch.object(ai, "classify_review_sentiment", side_effect=classify):
            self.run_fetch()

        self.assertEqual(self._order_status(), "awaiting_order")
        self._assert_pending_untouched(self._row())
        self.assertEqual(self.deliveries, [])
        self.assertEqual(self.ledger(), [])

        self._remove("999")
        self.assertEqual(self._order_status(), "normal")
        runtime_patch, classify_patch = self.ai_patches("positive")
        with runtime_patch, classify_patch:
            self.service.process_pending(SHOP)
        row = self._row()
        self.assertEqual(row["sentiment"], "positive")
        self.assertEqual(row["review_version"], 2)

    # ---- 手动补识别 ----

    def test_manual_success_discarded_after_exclusion_inflight(self):
        self._prepare()
        # 未配置 AI 时先采集：留下 pending 和已激活的媒体事件，供手动补识别。
        self.qn.load([[qn_row("ai", order="444", at=self.time(), content="手动识别的带图评价",
                              media=["https://example.invalid/a.jpg"])]])
        self.run_fetch()
        row = self._row()
        self.assertEqual(row["sentiment"], "pending")
        self.assertEqual(row["alert_reason"], "media")
        self.assertEqual(self._event()["silent_reason"], None)
        deliveries_before = list(self.deliveries)
        ledger_before = self.ledger()

        self.now = self.now + timedelta(minutes=1)
        self.configure_ai()

        def classify(*_):
            self._add("444")
            return {0: "non_positive"}

        runtime_patch, _ = self.ai_patches()
        with runtime_patch, patch.object(ai, "classify_review_sentiment", side_effect=classify):
            result = self.service.reclassify({"shop": SHOP})
        self.assertEqual((result["scanned"], result["classified"], result["non_positive"],
                          result["positive"], result["notified"]), (1, 0, 0, 0, 0))
        self._assert_pending_untouched(self._row(), alert_reason="media")
        event = self._event()
        self.assertEqual(event["alert_reason"], "media")
        self.assertEqual(event["silent_reason"], "excluded")
        self.assertEqual(self.deliveries, deliveries_before)
        self.assertEqual(self.ledger(), ledger_before)

        self._remove("444")
        runtime_patch, classify_patch = self.ai_patches("positive")
        with runtime_patch, classify_patch:
            result = self.service.reclassify({"shop": SHOP})
        self.assertEqual((result["scanned"], result["classified"], result["positive"],
                          result["notified"]), (1, 1, 1, 0))
        row = self._row()
        self.assertEqual(row["sentiment"], "positive")
        self.assertEqual(row["review_version"], 2)
        self.assertIsNone(row["ai_error_code"])
        self.assertEqual(self.deliveries, deliveries_before)
        self.assertEqual(self.ledger(), ledger_before)

    def test_manual_error_discarded_after_exclusion_inflight(self):
        self._prepare()
        self.qn.load([[qn_row("ai", order="444", at=self.time(), content="手动识别失败的评价")]])
        self.run_fetch()
        self.now = self.now + timedelta(minutes=1)
        self.configure_ai()

        def classify(*_):
            self._add("444")
            raise RuntimeError("synthetic classifier failure")

        runtime_patch, _ = self.ai_patches()
        with runtime_patch, patch.object(ai, "classify_review_sentiment", side_effect=classify):
            result = self.service.reclassify({"shop": SHOP})
        self.assertEqual((result["scanned"], result["classified"], result["non_positive"],
                          result["positive"], result["notified"]), (1, 0, 0, 0, 0))
        self._assert_pending_untouched(self._row())
        self.assertEqual(self.deliveries, [])
        self.assertEqual(self.ledger(), [])

        self._remove("444")
        runtime_patch, classify_patch = self.ai_patches("positive")
        with runtime_patch, classify_patch:
            result = self.service.reclassify({"shop": SHOP})
        self.assertEqual((result["scanned"], result["classified"], result["positive"]), (1, 1, 1))
        row = self._row()
        self.assertEqual(row["sentiment"], "positive")
        self.assertEqual(row["review_version"], 2)

    def test_manual_awaiting_order_discarded_and_reprocessable(self):
        self._prepare()
        self.qn.load([[qn_row("ai", main_order=None, order=None, at=self.time(), content="缺号手动评价")]])
        self.run_fetch()
        self.now = self.now + timedelta(minutes=1)
        self.configure_ai()

        def classify(*_):
            self._add("999")
            return {0: "non_positive"}

        runtime_patch, _ = self.ai_patches()
        with runtime_patch, patch.object(ai, "classify_review_sentiment", side_effect=classify):
            result = self.service.reclassify({"shop": SHOP})
        self.assertEqual((result["scanned"], result["classified"], result["non_positive"],
                          result["notified"]), (1, 0, 0, 0))
        self.assertEqual(self._order_status(), "awaiting_order")
        self._assert_pending_untouched(self._row())
        self.assertEqual(self.deliveries, [])

        self._remove("999")
        runtime_patch, classify_patch = self.ai_patches("positive")
        with runtime_patch, classify_patch:
            result = self.service.reclassify({"shop": SHOP})
        self.assertEqual((result["scanned"], result["classified"], result["positive"]), (1, 1, 1))
        row = self._row()
        self.assertEqual(row["sentiment"], "positive")
        self.assertEqual(row["review_version"], 2)

    def test_manual_discard_restores_previous_attempt_info(self):
        self._prepare()
        self.configure_ai()
        self.qn.load([[qn_row("ai", order="444", at=self.time(), content="先失败再补识别的评价")]])
        runtime_patch, _ = self.ai_patches()
        with runtime_patch, patch.object(ai, "classify_review_sentiment",
                                         side_effect=RuntimeError("synthetic classifier failure")):
            self.run_fetch()
        before = self._row()
        self.assertEqual(before["sentiment"], "pending")
        self.assertEqual(before["ai_error_code"], "ai_request_failed")
        self.assertIsNotNone(before["ai_attempted_at"])
        self.assertEqual(before["ai_model"], "fixture-model")
        self.assertEqual(before["ai_prompt_version"], ai.REVIEW_SENTIMENT_PROMPT_VERSION)
        self.assertEqual(before["review_version"], 1)

        # 手动补识别期间加入名单：丢弃本次在途结果，恢复到本次领取前的失败尝试信息。
        self.now = self.now + timedelta(minutes=1)

        def classify(*_):
            self._add("444")
            return {0: "positive"}

        runtime_patch, _ = self.ai_patches()
        with runtime_patch, patch.object(ai, "classify_review_sentiment", side_effect=classify):
            result = self.service.reclassify({"shop": SHOP})
        self.assertEqual((result["scanned"], result["classified"], result["positive"],
                          result["notified"]), (1, 0, 0, 0))
        after = self._row()
        for key in ("sentiment", "alert_reason", "review_version", "ai_attempted_at", "ai_model",
                    "ai_prompt_version", "ai_error_code", "ai_classified_at", "content",
                    "media_json", "handled_at"):
            self.assertEqual(after[key], before[key], key)

        self._remove("444")
        runtime_patch, classify_patch = self.ai_patches("positive")
        with runtime_patch, classify_patch:
            result = self.service.reclassify({"shop": SHOP})
        self.assertEqual((result["scanned"], result["classified"], result["positive"]), (1, 1, 1))
        row = self._row()
        self.assertEqual(row["sentiment"], "positive")
        self.assertEqual(row["review_version"], 2)
        self.assertIsNone(row["ai_error_code"])

    # ---- 并发更新 ----

    def test_concurrent_newer_claim_is_not_overwritten(self):
        self._prepare()
        self.configure_ai()
        self.qn.load([[qn_row("ai", order="444", at=self.time(), content="并发重新领取的评价")]])

        def classify(*_):
            self._add("444")
            with write_connection(self.path) as conn:
                conn.execute("""
                    UPDATE watched_reviews
                    SET ai_attempted_at=?, ai_model=?, ai_prompt_version=?, ai_error_code=?,
                        review_version=?
                    WHERE shop=? AND feed_id=? AND rate_type=?
                """, ("newer-claim", "newer-model", "v9", "newer-error", 5, SHOP, "ai", "main"))
            return {0: "non_positive"}

        runtime_patch, _ = self.ai_patches()
        with runtime_patch, patch.object(ai, "classify_review_sentiment", side_effect=classify):
            self.run_fetch()

        row = self._row()
        self.assertEqual(self._order_status(), "excluded")
        self.assertEqual(row["sentiment"], "pending")
        self.assertEqual(row["review_version"], 5)
        self.assertEqual(row["ai_attempted_at"], "newer-claim")
        self.assertEqual(row["ai_model"], "newer-model")
        self.assertEqual(row["ai_prompt_version"], "v9")
        self.assertEqual(row["ai_error_code"], "newer-error")
        self.assertEqual(self.deliveries, [])

    def test_concurrent_content_update_preserved_while_restoring_attempt(self):
        self._prepare()
        self.configure_ai()
        self.qn.load([[qn_row("ai", order="444", at=self.time(), content="旧内容评价")]])

        def classify(*_):
            self._add("444")
            with write_connection(self.path) as conn:
                conn.execute("""
                    UPDATE watched_reviews
                    SET content=?, review_version=2, ai_error_code='content_changed',
                        sentiment='pending', alert_reason=NULL
                    WHERE shop=? AND feed_id=? AND rate_type=?
                """, ("并发新内容", SHOP, "ai", "main"))
            return {0: "non_positive"}

        runtime_patch, _ = self.ai_patches()
        with runtime_patch, patch.object(ai, "classify_review_sentiment", side_effect=classify):
            self.run_fetch()

        row = self._row()
        self.assertEqual(self._order_status(), "excluded")
        self.assertEqual(row["content"], "并发新内容")
        self.assertEqual(row["review_version"], 2)
        self.assertEqual(row["ai_error_code"], "content_changed")
        self.assertEqual(row["sentiment"], "pending")
        self.assertIsNone(row["alert_reason"])
        # 只撤销本次领取的尝试信息，不覆盖并发写入的内容 / 版本 / 错误。
        self.assertIsNone(row["ai_attempted_at"])
        self.assertIsNone(row["ai_model"])
        self.assertIsNone(row["ai_prompt_version"])
        self.assertIsNone(row["ai_classified_at"])
        self.assertEqual(self.deliveries, [])

        self._remove("444")
        runtime_patch, classify_patch = self.ai_patches("positive")
        with runtime_patch, classify_patch:
            result = self.service.reclassify({"shop": SHOP})
        self.assertEqual((result["scanned"], result["classified"], result["positive"]), (1, 1, 1))
        row = self._row()
        self.assertEqual(row["content"], "并发新内容")
        self.assertEqual(row["sentiment"], "positive")
        self.assertEqual(row["review_version"], 3)
        self.assertIsNone(row["ai_error_code"])


if __name__ == "__main__":
    unittest.main()
