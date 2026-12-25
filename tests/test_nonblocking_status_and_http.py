"""Tests for non-blocking status probes, HTTP server concurrency and slow API observability."""
from __future__ import annotations

import contextlib
import io
import json
from http.client import HTTPConnection
import os
from pathlib import Path
import sqlite3
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock
from urllib.request import urlopen

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from miao import browser, competitors, query as mq, schema, server, sysops, virtual_display
from miao.db import write_connection


class LegacyStatusManager:
    """Mimics pre-existing test doubles with the old get_status signature."""

    def __init__(self) -> None:
        self.calls: list[tuple[Path, bool]] = []

    def get_status(self, db_path, *, include_memory=False):
        self.calls.append((Path(db_path), include_memory))
        return {"legacy": True, "include_memory": include_memory}


class ModernStatusManager:
    def __init__(self) -> None:
        self.kwargs: list[dict] = []

    def get_status(self, db_path, *, include_memory=False, max_age=0.0, nonblocking=False):
        self.kwargs.append({
            "include_memory": include_memory,
            "max_age": max_age,
            "nonblocking": nonblocking,
        })
        return {"modern": True}


class ForceRefreshStatusManager:
    def __init__(self) -> None:
        self.kwargs: list[dict] = []

    def get_status(
        self, db_path, *, include_memory=False, max_age=0.0,
        nonblocking=False, force_refresh=False,
    ):
        self.kwargs.append({
            "include_memory": include_memory,
            "max_age": max_age,
            "nonblocking": nonblocking,
            "force_refresh": force_refresh,
        })
        return {"modern": True, "force_refresh": force_refresh}


class NonBlockingStatusAndHttpTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.db = Path(self.tmp.name) / "miao.sqlite3"
        with write_connection(self.db) as conn:
            schema.ensure_miao_schema(conn)

        # Keep status probes fast and deterministic on every platform.
        for target in ("_posix_find_profile_pids", "_win_find_profile_pids"):
            patcher = mock.patch.object(browser, target, return_value=[])
            patcher.start()
            self.addCleanup(patcher.stop)
        for mgr in (browser.get_manager("shop"), browser.get_buyer_manager()):
            mgr.invalidate_status_cache()

    def _wait_until(self, predicate, timeout: float = 2.0) -> bool:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if predicate():
                return True
            time.sleep(0.01)
        return bool(predicate())

    @contextlib.contextmanager
    def _serve(self, **handler_kwargs):
        handler = server.make_handler(self.db, **handler_kwargs)
        httpd = server.MiaoHTTPServer(("127.0.0.1", 0), handler)
        thread = threading.Thread(
            target=httpd.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True,
        )
        thread.start()
        try:
            yield httpd.server_address[1]
        finally:
            httpd.shutdown()
            httpd.server_close()
            thread.join(timeout=3)

    # ---- 1. ManagedBrowserManager non-blocking status ----

    def test_nonblocking_get_status_returns_busy_immediately_while_lock_held(self) -> None:
        mgr = browser.ManagedBrowserManager(role="shop")
        held = threading.Event()
        release = threading.Event()

        def hold_lock() -> None:
            with mgr._lock:
                mgr._busy_op = "start"
                held.set()
                release.wait(2.0)

        holder = threading.Thread(target=hold_lock, daemon=True)
        holder.start()
        self.assertTrue(held.wait(1.0))
        try:
            started = time.monotonic()
            status = mgr.get_status(self.db, nonblocking=True)
            elapsed = time.monotonic() - started
        finally:
            release.set()
            holder.join(timeout=2.0)
        self.assertLess(elapsed, 0.1)
        self.assertTrue(status["busy"])
        self.assertEqual(status["busy_op"], "start")
        self.assertEqual(status["role"], "shop")
        self.assertIn("config", status)
        self.assertIn("cft", status)

    def test_nonblocking_get_status_reuses_latest_snapshot_when_busy(self) -> None:
        mgr = browser.ManagedBrowserManager(role="shop")
        live = mgr.get_status(self.db)
        self.assertIn("profile_dir", live)
        held = threading.Event()
        release = threading.Event()

        def hold_lock() -> None:
            with mgr._lock:
                mgr._busy_op = "stop"
                held.set()
                release.wait(2.0)

        holder = threading.Thread(target=hold_lock, daemon=True)
        holder.start()
        self.assertTrue(held.wait(1.0))
        try:
            status = mgr.get_status(self.db, nonblocking=True)
        finally:
            release.set()
            holder.join(timeout=2.0)
        self.assertTrue(status["busy"])
        self.assertEqual(status["busy_op"], "stop")
        self.assertEqual(status["profile_dir"], live["profile_dir"])
        self.assertIsNot(status, live)

    def test_max_age_cache_skips_scanning_and_invalidation_clears_it(self) -> None:
        mgr = browser.ManagedBrowserManager(role="shop")
        scan = mock.Mock(return_value=[])
        with mock.patch.object(browser, "_posix_find_profile_pids", scan), \
                mock.patch.object(browser, "_win_find_profile_pids", scan), \
                mock.patch.object(browser, "_MANAGER", mgr):
            first = mgr.get_status(self.db, max_age=2.0)
            self.assertEqual(scan.call_count, 1)
            second = mgr.get_status(self.db, max_age=2.0)
            self.assertEqual(scan.call_count, 1)
            self.assertEqual(first, second)

            mgr.invalidate_status_cache()
            mgr.get_status(self.db, max_age=2.0)
            self.assertEqual(scan.call_count, 2)
            # Re-cached after the invalidation miss.
            mgr.get_status(self.db, max_age=2.0)
            self.assertEqual(scan.call_count, 2)

            browser.save_browser_config(self.db, {"enabled": True})
            refreshed = mgr.get_status(self.db, max_age=2.0)
            self.assertEqual(scan.call_count, 3)
            self.assertTrue(refreshed["config"]["enabled"])

    def test_save_browser_config_invalidates_both_role_managers(self) -> None:
        shop_mgr = browser.ManagedBrowserManager(role="shop")
        buyer_mgr = browser.ManagedBrowserManager(role="buyer")
        with mock.patch.object(browser, "_MANAGER", shop_mgr), \
                mock.patch.object(browser, "_BUYER_MANAGER", buyer_mgr):
            shop_mgr.get_status(self.db, max_age=5.0)
            buyer_mgr.get_status(self.db, max_age=5.0)
            self.assertTrue(shop_mgr._status_cache)
            self.assertTrue(buyer_mgr._status_cache)
            browser.save_browser_config(self.db, {"enabled": False})
            self.assertFalse(shop_mgr._status_cache)
            self.assertFalse(buyer_mgr._status_cache)

    def test_track_busy_sets_op_and_invalidates_cache_on_exit(self) -> None:
        mgr = browser.ManagedBrowserManager(role="shop")
        mgr.get_status(self.db, max_age=5.0)
        self.assertTrue(mgr._status_cache)
        with mgr._track_busy("start"):
            self.assertEqual(mgr._busy_op, "start")
        self.assertEqual(mgr._busy_op, "")
        self.assertFalse(mgr._status_cache)

    def test_uncached_get_status_probes_cft_and_extension_once(self) -> None:
        for role in ("shop", "buyer"):
            mgr = browser.ManagedBrowserManager(role=role)
            with mock.patch.object(
                browser, "_cft_find_installed", wraps=browser._cft_find_installed,
            ) as cft_mock, mock.patch.object(
                browser, "inspect_profile_extension", wraps=browser.inspect_profile_extension,
            ) as ext_mock:
                status = mgr.get_status(self.db)
            self.assertIn("config", status)
            self.assertEqual(cft_mock.call_count, 1, role)
            self.assertEqual(ext_mock.call_count, 1, role)

    # ---- 2. sysops sleep policy cache ----

    def test_inspect_sleep_policy_cache_and_invalidation(self) -> None:
        calls = {"n": 0}

        def fake_run(cmd, timeout=5.0):
            calls["n"] += 1
            return " sleep 1\n displaysleep 10\n"

        with mock.patch.object(sysops, "_platform_name", return_value="macos"), \
                mock.patch.object(sysops, "_run_cmd_text", side_effect=fake_run):
            sysops.invalidate_sleep_policy_cache()
            first = sysops.inspect_sleep_policy(max_age=10.0)
            self.assertEqual(calls["n"], 1)
            second = sysops.inspect_sleep_policy(max_age=10.0)
            self.assertEqual(calls["n"], 1)
            self.assertEqual(first, second)

            sysops.invalidate_sleep_policy_cache()
            sysops.inspect_sleep_policy(max_age=10.0)
            self.assertEqual(calls["n"], 2)

            # Default (uncached) probes live every time.
            sysops.inspect_sleep_policy()
            self.assertEqual(calls["n"], 3)

            with tempfile.TemporaryDirectory() as tmp:
                sysops.get_system_status(data_dir=Path(tmp), use_cache=True)
                sysops.get_system_status(data_dir=Path(tmp), use_cache=True)
            # The cached policy populated above is reused; no extra pmset probe.
            self.assertEqual(calls["n"], 3)
        sysops.invalidate_sleep_policy_cache()

    def test_keep_awake_mutation_invalidates_sleep_policy_cache(self) -> None:
        policy = {
            "platform": "macos",
            "standby_ac_minutes": 1,
            "hibernate_ac_minutes": None,
            "display_sleep_minutes": 10,
            "sleep_prevented_by": [],
            "will_auto_sleep": True,
            "error": None,
        }
        with tempfile.TemporaryDirectory() as tmp, \
                mock.patch.object(sysops, "inspect_sleep_policy", return_value=policy), \
                mock.patch.object(sysops, "invalidate_sleep_policy_cache") as invalidate:
            result = sysops.set_keep_awake_mode("off", data_dir=Path(tmp))
        self.assertTrue(result["ok"], result)
        invalidate.assert_called()

    # ---- 3. HTTP server concurrency + static ETag ----

    def test_miao_http_server_concurrency_settings(self) -> None:
        self.assertTrue(server.MiaoHTTPServer.daemon_threads)
        self.assertTrue(server.MiaoHTTPServer.allow_reuse_address)
        self.assertGreaterEqual(server.MiaoHTTPServer.request_queue_size, 64)
        self.assertTrue(issubclass(server.MiaoHTTPServer, server.ThreadingHTTPServer))

    def test_static_asset_etag_and_304(self) -> None:
        web_dir = Path(self.tmp.name) / "web"
        web_dir.mkdir()
        asset = web_dir / "app.js"
        asset.write_text("console.log('v1');\n", encoding="utf-8")
        with self._serve(web_dir=web_dir) as port:
            conn = HTTPConnection("127.0.0.1", port, timeout=5)
            try:
                conn.request("GET", "/app.js")
                resp = conn.getresponse()
                body = resp.read()
                self.assertEqual(resp.status, 200)
                self.assertEqual(body, asset.read_bytes())
                etag = resp.getheader("ETag")
                self.assertTrue(etag)
                self.assertEqual(resp.getheader("Cache-Control"), "no-cache")

                conn.request("GET", "/app.js", headers={"If-None-Match": etag})
                resp2 = conn.getresponse()
                not_modified_body = resp2.read()
                self.assertEqual(resp2.status, 304)
                self.assertEqual(not_modified_body, b"")
                self.assertEqual(resp2.getheader("ETag"), etag)

                conn.request("GET", "/app.js", headers={"If-None-Match": f"W/{etag}"})
                resp3 = conn.getresponse()
                self.assertEqual(resp3.status, 304)
                resp3.read()
            finally:
                conn.close()

    # ---- 4. GET routes stay responsive ----

    def test_auth_status_returns_promptly_while_buyer_lock_held(self) -> None:
        mgr = browser.ManagedBrowserManager(role="buyer")
        held = threading.Event()
        release = threading.Event()

        def hold_lock() -> None:
            with mgr._lock:
                mgr._busy_op = "hide"
                held.set()
                release.wait(2.0)

        holder = threading.Thread(target=hold_lock, daemon=True)
        with mock.patch.object(browser, "get_buyer_manager", return_value=mgr):
            with self._serve() as port:
                holder.start()
                self.assertTrue(held.wait(1.0))
                try:
                    started = time.monotonic()
                    with urlopen(f"http://127.0.0.1:{port}/api/auth/status", timeout=3) as resp:
                        payload = json.loads(resp.read().decode("utf-8"))
                    elapsed = time.monotonic() - started
                finally:
                    release.set()
                    holder.join(timeout=2.0)
        self.assertLess(elapsed, 0.5)
        buyer_status = payload["buyer_browser"]
        self.assertTrue(buyer_status["busy"])
        self.assertEqual(buyer_status["busy_op"], "hide")
        self.assertEqual(buyer_status["role"], "buyer")

    def test_browser_status_and_auth_config_tolerate_legacy_signature(self) -> None:
        shop_mgr = LegacyStatusManager()
        buyer_mgr = LegacyStatusManager()
        with mock.patch.object(browser, "get_manager", return_value=shop_mgr), \
                mock.patch.object(browser, "get_buyer_manager", return_value=buyer_mgr):
            with self._serve() as port:
                with urlopen(f"http://127.0.0.1:{port}/api/browser/status?memory=1", timeout=3) as r:
                    data = json.loads(r.read().decode("utf-8"))
                self.assertTrue(data["legacy"])
                self.assertTrue(data["include_memory"])
                with urlopen(f"http://127.0.0.1:{port}/api/auth/config", timeout=3) as r:
                    auth_data = json.loads(r.read().decode("utf-8"))
                self.assertTrue(auth_data["managed_browser"]["legacy"])
                self.assertTrue(auth_data["managed_browser"]["include_memory"])
                with urlopen(f"http://127.0.0.1:{port}/api/auth/status", timeout=3) as r:
                    auth_status = json.loads(r.read().decode("utf-8"))
                self.assertTrue(auth_status["buyer_browser"]["legacy"])
        self.assertTrue(shop_mgr.calls)
        self.assertTrue(buyer_mgr.calls)

    def test_call_browser_get_status_passes_cache_kwargs_when_supported(self) -> None:
        modern = ModernStatusManager()
        status = server._call_browser_get_status(
            modern, self.db, include_memory=True, max_age=2.0, nonblocking=True,
        )
        self.assertEqual(status, {"modern": True})
        self.assertEqual(modern.kwargs, [{
            "include_memory": True, "max_age": 2.0, "nonblocking": True,
        }])

    def test_call_browser_get_status_passes_force_refresh_when_supported(self) -> None:
        mgr = ForceRefreshStatusManager()
        status = server._call_browser_get_status(
            mgr, self.db, include_memory=True, max_age=2.0,
            nonblocking=True, force_refresh=True,
        )
        self.assertEqual(status, {"modern": True, "force_refresh": True})
        self.assertEqual(mgr.kwargs, [{
            "include_memory": True,
            "max_age": 2.0,
            "nonblocking": True,
            "force_refresh": True,
        }])

    def test_status_routes_pass_force_refresh_on_fresh_query(self) -> None:
        shop_mgr = ForceRefreshStatusManager()
        buyer_mgr = LegacyStatusManager()
        with mock.patch.object(browser, "get_manager", return_value=shop_mgr), \
                mock.patch.object(browser, "get_buyer_manager", return_value=buyer_mgr):
            with self._serve() as port:
                with urlopen(
                    f"http://127.0.0.1:{port}/api/browser/status", timeout=3,
                ) as r:
                    normal = json.loads(r.read().decode("utf-8"))
                with urlopen(
                    f"http://127.0.0.1:{port}/api/browser/status?fresh=1", timeout=3,
                ) as r:
                    fresh = json.loads(r.read().decode("utf-8"))
                with urlopen(
                    f"http://127.0.0.1:{port}/api/auth/config?fresh=1", timeout=3,
                ) as r:
                    auth_fresh = json.loads(r.read().decode("utf-8"))
        self.assertFalse(normal["force_refresh"])
        self.assertTrue(fresh["force_refresh"])
        self.assertTrue(auth_fresh["managed_browser"]["force_refresh"])
        self.assertEqual(
            [item["force_refresh"] for item in shop_mgr.kwargs],
            [False, True, True],
        )
        self.assertTrue(all(item["max_age"] == 2.0 for item in shop_mgr.kwargs))
        self.assertTrue(all(item["nonblocking"] for item in shop_mgr.kwargs))

    # ---- 5. /api/watched lite mode + slow API logging ----

    def test_watched_include_candidates_lite_mode(self) -> None:
        def fake_list(conn, shop=None, *, include_candidates=True):
            return {"items": [], "shop": shop, "include_candidates": include_candidates}

        with mock.patch.object(server.mq, "list_watched_items", side_effect=fake_list):
            with self._serve() as port:
                with urlopen(f"http://127.0.0.1:{port}/api/watched?include_candidates=0&shop=", timeout=3) as r:
                    lite = json.loads(r.read().decode("utf-8"))
                with urlopen(f"http://127.0.0.1:{port}/api/watched?shop=", timeout=3) as r:
                    full = json.loads(r.read().decode("utf-8"))
        self.assertFalse(lite["include_candidates"])
        self.assertTrue(full["include_candidates"])

    def test_watched_lite_mode_falls_back_when_query_lacks_parameter(self) -> None:
        with mq.connect_ro(self.db) as conn:
            result = server._call_list_watched_items(conn, "", include_candidates=False)
        self.assertIn("items", result)

    def test_slow_api_logs_concise_line(self) -> None:
        buffer = io.StringIO()
        with mock.patch.dict("os.environ", {"MIAO_SLOW_API_MS": "0"}):
            with contextlib.redirect_stderr(buffer):
                with self._serve() as port:
                    with urlopen(f"http://127.0.0.1:{port}/api/meta", timeout=3) as r:
                        r.read()
                    deadline = time.monotonic() + 1.0
                    while time.monotonic() < deadline:
                        if "[SLOW API]" in buffer.getvalue():
                            break
                        time.sleep(0.01)
        output = buffer.getvalue()
        self.assertIn("[SLOW API] GET /api/meta", output)
        self.assertNotIn("?", output)

    # ---- 6. Review regressions: SWR, generation guards, lock-free fallbacks ----

    def test_browser_inflight_probe_cannot_publish_after_invalidation(self) -> None:
        mgr = browser.ManagedBrowserManager(role="shop")
        started = threading.Event()
        release = threading.Event()
        original = browser._cft_find_installed

        def blocking_probe(db_path):
            started.set()
            release.wait(2.0)
            return original(db_path)

        result: dict = {}

        def run_probe() -> None:
            result["status"] = mgr.get_status(self.db, max_age=5.0)

        with mock.patch.object(browser, "_cft_find_installed", side_effect=blocking_probe):
            thread = threading.Thread(target=run_probe, daemon=True)
            thread.start()
            try:
                self.assertTrue(started.wait(1.0))
                mgr.invalidate_status_cache()
            finally:
                release.set()
                thread.join(timeout=3.0)
        self.assertFalse(thread.is_alive())
        self.assertIn("status", result)
        self.assertEqual(mgr._status_cache, {})
        self.assertNotIn(str(self.db.resolve()), mgr._last_stable_snapshot)
        # A later probe starts from the new generation and caches normally.
        mgr.get_status(self.db, max_age=5.0)
        self.assertIn(str(self.db.resolve()), mgr._last_stable_snapshot)

    def test_sleep_policy_inflight_probe_cannot_publish_after_invalidation(self) -> None:
        started = threading.Event()
        release = threading.Event()
        calls = {"n": 0}

        def fake_probe() -> dict:
            calls["n"] += 1
            started.set()
            release.wait(2.0)
            return {"platform": "macos", "standby_ac_minutes": 1}

        sysops.invalidate_sleep_policy_cache()
        with mock.patch.object(
            sysops, "_inspect_sleep_policy_uncached", side_effect=fake_probe,
        ):
            thread = threading.Thread(
                target=lambda: sysops.inspect_sleep_policy(max_age=10.0), daemon=True,
            )
            thread.start()
            try:
                self.assertTrue(started.wait(1.0))
                sysops.invalidate_sleep_policy_cache()
            finally:
                release.set()
                thread.join(timeout=3.0)
        self.assertFalse(thread.is_alive())
        self.assertEqual(calls["n"], 1)
        self.assertIsNone(sysops._sleep_policy_cache)

    def test_sleep_policy_cached_callers_share_one_probe(self) -> None:
        policy = {
            "platform": "macos",
            "standby_ac_minutes": 1,
            "hibernate_ac_minutes": None,
            "display_sleep_minutes": 10,
            "sleep_prevented_by": [],
            "will_auto_sleep": True,
            "error": None,
        }
        started = threading.Event()
        release = threading.Event()
        calls = {"n": 0}

        def fake_probe() -> dict:
            calls["n"] += 1
            if calls["n"] == 1:
                started.set()
                release.wait(2.0)
            return dict(policy)

        results: list[dict] = []
        errors: list[BaseException] = []

        def caller() -> None:
            try:
                results.append(sysops.inspect_sleep_policy(max_age=10.0))
            except BaseException as exc:  # noqa: BLE001
                errors.append(exc)

        wait_calls: list[int] = []
        original_wait = sysops._SLEEP_POLICY_COND.wait

        def tracked_wait(timeout=None):
            wait_calls.append(1)
            return original_wait(timeout)

        sysops.invalidate_sleep_policy_cache()
        with mock.patch.object(
            sysops, "_inspect_sleep_policy_uncached", side_effect=fake_probe,
        ), mock.patch.object(
            sysops._SLEEP_POLICY_COND, "wait", side_effect=tracked_wait,
        ):
            threads = [threading.Thread(target=caller, daemon=True) for _ in range(4)]
            for thread in threads:
                thread.start()
            try:
                self.assertTrue(started.wait(1.0))
                self.assertTrue(self._wait_until(lambda: len(wait_calls) >= 3, timeout=2.0))
            finally:
                release.set()
                for thread in threads:
                    thread.join(timeout=3.0)
        sysops.invalidate_sleep_policy_cache()
        self.assertEqual(errors, [])
        self.assertEqual(len(results), 4)
        self.assertEqual(calls["n"], 1)
        self.assertTrue(all(item == policy for item in results))

    def test_partial_windows_power_plan_failure_invalidates_cache(self) -> None:
        with mock.patch.object(
            sysops, "_inspect_sleep_policy_uncached", return_value={"platform": "windows"},
        ):
            sysops.invalidate_sleep_policy_cache()
            sysops.inspect_sleep_policy(max_age=10.0)
        self.assertIsNotNone(sysops._sleep_policy_cache)
        runs = {"n": 0}

        def fake_run(*args, **kwargs):
            runs["n"] += 1
            if runs["n"] == 2:
                raise RuntimeError("second powercfg failed")
            return mock.Mock()

        with mock.patch.object(sysops.subprocess, "run", side_effect=fake_run):
            ok, err = sysops._apply_windows_power_plan(0, 0)
        self.assertFalse(ok)
        self.assertIn("second powercfg failed", err or "")
        self.assertEqual(runs["n"], 2)
        self.assertIsNone(sysops._sleep_policy_cache)

    def test_virtual_display_is_running_nonblocking_does_not_wait_for_lock(self) -> None:
        held = threading.Event()
        release = threading.Event()

        def hold_lock() -> None:
            with virtual_display._LOCK:
                held.set()
                release.wait(2.0)

        holder = threading.Thread(target=hold_lock, daemon=True)
        holder.start()
        try:
            self.assertTrue(held.wait(1.0))
            started = time.monotonic()
            running = virtual_display.is_running(nonblocking=True)
            elapsed = time.monotonic() - started
        finally:
            release.set()
            holder.join(timeout=2.0)
        self.assertLess(elapsed, 0.1)
        self.assertIsInstance(running, bool)

    def test_busy_fallback_is_io_free_when_locks_are_held(self) -> None:
        mgr = browser.ManagedBrowserManager(role="shop")
        mgr_held = threading.Event()
        mgr_release = threading.Event()

        def hold_mgr() -> None:
            with mgr._lock:
                mgr._busy_op = "start"
                mgr_held.set()
                mgr_release.wait(2.0)

        vd_held = threading.Event()
        vd_release = threading.Event()

        def hold_vd() -> None:
            with virtual_display._LOCK:
                vd_held.set()
                vd_release.wait(2.0)

        mgr_thread = threading.Thread(target=hold_mgr, daemon=True)
        vd_thread = threading.Thread(target=hold_vd, daemon=True)
        mgr_thread.start()
        vd_thread.start()
        try:
            self.assertTrue(mgr_held.wait(1.0))
            self.assertTrue(vd_held.wait(1.0))
            with mock.patch.object(
                mgr, "_config", side_effect=AssertionError("sqlite must not be touched"),
            ), mock.patch.object(
                virtual_display, "is_running",
                side_effect=AssertionError("virtual display lock must not be touched"),
            ):
                started = time.monotonic()
                status = mgr.get_status(self.db, nonblocking=True, max_age=2.0)
                elapsed = time.monotonic() - started
        finally:
            mgr_release.set()
            vd_release.set()
            mgr_thread.join(timeout=2.0)
            vd_thread.join(timeout=2.0)
        self.assertLess(elapsed, 0.1)
        self.assertTrue(status["busy"])
        self.assertEqual(status["busy_op"], "start")
        self.assertTrue(status.get("pending"))

    def test_get_status_sync_compute_ignores_virtual_display_lock(self) -> None:
        mgr = browser.ManagedBrowserManager(role="shop")
        held = threading.Event()
        release = threading.Event()

        def hold_vd() -> None:
            with virtual_display._LOCK:
                held.set()
                release.wait(2.0)

        holder = threading.Thread(target=hold_vd, daemon=True)
        holder.start()
        try:
            self.assertTrue(held.wait(1.0))
            started = time.monotonic()
            status = mgr.get_status(self.db, nonblocking=False)
            elapsed = time.monotonic() - started
        finally:
            release.set()
            holder.join(timeout=2.0)
        self.assertLess(elapsed, 1.0)
        self.assertIn("config", status)
        self.assertFalse(status.get("busy", False))

    def test_expired_cache_uses_stale_while_revalidate_and_dedups_refresh(self) -> None:
        mgr = browser.ManagedBrowserManager(role="shop")
        live = mgr.get_status(self.db)
        key = mgr._status_cache_key(self.db, False)
        with mgr._status_cache_lock:
            ts, snapshot = mgr._status_cache[key]
            old_ts = ts - 100.0
            mgr._status_cache[key] = (old_ts, snapshot)
        started = threading.Event()
        release = threading.Event()
        calls = {"n": 0}
        original_compute = mgr._compute_status_locked

        def slow_compute(db_path, *, include_memory):
            calls["n"] += 1
            started.set()
            release.wait(2.0)
            return original_compute(db_path, include_memory=include_memory)

        with mock.patch.object(mgr, "_compute_status_locked", side_effect=slow_compute):
            try:
                call_started = time.monotonic()
                stale = mgr.get_status(self.db, max_age=2.0, nonblocking=True)
                elapsed = time.monotonic() - call_started
                self.assertLess(elapsed, 0.1)
                self.assertEqual(stale["profile_dir"], live["profile_dir"])
                self.assertNotIn("pending", stale)
                self.assertTrue(started.wait(1.0))
                self.assertIn(key, mgr._refresh_inflight)
                self.assertFalse(mgr._schedule_background_refresh(self.db, key, False))
            finally:
                release.set()

            def refreshed() -> bool:
                with mgr._status_cache_lock:
                    entry = mgr._status_cache.get(key)
                    return (
                        entry is not None
                        and entry[0] > old_ts
                        and key not in mgr._refresh_inflight
                    )

            self.assertTrue(self._wait_until(refreshed, timeout=3.0))
        self.assertEqual(calls["n"], 1)

    def test_cold_nonblocking_get_status_returns_pending_and_refreshes(self) -> None:
        mgr = browser.ManagedBrowserManager(role="shop")
        started = threading.Event()
        release = threading.Event()
        calls = {"n": 0}
        original_compute = mgr._compute_status_locked

        def slow_compute(db_path, *, include_memory):
            calls["n"] += 1
            started.set()
            release.wait(2.0)
            return original_compute(db_path, include_memory=include_memory)

        with mock.patch.object(mgr, "_compute_status_locked", side_effect=slow_compute):
            call_started = time.monotonic()
            status = mgr.get_status(self.db, max_age=2.0, nonblocking=True)
            elapsed = time.monotonic() - call_started
            try:
                self.assertLess(elapsed, 0.1)
                self.assertTrue(status["pending"])
                self.assertTrue(status["busy"])
                self.assertTrue(started.wait(1.0))
            finally:
                release.set()
            self.assertTrue(self._wait_until(lambda: bool(mgr._status_cache), timeout=3.0))
        self.assertEqual(calls["n"], 1)

    def test_cold_nonblocking_status_ignores_sqlite_exclusive_lock(self) -> None:
        mgr = browser.ManagedBrowserManager(role="shop")
        key = mgr._status_cache_key(self.db, False)
        request_thread = threading.get_ident()
        config_threads: list[int] = []
        original_config = mgr._config

        def tracked_config(db_path):
            config_threads.append(threading.get_ident())
            return original_config(db_path)

        blocker = sqlite3.connect(str(self.db), timeout=5.0, isolation_level=None)
        try:
            blocker.execute("BEGIN EXCLUSIVE")
            with mock.patch.object(mgr, "_config", side_effect=tracked_config):
                started = time.monotonic()
                status = mgr.get_status(self.db, nonblocking=True, max_age=2.0)
                elapsed = time.monotonic() - started
        finally:
            blocker.execute("ROLLBACK")
            blocker.close()
        self.assertLess(elapsed, 0.05)
        self.assertTrue(status["pending"])
        self.assertTrue(status["busy"])
        self.assertIn("config", status)
        self.assertNotIn(request_thread, config_threads)
        self.assertTrue(self._wait_until(
            lambda: key not in mgr._refresh_inflight, timeout=3.0,
        ))

    def test_nonblocking_force_refresh_returns_cache_and_refreshes_in_background(self) -> None:
        mgr = browser.ManagedBrowserManager(role="shop")
        live = mgr.get_status(self.db, max_age=5.0)
        key = mgr._status_cache_key(self.db, False)
        started = threading.Event()
        release = threading.Event()
        calls = {"n": 0}
        original_compute = mgr._compute_status_locked

        def slow_compute(db_path, *, include_memory):
            calls["n"] += 1
            started.set()
            release.wait(2.0)
            return original_compute(db_path, include_memory=include_memory)

        with mock.patch.object(mgr, "_compute_status_locked", side_effect=slow_compute):
            call_started = time.monotonic()
            status = mgr.get_status(
                self.db, max_age=5.0, nonblocking=True, force_refresh=True,
            )
            elapsed = time.monotonic() - call_started
            try:
                self.assertLess(elapsed, 0.1)
                self.assertEqual(status["profile_dir"], live["profile_dir"])
                self.assertTrue(started.wait(1.0))
                self.assertIn(key, mgr._refresh_inflight)
            finally:
                release.set()
            self.assertTrue(self._wait_until(
                lambda: (
                    key in mgr._status_cache
                    and key not in mgr._refresh_inflight
                ),
                timeout=3.0,
            ))
        self.assertEqual(calls["n"], 1)

    def test_save_browser_config_blocks_stale_probe_publish(self) -> None:
        mgr = browser.ManagedBrowserManager(role="shop")
        buyer_mgr = browser.ManagedBrowserManager(role="buyer")
        key = mgr._status_cache_key(self.db, False)
        with mock.patch.object(browser, "_MANAGER", mgr), \
                mock.patch.object(browser, "_BUYER_MANAGER", buyer_mgr):
            live = mgr.get_status(self.db, max_age=5.0)
            self.assertFalse(live["config"]["enabled"])
            self.assertFalse(
                mgr._last_stable_snapshot[key[0]]["config"]["enabled"]
            )
            mgr.invalidate_status_cache(self.db)
            started = threading.Event()
            release = threading.Event()
            original_find = browser._cft_find_installed
            calls = {"n": 0}

            def blocking_find(db_path):
                calls["n"] += 1
                if calls["n"] == 1:
                    started.set()
                    release.wait(2.0)
                return original_find(db_path)

            result: dict = {}

            def run_probe() -> None:
                result["status"] = mgr.get_status(self.db, max_age=5.0)

            with mock.patch.object(
                browser, "_cft_find_installed", side_effect=blocking_find,
            ):
                thread = threading.Thread(target=run_probe, daemon=True)
                thread.start()
                try:
                    self.assertTrue(started.wait(1.0))
                    browser.save_browser_config(
                        self.db, {"enabled": True}, role="shop",
                    )
                finally:
                    release.set()
                    thread.join(timeout=3.0)
            self.assertFalse(thread.is_alive())
            self.assertIn("status", result)
            self.assertFalse(result["status"]["config"]["enabled"])
            self.assertEqual(mgr._status_cache, {})
            self.assertTrue(
                mgr._last_stable_snapshot[key[0]]["config"]["enabled"]
            )
            self.assertTrue(mgr._last_known_config[key[0]]["enabled"])
            refreshed = mgr.get_status(self.db, max_age=5.0)
            self.assertTrue(refreshed["config"]["enabled"])

    def test_cft_transition_during_compute_reprobes_disk_before_publish(self) -> None:
        mgr = browser.ManagedBrowserManager(role="shop")
        pre_state = {
            "installing": True,
            "stage": "downloading",
            "percent": 10,
            "downloaded_mb": 1.0,
            "total_mb": 10.0,
            "error": "",
        }
        post_state = {
            "installing": False,
            "stage": "done",
            "percent": 100,
            "downloaded_mb": 10.0,
            "total_mb": 10.0,
            "error": "",
        }
        pre_info = {
            "installed": False,
            "version": "",
            "platform": "",
            "binary_path": "",
            "root_dir": "",
        }
        post_info = {
            "installed": True,
            "version": "1.2.3",
            "platform": "mac-x64",
            "binary_path": "/tmp/fake-cft",
            "root_dir": "/tmp/cft",
        }
        post_detected = [{
            "id": "cft",
            "name": "Chrome for Testing",
            "path": "/tmp/fake-cft",
        }]
        find = mock.Mock(side_effect=[dict(pre_info), dict(post_info)])
        detect = mock.Mock(side_effect=[[], list(post_detected)])
        with mock.patch.object(
            browser, "_cft_install_state",
            side_effect=[dict(pre_state), dict(post_state)],
        ), mock.patch.object(
            browser, "_cft_find_installed", find,
        ), mock.patch.object(
            browser, "detect_installed_browsers", detect,
        ):
            status = mgr.get_status(self.db)
        self.assertEqual(find.call_count, 2)
        self.assertEqual(detect.call_count, 2)
        self.assertTrue(status["cft"]["installed"])
        self.assertFalse(status["cft"]["installing"])
        self.assertEqual(status["cft"]["stage"], "done")
        self.assertEqual(status["detected_browsers"], post_detected)
        key = mgr._status_cache_key(self.db, False)
        cached = mgr._status_cache[key][1]
        self.assertTrue(cached["cft"]["installed"])
        self.assertFalse(cached["cft"]["installing"])

    def test_cft_install_state_transition_invalidates_fresh_cache(self) -> None:
        mgr = browser.ManagedBrowserManager(role="shop")
        state = {
            "installing": True,
            "stage": "downloading",
            "percent": 1,
            "downloaded_mb": 1.0,
            "total_mb": 10.0,
            "error": "",
        }
        scan = mock.Mock(return_value=[])
        with mock.patch.object(browser, "_posix_find_profile_pids", scan), \
                mock.patch.object(browser, "_win_find_profile_pids", scan), \
                mock.patch.object(browser, "_cft_install_state", side_effect=lambda: dict(state)):
            first = mgr.get_status(self.db, max_age=10.0)
            self.assertTrue(first["cft"]["installing"])
            self.assertEqual(scan.call_count, 1)
            state.update(installing=False, stage="done", percent=100)
            second = mgr.get_status(self.db, max_age=10.0)
        self.assertEqual(scan.call_count, 2)
        self.assertFalse(second["cft"]["installing"])
        self.assertEqual(second["cft"]["stage"], "done")

    def test_competitor_buyer_skips_probe_when_browser_disabled(self) -> None:
        browser.save_browser_config(self.db, {"enabled": False}, role="buyer")

        class FailingManager:
            def get_status(self, *args, **kwargs):
                raise AssertionError("disabled buyer browser must not be probed")

        with mock.patch.object(browser, "get_buyer_manager", return_value=FailingManager()):
            with self._serve() as port:
                with urlopen(
                    f"http://127.0.0.1:{port}/api/auth/competitor-buyer", timeout=3,
                ) as resp:
                    payload = json.loads(resp.read().decode("utf-8"))
                    self.assertEqual(resp.status, 200)
        self.assertIn("binding", payload)
        self.assertNotIn("buyer_browser", payload)

    def test_competitor_buyer_status_does_not_block_on_buyer_lock(self) -> None:
        browser.save_browser_config(self.db, {"enabled": True}, role="buyer")
        mgr = browser.ManagedBrowserManager(role="buyer")
        mgr.apply_config_update(
            self.db, browser.get_browser_config(self.db, role="buyer"),
        )
        held = threading.Event()
        release = threading.Event()

        def hold_lock() -> None:
            with mgr._lock:
                mgr._busy_op = "hide"
                held.set()
                release.wait(2.0)

        holder = threading.Thread(target=hold_lock, daemon=True)
        with mock.patch.object(browser, "get_buyer_manager", return_value=mgr):
            with self._serve() as port:
                holder.start()
                try:
                    self.assertTrue(held.wait(1.0))
                    started = time.monotonic()
                    with urlopen(
                        f"http://127.0.0.1:{port}/api/auth/competitor-buyer", timeout=3,
                    ) as resp:
                        payload = json.loads(resp.read().decode("utf-8"))
                    elapsed = time.monotonic() - started
                finally:
                    release.set()
                    holder.join(timeout=2.0)
        self.assertLess(elapsed, 0.5)
        buyer = payload["buyer_browser"]
        self.assertTrue(buyer["busy"])
        self.assertEqual(buyer["busy_op"], "hide")
        self.assertTrue(buyer["config"]["enabled"])

    def test_static_etag_if_none_match_variants_and_single_handle(self) -> None:
        self.assertTrue(
            server._if_none_match_matches(['"abc\\", "match"'], '"match"')
        )
        web_dir = Path(self.tmp.name) / "web_etag"
        web_dir.mkdir()
        asset = web_dir / "app.js"
        asset.write_text("console.log('etag variants');\n", encoding="utf-8")
        with self._serve(web_dir=web_dir) as port:
            conn = HTTPConnection("127.0.0.1", port, timeout=5)
            try:
                conn.request("GET", "/app.js")
                resp = conn.getresponse()
                body = resp.read()
                etag = resp.getheader("ETag")
            finally:
                conn.close()
            self.assertEqual(resp.status, 200)
            self.assertEqual(body, asset.read_bytes())
            self.assertTrue(etag)

            conn2 = HTTPConnection("127.0.0.1", port, timeout=5)
            try:
                conn2.putrequest("GET", "/app.js")
                conn2.putheader("If-None-Match", f'"a,b", W/{etag}, "other"')
                conn2.putheader("If-None-Match", 'W/"missing"')
                conn2.endheaders()
                resp2 = conn2.getresponse()
                body2 = resp2.read()
            finally:
                conn2.close()
            self.assertEqual(resp2.status, 304)
            self.assertEqual(body2, b"")

            conn3 = HTTPConnection("127.0.0.1", port, timeout=5)
            try:
                conn3.request("GET", "/app.js", headers={"If-None-Match": "*"})
                resp3 = conn3.getresponse()
                body3 = resp3.read()
            finally:
                conn3.close()
            self.assertEqual(resp3.status, 304)
            self.assertEqual(body3, b"")

            with mock.patch.object(
                Path, "read_bytes", side_effect=AssertionError("must read same file handle"),
            ):
                conn4 = HTTPConnection("127.0.0.1", port, timeout=5)
                try:
                    conn4.request(
                        "GET", "/app.js",
                        headers={"If-None-Match": '"a,b", W/"nope"'},
                    )
                    resp4 = conn4.getresponse()
                    body4 = resp4.read()
                finally:
                    conn4.close()
            self.assertEqual(resp4.status, 200)
            self.assertEqual(body4, asset.read_bytes())

            conn5 = HTTPConnection("127.0.0.1", port, timeout=5)
            try:
                conn5.request(
                    "GET", "/app.js",
                    headers={"If-None-Match": f'"abc\\", {etag}'},
                )
                resp5 = conn5.getresponse()
                body5 = resp5.read()
            finally:
                conn5.close()
            self.assertEqual(resp5.status, 304)
            self.assertEqual(body5, b"")

    def test_static_handler_rejects_fifo_without_hanging(self) -> None:
        if not hasattr(os, "mkfifo"):
            self.skipTest("os.mkfifo unavailable")
        web_dir = Path(self.tmp.name) / "web_fifo"
        web_dir.mkdir()
        os.mkfifo(web_dir / "pipe.txt")
        with self._serve(web_dir=web_dir) as port:
            conn = HTTPConnection("127.0.0.1", port, timeout=2)
            try:
                started = time.monotonic()
                conn.request("GET", "/pipe.txt")
                resp = conn.getresponse()
                body = resp.read()
                elapsed = time.monotonic() - started
            finally:
                conn.close()
        self.assertEqual(resp.status, 404)
        self.assertIsInstance(body, bytes)
        self.assertLess(elapsed, 1.0)


if __name__ == "__main__":
    unittest.main()
