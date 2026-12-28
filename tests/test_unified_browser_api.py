"""Tests for unified managed-browser actions: hide + sync_binding, shop CfT, idle_release."""
from __future__ import annotations

from datetime import datetime
import hashlib
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer
import json
from pathlib import Path
import sqlite3
import tempfile
import threading
import unittest
from unittest import mock

from miao import browser, competitors, schema, server
from miao.config import CN
from miao.db import immediate_transaction, write_connection

ITEM = "1088705488446"
RAW = f"https://item.taobao.com/item.htm?id={ITEM}&utm_source=secret"


class FakeSource:
    """Minimal competitor source double for buyer identity probing."""

    def __init__(self) -> None:
        self.probe_calls: list[str] = []

    def uid_for(self, instance: str) -> str:
        return f"uid-{instance}"

    def probe_buyer_identity(self, buyer_instance: str) -> dict:
        self.probe_calls.append(buyer_instance)
        return {"uid": self.uid_for(buyer_instance), "nick": ""}

    def probe_buyer(self, buyer_instance: str) -> dict:
        return self.probe_buyer_identity(buyer_instance)

    def buyer_fingerprint(self, uid: str) -> str:
        return hashlib.sha256(str(uid).encode("utf-8")).hexdigest()

    def normalize_item_url(self, raw_url: str):
        item_id = raw_url.split("id=", 1)[1].split("&", 1)[0]
        return item_id, f"https://item.taobao.com/item.htm?id={item_id}"


class FakeClock:
    def __init__(self) -> None:
        self.value = datetime(2026, 1, 1, 10, 0, 0, tzinfo=CN)

    def __call__(self) -> datetime:
        return self.value


class FakeManager:
    def __init__(self, role: str) -> None:
        self.role = role
        self.hide_calls: list[tuple[Path, bool, bool]] = []
        self.status_calls: list[Path] = []
        self.wake_calls: list[Path] = []
        self.sync_calls: list[dict] = []
        self.hide_result = {"ok": True, "message": "hidden"}
        self.effective_binding = f"{role}-instance"
        self.running = True

    def get_status(self, db_path, *, include_memory=False):
        self.status_calls.append(Path(db_path))
        return {
            "role": self.role,
            "config": {"enabled": True},
            "effective_binding": self.effective_binding,
        }

    def is_running(self, db_path):
        return self.running

    def get_effective_binding(self, db_path):
        return self.effective_binding

    def ensure_ready_for_collection(self, db_path):
        self.wake_calls.append(Path(db_path))
        return {"managed": True, "ready": True, "woke_up": True}

    def mark_activity(self):
        return None

    def sync_from_bridge(self, db_path, **kwargs):
        self.sync_calls.append({"db_path": Path(db_path), **kwargs})
        return {"ok": False, "error": "未检测到在线的网页浏览器取数桥"}

    def hide(self, db_path, *, auto_bind=True, cleanup_tabs=True):
        self.hide_calls.append((Path(db_path), auto_bind, cleanup_tabs))
        return dict(self.hide_result)


class FakeCftRuntime:
    def __init__(self, install_result: dict | None = None) -> None:
        self.install_result = install_result or {
            "ok": True,
            "installing": True,
            "stage": "downloading",
            "percent": 1,
            "downloaded_mb": 0.1,
            "total_mb": 150.0,
            "error": "",
        }
        self.start_calls: list[Path] = []

    def get_install_state(self) -> dict:
        return dict(self.install_result)

    def start_install_async(self, db_path: Path) -> dict:
        self.start_calls.append(Path(db_path))
        return dict(self.install_result)


class UnifiedBrowserApiTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / "miao.sqlite"
        with write_connection(self.path) as conn:
            schema.ensure_miao_schema(conn)

        self.source = FakeSource()
        self.service = competitors.CompetitorService(
            self.path, source=self.source, clock=FakeClock(), scheduler_enabled=False,
        )
        self.shop_mgr = FakeManager("shop")
        self.buyer_mgr = FakeManager("buyer")
        self.save_calls: list[tuple[Path, dict, str]] = []
        self.config_state: dict[str, dict] = {
            "shop": {"enabled": False},
            "buyer": {"enabled": False},
        }

        def fake_get_manager(*args, **kwargs):
            role = kwargs.get("role") or (args[0] if args else "shop")
            return self.buyer_mgr if role == "buyer" else self.shop_mgr

        def fake_get_config(db_path, *, role="shop"):
            return dict(self.config_state.get(role, {"enabled": False}))

        def fake_save_config(db_path, payload, *, role="shop"):
            self.save_calls.append((Path(db_path), dict(payload), role))
            state = self.config_state.setdefault(role, {"enabled": False})
            if "enabled" in payload:
                state["enabled"] = bool(payload["enabled"])
            if "idle_release" in payload:
                state["idle_release"] = bool(payload["idle_release"])
            if "bind_instance" in payload:
                state["bind_instance"] = str(payload["bind_instance"] or "")
            return {
                "enabled": bool(state.get("enabled", False)),
                "idle_release": bool(state.get("idle_release", False)),
                "bind_instance": str(state.get("bind_instance") or ""),
            }

        self.patches = [
            mock.patch.object(browser, "get_manager", side_effect=fake_get_manager),
            mock.patch.object(browser, "get_buyer_manager", return_value=self.buyer_mgr),
            mock.patch.object(browser, "get_browser_config", side_effect=fake_get_config),
            mock.patch.object(browser, "collect_merchant_instances", return_value=set()),
            mock.patch.object(browser, "is_buyer_instance_conflict", return_value=False),
            mock.patch.object(browser, "save_browser_config", side_effect=fake_save_config),
        ]
        for patch in self.patches:
            patch.start()
            self.addCleanup(patch.stop)

        self.httpd = ThreadingHTTPServer(
            ("127.0.0.1", 0),
            server.make_handler(self.path, competitor_service=self.service),
        )
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()
        self.port = self.httpd.server_address[1]
        self.addCleanup(self._stop)

    def _stop(self) -> None:
        self.httpd.shutdown()
        self.httpd.server_close()
        self.thread.join(5)

    def post(self, path: str, body: dict) -> tuple[int, dict]:
        conn = HTTPConnection("127.0.0.1", self.port, timeout=5)
        payload = json.dumps(body).encode("utf-8")
        conn.request(
            "POST", path, body=payload, headers={"Content-Type": "application/json"},
        )
        resp = conn.getresponse()
        raw = resp.read().decode("utf-8")
        conn.close()
        return resp.status, json.loads(raw) if raw else {}

    def seed_buyer(self, instance: str, label: str = "") -> None:
        payload: dict = {"buyer_instance": instance}
        if label:
            payload["buyer_label"] = label
        competitors.save_buyer(self.path, payload, service=self.service)

    # ---- 1. hide + sync_binding switches the competitor buyer binding ----

    def test_buyer_hide_sync_binding_switches_instance_without_deadlock(self) -> None:
        self.seed_buyer("buyer-old", label="旧备注")
        self.buyer_mgr.effective_binding = "buyer-new"

        status, payload = self.post(
            "/api/browser/action",
            {"role": "buyer", "action": "hide", "enable": True,
             "sync_binding": True, "allow_switch": True},
        )

        self.assertEqual(status, 200, payload)
        self.assertTrue(payload["ok"])
        self.assertTrue(payload["binding_synced"])
        self.assertEqual(payload["buyer"]["binding"]["instance_id"], "buyer-new")
        self.assertEqual(payload["buyer"]["binding"]["label"], "旧备注")
        self.assertEqual(payload["status"]["role"], "buyer")
        self.assertEqual(self.buyer_mgr.hide_calls, [(self.path, True, True)])
        self.assertEqual(self.save_calls[-1], (
            self.path, {"enabled": True}, "buyer",
        ))
        self.assertIn("buyer-new", self.source.probe_calls)
        view = competitors.get_buyer(self.path, service=self.service)
        self.assertEqual(view["binding"]["instance_id"], "buyer-new")

    def test_buyer_hide_sync_binding_failure_keeps_hide_success(self) -> None:
        self.buyer_mgr.effective_binding = "buyer-new"
        with mock.patch.object(
            competitors, "save_buyer",
            side_effect=competitors.CompetitorError("login"),
        ):
            status, payload = self.post(
                "/api/browser/action",
                {"role": "buyer", "action": "hide", "enable": True, "sync_binding": True},
            )

        self.assertEqual(status, 200)
        self.assertTrue(payload["ok"])
        self.assertFalse(payload["binding_synced"])
        self.assertEqual(payload["binding_error_code"], "login")
        self.assertIn("登录", payload["binding_error"])
        self.assertEqual(self.save_calls, [
            (self.path, {"enabled": True}, "buyer"),
            (self.path, {"enabled": False}, "buyer"),
        ])
        self.assertEqual(payload["status"]["role"], "buyer")
        self.assertFalse(self.config_state["buyer"]["enabled"])

    def test_buyer_hide_sync_binding_rejects_changed_account_without_overwrite(self) -> None:
        self.seed_buyer("buyer-1", label="原个人号")
        self.buyer_mgr.effective_binding = "buyer-1"
        with write_connection(self.path, row_factory=sqlite3.Row) as conn:
            old_fp = conn.execute(
                "SELECT buyer_fingerprint FROM competitor_config WHERE id=1"
            ).fetchone()[0]

        with (
            mock.patch.object(
                self.source, "probe_buyer_identity",
                return_value={"uid": "other-personal-uid", "nick": ""},
            ),
            mock.patch.object(competitors, "save_buyer") as save_buyer,
        ):
            status, payload = self.post(
                "/api/browser/action",
                {"role": "buyer", "action": "hide", "enable": True, "sync_binding": True},
            )

        self.assertEqual(status, 200, payload)
        self.assertTrue(payload["ok"])
        self.assertFalse(payload["binding_synced"])
        self.assertEqual(payload["binding_error_code"], "buyer_changed")
        self.assertEqual(
            payload["binding_error"],
            "当前登录的个人账号与原绑定不符，请登录原账号，或在「管理个人账号」中点击「切换个人号」",
        )
        save_buyer.assert_not_called()
        self.assertFalse(self.config_state["buyer"]["enabled"])
        with write_connection(self.path, row_factory=sqlite3.Row) as conn:
            row = conn.execute(
                "SELECT buyer_instance, buyer_fingerprint FROM competitor_config WHERE id=1"
            ).fetchone()
        self.assertEqual(row["buyer_instance"], "buyer-1")
        self.assertEqual(row["buyer_fingerprint"], old_fp)

    def test_buyer_hide_sync_binding_allow_switch_true_rebinds_new_account(self) -> None:
        self.seed_buyer("buyer-1")
        self.buyer_mgr.effective_binding = "buyer-1"
        with write_connection(self.path, row_factory=sqlite3.Row) as conn:
            old_fp = conn.execute(
                "SELECT buyer_fingerprint FROM competitor_config WHERE id=1"
            ).fetchone()[0]

        with mock.patch.object(
            self.source, "probe_buyer_identity",
            return_value={"uid": "new-personal-uid", "nick": ""},
        ):
            status, payload = self.post(
                "/api/browser/action",
                {"role": "buyer", "action": "hide", "enable": True,
                 "sync_binding": True, "allow_switch": True},
            )

        self.assertEqual(status, 200, payload)
        self.assertTrue(payload["binding_synced"])
        self.assertEqual(payload["buyer"]["binding"]["instance_id"], "buyer-1")
        self.assertEqual(payload["buyer"]["binding"]["status"], "verified")
        with write_connection(self.path, row_factory=sqlite3.Row) as conn:
            new_fp = conn.execute(
                "SELECT buyer_fingerprint FROM competitor_config WHERE id=1"
            ).fetchone()[0]
        self.assertNotEqual(new_fp, old_fp)

    def test_buyer_hide_sync_binding_failure_rolls_back_enabled_and_bind_instance(self) -> None:
        self.buyer_mgr.running = False
        self.buyer_mgr.effective_binding = "buyer-new"
        self.config_state["buyer"] = {"enabled": False, "bind_instance": "buyer-old"}
        buyer_profile = browser.get_profile_dir(self.path, role="buyer")

        def fake_detect(profile_dir, *args, **kwargs):
            return "buyer-new" if Path(profile_dir) == buyer_profile else ""

        def dynamic_status(db_path, *, include_memory=False):
            self.buyer_mgr.status_calls.append(Path(db_path))
            cfg = dict(self.config_state.get("buyer") or {})
            return {
                "role": "buyer",
                "config": {
                    "enabled": bool(cfg.get("enabled", False)),
                    "bind_instance": str(cfg.get("bind_instance") or ""),
                },
                "effective_binding": self.buyer_mgr.effective_binding,
            }

        with (
            mock.patch.object(self.buyer_mgr, "get_status", side_effect=dynamic_status),
            mock.patch.object(server.sys, "platform", "linux"),
            mock.patch.object(browser, "_has_linux_display", return_value=False),
            mock.patch.object(browser.virtual_display, "is_available", return_value=True),
            mock.patch.object(browser, "detect_profile_instance_id", side_effect=fake_detect),
            mock.patch.object(
                competitors, "save_buyer",
                side_effect=competitors.CompetitorError("login"),
            ),
        ):
            status, payload = self.post(
                "/api/browser/action",
                {"role": "buyer", "action": "hide", "enable": True, "sync_binding": True},
            )

        self.assertEqual(status, 200, payload)
        self.assertTrue(payload["ok"])
        self.assertFalse(payload["binding_synced"])
        self.assertEqual(self.config_state["buyer"], {
            "enabled": False, "bind_instance": "buyer-old",
        })
        self.assertFalse(payload["status"]["config"]["enabled"])
        self.assertEqual(payload["status"]["config"]["bind_instance"], "buyer-old")

    def test_buyer_hide_sync_from_bridge_failure_rolls_back_and_refreshes_status(self) -> None:
        self.buyer_mgr.running = False
        self.config_state["buyer"] = {"enabled": False, "bind_instance": "buyer-old"}

        def fake_sync(db_path, **kwargs):
            self.config_state["buyer"] = {"enabled": True, "bind_instance": "buyer-new"}
            return {
                "ok": False,
                "code": "buyer_identity_conflict",
                "error": "买家浏览器实例与店铺专用浏览器实例冲突",
            }

        def dynamic_status(db_path, *, include_memory=False):
            self.buyer_mgr.status_calls.append(Path(db_path))
            cfg = dict(self.config_state.get("buyer") or {})
            return {
                "role": "buyer",
                "config": {
                    "enabled": bool(cfg.get("enabled", False)),
                    "bind_instance": str(cfg.get("bind_instance") or ""),
                },
                "effective_binding": self.buyer_mgr.effective_binding,
            }

        with (
            mock.patch.object(self.buyer_mgr, "get_status", side_effect=dynamic_status),
            mock.patch.object(server, "_enable_stopped_buyer_browser", return_value=None),
            mock.patch.object(self.buyer_mgr, "sync_from_bridge", side_effect=fake_sync),
            mock.patch.object(server.sys, "platform", "linux"),
            mock.patch.object(browser, "_has_linux_display", return_value=False),
            mock.patch.object(browser.virtual_display, "is_available", return_value=False),
        ):
            status, payload = self.post(
                "/api/browser/action",
                {"role": "buyer", "action": "hide", "enable": True, "sync_binding": True},
            )

        self.assertEqual(status, 400, payload)
        self.assertFalse(payload["ok"])
        self.assertEqual(payload["code"], "buyer_identity_conflict")
        self.assertEqual(self.config_state["buyer"], {
            "enabled": False, "bind_instance": "buyer-old",
        })
        self.assertFalse(payload["status"]["config"]["enabled"])
        self.assertEqual(payload["status"]["config"]["bind_instance"], "buyer-old")

    def test_buyer_hide_sync_from_bridge_safe_disable_is_not_reenabled_by_rollback(self) -> None:
        self.buyer_mgr.running = False
        self.config_state["buyer"] = {"enabled": True, "bind_instance": "buyer-old"}

        def fake_sync(db_path, **kwargs):
            # 模拟内层 sync_from_bridge post_identity_error 已为安全目的停用买家浏览器。
            self.config_state["buyer"] = {"enabled": False, "bind_instance": "buyer-old"}
            return {
                "ok": False,
                "code": "buyer_identity_conflict",
                "error": "导入后的浏览器登录的是商家店铺账号，已拒绝启用买家无感后台",
                "cleanup_error": "旧进程未能退出",
            }

        def dynamic_status(db_path, *, include_memory=False):
            self.buyer_mgr.status_calls.append(Path(db_path))
            cfg = dict(self.config_state.get("buyer") or {})
            return {
                "role": "buyer",
                "config": {
                    "enabled": bool(cfg.get("enabled", False)),
                    "bind_instance": str(cfg.get("bind_instance") or ""),
                },
                "effective_binding": self.buyer_mgr.effective_binding,
            }

        with (
            mock.patch.object(self.buyer_mgr, "get_status", side_effect=dynamic_status),
            mock.patch.object(server, "_enable_stopped_buyer_browser", return_value=None),
            mock.patch.object(self.buyer_mgr, "sync_from_bridge", side_effect=fake_sync),
            mock.patch.object(server.sys, "platform", "linux"),
            mock.patch.object(browser, "_has_linux_display", return_value=False),
            mock.patch.object(browser.virtual_display, "is_available", return_value=False),
        ):
            status, payload = self.post(
                "/api/browser/action",
                {"role": "buyer", "action": "hide", "enable": True, "sync_binding": True},
            )

        self.assertEqual(status, 400, payload)
        self.assertFalse(payload["ok"])
        self.assertEqual(payload["code"], "buyer_identity_conflict")
        self.assertFalse(self.config_state["buyer"]["enabled"])
        self.assertFalse(payload["status"]["config"]["enabled"])

    def test_buyer_hide_running_conflict_rolls_back_bind_and_refreshes_status(self) -> None:
        self.buyer_mgr.running = True
        self.config_state["buyer"] = {"enabled": False, "bind_instance": "buyer-old"}

        def fake_hide(db_path, **kwargs):
            self.config_state["buyer"] = {
                "enabled": False, "bind_instance": "shop-profile-inst",
            }
            return {
                "ok": False,
                "code": "buyer_identity_conflict",
                "error": "买家浏览器实例与店铺专用浏览器实例冲突",
                "status": {
                    "role": "buyer",
                    "config": {"enabled": False, "bind_instance": "shop-profile-inst"},
                },
            }

        def dynamic_status(db_path, *, include_memory=False):
            self.buyer_mgr.status_calls.append(Path(db_path))
            cfg = dict(self.config_state.get("buyer") or {})
            return {
                "role": "buyer",
                "config": {
                    "enabled": bool(cfg.get("enabled", False)),
                    "bind_instance": str(cfg.get("bind_instance") or ""),
                },
                "effective_binding": self.buyer_mgr.effective_binding,
            }

        with (
            mock.patch.object(self.buyer_mgr, "get_status", side_effect=dynamic_status),
            mock.patch.object(self.buyer_mgr, "hide", side_effect=fake_hide) as hide_mock,
        ):
            status, payload = self.post(
                "/api/browser/action",
                {"role": "buyer", "action": "hide", "enable": True, "sync_binding": True},
            )

        hide_mock.assert_called_once_with(self.path, auto_bind=True)
        self.assertEqual(status, 400, payload)
        self.assertFalse(payload["ok"])
        self.assertEqual(payload["code"], "buyer_identity_conflict")
        self.assertEqual(self.config_state["buyer"], {
            "enabled": False, "bind_instance": "buyer-old",
        })
        self.assertFalse(payload["status"]["config"]["enabled"])
        self.assertEqual(payload["status"]["config"]["bind_instance"], "buyer-old")

    def test_buyer_hide_verify_conflict_rolls_back_bind_and_returns_code(self) -> None:
        self.buyer_mgr.running = True
        self.config_state["buyer"] = {"enabled": False, "bind_instance": "buyer-old"}

        def fake_hide(db_path, **kwargs):
            self.config_state["buyer"] = {
                "enabled": False, "bind_instance": "shop-profile-inst",
            }
            return {
                "ok": True,
                "message": "hidden",
                "status": {
                    "role": "buyer",
                    "effective_binding": "shop-profile-inst",
                    "config": {"enabled": False, "bind_instance": "shop-profile-inst"},
                },
            }

        def dynamic_status(db_path, *, include_memory=False):
            self.buyer_mgr.status_calls.append(Path(db_path))
            cfg = dict(self.config_state.get("buyer") or {})
            return {
                "role": "buyer",
                "config": {
                    "enabled": bool(cfg.get("enabled", False)),
                    "bind_instance": str(cfg.get("bind_instance") or ""),
                },
                "effective_binding": self.buyer_mgr.effective_binding,
            }

        with (
            mock.patch.object(self.buyer_mgr, "get_status", side_effect=dynamic_status),
            mock.patch.object(self.buyer_mgr, "hide", side_effect=fake_hide),
            mock.patch.object(
                browser, "collect_merchant_instances",
                return_value={"shop-profile-inst"},
            ),
        ):
            status, payload = self.post(
                "/api/browser/action",
                {"role": "buyer", "action": "hide", "enable": True, "sync_binding": True},
            )

        self.assertEqual(status, 400, payload)
        self.assertFalse(payload["ok"])
        self.assertEqual(payload["code"], "buyer_identity_conflict")
        self.assertEqual(self.config_state["buyer"], {
            "enabled": False, "bind_instance": "buyer-old",
        })
        self.assertFalse(payload["status"]["config"]["enabled"])
        self.assertEqual(payload["status"]["config"]["bind_instance"], "buyer-old")

    def test_buyer_hide_sync_binding_backfills_legacy_fingerprint(self) -> None:
        self.seed_buyer("buyer-legacy", label="旧备注")
        with write_connection(self.path) as conn:
            conn.execute("UPDATE competitor_config SET buyer_fingerprint='' WHERE id=1")
        self.buyer_mgr.effective_binding = "buyer-legacy"

        status, payload = self.post(
            "/api/browser/action",
            {"role": "buyer", "action": "hide", "enable": True, "sync_binding": True},
        )

        self.assertEqual(status, 200, payload)
        self.assertTrue(payload["ok"])
        self.assertTrue(payload["binding_synced"])
        self.assertEqual(payload["buyer"]["binding"]["instance_id"], "buyer-legacy")
        self.assertEqual(payload["buyer"]["binding"]["status"], "verified")
        self.assertEqual(payload["buyer"]["binding"]["label"], "旧备注")
        with write_connection(self.path, row_factory=sqlite3.Row) as conn:
            fingerprint = conn.execute(
                "SELECT buyer_fingerprint FROM competitor_config WHERE id=1"
            ).fetchone()[0]
        self.assertTrue(fingerprint)
        self.assertIn("buyer-legacy", self.source.probe_calls)

    def test_buyer_hide_does_not_backfill_when_fingerprint_state_unreadable(self) -> None:
        self.seed_buyer("buyer-1", label="旧备注")
        self.buyer_mgr.effective_binding = "buyer-1"
        self.source.probe_calls.clear()
        with (
            mock.patch.object(server, "_buyer_binding_fingerprint_state", return_value=None),
            mock.patch.object(competitors, "save_buyer") as save_buyer,
        ):
            status, payload = self.post(
                "/api/browser/action",
                {"role": "buyer", "action": "hide", "enable": True, "sync_binding": True},
            )

        self.assertEqual(status, 200, payload)
        self.assertTrue(payload["ok"])
        self.assertFalse(payload["binding_synced"])
        self.assertEqual(payload["binding_error_code"], "internal_error")
        save_buyer.assert_not_called()
        self.assertEqual(self.config_state["buyer"]["enabled"], False)
        self.assertEqual(self.source.probe_calls, [])

    def test_buyer_hide_reverifies_when_fingerprint_present_despite_stale_status(self) -> None:
        self.seed_buyer("buyer-1", label="旧备注")
        self.buyer_mgr.effective_binding = "buyer-1"
        self.source.probe_calls.clear()
        stale_view = {
            "binding": {
                "instance_id": "buyer-1",
                "label": "旧备注",
                "status": "buyer_identity_required",
                "last_error": "buyer_identity_required",
            },
        }
        with (
            mock.patch.object(server, "_buyer_binding_fingerprint_state", return_value=True),
            mock.patch.object(competitors, "get_buyer", return_value=stale_view),
            mock.patch.object(
                self.source, "probe_buyer_identity",
                return_value={"uid": "other-personal-uid", "nick": ""},
            ) as probe_mock,
            mock.patch.object(competitors, "save_buyer") as save_buyer,
        ):
            status, payload = self.post(
                "/api/browser/action",
                {"role": "buyer", "action": "hide", "enable": True, "sync_binding": True},
            )

        self.assertEqual(status, 200, payload)
        self.assertFalse(payload["binding_synced"])
        self.assertEqual(payload["binding_error_code"], "buyer_changed")
        save_buyer.assert_not_called()
        probe_mock.assert_called_once_with("buyer-1")
        self.assertEqual(self.config_state["buyer"]["enabled"], False)

    def test_buyer_hide_rejects_non_bool_allow_switch(self) -> None:
        for bad in ("true", 1, None, [], {}):
            with self.subTest(allow_switch=bad):
                status, payload = self.post(
                    "/api/browser/action",
                    {"role": "buyer", "action": "hide", "enable": True,
                     "sync_binding": True, "allow_switch": bad},
                )
                self.assertEqual(status, 400)
                self.assertEqual(payload["code"], "invalid_request")
        self.assertEqual(self.buyer_mgr.hide_calls, [])
        self.assertEqual(self.save_calls, [])

    def test_buyer_hide_without_sync_binding_does_not_save_buyer(self) -> None:
        self.buyer_mgr.effective_binding = "buyer-new"
        with mock.patch.object(competitors, "save_buyer") as save_buyer:
            status, payload = self.post(
                "/api/browser/action",
                {"role": "buyer", "action": "hide", "enable": True},
            )

        self.assertEqual(status, 200)
        self.assertTrue(payload["ok"])
        self.assertNotIn("binding_synced", payload)
        self.assertNotIn("buyer", payload)
        save_buyer.assert_not_called()

    def test_buyer_hide_after_closing_window_with_virtual_display_enables_and_binds(self) -> None:
        self.seed_buyer("buyer-old", label="旧备注")
        self.buyer_mgr.running = False
        self.buyer_mgr.effective_binding = "buyer-local"
        buyer_profile = browser.get_profile_dir(self.path, role="buyer")

        def fake_detect(profile_dir, *args, **kwargs):
            return "buyer-local" if Path(profile_dir) == buyer_profile else ""

        with (
            mock.patch.object(server.sys, "platform", "linux"),
            mock.patch.object(browser, "_has_linux_display", return_value=False),
            mock.patch.object(browser.virtual_display, "is_available", return_value=True),
            mock.patch.object(browser, "detect_profile_instance_id", side_effect=fake_detect),
        ):
            status, payload = self.post(
                "/api/browser/action",
                {"role": "buyer", "action": "hide", "enable": True,
                 "sync_binding": True, "allow_switch": True},
            )

        self.assertEqual(status, 200, payload)
        self.assertTrue(payload["ok"])
        self.assertTrue(payload["binding_synced"])
        self.assertEqual(payload["buyer"]["binding"]["instance_id"], "buyer-local")
        self.assertEqual(payload["buyer"]["binding"]["status"], "verified")
        self.assertEqual(payload["status"]["role"], "buyer")
        self.assertEqual(self.buyer_mgr.hide_calls, [])
        self.assertEqual(self.buyer_mgr.sync_calls, [])
        self.assertEqual(
            [p.resolve() for p in self.buyer_mgr.wake_calls], [self.path.resolve()],
        )
        self.assertIn((self.path, {"enabled": True}, "buyer"), self.save_calls)
        self.assertIn("buyer-local", self.source.probe_calls)
        view = competitors.get_buyer(self.path, service=self.service)
        self.assertEqual(view["binding"]["instance_id"], "buyer-local")

    def test_buyer_hide_when_stopped_rejects_conflicting_profile_instance(self) -> None:
        self.buyer_mgr.running = False
        self.buyer_mgr.effective_binding = "shop-profile-inst"
        with (
            mock.patch.object(server.sys, "platform", "linux"),
            mock.patch.object(browser, "_has_linux_display", return_value=False),
            mock.patch.object(browser.virtual_display, "is_available", return_value=True),
            mock.patch.object(
                browser, "detect_profile_instance_id", return_value="shop-profile-inst",
            ),
            mock.patch.object(
                browser, "collect_merchant_instances",
                return_value={"shop-profile-inst"}, create=True,
            ),
        ):
            status, payload = self.post(
                "/api/browser/action",
                {"role": "buyer", "action": "hide", "enable": True, "sync_binding": True},
            )

        self.assertEqual(status, 400, payload)
        self.assertFalse(payload["ok"])
        self.assertEqual(payload["code"], "buyer_identity_conflict")
        self.assertIn("冲突", payload["error"])
        self.assertEqual(self.save_calls, [])
        self.assertEqual(self.buyer_mgr.sync_calls, [])
        self.assertEqual(self.buyer_mgr.hide_calls, [])
        self.assertEqual(self.source.probe_calls, [])

    def test_risk_pause_is_cleared_after_hide_sync_binding_verification(self) -> None:
        self.seed_buyer("buyer-1")
        competitors.save_item(
            self.path, {"url": RAW, "enabled": True}, service=self.service,
        )
        with write_connection(self.path) as conn, immediate_transaction(conn):
            conn.execute(
                "UPDATE competitor_config SET paused_reason='risk', "
                "paused_at='2026-01-01T10:00:00+08:00', last_error='risk' WHERE id=1"
            )
            conn.execute(
                "UPDATE competitor_states SET last_error='risk', "
                "risk_stage='item_html', next_run_at=NULL WHERE item_id=?",
                (ITEM,),
            )
        paused_view = competitors.get_buyer(self.path, service=self.service)
        self.assertEqual(paused_view["binding"]["status"], "paused")
        self.buyer_mgr.effective_binding = "buyer-1"

        status, payload = self.post(
            "/api/browser/action",
            {"role": "buyer", "action": "hide", "enable": True, "sync_binding": True},
        )

        self.assertEqual(status, 200)
        self.assertTrue(payload["ok"])
        self.assertTrue(payload["binding_synced"])
        self.assertEqual(payload["buyer"]["binding"]["status"], "verified")
        self.assertIsNone(payload["buyer"]["binding"]["last_error"])
        with write_connection(self.path, row_factory=sqlite3.Row) as conn:
            row = conn.execute(
                "SELECT paused_reason, paused_at, last_error FROM competitor_config WHERE id=1"
            ).fetchone()
            self.assertIsNone(row["paused_reason"])
            self.assertIsNone(row["paused_at"])
            self.assertIsNone(row["last_error"])
            state = conn.execute(
                "SELECT next_run_at FROM competitor_states WHERE item_id=?", (ITEM,)
            ).fetchone()
            self.assertIsNotNone(state["next_run_at"])

    def test_buyer_sync_from_bridge_action_rolls_back_on_verification_failure(self) -> None:
        self.seed_buyer("buyer-1", label="原个人号")
        self.config_state["buyer"] = {"enabled": False, "bind_instance": "buyer-old"}

        def fake_sync(db_path, **kwargs):
            self.config_state["buyer"] = {"enabled": True, "bind_instance": "buyer-1"}
            return {"ok": True, "instance_id": "buyer-1", "status": {"role": "buyer"}}

        def dynamic_status(db_path, *, include_memory=False):
            self.buyer_mgr.status_calls.append(Path(db_path))
            cfg = dict(self.config_state.get("buyer") or {})
            return {
                "role": "buyer",
                "config": {
                    "enabled": bool(cfg.get("enabled", False)),
                    "bind_instance": str(cfg.get("bind_instance") or ""),
                },
                "effective_binding": self.buyer_mgr.effective_binding,
            }

        with (
            mock.patch.object(self.buyer_mgr, "sync_from_bridge", side_effect=fake_sync),
            mock.patch.object(self.buyer_mgr, "get_status", side_effect=dynamic_status),
            mock.patch.object(
                self.source, "probe_buyer_identity",
                return_value={"uid": "other-personal-uid", "nick": ""},
            ),
        ):
            status, payload = self.post(
                "/api/browser/action",
                {"role": "buyer", "action": "sync_from_bridge", "sync_binding": True},
            )

        self.assertEqual(status, 200, payload)
        self.assertTrue(payload["ok"])
        self.assertFalse(payload["binding_synced"])
        self.assertEqual(payload["binding_error_code"], "buyer_changed")
        self.assertEqual(self.config_state["buyer"], {
            "enabled": False, "bind_instance": "buyer-old",
        })
        self.assertFalse(payload["status"]["config"]["enabled"])
        self.assertEqual(payload["status"]["config"]["bind_instance"], "buyer-old")
        self.assertTrue(self.buyer_mgr.status_calls)

    def test_buyer_sync_from_bridge_action_rejects_non_bool_allow_switch(self) -> None:
        for bad in ("true", 1, None, [], {}):
            with self.subTest(allow_switch=bad):
                status, payload = self.post(
                    "/api/browser/action",
                    {"role": "buyer", "action": "sync_from_bridge",
                     "allow_switch": bad},
                )
                self.assertEqual(status, 400)
                self.assertEqual(payload["code"], "invalid_request")
        self.assertEqual(self.buyer_mgr.sync_calls, [])

    # ---- 2. shop CfT install and idle_release ----

    def test_shop_install_cft_and_immediate_failure(self) -> None:
        fake = FakeCftRuntime()
        with (
            mock.patch.object(server, "cft_runtime", fake),
            mock.patch.object(browser, "cft_runtime", fake),
        ):
            status, payload = self.post(
                "/api/browser/action",
                {"role": "shop", "action": "install_cft"},
            )
        self.assertEqual(status, 200)
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["cft"], fake.install_result)
        self.assertEqual(payload["status"]["role"], "shop")
        self.assertEqual(fake.start_calls, [self.path])

        failing = FakeCftRuntime({
            "ok": False,
            "installing": False,
            "stage": "error",
            "percent": 0,
            "downloaded_mb": 0.0,
            "total_mb": 0.0,
            "error": "下载失败",
        })
        with (
            mock.patch.object(server, "cft_runtime", failing),
            mock.patch.object(browser, "cft_runtime", failing),
        ):
            status, payload = self.post(
                "/api/browser/action",
                {"role": "shop", "action": "install_cft"},
            )
        self.assertEqual(status, 400)
        self.assertFalse(payload["ok"])
        self.assertIn("下载失败", payload["error"])
        self.assertEqual(payload["status"]["role"], "shop")

    def test_shop_hide_saves_idle_release_and_returns_status(self) -> None:
        status, payload = self.post(
            "/api/browser/action",
            {"role": "shop", "action": "hide", "enable": True, "idle_release": True},
        )
        self.assertEqual(status, 200)
        self.assertTrue(payload["ok"])
        self.assertEqual(self.shop_mgr.hide_calls, [(self.path, True, True)])
        self.assertEqual(self.save_calls[-1], (
            self.path, {"enabled": True, "idle_release": True}, "shop",
        ))
        self.assertEqual(payload["status"]["role"], "shop")

        status, payload = self.post(
            "/api/browser/action",
            {"role": "shop", "action": "hide", "enable": True},
        )
        self.assertEqual(status, 200)
        self.assertEqual(self.save_calls[-1], (
            self.path, {"enabled": True}, "shop",
        ))
        self.assertEqual(payload["status"]["role"], "shop")

    def test_shop_hide_rejects_non_bool_idle_release(self) -> None:
        for bad_value in ("false", 1, 0, None, [], {}):
            with self.subTest(idle_release=bad_value):
                self.save_calls.clear()
                status, payload = self.post(
                    "/api/browser/action",
                    {"role": "shop", "action": "hide", "enable": True,
                     "idle_release": bad_value},
                )
                self.assertEqual(status, 400)
                self.assertFalse(payload["ok"])
                self.assertEqual(payload["code"], "invalid_request")
                self.assertEqual(self.shop_mgr.hide_calls, [])
                self.assertEqual(self.save_calls, [])

    def test_shop_hide_persists_idle_release_before_hide_call(self) -> None:
        observed: dict[str, object] = {}
        original_hide = self.shop_mgr.hide

        def recording_hide(db_path, **kwargs):
            observed["config"] = dict(self.config_state.get("shop", {}))
            observed["save_calls"] = list(self.save_calls)
            return original_hide(db_path, **kwargs)

        self.shop_mgr.hide = recording_hide

        status, payload = self.post(
            "/api/browser/action",
            {"role": "shop", "action": "hide", "enable": True, "idle_release": True},
        )

        self.assertEqual(status, 200)
        self.assertTrue(payload["ok"])
        self.assertIs(observed["config"].get("idle_release"), True)
        self.assertIn(
            (self.path, {"idle_release": True}, "shop"),
            observed["save_calls"],
        )
        self.assertEqual(self.shop_mgr.hide_calls, [(self.path, True, True)])
        self.assertEqual(self.save_calls[-1], (
            self.path, {"enabled": True, "idle_release": True}, "shop",
        ))

    def test_shop_hide_failure_rolls_back_idle_release(self) -> None:
        self.shop_mgr.hide_result = {"ok": False, "error": "专用浏览器当前未运行"}

        status, payload = self.post(
            "/api/browser/action",
            {"role": "shop", "action": "hide", "enable": True, "idle_release": True},
        )

        self.assertEqual(status, 400)
        self.assertFalse(payload["ok"])
        self.assertIs(self.config_state["shop"].get("idle_release"), False)
        self.assertEqual(self.save_calls, [
            (self.path, {"idle_release": True}, "shop"),
            (self.path, {"idle_release": False}, "shop"),
        ])


class RollbackBrowserConfigTests(unittest.TestCase):
    def test_rollback_falls_back_to_enabled_when_prev_bind_conflicts(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "miao.sqlite"
            state = {"enabled": True, "bind_instance": "buyer-new"}
            saved: list[dict] = []

            def fake_get_config(db_path, *, role="shop"):
                return dict(state)

            def fake_save_config(db_path, payload, *, role="shop"):
                saved.append(dict(payload))
                if (
                    "bind_instance" in payload
                    and payload["bind_instance"] == "shop-profile-inst"
                ):
                    raise ValueError("买家托管浏览器实例与店铺实例冲突")
                if "enabled" in payload:
                    state["enabled"] = bool(payload["enabled"])
                if "bind_instance" in payload:
                    state["bind_instance"] = str(payload["bind_instance"] or "")
                return dict(state)

            mgr = mock.MagicMock()
            mgr.get_status.return_value = {"role": "buyer", "enabled": False}
            with (
                mock.patch.object(browser, "get_browser_config", side_effect=fake_get_config),
                mock.patch.object(browser, "save_browser_config", side_effect=fake_save_config),
            ):
                status = server._rollback_browser_config(
                    db,
                    mgr,
                    {"enabled": False, "bind_instance": "shop-profile-inst"},
                    "buyer",
                )

        self.assertFalse(state["enabled"])
        self.assertEqual(saved, [
            {"enabled": False, "bind_instance": "shop-profile-inst"},
            {"enabled": False},
        ])
        self.assertEqual(status, {"role": "buyer", "enabled": False})

    def test_rollback_failure_forces_disable_when_prev_and_cur_enabled(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "miao.sqlite"
            state = {"enabled": True, "bind_instance": "buyer-new"}
            saved: list[dict] = []

            def fake_get_config(db_path, *, role="shop"):
                return dict(state)

            def fake_save_config(db_path, payload, *, role="shop"):
                saved.append(dict(payload))
                if (
                    "bind_instance" in payload
                    and payload["bind_instance"] == "shop-profile-inst"
                ):
                    raise ValueError("买家托管浏览器实例与店铺实例冲突")
                if "enabled" in payload:
                    state["enabled"] = bool(payload["enabled"])
                if "bind_instance" in payload:
                    state["bind_instance"] = str(payload["bind_instance"] or "")
                return dict(state)

            mgr = mock.MagicMock()
            mgr.get_status.return_value = {"role": "buyer", "enabled": False}
            with (
                mock.patch.object(browser, "get_browser_config", side_effect=fake_get_config),
                mock.patch.object(browser, "save_browser_config", side_effect=fake_save_config),
            ):
                status = server._rollback_browser_config(
                    db,
                    mgr,
                    {"enabled": True, "bind_instance": "shop-profile-inst"},
                    "buyer",
                )

        self.assertFalse(state["enabled"])
        self.assertEqual(saved, [
            {"bind_instance": "shop-profile-inst"},
            {"enabled": False},
        ])
        self.assertEqual(status, {"role": "buyer", "enabled": False})


class VerifyBuyerHideBindingTests(unittest.TestCase):
    def test_conflict_status_with_empty_binding_returns_buyer_identity_conflict(self) -> None:
        db = Path("/tmp/miao-verify.sqlite")
        res = {
            "ok": True,
            "status": {
                "effective_binding": "",
                "detected_instance_id": "",
                "conflict": True,
            },
        }
        with mock.patch.object(
            competitors, "_buyer_instance_conflict", return_value=False,
        ) as conflict:
            out = server._verify_buyer_hide_binding(db, mock.MagicMock(), res)

        self.assertFalse(out["ok"])
        self.assertEqual(out["code"], "buyer_identity_conflict")
        conflict.assert_not_called()

    def test_detected_conflicting_instance_with_empty_binding_returns_conflict(self) -> None:
        db = Path("/tmp/miao-verify.sqlite")
        res = {
            "ok": True,
            "status": {
                "effective_binding": "",
                "detected_instance_id": "shop-profile-inst",
                "conflict": False,
            },
        }
        with mock.patch.object(
            competitors, "_buyer_instance_conflict",
            side_effect=lambda _db, inst: inst == "shop-profile-inst",
        ) as conflict:
            out = server._verify_buyer_hide_binding(db, mock.MagicMock(), res)

        self.assertFalse(out["ok"])
        self.assertEqual(out["code"], "buyer_identity_conflict")
        conflict.assert_called_once_with(db, "shop-profile-inst")


if __name__ == "__main__":
    unittest.main()
