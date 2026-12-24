"""Tests for Chrome for Testing (CfT) auto-load bridge extension support in miao/browser.py & server.py."""
from __future__ import annotations

from http.client import HTTPConnection
from http.server import ThreadingHTTPServer
import json
from pathlib import Path
import sqlite3
import tempfile
import threading
import unittest
from unittest import mock

from miao import browser, server
from miao.schema import ensure_miao_schema

TAOBAO_URL = "https://www.taobao.com/"


class FakeCftRuntime:
    """Test double implementing the Task C1 cft_runtime contract."""

    def __init__(
        self,
        *,
        installed: bool = True,
        binary_path: str = "/fake/cft/Google Chrome for Testing",
        version: str = "131.0.6778.85",
        install_state: dict | None = None,
        install_result: dict | None = None,
    ) -> None:
        self.installed = installed
        self.binary_path = binary_path
        self.version = version
        self.install_state = install_state or {
            "installing": False,
            "stage": "",
            "percent": 0,
            "downloaded_mb": 0.0,
            "total_mb": 0.0,
            "error": "",
        }
        self.install_result = install_result or {
            "ok": True,
            "installing": True,
            "stage": "downloading",
            "percent": 1,
            "downloaded_mb": 0.1,
            "total_mb": 150.0,
            "error": "",
        }
        self.find_calls: list[Path] = []
        self.start_calls: list[Path] = []

    def find_installed_cft(self, db_path: Path) -> dict:
        self.find_calls.append(Path(db_path))
        return {
            "installed": bool(self.installed),
            "version": self.version if self.installed else "",
            "platform": browser._platform_name(),
            "binary_path": self.binary_path if self.installed else "",
            "root_dir": "/fake/cft" if self.installed else "",
        }

    def get_install_state(self) -> dict:
        return dict(self.install_state)

    def ensure_cft_installed(self, db_path: Path) -> dict:
        return {**self.find_installed_cft(db_path), "ok": bool(self.installed), "error": ""}

    def start_install_async(self, db_path: Path) -> dict:
        self.start_calls.append(Path(db_path))
        return dict(self.install_result)


def _fake_proc(pid: int) -> mock.MagicMock:
    proc = mock.MagicMock()
    proc.pid = pid
    proc.poll.return_value = None
    return proc


def _create_unpacked_extension(root: Path, *, version: str = "0.10.9") -> Path:
    ext_dir = root / "extension" / "unpacked"
    ext_dir.mkdir(parents=True, exist_ok=True)
    (ext_dir / "manifest.json").write_text(json.dumps({"version": version}), encoding="utf-8")
    return ext_dir


class TestBrowserCft(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.db = self.root / "miao.sqlite3"
        with sqlite3.connect(self.db) as conn:
            ensure_miao_schema(conn)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    # ---- 1. 已安装 CfT 时买家优先选用 cft，店铺不受影响 ----

    def test_buyer_prefers_cft_and_shop_behaviour_unchanged(self) -> None:
        fake = FakeCftRuntime()
        detected = [
            {"id": "edge", "name": "Microsoft Edge", "path": "/bin/edge"},
            {"id": "chrome", "name": "Google Chrome", "path": "/bin/chrome"},
        ]
        with mock.patch.object(browser, "cft_runtime", fake):
            self.assertEqual(
                browser.resolve_browser_binary(
                    {"browser": "auto"}, detected=detected, db_path=self.db, role="buyer"
                ),
                ("cft", fake.binary_path),
            )
            self.assertEqual(
                browser.resolve_browser_binary(
                    {"browser": "chrome"}, detected=detected, db_path=self.db, role="buyer"
                ),
                ("cft", fake.binary_path),
            )
            self.assertEqual(
                browser.resolve_browser_binary(
                    {"browser": "cft"}, detected=detected, db_path=self.db, role="buyer"
                ),
                ("cft", fake.binary_path),
            )
            # 显式指定 edge 时不被 cft 抢占
            self.assertEqual(
                browser.resolve_browser_binary(
                    {"browser": "edge"}, detected=detected, db_path=self.db, role="buyer"
                ),
                ("edge", "/bin/edge"),
            )
            # 显式 browser="cft" 对店铺也生效
            self.assertEqual(
                browser.resolve_browser_binary(
                    {"browser": "cft"}, detected=detected, db_path=self.db, role="shop"
                ),
                ("cft", fake.binary_path),
            )
            # 店铺默认 auto：Windows 保持 Edge 优先，非 Windows 优先使用内置 CfT
            expected_shop_auto = ("edge", "/bin/edge") if browser.os.name == "nt" else ("cft", fake.binary_path)
            self.assertEqual(
                browser.resolve_browser_binary(
                    {"browser": "auto"}, detected=detected, db_path=self.db, role="shop"
                ),
                expected_shop_auto,
            )
            # 仅装 cft 时：Windows 店铺 auto 不强选 cft，非 Windows 店铺 auto 使用 cft
            expected_shop_cft_only = ("", "") if browser.os.name == "nt" else ("cft", fake.binary_path)
            self.assertEqual(
                browser.resolve_browser_binary(
                    {"browser": "auto"},
                    detected=[{"id": "cft", "name": "CfT", "path": fake.binary_path, "version": fake.version}],
                    db_path=self.db,
                    role="shop",
                ),
                expected_shop_cft_only,
            )
            # 显式 binary_path 优先
            custom = self.root / "custom-chrome"
            custom.write_text("", encoding="utf-8")
            self.assertEqual(
                browser.resolve_browser_binary(
                    {"browser": "chrome", "binary_path": str(custom)},
                    detected=detected,
                    db_path=self.db,
                    role="buyer",
                ),
                ("chrome", str(custom)),
            )

            # detect_installed_browsers 加入 cft 条目
            found = browser.detect_installed_browsers(self.db)
            cft_items = [item for item in found if item.get("id") == "cft"]
            self.assertEqual(
                cft_items,
                [{
                    "id": "cft",
                    "name": "Chrome for Testing（内置自动加载插件）",
                    "path": fake.binary_path,
                    "version": fake.version,
                }],
            )
            # 零参调用仍兼容
            self.assertIsInstance(browser.detect_installed_browsers(), list)

    def test_resolve_without_installed_cft_falls_back_to_normal_detection(self) -> None:
        fake = FakeCftRuntime(installed=False, binary_path="", version="")
        detected = [
            {"id": "edge", "name": "Microsoft Edge", "path": "/bin/edge"},
            {"id": "chrome", "name": "Google Chrome", "path": "/bin/chrome"},
        ]
        with mock.patch.object(browser, "cft_runtime", fake):
            self.assertEqual(
                browser.resolve_browser_binary(
                    {"browser": "auto"}, detected=detected, db_path=self.db, role="buyer"
                ),
                ("edge", "/bin/edge"),
            )
            self.assertEqual(
                browser.resolve_browser_binary(
                    {"browser": "chrome"}, detected=detected, db_path=self.db, role="buyer"
                ),
                ("chrome", "/bin/chrome"),
            )
            self.assertEqual(
                browser.resolve_browser_binary(
                    {"browser": "cft"}, detected=detected, db_path=self.db, role="buyer"
                ),
                ("", ""),
            )

    # ---- 2. build_launch_args 仅对 cft 自动加 --load-extension ----

    def test_build_launch_args_loads_extension_only_for_cft(self) -> None:
        ext_dir = _create_unpacked_extension(self.root / "alimama")
        buyer_dir = browser.get_profile_dir(self.db, role="buyer")

        cft_args = browser.build_launch_args(
            "/fake/cft/Google Chrome for Testing",
            buyer_dir,
            browser_id="cft",
            load_extension_dir=ext_dir,
            role="buyer",
        )
        self.assertIn(f"--disable-extensions-except={ext_dir}", cft_args)
        self.assertIn(f"--load-extension={ext_dir}", cft_args)

        chrome_args = browser.build_launch_args(
            "/fake/chrome",
            buyer_dir,
            browser_id="chrome",
            load_extension_dir=ext_dir,
            role="buyer",
        )
        self.assertFalse(any(a.startswith("--load-extension=") for a in chrome_args))
        self.assertFalse(any(a.startswith("--disable-extensions-except=") for a in chrome_args))

        edge_args = browser.build_launch_args(
            r"C:\Edge\msedge.exe",
            browser.get_profile_dir(self.db),
            browser_id="edge",
            load_extension_dir=ext_dir,
        )
        self.assertFalse(any(a.startswith("--load-extension=") for a in edge_args))

        # 未传或路径不存在时不添加
        cft_no_ext = browser.build_launch_args(
            "/fake/cft/Google Chrome for Testing",
            buyer_dir,
            browser_id="cft",
            role="buyer",
        )
        self.assertFalse(any(a.startswith("--load-extension=") for a in cft_no_ext))
        cft_missing = browser.build_launch_args(
            "/fake/cft/Google Chrome for Testing",
            buyer_dir,
            browser_id="cft",
            load_extension_dir=self.root / "does-not-exist",
            role="buyer",
        )
        self.assertFalse(any(a.startswith("--load-extension=") for a in cft_missing))

    def test_auto_extension_dir_prefers_alimama_then_sycm(self) -> None:
        alimama_root = self.root / "alimama"
        sycm_root = self.root / "sycm-cli"
        with (
            mock.patch.object(browser, "ALIMAMA_ROOT", alimama_root),
            mock.patch.object(browser, "SYCM_ROOT", sycm_root),
        ):
            self.assertIsNone(browser._auto_extension_dir())
            sycm_ext = _create_unpacked_extension(sycm_root)
            self.assertEqual(browser._auto_extension_dir(), sycm_ext)
            alimama_ext = _create_unpacked_extension(alimama_root)
            self.assertEqual(browser._auto_extension_dir(), alimama_ext)

    def test_managed_browser_cmdline_recognizes_chrome_for_testing(self) -> None:
        self.assertTrue(browser._is_managed_browser_cmdline(
            '"/Applications/Google Chrome for Testing.app/Contents/MacOS/Google Chrome for Testing" '
            "--user-data-dir=/tmp/profile"
        ))
        self.assertTrue(browser._is_managed_browser_cmdline(
            "/opt/chrome-for-testing/chrome --user-data-dir=/tmp/profile"
        ))
        self.assertFalse(browser._is_managed_browser_cmdline("/usr/bin/python3 --user-data-dir=/tmp/profile"))

    # ---- 3. buyer + cft 打开登录窗不再进入 chrome://extensions ----

    def test_buyer_cft_open_setup_or_login_only_opens_taobao(self) -> None:
        manager = browser.ManagedBrowserManager(role="buyer")
        alimama_root = self.root / "alimama"
        _create_unpacked_extension(alimama_root)
        with (
            mock.patch.object(browser, "ALIMAMA_ROOT", alimama_root),
            mock.patch.object(browser, "SYCM_ROOT", self.root / "sycm-cli"),
            mock.patch.object(browser, "resolve_browser_binary", return_value=("cft", "/fake/cft")),
            mock.patch.object(manager, "start", return_value={"ok": True}) as mock_start,
        ):
            res = manager.open_setup_or_login(self.db)
            self.assertTrue(res["ok"])
            kwargs = mock_start.call_args.kwargs
            self.assertTrue(kwargs["visible"])
            self.assertIs(kwargs["restore_session"], False)
            self.assertEqual(kwargs["urls"], [TAOBAO_URL])

            # 即使 force_setup=True 也不再打开 chrome://extensions
            manager.open_setup_or_login(self.db, force_setup=True)
            urls_forced = mock_start.call_args.kwargs["urls"]
            self.assertEqual(urls_forced, [TAOBAO_URL])
            self.assertFalse(any("extensions" in url for url in urls_forced))

    def test_buyer_cft_missing_unpacked_extension_keeps_manual_setup_entry(self) -> None:
        manager = browser.ManagedBrowserManager(role="buyer")
        fake = FakeCftRuntime()
        with (
            mock.patch.object(browser, "cft_runtime", fake),
            mock.patch.object(browser, "ALIMAMA_ROOT", self.root / "alimama-missing"),
            mock.patch.object(browser, "SYCM_ROOT", self.root / "sycm-missing"),
            mock.patch.object(browser, "resolve_browser_binary", return_value=("cft", "/fake/cft")),
            mock.patch.object(manager, "start", return_value={"ok": True, "message": "已打开"}) as mock_start,
            mock.patch.object(browser, "_posix_find_profile_pids", return_value=[]),
            mock.patch.object(browser, "_win_find_profile_pids", return_value=[]),
        ):
            res = manager.open_setup_or_login(self.db)
            kwargs = mock_start.call_args.kwargs
            self.assertIn("chrome://extensions", kwargs["urls"])
            self.assertIn(TAOBAO_URL, kwargs["urls"])
            self.assertIs(kwargs["restore_session"], False)
            self.assertIn("extension/unpacked", res["extension_auto_load_error"])
            self.assertIn("extension/unpacked", res["message"])
            status = manager.get_status(self.db)
        self.assertFalse(status["extension_auto_loaded"])
        self.assertFalse(status["extension_installed"])
        self.assertTrue(status["extension_manual_setup_required"])
        self.assertIn("extension/unpacked", status["extension_auto_load_error"])

    def test_running_system_chrome_is_not_reported_as_cft_auto_loaded(self) -> None:
        manager = browser.ManagedBrowserManager(role="buyer")
        alimama_root = self.root / "alimama"
        _create_unpacked_extension(alimama_root)
        buyer_dir = browser.get_profile_dir(self.db, role="buyer")
        fake = FakeCftRuntime()
        system_chrome_cmd = (
            "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome "
            f"--user-data-dir={buyer_dir} --no-first-run"
        )
        detected = [{
            "id": "chrome",
            "name": "Google Chrome",
            "path": "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
        }]
        with (
            mock.patch.object(browser, "cft_runtime", fake),
            mock.patch.object(browser, "ALIMAMA_ROOT", alimama_root),
            mock.patch.object(browser, "SYCM_ROOT", self.root / "sycm-cli"),
            mock.patch.object(browser, "detect_installed_browsers", return_value=detected),
            mock.patch.object(browser, "_posix_find_profile_pids", return_value=[43210]),
            mock.patch.object(browser, "_win_find_profile_pids", return_value=[]),
            mock.patch.object(browser, "_is_pid_alive", return_value=True),
            mock.patch.object(browser, "_pid_command_lines", return_value=[system_chrome_cmd]),
        ):
            status = manager.get_status(self.db)
        self.assertEqual(status["resolved_browser"], "cft")
        self.assertTrue(status["running"])
        self.assertFalse(status["extension_auto_loaded"])
        self.assertFalse(status["extension_installed"])

    def test_start_switches_running_system_chrome_to_cft(self) -> None:
        manager = browser.ManagedBrowserManager(role="buyer")
        alimama_root = self.root / "alimama"
        ext_dir = _create_unpacked_extension(alimama_root)
        buyer_dir = browser.get_profile_dir(self.db, role="buyer")
        fake = FakeCftRuntime()
        system_chrome_cmd = (
            "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome "
            f"--user-data-dir={buyer_dir} --no-first-run"
        )
        detected = [{
            "id": "chrome",
            "name": "Google Chrome",
            "path": "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
        }]
        order: list[str] = []
        alive = {"running": True}

        def fake_scan(_profile_dir):
            return [43210] if alive["running"] else []

        def fake_stop(*_args, **_kwargs):
            order.append("stop")
            alive["running"] = False
            return {"ok": True}

        def fake_spawn(cmd, *, visible):
            order.append("spawn")
            return _fake_proc(54321)

        with (
            mock.patch.object(browser, "cft_runtime", fake),
            mock.patch.object(browser, "ALIMAMA_ROOT", alimama_root),
            mock.patch.object(browser, "SYCM_ROOT", self.root / "sycm-cli"),
            mock.patch.object(browser, "detect_installed_browsers", return_value=detected),
            mock.patch.object(browser, "_posix_find_profile_pids", side_effect=fake_scan),
            mock.patch.object(browser, "_win_find_profile_pids", return_value=[]),
            mock.patch.object(browser, "_is_pid_alive", return_value=True),
            mock.patch.object(browser, "_pid_command_lines", return_value=[system_chrome_cmd]),
            mock.patch.object(manager, "stop", side_effect=fake_stop) as mock_stop,
            mock.patch.object(manager, "_spawn_process", side_effect=fake_spawn) as mock_spawn,
            mock.patch.object(browser.time, "sleep"),
        ):
            res = manager.start(self.db, visible=False)
        self.assertTrue(res["ok"])
        mock_stop.assert_called_once_with(self.db, reason="cft_switch")
        self.assertEqual(order, ["stop", "spawn"])
        cmd = mock_spawn.call_args.args[0]
        self.assertEqual(cmd[0], fake.binary_path)
        self.assertIn(f"--load-extension={ext_dir}", cmd)
        self.assertIn(f"--user-data-dir={buyer_dir}", cmd)
        self.assertNotIn("--restore-last-session", cmd)
        self.assertIn(TAOBAO_URL, cmd)

    def test_ensure_ready_switches_running_system_chrome_to_cft(self) -> None:
        manager = browser.ManagedBrowserManager(role="buyer")
        alimama_root = self.root / "alimama"
        ext_dir = _create_unpacked_extension(alimama_root)
        buyer_dir = browser.get_profile_dir(self.db, role="buyer")
        browser.save_browser_config(
            self.db, {"enabled": True, "browser": "auto", "idle_release": True}, role="buyer"
        )
        fake = FakeCftRuntime()
        system_chrome_cmd = (
            "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome "
            f"--user-data-dir={buyer_dir} --no-first-run"
        )
        detected = [{
            "id": "chrome",
            "name": "Google Chrome",
            "path": "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
        }]
        order: list[str] = []
        alive = {"running": True}

        def fake_scan(_profile_dir):
            return [43210] if alive["running"] else []

        def fake_stop(*_args, **_kwargs):
            order.append("stop")
            alive["running"] = False
            return {"ok": True}

        def fake_spawn(cmd, *, visible):
            order.append("spawn")
            return _fake_proc(54321)

        with (
            mock.patch.object(browser, "cft_runtime", fake),
            mock.patch.object(browser, "ALIMAMA_ROOT", alimama_root),
            mock.patch.object(browser, "SYCM_ROOT", self.root / "sycm-cli"),
            mock.patch.object(browser, "detect_installed_browsers", return_value=detected),
            mock.patch.object(browser, "_posix_find_profile_pids", side_effect=fake_scan),
            mock.patch.object(browser, "_win_find_profile_pids", return_value=[]),
            mock.patch.object(browser, "_is_pid_alive", return_value=True),
            mock.patch.object(browser, "_pid_command_lines", return_value=[system_chrome_cmd]),
            mock.patch.object(manager, "stop", side_effect=fake_stop) as mock_stop,
            mock.patch.object(manager, "_spawn_process", side_effect=fake_spawn) as mock_spawn,
            mock.patch.object(browser.time, "sleep"),
        ):
            res = manager.ensure_ready_for_collection(self.db)
        self.assertTrue(res["managed"])
        self.assertTrue(res["ready"])
        self.assertTrue(res["woke_up"])
        self.assertEqual(res["pid"], 54321)
        mock_stop.assert_called_once_with(self.db, reason="cft_switch")
        self.assertEqual(order, ["stop", "spawn"])
        cmd = mock_spawn.call_args.args[0]
        self.assertEqual(cmd[0], fake.binary_path)
        self.assertIn(f"--load-extension={ext_dir}", cmd)
        self.assertNotIn("--restore-last-session", cmd)
        self.assertIn(TAOBAO_URL, cmd)

    def test_running_cft_without_target_load_extension_is_not_auto_loaded(self) -> None:
        manager = browser.ManagedBrowserManager(role="buyer")
        alimama_root = self.root / "alimama"
        _create_unpacked_extension(alimama_root)
        buyer_dir = browser.get_profile_dir(self.db, role="buyer")
        fake = FakeCftRuntime()
        cft_cmd = f"{fake.binary_path} --user-data-dir={buyer_dir} --no-first-run"
        with (
            mock.patch.object(browser, "cft_runtime", fake),
            mock.patch.object(browser, "ALIMAMA_ROOT", alimama_root),
            mock.patch.object(browser, "SYCM_ROOT", self.root / "sycm-cli"),
            mock.patch.object(browser, "detect_installed_browsers", return_value=[]),
            mock.patch.object(browser, "_posix_find_profile_pids", return_value=[43210]),
            mock.patch.object(browser, "_win_find_profile_pids", return_value=[]),
            mock.patch.object(browser, "_is_pid_alive", return_value=True),
            mock.patch.object(browser, "_pid_command_lines", return_value=[cft_cmd]),
        ):
            status = manager.get_status(self.db)
        self.assertEqual(status["resolved_browser"], "cft")
        self.assertTrue(status["running"])
        self.assertFalse(status["extension_auto_loaded"])
        self.assertFalse(status["extension_installed"])

    def test_start_restarts_cft_without_target_load_extension(self) -> None:
        manager = browser.ManagedBrowserManager(role="buyer")
        alimama_root = self.root / "alimama"
        ext_dir = _create_unpacked_extension(alimama_root)
        buyer_dir = browser.get_profile_dir(self.db, role="buyer")
        fake = FakeCftRuntime()
        cft_cmd = f"{fake.binary_path} --user-data-dir={buyer_dir} --no-first-run"
        order: list[str] = []
        alive = {"running": True}

        def fake_scan(_profile_dir):
            return [43210] if alive["running"] else []

        def fake_stop(*_args, **_kwargs):
            order.append("stop")
            alive["running"] = False
            return {"ok": True}

        def fake_spawn(cmd, *, visible):
            order.append("spawn")
            return _fake_proc(54321)

        with (
            mock.patch.object(browser, "cft_runtime", fake),
            mock.patch.object(browser, "ALIMAMA_ROOT", alimama_root),
            mock.patch.object(browser, "SYCM_ROOT", self.root / "sycm-cli"),
            mock.patch.object(browser, "detect_installed_browsers", return_value=[]),
            mock.patch.object(browser, "_posix_find_profile_pids", side_effect=fake_scan),
            mock.patch.object(browser, "_win_find_profile_pids", return_value=[]),
            mock.patch.object(browser, "_is_pid_alive", return_value=True),
            mock.patch.object(browser, "_pid_command_lines", return_value=[cft_cmd]),
            mock.patch.object(manager, "stop", side_effect=fake_stop) as mock_stop,
            mock.patch.object(manager, "_spawn_process", side_effect=fake_spawn) as mock_spawn,
            mock.patch.object(browser.time, "sleep"),
        ):
            res = manager.start(self.db, visible=False)
        self.assertTrue(res["ok"])
        mock_stop.assert_called_once_with(self.db, reason="cft_switch")
        self.assertEqual(order, ["stop", "spawn"])
        cmd = mock_spawn.call_args.args[0]
        self.assertEqual(cmd[0], fake.binary_path)
        self.assertIn(f"--load-extension={ext_dir}", cmd)
        self.assertIn(f"--user-data-dir={buyer_dir}", cmd)

    def test_running_system_chrome_with_unrelated_load_extension_is_not_auto_loaded(self) -> None:
        manager = browser.ManagedBrowserManager(role="buyer")
        alimama_root = self.root / "alimama"
        _create_unpacked_extension(alimama_root)
        buyer_dir = browser.get_profile_dir(self.db, role="buyer")
        fake = FakeCftRuntime()
        system_chrome_cmd = (
            "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome "
            f"--user-data-dir={buyer_dir} --load-extension=/tmp/other --no-first-run"
        )
        detected = [{
            "id": "chrome",
            "name": "Google Chrome",
            "path": "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
        }]
        with (
            mock.patch.object(browser, "cft_runtime", fake),
            mock.patch.object(browser, "ALIMAMA_ROOT", alimama_root),
            mock.patch.object(browser, "SYCM_ROOT", self.root / "sycm-cli"),
            mock.patch.object(browser, "detect_installed_browsers", return_value=detected),
            mock.patch.object(browser, "_posix_find_profile_pids", return_value=[43210]),
            mock.patch.object(browser, "_win_find_profile_pids", return_value=[]),
            mock.patch.object(browser, "_is_pid_alive", return_value=True),
            mock.patch.object(browser, "_pid_command_lines", return_value=[system_chrome_cmd]),
        ):
            status = manager.get_status(self.db)
        self.assertEqual(status["resolved_browser"], "cft")
        self.assertTrue(status["running"])
        self.assertFalse(status["extension_auto_loaded"])
        self.assertFalse(status["extension_installed"])

    def test_start_restarts_system_chrome_with_unrelated_load_extension(self) -> None:
        manager = browser.ManagedBrowserManager(role="buyer")
        alimama_root = self.root / "alimama"
        ext_dir = _create_unpacked_extension(alimama_root)
        buyer_dir = browser.get_profile_dir(self.db, role="buyer")
        fake = FakeCftRuntime()
        system_chrome_cmd = (
            "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome "
            f"--user-data-dir={buyer_dir} --load-extension=/tmp/other --no-first-run"
        )
        detected = [{
            "id": "chrome",
            "name": "Google Chrome",
            "path": "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
        }]
        order: list[str] = []
        alive = {"running": True}

        def fake_scan(_profile_dir):
            return [43210] if alive["running"] else []

        def fake_stop(*_args, **_kwargs):
            order.append("stop")
            alive["running"] = False
            return {"ok": True}

        def fake_spawn(cmd, *, visible):
            order.append("spawn")
            return _fake_proc(54321)

        with (
            mock.patch.object(browser, "cft_runtime", fake),
            mock.patch.object(browser, "ALIMAMA_ROOT", alimama_root),
            mock.patch.object(browser, "SYCM_ROOT", self.root / "sycm-cli"),
            mock.patch.object(browser, "detect_installed_browsers", return_value=detected),
            mock.patch.object(browser, "_posix_find_profile_pids", side_effect=fake_scan),
            mock.patch.object(browser, "_win_find_profile_pids", return_value=[]),
            mock.patch.object(browser, "_is_pid_alive", return_value=True),
            mock.patch.object(browser, "_pid_command_lines", return_value=[system_chrome_cmd]),
            mock.patch.object(manager, "stop", side_effect=fake_stop) as mock_stop,
            mock.patch.object(manager, "_spawn_process", side_effect=fake_spawn) as mock_spawn,
            mock.patch.object(browser.time, "sleep"),
        ):
            res = manager.start(self.db, visible=False)
        self.assertTrue(res["ok"])
        mock_stop.assert_called_once_with(self.db, reason="cft_switch")
        self.assertEqual(order, ["stop", "spawn"])
        cmd = mock_spawn.call_args.args[0]
        self.assertEqual(cmd[0], fake.binary_path)
        self.assertIn(f"--load-extension={ext_dir}", cmd)
        self.assertIn(f"--user-data-dir={buyer_dir}", cmd)

    def test_buyer_background_start_and_restart_disable_restore_last_session(self) -> None:
        manager = browser.ManagedBrowserManager(role="buyer")
        buyer_dir = browser.get_profile_dir(self.db, role="buyer")
        browser.save_browser_config(
            self.db, {"enabled": True, "browser": "chrome", "idle_release": False}, role="buyer"
        )
        proc1, proc2, proc3 = _fake_proc(121212), _fake_proc(343434), _fake_proc(565656)
        with (
            mock.patch.object(browser, "resolve_browser_binary", return_value=("chrome", "/fake/chrome")),
            mock.patch.object(manager, "_spawn_process", side_effect=[proc1, proc2, proc3]) as mock_spawn,
            mock.patch.object(browser, "_is_pid_alive", return_value=True),
            mock.patch.object(browser, "_posix_find_profile_pids", return_value=[]),
            mock.patch.object(browser, "_win_find_profile_pids", return_value=[]),
            mock.patch.object(browser.time, "sleep"),
            mock.patch.object(browser, "prepare_dedicated_profile") as mock_prepare,
        ):
            first = manager.start(self.db, visible=False)
            self.assertTrue(first["ok"])
            cmd1 = mock_spawn.call_args_list[0].args[0]
            self.assertNotIn("--restore-last-session", cmd1)
            self.assertIn(TAOBAO_URL, cmd1)
            if browser.os.name != "nt":
                self.assertIn("--headless=new", cmd1)

            # 可见窗口 -> 无头后台重启（例如 hide 触发的重启）同样不恢复历史标签
            with mock.patch.object(manager, "stop", return_value={"ok": True}) as mock_stop:
                second = manager.start(self.db, visible=True)
                self.assertTrue(second["ok"])
                mock_stop.assert_called_once_with(self.db, reason="mode_switch")
                third = manager.start(self.db, visible=False)
                self.assertTrue(third["ok"])
            self.assertEqual(mock_stop.call_count, 2)
            for call in mock_spawn.call_args_list:
                cmd = call.args[0]
                self.assertNotIn("--restore-last-session", cmd)
                self.assertIn(TAOBAO_URL, cmd)
            self.assertTrue(mock_prepare.call_count >= 2)
            for call in mock_prepare.call_args_list:
                self.assertIs(call.kwargs["restore_session"], False)
        self.assertEqual(mock_prepare.call_args.kwargs["restore_session"], False)

    # ---- 4. buyer + cft 无需预装 Secure Preferences 扩展即可静默唤醒 ----

    def test_buyer_cft_ensure_ready_skips_preinstalled_extension_check(self) -> None:
        manager = browser.ManagedBrowserManager(role="buyer")
        buyer_dir = browser.get_profile_dir(self.db, role="buyer")
        browser.save_browser_config(
            self.db,
            {"enabled": True, "idle_release": True, "idle_minutes": 5},
            role="buyer",
        )
        alimama_root = self.root / "alimama"
        ext_dir = _create_unpacked_extension(alimama_root)
        self.assertFalse((buyer_dir / "Default" / "Secure Preferences").exists())

        fake_proc = _fake_proc(616161)
        with (
            mock.patch.object(browser, "cft_runtime", FakeCftRuntime()),
            mock.patch.object(browser, "ALIMAMA_ROOT", alimama_root),
            mock.patch.object(browser, "SYCM_ROOT", self.root / "sycm-cli"),
            mock.patch.object(manager, "_spawn_process", return_value=fake_proc) as mock_spawn,
            mock.patch.object(browser, "_is_pid_alive", return_value=True),
            mock.patch.object(browser, "_posix_find_profile_pids", return_value=[]),
            mock.patch.object(browser, "_win_find_profile_pids", return_value=[]),
            mock.patch.object(browser.time, "sleep"),
        ):
            res = manager.ensure_ready_for_collection(self.db)
        self.assertTrue(res["managed"])
        self.assertTrue(res["ready"])
        self.assertTrue(res["woke_up"])
        self.assertEqual(res["pid"], 616161)
        self.assertEqual(mock_spawn.call_count, 1)
        cmd = mock_spawn.call_args.args[0]
        self.assertIn(f"--user-data-dir={buyer_dir}", cmd)
        self.assertIn(f"--load-extension={ext_dir}", cmd)
        self.assertIn(f"--disable-extensions-except={ext_dir}", cmd)

    def test_buyer_cft_without_unpacked_extension_still_blocks_wake(self) -> None:
        manager = browser.ManagedBrowserManager(role="buyer")
        browser.save_browser_config(self.db, {"enabled": True}, role="buyer")
        with (
            mock.patch.object(browser, "cft_runtime", FakeCftRuntime()),
            mock.patch.object(browser, "ALIMAMA_ROOT", self.root / "alimama-missing"),
            mock.patch.object(browser, "SYCM_ROOT", self.root / "sycm-missing"),
            mock.patch.object(manager, "_spawn_process") as mock_spawn,
            mock.patch.object(browser, "_posix_find_profile_pids", return_value=[]),
            mock.patch.object(browser, "_win_find_profile_pids", return_value=[]),
        ):
            res = manager.ensure_ready_for_collection(self.db)
        self.assertTrue(res["managed"])
        self.assertFalse(res["ready"])
        self.assertIn("尚未加载取数桥插件", res["error"])
        self.assertIn("extension/unpacked", res["error"])
        mock_spawn.assert_not_called()

    # ---- 5. get_status 返回 cft 与 extension_auto_loaded=True ----

    def test_get_status_reports_cft_and_auto_loaded_extension(self) -> None:
        manager = browser.ManagedBrowserManager(role="buyer")
        alimama_root = self.root / "alimama"
        _create_unpacked_extension(alimama_root)
        fake = FakeCftRuntime(
            install_state={
                "installing": True,
                "stage": "downloading",
                "percent": 42,
                "downloaded_mb": 12.5,
                "total_mb": 100.0,
                "error": "",
            }
        )
        with (
            mock.patch.object(browser, "cft_runtime", fake),
            mock.patch.object(browser, "ALIMAMA_ROOT", alimama_root),
            mock.patch.object(browser, "SYCM_ROOT", self.root / "sycm-cli"),
            mock.patch.object(
                browser,
                "detect_installed_browsers",
                return_value=[{
                    "id": "cft",
                    "name": "Chrome for Testing（内置自动加载插件）",
                    "path": fake.binary_path,
                    "version": fake.version,
                }],
            ),
            mock.patch.object(browser, "_posix_find_profile_pids", return_value=[]),
            mock.patch.object(browser, "_win_find_profile_pids", return_value=[]),
        ):
            status = manager.get_status(self.db)
        self.assertEqual(status["resolved_browser"], "cft")
        self.assertEqual(status["resolved_binary"], fake.binary_path)
        self.assertTrue(status["extension_auto_loaded"])
        self.assertTrue(status["extension_installed"])
        self.assertTrue(status["extension_enabled"])
        self.assertEqual(status["cft"]["installed"], True)
        self.assertEqual(status["cft"]["version"], fake.version)
        self.assertEqual(status["cft"]["binary_path"], fake.binary_path)
        self.assertTrue(status["cft"]["installing"])
        self.assertEqual(status["cft"]["stage"], "downloading")
        self.assertEqual(status["cft"]["percent"], 42)
        self.assertEqual(status["cft"]["downloaded_mb"], 12.5)
        self.assertEqual(status["cft"]["total_mb"], 100.0)

    def test_get_status_includes_cft_install_state_even_when_not_installed(self) -> None:
        manager = browser.ManagedBrowserManager(role="buyer")
        fake = FakeCftRuntime(
            installed=False,
            binary_path="",
            version="",
            install_state={
                "installing": True,
                "stage": "downloading",
                "percent": 18,
                "downloaded_mb": 27.0,
                "total_mb": 150.0,
                "error": "",
            },
        )
        with (
            mock.patch.object(browser, "cft_runtime", fake),
            mock.patch.object(browser, "ALIMAMA_ROOT", self.root / "alimama-missing"),
            mock.patch.object(browser, "SYCM_ROOT", self.root / "sycm-missing"),
            mock.patch.object(browser, "detect_installed_browsers", return_value=[]),
            mock.patch.object(browser, "_posix_find_profile_pids", return_value=[]),
            mock.patch.object(browser, "_win_find_profile_pids", return_value=[]),
        ):
            status = manager.get_status(self.db)
        self.assertIn("cft", status)
        self.assertFalse(status["cft"]["installed"])
        self.assertTrue(status["cft"]["installing"])
        self.assertEqual(status["cft"]["percent"], 18)
        self.assertFalse(status["extension_auto_loaded"])
        self.assertFalse(status["extension_installed"])


class TestBrowserCftServerAction(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.db = self.root / "miao.sqlite3"
        with sqlite3.connect(self.db) as conn:
            ensure_miao_schema(conn)
        self.httpd = ThreadingHTTPServer(
            ("127.0.0.1", 0), server.make_handler(self.db, repo_root=self.root),
        )
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()
        self.port = self.httpd.server_address[1]

    def tearDown(self) -> None:
        self.httpd.shutdown()
        self.httpd.server_close()
        self.thread.join(5)
        self._tmp.cleanup()

    def _post(self, body: dict) -> tuple[int, dict]:
        return self._post_with_headers(body, None)

    def _post_with_headers(self, body: dict, extra_headers: dict | None) -> tuple[int, dict]:
        conn = HTTPConnection("127.0.0.1", self.port, timeout=5)
        try:
            headers = {"Content-Type": "application/json"}
            if extra_headers:
                headers.update(extra_headers)
            conn.request(
                "POST",
                "/api/browser/action",
                body=json.dumps(body).encode("utf-8"),
                headers=headers,
            )
            resp = conn.getresponse()
            raw = resp.read().decode("utf-8")
            return resp.status, json.loads(raw) if raw else {}
        finally:
            conn.close()

    # ---- 6. install_cft 动作调用 start_install_async 并返回状态 ----

    def test_install_cft_action_starts_async_download_outside_collection_lock(self) -> None:
        fake = FakeCftRuntime(
            install_result={
                "ok": True,
                "installing": True,
                "stage": "starting",
                "percent": 0,
                "downloaded_mb": 0.0,
                "total_mb": 150.0,
                "error": "",
            }
        )
        with (
            mock.patch.object(server, "cft_runtime", fake),
            mock.patch.object(browser, "cft_runtime", fake),
            mock.patch.object(browser, "ALIMAMA_ROOT", self.root / "alimama-missing"),
            mock.patch.object(browser, "SYCM_ROOT", self.root / "sycm-missing"),
            mock.patch.object(browser, "_posix_find_profile_pids", return_value=[]),
            mock.patch.object(browser, "_win_find_profile_pids", return_value=[]),
            mock.patch.object(
                server, "collection_lock", side_effect=AssertionError("install_cft must not hold collection_lock")
            ) as mock_lock,
        ):
            status, payload = self._post({"role": "buyer", "action": "install_cft"})

        self.assertEqual(status, 200)
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["cft"], fake.install_result)
        self.assertEqual(payload["status"]["role"], "buyer")
        self.assertIn("cft", payload["status"])
        self.assertEqual(fake.start_calls, [self.db])
        mock_lock.assert_not_called()

    def test_install_cft_rejects_invalid_role_without_starting_download(self) -> None:
        fake = FakeCftRuntime()
        with (
            mock.patch.object(server, "cft_runtime", fake),
            mock.patch.object(browser, "cft_runtime", fake),
        ):
            status, payload = self._post({"role": "admin", "action": "install_cft"})
        self.assertEqual(status, 400)
        self.assertIn("error", payload)
        self.assertEqual(fake.start_calls, [])

    def test_install_cft_rejects_cross_origin_write(self) -> None:
        fake = FakeCftRuntime()
        with (
            mock.patch.object(server, "cft_runtime", fake),
            mock.patch.object(browser, "cft_runtime", fake),
        ):
            status, payload = self._post_with_headers(
                {"role": "buyer", "action": "install_cft"},
                {"Origin": "https://evil.example", "Sec-Fetch-Site": "cross-site"},
            )
        self.assertEqual(status, 403)
        self.assertIn("error", payload)
        self.assertEqual(fake.start_calls, [])

        # 同源请求仍可正常触发安装
        with (
            mock.patch.object(server, "cft_runtime", fake),
            mock.patch.object(browser, "cft_runtime", fake),
        ):
            status_ok, payload_ok = self._post_with_headers(
                {"role": "buyer", "action": "install_cft"},
                {
                    "Origin": f"http://127.0.0.1:{self.port}",
                    "Sec-Fetch-Site": "same-origin",
                },
            )
        self.assertEqual(status_ok, 200)
        self.assertTrue(payload_ok["ok"])
        self.assertEqual(fake.start_calls, [self.db])

    def test_install_cft_immediate_failure_returns_ok_false_with_error(self) -> None:
        failure_results = [
            {
                "ok": False,
                "installed": False,
                "installing": False,
                "stage": "error",
                "percent": 0,
                "downloaded_mb": 0.0,
                "total_mb": 0.0,
                "error": "磁盘空间不足",
            },
            {
                "status": "error",
                "installing": False,
                "error": "无法连接下载源",
            },
        ]
        for install_result in failure_results:
            with self.subTest(install_result=install_result):
                fake = FakeCftRuntime(install_result=install_result)
                with (
                    mock.patch.object(server, "cft_runtime", fake),
                    mock.patch.object(browser, "cft_runtime", fake),
                    mock.patch.object(browser, "ALIMAMA_ROOT", self.root / "alimama-missing"),
                    mock.patch.object(browser, "SYCM_ROOT", self.root / "sycm-missing"),
                    mock.patch.object(browser, "_posix_find_profile_pids", return_value=[]),
                    mock.patch.object(browser, "_win_find_profile_pids", return_value=[]),
                ):
                    status, payload = self._post({"role": "buyer", "action": "install_cft"})
                self.assertEqual(status, 400)
                self.assertFalse(payload["ok"])
                self.assertIn(install_result["error"], payload["error"])
                self.assertIn("error", payload["cft"])
                self.assertEqual(payload["status"]["role"], "buyer")

    def test_install_cft_exception_returns_ok_false_with_error(self) -> None:
        class ExplodingCftRuntime(FakeCftRuntime):
            def start_install_async(self, db_path: Path) -> dict:
                raise RuntimeError("启动安装线程失败")

        fake = ExplodingCftRuntime()
        with (
            mock.patch.object(server, "cft_runtime", fake),
            mock.patch.object(browser, "cft_runtime", fake),
            mock.patch.object(browser, "ALIMAMA_ROOT", self.root / "alimama-missing"),
            mock.patch.object(browser, "SYCM_ROOT", self.root / "sycm-missing"),
            mock.patch.object(browser, "_posix_find_profile_pids", return_value=[]),
            mock.patch.object(browser, "_win_find_profile_pids", return_value=[]),
        ):
            status, payload = self._post({"role": "buyer", "action": "install_cft"})
        self.assertEqual(status, 400)
        self.assertFalse(payload["ok"])
        self.assertIn("启动安装线程失败", payload["error"])
        self.assertIn("启动安装线程失败", payload["cft"]["error"])
        self.assertEqual(payload["status"]["role"], "buyer")

    def test_browser_action_rejects_oversized_json_body(self) -> None:
        fake = FakeCftRuntime()
        # 前 128KiB 本身是合法 JSON，旧实现会静默截断后继续执行 install_cft。
        raw = json.dumps({"role": "buyer", "action": "install_cft"}).encode("utf-8")
        raw += b" " * (128 * 1024)
        self.assertGreater(len(raw), 128 * 1024)
        with (
            mock.patch.object(server, "cft_runtime", fake),
            mock.patch.object(browser, "cft_runtime", fake),
        ):
            conn = HTTPConnection("127.0.0.1", self.port, timeout=5)
            try:
                conn.request(
                    "POST",
                    "/api/browser/action",
                    body=raw,
                    headers={"Content-Type": "application/json"},
                )
                resp = conn.getresponse()
                status = resp.status
                payload = json.loads(resp.read().decode("utf-8"))
            finally:
                conn.close()
        self.assertIn(status, (400, 413))
        self.assertIn("error", payload)
        self.assertIn("code", payload)
        self.assertEqual(fake.start_calls, [])


if __name__ == "__main__":
    unittest.main()
