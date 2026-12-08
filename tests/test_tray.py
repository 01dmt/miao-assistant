"""Unit tests for Windows system tray icon, silent pythonw launcher, and stdio redirection."""
from __future__ import annotations

import ctypes
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock

from miao import server, tray
from miao.config import ROOT


class TestWindowsTrayAndSilentLaunch(unittest.TestCase):
    def test_ensure_tray_icon_file_generates_valid_ico(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            data_dir = Path(tmp)
            ico = tray.ensure_tray_icon_file(root=ROOT, data_dir=data_dir)
            self.assertIsNotNone(ico)
            assert ico is not None
            self.assertTrue(ico.is_file())
            raw = ico.read_bytes()
            # ICO header: reserved=0, type=1(ICO), count=1
            self.assertEqual(raw[:6], b"\x00\x00\x01\x00\x01\x00")
            self.assertGreater(len(raw), 1000)

    def test_build_tray_menu_items(self) -> None:
        items_idle = tray.build_tray_menu_items(
            browser_running=False, browser_visible=False, browser_enabled=False, has_log_file=False
        )
        cmds_idle = [x[0] for x in items_idle if x is not None]
        self.assertEqual(cmds_idle, [tray.CMD_OPEN_WEB, tray.CMD_BROWSER_SHOW, tray.CMD_QUIT])

        items_vis = tray.build_tray_menu_items(
            browser_running=True, browser_visible=True, browser_enabled=True, has_log_file=True
        )
        cmds_vis = [x[0] for x in items_vis if x is not None]
        self.assertEqual(
            cmds_vis,
            [tray.CMD_OPEN_WEB, tray.CMD_BROWSER_HIDE, tray.CMD_OPEN_LOG, tray.CMD_QUIT],
        )

    def test_tray_structs_and_non_windows_noop(self) -> None:
        self.assertGreater(ctypes.sizeof(tray.NOTIFYICONDATAW), 500)
        self.assertGreater(ctypes.sizeof(tray.WNDCLASSEXW), 32)
        icon = tray.WindowsTrayIcon(url="http://127.0.0.1:4320/", tooltip="测试提示")
        with mock.patch.object(tray.os, "name", "posix"):
            self.assertFalse(icon.start())
            icon.stop()

    def test_resolve_restart_python_prefers_pythonw_on_windows(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            py = Path(tmp) / "python.exe"
            pyw = Path(tmp) / "pythonw.exe"
            py.write_bytes(b"")
            pyw.write_bytes(b"")

            self.assertEqual(
                server._resolve_restart_python(str(py), keep_console=False, is_windows=True),
                str(pyw),
            )
            self.assertEqual(
                server._resolve_restart_python(str(py), keep_console=True, is_windows=True),
                str(py),
            )
            self.assertEqual(
                server._resolve_restart_python(str(py), keep_console=False, is_windows=False),
                str(py),
            )

    def test_configure_stdio_redirects_when_pythonw_has_none_streams(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            log_file = Path(tmp) / "logs" / "server.log"
            orig_out, orig_err = sys.stdout, sys.stderr
            handle = None
            try:
                sys.stdout = None  # type: ignore[assignment]
                sys.stderr = None  # type: ignore[assignment]
                handle = server._configure_stdio(log_file, keep_console=False)
                self.assertIsNotNone(handle)
                self.assertIs(sys.stdout, handle)
                self.assertIs(sys.stderr, handle)
                print("hello tray log", flush=True)
            finally:
                sys.stdout, sys.stderr = orig_out, orig_err
                if handle is not None:
                    handle.close()
            self.assertIn("hello tray log", log_file.read_text(encoding="utf-8"))

    def test_miao_cmd_is_ascii_crlf_and_uses_pythonw(self) -> None:
        raw = (ROOT / "scripts" / "miao.cmd").read_bytes()
        self.assertTrue(all(b < 128 for b in raw), "scripts/miao.cmd must stay pure ASCII")
        self.assertIn(b"\r\n", raw)
        self.assertNotIn(b"\n", raw.replace(b"\r\n", b""))
        text = raw.decode("ascii")
        self.assertIn("pythonw.exe", text)
        self.assertIn("--console", text)


if __name__ == "__main__":
    unittest.main()
