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


if __name__ == "__main__":
    unittest.main()
