"""One warehouse opened successively by three systems, with offline browser fixtures."""
from contextlib import nullcontext
import json
import os
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import Mock, patch

from miao import auth, login_recovery, reviews, schema


class DeviceStateTests(unittest.TestCase):
    systems = {"macos": "Chrome 159", "windows": "Edge 152", "linux": "Chrome 142"}

    def setUp(self):
        tmp = self.enterContext(tempfile.TemporaryDirectory())
        self.path = Path(tmp) / "test.sqlite3"
        self.system = self.enterContext(patch.object(auth, "current_platform", return_value="macos"))
        self.enterContext(patch.dict(os.environ, {"MIAO_REVIEW_TAOBAO_INSTANCE": "", "TB_BROWSER": ""}))
        self.enterContext(patch.object(auth, "_ensure_account_avatar", return_value={}))
        self.enterContext(patch.object(auth, "_run_tb", side_effect=lambda key, *a, **kw:
                                (0, "checkAccess 通过" if key == "alimama" else "probe = ok")))
        self.enterContext(patch.object(auth.managed_browser, "get_manager", return_value=Mock(
            ensure_ready_for_collection=Mock(return_value={"ready": True}),
            get_effective_binding=Mock(return_value=None))))
        self.enterContext(patch("miao.notify.dispatch_notification"))

    def connect(self, system):
        self.system.return_value = system
        instance = "instance-" + system
        auth.save_auth_config(self.path, {"mode": "extension", "account": system, "shop": "店"})
        self.assertIsNone(auth.get_last_auth_check(self.path))
        self.assertFalse(login_recovery.status(self.path)["enabled"])
        with sqlite3.connect(self.path) as c:
            self.assertIsNone(reviews._read_binding(c, "店"))
        reviews.bind_shop(self.path, shop="店", uid="123456789", single_shop=True, instance_id=instance)
        current = {"loggedIn": True, "uid": "123456789", "nick": "同一账号"}
        bridge = Mock()
        bridge.submit.return_value = {"version": "0.10.3", "instance": instance,
                                      "current": {"taobao": current}, "browser": self.systems[system]}
        def diagnostics(*args):
            return {"shop": "店", "checked_at": system, "platforms": {
                key: {"ok": True, "status": "ok", "browser": self.systems[system], "detail": "private"}
                for key in ("qianniu", "taobao", "alimama", "sycm")}}
        with patch("miao.review_taobao._open_session", return_value=nullcontext(Mock(_bridge=bridge))), \
                patch.object(auth.platform_checks, "check_platforms", side_effect=diagnostics):
            login_recovery.configure(self.path, "店", True)
            env = auth.build_tb_env(self.path)
            self.assertEqual(env["TB_BROWSER"], instance)
            self.assertEqual((env["ALIMAMA_MODE"], env["SYCM_MODE"]), ("extension", "extension"))
            auth.check_auth_status(self.path, shop="店")
        auth.record_collection_auth(self.path, "sycm", "login" if system == "windows" else "ok",
                                    "2099-01-01T00:00:00+08:00")

    def test_same_account_keeps_three_sets_of_bindings_history_and_recovery(self):
        for system in self.systems:
            self.connect(system)
        with sqlite3.connect(self.path) as c:
            c.execute("INSERT OR IGNORE INTO review_sync_state(shop) VALUES ('店')")
            self.system.return_value = "macos"
            reviews._set_pause(c, "店", "risk", "first")
            row = login_recovery._read(self.path)
            login_recovery._save(self.path, dict(row, reason="risk", source="taobao"))
            self.system.return_value = "windows"
            reviews._set_pause(c, "店", "login", "second")
            reviews._set_pause(c, "店", None, None)
        history = auth.platform_history(self.path)
        self.assertEqual(set(history), set(self.systems))
        self.assertNotIn("private", json.dumps(history))
        for system, browser in self.systems.items():
            self.system.return_value = system
            self.assertEqual(auth.get_auth_config(self.path)["account"], system)
            self.assertEqual(login_recovery.selected(self.path, "店").instance_id, "instance-" + system)
            self.assertEqual(login_recovery.status(self.path)["paused"], system == "macos")
            self.assertEqual(reviews.get_config(self.path, "店")["paused_reason"], "risk" if system == "macos" else None)
            self.assertEqual(auth.get_auth_connections(self.path)["sycm"]["ok"], system != "windows")
            account = auth.get_account_checks(self.path)["123456789"]
            self.assertEqual(account["platform_checks"], auth.get_last_auth_check(self.path)["platform_checks"])
            values = history[system]["platforms"]
            self.assertEqual(set(values), {"qianniu", "taobao", "alimama", "sycm"})
            self.assertEqual({r["browser"] for r in values.values()}, {browser})
        with self.assertRaises(ValueError):
            auth.save_auth_config(self.path, {"platform": "windows", "account": "new"})
        login_recovery.configure(self.path, "店", False)
        self.assertTrue(login_recovery.status(self.path, "windows")["enabled"])

    def test_configuration_and_rebinding_invalidate_only_target(self):
        for system in self.systems:
            self.connect(system)
            login_recovery.configure(self.path, "店", False)
        revision = auth.local_revision(self.path)
        auth.save_auth_config(self.path, {"platform": "windows", "account": "new"})
        self.assertEqual(revision, auth.local_revision(self.path))
        self.assertEqual(set(auth.platform_history(self.path)), {"macos", "linux"})
        reviews.bind_shop(self.path, shop="店", uid="123456789", single_shop=True, instance_id="new-browser")
        self.assertEqual(set(auth.platform_history(self.path)), {"macos"})

    def test_other_system_cannot_reassign_an_existing_tenant(self):
        reviews.bind_shop(self.path, shop="店", tenant_id="tenant", instance_id="chrome")
        self.system.return_value = "linux"
        with self.assertRaises(ValueError):
            reviews.bind_shop(self.path, shop="店", tenant_id="different", instance_id="linux")
        with self.assertRaises(ValueError):
            reviews.bind_shop(self.path, shop="另一店", tenant_id="tenant", instance_id="linux")
        reviews.bind_shop(self.path, shop="店", tenant_id="tenant", instance_id="linux")

    def test_legacy_db_migrates_once_using_original_system_tag(self):
        with sqlite3.connect(self.path) as c:
            with c:
                schema._migrate_initial(c)
                schema._run_schema(c, schema.REVIEW_SCHEMA)
                c.execute("PRAGMA user_version=2")
                c.execute("INSERT INTO review_shop_bindings VALUES ('店','tenant','old-browser')")
                c.execute("INSERT INTO review_sync_state(shop,paused_reason) VALUES ('店','risk')")
                for key, value in (
                    ("auth_last_check", {"platform": "windows", "platform_checks": {"shop": "店", "platforms": {}}}),
                    ("auth_account_checks", {"legacy": {}}),
                    ("review_binding_meta", {"店": {"bound_at": "then"}}),
                    ("auth_collection_sycm", {"platform": "linux", "ok": True}),
                ):
                    c.execute("INSERT INTO miao_settings(key,value_json,updated_at) VALUES (?,?,?)",
                              (key, json.dumps(value), "then"))
            schema.ensure_miao_schema(c)
            self.assertIsNone(reviews._read_binding(c, "店"))
            self.assertIsNone(auth.get_last_auth_check(self.path))
            self.assertEqual(auth.get_account_checks(self.path), {})
            self.assertIsNone(reviews.get_config(self.path, "店")["paused_reason"])
            self.system.return_value = "windows"
            schema.ensure_miao_schema(c)
            self.assertEqual(reviews._read_binding(c, "店").instance_id, "old-browser")
            self.assertEqual(reviews._bound_at(c, "店"), "then")
            self.assertEqual(auth.get_account_checks(self.path), {"legacy": {}})
            self.assertEqual(reviews.get_config(self.path, "店")["paused_reason"], "risk")
            self.assertEqual(set(auth.platform_history(self.path)), {"windows"})
            self.assertEqual(auth.get_auth_connections(self.path), {})
            self.system.return_value = "linux"
            self.assertTrue(auth.get_auth_connections(self.path)["sycm"]["ok"])
