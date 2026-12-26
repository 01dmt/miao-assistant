"""Tests for hooking secondary auto-login recovery into the managed browser."""
from __future__ import annotations

from contextlib import ExitStack
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest import mock

from miao import browser
from miao.schema import ensure_miao_schema


class FakeAutofillRecovery:
    """Minimal stand-in for miao.autofill_recovery."""

    def __init__(self, login_result=None) -> None:
        if login_result is None:
            login_result = {"ok": True, "reason": "recovered"}
        self.attempt_cdp_autofill_login = mock.Mock(return_value=dict(login_result))
        self.reset_cooldown = mock.Mock()
        self.get_cooldown_state = mock.Mock(return_value={})


def _posix_os():
    fake = mock.Mock(wraps=browser.os)
    fake.name = "posix"
    return fake


def _fake_proc(pid: int) -> mock.MagicMock:
    proc = mock.MagicMock()
    proc.pid = pid
    proc.poll.return_value = None
    return proc


class TestAutofillBrowserHook(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.db = self.root / "miao.sqlite3"
        with sqlite3.connect(self.db) as conn:
            ensure_miao_schema(conn)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _set_owned_debug_port(
        self, manager: browser.ManagedBrowserManager, port: int, pid: int = 424242
    ) -> None:
        manager._tracked_pid = pid
        manager._tracked_profile = browser.get_profile_dir(self.db)
        manager._debug_port = port
        manager._debug_port_pid = pid

    # ---- 1. auto_relogin 配置默认值与布尔校验 ----

    def test_auto_relogin_config_default_and_bool_validation(self) -> None:
        default = browser.get_browser_config(self.db)
        self.assertIs(default["auto_relogin"], True)
        buyer_default = browser.get_browser_config(self.db, role="buyer")
        self.assertIs(buyer_default["auto_relogin"], True)

        saved = browser.save_browser_config(self.db, {"auto_relogin": False})
        self.assertIs(saved["auto_relogin"], False)
        self.assertIs(browser.get_browser_config(self.db)["auto_relogin"], False)

        saved_back = browser.save_browser_config(self.db, {"auto_relogin": True})
        self.assertIs(saved_back["auto_relogin"], True)
        self.assertIs(browser.get_browser_config(self.db)["auto_relogin"], True)

        for bad in (0, 1, "true", "false", None, [], {}):
            with self.subTest(bad=bad):
                with self.assertRaises(ValueError) as ctx:
                    browser.save_browser_config(self.db, {"auto_relogin": bad})
                self.assertEqual(str(ctx.exception), "auto_relogin 必须为布尔值")

        # 读取时非布尔脏值按默认 True 处理（严格布尔读取）
        with sqlite3.connect(self.db) as conn:
            conn.execute(
                "UPDATE miao_settings SET value_json = ? WHERE key = ?",
                (
                    json.dumps(
                        {
                            "auto_relogin": "yes",
                            "platform": browser._platform_name(),
                        }
                    ),
                    browser.SETTINGS_KEY,
                ),
            )
        self.assertIs(browser.get_browser_config(self.db)["auto_relogin"], True)

        # get_status 的 config 自然包含 auto_relogin
        manager = browser.ManagedBrowserManager(role="shop")
        with mock.patch.object(manager, "_active_pids", return_value=[]):
            status = manager.get_status(self.db)
        self.assertIs(status["config"]["auto_relogin"], True)

    # ---- 2. attempt_autofill_relogin 成功：刷新快照并更新回灌标记 ----

    def test_attempt_autofill_relogin_success_saves_vault_and_marks_pid(self) -> None:
        browser.save_browser_config(
            self.db,
            {"enabled": True, "browser": "cft", "auto_relogin": True},
        )
        manager = browser.ManagedBrowserManager(role="shop")
        self._set_owned_debug_port(manager, 9222)
        manager._last_error = "旧错误"
        fake = FakeAutofillRecovery({"ok": True, "reason": "recovered"})
        with (
            mock.patch.object(browser, "autofill_recovery", fake),
            mock.patch.object(
                browser, "resolve_browser_binary", return_value=("cft", "/fake/cft")
            ),
            mock.patch.object(manager, "is_running", return_value=True),
            mock.patch.object(manager, "_active_pids", return_value=[424242]),
            mock.patch.object(manager, "_running_pid", return_value=424242),
            mock.patch.object(
                manager, "save_vault_snapshot", return_value={"ok": True}
            ) as mock_save,
        ):
            res = manager.attempt_autofill_relogin(self.db)

        self.assertTrue(res["ok"])
        self.assertTrue(res["vault_saved"])
        self.assertEqual(res["reason"], "recovered")
        fake.attempt_cdp_autofill_login.assert_called_once_with(
            9222, db_path=self.db, role="shop"
        )
        mock_save.assert_called_once_with(self.db)
        self.assertEqual(manager._vault_restored_pid, 424242)
        self.assertEqual(manager._last_error, "")

    # ---- 3. attempt_autofill_relogin 遇到 challenge：写 last_error 且不存快照 ----

    def test_attempt_autofill_relogin_challenge_sets_last_error_without_save(self) -> None:
        browser.save_browser_config(
            self.db,
            {"enabled": True, "browser": "cft", "auto_relogin": True},
        )
        manager = browser.ManagedBrowserManager(role="shop")
        self._set_owned_debug_port(manager, 9333)
        fake = FakeAutofillRecovery(
            {"ok": False, "reason": "challenge", "message": "请完成滑块验证"}
        )
        with (
            mock.patch.object(browser, "autofill_recovery", fake),
            mock.patch.object(
                browser, "resolve_browser_binary", return_value=("cft", "/fake/cft")
            ),
            mock.patch.object(manager, "is_running", return_value=True),
            mock.patch.object(manager, "_active_pids", return_value=[424242]),
            mock.patch.object(manager, "save_vault_snapshot") as mock_save,
        ):
            res = manager.attempt_autofill_relogin(self.db)

        self.assertFalse(res["ok"])
        self.assertEqual(res["reason"], "challenge")
        self.assertEqual(manager._last_error, "请完成滑块验证")
        mock_save.assert_not_called()
        self.assertIsNone(manager._vault_restored_pid)

        # 没有 message 时回退到默认中文提示
        fake_default = FakeAutofillRecovery({"ok": False, "reason": "challenge"})
        manager._last_error = ""
        with (
            mock.patch.object(browser, "autofill_recovery", fake_default),
            mock.patch.object(
                browser, "resolve_browser_binary", return_value=("cft", "/fake/cft")
            ),
            mock.patch.object(manager, "is_running", return_value=True),
            mock.patch.object(manager, "_active_pids", return_value=[424242]),
            mock.patch.object(manager, "save_vault_snapshot") as mock_save2,
        ):
            res_default = manager.attempt_autofill_relogin(self.db)
        self.assertFalse(res_default["ok"])
        self.assertEqual(
            manager._last_error, "检测到滑块或安全验证，请打开登录窗手动完成验证"
        )
        mock_save2.assert_not_called()

    # ---- 4. 前置门控：auto_relogin=False / 非 CfT / 无 CDP 端口时跳过 ----

    def test_attempt_autofill_relogin_gates_skip_without_cdp(self) -> None:
        manager = browser.ManagedBrowserManager(role="shop")
        manager._debug_port = 9222
        fake = FakeAutofillRecovery()

        # auto_relogin=False
        browser.save_browser_config(
            self.db, {"enabled": True, "browser": "cft", "auto_relogin": False}
        )
        with (
            mock.patch.object(browser, "autofill_recovery", fake),
            mock.patch.object(
                browser, "resolve_browser_binary", return_value=("cft", "/fake/cft")
            ),
            mock.patch.object(manager, "is_running", return_value=True),
            mock.patch.object(manager, "save_vault_snapshot") as mock_save,
        ):
            res_disabled = manager.attempt_autofill_relogin(self.db)
        self.assertTrue(res_disabled.get("skipped"))
        self.assertFalse(res_disabled["ok"])
        fake.attempt_cdp_autofill_login.assert_not_called()
        mock_save.assert_not_called()

        # 非 CfT
        browser.save_browser_config(
            self.db, {"enabled": True, "browser": "chrome", "auto_relogin": True}
        )
        with (
            mock.patch.object(browser, "autofill_recovery", fake),
            mock.patch.object(
                browser, "resolve_browser_binary", return_value=("chrome", "/bin/chrome")
            ),
            mock.patch.object(manager, "is_running", return_value=True),
        ):
            res_non_cft = manager.attempt_autofill_relogin(self.db)
        self.assertTrue(res_non_cft.get("skipped"))
        self.assertEqual(res_non_cft["reason"], "not_cft")
        fake.attempt_cdp_autofill_login.assert_not_called()

        # autofill_recovery 缺失
        browser.save_browser_config(
            self.db, {"enabled": True, "browser": "cft", "auto_relogin": True}
        )
        with mock.patch.object(browser, "autofill_recovery", None):
            res_no_module = manager.attempt_autofill_relogin(self.db)
        self.assertTrue(res_no_module.get("skipped"))

        # 拿不到有效 debug_port
        manager._debug_port = None
        with (
            mock.patch.object(browser, "autofill_recovery", fake),
            mock.patch.object(
                browser, "resolve_browser_binary", return_value=("cft", "/fake/cft")
            ),
            mock.patch.object(manager, "is_running", return_value=True),
            mock.patch.object(browser, "_read_devtools_active_port", return_value=None),
        ):
            res_no_port = manager.attempt_autofill_relogin(self.db)
        self.assertTrue(res_no_port.get("skipped"))
        self.assertEqual(res_no_port["reason"], "no_debug_port")
        fake.attempt_cdp_autofill_login.assert_not_called()

        # 未运行
        manager._debug_port = 9222
        with (
            mock.patch.object(browser, "autofill_recovery", fake),
            mock.patch.object(
                browser, "resolve_browser_binary", return_value=("cft", "/fake/cft")
            ),
            mock.patch.object(manager, "is_running", return_value=False),
        ):
            res_not_running = manager.attempt_autofill_relogin(self.db)
        self.assertTrue(res_not_running.get("skipped"))
        self.assertEqual(res_not_running["reason"], "not_running")
        fake.attempt_cdp_autofill_login.assert_not_called()

    # ---- 5. ensure_ready_for_collection：一级快照与二级恢复的触发条件 ----

    def _running_manager(
        self,
        *,
        auto_relogin: bool = True,
        vault_account: str = "miao_shop_managed",
    ) -> browser.ManagedBrowserManager:
        cfg = {
            "enabled": True,
            "browser": "cft",
            "auto_relogin": auto_relogin,
            "bind_instance": "deadbeef",
            "vault_account": vault_account,
        }
        browser.save_browser_config(self.db, cfg)
        manager = browser.ManagedBrowserManager(role="shop")
        manager._tracked_pid = 424242
        manager._tracked_profile = browser.get_profile_dir(self.db)
        manager._debug_port = 9222
        manager._debug_port_pid = 424242
        return manager

    def _patch_running_env(
        self, manager: browser.ManagedBrowserManager, restore_result: dict
    ) -> tuple[ExitStack, mock.MagicMock]:
        stack = ExitStack()
        self.addCleanup(stack.close)
        stack.enter_context(mock.patch.object(browser, "os", _posix_os()))
        stack.enter_context(
            mock.patch.object(
                browser, "resolve_browser_binary", return_value=("cft", "/fake/cft")
            )
        )
        stack.enter_context(
            mock.patch.object(browser, "_running_process_uses_cft", return_value=True)
        )
        stack.enter_context(
            mock.patch.object(
                browser,
                "inspect_profile_extension",
                return_value={"installed": True, "enabled": True},
            )
        )
        stack.enter_context(
            mock.patch.object(manager, "_active_pids", return_value=[424242])
        )
        stack.enter_context(
            mock.patch.object(
                manager, "_maybe_persist_instance_binding", return_value="deadbeef"
            )
        )
        stack.enter_context(
            mock.patch.object(
                manager, "restore_vault_snapshot", return_value=restore_result
            )
        )
        attempt = stack.enter_context(
            mock.patch.object(
                manager,
                "attempt_autofill_relogin",
                return_value={"ok": True, "reason": "recovered", "vault_saved": True},
            )
        )
        return stack, attempt

    def test_ensure_ready_primary_restore_success_skips_secondary(self) -> None:
        manager = self._running_manager()
        _stack, attempt = self._patch_running_env(
            manager, {"ok": True, "restored": True, "vault_account": "miao_shop_managed"}
        )
        wake = manager.ensure_ready_for_collection(self.db)
        self.assertTrue(wake["ready"])
        self.assertTrue(wake["vault_restored"])
        self.assertEqual(manager._vault_restored_pid, 424242)
        attempt.assert_not_called()
        self.assertNotIn("autofill_relogin", wake)

    def test_ensure_ready_primary_restore_failure_triggers_secondary(self) -> None:
        manager = self._running_manager()
        _stack, attempt = self._patch_running_env(
            manager, {"ok": False, "error": "snapshot expired"}
        )
        wake = manager.ensure_ready_for_collection(self.db)
        self.assertTrue(wake["ready"])
        self.assertFalse(wake["vault_restored"])
        attempt.assert_called_once_with(self.db)
        self.assertEqual(
            wake["autofill_relogin"],
            {"ok": True, "reason": "recovered", "vault_saved": True},
        )

    def test_ensure_ready_recover_login_triggers_secondary_even_after_success(self) -> None:
        manager = self._running_manager()
        _stack, attempt = self._patch_running_env(
            manager, {"ok": True, "restored": True, "vault_account": "miao_shop_managed"}
        )
        wake = manager.ensure_ready_for_collection(self.db, recover_login=True)
        self.assertTrue(wake["ready"])
        self.assertTrue(wake["vault_restored"])
        attempt.assert_called_once_with(self.db)
        self.assertIn("autofill_relogin", wake)

        # 未配置 vault_account 时显式 recover_login=True 仍触发二级恢复
        manager2 = self._running_manager(vault_account="")
        _stack2, attempt2 = self._patch_running_env(manager2, {"ok": False})
        wake2 = manager2.ensure_ready_for_collection(self.db, recover_login=True)
        self.assertTrue(wake2["ready"])
        attempt2.assert_called_once_with(self.db)

    def test_ensure_ready_auto_relogin_false_never_triggers_secondary(self) -> None:
        manager = self._running_manager(auto_relogin=False)
        _stack, attempt = self._patch_running_env(
            manager, {"ok": False, "error": "snapshot expired"}
        )
        wake = manager.ensure_ready_for_collection(self.db, recover_login=True)
        self.assertTrue(wake["ready"])
        self.assertFalse(wake["vault_restored"])
        attempt.assert_not_called()
        self.assertNotIn("autofill_relogin", wake)

    def _patch_cold_wake_env(
        self, manager: browser.ManagedBrowserManager, restore_result: dict
    ) -> tuple[ExitStack, mock.MagicMock]:
        stack = ExitStack()
        self.addCleanup(stack.close)
        stack.enter_context(mock.patch.object(browser, "os", _posix_os()))
        stack.enter_context(
            mock.patch.object(
                browser, "resolve_browser_binary", return_value=("cft", "/fake/cft")
            )
        )
        stack.enter_context(
            mock.patch.object(
                browser,
                "inspect_profile_extension",
                return_value={"installed": True, "enabled": True},
            )
        )
        stack.enter_context(
            mock.patch.object(browser, "_resolve_extension_unpacked_dir", return_value=None)
        )
        stack.enter_context(mock.patch.object(manager, "_active_pids", return_value=[]))
        stack.enter_context(
            mock.patch.object(
                manager, "start", return_value={"ok": True, "pid": 424242}
            )
        )
        stack.enter_context(mock.patch.object(browser.time, "sleep"))
        stack.enter_context(mock.patch.object(manager, "_process_alive", return_value=True))
        stack.enter_context(
            mock.patch.object(
                manager, "_maybe_persist_instance_binding", return_value="deadbeef"
            )
        )
        stack.enter_context(
            mock.patch.object(
                manager, "_confirm_restore_instance_id", return_value="deadbeef"
            )
        )
        stack.enter_context(
            mock.patch.object(manager, "_running_pid", return_value=424242)
        )
        stack.enter_context(
            mock.patch.object(
                manager, "restore_vault_snapshot", return_value=restore_result
            )
        )
        attempt = stack.enter_context(
            mock.patch.object(
                manager,
                "attempt_autofill_relogin",
                return_value={"ok": True, "reason": "recovered", "vault_saved": True},
            )
        )
        return stack, attempt

    def test_ensure_ready_cold_wake_secondary_trigger_conditions(self) -> None:
        manager = self._running_manager()
        _stack, attempt = self._patch_cold_wake_env(
            manager, {"ok": True, "restored": True, "vault_account": "miao_shop_managed"}
        )
        wake = manager.ensure_ready_for_collection(self.db)
        self.assertTrue(wake["woke_up"])
        self.assertTrue(wake["vault_restored"])
        attempt.assert_not_called()

        manager2 = self._running_manager()
        _stack2, attempt2 = self._patch_cold_wake_env(
            manager2, {"ok": False, "error": "snapshot invalid"}
        )
        wake2 = manager2.ensure_ready_for_collection(self.db)
        self.assertTrue(wake2["woke_up"])
        self.assertFalse(wake2["vault_restored"])
        attempt2.assert_called_once_with(self.db)
        self.assertIn("autofill_relogin", wake2)

        manager3 = self._running_manager()
        _stack3, attempt3 = self._patch_cold_wake_env(
            manager3, {"ok": True, "restored": True, "vault_account": "miao_shop_managed"}
        )
        wake3 = manager3.ensure_ready_for_collection(self.db, recover_login=True)
        self.assertTrue(wake3["woke_up"])
        attempt3.assert_called_once_with(self.db)

    # ---- 6. hide() 成功后清除二级恢复冷却 ----

    def test_hide_success_resets_autofill_cooldown(self) -> None:
        browser.save_browser_config(
            self.db,
            {
                "enabled": True,
                "browser": "cft",
                "idle_release": True,
                "bind_instance": "deadbeef",
            },
        )
        manager = browser.ManagedBrowserManager(role="shop")
        profile_dir = browser.get_profile_dir(self.db)
        manager._proc = _fake_proc(666666)
        manager._tracked_pid = 666666
        manager._tracked_profile = profile_dir
        manager._visible = True
        fake = FakeAutofillRecovery()
        with (
            mock.patch.object(browser, "autofill_recovery", fake),
            mock.patch.object(browser, "os", _posix_os()),
            mock.patch.object(browser, "_is_pid_alive", return_value=True),
            mock.patch.object(browser, "_posix_find_profile_pids", return_value=[]),
            mock.patch.object(
                browser, "resolve_browser_binary", return_value=("cft", "/fake/cft")
            ),
            mock.patch.object(
                manager, "_maybe_persist_instance_binding", return_value="deadbeef"
            ),
            mock.patch.object(
                manager, "save_vault_snapshot", return_value={"ok": True}
            ) as mock_save,
            mock.patch.object(manager, "stop", return_value={"ok": True}),
            mock.patch.object(manager, "get_status", return_value={"role": "shop"}),
        ):
            res = manager.hide(self.db, auto_bind=True)

        self.assertTrue(res["ok"])
        self.assertTrue(res["vault_saved"])
        mock_save.assert_called_once_with(self.db, instance_id="deadbeef")
        fake.reset_cooldown.assert_called_once_with(self.db, role="shop")

    def test_open_setup_or_login_resets_autofill_cooldown(self) -> None:
        browser.save_browser_config(self.db, {"enabled": True, "browser": "chrome"})
        manager = browser.ManagedBrowserManager(role="shop")
        fake = FakeAutofillRecovery()
        with (
            mock.patch.object(browser, "autofill_recovery", fake),
            mock.patch.object(
                browser, "resolve_browser_binary", return_value=("chrome", "/bin/chrome")
            ),
            mock.patch.object(
                manager, "start", return_value={"ok": True, "pid": 424242}
            ),
        ):
            res = manager.open_setup_or_login(self.db)
        self.assertTrue(res["ok"])
        fake.reset_cooldown.assert_called_once_with(self.db, role="shop")


if __name__ == "__main__":
    unittest.main()
