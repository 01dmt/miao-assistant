"""Offline tests for /api/auth/sources, binding-aware dispatch, and pause isolation."""
from __future__ import annotations

from dataclasses import replace
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer
import json
from pathlib import Path
import tempfile
import threading
import time
import unittest
from unittest.mock import Mock, patch

from miao import (
    account_sources,
    auth,
    collection_lock,
    collector,
    competitors,
    login_recovery,
    reviews,
    schema,
    server,
)
from miao.db import immediate_transaction, write_connection
from miao.task_queue import CollectionBinding, QueueError, TaskQueue, TaskSpec, get_queue
from tests import test_competitors as comp_fixture

ITEM = comp_fixture.ITEM
RAW = comp_fixture.RAW


class InlineThread:
    def __init__(self, *, target, **kwargs):
        self.target = target

    def start(self):
        self.target()


class _BaseTempDB(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.db_path = Path(self.tmp.name) / "miao.sqlite"
        with write_connection(self.db_path) as conn:
            schema.ensure_miao_schema(conn)


class AuthSourcesApiTests(_BaseTempDB):
    def setUp(self):
        super().setUp()
        handler = server.make_handler(self.db_path)
        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), handler)
        self.port = self.httpd.server_address[1]
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()
        self.addCleanup(self._stop_server)

    def _stop_server(self):
        self.httpd.shutdown()
        self.httpd.server_close()

    def _request(self, method: str, path: str, body=None, headers: dict[str, str] | None = None):
        hdrs = dict(headers or {})
        payload = None
        if body is not None:
            if isinstance(body, (bytes, bytearray)):
                payload = bytes(body)
            elif isinstance(body, str):
                payload = body.encode("utf-8")
            else:
                payload = json.dumps(body, ensure_ascii=False).encode("utf-8")
            hdrs.setdefault("Content-Type", "application/json")
            hdrs.setdefault("Content-Length", str(len(payload)))
        conn = HTTPConnection("127.0.0.1", self.port, timeout=5)
        try:
            conn.request(method, path, body=payload, headers=hdrs)
            resp = conn.getresponse()
            raw = resp.read().decode("utf-8")
            return resp.status, json.loads(raw) if raw else None
        finally:
            conn.close()

    def test_get_sources_returns_list_and_rejects_query(self):
        expected = {"shops": [{"shop": "A店", "enabled": True, "watched_count": 2}], "platform": auth.current_platform()}
        with patch.object(account_sources, "list_sources", return_value=expected) as mock_list:
            status, payload = self._request("GET", "/api/auth/sources")
            self.assertEqual(status, 200)
            self.assertEqual(payload, expected)
            mock_list.assert_called_once()
        for bad_path in ("/api/auth/sources?shop=A", "/api/auth/sources?"):
            status, payload = self._request("GET", bad_path)
            self.assertEqual(status, 400)
            self.assertEqual(payload["code"], "invalid_request")

    def test_post_sources_enforces_same_origin(self):
        body = {"action": "bind", "shop": "A店", "shop_uid": "1001", "instance_id": "inst-1", "expected_version": 0}
        with patch.object(account_sources, "save_source") as mock_save:
            for hdrs in (
                {"Sec-Fetch-Site": "cross-site"},
                {"Sec-Fetch-Site": "same-site"},
                {"Origin": "https://evil.example"},
                {"Origin": "null"},
                {"Origin": ""},
            ):
                status, payload = self._request("POST", "/api/auth/sources", body, hdrs)
                self.assertEqual(status, 403)
                self.assertEqual(payload["code"], "forbidden")
            mock_save.assert_not_called()

            mock_save.return_value = {"shops": [], "platform": auth.current_platform()}
            status, payload = self._request(
                "POST",
                "/api/auth/sources",
                body,
                {"Origin": f"http://127.0.0.1:{self.port}", "Sec-Fetch-Site": "same-origin"},
            )
            self.assertEqual(status, 200)
            self.assertEqual(payload["shops"], [])
            mock_save.assert_called_once()

    def test_post_sources_strict_http_and_field_validation(self):
        valid_bind = {"action": "bind", "shop": "A店", "shop_uid": "1001", "instance_id": "inst-1", "expected_version": 0}
        with patch.object(account_sources, "save_source") as mock_save:
            # Query string rejected
            status, _ = self._request("POST", "/api/auth/sources?x=1", valid_bind)
            self.assertEqual(status, 400)
            # Wrong Content-Type
            status, _ = self._request(
                "POST", "/api/auth/sources", valid_bind, {"Content-Type": "text/plain"}
            )
            self.assertEqual(status, 415)
            # Body too large
            status, _ = self._request(
                "POST", "/api/auth/sources", json.dumps({"pad": "x" * 17000})
            )
            self.assertEqual(status, 413)
            # Duplicate JSON key
            status, _ = self._request(
                "POST",
                "/api/auth/sources",
                '{"action":"disable","action":"disable","shop":"A","expected_version":1}',
            )
            self.assertEqual(status, 400)
            # Empty body
            status, _ = self._request("POST", "/api/auth/sources", b"")
            self.assertEqual(status, 400)
            # Bad JSON / non-dict
            for raw in (b"{bad", b"[]", b'"str"', b"123"):
                status, _ = self._request("POST", "/api/auth/sources", raw)
                self.assertEqual(status, 400)
            # Invalid action / fields / types
            bad_bodies = [
                {"action": "enable", "shop": "A店", "expected_version": 0},
                {"action": "bind", "shop": "A店", "shop_uid": "1001", "instance_id": "inst-1"},
                {**valid_bind, "extra": True},
                {**valid_bind, "expected_version": True},
                {**valid_bind, "expected_version": -1},
                {**valid_bind, "expected_version": 1.0},
                {**valid_bind, "shop": " A店 "},
                {**valid_bind, "shop": ""},
                {**valid_bind, "shop": "A\n店"},
                {**valid_bind, "shop_uid": "1001 2"},
                {**valid_bind, "instance_id": "inst 1"},
                {"action": "disable", "shop": "A店", "expected_version": 1, "instance_id": "inst-1"},
                {"action": "disable", "shop": "A店", "expected_version": False},
                {"action": "disable", "shop": "", "expected_version": 0},
            ]
            for bad in bad_bodies:
                status, payload = self._request("POST", "/api/auth/sources", bad)
                self.assertEqual(status, 400, msg=f"Expected 400 for {bad!r}")
                self.assertEqual(payload["code"], "invalid_request")
            mock_save.assert_not_called()

    def test_post_sources_valid_bind_and_disable_and_safe_errors(self):
        ret = {"shops": [{"shop": "A店", "enabled": False, "version": 2}], "platform": auth.current_platform()}
        with patch.object(account_sources, "save_source", return_value=ret) as mock_save:
            status, payload = self._request(
                "POST", "/api/auth/sources", {"action": "disable", "shop": "A店", "expected_version": 1}
            )
            self.assertEqual(status, 200)
            self.assertEqual(payload, ret)
            self.assertEqual(
                mock_save.call_args[0][1],
                {"action": "disable", "shop": "A店", "expected_version": 1},
            )

        with patch.object(account_sources, "save_source", side_effect=ValueError("绑定版本不匹配")):
            status, payload = self._request(
                "POST", "/api/auth/sources", {"action": "disable", "shop": "A店", "expected_version": 0}
            )
            self.assertEqual(status, 400)
            self.assertEqual(payload["error"], "绑定版本不匹配")

        with patch.object(
            account_sources,
            "save_source",
            side_effect=ValueError("bad cookie=secret_xyz token=abc"),
        ):
            status, payload = self._request(
                "POST", "/api/auth/sources", {"action": "disable", "shop": "A店", "expected_version": 0}
            )
            self.assertEqual(status, 400)
            self.assertNotIn("secret_xyz", json.dumps(payload))
            self.assertNotIn("cookie", json.dumps(payload).lower())

        with patch.object(
            account_sources, "save_source", side_effect=collection_lock.CollectionBusy()
        ):
            status, payload = self._request(
                "POST", "/api/auth/sources", {"action": "disable", "shop": "A店", "expected_version": 0}
            )
            self.assertEqual(status, 409)
            self.assertEqual(payload["code"], "collection_busy")

        with patch.object(
            account_sources, "save_source", side_effect=RuntimeError("Traceback internal_secret")
        ):
            status, payload = self._request(
                "POST", "/api/auth/sources", {"action": "disable", "shop": "A店", "expected_version": 0}
            )
            self.assertEqual(status, 500)
            self.assertNotIn("internal_secret", json.dumps(payload))

    def test_post_sources_accepts_dotted_bridge_instance_name(self):
        dotted = "bridge.instance"
        self.assertEqual(competitors._instance_value(dotted), dotted)
        body = {
            "action": "bind",
            "shop": "A店",
            "shop_uid": "1001",
            "instance_id": dotted,
            "expected_version": 0,
        }
        ret = {"shops": [{"shop": "A店", "instance_id": dotted, "enabled": True, "version": 1}],
               "platform": auth.current_platform()}
        with patch.object(account_sources, "save_source", return_value=ret) as mock_save:
            status, payload = self._request("POST", "/api/auth/sources", body)
            self.assertEqual(status, 200)
            self.assertEqual(payload, ret)
            self.assertEqual(mock_save.call_args[0][1]["instance_id"], dotted)


class ShopDispatchBindingTests(_BaseTempDB):
    def _seed_two_shops(self):
        with write_connection(self.db_path) as conn, immediate_transaction(conn):
            conn.execute(
                "INSERT INTO watched_items(shop, item_id, enabled, added_at) VALUES('A店', '111', 1, '2026-01-01T10:00:00+08:00')"
            )
            conn.execute(
                "INSERT INTO watched_items(shop, item_id, enabled, added_at) VALUES('B店', '222', 1, '2026-01-01T10:00:00+08:00')"
            )

    def test_production_get_queue_injects_binding_lookup(self):
        queue = get_queue(self.db_path)
        binding = CollectionBinding("shop_abc123", "shop", "A店", "default", 1)
        spec = TaskSpec("sync", "ui", "watched_hourly", "A店", {"trigger": "ui"}, binding=binding)
        ran = []
        with patch.object(account_sources, "binding_lookup", return_value=binding) as mock_lookup, \
                patch("miao.task_queue.threading.Thread", InlineThread):
            task = queue.submit(spec, lambda t: ran.append(t.spec.binding))
        self.assertEqual(task.state, "done")
        self.assertEqual(ran, [binding])
        mock_lookup.assert_called_once()
        self.assertEqual(mock_lookup.call_args[0][1], binding.account_source_id)
        self.assertNotIn(binding.account_source_id, json.dumps(queue.detail()))

        ran.clear()
        with patch.object(account_sources, "binding_lookup", return_value=replace(binding, version=2)):
            with self.assertRaises(QueueError) as ctx:
                queue.submit(spec, lambda t: ran.append("bad"), immediate=True)
        self.assertEqual(ctx.exception.code, "source_unverified")
        self.assertEqual(ran, [])

    def test_bound_sync_and_daily_attach_binding_even_when_global_shop_differs(self):
        self._seed_two_shops()
        b_binding = CollectionBinding("shop_bbb", "shop", "B店", "default", 3)
        calls = []
        with patch.object(auth, "get_auth_config", return_value={"shop": "A店", "shop_uid": "1001", "mode": "extension"}), \
                patch.object(account_sources, "shop_binding", return_value=b_binding), \
                patch.object(account_sources, "binding_lookup", return_value=b_binding), \
                patch.object(collector, "run_sync_job", side_effect=lambda *a, **kw: calls.append(("sync", kw["shop"])) or {"status": "ok"}), \
                patch.object(collector, "backfill_daily_settled", side_effect=lambda *a, **kw: calls.append(("daily", kw["shop"])) or {"status": "ok"}), \
                patch("miao.task_queue.threading.Thread", InlineThread):
            queue = get_queue(self.db_path)
            queue.control("pause", {"epoch": queue.epoch, "request_id": "p1"})
            r1 = server._trigger_async_sync(self.db_path, "watched_hourly", shop="B店", queue_mode=True)
            r2 = server._trigger_async_daily_backfill(self.db_path, shop="B店", queue_mode=True)
            self.assertTrue(r1["accepted"])
            self.assertTrue(r2["accepted"])
            self.assertEqual([t.spec.binding for t in queue.waiting], [b_binding, b_binding])
            queue.control("resume", {"epoch": queue.epoch, "request_id": "r1"})
        self.assertEqual(calls, [("sync", "B店"), ("daily", "B店")])

    def test_disabled_shop_binding_never_downgrades_to_legacy(self):
        with write_connection(self.db_path) as conn, immediate_transaction(conn):
            conn.execute(
                "INSERT INTO watched_items(shop, item_id, enabled, added_at) VALUES('A店', '111', 1, '2026-01-01T10:00:00+08:00')"
            )
        with patch.object(account_sources, "shop_binding", side_effect=ValueError("该店铺账号已禁用")), \
                patch.object(collector, "submission_shop") as mock_sub:
            with self.assertRaises(ValueError):
                server._trigger_async_sync(self.db_path, "watched_hourly", shop="A店", queue_mode=True)
            with self.assertRaises(ValueError):
                server._trigger_async_daily_backfill(self.db_path, shop="A店", queue_mode=True)
            mock_sub.assert_not_called()

    def test_unbound_legacy_db_preserves_strict_submission_shop_check(self):
        self._seed_two_shops()
        with patch.object(account_sources, "shop_binding", return_value=None), \
                patch.object(auth, "get_auth_config", return_value={"shop": "", "shop_uid": "", "mode": "auto"}):
            with self.assertRaises(collector.CollectionError):
                server._trigger_async_sync(self.db_path, "watched_hourly", shop="A店", queue_mode=True)

    def test_unbound_queued_task_rejected_if_shop_becomes_bound_or_disabled(self):
        with write_connection(self.db_path) as conn, immediate_transaction(conn):
            conn.execute(
                "INSERT INTO watched_items(shop, item_id, enabled, added_at) VALUES('A店', '111', 1, '2026-01-01T10:00:00+08:00')"
            )
        queue = get_queue(self.db_path)
        calls = []
        state = {"binding": None, "error": None}

        def fake_shop_binding(_db, _shop):
            if state["error"]:
                raise state["error"]
            return state["binding"]

        with patch.object(account_sources, "shop_binding", side_effect=fake_shop_binding), \
                patch.object(collector, "run_sync_job", side_effect=lambda *a, **kw: calls.append("ran") or {"status": "ok"}), \
                patch("miao.task_queue.threading.Thread", InlineThread):
            queue.control("pause", {"epoch": queue.epoch, "request_id": "p-ub"})
            resp = server._trigger_async_sync(self.db_path, "watched_hourly", shop="A店", queue_mode=True)
            # Now bind the shop while the unbound task is still queued.
            state["binding"] = CollectionBinding("shop_new", "shop", "A店", "default", 1)
            queue.control("resume", {"epoch": queue.epoch, "request_id": "r-ub"})
            entry = next(t for t in queue.detail()["recent"] if t["id"] == resp["task_id"])
            self.assertEqual(entry["state"], "failed")
            self.assertIn("绑定", entry["reason"])
            self.assertEqual(calls, [])

            # Retry of that unbound failed task must also be refused.
            with self.assertRaises(QueueError) as ctx:
                queue.control("retry", {"epoch": queue.epoch, "request_id": "rt-ub", "id": resp["task_id"]})
            self.assertEqual(ctx.exception.code, "source_unverified")

            # Disabled state also refuses an already-queued unbound task.
            state["binding"] = None
            state["error"] = None
            queue.control("pause", {"epoch": queue.epoch, "request_id": "p-ub2"})
            resp2 = server._trigger_async_sync(self.db_path, "watched_hourly", shop="A店", queue_mode=True)
            state["error"] = ValueError("该店铺账号已禁用")
            queue.control("resume", {"epoch": queue.epoch, "request_id": "r-ub2"})
            entry2 = next(t for t in queue.detail()["recent"] if t["id"] == resp2["task_id"])
            self.assertEqual(entry2["state"], "failed")
            self.assertEqual(calls, [])

    def test_bound_retry_rejected_when_binding_changes(self):
        with write_connection(self.db_path) as conn, immediate_transaction(conn):
            conn.execute(
                "INSERT INTO watched_items(shop, item_id, enabled, added_at) VALUES('A店', '111', 1, '2026-01-01T10:00:00+08:00')"
            )
        b1 = CollectionBinding("shop_aaa", "shop", "A店", "default", 1)
        b2 = CollectionBinding("shop_aaa", "shop", "A店", "default", 2)
        current = {"value": b1}
        queue = get_queue(self.db_path)
        with patch.object(account_sources, "shop_binding", side_effect=lambda *_: current["value"]), \
                patch.object(account_sources, "binding_lookup", side_effect=lambda *_: current["value"]), \
                patch.object(collector, "run_sync_job", return_value={"status": "error"}), \
                patch("miao.task_queue.threading.Thread", InlineThread):
            resp = server._trigger_async_sync(self.db_path, "watched_hourly", shop="A店", queue_mode=True)
            current["value"] = b2
            with self.assertRaises(QueueError) as ctx:
                queue.control("retry", {"epoch": queue.epoch, "request_id": "rt-b", "id": resp["task_id"]})
            self.assertEqual(ctx.exception.code, "source_unverified")

    def test_review_fetch_preserves_qianniu_binding_recheck(self):
        service = Mock()
        service.binding_token.return_value = "tok-1"
        queue = get_queue(self.db_path)
        with patch.object(reviews, "_key", return_value="A店"), \
                patch("miao.task_queue.threading.Thread", InlineThread):
            queue.control("pause", {"epoch": queue.epoch, "request_id": "p-rv"})
            resp = server._submit_review_fetch(queue, service, "A店")
            self.assertIsNone(queue.waiting[0].spec.binding)
            service._accept.return_value = {"run": 1}
            service.run_accepted.return_value = {"status": "ok"}
            queue.control("resume", {"epoch": queue.epoch, "request_id": "r-rv"})
        self.assertTrue(resp["accepted"])
        service.run_accepted.assert_called_once()
        self.assertEqual(service.run_accepted.call_args.kwargs["expected"], "tok-1")


class CompetitorBindingAndPauseIsolationTests(comp_fixture.CompetitorBase):
    def _write_shop_login_paused(self, paused: bool):
        status = {
            "paused": paused,
            "reason": "challenge" if paused else "",
            "enabled": True,
            "shop": "A店",
            "platform": "生意参谋",
            "message": "需要验证" if paused else "",
            "updated_at": "2026-01-01T10:00:00+08:00",
        }
        return patch.object(login_recovery, "status", return_value=status)

    def test_competitor_submit_attaches_buyer_binding_and_rejects_changes(self):
        self.save({"url": RAW, "enabled": True, "interval_minutes": 15})
        self.configure("buyer-1")
        queue = get_queue(self.path)
        binding = account_sources.buyer_binding(self.path)
        self.assertIsNotNone(binding)
        self.assertEqual(binding.role, "buyer")
        self.assertIsNone(binding.shop)
        self.source.error = comp_fixture.FakeSourceError("fetch_failed")
        first = competitors.submit_fetch(queue, self.service, ITEM, trigger="manual")
        self.wait_task_terminal(queue, first["task_id"], {"failed"})
        self.source.error = None
        # Rebind changes generation/version -> retry must stop with source_unverified.
        self.configure("buyer-2")
        with self.assertRaises(QueueError) as ctx:
            queue.control("retry", {"epoch": queue.epoch, "request_id": "c-rt1", "id": first["task_id"]})
        self.assertEqual(ctx.exception.code, "source_unverified")

    def test_competitor_unbound_queued_rejected_when_buyer_becomes_bound(self):
        self.save({"url": RAW, "enabled": True, "interval_minutes": 15})
        self.configure("buyer-1")
        queue = get_queue(self.path)
        real_binding = account_sources.buyer_binding(self.path)
        state = {"binding": None}
        with patch.object(account_sources, "buyer_binding", side_effect=lambda *_: state["binding"]), \
                patch("miao.task_queue.threading.Thread", InlineThread):
            queue.control("pause", {"epoch": queue.epoch, "request_id": "cp1"})
            resp = competitors.submit_fetch(queue, self.service, ITEM, trigger="manual")
            self.assertIsNone(queue.waiting[0].spec.binding)
            state["binding"] = real_binding
            queue.control("resume", {"epoch": queue.epoch, "request_id": "cr1"})
            entry = next(t for t in queue.detail()["recent"] if t["id"] == resp["task_id"])
            self.assertEqual(entry["state"], "failed")
            self.assertEqual(len(self.source.fetch_calls), 0)

    def test_shop_login_pause_does_not_block_competitor_all_modes(self):
        self.save({"url": RAW, "enabled": True, "interval_minutes": 15})
        self.configure("buyer-1")
        self.service._scheduler_enabled_override = True
        self.clock.advance(minutes=15)
        queue = get_queue(self.path)
        with self._write_shop_login_paused(True), \
                patch("miao.task_queue.threading.Thread", InlineThread):
            # 1) Queued behind a paused shop task: shop waits, competitor runs!
            shop_task = queue.submit(
                TaskSpec("sync", "ui", "watched_hourly", "A店"),
                lambda t: {"status": "ok"},
            )
            self.assertEqual(shop_task.state, "queued")
            self.assertEqual(queue.blocked, "login")

            # 2) Manual competitor task runs even while shop task is waiting.
            manual = competitors.submit_fetch(queue, self.service, ITEM, trigger="manual")
            self.assertEqual(manual["accepted"], True)
            manual_entry = next(t for t in queue.detail()["recent"] if t["id"] == manual["task_id"])
            self.assertEqual(manual_entry["state"], "done")
            self.assertEqual(shop_task.state, "queued")
            self.assertEqual(queue.blocked, "login")

            # 3) Scheduled competitor task runs.
            self.clock.advance(minutes=15)
            sched = competitors.submit_fetch(queue, self.service, ITEM, trigger="schedule")
            sched_entry = next(t for t in queue.detail()["recent"] if t["id"] == sched["task_id"])
            self.assertEqual(sched_entry["state"], "done")

            # 4) Retry of a failed competitor task runs.
            self.source.error = comp_fixture.FakeSourceError("fetch_failed")
            fail_resp = competitors.submit_fetch(queue, self.service, ITEM, trigger="manual")
            self.source.error = None
            retry_resp = queue.control(
                "retry", {"epoch": queue.epoch, "request_id": "shop-paused-retry", "id": fail_resp["task_id"]}
            )
            retry_entry = next(t for t in queue.detail()["recent"] if t["id"] == retry_resp["task_id"])
            self.assertEqual(retry_entry["state"], "done")

            # 5) Immediate competitor task is not refused with queue_paused.
            queue.control("clear-queue", {"epoch": queue.epoch, "request_id": "clr", "queue_rev": queue.queue_rev})
            buyer_task = queue.submit(
                TaskSpec("sync", "ui", competitors.TASK_JOB_ID, None),
                lambda t: {"status": "ok"},
                immediate=True,
            )
            self.assertEqual(buyer_task.state, "done")
            # Shop task with immediate=True is STILL blocked.
            with self.assertRaises(QueueError) as ctx:
                queue.submit(
                    TaskSpec("sync", "ui", "watched_hourly", "A店"),
                    lambda t: {"status": "ok"},
                    immediate=True,
                )
            self.assertEqual(ctx.exception.code, "queue_paused")

    def test_buyer_pause_does_not_block_shop_tasks(self):
        self.save({"url": RAW, "enabled": True, "interval_minutes": 15})
        self.configure("buyer-1")
        self.service._scheduler_enabled_override = True
        self.clock.advance(minutes=15)
        self.source.error = comp_fixture.FakeSourceError("risk")
        res = self.service.execute_fetch(self.service.fetch_token(ITEM, trigger="manual"))
        self.assertEqual(res["code"], "risk")
        # Scheduled competitor stays paused.
        self.assertEqual(self.service.due_items(self.clock.value), [])
        # Shop sync/daily/review_fetch all run normally.
        queue = get_queue(self.path)
        ran = []
        with patch("miao.task_queue.threading.Thread", InlineThread):
            for kind, jid, shop in (
                ("sync", "watched_hourly", "A店"),
                ("daily", "daily_backfill", "A店"),
                ("review_fetch", "reviews", "A店"),
            ):
                task = queue.submit(
                    TaskSpec(kind, "ui", jid, shop),
                    lambda t: ran.append(t.spec.kind) or {"status": "ok"},
                )
                self.assertEqual(task.state, "done")
        self.assertEqual(ran, ["sync", "daily", "review_fetch"])

    def test_finish_does_not_requeue_loop_for_buyer_or_ai_tasks(self):
        queue = TaskQueue(self.path)
        calls = {"buyer": 0, "ai": 0, "shop": 0}

        def buyer_exec(_task):
            calls["buyer"] += 1
            raise login_recovery.Paused("challenge")

        def ai_exec(_task):
            calls["ai"] += 1
            raise login_recovery.Paused("challenge")

        def shop_exec(_task):
            calls["shop"] += 1
            raise login_recovery.Paused("challenge")

        with self._write_shop_login_paused(True), \
                patch("miao.task_queue.threading.Thread", InlineThread):
            buyer = queue.submit(TaskSpec("sync", "ui", competitors.TASK_JOB_ID, None), buyer_exec)
            ai = queue.submit(TaskSpec("review_ai", "ui", shop="A店"), ai_exec)
            shop = queue.submit(TaskSpec("sync", "ui", "watched_hourly", "A店"), shop_exec)
        self.assertEqual(buyer.state, "failed")
        self.assertEqual(calls["buyer"], 1)
        self.assertEqual(ai.state, "failed")
        self.assertEqual(calls["ai"], 1)
        self.assertEqual(shop.state, "queued")
        self.assertEqual(calls["shop"], 0)
        self.assertEqual(queue.blocked, "login")

    def test_shop_task_requeued_once_when_pause_triggers_mid_run(self):
        queue = TaskQueue(self.path)
        paused = {"flag": False}
        calls = []

        def fake_status(_path):
            return {"paused": paused["flag"], "reason": "challenge" if paused["flag"] else ""}

        def shop_exec(_task):
            calls.append(1)
            paused["flag"] = True
            raise login_recovery.Paused("challenge")

        with patch.object(login_recovery, "status", side_effect=fake_status), \
                patch("miao.task_queue.threading.Thread", InlineThread):
            shop = queue.submit(TaskSpec("sync", "ui", "watched_hourly", "A店"), shop_exec)
        self.assertEqual(len(calls), 1)
        self.assertEqual(shop.state, "queued")
        self.assertEqual(queue.blocked, "login")

    def test_collection_lock_serializes_buyer_and_shop_and_dedupes_buyer(self):
        queue = TaskQueue(self.path)
        entered = threading.Event()
        release = threading.Event()
        order = []

        def buyer_exec(_task):
            order.append("buyer_start")
            entered.set()
            release.wait(5)
            order.append("buyer_end")
            return {"status": "ok"}

        t1 = queue.submit(
            TaskSpec("sync", "ui", competitors.TASK_JOB_ID, None, dedupe_key=f"competitor:{ITEM}"),
            buyer_exec,
        )
        self.assertTrue(entered.wait(5))
        # Dedupe holds while running.
        t1_dup = queue.submit(
            TaskSpec("sync", "ui", competitors.TASK_JOB_ID, None, dedupe_key=f"competitor:{ITEM}"),
            lambda _t: order.append("dup"),
        )
        self.assertIs(t1_dup, t1)
        # Shop task waits behind running buyer task.
        t_shop = queue.submit(
            TaskSpec("sync", "ui", "watched_hourly", "A店"),
            lambda _t: order.append("shop") or {"status": "ok"},
        )
        time.sleep(0.05)
        self.assertEqual(t_shop.state, "queued")
        release.set()
        self.assertTrue(t1.completion.wait(5))
        self.assertTrue(t_shop.completion.wait(5))
        self.assertEqual(order, ["buyer_start", "buyer_end", "shop"])

    def test_external_collection_lock_still_blocks_competitor_until_released(self):
        queue = TaskQueue(self.path)
        done = []
        with self._write_shop_login_paused(True):
            with collection_lock.collection_lock(self.path):
                with patch.object(queue, "_schedule_wake"):
                    task = queue.submit(
                        TaskSpec("sync", "ui", competitors.TASK_JOB_ID, None),
                        lambda _t: done.append("ran") or {"status": "ok"},
                    )
                self.assertEqual(task.state, "queued")
                self.assertEqual(queue.blocked, "collection_busy")
                self.assertEqual(done, [])
            with queue.lock:
                queue._wake = None
            with patch("miao.task_queue.threading.Thread", InlineThread):
                queue.pump()
        self.assertEqual(task.state, "done")
        self.assertEqual(done, ["ran"])


class ShopBuyerConflictAndPerShopPauseTests(comp_fixture.CompetitorBase):
    def _write_shop_source(self, shop: str, *, shop_uid: str, operator_uid: str,
                           instance_id: str, enabled: bool = True, version: int = 1,
                           nickname: str = ""):
        plat = auth.current_platform()
        key = f"account_sources:{plat}"
        with write_connection(self.path) as conn, immediate_transaction(conn):
            row = conn.execute("SELECT value_json FROM miao_settings WHERE key=?", (key,)).fetchone()
            data = json.loads(row[0]) if row else {"version": 1, "shops": {}}
            data.setdefault("shops", {})[shop] = {
                "shop": shop,
                "shop_uid": shop_uid,
                "operator_uid": operator_uid,
                "instance_id": instance_id,
                "account_source_id": account_sources._shop_source_id(plat, shop),
                "version": version,
                "egress_profile_id": "default",
                "enabled": enabled,
                "verified_at": "2026-01-01T10:00:00+08:00",
                "nickname": nickname,
            }
            conn.execute(
                "INSERT OR REPLACE INTO miao_settings(key, value_json, updated_at) "
                "VALUES(?, ?, '2026-01-01T10:00:00+08:00')",
                (key, json.dumps(data, ensure_ascii=False)),
            )

    def _bind_real_shop(self, shop: str, *, shop_uid: str, operator_uid: str,
                        instance_id: str, expected_version: int = 0):
        nick = f"{shop}:客服" if operator_uid != shop_uid else shop
        listed = {
            "browser_binding": instance_id,
            "current": {"loggedIn": True, "uid": operator_uid, "nick": nick},
        }
        identity = {
            "main_user_id": shop_uid,
            "run_as_shop_title": shop,
            "login_user_name": nick,
        }
        with patch.object(account_sources, "_probe_env", return_value={}), \
                patch.object(auth, "_live_list", return_value=listed), \
                patch.object(auth, "_fetch_shop_identity", return_value=identity):
            return account_sources.save_source(
                self.path,
                {
                    "action": "bind",
                    "shop": shop,
                    "shop_uid": shop_uid,
                    "instance_id": instance_id,
                    "expected_version": expected_version,
                },
            )

    def test_shop_bound_first_blocks_buyer_same_instance_and_same_uid_diff_instance(self):
        self._bind_real_shop("A店", shop_uid="1001", operator_uid="2002", instance_id="shop-inst-a")

        # 1) Same instance rejected before even probing platform.
        self.source.probe_calls.clear()
        with self.assertRaises(competitors.CompetitorError) as ctx:
            self.service.save_buyer({"buyer_instance": "shop-inst-a"})
        self.assertEqual((ctx.exception.code, ctx.exception.status), ("buyer_identity_conflict", 409))
        self.assertEqual(self.source.probe_calls, [])

        # 2) Different instance, same shop_uid rejected without writing buyer config.
        self.source.uid_by_instance["other-inst-1"] = "1001"
        with self.assertRaises(competitors.CompetitorError) as ctx:
            self.service.save_buyer({"buyer_instance": "other-inst-1"})
        self.assertEqual((ctx.exception.code, ctx.exception.status), ("buyer_identity_conflict", 409))

        # 3) Different instance, same operator_uid rejected without writing buyer config.
        self.source.uid_by_instance["other-inst-2"] = "2002"
        with self.assertRaises(competitors.CompetitorError) as ctx:
            self.service.save_buyer({"buyer_instance": "other-inst-2"})
        self.assertEqual((ctx.exception.code, ctx.exception.status), ("buyer_identity_conflict", 409))

        # Existing shop authorization stays intact and buyer config remains empty.
        src = account_sources.get_shop_source(self.path, "A店")
        self.assertTrue(src["enabled"])
        self.assertEqual(src["instance_id"], "shop-inst-a")
        self.assertIsNotNone(account_sources.shop_binding(self.path, "A店"))
        self.assertEqual(self.service.get_buyer()["binding"]["status"], "unconfigured")

        # 4) Different instance + different UID succeeds cleanly.
        self.source.uid_by_instance["buyer-ok"] = "9999"
        saved = self.service.save_buyer({"buyer_instance": "buyer-ok"})
        self.assertTrue(saved["ok"])
        self.assertEqual(saved["binding"]["instance_id"], "buyer-ok")
        self.assertIsNotNone(account_sources.shop_binding(self.path, "A店"))
        self.assertIsNotNone(account_sources.buyer_binding(self.path))

    def test_shop_bound_first_in_txn_race_and_dotted_instance_in_known_identities(self):
        # Shop appears right between probe and BEGIN IMMEDIATE inside _save_binding.
        orig_probe = self.service._probe_identity_details

        def probe_then_bind_shop(instance):
            res = orig_probe(instance)
            self._write_shop_source(
                "A店", shop_uid="1001", operator_uid="2002", instance_id="bridge.instance"
            )
            return res

        self.source.uid_by_instance["buyer-race"] = "2002"
        with patch.object(self.service, "_probe_identity_details", side_effect=probe_then_bind_shop):
            with self.assertRaises(competitors.CompetitorError) as ctx:
                self.service.save_buyer({"buyer_instance": "buyer-race"})
        self.assertEqual((ctx.exception.code, ctx.exception.status), ("buyer_identity_conflict", 409))
        self.assertEqual(self.service.get_buyer()["binding"]["status"], "unconfigured")
        instances, uids = self.service._known_merchant_identities()
        self.assertIn("bridge.instance", instances)
        self.assertTrue({"1001", "2002"} <= uids)

    def test_shop_bound_first_filters_discover_and_fails_check_buyer(self):
        self._bind_real_shop("A店", shop_uid="1001", operator_uid="2002", instance_id="shop-inst-a")
        listed = {
            "ok": True,
            "instances": [
                {"id": "shop-inst-a", "uid": "5555", "nick": "买家甲", "loggedIn": True},
                {"id": "other-main", "uid": "1001", "nick": "买家乙", "loggedIn": True},
                {"id": "other-op", "uid": "2002", "nick": "买家丙", "loggedIn": True},
                {"id": "clean-buyer", "uid": "9999", "nick": "独立买家", "loggedIn": True},
            ],
        }
        with patch.object(auth, "_run_bridge_account_op", return_value=listed):
            discovered = self.service.discover_buyers(env={})
        self.assertEqual([x["instance_id"] for x in discovered["instances"]], ["clean-buyer"])

        # Disabled shop source does NOT block buyer save or check.
        self._write_shop_source(
            "A店", shop_uid="1001", operator_uid="2002", instance_id="shop-inst-a", enabled=False, version=2
        )
        self.source.uid_by_instance["buyer-reuse"] = "2002"
        self.assertTrue(self.service.save_buyer({"buyer_instance": "buyer-reuse"})["ok"])

        # Re-enabling shop source causes check_buyer to detect conflict inside transaction without deadlock.
        self._write_shop_source(
            "A店", shop_uid="1001", operator_uid="2002", instance_id="shop-inst-a", enabled=True, version=3
        )
        checked = self.service.check_buyer({"buyer_instance": "buyer-reuse"})
        self.assertFalse(checked["ok"])
        self.assertEqual(checked["code"], "buyer_identity_conflict")

    def test_buyer_bound_first_blocks_shop_same_instance_and_same_uid_diff_instance(self):
        self.source.uid_by_instance["buyer-inst"] = "8888"
        self.assertTrue(self.service.save_buyer({"buyer_instance": "buyer-inst"})["ok"])

        # Same instance rejected.
        with self.assertRaises(ValueError):
            self._bind_real_shop("A店", shop_uid="1001", operator_uid="1001", instance_id="buyer-inst")
        # Different instance, same shop_uid rejected.
        with self.assertRaises(ValueError):
            self._bind_real_shop("A店", shop_uid="8888", operator_uid="2002", instance_id="shop-inst-x")
        # Different instance, same operator_uid rejected.
        with self.assertRaises(ValueError):
            self._bind_real_shop("A店", shop_uid="1001", operator_uid="8888", instance_id="shop-inst-y")

        # Existing buyer binding remains intact and no shop binding was created.
        self.assertEqual(self.service.get_buyer()["binding"]["instance_id"], "buyer-inst")
        self.assertIsNotNone(account_sources.buyer_binding(self.path))
        self.assertIsNone(account_sources.get_shop_source(self.path, "A店"))

    def test_two_shops_independent_pause_isolation_and_buyer_task(self):
        self._bind_real_shop("A店", shop_uid="1001", operator_uid="1001", instance_id="shop-inst-a")
        self._bind_real_shop("B店", shop_uid="2001", operator_uid="2001", instance_id="shop-inst-b")
        self.source.uid_by_instance["buyer-1"] = "9999"
        self.save({"url": RAW, "enabled": True, "interval_minutes": 15})
        self.configure("buyer-1")
        binding_a = account_sources.shop_binding(self.path, "A店")
        binding_b = account_sources.shop_binding(self.path, "B店")
        queue = get_queue(self.path)
        ran = []

        paused_a = {"paused": True, "reason": "challenge", "shop": "A店", "enabled": True}
        with patch.object(login_recovery, "status", return_value=paused_a), \
                patch("miao.task_queue.threading.Thread", InlineThread):
            task_a = queue.submit(
                TaskSpec("sync", "ui", "watched_hourly", "A店", binding=binding_a),
                lambda t: ran.append("A") or {"status": "ok"},
            )
            task_b_unbound = queue.submit(
                TaskSpec("sync", "ui", "watched_hourly", "B店"),
                lambda t: ran.append("B_unbound") or {"status": "ok"},
            )
            self.assertEqual(task_a.state, "queued")
            self.assertEqual(task_b_unbound.state, "queued")
            self.assertEqual(queue.blocked, "login")

            # Independently bound shop B runs while A is paused!
            task_b = queue.submit(
                TaskSpec("sync", "ui", "watched_hourly", "B店", binding=binding_b),
                lambda t: ran.append("B") or {"status": "ok"},
            )
            self.assertEqual(task_b.state, "done")
            # Personal buyer task also runs while A is paused!
            buyer_resp = competitors.submit_fetch(queue, self.service, ITEM, trigger="manual")
            buyer_entry = next(t for t in queue.detail()["recent"] if t["id"] == buyer_resp["task_id"])
            self.assertEqual(buyer_entry["state"], "done")
            self.assertEqual(task_a.state, "queued")
            self.assertEqual(task_b_unbound.state, "queued")
            self.assertEqual(queue.blocked, "login")

            # finish() does NOT requeue-loop for independently bound B raising Paused.
            b_pause_calls = []
            task_b_fail = queue.submit(
                TaskSpec("sync", "ui", "watched_hourly", "B店", binding=binding_b),
                lambda t: (b_pause_calls.append(1), (_ for _ in ()).throw(login_recovery.Paused("challenge"))),
            )
            self.assertEqual(task_b_fail.state, "failed")
            self.assertEqual(b_pause_calls, [1])

            # Immediate mode: bound B allowed; A and unbound B refused.
            queue.control("clear-queue", {"epoch": queue.epoch, "request_id": "clr-2", "queue_rev": queue.queue_rev})
            task_b_imm = queue.submit(
                TaskSpec("sync", "ui", "watched_hourly", "B店", binding=binding_b),
                lambda t: ran.append("B_imm") or {"status": "ok"},
                immediate=True,
            )
            self.assertEqual(task_b_imm.state, "done")
            with self.assertRaises(QueueError) as ctx:
                queue.submit(
                    TaskSpec("sync", "ui", "watched_hourly", "A店", binding=binding_a),
                    lambda t: ran.append("A_imm") or {"status": "ok"},
                    immediate=True,
                )
            self.assertEqual(ctx.exception.code, "queue_paused")
            with self.assertRaises(QueueError) as ctx2:
                queue.submit(
                    TaskSpec("sync", "ui", "watched_hourly", "B店"),
                    lambda t: ran.append("B_ub_imm") or {"status": "ok"},
                    immediate=True,
                )
            self.assertEqual(ctx2.exception.code, "queue_paused")

        # Legacy pause WITHOUT shop field conservatively blocks even independently bound B.
        legacy_pause = {"paused": True, "reason": "challenge", "shop": "", "enabled": True}
        with patch.object(login_recovery, "status", return_value=legacy_pause), \
                patch("miao.task_queue.threading.Thread", InlineThread):
            task_b_legacy = queue.submit(
                TaskSpec("sync", "ui", "watched_hourly", "B店", binding=binding_b),
                lambda t: ran.append("B_legacy") or {"status": "ok"},
            )
            self.assertEqual(task_b_legacy.state, "queued")
            self.assertEqual(queue.blocked, "login")
            buyer_resp2 = competitors.submit_fetch(queue, self.service, ITEM, trigger="manual")
            buyer_entry2 = next(t for t in queue.detail()["recent"] if t["id"] == buyer_resp2["task_id"])
            self.assertEqual(buyer_entry2["state"], "done")
            self.assertEqual(task_b_legacy.state, "queued")
        self.assertEqual(ran, ["B", "B_imm"])

    def test_notify_review_sync_failure_per_shop_pause_isolation(self):
        self._bind_real_shop("A店", shop_uid="1001", operator_uid="1001", instance_id="shop-inst-a")
        self._bind_real_shop("B店", shop_uid="2001", operator_uid="2001", instance_id="shop-inst-b")
        with patch.object(server.notify, "dispatch_notification") as mock_notify:
            # Paused shop A suppresses A's notification and unbound shop C's notification,
            # but allows independently bound shop B's notification.
            with patch.object(login_recovery, "status", return_value={"paused": True, "shop": "A店"}):
                server._notify_review_sync_failure(self.path, "A店", "r1", "login")
                server._notify_review_sync_failure(self.path, "C店", "r2", "login")
                self.assertEqual(mock_notify.call_count, 0)
                server._notify_review_sync_failure(self.path, "B店", "r3", "login")
                self.assertEqual(mock_notify.call_count, 1)
            # Legacy pause without shop suppresses even bound B.
            with patch.object(login_recovery, "status", return_value={"paused": True, "shop": ""}):
                server._notify_review_sync_failure(self.path, "B店", "r4", "login")
                self.assertEqual(mock_notify.call_count, 1)

    def test_disabled_or_reversioned_shop_b_fails_source_unverified_while_shop_a_paused(self):
        self._bind_real_shop("B店", shop_uid="2001", operator_uid="2001", instance_id="shop-inst-b")
        binding_b_v1 = account_sources.shop_binding(self.path, "B店")
        queue = get_queue(self.path)
        ran = []
        lookup_calls = []
        real_lookup = account_sources.binding_lookup

        def tracked_lookup(db_p, source_id):
            lookup_calls.append(collection_lock.collection_is_busy(self.path))
            return real_lookup(db_p, source_id)

        # Case 1: Sol repro — queue bound B while paused, disable B, pause A, resume/pump.
        queue.control("pause", {"epoch": queue.epoch, "request_id": "sol-pause-1"})
        task_disabled = queue.submit(
            TaskSpec("sync", "ui", "watched_hourly", "B店", binding=binding_b_v1),
            lambda t: ran.append("B_disabled") or {"status": "ok"},
        )
        with patch.object(account_sources, "_probe_env", return_value={}):
            account_sources.save_source(
                self.path,
                {"action": "disable", "shop": "B店", "expected_version": binding_b_v1.version},
            )
        paused_a = {"paused": True, "reason": "challenge", "shop": "A店", "enabled": True}
        with patch.object(login_recovery, "status", return_value=paused_a), \
                patch.object(account_sources, "binding_lookup", side_effect=tracked_lookup), \
                patch("miao.task_queue.threading.Thread", InlineThread):
            queue.control("resume", {"epoch": queue.epoch, "request_id": "sol-resume-1"})
        self.assertEqual(task_disabled.state, "failed")
        self.assertEqual(getattr(task_disabled.error, "code", None), "source_unverified")
        self.assertEqual(ran, [])
        self.assertEqual(queue.waiting, [])
        self.assertIsNone(queue.blocked)
        # Verified once under the collection lease, never inside queue.lock during pump.
        self.assertEqual(lookup_calls, [True])

        # Case 2: Re-bind B (version bump) while paused, then pause A, resume/pump.
        lookup_calls.clear()
        self._bind_real_shop(
            "B店", shop_uid="2001", operator_uid="2002", instance_id="shop-inst-b2",
            expected_version=binding_b_v1.version + 1,
        )
        binding_b_v2 = account_sources.shop_binding(self.path, "B店")
        self.assertGreater(binding_b_v2.version, binding_b_v1.version)
        queue.control("pause", {"epoch": queue.epoch, "request_id": "sol-pause-2"})
        task_reversioned = queue.submit(
            TaskSpec("sync", "ui", "watched_hourly", "B店", binding=binding_b_v2),
            lambda t: ran.append("B_reversioned") or {"status": "ok"},
        )
        self._bind_real_shop(
            "B店", shop_uid="2001", operator_uid="2003", instance_id="shop-inst-b3",
            expected_version=binding_b_v2.version,
        )
        with patch.object(login_recovery, "status", return_value=paused_a), \
                patch.object(account_sources, "binding_lookup", side_effect=tracked_lookup), \
                patch("miao.task_queue.threading.Thread", InlineThread):
            queue.control("resume", {"epoch": queue.epoch, "request_id": "sol-resume-2"})
        self.assertEqual(task_reversioned.state, "failed")
        self.assertEqual(getattr(task_reversioned.error, "code", None), "source_unverified")
        self.assertEqual(ran, [])
        self.assertEqual(queue.waiting, [])
        self.assertIsNone(queue.blocked)
        self.assertEqual(lookup_calls, [True])


if __name__ == "__main__":
    unittest.main()
