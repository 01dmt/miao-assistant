"""Tests for Linux desktop and headless container browser support."""
from __future__ import annotations

import os
from pathlib import Path
import tempfile
import unittest
from unittest import mock

from miao import browser


class LinuxBrowserSupportTests(unittest.TestCase):
    def test_linux_cft_container_launch_args(self):
        with tempfile.TemporaryDirectory() as tmp:
            prof = Path(tmp) / "browser-profile"
            ext = Path(tmp) / "ext"
            ext.mkdir(parents=True)
            with (
                mock.patch.object(browser.sys, "platform", "linux"),
                mock.patch.object(browser.os, "name", "posix"),
                mock.patch.object(browser, "_is_linux_container_or_root", return_value=True),
            ):
                args = browser.build_launch_args(
                    "/data/cft/chrome",
                    prof,
                    browser_id="cft",
                    visible=False,
                    role="shop",
                    load_extension_dir=ext,
                )
            self.assertIn("--headless=new", args)
            self.assertIn("--disable-gpu", args)
            self.assertIn("--lang=zh-CN", args)
            self.assertIn("--password-store=basic", args)
            self.assertIn("--no-sandbox", args)
            self.assertIn("--disable-dev-shm-usage", args)
            self.assertNotIn("--use-mock-keychain", args)
            self.assertIn(f"--load-extension={ext}", args)

    def test_linux_desktop_non_container_omits_no_sandbox(self):
        with tempfile.TemporaryDirectory() as tmp:
            prof = Path(tmp) / "browser_profile_buyer"
            with (
                mock.patch.object(browser.sys, "platform", "linux"),
                mock.patch.object(browser.os, "name", "posix"),
                mock.patch.object(browser, "_is_linux_container_or_root", return_value=False),
            ):
                args = browser.build_launch_args(
                    "/data/cft/chrome",
                    prof,
                    browser_id="cft",
                    visible=False,
                    role="buyer",
                )
            self.assertIn("--headless=new", args)
            self.assertIn("--password-store=basic", args)
            self.assertNotIn("--no-sandbox", args)
            self.assertNotIn("--disable-dev-shm-usage", args)

    def test_linux_buyer_collect_wakes_visible_window_as_headless(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "miao.sqlite3"
            mgr = browser.ManagedBrowserManager(role="buyer")
            profile_dir = browser.get_profile_dir(db, role="buyer")
            browser.save_browser_config(
                db, {"enabled": True, "browser": "chrome", "idle_release": True}, role="buyer"
            )
            ext = Path(tmp) / "ext"
            ext.mkdir()
            old_pid, new_pid = 611111, 622222
            mgr._proc = mock.MagicMock(pid=old_pid)
            mgr._proc.poll.return_value = None
            mgr._tracked_pid = old_pid
            mgr._tracked_profile = profile_dir
            mgr._visible = True
            mgr._save_persisted_state(profile_dir, old_pid, True)
            new_proc = mock.MagicMock(pid=new_pid)
            new_proc.poll.return_value = None
            with (
                mock.patch.object(browser.sys, "platform", "linux"),
                mock.patch.object(browser.os, "name", "posix"),
                mock.patch.object(mgr, "_active_pids", side_effect=[[old_pid], [], [new_pid], [new_pid]]),
                mock.patch.object(mgr, "_resolve_binary", return_value=("chrome", "/fake/chrome")),
                mock.patch.object(mgr, "_spawn_process", return_value=new_proc) as spawn,
                mock.patch.object(browser, "_is_pid_alive", return_value=True),
                mock.patch.object(browser, "_posix_find_profile_pids", return_value=[]),
                mock.patch.object(
                    browser,
                    "detect_profile_instance_id",
                    side_effect=lambda path, *args, **kwargs: (
                        "aaaabbbb" if Path(path) == profile_dir else ""
                    ),
                ),
                mock.patch.object(browser, "_resolve_extension_unpacked_dir", return_value=None),
                mock.patch.object(
                    browser, "inspect_profile_extension", return_value={"installed": True, "enabled": True}
                ),
                mock.patch.object(mgr, "_maybe_persist_instance_binding", return_value="aaaabbbb"),
                mock.patch.object(mgr, "_process_alive", return_value=True),
                mock.patch.object(mgr, "stop", return_value={"ok": True}) as stop,
                mock.patch.object(browser.time, "sleep"),
            ):
                result = mgr.ensure_ready_for_collection(db)
            self.assertTrue(result["ready"])
            self.assertTrue(result["woke_up"])
            stop.assert_called_once_with(db, reason="mode_switch")
            cmd = spawn.call_args.args[0]
            self.assertIn("--headless=new", cmd)
            self.assertNotIn("--restore-last-session", cmd)
            self.assertFalse(any(arg.startswith("--remote-debugging-port=") for arg in cmd))
            self.assertIn(f"--user-data-dir={profile_dir}", cmd)

    def test_linux_buyer_headless_process_is_reused_for_collection(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "miao.sqlite3"
            mgr = browser.ManagedBrowserManager(role="buyer")
            profile_dir = browser.get_profile_dir(db, role="buyer")
            browser.save_browser_config(
                db, {"enabled": True, "browser": "chrome", "idle_release": True}, role="buyer"
            )
            pid = 633333
            mgr._proc = mock.MagicMock(pid=pid)
            mgr._proc.poll.return_value = None
            mgr._tracked_pid = pid
            mgr._tracked_profile = profile_dir
            mgr._visible = False
            mgr._save_persisted_state(profile_dir, pid, False)
            with (
                mock.patch.object(browser.sys, "platform", "linux"),
                mock.patch.object(browser.os, "name", "posix"),
                mock.patch.object(mgr, "_active_pids", return_value=[pid]),
                mock.patch.object(mgr, "_resolve_binary", return_value=("chrome", "/fake/chrome")),
                mock.patch.object(browser, "_pid_command_lines", return_value=[
                    f"/fake/chrome --user-data-dir={profile_dir} --headless=new"
                ]),
                mock.patch.object(
                    browser,
                    "detect_profile_instance_id",
                    side_effect=lambda path, *args, **kwargs: (
                        "aaaabbbb" if Path(path) == profile_dir else ""
                    ),
                ),
                mock.patch.object(browser, "inspect_profile_extension", return_value={"installed": True, "enabled": True}),
                mock.patch.object(mgr, "_maybe_persist_instance_binding", return_value="aaaabbbb"),
                mock.patch.object(mgr, "start") as start,
                mock.patch.object(mgr, "stop") as stop,
            ):
                result = mgr.ensure_ready_for_collection(db)
            self.assertTrue(result["ready"])
            self.assertFalse(result["woke_up"])
            start.assert_not_called()
            stop.assert_not_called()

    def test_headless_linux_open_login_returns_clear_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "miao.sqlite3"
            mgr = browser.ManagedBrowserManager(role="shop")
            with (
                mock.patch.object(browser.sys, "platform", "linux"),
                mock.patch.dict(os.environ, {"DISPLAY": "", "WAYLAND_DISPLAY": ""}, clear=False),
                mock.patch.object(mgr, "start") as start_mock,
            ):
                self.assertFalse(browser._has_linux_display())
                res = mgr.open_setup_or_login(db)
            self.assertFalse(res["ok"])
            self.assertIn("DISPLAY", res["error"])
            start_mock.assert_not_called()

    def test_linux_display_detected_when_env_present(self):
        with (
            mock.patch.object(browser.sys, "platform", "linux"),
            mock.patch.dict(os.environ, {"DISPLAY": ":0"}, clear=False),
        ):
            self.assertTrue(browser._has_linux_display())

    def test_sync_from_bridge_shop_saves_vault_and_enables_headless(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "miao.sqlite3"
            mgr = browser.ManagedBrowserManager(role="shop")
            with (
                mock.patch.object(browser, "_discover_online_bridge_instances", return_value=["abcd1234"]),
                mock.patch.object(browser, "_run_bridge_account_cmd", return_value=(0, "saved")) as cmd_mock,
                mock.patch.object(mgr, "start", return_value={"ok": True}) as start_mock,
                mock.patch.object(mgr, "_wait_for_instance_id", return_value="cafe9999"),
                mock.patch.object(mgr, "restore_vault_snapshot", return_value={"ok": True}) as restore_mock,
                mock.patch.object(mgr, "stop", return_value={"ok": True}) as stop_mock,
                mock.patch.object(mgr, "get_status", return_value={"ok": True, "has_display": False}),
            ):
                res = mgr.sync_from_bridge(db, idle_release=True)
            self.assertTrue(res["ok"])
            self.assertEqual(res["synced_from"], "abcd1234")
            self.assertEqual(res["vault_account"], "miao_shop_managed")
            self.assertEqual(res["instance_id"], "cafe9999")
            cmd_mock.assert_called_once_with("abcd1234", ["save", "miao_shop_managed"], timeout=20)
            start_mock.assert_called_once()
            restore_mock.assert_called_once_with(db, instance_id="cafe9999")
            stop_mock.assert_called_once_with(db, reason="idle")
            cfg = browser.get_browser_config(db, role="shop")
            self.assertTrue(cfg["enabled"])
            self.assertTrue(cfg["idle_release"])
            self.assertEqual(cfg["vault_account"], "miao_shop_managed")
            self.assertEqual(cfg["bind_instance"], "cafe9999")

    def test_sync_from_bridge_calls_real_stop_without_type_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "miao.sqlite3"
            mgr = browser.ManagedBrowserManager(role="shop")
            with (
                mock.patch.object(browser, "_discover_online_bridge_instances", return_value=["abcd1234"]),
                mock.patch.object(browser, "_run_bridge_account_cmd", return_value=(0, "saved")),
                mock.patch.object(mgr, "start", return_value={"ok": True}),
                mock.patch.object(mgr, "_wait_for_instance_id", return_value="cafe9999"),
                mock.patch.object(mgr, "restore_vault_snapshot", return_value={"ok": True}),
                mock.patch.object(mgr, "_active_pids", return_value=[]),
                mock.patch.object(mgr, "get_status", return_value={"ok": True, "has_display": False}),
            ):
                # 真实调用 stop()：若仍传入已移除的 save_vault 参数会抛 TypeError。
                res = mgr.sync_from_bridge(db, idle_release=True)
            self.assertTrue(res["ok"])
            self.assertEqual(res["instance_id"], "cafe9999")

    def test_sync_from_bridge_buyer_calls_real_stop_without_type_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "miao.sqlite3"
            mgr = browser.ManagedBrowserManager(role="buyer")
            with (
                mock.patch.object(browser, "_discover_online_bridge_instances", return_value=["abcd1234"]),
                mock.patch.object(browser, "_run_bridge_account_cmd", return_value=(0, "ok")),
                mock.patch.object(mgr, "start", return_value={"ok": True}),
                mock.patch.object(mgr, "_wait_for_instance_id", return_value="cafe9999"),
                mock.patch.object(mgr, "_active_pids", return_value=[]),
                mock.patch.object(mgr, "get_status", return_value={"ok": True, "has_display": False}),
                mock.patch.object(browser.time, "sleep", return_value=None),
            ):
                res = mgr.sync_from_bridge(db, idle_release=True)
            self.assertTrue(res["ok"])
            self.assertEqual(res["instance_id"], "cafe9999")
            cfg = browser.get_browser_config(db, role="buyer")
            self.assertTrue(cfg["enabled"])
            self.assertEqual(cfg["bind_instance"], "cafe9999")

    def test_headless_linux_with_virtual_display_starts_novnc_and_passes_display(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "miao.sqlite3"
            mgr = browser.ManagedBrowserManager(role="shop")
            vd_info = {
                "ok": True,
                "display": ":99",
                "web_port": 3000,
                "public_port": 4322,
                "path": "/vnc.html?autoconnect=true&resize=scale",
            }
            with (
                mock.patch.object(browser.sys, "platform", "linux"),
                mock.patch.dict(os.environ, {"DISPLAY": "", "WAYLAND_DISPLAY": ""}, clear=False),
                mock.patch.object(browser.virtual_display, "is_available", return_value=True),
                mock.patch.object(browser.virtual_display, "ensure_started", return_value=vd_info) as vd_start,
                mock.patch.object(mgr, "_resolve_binary", return_value=("cft", "/cft/chrome")),
                mock.patch.object(browser, "_resolve_extension_unpacked_dir", return_value=Path(tmp)),
                mock.patch.object(mgr, "start", return_value={"ok": True, "pid": 123}) as start_mock,
            ):
                res = mgr.open_setup_or_login(db)
            self.assertTrue(res["ok"])
            self.assertEqual(res["remote_display_port"], 4322)
            self.assertEqual(res["remote_display_url_path"], "/vnc.html?autoconnect=true&resize=scale")
            vd_start.assert_called_once()
            self.assertEqual(start_mock.call_args.kwargs.get("extra_env"), {"DISPLAY": ":99"})


if __name__ == "__main__":
    unittest.main()
