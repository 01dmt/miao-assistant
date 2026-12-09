from __future__ import annotations

from http.server import ThreadingHTTPServer
import json
from pathlib import Path
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from miao import server as miao_server, sysops


class TestMiaoSysops(unittest.TestCase):
    def test_parse_powercfg_cn_and_en(self) -> None:
        en_out = """
        Power Setting GUID: 29f6c1db-86da-48c5-9fdb-f2b67b1f44da  (Sleep after)
          Current AC Power Setting Index: 0x00000708
          Current DC Power Setting Index: 0x00000384
        """
        cn_out = """
        电源设置 GUID: 29f6c1db-86da-48c5-9fdb-f2b67b1f44da  (在此时间后睡眠)
          当前交流电源设置索引: 0x00000000
          当前直流电源设置索引: 0x00000384
        """
        self.assertEqual(sysops.parse_powercfg_ac_seconds(en_out), 1800)
        self.assertEqual(sysops.parse_powercfg_ac_seconds(cn_out), 0)

    def test_parse_pmset_sleep(self) -> None:
        sample = (
            "System-wide power settings:\n"
            " displaysleep         10\n"
            " sleep                1 (sleep prevented by powerd, sharingd, caffeinate, caffeinate)\n"
        )
        self.assertEqual(sysops.parse_pmset_sleep_minutes(sample), 1)
        details = sysops.parse_pmset_details(sample)
        self.assertEqual(details["sleep_minutes"], 1)
        self.assertEqual(details["display_sleep_minutes"], 10)
        self.assertEqual(details["sleep_prevented_by"], ["powerd", "sharingd", "caffeinate"])

        with tempfile.TemporaryDirectory() as tmp:
            policy = {
                "platform": "macos",
                "standby_ac_minutes": 1,
                "hibernate_ac_minutes": None,
                "display_sleep_minutes": 10,
                "sleep_prevented_by": ["powerd", "caffeinate"],
                "will_auto_sleep": True,
                "error": None,
            }
            with patch.object(sysops, "inspect_sleep_policy", return_value=policy), \
                 patch.object(sysops._KEEP_AWAKE_MGR, "_active", False):
                st = sysops.get_system_status(data_dir=Path(tmp))
            ka = st["keep_awake"]
            self.assertEqual(ka["display_sleep_minutes"], 10)
            self.assertIn("10 分钟后熄屏", ka["summary"])
            self.assertIn("熄屏 1 分钟后自动睡眠", ka["summary"])
            self.assertIn("合计约 11 分钟", ka["summary"])
            self.assertIn("powerd, caffeinate", ka["summary"])
            self.assertNotIn("接通电源 1 分钟后自动睡眠", ka["summary"])

    def test_windows_autostart_toggle(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "miao-assistant"
            startup = Path(tmp) / "Startup"
            root.mkdir()
            startup.mkdir()

            st0 = sysops.get_autostart_status(root=root, startup_dir=startup)
            self.assertTrue(st0["supported"])
            self.assertFalse(st0["enabled"])

            r1 = sysops.set_autostart(True, root=root, port=4320, startup_dir=startup)
            self.assertTrue(r1["ok"], r1)
            self.assertTrue(r1["autostart"]["enabled"])
            self.assertTrue(r1["autostart"]["matches_current_dir"])
            vbs = startup / sysops.VBS_NAME
            self.assertTrue(vbs.is_file())
            self.assertIn("--port 4320", vbs.read_text(encoding="utf-8"))

            r2 = sysops.set_autostart(False, root=root, startup_dir=startup)
            self.assertTrue(r2["ok"])
            self.assertFalse(r2["autostart"]["enabled"])
            self.assertFalse(vbs.exists())

    def test_png_to_ico_wrapper(self) -> None:
        png = (ROOT / "web" / "icon.png").read_bytes()
        ico = sysops.png_to_ico_bytes(png)
        self.assertEqual(ico[:4], b"\x00\x00\x01\x00")
        self.assertIn(b"\x89PNG\r\n\x1a\n", ico)

    def test_desktop_shortcut_lifecycle(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            desk = Path(tmp) / "Desktop"
            data_dir = Path(tmp) / "data"
            desk.mkdir()
            data_dir.mkdir()

            r1 = sysops.set_desktop_shortcut(True, root=ROOT, data_dir=data_dir, port=4320, desktop_dir=desk)
            self.assertTrue(r1["ok"], r1)
            self.assertTrue(r1["desktop_shortcut"]["exists"])
            created_path = Path(r1["desktop_shortcut"]["path"])
            self.assertTrue(created_path.exists())

            r2 = sysops.set_desktop_shortcut(False, root=ROOT, data_dir=data_dir, port=4320, desktop_dir=desk)
            self.assertTrue(r2["ok"], r2)
            self.assertFalse(r2["desktop_shortcut"]["exists"])
            self.assertFalse(created_path.exists())

    def test_settings_http_endpoints(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "miao"
            startup = Path(tmp) / "Startup"
            data_dir = root / "data"
            data_dir.mkdir(parents=True)
            startup.mkdir()
            (root / "version.json").write_text(json.dumps({"version": "1.0.2"}), encoding="utf-8")

            shutdown_called = {"count": 0}
            handler = miao_server.make_handler(
                data_dir / "miao.sqlite3",
                repo_root=root,
                startup_dir=startup,
                on_shutdown=lambda: shutdown_called.__setitem__("count", shutdown_called["count"] + 1),
            )
            srv = ThreadingHTTPServer(("127.0.0.1", 0), handler)
            port = srv.server_address[1]
            t = threading.Thread(target=srv.serve_forever, daemon=True)
            t.start()
            try:
                # 1. Status endpoint (returns OS-appropriate modes: 3 on Windows, 1 on macOS)
                with urlopen(f"http://127.0.0.1:{port}/api/system/status") as r:
                    st = json.loads(r.read().decode("utf-8"))
                expected_modes = 3 if st["platform"] == "windows" else (1 if st["platform"] == "macos" else 0)
                self.assertEqual(len(st["keep_awake"]["modes"]), expected_modes)
                self.assertFalse(st["autostart"]["enabled"])

                # 2. Enable autostart via API
                req = Request(
                    f"http://127.0.0.1:{port}/api/system/autostart",
                    data=json.dumps({"enabled": True}).encode("utf-8"),
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                with urlopen(req) as r:
                    ares = json.loads(r.read().decode("utf-8"))
                self.assertTrue(ares["ok"])
                self.assertTrue(ares["autostart"]["enabled"])

                # 3. Shutdown without confirm=true must fail with 400
                req_bad = Request(
                    f"http://127.0.0.1:{port}/api/system/shutdown",
                    data=json.dumps({}).encode("utf-8"),
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                with self.assertRaises(HTTPError) as ctx:
                    urlopen(req_bad)
                self.assertEqual(ctx.exception.code, 400)
                self.assertEqual(shutdown_called["count"], 0)

                # 4. Shutdown with confirm=true triggers callback (mock process cleanup so tests never kill real server)
                req_ok = Request(
                    f"http://127.0.0.1:{port}/api/system/shutdown",
                    data=json.dumps({"confirm": True}).encode("utf-8"),
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                with patch.object(sysops, "cleanup_other_miao_processes", return_value=0) as mock_clean:
                    with urlopen(req_ok) as r:
                        sres = json.loads(r.read().decode("utf-8"))
                    mock_clean.assert_called_once()
                self.assertTrue(sres["ok"])
                self.assertTrue(sres["shutting_down"])
                self.assertEqual(shutdown_called["count"], 1)
            finally:
                sysops._KEEP_AWAKE_MGR.stop()
                srv.shutdown()
                srv.server_close()
                t.join(timeout=2)


if __name__ == "__main__":
    unittest.main()
