import base64
from contextlib import contextmanager
from datetime import datetime
from http.server import ThreadingHTTPServer
import itertools
import json
import sqlite3
from pathlib import Path
import tempfile
import threading
import time
import unittest
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from miao import ai, collector, query, reviews, server
from miao.collection_lock import collection_is_busy
from miao.config import CN
from miao.task_queue import Task, TaskSpec, encode_summary, get_queue


class HttpHarness(unittest.TestCase):
    """Shared loopback HTTP fixture; holds no test methods of its own."""

    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "tasks.sqlite"
        self.service = reviews.ReviewService(self.path)
        httpd = ThreadingHTTPServer(("127.0.0.1", 0),
                                   server.make_handler(self.path, password="test", review_service=self.service))
        thread = threading.Thread(target=httpd.serve_forever, kwargs={"poll_interval": .02}, daemon=True)
        thread.start()
        self.addCleanup(thread.join, 3)
        self.addCleanup(httpd.server_close)
        self.addCleanup(httpd.shutdown)
        self.url = f"http://127.0.0.1:{httpd.server_port}"
        self.queue = get_queue(self.path)
        self.requests = itertools.count()

    def request(self, path, payload=None, *, mode=False, authorized=True, media="application/json",
                response_header="Cache-Control"):
        headers = {}
        if authorized:
            headers["Authorization"] = "Basic " + base64.b64encode(b"user:test").decode()
        if mode:
            headers["X-Miao-Queue"] = "1"
        if payload is not None:
            headers["Content-Type"] = media
            if not isinstance(payload, bytes):
                payload = json.dumps(payload).encode()
        try:
            response = urlopen(Request(self.url + path, payload, headers), timeout=4)
        except HTTPError as exc:
            response = exc
        with response:
            raw = response.read()
            return response.status, response.headers.get(response_header), json.loads(raw) if raw.startswith(b"{") else raw

    def control(self, action, **fields):
        return self.request("/api/tasks/" + action, {
            "epoch": self.queue.epoch, "request_id": str(next(self.requests)), **fields,
        })

class TaskHttpTest(HttpHarness):
    def test_review_fetch_queues_text_classification_even_when_monitoring_off(self):
        from tests.test_review_ai_triage import MockTransport, row, with_media
        from miao import schema
        from miao.db import write_connection

        transport = MockTransport()
        self.service.transport_factory = transport.open
        with write_connection(self.path) as conn:
            schema.ensure_miao_schema(conn)
            conn.execute("INSERT INTO watched_items(shop,item_id,enabled,added_at) VALUES('A','1001',1,'2025-01-01')")
        reviews.bind_shop(self.path, shop="A", tenant_id="tenant-a", instance_id="chrome-a")
        transport.load([[row("plain", content="挺好"), with_media(row("pic", content="拉链坏了")),
                         with_media(row("good", content="合适")), row("default", content="该用户未填写评价内容")]])

        def classify(_db, texts, _runtime):
            return {i: "non_positive" if text == "拉链坏了" else "positive" for i, text in enumerate(texts)}

        with patch.object(ai, "get_review_sentiment_runtime", return_value={"ai_ready": True, "effective_model": "test"}), \
                patch.object(ai, "classify_review_sentiment", side_effect=classify) as model:
            status, _, result = self.request("/api/reviews/fetch", {"shop": "A"}, mode=True)
            self.assertEqual(status, 202)
            deadline = time.monotonic() + 5
            while self.queue.summary()["terminal_seq"] < 2 and time.monotonic() < deadline:
                time.sleep(.01)
            self.assertEqual(self.queue.summary()["terminal_seq"], 2)
            child = next(t for t in self.queue.detail()["recent"] if t["kind"] == "review_ai")
            self.assertEqual((child["parent_id"], child["state"]), (result["task_id"], "done"))
            model.assert_called_once()
            self.assertCountEqual(model.call_args.args[1], ["挺好", "拉链坏了", "合适"])
        page = self.request("/api/reviews?shop=A&limit=1")[2]
        self.assertEqual(page["items"][0]["feed_id"], "pic")
        self.assertEqual(page["counts"]["unhandled_media_review"], 1)
        self.assertEqual(page["counts"]["unhandled_default"], 1)

    def test_dismiss_failure_controls_and_snapshot_boundary(self):
        with self.queue.observe("sku") as first:
            first.fail("第一项失败")
        with self.queue.observe("sku") as second:
            second.fail("第二项失败")
        through_seq = self.request("/api/tasks/detail")[2]["terminal_seq"]
        with self.queue.observe("sku") as latest:
            latest.fail("新失败")
        body = {"epoch": self.queue.epoch, "request_id": "dismiss-first", "id": first.id}
        result = self.request("/api/tasks/dismiss", body)
        self.assertEqual((result[0], result[2]["changed"], result[2]["affected"]), (200, True, 1))
        self.assertEqual(self.request("/api/tasks/dismiss", body), result)
        self.assertEqual(self.request("/api/tasks/dismiss", dict(body, id=second.id))[2]["code"], "request_conflict")
        again = self.control("dismiss", id=first.id)
        self.assertEqual((again[0], again[2]["changed"], again[2]["affected"]), (200, False, 0))
        self.assertEqual(self.control("dismiss", id=second.id, extra=True)[0], 400)
        self.assertEqual(self.control("dismiss", id="missing")[0], 409)
        for seq in (-1, True, self.queue.terminal_seq + 1):
            self.assertEqual(self.control("dismiss-failures", through_seq=seq)[0], 400)
        self.assertEqual(self.control("dismiss-failures", through_seq=through_seq, extra=True)[0], 400)
        self.assertEqual(self.control("dismiss-failures", through_seq=through_seq)[2]["affected"], 1)
        self.assertEqual(self.control("dismiss-failures", through_seq=through_seq)[2]["affected"], 0)
        self.assertEqual(self.request("/api/tasks/summary")[2]["failed_count"], 1)
        self.assertEqual(self.control("dismiss", id=latest.id)[2]["affected"], 1)
        summary = self.request("/api/tasks/summary")[2]
        self.assertEqual(summary["failed_count"], 0)
        self.assertEqual(summary["last_terminal"]["id"], latest.id)
        self.assertNotIn("error", summary["last_terminal"])
        self.assertEqual(self.control("clear-completed", through_seq=summary["terminal_seq"])[2]["affected"], 3)
        done = self.queue.submit(TaskSpec("review_ai"), lambda _: {"status": "ok"})
        self.assertTrue(done.completion.wait(3))
        self.assertEqual(self.control("dismiss", id=done.id)[2]["code"], "not_dismissible")

    def test_summary_detail_controls_admission_and_validation(self):
        self.assertEqual(self.request("/api/tasks/summary", authorized=False)[:2], (401, "no-store"))
        status, cache, summary = self.request("/api/tasks/summary")
        self.assertEqual((status, cache, summary["current"]), (200, "no-store", None))
        self.assertEqual(self.request("/api/tasks/detail")[2]["terminal_seq"], 0)
        self.assertEqual(self.control("pause")[0], 200)
        path = "/api/sync/trigger"
        self.assertEqual(self.request(path, {})[2]["code"], "queue_paused")
        sync = self.request(path, {}, mode=True)
        daily = self.request("/api/sync/backfill_daily", {"dates": ["2026-12-01"]}, mode=True)
        self.assertEqual((sync[0], daily[0], sync[2]["queued"], sync[2]["running"]), (200, 200, True, False))
        first, second = sync[2]["task_id"], daily[2]["task_id"]
        self.assertEqual(self.control("promote", id=second, queue_rev=self.queue.queue_rev)[0], 200)
        self.assertEqual(self.control("remove", id=first, queue_rev=self.queue.queue_rev)[0], 200)
        self.assertEqual(self.control("cancel", id=first)[0], 404)
        self.assertEqual(self.control("clear-queue", queue_rev=0)[2]["code"], "stale_queue")
        self.assertEqual(self.control("clear-queue", queue_rev=self.queue.queue_rev)[2]["affected"], 1)
        self.assertEqual(self.control("clear-completed", through_seq=0)[0], 200)
        self.assertEqual(self.control("clear-completed", through_seq=1)[0], 400)

        for body, media, suffix, expected in [
            (b"{", "application/json", "", 400),
            (b"[]", "application/json", "", 400),
            (b"{}", "text/plain", "", 415),
            (b" " * 4097, "application/json", "", 413),
            (b"{}", "application/json", "?x=1", 400),
            (b'{"epoch":"a","epoch":"b","request_id":"x"}', "application/json", "", 400),
            ({"epoch": self.queue.epoch, "request_id": "x", "unknown": 1}, "application/json", "", 400),
            ({"epoch": "retired", "request_id": "x"}, "application/json", "", 409),
        ]:
            with self.subTest(expected=expected, body=str(body)[:40]):
                self.assertEqual(self.request("/api/tasks/pause" + suffix, body, media=media)[0], expected)

        for _ in range(100):
            self.queue.submit(TaskSpec("review_ai"), lambda _: None)
        self.assertEqual(self.request(path, {}, mode=True)[0], 429)
        self.control("clear-queue", queue_rev=self.queue.queue_rev)
        self.assertEqual(self.control("resume")[0], 200)

    def test_summary_uses_only_memory_and_bounds_escaped_progress_and_terminal_names(self):
        name = '\\"' * 200
        completed = self.queue.submit_batch([Task(TaskSpec("review_ai"), lambda _: None, name=name)])
        self.assertTrue(completed.completion.wait(3))
        with self.queue.observe("sku", "private-shop", name=name) as task:
            task.stage = '测试\\"' * 200
            with patch("miao.task_queue.read_connection", side_effect=AssertionError("unexpected SQLite access")), \
                 patch("miao.server.collection_is_busy", side_effect=AssertionError("unexpected lock probe")):
                status, _, body = self.request("/api/tasks/summary")
            self.assertEqual(status, 200)
            self.assertLessEqual(len(encode_summary(body)), 1536)
            self.assertEqual(body["current"]["intent"], None)
            self.assertNotIn("private-shop", str(body))
            self.assertNotIn("logs", body["current"])

    def test_stop_retry_and_restart_gate(self):
        entered, release = threading.Event(), threading.Event()

        def execute(task):
            entered.set()
            release.wait(3)
            task.check()

        for action in ("cancel", "skip"):
            entered.clear()
            release.clear()
            task = self.queue.submit(TaskSpec("review_ai"), execute)
            self.assertTrue(entered.wait(3))
            self.assertEqual(self.control(action, id=task.id)[0], 202)
            self.assertFalse(server.try_begin_restart(self.path, now=datetime(2026, 12, 16, 8, 20, tzinfo=CN))[0])
            release.set()
            self.assertTrue(task.completion.wait(3))
        failure = self.queue.submit(TaskSpec("review_ai"), lambda _: {"status": "error"})
        self.assertTrue(failure.completion.wait(3))
        self.control("pause")
        self.assertEqual(self.control("retry", id=failure.id)[0], 202)
        self.assertFalse(server.try_begin_restart(self.path, now=datetime(2026, 12, 16, 8, 20, tzinfo=CN))[0])
        self.control("clear-queue", queue_rev=self.queue.queue_rev)
        self.assertTrue(server.try_begin_restart(self.path, now=datetime(2026, 12, 16, 8, 20, tzinfo=CN))[0])
        self.assertEqual(self.request("/api/sync/trigger", {})[2]["code"], "restarting")
        self.assertEqual(self.request("/api/sku/fetch", {"item_id": "1"})[0], 503)

    def test_queued_monitor_rechecks_interval_and_disable_before_dispatch(self):
        from datetime import timedelta
        with sqlite3.connect(self.path) as conn:
            conn.execute("INSERT INTO watched_items(shop,item_id,enabled,added_at) VALUES ('A','1001',1,?)",
                         (datetime.now(CN).isoformat(),))
        reviews.set_config(self.path, "A", True)
        reviews.set_interval(self.path, "A", 11)
        now = datetime.now(CN) + timedelta(minutes=12)
        self.service.clock = lambda: now
        def tick():
            self.service.scheduler_tick(now, submit=lambda shop, slot: server._submit_review_fetch(
                self.queue, self.service, shop, slot=slot))
        self.control("pause")
        tick()
        tick()
        self.assertEqual(len(self.queue.waiting), 1)
        task = self.queue.waiting[0]
        reviews.set_config(self.path, "A", False)
        with patch("miao.review_taobao.scan_taobao") as scan:
            self.control("resume")
            self.assertTrue(task.completion.wait(4))
            self.assertIsNone(task.error)
            scan.assert_not_called()
        self.assertIsNone(reviews.get_config(self.path, "A")["last_run_id"])
        reviews.set_config(self.path, "A", True)
        now += timedelta(minutes=12)
        self.control("pause")
        tick()
        task = self.queue.waiting[0]
        with patch("miao.review_taobao.scan_taobao", return_value=reviews.Scan(
                "complete", [], [], True, empty_items=("1001",))) as scan:
            self.control("resume")
            self.assertTrue(task.completion.wait(4))
            tick()
            scan.assert_called_once()
        self.assertEqual(reviews.get_config(self.path, "A")["status"], "ok")

    def test_queued_taobao_without_seller_binding(self):
        with sqlite3.connect(self.path) as conn:
            conn.execute("INSERT INTO watched_items(shop,item_id,enabled,added_at) VALUES ('A','1001',1,?)",
                         (datetime.now(CN).isoformat(),))
        self.control("pause")
        with patch("miao.review_taobao.scan_taobao", return_value=reviews.Scan(
                "complete", [], [], True, empty_items=("1001",))) as scan:
            status, _, result = self.request("/api/reviews/fetch", {"shop":"A"}, mode=True)
            self.assertEqual(status, 202)
            with self.queue.lock:
                task = self.queue.waiting[0]
            self.assertEqual(result["task_id"], task.id)
            self.control("resume")
            self.assertTrue(task.completion.wait(4))
            scan.assert_called_once_with(["1001"], instance_id=None)
            config = self.request("/api/reviews/config?shop=A")[2]
            self.assertEqual((config["last_source"], config["status"], config["bound"]), ("taobao", "ok", False))

    def test_review_submission_modes(self):
        self.assertEqual(self.request("/api/reviews/fetch", {"shop": "A"}, mode=True)[0], 409)
        with patch.object(self.service, "binding_token", return_value=(b"test", 0)), \
             patch.object(self.service, "_accept", return_value={}), \
             patch.object(self.service, "run_accepted", return_value={"status": "ok"}), \
             patch.object(self.service, "after_collection"), \
             patch.object(self.service, "validate_reclassify", return_value=("A", "", 50, {})), \
             patch.object(self.service, "reclassify", return_value={"ok": True, "shop": "A", "still_pending": 0}):
            status, _, old = self.request("/api/reviews/fetch", {"shop": "A"})
            self.assertEqual((status, set(old)), (202, {"accepted", "shop", "run_id"}))
            with self.queue.lock:
                accepted_task = next(iter(self.queue.active.values()), None) or self.queue.recent[0]
            self.assertTrue(accepted_task.completion.wait(3))
            self.assertEqual(self.request("/api/reviews/reclassify", {"shop": "A"})[0], 200)
            self.control("pause")
            for suffix in ("fetch", "reclassify"):
                status, _, result = self.request("/api/reviews/" + suffix, {"shop": "A"}, mode=True)
                self.assertEqual((status, result["queued"], result["running"]), (202, True, False))

    def test_review_cancel_during_page_releases_lease_without_outage(self):
        reviews.bind_shop(self.path, shop="A", tenant_id="tenant-a", instance_id="fixture")
        entered, release = threading.Event(), threading.Event()
        self.addCleanup(release.set)

        class Transport:
            def identity(self):
                return reviews.Identity("tenant-a", "fixture", "operator-a")

            def page(self, _):
                entered.set()
                release.wait(3)
                raise reviews.ReviewFailure("risk")

        @contextmanager
        def transport_factory(_):
            yield Transport()

        self.service.transport_factory = transport_factory
        with patch.object(self.service, "on_sync_failure") as outage, \
             patch.object(self.service, "on_run_complete") as completed:
            status, _, collected = self.request("/api/reviews/fetch", {"shop": "A"}, mode=True)
            self.assertEqual(status, 202)
            self.assertTrue(entered.wait(3))
            with self.queue.lock:
                task = self.queue.active[collected["task_id"]]
            self.assertTrue(collection_is_busy(self.path))
            self.assertEqual(self.control("skip", id=task.id)[0], 202)
            release.set()
            self.assertTrue(task.completion.wait(3))
            outage.assert_not_called()
            completed.assert_not_called()
        self.assertFalse(collection_is_busy(self.path))
        with sqlite3.connect(self.path) as conn:
            self.assertEqual(conn.execute("SELECT status,summary FROM sync_runs").fetchone(),
                             ("error", "[task:skipped]"))
            self.assertEqual(conn.execute("SELECT baseline_at,paused_reason FROM review_sync_state").fetchone(),
                             (None, None))

    def test_queued_reviews_recheck_the_binding_before_creating_a_run(self):
        reviews.bind_shop(self.path, shop="A", tenant_id="tenant-a", instance_id="fixture")
        self.control("pause")
        status, _, collected = self.request("/api/reviews/fetch", {"shop": "A"}, mode=True)
        self.assertEqual(status, 202)
        with self.queue.lock:
            task = self.queue.waiting[0]
        self.assertEqual(collected["task_id"], task.id)
        reviews.bind_shop(self.path, shop="A", tenant_id="tenant-a", instance_id="new-fixture")
        with patch.object(self.service, "transport_factory") as transport:
            self.control("resume")
            self.assertTrue(task.completion.wait(3))
            self.assertEqual(task.state, "failed")
            transport.assert_not_called()
        with sqlite3.connect(self.path) as conn:
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM sync_runs").fetchone(), (0,))

    def test_four_observations_leave_original_responses(self):
        def observed(kind, result):
            def respond(*args, **kwargs):
                self.assertEqual(self.queue.detail()["running"][0]["kind"], kind)
                self.assertEqual(self.queue.detail()["running"][0]["state"], "observed")
                if isinstance(result, Exception):
                    raise result
                return result
            return respond

        self.control("pause")
        rank_failure = {"ok": False, "error": "类目暂不可用 Cookie: fixture-secret"}
        with patch.object(collector, "fetch_item_sku_sales", side_effect=observed("sku", {"shop": "A"})), \
             patch.object(query, "get_watched_sku", return_value={"sku": True}), \
             patch.object(collector, "fetch_item_title_analysis", side_effect=observed("title", {"shop": "A"})), \
             patch.object(query, "get_watched_title", return_value={"title": True}), \
             patch.object(collector, "fetch_market_search_rank_for_item",
                          side_effect=observed("rank", rank_failure)), \
             patch.object(ai, "analyze_title_search", side_effect=observed("title_ai", {"ok": True})):
            for path, expected, result in [
                ("sku/fetch", 200, {"sku": True, "fetch": {"shop": "A"}}),
                ("title/fetch", 200, {"title": True, "fetch": {"shop": "A"}}),
                ("title/ai_analyze", 200, {"ok": True}),
                ("title/search_rank/fetch", 400, rank_failure),
            ]:
                with self.subTest(path=path):
                    status, recorded, body = self.request(
                        "/api/" + path, {"shop": "A", "item_id": "1"},
                        response_header="X-Miao-Task-Error-Recorded",
                    )
                    self.assertEqual((status, body), (expected, result))
                    self.assertEqual(recorded, "1" if expected == 400 else None)
                    summary = self.request("/api/tasks/summary")[2]
                    self.assertEqual(summary["observed_count"], 0)
                    self.assertEqual(summary["terminal_seq"], int(expected == 400))
        self.assertEqual(summary["last_terminal"]["error"], "类目暂不可用")
        self.assertEqual(self.request("/api/tasks/detail")[2]["recent"][0]["reason"], "类目暂不可用")

        error = collector.CollectionError("sycm", "login", "/item", "平台要求重新登录（code=5810）")
        with patch.object(collector, "fetch_item_title_analysis", side_effect=observed("title", error)):
            status, recorded, body = self.request(
                "/api/title/fetch", {"shop": "A", "item_id": "1"},
                response_header="X-Miao-Task-Error-Recorded",
            )
        self.assertEqual((status, recorded, body), (500, "1", {"error": str(error)}))
        summary = self.request("/api/tasks/summary")[2]
        self.assertEqual((summary["terminal_seq"], summary["failed_count"]), (2, 2))
        self.assertEqual(summary["last_terminal"]["error"], "生意参谋 · 登录失效 · code=5810")
        recent = self.request("/api/tasks/detail")[2]["recent"]
        self.assertEqual([item["kind"] for item in recent], ["title", "rank"])
        self.assertEqual(recent[0]["summary"], summary["last_terminal"]["error"])
        self.assertTrue(all(item["state"] == "failed" and not item["retryable"] for item in recent))


class TaskHttpBatchTest(HttpHarness):
    """Batch HTTP coverage: full error mapping, legacy contract, schedule and observation."""

    def seed_sync_job(self, job_id="watched_hourly", *, schedule_hourly=1, enabled=1):
        from miao import db, schema
        with db.write_connection(self.path) as conn:
            schema.ensure_miao_schema(conn)
            conn.execute(
                "UPDATE sync_jobs SET schedule_hourly=?, enabled=? WHERE job_id=?", (schedule_hourly, enabled, job_id)
            )

    def test_error_status_mapping_covers_every_documented_code(self):
        epoch = self.queue.epoch
        # 404 on an unknown action and on an unknown id.
        self.assertEqual(self.request("/api/tasks/unknown", {"epoch": epoch, "request_id": "a"})[0], 404)
        body = self.request("/api/tasks/cancel", {"epoch": epoch, "request_id": "b", "id": "missing"})
        self.assertEqual(body[0], 404)
        self.assertEqual(body[2]["code"], "task_not_found")
        # 400 for a non-object body, unknown key, wrong type, and an oversized seq.
        for payload in ([], {"epoch": epoch, "request_id": "c", "extra": 1},
                        {"epoch": epoch, "request_id": "d", "id": 5},
                        {"epoch": epoch, "request_id": "e", "through_seq": 999}):
            suffix = "clear-completed" if "through_seq" in payload else "cancel"
            self.assertEqual(self.request("/api/tasks/" + suffix, payload)[0], 400, payload)
        # 409 stale_epoch.
        stale = self.request("/api/tasks/pause", {"epoch": "retired", "request_id": "f"})
        self.assertEqual((stale[0], stale[2]["code"]), (409, "stale_epoch"))
        # 409 not_running when cancelling a queued task, not_queued when promoting one that is not waiting.
        self.control("pause")
        waiting = self.request("/api/sync/trigger", {}, mode=True)[2]["task_id"]
        not_running = self.request("/api/tasks/cancel", {"epoch": epoch, "request_id": "g", "id": waiting})
        self.assertEqual((not_running[0], not_running[2]["code"]), (409, "not_running"))
        not_queued = self.request("/api/tasks/promote",
                                  {"epoch": epoch, "request_id": "h", "id": "nonexistent", "queue_rev": self.queue.queue_rev})
        self.assertEqual(not_queued[0], 404)
        # 409 not_retryable on a successful terminal entry.
        self.control("clear-queue", queue_rev=self.queue.queue_rev)
        self.control("resume")
        ok = self.queue.submit(TaskSpec("review_ai"), lambda _: {"status": "ok"})
        self.assertTrue(ok.completion.wait(3))
        not_retryable = self.request("/api/tasks/retry", {"epoch": epoch, "request_id": "i", "id": ok.id})
        self.assertEqual((not_retryable[0], not_retryable[2]["code"]), (409, "not_retryable"))
        # 429 when the waiting list is full.
        self.control("pause")
        for _ in range(100):
            self.queue.submit(TaskSpec("review_ai"), lambda _: None)
        full = self.request("/api/sync/trigger", {}, mode=True)
        self.assertEqual((full[0], full[2]["code"]), (429, "queue_full"))
        self.control("clear-queue", queue_rev=self.queue.queue_rev)
        self.control("resume")

    def test_task_control_requires_json_object_without_query_or_duplicate_keys(self):
        epoch = self.queue.epoch
        valid = json.dumps({"epoch": epoch, "request_id": "ok"}).encode()
        # Missing content type / wrong media type is 415.
        for media, expected in (("text/plain", 415), ("application/x-www-form-urlencoded", 415)):
            self.assertEqual(self.request("/api/tasks/pause", valid, media=media)[0], expected)
        # Duplicate media-type headers are rejected.
        self.assertEqual(self.request("/api/tasks/pause?debug=1", valid)[0], 400)
        self.assertEqual(self.request("/api/tasks/pause", b"[]")[0], 400)
        self.assertEqual(self.request("/api/tasks/pause", b'{"epoch":"a","epoch":"b","request_id":"x"}')[0], 400)
        self.assertEqual(self.request("/api/tasks/pause", b" " * 4096 + b"x")[0], 413)
        self.assertEqual(self.request("/api/tasks/pause", b"{}", authorized=False)[0], 401)
        # A 0-byte body is invalid rather than an empty object.
        self.assertEqual(self.request("/api/tasks/pause", b"")[0], 400)
        # Regardless of any of the above, the queue is untouched.
        self.assertFalse(self.queue.summary()["paused"])

    def test_legacy_sync_contract_is_unchanged_without_the_queue_header(self):
        self.seed_sync_job()
        entered, release = threading.Event(), threading.Event()

        def blocked_sync(*args, **kwargs):
            entered.set()
            release.wait(3)
            return {"status": "ok", "logs": []}

        with patch.object(collector, "run_sync_job", side_effect=blocked_sync):
            body = self.request("/api/sync/trigger", {})[2]
            self.assertEqual((body["accepted"], body["running"], body["job_id"]),
                             (True, True, "watched_hourly"))
            self.assertNotIn("task_id", body)
            self.assertTrue(entered.wait(3))
            # While one run is active, a second unheaded call reports the legacy busy contract.
            busy = self.request("/api/sync/trigger", {})[2]
            self.assertEqual((busy["accepted"], busy["running"], busy["code"]), (False, True, "queue_busy"))
            release.set()
        # Wait for the background run to settle before checking status.
        deadline = time.monotonic() + 3
        while self.queue.summary()["running_count"] and time.monotonic() < deadline:
            time.sleep(0.01)
        # Legacy daily backfill responds with the same shape.
        with patch.object(collector, "backfill_daily_settled", return_value={"status": "ok", "logs": []}):
            daily = self.request("/api/sync/backfill_daily", {"lookback_days": 3})[2]
            self.assertEqual((daily["accepted"], daily["running"], daily["job_id"]),
                             (True, True, "daily_backfill"))
        deadline = time.monotonic() + 3
        while self.queue.summary()["running_count"] and time.monotonic() < deadline:
            time.sleep(0.01)
        # The legacy status projection still exposes the documented keys.
        status = self.request("/api/sync/status")[2]
        for key in ("running", "job_id", "job_name", "step_done", "step_total", "current_step",
                    "logs", "last_result", "runs"):
            self.assertIn(key, status)

    def test_legacy_sync_reports_collection_busy_when_an_external_process_holds_the_lock(self):
        from miao.collection_lock import try_acquire_collection_lock
        self.seed_sync_job()
        lease = try_acquire_collection_lock(self.path)
        self.addCleanup(lease.close)
        body = self.request("/api/sync/trigger", {})[2]
        self.assertEqual((body["accepted"], body["running"], body["job_id"], body["code"]),
                         (False, True, None, "collection_busy"))
        # The queue-mode response also accepts (queued) so it waits for the lock instead.
        queued = self.request("/api/sync/trigger", {}, mode=True)[2]
        self.assertEqual((queued["accepted"], queued["queued"], queued["running"]), (True, True, False))
        self.control("clear-queue", queue_rev=self.queue.queue_rev)
        self.assertEqual(self.queue.summary()["blocked"], None)

    def test_legacy_reviews_reclassify_contract_is_unchanged(self):
        with patch.object(self.service, "validate_reclassify", return_value=("A", "", 50, {})), \
             patch.object(self.service, "reclassify",
                          return_value={"ok": True, "shop": "A", "scanned": 1, "classified": 1, "positive": 1,
                                        "non_positive": 0, "notified": 0, "still_pending": 0,
                                        "remaining_pending": 0, "message": "done"}):
            status, _, body = self.request("/api/reviews/reclassify", {"shop": "A"})
        self.assertEqual(status, 200)
        self.assertEqual(set(body), {"ok", "shop", "scanned", "classified", "positive", "non_positive",
                                     "notified", "still_pending", "remaining_pending", "message"})
        self.assertNotIn("task_id", body)

    def test_observation_uses_a_readonly_activity_and_blocks_restart(self):
        from datetime import datetime as dt
        entered, release = threading.Event(), threading.Event()

        def blocked(*args, **kwargs):
            entered.set()
            release.wait(3)
            return {"shop": "A"}

        with patch.object(collector, "fetch_item_sku_sales", side_effect=blocked), \
             patch.object(query, "get_watched_sku", return_value={"sku": True}):
            outcome = {}
            thread = threading.Thread(
                target=lambda: outcome.setdefault("result", self.request("/api/sku/fetch", {"item_id": "1", "shop": "A"})))
            thread.start()
            self.assertTrue(entered.wait(3))
            self.assertEqual(self.queue.summary()["observed_count"], 1)
            detail = self.queue.detail()
            self.assertEqual([r["state"] for r in detail["running"]], ["observed"])
            self.assertFalse(detail["running"][0]["cancellable"])
            late = dt(2026, 12, 16, 8, 20, tzinfo=CN)
            self.assertFalse(server.try_begin_restart(self.path, now=late)[0])
            release.set()
            thread.join(3)
        self.assertEqual(outcome["result"][0], 200)
        self.assertEqual(self.queue.summary()["observed_count"], 0)
        self.assertTrue(server.try_begin_restart(self.path, now=dt(2026, 12, 16, 8, 20, tzinfo=CN))[0])

    def test_restarting_returns_503_for_new_tasks_and_observation_then_allows_abort(self):
        from datetime import datetime as dt
        reviews.bind_shop(self.path, shop="A", tenant_id="tenant-a", instance_id="fixture")
        self.assertTrue(server.try_begin_restart(self.path, now=dt(2026, 12, 16, 8, 20, tzinfo=CN))[0])
        try:
            self.assertEqual(self.request("/api/sync/trigger", {}, mode=True)[0], 503)
            self.assertEqual(self.request("/api/sync/backfill_daily", {}, mode=True)[0], 503)
            self.assertEqual(self.request("/api/reviews/fetch", {"shop": "A"}, mode=True)[0], 503)
            # reclassify validates the AI configuration first (409 without a model), then the
            # queue refuses to accept work (503) once a model exists.
            self.assertEqual(self.request("/api/reviews/reclassify", {"shop": "A"}, mode=True)[0], 409)
            with patch.object(self.service, "validate_reclassify", return_value=("A", "", 50, {})):
                self.assertEqual(self.request("/api/reviews/reclassify", {"shop": "A"}, mode=True)[0], 503)
            self.assertEqual(self.request("/api/sku/fetch", {"item_id": "1"})[0], 503)
            self.assertEqual(self.request("/api/title/fetch", {"item_id": "1"})[0], 503)
            self.assertEqual(self.request("/api/title/search_rank/fetch", {"item_id": "1"})[0], 503)
            self.assertEqual(self.request("/api/title/ai_analyze", {"item_id": "1"})[0], 503)
            # Pause/resume still work while closing: they mutate no pending task.
            self.assertEqual(self.control("pause")[0], 200)
            self.assertEqual(self.control("resume")[0], 200)
        finally:
            self.queue.abort_restart()
        self.assertEqual(self.request("/api/tasks/summary")[2]["paused"], False)
        # After the abort, the queue accepts again.
        entered, release = threading.Event(), threading.Event()

        def blocked_sync(*args, **kwargs):
            entered.set()
            release.wait(3)
            return {"status": "ok", "logs": []}

        with patch.object(collector, "run_sync_job", side_effect=blocked_sync):
            status, _, accepted = self.request("/api/sync/trigger", {}, mode=True)
            self.assertEqual((status, accepted["accepted"], accepted["running"]), (200, True, True))
            self.assertTrue(entered.wait(3))
            self.assertEqual(self.queue.summary()["running_count"], 1)
            release.set()
        deadline = __import__("time").monotonic() + 3
        while self.queue.summary()["running_count"] and __import__("time").monotonic() < deadline:
            __import__("time").sleep(0.01)
        self.assertEqual(self.queue.summary()["running_count"], 0)

    def test_summary_and_detail_reflect_queue_state_after_control(self):
        self.control("pause")
        created = self.request("/api/sync/trigger", {}, mode=True)[2]
        summary = self.request("/api/tasks/summary")[2]
        self.assertEqual((summary["paused"], summary["queued_count"], summary["running_count"]),
                         (True, 1, 0))
        detail = self.request("/api/tasks/detail")[2]
        self.assertEqual(detail["queued"][0]["id"], created["task_id"])
        self.assertEqual(detail["queued"][0]["position"], 1)
        self.assertEqual(detail["queued"][0]["state"], "queued")
        # Cache-Control is no-store for both projections.
        self.assertEqual(self.request("/api/tasks/summary")[1], "no-store")
        self.assertEqual(self.request("/api/tasks/detail")[1], "no-store")
        self.control("clear-queue", queue_rev=self.queue.queue_rev)
        self.control("resume")

    def test_schedule_trigger_dedupes_slot_and_skips_when_not_due(self):
        from datetime import datetime as dt
        self.seed_sync_job()
        hour_start = "2026-12-16T10:00:00"
        with patch.object(collector, "hourly_jobs_due", return_value=["watched_hourly"]), \
             patch.object(collector, "recheck_hourly_jobs", return_value=["watched_hourly"]), \
             patch.object(collector, "run_sync_job", return_value={"status": "ok", "logs": []}):
            with patch("miao.server.datetime") as fake:
                fake.now.return_value = dt(2026, 12, 16, 10, 0, 0, tzinfo=CN)
                first = server._trigger_async_sync_jobs(
                    self.path, [], trigger="schedule", hour_start=hour_start, queue_mode=True)
            self.assertTrue(first["accepted"])
            # The same slot is not re-admitted while it is already held in memory.
            with patch("miao.server.datetime") as fake:
                fake.now.return_value = dt(2026, 12, 16, 10, 0, 0, tzinfo=CN)
                second = server._trigger_async_sync_jobs(
                    self.path, [], trigger="schedule", hour_start=hour_start, queue_mode=True)
            self.assertFalse(second["accepted"])
            # The slot record stays in memory for the hour, so the duplicate never re-enters.
            self.assertEqual(sum(1 for item in self.queue._slots if item[0] == "sync"), 1)
        self.queue = get_queue(self.path)
        self.control("clear-queue", queue_rev=self.queue.queue_rev)

    def test_clear_completed_requires_a_through_seq_not_in_the_future(self):
        ok = self.queue.submit(TaskSpec("review_ai"), lambda _: {"status": "ok"})
        self.assertTrue(ok.completion.wait(3))
        detail = self.request("/api/tasks/detail")[2]
        self.assertEqual(detail["terminal_seq"], 1)
        self.assertEqual(self.control("clear-completed", through_seq=2)[0], 400)
        cleared = self.control("clear-completed", through_seq=1)
        self.assertEqual((cleared[0], cleared[2]["affected"]), (200, 1))
        self.assertEqual(self.request("/api/tasks/detail")[2]["recent"], [])
        self.assertEqual(self.request("/api/tasks/summary")[2]["last_terminal"], None)
