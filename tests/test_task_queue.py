import itertools
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

from miao import collector, db, schema
from miao.collection_lock import (
    collection_is_busy, collection_lock, collection_lock_path, try_acquire_collection_lock,
)
from miao.task_control import TaskCancelled, collection_check
from miao.task_queue import CollectionBinding, QueueError, Task, TaskQueue, TaskSpec, encode_summary, get_queue


class InlineThread:
    def __init__(self, *, target, **kwargs):
        self.target = target

    def start(self):
        self.target()


class QueueTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "tasks.sqlite"
        self.queue = TaskQueue(self.path)
        self.requests = itertools.count()

    def control(self, action, **kwargs):
        return self.queue.control(action, {"epoch": self.queue.epoch,
                                           "request_id": str(next(self.requests)), **kwargs})

    def test_binding_requires_correct_shop_role_and_local_refs(self):
        store = CollectionBinding("store_a", "shop", "A", "office", 1)
        buyer = CollectionBinding("buyer_a", "buyer", None, "office", 1)
        for spec in (dict(kind="daily", shop="B", binding=store),
                     dict(kind="daily", binding=buyer),
                     dict(kind="sync", job_id="competitor_fetch", shop="A", binding=store),
                     dict(kind="review_ai", shop="A", binding=store)):
            with self.assertRaises(ValueError):
                TaskSpec(**spec)
        for value in ("https://example.org", "127.0.0.1", "", "user:password"):
            with self.assertRaises(ValueError):
                replace(store, egress_profile_id=value)

    def test_binding_lookup_required_before_prepare_and_no_fallback(self):
        binding = CollectionBinding("store_a", "shop", "A", "office_net", 1)
        spec = TaskSpec("review_fetch", shop="A", binding=binding)
        seen = []
        def broken(*args):
            raise RuntimeError("private detail")
        for lookup in (None, broken, lambda *_: None, lambda *_: replace(binding, shop="B"),
                       lambda *_: replace(binding, account_source_id="store_b"),
                       lambda *_: replace(binding, egress_profile_id="elsewhere")):
            queue = TaskQueue(self.path, binding_lookup=lookup)
            with self.assertRaises(QueueError) as exc:
                queue.submit(spec, lambda *_: seen.append("ran"), prepare=lambda _: seen.append("prepared"),
                             immediate=True)
            self.assertEqual(exc.exception.code, "source_unverified")
            self.assertNotIn("private detail", str(queue.detail()))
            self.assertFalse(collection_is_busy(self.path))
        self.assertEqual(seen, [])

    def test_changed_egress_stops_only_affected_store_before_execution(self):
        a = CollectionBinding("store_a", "shop", "A", "office_a", 1)
        b = CollectionBinding("store_b", "shop", "B", "office_b", 1)
        current = {s.account_source_id: s for s in (a, b)}
        self.queue = TaskQueue(self.path, binding_lookup=lambda path, ref: current[ref])
        self.control("pause")
        seen = []
        def submit(binding):
            return self.queue.submit(TaskSpec("review_fetch", shop=binding.shop, binding=binding),
                                     lambda task: seen.append(task.spec.binding))
        first, second = submit(a), submit(b)
        current[a.account_source_id] = replace(a, egress_profile_id="office_b")
        with self.assertRaises(QueueError):
            submit(current[a.account_source_id])
        with patch("miao.task_queue.threading.Thread", InlineThread):
            self.control("resume")
        self.assertEqual(first.error.code, "source_unverified")
        self.assertEqual(second.state, "done")
        self.assertEqual(seen, [b])

    def test_binding_rechecked_on_retry_and_not_exposed(self):
        buyer = CollectionBinding("buyer_a", "buyer", None, "office_net", 1)
        current = {buyer.account_source_id: buyer}
        self.queue = TaskQueue(self.path, binding_lookup=lambda path, ref: current[ref])
        seen = []
        def execute(task):
            seen.append(task.spec.binding)
            return {"status": "error"}
        spec = TaskSpec("sync", job_id="competitor_fetch", binding=buyer, dedupe_key="item_1")
        self.control("pause")
        first = self.queue.submit(spec, execute)
        self.assertIs(self.queue.submit(spec, execute), first)
        changed = replace(buyer, version=2)
        with self.assertRaises(QueueError):
            self.queue.submit(replace(spec, binding=changed), execute)
        with patch("miao.task_queue.threading.Thread", InlineThread):
            self.control("resume")
            current[buyer.account_source_id] = changed
            self.control("retry", id=first.id)
        self.assertEqual(seen, [buyer])
        self.assertEqual(self.queue.recent[0].error.code, "source_unverified")
        for ref in (buyer.account_source_id, buyer.egress_profile_id):
            self.assertNotIn(ref, str(self.queue.detail()))

    def test_review_queue_keeps_only_one_refresh_per_shop(self):
        self.control("pause")
        calls = []
        def submit(shop, slot=None):
            spec = TaskSpec("review_fetch", "schedule" if slot else "ui", "reviews", shop, slot=slot)
            return self.queue.submit(spec, lambda task: calls.append(task.spec.shop))
        first = submit("a")
        for n in range(15):
            self.assertIs(submit("a", str(n)), first)
            self.assertIs(submit("a"), first)
        submit("b", "1")
        self.assertEqual(self.queue.summary()["queued_count"], 2)
        with patch("miao.task_queue.threading.Thread", InlineThread):
            self.control("resume")
        self.assertEqual(calls, ["a", "b"])

    def test_registry_fifo_concurrent_admission(self):
        self.assertIs(get_queue(self.path), get_queue(self.path.parent / "." / self.path.name))
        self.control("pause")
        seen = []
        barrier = threading.Barrier(9)
        threads = []

        def submit(number):
            barrier.wait()
            self.queue.submit(TaskSpec("review_ai", job_id=str(number)), lambda task: seen.append(task.id))

        for i in range(8):
            thread = threading.Thread(target=submit, args=(i,))
            thread.start()
            threads.append(thread)
        barrier.wait(timeout=3)
        for thread in threads:
            thread.join(3)
            self.assertFalse(thread.is_alive())
        order = [item["id"] for item in self.queue.detail()["queued"]]
        self.assertEqual(len(order), 8)
        with patch("miao.task_queue.threading.Thread", InlineThread):
            self.control("resume")
        self.assertEqual(seen, order)
        self.assertEqual(self.queue.summary()["terminal_seq"], 8)

    def test_cancel_skip_and_seal(self):
        for action, expected in (("cancel", "cancelled"), ("skip", "skipped")):
            entered, release = threading.Event(), threading.Event()

            def execute(task):
                entered.set()
                release.wait(3)
                task.check()

            task = self.queue.submit(TaskSpec("review_ai"), execute)
            self.assertTrue(entered.wait(3))
            self.assertEqual(self.control(action, id=task.id)["affected"], 1)
            self.assertEqual(self.control(action, id=task.id)["affected"], 0)
            self.assertEqual(self.queue.detail()["running"][0]["state"], "cancelling")
            self.assertEqual(self.queue.summary()["current"]["intent"], action)
            release.set()
            self.assertTrue(task.completion.wait(3))
            self.assertEqual(task.state, expected)

        def sealed(task):
            self.queue.seal(task)
            with self.assertRaisesRegex(QueueError, "提交"):
                self.control("cancel", id=task.id)
            return {"status": "ok"}

        with patch("miao.task_queue.threading.Thread", InlineThread):
            task = self.queue.submit(TaskSpec("review_ai"), sealed)
        self.assertEqual(task.state, "done")

    def test_cancel_during_lease_probe_never_starts_executor(self):
        probing, release = threading.Event(), threading.Event()

        def acquire(path):
            probing.set()
            self.assertTrue(release.wait(3))
            return try_acquire_collection_lock(path)

        def execute(_):
            self.fail("cancelled task ran")

        task = Task(TaskSpec("sync"), execute)
        with patch("miao.task_queue.try_acquire_collection_lock", side_effect=acquire):
            submitter = threading.Thread(target=self.queue.submit_batch, args=([task],))
            submitter.start()
            try:
                self.assertTrue(probing.wait(3))
                self.control("skip", id=task.id)
            finally:
                release.set()
                submitter.join(3)
            self.assertTrue(task.completion.wait(3))
        self.assertFalse(collection_is_busy(self.path))
        self.assertEqual(task.state, "skipped")

    def test_immediate_start_failure_rolls_back_batch_even_if_db_recovery_fails(self):
        def prepare(task):
            self.queue.report(task, run_id="run")
            return True

        first = Task(TaskSpec("review_fetch"), lambda *_: None, prepare=prepare, after=lambda *_: None)
        second = Task(TaskSpec("review_ai"), lambda _: self.fail("rolled back task ran"))
        with patch("miao.task_queue.threading.Thread.start", side_effect=RuntimeError("start failed")), \
             patch("miao.task_queue.recover_interrupted_runs", side_effect=[None, sqlite3.OperationalError("busy")]), \
             self.assertLogs("miao.task_queue", "ERROR"):
            with self.assertRaisesRegex(RuntimeError, "start failed"):
                self.queue.submit_batch([first, second], immediate=True)
        self.assertTrue(first.completion.is_set())
        self.assertTrue(second.completion.is_set())
        self.assertEqual((first.state, second.state), ("failed", "removed"))
        self.assertFalse(collection_is_busy(self.path))
        self.assertTrue(self.queue.begin_restart())

    def test_cancellation_rolls_back_a_batch_before_commit(self):
        cancel = threading.Event()

        def check():
            if cancel.is_set():
                raise TaskCancelled()

        with db.write_connection(self.path) as conn:
            schema.ensure_miao_schema(conn)
            conn.create_function("cancel_batch", 0, cancel.set)
            conn.execute("CREATE TEMP TRIGGER interrupt_batch AFTER INSERT ON warehouse_metric "
                         "BEGIN SELECT cancel_batch(); END")
            token = collection_check.set(check)
            try:
                with self.assertRaises(TaskCancelled):
                    collector._save_wh_batch(
                        conn, "A", "sycm.daily_items", "2026-12-01", "rank", "2026-12-02",
                        [("1", "Item", {}, {"payAmt": 42})],
                    )
            finally:
                collection_check.reset(token)
            self.assertEqual(conn.execute("SELECT count(*) FROM warehouse_batch").fetchone(), (0,))
            self.assertEqual(conn.execute("SELECT count(*) FROM warehouse_row").fetchone(), (0,))
            self.assertEqual(conn.execute("SELECT count(*) FROM warehouse_metric").fetchone(), (0,))

    def test_retention_retry_remove_promote_clear_and_revision(self):
        self.control("pause")
        seen = []

        def execute(task):
            seen.append(task.spec.source)
            return {"status": "ok" if task.spec.source == "retry" else "error"}

        first = self.queue.submit(TaskSpec("review_ai"), execute)
        second = self.queue.submit(TaskSpec("review_ai"), execute)
        version = self.queue.queue_rev
        self.control("promote", id=second.id, queue_rev=version)
        with self.assertRaises(QueueError) as exc:
            self.control("remove", id=first.id, queue_rev=version)
        self.assertEqual(exc.exception.code, "stale_queue")
        self.control("remove", id=first.id, queue_rev=self.queue.queue_rev)
        with patch("miao.task_queue.threading.Thread", InlineThread):
            self.control("resume")
            self.control("pause")
            retry = self.control("retry", id=second.id)
            self.assertIsNotNone(retry["task_id"])
            with self.assertRaises(QueueError) as duplicate:
                self.control("retry", id=second.id)
            self.assertEqual(duplicate.exception.code, "already_retried")
            self.assertEqual(self.control("clear-queue", queue_rev=self.queue.queue_rev)["affected"], 1)
            self.assertIsNone(second.retry_id)
            self.control("retry", id=second.id)
            self.control("resume")
        self.assertEqual(seen, ["ui", "retry"])
        self.assertTrue(second.resolved)
        self.assertEqual(self.control("clear-completed", through_seq=1)["affected"], 1)
        self.assertEqual(len(self.queue.detail()["recent"]), 1)
        self.assertEqual(self.control("clear-completed", through_seq=2)["affected"], 1)
        self.assertIsNone(self.queue.summary()["last_terminal"])

    def test_collection_busy_backoff_and_prestarted_lease(self):
        wakes = []
        lease = try_acquire_collection_lock(self.path)
        self.addCleanup(lease.close)

        class DeferredTimer:
            def __init__(self, delay, target):
                self.delay, self.target = delay, target

            def start(self):
                wakes.append((self.delay, self.target))

        def execute(task):
            self.assertTrue(collection_is_busy(self.path))
            return {"status": "ok"}

        with patch("miao.task_queue.threading.Timer", DeferredTimer), \
             patch("miao.task_queue.threading.Thread", InlineThread):
            task = self.queue.submit(TaskSpec("daily"), execute)
            self.assertEqual(self.queue.summary()["blocked"], "collection_busy")
            for delay in (1, 2, 5):
                actual, wake = wakes.pop()
                self.assertEqual(actual, delay)
                wake()
            lease.close()
            _, wake = wakes.pop()
            wake()
        self.assertEqual(task.state, "done")
        self.assertFalse(collection_is_busy(self.path))

    def test_capacity_idempotency_and_observation(self):
        body = {"epoch": self.queue.epoch, "request_id": "same"}
        previous = self.queue.control("pause", body)
        self.assertEqual(self.queue.control("pause", body), previous)
        with self.assertRaises(QueueError) as conflicted:
            self.queue.control("resume", body)
        self.assertEqual(conflicted.exception.code, "request_conflict")
        tasks = [Task(TaskSpec("review_ai"), lambda _: None) for _ in range(100)]
        self.queue.submit_batch(tasks)
        with self.assertRaises(QueueError) as full:
            self.queue.submit(TaskSpec("review_ai"), lambda _: None)
        self.assertEqual(full.exception.status, 429)
        with self.queue.observe("sku", "A", '测"\\' * 200) as observed:
            self.assertEqual(self.queue.summary()["current"]["id"], observed.id)
            self.assertLessEqual(len(encode_summary(self.queue.summary())), 1536)
            with self.assertRaises(QueueError) as forbidden:
                self.control("skip", id=observed.id)
            self.assertEqual(forbidden.exception.code, "not_cancellable")
        self.assertEqual(self.queue.summary()["observed_count"], 0)
        self.assertLess(len(encode_summary(self.queue.summary())), 512)

    def test_batch_deduplicates_scheduled_slots_before_capacity_check(self):
        self.control("pause")
        spec = TaskSpec("daily", "schedule", slot="2026-12-16-09")
        tasks = [Task(spec, lambda _: None) for _ in range(101)]
        self.assertIs(self.queue.submit_batch(tasks), tasks[0])
        self.assertEqual(self.queue.summary()["queued_count"], 1)

    def test_config_scans_coalesce_while_the_queue_is_full(self):
        self.control("pause")
        batch = [Task(TaskSpec("sync"), lambda _: None) for _ in range(100)]
        self.queue.submit_batch(batch)
        scans = []
        for tag in ("previous", "latest"):
            self.assertIsNone(self.queue.submit(TaskSpec("review_ai", "auto"),
                                                lambda _, tag=tag: scans.append(tag),
                                                defer_full_scan=True))
        self.control("remove", id=batch[0].id, queue_rev=self.queue.queue_rev)
        waiting = self.queue.detail()["queued"]
        self.assertEqual(len(waiting), 100)
        self.assertEqual([item["source"] for item in waiting[-2:]], ["ui", "auto"])
        with self.queue.lock:
            scan = self.queue.waiting[-1]
        self.control("promote", id=scan.id, queue_rev=self.queue.queue_rev)
        for task in batch[1:]:
            self.control("remove", id=task.id, queue_rev=self.queue.queue_rev)
        with patch("miao.task_queue.threading.Thread", InlineThread):
            self.control("resume")
        self.assertEqual(scans, ["latest"])

    def test_request_cache_expires_and_evicts_oldest(self):
        body = {"epoch": self.queue.epoch, "request_id": "original"}
        with patch("miao.task_queue.time.monotonic", return_value=10):
            original = self.queue.control("pause", body)
            for _ in range(256):
                self.control("resume")
            self.assertEqual(len(self.queue._requests), 256)
            self.assertNotEqual(self.queue.control("pause", body), original)
        with patch("miao.task_queue.time.monotonic", return_value=611):
            self.assertEqual(self.queue.control("resume", body)["affected"], 1)
            self.assertEqual(len(self.queue._requests), 1)

    def test_read_only_history_and_cancellation_in_collector(self):
        with db.write_connection(self.path) as conn:
            schema.ensure_miao_schema(conn)
            conn.executemany("INSERT INTO sync_runs(run_id,job_id,trigger,started_at,finished_at,status,summary) "
                             "VALUES(?,?,?,?,?,?,?)", [
                                 ("a", "daily_backfill", "ui", "", "", "ok", "cookie=private"),
                                 ("b", "reviews", "manual", "", "", "error", "[task:skipped]"),
                                 ("c", "ignored", "manual", "", None, "running", ""),
                             ])
        self.queue = TaskQueue(self.path)
        self.assertEqual([t["state"] for t in self.queue.detail()["recent"]], ["skipped", "done"])
        self.assertEqual(self.queue.summary()["terminal_seq"], 0)
        self.control("clear-completed", through_seq=0)
        with sqlite3.connect(self.path) as conn:
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM sync_runs").fetchone(), (3,))
            self.assertEqual(conn.execute("PRAGMA integrity_check").fetchone(), ("ok",))

        receipt = []

        def run(task):
            def accepted(run_id):
                receipt.append(run_id)
                self.control("cancel", id=task.id)

            return collector.run_sync_job(self.path, cancel_check=task.check, on_run_id=accepted)

        with patch("miao.task_queue.threading.Thread", InlineThread), \
             patch.object(collector, "_call_json_cli") as upstream:
            task = self.queue.submit(TaskSpec("sync"), run)
            upstream.assert_not_called()
        self.assertEqual(task.state, "cancelled")
        with sqlite3.connect(self.path) as conn:
            self.assertEqual(conn.execute("SELECT status,summary FROM sync_runs WHERE run_id=?", receipt).fetchone(),
                             ("error", "[task:cancelled]"))


class QueueBatchTest(unittest.TestCase):
    """Additional batched coverage: concurrency, stop controls, locks, history and restarts."""

    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name).resolve()
        self.path = self.root / "tasks.sqlite"
        self.queue = get_queue(self.path)
        self.requests = itertools.count()

    def control(self, action, **kwargs):
        return self.queue.control(action, {"epoch": self.queue.epoch,
                                           "request_id": str(next(self.requests)), **kwargs})

    def seed_runs(self, rows):
        with db.write_connection(self.path) as conn:
            schema.ensure_miao_schema(conn)
            conn.executemany(
                "INSERT INTO sync_runs(run_id,job_id,trigger,started_at,finished_at,status,summary) "
                "VALUES(?,?,?,?,?,?,?)", rows,
            )

    def test_peak_concurrency_is_one_per_queue_and_aliases_share_the_registry(self):
        alias = self.path.parent / "." / self.path.name
        self.assertIs(get_queue(alias), self.queue)
        self.assertEqual(get_queue(alias).epoch, self.queue.epoch)
        peak = 0
        active = 0
        guard = threading.Lock()
        gate = threading.Event()

        def execute(task):
            nonlocal peak, active
            with guard:
                active += 1
                peak = max(peak, active)
            try:
                if task.spec.job_id == "block":
                    gate.wait(3)
                return {"status": "ok"}
            finally:
                with guard:
                    active -= 1

        barrier = threading.Barrier(8)
        tasks = []

        def submit(index):
            barrier.wait(3)
            tasks.append(self.queue.submit_batch([Task(TaskSpec("sync", job_id=str(index)), execute)],
                                                 ))

        threads = [threading.Thread(target=submit, args=(i,)) for i in range(7)]
        for thread in threads:
            thread.start()
        barrier.wait(3)
        for thread in threads:
            thread.join(3)
            self.assertFalse(thread.is_alive())
        gate.set()
        for task in tasks:
            self.assertTrue(task.completion.wait(5))
        self.assertEqual(peak, 1)
        self.assertEqual(self.queue.summary()["running_count"], 0)
        self.assertEqual(self.queue.summary()["queued_count"], 0)
        self.assertFalse(collection_is_busy(self.path))
        self.assertEqual(len(self.queue.detail()["recent"]), 7)

    def test_different_databases_run_concurrently_and_are_independent(self):
        other_path = self.root / "other.sqlite"
        other = get_queue(other_path)
        self.assertIsNot(other, self.queue)
        entered_a, entered_b = threading.Event(), threading.Event()
        release = threading.Event()

        def execute(flag):
            def run(task):
                flag.set()
                release.wait(3)
                return {"status": "ok"}
            return run

        a = self.queue.submit(TaskSpec("sync"), execute(entered_a))
        b = other.submit(TaskSpec("sync"), execute(entered_b))
        try:
            self.assertTrue(entered_a.wait(3))
            self.assertTrue(entered_b.wait(3))
            self.assertEqual(self.queue.summary()["running_count"], 1)
            self.assertEqual(other.summary()["running_count"], 1)
            self.assertNotEqual(self.queue.epoch, other.epoch)
        finally:
            release.set()
        self.assertTrue(a.completion.wait(3))
        self.assertTrue(b.completion.wait(3))
        self.assertEqual((a.state, b.state), ("done", "done"))
        self.assertFalse(collection_is_busy(self.path))
        self.assertFalse(collection_is_busy(other_path))

    def test_repeated_slots_are_deduplicated_within_one_slot_window(self):
        self.control("pause")
        slot = "2026-12-16-09"
        first = self.queue.submit(TaskSpec("daily", "schedule", slot=slot), lambda _: None)
        second = self.queue.submit(TaskSpec("daily", "schedule", slot=slot), lambda _: None)
        # A duplicate slot is dropped: the admitted list is empty and submit returns None.
        self.assertIsNone(second)
        self.assertEqual(self.queue.summary()["queued_count"], 1)
        self.assertEqual([t["id"] for t in self.queue.detail()["queued"]], [first.id])
        # A distinct slot is accepted; slot identity is (kind, slot, job_id, shop).
        other = self.queue.submit(TaskSpec("daily", "schedule", slot="2026-12-16-10"), lambda _: None)
        self.assertIsNotNone(other)
        self.assertEqual(self.queue.summary()["queued_count"], 2)

    def test_queue_capacity_boundary_refuses_the_101st_waiting_task(self):
        self.control("pause")
        accepted = [self.queue.submit(TaskSpec("review_ai"), lambda _: None) for _ in range(100)]
        self.assertEqual(len(accepted), 100)
        self.assertEqual(self.queue.summary()["queued_count"], 100)
        with self.assertRaises(QueueError) as full:
            self.queue.submit(TaskSpec("review_ai"), lambda _: None)
        self.assertEqual((full.exception.code, full.exception.status), ("queue_full", 429))
        removed = self.control("remove", id=accepted[0].id, queue_rev=self.queue.queue_rev)
        self.assertEqual(removed["affected"], 1)
        replacement = self.queue.submit(TaskSpec("review_ai"), lambda _: None)
        self.assertEqual(self.queue.summary()["queued_count"], 100)
        self.assertNotEqual(replacement.id, accepted[0].id)

    def test_empty_pause_resume_and_double_resume_are_absolute_states(self):
        self.assertEqual(self.control("pause")["affected"], 1)
        self.assertEqual(self.control("pause")["affected"], 0)
        self.assertTrue(self.queue.summary()["paused"])
        self.assertEqual(self.control("resume")["affected"], 1)
        self.assertEqual(self.control("resume")["affected"], 0)
        self.assertFalse(self.queue.summary()["paused"])
        # Pausing with an empty queue leaves the restart gate open.
        self.control("pause")
        self.assertTrue(self.queue.begin_restart())
        self.queue.abort_restart()
        self.control("resume")

    def test_pause_while_draining_keeps_the_running_item_and_blocks_dispatch(self):
        entered, release = threading.Event(), threading.Event()

        def execute(task):
            entered.set()
            release.wait(3)
            return {"status": "ok"}

        running = self.queue.submit(TaskSpec("review_ai"), execute)
        self.assertTrue(entered.wait(3))
        queued = [self.queue.submit(TaskSpec("review_ai"), lambda _: None) for _ in range(2)]
        self.assertEqual(self.control("pause")["affected"], 1)
        self.assertEqual(self.queue.summary()["running_count"], 1)
        self.assertEqual(self.queue.summary()["queued_count"], 2)
        release.set()
        self.assertTrue(running.completion.wait(3))
        self.assertEqual(running.state, "done")
        # The finished item did not dispatch a successor while paused.
        time.sleep(0.05)
        self.assertEqual(self.queue.summary()["running_count"], 0)
        self.assertEqual(self.queue.summary()["queued_count"], 2)
        order = [item["id"] for item in self.queue.detail()["queued"]]
        self.assertEqual(order, [task.id for task in queued])
        with patch("miao.task_queue.threading.Thread", InlineThread):
            self.control("resume")
        for task in queued:
            self.assertTrue(task.completion.wait(3))
        self.assertEqual(self.queue.summary()["queued_count"], 0)

    def test_paused_queue_accepts_enqueue_promote_remove_and_clear_without_touching_current(self):
        entered, release = threading.Event(), threading.Event()

        def execute(task):
            entered.set()
            release.wait(3)
            return {"status": "ok"}

        current = self.queue.submit(TaskSpec("review_ai"), execute)
        self.assertTrue(entered.wait(3))
        self.control("pause")
        waiting = [self.queue.submit(TaskSpec("review_ai"), lambda _: None) for _ in range(3)]
        self.assertEqual(self.queue.summary()["queued_count"], 3)
        self.assertEqual(self.queue.summary()["running_count"], 1)
        version = self.queue.queue_rev
        self.control("promote", id=waiting[2].id, queue_rev=version)
        order = [item["id"] for item in self.queue.detail()["queued"]]
        self.assertEqual(order[0], waiting[2].id)
        self.control("remove", id=waiting[1].id, queue_rev=self.queue.queue_rev)
        self.assertEqual(self.queue.summary()["queued_count"], 2)
        cleared = self.control("clear-queue", queue_rev=self.queue.queue_rev)
        self.assertEqual(cleared["affected"], 2)
        self.assertEqual(self.queue.summary()["queued_count"], 0)
        self.assertEqual(self.queue.summary()["running_count"], 1)
        self.assertTrue(self.queue.summary()["paused"])
        release.set()
        self.assertTrue(current.completion.wait(3))
        self.assertEqual(current.state, "done")

    def test_stop_controls_work_in_both_paused_and_running_modes(self):
        self.control("pause")
        waiting = self.queue.submit(TaskSpec("review_ai"), lambda _: None)
        with self.assertRaises(QueueError) as not_running:
            self.control("cancel", id=waiting.id)
        self.assertEqual(not_running.exception.code, "not_running")
        self.assertEqual(self.control("clear-queue", queue_rev=self.queue.queue_rev)["affected"], 1)
        with self.assertRaises(QueueError) as not_found:
            self.control("cancel", id=waiting.id)
        self.assertEqual(not_found.exception.code, "task_not_found")
        self.control("resume")

        for action, expected in (("cancel", "cancelled"), ("skip", "skipped")):
            entered, release = threading.Event(), threading.Event()

            def execute(task):
                entered.set()
                release.wait(3)
                task.check()

            task = self.queue.submit(TaskSpec("review_ai"), execute)
            self.assertTrue(entered.wait(3))
            self.assertEqual(self.control(action, id=task.id)["affected"], 1)
            self.assertEqual(self.queue.detail()["running"][0]["intent"], action)
            # Conflicting second intent is rejected while the first one is pending.
            other = "skip" if action == "cancel" else "cancel"
            with self.assertRaises(QueueError) as conflicted:
                self.control(other, id=task.id)
            self.assertEqual(conflicted.exception.code, "conflict")
            release.set()
            self.assertTrue(task.completion.wait(3))
            self.assertEqual(task.state, expected)

    def test_queue_revision_rejects_stale_promote_remove_and_clear(self):
        self.control("pause")
        first = self.queue.submit(TaskSpec("review_ai"), lambda _: None)
        second = self.queue.submit(TaskSpec("review_ai"), lambda _: None)
        stale = self.queue.queue_rev
        self.queue.submit(TaskSpec("review_ai"), lambda _: None)
        for action, body in (("promote", {"id": second.id}), ("remove", {"id": first.id}),
                             ("clear-queue", {})):
            with self.subTest(action=action):
                with self.assertRaises(QueueError) as exc:
                    self.control(action, queue_rev=stale, **body)
                self.assertEqual(exc.exception.code, "stale_queue")
        self.assertEqual(self.queue.summary()["queued_count"], 3)
        self.control("clear-queue", queue_rev=self.queue.queue_rev)
        self.control("resume")

    def test_restart_gate_blocks_on_queue_work_and_releases_after_abort(self):
        self.control("pause")
        waiting = self.queue.submit(TaskSpec("review_ai"), lambda _: None)
        # Waiters block the gate even though the queue is paused and idle.
        self.assertFalse(self.queue.begin_restart())
        self.control("clear-queue", queue_rev=self.queue.queue_rev)
        self.assertTrue(self.queue.begin_restart())
        self.assertFalse(self.queue.begin_restart())
        with self.assertRaises(QueueError) as restarting:
            self.queue.submit(TaskSpec("review_ai"), lambda _: None)
        self.assertEqual((restarting.exception.code, restarting.exception.status), ("restarting", 503))
        with self.assertRaises(QueueError) as observe_restart:
            with self.queue.observe("sku", "A", "x"):
                pass
        self.assertEqual(observe_restart.exception.code, "restarting")
        self.queue.abort_restart()
        self.control("resume")
        self.assertTrue(self.queue.submit(TaskSpec("review_ai"), lambda _: {"status": "ok"}).completion.wait(3))
        self.assertEqual(waiting.state, "removed")

    def test_observation_is_read_only_and_cannot_be_controlled(self):
        self.control("pause")
        with self.queue.observe("sku", "A", "单品拉取") as task:
            self.assertEqual(self.queue.summary()["observed_count"], 1)
            self.assertEqual(self.queue.summary()["current"]["state"], "observed")
            self.assertEqual(self.queue.detail()["running"][0]["state"], "observed")
            self.assertFalse(self.queue.detail()["running"][0]["cancellable"])
            for action in ("cancel", "skip"):
                with self.assertRaises(QueueError) as exc:
                    self.control(action, id=task.id)
                self.assertEqual(exc.exception.code, "not_cancellable")
            self.assertNotIn(task.id, self.queue.active)
        self.assertEqual(self.queue.summary()["observed_count"], 0)
        self.assertEqual(self.queue.summary()["terminal_seq"], 0)
        self.assertEqual(self.queue.detail()["recent"], [])
        self.control("resume")

    def test_observation_failures_settle_and_scrub_diagnostics(self):
        error = RuntimeError("生意参谋 · 登录失效 · /item：平台要求重新登录（code=5810）"
                             "\x00 Cookie: private-cookie\nTraceback (most recent call last):")
        with self.assertRaises(RuntimeError) as caught:
            with self.queue.observe("title") as observed:
                before = self.queue.summary()["rev"]
                raise error
        self.assertIs(caught.exception, error)
        summary = self.queue.summary()
        self.assertGreater(summary["rev"], before)
        self.assertEqual((summary["terminal_seq"], summary["failed_count"]), (1, 1))
        self.assertEqual(summary["last_terminal"]["error"], "生意参谋 · 登录失效 · code=5810")
        first = self.queue.detail()["recent"][0]
        self.assertEqual(first["id"], observed.id)
        self.assertEqual(first["state"], "failed")
        self.assertEqual(first["summary"], first["reason"])
        self.assertFalse(first["retryable"])
        self.assertGreaterEqual(first["ended_at"], first["started_at"])
        self.assertGreaterEqual(first["elapsed_ms"], 0)

        with self.queue.observe("sku", name='\\"' * 200) as current:
            current.stage = '\\"' * 120
            with self.queue.observe("rank", name='\\"' * 200) as observed:
                observed.fail("平台拒绝请求\x07 access_to\x00ken=private-token\nAuthorization: Bearer private-key")
            summary = self.queue.summary()
            self.assertEqual((summary["terminal_seq"], summary["failed_count"], summary["observed_count"]), (2, 2, 1))
            self.assertEqual(summary["last_terminal"]["error"], "平台拒绝请求")
            self.assertEqual(self.queue.detail()["recent"][0]["reason"], "平台拒绝请求")
            self.assertLessEqual(len(encode_summary(summary)), 1536)

        with self.queue.observe("title_ai") as observed:
            observed.fail("未配置 AI 渠道，" + "测" * 200)
        summary = self.queue.summary()
        reason = self.queue.detail()["recent"][0]["reason"]
        self.assertTrue(reason.startswith("未配置 AI 渠道"))
        self.assertLessEqual(len(reason.encode("utf-8")), 384)
        self.assertLessEqual(len(summary["last_terminal"]["error"].encode("utf-8")), 120)
        with self.queue.observe("title", name='\\"' * 100) as observed:
            observed.fail("失败" + '\\"' * 100 + "详情")
        summary = self.queue.summary()
        self.assertLess(len(encode_summary(summary)), 512)
        self.assertTrue(summary["last_terminal"]["error"].startswith("失败"))

    def test_orphan_rows_are_recovered_only_once_the_lease_is_held(self):
        self.seed_runs([
            ("orphan-1", "watched_hourly", "ui", "2026-12-16T10:00:00", None, "running", ""),
            ("ok-1", "watched_hourly", "ui", "2026-12-16T09:00:00", "2026-12-16T09:01:00", "ok", "done"),
        ])
        fresh = TaskQueue(self.path)
        # Without the lease, no recovery may happen: the running row stays untouched.
        self.assertEqual([t["state"] for t in fresh.detail()["recent"]], ["done"])
        with self.assertRaises(RuntimeError):
            fresh._recover_runs()
        with sqlite3.connect(self.path) as conn:
            self.assertEqual(conn.execute("SELECT status FROM sync_runs WHERE run_id='orphan-1'").fetchone(),
                             ("running",))
        with collection_lock(self.path):
            fresh._recover_runs()
        with sqlite3.connect(self.path) as conn:
            self.assertEqual(conn.execute("SELECT status FROM sync_runs WHERE run_id='orphan-1'").fetchone(),
                             ("error",))
        self.assertEqual(fresh.summary()["terminal_seq"], 0)
        self.assertEqual([t["state"] for t in fresh.detail()["recent"]], ["failed", "done"])
        self.assertEqual(fresh.summary()["failed_count"], 1)

    def test_external_lock_makes_new_tasks_wait_and_old_style_calls_report_busy(self):
        lease = try_acquire_collection_lock(self.path)
        self.addCleanup(lease.close)
        seen = []

        with patch("miao.task_queue.threading.Timer") as timer_cls, \
             patch("miao.task_queue.threading.Thread", InlineThread):
            task = self.queue.submit(TaskSpec("sync"), lambda t: seen.append(t.id) or {"status": "ok"})
            self.assertEqual(self.queue.summary()["blocked"], "collection_busy")
            self.assertEqual(self.queue.summary()["queued_count"], 1)
            self.assertEqual(seen, [])
            self.assertEqual(timer_cls.call_count, 1)
            self.assertEqual(timer_cls.call_args.args[0], 1)
            removed = self.control("remove", id=task.id, queue_rev=self.queue.queue_rev)
            self.assertEqual(removed["affected"], 1)
            self.assertEqual(self.queue.summary()["blocked"], None)
            self.assertEqual(self.queue.summary()["queued_count"], 0)
            # Legacy immediate admission reports collection_busy instead of queueing.
            with self.assertRaises(QueueError) as busy:
                self.queue.submit(TaskSpec("sync"), lambda _: None, immediate=True)
            self.assertEqual(busy.exception.code, "collection_busy")
        self.assertEqual(self.queue.summary()["running_count"], 0)

    def test_cancel_before_the_blocking_call_returns_still_holds_the_lock(self):
        lease = try_acquire_collection_lock(self.path)
        self.addCleanup(lease.close)
        wakes = []

        class DeferredTimer:
            def __init__(self, delay, target):
                self.delay, self.target = delay, target

            def start(self):
                wakes.append(self.target)

        entered = threading.Event()
        release = threading.Event()

        def execute(task):
            # The lease is held by the dispatcher; the worker blocks until told.
            entered.set()
            release.wait(3)
            task.check()
            return {"status": "ok"}

        with patch("miao.task_queue.threading.Timer", DeferredTimer):
            task = self.queue.submit(TaskSpec("daily"), execute)
            self.assertEqual(self.queue.summary()["blocked"], "collection_busy")
            lease.close()
            wakes.pop()()
            # The dispatch runs on its own thread and takes the lease itself;
            # wait for it to reach the blocking executor call.
            self.assertTrue(entered.wait(3))
        self.assertTrue(collection_is_busy(self.path))
        self.assertEqual(self.control("cancel", id=task.id)["affected"], 1)
        # Still busy while the executor is blocked inside the call.
        self.assertTrue(collection_is_busy(self.path))
        release.set()
        self.assertTrue(task.completion.wait(3))
        self.assertEqual(task.state, "cancelled")
        self.assertFalse(collection_is_busy(self.path))
        self.assertEqual(self.queue.summary()["running_count"], 0)
        # Another connection can now take the lease.
        retry = try_acquire_collection_lock(self.path)
        self.assertIsNotNone(retry)
        retry.close()

    def test_subprocess_holding_the_lock_blocks_new_but_not_recovery(self):
        marker = self.root / "child-ready"
        child_code = (
            "import sys, time\n"
            "from pathlib import Path\n"
            "from miao.collection_lock import collection_lock\n"
            "path, marker = map(Path, sys.argv[1:3])\n"
            "with collection_lock(path):\n"
            "    marker.touch()\n"
            "    time.sleep(30)\n"
        )
        child = subprocess.Popen([sys.executable, "-c", child_code, str(self.path), str(marker)])
        self.addCleanup(lambda: (child.poll() is None and child.kill(), child.wait(timeout=5)))
        deadline = time.monotonic() + 5
        while not marker.exists() and child.poll() is None and time.monotonic() < deadline:
            time.sleep(0.02)
        self.assertTrue(marker.exists())
        self.assertTrue(collection_is_busy(self.path))
        with patch("miao.task_queue.threading.Timer") as timer_cls:
            task = self.queue.submit(TaskSpec("sync"), lambda _: None)
            self.assertEqual(self.queue.summary()["blocked"], "collection_busy")
            timer_cls.assert_called_once()
            self.assertEqual(self.queue.summary()["queued_count"], 1)
            self.assertTrue(self.queue.begin_restart() is False)
            self.control("remove", id=task.id, queue_rev=self.queue.queue_rev)
        child.kill()
        child.wait(timeout=5)
        self.assertFalse(collection_is_busy(self.path))
        # The lock file is kept for reuse, never deleted.
        self.assertTrue(collection_lock_path(self.path).exists())

    def test_sealed_task_rejects_cancel_and_skip_with_too_late(self):
        entered, release = threading.Event(), threading.Event()

        def execute(task):
            entered.set()
            self.queue.seal(task)
            release.wait(3)
            return {"status": "ok"}

        task = self.queue.submit(TaskSpec("review_ai"), execute)
        self.assertTrue(entered.wait(3))
        for action in ("cancel", "skip"):
            with self.assertRaises(QueueError) as exc:
                self.control(action, id=task.id)
            self.assertEqual((exc.exception.code, exc.exception.status), ("too_late", 409))
        release.set()
        self.assertTrue(task.completion.wait(3))
        self.assertEqual(task.state, "done")

    def test_history_filters_terminal_states_and_caps_at_fifty(self):
        rows = []
        for index in range(60):
            status = ("ok", "partial", "error")[index % 3]
            summary = "[task:skipped] 已跳过" if index == 59 else (
                "[task:cancelled] 已取消" if index == 58 else (f"done {index}" if status == "ok" else ""))
            rows.append((f"run-{index:02d}", "watched_hourly", "ui", f"2026-12-16T10:{index:02d}:00",
                         f"2026-12-16T11:{index:02d}:00", status, summary))
        self.seed_runs(rows)
        fresh = TaskQueue(self.path)
        recent = fresh.detail()["recent"]
        self.assertEqual(len(recent), 50)
        self.assertEqual(recent[0]["state"], "skipped")
        self.assertEqual(recent[1]["state"], "cancelled")
        self.assertTrue(all(not t["retryable"] for t in recent))
        self.assertEqual(fresh.summary()["terminal_seq"], 0)
        self.assertEqual(fresh.summary()["last_terminal"], None)
        with sqlite3.connect(self.path) as conn:
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM sync_runs").fetchone(), (60,))
            self.assertEqual(conn.execute("PRAGMA integrity_check").fetchone(), ("ok",))

    def test_history_without_tables_starts_empty_and_survives_retry_marks(self):
        fresh = TaskQueue(self.root / "missing.sqlite")
        self.assertEqual(fresh.detail()["recent"], [])
        self.assertEqual(fresh.summary()["failed_count"], 0)
        self.assertEqual(fresh.detail()["terminal_seq"], 0)

    def test_history_names_summaries_and_24_hour_failure_cutoff(self):
        now = datetime(2026, 12, 16, 12, tzinfo=timezone.utc)
        recent = (now - timedelta(hours=23)).isoformat()
        boundary = (now - timedelta(hours=24)).isoformat()
        old = (now - timedelta(hours=24, seconds=1)).isoformat()
        summary = "日结补全：成功 0/5 项（完整补齐 0/1 天）；失败: 数据\x00暂不可用 cookie=private"
        self.seed_runs([
            ("old", "daily_backfill", "ui", old, old, "error", summary),
            ("recent", "watched_hourly", "ui", recent, recent, "partial", "失败(9): 数据延迟 token=private"),
            ("boundary", "configured", "ui", boundary, boundary, "error", "失" * 300),
            ("unknown-time", "daily_backfill", "ui", old, "invalid", "partial", ""),
        ])
        with db.write_connection(self.path) as conn:
            conn.execute("UPDATE sync_jobs SET name=? WHERE job_id='watched_hourly'", ("关注商品整点核心监控",))
            conn.execute("INSERT INTO sync_jobs(job_id,name,capabilities_json,updated_at) VALUES (?,?,?,?)",
                         ("configured", "自定义采集", "[]", recent))
        with patch("miao.task_queue.time.time", return_value=now.timestamp()):
            self.queue = TaskQueue(self.path)
        runs = {task["run_id"]: task for task in self.queue.detail()["recent"]}
        self.assertEqual(self.queue.summary()["failed_count"], 2)
        self.assertTrue(runs["old"]["resolved"])
        self.assertTrue(runs["unknown-time"]["resolved"])
        self.assertFalse(runs["recent"]["resolved"])
        self.assertFalse(runs["boundary"]["resolved"])
        self.assertEqual(runs["old"]["name"], "往日日结补全")
        self.assertEqual(runs["recent"]["name"], "关注商品-小时报")
        self.assertEqual(runs["boundary"]["name"], "自定义采集")
        self.assertEqual(runs["old"]["summary"], "日结补全：成功 0/5 项（完整补齐 0/1 天）；失败: 数据暂不可用")
        self.assertEqual(runs["recent"]["summary"], "失败(9): 数据延迟")
        self.assertIsNone(runs["recent"]["reason"])
        self.assertEqual(runs["unknown-time"]["summary"], "任务执行失败")
        self.assertEqual(len(runs["boundary"]["summary"].encode()), 384)
        self.control("pause")
        for kind, jid, name in [
            ("sync", "watched_hourly", "关注商品-小时报"),
            ("daily", "daily_backfill", "往日日结补全"),
            ("sync", "configured", "自定义采集"),
        ]:
            self.assertEqual(self.queue.submit(TaskSpec(kind, job_id=jid), lambda _: None).name, name)
        result = self.control("dismiss-failures", through_seq=0)
        self.assertEqual(result["affected"], 2)
        self.assertEqual(self.queue.summary()["failed_count"], 0)
        self.assertEqual(self.control("clear-completed", through_seq=0)["affected"], 4)
        with sqlite3.connect(self.path) as conn:
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM sync_runs").fetchone(), (4,))

    def test_request_ids_are_idempotent_per_client_and_conflict_on_body_change(self):
        body = {"epoch": self.queue.epoch, "request_id": "same-body"}
        first = self.queue.control("pause", body)
        self.assertEqual(first["affected"], 1)
        # Same client retries the same body: identical response, no new mutation.
        self.assertEqual(self.queue.control("pause", dict(body)), first)
        self.assertEqual(self.queue.rev, first["rev"])
        with self.assertRaises(QueueError) as conflict:
            self.queue.control("resume", dict(body))
        self.assertEqual(conflict.exception.code, "request_conflict")
        # A second client uses a different request_id and may resume.
        second = self.queue.control("resume", {"epoch": self.queue.epoch, "request_id": "other-body"})
        self.assertEqual(second["affected"], 1)
        self.assertFalse(self.queue.summary()["paused"])

    def test_retry_is_wrapped_by_retry_id_and_resolves_after_success(self):
        self.control("pause")
        outcomes = iter([{"status": "error"}, {"status": "ok"}])

        def execute(task):
            return next(outcomes)

        original = self.queue.submit(TaskSpec("review_ai"), execute)
        with patch("miao.task_queue.threading.Thread", InlineThread):
            self.control("resume")
            self.assertTrue(original.completion.wait(3))
            self.assertEqual(original.state, "failed")
            self.assertEqual(self.queue.summary()["failed_count"], 1)
            retry = self.control("retry", id=original.id)
            self.assertEqual(retry["task_id"] is not None, True)
            self.assertEqual(original.retry_id, retry["task_id"])
            self.assertEqual(self.queue.summary()["failed_count"], 0)
        # Retrying again while the retry is queued is rejected.
        with self.assertRaises(QueueError) as duplicated:
            self.control("retry", id=original.id)
        self.assertEqual(duplicated.exception.code, "already_retried")
        with patch("miao.task_queue.threading.Thread", InlineThread):
            self.control("resume")
        self.assertTrue(original.resolved)
        self.assertEqual(self.queue.summary()["failed_count"], 0)

    def test_removed_retry_restores_the_original_retryable_state(self):
        self.control("pause")
        original = self.queue.submit(TaskSpec("review_ai"), lambda _: {"status": "error"})
        self.control("resume")
        self.assertTrue(original.completion.wait(3))
        self.assertEqual(original.state, "failed")
        self.control("pause")
        retry = self.control("retry", id=original.id)
        self.assertIsNotNone(original.retry_id)
        self.control("remove", id=original.retry_id, queue_rev=self.queue.queue_rev)
        self.assertIsNone(original.retry_id)
        detail = {t["id"]: t for t in self.queue.detail()["recent"]}
        self.assertTrue(detail[original.id]["retryable"])
        self.assertFalse(detail[original.id]["resolved"])
        self.control("resume")
        again = self.control("retry", id=original.id)
        self.assertIsNotNone(again["task_id"])
        self.assertNotEqual(again["task_id"], retry["task_id"])
        self.assertEqual(original.retry_id, again["task_id"])

    def test_clear_completed_keeps_unresolved_failures_and_through_seq_boundary(self):
        self.control("resume")
        ok = self.queue.submit(TaskSpec("review_ai"), lambda _: {"status": "ok"})
        self.assertTrue(ok.completion.wait(3))
        bad = self.queue.submit(TaskSpec("review_ai"), lambda _: {"status": "error"})
        self.assertTrue(bad.completion.wait(3))
        self.assertEqual(self.queue.summary()["failed_count"], 1)
        cleared = self.control("clear-completed", through_seq=self.queue.terminal_seq)
        self.assertEqual(cleared["affected"], 1)
        recent = self.queue.detail()["recent"]
        self.assertEqual([t["id"] for t in recent], [bad.id])
        self.assertEqual(self.queue.summary()["failed_count"], 1)
        # A task finished after through_seq must survive the clear.
        fresh = self.queue.submit(TaskSpec("review_ai"), lambda _: {"status": "ok"})
        self.assertTrue(fresh.completion.wait(3))
        self.assertEqual(len(self.queue.detail()["recent"]), 2)
        with self.assertRaises(QueueError) as ahead:
            self.control("clear-completed", through_seq=self.queue.terminal_seq + 1)
        self.assertEqual(ahead.exception.code, "invalid_request")

    def test_detail_order_and_projection_fields_are_bounded(self):
        entered, release = threading.Event(), threading.Event()

        def execute(task):
            entered.set()
            release.wait(3)
            return {"status": "ok"}

        running = self.queue.submit(TaskSpec("sync", job_id="hourly", shop="A", args={"trigger": "ui"}), execute)
        self.assertTrue(entered.wait(3))
        self.control("pause")
        queued = self.queue.submit(TaskSpec("daily", job_id="daily_backfill", shop="A",
                                             args={"lookback_days": 7}), lambda _: None)
        detail = self.queue.detail()
        self.assertEqual([r["id"] for r in detail["running"]], [running.id])
        self.assertEqual(detail["queued"][0]["position"], 1)
        self.assertEqual(detail["queued"][0]["description"], "最近 7 天")
        self.assertIn("elapsed_ms", detail["running"][0])
        self.assertEqual(detail["running"][0]["logs"], [])
        self.assertNotIn("args", detail["queued"][0])
        self.assertNotIn("logs", detail["queued"][0])
        release.set()
        self.assertTrue(running.completion.wait(3))
        self.control("clear-queue", queue_rev=self.queue.queue_rev)
        self.control("resume")
        self.assertEqual(self.queue.summary()["terminal_seq"], 1)
        self.assertIn("elapsed_ms", self.queue.detail()["recent"][0])

    def test_summary_never_contains_logs_and_is_capped_for_extreme_names(self):
        self.control("pause")
        name = ("长" * 400) + '</script>"\'\\' + "\x00\x07"
        task = self.queue.submit(TaskSpec("review_ai"), lambda _: None, )
        task.name = name
        self.queue.report(task, {"current_step": name, "step_total": 3, "step_done": 1})
        self.control("resume")
        payload = self.queue.summary()
        encoded = encode_summary(payload)
        self.assertLessEqual(len(encoded), 1536)
        self.assertNotIn(b"\x00", encoded)
        decoded = encoded.decode("utf-8")
        self.assertNotIn("<script>", decoded)
        fresh = TaskQueue(self.root / "idle.sqlite")
        self.assertLess(len(encode_summary(fresh.summary())), 512)
