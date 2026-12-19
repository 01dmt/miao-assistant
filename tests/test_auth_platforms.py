"""Configuration, bridge account state, and HTTP coverage for Accounts V2."""
from __future__ import annotations

from datetime import datetime
from http.server import ThreadingHTTPServer
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import tempfile
import threading
import unittest
from unittest import mock
from urllib.request import Request, urlopen

from miao import auth, browser, server
from miao.schema import ensure_miao_schema


class AuthPlatformsTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.db = Path(temp.name) / "miao.sqlite3"
        with sqlite3.connect(self.db) as conn:
            ensure_miao_schema(conn)
        local = mock.patch.object(auth, "current_platform", return_value="macos")
        self.platform = local.start()
        self.addCleanup(local.stop)
        shop_profile = mock.patch.object(auth, "_fetch_shop_profile", return_value={})
        self._shop_profile_patcher = shop_profile
        shop_profile.start()
        self.addCleanup(shop_profile.stop)
        avatar_dl = mock.patch.object(auth, "_download_shop_avatar", return_value="")
        self._avatar_dl_patcher = avatar_dl
        avatar_dl.start()
        self.addCleanup(avatar_dl.stop)

    def test_platform_slots_and_legacy_migration(self):
        legacy_stamp = "2026-12-01T00:00:00+08:00"
        with sqlite3.connect(self.db) as conn:
            conn.execute("INSERT INTO miao_settings VALUES (?, ?, ?)", (
                "auth_config", json.dumps({"mode": "cookies", "account": "旧号", "browser_url": "https://nas:4321/"}),
                legacy_stamp,
            ))
        self.assertEqual(auth.get_auth_config(self.db)["account"], "旧号")
        self.assertEqual(auth.get_auth_config(self.db, "linux")["browser_url"], "https://nas:4321/")
        self.platform.return_value = "windows"
        self.assertEqual(auth.get_auth_config(self.db)["account"], "")
        with self.assertRaisesRegex(ValueError, "Windows 端仅支持"):
            auth.save_auth_config(self.db, {"mode": "cookies"})
        auth.save_auth_config(self.db, {"account": "Win 店"})
        auth.save_auth_config(self.db, {"platform": "linux", "account": "NAS 店"})
        auth.save_auth_config(self.db, {"chrome_profile": "Profile 2"}, platform_name="macos")
        profiles = auth.get_auth_profiles(self.db)
        self.assertEqual([profiles[key]["account"] for key in auth.SUPPORTED_PLATFORMS], ["Win 店", "旧号", "NAS 店"])
        self.assertEqual(profiles["macos"]["chrome_profile"], "Profile 2")
        with sqlite3.connect(self.db) as conn:
            settings, _ = auth._read_setting(conn, "auth_config")
        self.assertEqual(settings["version"], 2)
        self.assertTrue(all(settings["updated_by_platform"].values()))

    def test_windows_legacy_mode_becomes_extension(self):
        self.platform.return_value = "windows"
        with sqlite3.connect(self.db) as conn:
            conn.execute("INSERT INTO miao_settings VALUES (?, ?, ?)", (
                "auth_config", '{"mode":"auto","account":"legacy"}', "2026-12-01T00:00:00+08:00",
            ))
        self.assertEqual(auth.get_auth_config(self.db)["mode"], "extension")
        self.assertEqual(auth.get_auth_config(self.db)["account"], "legacy")
        self.assertEqual(auth.get_auth_config(self.db, "macos")["mode"], "auto")

    def test_env_chrome_profile_and_cookies_do_not_use_browser_binding(self):
        auth.save_auth_config(self.db, {"mode": "cookies", "chrome_profile": "Profile 3", "account": "主店"})
        with mock.patch.dict(os.environ, {
            "TB_BROWSER": "existing",
            "ALIMAMA_ONLY_EXTENSION_IDS": "existing",
            "SYCM_ONLY_EXTENSION_IDS": "existing",
        }), mock.patch.object(browser.get_manager(), "get_effective_binding") as binding:
            env = auth.build_tb_env(self.db)
        binding.assert_not_called()
        self.assertEqual(env["TB_ACCOUNT"], "主店")
        self.assertNotIn("TB_BROWSER", env)
        for prefix in ("SYCM", "ALIMAMA"):
            self.assertEqual(env[prefix + "_MODE"], "cookies")
            self.assertEqual(env[prefix + "_CHROME_PROFILE"], "Profile 3")
            self.assertNotIn(prefix + "_ONLY_EXTENSION_IDS", env)

    def test_cross_platform_save_does_not_advance_connection_cutoff(self):
        auth.save_auth_config(self.db, {"account": "本机账号"})
        auth.record_collection_auth(self.db, "sycm", "ok", "2027-12-09T07:00:00+08:00")
        before = auth.get_auth_connections(self.db)
        self.assertTrue(before["sycm"]["ok"])
        with sqlite3.connect(self.db) as conn:
            _, stamp = auth._read_setting(conn, "auth_config")
        auth.save_auth_config(self.db, {"platform": "linux", "mode": "auto"})
        auth.save_auth_config(self.db, {"platform": "windows", "account": "预配"})
        with sqlite3.connect(self.db) as conn:
            _, after = auth._read_setting(conn, "auth_config")
        self.assertEqual(stamp, after)
        self.assertEqual(auth.get_auth_connections(self.db), before)

    def test_non_windows_startup_skips_managed_browser(self):
        with mock.patch.object(browser, "_platform_name", return_value="macos"), \
             mock.patch.object(browser, "get_browser_config") as read:
            browser.on_server_startup(self.db)
        read.assert_not_called()

    def test_windows_dedicated_browser_config_does_not_bind_macos(self):
        with mock.patch.object(browser, "_platform_name", return_value="windows"):
            browser.save_browser_config(self.db, {"enabled": True, "bind_instance": "deadbeef"})
        with mock.patch.object(browser, "_platform_name", return_value="macos"):
            self.assertFalse(browser.get_browser_config(self.db)["enabled"])
            with mock.patch.dict(os.environ, {}, clear=True):
                self.assertNotIn("TB_BROWSER", auth.build_tb_env(self.db))
        with mock.patch.object(browser, "_platform_name", return_value="windows"):
            self.assertEqual(browser.get_browser_config(self.db)["bind_instance"], "deadbeef")

    def test_legacy_account_list_parser(self):
        current, accounts = auth._parse_account_list(
            "【淘宝/天猫】现在登录：子账号\n  ● 主店（子账号，04-12 18:00:00 更新）  ✅ 上次检查还在\n"
            "  旗舰店（运营，昨天）  ❌ 上次检查已掉线\n  测试店（试用，今天）  ⚠️ 可能已过期\n"
        )
        self.assertEqual(current, "子账号")
        self.assertEqual([(row["name"], row["nick"], row["active"], row["expired"], row["alive"]) for row in accounts], [
            ("主店", "子账号", True, False, True), ("旗舰店", "运营", False, False, False),
            ("测试店", "试用", False, True, None),
        ])

    def test_bridge_subprocess_errors_do_not_echo_diagnostics(self):
        error = subprocess.CompletedProcess([], 1, b"", b"Cookie: test-value-do-not-return")
        with mock.patch.object(auth.subprocess, "run", return_value=error):
            result = auth._run_bridge_account_op("list", "", {})
        self.assertFalse(result["ok"])
        self.assertNotIn("test-value-do-not-return", result["output"])

    def test_cookie_doctors_skip_managed_browser_and_bridge(self):
        auth.save_auth_config(self.db, {"mode": "cookies"})
        with mock.patch.object(browser.get_manager(), "ensure_ready_for_collection") as wake, \
             mock.patch.object(auth, "_run_bridge_account_op") as bridge, \
             mock.patch.object(auth, "_run_tb", side_effect=[(0, "checkAccess 通过"), (0, "probe = ok")]):
            result = auth.check_auth_status(self.db)
        wake.assert_not_called()
        bridge.assert_not_called()
        self.assertTrue(result["ready"])
        self.assertFalse(result["saved_accounts"][0]["saved"])

    def test_auto_uses_valid_chrome_cookies_without_listing_extensions(self):
        profile = {"main_user_id": "123", "shop_title": "Chrome 店铺", "login_user_name": "运营昵称"}
        with mock.patch.object(auth, "_live_list") as live, \
             mock.patch.object(auth, "_fetch_shop_profile", return_value=profile) as fetch, \
             mock.patch.object(auth, "_download_shop_avatar", return_value="/api/auth/avatar?uid=123"), \
             mock.patch.object(auth, "_run_tb", side_effect=[(0, "checkAccess 通过"), (0, "probe = ok")]) as run:
            result = auth.check_auth_status(self.db)
        live.assert_not_called()
        cookie_env = fetch.call_args.args[0]
        self.assertNotIn("TB_BROWSER", cookie_env)
        self.assertEqual([call.args[2] for call in run.call_args_list], [cookie_env, cookie_env])
        self.assertEqual((cookie_env["ALIMAMA_MODE"], cookie_env["SYCM_MODE"]), ("cookies", "cookies"))
        self.assertTrue(result["ready"])
        self.assertEqual(result["current_nick"], "运营昵称")
        card = result["saved_accounts"][0]
        self.assertEqual(card["shop_title"], "Chrome 店铺")
        self.assertEqual(card["avatar_url"], "/api/auth/avatar?uid=123")
        self.assertTrue(card["alimama"]["ok"] and card["sycm"]["ok"])

    def test_auto_falls_back_to_extension_and_keeps_better_cookie_results(self):
        listed = {"browser_binding": "bridge", "current": {"loggedIn": True, "uid": "2"}}
        for cookie_results, extension_results, expected_uid, ready in (
            ([(1, ""), (1, "")], [(0, "checkAccess 通过"), (0, "probe = ok")], "2", True),
            ([(0, "checkAccess 通过"), (1, "")], [(1, ""), (1, "")], "", False),
        ):
            with self.subTest(ready=ready), mock.patch.object(auth, "_live_list", return_value=listed) as live, \
                 mock.patch.object(auth, "_run_tb", side_effect=cookie_results + extension_results) as run:
                result = auth.check_auth_status(self.db)
                self.assertEqual(result["current_uid"], expected_uid)
                self.assertEqual(result["ready"], ready)
                self.assertTrue(result["alimama"]["ok"])
                live.assert_called_once()
                envs = [call.args[2] for call in run.call_args_list]
                self.assertEqual([env["SYCM_MODE"] for env in envs], ["cookies"] * 2 + ["extension"] * 2)
                self.assertEqual([env.get("TB_BROWSER") for env in envs], [None, None, "bridge", "bridge"])

    def test_extension_switches_to_working_instance_unless_explicitly_bound(self):
        auth.save_auth_config(self.db, {"mode": "extension"})
        old = {"id": "old", "nick": "旧店", "uid": "1", "loggedIn": True}
        new = {"id": "new", "nick": "有效店", "uid": "2", "loggedIn": True}
        offline_login = {"id": "other", "loggedIn": False}
        listings = {
            "old": {"browser_binding": "old", "current": old, "instances": [old, offline_login, new]},
            "new": {"browser_binding": "new", "current": new},
        }

        def live_list(env):
            return listings[env.get("TB_BROWSER", "old")]

        def doctor(platform, argv, env, **kwargs):
            if env["TB_BROWSER"] == "new":
                return 0, "checkAccess 通过" if platform == "alimama" else "probe = ok"
            return 1, "请重新登录"

        for pinned in (False, True):
            with self.subTest(pinned=pinned), mock.patch.dict(os.environ, {"TB_BROWSER": "old"} if pinned else {}, clear=True), \
                 mock.patch.object(auth, "_live_list", side_effect=live_list), \
                 mock.patch.object(auth, "_run_tb", side_effect=doctor) as run:
                result = auth.check_auth_status(self.db)
            self.assertEqual(result["ready"], not pinned)
            self.assertEqual(result["browser_binding"], "old" if pinned else "new")
            self.assertEqual(result["current_uid"], "1" if pinned else "2")
            self.assertEqual([call.args[2]["TB_BROWSER"] for call in run.call_args_list],
                             ["old"] * 2 + ([] if pinned else ["new"] * 2))

    def test_account_operations_and_isolated_platform_evidence(self):
        auth.save_auth_config(self.db, {"mode": "extension"})
        current = {"uid": "1", "nick": "子账号", "loggedIn": True}
        account = {"uid": "1", "name": "主店", "nick": "子账号", "active": True}
        other = {"uid": "2", "name": "副店", "nick": "备用", "active": False}
        listed = {"current": current, "accounts": [account, other]}
        switched = {"current": {"uid": "2", "nick": "备用", "loggedIn": True}, "accounts": [
            {**account, "active": False}, {**other, "active": True},
        ]}
        side_effect = [
            {"current": current, "accounts": []},
            account, listed,
            listed,
            {"results": [{"name": "主店", "alive": False, "how": "生意参谋要重新登录（千牛还在）"}]}, listed,
            other, switched,
            {"results": [{"name": "副店", "alive": False, "how": "已掉线"},
                         {"name": "主店", "alive": True, "how": "千牛、生意参谋都正常"}]}, switched,
            {"scope": "taobao", "loginUrl": "https://login.taobao.com/"},
            {"current": {"loggedIn": False}, "accounts": [account, other]},
        ]
        with mock.patch.object(auth, "_run_bridge_account_op", side_effect=side_effect) as bridge, \
             mock.patch.object(auth, "_run_tb", side_effect=[
                 (0, "checkAccess 通过 Cookie: test-value-do-not-return"), (0, "probe = ok"),
             ]):
            initial = auth.manage_account(self.db, "list")
            self.assertFalse(initial["current_is_saved"])
            self.assertFalse(initial["saved_accounts"][0]["saved"])
            saved = auth.manage_account(self.db, "save")
            self.assertTrue(saved["accounts_state"]["current_is_saved"])
            self.assertEqual(bridge.call_args_list[1].args[:2], ("save", ""))
            checked = auth.check_auth_status(self.db)
            self.assertTrue(checked["saved_accounts"][0]["alimama"]["ok"])
            self.assertNotIn("test-value-do-not-return", json.dumps(checked))
            probed = auth.manage_account(self.db, "check", "主店")
            self.assertEqual(bridge.call_args_list[4].args[:2], ("check", "主店"))
            self.assertFalse(probed["saved_accounts"][0]["sycm"]["ok"])
            self.assertTrue(probed["saved_accounts"][0]["alimama"]["ok"])
            switched_state = auth.manage_account(self.db, "use", "副店")
            self.assertEqual(switched_state["current_uid"], "2")
            self.assertEqual(auth.get_auth_connections(self.db), {})
            batch = auth.manage_account(self.db, "check")
            self.assertEqual(len(batch["results"]), 2)
            checks = auth.get_account_checks(self.db)
            self.assertTrue(checks["1"]["sycm"]["ok"])
            self.assertNotIn("alimama", checks["2"])  # The bridge did not test this platform.
            self.assertEqual(checks["2"]["sycm"]["category"], "login")
            self.assertFalse(checks["2"]["sycm"]["ok"])
            fresh = auth.manage_account(self.db, "fresh")
            self.assertEqual(fresh["login_url"], "https://login.taobao.com/")
            self.assertFalse(fresh["current_logged_in"])
            self.assertEqual(len(fresh["saved_accounts"]), 2)

    def test_http_auth_routes(self):
        handler = server.make_handler(self.db)
        httpd = ThreadingHTTPServer(("127.0.0.1", 0), handler)
        thread = threading.Thread(target=httpd.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(httpd.server_close)
        self.addCleanup(thread.join, 3)
        self.addCleanup(httpd.shutdown)
        base = f"http://127.0.0.1:{httpd.server_port}/api/auth/"

        def call(path, data=None):
            req = Request(base + path, json.dumps(data).encode() if data is not None else None,
                          headers={"Content-Type": "application/json"})
            with urlopen(req, timeout=3) as response:
                return json.load(response)

        original = call("config")
        self.assertEqual(original["current_platform"], "macos")
        self.assertEqual(set(original["profiles"]), set(auth.SUPPORTED_PLATFORMS))
        saved = call("config", {"platform": "windows", "account": "Win"})
        self.assertEqual(saved["config"], original["config"])
        self.assertEqual(saved["saved"]["account"], "Win")
        self.assertEqual(call("config")["profiles"]["windows"]["account"], "Win")

        listed = {"current": {"loggedIn": True, "nick": "测试", "uid": "123"}, "accounts": []}
        auth.save_auth_config(self.db, {"mode": "extension"})
        with mock.patch.object(auth, "_run_bridge_account_op", return_value=listed), \
             mock.patch.object(auth, "_run_tb", side_effect=[(0, "checkAccess 通过"), (1, "failed")]):
            self.assertTrue(call("account", {"action": "list"})["current"]["loggedIn"])
            checked = call("check", {})
        self.assertTrue(checked["connections"]["alimama"]["ok"])
        self.assertFalse(checked["saved_accounts"][0]["sycm"]["ok"])
        self.assertIn("123", call("config")["account_checks"])

    def test_collection_failure_projects_only_onto_the_current_account(self):
        active = {"uid": "1", "name": "当前店", "active": True}
        cached = {"uid": "2", "name": "缓存店", "active": False}
        listed = {"current": {**active, "loggedIn": True}, "accounts": [active, cached]}
        earlier = "2026-12-16T10:50:00+08:00"
        failure = "2026-12-16T13:45:21+08:00"
        recovered = "2026-12-16T14:00:00+08:00"
        healthy = {"ok": True, "summary": "登录态有效", "checked_at": earlier}
        with mock.patch.object(auth, "datetime", wraps=datetime) as clock:
            clock.now.return_value = datetime.fromisoformat(earlier)
            auth.save_auth_config(self.db, {"mode": "extension"})
        with sqlite3.connect(self.db) as conn:
            auth._write_setting(conn, "auth_account_checks", {"2": {**cached, "sycm": healthy}}, earlier)

        with mock.patch.object(auth, "_run_bridge_account_op", return_value=listed), \
             mock.patch.object(auth, "_run_tb", side_effect=[
                 (0, "checkAccess 通过"), (0, "probe = ok"),
                 (0, "checkAccess 通过"), (0, "probe = ok"),
             ]), mock.patch.object(auth, "datetime", wraps=datetime) as clock:
            clock.now.return_value = datetime.fromisoformat(earlier)
            self.assertTrue(auth.check_auth_status(self.db)["ready"])
            auth.record_collection_auth(self.db, "sycm", "login", failure)
            snapshot = auth.get_auth_snapshot(self.db)
            last = snapshot["last_check"]
            live = snapshot["connections"]["sycm"]
            self.assertFalse(last["ready"])
            self.assertEqual(last["checked_at"], failure)
            self.assertEqual(last["sycm"], live)
            self.assertEqual(last["saved_accounts"][0]["sycm"], live)
            self.assertEqual(live["category"], "login")
            self.assertTrue(last["saved_accounts"][0]["alimama"]["ok"])
            self.assertEqual(last["saved_accounts"][1]["sycm"], healthy)
            self.assertTrue(auth.get_last_auth_check(self.db)["ready"])
            self.assertTrue(auth.get_account_checks(self.db)["1"]["sycm"]["ok"])

            clock.now.return_value = datetime.fromisoformat(recovered)
            result = auth.check_auth_status(self.db)
            snapshot = auth.get_auth_snapshot(self.db)
            self.assertTrue(snapshot["connections"]["sycm"]["ok"])
            self.assertTrue(snapshot["last_check"]["ready"])
            self.assertEqual(snapshot["last_check"]["saved_accounts"][0]["sycm"]["checked_at"], recovered)
            self.assertEqual(snapshot["last_check"]["saved_accounts"][1]["sycm"], healthy)
            self.assertTrue(result["saved_accounts"][0]["sycm"]["ok"])

    def test_shop_avatar_auto_cached_on_first_save_and_served_safely(self):
        fake_jpeg = b"\xff\xd8\xff\xe0\x00\x10JFIF\x00\x01\x01\x00\x00\x01\x00\x01\x00\x00"
        personal_view = json.dumps({
            "code": 0,
            "data": {
                "mainUserId": 2218669843453,
                "runAsShopTitle": "索利诺旗舰店",
                "loginUserName": "索利诺旗舰店:小松鼠",
            },
        })
        saved_op = {"name": "主店", "nick": "索利诺旗舰店:小松鼠", "uid": "999"}
        listed = {
            "current": {"loggedIn": True, "nick": "索利诺旗舰店:小松鼠", "uid": "999"},
            "accounts": [{**saved_op, "active": True}],
        }

        class FakeResp:
            def __enter__(self_r):
                return self_r
            def __exit__(self_r, *args):
                return False
            def read(self_r, limit=-1):
                return fake_jpeg

        # Test _fetch_shop_profile parser and _download_shop_avatar directly with real implementations
        self._shop_profile_patcher.stop()
        self._avatar_dl_patcher.stop()
        with mock.patch.object(auth, "_run_tb", return_value=(0, personal_view)) as mock_tb_parse:
            profile = auth._fetch_shop_profile({})
        self.assertEqual(profile["main_user_id"], "2218669843453")
        self.assertEqual(profile["shop_title"], "索利诺旗舰店")
        self.assertEqual(mock_tb_parse.call_count, 1)

        with mock.patch.object(auth, "_run_bridge_account_op", side_effect=[saved_op, listed, saved_op, listed]), \
             mock.patch.object(auth, "_run_tb", return_value=(0, personal_view)) as mock_tb, \
             mock.patch.object(auth, "urlopen", return_value=FakeResp()) as mock_dl:
            first = auth.manage_account(self.db, "save", "主店")
            second = auth.manage_account(self.db, "save", "主店")

        card = first["saved_accounts"][0]
        self.assertEqual(card["shop_title"], "索利诺旗舰店")
        self.assertEqual(card["uid"], "999")
        self.assertEqual(card["main_user_id"], "2218669843453")
        self.assertEqual(card["avatar_uid"], "2218669843453")
        self.assertEqual(card["avatar_url"], "/api/auth/avatar?uid=2218669843453")
        self.assertTrue((self.db.parent / "avatars" / "2218669843453.jpg").is_file())
        # Second save reuses local cache without re-fetching profile or downloading again
        self.assertEqual(mock_tb.call_count, 1)
        self.assertEqual(mock_dl.call_count, 1)
        self.assertEqual(second["saved_accounts"][0]["avatar_url"], "/api/auth/avatar?uid=2218669843453")

        # HTTP endpoint serves cached avatar and rejects traversal / invalid uid
        handler = server.make_handler(self.db)
        httpd = ThreadingHTTPServer(("127.0.0.1", 0), handler)
        thread = threading.Thread(target=httpd.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(httpd.server_close)
        self.addCleanup(thread.join, 3)
        self.addCleanup(httpd.shutdown)
        with urlopen(f"http://127.0.0.1:{httpd.server_port}/api/auth/avatar?uid=2218669843453", timeout=3) as resp:
            self.assertEqual(resp.headers.get("Content-Type"), "image/jpeg")
            self.assertEqual(resp.read(), fake_jpeg)
        from urllib.error import HTTPError
        with self.assertRaises(HTTPError) as ctx:
            urlopen(f"http://127.0.0.1:{httpd.server_port}/api/auth/avatar?uid=../etc/passwd", timeout=3)
        self.assertEqual(ctx.exception.code, 404)


if __name__ == "__main__":
    unittest.main()
