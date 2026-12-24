"""Tests for unified built-in CfT shop/buyer managed browser + session cookie vault snapshots."""
from __future__ import annotations

import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest import mock

from miao import auth, browser
from miao.schema import ensure_miao_schema

EXT_ID = "gifdenhgccikkfbodclkdbohicghfhco"


class FakeCftRuntime:
    """Minimal cft_runtime test double (installed by default)."""

    def __init__(
        self,
        *,
        installed: bool = True,
        binary_path: str = "/fake/cft/Google Chrome for Testing",
        version: str = "131.0.6778.85",
    ) -> None:
        self.installed = installed
        self.binary_path = binary_path
        self.version = version

    def find_installed_cft(self, db_path: Path) -> dict:
        return {
            "installed": bool(self.installed),
            "version": self.version if self.installed else "",
            "platform": browser._platform_name(),
            "binary_path": self.binary_path if self.installed else "",
            "root_dir": "/fake/cft" if self.installed else "",
        }

    def get_install_state(self) -> dict:
        return {
            "installing": False,
            "stage": "",
            "percent": 0,
            "downloaded_mb": 0.0,
            "total_mb": 0.0,
            "error": "",
        }


def _posix_os():
    fake = mock.Mock(wraps=browser.os)
    fake.name = "posix"
    return fake


def _fake_proc(pid: int) -> mock.MagicMock:
    proc = mock.MagicMock()
    proc.pid = pid
    proc.poll.return_value = None
    return proc


def _install_extension(root: Path, profile_dir: Path, *, version: str = "0.10.9") -> Path:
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
    return ext_dir


def _write_instance_id(profile_dir: Path, instance_id: str) -> None:
    ldb_dir = profile_dir / "Default" / "Local Extension Settings" / EXT_ID
    ldb_dir.mkdir(parents=True, exist_ok=True)
    (ldb_dir / "000003.log").write_bytes(
        b'\x01\x0ainstanceId\x0a"' + instance_id.encode("ascii") + b'"\x00'
    )


class TestUnifiedBrowserCft(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.db = self.root / "miao.sqlite3"
        with sqlite3.connect(self.db) as conn:
            ensure_miao_schema(conn)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    # ---- 1. macOS 店铺 is_supported / resolve_browser_binary 优先 CfT ----

    def test_macos_shop_is_supported_and_prefers_cft(self) -> None:
        fake = FakeCftRuntime()
        detected = [
            {"id": "edge", "name": "Microsoft Edge", "path": "/bin/edge"},
            {"id": "chrome", "name": "Google Chrome", "path": "/bin/chrome"},
        ]
        with mock.patch.object(browser, "os", _posix_os()), \
                mock.patch.object(browser, "cft_runtime", fake):
            self.assertTrue(browser.is_supported("shop"))
            self.assertEqual(
                browser.resolve_browser_binary(
                    {"browser": "auto"}, detected=detected, db_path=self.db, role="shop"
                ),
                ("cft", fake.binary_path),
            )
            self.assertEqual(
                browser.resolve_browser_binary(
                    {"browser": "chrome"}, detected=detected, db_path=self.db, role="shop"
                ),
                ("cft", fake.binary_path),
            )
            # 显式 edge 不被 CfT 抢占
            self.assertEqual(
                browser.resolve_browser_binary(
                    {"browser": "edge"}, detected=detected, db_path=self.db, role="shop"
                ),
                ("edge", "/bin/edge"),
            )

        # 没有 CfT 运行时且未安装 CfT 时，macOS 店铺不受支持
        with mock.patch.object(browser, "os", _posix_os()), \
                mock.patch.object(browser, "cft_runtime", None):
            self.assertFalse(browser.is_supported("shop"))

        # Windows 店铺保持原有行为（auto 优先 Edge，不自动选 CfT）
        win_os = mock.Mock(wraps=browser.os)
        win_os.name = "nt"
        with mock.patch.object(browser, "os", win_os), \
                mock.patch.object(browser, "cft_runtime", fake):
            self.assertTrue(browser.is_supported("shop"))
            self.assertEqual(
                browser.resolve_browser_binary(
                    {"browser": "auto"}, detected=detected, db_path=self.db, role="shop"
                ),
                ("edge", "/bin/edge"),
            )

    # ---- 2. macOS 店铺 CfT 后台启动参数 ----

    def test_macos_shop_cft_headless_launch_args(self) -> None:
        ext_dir = _install_extension(self.root, browser.get_profile_dir(self.db))
        shop_dir = browser.get_profile_dir(self.db)
        with mock.patch.object(browser, "os", _posix_os()), \
                mock.patch.object(browser.sys, "platform", "darwin"):
            args = browser.build_launch_args(
                "/fake/cft/Google Chrome for Testing",
                shop_dir,
                browser_id="cft",
                role="shop",
                visible=False,
                load_extension_dir=ext_dir,
            )
        self.assertIn("--headless=new", args)
        self.assertIn("--disable-gpu", args)
        self.assertIn("--use-mock-keychain", args)
        self.assertIn(f"--disable-extensions-except={ext_dir}", args)
        self.assertIn(f"--load-extension={ext_dir}", args)
        self.assertFalse(any(a.startswith("--window-position=") for a in args))

        # 非 CfT 店铺隐藏启动仍保持离屏窗口（不启用 headless）
        with mock.patch.object(browser, "os", _posix_os()):
            edge_args = browser.build_launch_args(
                "/bin/edge", shop_dir, browser_id="edge", role="shop", visible=False
            )
        self.assertNotIn("--headless=new", edge_args)
        self.assertIn(
            f"--window-position={browser.CLOAK_POS},{browser.CLOAK_POS}", edge_args
        )

    def test_shop_cft_open_setup_or_login_skips_extensions_page(self) -> None:
        manager = browser.ManagedBrowserManager(role="shop")
        _install_extension(self.root, browser.get_profile_dir(self.db))
        with (
            mock.patch.object(browser, "ALIMAMA_ROOT", self.root / "alimama"),
            mock.patch.object(browser, "SYCM_ROOT", self.root / "sycm-cli"),
            mock.patch.object(browser, "resolve_browser_binary", return_value=("cft", "/fake/cft")),
            mock.patch.object(
                manager, "start", return_value={"ok": True, "message": "已打开"}
            ) as mock_start,
        ):
            res = manager.open_setup_or_login(self.db)
            self.assertTrue(res["ok"])
            urls = mock_start.call_args.kwargs["urls"]
            self.assertFalse(any("extensions" in url for url in urls))
            self.assertIn("https://sycm.taobao.com/", urls)
            self.assertIn("https://one.alimama.com/index.html", urls)
            self.assertIs(mock_start.call_args.kwargs["visible"], True)

            # 显式强制配置仍进入扩展页
            manager.open_setup_or_login(self.db, force_setup=True)
            forced_urls = mock_start.call_args.kwargs["urls"]
            self.assertIn("chrome://extensions", forced_urls)
            self.assertIn("https://sycm.taobao.com/", forced_urls)

        # unpacked 插件目录缺失时保留手动配置入口并给出错误提示
        (browser.get_profile_dir(self.db) / "Default" / "Secure Preferences").unlink(missing_ok=True)
        with (
            mock.patch.object(browser, "ALIMAMA_ROOT", self.root / "alimama-missing"),
            mock.patch.object(browser, "SYCM_ROOT", self.root / "sycm-missing"),
            mock.patch.object(browser, "resolve_browser_binary", return_value=("cft", "/fake/cft")),
            mock.patch.object(
                manager, "start", return_value={"ok": True, "message": "已打开"}
            ) as mock_start2,
        ):
            missing = manager.open_setup_or_login(self.db)
            self.assertIn("chrome://extensions", mock_start2.call_args.kwargs["urls"])
            self.assertIn("extension/unpacked", missing["extension_auto_load_error"])

    # ---- 3. hide() 关闭可见 CfT 窗口前先存档会话 Cookie ----

    def test_hide_visible_cft_saves_vault_before_stop(self) -> None:
        manager = browser.ManagedBrowserManager(role="shop")
        shop_dir = browser.get_profile_dir(self.db)
        browser.save_browser_config(
            self.db,
            {
                "enabled": True,
                "browser": "cft",
                "idle_release": True,
                "bind_instance": "deadbeef",
            },
        )
        manager._proc = _fake_proc(444444)
        manager._tracked_pid = 444444
        manager._tracked_profile = shop_dir
        manager._visible = True

        order: list[str] = []
        original_save = manager.save_vault_snapshot

        def tracked_save(*args, **kwargs):
            order.append("save_vault")
            return original_save(*args, **kwargs)

        def fake_bridge(instance_id, args, *, timeout=25):
            order.append("save_cmd")
            return 0, "saved"

        with mock.patch.object(browser, "os", _posix_os()), \
                mock.patch.object(browser, "_is_pid_alive", return_value=True), \
                mock.patch.object(browser, "_posix_find_profile_pids", return_value=[]), \
                mock.patch.object(browser, "_run_bridge_account_cmd", side_effect=fake_bridge), \
                mock.patch.object(browser, "resolve_browser_binary", return_value=("cft", "/fake/cft")), \
                mock.patch.object(manager, "save_vault_snapshot", side_effect=tracked_save) as mock_save, \
                mock.patch.object(
                    manager,
                    "_maybe_persist_instance_binding",
                    side_effect=lambda *a, **k: order.append("bind") or "deadbeef",
                ), \
                mock.patch.object(
                    manager,
                    "stop",
                    side_effect=lambda *a, **k: order.append("stop") or {"ok": True},
                ) as mock_stop, \
                mock.patch.object(manager, "start") as mock_start, \
                mock.patch.object(manager, "get_status", return_value={"role": "shop"}):
            res = manager.hide(self.db, auto_bind=True)

        self.assertTrue(res["ok"])
        self.assertTrue(res["vault_saved"])
        self.assertIn("save_vault", order)
        self.assertIn("save_cmd", order)
        self.assertIn("stop", order)
        self.assertLess(order.index("save_vault"), order.index("stop"))
        self.assertLess(order.index("save_cmd"), order.index("stop"))
        mock_save.assert_called_once_with(self.db, instance_id="deadbeef")
        mock_stop.assert_called_once_with(self.db, reason="hide")
        mock_start.assert_not_called()
        saved_cfg = browser.get_browser_config(self.db, role="shop")
        self.assertEqual(saved_cfg["vault_account"], "miao_shop_managed")

    # ---- 4. stop(reason="idle") 空闲释放前先刷新会话 Cookie 快照 ----

    def test_stop_idle_saves_vault_before_terminating(self) -> None:
        if browser.os.name == "nt":
            self.skipTest("posix signal path only")
        manager = browser.ManagedBrowserManager(role="shop")
        shop_dir = browser.get_profile_dir(self.db)
        browser.save_browser_config(self.db, {"vault_account": "miao_shop_managed"})
        manager._proc = _fake_proc(555555)
        manager._tracked_pid = 555555
        manager._tracked_profile = shop_dir
        manager._visible = False

        order: list[str] = []
        with mock.patch.object(manager, "_active_pids", side_effect=[[555555], []]), \
                mock.patch.object(browser, "_is_pid_alive", return_value=False), \
                mock.patch.object(manager, "_wait_pids_gone", return_value=True), \
                mock.patch.object(browser.os, "kill", side_effect=lambda *a: order.append("kill")), \
                mock.patch.object(
                    manager,
                    "save_vault_snapshot",
                    side_effect=lambda *a, **k: order.append("save") or {"ok": True},
                ) as mock_save, \
                mock.patch.object(manager, "get_status", return_value={"role": "shop"}):
            res = manager.stop(self.db, reason="idle")

        self.assertTrue(res["ok"])
        self.assertEqual(order[:2], ["save", "kill"])
        mock_save.assert_called_once_with(self.db)

    # ---- 5. ensure_ready_for_collection 冷唤醒后回灌会话 Cookie ----

    def _prepare_shop_cft_profile(self) -> tuple[browser.ManagedBrowserManager, Path]:
        manager = browser.ManagedBrowserManager(role="shop")
        shop_dir = browser.get_profile_dir(self.db)
        _install_extension(self.root, shop_dir)
        _write_instance_id(shop_dir, "deadbeef")
        browser.save_browser_config(
            self.db,
            {
                "enabled": True,
                "browser": "cft",
                "vault_account": "miao_shop_managed",
            },
        )
        return manager, shop_dir

    def test_ensure_ready_cold_wake_restores_vault_once(self) -> None:
        manager, _shop_dir = self._prepare_shop_cft_profile()
        fake_proc = _fake_proc(424242)
        with (
            mock.patch.object(browser, "ALIMAMA_ROOT", self.root / "alimama"),
            mock.patch.object(browser, "SYCM_ROOT", self.root / "sycm-cli"),
            mock.patch.object(browser, "resolve_browser_binary", return_value=("cft", "/fake/cft")),
            mock.patch.object(manager, "_spawn_process", return_value=fake_proc) as mock_spawn,
            mock.patch.object(browser, "_is_pid_alive", return_value=True),
            mock.patch.object(browser, "_posix_find_profile_pids", return_value=[]),
            mock.patch.object(browser, "_running_process_uses_cft", return_value=True),
            mock.patch.object(browser.time, "sleep"),
            mock.patch.object(manager, "get_status", return_value={"role": "shop"}),
            mock.patch.object(
                manager,
                "restore_vault_snapshot",
                return_value={"ok": True, "restored": True, "vault_account": "miao_shop_managed"},
            ) as mock_restore,
        ):
            wake = manager.ensure_ready_for_collection(self.db)
            self.assertTrue(wake["ready"])
            self.assertTrue(wake["woke_up"])
            self.assertTrue(wake["vault_restored"])
            self.assertEqual(mock_spawn.call_count, 1)
            mock_restore.assert_called_once_with(self.db, instance_id="deadbeef")

            # 已在运行：不重复回灌
            wake2 = manager.ensure_ready_for_collection(self.db)
            self.assertTrue(wake2["ready"])
            self.assertFalse(wake2["woke_up"])
            self.assertEqual(mock_restore.call_count, 1)

    # ---- 6. vault 失败降级记录日志，不阻断主流程 ----

    def test_vault_save_and_restore_failures_are_logged_and_skipped(self) -> None:
        manager = browser.ManagedBrowserManager(role="shop")
        # Profile 无绑定且未识别实例时，显式传入实例也必须拒绝桥接
        with mock.patch.object(manager, "is_running", return_value=True), \
                mock.patch.object(browser, "_run_bridge_account_cmd") as mock_unverified:
            unverified = manager.save_vault_snapshot(self.db, instance_id="deadbeef")
        self.assertFalse(unverified["ok"])
        mock_unverified.assert_not_called()

        browser.save_browser_config(self.db, {"bind_instance": "deadbeef"})
        with mock.patch.object(manager, "is_running", return_value=True), \
                mock.patch.object(browser, "_run_bridge_account_cmd", return_value=(1, "bridge down")):
            with self.assertLogs("miao.browser", level="WARNING") as logs:
                save_res = manager.save_vault_snapshot(self.db, instance_id="deadbeef")
        self.assertFalse(save_res["ok"])
        self.assertIn("bridge down", save_res["error"])
        self.assertTrue(logs.output)

        # 未配置 vault_account：直接跳过，不猜名
        with mock.patch.object(browser, "_run_bridge_account_cmd") as mock_cmd:
            skipped = manager.restore_vault_snapshot(self.db, instance_id="deadbeef")
        self.assertFalse(skipped["ok"])
        self.assertTrue(skipped.get("skipped"))
        mock_cmd.assert_not_called()

        browser.save_browser_config(
            self.db, {"bind_instance": "deadbeef", "vault_account": "miao_shop_managed"}
        )
        with mock.patch.object(browser, "_run_bridge_account_cmd", return_value=(1, "use failed")):
            with self.assertLogs("miao.browser", level="WARNING") as logs2:
                restore_res = manager.restore_vault_snapshot(self.db, instance_id="deadbeef")
        self.assertFalse(restore_res["ok"])
        self.assertIn("use failed", restore_res["error"])
        self.assertTrue(logs2.output)

        # restore 成功（含 already 已登录）返回 restored=True
        with mock.patch.object(browser, "_run_bridge_account_cmd", return_value=(0, '{"already": true}')):
            ok_res = manager.restore_vault_snapshot(self.db, instance_id="deadbeef")
        self.assertTrue(ok_res["ok"])
        self.assertTrue(ok_res["restored"])

    def test_hide_and_stop_survive_vault_save_exception(self) -> None:
        # hide() 存档异常不阻断关闭流程
        manager = browser.ManagedBrowserManager(role="shop")
        shop_dir = browser.get_profile_dir(self.db)
        browser.save_browser_config(
            self.db, {"enabled": True, "browser": "cft", "idle_release": True, "bind_instance": "deadbeef"}
        )
        manager._proc = _fake_proc(666666)
        manager._tracked_pid = 666666
        manager._tracked_profile = shop_dir
        manager._visible = True
        order: list[str] = []
        with mock.patch.object(browser, "os", _posix_os()), \
                mock.patch.object(browser, "_is_pid_alive", return_value=True), \
                mock.patch.object(browser, "_posix_find_profile_pids", return_value=[]), \
                mock.patch.object(browser, "resolve_browser_binary", return_value=("cft", "/fake/cft")), \
                mock.patch.object(manager, "_maybe_persist_instance_binding", return_value="deadbeef"), \
                mock.patch.object(manager, "save_vault_snapshot", side_effect=RuntimeError("boom")), \
                mock.patch.object(
                    manager,
                    "stop",
                    side_effect=lambda *a, **k: order.append("stop") or {"ok": True},
                ), \
                mock.patch.object(manager, "get_status", return_value={"role": "shop"}):
            with self.assertLogs("miao.browser", level="WARNING"):
                res = manager.hide(self.db, auto_bind=True)
        self.assertTrue(res["ok"])
        self.assertFalse(res["vault_saved"])
        self.assertIn("stop", order)

        # stop(reason="idle") 存档异常不阻断退出
        if browser.os.name == "nt":
            self.skipTest("posix signal path only")
        manager2 = browser.ManagedBrowserManager(role="shop")
        browser.save_browser_config(self.db, {"vault_account": "miao_shop_managed"})
        manager2._proc = _fake_proc(777777)
        manager2._tracked_pid = 777777
        manager2._tracked_profile = shop_dir
        manager2._visible = False
        with mock.patch.object(manager2, "_active_pids", side_effect=[[777777], []]), \
                mock.patch.object(browser, "_is_pid_alive", return_value=False), \
                mock.patch.object(manager2, "_wait_pids_gone", return_value=True), \
                mock.patch.object(browser.os, "kill"), \
                mock.patch.object(manager2, "save_vault_snapshot", side_effect=RuntimeError("boom")), \
                mock.patch.object(manager2, "get_status", return_value={"role": "shop"}):
            with self.assertLogs("miao.browser", level="WARNING"):
                stop_res = manager2.stop(self.db, reason="idle")
        self.assertTrue(stop_res["ok"])

    def test_ensure_ready_survives_vault_restore_exception(self) -> None:
        manager, _shop_dir = self._prepare_shop_cft_profile()
        fake_proc = _fake_proc(424243)
        with (
            mock.patch.object(browser, "ALIMAMA_ROOT", self.root / "alimama"),
            mock.patch.object(browser, "SYCM_ROOT", self.root / "sycm-cli"),
            mock.patch.object(browser, "resolve_browser_binary", return_value=("cft", "/fake/cft")),
            mock.patch.object(manager, "_spawn_process", return_value=fake_proc),
            mock.patch.object(browser, "_is_pid_alive", return_value=True),
            mock.patch.object(browser, "_posix_find_profile_pids", return_value=[]),
            mock.patch.object(browser, "_running_process_uses_cft", return_value=True),
            mock.patch.object(browser.time, "sleep"),
            mock.patch.object(manager, "get_status", return_value={"role": "shop"}),
            mock.patch.object(manager, "restore_vault_snapshot", side_effect=RuntimeError("boom")),
        ):
            with self.assertLogs("miao.browser", level="WARNING"):
                wake = manager.ensure_ready_for_collection(self.db)
        self.assertTrue(wake["ready"])
        self.assertTrue(wake["woke_up"])
        self.assertFalse(wake["vault_restored"])

    def test_vault_account_config_and_status_exposed(self) -> None:
        saved = browser.save_browser_config(
            self.db, {"enabled": True, "vault_account": "  miao_shop_managed  "}
        )
        self.assertEqual(saved["vault_account"], "miao_shop_managed")
        self.assertEqual(
            browser.get_browser_config(self.db)["vault_account"], "miao_shop_managed"
        )
        manager = browser.ManagedBrowserManager(role="shop")
        with mock.patch.object(manager, "_active_pids", return_value=[]):
            status = manager.get_status(self.db)
        self.assertEqual(status["vault_account"], "miao_shop_managed")

        # _run_bridge_account_cmd 注入三个实例环境变量并调用 auth._run_tb
        captured: dict = {}

        def fake_run_tb(platform_name, args, env, timeout=45):
            captured.update(platform=platform_name, args=args, env=env, timeout=timeout)
            return 0, "ok"

        with mock.patch.object(auth, "_run_tb", side_effect=fake_run_tb):
            rc, out = browser._run_bridge_account_cmd("deadbeef", ["save", "slot"], timeout=20)
        self.assertEqual((rc, out), (0, "ok"))
        self.assertEqual(captured["platform"], "alimama")
        self.assertEqual(captured["args"], ["account", "save", "slot"])
        self.assertEqual(captured["timeout"], 20)
        for key in ("TB_BROWSER", "TB_BRIDGE_INSTANCE", "SYCM_BRIDGE_INSTANCE"):
            self.assertEqual(captured["env"][key], "deadbeef")

    # ---- 7. hide() 常驻重启后台 CfT 后立即回灌会话 Cookie 快照 ----

    def test_hide_resident_restart_restores_vault_immediately(self) -> None:
        manager = browser.ManagedBrowserManager(role="shop")
        shop_dir = browser.get_profile_dir(self.db)
        browser.save_browser_config(
            self.db,
            {
                "enabled": True,
                "browser": "cft",
                "idle_release": False,
                "bind_instance": "deadbeef",
                "vault_account": "miao_shop_managed",
            },
        )
        manager._proc = _fake_proc(444444)
        manager._tracked_pid = 444444
        manager._tracked_profile = shop_dir
        manager._visible = True

        order: list[str] = []
        with mock.patch.object(browser, "os", _posix_os()), \
                mock.patch.object(browser, "_is_pid_alive", return_value=True), \
                mock.patch.object(browser, "_posix_find_profile_pids", return_value=[]), \
                mock.patch.object(browser, "resolve_browser_binary", return_value=("cft", "/fake/cft")), \
                mock.patch.object(
                    manager,
                    "_maybe_persist_instance_binding",
                    side_effect=lambda *a, **k: order.append("bind") or "deadbeef",
                ), \
                mock.patch.object(
                    manager,
                    "save_vault_snapshot",
                    side_effect=lambda *a, **k: order.append("save") or {"ok": True},
                ) as mock_save, \
                mock.patch.object(
                    manager,
                    "stop",
                    side_effect=lambda *a, **k: order.append("stop") or {"ok": True},
                ) as mock_stop, \
                mock.patch.object(
                    manager,
                    "start",
                    side_effect=lambda *a, **k: order.append("start") or {"ok": True, "pid": 424242},
                ) as mock_start, \
                mock.patch.object(
                    manager,
                    "restore_vault_snapshot",
                    side_effect=lambda *a, **k: order.append("restore") or {"ok": True, "restored": True},
                ) as mock_restore, \
                mock.patch.object(manager, "get_status", return_value={"role": "shop"}):
            res = manager.hide(self.db, auto_bind=True)

        self.assertTrue(res["ok"])
        self.assertTrue(res["vault_saved"])
        self.assertTrue(res["vault_restored"])
        self.assertEqual(manager._vault_restored_pid, 424242)
        self.assertEqual(order, ["bind", "save", "stop", "start", "restore"])
        mock_save.assert_called_once_with(self.db, instance_id="deadbeef")
        mock_stop.assert_called_once_with(self.db, reason="hide")
        mock_start.assert_called_once_with(self.db, visible=False)
        mock_restore.assert_called_once_with(self.db, instance_id="deadbeef")

    # ---- 8. 冷唤醒回灌失败重试 + 同一 PID 后续采集继续重试直到成功 ----

    def test_ensure_ready_retries_same_pid_until_restore_succeeds(self) -> None:
        manager, _shop_dir = self._prepare_shop_cft_profile()
        fake_proc = _fake_proc(424242)
        restore_results = [
            {"ok": False, "error": "bridge ws not ready"},
            {"ok": False, "error": "bridge ws still not ready"},
            {"ok": True, "restored": True, "vault_account": "miao_shop_managed"},
        ]
        with (
            mock.patch.object(browser, "ALIMAMA_ROOT", self.root / "alimama"),
            mock.patch.object(browser, "SYCM_ROOT", self.root / "sycm-cli"),
            mock.patch.object(browser, "resolve_browser_binary", return_value=("cft", "/fake/cft")),
            mock.patch.object(manager, "_spawn_process", return_value=fake_proc),
            mock.patch.object(browser, "_is_pid_alive", return_value=True),
            mock.patch.object(browser, "_posix_find_profile_pids", return_value=[]),
            mock.patch.object(browser, "_running_process_uses_cft", return_value=True),
            mock.patch.object(browser.time, "sleep"),
            mock.patch.object(manager, "get_status", return_value={"role": "shop"}),
            mock.patch.object(
                manager,
                "restore_vault_snapshot",
                side_effect=restore_results,
            ) as mock_restore,
        ):
            wake1 = manager.ensure_ready_for_collection(self.db)
            self.assertTrue(wake1["ready"])
            self.assertTrue(wake1["woke_up"])
            self.assertFalse(wake1["vault_restored"])
            self.assertIsNone(manager._vault_restored_pid)
            self.assertEqual(mock_restore.call_count, 2)

            wake2 = manager.ensure_ready_for_collection(self.db)
            self.assertTrue(wake2["ready"])
            self.assertFalse(wake2["woke_up"])
            self.assertTrue(wake2["vault_restored"])
            self.assertEqual(manager._vault_restored_pid, 424242)
            self.assertEqual(mock_restore.call_count, 3)

            wake3 = manager.ensure_ready_for_collection(self.db)
            self.assertTrue(wake3["ready"])
            self.assertFalse(wake3["vault_restored"])
            self.assertEqual(mock_restore.call_count, 3)

        for call in mock_restore.call_args_list:
            self.assertEqual(call, mock.call(self.db, instance_id="deadbeef"))

    # ---- 9. 快照名/实例编号严格校验，already 文本不再误判成功 ----

    def test_invalid_vault_account_and_already_text_failure(self) -> None:
        for bad in ("--flag", "-rf", "bad slot", "a" * 65, "快照"):
            with self.subTest(bad=bad):
                with self.assertRaises(ValueError):
                    browser.save_browser_config(self.db, {"vault_account": bad})
        self.assertEqual(browser.get_browser_config(self.db)["vault_account"], "")

        manager = browser.ManagedBrowserManager(role="shop")
        browser.save_browser_config(
            self.db, {"bind_instance": "deadbeef", "vault_account": "miao_shop_managed"}
        )
        with mock.patch.object(browser, "_run_bridge_account_cmd") as mock_cmd:
            with self.assertLogs("miao.browser", level="WARNING"):
                res = manager.save_vault_snapshot(
                    self.db, instance_id="deadbeef", slot_name="--flag"
                )
        self.assertFalse(res["ok"])
        self.assertIn("快照名", res["error"])
        mock_cmd.assert_not_called()

        # 运行时直接拒绝被篡改为非法值的配置
        with mock.patch.object(
            manager,
            "_config",
            return_value={"vault_account": "--flag", "bind_instance": "deadbeef"},
        ), mock.patch.object(browser, "_run_bridge_account_cmd") as mock_cmd:
            with self.assertLogs("miao.browser", level="WARNING"):
                bad_runtime = manager.restore_vault_snapshot(self.db, instance_id="deadbeef")
        self.assertFalse(bad_runtime["ok"])
        self.assertIn("快照名", bad_runtime["error"])
        mock_cmd.assert_not_called()

        # 不属于当前 Profile 绑定/识别实例的编号被拒绝
        with mock.patch.object(browser, "_run_bridge_account_cmd") as mock_cmd:
            with self.assertLogs("miao.browser", level="WARNING"):
                foreign = manager.restore_vault_snapshot(self.db, instance_id="cafebabe")
        self.assertFalse(foreign["ok"])
        self.assertTrue(foreign.get("skipped"))
        mock_cmd.assert_not_called()

        # rc != 0 即使输出包含 already 也判定失败
        with mock.patch.object(
            browser, "_run_bridge_account_cmd", return_value=(1, '{"already": true}')
        ) as mock_cmd:
            with self.assertLogs("miao.browser", level="WARNING"):
                res_already = manager.restore_vault_snapshot(self.db, instance_id="deadbeef")
        self.assertFalse(res_already["ok"])
        self.assertIn("already", res_already["error"])
        mock_cmd.assert_called_once_with("deadbeef", ["use", "miao_shop_managed"], timeout=30)

        # 传给取数桥账号命令的实例编号同样做安全校验
        with mock.patch.object(auth, "_run_tb") as mock_tb:
            for bad_inst in ("--flag", "dead beef", "-x"):
                rc, _ = browser._run_bridge_account_cmd(bad_inst, ["use", "slot"])
                self.assertEqual(rc, 1)
        mock_tb.assert_not_called()

    # ---- 10. 不支持的 OS/架构下店铺 is_supported 返回 False ----

    def test_shop_is_supported_false_on_unsupported_platform(self) -> None:
        class UnsupportedCftRuntime(FakeCftRuntime):
            def current_cft_platform(self) -> str:
                raise RuntimeError("不支持的平台: plan9/mips")

        class UnknownPlatformCftRuntime(FakeCftRuntime):
            def current_cft_platform(self) -> str:
                return "plan9-mips"

        class SupportedCftRuntime(FakeCftRuntime):
            def current_cft_platform(self) -> str:
                return "mac-arm64"

        with mock.patch.object(browser, "os", _posix_os()), \
                mock.patch.object(browser, "cft_runtime", UnsupportedCftRuntime(installed=False)):
            self.assertFalse(browser.is_supported("shop"))
        with mock.patch.object(browser, "os", _posix_os()), \
                mock.patch.object(browser, "cft_runtime", UnknownPlatformCftRuntime(installed=False)):
            self.assertFalse(browser.is_supported("shop"))
        with mock.patch.object(browser, "os", _posix_os()), \
                mock.patch.object(browser, "cft_runtime", SupportedCftRuntime(installed=False)):
            self.assertTrue(browser.is_supported("shop"))


if __name__ == "__main__":
    unittest.main()
