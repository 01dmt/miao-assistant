"""Unit tests for the isolated buyer managed browser (miao/browser.py, role="buyer")."""
from __future__ import annotations

import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest import mock

from miao import browser
from miao.schema import ensure_miao_schema

EXT_ID = "gifdenhgccikkfbodclkdbohicghfhco"
BUYER_LOGIN_URL = "https://www.taobao.com/"


def _install_extension(root: Path, profile_dir: Path, *, version: str = "0.10.9") -> None:
    ext_dir = root / "alimama" / "extension" / "unpacked"
    ext_dir.mkdir(parents=True, exist_ok=True)
    (ext_dir / "manifest.json").write_text(json.dumps({"version": version}), encoding="utf-8")
    default_dir = profile_dir / "Default"
    default_dir.mkdir(parents=True, exist_ok=True)
    (default_dir / "Secure Preferences").write_text(
        json.dumps(
            {
                "extensions": {
                    "settings": {
                        EXT_ID: {"path": str(ext_dir), "state": 1},
                    }
                }
            }
        ),
        encoding="utf-8",
    )


def _write_instance_id(profile_dir: Path, instance_id: str) -> None:
    ldb_dir = profile_dir / "Default" / "Local Extension Settings" / EXT_ID
    ldb_dir.mkdir(parents=True, exist_ok=True)
    (ldb_dir / "000003.log").write_bytes(
        b'\x01\x0ainstanceId\x0a"' + instance_id.encode("ascii") + b'"\x00'
    )


def _fake_proc(pid: int) -> mock.MagicMock:
    proc = mock.MagicMock()
    proc.pid = pid
    proc.poll.return_value = None
    return proc


class TestBuyerManagedBrowser(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.db = self.root / "miao.sqlite3"
        with sqlite3.connect(self.db) as conn:
            ensure_miao_schema(conn)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    # ---- 1. 角色 / 配置 / 目录 / 单例隔离 ----

    def test_role_profile_config_and_manager_isolation(self) -> None:
        self.assertEqual(browser.BROWSER_ROLES, ("shop", "buyer"))
        self.assertEqual(browser.SETTINGS_KEY, "managed_browser_config")
        self.assertEqual(browser.BUYER_SETTINGS_KEY, "managed_buyer_browser_config")

        shop_dir = browser.get_profile_dir(self.db)
        buyer_dir = browser.get_profile_dir(self.db, role="buyer")
        self.assertEqual(shop_dir, (self.root / "browser-profile").resolve())
        self.assertEqual(buyer_dir, (self.root / "browser_profile_buyer").resolve())
        self.assertNotEqual(shop_dir, buyer_dir)

        shop_default = browser.get_browser_config(self.db)
        buyer_default = browser.get_browser_config(self.db, role="buyer")
        self.assertFalse(shop_default["enabled"])
        self.assertEqual(shop_default["browser"], "auto")
        self.assertFalse(shop_default["idle_release"])
        self.assertEqual(shop_default["idle_minutes"], 10)
        self.assertFalse(buyer_default["enabled"])
        self.assertTrue(buyer_default["idle_release"])
        self.assertEqual(buyer_default["idle_minutes"], 10)
        expected_buyer_browser = "auto" if browser._platform_name() == "windows" else "chrome"
        self.assertEqual(buyer_default["browser"], expected_buyer_browser)

        saved_buyer = browser.save_browser_config(
            self.db,
            {
                "enabled": True,
                "browser": "edge",
                "idle_release": False,
                "idle_minutes": 20,
                "bind_instance": "A1B2C3D4",
            },
            role="buyer",
        )
        self.assertTrue(saved_buyer["enabled"])
        self.assertEqual(saved_buyer["browser"], "edge")
        self.assertFalse(saved_buyer["idle_release"])
        self.assertEqual(saved_buyer["idle_minutes"], 20)
        self.assertEqual(saved_buyer["bind_instance"], "a1b2c3d4")
        self.assertEqual(browser.get_browser_config(self.db, role="buyer"), saved_buyer)

        # 保存买家配置绝不污染店铺配置
        shop_after_buyer = browser.get_browser_config(self.db)
        self.assertFalse(shop_after_buyer["enabled"])
        self.assertEqual(shop_after_buyer["browser"], "auto")
        self.assertEqual(shop_after_buyer["bind_instance"], "")

        # 保存店铺配置绝不污染买家配置
        browser.save_browser_config(
            self.db,
            {"enabled": False, "browser": "chrome", "idle_release": True, "idle_minutes": 5, "bind_instance": "deadbeef"},
        )
        buyer_after_shop = browser.get_browser_config(self.db, role="buyer")
        self.assertTrue(buyer_after_shop["enabled"])
        self.assertEqual(buyer_after_shop["browser"], "edge")
        self.assertFalse(buyer_after_shop["idle_release"])
        self.assertEqual(buyer_after_shop["idle_minutes"], 20)
        self.assertEqual(buyer_after_shop["bind_instance"], "a1b2c3d4")

        with sqlite3.connect(self.db) as conn:
            rows = dict(
                conn.execute(
                    "SELECT key, value_json FROM miao_settings WHERE key IN (?, ?)",
                    (browser.SETTINGS_KEY, browser.BUYER_SETTINGS_KEY),
                ).fetchall()
            )
        self.assertIn(browser.SETTINGS_KEY, rows)
        self.assertIn(browser.BUYER_SETTINGS_KEY, rows)
        self.assertEqual(json.loads(rows[browser.SETTINGS_KEY])["browser"], "chrome")
        self.assertEqual(json.loads(rows[browser.BUYER_SETTINGS_KEY])["browser"], "edge")

        # 单例隔离
        shop_mgr = browser.get_manager()
        self.assertIs(shop_mgr, browser.get_manager("shop"))
        buyer_mgr = browser.get_manager("buyer")
        self.assertIs(buyer_mgr, browser.get_buyer_manager())
        self.assertIsNot(shop_mgr, buyer_mgr)
        self.assertEqual(shop_mgr.role, "shop")
        self.assertEqual(buyer_mgr.role, "buyer")
        self.assertEqual(browser.ManagedBrowserManager().role, "shop")
        self.assertEqual(browser.ManagedBrowserManager(role="buyer").role, "buyer")

        with self.assertRaises(ValueError):
            browser.get_profile_dir(self.db, role="admin")
        with self.assertRaises(ValueError):
            browser.get_browser_config(self.db, role="admin")
        with self.assertRaises(ValueError):
            browser.get_manager("admin")

        # 买家浏览器在 macOS/Linux/Windows 只要检测到 Chrome 或 Edge 即为 supported=True
        detected = [{"id": "chrome", "name": "Google Chrome", "path": "/fake/chrome"}]
        with mock.patch.object(browser, "detect_installed_browsers", return_value=detected):
            buyer_status = buyer_mgr.get_status(self.db)
            shop_status = shop_mgr.get_status(self.db)
        self.assertEqual(buyer_status["role"], "buyer")
        self.assertEqual(buyer_status["profile_dir"], str(buyer_dir))
        self.assertEqual(buyer_status["config"], browser.get_browser_config(self.db, role="buyer"))
        self.assertTrue(buyer_status["supported"])
        self.assertEqual(shop_status["role"], "shop")
        self.assertEqual(shop_status["supported"], browser.is_supported("shop", db_path=self.db))

        # 买家默认优先 Chrome，但仅安装 Edge 时回退 Edge，仍视为 supported
        edge_only = [{"id": "edge", "name": "Microsoft Edge", "path": "/fake/edge"}]
        with mock.patch.object(browser, "detect_installed_browsers", return_value=edge_only):
            buyer_edge = buyer_mgr.get_status(self.db)
        self.assertEqual(buyer_edge["resolved_browser"], "edge")
        self.assertEqual(buyer_edge["resolved_binary"], "/fake/edge")
        self.assertTrue(buyer_edge["supported"])

    # ---- 2. 跨平台启动参数 ----

    def test_build_launch_args_buyer_headless_on_posix_and_unchanged_on_windows(self) -> None:
        buyer_dir = browser.get_profile_dir(self.db, role="buyer")

        if browser.os.name != "nt":
            hidden = browser.build_launch_args(
                "/fake/chrome", buyer_dir, browser_id="chrome", visible=False, role="buyer"
            )
            self.assertIn(f"--user-data-dir={buyer_dir}", hidden)
            self.assertIn("--headless=new", hidden)
            self.assertIn("--disable-gpu", hidden)
            self.assertNotIn("--load-extension", " ".join(hidden))
            self.assertFalse(any(a.startswith("--window-position=") for a in hidden))

            visible = browser.build_launch_args(
                "/fake/chrome", buyer_dir, browser_id="chrome", visible=True, role="buyer"
            )
            self.assertNotIn("--headless=new", visible)
            self.assertNotIn("--disable-gpu", visible)

            # 未显式传入 role 时，买家专用 Profile 目录同样启用无头模式
            inferred = browser.build_launch_args(
                "/fake/chrome", buyer_dir, browser_id="chrome", visible=False
            )
            self.assertIn("--headless=new", inferred)
            self.assertIn("--disable-gpu", inferred)
            cft = browser.build_launch_args(
                "/fake/chrome", buyer_dir, browser_id="cft", visible=False, role="buyer"
            )
            for launch in (hidden, inferred, cft):
                self.assertTrue(any(a.startswith("--user-agent=") for a in launch))
                self.assertIn("--disable-blink-features=AutomationControlled", launch)
            self.assertFalse(any(a.startswith("--user-agent=") for a in visible))
            self.assertNotIn("--disable-blink-features=AutomationControlled", visible)

            # 与商家账号的 CfT 无头浏览器使用完全相同的特殊参数。
            shop_cft = browser.build_launch_args(
                "/fake/chrome",
                browser.get_profile_dir(self.db),
                browser_id="cft",
                visible=False,
                role="shop",
            )
            special_args = lambda args: [
                arg for arg in args
                if arg.startswith("--user-agent=") or "AutomationControlled" in arg
            ]
            self.assertEqual(special_args(hidden), special_args(shop_cft))

            # 店铺角色保持既有行为（不启用 headless），确保 tests/test_browser.py 向后兼容
            shop_hidden = browser.build_launch_args(
                "/fake/edge", browser.get_profile_dir(self.db), browser_id="edge", visible=False
            )
            self.assertNotIn("--headless=new", shop_hidden)
            self.assertIn(
                f"--window-position={browser.CLOAK_POS},{browser.CLOAK_POS}", shop_hidden
            )

        win_os = mock.Mock(wraps=browser.os)
        win_os.name = "nt"
        with mock.patch.object(browser, "os", win_os):
            win_hidden = browser.build_launch_args(
                r"C:\Edge\msedge.exe", buyer_dir, browser_id="edge", visible=False, role="buyer"
            )
            self.assertNotIn("--headless=new", win_hidden)
            self.assertNotIn("--disable-gpu", win_hidden)
            self.assertIn(
                f"--window-position={browser.CLOAK_POS},{browser.CLOAK_POS}", win_hidden
            )
            self.assertIn("--no-service-autorun", win_hidden)

            win_visible = browser.build_launch_args(
                r"C:\Edge\msedge.exe", buyer_dir, browser_id="edge", visible=True, role="buyer"
            )
            self.assertNotIn("--headless=new", win_visible)
            self.assertFalse(any(a.startswith("--window-position=") for a in win_visible))

        with self.assertRaises(ValueError):
            browser.build_launch_args("/fake/chrome", buyer_dir, role="admin")

    # ---- 3. 买家登录窗只打开淘宝 ----

    def test_buyer_open_setup_or_login_only_opens_taobao(self) -> None:
        buyer_dir = browser.get_profile_dir(self.db, role="buyer")
        _install_extension(self.root, buyer_dir)
        manager = browser.ManagedBrowserManager(role="buyer")

        with (
            mock.patch.object(browser, "resolve_browser_binary", return_value=("chrome", "/fake/chrome")),
            mock.patch.object(manager, "start", return_value={"ok": True}) as mock_start,
        ):
            manager.open_setup_or_login(self.db)
            args, kwargs = mock_start.call_args
            urls = kwargs["urls"]
            self.assertTrue(kwargs["visible"])
            self.assertIs(kwargs.get("restore_session"), False)
            self.assertEqual(urls, [BUYER_LOGIN_URL])
            self.assertFalse(any("alimama.com" in u or "sycm.taobao.com" in u for u in urls))

            manager.open_setup_or_login(self.db, force_setup=True)
            self.assertIs(mock_start.call_args.kwargs.get("restore_session"), False)
            urls_forced = mock_start.call_args.kwargs["urls"]
            self.assertIn("chrome://extensions", urls_forced)
            self.assertIn(BUYER_LOGIN_URL, urls_forced)
            self.assertFalse(any("alimama.com" in u or "sycm.taobao.com" in u for u in urls_forced))

        shop_manager = browser.ManagedBrowserManager(role="shop")
        with (
            mock.patch.object(browser, "resolve_browser_binary", return_value=("edge", "/fake/edge")),
            mock.patch.object(shop_manager, "start", return_value={"ok": True}) as mock_shop_start,
        ):
            shop_manager.open_setup_or_login(self.db)
            shop_urls = mock_shop_start.call_args.kwargs["urls"]
            self.assertIn("https://one.alimama.com/index.html", shop_urls)
            self.assertIn("https://sycm.taobao.com/", shop_urls)
            self.assertNotIn(BUYER_LOGIN_URL, shop_urls)
            self.assertNotIn("restore_session", mock_shop_start.call_args.kwargs)

    # ---- 4. 买家按需唤醒 / 插件缺失 / 实例冲突 ----

    def test_buyer_ensure_ready_disabled_missing_extension_and_silent_wake(self) -> None:
        manager = browser.ManagedBrowserManager(role="buyer")
        buyer_dir = browser.get_profile_dir(self.db, role="buyer")

        # 买家未启用：即使店铺启用也不受影响
        browser.save_browser_config(self.db, {"enabled": True})
        self.assertEqual(
            manager.ensure_ready_for_collection(self.db), {"managed": False, "ready": True}
        )

        browser.save_browser_config(
            self.db, {"enabled": True, "idle_release": True, "idle_minutes": 5}, role="buyer"
        )
        # 插件未安装：不启动浏览器，返回清晰错误
        with mock.patch.object(manager, "_spawn_process") as mock_spawn_missing:
            res_missing = manager.ensure_ready_for_collection(self.db)
        self.assertTrue(res_missing["managed"])
        self.assertFalse(res_missing["ready"])
        self.assertIn("尚未加载取数桥插件", res_missing["error"])
        mock_spawn_missing.assert_not_called()

        _install_extension(self.root, buyer_dir)
        _write_instance_id(buyer_dir, "aaaabbbb")
        shop_dir = browser.get_profile_dir(self.db, role="shop")
        _write_instance_id(shop_dir, "deadbeef")

        fake_proc = _fake_proc(515151)
        with (
            mock.patch.object(browser, "resolve_browser_binary", return_value=("chrome", "/fake/chrome")),
            mock.patch.object(manager, "_spawn_process", return_value=fake_proc) as mock_spawn,
            mock.patch.object(browser, "_is_pid_alive", return_value=True),
            mock.patch.object(browser, "_posix_find_profile_pids", return_value=[]),
            mock.patch.object(browser.time, "sleep") as mock_sleep,
        ):
            wake = manager.ensure_ready_for_collection(self.db)
            self.assertTrue(wake["ready"])
            self.assertTrue(wake["woke_up"])
            self.assertEqual(wake["pid"], 515151)
            self.assertEqual(mock_spawn.call_count, 1)
            cmd = mock_spawn.call_args.args[0]
            self.assertIn(f"--user-data-dir={buyer_dir}", cmd)
            self.assertFalse(mock_spawn.call_args.kwargs["visible"])
            if browser.os.name != "nt":
                self.assertIn("--headless=new", cmd)
                self.assertIn("--disable-gpu", cmd)
            self.assertTrue(mock_sleep.called)

            buyer_cfg = browser.get_browser_config(self.db, role="buyer")
            self.assertEqual(buyer_cfg["bind_instance"], "aaaabbbb")
            shop_cfg = browser.get_browser_config(self.db)
            self.assertEqual(shop_cfg["bind_instance"], "")

            # 第二次调用：已在运行，不重复启动
            wake2 = manager.ensure_ready_for_collection(self.db)
            self.assertTrue(wake2["ready"])
            self.assertFalse(wake2["woke_up"])
            self.assertEqual(mock_spawn.call_count, 1)

    def test_buyer_ensure_ready_rejects_instance_conflict_with_shop(self) -> None:
        manager = browser.ManagedBrowserManager(role="buyer")
        buyer_dir = browser.get_profile_dir(self.db, role="buyer")
        shop_dir = browser.get_profile_dir(self.db, role="shop")
        _install_extension(self.root, buyer_dir)
        _write_instance_id(buyer_dir, "deadbeef")
        _write_instance_id(shop_dir, "deadbeef")
        browser.save_browser_config(self.db, {"enabled": True}, role="buyer")

        with mock.patch.object(manager, "_spawn_process") as mock_spawn:
            res = manager.ensure_ready_for_collection(self.db)
        self.assertTrue(res["managed"])
        self.assertFalse(res["ready"])
        self.assertIn("冲突", res["error"])
        mock_spawn.assert_not_called()

        # 直接持久化绑定同样拒绝，绝不写入买家配置
        bound = manager._maybe_persist_instance_binding(self.db, buyer_dir)
        self.assertEqual(bound, "")
        self.assertEqual(browser.get_browser_config(self.db, role="buyer")["bind_instance"], "")
        self.assertIn("冲突", manager._last_error)
        self.assertEqual(manager.get_effective_binding(self.db), "")

    def test_buyer_ensure_ready_stops_browser_if_post_start_instance_conflicts(self) -> None:
        manager = browser.ManagedBrowserManager(role="buyer")
        buyer_dir = browser.get_profile_dir(self.db, role="buyer")
        shop_dir = browser.get_profile_dir(self.db, role="shop")
        browser.save_browser_config(self.db, {"enabled": True}, role="buyer")

        calls = {"buyer": 0}

        def fake_detect(profile_dir: Path, *args, **kwargs) -> str:
            if Path(profile_dir) == buyer_dir:
                calls["buyer"] += 1
                # 启动前尚未读到实例编号，启动后才发现与店铺实例相同
                return "" if calls["buyer"] == 1 else "deadbeef"
            if Path(profile_dir) == shop_dir:
                return "deadbeef"
            return ""

        manager._proc = _fake_proc(717171)
        manager._tracked_profile = buyer_dir
        with (
            mock.patch.object(browser, "inspect_profile_extension", return_value={"installed": True, "enabled": True}),
            mock.patch.object(browser, "detect_profile_instance_id", side_effect=fake_detect),
            mock.patch.object(manager, "start", return_value={"ok": True, "pid": 717171}) as mock_start,
            mock.patch.object(manager, "_active_pids", side_effect=[[], [717171], [717171]]),
            mock.patch.object(manager, "stop", return_value={"ok": True}) as mock_stop,
            mock.patch.object(browser.time, "sleep"),
        ):
            res = manager.ensure_ready_for_collection(self.db)
        self.assertTrue(mock_start.called)
        self.assertFalse(res["ready"])
        self.assertIn("冲突", res["error"])
        mock_stop.assert_called_once_with(self.db, reason="instance_conflict")

    # ---- 5. 买家空闲释放 ----

    def test_buyer_maybe_idle_release(self) -> None:
        manager = browser.ManagedBrowserManager(role="buyer")
        buyer_dir = browser.get_profile_dir(self.db, role="buyer")
        alive_patch = mock.patch.object(browser, "_is_pid_alive", return_value=True)
        scan_patch = mock.patch.object(browser, "_posix_find_profile_pids", return_value=[])
        alive_patch.start()
        scan_patch.start()
        self.addCleanup(alive_patch.stop)
        self.addCleanup(scan_patch.stop)

        # 默认未启用 -> disabled
        self.assertEqual(manager.maybe_idle_release(self.db)["reason"], "disabled")

        browser.save_browser_config(
            self.db, {"enabled": True, "idle_release": False, "idle_minutes": 5}, role="buyer"
        )
        self.assertEqual(manager.maybe_idle_release(self.db)["reason"], "disabled")

        browser.save_browser_config(
            self.db, {"enabled": True, "idle_release": True, "idle_minutes": 5}, role="buyer"
        )

        manager._proc = _fake_proc(606060)
        manager._tracked_pid = 606060
        manager._tracked_profile = buyer_dir
        manager._visible = False
        manager.mark_activity()

        rel_busy = manager.maybe_idle_release(
            self.db, is_busy=True, now_mono=manager._last_activity + 9999
        )
        self.assertFalse(rel_busy["released"])
        self.assertEqual(rel_busy["reason"], "busy")
        manager.mark_activity()

        manager._visible = True
        rel_vis = manager.maybe_idle_release(
            self.db, is_busy=False, now_mono=manager._last_activity + 9999
        )
        self.assertFalse(rel_vis["released"])
        self.assertEqual(rel_vis["reason"], "window_visible")

        manager._visible = False
        rel_short = manager.maybe_idle_release(
            self.db, is_busy=False, now_mono=manager._last_activity + 60
        )
        self.assertFalse(rel_short["released"])
        self.assertEqual(rel_short["reason"], "below_threshold")

        with mock.patch.object(manager, "stop", return_value={"ok": True}) as mock_stop:
            rel_ok = manager.maybe_idle_release(
                self.db, is_busy=False, now_mono=manager._last_activity + 305
            )
            self.assertTrue(rel_ok["released"])
            self.assertEqual(rel_ok["reason"], "idle_release")
            mock_stop.assert_called_once_with(self.db, reason="idle_release")

    # ---- 6. 非 Windows：模式切换与隐藏 ----

    def test_non_windows_start_switches_between_headless_and_visible(self) -> None:
        if browser.os.name == "nt":
            self.skipTest("non-Windows mode switch test")
        manager = browser.ManagedBrowserManager(role="buyer")
        browser.save_browser_config(
            self.db, {"enabled": True, "browser": "chrome", "idle_release": True}, role="buyer"
        )
        proc1, proc2, proc3 = _fake_proc(111111), _fake_proc(222222), _fake_proc(333333)
        with (
            mock.patch.object(browser, "resolve_browser_binary", return_value=("chrome", "/fake/chrome")),
            mock.patch.object(manager, "_spawn_process", side_effect=[proc1, proc2, proc3]) as mock_spawn,
            mock.patch.object(browser, "_is_pid_alive", return_value=True),
            mock.patch.object(browser, "_posix_find_profile_pids", return_value=[]),
            mock.patch.object(browser.time, "sleep"),
        ):
            res1 = manager.start(self.db, visible=False)
            self.assertTrue(res1["ok"])
            self.assertFalse(res1["already_running"])
            cmd1 = mock_spawn.call_args_list[0].args[0]
            self.assertIn("--headless=new", cmd1)
            self.assertFalse(manager._visible)

            # 无头 -> 可见：先停旧进程再以可见模式重启
            with mock.patch.object(manager, "stop", return_value={"ok": True}) as mock_stop:
                res2 = manager.start(self.db, visible=True)
                mock_stop.assert_called_once_with(self.db, reason="mode_switch")
            self.assertTrue(res2["ok"])
            self.assertFalse(res2["already_running"])
            self.assertEqual(res2["pid"], 222222)
            self.assertEqual(mock_spawn.call_count, 2)
            cmd2 = mock_spawn.call_args_list[1].args[0]
            self.assertNotIn("--headless=new", cmd2)
            self.assertNotIn("--disable-gpu", cmd2)
            self.assertTrue(mock_spawn.call_args_list[1].kwargs["visible"])
            self.assertTrue(manager._visible)

            # 可见 -> 无头：同样先停旧进程
            with mock.patch.object(manager, "stop", return_value={"ok": True}) as mock_stop:
                res3 = manager.start(self.db, visible=False)
                mock_stop.assert_called_once_with(self.db, reason="mode_switch")
            self.assertTrue(res3["ok"])
            self.assertEqual(res3["pid"], 333333)
            self.assertEqual(mock_spawn.call_count, 3)
            cmd3 = mock_spawn.call_args_list[2].args[0]
            self.assertIn("--headless=new", cmd3)
            self.assertFalse(manager._visible)

            # 模式相同：直接复用，不重启
            with mock.patch.object(manager, "stop") as mock_stop_same:
                res4 = manager.start(self.db, visible=False)
                mock_stop_same.assert_not_called()
            self.assertTrue(res4["already_running"])
            self.assertEqual(mock_spawn.call_count, 3)

    def test_buyer_hide_visible_window_auto_binds_then_stops_or_restarts_headless(self) -> None:
        if browser.os.name == "nt":
            self.skipTest("non-Windows hide test")
        manager = browser.ManagedBrowserManager(role="buyer")
        buyer_dir = browser.get_profile_dir(self.db, role="buyer")
        alive_patch = mock.patch.object(browser, "_is_pid_alive", return_value=True)
        scan_patch = mock.patch.object(browser, "_posix_find_profile_pids", return_value=[])
        alive_patch.start()
        scan_patch.start()
        self.addCleanup(alive_patch.stop)
        self.addCleanup(scan_patch.stop)
        browser.save_browser_config(
            self.db, {"enabled": True, "idle_release": True, "idle_minutes": 10}, role="buyer"
        )

        # idle_release=True：auto_bind 后关闭可见窗口，进入按需唤醒休眠态，不重启
        manager._proc = _fake_proc(444444)
        manager._tracked_pid = 444444
        manager._tracked_profile = buyer_dir
        manager._visible = True
        order: list[str] = []
        with (
            mock.patch.object(
                manager,
                "_maybe_persist_instance_binding",
                side_effect=lambda *a, **k: order.append("bind") or "deadbeef",
            ) as mock_bind,
            mock.patch.object(
                manager, "stop", side_effect=lambda *a, **k: order.append("stop") or {"ok": True}
            ) as mock_stop,
            mock.patch.object(manager, "start") as mock_start,
            mock.patch.object(manager, "get_status", return_value={"role": "buyer"}),
        ):
            res = manager.hide(self.db, auto_bind=True)
        self.assertTrue(res["ok"])
        self.assertEqual(order, ["bind", "stop"])
        mock_bind.assert_called_once()
        mock_stop.assert_called_once_with(self.db, reason="hide")
        mock_start.assert_not_called()
        self.assertIn("按需唤醒", res["message"])
        self.assertFalse(manager._visible)

        # idle_release=False 且已启用：关闭可见窗口后以 visible=False 无头后台重启
        browser.save_browser_config(self.db, {"idle_release": False}, role="buyer")
        manager._proc = _fake_proc(555555)
        manager._tracked_pid = 555555
        manager._tracked_profile = buyer_dir
        manager._visible = True
        with (
            mock.patch.object(manager, "_maybe_persist_instance_binding", return_value="deadbeef"),
            mock.patch.object(manager, "stop", return_value={"ok": True}) as mock_stop2,
            mock.patch.object(manager, "start", return_value={"ok": True}) as mock_start2,
            mock.patch.object(manager, "get_status", return_value={"role": "buyer"}),
        ):
            res2 = manager.hide(self.db, auto_bind=True)
        self.assertTrue(res2["ok"])
        mock_stop2.assert_called_once_with(self.db, reason="hide")
        mock_start2.assert_called_once_with(self.db, visible=False)
        self.assertIn("无头后台", res2["message"])

        # 已是无头后台：保持进程运行，仅清理辅助标签并绑定实例
        manager._proc = _fake_proc(666666)
        manager._tracked_pid = 666666
        manager._tracked_profile = buyer_dir
        manager._visible = False
        with (
            mock.patch.object(manager, "_maybe_persist_instance_binding", return_value="deadbeef"),
            mock.patch.object(manager, "stop") as mock_stop3,
            mock.patch.object(manager, "_resolve_debug_port", return_value=19222),
            mock.patch.object(browser, "cleanup_heavy_tabs", return_value={"ok": True, "closed": 2}) as mock_clean,
            mock.patch.object(manager, "get_status", return_value={"role": "buyer"}),
        ):
            res3 = manager.hide(self.db, auto_bind=True)
        self.assertTrue(res3["ok"])
        mock_stop3.assert_not_called()
        mock_clean.assert_called_once_with(19222)
        self.assertEqual(res3["closed_tabs"], 2)
        self.assertIn("后台无头运行", res3["message"])

    # ---- 7. 审核修复：精确进程身份、隔离校验、共享卖家实例冲突、回收与绑定门禁 ----

    def test_profile_scan_requires_exact_user_data_dir_argument(self) -> None:
        buyer_dir = browser.get_profile_dir(self.db, role="buyer")
        shop_dir = browser.get_profile_dir(self.db, role="shop")
        if browser.os.name != "nt":
            lines = [
                f"  111 /Applications/Google Chrome.app/Contents/MacOS/Google Chrome --user-data-dir={buyer_dir} --no-first-run",
                f"  112 /Applications/Google Chrome.app/Contents/MacOS/Google Chrome --user-data-dir={buyer_dir}2 --no-first-run",
                f"  113 /Applications/Google Chrome.app/Contents/MacOS/Google Chrome --user-data-dir={buyer_dir}_extra --no-first-run",
                f"  114 /Applications/Google Chrome.app/Contents/MacOS/Google Chrome --user-data-dir={shop_dir} --no-first-run",
                f"  115 /Applications/Google Chrome.app/Contents/MacOS/Google Chrome --type=renderer --user-data-dir={buyer_dir}",
                f'  116 /Applications/Google Chrome.app/Contents/MacOS/Google Chrome "--user-data-dir={buyer_dir}" --no-first-run',
            ]
            with mock.patch.object(
                browser.subprocess, "run", return_value=mock.Mock(stdout="\n".join(lines) + "\n")
            ):
                self.assertEqual(browser._posix_find_profile_pids(buyer_dir), [111, 116])

        win_os = mock.Mock(wraps=browser.os)
        win_os.name = "nt"
        with mock.patch.object(browser, "os", win_os):
            target = Path(r"C:\data\browser_profile_buyer")
            exact = r'"C:\Chrome\chrome.exe" --user-data-dir="C:\data\browser_profile_buyer" --no-first-run'
            prefix = r'"C:\Chrome\chrome.exe" --user-data-dir="C:\data\browser_profile_buyer2" --no-first-run'
            shopish = r'"C:\Chrome\chrome.exe" --user-data-dir="C:\data\browser_profile" --no-first-run'
            unquoted = r"chrome.exe --user-data-dir=C:\data\browser_profile_buyer --no-first-run"
            renderer = r'"C:\Chrome\chrome.exe" --type=renderer --user-data-dir="C:\data\browser_profile_buyer"'
            notepad = r'"C:\Windows\System32\notepad.exe" --user-data-dir="C:\data\browser_profile_buyer" --no-first-run'
            self.assertTrue(browser._command_line_has_exact_profile_arg(exact, target))
            self.assertFalse(browser._command_line_has_exact_profile_arg(prefix, target))
            self.assertFalse(browser._command_line_has_exact_profile_arg(shopish, target))
            self.assertTrue(browser._command_line_has_exact_profile_arg(unquoted, target))
            stdout = f"123\t{exact}\n124\t{prefix}\n125\t{shopish}\n126\t{renderer}\n127\t{notepad}\n"
            with mock.patch.object(
                browser.subprocess, "run", return_value=mock.Mock(stdout=stdout)
            ):
                self.assertEqual(browser._win_find_profile_pids(target), [123])

    def test_active_pids_requires_scan_verification_and_reaps_zombies(self) -> None:
        manager = browser.ManagedBrowserManager(role="buyer")
        buyer_dir = browser.get_profile_dir(self.db, role="buyer")
        manager._save_persisted_state(buyer_dir, 888888, False)

        # 持久化 saved_pid 未出现在精确扫描结果中：绝不采信
        with (
            mock.patch.object(browser, "_is_pid_alive", return_value=True),
            mock.patch.object(browser, "_posix_find_profile_pids", return_value=[]),
        ):
            self.assertEqual(manager._active_pids(buyer_dir), [])
        # 扫描确认属于当前 Profile 且存活时才采纳
        with (
            mock.patch.object(browser, "_is_pid_alive", return_value=True),
            mock.patch.object(browser, "_posix_find_profile_pids", return_value=[888888]),
        ):
            self.assertEqual(manager._active_pids(buyer_dir), [888888])

        # 自身子进程已退出时先 poll() 回收状态
        exited = _fake_proc(777777)
        exited.poll.return_value = 0
        manager._proc = exited
        manager._tracked_pid = 777777
        manager._tracked_profile = buyer_dir
        with (
            mock.patch.object(browser, "_is_pid_alive", return_value=True),
            mock.patch.object(browser, "_posix_find_profile_pids", return_value=[]),
        ):
            self.assertEqual(manager._active_pids(buyer_dir), [])
        self.assertIsNone(manager._proc)
        self.assertIsNone(manager._tracked_pid)

        if browser.os.name != "nt":
            if not Path(f"/proc/{browser.os.getpid()}/stat").is_file():
                with mock.patch.object(
                    browser.subprocess, "run", return_value=mock.Mock(stdout="Z+\n")
                ):
                    self.assertTrue(browser._pid_is_zombie(123456))
            with (
                mock.patch.object(browser.os, "kill", return_value=None),
                mock.patch.object(browser, "_pid_is_zombie", return_value=True),
            ):
                self.assertFalse(browser._is_pid_alive(123456))

    def test_profile_dir_isolation_rejects_identical_shop_and_buyer_dirs(self) -> None:
        manager = browser.ManagedBrowserManager(role="buyer")
        browser.save_browser_config(self.db, {"enabled": True}, role="buyer")
        with mock.patch.object(browser, "PROFILE_DIR_NAME", browser.BUYER_PROFILE_DIR_NAME):
            with self.assertRaises(ValueError):
                browser.get_profile_dir(self.db, role="shop")
            with self.assertRaises(ValueError):
                browser.get_profile_dir(self.db, role="buyer")
            with self.assertRaises(ValueError):
                browser.save_browser_config(self.db, {"enabled": False}, role="buyer")
            ready = manager.ensure_ready_for_collection(self.db)
            self.assertFalse(ready["ready"])
            self.assertIn("Profile", ready["error"])
            status = manager.get_status(self.db)
            self.assertIn("error", status)

        # 符号链接导致两个角色目录解析到同一真实路径时同样拒绝
        shop_dir = browser.get_profile_dir(self.db, role="shop")
        buyer_dir = browser.get_profile_dir(self.db, role="buyer")
        shop_dir.mkdir(parents=True, exist_ok=True)
        buyer_dir.symlink_to(shop_dir, target_is_directory=True)
        try:
            with self.assertRaises(ValueError):
                browser.get_profile_dir(self.db, role="buyer")
        finally:
            buyer_dir.unlink()

    def test_collect_merchant_instances_and_buyer_save_conflict(self) -> None:
        shop_dir = browser.get_profile_dir(self.db, role="shop")
        buyer_dir = browser.get_profile_dir(self.db, role="buyer")
        _write_instance_id(shop_dir, "1111aaaa")
        _write_instance_id(buyer_dir, "6666ffff")
        browser.save_browser_config(self.db, {"bind_instance": "2222bbbb"})
        with sqlite3.connect(self.db) as conn:
            conn.execute(
                "INSERT INTO review_shop_bindings(platform, shop, tenant_id, instance_id) VALUES(?, ?, ?, ?)",
                (browser._platform_name(), "店A", "tenant-1", "3333cccc"),
            )
            conn.execute(
                "INSERT INTO miao_settings(key, value_json, updated_at) VALUES(?, ?, ?)",
                (
                    f"account_sources:{browser._platform_name()}",
                    json.dumps(
                        {
                            "version": 1,
                            "platform": browser._platform_name(),
                            "shops": {
                                "店B": {"instance_id": "4444dddd", "enabled": True},
                                "店C": {"instance_id": "5555eeee", "enabled": False},
                            },
                        }
                    ),
                    "2026-01-01T00:00:00+08:00",
                ),
            )

        merchants = browser.collect_merchant_instances(self.db)
        self.assertEqual(merchants, {"1111aaaa", "2222bbbb", "3333cccc", "4444dddd"})
        self.assertTrue(browser.is_buyer_instance_conflict(self.db, "4444dddd"))
        self.assertTrue(browser.is_buyer_instance_conflict(self.db, "4444DDDD"))
        self.assertFalse(browser.is_buyer_instance_conflict(self.db, "6666ffff"))
        self.assertFalse(browser.is_buyer_instance_conflict(self.db, ""))

        with self.assertRaisesRegex(ValueError, "买家托管浏览器实例与店铺实例冲突"):
            browser.save_browser_config(self.db, {"bind_instance": "4444dddd"}, role="buyer")
        self.assertEqual(browser.get_browser_config(self.db, role="buyer")["bind_instance"], "")
        # 买家自己的实例可正常保存；店铺配置保存同一实例不受买家限制
        saved = browser.save_browser_config(self.db, {"bind_instance": "6666ffff"}, role="buyer")
        self.assertEqual(saved["bind_instance"], "6666ffff")
        browser.save_browser_config(self.db, {"bind_instance": "4444dddd"})

    def test_buyer_start_and_status_reject_merchant_conflict(self) -> None:
        manager = browser.ManagedBrowserManager(role="buyer")
        buyer_dir = browser.get_profile_dir(self.db, role="buyer")
        _write_instance_id(buyer_dir, "deadbeef")
        with sqlite3.connect(self.db) as conn:
            conn.execute(
                "INSERT INTO review_shop_bindings(platform, shop, tenant_id, instance_id) VALUES(?, ?, ?, ?)",
                (browser._platform_name(), "店A", "tenant-1", "deadbeef"),
            )
        browser.save_browser_config(self.db, {"enabled": True}, role="buyer")

        with mock.patch.object(manager, "_spawn_process") as mock_spawn:
            res = manager.start(self.db, visible=False)
        self.assertFalse(res["ok"])
        self.assertIn("冲突", res["error"])
        mock_spawn.assert_not_called()
        self.assertEqual(manager.get_effective_binding(self.db), "")
        status = manager.get_status(self.db)
        self.assertTrue(status["conflict"])
        self.assertEqual(status["effective_binding"], "")

    def test_buyer_conflict_responses_include_identity_conflict_code(self) -> None:
        manager = browser.ManagedBrowserManager(role="buyer")
        buyer_dir = browser.get_profile_dir(self.db, role="buyer")
        _write_instance_id(buyer_dir, "deadbeef")
        with sqlite3.connect(self.db) as conn:
            conn.execute(
                "INSERT INTO review_shop_bindings(platform, shop, tenant_id, instance_id) VALUES(?, ?, ?, ?)",
                (browser._platform_name(), "店A", "tenant-1", "deadbeef"),
            )
        browser.save_browser_config(self.db, {"enabled": True}, role="buyer")

        with mock.patch.object(manager, "_spawn_process") as mock_spawn:
            start_res = manager.start(self.db, visible=False)
        self.assertFalse(start_res["ok"])
        self.assertEqual(start_res.get("code"), "buyer_identity_conflict")
        mock_spawn.assert_not_called()

        with mock.patch.object(manager, "_active_pids", return_value=[432100]):
            hide_res = manager.hide(self.db, auto_bind=True)
        self.assertFalse(hide_res["ok"])
        self.assertEqual(hide_res.get("code"), "buyer_identity_conflict")

        with mock.patch.object(manager, "_spawn_process") as mock_spawn:
            ready_res = manager.ensure_ready_for_collection(self.db)
        self.assertFalse(ready_res["ready"])
        self.assertEqual(ready_res.get("code"), "buyer_identity_conflict")
        mock_spawn.assert_not_called()

    def test_stop_reaps_processes_and_reports_failure_if_still_alive(self) -> None:
        if browser.os.name == "nt":
            self.skipTest("posix stop test")
        manager = browser.ManagedBrowserManager(role="buyer")
        buyer_dir = browser.get_profile_dir(self.db, role="buyer")
        pid = 432100
        manager._proc = _fake_proc(pid)
        manager._tracked_pid = pid
        manager._tracked_profile = buyer_dir
        manager._visible = True
        manager._save_persisted_state(buyer_dir, pid, True)

        with (
            mock.patch.object(browser, "_is_pid_alive", return_value=True),
            mock.patch.object(browser, "_posix_find_profile_pids", return_value=[pid]),
            mock.patch.object(browser.time, "sleep"),
            mock.patch.object(browser.os, "kill", side_effect=ProcessLookupError()),
            mock.patch.object(manager, "get_status", return_value={"role": "buyer"}),
        ):
            failed = manager.stop(self.db, reason="manual")
        self.assertFalse(failed["ok"])
        self.assertEqual(failed["error"], "专用浏览器旧进程未能退出，请稍后重试")
        state_file = buyer_dir / browser.STATE_FILENAME
        self.assertTrue(state_file.is_file())
        self.assertEqual(json.loads(state_file.read_text(encoding="utf-8"))["pid"], pid)

        alive = {pid}

        def fake_alive(p: int) -> bool:
            return p in alive

        def fake_kill(p: int, _sig: int) -> None:
            alive.discard(p)

        manager._proc = _fake_proc(pid)
        manager._tracked_pid = pid
        manager._tracked_profile = buyer_dir
        manager._visible = True
        manager._save_persisted_state(buyer_dir, pid, True)
        with (
            mock.patch.object(browser, "_is_pid_alive", side_effect=fake_alive),
            mock.patch.object(browser, "_posix_find_profile_pids", side_effect=lambda _d: sorted(alive)),
            mock.patch.object(browser.time, "sleep"),
            mock.patch.object(browser.os, "kill", side_effect=fake_kill),
            mock.patch.object(manager, "get_status", return_value={"role": "buyer"}),
        ):
            stopped = manager.stop(self.db, reason="manual")
        self.assertTrue(stopped["ok"])
        self.assertIsNone(manager._proc)
        self.assertIsNone(manager._tracked_pid)
        self.assertFalse(state_file.exists())

    def test_mode_switch_aborts_when_old_process_cannot_exit(self) -> None:
        if browser.os.name == "nt":
            self.skipTest("non-Windows mode switch test")
        manager = browser.ManagedBrowserManager(role="buyer")
        browser.save_browser_config(self.db, {"enabled": True, "browser": "chrome"}, role="buyer")
        proc1 = _fake_proc(101010)
        with (
            mock.patch.object(browser, "resolve_browser_binary", return_value=("chrome", "/fake/chrome")),
            mock.patch.object(manager, "_spawn_process", return_value=proc1) as mock_spawn,
            mock.patch.object(browser, "_is_pid_alive", return_value=True),
            mock.patch.object(browser, "_posix_find_profile_pids", return_value=[]),
            mock.patch.object(browser.time, "sleep"),
        ):
            first = manager.start(self.db, visible=False)
            self.assertTrue(first["ok"])
            with mock.patch.object(
                manager,
                "stop",
                return_value={"ok": False, "error": "专用浏览器旧进程未能退出，请稍后重试"},
            ) as mock_stop:
                switched = manager.start(self.db, visible=True)
            mock_stop.assert_called_once_with(self.db, reason="mode_switch")
        self.assertFalse(switched["ok"])
        self.assertIn("旧进程未能退出", switched["error"])
        self.assertEqual(mock_spawn.call_count, 1)
        self.assertFalse(manager._visible)

    def test_buyer_hide_requires_valid_binding_and_login_disables_session_restore(self) -> None:
        if browser.os.name == "nt":
            self.skipTest("non-Windows hide test")
        manager = browser.ManagedBrowserManager(role="buyer")
        buyer_dir = browser.get_profile_dir(self.db, role="buyer")
        alive_patch = mock.patch.object(browser, "_is_pid_alive", return_value=True)
        scan_patch = mock.patch.object(browser, "_posix_find_profile_pids", return_value=[])
        alive_patch.start()
        scan_patch.start()
        self.addCleanup(alive_patch.stop)
        self.addCleanup(scan_patch.stop)

        manager._proc = _fake_proc(919191)
        manager._tracked_pid = 919191
        manager._tracked_profile = buyer_dir
        manager._visible = True
        with (
            mock.patch.object(manager, "stop", return_value={"ok": True}) as mock_stop,
            mock.patch.object(manager, "get_status", return_value={"role": "buyer"}),
        ):
            no_binding = manager.hide(self.db, auto_bind=True, require_binding=True)
        self.assertFalse(no_binding["ok"])
        self.assertIn("实例编号", no_binding["error"])
        mock_stop.assert_not_called()
        self.assertTrue(manager._visible)

        shop_dir = browser.get_profile_dir(self.db, role="shop")
        _write_instance_id(shop_dir, "deadbeef")
        _write_instance_id(buyer_dir, "deadbeef")
        with (
            mock.patch.object(manager, "stop", return_value={"ok": True}) as mock_stop2,
            mock.patch.object(manager, "get_status", return_value={"role": "buyer"}),
        ):
            conflict = manager.hide(self.db, auto_bind=True, require_binding=True)
        self.assertFalse(conflict["ok"])
        self.assertIn("冲突", conflict["error"])
        mock_stop2.assert_not_called()
        self.assertTrue(manager._visible)

        # build_launch_args restore_session=False 不恢复历史会话；默认仍保留
        buyer_args = browser.build_launch_args(
            "/fake/chrome", buyer_dir, browser_id="chrome", visible=True, role="buyer", restore_session=False
        )
        self.assertNotIn("--restore-last-session", buyer_args)
        default_args = browser.build_launch_args(
            "/fake/chrome", buyer_dir, browser_id="chrome", visible=True, role="buyer"
        )
        self.assertIn("--restore-last-session", default_args)

        # start(..., restore_session=False) 必须把开关传给 build_launch_args
        _write_instance_id(shop_dir, "1111aaaa")
        _write_instance_id(buyer_dir, "2222bbbb")
        fresh = browser.ManagedBrowserManager(role="buyer")
        fake_proc = _fake_proc(929292)
        with (
            mock.patch.object(browser, "resolve_browser_binary", return_value=("chrome", "/fake/chrome")),
            mock.patch.object(fresh, "_spawn_process", return_value=fake_proc) as mock_spawn,
            mock.patch.object(browser, "_is_pid_alive", return_value=True),
            mock.patch.object(browser, "_posix_find_profile_pids", return_value=[]),
            mock.patch.object(browser.time, "sleep"),
        ):
            started = fresh.start(
                self.db, visible=True, urls=[BUYER_LOGIN_URL], restore_session=False
            )
        self.assertTrue(started["ok"])
        cmd = mock_spawn.call_args.args[0]
        self.assertNotIn("--restore-last-session", cmd)
        self.assertIn(BUYER_LOGIN_URL, cmd)

    def test_mac_spaced_profile_scan_and_linux_proc_cmdline(self) -> None:
        spaced = (self.root / "dir with space" / "browser_profile_buyer").resolve()
        spaced.mkdir(parents=True, exist_ok=True)
        sibling = spaced.parent / "browser_profile"
        if browser.os.name != "nt":
            lines = [
                f"  211 /Applications/Google Chrome.app/Contents/MacOS/Google Chrome --user-data-dir={spaced} --headless=new",
                f"  212 /Applications/Google Chrome.app/Contents/MacOS/Google Chrome --user-data-dir={spaced}2 --headless=new",
                f"  213 /Applications/Google Chrome.app/Contents/MacOS/Google Chrome --user-data-dir={sibling} --headless=new",
                f"  214 /usr/bin/sleep 30 --user-data-dir={spaced} --headless=new",
                f'  215 /Applications/Google Chrome.app/Contents/MacOS/Google Chrome "--user-data-dir={spaced}" --headless=new',
            ]
            with (
                mock.patch.object(browser, "_proc_find_profile_pids", return_value=None),
                mock.patch.object(
                    browser.subprocess, "run", return_value=mock.Mock(stdout="\n".join(lines) + "\n")
                ),
            ):
                self.assertEqual(browser._posix_find_profile_pids(spaced), [211, 215])

        proc_root = self.root / "fake_proc"
        entries = [
            ("321", "/opt/google/chrome/chrome", [f"--user-data-dir={spaced}", "--headless=new"]),
            ("322", "/opt/google/chrome/chrome", [f"--user-data-dir={spaced}2", "--headless=new"]),
            ("323", "/usr/bin/sleep", ["30", f"--user-data-dir={spaced}", "--headless=new"]),
            ("324", "/opt/google/chrome/chrome", ["--type=renderer", f"--user-data-dir={spaced}"]),
        ]
        for pid, exe, args in entries:
            d = proc_root / pid
            d.mkdir(parents=True, exist_ok=True)
            (d / "cmdline").write_bytes(
                b"\x00".join([exe.encode(), *[a.encode() for a in args]]) + b"\x00"
            )
        self.assertEqual(browser._proc_find_profile_pids(spaced, str(proc_root)), [321])

    def test_stop_sigkill_requires_verified_profile_pid(self) -> None:
        if browser.os.name == "nt":
            self.skipTest("posix stop test")
        manager = browser.ManagedBrowserManager(role="buyer")
        pid = 555111
        scans = iter([[pid], [], [], []])
        signals: list[int] = []

        def fake_kill(_pid: int, sig: int) -> None:
            signals.append(sig)

        with (
            mock.patch.object(browser, "_is_pid_alive", return_value=True),
            mock.patch.object(browser, "_posix_find_profile_pids", side_effect=lambda _d: next(scans, [])),
            mock.patch.object(browser.time, "sleep"),
            mock.patch.object(browser.os, "kill", side_effect=fake_kill),
            mock.patch.object(manager, "get_status", return_value={"role": "buyer"}),
        ):
            result = manager.stop(self.db, reason="manual")
        self.assertTrue(result["ok"])
        self.assertIn(browser.signal.SIGTERM, signals)
        self.assertNotIn(browser.signal.SIGKILL, signals)

        # 重新扫描仍确认归属该 Profile 时才允许 SIGKILL
        manager2 = browser.ManagedBrowserManager(role="buyer")
        pid2 = 555222
        signals2: list[int] = []
        with (
            mock.patch.object(browser, "_is_pid_alive", return_value=True),
            mock.patch.object(browser, "_posix_find_profile_pids", return_value=[pid2]),
            mock.patch.object(browser.time, "sleep"),
            mock.patch.object(browser.os, "kill", side_effect=lambda _p, s: signals2.append(s)),
            mock.patch.object(manager2, "get_status", return_value={"role": "buyer"}),
        ):
            failed = manager2.stop(self.db, reason="manual")
        self.assertFalse(failed["ok"])
        self.assertEqual(failed["error"], "专用浏览器旧进程未能退出，请稍后重试")
        self.assertEqual(signals2[0], browser.signal.SIGTERM)
        self.assertIn(browser.signal.SIGKILL, signals2)

    def test_collect_merchant_instances_includes_auth_settings_sources(self) -> None:
        with sqlite3.connect(self.db) as conn:
            conn.execute(
                "INSERT OR REPLACE INTO miao_settings(key, value_json, updated_at) VALUES(?, ?, ?)",
                (
                    "auth_config:macos",
                    json.dumps({"profiles": {"macos": {"browser_binding": "deadbeef"}}}),
                    "2026-01-01T00:00:00+08:00",
                ),
            )
        self.assertTrue(browser.is_buyer_instance_conflict(self.db, "deadbeef"))
        with self.assertRaisesRegex(ValueError, "买家托管浏览器实例与店铺实例冲突"):
            browser.save_browser_config(self.db, {"bind_instance": "deadbeef"}, role="buyer")
        self.assertEqual(browser.get_browser_config(self.db, role="buyer")["bind_instance"], "")

        with sqlite3.connect(self.db) as conn:
            conn.execute(
                "INSERT OR REPLACE INTO miao_settings(key, value_json, updated_at) VALUES(?, ?, ?)",
                (
                    "auth_last_check:macos",
                    json.dumps({"browser_binding": "cafebabe"}),
                    "2026-01-01T00:00:00+08:00",
                ),
            )
            conn.execute(
                "INSERT OR REPLACE INTO miao_settings(key, value_json, updated_at) VALUES(?, ?, ?)",
                (
                    "auth_account_checks:macos",
                    json.dumps({"accounts": [{"instance_id": "feedface"}]}),
                    "2026-01-01T00:00:00+08:00",
                ),
            )
        merchants = browser.collect_merchant_instances(self.db)
        self.assertTrue({"deadbeef", "cafebabe", "feedface"}.issubset(merchants))
        for instance in ("cafebabe", "feedface"):
            self.assertTrue(browser.is_buyer_instance_conflict(self.db, instance))

    def test_start_and_ensure_ready_detect_immediate_process_exit(self) -> None:
        if browser.os.name == "nt" or not Path("/usr/bin/false").exists():
            self.skipTest("/usr/bin/false test only on POSIX")
        manager = browser.ManagedBrowserManager(role="buyer")
        buyer_dir = browser.get_profile_dir(self.db, role="buyer")
        _install_extension(self.root, buyer_dir)
        browser.save_browser_config(
            self.db, {"enabled": True, "idle_release": True, "idle_minutes": 5}, role="buyer"
        )
        with mock.patch.object(
            browser, "resolve_browser_binary", return_value=("chrome", "/usr/bin/false")
        ):
            res = manager.ensure_ready_for_collection(self.db)
        self.assertTrue(res["managed"])
        self.assertFalse(res["ready"])
        self.assertEqual(res.get("error"), "专用浏览器启动后异常退出")
        self.assertFalse(res.get("woke_up", False))
        self.assertIsNone(manager._proc)
        self.assertFalse((buyer_dir / browser.STATE_FILENAME).exists())

        # 启动成功后等待扩展期间进程退出，也必须判定失败并清理持久化状态
        manager2 = browser.ManagedBrowserManager(role="buyer")
        dead = _fake_proc(818181)
        dead.poll.return_value = 1
        manager2._proc = dead
        manager2._tracked_pid = 818181
        manager2._tracked_profile = buyer_dir
        manager2._save_persisted_state(buyer_dir, 818181, False)
        with (
            mock.patch.object(manager2, "start", return_value={"ok": True, "pid": 818181}),
            mock.patch.object(browser, "_posix_find_profile_pids", return_value=[]),
            mock.patch.object(browser, "_is_pid_alive", return_value=False),
            mock.patch.object(browser.time, "sleep"),
        ):
            res2 = manager2.ensure_ready_for_collection(self.db)
        self.assertFalse(res2["ready"])
        self.assertEqual(res2.get("error"), "专用浏览器启动后异常退出")
        self.assertFalse(res2.get("woke_up", False))
        self.assertIsNone(manager2._proc)
        self.assertFalse((buyer_dir / browser.STATE_FILENAME).exists())

    def test_prepare_dedicated_profile_respects_restore_session(self) -> None:
        no_restore = self.root / "pref_no_restore" / "browser_profile_buyer"
        browser.prepare_dedicated_profile(no_restore, restore_session=False)
        prefs = json.loads((no_restore / "Default" / "Preferences").read_text(encoding="utf-8"))
        self.assertEqual(prefs["session"]["restore_on_startup"], 5)

        restore = self.root / "pref_restore" / "browser_profile_buyer"
        browser.prepare_dedicated_profile(restore)
        prefs2 = json.loads((restore / "Default" / "Preferences").read_text(encoding="utf-8"))
        self.assertEqual(prefs2["session"]["restore_on_startup"], 1)

        manager = browser.ManagedBrowserManager(role="buyer")
        buyer_dir = browser.get_profile_dir(self.db, role="buyer")
        with (
            mock.patch.object(browser, "prepare_dedicated_profile") as mock_prepare,
            mock.patch.object(browser, "resolve_browser_binary", return_value=("chrome", "/fake/chrome")),
            mock.patch.object(manager, "_spawn_process", return_value=_fake_proc(777777)),
            mock.patch.object(browser.time, "sleep"),
        ):
            started = manager.start(
                self.db, visible=True, urls=[BUYER_LOGIN_URL], restore_session=False
            )
        self.assertTrue(started["ok"])
        mock_prepare.assert_called_once_with(
            buyer_dir, is_running=False, restore_session=False
        )


if __name__ == "__main__":
    unittest.main()
