"""Tests for non-blocking status probes, HTTP server concurrency and slow API observability."""
from __future__ import annotations

import contextlib
import io
import json
from http.client import HTTPConnection
from pathlib import Path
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

from miao import browser, query as mq, schema, server, sysops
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


if __name__ == "__main__":
    unittest.main()
