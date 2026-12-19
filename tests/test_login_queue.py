import unittest
from unittest.mock import Mock, patch
from miao import login_recovery as recovery, reviews, task_queue
from tests import test_login_recovery as fixture


class InlineThread:
    def __init__(self, *, target, **kwargs):
        self.target = target

    def start(self):
        self.target()


class QueueLoginTests(unittest.TestCase):
    setUp = fixture.SharedLoginTests.setUp

    @patch("miao.task_queue.threading.Thread", InlineThread)
    def test_paused_task_is_retained_and_resumes_after_manual_probe(self):
        queue = task_queue.TaskQueue(self.db)
        self.reply = "challenge"
        operation = Mock(side_effect=[reviews.ReviewFailure("login"), {"ok": True}])
        first = queue.submit(task_queue.TaskSpec("sync", shop="店"),
                             lambda t: recovery.run(self.db, "店", "sycm", operation, reviews.ReviewFailure))
        self.assertEqual(first.state, "queued")
        self.assertEqual(queue.blocked, "login")
        self.assertFalse(first.completion.is_set())
        ai = queue.submit(task_queue.TaskSpec("review_ai", shop="店"), lambda t: {"ok": True})
        self.assertEqual(ai.state, "done")
        self.assertEqual(queue.waiting, [first])
        self.assertEqual(operation.call_count, 1)
        recovery.check_completed(self.db, {"shop": "店", "platforms": {"sycm": {"status": "ok", "ok": True}}})
        queue.pump()
        self.assertEqual(operation.call_count, 2)
        self.assertTrue(first.completion.is_set())
        self.assertEqual(first.state, "done")
        self.assertFalse(queue.waiting)
        self.assertFalse(queue.blocked)

