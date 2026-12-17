"""确定性并发回归：评价提醒在领取提交后、通道调用前的名单变更。

复用 ``test_review_exclusions_integration`` 的临时 SQLite、假千牛、假通知设施；
不继承其 TestCase，避免 unittest discover 重复执行集成测试。全部离线运行。
"""
from __future__ import annotations

from contextlib import contextmanager
from datetime import timedelta
import json
from pathlib import Path
import sys
import threading
from unittest.mock import patch
import unittest

_TESTS_DIR = Path(__file__).resolve().parent
if str(_TESTS_DIR) not in sys.path:
    sys.path.insert(0, str(_TESTS_DIR))

import test_review_exclusions_integration as integration

from miao import notify, reviews
from miao.review_exclusions import update_exclusions


class _ExclusionFixture(unittest.TestCase):
    """只复用集成测试的夹具与辅助方法，不带入其中的 test_* 用例。"""


for _name, _value in vars(integration.ReviewExclusionIntegrationTests).items():
    if _name.startswith("test_") or _name.startswith("__"):
        continue
    setattr(_ExclusionFixture, _name, _value)


SHOP = integration.SHOP
qn_row = integration.qn_row


class ReviewExclusionDispatchRaceTests(_ExclusionFixture):
    def _prepare_failed_batch(self, rows):
        self.bind()
        reviews.set_config(self.path, SHOP, True)
        self.configure_notify()
        self.qn.load([[qn_row("baseline", order="222", at=self.time(), content="")]])
        self.run_fetch()
        self.assertEqual(self.deliveries, [])

        self.now += timedelta(minutes=3)
        self.qn.load([rows])
        self.fail_next = 1
        batch, _ = self.run_fetch()
        self.assertEqual(self.deliveries, [])
        ledger = self.ledger()
        self.assertEqual(len(ledger), 1)
        self.assertEqual((ledger[0]["state"], ledger[0]["attempts"]), ("failed", 1))
        return batch, ledger[0]

    def _retry_with_exclusion_after_claim(self, batch, order_ids):
        """在重试领取事务提交后暂停派发，同步提交排除名单后再放行。"""
        entered = threading.Event()
        release = threading.Event()
        outcome = {}
        errors = []
        paused = False
        original = notify.immediate_transaction

        @contextmanager
        def intercept(conn):
            nonlocal paused
            with original(conn):
                yield
            if paused:
                return
            if conn.execute(
                "SELECT 1 FROM notification_delivery WHERE state='sending'"
            ).fetchone() is None:
                return
            paused = True
            entered.set()
            if not release.wait(5):
                raise RuntimeError("exclusion race release timed out")

        def run():
            try:
                outcome["value"] = notify.notify_review_batch(
                    self.path, shop=SHOP, batch_key=batch,
                )
            except BaseException as exc:
                errors.append(exc)

        with patch.object(notify, "immediate_transaction", intercept):
            worker = threading.Thread(target=run, daemon=True)
            worker.start()
            try:
                self.assertTrue(entered.wait(5), "dispatch did not claim delivery")
                added = update_exclusions(
                    self.path,
                    {"shop": SHOP, "action": "add", "order_ids": list(order_ids)},
                )
                self.assertEqual(added["changed"], len(set(order_ids)))
            finally:
                release.set()
                worker.join(5)
        self.assertFalse(worker.is_alive(), "dispatch did not finish after release")
        self.assertEqual(errors, [])
        return outcome.get("value")

    def test_retry_claim_race_all_excluded_releases_claim_without_sending(self):
        batch, before = self._prepare_failed_batch([
            qn_row("retry-drop", order="444", at=self.time(), content="领取后排除的评价",
                   media=["https://example.invalid/drop.jpg"]),
        ])
        calls_before = self.sender.call_count

        outcome = self._retry_with_exclusion_after_claim(batch, ["444"])

        self.assertEqual(self.deliveries, [])
        self.assertEqual(self.sender.call_count, calls_before)
        self.assertTrue(outcome["skipped"])
        self.assertFalse(outcome["ok"])
        ledger = self.ledger()
        self.assertEqual(len(ledger), 1)
        row = ledger[0]
        self.assertEqual((row["state"], row["attempts"]), ("failed", 1))
        self.assertEqual(row["payload_json"], before["payload_json"])
        self.assertIsNone(
            self.sql("SELECT lease_until FROM notification_delivery")[0][0]
        )

        # 再次调用仍保持幂等：不补发，也不把取消记成新的失败重试。
        notify.notify_review_batch(self.path, shop=SHOP, batch_key=batch)
        self.assertEqual(self.deliveries, [])
        self.assertEqual(self.sender.call_count, calls_before)
        row = self.ledger()[0]
        self.assertEqual((row["state"], row["attempts"]), ("failed", 1))

    def test_retry_claim_race_mixed_batch_sends_only_remaining_and_updates_payload(self):
        batch, before = self._prepare_failed_batch([
            qn_row("retry-keep", order="222", at=self.time(), content="仍有效的待审评价",
                   media=["https://example.invalid/keep.jpg"]),
            qn_row("retry-drop", order="444", at=self.time(), content="领取后排除的评价",
                   media=["https://example.invalid/drop.jpg"]),
        ])
        self.assertIn("仍有效的待审评价", before["payload_json"])
        self.assertIn("领取后排除的评价", before["payload_json"])
        calls_before = self.sender.call_count

        outcome = self._retry_with_exclusion_after_claim(batch, ["444"])

        self.assertEqual(len(self.deliveries), 1)
        self.assertEqual(self.sender.call_count, calls_before + 1)
        _, title, body, subtitle = self.deliveries[0]
        self.assertIn("仍有效的待审评价", body)
        self.assertNotIn("领取后排除的评价", body)
        self.assertEqual(outcome["body"], body)
        self.assertTrue(outcome["ok"])

        ledger = self.ledger()
        self.assertEqual(len(ledger), 1)
        row = ledger[0]
        self.assertEqual((row["state"], row["attempts"]), ("sent", 2))
        self.assertIn("仍有效的待审评价", row["payload_json"])
        self.assertNotIn("领取后排除的评价", row["payload_json"])
        stored = json.loads(row["payload_json"])
        self.assertEqual((stored[0], stored[1], stored[2]), (title, subtitle, body))

        # 已发送批次再次触发仍只投递一次。
        notify.notify_review_batch(self.path, shop=SHOP, batch_key=batch)
        self.assertEqual(len(self.deliveries), 1)
        row = self.ledger()[0]
        self.assertEqual((row["state"], row["attempts"]), ("sent", 2))

    def test_channel_call_does_not_hold_database_write_lock(self):
        batch, _ = self._prepare_failed_batch([
            qn_row("lock-check", order="222", at=self.time(), content="发送时不持写锁",
                   media=["https://example.invalid/lock.jpg"]),
        ])

        def send_with_other_shop_write(instance, title, body, **kwargs):
            errors = []
            done = threading.Event()

            def writer():
                try:
                    update_exclusions(
                        self.path,
                        {"shop": integration.SHOP_B, "action": "add", "order_ids": ["999"]},
                    )
                except BaseException as exc:
                    errors.append(exc)
                finally:
                    done.set()

            worker = threading.Thread(target=writer, daemon=True)
            worker.start()
            try:
                self.assertTrue(done.wait(5), "database write blocked during channel call")
            finally:
                worker.join(5)
            self.assertEqual(errors, [])
            return self.send(instance, title, body, **kwargs)

        self.sender.side_effect = send_with_other_shop_write
        notify.notify_review_batch(self.path, shop=SHOP, batch_key=batch)

        self.assertEqual(len(self.deliveries), 1)
        self.assertIn("发送时不持写锁", self.deliveries[0][2])
        self.assertEqual(
            [(row["state"], row["attempts"]) for row in self.ledger()],
            [("sent", 2)],
        )
        other = self.sql(
            "SELECT order_id FROM review_order_exclusions WHERE shop=?",
            (integration.SHOP_B,),
        )
        self.assertEqual([row[0] for row in other], ["999"])

    def test_unchanged_retry_skips_extra_ledger_write_before_send(self):
        batch, _ = self._prepare_failed_batch([
            qn_row("no-extra", order="444", at=self.time(), content="内容未变的待重试评价",
                   media=["https://example.invalid/no-extra.jpg"]),
        ])
        sending_stages = []
        original = notify.immediate_transaction

        @contextmanager
        def intercept(conn):
            with original(conn):
                yield
            if conn.execute(
                "SELECT 1 FROM notification_delivery WHERE state='sending'"
            ).fetchone() is not None:
                sending_stages.append(1)

        with patch.object(notify, "immediate_transaction", intercept):
            notify.notify_review_batch(self.path, shop=SHOP, batch_key=batch)

        # 领取事务之外不再为未变化的内容开写事务；脚本式第二事务回调不会触发。
        self.assertEqual(len(sending_stages), 1)
        self.assertEqual(len(self.deliveries), 1)
        row = self.ledger()[0]
        self.assertEqual((row["state"], row["attempts"]), ("sent", 2))

    def test_same_shop_update_waits_for_channel_call_without_deadlock(self):
        batch, _ = self._prepare_failed_batch([
            qn_row("lock-shop", order="222", at=self.time(), content="发送期间名单更新",
                   media=["https://example.invalid/shop.jpg"]),
        ])
        writer_result = {}
        writer_errors = []
        writer_attempted = threading.Event()
        writer_done = threading.Event()
        writer_threads = []

        def send_with_same_shop_write(instance, title, body, **kwargs):
            self.assertIn("发送期间名单更新", body)

            def writer():
                writer_attempted.set()
                try:
                    writer_result["value"] = update_exclusions(
                        self.path,
                        {"shop": SHOP, "action": "add", "order_ids": ["222"]},
                    )
                except BaseException as exc:
                    writer_errors.append(exc)
                finally:
                    writer_done.set()

            worker = threading.Thread(target=writer, daemon=True)
            writer_threads.append(worker)
            worker.start()
            self.assertTrue(writer_attempted.wait(5), "exclusion writer did not start")
            self.assertFalse(writer_done.wait(0.1), "exclusion committed during channel call")
            self.assertEqual(
                self.sql(
                    "SELECT order_id FROM review_order_exclusions WHERE shop=? AND order_id='222'",
                    (SHOP,),
                ),
                [],
            )
            return self.send(instance, title, body, **kwargs)

        self.sender.side_effect = send_with_same_shop_write
        notify.notify_review_batch(self.path, shop=SHOP, batch_key=batch)
        self.assertEqual(len(writer_threads), 1)
        writer_threads[0].join(5)
        self.assertFalse(writer_threads[0].is_alive(), "exclusion writer deadlocked")
        self.assertEqual(writer_errors, [])
        self.assertEqual(writer_result["value"]["changed"], 1)

        self.assertEqual(len(self.deliveries), 1)
        self.assertIn("发送期间名单更新", self.deliveries[0][2])
        self.assertEqual(
            [(row["state"], row["attempts"]) for row in self.ledger()],
            [("sent", 2)],
        )
        self.assertEqual(self.statuses(SHOP)[("lock-shop", "main")], "excluded")

    def test_same_thread_callback_after_payload_refresh_cancels_excluded_batch(self):
        batch, before = self._prepare_failed_batch([
            qn_row("refresh-a", order="222", at=self.time(), content="先被处理的评价",
                   media=["https://example.invalid/a.jpg"]),
            qn_row("refresh-b", order="444", at=self.time(), content="回调后排除的评价",
                   media=["https://example.invalid/b.jpg"]),
        ])
        stages = []
        original = notify.immediate_transaction

        @contextmanager
        def intercept(conn):
            with original(conn):
                yield
            if conn.execute(
                "SELECT 1 FROM notification_delivery WHERE state='sending'"
            ).fetchone() is None:
                return
            stages.append(1)
            if len(stages) == 1:
                # 领取提交后先改变批次内容，迫使发送前刷新并写账本 payload。
                reviews.handle(self.path, SHOP, "refresh-a", "main", True)
            elif len(stages) == 2:
                # 脚本式同线程回调：在账本事务提交后立刻提交排除名单。
                added = update_exclusions(
                    self.path,
                    {"shop": SHOP, "action": "add", "order_ids": ["444"]},
                )
                self.assertEqual(added["changed"], 1)

        calls_before = self.sender.call_count
        with patch.object(notify, "immediate_transaction", intercept):
            outcome = notify.notify_review_batch(self.path, shop=SHOP, batch_key=batch)

        self.assertEqual(len(stages), 2)
        self.assertEqual(self.deliveries, [])
        self.assertEqual(self.sender.call_count, calls_before)
        self.assertTrue(outcome["skipped"])
        row = self.ledger()[0]
        self.assertEqual((row["state"], row["attempts"]), ("failed", 1))
        self.assertEqual(row["payload_json"], before["payload_json"])
        self.assertEqual(self.statuses(SHOP)[("refresh-a", "main")], "normal")
        self.assertEqual(self.statuses(SHOP)[("refresh-b", "main")], "excluded")

    def test_same_thread_callback_after_payload_refresh_sends_remaining(self):
        batch, _ = self._prepare_failed_batch([
            qn_row("refresh-keep", order="222", at=self.time(), content="先被处理的评价",
                   media=["https://example.invalid/keep.jpg"]),
            qn_row("refresh-left", order="444", at=self.time(), content="仍有效的待审评价",
                   media=["https://example.invalid/left.jpg"]),
        ])
        stages = []
        original = notify.immediate_transaction

        @contextmanager
        def intercept(conn):
            with original(conn):
                yield
            if conn.execute(
                "SELECT 1 FROM notification_delivery WHERE state='sending'"
            ).fetchone() is None:
                return
            stages.append(1)
            if len(stages) == 1:
                reviews.handle(self.path, SHOP, "refresh-keep", "main", True)
            elif len(stages) == 2:
                added = update_exclusions(
                    self.path,
                    {"shop": SHOP, "action": "add", "order_ids": ["999"]},
                )
                self.assertEqual(added["changed"], 1)

        with patch.object(notify, "immediate_transaction", intercept):
            outcome = notify.notify_review_batch(self.path, shop=SHOP, batch_key=batch)

        self.assertEqual(len(stages), 2)
        self.assertEqual(len(self.deliveries), 1)
        body = self.deliveries[0][2]
        self.assertIn("仍有效的待审评价", body)
        self.assertNotIn("先被处理的评价", body)
        self.assertEqual(outcome["body"], body)
        row = self.ledger()[0]
        self.assertEqual((row["state"], row["attempts"]), ("sent", 2))
        self.assertIn("仍有效的待审评价", row["payload_json"])
        self.assertNotIn("先被处理的评价", row["payload_json"])
        self.assertEqual(self.statuses(SHOP)[("refresh-left", "main")], "normal")


if __name__ == "__main__":
    unittest.main()
