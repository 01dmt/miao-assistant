"""Offline regression tests for the dedicated competitor buyer account API."""
from __future__ import annotations

from datetime import datetime, timedelta
import hashlib
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer
import json
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest import mock

from miao import auth, browser, competitor_source, competitors, schema, server
from miao.collection_lock import CollectionBusy, collection_lock
from miao.config import CN
from miao.db import immediate_transaction, read_connection, write_connection

ITEM = "1088705488446"
ITEM2 = "1088705488447"
CANONICAL = f"https://item.taobao.com/item.htm?id={ITEM}"
CANONICAL2 = f"https://item.taobao.com/item.htm?id={ITEM2}"
RAW = f"https://item.taobao.com/item.htm?id={ITEM}&utm_source=secret"


class FakeSourceError(Exception):
    def __init__(self, code, message=""):
        self.code = code
        super().__init__(message)


class FakeSource:
    def __init__(self):
        self.fetch_calls = []
        self.probe_calls = []
        self.uid_by_instance = {}
        self.nick_by_instance = {}
        self.probe_error = None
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
        if self.probe_error is not None:
            raise self.probe_error
        return {
            "uid": self.uid_for(buyer_instance),
            "nick": self.nick_by_instance.get(buyer_instance, ""),
        }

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


class BuyerBase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / "miao.sqlite"
        with write_connection(self.path) as conn:
            schema.ensure_miao_schema(conn)
        self.source = FakeSource()
        self.clock = FakeClock()
        self.service = competitors.CompetitorService(
            self.path, source=self.source, clock=self.clock, scheduler_enabled=False,
        )

    def fingerprint(self, instance="buyer-1"):
        return self.source.buyer_fingerprint(self.source.uid_for(instance))

    def save(self, instance="buyer-1", label=None):
        body = {"buyer_instance": instance}
        if label is not None:
            body["buyer_label"] = label
        return competitors.save_buyer(self.path, body, service=self.service)

    def insert_snapshot(self, *, item_id, fingerprint, captured_at, one=1, three=1,
                        video=True, skus=None):
        if skus is None:
            skus = [{
                "sku_id": "s1", "image_url": "https://img.example/sku.jpg",
                "price": "39.90", "sale_price": "29.90",
            }]
        with write_connection(self.path) as conn, immediate_transaction(conn):
            conn.execute(
                "INSERT INTO competitor_snapshots("
                "item_id, captured_at, config_generation, buyer_fingerprint, title, "
                "main_images_1x1_json, main_images_3x4_json, main_video_url, skus_json, missing_json) "
                "VALUES(?, ?, 0, ?, 't', ?, ?, ?, ?, '[]')",
                (
                    item_id, captured_at, fingerprint,
                    json.dumps([f"https://img.example/{i}.jpg" for i in range(one)]),
                    json.dumps([f"https://img.example/3x4-{i}.jpg" for i in range(three)]),
                    "https://video.example/v.mp4" if video else None,
                    json.dumps(skus, ensure_ascii=False),
                ),
            )


class BuyerStorageTests(BuyerBase):
    def test_old_v7_config_migrates_preserving_binding_and_snapshots(self):
        old_schema = """
CREATE TABLE competitor_monitors (
    item_id TEXT PRIMARY KEY, url TEXT NOT NULL, label TEXT NOT NULL DEFAULT '',
    enabled INTEGER NOT NULL DEFAULT 0, interval_minutes INTEGER NOT NULL DEFAULT 60,
    config_generation INTEGER NOT NULL DEFAULT 0, enabled_at TEXT,
    created_at TEXT NOT NULL, updated_at TEXT NOT NULL, last_checked_at TEXT,
    last_success_at TEXT, next_run_at TEXT, last_error TEXT
);
CREATE TABLE competitor_snapshots (
    snapshot_id INTEGER PRIMARY KEY AUTOINCREMENT, item_id TEXT NOT NULL,
    captured_at TEXT NOT NULL, config_generation INTEGER NOT NULL,
    title TEXT NOT NULL DEFAULT '',
    main_images_1x1_json TEXT NOT NULL DEFAULT '[]',
    main_images_3x4_json TEXT NOT NULL DEFAULT '[]',
    main_video_url TEXT, skus_json TEXT NOT NULL DEFAULT '[]',
    missing_json TEXT NOT NULL DEFAULT '[]'
);
CREATE TABLE competitor_config (
    id INTEGER PRIMARY KEY, buyer_instance TEXT NOT NULL DEFAULT '',
    config_generation INTEGER NOT NULL DEFAULT 0, updated_at TEXT NOT NULL DEFAULT ''
);
"""
        with write_connection(self.path) as conn:
            with immediate_transaction(conn):
                conn.execute("DROP TABLE competitor_snapshots")
                conn.execute("DROP TABLE competitor_config")
                conn.execute("DROP TABLE competitor_monitors")
                conn.execute("DROP TABLE IF EXISTS competitor_states")
                schema._run_schema(conn, old_schema)
                conn.execute(
                    "INSERT INTO competitor_monitors("
                    "item_id, url, label, enabled, interval_minutes, config_generation, "
                    "created_at, updated_at) VALUES(?,?,?,0,60,0,'t','t')",
                    (ITEM, CANONICAL, "旧竞品"),
                )
                conn.execute(
                    "INSERT INTO competitor_snapshots("
                    "item_id, captured_at, config_generation, title, "
                    "main_images_1x1_json, main_images_3x4_json, skus_json, missing_json) "
                    "VALUES(?, 'old-captured', 0, '旧快照', '[\"a\"]', '[]', '[]', '[]')",
                    (ITEM,),
                )
                conn.execute(
                    "INSERT INTO competitor_config(id, buyer_instance, config_generation, updated_at) "
                    "VALUES(1, 'buyer-1', 3, 'old-updated')"
                )
        with write_connection(self.path) as conn:
            schema.ensure_miao_schema(conn)
            schema.ensure_miao_schema(conn)
        with read_connection(self.path) as conn:
            cols = {row[1] for row in conn.execute("PRAGMA table_info(competitor_config)")}
            self.assertTrue({"buyer_label", "verified_at", "last_error"} <= cols)
            row = conn.execute(
                "SELECT buyer_instance, buyer_fingerprint, config_generation FROM competitor_config WHERE id=1"
            ).fetchone()
            self.assertEqual(tuple(row), ("buyer-1", "", 3))
            self.assertEqual(conn.execute(
                "SELECT COUNT(*) FROM competitor_snapshots WHERE item_id=?", (ITEM,)
            ).fetchone()[0], 1)
        service = competitors.CompetitorService(
            self.path, source=FakeSource(), clock=FakeClock(), scheduler_enabled=False,
        )
        view = competitors.get_buyer(self.path, service=service)
        self.assertEqual(view["binding"], {
            "instance_id": "buyer-1", "label": "buyer-1", "status": "pending",
            "verified_at": None, "last_error": None,
        })
        self.assertIsNone(view["coverage"])
        # Existing old snapshot stays under the empty identity and never merges.
        saved = competitors.save_buyer(
            self.path, {"buyer_instance": "buyer-1"}, service=service,
        )
        self.assertEqual(saved["binding"]["status"], "verified")
        self.assertIsNone(saved["coverage"])

    def test_verified_legacy_binding_keeps_verified_at_and_latest_snapshot(self):
        fp = hashlib.sha256(b"legacy-buyer").hexdigest()
        with write_connection(self.path) as conn, immediate_transaction(conn):
            conn.execute(
                "INSERT INTO competitor_config(id, buyer_instance, buyer_fingerprint, "
                "config_generation, updated_at, paused_reason, paused_at) "
                "VALUES(1, 'legacy-inst', ?, 2, 'legacy-time', 'login', 'pause-time')",
                (fp,),
            )
            conn.execute(
                "INSERT INTO competitor_snapshots("
                "item_id, captured_at, config_generation, buyer_fingerprint, title, "
                "main_images_1x1_json, main_images_3x4_json, main_video_url, skus_json, missing_json) "
                "VALUES(?, 'snap-time', 2, ?, 't', '[\"a\"]', '[\"b\",\"c\"]', NULL, '[]', '[]')",
                (ITEM, fp),
            )
        service = competitors.CompetitorService(self.path, source=FakeSource(),
                                                clock=FakeClock(), scheduler_enabled=False)
        view = competitors.get_buyer(self.path, service=service)
        self.assertEqual(view["binding"]["status"], "paused")
        self.assertEqual(view["binding"]["verified_at"], "legacy-time")
        self.assertEqual(view["binding"]["last_error"], "login")
        self.assertEqual(view["coverage"], {
            "item_id": ITEM, "captured_at": "snap-time",
            "main_images_1x1": 1, "main_images_3x4": 2, "main_video": False,
            "skus": 0, "sku_images": 0, "sku_prices": 0, "sku_sale_prices": 0,
        })

    def test_save_conflict_preserves_binding_label_and_snapshots(self):
        saved = self.save("buyer-1", "买家甲")
        self.assertEqual(saved["binding"]["status"], "verified")
        self.assertEqual(saved["binding"]["label"], "买家甲")
        self.insert_snapshot(
            item_id=ITEM, fingerprint=self.fingerprint("buyer-1"), captured_at="t1",
        )
        with write_connection(self.path) as conn, immediate_transaction(conn):
            conn.execute(
                "INSERT INTO review_shop_bindings(platform, shop, tenant_id, instance_id, uid) "
                "VALUES('macos', '商家店', NULL, 'seller-inst', 'seller-uid')"
            )
        before = competitors.get_buyer(self.path, service=self.service)
        for body in (
            {"buyer_instance": "seller-inst", "buyer_label": "不应保存"},
            {"buyer_instance": "buyer-2", "buyer_label": "不应保存"},
        ):
            if body["buyer_instance"] == "buyer-2":
                self.source.uid_by_instance["buyer-2"] = "seller-uid"
            with self.subTest(body=body):
                with self.assertRaises(competitors.CompetitorError) as ctx:
                    competitors.save_buyer(self.path, body, service=self.service)
                self.assertEqual(ctx.exception.code, "buyer_identity_conflict")
                self.assertEqual(ctx.exception.status, 409)
                after = competitors.get_buyer(self.path, service=self.service)
                self.assertEqual(after, before)
        with read_connection(self.path) as conn:
            self.assertEqual(conn.execute(
                "SELECT COUNT(*) FROM competitor_snapshots WHERE item_id=?", (ITEM,)
            ).fetchone()[0], 1)
        # Known merchant instance is rejected before probing; a different
        # instance resolving to a merchant UID is caught after the read probe.
        self.assertEqual(self.source.probe_calls, ["buyer-1", "buyer-2"])

    def test_manual_binding_rejects_known_merchant_nickname_consistently(self):
        saved = self.save("buyer-1", "买家甲")
        self.insert_snapshot(
            item_id=ITEM, fingerprint=self.fingerprint("buyer-1"), captured_at="t1",
        )
        with write_connection(self.path) as conn, immediate_transaction(conn):
            conn.execute(
                "INSERT OR REPLACE INTO miao_settings(key, value_json, updated_at) VALUES(?, ?, 't')",
                ("auth_last_check:macos", json.dumps({
                    "current": {"nick": "商家昵称"},
                })),
            )
        self.source.nick_by_instance["nick-only-inst"] = "商家昵称"
        self.source.uid_by_instance["nick-only-inst"] = "unrelated-buyer-uid"
        # Discovery and manual save must agree on merchant nickname evidence.
        listed = {"instances": [{
            "id": "nick-only-inst", "uid": "unrelated-buyer-uid",
            "nick": "商家昵称", "loggedIn": True,
        }]}
        with mock.patch.object(auth, "_run_bridge_account_op", return_value=listed):
            discovered = competitors.discover_buyers(self.path, service=self.service)
        self.assertEqual(discovered["instances"], [])
        for save in (
            lambda: competitors.save_buyer(
                self.path,
                {"buyer_instance": "nick-only-inst", "buyer_label": "新名字"},
                service=self.service,
            ),
            lambda: competitors.save_config(
                self.path, {"buyer_instance": "nick-only-inst"}, service=self.service,
            ),
        ):
            with self.subTest(save=save), self.assertRaises(competitors.CompetitorError) as ctx:
                save()
            self.assertEqual(ctx.exception.code, "buyer_identity_conflict")
            self.assertEqual(ctx.exception.status, 409)
            text = str(ctx.exception) + json.dumps(
                ctx.exception.payload(), ensure_ascii=False)
            for secret in ("商家昵称", "unrelated-buyer-uid", self.fingerprint("buyer-1")):
                self.assertNotIn(secret, text)
        after = competitors.get_buyer(self.path, service=self.service)
        self.assertEqual(after["binding"]["instance_id"], "buyer-1")
        self.assertEqual(after["binding"]["label"], "买家甲")
        self.assertEqual(after["binding"]["status"], "verified")
        self.assertEqual(after["binding"]["verified_at"], saved["binding"]["verified_at"])
        self.assertEqual(after["coverage"]["item_id"], ITEM)
        with read_connection(self.path) as conn:
            self.assertEqual(conn.execute(
                "SELECT COUNT(*) FROM competitor_snapshots WHERE item_id=?", (ITEM,)
            ).fetchone()[0], 1)
        # A normal distinct buyer (including one saved through the legacy route)
        # still binds while a Work merchant shop binding exists.
        with write_connection(self.path) as conn, immediate_transaction(conn):
            conn.execute(
                "INSERT INTO review_shop_bindings(platform, shop, tenant_id, instance_id, uid) "
                "VALUES('macos', 'Work', NULL, 'work-inst', 'work-uid')"
            )
        legacy = competitors.save_config(
            self.path, {"buyer_instance": "buyer-2"}, service=self.service,
        )
        self.assertEqual(set(legacy), {"ok", "config", "buyer_instance"})
        self.assertEqual(legacy["buyer_instance"], "buyer-2")
        self.assertEqual(
            competitors.get_buyer(self.path, service=self.service)["binding"]["status"],
            "verified",
        )

    def test_legacy_save_config_reuses_collection_lease(self):
        entered = threading.Event()
        release = threading.Event()
        errors = []

        def hold():
            try:
                with collection_lock(self.path):
                    entered.set()
                    release.wait(5)
            except Exception as exc:  # pragma: no cover - diagnostic only
                errors.append(exc)

        thread = threading.Thread(target=hold)
        thread.start()
        self.assertTrue(entered.wait(5))
        try:
            for call in (
                lambda: competitors.save_config(
                    self.path, {"buyer_instance": ""}, service=self.service),
                lambda: competitors.save_config(
                    self.path, {"buyer_instance": "buyer-1"}, service=self.service),
                lambda: competitors.save_buyer(
                    self.path, {"buyer_instance": ""}, service=self.service),
                lambda: competitors.discover_buyers(self.path, service=self.service),
            ):
                with self.subTest(call=call), self.assertRaises(CollectionBusy):
                    call()
            self.assertEqual(self.source.probe_calls, [])
        finally:
            release.set()
            thread.join(5)
        self.assertEqual(errors, [])
        legacy = competitors.save_config(
            self.path, {"buyer_instance": "buyer-1"}, service=self.service)
        self.assertEqual(set(legacy), {"ok", "config", "buyer_instance"})
        self.assertEqual(legacy["buyer_instance"], "buyer-1")

    def test_real_bridge_probe_nick_conflict_is_rejected(self):
        from contextlib import contextmanager

        with write_connection(self.path) as conn, immediate_transaction(conn):
            conn.execute(
                "INSERT OR REPLACE INTO miao_settings(key, value_json, updated_at) VALUES(?, ?, 't')",
                ("auth_last_check:macos", json.dumps({
                    "current": {"nick": "商家昵称"},
                })),
            )

        service = competitors.CompetitorService(
            self.path, clock=self.clock, scheduler_enabled=False,
        )
        for before, after in (
            ("商家昵称", "商家昵称"),
            ("", "商家昵称"),
            ("商家昵称", ""),
        ):
            class FakeBridge:
                def submit(self, job, timeout=None):
                    return {
                        "instance": "bridge-buyer-inst",
                        "who": {"uid": "bridge-buyer-uid", "nick": before},
                        "whoAfter": {"uid": "bridge-buyer-uid", "nick": after},
                    }

            @contextmanager
            def open_bridge(instance_id, bridge=FakeBridge):
                self.assertEqual(instance_id, "bridge-buyer-inst")
                yield bridge()

            with self.subTest(before=before, after=after), \
                 mock.patch.object(competitor_source, "_open_bridge", open_bridge):
                with self.assertRaises(competitors.CompetitorError) as ctx:
                    competitors.save_buyer(
                        self.path,
                        {"buyer_instance": "bridge-buyer-inst", "buyer_label": "新名字"},
                        service=service,
                    )
                self.assertEqual(ctx.exception.code, "buyer_identity_conflict")
                self.assertEqual(ctx.exception.status, 409)
                text = str(ctx.exception) + json.dumps(
                    ctx.exception.payload(), ensure_ascii=False)
                for secret in ("商家昵称", "bridge-buyer-uid",
                               competitor_source.buyer_fingerprint("bridge-buyer-uid")):
                    self.assertNotIn(secret, text)
                self.assertEqual(
                    competitors.get_buyer(self.path, service=service)["binding"]["status"],
                    "unconfigured",
                )

    def test_real_bridge_conflicting_nick_snapshots_preserve_old_binding(self):
        from contextlib import contextmanager

        saved = self.save("buyer-1", "买家甲")
        self.insert_snapshot(
            item_id=ITEM, fingerprint=self.fingerprint("buyer-1"), captured_at="t1",
        )
        with write_connection(self.path) as conn, immediate_transaction(conn):
            conn.execute(
                "INSERT OR REPLACE INTO miao_settings(key, value_json, updated_at) VALUES(?, ?, 't')",
                ("auth_config", json.dumps({"account": "Known Merchant Nick"})),
            )

        class FakeBridge:
            def submit(self, job, timeout=None):
                return {
                    "instance": "bridge-buyer-inst",
                    "who": {"uid": "bridge-buyer-uid", "nick": "Synthetic Prior Nick"},
                    "whoAfter": {"uid": "bridge-buyer-uid", "nick": "Known Merchant Nick"},
                }

        @contextmanager
        def open_bridge(instance_id):
            self.assertEqual(instance_id, "bridge-buyer-inst")
            yield FakeBridge()

        service = competitors.CompetitorService(
            self.path, clock=self.clock, scheduler_enabled=False,
        )
        with mock.patch.object(competitor_source, "_open_bridge", open_bridge):
            for call in (
                lambda: competitors.save_buyer(
                    self.path,
                    {"buyer_instance": "bridge-buyer-inst", "buyer_label": "新名字"},
                    service=service,
                ),
                lambda: competitors.save_config(
                    self.path, {"buyer_instance": "bridge-buyer-inst"}, service=service,
                ),
            ):
                with self.subTest(call=call), self.assertRaises(competitors.CompetitorError) as ctx:
                    call()
                self.assertEqual(ctx.exception.code, "identity_unverified")
                self.assertEqual(ctx.exception.status, 409)
                text = str(ctx.exception) + json.dumps(
                    ctx.exception.payload(), ensure_ascii=False)
                for secret in (
                    "Synthetic Prior Nick", "Known Merchant Nick", "bridge-buyer-uid",
                    competitor_source.buyer_fingerprint("bridge-buyer-uid"),
                    self.fingerprint("buyer-1"),
                ):
                    self.assertNotIn(secret, text)
        after = competitors.get_buyer(self.path, service=service)
        self.assertEqual(after["binding"]["instance_id"], "buyer-1")
        self.assertEqual(after["binding"]["label"], "买家甲")
        self.assertEqual(after["binding"]["status"], "verified")
        self.assertEqual(after["binding"]["verified_at"], saved["binding"]["verified_at"])
        self.assertEqual(after["coverage"]["item_id"], ITEM)
        with read_connection(self.path) as conn:
            self.assertEqual(conn.execute(
                "SELECT COUNT(*) FROM competitor_snapshots WHERE item_id=?", (ITEM,)
            ).fetchone()[0], 1)

    def test_latest_snapshot_isolation_uses_current_verified_fingerprint(self):
        fp1 = self.fingerprint("buyer-1")
        fp2 = self.fingerprint("buyer-2")
        self.save("buyer-1", "买家甲")
        self.insert_snapshot(item_id=ITEM, fingerprint=fp1, captured_at="a1", one=1)
        self.insert_snapshot(item_id=ITEM2, fingerprint=fp1, captured_at="a2",
                             one=2, three=3, video=False, skus=[{"sku_id": "s1", "image_url": "u"}])
        # Another identity has a newer snapshot; it must never be shown for buyer-1.
        self.insert_snapshot(item_id=ITEM, fingerprint=fp2, captured_at="zzz",
                             one=9, three=9, video=True)
        view = competitors.get_buyer(self.path, service=self.service)
        self.assertEqual(view["coverage"], {
            "item_id": ITEM2, "captured_at": "a2",
            "main_images_1x1": 2, "main_images_3x4": 3, "main_video": False,
            "skus": 1, "sku_images": 1, "sku_prices": 0, "sku_sale_prices": 0,
        })
        self.assertIsInstance(view["coverage"]["main_images_1x1"], int)
        self.assertIsInstance(view["coverage"]["main_video"], bool)
        # Switching identity isolates coverage, then switching back keeps history.
        saved = self.save("buyer-2")
        self.assertEqual(saved["binding"]["label"], "buyer-2")
        self.assertEqual(saved["coverage"]["item_id"], ITEM)
        self.assertEqual(saved["coverage"]["main_images_1x1"], 9)
        cleared = self.save("")
        self.assertEqual(cleared["binding"]["status"], "unconfigured")
        self.assertEqual(cleared["binding"]["label"], "")
        self.assertIsNone(cleared["coverage"])
        restored = self.save("buyer-1")
        self.assertEqual(restored["binding"]["label"], "buyer-1")
        self.assertEqual(restored["coverage"]["item_id"], ITEM2)
        self.assertEqual(restored["coverage"]["main_images_1x1"], 2)

    def test_get_buyer_is_local_and_never_touches_bridge_or_source(self):
        self.save("buyer-1", "买家甲")
        self.insert_snapshot(item_id=ITEM, fingerprint=self.fingerprint("buyer-1"), captured_at="t")
        with mock.patch.object(auth, "_run_bridge_account_op",
                               side_effect=AssertionError("network")), \
             mock.patch.object(auth, "bridge_discovery_env",
                               side_effect=AssertionError("env")), \
             mock.patch.object(self.source, "probe_buyer",
                               side_effect=AssertionError("probe")):
            view = competitors.get_buyer(self.path, service=self.service)
        self.assertEqual(view["binding"]["instance_id"], "buyer-1")
        self.assertEqual(view["coverage"]["item_id"], ITEM)


class BuyerDiscoveryTests(BuyerBase):
    def test_discover_filters_merchant_and_invalid_and_never_leaks_uid(self):
        with write_connection(self.path) as conn, immediate_transaction(conn):
            conn.execute(
                "INSERT INTO review_shop_bindings(platform, shop, tenant_id, instance_id, uid) "
                "VALUES('macos', '商家店', NULL, 'seller-inst', 'seller-uid')"
            )
            conn.execute(
                "INSERT OR REPLACE INTO miao_settings(key, value_json, updated_at) VALUES(?, ?, 't')",
                ("managed_browser_config", json.dumps({"bind_instance": "managed-seller"})),
            )
            conn.execute(
                "INSERT OR REPLACE INTO miao_settings(key, value_json, updated_at) VALUES(?, ?, 't')",
                ("auth_last_check:macos", json.dumps({
                    "browser_binding": "auth-inst",
                    "current": {"uid": "auth-uid", "nick": "认证店"},
                })),
            )
        listed = {"instances": [
            {"id": "seller-inst", "uid": "seller-uid", "nick": "商家店", "loggedIn": True},
            {"id": "same-uid-inst", "uid": "seller-uid", "nick": "商家小号", "loggedIn": True},
            {"id": "auth-inst", "uid": "auth-uid", "nick": "认证店", "loggedIn": True},
            {"id": "nick-only-inst", "uid": "other-uid", "nick": "认证店", "loggedIn": True},
            {"id": "managed-seller", "uid": "managed-uid", "nick": "专用店", "loggedIn": True},
            {"id": "buyer-inst", "uid": "buyer-secret-uid", "nick": "买家甲", "loggedIn": True},
            {"id": "buyer-no-nick", "uid": "buyer-uid-2", "nick": "", "loggedIn": True},
            {"id": "invalid-uid", "uid": "", "nick": "无身份", "loggedIn": True},
            {"id": "sub-inst", "uid": "sub-uid", "nick": "主店:子账号", "loggedIn": True},
            {"id": "offline-inst", "uid": "", "nick": "", "loggedIn": False},
            {"id": "bad id", "uid": "x", "nick": "坏编号", "loggedIn": True},
        ]}
        with mock.patch.object(auth, "_run_bridge_account_op", return_value=listed) as run:
            payload = competitors.discover_buyers(self.path, service=self.service)
        self.assertEqual(set(payload), {"instances"})
        self.assertEqual(payload["instances"], [
            {"instance_id": "buyer-inst", "label": "买家甲", "logged_in": True},
            {"instance_id": "buyer-no-nick", "label": "buyer-no-nick", "logged_in": True},
            {"instance_id": "offline-inst", "label": "offline-inst", "logged_in": False},
        ])
        self.assertEqual(run.call_args.args[:2], ("list", ""))
        self.assertNotIn("TB_BROWSER", run.call_args.args[2])
        serialized = json.dumps(payload, ensure_ascii=False)
        for secret in ("buyer-secret-uid", "buyer-uid-2", "seller-uid", "auth-uid",
                       "managed-uid", "sub-uid"):
            self.assertNotIn(secret, serialized)
        self.assertNotIn(hashlib.sha256(b"buyer-secret-uid").hexdigest(), serialized)
        # Discovery never auto-binds the first candidate.
        self.assertEqual(competitors.get_buyer(self.path, service=self.service)["binding"]["status"],
                         "unconfigured")

    def test_discover_failure_is_safe_and_manual_instance_still_saves(self):
        raw_failure = {
            "ok": False,
            "output": "Cookie: secret-cookie-value; uid=raw-uid; trace=/tmp/raw.log",
        }
        with mock.patch.object(auth, "_run_bridge_account_op", return_value=raw_failure):
            payload = competitors.discover_buyers(self.path, service=self.service)
        self.assertEqual(payload["instances"], [])
        self.assertEqual(payload["code"], "bridge_unavailable")
        serialized = json.dumps(payload, ensure_ascii=False)
        for secret in ("secret-cookie-value", "raw-uid", "/tmp/raw.log"):
            self.assertNotIn(secret, serialized)
        # A manual existing bridge instance still works without discovery.
        saved = self.save("manual-buyer", "手动买家")
        self.assertEqual(saved["binding"]["instance_id"], "manual-buyer")
        self.assertEqual(saved["binding"]["status"], "verified")
        self.assertEqual(saved["binding"]["label"], "手动买家")

    def test_discover_maps_bridge_errors_to_fixed_codes(self):
        cases = [
            ({"ok": False, "output": "取数桥扩展版本过低，请更新后重试"}, "bridge_upgrade_required"),
            ({"ok": False, "output": "浏览器还没有登录，请先登录再保存"}, "login"),
            ({"ok": False, "output": "遇到安全验证"}, "risk"),
        ]
        for listed, expected in cases:
            with self.subTest(expected=expected):
                with mock.patch.object(auth, "_run_bridge_account_op", return_value=listed):
                    payload = competitors.discover_buyers(self.path, service=self.service)
                self.assertEqual(payload["code"], expected)
                self.assertEqual(payload["instances"], [])

    def test_discover_collection_busy_propagates_lease_error(self):
        with collection_lock(self.path):
            with mock.patch.object(auth, "_run_bridge_account_op",
                                   side_effect=AssertionError("must not run")):
                # Same-thread nested lease is reentrant; simulate a held lease from
                # another thread/process by patching the acquisition attempt.
                with mock.patch("miao.collection_lock.try_acquire_collection_lock",
                                return_value=None):
                    from miao.collection_lock import CollectionBusy
                    with self.assertRaises(CollectionBusy):
                        # Drop the active thread-local lease for this check.
                        import miao.collection_lock as lock_module
                        leases = getattr(lock_module._chain, "leases", {})
                        lock_module._chain.leases = {}
                        try:
                            competitors.discover_buyers(self.path, service=self.service)
                        finally:
                            lock_module._chain.leases = leases


class BuyerApiTests(BuyerBase):
    def setUp(self):
        super().setUp()
        self.httpd = ThreadingHTTPServer(
            ("127.0.0.1", 0),
            server.make_handler(self.path, competitor_service=self.service),
        )
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()
        self.port = self.httpd.server_address[1]
        self.addCleanup(self._stop)

    def _stop(self):
        self.httpd.shutdown()
        self.httpd.server_close()
        self.thread.join(5)

    def request(self, method, path, body=None, headers=None):
        conn = HTTPConnection("127.0.0.1", self.port, timeout=5)
        hdrs = dict(headers or {})
        payload = None
        if body is not None:
            payload = json.dumps(body).encode("utf-8")
            hdrs["Content-Type"] = "application/json"
        conn.request(method, path, body=payload, headers=hdrs)
        resp = conn.getresponse()
        raw = resp.read().decode("utf-8")
        conn.close()
        return resp.status, json.loads(raw) if raw else None

    def test_check_bound_buyer_does_not_rebind_or_erase_evidence(self):
        original = self.save("buyer-1", "原账号")["binding"]
        self.insert_snapshot(item_id=ITEM, fingerprint=self.fingerprint(),
                             captured_at="2026-01-01T10:00:00+08:00")
        path = "/api/auth/competitor-buyer/check"
        body = {"buyer_instance": "buyer-1"}
        self.assertEqual(self.request("POST", path, body, {"Origin": "http://evil.example"})[0], 403)
        self.assertEqual(self.request("POST", path, {"buyer_instance": "other"})[0], 409)
        self.assertEqual(self.request("POST", path, {**body, "buyer_label": "other"})[0], 400)
        for code in ("bridge_unavailable", "login", "risk", "buyer_changed"):
            self.source.probe_error = FakeSourceError(code) if code != "buyer_changed" else None
            self.source.uid_by_instance["buyer-1"] = "other-uid"
            status, data = self.request("POST", path, body)
            self.assertEqual(status, 200)
            self.assertFalse(data["ok"])
            self.assertEqual(data["binding"]["last_error"], code)
            self.assertEqual(data["binding"]["verified_at"], original["verified_at"])
            self.assertEqual(data["binding"]["label"], "原账号")
            self.assertEqual(data["coverage"]["item_id"], ITEM)
            self.assertNotIn("other-uid", json.dumps(data))
            self.assertEqual(self.service.buyer_status(), data["binding"])
        self.source.uid_by_instance.clear()
        status, data = self.request("POST", path, body)
        self.assertTrue(data["ok"])
        self.assertIsNone(data["binding"]["last_error"])
        self.assertEqual(data["binding"]["status"], "verified")
        self.assertEqual(self.source.fetch_calls, [])

    def test_verified_profile_is_scoped_and_id_is_explicit(self):
        uid = "1234567890123"
        self.source.uid_by_instance["buyer-1"] = uid
        image = b"\xff\xd8\xff" + b"hello world"
        with mock.patch.object(auth, "urlopen") as dl:
            dl.return_value.__enter__.return_value.read.return_value = image
            binding = self.save()["binding"]
            key = binding["profile_key"]
            self.assertEqual(binding["uid_masked"], "12…0123")
            self.assertEqual(self.service.buyer_status(), binding)
            self.assertNotIn(uid, json.dumps(binding))
            self.assertNotIn(uid, str(list(auth.get_avatars_dir(self.path).iterdir())))
            self.assertNotIn(uid.encode(), self.path.read_bytes())
            self.assertEqual(auth._read_avatar(self.path, "buyer-" + key)[0], image)
            self.service.check_buyer({"buyer_instance": "buyer-1"})
            self.assertEqual(dl.call_count, 1)
        api = "/api/auth/competitor-buyer/id"
        self.assertEqual(self.request("POST", api, {"profile_key": key}, {"Origin": "https://evil.example"})[0], 403)
        self.assertEqual(self.request("POST", api, {"profile_key": "wrong"})[0], 409)
        self.assertEqual(self.request("POST", api, {"profile_key": key}), (200, {"uid": uid}))
        self.service._buyer_id = None
        self.assertEqual(self.request("POST", api, {"profile_key": key}), (200, {"uid": uid}))
        self.source.uid_by_instance["buyer-1"] = "1098765432"
        self.assertFalse(self.service.check_buyer({"buyer_instance": "buyer-1"})["ok"])
        self.assertEqual(self.request("POST", api, {"profile_key": key})[0], 409)
        with mock.patch.object(auth, "urlopen", side_effect=OSError):
            new = self.save()["binding"]
        self.assertNotIn("avatar_url", new)
        self.assertNotEqual(new["profile_key"], key)
        self.assertEqual(new["uid_masked"], "10…5432")
        self.assertEqual(self.request("POST", api, {"profile_key": key})[0], 409)
        conn = HTTPConnection("127.0.0.1", self.port, timeout=5)
        conn.request("GET", binding["avatar_url"])
        self.assertEqual(conn.getresponse().status, 404)
        conn.close()
        self.save("")
        self.assertNotIn("uid_masked", self.service.buyer_status())
        self.assertNotIn("profile_key", self.service.buyer_status())

    def test_http_get_no_network_and_shapes(self):
        self.save("buyer-1", "买家甲")
        self.insert_snapshot(item_id=ITEM, fingerprint=self.fingerprint("buyer-1"),
                             captured_at="2026-01-01T10:00:00+08:00")
        with mock.patch.object(auth, "_run_bridge_account_op",
                               side_effect=AssertionError("network")), \
             mock.patch.object(self.source, "probe_buyer",
                               side_effect=AssertionError("probe")):
            status, payload = self.request("GET", "/api/auth/competitor-buyer")
        self.assertEqual(status, 200)
        self.assertEqual(set(payload), {"binding", "coverage", "browser"})
        self.assertTrue({
            "supported", "visible", "running", "enabled",
            "virtual_display_available", "cft",
        } <= set(payload["browser"]))
        self.assertEqual(set(payload["binding"]), {
            "instance_id", "label", "status", "verified_at", "last_error",
        })
        self.assertEqual(set(payload["coverage"]), {
            "item_id", "captured_at", "main_images_1x1", "main_images_3x4",
            "main_video", "skus", "sku_images", "sku_prices", "sku_sale_prices",
        })
        self.assertEqual(payload["binding"]["status"], "verified")
        self.assertIsInstance(payload["coverage"]["main_video"], bool)
        self.assertIsInstance(payload["coverage"]["sku_prices"], int)
        serialized = json.dumps(payload, ensure_ascii=False)
        self.assertNotIn(self.source.uid_for("buyer-1"), serialized)
        self.assertNotIn(self.fingerprint("buyer-1"), serialized)

    def test_http_get_disabled_browser_summary_skips_sync_probes(self):
        with (
            mock.patch.object(
                browser, "get_browser_config", return_value={"enabled": False},
            ),
            mock.patch.object(
                browser, "is_supported",
                side_effect=AssertionError("must not probe in GET thread"),
            ),
            mock.patch.object(
                browser.virtual_display, "is_available",
                side_effect=AssertionError("must not probe in GET thread"),
            ),
        ):
            status, payload = self.request("GET", "/api/auth/competitor-buyer")
        self.assertEqual(status, 200)
        self.assertNotIn("buyer_browser", payload)
        summary = payload["browser"]
        self.assertFalse(summary["enabled"])
        self.assertTrue(summary["pending"])
        self.assertIsNone(summary["supported"])
        self.assertIsNone(summary["virtual_display_available"])

    def test_http_get_pending_browser_keeps_real_enabled_and_marks_pending(self):
        class PendingManager:
            def get_status(self, db_path, **kwargs):
                return {
                    "role": "buyer",
                    "pending": True,
                    "supported": None,
                    "visible": False,
                    "running": False,
                    # Cold placeholder falls back to the default disabled config.
                    "config": {"enabled": False},
                    "virtual_display_available": False,
                    "cft": {},
                    "effective_binding": "",
                    "detected_instance_id": "",
                }

        with (
            mock.patch.object(
                browser, "get_browser_config", return_value={"enabled": True},
            ),
            mock.patch.object(
                browser, "get_buyer_manager", return_value=PendingManager(), create=True,
            ),
            mock.patch.object(
                browser, "is_supported",
                side_effect=AssertionError("must not probe in GET thread"),
            ),
            mock.patch.object(
                browser.virtual_display, "is_available",
                side_effect=AssertionError("must not probe in GET thread"),
            ),
        ):
            status, payload = self.request("GET", "/api/auth/competitor-buyer")
        self.assertEqual(status, 200)
        summary = payload["browser"]
        self.assertTrue(summary["enabled"])
        self.assertTrue(summary["pending"])
        self.assertIsNone(summary["supported"])
        self.assertIsNone(summary["virtual_display_available"])
        self.assertTrue(payload["buyer_browser"]["config"]["enabled"])

    def test_http_discover_same_origin_and_manual_flow(self):
        origin = f"http://127.0.0.1:{self.port}"
        listed = {"instances": [
            {"id": "buyer-1", "uid": "buyer-secret", "nick": "买家甲", "loggedIn": True},
        ]}
        with mock.patch.object(auth, "_run_bridge_account_op", return_value=listed):
            status, payload = self.request(
                "POST", "/api/auth/competitor-buyer/discover", {},
                headers={"Origin": "http://evil.example"},
            )
            self.assertEqual(status, 403)
            self.assertIn("error", payload)
            status, payload = self.request(
                "POST", "/api/auth/competitor-buyer/discover", {},
                headers={"Origin": origin, "Sec-Fetch-Site": "same-origin"},
            )
            self.assertEqual(status, 200)
            self.assertEqual(payload, {"instances": [
                {"instance_id": "buyer-1", "label": "买家甲", "logged_in": True},
            ]})
            self.assertNotIn("buyer-secret", json.dumps(payload))
            # Same-origin protection also applies to the binding write.
            status, payload = self.request(
                "POST", "/api/auth/competitor-buyer",
                {"buyer_instance": "buyer-1"},
                headers={"Origin": "http://evil.example"},
            )
            self.assertEqual(status, 403)
        status, payload = self.request(
            "POST", "/api/auth/competitor-buyer",
            {"buyer_instance": "buyer-1", "buyer_label": "买家甲"},
        )
        self.assertEqual(status, 200)
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["binding"]["instance_id"], "buyer-1")
        self.assertEqual(payload["binding"]["status"], "verified")
        self.assertEqual(payload["binding"]["label"], "买家甲")
        # Old config route keeps its exact response shape and keeps the custom label.
        status, old = self.request("POST", "/api/competitors/config",
                                   {"buyer_instance": "buyer-1"})
        self.assertEqual(status, 200)
        self.assertEqual(set(old), {"ok", "config", "buyer_instance"})
        self.assertEqual(set(old["config"]), {"buyer_instance", "scheduler_enabled"})
        self.assertEqual(old["config"]["buyer_instance"], "buyer-1")
        status, view = self.request("GET", "/api/auth/competitor-buyer")
        self.assertEqual(view["binding"]["label"], "买家甲")
        # Empty string clears explicitly and keeps old snapshots untouched.
        status, cleared = self.request("POST", "/api/auth/competitor-buyer",
                                       {"buyer_instance": ""})
        self.assertEqual(status, 200)
        self.assertEqual(cleared["binding"], {
            "instance_id": "", "label": "", "status": "unconfigured",
            "verified_at": None, "last_error": None,
        })
        self.assertIsNone(cleared["coverage"])

    def test_http_save_conflict_and_validation(self):
        self.save("buyer-1", "买家甲")
        with write_connection(self.path) as conn, immediate_transaction(conn):
            conn.execute(
                "INSERT INTO review_shop_bindings(platform, shop, tenant_id, instance_id, uid) "
                "VALUES('macos', '商家店', NULL, 'seller-inst', 'seller-uid')"
            )
        status, payload = self.request(
            "POST", "/api/auth/competitor-buyer", {"buyer_instance": "seller-inst"})
        self.assertEqual(status, 409)
        self.assertEqual(payload["code"], "buyer_identity_conflict")
        status, payload = self.request(
            "POST", "/api/auth/competitor-buyer", {"buyer_instance": "bad id"})
        self.assertEqual(status, 400)
        self.assertEqual(payload["code"], "invalid_buyer_instance")
        status, payload = self.request(
            "POST", "/api/auth/competitor-buyer",
            {"buyer_instance": "buyer-1", "buyer_label": "x" * 501})
        self.assertEqual(status, 400)
        self.assertEqual(payload["code"], "invalid_label")
        status, payload = self.request(
            "POST", "/api/auth/competitor-buyer",
            {"buyer_instance": "buyer-1", "extra": 1})
        self.assertEqual(status, 400)
        self.assertEqual(payload["code"], "invalid_request")
        status, view = self.request("GET", "/api/auth/competitor-buyer")
        self.assertEqual(view["binding"]["instance_id"], "buyer-1")
        self.assertEqual(view["binding"]["label"], "买家甲")

    def test_http_collection_busy_for_discover_and_save(self):
        self.save("buyer-1", "买家甲")
        command = (
            "from pathlib import Path\n"
            "import sys\n"
            "from miao.collection_lock import collection_lock\n"
            "with collection_lock(Path(sys.argv[1])):\n"
            "    print('locked', flush=True)\n"
            "    sys.stdin.read(1)\n"
        )
        with subprocess.Popen([sys.executable, "-B", "-c", command, str(self.path)],
                              stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True) as child:
            try:
                self.assertEqual(child.stdout.readline().strip(), "locked")
                with mock.patch.object(auth, "_run_bridge_account_op",
                                       side_effect=AssertionError("must not probe")):
                    status, payload = self.request(
                        "POST", "/api/auth/competitor-buyer/discover", {})
                    self.assertEqual(status, 409)
                    self.assertEqual(payload["code"], "collection_busy")
                    status, payload = self.request(
                        "POST", "/api/auth/competitor-buyer", {"buyer_instance": "buyer-1"})
                    self.assertEqual(status, 409)
                    self.assertEqual(payload["code"], "collection_busy")
                    status, payload = self.request(
                        "POST", "/api/auth/competitor-buyer", {"buyer_instance": ""})
                    self.assertEqual(status, 409)
                    self.assertEqual(payload["code"], "collection_busy")
                    for body in ({"buyer_instance": ""}, {"buyer_instance": "buyer-1"}):
                        status, payload = self.request(
                            "POST", "/api/competitors/config", body)
                        self.assertEqual(status, 409)
                        self.assertEqual(payload["code"], "collection_busy")
            finally:
                child.stdin.close()
                self.assertEqual(child.wait(timeout=3), 0)
        status, view = self.request("GET", "/api/auth/competitor-buyer")
        self.assertEqual(status, 200)
        self.assertEqual(view["binding"]["instance_id"], "buyer-1")
        self.assertEqual(view["binding"]["label"], "买家甲")


class MerchantIdentityStrictReadTests(BuyerBase):
    def test_strict_known_merchant_reads_raise_on_sqlite_error(self):
        with mock.patch(
            "miao.competitors.read_connection",
            side_effect=sqlite3.OperationalError("synthetic db failure"),
        ):
            self.assertEqual(self.service._known_merchant_identities(), (set(), set()))
            with self.assertRaises(sqlite3.OperationalError):
                self.service._known_merchant_identities(strict=True)
            self.assertEqual(self.service._known_merchant_names(), set())
            with self.assertRaises(sqlite3.OperationalError):
                self.service._known_merchant_names(strict=True)

    def test_strict_known_merchant_reads_allow_missing_database(self):
        missing = Path(self.tmp.name) / "missing.sqlite"
        service = competitors.CompetitorService(
            missing, source=self.source, clock=self.clock, scheduler_enabled=False,
        )
        self.assertEqual(service._known_merchant_identities(strict=True), (set(), set()))
        self.assertEqual(service._known_merchant_names(strict=True), set())


if __name__ == "__main__":
    unittest.main()
