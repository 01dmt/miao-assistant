"""Tests for Linux desktop and headless container browser support."""
from __future__ import annotations

from contextlib import contextmanager
import os
from pathlib import Path
import sqlite3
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
                mock.patch.object(browser, "_has_linux_headless_egl_gpu", return_value=False),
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
            self.assertIn("--screen-info={1600x960}", args)
            self.assertIn("--disable-gpu", args)
            self.assertIn("--lang=zh-CN", args)
            self.assertIn("--password-store=basic", args)
            self.assertIn("--no-sandbox", args)
            self.assertIn("--disable-dev-shm-usage", args)
            self.assertNotIn("--use-mock-keychain", args)
            self.assertIn(f"--load-extension={ext}", args)

    def test_linux_headless_uses_angle_egl_when_dri_gpu_available(self):
        with tempfile.TemporaryDirectory() as tmp:
            prof = Path(tmp) / "browser_profile_buyer"
            with (
                mock.patch.object(browser.sys, "platform", "linux"),
                mock.patch.object(browser.os, "name", "posix"),
                mock.patch.object(browser, "_is_linux_container_or_root", return_value=True),
                mock.patch.object(browser, "_has_linux_headless_egl_gpu", return_value=True),
            ):
                args = browser.build_launch_args(
                    "/data/cft/chrome",
                    prof,
                    browser_id="cft",
                    visible=False,
                    role="buyer",
                )
            self.assertIn("--headless=new", args)
            self.assertIn("--screen-info={1600x960}", args)
            self.assertNotIn("--disable-gpu", args)
            self.assertIn("--use-gl=angle", args)
            self.assertIn("--use-angle=gl-egl", args)
            self.assertIn("--ignore-gpu-blocklist", args)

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

    def test_linux_buyer_collect_keeps_visible_login_window_open(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "miao.sqlite3"
            mgr = browser.ManagedBrowserManager(role="buyer")
            profile_dir = browser.get_profile_dir(db, role="buyer")
            browser.save_browser_config(
                db, {"enabled": True, "browser": "chrome", "idle_release": True}, role="buyer"
            )
            old_pid = 611111
            mgr._proc = mock.MagicMock(pid=old_pid)
            mgr._proc.poll.return_value = None
            mgr._tracked_pid = old_pid
            mgr._tracked_profile = profile_dir
            mgr._visible = True
            mgr._save_persisted_state(profile_dir, old_pid, True)
            with (
                mock.patch.object(browser.sys, "platform", "linux"),
                mock.patch.object(browser.os, "name", "posix"),
                mock.patch.object(mgr, "_active_pids", return_value=[old_pid]),
                mock.patch.object(mgr, "stop") as stop,
                mock.patch.object(mgr, "start") as start,
            ):
                result = mgr.ensure_ready_for_collection(db)
            self.assertFalse(result["ready"])
            self.assertTrue(result["managed"])
            self.assertFalse(result["woke_up"])
            self.assertEqual(result["pid"], old_pid)
            self.assertIn("买家登录窗正在打开", result["error"])
            self.assertIn("我已登录完成", result["error"])
            stop.assert_not_called()
            start.assert_not_called()

    def test_linux_buyer_collect_migrates_non_visible_legacy_process_to_headless(self):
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
            mgr._visible = False
            mgr._save_persisted_state(profile_dir, old_pid, False)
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
                    "_pid_command_lines",
                    return_value=[f"/fake/chrome --user-data-dir={profile_dir}"],
                ),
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
            stop_mock.assert_called_once_with(db, reason="sync_cleanup", save_vault=False)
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
                mock.patch.object(browser, "_buyer_sync_source_identity_error", return_value=None),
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

    def test_sync_from_bridge_buyer_rejects_merchant_uid_before_cookie_export(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "miao.sqlite3"
            mgr = browser.ManagedBrowserManager(role="buyer")
            with (
                mock.patch.object(browser, "_discover_online_bridge_instances", return_value=["abcd1234"]),
                mock.patch.object(
                    browser, "collect_merchant_instances", return_value=set(),
                ),
                mock.patch(
                    "miao.competitors.CompetitorService._known_merchant_identities",
                    return_value=(set(), {"shop-uid-123"}),
                ),
                mock.patch(
                    "miao.competitor_source.probe_buyer_identity",
                    return_value={"uid": "shop-uid-123", "nick": "某店铺"},
                ),
                mock.patch.object(
                    browser, "_run_bridge_account_cmd", return_value=(0, "saved"),
                ) as cmd_mock,
                mock.patch.object(mgr, "start") as start_mock,
                mock.patch.object(mgr, "get_status", return_value={"ok": True}),
            ):
                res = mgr.sync_from_bridge(db, idle_release=True)
            self.assertFalse(res["ok"])
            self.assertEqual(res["code"], "buyer_identity_conflict")
            self.assertEqual(
                res["error"], "来源浏览器当前登录的是商家店铺账号，请使用独立个人买家号"
            )
            cmd_mock.assert_not_called()
            start_mock.assert_not_called()
            cfg = browser.get_browser_config(db, role="buyer")
            self.assertFalse(cfg.get("enabled"))

    def test_sync_from_bridge_buyer_rejects_merchant_nick_before_cookie_export(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "miao.sqlite3"
            mgr = browser.ManagedBrowserManager(role="buyer")
            with (
                mock.patch.object(browser, "_discover_online_bridge_instances", return_value=["abcd1234"]),
                mock.patch.object(
                    browser, "collect_merchant_instances", return_value=set(),
                ),
                mock.patch(
                    "miao.competitors.CompetitorService._known_merchant_identities",
                    return_value=(set(), set()),
                ),
                mock.patch(
                    "miao.competitors.CompetitorService._known_merchant_names",
                    return_value={"商家旗舰店"},
                ),
                mock.patch(
                    "miao.competitor_source.probe_buyer_identity",
                    return_value={"uid": "personal-uid", "nick": "商家旗舰店"},
                ),
                mock.patch.object(
                    browser, "_run_bridge_account_cmd", return_value=(0, "saved"),
                ) as cmd_mock,
                mock.patch.object(mgr, "get_status", return_value={"ok": True}),
            ):
                res = mgr.sync_from_bridge(db, idle_release=True)
            self.assertFalse(res["ok"])
            self.assertEqual(res["code"], "buyer_identity_conflict")
            cmd_mock.assert_not_called()

    def test_sync_from_bridge_reports_stop_failure(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "miao.sqlite3"
            mgr = browser.ManagedBrowserManager(role="shop")
            with (
                mock.patch.object(browser, "_discover_online_bridge_instances", return_value=["abcd1234"]),
                mock.patch.object(browser, "_run_bridge_account_cmd", return_value=(0, "saved")),
                mock.patch.object(mgr, "start", return_value={"ok": True}),
                mock.patch.object(mgr, "_wait_for_instance_id", return_value="cafe9999"),
                mock.patch.object(mgr, "restore_vault_snapshot", return_value={"ok": True}),
                mock.patch.object(
                    mgr, "stop", return_value={"ok": False, "error": "旧进程未能退出"},
                ) as stop_mock,
                mock.patch.object(mgr, "get_status", return_value={"ok": True}),
            ):
                res = mgr.sync_from_bridge(db, idle_release=True)
            self.assertFalse(res["ok"])
            self.assertIn("旧进程未能退出", res["error"])
            stop_mock.assert_called_once_with(db, reason="sync_cleanup", save_vault=False)

    def test_sync_from_bridge_buyer_fails_closed_when_identity_db_unreadable(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "miao.sqlite3"
            browser.save_browser_config(db, {"enabled": False}, role="buyer")
            mgr = browser.ManagedBrowserManager(role="buyer")
            with (
                mock.patch.object(browser, "_discover_online_bridge_instances", return_value=["abcd1234"]),
                mock.patch.object(
                    browser, "read_connection",
                    side_effect=sqlite3.OperationalError("synthetic db failure"),
                ),
                mock.patch.object(browser, "_run_bridge_account_cmd") as cmd_mock,
                mock.patch.object(mgr, "start") as start_mock,
                mock.patch.object(mgr, "get_status", return_value={"ok": True}),
            ):
                res = mgr.sync_from_bridge(db, idle_release=True)
            self.assertFalse(res["ok"])
            self.assertEqual(res["code"], "internal_error")
            self.assertEqual(res["error"], "无法读取商家账号信息以完成隔离核验，已拒绝导入")
            cmd_mock.assert_not_called()
            start_mock.assert_not_called()
            cfg = browser.get_browser_config(db, role="buyer")
            self.assertFalse(cfg.get("enabled"))
            self.assertEqual(cfg.get("bind_instance"), "")

    def test_sync_from_bridge_buyer_post_import_conflict_rejects_and_cleans(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "miao.sqlite3"
            mgr = browser.ManagedBrowserManager(role="buyer")
            identity_calls = []

            def fake_identity(_db, inst):
                identity_calls.append(inst)
                if inst == "abcd1234":
                    return None
                return {
                    "code": "buyer_identity_conflict",
                    "error": "导入后发现商家账号",
                }

            with (
                mock.patch.object(browser, "_discover_online_bridge_instances", return_value=["abcd1234"]),
                mock.patch.object(browser, "_buyer_sync_source_identity_error", side_effect=fake_identity),
                mock.patch.object(browser, "_run_bridge_account_cmd", return_value=(0, "ok")) as cmd_mock,
                mock.patch.object(mgr, "start", return_value={"ok": True}),
                mock.patch.object(mgr, "_wait_for_instance_id", return_value="cafe9999"),
                mock.patch.object(mgr, "stop", return_value={"ok": True}) as stop_mock,
                mock.patch.object(mgr, "get_status", return_value={"ok": True}),
                mock.patch.object(browser.time, "sleep", return_value=None),
            ):
                res = mgr.sync_from_bridge(db, idle_release=False)
            self.assertFalse(res["ok"])
            self.assertEqual(res["code"], "buyer_identity_conflict")
            self.assertEqual(identity_calls, ["abcd1234", "cafe9999"])
            stop_mock.assert_called_once_with(db, reason="sync_cleanup", save_vault=False)
            rm_calls = [
                call for call in cmd_mock.call_args_list
                if call.args[0] == "cafe9999" and call.args[1][:1] == ["rm"]
            ]
            self.assertGreaterEqual(len(rm_calls), 2)
            cfg = browser.get_browser_config(db, role="buyer")
            self.assertFalse(cfg.get("enabled"))
            self.assertEqual(cfg.get("bind_instance"), "")

    def test_sync_from_bridge_buyer_identity_probe_fails_closed_on_table_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "miao.sqlite3"
            browser.save_browser_config(db, {"enabled": False}, role="buyer")
            mgr = browser.ManagedBrowserManager(role="buyer")
            real_read_connection = browser.read_connection
            calls = {"n": 0}

            @contextmanager
            def flaky_read_connection(path, **kwargs):
                calls["n"] += 1
                if calls["n"] == 1:
                    # 第一次是预检读取，必须正常通过。
                    with real_read_connection(path, **kwargs) as conn:
                        yield conn
                    return
                raise sqlite3.OperationalError("synthetic merchant table failure")

            with (
                mock.patch.object(
                    browser, "read_connection", side_effect=flaky_read_connection,
                ),
                mock.patch.object(
                    browser, "_discover_online_bridge_instances",
                    return_value=["abcd1234"],
                ),
                mock.patch.object(browser, "_run_bridge_account_cmd") as cmd_mock,
                mock.patch.object(mgr, "start") as start_mock,
                mock.patch.object(mgr, "get_status", return_value={"ok": True}),
            ):
                res = mgr.sync_from_bridge(db, idle_release=True)
            self.assertFalse(res["ok"])
            self.assertEqual(res["code"], "internal_error")
            self.assertEqual(
                res["error"], "无法读取商家账号信息以完成隔离核验，已拒绝导入"
            )
            self.assertGreaterEqual(calls["n"], 2)
            cmd_mock.assert_not_called()
            start_mock.assert_not_called()

    def test_collect_merchant_instances_strict_raises_on_table_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "miao.sqlite3"
            browser.save_browser_config(db, {"enabled": False}, role="buyer")
            with mock.patch.object(
                browser, "read_connection",
                side_effect=sqlite3.OperationalError("synthetic db failure"),
            ):
                self.assertEqual(browser.collect_merchant_instances(db), set())
                with self.assertRaises(sqlite3.OperationalError):
                    browser.collect_merchant_instances(db, strict=True)

    def test_sync_from_bridge_buyer_post_import_conflict_purges_written_cookies(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "miao.sqlite3"
            mgr = browser.ManagedBrowserManager(role="buyer")
            profile_dir = browser.get_profile_dir(db, role="buyer")
            cookie_files = [
                profile_dir / "Default" / "Cookies",
                profile_dir / "Default" / "Cookies-journal",
                profile_dir / "Default" / "Cookies-wal",
                profile_dir / "Default" / "Cookies-shm",
                profile_dir / "Default" / "Network" / "Cookies",
                profile_dir / "Default" / "Network" / "Cookies-journal",
                profile_dir / "Default" / "Network" / "Cookies-wal",
                profile_dir / "Default" / "Network" / "Cookies-shm",
            ]
            for path in cookie_files:
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(b"rejected merchant cookie")
            keep_file = profile_dir / "Default" / "Preferences"
            keep_file.write_text("{}", encoding="utf-8")

            def fake_identity(_db, inst):
                if inst == "abcd1234":
                    return None
                return {
                    "code": "buyer_identity_conflict",
                    "error": "导入后发现商家账号",
                }

            with (
                mock.patch.object(
                    browser, "_discover_online_bridge_instances",
                    return_value=["abcd1234"],
                ),
                mock.patch.object(
                    browser, "_buyer_sync_source_identity_error",
                    side_effect=fake_identity,
                ),
                mock.patch.object(browser, "_run_bridge_account_cmd", return_value=(0, "ok")),
                mock.patch.object(mgr, "start", return_value={"ok": True}),
                mock.patch.object(mgr, "_wait_for_instance_id", return_value="cafe9999"),
                mock.patch.object(mgr, "stop", return_value={"ok": True}) as stop_mock,
                mock.patch.object(mgr, "get_status", return_value={"ok": True}),
                mock.patch.object(browser.time, "sleep", return_value=None),
            ):
                res = mgr.sync_from_bridge(db, idle_release=False)
            self.assertFalse(res["ok"])
            self.assertEqual(res["code"], "buyer_identity_conflict")
            stop_mock.assert_called_once_with(db, reason="sync_cleanup", save_vault=False)
            for path in cookie_files:
                self.assertFalse(path.exists(), f"cookie file not purged: {path}")
            self.assertTrue(keep_file.is_file())
            self.assertNotIn("cleanup_error", res)

    def test_sync_from_bridge_buyer_stop_failure_rolls_back_config(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "miao.sqlite3"
            browser.save_browser_config(db, {"enabled": False}, role="buyer")
            mgr = browser.ManagedBrowserManager(role="buyer")
            with (
                mock.patch.object(browser, "_discover_online_bridge_instances", return_value=["abcd1234"]),
                mock.patch.object(browser, "_buyer_sync_source_identity_error", return_value=None),
                mock.patch.object(browser, "_run_bridge_account_cmd", return_value=(0, "ok")),
                mock.patch.object(mgr, "start", return_value={"ok": True}),
                mock.patch.object(mgr, "_wait_for_instance_id", return_value="cafe9999"),
                mock.patch.object(mgr, "stop", return_value={"ok": False, "error": "旧进程未能退出"}),
                mock.patch.object(mgr, "get_status", return_value={"ok": True, "role": "buyer"}),
                mock.patch.object(browser.time, "sleep", return_value=None),
            ):
                res = mgr.sync_from_bridge(db, idle_release=True)
            self.assertFalse(res["ok"])
            self.assertIn("旧进程未能退出", res["error"])
            self.assertEqual(res["status"], {"ok": True, "role": "buyer"})
            cfg = browser.get_browser_config(db, role="buyer")
            self.assertFalse(cfg.get("enabled"))
            self.assertEqual(cfg.get("bind_instance"), "")

    def test_sync_from_bridge_buyer_post_import_conflict_stop_failure_purges_and_disables(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "miao.sqlite3"
            browser.save_browser_config(
                db, {"enabled": True, "bind_instance": "cafe9999"}, role="buyer",
            )
            mgr = browser.ManagedBrowserManager(role="buyer")
            profile_dir = browser.get_profile_dir(db, role="buyer")
            cookie_file = profile_dir / "Default" / "Cookies"
            cookie_file.parent.mkdir(parents=True, exist_ok=True)
            cookie_file.write_bytes(b"rejected merchant cookie")
            status_snapshot: dict[str, object] = {}

            def fake_identity(_db, inst):
                if inst == "abcd1234":
                    return None
                return {
                    "code": "buyer_identity_conflict",
                    "error": "导入后发现商家账号",
                }

            def fake_status(path):
                status_snapshot["enabled"] = browser.get_browser_config(
                    path, role="buyer",
                )["enabled"]
                return {"ok": True, "role": "buyer"}

            with (
                mock.patch.object(
                    browser, "_discover_online_bridge_instances",
                    return_value=["abcd1234"],
                ),
                mock.patch.object(
                    browser, "_buyer_sync_source_identity_error",
                    side_effect=fake_identity,
                ),
                mock.patch.object(browser, "_run_bridge_account_cmd", return_value=(0, "ok")),
                mock.patch.object(mgr, "start", return_value={"ok": True}),
                mock.patch.object(mgr, "_wait_for_instance_id", return_value="cafe9999"),
                mock.patch.object(
                    mgr, "stop",
                    return_value={"ok": False, "error": "旧进程未能退出"},
                ) as stop_mock,
                mock.patch.object(mgr, "get_status", side_effect=fake_status),
                mock.patch.object(browser.time, "sleep", return_value=None),
            ):
                res = mgr.sync_from_bridge(db, idle_release=False)
            self.assertFalse(res["ok"])
            self.assertEqual(res["code"], "buyer_identity_conflict")
            stop_mock.assert_called_once_with(db, reason="sync_cleanup", save_vault=False)
            self.assertIn("旧进程未能退出", res.get("cleanup_error", ""))
            self.assertFalse(cookie_file.exists())
            cfg = browser.get_browser_config(db, role="buyer")
            self.assertFalse(cfg.get("enabled"))
            self.assertEqual(res["status"], {"ok": True, "role": "buyer"})
            # 状态必须在停用配置落盘之后读取，确保返回最新 enabled=False。
            self.assertIs(status_snapshot.get("enabled"), False)

    def test_stop_save_vault_flag_controls_snapshot(self):
        for save_vault in (False, True):
            with self.subTest(save_vault=save_vault):
                with tempfile.TemporaryDirectory() as tmp:
                    db = Path(tmp) / "miao.sqlite3"
                    mgr = browser.ManagedBrowserManager(role="shop")
                    profile_dir = browser.get_profile_dir(db, role="shop")
                    pid = 644444
                    mgr._proc = mock.MagicMock(pid=pid)
                    mgr._proc.poll.return_value = None
                    mgr._tracked_pid = pid
                    mgr._tracked_profile = profile_dir
                    mgr._save_persisted_state(profile_dir, pid, False)
                    calls = {"n": 0}

                    def fake_active_pids(_profile):
                        calls["n"] += 1
                        return [pid] if calls["n"] == 1 else []

                    with (
                        mock.patch.object(mgr, "_active_pids", side_effect=fake_active_pids),
                        mock.patch.object(
                            mgr, "_config", return_value={"vault_account": "miao_shop_managed"},
                        ),
                        mock.patch.object(mgr, "_resolve_binary", return_value=("cft", "/fake/chrome")),
                        mock.patch.object(browser, "_is_pid_alive", return_value=False),
                        mock.patch.object(browser.os, "kill"),
                        mock.patch.object(browser, "_maybe_stop_virtual_display"),
                        mock.patch.object(
                            mgr, "_best_effort_save_vault", return_value=True,
                        ) as save_mock,
                        mock.patch.object(mgr, "get_status", return_value={"ok": True}),
                    ):
                        res = mgr.stop(db, reason="idle", save_vault=save_vault)
                    self.assertTrue(res["ok"])
                    if save_vault:
                        save_mock.assert_called_once()
                    else:
                        save_mock.assert_not_called()

    def test_stop_reports_process_release_failure(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "miao.sqlite3"
            mgr = browser.ManagedBrowserManager(role="shop")
            profile_dir = browser.get_profile_dir(db, role="shop")
            pid = 655555
            mgr._proc = mock.MagicMock(pid=pid)
            mgr._proc.poll.return_value = None
            mgr._tracked_pid = pid
            mgr._tracked_profile = profile_dir
            mgr._save_persisted_state(profile_dir, pid, False)
            with (
                mock.patch.object(mgr, "_active_pids", return_value=[pid]),
                mock.patch.object(browser, "_is_pid_alive", return_value=False),
                mock.patch.object(browser.os, "kill"),
                mock.patch.object(mgr, "_best_effort_save_vault", return_value=True),
                mock.patch.object(mgr, "get_status", return_value={"ok": True}),
            ):
                res = mgr.stop(db, reason="idle", save_vault=False)
            self.assertFalse(res["ok"])
            self.assertIn("未能退出", res["error"])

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
