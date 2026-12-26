"""Isolated tests for the shop-only supplement Qianniu login window."""
from __future__ import annotations

import contextlib
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer
import json
from pathlib import Path
import tempfile
import threading
import unittest
from unittest import mock

from miao import browser, qianniu_page_import, schema, server
from miao.db import write_connection


class _FakeManager:
    def __init__(self, role: str = "shop") -> None:
        self.role = role
        self.calls: list[dict] = []
        self.status = {"role": role, "running": False}

    def open_setup_or_login(self, db_path, *, force_setup: bool = False, **kwargs):
        self.calls.append({
            "db_path": Path(db_path),
            "force_setup": bool(force_setup),
            "kwargs": dict(kwargs),
        })
        return {"ok": True, "message": "已打开", "status": dict(self.status)}

    def get_status(self, db_path):
        return dict(self.status)


def _fake_proc(pid: int = 5555) -> mock.MagicMock:
    proc = mock.MagicMock()
    proc.pid = pid
    return proc


class SupplementLoginWindowBrowserTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.db = self.root / "miao.sqlite"
        self.patches = [
            mock.patch.object(browser, "ALIMAMA_ROOT", self.root / "alimama"),
            mock.patch.object(browser, "SYCM_ROOT", self.root / "sycm"),
            mock.patch.object(
                browser, "resolve_browser_binary", return_value=("cft", "/fake/cft")
            ),
        ]
        for patch in self.patches:
            patch.start()
            self.addCleanup(patch.stop)

    def test_fixed_url_matches_qianniu_page_import(self) -> None:
        self.assertEqual(
            browser.QIANNIU_SOLD_PAGE,
            qianniu_page_import.QIANNIU_SOLD_PAGE,
        )
        self.assertEqual(
            browser.QIANNIU_SOLD_PAGE,
            "https://qn.taobao.com/home.htm/trade-platform/tp/sold",
        )

    def test_shop_supplement_opens_only_fixed_qianniu_page(self) -> None:
        manager = browser.ManagedBrowserManager(role="shop")
        with (
            mock.patch.object(
                manager, "start", return_value={"ok": True, "message": "已打开"}
            ) as start,
            mock.patch.object(manager, "_reset_autofill_cooldown") as reset,
        ):
            res = manager.open_setup_or_login(self.db, purpose="supplement")

        self.assertTrue(res["ok"])
        self.assertEqual(
            res["message"],
            "已打开千牛已卖出订单页，请登录店铺号并完成授权后回到本页重新查询",
        )
        start.assert_called_once()
        args, kwargs = start.call_args
        self.assertEqual(args[0], self.db)
        self.assertTrue(kwargs["visible"])
        self.assertEqual(kwargs["urls"], [browser.QIANNIU_SOLD_PAGE])
        self.assertIs(kwargs["restore_session"], False)
        self.assertFalse(any("chrome://extensions" in url for url in kwargs["urls"]))
        self.assertFalse(any("alimama" in url or "sycm" in url for url in kwargs["urls"]))
        reset.assert_called_once_with(self.db)

    def test_normal_shop_login_stays_unchanged(self) -> None:
        manager = browser.ManagedBrowserManager(role="shop")
        with (
            mock.patch.object(
                manager, "start", return_value={"ok": True, "message": "已打开"}
            ) as start,
            mock.patch.object(manager, "_reset_autofill_cooldown"),
        ):
            res = manager.open_setup_or_login(self.db)

        self.assertTrue(res["ok"])
        urls = start.call_args.kwargs["urls"]
        self.assertIn("https://one.alimama.com/index.html", urls)
        self.assertIn("https://sycm.taobao.com/", urls)
        self.assertNotIn(browser.QIANNIU_SOLD_PAGE, urls)
        self.assertNotIn("restore_session", start.call_args.kwargs)

    def _cold_start_command(self, *, purpose: str = "") -> tuple[list[str], Path]:
        manager = browser.ManagedBrowserManager(role="shop")
        profile_dir = browser.get_profile_dir(self.db, role="shop")
        with (
            mock.patch.object(browser, "_has_linux_display", return_value=True),
            mock.patch.object(browser, "_posix_find_profile_pids", return_value=[]),
            mock.patch.object(browser, "_win_find_profile_pids", return_value=[]),
            mock.patch.object(
                manager, "_resolve_binary", return_value=("cft", "/fake/cft")
            ),
            mock.patch.object(
                manager, "_spawn_process", return_value=_fake_proc()
            ) as spawn,
            mock.patch.object(manager, "_wait_process_started", return_value=True),
            mock.patch.object(
                manager, "get_status", return_value={"role": "shop", "running": True}
            ),
            mock.patch.object(manager, "_reset_autofill_cooldown"),
        ):
            if purpose:
                res = manager.open_setup_or_login(self.db, purpose=purpose)
            else:
                res = manager.open_setup_or_login(self.db)
        self.assertTrue(res["ok"])
        spawn.assert_called_once()
        return spawn.call_args.args[0], profile_dir

    def test_supplement_cold_start_launch_args_disable_restore_last_session(self) -> None:
        cmd, profile_dir = self._cold_start_command(purpose="supplement")

        self.assertIn(browser.QIANNIU_SOLD_PAGE, cmd)
        self.assertNotIn("--restore-last-session", cmd)
        self.assertNotIn("--headless=new", cmd)
        prefs = json.loads(
            (profile_dir / "Default" / "Preferences").read_text(encoding="utf-8")
        )
        self.assertEqual(prefs["session"]["restore_on_startup"], 5)

    def test_normal_shop_cold_start_keeps_restore_last_session(self) -> None:
        cmd, profile_dir = self._cold_start_command()

        self.assertIn("--restore-last-session", cmd)
        self.assertIn("https://one.alimama.com/index.html", cmd)
        self.assertIn("https://sycm.taobao.com/", cmd)
        self.assertNotIn(browser.QIANNIU_SOLD_PAGE, cmd)
        prefs = json.loads(
            (profile_dir / "Default" / "Preferences").read_text(encoding="utf-8")
        )
        self.assertEqual(prefs["session"]["restore_on_startup"], 1)

    def test_buyer_login_stays_taobao_only_and_rejects_supplement(self) -> None:
        manager = browser.ManagedBrowserManager(role="buyer")
        with (
            mock.patch.object(
                manager, "start", return_value={"ok": True, "message": "已打开"}
            ) as start,
            mock.patch.object(manager, "_reset_autofill_cooldown"),
        ):
            res = manager.open_setup_or_login(self.db)

        self.assertTrue(res["ok"])
        urls = start.call_args.kwargs["urls"]
        self.assertIn(browser.BUYER_HOME_URL, urls)
        self.assertNotIn(browser.QIANNIU_SOLD_PAGE, urls)
        self.assertFalse(any("alimama.com" in url or "sycm.taobao.com" in url for url in urls))

        with mock.patch.object(manager, "start") as start2:
            rejected = manager.open_setup_or_login(self.db, purpose="supplement")
        self.assertFalse(rejected["ok"])
        self.assertIn("店铺浏览器", rejected["error"])
        start2.assert_not_called()

    def test_unknown_purpose_is_rejected_without_opening_browser(self) -> None:
        manager = browser.ManagedBrowserManager(role="shop")
        with mock.patch.object(manager, "start") as start:
            res = manager.open_setup_or_login(self.db, purpose="anything")
        self.assertFalse(res["ok"])
        self.assertIn("不支持的登录用途", res["error"])
        start.assert_not_called()

    def test_supplement_opens_fixed_page_in_running_visible_instance(self) -> None:
        manager = browser.ManagedBrowserManager(role="shop")
        profile_dir = browser.get_profile_dir(self.db, role="shop")
        with (
            mock.patch.object(manager, "_active_pids", return_value=[4242]),
            mock.patch.object(manager, "_current_mode_visible", return_value=True),
            mock.patch.object(
                manager, "_resolve_binary", return_value=("cft", "/fake/cft")
            ),
            mock.patch.object(browser, "_running_process_uses_cft", return_value=True),
            mock.patch.object(manager, "_spawn_process") as spawn,
            mock.patch.object(
                manager, "get_status", return_value={"role": "shop", "running": True}
            ),
            mock.patch.object(
                manager, "stop", side_effect=AssertionError("不应重启已运行可见实例")
            ),
            mock.patch.object(manager, "_reset_autofill_cooldown"),
        ):
            res = manager.open_setup_or_login(self.db, purpose="supplement")

        self.assertTrue(res["ok"])
        self.assertTrue(res.get("already_running"))
        self.assertEqual(
            res["message"],
            "已打开千牛已卖出订单页，请登录店铺号并完成授权后回到本页重新查询",
        )
        spawn.assert_called_once()
        args, kwargs = spawn.call_args
        self.assertEqual(args[0][0], "/fake/cft")
        self.assertEqual(args[0][1], f"--user-data-dir={profile_dir}")
        self.assertEqual(args[0][2:], [browser.QIANNIU_SOLD_PAGE])
        self.assertTrue(kwargs["visible"])


class BrowserStateRestartReuseTests(unittest.TestCase):
    """Isolated tests for persisted fixed-port reuse after service reconstruction."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.db = self.root / "miao.sqlite"
        self.profile_dir = browser.get_profile_dir(self.db, role="shop")
        self.state_file = self.profile_dir / browser.STATE_FILENAME
        self.patches = [
            mock.patch.object(browser, "ALIMAMA_ROOT", self.root / "alimama"),
            mock.patch.object(browser, "SYCM_ROOT", self.root / "sycm"),
            mock.patch.object(
                browser, "resolve_browser_binary", return_value=("cft", "/fake/cft")
            ),
        ]
        for patch in self.patches:
            patch.start()
            self.addCleanup(patch.stop)

    def _read_state(self) -> dict:
        return json.loads(self.state_file.read_text(encoding="utf-8"))

    def _manager_with_state(
        self, pid: int, debug_port: int
    ) -> browser.ManagedBrowserManager:
        manager = browser.ManagedBrowserManager(role="shop")
        manager._save_persisted_state(
            self.profile_dir, pid, True, debug_port=debug_port
        )
        manager._debug_port = None
        manager._tracked_pid = None
        manager._tracked_profile = None
        return manager

    def _shop_command_line(self, port: int, *, profile: Path | None = None) -> str:
        target = profile or self.profile_dir
        return (
            '"/Applications/Google Chrome for Testing.app/Contents/MacOS/'
            'Google Chrome for Testing" '
            f"--user-data-dir={target} --remote-debugging-port={port} --no-first-run"
        )

    def test_reconstructed_manager_supplement_login_preserves_same_pid_port(self) -> None:
        self._manager_with_state(54529, 58375)
        restarted = browser.ManagedBrowserManager(role="shop")
        self.assertIsNone(restarted._debug_port)
        self.assertIsNone(restarted._tracked_profile)

        with (
            mock.patch.object(browser, "_has_linux_display", return_value=True),
            mock.patch.object(browser, "_posix_find_profile_pids", return_value=[54529]),
            mock.patch.object(browser, "_win_find_profile_pids", return_value=[]),
            mock.patch.object(browser, "_is_pid_alive", return_value=True),
            mock.patch.object(restarted, "_current_mode_visible", return_value=True),
            mock.patch.object(
                restarted, "_resolve_binary", return_value=("cft", "/fake/cft")
            ),
            mock.patch.object(browser, "_running_process_uses_cft", return_value=True),
            mock.patch.object(restarted, "_spawn_process") as spawn,
            mock.patch.object(
                restarted, "get_status", return_value={"role": "shop", "running": True}
            ),
            mock.patch.object(
                restarted, "stop", side_effect=AssertionError("不应重启已运行可见实例")
            ),
            mock.patch.object(restarted, "_reset_autofill_cooldown"),
        ):
            res = restarted.open_setup_or_login(self.db, purpose="supplement")

        self.assertTrue(res["ok"])
        self.assertTrue(res.get("already_running"))
        spawn.assert_called_once()
        state = self._read_state()
        self.assertEqual(state["pid"], 54529)
        self.assertEqual(state["debug_port"], 58375)
        self.assertTrue(state["visible"])
        self.assertEqual(restarted._debug_port, 58375)

    def test_same_pid_show_hide_preserves_port_but_new_pid_or_clear_does_not(self) -> None:
        manager = self._manager_with_state(54529, 58375)
        manager._save_persisted_state(self.profile_dir, 54529, False)
        self.assertEqual(self._read_state()["debug_port"], 58375)
        manager._save_persisted_state(self.profile_dir, 54529, True)
        self.assertEqual(self._read_state()["debug_port"], 58375)

        # 跨 PID：即使内存里仍有旧端口，也不能写入新 PID 的状态。
        manager._debug_port = 58375
        manager._tracked_profile = self.profile_dir
        manager._tracked_pid = 54529
        with mock.patch.object(browser, "_pid_command_lines", return_value=[]):
            manager._save_persisted_state(self.profile_dir, 54530, True)
        state = self._read_state()
        self.assertEqual(state["pid"], 54530)
        self.assertEqual(state["debug_port"], 0)
        self.assertIsNone(manager._debug_port)

        # 显式清空后，后续同 PID 保存不能把旧端口复活。
        manager = self._manager_with_state(54529, 58375)
        manager._debug_port = 58375
        manager._tracked_profile = self.profile_dir
        manager._tracked_pid = 54529
        with mock.patch.object(browser, "_pid_command_lines", return_value=[]):
            manager._save_persisted_state(
                self.profile_dir, 54529, True, debug_port=0
            )
        self.assertEqual(self._read_state()["debug_port"], 0)
        self.assertIsNone(manager._debug_port)
        with mock.patch.object(browser, "_pid_command_lines", return_value=[]):
            manager._save_persisted_state(self.profile_dir, 54529, False)
        self.assertEqual(self._read_state()["debug_port"], 0)

        # 清空 PID 时删除状态文件并清除内存端口。
        manager = self._manager_with_state(54529, 58375)
        manager._debug_port = 58375
        manager._tracked_profile = self.profile_dir
        manager._tracked_pid = 54529
        manager._save_persisted_state(self.profile_dir, None, False)
        self.assertFalse(self.state_file.exists())
        self.assertIsNone(manager._debug_port)

    def test_lost_port_recovers_only_from_verified_shop_launch_args(self) -> None:
        cmd = self._shop_command_line(58375)
        manager = self._manager_with_state(54529, 0)
        with mock.patch.object(
            browser, "_pid_command_lines", return_value=[cmd]
        ) as lines:
            self.assertEqual(manager._resolve_debug_port(self.profile_dir), 58375)
        lines.assert_called_once_with([54529])
        self.assertEqual(manager._debug_port, 58375)

        # 测试环境的 CfT 假路径也按已验证的本店铺实例处理。
        fake_cft = (
            f"/fake/cft --user-data-dir={self.profile_dir} "
            "--remote-debugging-port=58375"
        )
        manager = self._manager_with_state(54529, 0)
        with mock.patch.object(browser, "_pid_command_lines", return_value=[fake_cft]):
            self.assertEqual(manager._resolve_debug_port(self.profile_dir), 58375)

        # _save_persisted_state 也能修复已经丢失的端口。
        manager = self._manager_with_state(54529, 0)
        with mock.patch.object(browser, "_pid_command_lines", return_value=[cmd]):
            manager._save_persisted_state(self.profile_dir, 54529, True)
        self.assertEqual(self._read_state()["debug_port"], 58375)
        self.assertEqual(manager._debug_port, 58375)

        other_profile = self.root / "other_profile"
        bad_lines = (
            self._shop_command_line(58375, profile=other_profile),
            f"/usr/bin/python3 --user-data-dir={self.profile_dir} "
            "--remote-debugging-port=58375",
            '"/Applications/Google Chrome for Testing.app/Contents/MacOS/'
            'Google Chrome for Testing" --type=renderer '
            f"--user-data-dir={self.profile_dir} --remote-debugging-port=58375",
            '"/Applications/Google Chrome for Testing.app/Contents/MacOS/'
            f'Google Chrome for Testing" --user-data-dir={self.profile_dir}',
            '"/Applications/Google Chrome for Testing.app/Contents/MacOS/'
            'Google Chrome for Testing" '
            f"--user-data-dir={self.profile_dir} --remote-debugging-port=58375 "
            "--remote-debugging-port=58376",
            '"/Applications/Google Chrome for Testing.app/Contents/MacOS/'
            f'Google Chrome for Testing" --user-data-dir={self.profile_dir} '
            "--remote-debugging-port=999",
        )
        for line in bad_lines:
            with self.subTest(line=line):
                manager = self._manager_with_state(54529, 0)
                with mock.patch.object(
                    browser, "_pid_command_lines", return_value=[line]
                ):
                    self.assertIsNone(manager._resolve_debug_port(self.profile_dir))
                self.assertIsNone(manager._debug_port)

                manager = self._manager_with_state(54529, 0)
                with mock.patch.object(
                    browser, "_pid_command_lines", return_value=[line]
                ):
                    manager._save_persisted_state(self.profile_dir, 54529, True)
                self.assertEqual(self._read_state()["debug_port"], 0)

        buyer = browser.ManagedBrowserManager(role="buyer")
        buyer_profile = browser.get_profile_dir(self.db, role="buyer")
        buyer._save_persisted_state(buyer_profile, 54529, True, debug_port=0)
        buyer_cmd = self._shop_command_line(58375, profile=buyer_profile)
        with mock.patch.object(browser, "_pid_command_lines", return_value=[buyer_cmd]):
            self.assertIsNone(buyer._resolve_debug_port(buyer_profile))

    def test_cold_start_new_pid_replaces_old_persisted_port(self) -> None:
        self._manager_with_state(54529, 58375)
        manager = browser.ManagedBrowserManager(role="shop")
        with (
            mock.patch.object(browser, "_has_linux_display", return_value=True),
            mock.patch.object(browser, "_posix_find_profile_pids", return_value=[]),
            mock.patch.object(browser, "_win_find_profile_pids", return_value=[]),
            mock.patch.object(
                manager, "_resolve_binary", return_value=("cft", "/fake/cft")
            ),
            mock.patch.object(browser, "_pick_free_local_port", return_value=59001),
            mock.patch.object(
                manager, "_spawn_process", return_value=_fake_proc(5555)
            ) as spawn,
            mock.patch.object(manager, "_wait_process_started", return_value=True),
            mock.patch.object(
                manager, "get_status", return_value={"role": "shop", "running": True}
            ),
            mock.patch.object(manager, "_reset_autofill_cooldown"),
            mock.patch.object(browser, "_pid_command_lines", return_value=[]),
        ):
            res = manager.open_setup_or_login(self.db, purpose="supplement")

        self.assertTrue(res["ok"])
        spawn.assert_called_once()
        state = self._read_state()
        self.assertEqual(state["pid"], 5555)
        self.assertEqual(state["debug_port"], 59001)
        self.assertNotEqual(state["debug_port"], 58375)


class BrowserPortOwnershipHideTests(unittest.TestCase):
    """Isolated real-hide reproductions for PID-owned DevTools ports."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.db = self.root / "miao.sqlite"
        self.profile_dir = browser.get_profile_dir(self.db, role="shop")
        self.state_file = self.profile_dir / browser.STATE_FILENAME
        self.patches = [
            mock.patch.object(browser, "ALIMAMA_ROOT", self.root / "alimama"),
            mock.patch.object(browser, "SYCM_ROOT", self.root / "sycm"),
            mock.patch.object(
                browser, "resolve_browser_binary", return_value=("cft", "/fake/cft")
            ),
        ]
        for patch in self.patches:
            patch.start()
            self.addCleanup(patch.stop)

    def _write_state(self, pid: int, debug_port: int) -> None:
        manager = browser.ManagedBrowserManager(role="shop")
        manager._save_persisted_state(
            self.profile_dir, pid, False, debug_port=debug_port
        )

    def _write_residual_port(self, port: int) -> None:
        self.profile_dir.mkdir(parents=True, exist_ok=True)
        (self.profile_dir / "DevToolsActivePort").write_text(
            f"{port}\n/devtools/browser/stale", encoding="utf-8"
        )

    def _read_state(self) -> dict:
        return json.loads(self.state_file.read_text(encoding="utf-8"))

    def _shop_command_line(self, port: int) -> str:
        return (
            '"/Applications/Google Chrome for Testing.app/Contents/MacOS/'
            'Google Chrome for Testing" '
            f"--user-data-dir={self.profile_dir} "
            f"--remote-debugging-port={port} --no-first-run"
        )

    def _hide(
        self,
        manager: browser.ManagedBrowserManager,
        *,
        active_pids: list[int],
        command_lines: list[str],
    ) -> tuple[dict, list[int]]:
        cleaned: list[int] = []
        with contextlib.ExitStack() as stack:
            stack.enter_context(
                mock.patch.object(
                    browser, "_posix_find_profile_pids", return_value=active_pids
                )
            )
            stack.enter_context(
                mock.patch.object(browser, "_win_find_profile_pids", return_value=[])
            )
            stack.enter_context(
                mock.patch.object(browser, "_is_pid_alive", return_value=True)
            )
            stack.enter_context(
                mock.patch.object(
                    browser, "_pid_command_lines", return_value=command_lines
                )
            )
            stack.enter_context(
                mock.patch.object(manager, "_current_mode_visible", return_value=False)
            )
            stack.enter_context(
                mock.patch.object(
                    manager, "get_status", return_value={"role": "shop", "running": True}
                )
            )
            stack.enter_context(
                mock.patch.object(
                    browser,
                    "cleanup_heavy_tabs",
                    side_effect=lambda port: cleaned.append(port)
                    or {"ok": True, "closed": 0},
                )
            )
            result = manager.hide(self.db, auto_bind=False)
        return result, cleaned

    def test_real_hide_ignores_old_pid_state_and_residual_port(self) -> None:
        self._write_state(111, 41234)
        self._write_residual_port(41234)
        manager = browser.ManagedBrowserManager(role="shop")

        result, cleaned = self._hide(
            manager,
            active_pids=[222],
            command_lines=[self._shop_command_line(41235)],
        )

        self.assertTrue(result["ok"])
        self.assertEqual(cleaned, [41235])
        state = self._read_state()
        self.assertEqual(state["pid"], 222)
        self.assertEqual(state["debug_port"], 41235)

        # Without owned launch args, neither the old state nor the residual file is reused.
        self._write_state(111, 41234)
        self._write_residual_port(41234)
        manager = browser.ManagedBrowserManager(role="shop")
        result, cleaned = self._hide(
            manager, active_pids=[222], command_lines=[]
        )
        self.assertTrue(result["ok"])
        self.assertEqual(cleaned, [])
        state = self._read_state()
        self.assertEqual(state["pid"], 222)
        self.assertEqual(state["debug_port"], 0)

    def test_real_hide_repairs_zero_port_from_active_pid_args_only(self) -> None:
        self._write_state(222, 0)
        self._write_residual_port(41234)
        manager = browser.ManagedBrowserManager(role="shop")

        result, cleaned = self._hide(
            manager,
            active_pids=[222],
            command_lines=[self._shop_command_line(41235)],
        )

        self.assertTrue(result["ok"])
        self.assertEqual(cleaned, [41235])
        state = self._read_state()
        self.assertEqual(state["pid"], 222)
        self.assertEqual(state["debug_port"], 41235)

        # State explicitly has zero for the active PID: refuse cleanup and keep zero.
        self._write_state(222, 0)
        self._write_residual_port(41234)
        manager = browser.ManagedBrowserManager(role="shop")
        result, cleaned = self._hide(
            manager, active_pids=[222], command_lines=[]
        )
        self.assertTrue(result["ok"])
        self.assertEqual(cleaned, [])
        state = self._read_state()
        self.assertEqual(state["pid"], 222)
        self.assertEqual(state["debug_port"], 0)

        # A stale valid port for the same active PID is also superseded by owned argv.
        self._write_state(222, 41234)
        self._write_residual_port(41234)
        manager = browser.ManagedBrowserManager(role="shop")
        result, cleaned = self._hide(
            manager,
            active_pids=[222],
            command_lines=[self._shop_command_line(41235)],
        )
        self.assertTrue(result["ok"])
        self.assertEqual(cleaned, [41235])
        state = self._read_state()
        self.assertEqual(state["pid"], 222)
        self.assertEqual(state["debug_port"], 41235)

    def test_query_acceptance_uses_owned_pair_and_never_residual_port(self) -> None:
        from miao import qianniu_managed_session as qms

        with write_connection(self.db) as conn:
            schema.ensure_miao_schema(conn)
            conn.execute(
                "INSERT INTO miao_settings(key, value_json, updated_at) "
                "VALUES(?, ?, ?)",
                (
                    "managed_browser_config",
                    json.dumps(
                        {
                            "enabled": True,
                            "platform": browser._platform_name(),
                            "bind_instance": "a1b2c3d4",
                        },
                        ensure_ascii=False,
                    ),
                    "2026-12-26T00:00:00+08:00",
                ),
            )
        self._write_state(222, 0)
        self._write_residual_port(41234)
        manager = browser.ManagedBrowserManager(role="shop")
        command_line = self._shop_command_line(41235)
        fetched: list[int] = []

        def fetch(port: int):
            fetched.append(port)
            return [
                {"domain": ".taobao.com", "name": "unb", "value": "x", "path": "/"},
                {"domain": ".taobao.com", "name": "cookie2", "value": "y", "path": "/"},
            ]

        with contextlib.ExitStack() as stack:
            stack.enter_context(
                mock.patch.object(
                    browser,
                    "detect_profile_instance_id",
                    return_value="a1b2c3d4",
                )
            )
            stack.enter_context(
                mock.patch.object(browser, "get_manager", return_value=manager)
            )
            stack.enter_context(
                mock.patch.object(
                    browser, "_posix_find_profile_pids", return_value=[222]
                )
            )
            stack.enter_context(
                mock.patch.object(browser, "_win_find_profile_pids", return_value=[])
            )
            stack.enter_context(
                mock.patch.object(browser, "_is_pid_alive", return_value=True)
            )
            stack.enter_context(
                mock.patch.object(
                    browser, "_pid_command_lines", return_value=[command_line]
                )
            )
            stack.enter_context(
                mock.patch.object(qms, "_fetch_cdp_cookies", side_effect=fetch)
            )
            with self.assertRaises(qms.ManagedSessionError):
                qms.load_managed_shop_cookies(self.db)
            self.assertEqual(fetched, [])

            stack.enter_context(
                mock.patch.object(manager, "_current_mode_visible", return_value=False)
            )
            stack.enter_context(
                mock.patch.object(
                    manager, "get_status", return_value={"role": "shop", "running": True}
                )
            )
            cleaned: list[int] = []
            stack.enter_context(
                mock.patch.object(
                    browser,
                    "cleanup_heavy_tabs",
                    side_effect=lambda port: cleaned.append(port)
                    or {"ok": True, "closed": 0},
                )
            )
            hide_result = manager.hide(self.db, auto_bind=False)
            self.assertTrue(hide_result["ok"])
            self.assertEqual(cleaned, [41235])
            self.assertEqual(self._read_state()["debug_port"], 41235)

            cookies = qms.load_managed_shop_cookies(self.db)
        self.assertEqual(fetched, [41235])
        self.assertEqual(len(cookies), 2)
        self.assertTrue((self.profile_dir / "DevToolsActivePort").is_file())


class SupplementLoginWindowServerTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.db = self.root / "miao.sqlite"
        with write_connection(self.db) as conn:
            schema.ensure_miao_schema(conn)

        self.shop = _FakeManager("shop")
        self.buyer = _FakeManager("buyer")
        self.patches = [
            mock.patch.object(browser, "get_manager", return_value=self.shop),
            mock.patch.object(browser, "get_buyer_manager", return_value=self.buyer),
        ]
        for patch in self.patches:
            patch.start()
            self.addCleanup(patch.stop)

        self.httpd = ThreadingHTTPServer(
            ("127.0.0.1", 0),
            server.make_handler(
                self.db,
                web_dir=self.root / "web",
                repo_root=self.root,
                review_service=mock.Mock(),
                competitor_service=mock.Mock(),
                running_version="test",
            ),
        )
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()
        self.addCleanup(self._stop)
        self.port = self.httpd.server_address[1]

    def _stop(self) -> None:
        self.httpd.shutdown()
        self.httpd.server_close()
        self.thread.join(5)

    def post(self, body: dict) -> tuple[int, dict]:
        conn = HTTPConnection("127.0.0.1", self.port, timeout=5)
        payload = json.dumps(body).encode("utf-8")
        conn.request(
            "POST", "/api/browser/action", body=payload,
            headers={"Content-Type": "application/json"},
        )
        resp = conn.getresponse()
        raw = resp.read().decode("utf-8")
        conn.close()
        return resp.status, json.loads(raw) if raw else {}

    def test_supplement_login_action_forwards_purpose(self) -> None:
        status, payload = self.post(
            {"role": "shop", "action": "login", "purpose": "supplement"}
        )
        self.assertEqual(status, 200)
        self.assertTrue(payload["ok"])
        self.assertEqual(len(self.shop.calls), 1)
        self.assertFalse(self.shop.calls[0]["force_setup"])
        self.assertEqual(self.shop.calls[0]["kwargs"], {"purpose": "supplement"})
        self.assertEqual(self.buyer.calls, [])

    def test_normal_shop_login_does_not_pass_purpose(self) -> None:
        status, payload = self.post({"role": "shop", "action": "login"})
        self.assertEqual(status, 200)
        self.assertTrue(payload["ok"])
        self.assertEqual(len(self.shop.calls), 1)
        self.assertFalse(self.shop.calls[0]["force_setup"])
        self.assertEqual(self.shop.calls[0]["kwargs"], {})

    def test_supplement_purpose_rejects_buyer_non_login_and_urls(self) -> None:
        bad_bodies = [
            {"role": "buyer", "action": "login", "purpose": "supplement"},
            {"role": "shop", "action": "setup", "purpose": "supplement"},
            {"role": "shop", "action": "show", "purpose": "supplement"},
            {"role": "shop", "action": "login", "purpose": "anything"},
            {"role": "shop", "action": "login", "purpose": "supplement",
             "url": "https://example.invalid/"},
            {"role": "shop", "action": "login", "purpose": "supplement",
             "urls": ["https://example.invalid/"]},
        ]
        for body in bad_bodies:
            with self.subTest(body=body):
                status, payload = self.post(body)
                self.assertEqual(status, 400)
                self.assertFalse(payload["ok"])
        self.assertEqual(self.shop.calls, [])
        self.assertEqual(self.buyer.calls, [])


if __name__ == "__main__":
    unittest.main()
