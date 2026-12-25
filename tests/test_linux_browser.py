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
            stop_mock.assert_called_once_with(db, reason="idle", save_vault=False)
            cfg = browser.get_browser_config(db, role="shop")
            self.assertTrue(cfg["enabled"])
            self.assertTrue(cfg["idle_release"])
            self.assertEqual(cfg["vault_account"], "miao_shop_managed")
            self.assertEqual(cfg["bind_instance"], "cafe9999")


if __name__ == "__main__":
    unittest.main()
