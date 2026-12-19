"""Offline tests for explicit per-platform account source bindings."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from miao import account_sources, auth, login_recovery
from miao.collection_lock import CollectionBusy, try_acquire_collection_lock
from miao.config import DEFAULT_EXTENSION_ID
from miao.db import write_connection
from miao.schema import ensure_miao_schema
from miao.task_queue import CollectionBinding, TaskQueue, TaskSpec

_EXPECTED_SOURCE_KEYS = {
    "shop",
    "shop_uid",
    "operator_uid",
    "instance_id",
    "account_source_id",
    "version",
    "egress_profile_id",
    "enabled",
    "verified_at",
    "nickname",
}


def _sha(uid: str) -> str:
    return hashlib.sha256(uid.encode("utf-8")).hexdigest()


def _init_db(db_path: Path) -> None:
    with write_connection(db_path) as conn:
        ensure_miao_schema(conn)


def _insert_watched(db_path: Path, shop: str, item_id: str, enabled: int = 1) -> None:
    with write_connection(db_path) as conn, conn:
        conn.execute(
            "INSERT INTO watched_items(shop, item_id, enabled, added_at) VALUES (?, ?, ?, ?)",
            (shop, item_id, enabled, "2026-12-20T00:00:00+08:00"),
        )


def _set_buyer_config(
    db_path: Path,
    *,
    instance: str = "buyer-inst",
    fingerprint: str = "",
    generation: int = 0,
) -> None:
    with write_connection(db_path) as conn, conn:
        conn.execute(
            """INSERT OR REPLACE INTO competitor_config(
                   id, buyer_instance, buyer_fingerprint, buyer_label,
                   config_generation, updated_at
               ) VALUES (1, ?, ?, '个人号', ?, '2026-12-20T00:00:00+08:00')""",
            (instance, fingerprint, generation),
        )


def _shared_fp(instance_id: str, uid: str) -> str:
    return hashlib.sha256(f"{instance_id}/{uid}".encode()).hexdigest()


def _fake_bridge(
    *,
    instance_id: str,
    operator_uid: str,
    nick: str = "甲店:运营",
    main_uid: str = "1001",
    run_as_shop_title: str = "甲店",
    login_user_name: str = "甲店:运营",
    after_instance: str | None = None,
    after_uid: str | None = None,
    after_nick: str | None = None,
    logged_in: bool = True,
    after_logged_in: bool = True,
):
    """Return (live_list_mock, fetch_identity_mock, recorded_envs)."""
    envs: list[dict[str, str]] = []
    calls = {"list": 0}

    def live_list(env: dict[str, str]) -> dict:
        envs.append(dict(env))
        calls["list"] += 1
        if calls["list"] == 1:
            return {
                "browser_binding": instance_id,
                "current": {"loggedIn": logged_in, "uid": operator_uid, "nick": nick},
                "instances": [{"id": "other-inst", "uid": "8888", "nick": "他店", "loggedIn": True}],
            }
        return {
            "browser_binding": instance_id if after_instance is None else after_instance,
            "current": {
                "loggedIn": after_logged_in,
                "uid": operator_uid if after_uid is None else after_uid,
                "nick": nick if after_nick is None else after_nick,
            },
        }

    def fetch_identity(env: dict[str, str]) -> dict:
        envs.append(dict(env))
        out = {"main_user_id": main_uid}
        if run_as_shop_title:
            out["run_as_shop_title"] = run_as_shop_title
        if login_user_name:
            out["login_user_name"] = login_user_name
        return out

    return live_list, fetch_identity, envs


class AccountSourcesTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.db_path = Path(self._tmp.name) / "miao.sqlite3"
        self._platform_patch = patch.object(auth, "current_platform", return_value="macos")
        self._platform_patch.start()

    def tearDown(self) -> None:
        self._platform_patch.stop()
        self._tmp.cleanup()

    def _bind(
        self,
        *,
        shop: str = "甲店",
        shop_uid: str = "1001",
        instance_id: str = "inst-a",
        expected_version: int = 0,
        operator_uid: str = "9001",
        nick: str = "甲店:运营",
        main_uid: str | None = None,
        run_as_shop_title: str | None = None,
        login_user_name: str | None = None,
        **kwargs,
    ):
        live_list, fetch_identity, envs = _fake_bridge(
            instance_id=instance_id,
            operator_uid=operator_uid,
            nick=nick,
            main_uid=shop_uid if main_uid is None else main_uid,
            run_as_shop_title=shop if run_as_shop_title is None else run_as_shop_title,
            login_user_name=nick if login_user_name is None else login_user_name,
            **kwargs,
        )
        with (
            patch.object(auth, "_live_list", side_effect=live_list),
            patch.object(auth, "_fetch_shop_identity", side_effect=fetch_identity),
        ):
            result = account_sources.save_source(
                self.db_path,
                {
                    "action": "bind",
                    "shop": shop,
                    "shop_uid": shop_uid,
                    "instance_id": instance_id,
                    "expected_version": expected_version,
                },
            )
        return result, envs

    def test_empty_db_is_read_only_and_returns_empty(self) -> None:
        self.assertIsNone(account_sources.get_shop_source(self.db_path, "甲店"))
        self.assertEqual(account_sources.list_sources(self.db_path), {"shops": [], "platform": "macos"})
        self.assertIsNone(account_sources.shop_binding(self.db_path, "甲店"))
        self.assertIsNone(account_sources.buyer_binding(self.db_path))
        self.assertIsNone(account_sources.binding_lookup(self.db_path, "shop_0123456789abcdef0123"))
        self.assertIsNone(account_sources.binding_lookup(self.db_path, "buyer_0123456789abcdef0123"))
        self.assertFalse(self.db_path.exists())

    def test_historical_db_without_settings_or_watched_or_competitor(self) -> None:
        with sqlite3.connect(self.db_path) as conn:
            conn.execute("CREATE TABLE legacy_only (id INTEGER PRIMARY KEY)")
            conn.commit()
        self.assertIsNone(account_sources.get_shop_source(self.db_path, "甲店"))
        self.assertEqual(account_sources.list_sources(self.db_path), {"shops": [], "platform": "macos"})
        self.assertIsNone(account_sources.shop_binding(self.db_path, "甲店"))
        self.assertIsNone(account_sources.buyer_binding(self.db_path))

    def test_bind_subaccount_preserves_main_uid_and_isolates_probe_env(self) -> None:
        _init_db(self.db_path)
        _insert_watched(self.db_path, "甲店", "111", enabled=1)
        _insert_watched(self.db_path, "甲店", "222", enabled=0)
        _insert_watched(self.db_path, "乙店", "333", enabled=1)
        auth.save_auth_config(self.db_path, {"shop": "旧店", "shop_uid": "5555", "account": "旧账号"})

        with patch.dict("os.environ", {"TB_ACCOUNT": "SHOULD_DROP", "SYCM_CHROME_PROFILE": "Default"}):
            result, envs = self._bind(
                shop="甲店",
                shop_uid="1001",
                operator_uid="9001",
                instance_id="chrome.profile:1",
                nick="甲店:运营",
            )

        listed = result["shops"][0]
        self.assertEqual(set(listed), _EXPECTED_SOURCE_KEYS | {"watched_count"})
        self.assertEqual(listed["watched_count"], 1)
        self.assertEqual(listed["shop_uid"], "1001")
        self.assertEqual(listed["operator_uid"], "9001")
        self.assertEqual(listed["instance_id"], "chrome.profile:1")
        self.assertEqual(listed["version"], 1)
        self.assertEqual(listed["egress_profile_id"], "default")
        self.assertTrue(listed["enabled"])
        self.assertEqual(listed["nickname"], "甲店:运营")
        self.assertTrue(listed["account_source_id"].startswith("shop_"))
        self.assertNotIn("1001", listed["account_source_id"])
        self.assertNotIn("甲店", listed["account_source_id"])

        cfg = auth.get_auth_config(self.db_path)
        self.assertEqual((cfg["shop"], cfg["shop_uid"], cfg["account"]), ("旧店", "5555", "旧账号"))
        self.assertEqual(len(envs), 3)
        for env in envs:
            self.assertEqual(env.get("TB_BROWSER"), "chrome.profile:1")
            self.assertEqual(env.get("SYCM_MODE"), "extension")
            self.assertEqual(env.get("ALIMAMA_MODE"), "extension")
            self.assertNotIn("TB_ACCOUNT", env)
            self.assertNotIn("SYCM_CHROME_PROFILE", env)

    def test_cookies_mode_preserves_extension_id_filter_and_empty_uses_default(self) -> None:
        _init_db(self.db_path)
        auth.save_auth_config(
            self.db_path,
            {"mode": "cookies", "extension_id": "custom_ext_id_123", "chrome_profile": "Profile 2"},
        )
        _, envs = self._bind(shop="甲店", shop_uid="1001", instance_id="inst-cookie")
        for env in envs:
            self.assertEqual(env.get("ALIMAMA_MODE"), "extension")
            self.assertEqual(env.get("SYCM_MODE"), "extension")
            self.assertEqual(env.get("TB_BROWSER"), "inst-cookie")
            self.assertEqual(env.get("ALIMAMA_ONLY_EXTENSION_IDS"), "custom_ext_id_123")
            self.assertEqual(env.get("SYCM_ONLY_EXTENSION_IDS"), "custom_ext_id_123")
            self.assertNotIn("SYCM_CHROME_PROFILE", env)
            self.assertNotIn("ALIMAMA_CHROME_PROFILE", env)

        # Empty or whitespace extension_id falls back to DEFAULT_EXTENSION_ID (matching collector).
        for empty_ext in ("", "   "):
            auth.save_auth_config(self.db_path, {"mode": "cookies", "extension_id": empty_ext})
            env = account_sources._probe_env(self.db_path, "inst-default")
            self.assertEqual(env.get("ALIMAMA_MODE"), "extension")
            self.assertEqual(env.get("SYCM_MODE"), "extension")
            self.assertEqual(env.get("TB_BROWSER"), "inst-default")
            self.assertEqual(env.get("ALIMAMA_ONLY_EXTENSION_IDS"), DEFAULT_EXTENSION_ID)
            self.assertEqual(env.get("SYCM_ONLY_EXTENSION_IDS"), DEFAULT_EXTENSION_ID)
            self.assertNotIn("SYCM_CHROME_PROFILE", env)
            self.assertNotIn("ALIMAMA_CHROME_PROFILE", env)
        _, envs_default = self._bind(shop="乙店", shop_uid="2002", instance_id="inst-default")
        for env in envs_default:
            self.assertEqual(env.get("ALIMAMA_ONLY_EXTENSION_IDS"), DEFAULT_EXTENSION_ID)
            self.assertEqual(env.get("SYCM_ONLY_EXTENSION_IDS"), DEFAULT_EXTENSION_ID)

    def test_fetch_shop_identity_excludes_main_user_name_and_keeps_legacy_profile(self) -> None:
        payload = json.dumps({
            "code": 0,
            "data": {
                "mainUserId": 2218669843453,
                "mainUserName": "仅主账号名",
                "loginUserName": "仅主账号名:运营",
            },
        })
        with patch.object(auth, "_run_tb", return_value=(0, payload)):
            legacy = auth._fetch_shop_profile({"TB_BROWSER": "inst-a"})
            identity = auth._fetch_shop_identity({"TB_BROWSER": "inst-a"})
        self.assertEqual(legacy["shop_title"], "仅主账号名")
        self.assertEqual(identity["main_user_id"], "2218669843453")
        self.assertNotIn("run_as_shop_title", identity)

        # First-time bind must reject mainUserName-only, even with auth_config + matching nick + review binding.
        _init_db(self.db_path)
        auth.save_auth_config(self.db_path, {"shop": "仅主账号名", "shop_uid": "2218669843453"})
        with write_connection(self.db_path) as conn, conn:
            conn.execute(
                "INSERT INTO review_shop_bindings(platform, shop, tenant_id, instance_id, uid) VALUES (?, ?, NULL, ?, ?)",
                ("macos", "仅主账号名", "inst-a", "9001"),
            )
        live_list, _, _ = _fake_bridge(instance_id="inst-a", operator_uid="9001", nick="仅主账号名:运营")
        with (
            patch.object(auth, "_live_list", side_effect=live_list),
            patch.object(auth, "_run_tb", return_value=(0, payload)),
        ):
            with self.assertRaises(ValueError):
                account_sources.save_source(
                    self.db_path,
                    {
                        "action": "bind",
                        "shop": "仅主账号名",
                        "shop_uid": "2218669843453",
                        "instance_id": "inst-a",
                        "expected_version": 0,
                    },
                )

    def test_identity_comparison_never_truncates_long_title_or_nick(self) -> None:
        _init_db(self.db_path)
        prefix = "店" * 130
        shop_a = prefix + "A"
        shop_b = prefix + "B"
        with self.assertRaises(ValueError):
            self._bind(shop=shop_a, shop_uid="1001", run_as_shop_title=shop_b, nick="店:运营")

        long_nick_a = "n" * 130 + "1"
        long_nick_b = "n" * 130 + "2"
        with self.assertRaises(ValueError):
            self._bind(shop="甲店", shop_uid="1001", nick=long_nick_a, after_nick=long_nick_b)

    def test_bind_rejects_forgery_and_live_verification_mismatches(self) -> None:
        _init_db(self.db_path)
        for bad_body in (
            {"action": "bind", "shop": "甲店", "shop_uid": "1001", "instance_id": "inst-a", "expected_version": 0, "verified": True},
            {"action": "bind", "shop": "甲店", "shop_uid": "1001", "instance_id": "inst-a", "expected_version": True},
            {"action": "bind", "shop": "甲店", "shop_uid": "1001", "instance_id": "bad id", "expected_version": 0},
            {"action": "bind", "shop": "甲店", "shop_uid": "1001", "instance_id": "a" * 129, "expected_version": 0},
        ):
            with self.assertRaises(ValueError):
                account_sources.save_source(self.db_path, bad_body)

        with self.assertRaises(ValueError):
            self._bind(shop="甲店", shop_uid="9001", operator_uid="9001", main_uid="1001")
        with self.assertRaises(ValueError):
            self._bind(after_instance="inst-other")
        with self.assertRaises(ValueError):
            self._bind(after_uid="9002")
        with self.assertRaises(ValueError):
            self._bind(after_logged_in=False)
        with self.assertRaises(ValueError):
            self._bind(after_nick="甲店:另一人")
        with self.assertRaises(ValueError):
            self._bind(nick="甲店:")
        with self.assertRaises(ValueError):
            self._bind(shop="甲店", run_as_shop_title="别家店")
        with self.assertRaises(ValueError):
            self._bind(shop="甲店", run_as_shop_title="")

        # Existing live-verified binding CAN re-bind with renamed runAsShopTitle.
        self._bind(shop="甲店", shop_uid="1001", operator_uid="9001", instance_id="inst-a")
        renamed, _ = self._bind(
            shop="甲店",
            shop_uid="1001",
            operator_uid="9002",
            instance_id="inst-b",
            expected_version=1,
            run_as_shop_title="甲店新名称",
            nick="甲店新名称:新运营",
        )
        self.assertEqual(renamed["shops"][0]["version"], 2)

        with patch.object(auth, "_live_list", side_effect=RuntimeError("cookie=secret_value_12345")):
            with self.assertRaises(ValueError) as ctx:
                account_sources.save_source(
                    self.db_path,
                    {"action": "bind", "shop": "乙店", "shop_uid": "2002", "instance_id": "inst-c", "expected_version": 0},
                )
        self.assertNotIn("secret_value", str(ctx.exception))
        self.assertNotIn("cookie", str(ctx.exception))

    def test_cross_shop_fixed_mapping_and_same_operator_two_shops(self) -> None:
        _init_db(self.db_path)
        self._bind(shop="甲店", shop_uid="1001", operator_uid="9001", instance_id="inst-1", nick="甲店:运营")
        res_b, _ = self._bind(shop="乙店", shop_uid="1002", operator_uid="9001", instance_id="inst-1", nick="乙店:运营")
        by_shop = {row["shop"]: row for row in res_b["shops"]}
        self.assertNotEqual(by_shop["甲店"]["account_source_id"], by_shop["乙店"]["account_source_id"])

        with self.assertRaises(ValueError):
            self._bind(shop="丙店", shop_uid="1001", operator_uid="9003", instance_id="inst-3", nick="丙店:运营")
        with self.assertRaises(ValueError):
            self._bind(shop="甲店", shop_uid="1003", expected_version=1, operator_uid="9003", instance_id="inst-3")
        with self.assertRaises(ValueError):
            self._bind(shop="甲店", shop_uid="1001", expected_version=1, run_as_shop_title="乙店")

        account_sources.save_source(self.db_path, {"action": "disable", "shop": "甲店", "expected_version": 1})
        with self.assertRaises(ValueError):
            self._bind(shop="丙店", shop_uid="1001", operator_uid="9003", instance_id="inst-3")
        with self.assertRaises(ValueError):
            self._bind(shop="甲店", shop_uid="1009", expected_version=2, operator_uid="9003", instance_id="inst-3")

    def test_cas_versioning_disable_reenable_and_atomic_rollback(self) -> None:
        _init_db(self.db_path)
        with self.assertRaises(ValueError):
            self._bind(shop="甲店", expected_version=1)
        res, _ = self._bind(shop="甲店", shop_uid="1001", operator_uid="9001", instance_id="inst-1")
        src_id = res["shops"][0]["account_source_id"]
        b1 = account_sources.shop_binding(self.db_path, "甲店")
        self.assertEqual(b1.version, 1)

        with self.assertRaises(ValueError):
            self._bind(shop="甲店", expected_version=0, operator_uid="9002", instance_id="inst-2")
        self._bind(shop="甲店", expected_version=1, operator_uid="9002", instance_id="inst-2", nick="甲店:新运营")
        b2 = account_sources.shop_binding(self.db_path, "甲店")
        self.assertEqual(b2.version, 2)

        # If watched_items read fails inside transaction, disable/bind MUST NOT bump version.
        with patch.object(account_sources, "_read_watched_counts", side_effect=ValueError("读取失败")):
            with self.assertRaises(ValueError):
                account_sources.save_source(self.db_path, {"action": "disable", "shop": "甲店", "expected_version": 2})
        self.assertEqual(account_sources.get_shop_source(self.db_path, "甲店")["version"], 2)
        self.assertTrue(account_sources.get_shop_source(self.db_path, "甲店")["enabled"])

        with patch.object(account_sources, "_read_watched_counts", side_effect=ValueError("读取失败")):
            with self.assertRaises(ValueError):
                self._bind(shop="甲店", expected_version=2, operator_uid="9003", instance_id="inst-3")
        self.assertEqual(account_sources.get_shop_source(self.db_path, "甲店")["version"], 2)
        self.assertEqual(account_sources.get_shop_source(self.db_path, "甲店")["operator_uid"], "9002")

        disabled_list = account_sources.save_source(
            self.db_path, {"action": "disable", "shop": "甲店", "expected_version": 2}
        )
        self.assertFalse(disabled_list["shops"][0]["enabled"])
        self.assertEqual(disabled_list["shops"][0]["version"], 3)
        with self.assertRaises(ValueError):
            account_sources.shop_binding(self.db_path, "甲店")
        self.assertIsNone(account_sources.binding_lookup(self.db_path, src_id))
        with self.assertRaises(ValueError):
            account_sources.save_source(self.db_path, {"action": "disable", "shop": "甲店", "expected_version": 3})

        self._bind(shop="甲店", expected_version=3, operator_uid="9001", instance_id="inst-1", nick="甲店:运营")
        b4 = account_sources.shop_binding(self.db_path, "甲店")
        self.assertEqual(b4.version, 4)
        self.assertEqual(account_sources.binding_lookup(self.db_path, src_id), b4)

    def test_platform_isolation(self) -> None:
        _init_db(self.db_path)
        res_mac, _ = self._bind(shop="甲店", shop_uid="1001", instance_id="mac-inst")
        mac_id = res_mac["shops"][0]["account_source_id"]

        with patch.object(auth, "current_platform", return_value="linux"):
            self.assertIsNone(account_sources.get_shop_source(self.db_path, "甲店"))
            self.assertEqual(account_sources.list_sources(self.db_path), {"shops": [], "platform": "linux"})
            self.assertIsNone(account_sources.shop_binding(self.db_path, "甲店"))
            self.assertIsNone(account_sources.binding_lookup(self.db_path, mac_id))
            res_linux, _ = self._bind(shop="甲店", shop_uid="1001", instance_id="linux-inst")
            self.assertNotEqual(mac_id, res_linux["shops"][0]["account_source_id"])

    def test_buyer_conflict_and_buyer_binding(self) -> None:
        _init_db(self.db_path)
        self.assertIsNone(account_sources.buyer_binding(self.db_path))

        _set_buyer_config(self.db_path, instance="buyer-inst", fingerprint="", generation=0)
        self.assertIsNone(account_sources.buyer_binding(self.db_path))

        buyer_fp = _sha("7001")
        _set_buyer_config(self.db_path, instance="buyer.profile:1", fingerprint=buyer_fp, generation=2)
        buyer = account_sources.buyer_binding(self.db_path)
        self.assertIsInstance(buyer, CollectionBinding)
        self.assertEqual(buyer.role, "buyer")
        self.assertIsNone(buyer.shop)
        self.assertEqual(buyer.egress_profile_id, "default")
        self.assertEqual(buyer.version, 3)
        self.assertNotIn("buyer.profile:1", buyer.account_source_id)
        self.assertNotIn(buyer_fp, buyer.account_source_id)
        self.assertEqual(account_sources.binding_lookup(self.db_path, buyer.account_source_id), buyer)

        with patch.object(auth, "_live_list", side_effect=AssertionError("should not probe")):
            with self.assertRaises(ValueError):
                account_sources.save_source(
                    self.db_path,
                    {"action": "bind", "shop": "甲店", "shop_uid": "1001", "instance_id": "buyer.profile:1", "expected_version": 0},
                )
            with self.assertRaises(ValueError):
                account_sources.save_source(
                    self.db_path,
                    {"action": "bind", "shop": "甲店", "shop_uid": "7001", "instance_id": "shop-inst", "expected_version": 0},
                )
        with self.assertRaises(ValueError):
            self._bind(shop="甲店", shop_uid="1001", operator_uid="7001", instance_id="shop-inst")

        res, _ = self._bind(shop="甲店", shop_uid="1001", operator_uid="9001", instance_id="inst-shop")
        src_id = res["shops"][0]["account_source_id"]
        _set_buyer_config(self.db_path, instance="inst-shop", fingerprint=_sha("9999"), generation=5)
        with self.assertRaises(ValueError):
            account_sources.shop_binding(self.db_path, "甲店")
        self.assertIsNone(account_sources.binding_lookup(self.db_path, src_id))
        with self.assertRaises(ValueError):
            account_sources.buyer_binding(self.db_path)

    def test_shared_login_conflict_guards(self) -> None:
        _init_db(self.db_path)
        login_file = login_recovery._file(self.db_path, "macos")

        # Unrelated missing review binding for another shop must NOT block binding 乙店.
        login_file.write_text(json.dumps({"shop": "甲店", "binding": _shared_fp("shared-inst", "9001")}), encoding="utf-8")
        self._bind(shop="乙店", shop_uid="1002", operator_uid="9002", instance_id="other-inst")

        # Same shop missing binding or with malformed field types must raise safe ValueError (never KeyError/TypeError).
        with write_connection(self.db_path) as conn, conn:
            conn.execute(
                "INSERT INTO review_shop_bindings(platform, shop, tenant_id, instance_id, uid) VALUES (?, ?, NULL, ?, ?)",
                ("macos", "甲店", "shared-inst", "9001"),
            )
        for bad_login in (
            {"shop": "甲店"},
            {"shop": "甲店", "binding": None},
            {"shop": "甲店", "binding": 123},
            {"shop": "甲店", "binding": ["bad"]},
            {"shop": "甲店", "binding": "wrong-fingerprint"},
            {"shop": 123, "binding": _shared_fp("shared-inst", "9001")},
            {"shop": " 甲店 ", "binding": _shared_fp("shared-inst", "9001")},
        ):
            login_file.write_text(json.dumps(bad_login), encoding="utf-8")
            with self.assertRaises(ValueError):
                self._bind(shop="甲店", shop_uid="1001", operator_uid="9001", instance_id="shared-inst")

        # Unexpected KeyError/TypeError from login_recovery.selected is converted to safe ValueError.
        login_file.write_text(json.dumps({"shop": "甲店", "binding": _shared_fp("shared-inst", "9001")}), encoding="utf-8")
        with patch.object(login_recovery, "selected", side_effect=KeyError("binding")):
            with self.assertRaises(ValueError):
                self._bind(shop="甲店", shop_uid="1001", operator_uid="9001", instance_id="shared-inst")
        with patch.object(login_recovery, "selected", side_effect=TypeError("bad type")):
            with self.assertRaises(ValueError):
                self._bind(shop="甲店", shop_uid="1001", operator_uid="9001", instance_id="shared-inst")

        # Valid shared-login fingerprint enforces exact instance & operator match.
        login_file.write_text(json.dumps({"shop": "甲店", "binding": _shared_fp("shared-inst", "9001")}), encoding="utf-8")
        with self.assertRaises(ValueError):
            self._bind(shop="甲店", shop_uid="1001", operator_uid="9001", instance_id="inst-wrong")
        with self.assertRaises(ValueError):
            self._bind(shop="甲店", shop_uid="1001", operator_uid="9002", instance_id="shared-inst")
        with self.assertRaises(ValueError):
            self._bind(shop="乙店", shop_uid="1002", expected_version=1, operator_uid="9002", instance_id="shared-inst")
        self._bind(shop="甲店", shop_uid="1001", operator_uid="9001", instance_id="shared-inst")
        with self.assertRaises(ValueError):
            account_sources.save_source(self.db_path, {"action": "disable", "shop": "甲店", "expected_version": 1})

        login_file.write_text("{bad json", encoding="utf-8")
        with self.assertRaises(ValueError):
            account_sources.shop_binding(self.db_path, "甲店")

    def test_unknown_storage_version_rejected_without_downgrade(self) -> None:
        _init_db(self.db_path)
        for bad_payload in (
            {"version": 2, "platform": "macos", "shops": {}},
            {"version": 0, "platform": "macos", "shops": {}},
            {"platform": "macos", "shops": {}},
            {"version": "1", "platform": "macos", "shops": {}},
            {"version": True, "platform": "macos", "shops": {}},
        ):
            raw = json.dumps(bad_payload)
            with write_connection(self.db_path) as conn, conn:
                conn.execute(
                    "INSERT OR REPLACE INTO miao_settings(key, value_json, updated_at) VALUES (?, ?, ?)",
                    ("account_sources:macos", raw, "2026-12-20T00:00:00+08:00"),
                )
            with self.assertRaises(ValueError):
                account_sources.get_shop_source(self.db_path, "甲店")
            with self.assertRaises(ValueError):
                account_sources.list_sources(self.db_path)
            with self.assertRaises(ValueError):
                account_sources.shop_binding(self.db_path, "甲店")
            with self.assertRaises(ValueError):
                account_sources.buyer_binding(self.db_path)
            with self.assertRaises(ValueError):
                self._bind(shop="甲店", shop_uid="1001", instance_id="inst-a")
            self.assertIsNone(account_sources.binding_lookup(self.db_path, "shop_0123456789abcdef0123"))
            with sqlite3.connect(self.db_path) as conn:
                kept = conn.execute(
                    "SELECT value_json FROM miao_settings WHERE key='account_sources:macos'"
                ).fetchone()[0]
            self.assertEqual(kept, raw)

    def test_corrupted_storage_and_read_errors_fail_closed(self) -> None:
        _init_db(self.db_path)
        res, _ = self._bind(
            shop="甲店",
            shop_uid="1001",
            operator_uid="9001",
            instance_id="inst-a",
            nick="甲店:运营 cookie=abcdef123456",
        )
        self.assertNotIn("abcdef123456", res["shops"][0]["nickname"])

        with write_connection(self.db_path) as conn, conn:
            row = json.loads(
                conn.execute("SELECT value_json FROM miao_settings WHERE key='account_sources:macos'").fetchone()[0]
            )
            row["shops"]["甲店"]["cookie"] = "must-never-leak"
            row["shops"]["甲店"]["egress_profile_id"] = "proxy-99"
            conn.execute(
                "UPDATE miao_settings SET value_json=? WHERE key='account_sources:macos'",
                (json.dumps(row),),
            )
        for fn in (
            lambda: account_sources.shop_binding(self.db_path, "甲店"),
            lambda: account_sources.get_shop_source(self.db_path, "甲店"),
            lambda: account_sources.list_sources(self.db_path),
            lambda: account_sources.buyer_binding(self.db_path),
        ):
            with self.assertRaises(ValueError):
                fn()
        self.assertIsNone(account_sources.binding_lookup(self.db_path, res["shops"][0]["account_source_id"]))

        bad_settings_db = Path(self._tmp.name) / "bad_settings.sqlite3"
        with sqlite3.connect(bad_settings_db) as conn:
            conn.execute("CREATE TABLE miao_settings (wrong_col TEXT)")
            conn.commit()
        for fn in (
            lambda: account_sources.get_shop_source(bad_settings_db, "甲店"),
            lambda: account_sources.list_sources(bad_settings_db),
            lambda: account_sources.shop_binding(bad_settings_db, "甲店"),
            lambda: account_sources.buyer_binding(bad_settings_db),
        ):
            with self.assertRaises(ValueError):
                fn()
        self.assertIsNone(account_sources.binding_lookup(bad_settings_db, "shop_0123456789abcdef0123"))

        bad_buyer_db = Path(self._tmp.name) / "bad_buyer.sqlite3"
        with sqlite3.connect(bad_buyer_db) as conn:
            conn.execute("CREATE TABLE competitor_config (id INTEGER PRIMARY KEY)")
            conn.commit()
        with self.assertRaises(ValueError):
            account_sources.buyer_binding(bad_buyer_db)
        with self.assertRaises(ValueError):
            account_sources.save_source(
                bad_buyer_db,
                {"action": "bind", "shop": "甲店", "shop_uid": "1001", "instance_id": "inst-a", "expected_version": 0},
            )

        not_db = Path(self._tmp.name) / "corrupt.sqlite3"
        not_db.write_bytes(b"not a sqlite database")
        for fn in (
            lambda: account_sources.get_shop_source(not_db, "甲店"),
            lambda: account_sources.list_sources(not_db),
            lambda: account_sources.shop_binding(not_db, "甲店"),
            lambda: account_sources.buyer_binding(not_db),
        ):
            with self.assertRaises(ValueError):
                fn()
        self.assertIsNone(account_sources.binding_lookup(not_db, "buyer_0123456789abcdef0123"))

    def test_save_source_respects_collection_lock(self) -> None:
        _init_db(self.db_path)
        lease = try_acquire_collection_lock(self.db_path)
        self.assertIsNotNone(lease)
        try:
            with self.assertRaises(CollectionBusy):
                self._bind(shop="甲店")
        finally:
            lease.close()

    def test_task_queue_binding_lookup_without_deadlock(self) -> None:
        _init_db(self.db_path)
        self._bind(shop="甲店", shop_uid="1001", operator_uid="9001", instance_id="inst-a")
        binding = account_sources.shop_binding(self.db_path, "甲店")
        queue = TaskQueue(self.db_path, binding_lookup=account_sources.binding_lookup)

        ran: list[str] = []
        task = queue.submit(
            TaskSpec(kind="sync", shop="甲店", job_id="watched_hourly", binding=binding),
            executor=lambda _t: ran.append("ok"),
        )
        self.assertTrue(task.completion.wait(5))
        self.assertEqual(task.state, "done")
        self.assertEqual(ran, ["ok"])

        account_sources.save_source(self.db_path, {"action": "disable", "shop": "甲店", "expected_version": 1})
        stale = queue.submit(
            TaskSpec(kind="sync", shop="甲店", job_id="watched_hourly", binding=binding),
            executor=lambda _t: ran.append("must-not-run"),
        )
        self.assertTrue(stale.completion.wait(5))
        self.assertEqual(stale.state, "failed")
        self.assertIn("无法确认原账号、店铺和网络出口绑定", stale.reason)
        self.assertEqual(ran, ["ok"])

        buyer_fp = _sha("7001")
        _set_buyer_config(self.db_path, instance="buyer-inst", fingerprint=buyer_fp, generation=1)
        buyer = account_sources.buyer_binding(self.db_path)
        btask = queue.submit(
            TaskSpec(kind="sync", job_id="competitor_fetch", shop=None, binding=buyer),
            executor=lambda _t: ran.append("buyer-ok"),
        )
        self.assertTrue(btask.completion.wait(5))
        self.assertEqual(btask.state, "done")
        self.assertEqual(ran, ["ok", "buyer-ok"])

        _set_buyer_config(self.db_path, instance="buyer-inst", fingerprint=buyer_fp, generation=2)
        stale_buyer = queue.submit(
            TaskSpec(kind="sync", job_id="competitor_fetch", shop=None, binding=buyer),
            executor=lambda _t: ran.append("buyer-must-not-run"),
        )
        self.assertTrue(stale_buyer.completion.wait(5))
        self.assertEqual(stale_buyer.state, "failed")
        self.assertIn("无法确认原账号、店铺和网络出口绑定", stale_buyer.reason)
        self.assertEqual(ran, ["ok", "buyer-ok"])


if __name__ == "__main__":
    unittest.main()
