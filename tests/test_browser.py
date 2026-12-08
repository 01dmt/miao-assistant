"""Unit tests for dedicated managed background browser (miao/browser.py & server/auth integration)."""
from __future__ import annotations

from http.server import ThreadingHTTPServer
import json
from pathlib import Path
import sqlite3
import tempfile
import threading
import unittest
from unittest import mock
from urllib.request import Request, urlopen

from miao import auth, browser, server
from miao.schema import ensure_miao_schema


class TestManagedBrowser(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.db = self.root / "miao.sqlite3"
        with sqlite3.connect(self.db) as conn:
            ensure_miao_schema(conn)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_config_roundtrip_and_validation(self) -> None:
        default = browser.get_browser_config(self.db)
        self.assertFalse(default["enabled"])
        self.assertEqual(default["browser"], "auto")
        self.assertFalse(default["idle_release"])
        self.assertEqual(default["idle_minutes"], 10)
        self.assertTrue(default["auto_start"])

        saved = browser.save_browser_config(
            self.db,
            {
                "enabled": True,
                "browser": "edge",
                "idle_release": True,
                "idle_minutes": 1,   # clamped to 3
                "auto_start": False,
                "bind_instance": "A1B2C3D4",
            },
        )
        self.assertTrue(saved["enabled"])
        self.assertEqual(saved["browser"], "edge")
        self.assertTrue(saved["idle_release"])
        self.assertEqual(saved["idle_minutes"], 3)
        self.assertFalse(saved["auto_start"])
        self.assertEqual(saved["bind_instance"], "a1b2c3d4")

        reloaded = browser.get_browser_config(self.db)
        self.assertEqual(reloaded, saved)

        with self.assertRaises(ValueError):
            browser.save_browser_config(self.db, {"browser": "firefox"})
        with self.assertRaises(ValueError):
            browser.save_browser_config(self.db, {"bind_instance": "not-hex!"})

    def test_prepare_profile_and_inspect_extension_and_instance_id(self) -> None:
        profile_dir = browser.get_profile_dir(self.db)
        browser.prepare_dedicated_profile(profile_dir, is_running=False)
        self.assertTrue((profile_dir / "First Run").is_file())
        prefs = json.loads((profile_dir / "Default" / "Preferences").read_text(encoding="utf-8"))
        self.assertEqual(prefs["session"]["restore_on_startup"], 1)
        self.assertTrue(prefs["extensions"]["ui"]["developer_mode"])
        self.assertFalse(prefs["startup_boost_enabled"])

        # When is_running=True, Preferences should not be overwritten
        (profile_dir / "Default" / "Preferences").write_text('{"custom": 1}', encoding="utf-8")
        browser.prepare_dedicated_profile(profile_dir, is_running=True)
        self.assertEqual(json.loads((profile_dir / "Default" / "Preferences").read_text(encoding="utf-8")), {"custom": 1})

        # Fake installed unpacked extension in Secure Preferences + manifest.json
        ext_dir = self.root / "alimama" / "extension" / "unpacked"
        ext_dir.mkdir(parents=True, exist_ok=True)
        (ext_dir / "manifest.json").write_text('{"version": "0.9.0"}', encoding="utf-8")
        (profile_dir / "Default" / "Secure Preferences").write_text(
            json.dumps(
                {
                    "extensions": {
                        "settings": {
                            "gifdenhgccikkfbodclkdbohicghfhco": {
                                "path": str(ext_dir),
                                "state": 1,
                            }
                        }
                    }
                }
            ),
            encoding="utf-8",
        )
        ext = browser.inspect_profile_extension(profile_dir)
        self.assertTrue(ext["installed"])
        self.assertTrue(ext["enabled"])
        self.assertEqual(ext["version"], "0.9.0")
        self.assertEqual(ext["extension_id"], "gifdenhgccikkfbodclkdbohicghfhco")

        # Real LevelDB WAL .log encodes len('"deadbeef"') = 10 = 0x0a ('\n') right after key 'instanceId'
        ldb_dir = profile_dir / "Default" / "Local Extension Settings" / "gifdenhgccikkfbodclkdbohicghfhco"
        ldb_dir.mkdir(parents=True, exist_ok=True)
        (ldb_dir / "000003.log").write_bytes(b'\x01\x0ainstanceId\x0a"deadbeef"\x00')
        self.assertEqual(browser.detect_profile_instance_id(profile_dir), "deadbeef")

        # Real compacted LevelDB .ldb binary header also matches
        (ldb_dir / "000003.log").unlink()
        (ldb_dir / "000074.ldb").write_bytes(b'instanceId\x01\x01\x018h\x00\x00"61192b24"\x00')
        self.assertEqual(browser.detect_profile_instance_id(profile_dir), "61192b24")
        (ldb_dir / "000074.ldb").unlink()
        (ldb_dir / "000003.log").write_bytes(b'\x01\x0ainstanceId\x0a"deadbeef"\x00')

        # When disabled, build_tb_env should NOT set TB_BROWSER
        with mock.patch.dict("os.environ", {}, clear=True):
            env_disabled = auth.build_tb_env(self.db)
            self.assertNotIn("TB_BROWSER", env_disabled)

        # When enabled, build_tb_env automatically binds TB_BROWSER to detected instanceId
        browser.save_browser_config(self.db, {"enabled": True})
        with mock.patch.dict("os.environ", {}, clear=True):
            env_enabled = auth.build_tb_env(self.db)
            self.assertEqual(env_enabled.get("TB_BROWSER"), "deadbeef")

    def test_launch_args_avoid_headless_and_load_extension(self) -> None:
        profile_dir = browser.get_profile_dir(self.db)
        args = browser.build_launch_args(r"C:\Edge\msedge.exe", profile_dir, browser_id="edge", visible=False)
        joined = " ".join(args)
        self.assertIn(f"--user-data-dir={profile_dir}", args)
        self.assertIn("--restore-last-session", args)
        self.assertIn("--disable-background-timer-throttling", args)
        self.assertIn("--disable-features=CalculateNativeWinOcclusion", args)
        self.assertIn(f"--window-position={browser.CLOAK_POS},{browser.CLOAK_POS}", args)
        self.assertNotIn("--load-extension", joined)
        self.assertNotIn("--headless", joined)

        vis_args = browser.build_launch_args(r"C:\Edge\msedge.exe", profile_dir, browser_id="edge", visible=True)
        self.assertFalse(any(a.startswith("--window-position=") for a in vis_args))

    def test_resolve_browser_binary(self) -> None:
        detected = [
            {"id": "edge", "name": "Microsoft Edge", "path": "/bin/edge"},
            {"id": "chrome", "name": "Google Chrome", "path": "/bin/chrome"},
        ]
        self.assertEqual(browser.resolve_browser_binary({"browser": "auto"}, detected=detected), ("edge", "/bin/edge"))
        self.assertEqual(browser.resolve_browser_binary({"browser": "chrome"}, detected=detected), ("chrome", "/bin/chrome"))
        self.assertEqual(browser.resolve_browser_binary({"browser": "custom", "binary_path": "/nope"}, detected=detected), ("", ""))

    def test_manager_auto_wake_and_idle_release(self) -> None:
        mgr = browser.ManagedBrowserManager()
        # Disabled -> no-op
        res_off = mgr.ensure_ready_for_collection(self.db)
        self.assertFalse(res_off["managed"])
        self.assertTrue(res_off["ready"])

        # Enabled without extension installed -> fast clear error (no browser spawned)
        browser.save_browser_config(self.db, {"enabled": True, "idle_release": True, "idle_minutes": 5})
        res_no_ext = mgr.ensure_ready_for_collection(self.db)
        self.assertTrue(res_no_ext["managed"])
        self.assertFalse(res_no_ext["ready"])
        self.assertIn("尚未加载取数桥插件", res_no_ext["error"])

        # Install extension and mock browser launch/stop
        profile_dir = browser.get_profile_dir(self.db)
        ext_dir = self.root / "alimama" / "extension" / "unpacked"
        ext_dir.mkdir(parents=True, exist_ok=True)
        (ext_dir / "manifest.json").write_text('{"version": "0.9.0"}', encoding="utf-8")
        (profile_dir / "Default").mkdir(parents=True, exist_ok=True)
        (profile_dir / "Default" / "Secure Preferences").write_text(
            json.dumps({"extensions": {"settings": {"gifdenhgccikkfbodclkdbohicghfhco": {"path": str(ext_dir), "state": 1}}}}),
            encoding="utf-8",
        )

        fake_proc = mock.MagicMock()
        fake_proc.pid = 424242
        fake_proc.poll.return_value = None

        with (
            mock.patch.object(browser, "resolve_browser_binary", return_value=("edge", "/fake/msedge")),
            mock.patch.object(mgr, "_spawn_process", return_value=fake_proc) as mock_spawn,
            mock.patch.object(browser, "_is_pid_alive", return_value=True),
            mock.patch.object(browser, "_win_any_window_visible", return_value=False),
            mock.patch.object(browser, "_posix_find_profile_pids", return_value=[]),
            mock.patch.object(browser.time, "sleep"),
        ):
            wake = mgr.ensure_ready_for_collection(self.db)
            self.assertTrue(wake["ready"])
            self.assertTrue(wake["woke_up"])
            self.assertEqual(wake["pid"], 424242)
            self.assertEqual(mock_spawn.call_count, 1)

            # Second call while running does not respawn
            wake2 = mgr.ensure_ready_for_collection(self.db)
            self.assertTrue(wake2["ready"])
            self.assertFalse(wake2["woke_up"])
            self.assertEqual(mock_spawn.call_count, 1)

            # Idle check when busy -> does NOT release
            rel_busy = mgr.maybe_idle_release(self.db, is_busy=True, now_mono=mgr._last_activity + 9999)
            self.assertFalse(rel_busy["released"])
            self.assertEqual(rel_busy["reason"], "busy")

            # Idle check when window is visibly open -> does NOT release
            mgr._visible = True
            rel_vis = mgr.maybe_idle_release(self.db, is_busy=False, now_mono=mgr._last_activity + 9999)
            self.assertFalse(rel_vis["released"])
            self.assertEqual(rel_vis["reason"], "window_visible")

            # Idle check when hidden & below threshold -> does NOT release
            mgr._visible = False
            rel_short = mgr.maybe_idle_release(self.db, is_busy=False, now_mono=mgr._last_activity + 60)
            self.assertFalse(rel_short["released"])
            self.assertEqual(rel_short["reason"], "below_threshold")

            # Idle check when hidden & past threshold (5m = 300s) -> releases!
            with mock.patch.object(mgr, "stop", return_value={"ok": True}) as mock_stop:
                rel_ok = mgr.maybe_idle_release(self.db, is_busy=False, now_mono=mgr._last_activity + 305)
                self.assertTrue(rel_ok["released"])
                self.assertEqual(rel_ok["reason"], "idle_release")
                mock_stop.assert_called_once_with(self.db, reason="idle_release")

    def test_http_browser_endpoints(self) -> None:
        handler_cls = server.make_handler(self.db, repo_root=self.root)
        httpd = ThreadingHTTPServer(("127.0.0.1", 0), handler_cls)
        port = httpd.server_address[1]
        t = threading.Thread(target=httpd.serve_forever, daemon=True)
        t.start()
        try:
            with urlopen(f"http://127.0.0.1:{port}/api/browser/status", timeout=5) as resp:
                st = json.loads(resp.read().decode("utf-8"))
            self.assertIn("config", st)
            self.assertFalse(st["config"]["enabled"])

            req = Request(
                f"http://127.0.0.1:{port}/api/browser/config",
                data=json.dumps({"enabled": True, "idle_release": True, "idle_minutes": 15}).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urlopen(req, timeout=5) as resp:
                saved = json.loads(resp.read().decode("utf-8"))
            self.assertTrue(saved["ok"])
            self.assertTrue(saved["config"]["enabled"])
            self.assertEqual(saved["config"]["idle_minutes"], 15)

            with urlopen(f"http://127.0.0.1:{port}/api/auth/config", timeout=5) as resp:
                auth_info = json.loads(resp.read().decode("utf-8"))
            self.assertIn("managed_browser", auth_info)
            self.assertTrue(auth_info["managed_browser"]["config"]["enabled"])
        finally:
            httpd.shutdown()
            httpd.server_close()

    def test_cleanup_heavy_tabs_keeps_one_blank_tab(self) -> None:
        from http.server import BaseHTTPRequestHandler

        tabs = [
            {"id": "tab-sycm", "type": "page", "url": "https://sycm.taobao.com/portal/home.htm"},
            {"id": "tab-ali", "type": "page", "url": "https://one.alimama.com/index.html"},
            {"id": "sw-1", "type": "service_worker", "url": "chrome-extension://gifden/background.js"},
        ]
        events: list[tuple[str, str]] = []

        class DevToolsMock(BaseHTTPRequestHandler):
            def log_message(self_h, fmt, *args):
                pass

            def do_GET(self_h):
                events.append(("GET", self_h.path))
                if self_h.path == "/json/list":
                    body = json.dumps(tabs).encode("utf-8")
                    self_h.send_response(200)
                    self_h.send_header("Content-Length", str(len(body)))
                    self_h.end_headers()
                    self_h.wfile.write(body)
                elif self_h.path.startswith("/json/close/"):
                    tid = self_h.path.split("/json/close/", 1)[1]
                    tabs[:] = [t for t in tabs if t["id"] != tid]
                    body = b"Target is closing"
                    self_h.send_response(200)
                    self_h.send_header("Content-Length", str(len(body)))
                    self_h.end_headers()
                    self_h.wfile.write(body)
                else:
                    self_h.send_response(404)
                    self_h.end_headers()

            def do_PUT(self_h):
                events.append(("PUT", self_h.path))
                if self_h.path.startswith("/json/new"):
                    new_tab = {"id": "tab-blank", "type": "page", "url": "about:blank"}
                    tabs.append(new_tab)
                    body = json.dumps(new_tab).encode("utf-8")
                    self_h.send_response(200)
                    self_h.send_header("Content-Length", str(len(body)))
                    self_h.end_headers()
                    self_h.wfile.write(body)
                else:
                    self_h.send_response(404)
                    self_h.end_headers()

        srv = ThreadingHTTPServer(("127.0.0.1", 0), DevToolsMock)
        port = srv.server_address[1]
        t = threading.Thread(target=srv.serve_forever, daemon=True)
        t.start()
        try:
            res = browser.cleanup_heavy_tabs(port)
            self.assertTrue(res["ok"])
            self.assertEqual(res["closed"], 2)
            self.assertEqual(res["kept_blank"], 1)
            # Only the new about:blank page + service_worker remain
            remaining_pages = [x for x in tabs if x["type"] == "page"]
            self.assertEqual(remaining_pages, [{"id": "tab-blank", "type": "page", "url": "about:blank"}])
            # PUT /json/new happened BEFORE any /json/close/
            put_idx = next(i for i, (m, p) in enumerate(events) if m == "PUT" and p.startswith("/json/new"))
            first_close = next(i for i, (m, p) in enumerate(events) if p.startswith("/json/close/"))
            self.assertLess(put_idx, first_close)

            # Second call is a no-op
            res2 = browser.cleanup_heavy_tabs(port)
            self.assertTrue(res2["ok"])
            self.assertEqual(res2["closed"], 0)
        finally:
            srv.shutdown()
            srv.server_close()

        # Verify build_launch_args binds remote-debugging strictly to 127.0.0.1
        args = browser.build_launch_args(
            r"C:\Edge\msedge.exe", browser.get_profile_dir(self.db), debug_port=19222
        )
        self.assertIn("--remote-debugging-port=19222", args)
        self.assertIn("--remote-debugging-address=127.0.0.1", args)


if __name__ == "__main__":
    unittest.main()
