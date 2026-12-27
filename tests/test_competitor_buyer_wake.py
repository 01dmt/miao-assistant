"""Tests for managed buyer browser on-demand wake, idle release and API roles."""
from __future__ import annotations

from datetime import datetime, timedelta
import hashlib
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer
import json
from pathlib import Path
import tempfile
import threading
import unittest
from unittest import mock

from miao import auth, browser, competitors, schema, server
from miao.config import CN
from miao.db import immediate_transaction, write_connection

ITEM = "1088705488446"
CANONICAL = f"https://item.taobao.com/item.htm?id={ITEM}"
RAW = f"https://item.taobao.com/item.htm?id={ITEM}&utm_source=secret"


class FakeSourceError(Exception):
    def __init__(self, code, message=""):
        self.code = code
        super().__init__(message)


class FakeSource:
    def __init__(self, log):
        self.log = log
        self.fetch_calls = []
        self.probe_calls = []
        self.uid_by_instance = {}
        self.result = {
            "title": "合成暖手宝",
            "main_images_1x1": ["https://img.example/1x1.jpg"],
            "main_images_3x4": ["https://img.example/3x4.jpg"],
            "main_video_url": "https://video.example/v.mp4",
            "skus": [{
                "sku_id": "s1", "name": "粉色", "image_url": "https://img.example/sku.jpg",
                "price": "39.90", "price_label": "39.90", "sale_price": "29.90",
                "sale_price_label": "29.90",
            }],
            "missing": [],
        }

    def uid_for(self, instance):
        return self.uid_by_instance.get(instance) or f"uid-{instance}"

    def probe_buyer_identity(self, buyer_instance):
        self.probe_calls.append(buyer_instance)
        self.log.append("probe")
        return {"uid": self.uid_for(buyer_instance), "nick": ""}

    def probe_buyer(self, buyer_instance):
        return self.probe_buyer_identity(buyer_instance)

    def buyer_fingerprint(self, uid):
        return hashlib.sha256(str(uid).encode("utf-8")).hexdigest()

    def normalize_item_url(self, raw_url):
        item_id = raw_url.split("id=", 1)[1].split("&", 1)[0]
        return item_id, f"https://item.taobao.com/item.htm?id={item_id}"

    def fetch_competitor(self, canonical_url, *, buyer_instance,
                         expected_buyer_fingerprint):
        self.fetch_calls.append((canonical_url, buyer_instance, expected_buyer_fingerprint))
        self.log.append("fetch")
        current_fp = self.buyer_fingerprint(self.uid_for(buyer_instance))
        if current_fp != expected_buyer_fingerprint:
            raise FakeSourceError("identity_unverified")
        return json.loads(json.dumps(self.result))


class FakeClock:
    def __init__(self):
        self.value = datetime(2026, 1, 1, 10, 0, 0, tzinfo=CN)

    def __call__(self):
        return self.value

    def advance(self, **kwargs):
        self.value = self.value + timedelta(**kwargs)


class FakeBuyerManager:
    def __init__(self, log):
        self.log = log
        self.binding = "buyer-1"
        self.wake_result = {"managed": True, "ready": True, "woke_up": True}
        self.ensure_calls = []
        self.activity_calls = 0
        self.status_calls = []
        self.status = {
            "platform": "macos",
            "role": "buyer",
            "config": {"enabled": True},
            "running": False,
        }

    def ensure_ready_for_collection(self, db_path):
        self.ensure_calls.append(Path(db_path))
        self.log.append("ensure")
        return dict(self.wake_result)

    def mark_activity(self):
        self.activity_calls += 1
        self.log.append("mark_activity")

    def get_effective_binding(self, db_path):
        return self.binding

    def get_status(self, db_path, *, include_memory=False):
        self.status_calls.append((Path(db_path), include_memory))
        return dict(self.status)


class WakeBase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / "miao.sqlite"
        with write_connection(self.path) as conn:
            schema.ensure_miao_schema(conn)
        self.log = []
        self.source = FakeSource(self.log)
        self.clock = FakeClock()
        self.service = competitors.CompetitorService(
            self.path, source=self.source, clock=self.clock, scheduler_enabled=False,
        )
        self.mgr = FakeBuyerManager(self.log)
        self.buyer_cfg = {"enabled": False}
        self.config_roles = []

        def fake_buyer_config(db_path=None, *, role="shop"):
            self.config_roles.append(role)
            if role == "buyer":
                return dict(self.buyer_cfg)
            return {"enabled": False}

        self.get_manager_patch = mock.patch.object(
            browser, "get_buyer_manager", return_value=self.mgr, create=True,
        )
        self.get_config_patch = mock.patch.object(
            browser, "get_browser_config", side_effect=fake_buyer_config,
        )
        self.get_manager_patch.start()
        self.get_config_patch.start()
        self.addCleanup(self.get_manager_patch.stop)
        self.addCleanup(self.get_config_patch.stop)

    def bind(self, instance="buyer-1"):
        return competitors.save_buyer(
            self.path, {"buyer_instance": instance}, service=self.service,
        )

    def save_item(self, body=None):
        payload = {"url": RAW, "enabled": True}
        if body:
            payload.update(body)
        return competitors.save_item(self.path, payload, service=self.service)

    def enable_managed_buyer(self, binding="buyer-1"):
        self.buyer_cfg = {"enabled": True}
        self.mgr.binding = binding


class CompetitorBuyerWakeTests(WakeBase):
    def test_check_buyer_wakes_managed_buyer_and_marks_activity(self):
        self.bind("buyer-1")
        self.enable_managed_buyer("buyer-1")
        self.log.clear()

        result = self.service.check_buyer({"buyer_instance": "buyer-1"})

        self.assertTrue(result["ok"])
        self.assertEqual(len(self.mgr.ensure_calls), 1)
        self.assertEqual(self.mgr.ensure_calls[0], self.service.db_path)
        self.assertEqual(self.log, ["ensure", "probe", "mark_activity"])
        self.assertEqual(self.mgr.activity_calls, 1)
        self.assertEqual(result["buyer_browser"], self.mgr.status)

    def test_execute_fetch_wakes_managed_buyer_before_source(self):
        self.bind("buyer-1")
        self.save_item()
        token = self.service.fetch_token(ITEM, trigger="manual")
        self.enable_managed_buyer("buyer-1")
        self.log.clear()

        result = self.service.execute_fetch(token)

        self.assertEqual(result["status"], "ok")
        self.assertEqual(len(self.mgr.ensure_calls), 1)
        self.assertEqual(self.log, ["ensure", "fetch", "mark_activity"])
        self.assertEqual(len(self.source.fetch_calls), 1)

    def test_discover_buyers_wakes_managed_buyer_before_probe(self):
        self.enable_managed_buyer("external-instance")
        listed = {"instances": [{
            "id": "buyer-x", "uid": "buyer-uid", "nick": "买家甲", "loggedIn": True,
        }]}
        self.log.clear()
        with mock.patch.object(auth, "_run_bridge_account_op", return_value=listed):
            payload = self.service.discover_buyers()

        self.assertEqual([entry["instance_id"] for entry in payload["instances"]], ["buyer-x"])
        self.assertEqual(len(self.mgr.ensure_calls), 1)
        self.assertEqual(self.log, ["ensure", "mark_activity"])

    def test_disabled_buyer_browser_never_wakes(self):
        self.bind("buyer-1")
        self.save_item()
        token = self.service.fetch_token(ITEM, trigger="manual")
        self.buyer_cfg = {"enabled": False}
        self.mgr.binding = "buyer-1"
        self.log.clear()

        self.assertTrue(self.service.check_buyer({"buyer_instance": "buyer-1"})["ok"])
        self.assertEqual(self.service.execute_fetch(token)["status"], "ok")
        with mock.patch.object(auth, "_run_bridge_account_op", return_value={"instances": []}):
            self.service.discover_buyers()

        self.assertEqual(self.mgr.ensure_calls, [])
        self.assertEqual(self.mgr.activity_calls, 0)

    def test_external_binding_never_wakes_or_disturbs_external_chrome(self):
        self.bind("buyer-1")
        self.save_item()
        token = self.service.fetch_token(ITEM, trigger="manual")
        self.enable_managed_buyer("external-instance")
        self.log.clear()

        self.assertTrue(self.service.check_buyer({"buyer_instance": "buyer-1"})["ok"])
        self.assertEqual(self.service.execute_fetch(token)["status"], "ok")

        self.assertEqual(self.mgr.ensure_calls, [])
        self.assertEqual(self.mgr.activity_calls, 0)

    def test_check_buyer_not_ready_fails_gracefully_with_bridge_unavailable(self):
        self.bind("buyer-1")
        self.save_item()
        token = self.service.fetch_token(ITEM, trigger="manual")
        self.enable_managed_buyer("buyer-1")
        self.mgr.wake_result = {
            "managed": True, "ready": False, "error": "买家浏览器尚未加载取数桥插件",
        }
        self.source.probe_calls.clear()
        self.log.clear()

        result = self.service.check_buyer({"buyer_instance": "buyer-1"})

        self.assertFalse(result["ok"])
        self.assertEqual(result["code"], "bridge_unavailable")
        self.assertNotIn("probe", self.log)
        self.assertEqual(self.source.probe_calls, [])

        fetched = self.service.execute_fetch(token)
        self.assertEqual(fetched["status"], "error")
        self.assertEqual(fetched["code"], "bridge_unavailable")
        self.assertEqual(self.source.fetch_calls, [])
        self.assertNotIn("fetch", self.log)

    def test_check_buyer_not_ready_conflict_passes_through_buyer_identity_conflict(self):
        self.bind("buyer-1")
        self.enable_managed_buyer("buyer-1")
        self.mgr.wake_result = {
            "managed": True,
            "ready": False,
            "code": "buyer_identity_conflict",
            "error": "买家浏览器实例与店铺专用浏览器实例冲突",
        }
        self.source.probe_calls.clear()
        self.log.clear()

        result = self.service.check_buyer({"buyer_instance": "buyer-1"})

        self.assertFalse(result["ok"])
        self.assertEqual(result["code"], "buyer_identity_conflict")
        self.assertEqual(self.source.probe_calls, [])
        self.assertNotIn("probe", self.log)

    def test_discover_buyers_not_ready_returns_safe_failure_payload(self):
        self.enable_managed_buyer("buyer-1")
        self.mgr.wake_result = {"managed": True, "ready": False, "error": "未就绪"}
        self.log.clear()
        with mock.patch.object(
            auth, "_run_bridge_account_op", side_effect=AssertionError("must not run"),
        ):
            payload = self.service.discover_buyers()

        self.assertEqual(payload["code"], "bridge_unavailable")
        self.assertEqual(payload["instances"], [])
        self.assertNotIn("probe", self.log)

    def test_get_buyer_includes_readonly_buyer_browser_status(self):
        self.bind("buyer-1")

        view = competitors.get_buyer(self.path, service=self.service)

        self.assertEqual(view["binding"]["instance_id"], "buyer-1")
        self.assertEqual(view["buyer_browser"], self.mgr.status)
        self.assertTrue(self.mgr.status_calls)

    def test_shop_profile_instance_conflict_is_rejected_without_probe(self):
        self.enable_managed_buyer("buyer-1")
        shop_profile = browser.get_profile_dir(self.path, role="shop")

        def fake_detect(profile_dir, *args, **kwargs):
            return "shop-profile-inst" if Path(profile_dir) == shop_profile else ""

        with mock.patch.object(
            browser, "detect_profile_instance_id", side_effect=fake_detect,
        ):
            with self.assertRaises(competitors.CompetitorError) as ctx:
                competitors._ensure_buyer_browser_ready(
                    self.path, "shop-profile-inst",
                )
            self.assertEqual(ctx.exception.code, "buyer_identity_conflict")
            self.assertEqual(ctx.exception.status, 409)

            fp = self.source.buyer_fingerprint(
                self.source.uid_for("shop-profile-inst")
            )
            with write_connection(self.path) as conn, immediate_transaction(conn):
                conn.execute(
                    "INSERT INTO competitor_config(id, buyer_instance, buyer_fingerprint, "
                    "config_generation, updated_at, verified_at) "
                    "VALUES(1, ?, ?, 1, 't', 't') "
                    "ON CONFLICT(id) DO UPDATE SET "
                    "buyer_instance=excluded.buyer_instance, "
                    "buyer_fingerprint=excluded.buyer_fingerprint, "
                    "config_generation=excluded.config_generation",
                    ("shop-profile-inst", fp),
                )
            self.source.probe_calls.clear()
            self.log.clear()
            result = self.service.check_buyer(
                {"buyer_instance": "shop-profile-inst"},
            )

        self.assertFalse(result["ok"])
        self.assertEqual(result["code"], "buyer_identity_conflict")
        self.assertEqual(self.source.probe_calls, [])
        self.assertNotIn("probe", self.log)

    def test_browser_collect_merchant_instances_conflict_is_rejected(self):
        self.enable_managed_buyer("buyer-1")
        with mock.patch.object(
            browser, "collect_merchant_instances",
            return_value={"shop-config-inst"}, create=True,
        ) as collect:
            with self.assertRaises(competitors.CompetitorError) as ctx:
                competitors._ensure_buyer_browser_ready(
                    self.path, "shop-config-inst",
                )

        self.assertEqual(ctx.exception.code, "buyer_identity_conflict")
        self.assertEqual(ctx.exception.status, 409)
        collect.assert_called_once()


class FakeHttpManager:
    def __init__(self, role):
        self.role = role
        self.status_calls = []
        self.hide_calls = []
        self.hide_result = {"ok": True, "message": "hidden"}
        self.effective_binding = f"{role}-instance"
        self._status = {
            "role": role,
            "config": {"enabled": False},
            "effective_binding": self.effective_binding,
        }

    def get_status(self, db_path, *, include_memory=False):
        self.status_calls.append((Path(db_path), include_memory))
        return {
            **self._status,
            "effective_binding": self.effective_binding,
            "include_memory": include_memory,
        }

    def hide(self, db_path, *, auto_bind=True, cleanup_tabs=True):
        self.hide_calls.append((Path(db_path), auto_bind, cleanup_tabs))
        return dict(self.hide_result)


class BrowserRoleApiTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / "miao.sqlite"
        with write_connection(self.path) as conn:
            schema.ensure_miao_schema(conn)

        self.shop_mgr = FakeHttpManager("shop")
        self.buyer_mgr = FakeHttpManager("buyer")
        self.get_manager_calls = []
        self.save_calls = []

        def fake_get_manager(*args, **kwargs):
            self.get_manager_calls.append((args, kwargs))
            role = kwargs.get("role") or (args[0] if args else "shop")
            return self.buyer_mgr if role == "buyer" else self.shop_mgr

        def fake_save_config(db_path, payload, *, role="shop"):
            self.save_calls.append((Path(db_path), dict(payload), role))
            return {"enabled": bool(payload.get("enabled", False)), "idle_release": False}

        self.patches = [
            mock.patch.object(browser, "get_manager", side_effect=fake_get_manager),
            mock.patch.object(
                browser, "get_buyer_manager", return_value=self.buyer_mgr, create=True,
            ),
            mock.patch.object(browser, "save_browser_config", side_effect=fake_save_config),
        ]
        for patch in self.patches:
            patch.start()
            self.addCleanup(patch.stop)

        self.httpd = ThreadingHTTPServer(
            ("127.0.0.1", 0), server.make_handler(self.path),
        )
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()
        self.port = self.httpd.server_address[1]
        self.addCleanup(self._stop)

    def _stop(self):
        self.httpd.shutdown()
        self.httpd.server_close()
        self.thread.join(5)

    def request(self, method, path, body=None):
        conn = HTTPConnection("127.0.0.1", self.port, timeout=5)
        headers = {}
        payload = None
        if body is not None:
            payload = json.dumps(body).encode("utf-8")
            headers["Content-Type"] = "application/json"
        conn.request(method, path, body=payload, headers=headers)
        resp = conn.getresponse()
        raw = resp.read().decode("utf-8")
        conn.close()
        return resp.status, json.loads(raw) if raw else None

    def test_browser_status_role_dispatch(self):
        status, payload = self.request("GET", "/api/browser/status?role=buyer&memory=1")
        self.assertEqual(status, 200)
        self.assertEqual(payload["role"], "buyer")
        self.assertTrue(payload["include_memory"])
        self.assertEqual(self.buyer_mgr.status_calls[-1], (self.path, True))
        self.assertEqual(self.shop_mgr.status_calls, [])

        calls_before = len(self.get_manager_calls)
        status, payload = self.request("GET", "/api/browser/status")
        self.assertEqual(status, 200)
        self.assertEqual(payload["role"], "shop")
        self.assertFalse(payload["include_memory"])
        self.assertTrue(self.shop_mgr.status_calls)
        self.assertTrue(any(
            kwargs.get("role") == "shop"
            for _, kwargs in self.get_manager_calls[calls_before:]
        ))

    def test_browser_config_role_dispatch(self):
        status, payload = self.request(
            "POST", "/api/browser/config", {"role": "buyer", "enabled": True},
        )
        self.assertEqual(status, 200)
        self.assertTrue(payload["ok"])
        self.assertEqual(self.save_calls[-1], (
            self.path, {"role": "buyer", "enabled": True}, "buyer",
        ))
        self.assertEqual(payload["status"]["role"], "buyer")
        self.assertTrue(self.buyer_mgr.status_calls)
        self.assertFalse(any(
            kwargs.get("role") == "buyer" for _, kwargs in self.get_manager_calls
        ))

        status, payload = self.request(
            "POST", "/api/browser/config", {"enabled": True},
        )
        self.assertEqual(status, 200)
        self.assertEqual(self.save_calls[-1][2], "shop")
        self.assertEqual(payload["status"]["role"], "shop")
        self.assertTrue(any(
            kwargs.get("role") == "shop" for _, kwargs in self.get_manager_calls
        ))

    def test_browser_action_role_dispatch_and_hide_enables_role(self):
        status, payload = self.request(
            "POST", "/api/browser/action",
            {"role": "buyer", "action": "hide", "enable": True},
        )
        self.assertEqual(status, 200)
        self.assertTrue(payload["ok"])
        self.assertEqual(self.buyer_mgr.hide_calls, [(self.path, True, True)])
        self.assertEqual(self.save_calls[-1], (
            self.path, {"enabled": True}, "buyer",
        ))
        self.assertFalse(any(
            kwargs.get("role") == "buyer" for _, kwargs in self.get_manager_calls
        ))

        status, payload = self.request(
            "POST", "/api/browser/action", {"action": "hide", "enable": True},
        )
        self.assertEqual(status, 200)
        self.assertEqual(self.shop_mgr.hide_calls, [(self.path, True, True)])
        self.assertEqual(self.save_calls[-1][2], "shop")
        self.assertTrue(any(
            kwargs.get("role") == "shop" for _, kwargs in self.get_manager_calls
        ))

    def test_buyer_hide_enable_requires_valid_non_conflicting_binding(self):
        self.buyer_mgr.effective_binding = ""
        status, payload = self.request(
            "POST", "/api/browser/action",
            {"role": "buyer", "action": "hide", "enable": True},
        )
        self.assertEqual(status, 400)
        self.assertFalse(payload["ok"])
        self.assertIn("实例", payload["error"])
        self.assertEqual(self.save_calls, [])

        self.buyer_mgr.effective_binding = "shop-profile-inst"
        with mock.patch.object(
            browser, "collect_merchant_instances",
            return_value={"shop-profile-inst"}, create=True,
        ):
            status, payload = self.request(
                "POST", "/api/browser/action",
                {"role": "buyer", "action": "hide", "enable": True},
            )
        self.assertEqual(status, 400)
        self.assertFalse(payload["ok"])
        self.assertEqual(payload["code"], "buyer_identity_conflict")
        self.assertIn("冲突", payload["error"])
        self.assertEqual(self.save_calls, [])

    def test_auth_status_includes_buyer_browser(self):
        status, payload = self.request("GET", "/api/auth/status")
        self.assertEqual(status, 200)
        self.assertIn("connections", payload)
        self.assertIn("buyer", payload)
        self.assertIn("login_recovery", payload)
        self.assertEqual(payload["buyer_browser"]["role"], "buyer")
        self.assertTrue(self.buyer_mgr.status_calls)

    def test_competitor_buyer_get_includes_readonly_browser_summary(self):
        self.buyer_mgr._status = {
            "role": "buyer",
            "supported": True,
            "visible": False,
            "running": True,
            "config": {"enabled": True},
            "virtual_display_available": False,
            "cft": {"installed": True, "installing": False},
            "effective_binding": "buyer-instance",
            "detected_instance_id": "buyer-instance",
        }
        with mock.patch.object(
            browser, "get_browser_config", return_value={"enabled": True},
        ):
            status, payload = self.request("GET", "/api/auth/competitor-buyer")
        self.assertEqual(status, 200)
        summary = payload["browser"]
        self.assertTrue({
            "supported", "visible", "running", "enabled",
            "virtual_display_available", "cft",
        } <= set(summary))
        self.assertTrue(summary["supported"])
        self.assertTrue(summary["running"])
        self.assertTrue(summary["enabled"])
        self.assertEqual(summary["cft"]["installed"], True)

    def test_invalid_role_is_rejected(self):
        status, payload = self.request("GET", "/api/browser/status?role=unknown")
        self.assertEqual(status, 400)
        self.assertEqual(payload["code"], "invalid_request")
        for path in ("/api/browser/status?role=", "/api/browser/status?role=%20%20"):
            status, payload = self.request("GET", path)
            self.assertEqual(status, 400, path)
            self.assertEqual(payload["code"], "invalid_request", path)
        status, payload = self.request(
            "POST", "/api/browser/config", {"role": "unknown", "enabled": True},
        )
        self.assertEqual(status, 400)
        self.assertEqual(self.save_calls, [])
        for role in ("", "   "):
            status, payload = self.request(
                "POST", "/api/browser/config", {"role": role, "enabled": True},
            )
            self.assertEqual(status, 400, role)
            self.assertEqual(payload["code"], "invalid_request", role)
            status, payload = self.request(
                "POST", "/api/browser/action",
                {"role": role, "action": "hide", "enable": True},
            )
            self.assertEqual(status, 400, role)
            self.assertEqual(payload["code"], "invalid_request", role)
        self.assertEqual(self.save_calls, [])


if __name__ == "__main__":
    unittest.main()
