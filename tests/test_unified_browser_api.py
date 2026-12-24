"""Tests for unified managed-browser actions: hide + sync_binding, shop CfT, idle_release."""
from __future__ import annotations

from datetime import datetime
import hashlib
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer
import json
from pathlib import Path
import tempfile
import threading
import unittest
from unittest import mock

from miao import browser, competitors, schema, server
from miao.config import CN
from miao.db import write_connection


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
        self.hide_result = {"ok": True, "message": "hidden"}
        self.effective_binding = f"{role}-instance"

    def get_status(self, db_path, *, include_memory=False):
        self.status_calls.append(Path(db_path))
        return {
            "role": self.role,
            "config": {"enabled": True},
            "effective_binding": self.effective_binding,
        }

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
            return {
                "enabled": bool(state.get("enabled", False)),
                "idle_release": bool(state.get("idle_release", False)),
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
            {"role": "buyer", "action": "hide", "enable": True, "sync_binding": True},
        )

        self.assertEqual(status, 200)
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
        self.assertEqual(self.save_calls[-1], (
            self.path, {"enabled": True}, "buyer",
        ))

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


if __name__ == "__main__":
    unittest.main()
