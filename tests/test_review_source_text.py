"""Verify the stored result after switching review sources and draining the AI queue."""
from datetime import datetime, timedelta
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from miao import ai, reviews, schema
from miao.db import write_connection, immediate_transaction
from miao.config import CN
from tests.test_review_taobao_fallback import taobao_review


class ReviewSourceTextTests(unittest.TestCase):
    def setUp(self):
        self.path = Path(self.enterContext(tempfile.TemporaryDirectory())) / "test.db"
        self.at = datetime.now(CN)
        with write_connection(self.path) as conn:
            schema.ensure_miao_schema(conn)
            conn.execute("INSERT INTO watched_items(shop,item_id,enabled,added_at) VALUES('a','1001',1,'2025-01-01')")
            reviews._ensure_state(conn, "a")
        self.service = reviews.ReviewService(self.path)
        self.enterContext(patch.object(ai, "get_review_sentiment_runtime",
                                       return_value={"ai_ready": True, "effective_model": "fixture"}))
        self.classifier = self.enterContext(patch.object(ai, "classify_review_sentiment",
            side_effect=lambda db, texts, rt: dict.fromkeys(range(len(texts)), "non_positive")))

    def save(self, source, *lines):
        scan = reviews.Scan("complete", [], [taobao_review(str(i), content=line) for i, line in enumerate(lines)], True)
        with write_connection(self.path, row_factory=sqlite3.Row) as conn, immediate_transaction(conn):
            reviews._persist_reviews(conn, reviews._state(conn, "a"), scan, "test", self.at, source=source)
        self.at += timedelta(seconds=1)

    def test_real_short_feedback_survives_longer_default_in_both_directions(self):
        self.save("qianniu", "差", "该用户未填写评价内容")
        self.service.process_pending("a")
        with write_connection(self.path) as conn:
            conn.execute("UPDATE watched_reviews SET ai_attempted_at='old', sentiment='positive' WHERE feed_id='1'")
        self.save("taobao", "该用户未填写评价内容", "坏")
        self.service.process_pending("a")
        self.save("qianniu", "差", "此用户没有填写评价。")
        self.service.process_pending("a")
        page = reviews.list_reviews(self.path, {"shop": ["a"], "filter": ["negative"]})
        self.assertCountEqual([item["content"] for item in page["items"]], ["差", "坏"])
        self.assertEqual([call.args[1] for call in self.classifier.call_args_list], [["差"], ["坏"]])

    def test_historical_unattempted_text_and_late_body_are_classified_once(self):
        self.save("taobao", "旧评", "更早的评价", None, "系统默认评价")
        with write_connection(self.path) as conn:
            conn.execute("UPDATE watched_reviews SET ai_queued_at=CASE WHEN feed_id='0' THEN '2020-01-01' END")
        self.service.process_pending("a")
        self.save("qianniu", "旧评", "更早的评价", "后补正文", "该用户未填写评价内容")
        self.service.process_pending("a")
        self.service.process_pending("a")
        self.assertCountEqual([text for call in self.classifier.call_args_list for text in call.args[1]],
                              ["旧评", "更早的评价", "后补正文"])
        self.assertEqual(reviews.list_reviews(self.path, {"shop": ["a"]})["counts"]["unhandled_non_positive"], 3)

    def test_manual_retry_never_sends_old_default_templates(self):
        self.save("taobao", "此用户没有填写评价。", "系统默认评价")
        with write_connection(self.path) as conn:
            conn.execute("UPDATE watched_reviews SET sentiment='pending', ai_error_code='ai_request_failed'")
        result = self.service.reclassify({"shop":"a"})
        self.classifier.assert_not_called()
        self.assertEqual((result["scanned"], result["remaining_pending"]), (0, 0))

