"""Offline tests for competitor monitoring storage, scheduling and HTTP API."""
from __future__ import annotations

from datetime import datetime, timedelta
import hashlib
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer
import json
from pathlib import Path
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

from miao import competitors, schema, server
from miao.config import CN
from miao.db import immediate_transaction, read_connection, write_connection
from miao.task_queue import QueueError, get_queue

ITEM = "1088705488446"
CANONICAL = f"https://item.taobao.com/item.htm?id={ITEM}"
RAW = f"https://item.taobao.com/item.htm?id={ITEM}&utm_source=secret&spm=a1z10.tracking"


class FakeSourceError(Exception):
    def __init__(self, code, message=""):
        self.code = code
        super().__init__(message)


class FakeSource:
    def __init__(self):
        self.fetch_calls = []
        self.probe_calls = []
        self.uid_by_instance = {}
        self.probe_error = None
        self.last_probe_in_transaction = None
        self.fetched = threading.Event()
        self.release = threading.Event()
        self.block = False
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
            "missing": ["main_video_url"],
        }
        self.error = None

    def uid_for(self, instance):
        return self.uid_by_instance.get(instance) or f"uid-{instance}"

    def probe_buyer(self, buyer_instance):
        self.probe_calls.append(buyer_instance)
        if self.probe_error is not None:
            raise self.probe_error
        return self.uid_for(buyer_instance)

    def buyer_fingerprint(self, uid):
        return hashlib.sha256(str(uid).encode("utf-8")).hexdigest()

    def normalize_item_url(self, raw_url):
        if raw_url == "https://bad.example/nope":
            raise FakeSourceError("bad_url", "raw rejected https://bad.example/nope?token=x")
        item_id = raw_url.split("id=", 1)[1].split("&", 1)[0]
        return item_id, f"https://item.taobao.com/item.htm?id={item_id}"

    def fetch_competitor(self, canonical_url, *, buyer_instance,
                         expected_buyer_fingerprint, rendered=False, had_five_portraits=False):
        self.had_five = had_five_portraits
        self.last_rendered = rendered
        self.fetch_calls.append((canonical_url, buyer_instance, expected_buyer_fingerprint))
        if self.block:
            self.fetched.set()
            self.release.wait(5)
        current_fp = self.buyer_fingerprint(self.uid_for(buyer_instance))
        if current_fp != expected_buyer_fingerprint:
            raise FakeSourceError("identity_unverified")
        if self.error is not None:
            raise self.error
        return json.loads(json.dumps(self.result))


class FakeClock:
    def __init__(self, start=None):
        self.value = start or datetime(2026, 1, 1, 10, 0, 0, tzinfo=CN)

    def __call__(self):
        return self.value

    def advance(self, **kwargs):
        self.value = self.value + timedelta(**kwargs)


class CompetitorBase(unittest.TestCase):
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

    def save(self, body):
        return competitors.save_item(self.path, body, service=self.service)

    def configure(self, instance="buyer-1"):
        return competitors.save_config(self.path, {"buyer_instance": instance}, service=self.service)

    def fingerprint(self, instance="buyer-1"):
        return self.source.buyer_fingerprint(self.source.uid_for(instance))

    def snapshot_rows(self, item_id=ITEM):
        with read_connection(self.path) as conn:
            return conn.execute(
                "SELECT snapshot_id, captured_at FROM competitor_snapshots "
                "WHERE item_id=? ORDER BY snapshot_id", (item_id,)
            ).fetchall()

    def wait_until(self, predicate, timeout=5, message="condition not reached"):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            value = predicate()
            if value:
                return value
            time.sleep(0.01)
        self.fail(message)

    def wait_snapshots(self, count=1, item_id=ITEM):
        def ready():
            rows = self.snapshot_rows(item_id)
            return rows if len(rows) >= count else None

        return self.wait_until(ready, message="competitor snapshot not committed")

    def wait_task_terminal(self, queue, task_id, states=None, message="task did not settle"):
        terminal = {"done", "failed", "skipped", "partial", "cancelled"}

        def ready():
            entry = next((t for t in queue.detail()["recent"] if t["id"] == task_id), None)
            if entry and entry["state"] in terminal:
                if states is None or entry["state"] in states:
                    return entry
            return None

        return self.wait_until(ready, message=message)


class SchemaMigrationTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / "old.sqlite"

    def test_fresh_schema_creates_tables_and_keeps_version_8(self):
        with write_connection(self.path) as conn:
            schema.ensure_miao_schema(conn)
            schema.ensure_miao_schema(conn)
        with read_connection(self.path) as conn:
            self.assertEqual(conn.execute("PRAGMA user_version").fetchone()[0], 8)
            tables = {row[0] for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            )}
        self.assertTrue({"competitor_monitors", "competitor_snapshots", "competitor_config"} <= tables)

    def test_old_v7_database_without_competitor_tables_is_repaired(self):
        self.check_missing_tables(7)

    def test_old_v8_database_without_competitor_tables_is_repaired(self):
        self.check_missing_tables(8)

    def check_missing_tables(self, initial_version):
        with write_connection(self.path) as conn:
            schema.ensure_miao_schema(conn)
            with immediate_transaction(conn):
                conn.execute(
                    "INSERT INTO watched_items(shop,item_id,enabled,added_at) VALUES('s','1001',1,'t')"
                )
                conn.execute("DROP TABLE competitor_monitors")
                conn.execute("DROP TABLE competitor_snapshots")
                conn.execute("DROP TABLE competitor_config")
                conn.execute(f"PRAGMA user_version={initial_version}")
        with write_connection(self.path) as conn:
            schema.ensure_miao_schema(conn)
            schema.ensure_miao_schema(conn)
        with read_connection(self.path) as conn:
            self.assertEqual(conn.execute("PRAGMA user_version").fetchone()[0], 8)
            self.assertEqual(conn.execute("SELECT item_id FROM watched_items").fetchone()[0], "1001")
            for table in ("competitor_monitors", "competitor_snapshots", "competitor_config"):
                self.assertIsNotNone(conn.execute(
                    "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)
                ).fetchone())

    def test_old_v5_database_upgrade_creates_competitor_tables(self):
        with write_connection(self.path) as conn:
            with immediate_transaction(conn):
                schema._migrate_initial(conn)
                schema._run_schema(conn, schema.REVIEW_SCHEMA)
                schema._run_schema(conn, schema.REVIEW_BINDING_SCHEMA)
                schema._run_schema(conn, schema.REVIEW_SENTIMENT_SCHEMA)
                schema._run_schema(conn, schema.REVIEW_SOURCE_SCHEMA)
                conn.execute("PRAGMA user_version=5")
        with write_connection(self.path) as conn:
            schema.ensure_miao_schema(conn)
        with read_connection(self.path) as conn:
            self.assertEqual(conn.execute("PRAGMA user_version").fetchone()[0], 8)
            tables = {row[0] for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            )}
            self.assertIn("competitor_monitors", tables)
            self.assertIn("competitor_snapshots", tables)
            self.assertIn("competitor_config", tables)

    def test_old_v7_competitor_rows_migrate_unbound_without_mixing(self):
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
            schema.ensure_miao_schema(conn)
            with immediate_transaction(conn):
                conn.execute("DROP TABLE competitor_snapshots")
                conn.execute("DROP TABLE competitor_config")
                conn.execute("DROP TABLE competitor_monitors")
                conn.execute("DROP TABLE IF EXISTS competitor_states")
                conn.execute("PRAGMA user_version=7")
                schema._run_schema(conn, old_schema)
                conn.execute(
                    "INSERT INTO competitor_monitors("
                    "item_id, url, label, enabled, interval_minutes, config_generation, "
                    "created_at, updated_at, last_checked_at, last_success_at, "
                    "next_run_at, last_error) VALUES(?,?,?,1,60,0,'t','t','t','t','t','legacy_error')",
                    (ITEM, CANONICAL, "旧记录"),
                )
                conn.execute(
                    "INSERT INTO competitor_snapshots("
                    "item_id, captured_at, config_generation, title, "
                    "main_images_1x1_json, main_images_3x4_json, skus_json, missing_json) "
                    "VALUES(?, 't', 0, '旧快照', '[]', '[]', '[]', '[]')",
                    (ITEM,),
                )
                conn.execute(
                    "INSERT INTO competitor_config(id, buyer_instance, config_generation, updated_at) "
                    "VALUES(1, 'buyer-1', 1, 't')"
                )
        with write_connection(self.path) as conn:
            schema.ensure_miao_schema(conn)
            schema.ensure_miao_schema(conn)
        with read_connection(self.path) as conn:
            self.assertEqual(conn.execute("PRAGMA user_version").fetchone()[0], 8)
            config_cols = {row[1] for row in conn.execute("PRAGMA table_info(competitor_config)")}
            snapshot_cols = {row[1] for row in conn.execute("PRAGMA table_info(competitor_snapshots)")}
            self.assertTrue({"buyer_fingerprint", "paused_reason", "paused_at"} <= config_cols)
            self.assertIn("buyer_fingerprint", snapshot_cols)
            self.assertIsNotNone(conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='competitor_states'"
            ).fetchone())
            monitor = conn.execute(
                "SELECT last_error, last_success_at FROM competitor_monitors WHERE item_id=?",
                (ITEM,),
            ).fetchone()
            self.assertEqual(tuple(monitor), ("legacy_error", "t"))
            legacy_snap = conn.execute(
                "SELECT buyer_fingerprint, title FROM competitor_snapshots WHERE item_id=?",
                (ITEM,),
            ).fetchone()
            self.assertEqual(tuple(legacy_snap), ("", "旧快照"))
            config = conn.execute(
                "SELECT buyer_instance, buyer_fingerprint FROM competitor_config WHERE id=1"
            ).fetchone()
            self.assertEqual(tuple(config), ("buyer-1", ""))
        source = FakeSource()
        clock = FakeClock()
        service = competitors.CompetitorService(self.path, source=source, clock=clock,
                                                scheduler_enabled=False)
        # An upgraded row without a probed identity must be re-bound explicitly.
        with self.assertRaises(competitors.CompetitorError) as ctx:
            service.fetch_token(ITEM)
        self.assertEqual(ctx.exception.code, "buyer_identity_required")
        self.assertEqual(ctx.exception.status, 409)
        # Rebinding creates a new identity while preserving item-scoped snapshot history.
        service.save_config({"buyer_instance": "buyer-1"})
        payload = service.list_competitors(ITEM)
        row = payload["items"][0]
        self.assertEqual(row["latest"]["title"], "旧快照")
        self.assertIsNone(row["last_checked_at"])
        self.assertIsNone(row["last_success_at"])
        self.assertIsNone(row["last_error"])
        self.assertEqual(len(payload["history"]), 1)
        with read_connection(self.path) as conn:
            self.assertEqual(conn.execute(
                "SELECT COUNT(*) FROM competitor_snapshots WHERE item_id=? AND buyer_fingerprint=''",
                (ITEM,),
            ).fetchone()[0], 1)


class ServiceTests(CompetitorBase):
    def test_new_item_defaults_paused_canonical_and_no_duplicate(self):
        saved = self.save({"url": RAW, "label": "竞品 A", "interval_minutes": 30})
        self.assertEqual(saved["item_id"], ITEM)
        self.assertEqual(saved["url"], CANONICAL)
        self.assertFalse(saved["enabled"])
        self.assertEqual(saved["interval_minutes"], 30)
        self.assertIsNone(saved["next_run_at"])
        self.assertIsNone(saved["latest"])
        # Same canonical item link with another tracking suffix updates in place.
        again = self.save({"url": f"{CANONICAL}&utm_campaign=other"})
        self.assertEqual(again["item_id"], ITEM)
        self.assertEqual(again["label"], "竞品 A")
        self.assertEqual(again["interval_minutes"], 30)
        listed = competitors.list_competitors(self.path, service=self.service)
        self.assertEqual(len(listed["items"]), 1)
        self.assertEqual(listed["config"], {"buyer_instance": "", "scheduler_enabled": False})
        # Raw tracking URL is nowhere in the database.
        with read_connection(self.path) as conn:
            dump = "\n".join(str(row) for row in conn.execute(
                "SELECT * FROM competitor_monitors"
            ))
        self.assertNotIn("utm_source", dump)
        self.assertNotIn("secret", dump)

    def test_partial_update_preserves_other_fields_and_enable_sets_next(self):
        self.save({"url": RAW, "label": "A", "interval_minutes": 45})
        updated = self.save({"url": RAW, "enabled": True})
        self.assertTrue(updated["enabled"])
        self.assertEqual(updated["label"], "A")
        self.assertEqual(updated["interval_minutes"], 45)
        expected = datetime(2026, 1, 1, 10, 45, 0, tzinfo=CN).isoformat(timespec="seconds")
        self.assertEqual(updated["next_run_at"], expected)
        # Updating only the label keeps schedule metadata.
        relabeled = self.save({"url": RAW, "label": "B"})
        self.assertEqual(relabeled["label"], "B")
        self.assertEqual(relabeled["next_run_at"], expected)
        disabled = self.save({"url": RAW, "enabled": False})
        self.assertFalse(disabled["enabled"])
        self.assertIsNone(disabled["next_run_at"])
        self.assertIsNone(disabled["last_checked_at"])

    def test_validation_errors_are_fixed_and_do_not_leak_raw(self):
        with self.assertRaises(competitors.CompetitorError) as ctx:
            self.save({"url": "https://bad.example/nope"})
        self.assertEqual(ctx.exception.code, "invalid_url")
        self.assertNotIn("token=x", str(ctx.exception))
        for bad, code in (
            ({"url": RAW, "interval_minutes": 14}, "invalid_interval"),
            ({"url": RAW, "interval_minutes": True}, "invalid_interval"),
            ({"url": RAW, "interval_minutes": 1441}, "invalid_interval"),
            ({"url": RAW, "enabled": 1}, "invalid_enabled"),
            ({"url": RAW, "extra": 1}, "invalid_request"),
            ({"label": "x"}, "invalid_url"),
        ):
            with self.subTest(bad=bad):
                with self.assertRaises(competitors.CompetitorError) as ctx:
                    self.save(bad)
                self.assertEqual(ctx.exception.code, code)
        for bad in ("  ", "a b", None, 3):
            with self.subTest(instance=bad):
                with self.assertRaises(competitors.CompetitorError) as ctx:
                    self.configure(bad)
                self.assertEqual(ctx.exception.code, "invalid_buyer_instance")
        with self.assertRaises(competitors.CompetitorError) as ctx:
            self.service.fetch_token(ITEM)
        self.assertEqual(ctx.exception.code, "competitor_not_found")

    def test_fetch_success_missing_media_and_failure_keeps_last_success(self):
        self.save({"url": RAW, "enabled": True, "interval_minutes": 60})
        with self.assertRaises(competitors.CompetitorError) as ctx:
            self.service.fetch_token(ITEM)
        self.assertEqual(ctx.exception.code, "buyer_instance_required")
        self.assertEqual(ctx.exception.status, 409)
        self.configure("buyer-1")
        token = self.service.fetch_token(ITEM)
        result = self.service.execute_fetch(token)
        self.assertEqual(result["status"], "ok")
        self.assertEqual(self.source.fetch_calls, [(CANONICAL, "buyer-1", self.fingerprint())])
        item = competitors.list_competitors(self.path, {"item_id": [ITEM]}, service=self.service)
        row = item["items"][0]
        self.assertIsNone(row["last_error"])
        self.assertEqual(row["last_checked_at"], "2026-01-01T10:00:00+08:00")
        self.assertEqual(row["last_success_at"], "2026-01-01T10:00:00+08:00")
        self.assertEqual(row["next_run_at"], "2026-01-01T11:00:00+08:00")
        self.assertEqual(row["latest"], {
            "snapshot_id": self.snapshot_rows()[0][0],
            "captured_at": "2026-01-01T10:00:00+08:00",
            "title": "合成暖手宝",
            "main_images_1x1": ["https://img.example/1x1.jpg"],
            "main_images_3x4": ["https://img.example/3x4.jpg"],
            "main_video_url": "https://video.example/v.mp4",
            "skus": self.source.result["skus"],
            "missing": ["main_video_url"],
            "detail_images": None,
            "market_rank": None,
            "changes": {"baseline_at": None, "events": [], "unavailable": [], "detail_status": "not_requested"},
        })
        self.assertEqual(item["history"], [row["latest"]])
        self.assertEqual(row["history"], [row["latest"]])
        # A successful capture that explicitly reports absent media is not a failure.
        self.clock.advance(minutes=60)
        self.source.result = {
            "title": "合成暖手宝", "main_images_1x1": [], "main_images_3x4": [],
            "main_video_url": None, "skus": [], "missing": ["main_images_1x1", "main_video_url"],
        }
        result = self.service.execute_fetch(self.service.fetch_token(ITEM))
        self.assertEqual(result["status"], "ok")
        self.clock.advance(minutes=60)
        # Interface failure keeps the last successful snapshot, marks failure and
        # never stores the raw error message.
        self.source.error = FakeSourceError("network_down", f"raw {CANONICAL}?token=SECRET")
        failed = self.service.execute_fetch(self.service.fetch_token(ITEM))
        self.assertEqual(failed["status"], "error")
        row = competitors.list_competitors(self.path, {"item_id": [ITEM]}, service=self.service)["items"][0]
        self.assertEqual(row["last_error"], "network_down")
        self.assertEqual(row["last_checked_at"], "2026-01-01T12:00:00+08:00")
        self.assertEqual(row["last_success_at"], "2026-01-01T11:00:00+08:00")
        self.assertEqual(row["latest"]["captured_at"], "2026-01-01T11:00:00+08:00")
        self.assertEqual(row["latest"]["missing"], ["main_images_1x1", "main_video_url"])
        self.assertEqual(row["next_run_at"], "2026-01-01T13:00:00+08:00")
        self.assertEqual(len(row["history"]), 2)
        with read_connection(self.path) as conn:
            dump = "\n".join(str(r) for r in conn.execute("SELECT * FROM competitor_monitors"))
            snaps = "\n".join(str(r) for r in conn.execute("SELECT * FROM competitor_snapshots"))
        self.assertNotIn("SECRET", dump + snaps)

    def test_history_is_limited_to_recent_20(self):
        self.save({"url": RAW, "enabled": True, "interval_minutes": 15})
        self.configure("buyer-1")
        for _ in range(25):
            self.clock.advance(minutes=15)
            result = self.service.execute_fetch(self.service.fetch_token(ITEM))
            self.assertEqual(result["status"], "ok")
        payload = competitors.list_competitors(self.path, {"item_id": [ITEM]}, service=self.service)
        self.assertEqual(len(payload["history"]), 20)
        self.assertEqual(len(payload["items"][0]["history"]), 20)
        self.assertEqual(payload["history"][0], payload["items"][0]["latest"])
        captured = [entry["captured_at"] for entry in payload["history"]]
        self.assertEqual(captured, sorted(captured, reverse=True))
        self.assertEqual(len(self.snapshot_rows()), 20)
        self.assertIsNotNone(payload["history"][-1]["changes"]["baseline_at"])

    def test_history_marks_visual_order_and_price_changes_between_successes(self):
        self.save({"url": RAW})
        self.configure()
        source = self.source
        first, second, removed = (dict(source.result["skus"][0], sku_id=k, name=f"规格 {k}")
                                  for k in ("s1", "s2", "s3"))
        a, b, c, d = (f"https://img.example/{k}.jpg" for k in "abcd")
        source.result.update(main_images_3x4=[a, b, c], skus=[first, second, removed], missing=[])
        baseline = self.service.execute_fetch(self.service.fetch_token(ITEM))
        self.clock.advance(minutes=1)
        source.error = FakeSourceError("network_down")
        self.assertEqual(self.service.execute_fetch(self.service.fetch_token(ITEM))["status"], "error")
        self.clock.advance(minutes=1)
        source.error = None
        source.result.update(
            title="新标题", main_images_1x1=[d], main_images_3x4=[b, a, d],
            main_video_url="https://video.example/new.mp4",
            skus=[dict(second, price="49.90", sale_price=None),
                  dict(first, name="新规格", price="39.900", sale_price="24.90", image_url=b),
                  dict(first, sku_id="s4", name="s4")], missing=["sku_sale_price"],
        )
        self.service.execute_fetch(self.service.fetch_token(ITEM))
        history = self.service.list_competitors(ITEM)["history"]
        self.assertEqual(len(history), 2)
        changes = history[0]["changes"]
        self.assertEqual(changes["baseline_at"], baseline["captured_at"])
        events = changes["events"]
        self.assertEqual(changes["unavailable"], ["sku_sale_price"])
        self.assertEqual([(e["kind"], e.get("from_position"), e.get("to_position"))
                          for e in events if e["field"] == "main_images_3x4"],
                         [("moved", 2, 1), ("moved", 1, 2), ("added", None, 3), ("removed", 3, None)])
        self.assertEqual([(e["sku_id"], e["kind"]) for e in events if e["field"] == "skus"],
                         [("s2", "moved"), ("s1", "moved"), ("s4", "added"), ("s3", "removed")])
        self.assertEqual([(e["sku_id"], e["before"], e["after"]) for e in events if e["field"] == "sku_price"],
                         [("s2", "39.90", "49.90")])
        self.assertEqual([(e["sku_id"], e["before"], e["after"]) for e in events if e["field"] == "sku_sale_price"],
                         [("s1", "29.90", "24.90")])
        self.assertTrue({"title", "main_images_1x1", "main_video_url", "sku_name", "sku_image_url"}
                        <= {e["field"] for e in events})

    def test_history_migration_recovers_diffs_without_mixing_buyers(self):
        self.save({"url": RAW})
        self.configure("buyer-1")
        source = self.source
        source.result["missing"] = []
        start = self.service.execute_fetch(self.service.fetch_token(ITEM))["captured_at"]
        self.clock.advance(minutes=1)
        images = source.result["main_images_3x4"]
        source.result["main_images_3x4"] = ["https://img.example/new.jpg", *images]
        self.service.execute_fetch(self.service.fetch_token(ITEM))
        self.configure("buyer-2")
        self.clock.advance(minutes=1)
        self.service.execute_fetch(self.service.fetch_token(ITEM))
        with write_connection(self.path) as conn:
            conn.execute("ALTER TABLE competitor_snapshots DROP COLUMN changes_json")
            schema.ensure_miao_schema(conn)
            schema.ensure_miao_schema(conn)
        # History is independent of buyer account: all 3 snapshots remain visible across buyer switches.
        history = self.service.list_competitors(ITEM)["history"]
        self.assertEqual(len(history), 3)
        self.assertEqual(history[0]["changes"],
                         {"baseline_at": None, "events": [], "unavailable": []})
        self.configure("buyer-1")
        history_after = self.service.list_competitors(ITEM)["history"]
        self.assertEqual(len(history_after), 3)
        self.assertEqual(history_after[1]["changes"]["baseline_at"], start)
        self.assertEqual([(e["kind"], e["to_position"]) for e in history_after[1]["changes"]["events"]], [("added", 1)])

    def test_capture_reopens_once_only_before_writes_and_never_repeats_fetch(self):
        self.save({"url": RAW})
        self.configure()
        token = self.service.fetch_token(ITEM)
        failure = competitors.sqlite3.OperationalError("disk I/O error")
        attempts = iter([True, False])
        def begin_transaction(conn):
            if next(attempts):
                raise failure
            return immediate_transaction(conn)

        with patch.object(competitors.sys, "platform", "darwin"), \
                patch.object(competitors, "immediate_transaction",
                             side_effect=begin_transaction) as begin:
            self.assertTrue(self.service.execute_fetch(token)["ok"])
            self.assertEqual(begin.call_count, 2)
        self.assertEqual(len(self.source.fetch_calls), 1)
        with patch.object(competitors.sys, "platform", "darwin"), \
                patch.object(competitors, "compare_snapshots", side_effect=failure) as compare:
            with self.assertRaises(competitors.sqlite3.OperationalError):
                self.service.execute_fetch(token)
            self.assertEqual(compare.call_count, 1)
        self.assertEqual(len(self.snapshot_rows()), 1)

    def test_view_does_not_count_removed_captures_as_success(self):
        self.save({"url": RAW})
        self.configure("buyer-1")
        first = self.service.execute_fetch(self.service.fetch_token(ITEM))
        self.configure("buyer-2")
        with write_connection(self.path) as conn:
            conn.execute("UPDATE competitor_states SET last_success_at=? WHERE item_id=?",
                         ("2026-01-02T10:33:39+08:00", ITEM))
        self.assertIsNone(self.service.list_competitors(ITEM)["items"][0]["last_success_at"])
        self.configure("buyer-1")
        view = self.service.list_competitors(ITEM)["items"][0]
        self.assertEqual(view["last_success_at"], first["captured_at"])
        with read_connection(self.path) as conn:
            self.assertEqual(conn.execute(
                "SELECT last_success_at FROM competitor_states WHERE item_id=?",
                (ITEM,)).fetchone()[0], "2026-01-02T10:33:39+08:00")

    def test_five_to_three_rejects_capture_and_preserves_success(self):
        self.save({"url": RAW})
        self.configure()
        portraits = [f"https://img.example/{n}.jpg" for n in range(5)]
        self.source.result.update(main_images_3x4=portraits[:3], missing=[])
        self.assertTrue(self.service.execute_fetch(self.service.fetch_token(ITEM))["ok"])
        self.assertFalse(self.source.had_five)
        self.clock.advance(minutes=1)
        self.source.result.update(main_images_3x4=portraits)
        before = self.service.execute_fetch(self.service.fetch_token(ITEM))
        self.clock.advance(minutes=1)
        self.source.result.update(main_images_3x4=portraits[:3], title="不应记录的变化")
        result = self.service.execute_fetch(self.service.fetch_token(ITEM))
        self.assertTrue(self.source.had_five)
        self.assertEqual(result["code"], "risk")
        item = self.service.list_competitors(ITEM)["items"][0]
        self.assertEqual(item["risk_stage"], "gallery_truncated")
        self.assertEqual(item["last_success_at"], before["captured_at"])
        self.assertEqual(item["latest"]["main_images_3x4"], portraits)
        self.assertEqual(len(item["history"]), 2)
        self.assertIsNone(self.service.retry_token(ITEM))

    def test_sku_prices_truncated_preserves_full_snapshot_without_global_pause(self):
        self.save({"url": RAW})
        self.configure()
        full_skus = [
            {"sku_id": "101", "name": "SKU 1", "price": "188.00", "sale_price": "108.80"},
            {"sku_id": "102", "name": "SKU 2", "price": "210.00", "sale_price": "127.50"},
            {"sku_id": "103", "name": "SKU 3", "price": "234.00", "sale_price": "147.90"},
        ]
        self.source.result.update(skus=full_skus, missing=[])
        before = self.service.execute_fetch(self.service.fetch_token(ITEM))
        self.assertTrue(before["ok"])
        self.clock.advance(minutes=1)
        degraded_skus = [
            {"sku_id": "101", "name": "SKU 1", "price": "188.00", "sale_price": "108.80"},
            {"sku_id": "102", "name": "SKU 2", "price": None, "sale_price": None},
            {"sku_id": "103", "name": "SKU 3", "price": None, "sale_price": None},
        ]
        self.source.result.update(skus=degraded_skus, missing=["sku_price", "sku_sale_price"])
        result = self.service.execute_fetch(self.service.fetch_token(ITEM))
        self.assertFalse(result["ok"])
        self.assertEqual(result["code"], "sku_prices_truncated")
        item = self.service.list_competitors(ITEM)["items"][0]
        self.assertEqual(item["last_error"], "sku_prices_truncated")
        self.assertEqual(item["last_success_at"], before["captured_at"])
        self.assertEqual(len(item["history"]), 1)
        self.assertEqual([s["price"] for s in item["latest"]["skus"]], ["188.00", "210.00", "234.00"])
        # Item-level degradation must not globally pause the buyer config.
        buyer = self.service.buyer_status()
        self.assertFalse(buyer.get("paused_reason"))

    def test_shop_name_icon_cache_reused_across_same_shop_items_and_exposes_created_at(self):
        self.save({"url": RAW})
        self.save({"url": "https://detail.tmall.com/item.htm?id=222222222"})
        self.configure()
        png_bytes = b"\x89PNG\r\n\x1a\n" + b"\x00" * 32
        downloads = []

        class FakeResp:
            def __enter__(self): return self
            def __exit__(self, *a): return False
            def read(self, n=-1): return png_bytes

        def fake_urlopen(req, timeout=6):
            downloads.append(req.full_url)
            return FakeResp()

        icon_url = "https://img.alicdn.com/imgextra/i3/shop/icon.png"
        self.source.result.update(shop_name="光速博士旗舰店", shop_icon=icon_url)
        with patch("urllib.request.urlopen", side_effect=fake_urlopen):
            res1 = self.service.execute_fetch(self.service.fetch_token(ITEM))
            self.assertTrue(res1["ok"])
            self.clock.advance(minutes=1)
            # Second item from the SAME shop_name must hit local cache directly (0 extra downloads)
            self.source.result.update(shop_name="光速博士旗舰店", shop_icon="")
            res2 = self.service.execute_fetch(self.service.fetch_token("222222222"))
            self.assertTrue(res2["ok"])

        self.assertEqual(len(downloads), 1)
        items = {it["item_id"]: it for it in self.service.list_competitors()["items"]}
        key = competitors.shop_icon_cache_key("光速博士旗舰店")
        expected_icon = f"/api/competitors/shop-icon?key={key}"
        for item_id in (ITEM, "222222222"):
            self.assertEqual(items[item_id]["shop_name"], "光速博士旗舰店")
            self.assertEqual(items[item_id]["shop_icon"], expected_icon)
            self.assertTrue(items[item_id]["created_at"])
        cached = competitors.read_cached_shop_icon(self.service.db_path, key)
        self.assertEqual(cached, (png_bytes, "image/png"))

    def test_shorter_gallery_with_video_and_sale_price_loss_is_ambiguous(self):
        self.save({"url": RAW})
        self.configure()
        images = [f"https://img.example/{n}.jpg" for n in range(5)]
        def capture(count, partial, title):
            self.clock.advance(minutes=1)
            self.source.result.update(
                title=title, main_images_3x4=images[:count],
                main_video_url=None if partial else "https://video.example/v.mp4",
                skus=[{"sku_id": "s1", "sale_price": None if partial else "20.00"}],
                missing=["main_video_url", "sku_sale_price"] if partial else [])
            result = self.service.execute_fetch(self.service.fetch_token(ITEM))
            return result["snapshot"]["changes"]

        capture(4, False, "原商品")
        for changes in (capture(2, True, "新商品"), capture(4, False, "原商品")):
            self.assertIn("main_images_3x4", changes["unavailable"])
            self.assertEqual([e["field"] for e in changes["events"]], ["title"])
        self.assertEqual([e["kind"] for e in capture(2, False, "原商品")["events"]],
                         ["removed", "removed"])

    def test_missing_section_is_not_recorded_as_removed(self):
        self.save({"url": RAW})
        self.configure()
        self.source.result["missing"] = []
        self.service.execute_fetch(self.service.fetch_token(ITEM))
        self.clock.advance(minutes=1)
        self.source.result.update(main_images_3x4=[], main_video_url=None, skus=[],
                                  missing=["main_images_3x4", "main_video_url", "skus"])
        self.service.execute_fetch(self.service.fetch_token(ITEM))
        changes = self.service.list_competitors(ITEM)["history"][0]["changes"]
        self.assertEqual(changes["events"], [])
        self.assertEqual(changes["unavailable"], ["main_images_3x4", "main_video_url", "skus"])

    def test_description_delta_ignores_reorder_and_uses_last_complete_capture(self):
        self.save({"url": RAW})
        self.configure()
        def image(url, digest):
            return {"url": "https://img.alicdn.com/" + url, "sha256": digest * 64}
        a, b, c = image("a.jpg", "a"), image("b.jpg", "b"), image("b.jpg", "c")
        result = self.source.result
        for images in ([a, b], [b, image("renamed.jpg", "a")], None, [a, c]):
            self.clock.advance(minutes=1)
            result["detail_images"] = images
            self.service.execute_fetch({**self.service.fetch_token(ITEM), "rendered": True})
        last, failed, reordered, first = self.service.list_competitors(ITEM)["history"]
        self.assertEqual(first["changes"]["detail_status"], "baseline")
        self.assertEqual(reordered["changes"]["events"], [])
        self.assertEqual(failed["changes"]["events"], [])
        self.assertEqual(failed["changes"]["detail_status"], "unavailable")
        changes = last["changes"]
        self.assertEqual(changes["detail_baseline_at"], reordered["captured_at"])
        self.assertEqual([(e["kind"], e["value"]) for e in changes["events"]],
                         [("added", c["url"]), ("removed", b["url"])])

    def test_overview_pins_observed_sku_and_returns_latest_changed_capture(self):
        self.save({"url": RAW})
        self.configure()
        with self.assertRaisesRegex(competitors.CompetitorError, "SKU"):
            self.save({"url": RAW, "featured_sku_id": "s1"})
        for price in ("39.90", "49.90", "49.90"):
            self.clock.advance(minutes=1)
            self.source.result["skus"][0]["price"] = price
            self.service.execute_fetch(self.service.fetch_token(ITEM))
        saved = self.save({"url": RAW, "featured_sku_id": "s1"})
        self.assertEqual(saved["item"]["featured_sku_id"], "s1")
        listed = self.service.list_competitors(ITEM)
        latest, changed, _ = listed["history"]
        self.assertEqual(latest["changes"]["events"], [])
        self.assertEqual(listed["items"][0]["last_change"]["snapshot_id"], changed["snapshot_id"])
        self.assertEqual(listed["items"][0]["last_change"]["events"][0]["after"], "49.90")
        with self.assertRaisesRegex(competitors.CompetitorError, "SKU"):
            self.save({"url": RAW, "featured_sku_id": "missing"})
        self.assertEqual(self.save({"url": RAW, "label": "改名"})["featured_sku_id"], "s1")
        self.assertEqual(self.save({"url": RAW, "featured_sku_id": ""})["featured_sku_id"], "")

    def test_due_next_and_scheduler_tick(self):
        self.configure("buyer-1")
        self.save({"url": RAW, "enabled": True, "interval_minutes": 15})
        t0 = self.clock.value
        self.assertEqual(self.service.due_items(t0 + timedelta(minutes=14)), [])
        self.assertEqual(self.service.due_items(t0 + timedelta(minutes=15)), [ITEM])
        submitted = []
        self.clock.advance(minutes=15)
        self.service._scheduler_enabled_override = True
        result = self.service.scheduler_tick(submit=lambda item_id: submitted.append(item_id))
        self.assertEqual(result, [ITEM])
        self.assertEqual(submitted, [ITEM])
        # A completed scheduled fetch advances next_run_at by the interval.
        token = self.service.fetch_token(ITEM, trigger="schedule")
        self.assertIsNotNone(token)
        self.assertEqual(self.service.execute_fetch(token)["status"], "ok")
        self.assertEqual(
            competitors.list_competitors(self.path, service=self.service)["items"][0]["next_run_at"],
            "2026-01-01T10:30:00+08:00",
        )
        self.assertEqual(self.service.due_items(self.clock.value), [])
        # Scheduler does nothing before buyer instance is explicitly configured.
        other = Path(self.tmp.name) / "other.sqlite"
        with write_connection(other) as conn:
            schema.ensure_miao_schema(conn)
        service2 = competitors.CompetitorService(other, source=self.source, clock=self.clock)
        service2.save_item({"url": RAW, "enabled": True, "interval_minutes": 15})
        self.assertEqual(service2.due_items(self.clock.value), [])

    def test_scheduler_enabled_product_and_mac_rules(self):
        self.assertFalse(competitors.competitor_scheduler_enabled({}, platform="darwin"))
        self.assertFalse(competitors.competitor_scheduler_enabled(
            {"MIAO_ENABLE_COMPETITOR_SCHEDULER": "1"}, platform="darwin"))
        self.assertTrue(competitors.competitor_scheduler_enabled({}, platform="linux"))
        self.assertFalse(competitors.competitor_scheduler_enabled(
            {"MIAO_ENABLE_HOURLY_SCHEDULER": "0"}, platform="linux"))
        self.assertFalse(competitors.competitor_scheduler_enabled(
            {"MIAO_ENABLE_COMPETITOR_SCHEDULER": "off"}, platform="linux"))
        self.assertTrue(competitors.competitor_scheduler_enabled(
            {"MIAO_ENABLE_COMPETITOR_SCHEDULER": "1"}, platform="linux"))
        stop = threading.Event()
        disabled = competitors.CompetitorService(
            self.path, source=self.source, clock=self.clock, scheduler_enabled=False,
        )
        self.assertIsNone(competitors.start_competitor_scheduler(disabled, stop))

    def test_config_generation_change_discards_inflight_result(self):
        self.save({"url": RAW, "enabled": True, "interval_minutes": 60})
        self.configure("buyer-1")
        token = self.service.fetch_token(ITEM)
        self.source.block = True
        results = []
        worker = threading.Thread(target=lambda: results.append(self.service.execute_fetch(token)))
        worker.start()
        self.assertTrue(self.source.fetched.wait(5))
        # Disabling the item bumps its config generation while fetch is in flight.
        self.save({"url": RAW, "enabled": False})
        self.source.release.set()
        worker.join(5)
        self.assertEqual(results[0]["status"], "skipped")
        self.assertEqual(results[0]["reason"], "config_changed")
        row = competitors.list_competitors(self.path, service=self.service)["items"][0]
        self.assertFalse(row["enabled"])
        self.assertIsNone(row["last_checked_at"])
        self.assertIsNone(row["last_success_at"])
        self.assertIsNone(row["latest"])
        self.assertEqual(self.snapshot_rows(), [])
        # Changing the global buyer instance also discards an in-flight fetch.
        self.save({"url": RAW, "enabled": True, "interval_minutes": 60})
        token = self.service.fetch_token(ITEM)
        self.source.fetched.clear()
        self.source.release.clear()
        results = []
        worker = threading.Thread(target=lambda: results.append(self.service.execute_fetch(token)))
        worker.start()
        self.assertTrue(self.source.fetched.wait(5))
        self.configure("buyer-2")
        self.source.release.set()
        worker.join(5)
        self.assertEqual(results[0]["status"], "skipped")
        self.assertEqual(results[0]["reason"], "config_changed")
        row = competitors.list_competitors(self.path, service=self.service)["items"][0]
        self.assertIsNone(row["latest"])
        self.assertEqual(self.snapshot_rows(), [])

    def test_manual_and_scheduled_do_not_overlap_and_reuse_inflight_task(self):
        self.save({"url": RAW, "enabled": True, "interval_minutes": 15})
        self.configure("buyer-1")
        queue = get_queue(self.path)
        self.source.block = True
        first = competitors.submit_fetch(queue, self.service, ITEM, trigger="manual")
        self.assertIn("task_id", first)
        self.assertTrue(self.source.fetched.wait(5))
        second = competitors.submit_fetch(queue, self.service, ITEM, trigger="manual")
        self.assertEqual(second["task_id"], first["task_id"])
        self.assertTrue(second.get("reused"))
        # The scheduled tick during the manual fetch must not enqueue another run.
        self.clock.advance(minutes=15)
        self.service.scheduler_tick(
            submit=lambda item_id: competitors.submit_fetch(queue, self.service, item_id, trigger="schedule"),
        )
        self.source.release.set()
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            if competitors.list_competitors(self.path, service=self.service)["items"][0]["latest"]:
                break
            time.sleep(0.01)
        self.assertEqual(len(self.source.fetch_calls), 1)
        self.assertEqual(len(self.snapshot_rows()), 1)
        detailed = queue.detail()
        our = [t for t in detailed["recent"] if t.get("job_id") == competitors.TASK_JOB_ID]
        self.assertTrue(our)
        self.assertEqual(our[0]["name"], competitors.TASK_NAME)

    def test_config_probe_runs_outside_write_saves_only_fingerprint(self):
        self.save({"url": RAW, "label": "A"})
        original_probe = self.source.probe_buyer

        def probe_that_writes(instance):
            # If save_config held a SQLite write transaction, this independent
            # write would fail or block; probing must happen before the write.
            with write_connection(self.path) as conn:
                conn.execute(
                    "INSERT OR REPLACE INTO miao_settings(key, value_json, updated_at) "
                    "VALUES('probe_write_marker', '{}', 't')"
                )
                conn.commit()
            return original_probe(instance)

        self.source.probe_buyer = probe_that_writes
        result = self.configure("buyer-1")
        self.assertEqual(set(result), {"ok", "config", "buyer_instance"})
        self.assertEqual(set(result["config"]), {"buyer_instance", "scheduler_enabled"})
        self.assertEqual(result["config"]["buyer_instance"], "buyer-1")
        self.assertEqual(self.source.probe_calls, ["buyer-1"])
        with read_connection(self.path) as conn:
            config = conn.execute(
                "SELECT buyer_instance, buyer_fingerprint FROM competitor_config WHERE id=1"
            ).fetchone()
            marker = conn.execute(
                "SELECT value_json FROM miao_settings WHERE key='probe_write_marker'"
            ).fetchone()
        self.assertEqual(tuple(config), ("buyer-1", self.fingerprint()))
        self.assertIsNotNone(marker)
        listing = competitors.list_competitors(self.path, {"item_id": [ITEM]}, service=self.service)
        serialized = json.dumps(listing, ensure_ascii=False)
        self.assertNotIn(self.fingerprint(), serialized)
        self.assertNotIn(self.source.uid_for("buyer-1"), serialized)
        self.assertNotIn("buyer_fingerprint", serialized)
        self.assertNotIn("paused_reason", serialized)
        with read_connection(self.path) as conn:
            rows = "\n".join(str(row) for row in conn.execute(
                "SELECT * FROM competitor_monitors"
            ))
            rows += "\n".join(str(row) for row in conn.execute(
                "SELECT * FROM competitor_config"
            ))
        self.assertNotIn(self.source.uid_for("buyer-1"), rows)

    def test_config_probe_failures_and_merchant_conflicts_are_safe(self):
        with write_connection(self.path) as conn, immediate_transaction(conn):
            conn.execute(
                "INSERT INTO review_shop_bindings(platform, shop, tenant_id, instance_id, uid) "
                "VALUES('macos', '商家店', NULL, 'seller-inst', 'seller-uid')"
            )
            conn.execute(
                "INSERT OR REPLACE INTO miao_settings(key, value_json, updated_at) VALUES(?, ?, 't')",
                ("auth_last_check:macos", json.dumps({
                    "browser_binding": "auth-inst",
                    "current": {"uid": "auth-uid"},
                    "saved_accounts": [{"uid": "saved-uid"}],
                })),
            )
            conn.execute(
                "INSERT OR REPLACE INTO miao_settings(key, value_json, updated_at) VALUES(?, ?, 't')",
                ("auth_account_checks:macos", json.dumps({"account-uid": {"uid": "account-uid"}})),
            )
            conn.execute(
                "INSERT OR REPLACE INTO miao_settings(key, value_json, updated_at) VALUES(?, ?, 't')",
                ("auth_config", json.dumps({"profiles": {"macos": {"shop_uid": "shop-uid"}}})),
            )
        for code in ("login", "risk", "identity_unverified", "bridge_unavailable"):
            self.source.probe_error = FakeSourceError(code, f"raw secret {code}")
            with self.subTest(probe_error=code):
                with self.assertRaises(competitors.CompetitorError) as ctx:
                    self.configure("buyer-1")
                self.assertEqual(ctx.exception.code, code)
                self.assertEqual(ctx.exception.status, 409)
                text = str(ctx.exception) + json.dumps(ctx.exception.payload(), ensure_ascii=False)
                self.assertNotIn("secret", text)
                self.assertNotIn(self.fingerprint(), text)
        self.source.probe_error = None
        cases = [
            ("seller-inst", None),
            ("buyer-other", "seller-uid"),
            ("auth-inst", None),
            ("buyer-auth", "auth-uid"),
            ("buyer-saved", "saved-uid"),
            ("buyer-account", "account-uid"),
            ("buyer-shop", "shop-uid"),
        ]
        for instance, uid in cases:
            if uid is not None:
                self.source.uid_by_instance[instance] = uid
            with self.subTest(instance=instance, uid=uid):
                with self.assertRaises(competitors.CompetitorError) as ctx:
                    self.configure(instance)
                self.assertEqual(ctx.exception.code, "buyer_identity_conflict")
                self.assertEqual(ctx.exception.status, 409)
                text = str(ctx.exception) + json.dumps(ctx.exception.payload(), ensure_ascii=False)
                if uid is not None:
                    self.assertNotIn(uid, text)
                    self.assertNotIn(self.source.buyer_fingerprint(uid), text)
                self.assertNotIn("seller-uid", text)
        self.assertNotIn("seller-inst", self.source.probe_calls)
        self.assertNotIn("auth-inst", self.source.probe_calls)
        self.assertEqual(
            competitors.list_competitors(self.path, service=self.service)["config"],
            {"buyer_instance": "", "scheduler_enabled": False},
        )
        with read_connection(self.path) as conn:
            row = conn.execute(
                "SELECT buyer_instance, buyer_fingerprint FROM competitor_config WHERE id=1"
            ).fetchone()
        self.assertIsNone(row)

    def test_resaving_conflicting_stored_identity_does_not_probe_platform(self):
        self.save({"url": RAW, "enabled": True, "interval_minutes": 15})
        self.configure("buyer-1")
        probes_before = list(self.source.probe_calls)
        with write_connection(self.path) as conn, immediate_transaction(conn):
            conn.execute(
                "INSERT INTO review_shop_bindings(platform, shop, tenant_id, instance_id, uid) "
                "VALUES('macos', '商家店', NULL, 'seller-inst', 'uid-buyer-1')"
            )
        with self.assertRaises(competitors.CompetitorError) as ctx:
            self.configure("buyer-1")
        self.assertEqual(ctx.exception.code, "buyer_identity_conflict")
        self.assertEqual(self.source.probe_calls, probes_before)
        # Switching to a fresh non-conflicting buyer is still allowed.
        result = self.configure("buyer-2")
        self.assertEqual(result["config"]["buyer_instance"], "buyer-2")
        self.assertEqual(self.source.probe_calls, probes_before + ["buyer-2"])

    def test_identity_binding_isolates_history_state_and_clear(self):
        self.save({"url": RAW, "enabled": True, "interval_minutes": 60})
        self.configure("buyer-1")
        first_fp = self.fingerprint("buyer-1")
        result = self.service.execute_fetch(self.service.fetch_token(ITEM))
        self.assertEqual(result["status"], "ok")
        # A non-pause failure leaves last_success and records last_error.
        self.source.error = FakeSourceError("timeout")
        self.clock.advance(minutes=1)
        result = self.service.execute_fetch(self.service.fetch_token(ITEM))
        self.assertEqual(result["status"], "error")
        row = self.service.list_competitors(ITEM)["items"][0]
        self.assertEqual(row["last_error"], "timeout")
        self.assertEqual(row["last_success_at"], "2026-01-01T10:00:00+08:00")
        self.assertEqual(row["latest"]["title"], "合成暖手宝")
        # Rebinding a different buyer identity resets per-buyer state while keeping item history intact.
        self.source.error = None
        self.source.result["title"] = "竞品 B"
        self.configure("buyer-2")
        second_fp = self.fingerprint("buyer-2")
        self.assertNotEqual(first_fp, second_fp)
        payload = self.service.list_competitors(ITEM)
        row = payload["items"][0]
        self.assertIsNone(row["last_checked_at"])
        self.assertIsNone(row["last_success_at"])
        self.assertIsNone(row["last_error"])
        self.assertEqual(row["next_run_at"], "2026-01-01T11:01:00+08:00")
        self.assertEqual(row["latest"]["title"], "合成暖手宝")
        self.assertEqual(len(payload["history"]), 1)
        with read_connection(self.path) as conn:
            rows = conn.execute(
                "SELECT buyer_fingerprint FROM competitor_snapshots WHERE item_id=?",
                (ITEM,),
            ).fetchall()
        self.assertEqual([r[0] for r in rows], [first_fp])
        # Fetching with B appends onto the same item history seamlessly.
        self.clock.advance(minutes=1)
        result = self.service.execute_fetch(self.service.fetch_token(ITEM))
        self.assertEqual(result["status"], "ok")
        payload = self.service.list_competitors(ITEM)
        self.assertEqual(len(payload["history"]), 2)
        self.assertEqual(payload["history"][0]["title"], "竞品 B")
        self.assertEqual(payload["items"][0]["latest"]["title"], "竞品 B")
        # Switching back to A restores A's per-buyer state while keeping all item snapshots visible.
        self.configure("buyer-1")
        payload = self.service.list_competitors(ITEM)
        row = payload["items"][0]
        self.assertEqual(row["last_error"], "timeout")
        self.assertEqual(row["last_success_at"], "2026-01-01T10:00:00+08:00")
        self.assertEqual(row["latest"]["title"], "竞品 B")
        self.assertEqual(len(payload["history"]), 2)
        self.assertEqual(len(self.snapshot_rows()), 2)
        # Same browser instance switched to another account fails before read.
        self.source.uid_by_instance["buyer-1"] = "uid-other-account"
        before_calls = len(self.source.fetch_calls)
        result = self.service.execute_fetch(self.service.fetch_token(ITEM))
        self.assertEqual(result["status"], "error")
        self.assertEqual(result["code"], "identity_unverified")
        self.assertEqual(len(self.source.fetch_calls), before_calls + 1)
        self.assertEqual(len(self.snapshot_rows()), 2)
        self.assertEqual(self.service.due_items(self.clock.value), [])
        row = self.service.list_competitors(ITEM)["items"][0]
        self.assertEqual(row["last_error"], "identity_unverified")
        self.assertIsNone(row["next_run_at"])
        # Clearing buyer_instance is explicit and stops reads/history for any bound identity.
        cleared = competitors.save_config(
            self.path, {"buyer_instance": ""}, service=self.service
        )
        self.assertEqual(cleared["config"]["buyer_instance"], "")
        with self.assertRaises(competitors.CompetitorError) as ctx:
            self.service.fetch_token(ITEM)
        self.assertEqual(ctx.exception.code, "buyer_instance_required")
        payload = self.service.list_competitors(ITEM)
        self.assertEqual(payload["items"][0]["latest"]["title"], "竞品 B")
        self.assertEqual(len(payload["history"]), 2)
        with read_connection(self.path) as conn:
            self.assertEqual(conn.execute(
                "SELECT COUNT(*) FROM competitor_snapshots WHERE item_id=?", (ITEM,)
            ).fetchone()[0], 2)
        serialized = json.dumps(payload, ensure_ascii=False)
        self.assertNotIn(first_fp, serialized)
        self.assertNotIn(second_fp, serialized)
        self.assertNotIn("uid-other-account", serialized)

    def test_identity_failure_pauses_schedule_until_manual_reverify(self):
        self.save({"url": RAW, "enabled": True, "interval_minutes": 15})
        self.configure("buyer-1")
        self.service._scheduler_enabled_override = True
        for code in ("login", "identity_unverified", "risk"):
            with self.subTest(code=code):
                self.source.error = FakeSourceError(code, "raw secret")
                self.clock.advance(minutes=15)
                token = self.service.fetch_token(ITEM, trigger="schedule")
                self.assertIsNotNone(token)
                result = self.service.execute_fetch(token)
                self.assertEqual((result["status"], result["code"]), ("error", code))
                self.assertEqual(self.service.due_items(self.clock.value), [])
                self.assertIsNone(self.service.fetch_token(ITEM, trigger="schedule"))
                submitted = []
                self.assertEqual(
                    self.service.scheduler_tick(submit=lambda item_id: submitted.append(item_id)),
                    [],
                )
                self.assertEqual(submitted, [])
                row = self.service.list_competitors(ITEM)["items"][0]
                self.assertEqual(row["last_error"], code)
                self.assertIsNone(row["next_run_at"])
                with read_connection(self.path) as conn:
                    paused = conn.execute(
                        "SELECT paused_reason FROM competitor_config WHERE id=1"
                    ).fetchone()[0]
                self.assertEqual(paused, code)
                # A fresh service / explicit server restart preserves the hold.
                restarted = competitors.CompetitorService(
                    self.path, source=self.source, clock=self.clock, scheduler_enabled=True,
                )
                self.assertEqual(restarted.due_items(self.clock.value), [])
                self.assertEqual(restarted.scheduler_tick(submit=lambda item_id: submitted.append(item_id)), [])
                self.assertIsNone(restarted.fetch_token(ITEM, trigger="schedule"))
                # User toggling enabled off/on is not a verification and must not bypass pause.
                self.save({"url": RAW, "enabled": False})
                self.save({"url": RAW, "enabled": True})
                self.assertEqual(self.service.due_items(self.clock.value), [])
                # Manual re-verification is allowed and a success clears the hold.
                self.source.error = None
                manual = restarted.fetch_token(ITEM, trigger="manual")
                self.assertIsNotNone(manual)
                ok = restarted.execute_fetch(manual)
                self.assertEqual(ok["status"], "ok")
                self.assertEqual(self.service.due_items(self.clock.value), [])
                self.clock.advance(minutes=15)
                self.assertEqual(self.service.due_items(self.clock.value), [ITEM])

    def test_permission_denied_pauses_only_item_until_manual_reverify(self):
        other_id = "1088705488447"
        other_raw = f"https://item.taobao.com/item.htm?id={other_id}"
        self.save({"url": RAW, "enabled": True, "interval_minutes": 30})
        self.save({"url": other_raw, "enabled": True, "interval_minutes": 15})
        self.configure("buyer-1")
        self.service._scheduler_enabled_override = True
        first = self.service.execute_fetch(self.service.fetch_token(ITEM))
        self.assertEqual(first["status"], "ok")
        self.assertEqual(len(self.snapshot_rows()), 1)
        old_title = first["snapshot"]["title"]
        self.clock.advance(minutes=30)
        queue = get_queue(self.path)
        self.source.error = FakeSourceError("permission_denied", "raw secret")
        failed = competitors.submit_fetch(queue, self.service, ITEM, trigger="schedule")
        self.wait_task_terminal(queue, failed["task_id"], {"failed"})
        row = self.service.list_competitors(ITEM)["items"][0]
        self.assertEqual(row["last_error"], "permission_denied")
        self.assertIsNone(row["next_run_at"])
        self.assertEqual(row["interval_minutes"], 30)
        self.assertEqual(len(row["history"]), 1)
        self.assertEqual(row["latest"]["title"], old_title)
        self.assertEqual(len(self.snapshot_rows()), 1)
        with read_connection(self.path) as conn:
            paused = conn.execute(
                "SELECT paused_reason FROM competitor_config WHERE id=1"
            ).fetchone()[0]
        self.assertIsNone(paused)
        calls_before = len(self.source.fetch_calls)
        with self.assertRaises(QueueError) as ctx:
            queue.control("retry", {
                "epoch": queue.epoch,
                "request_id": "retry-permission-paused",
                "id": failed["task_id"],
            })
        self.assertEqual(ctx.exception.code, "not_retryable")
        self.assertEqual(len(self.source.fetch_calls), calls_before)
        self.assertIsNone(self.service.fetch_token(ITEM, trigger="schedule"))
        self.assertNotIn(ITEM, self.service.due_items(self.clock.value))
        self.assertIn(other_id, self.service.due_items(self.clock.value))
        submitted = []
        self.assertEqual(
            self.service.scheduler_tick(submit=lambda item_id: submitted.append(item_id)),
            [other_id],
        )
        self.assertEqual(submitted, [other_id])
        # Another item for the same buyer still fetches on schedule.
        self.source.error = None
        other_token = self.service.fetch_token(other_id, trigger="schedule")
        self.assertIsNotNone(other_token)
        self.assertEqual(self.service.execute_fetch(other_token)["status"], "ok")
        self.assertEqual(len(self.snapshot_rows(other_id)), 1)
        other_row = next(
            item for item in self.service.list_competitors(other_id)["items"]
            if item["item_id"] == other_id
        )
        self.assertIsNone(other_row["last_error"])
        # Toggling or saving the buyer is not product permission re-verification.
        self.save({"url": RAW, "enabled": False})
        self.save({"url": RAW, "enabled": True, "interval_minutes": 30})
        self.configure("buyer-1")
        row = self.service.list_competitors(ITEM)["items"][0]
        self.assertEqual(row["last_error"], "permission_denied")
        self.assertIsNone(row["next_run_at"])
        self.assertNotIn(ITEM, self.service.due_items(self.clock.value))
        # A failed manual attempt must not accidentally resume the item.
        self.source.error = FakeSourceError("timeout")
        manual = self.service.execute_fetch(self.service.fetch_token(ITEM, trigger="manual"))
        self.assertEqual((manual["status"], manual["code"]), ("error", "timeout"))
        row = self.service.list_competitors(ITEM)["items"][0]
        self.assertEqual(row["last_error"], "permission_denied")
        self.assertIsNone(row["next_run_at"])
        # Direct manual verification succeeds, keeps old history and restores
        # the item's configured interval.
        self.source.error = None
        self.source.result["title"] = "恢复后的商品"
        manual = self.service.fetch_token(ITEM, trigger="manual")
        self.assertIsNotNone(manual)
        ok = self.service.execute_fetch(manual)
        self.assertEqual(ok["status"], "ok")
        row = self.service.list_competitors(ITEM)["items"][0]
        self.assertIsNone(row["last_error"])
        self.assertEqual(row["next_run_at"], "2026-01-01T11:00:00+08:00")
        self.assertEqual(len(row["history"]), 2)
        self.assertIn(old_title, [entry["title"] for entry in row["history"]])
        self.assertEqual(len(self.snapshot_rows()), 2)
        self.assertNotIn(ITEM, self.service.due_items(self.clock.value))
        self.clock.advance(minutes=29)
        self.assertNotIn(ITEM, self.service.due_items(self.clock.value))
        self.clock.advance(minutes=1)
        self.assertIn(ITEM, self.service.due_items(self.clock.value))

    def test_queued_scheduled_task_rechecks_permission_pause(self):
        self.save({"url": RAW, "enabled": True, "interval_minutes": 15})
        self.configure("buyer-1")
        self.service._scheduler_enabled_override = True
        self.clock.advance(minutes=15)
        queue = get_queue(self.path)
        queue.control("pause", {
            "epoch": queue.epoch,
            "request_id": "pause-before-permission-task",
        })
        scheduled = competitors.submit_fetch(queue, self.service, ITEM, trigger="schedule")
        self.assertIn("task_id", scheduled)
        self.wait_until(
            lambda: any(t["id"] == scheduled["task_id"] for t in queue.detail()["queued"]),
            message="scheduled task was not queued",
        )
        self.source.error = FakeSourceError("permission_denied")
        manual = self.service.execute_fetch(self.service.fetch_token(ITEM, trigger="manual"))
        self.assertEqual((manual["status"], manual["code"]), ("error", "permission_denied"))
        self.assertEqual(len(self.source.fetch_calls), 1)
        self.source.error = None
        queue.control("resume", {
            "epoch": queue.epoch,
            "request_id": "resume-permission-task",
        })
        entry = self.wait_task_terminal(queue, scheduled["task_id"], {"skipped"})
        self.assertEqual(entry["state"], "skipped")
        self.assertEqual(len(self.source.fetch_calls), 1)
        self.assertEqual(self.snapshot_rows(), [])
        row = self.service.list_competitors(ITEM)["items"][0]
        self.assertEqual(row["last_error"], "permission_denied")
        self.assertIsNone(row["next_run_at"])

    def test_queued_scheduled_retry_rechecks_permission_pause(self):
        self.save({"url": RAW, "enabled": True, "interval_minutes": 15})
        self.configure("buyer-1")
        self.service._scheduler_enabled_override = True
        self.clock.advance(minutes=15)
        queue = get_queue(self.path)
        self.source.error = FakeSourceError("fetch_failed")
        first = competitors.submit_fetch(queue, self.service, ITEM, trigger="schedule")
        self.wait_task_terminal(queue, first["task_id"], {"failed"})
        self.source.error = None
        queue.control("pause", {
            "epoch": queue.epoch,
            "request_id": "pause-before-permission-retry",
        })
        retried = queue.control("retry", {
            "epoch": queue.epoch,
            "request_id": "retry-permission-queued",
            "id": first["task_id"],
        })
        retry_id = retried["task_id"]
        self.wait_until(
            lambda: any(t["id"] == retry_id for t in queue.detail()["queued"]),
            message="retry task was not queued",
        )
        self.source.error = FakeSourceError("permission_denied")
        manual = self.service.execute_fetch(self.service.fetch_token(ITEM, trigger="manual"))
        self.assertEqual((manual["status"], manual["code"]), ("error", "permission_denied"))
        self.assertEqual(len(self.source.fetch_calls), 2)
        self.source.error = None
        queue.control("resume", {
            "epoch": queue.epoch,
            "request_id": "resume-permission-retry",
        })
        entry = self.wait_task_terminal(queue, retry_id, {"skipped"})
        self.assertEqual(entry["state"], "skipped")
        self.assertEqual(len(self.source.fetch_calls), 2)
        self.assertEqual(self.snapshot_rows(), [])
        row = self.service.list_competitors(ITEM)["items"][0]
        self.assertEqual(row["last_error"], "permission_denied")
        self.assertIsNone(row["next_run_at"])
        parent = next(t for t in queue.detail()["recent"] if t["id"] == first["task_id"])
        self.assertTrue(parent["retryable"])
        self.assertIsNone(parent["retry_id"])
        self.assertFalse(parent["resolved"])

    def test_save_config_reverify_clears_pause_and_restores_schedule(self):
        self.save({"url": RAW, "enabled": True, "interval_minutes": 15})
        self.configure("buyer-1")
        self.service._scheduler_enabled_override = True
        self.source.error = FakeSourceError("risk")
        self.clock.advance(minutes=15)
        token = self.service.fetch_token(ITEM, trigger="schedule")
        self.assertEqual(self.service.execute_fetch(token)["code"], "risk")
        self.assertEqual(self.service.due_items(self.clock.value), [])
        # Saving the same instance probes the buyer again; a successful probe is
        # an explicit re-verification and safely restores the next schedule slot.
        self.source.error = None
        self.configure("buyer-1")
        self.assertEqual(self.service.due_items(self.clock.value), [])
        self.clock.advance(minutes=15)
        self.assertEqual(self.service.due_items(self.clock.value), [ITEM])

    def test_scheduled_execution_rechecks_scheduler_enabled_and_manual_still_works(self):
        self.save({"url": RAW, "enabled": True, "interval_minutes": 15})
        self.configure("buyer-1")
        self.service._scheduler_enabled_override = True
        self.clock.advance(minutes=15)
        token = self.service.fetch_token(ITEM, trigger="schedule")
        self.assertIsNotNone(token)
        # Simulate macOS / disabled scheduler after the token was created.
        self.service._scheduler_enabled_override = False
        result = self.service.execute_fetch(token)
        self.assertEqual(result["status"], "skipped")
        self.assertEqual(result["reason"], "scheduler_disabled")
        self.assertEqual(self.source.fetch_calls, [])
        self.assertEqual(self.snapshot_rows(), [])
        submitted = []
        self.assertEqual(
            self.service.scheduler_tick(submit=lambda item_id: submitted.append(item_id)), []
        )
        self.assertEqual(submitted, [])
        self.assertIsNone(self.service.fetch_token(ITEM, trigger="schedule"))
        # Manual fetch remains available when unattended scheduling is off.
        manual = self.service.fetch_token(ITEM, trigger="manual")
        self.assertIsNotNone(manual)
        result = self.service.execute_fetch(manual)
        self.assertEqual(result["status"], "ok")
        self.assertEqual(len(self.snapshot_rows()), 1)

    def test_atomic_dedupe_two_manual_fetches_with_barrier(self):
        self.save({"url": RAW, "enabled": True, "interval_minutes": 15})
        self.configure("buyer-1")
        queue = get_queue(self.path)
        self.source.block = True
        barrier = threading.Barrier(3)
        results = [None, None]
        errors = []

        def worker(slot):
            barrier.wait()
            try:
                results[slot] = competitors.submit_fetch(
                    queue, self.service, ITEM, trigger="manual"
                )
            except Exception as exc:  # pragma: no cover - surfaced below
                errors.append(exc)

        threads = [threading.Thread(target=worker, args=(slot,)) for slot in (0, 1)]
        for thread in threads:
            thread.start()
        barrier.wait()
        for thread in threads:
            thread.join(5)
        self.assertFalse(threads[0].is_alive() or threads[1].is_alive())
        self.assertEqual(errors, [])
        self.assertTrue(all(results))
        self.assertEqual(results[0]["task_id"], results[1]["task_id"])
        self.assertEqual(sum(1 for result in results if result.get("reused")), 1)
        self.assertTrue(self.source.fetched.wait(5))
        detail = queue.detail()
        active = [t for t in (*detail["running"], *detail["queued"])
                  if t.get("job_id") == competitors.TASK_JOB_ID]
        self.assertEqual(len(active), 1)
        self.source.release.set()
        self.wait_snapshots(1)
        self.assertEqual(len(self.source.fetch_calls), 1)
        self.assertEqual(len(self.snapshot_rows()), 1)

    def test_atomic_dedupe_manual_and_scheduled_with_barrier(self):
        self.save({"url": RAW, "enabled": True, "interval_minutes": 15})
        self.configure("buyer-1")
        self.service._scheduler_enabled_override = True
        self.clock.advance(minutes=15)
        queue = get_queue(self.path)
        self.source.block = True
        barrier = threading.Barrier(3)
        manual_results = []
        scheduled_results = []
        errors = []

        def manual_worker():
            barrier.wait()
            try:
                manual_results.append(competitors.submit_fetch(
                    queue, self.service, ITEM, trigger="manual"
                ))
            except Exception as exc:  # pragma: no cover
                errors.append(exc)

        def scheduled_worker():
            barrier.wait()
            try:
                def submit(item_id):
                    result = competitors.submit_fetch(
                        queue, self.service, item_id, trigger="schedule"
                    )
                    scheduled_results.append(result)
                    return result

                self.service.scheduler_tick(submit=submit)
            except Exception as exc:  # pragma: no cover
                errors.append(exc)

        threads = [threading.Thread(target=manual_worker),
                   threading.Thread(target=scheduled_worker)]
        for thread in threads:
            thread.start()
        barrier.wait()
        for thread in threads:
            thread.join(5)
        self.assertFalse(threads[0].is_alive() or threads[1].is_alive())
        self.assertEqual(errors, [])
        task_ids = {result["task_id"] for result in (*manual_results, *scheduled_results)
                    if isinstance(result, dict) and result.get("task_id")}
        self.assertEqual(len(task_ids), 1)
        self.assertTrue(self.source.fetched.wait(5))
        detail = queue.detail()
        active = [t for t in (*detail["running"], *detail["queued"])
                  if t.get("job_id") == competitors.TASK_JOB_ID]
        self.assertEqual(len(active), 1)
        self.source.release.set()
        self.wait_snapshots(1)
        self.assertEqual(len(self.source.fetch_calls), 1)
        self.assertEqual(len(self.snapshot_rows()), 1)

    def test_queue_retry_cannot_bypass_active_competitor_key(self):
        self.save({"url": RAW, "enabled": True, "interval_minutes": 15})
        self.configure("buyer-1")
        queue = get_queue(self.path)
        self.source.error = FakeSourceError("fetch_failed")
        first = competitors.submit_fetch(queue, self.service, ITEM, trigger="manual")
        self.assertIn("task_id", first)

        def first_terminal():
            recent = {t["id"]: t for t in queue.detail()["recent"]}
            return recent.get(first["task_id"])

        def failed_entry():
            entry = first_terminal()
            return entry if entry and entry["state"] == "failed" else None

        first_entry = self.wait_until(
            failed_entry, message="initial competitor task did not fail",
        )
        self.assertTrue(first_entry["retryable"])
        # While another fetch for the same item is active, retrying the failed
        # task must be rejected rather than enqueueing a duplicate key.
        self.source.error = None
        self.source.block = True
        self.source.fetched.clear()
        self.source.release.clear()
        second = competitors.submit_fetch(queue, self.service, ITEM, trigger="manual")
        self.assertIn("task_id", second)
        self.assertNotEqual(first["task_id"], second["task_id"])
        self.assertTrue(self.source.fetched.wait(5))
        with self.assertRaises(QueueError) as ctx:
            queue.control("retry", {
                "epoch": queue.epoch,
                "request_id": "retry-active-competitor",
                "id": first["task_id"],
            })
        self.assertEqual(ctx.exception.code, "not_retryable")
        detail = queue.detail()
        active = [t for t in (*detail["running"], *detail["queued"])
                  if t.get("job_id") == competitors.TASK_JOB_ID]
        self.assertEqual(len(active), 1)
        self.source.release.set()
        self.wait_until(
            lambda: len(self.snapshot_rows()) >= 1,
            message="active competitor fetch did not finish",
        )
        self.assertEqual(len(self.source.fetch_calls), 2)
        # Once the active key is terminal, an explicit retry is allowed again.
        retried = queue.control("retry", {
            "epoch": queue.epoch,
            "request_id": "retry-after-active-competitor",
            "id": first["task_id"],
        })
        self.assertIn("task_id", retried)
        self.wait_until(
            lambda: len(self.snapshot_rows()) >= 2,
            message="retried competitor fetch did not finish",
        )
        self.assertEqual(len(self.source.fetch_calls), 3)

    def test_runtime_merchant_conflict_blocks_platform_read_and_pauses_schedule(self):
        self.save({"url": RAW, "enabled": True, "interval_minutes": 15})
        self.configure("buyer-1")
        self.service._scheduler_enabled_override = True
        self.clock.advance(minutes=15)
        token = self.service.fetch_token(ITEM, trigger="schedule")
        self.assertIsNotNone(token)
        # The stored buyer fingerprint matches a newly merchant-bound UID even
        # though the merchant browser instance is different.
        with write_connection(self.path) as conn, immediate_transaction(conn):
            conn.execute(
                "INSERT INTO review_shop_bindings(platform, shop, tenant_id, instance_id, uid) "
                "VALUES('macos', '商家店', NULL, 'seller-inst', 'uid-buyer-1')"
            )
        result = self.service.execute_fetch(token)
        self.assertEqual((result["status"], result["code"]), ("error", "buyer_identity_conflict"))
        self.assertEqual(self.source.fetch_calls, [])
        self.assertEqual(self.snapshot_rows(), [])
        row = self.service.list_competitors(ITEM)["items"][0]
        self.assertEqual(row["last_error"], "buyer_identity_conflict")
        self.assertIsNone(row["next_run_at"])
        self.assertIsNone(row["latest"])
        with read_connection(self.path) as conn:
            paused = conn.execute(
                "SELECT paused_reason FROM competitor_config WHERE id=1"
            ).fetchone()[0]
        self.assertEqual(paused, "buyer_identity_conflict")
        self.assertEqual(self.service.due_items(self.clock.value), [])
        self.assertIsNone(self.service.fetch_token(ITEM, trigger="schedule"))
        submitted = []
        self.assertEqual(
            self.service.scheduler_tick(submit=lambda item_id: submitted.append(item_id)), [],
        )
        self.assertEqual(submitted, [])
        # Even an explicit manual token must not read the platform while the
        # stored identity conflicts with a merchant binding.
        manual_token = self.service.fetch_token(ITEM, trigger="manual")
        self.assertIsNotNone(manual_token)
        result = self.service.execute_fetch(manual_token)
        self.assertEqual((result["status"], result["code"]), ("error", "buyer_identity_conflict"))
        self.assertEqual(self.source.fetch_calls, [])

    def test_runtime_merchant_conflict_uses_auth_instance_and_uid_bindings(self):
        self.save({"url": RAW, "enabled": True, "interval_minutes": 15})
        self.configure("buyer-1")
        token = self.service.fetch_token(ITEM)
        with write_connection(self.path) as conn, immediate_transaction(conn):
            conn.execute(
                "INSERT OR REPLACE INTO miao_settings(key, value_json, updated_at) VALUES(?, ?, 't')",
                ("auth_last_check:macos", json.dumps({"browser_binding": "buyer-1"})),
            )
        result = self.service.execute_fetch(token)
        self.assertEqual((result["status"], result["code"]), ("error", "buyer_identity_conflict"))
        self.assertEqual(self.source.fetch_calls, [])
        self.assertEqual(self.snapshot_rows(), [])
        # Rebind a new buyer; an auth-known UID conflict is caught by fingerprint.
        self.configure("buyer-2")
        token = self.service.fetch_token(ITEM)
        with write_connection(self.path) as conn, immediate_transaction(conn):
            conn.execute(
                "INSERT OR REPLACE INTO miao_settings(key, value_json, updated_at) VALUES(?, ?, 't')",
                ("auth_last_check:macos", json.dumps({
                    "browser_binding": "auth-inst",
                    "current": {"uid": "uid-buyer-2"},
                })),
            )
        result = self.service.execute_fetch(token)
        self.assertEqual((result["status"], result["code"]), ("error", "buyer_identity_conflict"))
        self.assertEqual(self.source.fetch_calls, [])
        self.assertEqual(self.snapshot_rows(), [])

    def test_runtime_conflict_before_snapshot_write_discards_result_and_pauses(self):
        self.save({"url": RAW, "enabled": True, "interval_minutes": 15})
        self.configure("buyer-1")
        token = self.service.fetch_token(ITEM)
        self.source.block = True
        results = []
        worker = threading.Thread(target=lambda: results.append(self.service.execute_fetch(token)))
        worker.start()
        self.assertTrue(self.source.fetched.wait(5))
        # Merchant binding is added while the platform read is in flight.
        with write_connection(self.path) as conn, immediate_transaction(conn):
            conn.execute(
                "INSERT INTO review_shop_bindings(platform, shop, tenant_id, instance_id, uid) "
                "VALUES('macos', '商家店', NULL, 'buyer-1', 'uid-buyer-1')"
            )
        self.source.release.set()
        worker.join(5)
        self.assertEqual(len(self.source.fetch_calls), 1)
        self.assertEqual(results[0]["status"], "error")
        self.assertEqual(results[0]["code"], "buyer_identity_conflict")
        self.assertEqual(self.snapshot_rows(), [])
        row = self.service.list_competitors(ITEM)["items"][0]
        self.assertEqual(row["last_error"], "buyer_identity_conflict")
        self.assertIsNone(row["last_success_at"])
        self.assertIsNone(row["next_run_at"])
        self.assertIsNone(row["latest"])
        with read_connection(self.path) as conn:
            paused = conn.execute(
                "SELECT paused_reason FROM competitor_config WHERE id=1"
            ).fetchone()[0]
        self.assertEqual(paused, "buyer_identity_conflict")

    def test_pause_set_while_fetch_inflight_prevents_snapshot_and_manual_recovery_works(self):
        self.save({"url": RAW, "enabled": True, "interval_minutes": 15})
        self.configure("buyer-1")
        token = self.service.fetch_token(ITEM)
        self.source.block = True
        results = []
        worker = threading.Thread(target=lambda: results.append(self.service.execute_fetch(token)))
        worker.start()
        self.assertTrue(self.source.fetched.wait(5))
        # Another task/risk check pauses the buyer while this manual fetch is
        # in flight; commit must recheck pause and keep the hold.
        with write_connection(self.path) as conn, immediate_transaction(conn):
            conn.execute(
                "UPDATE competitor_config SET paused_reason='risk', paused_at='t' WHERE id=1"
            )
        self.source.release.set()
        worker.join(5)
        self.assertEqual(results[0]["status"], "skipped")
        self.assertEqual(results[0]["reason"], "identity_paused")
        self.assertEqual(self.snapshot_rows(), [])
        row = self.service.list_competitors(ITEM)["items"][0]
        self.assertIsNone(row["last_checked_at"])
        self.assertIsNone(row["last_error"])
        self.assertIsNone(row["latest"])
        with read_connection(self.path) as conn:
            paused = conn.execute(
                "SELECT paused_reason FROM competitor_config WHERE id=1"
            ).fetchone()[0]
        self.assertEqual(paused, "risk")
        # A manual token created while paused is the explicit recovery path.
        self.source.block = False
        recovery = self.service.execute_fetch(self.service.fetch_token(ITEM, trigger="manual"))
        self.assertEqual(recovery["status"], "ok")
        self.assertEqual(len(self.snapshot_rows()), 1)
        with read_connection(self.path) as conn:
            paused = conn.execute(
                "SELECT paused_reason FROM competitor_config WHERE id=1"
            ).fetchone()[0]
        self.assertIsNone(paused)

    def test_queue_retry_of_failed_scheduled_task_builds_fresh_executable_task(self):
        self.save({"url": RAW, "enabled": True, "interval_minutes": 15})
        self.configure("buyer-1")
        self.service._scheduler_enabled_override = True
        self.clock.advance(minutes=15)
        queue = get_queue(self.path)
        self.source.error = FakeSourceError("fetch_failed")
        first = competitors.submit_fetch(queue, self.service, ITEM, trigger="schedule")
        self.assertIn("task_id", first)
        self.wait_task_terminal(queue, first["task_id"], {"failed"})
        with read_connection(self.path) as conn:
            failed_row = conn.execute(
                "SELECT next_run_at FROM competitor_states "
                "WHERE item_id=? AND buyer_fingerprint=?",
                (ITEM, self.fingerprint()),
            ).fetchone()
        self.assertEqual(failed_row[0], "2026-01-01T10:30:00+08:00")
        self.assertEqual(len(self.source.fetch_calls), 1)
        # The ordinary failure already advanced next_run_at, but an explicit
        # task-center retry must build a fresh executable task without reusing
        # the expired schedule constraint, while staying gated by the scheduler
        # switch because the original task was scheduled.
        self.source.error = None
        self.service._scheduler_enabled_override = False
        with self.assertRaises(QueueError) as blocked:
            queue.control("retry", {
                "epoch": queue.epoch,
                "request_id": "retry-scheduled-switch-off",
                "id": first["task_id"],
            })
        self.assertEqual(blocked.exception.code, "not_retryable")
        self.assertEqual(len(self.source.fetch_calls), 1)
        self.assertEqual(len(self.snapshot_rows()), 0)
        self.service._scheduler_enabled_override = True
        retried = queue.control("retry", {
            "epoch": queue.epoch,
            "request_id": "retry-scheduled-fresh",
            "id": first["task_id"],
        })
        self.assertNotEqual(retried["task_id"], first["task_id"])
        self.wait_task_terminal(queue, retried["task_id"], {"done"})
        self.wait_snapshots(1)
        self.assertEqual(len(self.source.fetch_calls), 2)
        self.assertEqual(
            self.source.fetch_calls[-1], (CANONICAL, "buyer-1", self.fingerprint()),
        )
        row = self.service.list_competitors(ITEM)["items"][0]
        self.assertIsNone(row["last_error"])
        self.assertEqual(row["last_success_at"], "2026-01-01T10:15:00+08:00")
        self.assertEqual(row["next_run_at"], "2026-01-01T10:30:00+08:00")
        self.assertEqual(row["latest"]["title"], "合成暖手宝")
        first_entry = next(
            t for t in queue.detail()["recent"] if t["id"] == first["task_id"]
        )
        self.assertTrue(first_entry["resolved"])
        # Original scheduling still checks due time.
        self.service._scheduler_enabled_override = True
        submitted = []
        self.assertEqual(
            self.service.scheduler_tick(submit=lambda item_id: submitted.append(item_id)), [],
        )
        self.assertEqual(submitted, [])
        self.clock.advance(minutes=15)
        self.assertEqual(
            self.service.scheduler_tick(submit=lambda item_id: submitted.append(item_id)),
            [ITEM],
        )

    def test_scheduled_retry_queued_then_scheduler_disabled_skips_safely(self):
        self.save({"url": RAW, "enabled": True, "interval_minutes": 15})
        self.configure("buyer-1")
        self.service._scheduler_enabled_override = True
        self.clock.advance(minutes=15)
        queue = get_queue(self.path)
        self.source.error = FakeSourceError("fetch_failed")
        first = competitors.submit_fetch(queue, self.service, ITEM, trigger="schedule")
        self.wait_task_terminal(queue, first["task_id"], {"failed"})
        self.assertEqual(len(self.source.fetch_calls), 1)
        self.source.error = None
        # Queue the retry while the scheduler is still on, so runtime must
        # recheck the switch after the retry was admitted.
        queue.control("pause", {
            "epoch": queue.epoch,
            "request_id": "pause-before-scheduled-retry",
        })
        retried = queue.control("retry", {
            "epoch": queue.epoch,
            "request_id": "retry-scheduled-queued",
            "id": first["task_id"],
        })
        retry_id = retried["task_id"]
        self.wait_until(
            lambda: any(t["id"] == retry_id for t in queue.detail()["queued"]),
            message="retry task was not queued",
        )
        self.assertEqual(len(self.source.fetch_calls), 1)
        self.service._scheduler_enabled_override = False
        queue.control("resume", {
            "epoch": queue.epoch,
            "request_id": "resume-after-scheduled-retry-off",
        })
        retry_entry = self.wait_task_terminal(queue, retry_id, {"skipped"})
        self.assertEqual(retry_entry["state"], "skipped")
        self.assertEqual(len(self.source.fetch_calls), 1)
        self.assertEqual(len(self.snapshot_rows()), 0)
        first_entry = next(
            t for t in queue.detail()["recent"] if t["id"] == first["task_id"]
        )
        self.assertTrue(first_entry["retryable"])
        self.assertIsNone(first_entry["retry_id"])
        self.assertFalse(first_entry["resolved"])

    def test_manual_origin_retry_and_direct_fetch_still_work_with_scheduler_disabled(self):
        self.save({"url": RAW, "enabled": True, "interval_minutes": 15})
        self.configure("buyer-1")
        self.assertFalse(self.service.scheduler_enabled())
        queue = get_queue(self.path)
        self.source.error = FakeSourceError("fetch_failed")
        first = competitors.submit_fetch(queue, self.service, ITEM, trigger="manual")
        self.wait_task_terminal(queue, first["task_id"], {"failed"})
        self.assertEqual(len(self.source.fetch_calls), 1)
        self.source.error = None
        retried = queue.control("retry", {
            "epoch": queue.epoch,
            "request_id": "retry-manual-origin-mac",
            "id": first["task_id"],
        })
        self.wait_task_terminal(queue, retried["task_id"], {"done"})
        self.wait_snapshots(1)
        self.assertEqual(len(self.source.fetch_calls), 2)
        self.assertEqual(
            self.source.fetch_calls[-1], (CANONICAL, "buyer-1", self.fingerprint()),
        )
        # Direct "立即抓取" is a manual read and must keep working on macOS.
        direct = competitors.submit_fetch(queue, self.service, ITEM, trigger="manual")
        self.assertIn("task_id", direct)
        self.wait_task_terminal(queue, direct["task_id"], {"done"})
        self.wait_snapshots(2)
        self.assertEqual(len(self.source.fetch_calls), 3)

    def test_scheduled_retry_switch_off_during_fetch_discards_result(self):
        self.save({"url": RAW, "enabled": True, "interval_minutes": 15})
        self.configure("buyer-1")
        self.service._scheduler_enabled_override = True
        self.clock.advance(minutes=15)
        queue = get_queue(self.path)
        self.source.error = FakeSourceError("fetch_failed")
        first = competitors.submit_fetch(queue, self.service, ITEM, trigger="schedule")
        self.wait_task_terminal(queue, first["task_id"], {"failed"})
        self.source.error = None
        self.source.block = True
        self.addCleanup(self.source.release.set)
        retried = queue.control("retry", {
            "epoch": queue.epoch,
            "request_id": "retry-scheduled-inflight-off",
            "id": first["task_id"],
        })
        self.assertTrue(self.source.fetched.wait(5))
        self.service._scheduler_enabled_override = False
        self.source.release.set()
        retry_entry = self.wait_task_terminal(queue, retried["task_id"], {"skipped"})
        self.assertEqual(retry_entry["state"], "skipped")
        self.assertEqual(len(self.source.fetch_calls), 2)
        self.assertEqual(len(self.snapshot_rows()), 0)
        first_entry = next(
            t for t in queue.detail()["recent"] if t["id"] == first["task_id"]
        )
        self.assertTrue(first_entry["retryable"])
        self.assertIsNone(first_entry["retry_id"])
        self.assertFalse(first_entry["resolved"])

    def test_queue_retry_of_scheduled_task_uses_current_binding_and_generation(self):
        self.save({"url": RAW, "enabled": True, "interval_minutes": 15})
        self.configure("buyer-1")
        self.service._scheduler_enabled_override = True
        self.clock.advance(minutes=15)
        queue = get_queue(self.path)
        self.source.error = FakeSourceError("fetch_failed")
        first = competitors.submit_fetch(queue, self.service, ITEM, trigger="schedule")
        self.wait_task_terminal(queue, first["task_id"], {"failed"})
        self.assertEqual(len(self.source.fetch_calls), 1)
        self.source.error = None
        # Both the item generation and the bound buyer identity change before
        # the user tries to retry the failed buyer-1 task. Retrying must be
        # refused so the old pinned binding is never silently swapped.
        self.save({"url": RAW, "label": "改名", "interval_minutes": 30})
        self.configure("buyer-2")
        with self.assertRaises(QueueError) as ctx:
            queue.control("retry", {
                "epoch": queue.epoch,
                "request_id": "retry-current-binding",
                "id": first["task_id"],
            })
        self.assertEqual(ctx.exception.code, "source_unverified")
        self.assertEqual(len(self.source.fetch_calls), 1)
        self.assertEqual(self.snapshot_rows(), [])
        # Re-submitting a new task uses the newly bound buyer-2 and writes its snapshot.
        fresh = competitors.submit_fetch(queue, self.service, ITEM, trigger="manual")
        self.wait_task_terminal(queue, fresh["task_id"], {"done"})
        self.wait_snapshots(1)
        self.assertEqual(len(self.source.fetch_calls), 2)
        self.assertEqual(
            self.source.fetch_calls[-1],
            (CANONICAL, "buyer-2", self.fingerprint("buyer-2")),
        )
        with read_connection(self.path) as conn:
            identities = [r[0] for r in conn.execute(
                "SELECT buyer_fingerprint FROM competitor_snapshots WHERE item_id=?", (ITEM,)
            )]
        self.assertEqual(identities, [self.fingerprint("buyer-2")])
        row = self.service.list_competitors(ITEM)["items"][0]
        self.assertIsNone(row["last_error"])
        self.assertEqual(row["last_success_at"], "2026-01-01T10:15:00+08:00")
        self.assertEqual(row["next_run_at"], "2026-01-01T10:45:00+08:00")
        self.assertEqual(row["latest"]["title"], "合成暖手宝")

    def test_queue_retry_same_buyer_succeeds_with_updated_item_generation(self):
        self.save({"url": RAW, "enabled": True, "interval_minutes": 15})
        self.configure("buyer-1")
        self.service._scheduler_enabled_override = True
        self.clock.advance(minutes=15)
        queue = get_queue(self.path)
        self.source.error = FakeSourceError("fetch_failed")
        first = competitors.submit_fetch(queue, self.service, ITEM, trigger="schedule")
        self.wait_task_terminal(queue, first["task_id"], {"failed"})
        self.assertEqual(len(self.source.fetch_calls), 1)
        self.source.error = None
        # Updating item metadata without changing the buyer binding still lets retry succeed.
        self.save({"url": RAW, "label": "同买家改名", "interval_minutes": 30})
        retried = queue.control("retry", {
            "epoch": queue.epoch,
            "request_id": "retry-same-buyer",
            "id": first["task_id"],
        })
        self.wait_task_terminal(queue, retried["task_id"], {"done"})
        self.wait_snapshots(1)
        self.assertEqual(len(self.source.fetch_calls), 2)
        self.assertEqual(
            self.source.fetch_calls[-1],
            (CANONICAL, "buyer-1", self.fingerprint("buyer-1")),
        )

    def test_queue_retry_of_scheduled_task_respects_pause_and_recovers_after_reverify(self):
        self.save({"url": RAW, "enabled": True, "interval_minutes": 15})
        self.configure("buyer-1")
        self.service._scheduler_enabled_override = True
        self.clock.advance(minutes=15)
        queue = get_queue(self.path)
        self.source.error = FakeSourceError("fetch_failed")
        first = competitors.submit_fetch(queue, self.service, ITEM, trigger="schedule")
        self.wait_task_terminal(queue, first["task_id"], {"failed"})
        # A risk failure establishes the global pause while the scheduled task
        # is failed; retrying it must not bypass the risk state.
        self.source.error = FakeSourceError("risk")
        risk = self.service.execute_fetch(self.service.fetch_token(ITEM, trigger="manual"))
        self.assertEqual((risk["status"], risk["code"]), ("error", "risk"))
        calls_before = len(self.source.fetch_calls)
        with self.assertRaises(QueueError) as ctx:
            queue.control("retry", {
                "epoch": queue.epoch,
                "request_id": "retry-while-paused",
                "id": first["task_id"],
            })
        self.assertEqual(ctx.exception.code, "not_retryable")
        self.assertEqual(len(self.source.fetch_calls), calls_before)
        self.assertEqual(self.snapshot_rows(), [])
        parent = next(t for t in queue.detail()["recent"] if t["id"] == first["task_id"])
        self.assertIsNone(parent["retry_id"])
        self.assertTrue(parent["retryable"])
        # Manual re-verification clears the pause; the failed scheduled task can
        # then be explicitly retried with a fresh executable token.
        self.source.error = None
        recovery = self.service.execute_fetch(self.service.fetch_token(ITEM, trigger="manual"))
        self.assertEqual(recovery["status"], "ok")
        self.assertEqual(len(self.snapshot_rows()), 1)
        retried = queue.control("retry", {
            "epoch": queue.epoch,
            "request_id": "retry-after-reverify",
            "id": first["task_id"],
        })
        self.wait_task_terminal(queue, retried["task_id"], {"done"})
        self.wait_snapshots(2)
        self.assertEqual(len(self.source.fetch_calls), calls_before + 2)
        self.assertTrue(
            next(t for t in queue.detail()["recent"] if t["id"] == first["task_id"])["resolved"]
        )

    def test_queue_retry_of_scheduled_task_rejects_unbound_or_conflicting_identity(self):
        self.save({"url": RAW, "enabled": True, "interval_minutes": 15})
        self.configure("buyer-1")
        self.service._scheduler_enabled_override = True
        self.clock.advance(minutes=15)
        queue = get_queue(self.path)
        self.source.error = FakeSourceError("fetch_failed")
        first = competitors.submit_fetch(queue, self.service, ITEM, trigger="schedule")
        self.wait_task_terminal(queue, first["task_id"], {"failed"})
        self.source.error = None
        calls_before = len(self.source.fetch_calls)
        competitors.save_config(
            self.path, {"buyer_instance": ""}, service=self.service,
        )
        with self.assertRaises(QueueError) as ctx:
            queue.control("retry", {
                "epoch": queue.epoch,
                "request_id": "retry-unbound",
                "id": first["task_id"],
            })
        self.assertEqual(ctx.exception.code, "not_retryable")
        self.assertEqual(len(self.source.fetch_calls), calls_before)
        self.assertEqual(self.snapshot_rows(), [])
        # Rebind and make the stored identity conflict with a merchant binding.
        self.configure("buyer-1")
        with write_connection(self.path) as conn, immediate_transaction(conn):
            conn.execute(
                "INSERT INTO review_shop_bindings(platform, shop, tenant_id, instance_id, uid) "
                "VALUES('macos', '商家店', NULL, 'seller-inst', 'uid-buyer-1')"
            )
        with self.assertRaises(QueueError) as ctx:
            queue.control("retry", {
                "epoch": queue.epoch,
                "request_id": "retry-conflict",
                "id": first["task_id"],
            })
        self.assertEqual(ctx.exception.code, "not_retryable")
        self.assertEqual(len(self.source.fetch_calls), calls_before)
        self.assertEqual(self.snapshot_rows(), [])
        with read_connection(self.path) as conn:
            paused = conn.execute(
                "SELECT paused_reason FROM competitor_config WHERE id=1"
            ).fetchone()[0]
        self.assertIsNone(paused)
        parent = next(t for t in queue.detail()["recent"] if t["id"] == first["task_id"])
        self.assertIsNone(parent["retry_id"])
        self.assertTrue(parent["retryable"])

    def test_queue_retry_of_scheduled_task_respects_active_competitor_dedupe(self):
        self.save({"url": RAW, "enabled": True, "interval_minutes": 15})
        self.configure("buyer-1")
        self.service._scheduler_enabled_override = True
        self.clock.advance(minutes=15)
        queue = get_queue(self.path)
        self.source.error = FakeSourceError("fetch_failed")
        first = competitors.submit_fetch(queue, self.service, ITEM, trigger="schedule")
        self.wait_task_terminal(queue, first["task_id"], {"failed"})
        self.source.error = None
        self.source.block = True
        self.source.fetched.clear()
        self.source.release.clear()
        active = competitors.submit_fetch(queue, self.service, ITEM, trigger="manual")
        self.assertTrue(self.source.fetched.wait(5))
        with self.assertRaises(QueueError) as ctx:
            queue.control("retry", {
                "epoch": queue.epoch,
                "request_id": "retry-scheduled-active-key",
                "id": first["task_id"],
            })
        self.assertEqual(ctx.exception.code, "not_retryable")
        self.assertEqual(len(self.source.fetch_calls), 2)
        self.source.release.set()
        self.wait_task_terminal(queue, active["task_id"], {"done"})
        self.wait_snapshots(1)
        retried = queue.control("retry", {
            "epoch": queue.epoch,
            "request_id": "retry-scheduled-after-active",
            "id": first["task_id"],
        })
        self.wait_task_terminal(queue, retried["task_id"], {"done"})
        self.wait_snapshots(2)
        self.assertEqual(len(self.source.fetch_calls), 3)


class ApiTests(CompetitorBase):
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

    def wait_latest(self, item_id=ITEM, *, count=1):
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            status, payload = self.request("GET", f"/api/competitors?item_id={item_id}")
            self.assertEqual(status, 200)
            item = payload["items"][0]
            if len(payload["history"]) >= count and item["last_checked_at"] is not None:
                return payload
            time.sleep(0.02)
        self.fail("competitor fetch did not finish")

    def test_rendered_is_opt_in_and_risk_does_not_replace_snapshot(self):
        self.save({"url": RAW})
        self.configure()
        queue = get_queue(self.path)
        path = "/api/competitors/fetch"
        for invalid in ("true", 1, None, {}):
            self.assertEqual(self.request("POST", path, {"item_id": ITEM, "rendered": invalid})[0], 400)
        with self.assertRaises(competitors.CompetitorError):
            competitors.submit_fetch(queue, self.service, ITEM, trigger="schedule", rendered=True)
        def fetch(body, expected):
            self.clock.advance(minutes=1)
            status, job = self.request("POST", path, {"item_id": ITEM, **body})
            self.assertEqual(status, 202)
            self.wait_task_terminal(queue, job["task_id"], {expected})
            return self.service.list_competitors(ITEM)["items"][0]

        before = fetch({}, "done")
        self.assertFalse(self.source.last_rendered)
        self.assertEqual(before["latest"]["changes"]["detail_status"], "not_requested")
        self.source.error = FakeSourceError("risk")
        self.source.error.risk_stage = "item_page"
        failed = fetch({"rendered": True}, "failed")
        self.assertTrue(self.source.last_rendered)
        self.assertEqual(failed["risk_stage"], "item_page")
        self.assertEqual(failed["latest"], before["latest"])
        self.assertIsNone(self.service.retry_token(ITEM))
        self.source.error = None
        self.assertNotIn("risk_stage", fetch({}, "done"))

    def test_management_api_end_to_end(self):
        status, created = self.request("POST", "/api/competitors/item", {"url": RAW, "label": "竞品"})
        self.assertEqual(status, 200)
        self.assertEqual(created["item_id"], ITEM)
        self.assertFalse(created["enabled"])
        status, updated = self.request("POST", "/api/competitors/item", {
            "url": RAW, "enabled": True, "interval_minutes": 30,
        })
        self.assertEqual(status, 200)
        self.assertTrue(updated["enabled"])
        self.assertEqual(updated["label"], "竞品")
        self.assertEqual(updated["interval_minutes"], 30)
        status, cfg = self.request("POST", "/api/competitors/config", {"buyer_instance": "buyer-9"})
        self.assertEqual(status, 200)
        self.assertEqual(cfg["config"], {"buyer_instance": "buyer-9", "scheduler_enabled": False})
        status, listing = self.request("GET", "/api/competitors")
        self.assertEqual(status, 200)
        self.assertEqual(listing["config"], {"buyer_instance": "buyer-9", "scheduler_enabled": False})
        self.assertEqual(len(listing["items"]), 1)
        self.assertEqual(set(listing["items"][0]), {
            "item_id", "url", "label", "shop_name", "shop_icon", "created_at",
            "enabled", "interval_minutes",
            "last_checked_at", "last_success_at", "next_run_at", "last_error", "latest",
            "featured_sku_id", "last_change", "cate_id", "cate_name", "market_rank",
        })
        status, accepted = self.request("POST", "/api/competitors/fetch", {"item_id": ITEM})
        self.assertEqual(status, 202)
        self.assertIn("task_id", accepted)
        payload = self.wait_latest()
        item = payload["items"][0]
        self.assertIsNone(item["last_error"])
        self.assertEqual(item["latest"]["title"], "合成暖手宝")
        self.assertEqual(payload["history"], [item["latest"]])
        self.assertEqual(
            self.source.fetch_calls,
            [(CANONICAL, "buyer-9", self.fingerprint("buyer-9"))],
        )
        # Failure through the queue leaves the last success in place.
        self.source.error = FakeSourceError("timeout", "raw failure")
        self.clock.advance(minutes=30)
        status, accepted = self.request("POST", "/api/competitors/fetch", {"item_id": ITEM})
        self.assertEqual(status, 202)
        self.assertIn("task_id", accepted)
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            _, payload = self.request("GET", f"/api/competitors?item_id={ITEM}")
            if payload["items"][0]["last_error"]:
                break
            time.sleep(0.02)
        item = payload["items"][0]
        self.assertEqual(item["last_error"], "timeout")
        self.assertEqual(item["latest"]["title"], "合成暖手宝")
        self.assertEqual(len(payload["history"]), 1)

    def test_api_error_shapes_and_statuses(self):
        status, payload = self.request("POST", "/api/competitors/item", {"url": "https://bad.example/nope"})
        self.assertEqual(status, 400)
        self.assertEqual(payload["code"], "invalid_url")
        self.assertNotIn("token=x", json.dumps(payload, ensure_ascii=False))
        status, payload = self.request("POST", "/api/competitors/item", {"url": RAW, "interval_minutes": 5})
        self.assertEqual(status, 400)
        self.assertEqual(payload["code"], "invalid_interval")
        self.assertIn("error", payload)
        status, payload = self.request("POST", "/api/competitors/config", {"buyer_instance": ""})
        self.assertEqual(status, 200)
        self.assertEqual(payload["config"]["buyer_instance"], "")
        status, payload = self.request("POST", "/api/competitors/fetch", {"item_id": ITEM})
        self.assertEqual(status, 404)
        self.assertEqual(payload["code"], "competitor_not_found")
        status, payload = self.request("GET", f"/api/competitors?item_id={ITEM}")
        self.assertEqual(status, 404)
        self.assertEqual(payload["code"], "competitor_not_found")
        self.request("POST", "/api/competitors/item", {"url": RAW})
        status, payload = self.request("POST", "/api/competitors/fetch", {"item_id": ITEM})
        self.assertEqual(status, 409)
        self.assertEqual(payload["code"], "buyer_instance_required")
        status, payload = self.request("GET", "/api/competitors?unknown=1")
        self.assertEqual(status, 400)
        self.assertEqual(payload["code"], "invalid_request")
        status, payload = self.request("POST", "/api/competitors/item", {"url": RAW, "enabled": "yes"})
        self.assertEqual(status, 400)
        self.assertEqual(payload["code"], "invalid_enabled")


if __name__ == "__main__":
    unittest.main()
