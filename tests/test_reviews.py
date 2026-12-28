"""Offline review QA. Source IDs, accounts, reviews and media URLs are synthetic."""
from contextlib import contextmanager
from datetime import datetime, timedelta
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer
import json
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import Mock, patch
from urllib.parse import urlencode

from miao import ai, review_bridge, reviews, schema, server
from miao.collection_lock import collection_is_busy, collection_lock
from miao.config import CN
from miao.db import immediate_transaction, read_connection, write_connection


def row(feed, item="1001", *, at=None, append=None, status=None, username="a***b"):
    return {
        "itemInfo": {"itemId": item, "title": "合成商品", "link": "https://example.invalid/"},
        "orderInfo": {"mainOrderId": 1234567890123456789, "orderId": "9988"},
        "userInfo": {"userName": username},
        "rateContent": {"mainRate": {"feedId": feed, "content": "合成评价", "date": at}, "appendRate": append},
        "emotionType": {"status": status},
        "private_field": "should never be saved",
    }


def append(feed, *, media=None):
    return {"feedId": feed, "content": "合成追评", "days": "2", "mediaList": media or []}


def bulk(prefix, length=20):
    return [row(f"{prefix}-{i:02}", "unwatched") for i in range(length)]


def with_image(record):
    record["rateContent"]["mainRate"]["mediaList"] = [{"thumbnail": "https://example.invalid/image"}]
    return record


def envelope(page, rows, total=None):
    return {"ret": ["SUCCESS::调用成功"], "data": {"data": {
        "dataSource": rows, "pagination": {"current": page, "pageSize": 20, "total": len(rows) if total is None else total},
    }}}


class MockTransport:
    def __init__(self, tenant="tenant-a", instance="chrome-a"):
        self.evidence = reviews.Identity(tenant, instance, "shared-operator")
        self.identity_reads = []
        self.pages = []
        self.calls = []
        self.opens = []
        self.before_page = None

    def identity(self):
        return self.identity_reads.pop(0) if self.identity_reads else self.evidence

    def page(self, current):
        self.calls.append(current)
        if self.before_page:
            self.before_page(current)
        return self.pages[current - 1]

    def load(self, pages, *, total=None, facts=None):
        self.calls.clear()
        self.pages = [reviews.PageReply(envelope(i, rows, total), self.evidence, self.evidence, facts or {})
                      for i, rows in enumerate(pages, 1)]

    @contextmanager
    def open(self, binding):
        self.opens.append(binding)
        yield self


class ReviewMigrationTests(unittest.TestCase):
    def test_v0_and_v1_advance_without_reordering_or_erasing_rows(self):
        for version in (0, 1):
            with self.subTest(version=version), tempfile.TemporaryDirectory() as tmp:
                path = Path(tmp) / "old.sqlite"
                with write_connection(path) as conn:
                    if version == 0:
                        conn.execute("""
                            CREATE TABLE watched_items(
                                shop TEXT, item_id TEXT, alias TEXT, title TEXT, enabled INTEGER,
                                added_at TEXT, PRIMARY KEY(shop,item_id)
                            )
                        """)
                        conn.executemany("INSERT INTO watched_items VALUES(?, ?, ?, '', 1, ?)", [
                            ("shop-a", "later", "保留", "2025-01-02"),
                            ("shop-a", "earlier", "保留", "2025-01-01"),
                        ])
                        conn.commit()
                    else:
                        with immediate_transaction(conn):
                            schema._migrate_initial(conn)
                            conn.execute("PRAGMA user_version=1")
                            conn.executemany("""
                                INSERT INTO watched_items(shop,item_id,alias,added_at,sort_order) VALUES(?,?,?,?,?)
                            """, [("shop-a", "later", "保留", "2025-01-02", 0),
                                  ("shop-a", "earlier", "保留", "2025-01-01", 9)])
                    schema.ensure_miao_schema(conn)
                    schema.ensure_miao_schema(conn)
                    self.assertEqual(conn.execute("PRAGMA user_version").fetchone()[0], schema.SCHEMA_VERSION)
                    previous = conn.execute("SELECT item_id, alias FROM watched_items ORDER BY sort_order").fetchall()
                    expected = [("earlier", "保留"), ("later", "保留")]
                    self.assertEqual(previous, expected if version == 0 else expected[::-1])
                    self.assertEqual(conn.execute("SELECT COUNT(*) FROM review_sync_state").fetchone()[0], 0)
                    self.assertEqual(conn.execute("SELECT COUNT(*) FROM watched_reviews").fetchone()[0], 0)

    def test_v2_keeps_tenant_binding_and_review_state(self):
        with tempfile.TemporaryDirectory() as tmp, write_connection(Path(tmp) / "v2.sqlite") as conn:
            with immediate_transaction(conn):
                schema._migrate_initial(conn)
                schema._run_schema(conn, schema.REVIEW_SCHEMA)
                conn.execute("PRAGMA user_version=2")
                conn.execute("INSERT INTO review_shop_bindings VALUES ('s', 'tenant', 'chrome')")
                conn.execute("INSERT INTO review_sync_state (shop, enabled, baseline_at) VALUES ('s', 1, 'base')")
            schema.ensure_miao_schema(conn)
            self.assertEqual(conn.execute("PRAGMA user_version").fetchone()[0], schema.SCHEMA_VERSION)
            self.assertEqual(reviews._read_binding(conn, "s"), reviews.ShopBinding("tenant", "chrome"))
            self.assertEqual(conn.execute("SELECT enabled, baseline_at FROM review_sync_state").fetchone(), (1, "base"))

    def test_v3_migration_does_not_queue_legacy_reviews_or_deliver_official_alerts(self):
        with tempfile.TemporaryDirectory() as tmp, write_connection(Path(tmp) / "v3.sqlite") as conn:
            with immediate_transaction(conn):
                schema._migrate_initial(conn)
                schema._run_schema(conn, schema.REVIEW_SCHEMA)
                schema._run_schema(conn, schema.REVIEW_BINDING_SCHEMA)
                conn.execute("PRAGMA user_version=3")
                conn.execute("""
                    INSERT INTO watched_reviews(shop,feed_id,rate_type,item_id,emotion,emotion_code,content,
                        labels_json,media_json,first_seen_at,last_seen_at,sort_at,handled_at)
                    VALUES ('s','f','main','i','negative','13','fixture','[]','[]','first','last','sort','handled')
                """)
                conn.execute("INSERT INTO review_alert_events VALUES ('s','f','main','seen',NULL,'legacy')")
            schema.ensure_miao_schema(conn)
            schema.ensure_miao_schema(conn)
            self.assertEqual(conn.execute("""
                SELECT emotion_code, sentiment, handled_at, ai_queued_at, notify_eligible_at
                FROM watched_reviews
            """).fetchone(), ("13", "pending", "handled", None, None))
            self.assertEqual(conn.execute("SELECT silent_reason FROM review_alert_events").fetchone(),
                             ("legacy_official",))

    def test_v4_migration_keeps_qianniu_state_and_adds_source_columns(self):
        with tempfile.TemporaryDirectory() as tmp, write_connection(Path(tmp) / "v4.sqlite") as conn:
            with immediate_transaction(conn):
                schema._migrate_initial(conn)
                schema._run_schema(conn, schema.REVIEW_SCHEMA)
                schema._run_schema(conn, schema.REVIEW_BINDING_SCHEMA)
                schema._run_schema(conn, schema.REVIEW_SENTIMENT_SCHEMA)
                conn.execute("PRAGMA user_version=4")
                conn.execute("""
                    INSERT INTO review_sync_state(shop, enabled, enabled_at, baseline_at, anchors_json, coverage,
                        last_sync_at, paused_reason, paused_at, config_generation)
                    VALUES ('s', 1, 'enabled', 'base', '[["i","f"]]', 'complete', 'synced', 'login', 'paused', 3)
                """)
            schema.ensure_miao_schema(conn)
            schema.ensure_miao_schema(conn)
            self.assertEqual(conn.execute("PRAGMA user_version").fetchone()[0], schema.SCHEMA_VERSION)
            row = conn.execute("""
                SELECT enabled, enabled_at, baseline_at, anchors_json, coverage, last_sync_at,
                       paused_reason, paused_at, config_generation,
                       last_source, fallback_reason, taobao_baseline_at, taobao_anchors_json
                FROM review_sync_state WHERE shop='s'
            """).fetchone()
            self.assertEqual(row[:9], (1, "enabled", "base", '[["i","f"]]', "complete", "synced",
                                        "login", "paused", 3))
            self.assertEqual(row[9:], (None, None, None, "[]"))

    def test_v5_missing_taobao_cursor_is_added_idempotently(self):
        with tempfile.TemporaryDirectory() as tmp, write_connection(Path(tmp) / "v5.sqlite") as conn:
            schema.ensure_miao_schema(conn)
            conn.execute("ALTER TABLE review_sync_state DROP COLUMN taobao_cursor")
            conn.execute("ALTER TABLE review_sync_state DROP COLUMN last_error_source")
            conn.execute("INSERT INTO review_sync_state (shop, enabled) VALUES ('s', 1)")
            conn.commit()
            schema.ensure_miao_schema(conn)
            schema.ensure_miao_schema(conn)
            self.assertEqual(conn.execute("PRAGMA user_version").fetchone()[0], schema.SCHEMA_VERSION)
            self.assertEqual(conn.execute("SELECT taobao_cursor, last_error_source FROM review_sync_state").fetchone(),
                             (0, None))

    def test_v5_missing_alias_feed_id_is_added_idempotently(self):
        with tempfile.TemporaryDirectory() as tmp, write_connection(Path(tmp) / "v5-alias.sqlite") as conn:
            schema.ensure_miao_schema(conn)
            conn.execute("INSERT INTO watched_reviews(shop, feed_id, rate_type, item_id, labels_json, "
                         "media_json, first_seen_at, last_seen_at, sort_at, content) "
                         "VALUES ('s', 'm1', 'append', '1001', '[]', '[]', 't', 't', 't', 'x')")
            conn.execute("ALTER TABLE watched_reviews DROP COLUMN alias_feed_id")
            conn.commit()
            schema.ensure_miao_schema(conn)
            schema.ensure_miao_schema(conn)
            self.assertEqual(conn.execute("PRAGMA user_version").fetchone()[0], schema.SCHEMA_VERSION)
            columns = {row[1] for row in conn.execute("PRAGMA table_info(watched_reviews)")}
            self.assertIn("alias_feed_id", columns)
            self.assertEqual(conn.execute("SELECT feed_id, alias_feed_id FROM watched_reviews").fetchone(),
                             ("m1", None))

    def test_v4_migration_adds_alias_feed_id_to_watched_reviews(self):
        with tempfile.TemporaryDirectory() as tmp, write_connection(Path(tmp) / "v4-alias.sqlite") as conn:
            with immediate_transaction(conn):
                schema._migrate_initial(conn)
                schema._run_schema(conn, schema.REVIEW_SCHEMA)
                schema._run_schema(conn, schema.REVIEW_BINDING_SCHEMA)
                schema._run_schema(conn, schema.REVIEW_SENTIMENT_SCHEMA)
                conn.execute("PRAGMA user_version=4")
            schema.ensure_miao_schema(conn)
            columns = {row[1] for row in conn.execute("PRAGMA table_info(watched_reviews)")}
            self.assertIn("alias_feed_id", columns)


class ReviewTests(unittest.TestCase):
    def setUp(self):
        tmp = self.enterContext(tempfile.TemporaryDirectory())
        self.path = Path(tmp) / "test.sqlite"
        self.now = datetime.now(CN) + timedelta(seconds=5)
        self.bridge = MockTransport()
        self.error_hook = Mock()
        self.service = reviews.ReviewService(
            self.path, transport_factory=self.bridge.open, on_sync_failure=self.error_hook, clock=lambda: self.now,
        )
        with write_connection(self.path) as conn:
            schema.ensure_miao_schema(conn)
            conn.executemany("""
                INSERT INTO watched_items(shop, item_id, enabled, added_at)
                VALUES (?, ?, ?, ?)
            """, [(shop, item, enabled, self.time(hours=-120))
                  for shop, item, enabled in (
                      ("shop-a", "1001", 1), ("shop-a", "1002", 1),
                      ("shop-a", "1004", 0), ("shop-b", "1001", 1),
                  )])
        reviews.bind_shop(self.path, shop="shop-a", tenant_id="tenant-a", instance_id="chrome-a")
        reviews.bind_shop(self.path, shop="shop-b", tenant_id="tenant-b", instance_id="chrome-b")
        self.addCleanup(self.wait_idle)

    def time(self, *, hours=0, minutes=0):
        return (self.now + timedelta(hours=hours, minutes=minutes)).isoformat()

    def sql(self, query, params=()):
        with read_connection(self.path) as conn:
            return conn.execute(query, params).fetchall()

    def wait_idle(self):
        deadline = time.monotonic() + 4
        while collection_is_busy(self.path):
            if time.monotonic() >= deadline:
                self.fail("review worker stayed busy")
            time.sleep(0.01)

    def run_fetch(self, shop="shop-a", service=None):
        run_id = (service or self.service).start(shop)["run_id"]
        self.wait_idle()
        return run_id, reviews.get_config(self.path, shop)

    def enable(self, shop="shop-a"):
        return reviews.set_config(self.path, shop, True)

    def configure_review_ai(self):
        return ai.save_ai_config(self.path, {
            "provider_instances": [{"id": "review-ai", "type": "deepseek", "enabled": True,
                                    "config": {"api_key": "synthetic-classifier-key", "model": "fixture-model"}}],
            "scene_bindings": {"review_sentiment": "review-ai"},
        })

    def single_shop(self):
        with write_connection(self.path) as conn, immediate_transaction(conn):
            conn.execute("DELETE FROM review_shop_bindings")
            conn.execute("UPDATE watched_items SET enabled=0 WHERE shop='shop-b'")
        reviews.bind_shop(self.path, shop="shop-a", uid="shared-operator", single_shop=True, instance_id="chrome-a")
        transport = MockTransport(tenant=None)
        transport.load([[row("sample")]])
        return transport, reviews.ReviewService(self.path, transport_factory=transport.open)

    def test_uid_mode_requires_explicit_confirmation_and_single_shop(self):
        with self.assertRaisesRegex(ValueError, "显式确认"):
            reviews.bind_shop(self.path, shop="shop-a", uid="shared-operator", instance_id="chrome-a")
        with self.assertRaisesRegex(ValueError, "存在其他店铺"):
            reviews.bind_shop(self.path, shop="shop-a", uid="shared-operator", single_shop=True, instance_id="chrome-a")
        bridge, service = self.single_shop()
        self.assertEqual(self.run_fetch(service=service)[1]["status"], "ok")
        self.assertEqual(bridge.opens, [reviews.ShopBinding(None, "chrome-a", "shared-operator")])
        self.assertEqual(self.sql("SELECT feed_id FROM watched_reviews"), [("sample",)])

    def test_uid_mode_fails_closed_before_fetch_when_a_second_shop_is_configured(self):
        bridge, service = self.single_shop()
        with write_connection(self.path) as conn, immediate_transaction(conn):
            conn.execute("INSERT INTO miao_settings VALUES ('auth_config', ?, 'fixture')", (
                json.dumps({"profiles": {"macos": {"shop": "shop-a"}, "linux": {"shop": "shop-b"}}}),
            ))
        self.assertEqual(self.run_fetch(service=service)[1]["last_error"], "identity_unverified")
        self.assertEqual(bridge.opens, [])
        self.assertEqual(self.sql("SELECT feed_id FROM watched_reviews"), [])

    def test_uid_mode_rechecks_second_shop_before_commit(self):
        bridge, service = self.single_shop()

        def enable_other_shop(_page):
            with write_connection(self.path) as conn, immediate_transaction(conn):
                conn.execute("UPDATE watched_items SET enabled=1 WHERE shop='shop-b'")

        bridge.before_page = enable_other_shop
        self.assertEqual(self.run_fetch(service=service)[1]["last_error"], "identity_unverified")
        self.assertEqual(bridge.calls, [1])
        self.assertEqual(self.sql("SELECT feed_id FROM watched_reviews"), [])
        self.assertEqual(self.events(), [])

    def events(self):
        return self.sql("SELECT feed_id, rate_type, silent_reason, batch_key FROM review_alert_events ORDER BY feed_id,rate_type")

    def anchors(self):
        return self.sql("SELECT anchors_json FROM review_sync_state WHERE shop='shop-a'")[0][0]

    def start_http(self, service=None):
        http = ThreadingHTTPServer(
            ("127.0.0.1", 0), server.make_handler(self.path, review_service=service or self.service),
        )
        worker = threading.Thread(target=http.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True)
        worker.start()
        self.addCleanup(http.server_close)
        self.addCleanup(worker.join, 2)
        self.addCleanup(http.shutdown)

        def request(path, body=None, *, raw=None):
            conn = HTTPConnection("127.0.0.1", http.server_port, timeout=3)
            try:
                if raw is not None:
                    conn.request("POST", path, body=raw, headers={"Content-Type": "application/json"})
                elif body is not None:
                    conn.request("POST", path, body=json.dumps(body), headers={"Content-Type": "application/json"})
                else:
                    conn.request("GET", path)
                response = conn.getresponse()
                return response.status, json.load(response)
            finally:
                conn.close()
        return request

    def test_local_binding_and_safe_live_bridge_errors(self):
        with self.assertRaises(ValueError):
            reviews.bind_shop(self.path, shop="shop-a", tenant_id="tenant-b", instance_id="chrome-a")
        with self.assertRaises(ValueError):
            reviews.bind_shop(self.path, shop="alias", tenant_id="tenant-a", instance_id="chrome-a")
        reviews.bind_shop(self.path, shop="shop-a", tenant_id="tenant-a", instance_id="replacement")
        with patch("miao.review_bridge.try_acquire_file_lock", return_value=None) as lock:
            live = reviews.ReviewService(self.path)
            # 未绑定不再先回 202 再后台静默失败：start() 同步拒绝，不建 run、不碰取数桥
            with self.assertRaises(reviews.BindingRequired) as refused:
                live.start("unbound")
            self.assertEqual(refused.exception.shop, "unbound")
            self.assertEqual(refused.exception.code, "binding_required")
            self.assertEqual(self.sql("SELECT * FROM sync_runs"), [])
            lock.assert_not_called()
            # 千牛取数桥不可用时自动回退官网；官网也走同一取数桥（这里替身同样不可用）。
            with patch.object(reviews, "_scan_taobao_live",
                              side_effect=reviews.ReviewFailure("bridge_unavailable")):
                self.assertEqual(self.run_fetch("shop-a", live)[1]["last_error"], "bridge_unavailable")
            lock.assert_called_once()
        self.assertEqual(self.events(), [])

    def test_official_code_is_diagnostic_and_append_media_is_independent(self):
        self.bridge.load([[row("main", append=append("append", media=[
            {"thumbnail": "//example.invalid/thumb", "mp4Url": "https://example.invalid/video"},
            {"thumbnail": "javascript:alert(1)"},
            {"thumbnail": "https://user:secret@example.invalid/private"},
        ]), status="13", username="exposed buyer nickname")]])
        self.run_fetch()
        result = reviews.list_reviews(self.path, {"shop": ["shop-a"], "filter": ["all"]})
        by_type = {item["rate_type"]: item for item in result["items"]}
        self.assertEqual(by_type["main"]["copy_order_no"], "1234567890123456789")
        self.assertEqual(by_type["main"]["qianniu_order_url"], reviews.ORDER_URL)
        self.assertEqual(by_type["append"]["parent_feed_id"], "main")
        self.assertEqual(by_type["append"]["append_days"], 2)
        self.assertEqual(by_type["append"]["media"], [{
            "type": "video", "thumbnail_url": "https://example.invalid/thumb", "url": "https://example.invalid/video",
        }])
        self.assertEqual(by_type["main"]["sentiment"], "pending")
        self.assertIsNone(by_type["main"]["alert_reason"])
        self.assertEqual(by_type["append"]["sentiment"], "pending")
        self.assertEqual(by_type["append"]["alert_reason"], "media")
        for item in by_type.values():
            for name in ("buyer_masked", "occurred_at", "seller_replied", "reply_content", "reply_at"):
                self.assertIsNone(item[name])
            self.assertEqual(item["labels"], [])
        self.assertEqual(self.sql("SELECT rate_type,emotion_code FROM watched_reviews ORDER BY rate_type"),
                         [("append", None), ("main", "13")])
        self.assertEqual(self.events(), [
            ("append", "append", "monitoring_disabled", reviews.get_config(self.path, "shop-a")["last_run_id"]),
        ])

    def test_qianniu_millisecond_date_is_normalized_without_guessing_other_units(self):
        self.assertEqual(reviews._source_time(1730000000123), "2024-10-27T11:33:20.123000+08:00")
        for raw in (None, True, 1730000000, 1730000000123000, 1730000000123.0, "1730000000123"):
            self.assertIsNone(reviews._source_time(raw))

    def test_only_media_triggers_without_ai_even_with_official_negative_and_blank_text(self):
        self.enable()
        unknown_append = row("unknown-append", status="13")
        unknown_append["rateContent"].pop("appendRate")
        self.bridge.load([[row("verified", status="13"), row("numeric", status=13),
                           row("unmapped", status="11"), unknown_append]])
        _, sync = self.run_fetch()
        self.assertIsNotNone(sync["baseline_at"])
        self.assertEqual(self.sql("SELECT feed_id, sentiment, emotion_code FROM watched_reviews ORDER BY feed_id"),
                         [("numeric", "pending", "13"), ("unknown-append", "pending", "13"),
                          ("unmapped", "pending", "11"), ("verified", "pending", "13")])
        self.assertEqual(self.events(), [])

        self.now += timedelta(hours=1)
        empty = row("empty", status="13", at=self.time(minutes=-10))
        empty["rateContent"]["mainRate"]["content"] = " \t\n"
        self.bridge.load([[row("verified", status="13"), empty,
                           with_image(row("media-positive", status="11", at=self.time(minutes=-10)))]])
        live_run, _ = self.run_fetch()
        self.assertEqual(self.events(), [("media-positive", "main", None, live_run)])
        self.assertEqual(self.sql("SELECT sentiment, alert_reason FROM watched_reviews WHERE feed_id='empty'"),
                         [("empty", None)])

    def test_one_page_precedence_and_shop_wide_overlap(self):
        self.enable()
        first = [row("pending"), *bulk("wide", 19)]
        self.bridge.load([first], total=87)
        self.assertEqual(self.run_fetch()[1]["coverage"], "complete")
        self.assertEqual(self.bridge.calls, [1])
        self.bridge.load([first], total=87)
        self.assertEqual(self.run_fetch()[1]["coverage"], "complete")
        self.assertEqual(self.bridge.calls, [1])

        self.now += timedelta(hours=1)
        replacement = [row("new"), *bulk("changed", 18), first[-1]]
        self.bridge.load([replacement], total=87)
        self.assertEqual(self.run_fetch()[1]["coverage"], "complete")
        self.assertEqual(self.bridge.calls, [1])
        self.assertEqual(self.sql("SELECT feed_id FROM watched_reviews ORDER BY feed_id"), [("new",), ("pending",)])
        self.assertIn("wide-18", self.anchors())

    def test_gap_reads_only_first_page_and_refreshes_anchors(self):
        self.enable()
        self.bridge.load([bulk("anchor")], total=80)
        self.run_fetch()
        first = [row("fresh"), *bulk("one", 19)]
        second = [row("should-not-load"), *bulk("anchor", 19)]
        self.bridge.load([first, second], total=80)
        gap = self.run_fetch()[1]
        self.assertEqual(gap["coverage"], "coverage_gap")
        self.assertTrue(gap["coverage_gap"])
        self.assertEqual(self.bridge.calls, [1])
        self.assertIn("fresh", self.anchors())
        self.assertNotIn("anchor-00", self.anchors())

        self.bridge.load([first], total=80)
        self.assertEqual(self.run_fetch()[1]["coverage"], "complete")
        self.assertEqual(self.bridge.calls, [1])
        self.assertEqual(self.sql("SELECT feed_id FROM watched_reviews"), [("fresh",)])

    def test_duplicate_in_first_page_keeps_previous_anchors(self):
        self.bridge.load([bulk("anchor")], total=80)
        self.run_fetch()
        confirmed = self.anchors()
        self.bridge.load([[row("dup-safe"), row("dup-safe"), *bulk("dupe", 18)]], total=80)
        self.assertEqual(self.run_fetch()[1]["coverage"], "partial")
        self.assertEqual(self.bridge.calls, [1])
        self.assertEqual(self.anchors(), confirmed)
        self.assertEqual(self.sql("SELECT feed_id FROM watched_reviews"), [("dup-safe",)])

    def test_end_empty_and_inconsistent_pagination(self):
        self.bridge.load([[row("anchor")]])
        self.run_fetch()
        self.bridge.load([bulk("one")], total=20)
        self.assertEqual(self.run_fetch()[1]["coverage"], "complete")
        self.assertEqual(self.bridge.calls, [1])
        self.bridge.load([[]], total=1)
        self.assertEqual(self.run_fetch()[1]["coverage"], "partial")
        self.assertIn("one-00", self.anchors())
        self.bridge.load([[]], total=0)
        self.assertEqual(self.run_fetch()[1]["coverage"], "complete")
        self.assertEqual(self.anchors(), "[]")
        self.assertEqual(self.bridge.calls, [1])

        self.bridge.load([bulk("burst")], total=81)
        self.assertEqual(self.run_fetch()[1]["coverage"], "coverage_gap")
        self.assertEqual(self.bridge.calls, [1])
        self.assertIn("burst-00", self.anchors())
        self.assertEqual(self.run_fetch()[1]["coverage"], "complete")

    def test_media_baseline_freshness_and_restart_dedup(self):
        self.enable()
        old_known = with_image(row("baseline", at=self.time(hours=-60)))
        self.bridge.load([[old_known]])
        base_run, _ = self.run_fetch()
        self.assertEqual(self.events(), [("baseline", "main", "baseline", base_run)])

        self.now += timedelta(hours=1)
        missed = with_image(row("missed", at=self.time(hours=-49)))
        fresh = with_image(row("fresh", at=self.time(minutes=-15)))
        self.bridge.load([[old_known, fresh, missed]])
        new_run, _ = self.run_fetch()
        expected = [
            ("baseline", "main", "baseline", base_run),
            ("fresh", "main", None, new_run), ("missed", "main", "historical_or_unproven", new_run),
        ]
        self.assertEqual(self.events(), expected)
        restarted = reviews.ReviewService(self.path, transport_factory=self.bridge.open, clock=lambda: self.now)
        self.run_fetch(service=restarted)
        self.assertEqual(self.events(), expected)
        with read_connection(self.path, row_factory=sqlite3.Row) as conn:
            eligible = reviews.eligible_alert_events(conn, "shop-a", new_run)
            self.assertEqual([(event["feed_id"], event["sentiment"], event["alert_reason"]) for event in eligible],
                             [("fresh", "pending", "media")])
            self.assertNotIn("main_order_id", eligible[0].keys())
            self.assertEqual(reviews.eligible_alert_events(conn, "shop-b", new_run), [])
        reviews.set_config(self.path, "shop-a", False)
        with read_connection(self.path, row_factory=sqlite3.Row) as conn:
            self.assertEqual(reviews.eligible_alert_events(conn, "shop-a", new_run), [])

    def test_partial_before_baseline_is_silent_and_never_replayed(self):
        self.enable()
        pending = row("pending")
        partial_media = with_image(row("partial-media"))
        self.bridge.load([[pending, partial_media]], total=3)
        partial, state = self.run_fetch()
        self.assertIsNone(state["baseline_at"])
        self.assertEqual(self.events(), [("partial-media", "main", "before_baseline", partial)])
        self.bridge.load([[pending]])
        self.run_fetch()
        self.now += timedelta(hours=49)
        self.bridge.load([[partial_media, pending]])
        self.run_fetch()
        self.assertEqual(self.events(), [("partial-media", "main", "before_baseline", partial)])

    def test_append_media_requires_its_own_freshness_evidence(self):
        self.enable()
        parent = row("parent", at=self.time(hours=-72))
        media = [{"thumbnail": "https://example.invalid/image"}]
        ambiguous = row("old-parent", append=append("old-append", media=media))
        self.bridge.load([[parent]])
        self.run_fetch()

        self.now += timedelta(hours=1)
        parent["rateContent"]["appendRate"] = append("new-append", media=media)
        dated = row("dated-parent", append=append("dated-append", media=media))
        facts = {("dated-append", "append"): reviews.ReviewFacts(occurred_at=self.time(minutes=-12))}
        self.bridge.load([[parent, ambiguous, dated]], facts=facts)
        run_id, _ = self.run_fetch()
        self.assertEqual(self.events(), [
            ("dated-append", "append", None, run_id), ("new-append", "append", None, run_id),
            ("old-append", "append", "historical_or_unproven", run_id),
        ])
        self.assertEqual(self.sql("SELECT sentiment FROM watched_reviews WHERE feed_id='parent'"), [("pending",)])

    def test_pending_resumes_once_and_expired_or_handled_rows_do_not_deliver(self):
        self.enable()
        base = row("base")
        self.bridge.load([[base]])
        self.run_fetch()
        self.now += timedelta(minutes=10)
        fresh = row("pending-a", at=self.time(), status="13")
        fresh["rateContent"]["mainRate"]["content"] = "订单号：98765432112345。 合成差评"
        handled = row("pending-b", at=self.time())
        self.bridge.load([[base, fresh, handled]])
        self.run_fetch()
        self.assertEqual(self.sql("SELECT ai_attempted_at FROM watched_reviews WHERE feed_id='pending-a'"), [(None,)])
        reviews.handle(self.path, "shop-a", "pending-b", "main", True)
        self.now += timedelta(minutes=91)
        with patch.object(ai, "classify_review_sentiment",
                          side_effect=lambda _db, texts, _rt: dict.fromkeys(range(len(texts)), "non_positive")) as classify:
            self.configure_review_ai()
            self.service.process_pending("shop-a")
            self.service.process_pending("shop-a")
        classify.assert_called_once()
        # 首次基线的 base 文本也在本次自动识别（基线静默不会通知），同一批一起送。
        self.assertNotIn("98765432112345", classify.call_args.args[1][0])
        self.assertEqual(self.sql("SELECT sentiment, ai_model FROM watched_reviews WHERE feed_id='pending-a'"),
                         [("non_positive", "fixture-model")])
        self.assertEqual(self.sql("SELECT feed_id,silent_reason FROM review_alert_events ORDER BY feed_id"),
                         [("pending-a", "review_expired")])

    def test_failed_request_stays_pending_and_is_not_repeated(self):
        self.enable()
        base = row("base")
        self.bridge.load([[base]])
        self.run_fetch()
        self.now += timedelta(minutes=10)
        self.bridge.load([[base, row("pending", at=self.time(), status="13")]])
        self.run_fetch()
        with patch.object(ai, "classify_review_sentiment", side_effect=TimeoutError) as classify:
            self.configure_review_ai()
            self.assertEqual(self.service.process_pending("shop-a", strict=True), {"still_pending": 2})
            self.service.process_pending("shop-a")
        classify.assert_called_once()
        self.assertEqual(self.sql("SELECT sentiment, ai_error_code FROM watched_reviews WHERE feed_id='pending'"),
                         [("pending", "ai_request_failed")])
        self.assertEqual(self.events(), [])

    def test_final_manual_batch_seals_before_storing_results(self):
        self.configure_review_ai()
        self.seed_pending("pending")
        events = []
        store = reviews._store_sentiment

        def classify(*args):
            events.append("classify")
            return {0: "positive"}

        def persist(*args, **kwargs):
            events.append("persist")
            return store(*args, **kwargs)

        with patch.object(ai, "classify_review_sentiment", side_effect=classify), \
             patch.object(reviews, "_store_sentiment", side_effect=persist):
            self.service.reclassify({"shop": "shop-a"}, seal_commit=lambda: events.append("seal"))
        self.assertEqual(events[:3], ["classify", "seal", "persist"])
        self.assertEqual(self.sql("SELECT sentiment FROM watched_reviews"), [("positive",)])

    def test_approval_during_ai_request_prevents_alert_creation(self):
        self.enable()
        base = row("base")
        self.bridge.load([[base]])
        self.run_fetch()
        self.now += timedelta(minutes=10)
        self.bridge.load([[base, row("pending", at=self.time())]])
        self.run_fetch()

        def approve_while_waiting(db_path, texts, runtime):
            reviews.handle(db_path, "shop-a", "pending", "main", True)
            return dict.fromkeys(range(len(texts)), "non_positive")

        with patch.object(ai, "classify_review_sentiment", side_effect=approve_while_waiting) as classify:
            self.configure_review_ai()
            self.service.process_pending("shop-a")
        classify.assert_called_once()
        self.assertEqual(self.sql("""
            SELECT sentiment, handled_at IS NOT NULL FROM watched_reviews WHERE feed_id='pending'
        """),
                         [("non_positive", 1)])
        self.assertEqual(self.events(), [])

    def seed_pending(self, feed, *, shop="shop-a", item="1001", at=None, queued=None, eligible=None,
                     attempted=None, error=None, handled=None, content="合成文字评价"):
        at = at or self.time()
        with write_connection(self.path) as conn, immediate_transaction(conn):
            conn.execute("""
                INSERT INTO watched_reviews (
                    shop, feed_id, rate_type, item_id, labels_json, media_json, content, sort_at,
                    first_seen_at, last_seen_at, ai_queued_at, notify_eligible_at, ai_attempted_at,
                    ai_error_code, handled_at
                ) VALUES (?, ?, 'main', ?, '[]', '[]', ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, (shop, feed, item, content, at, at, at, queued, eligible, attempted, error, handled))

    def test_reclassify_preflight_errors_do_not_write_or_call_ai(self):
        self.seed_pending("base")
        http = self.start_http()
        path = "/api/reviews/reclassify"
        with patch.object(ai, "classify_review_sentiment") as classify:
            for body in ({}, {"shop": ""}, {"shop": "unknown-shop"}, {"shop": "shop-a", "limit": True},
                         {"shop": "shop-a", "limit": "5"}, {"shop": "shop-a", "limit": 0},
                         {"shop": "shop-a", "limit": 101}, {"shop": "shop-a", "limit": 1.2},
                         {"shop": "shop-a", "force": True}, {"shop": "shop-a", "item_id": None}):
                with self.subTest(body=body):
                    self.assertEqual(http(path, body)[0], 400)
            self.assertEqual(http(path, {"shop": "shop-a"}), (409, {
                "code": "ai_not_configured",
                "error": "尚未配置「评价情感判定」AI 模型，请先到 AI 配置页绑定模型",
            }))
            classify.assert_not_called()
        self.assertEqual(self.sql("SELECT ai_attempted_at, ai_error_code, review_version FROM watched_reviews"),
                         [(None, None, 1)])
        self.assertEqual(self.events(), [])

    def test_reclassify_baseline_and_expired_reviews_are_silent(self):
        self.configure_review_ai()
        self.enable()
        with write_connection(self.path) as conn, immediate_transaction(conn):
            conn.execute("UPDATE review_sync_state SET baseline_at=?, enabled_at=? WHERE shop='shop-a'",
                         (self.time(hours=-4), self.time(hours=-4)))
        expired = self.time(minutes=-90)
        fresh = self.time(minutes=-30)
        self.seed_pending("base", at=self.time(hours=-5), content="基线旧评")
        self.seed_pending("baseline-good", at=self.time(hours=-5), content="基线好评")
        self.seed_pending("expired", at=expired, queued=expired, eligible=expired)
        self.seed_pending("fresh", at=fresh, queued=fresh, eligible=fresh)
        self.seed_pending("silent", at=fresh, queued=fresh, eligible=fresh)
        with write_connection(self.path) as conn, immediate_transaction(conn):
            reviews._record_alert(conn, "shop-a", "silent", "main", "old", "non_positive", fresh, "baseline")
        sent = self.service.on_run_complete = Mock()
        http = self.start_http()

        def classify(_db, texts, _runtime):
            # An unrelated write can complete while the model call is in progress.
            with write_connection(self.path) as conn, immediate_transaction(conn):
                conn.execute("UPDATE watched_items SET enabled=enabled WHERE shop='shop-b'")
            return {i: "positive" if text == "基线好评" else "non_positive" for i, text in enumerate(texts)}

        with (collection_lock(self.path), patch.object(ai, "classify_review_sentiment", side_effect=classify),
              patch.object(reviews, "try_acquire_collection_lock", side_effect=AssertionError("unexpected collection")),
              patch.object(review_bridge, "open_transport", side_effect=AssertionError("unexpected bridge"))):
            status, result = http("/api/reviews/reclassify", {"shop": "shop-a"})
        self.assertEqual(status, 200)
        self.assertEqual(result, {
            "ok": True, "shop": "shop-a", "scanned": 5, "classified": 5, "positive": 1, "non_positive": 4,
            "still_pending": 0, "remaining_pending": 0, "notified": 1,
            "message": "AI 补识别完成：处理 5 条（非正面 4 条，纯好评 1 条）",
        })
        self.assertEqual(self.sql("SELECT feed_id, silent_reason FROM review_alert_events ORDER BY feed_id"),
                         [("fresh", None), ("silent", "baseline")])
        self.assertEqual(self.sql("SELECT feed_id,sentiment,alert_reason,review_version FROM watched_reviews ORDER BY feed_id"), [
            ("base", "non_positive", "non_positive", 2), ("baseline-good", "positive", None, 2),
            ("expired", "non_positive", "non_positive", 2), ("fresh", "non_positive", "non_positive", 2),
            ("silent", "non_positive", "non_positive", 2),
        ])
        sent.assert_called_once()
        self.assertEqual(self.bridge.opens, [])
        self.assertEqual(self.sql("SELECT COUNT(*) FROM sync_runs"), [(0,)])
        status, empty = http("/api/reviews/reclassify", {"shop": "shop-a", "item_id": ""})
        self.assertEqual(status, 200)
        self.assertEqual(empty, {
            "ok": True, "shop": "shop-a", "scanned": 0, "classified": 0, "positive": 0, "non_positive": 0,
            "still_pending": 0, "remaining_pending": 0, "notified": 0,
            "message": "当前没有需要 AI 补识别的待识别评价",
        })

    def test_reclassify_retries_failed_rows_with_item_scope_and_latest_limit(self):
        self.configure_review_ai()
        self.seed_pending("newest", attempted=self.time(minutes=-1), error="ai_request_failed")
        self.seed_pending("middle", at=self.time(minutes=-2))
        self.seed_pending("old", at=self.time(minutes=-3))
        self.seed_pending("other-item", item="1002")
        self.seed_pending("other-shop", shop="shop-b")
        self.seed_pending("disabled-item", item="1004")
        self.seed_pending("handled", handled=self.time())
        self.seed_pending("blank", content=" \t\r\n　")
        http = self.start_http()
        with patch.object(ai, "classify_review_sentiment", return_value={0: "positive"}) as classify:
            status, result = http("/api/reviews/reclassify", {"shop": "shop-a", "item_id": "1001", "limit": 2})
        classify.assert_called_once()
        self.assertEqual(status, 200)
        self.assertEqual([result[k] for k in ("scanned", "classified", "still_pending", "remaining_pending", "notified")],
                         [2, 1, 1, 2, 0])
        self.assertIn("另有 1 条识别失败留在待识别", result["message"])
        self.assertEqual(self.sql("SELECT feed_id,sentiment,ai_error_code FROM watched_reviews WHERE ai_attempted_at IS NOT NULL ORDER BY feed_id"),
                         [("middle", "pending", "invalid_model_output"), ("newest", "positive", None)])

    def test_reclassify_same_shop_busy_and_other_shop_independent(self):
        self.configure_review_ai()
        self.seed_pending("a", content="一号店")
        self.seed_pending("b", shop="shop-b", content="二号店")
        http = self.start_http()
        other_http = self.start_http(reviews.ReviewService(self.path, clock=lambda: self.now))
        entered, release = threading.Event(), threading.Event()

        def classify(_db, texts, _runtime):
            if texts == ["一号店"]:
                entered.set()
                if not release.wait(2):
                    raise TimeoutError("test did not release classifier")
            return {0: "positive"}

        path = "/api/reviews/reclassify"
        with patch.object(ai, "classify_review_sentiment", side_effect=classify), ThreadPoolExecutor() as pool:
            pending = pool.submit(http, path, {"shop": "shop-a"})
            try:
                self.assertTrue(entered.wait(2))
                self.assertEqual(other_http(path, {"shop": "shop-a"}), (409, {
                    "code": "reclassify_busy", "error": "AI 补识别正在进行中，请稍候",
                }))
                self.assertEqual(other_http(path, {"shop": "shop-b"})[1]["classified"], 1)
            finally:
                release.set()
            self.assertEqual(pending.result()[1]["classified"], 1)

    def test_reclassify_uses_default_limit_and_existing_batch_size(self):
        self.configure_review_ai()
        for index in range(51):
            self.seed_pending(f"review-{index:02}")
        http = self.start_http()
        with patch.object(ai, "classify_review_sentiment",
                          side_effect=lambda _db, texts, _runtime: dict.fromkeys(range(len(texts)), "positive")) as classify:
            status, result = http("/api/reviews/reclassify", {"shop": "shop-a"})
        self.assertEqual(status, 200)
        self.assertEqual((result["scanned"], result["classified"], result["remaining_pending"]), (50, 50, 1))
        self.assertEqual([len(call.args[1]) for call in classify.call_args_list], [16, 16, 16, 2])
        self.assertEqual(self.sql("SELECT feed_id FROM watched_reviews WHERE sentiment='pending'"), [("review-00",)])

    def test_reclassify_model_config_change_preserves_prior_failure(self):
        self.configure_review_ai()
        attempt = self.time(minutes=-30)
        self.seed_pending("failed", attempted=attempt, error="ai_request_failed")
        http = self.start_http()
        with patch.object(ai, "classify_review_sentiment", side_effect=ai.ReviewSentimentConfigChanged):
            status, result = http("/api/reviews/reclassify", {"shop": "shop-a"})
        self.assertEqual(status, 200)
        self.assertEqual((result["classified"], result["still_pending"], result["notified"]), (0, 1, 0))
        self.assertEqual(self.sql("SELECT ai_attempted_at,ai_error_code FROM watched_reviews"),
                         [(attempt, "ai_request_failed")])

    def test_disabled_preview_is_silent_and_enable_starts_new_baseline(self):
        self.bridge.load([[with_image(row("preview"))]])
        preview_run, before = self.run_fetch()
        self.assertFalse(before["enabled"])
        self.assertEqual(self.events(), [("preview", "main", "monitoring_disabled", preview_run)])
        self.assertIsNone(self.enable()["baseline_at"])
        self.bridge.load([[with_image(row("preview")), with_image(row("enabled-base"))]])
        run_id, _ = self.run_fetch()
        self.assertEqual(self.events(), [
            ("enabled-base", "main", "baseline", run_id), ("preview", "main", "monitoring_disabled", preview_run),
        ])

    def test_same_operator_other_shop_and_mid_batch_drift_abort(self):
        self.enable()
        self.enable("shop-b")
        self.bridge.load([bulk("anchor")], total=80)
        self.run_fetch()
        self.assertEqual(self.run_fetch("shop-b")[1]["last_error"], "identity_unverified")
        self.assertEqual(self.bridge.calls, [1])
        initial_anchors = self.anchors()
        good = self.bridge.evidence
        first = reviews.PageReply(envelope(1, [row("candidate"), *bulk("new", 19)], 70), good, good,
                                 {("candidate", "main"): reviews.ReviewFacts("negative")})
        for drift in (
            reviews.Identity("tenant-b", "chrome-a", "shared-operator"),
            reviews.Identity("tenant-a", "chrome-b", "shared-operator"),
            reviews.Identity("tenant-a", "chrome-a", "another-operator"),
            reviews.Identity("tenant-a", "", "shared-operator"),
        ):
            with self.subTest(drift=drift):
                self.bridge.calls.clear()
                self.bridge.pages = [reviews.PageReply(first.payload, good, drift, first.facts)]
                self.assertEqual(self.run_fetch()[1]["last_error"], "identity_unverified")
                self.assertEqual(self.bridge.calls, [1])
                self.assertEqual(self.anchors(), initial_anchors)
                self.assertEqual(self.sql("SELECT * FROM watched_reviews"), [])
                self.assertEqual(self.events(), [])

        other = MockTransport("tenant-b", "chrome-b")
        other.load([[row("second-shop")]])
        service = reviews.ReviewService(self.path, transport_factory=other.open)
        self.assertEqual(self.run_fetch("shop-b", service)[1]["status"], "ok")
        self.assertEqual(self.sql("SELECT shop,feed_id FROM watched_reviews"), [("shop-b", "second-shop")])

    def test_store_binding_and_final_identity_are_rechecked_before_commit(self):
        self.bridge.load([[row("candidate")]])
        self.bridge.identity_reads = [self.bridge.evidence, reviews.Identity("tenant-b", "chrome-a", "shared-operator")]
        self.assertEqual(self.run_fetch()[1]["last_error"], "identity_unverified")

        def change_binding(page):
            # A second DB connection can write while the request is outstanding,
            # so this also detects an accidental open SQLite write transaction.
            with write_connection(self.path) as conn:
                conn.execute("UPDATE review_shop_bindings SET instance_id='another' WHERE shop='shop-a'")

        self.bridge.before_page = change_binding
        self.assertEqual(self.run_fetch()[1]["last_error"], "binding_changed")
        self.assertEqual(self.sql("SELECT * FROM watched_reviews"), [])
        self.assertEqual(self.events(), [])

    def test_toggle_during_request_cannot_commit_into_new_enabled_generation(self):
        ready, release = threading.Event(), threading.Event()

        def wait_on_page(_page):
            ready.set()
            if not release.wait(3):
                raise RuntimeError("test did not release mock request")

        self.bridge.before_page = wait_on_page
        self.bridge.load([[row("candidate")]])
        self.service.start("shop-a")
        try:
            self.assertTrue(ready.wait(2))
            self.enable()
        finally:
            release.set()
        self.wait_idle()
        self.assertEqual(reviews.get_config(self.path, "shop-a")["last_error"], "config_changed")
        self.assertEqual(self.sql("SELECT * FROM watched_reviews"), [])
        self.assertEqual(self.events(), [])

    def test_stale_run_cannot_write_pause_or_clear_fallback_after_config_toggle(self):
        self.enable()
        with write_connection(self.path) as conn, immediate_transaction(conn):
            conn.execute("UPDATE review_sync_state SET fallback_reason='login' WHERE shop='shop-a'")
        ready, release = threading.Event(), threading.Event()

        def fail_after_toggle(_page):
            ready.set()
            release.wait(3)
            raise reviews.ReviewFailure("login")

        self.bridge.before_page = fail_after_toggle
        self.bridge.load([[row("candidate")]])
        self.service.start("shop-a")
        try:
            self.assertTrue(ready.wait(2))
            reviews.set_config(self.path, "shop-a", False)
            reviews.set_config(self.path, "shop-a", True)
        finally:
            release.set()
        self.wait_idle()
        state = reviews.get_config(self.path, "shop-a")
        # 旧代次的 run 只收尾自己的 run 行：不写当前配置的暂停，不清当前回退字段，也不发通知。
        self.assertEqual(state["last_error"], "login")
        self.assertIsNone(state["paused_reason"])
        self.assertEqual(self.sql("SELECT fallback_reason FROM review_sync_state WHERE shop='shop-a'")[0][0],
                         "login")
        self.error_hook.assert_not_called()

    def test_login_and_risk_pause_no_auto_retry_then_manual_recovery(self):
        self.enable()
        good = self.bridge.evidence
        fired = threading.Event()
        self.error_hook.side_effect = lambda *args: fired.set()
        self.bridge.pages = [reviews.PageReply({"ret": ["FAIL_SYS_SESSION_EXPIRED::synthetic"]}, good, good)]
        login_run, paused = self.run_fetch()
        self.assertTrue(fired.wait(2))
        self.assertEqual(paused["status"], "paused")
        self.assertEqual(paused["paused_reason"], "login")
        self.error_hook.assert_called_once_with(self.path, "shop-a", login_run, "login")
        self.assertEqual(self.bridge.calls, [1])

        later = (self.now + timedelta(hours=2)).replace(minute=25)
        self.service.scheduler_tick(later)
        self.wait_idle()
        # 旧版 login 暂停（千牛登录失效）在本店有关注商品时，定时仍按官网条件重试一次。
        self.assertEqual(self.bridge.calls, [1, 1])
        self.run_fetch()
        self.assertEqual(self.bridge.calls, [1, 1, 1])
        self.error_hook.assert_called_once()
        self.assertEqual(self.sql("SELECT * FROM watched_reviews"), [])
        self.assertEqual(reviews.get_config(self.path, "shop-a")["paused_reason"], "login")

        self.bridge.load([[row("verified")]])
        _, recovered = self.run_fetch()
        self.assertEqual(recovered["status"], "ok")
        self.assertIsNone(recovered["paused_reason"])
        self.assertEqual(self.bridge.calls, [1])

        self.bridge.calls.clear()
        fired.clear()
        self.bridge.pages = [
            reviews.PageReply({"ret": ["FAIL_SYS_USER_VALIDATE::synthetic"]}, good, good),
        ]
        risk_run, paused = self.run_fetch()
        self.assertTrue(fired.wait(2))
        self.assertEqual(paused["paused_reason"], "risk")
        self.assertEqual(self.bridge.calls, [1])
        self.assertEqual(self.sql("SELECT feed_id FROM watched_reviews"), [("verified",)])
        self.assertEqual(self.events(), [])
        self.assertEqual(self.error_hook.call_count, 2)
        self.error_hook.assert_called_with(self.path, "shop-a", risk_run, "risk")

    def test_disabled_pause_does_not_notify_and_hook_routes_only_sync_failure(self):
        good = self.bridge.evidence
        self.bridge.pages = [reviews.PageReply({"ret": ["FAIL_SYS_SESSION_EXPIRED"]}, good, good)]
        _, result = self.run_fetch()
        self.assertEqual(result["paused_reason"], "login")
        self.error_hook.assert_not_called()
        with patch.object(server.notify, "dispatch_notification") as dispatch, patch.object(
            server.notify, "notify_hourly_sync_result",
        ) as hourly:
            server._notify_review_sync_failure(self.path, "secret-shop", "run-id", "login")
        dispatch.assert_called_once()
        self.assertEqual(dispatch.call_args.kwargs["event"], "sync_failure")
        self.assertEqual(dispatch.call_args.kwargs["scene"], "sync_failure")
        self.assertNotIn("secret-shop", str(dispatch.call_args.args[1:]))
        hourly.assert_not_called()

    def test_handle_idempotent_and_refresh_preserves_sort_and_handled(self):
        self.bridge.load([[row("feed")]])
        self.run_fetch()
        before = self.sql("SELECT sort_at FROM watched_reviews")[0][0]
        first = reviews.handle(self.path, "shop-a", "feed", "main", True)
        second = reviews.handle(self.path, "shop-a", "feed", "main", True)
        self.assertEqual(first, second)
        self.now += timedelta(hours=1)
        self.bridge.load([[row("feed", at=self.time(minutes=-30))]])
        self.run_fetch()
        self.assertEqual(self.sql("SELECT sort_at,handled_at FROM watched_reviews"), [(before, first["handled_at"])])
        self.assertEqual(self.sql("SELECT occurred_at FROM watched_reviews"), [(self.time(minutes=-30),)])
        self.assertIsNone(reviews.handle(self.path, "shop-a", "feed", "main", False)["handled_at"])
        self.assertIsNone(reviews.handle(self.path, "shop-a", "feed", "main", False)["handled_at"])

    def test_http_lists_counts_types_defaults_cursors_and_mutations(self):
        http = self.start_http()
        self.assertEqual(http("/api/reviews/config?shop=shop-a")[1]["enabled"], False)
        self.assertEqual(http("/api/reviews/config", {"shop": "shop-a", "enabled": True})[1]["enabled"], True)
        self.assertEqual(self.bridge.opens, [])
        no_media_append = append("append")
        main_with_image = row("third")
        main_with_image["rateContent"]["mainRate"]["mediaList"] = [{"thumbnail": "https://example.invalid/image"}]
        self.bridge.load([[row("first", append=no_media_append), row("second", "1002"),
                           row("hidden", "1004"), main_with_image]])
        waiting, release = threading.Event(), threading.Event()

        def wait_on_page(_page):
            waiting.set()
            if not release.wait(3):
                raise RuntimeError("mock request was not released")

        self.bridge.before_page = wait_on_page
        try:
            status, started = http("/api/reviews/fetch", {"shop": "shop-a"})
            self.assertEqual(status, 202)
            self.assertEqual(set(started), {"accepted", "shop", "run_id"})
            self.assertTrue(waiting.wait(2))
            running = http("/api/reviews?shop=shop-a")[1]["sync"]
            self.assertTrue(running["running"])
            self.assertEqual(running["last_run_id"], started["run_id"])
            self.assertEqual(http("/api/reviews/fetch", {"shop": "shop-b"})[0], 409)
        finally:
            release.set()
        self.wait_idle()
        self.bridge.before_page = None

        status, first = http("/api/reviews?shop=shop-a&limit=1")
        self.assertEqual(status, 200)
        self.assertEqual(first["sync"]["status"], "ok")
        self.assertEqual(first["sync"]["coverage"], "complete")
        self.assertEqual(first["sync"]["last_run_id"], started["run_id"])
        self.assertEqual(first["counts"]["unhandled_actionable"], 4)
        self.assertEqual(first["counts"]["unhandled_pending"], 4)
        self.assertEqual(first["counts"]["unhandled_media"], 1)
        self.assertEqual(first["counts"]["unhandled_non_positive"], 0)
        self.assertEqual(first["counts"]["by_item"]["1001"]["unhandled_actionable"], 3)
        ids, page = [], first
        while True:
            ids.extend(item["feed_id"] for item in page["items"])
            if not page["next_cursor"]:
                break
            params = urlencode({"shop": "shop-a", "limit": 1, "cursor": page["next_cursor"]})
            status, page = http("/api/reviews?" + params)
            self.assertEqual(status, 200)
        self.assertEqual(ids, ["third", "second", "first", "append"])
        self.assertEqual(http("/api/reviews?shop=shop-a&item_id=1001&cursor=" + first["next_cursor"])[0], 400)

        status, media = http("/api/reviews?shop=shop-a&filter=media_append")
        self.assertEqual(status, 200)
        self.assertEqual([item["feed_id"] for item in media["items"]], ["third", "append"])
        self.assertEqual(media["items"][0]["buyer_masked"], "a***b")
        self.assertEqual(media["counts"], first["counts"])
        other = http("/api/reviews?shop=shop-b&filter=all")[1]
        self.assertEqual(other["items"], [])
        self.assertEqual(other["counts"]["by_item"]["1001"]["unhandled_actionable"], 0)

        body = {"shop": "shop-a", "feed_id": "second", "rate_type": "main", "handled": True}
        status, handled = http("/api/reviews/handle", body)
        self.assertEqual(status, 200)
        self.assertTrue(handled["handled"])
        self.assertEqual(http("/api/reviews/handle", body), (200, handled))
        filtered = http("/api/reviews?shop=shop-a&item_id=1002&filter=all&handled=all")[1]
        self.assertEqual([item["feed_id"] for item in filtered["items"]], ["second"])
        self.assertTrue(filtered["items"][0]["handled"])
        self.assertEqual(filtered["counts"]["unhandled_actionable"], 3)
        self.assertEqual(filtered["counts"]["by_item"]["1002"]["unhandled_actionable"], 0)
        self.assertEqual(http("/api/reviews/handle", {**body, "shop": "shop-b"})[0], 404)
        self.assertEqual(http("/api/reviews/config", {"shop": "shop-a", "enabled": False})[1]["enabled"], False)

    def test_handle_all_only_approves_displayed_unchanged_keys(self):
        http = self.start_http()
        first = with_image(row("visible"))
        changed = row("changed")
        wrong_item = row("wrong-item", "1002")
        self.bridge.load([[first, changed, wrong_item]])
        self.run_fetch()
        snapshot = http("/api/reviews?shop=shop-a")[1]["items"]
        keys = [{k: entry[k] for k in ("feed_id", "rate_type", "review_version")} for entry in snapshot]
        changed["rateContent"]["mainRate"]["content"] = "确认弹窗打开后内容有变"
        self.now += timedelta(minutes=1)
        self.bridge.load([[row("new"), first, changed, wrong_item]])
        self.run_fetch()

        payload = {"shop": "shop-a", "item_id": "1001", "filter": "actionable", "keys": keys}
        status, result = http("/api/reviews/handle_all", payload)
        self.assertEqual(status, 200)
        self.assertEqual((result["requested"], result["updated"], result["already_handled"]), (3, 1, 0))
        self.assertEqual({item["feed_id"]: item["code"] for item in result["skipped"]},
                         {"changed": "version_changed", "wrong-item": "out_of_scope"})
        self.assertEqual(result["counts"]["unhandled_actionable"], 3)
        self.assertEqual(self.sql("SELECT feed_id FROM watched_reviews WHERE handled_at IS NULL ORDER BY feed_id"),
                         [("changed",), ("new",), ("wrong-item",)])
        status, repeated = http("/api/reviews/handle_all", payload)
        self.assertEqual((status, repeated["updated"], repeated["already_handled"]), (200, 0, 1))
        for invalid in ({**payload, "keys": []}, {**payload, "keys": [keys[0], keys[0]]},
                        {**payload, "keys": [{**keys[0], "review_version": True}]},
                        {**payload, "up_to_sort_at": self.time()}):
            self.assertEqual(http("/api/reviews/handle_all", invalid)[0], 400)

    def test_http_invalid_queries_and_bodies(self):
        http = self.start_http()
        for query in ("", "shop=", "shop=shop-a&shop=shop-b", "shop=shop-a&filter=bad", "shop=shop-a&handled=no",
                      "shop=shop-a&limit=0", "shop=shop-a&limit=101", "shop=shop-a&limit=1.5", "shop=shop-a&item_id=",
                      "shop=shop-a&bad=1", "shop=shop-a&cursor=%21", "shop=shop-a&cursor=ab", "shop=%FF"):
            with self.subTest(query=query):
                self.assertEqual(http("/api/reviews?" + query)[0], 400)
        self.assertEqual(http("/api/reviews/config?shop=shop-a&enabled=true")[0], 400)
        for path, body in (
            ("/api/reviews/fetch", {}), ("/api/reviews/fetch", []), ("/api/reviews/fetch", {"shop": 1}),
            ("/api/reviews/fetch", {"shop": "shop-a", "other": False}),
            ("/api/reviews/fetch", {"shop": "shop-a\n"}),
            ("/api/reviews/config", {"shop": "shop-a", "enabled": 1}),
            ("/api/reviews/config", {"shop": "shop-a", "enabled": "true"}),
            ("/api/reviews/handle", {"shop": "shop-a", "feed_id": "", "rate_type": "main", "handled": True}),
            ("/api/reviews/handle", {"shop": "shop-a", "feed_id": "x", "rate_type": [], "handled": True}),
            ("/api/reviews/handle", {"shop": "shop-a", "feed_id": "x", "rate_type": "main", "handled": 0}),
        ):
            with self.subTest(path=path, body=body):
                self.assertEqual(http(path, body)[0], 400)
        self.assertEqual(http("/api/reviews/fetch", raw=b"{broken")[0], 400)
        self.assertEqual(self.bridge.opens, [])

    def test_http_true_cross_process_collection_busy(self):
        http = self.start_http()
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
                status, result = http("/api/reviews/fetch", {"shop": "shop-a"})
                self.assertEqual(status, 409)
                self.assertEqual(result["code"], "collection_busy")
                self.assertEqual(self.sql("SELECT * FROM sync_runs"), [])
            finally:
                child.stdin.close()
                self.assertEqual(child.wait(timeout=3), 0)
        self.assertEqual(self.bridge.opens, [])

    def test_interval_api_preserves_monitor_baselines_and_shop_isolation(self):
        http = self.start_http()
        url = "/api/reviews/config"
        self.assertEqual(http(url + "?shop=shop-a")[1]["interval_minutes"], 60)
        self.enable()
        with write_connection(self.path) as conn:
            conn.execute("UPDATE review_sync_state SET baseline_at='base', taobao_baseline_at='tb', taobao_cursor=3")
        before = self.sql("SELECT enabled_at, config_generation FROM review_sync_state")
        for bad in [True, None, 4, 1441, 12.5, "15"]:
            self.assertEqual(http(url, {"shop": "shop-a", "interval_minutes": bad})[0], 400)
        for n in (5, 1440, 37):
            status, data = http(url, {"shop": "shop-a", "interval_minutes": n})
            self.assertEqual((status, data["enabled"], data["interval_minutes"]), (200, True, n))
            self.assertIsInstance(data["scheduler_enabled"], bool)
        self.assertEqual(self.sql("SELECT enabled_at, config_generation FROM review_sync_state"), before)
        self.assertEqual(self.sql("SELECT baseline_at, taobao_baseline_at, taobao_cursor FROM review_sync_state"),
                         [("base", "tb", 3)])
        self.assertEqual(reviews.get_config(self.path, "shop-b")["interval_minutes"], 60)
        self.assertEqual(reviews.set_config(self.path, "shop-a", False)["interval_minutes"], 37)
        self.assertFalse(reviews.set_interval(self.path, "shop-a", 13)["enabled"])
        self.assertEqual(self.sql("SELECT * FROM sync_runs"), [])

    def test_interval_queue_busy_disable_and_manual_cooldown(self):
        enabled = self.enable()
        self.enable("shop-b")
        for shop in ("shop-a", "shop-b"):
            reviews.set_interval(self.path, shop, 7)
        start = datetime.fromisoformat(enabled["enabled_at"])
        now = start + timedelta(minutes=7, seconds=1)
        def busy(*args, **kwargs):
            raise reviews.CollectionBusy()
        self.service.scheduler_tick(start + timedelta(minutes=6), submit=busy)
        self.assertEqual(self.service._pending_shops, {})
        for minute in [0, 1, 15, 16]:
            self.service.scheduler_tick(now + timedelta(minutes=minute), submit=busy)
            self.assertEqual(list(self.service._pending_shops), ["shop-a", "shop-b"])
        pending = []
        now += timedelta(minutes=17)
        self.service.scheduler_tick(now, submit=lambda shop, slot: pending.append((shop, slot)))
        self.assertEqual(len(pending), 2)
        self.assertEqual(self.service._pending_shops, {})
        self.now = now
        reviews.set_config(self.path, "shop-b", False)
        self.assertIsNone(self.service._accept("shop-b", "disabled", pending[1][1]))
        reviews.set_interval(self.path, "shop-a", 120)
        self.assertIsNone(self.service._accept("shop-a", "interval-changed", pending[0][1]))
        reviews.set_interval(self.path, "shop-a", 7)
        self.bridge.load([[]])
        self.run_fetch()
        self.assertIsNone(self.service._accept("shop-a", "no-duplicate", pending[0][1]))
        pending.clear()
        for minute in [0, 1, 6]:
            self.service.scheduler_tick(now + timedelta(minutes=minute), submit=lambda shop, slot: pending.append(slot))
        self.assertEqual(pending, [])
        self.now = now + timedelta(minutes=7)
        self.service.scheduler_tick(self.now)
        self.wait_idle()
        self.service.scheduler_tick(self.now + timedelta(seconds=20))
        self.assertEqual(self.sql("SELECT COUNT(*) FROM sync_runs"), [(2,)])

    def test_interval_upgrade_keeps_legacy_settings(self):
        self.enable()
        with write_connection(self.path) as conn:
            conn.execute("ALTER TABLE review_sync_state DROP COLUMN interval_minutes")
            schema.ensure_miao_schema(conn)
            schema.ensure_miao_schema(conn)
        self.assertEqual(self.sql("SELECT shop, enabled, interval_minutes FROM review_sync_state"),
                         [("shop-a", 1, 60)])

    def test_scheduler_opt_in_offset_slot_recovery_and_other_shop_due(self):
        with patch.object(reviews.sys, "platform", "linux"):
            self.assertFalse(reviews.review_scheduler_enabled({}))
            self.assertFalse(reviews.review_scheduler_enabled({"MIAO_ENABLE_HOURLY_SCHEDULER": "1"}))
            self.assertFalse(reviews.review_scheduler_enabled({
                "MIAO_ENABLE_REVIEW_SCHEDULER": "1", "MIAO_ENABLE_HOURLY_SCHEDULER": "0",
            }))
            self.assertTrue(reviews.review_scheduler_enabled({"MIAO_ENABLE_REVIEW_SCHEDULER": "yes"}))
            self.assertTrue(reviews.review_scheduler_enabled({
                "MIAO_ENABLE_REVIEW_SCHEDULER": "1", "MIAO_ENABLE_HOURLY_SCHEDULER": "1",
            }))
            with patch.dict("os.environ", {"MIAO_ENABLE_REVIEW_SCHEDULER": "0"}), patch.object(
                reviews.threading, "Thread",
            ) as thread:
                reviews.start_review_scheduler(self.service, threading.Event())
                thread.assert_not_called()

        self.enable()
        self.bridge.load([[]])
        slot_time = self.now.replace(minute=25)
        self.service.scheduler_tick(slot_time.replace(minute=5))
        self.assertEqual(self.bridge.calls, [])
        with collection_lock(self.path):
            self.service.scheduler_tick(slot_time)
        self.assertEqual(self.sql("SELECT * FROM sync_runs"), [])
        self.service.scheduler_tick(slot_time)
        self.wait_idle()
        self.assertEqual(self.bridge.calls, [1])
        self.assertEqual(self.sql("SELECT trigger,status FROM sync_runs"), [("schedule", "ok")])

        with write_connection(self.path) as conn:
            conn.execute("UPDATE sync_runs SET status='running',finished_at=NULL,summary=''")
        http = self.start_http()
        state = http("/api/reviews/config?shop=shop-a")[1]
        self.assertEqual(state["status"], "error")
        self.assertEqual(state["last_error"], "interrupted")
        with write_connection(self.path) as conn:
            conn.execute("UPDATE sync_runs SET status='running',finished_at=NULL,summary=''")
        self.assertEqual(http("/api/reviews?shop=shop-a")[1]["sync"]["last_error"], "interrupted")
        second_instance = reviews.ReviewService(self.path, transport_factory=self.bridge.open, clock=lambda: self.now)
        second_instance.scheduler_tick(slot_time)
        self.assertEqual(self.bridge.calls, [1])

        self.enable("shop-b")
        other = MockTransport("tenant-b", "chrome-b")
        other.load([[]])
        second_instance.transport_factory = other.open
        second_instance.scheduler_tick(slot_time)
        self.wait_idle()
        self.assertEqual(other.calls, [1])
        self.assertEqual(self.sql("SELECT status FROM sync_runs ORDER BY status"), [("error",), ("ok",)])

    def test_macos_blocks_review_scheduler_with_both_switches_on_but_allows_manual_http(self):
        env = {"MIAO_ENABLE_REVIEW_SCHEDULER": "1", "MIAO_ENABLE_HOURLY_SCHEDULER": "1"}
        self.enable()
        self.bridge.load([[]])
        with patch.object(reviews.sys, "platform", "darwin"), patch.dict("os.environ", env):
            self.assertFalse(reviews.review_scheduler_enabled())
            with patch.object(reviews.threading, "Thread") as thread:
                reviews.start_review_scheduler(self.service, threading.Event())
                thread.assert_not_called()
            http = self.start_http()
            status, payload = http("/api/reviews/fetch", {"shop": "shop-a"})
            self.assertEqual(status, 202)
            self.assertTrue(payload["accepted"])
            self.wait_idle()
        self.assertEqual(self.bridge.calls, [1])
        self.assertEqual(self.sql("SELECT trigger,status FROM sync_runs"), [("manual", "ok")])


    # ---- v1.0.40：绑定态、同步 409 预检、一键检测与绑定 ----

    def single_shop_db(self, *, keep_shop="shop-a"):
        """单店库：一键绑定走 UID 单店模式，要求没有其他店铺配置（keep_shop=None 则清掉全部）。"""
        with write_connection(self.path) as conn, immediate_transaction(conn):
            conn.execute("DELETE FROM review_shop_bindings")
            if keep_shop is None:
                conn.execute("DELETE FROM watched_items")
            else:
                conn.execute("DELETE FROM watched_items WHERE shop<>?", (keep_shop,))
        return self.path

    def probe_facts(self, **overrides):
        facts = {"version": "0.10.1", "instance": "inst-1", "uid": "2200000000005579",
                 "nick": "shop-a", "logged_in": True}
        facts.update(overrides)
        return facts

    def binding_rows(self):
        return self.sql("SELECT shop, tenant_id, instance_id, uid FROM review_shop_bindings ORDER BY shop")

    def test_config_and_list_expose_masked_binding_state(self):
        http = self.start_http()
        config = http("/api/reviews/config?shop=shop-a")[1]
        self.assertTrue(config["bound"])
        self.assertEqual(config["binding"]["shop"], "shop-a")
        self.assertIsNotNone(config["binding"]["bound_at"])
        self.assertEqual(http("/api/reviews?shop=shop-a")[1]["sync"]["binding"], config["binding"])
        # 未绑定店铺：bound=false、binding=null，两边一致
        for path in ("/api/reviews/config?shop=unbound", "/api/reviews?shop=unbound"):
            sync = http(path)[1]["sync"] if "/api/reviews?" in path else http(path)[1]
            self.assertFalse(sync["bound"])
            self.assertIsNone(sync["binding"])
        # UID 单店绑定：只暴露脱敏编号，完整 uid 不出现在任何响应里
        self.single_shop_db()
        reviews.bind_shop(self.path, shop="shop-a", uid="2200000000005579", single_shop=True, instance_id="inst-1")
        for path in ("/api/reviews/config?shop=shop-a", "/api/reviews?shop=shop-a"):
            status, payload = http(path)
            self.assertEqual(status, 200)
            sync = payload["sync"] if "sync" in payload else payload
            self.assertTrue(sync["bound"])
            self.assertEqual(sync["binding"]["uid_masked"], "22…5579")
            self.assertNotIn("2200000000005579", json.dumps(payload))

    def test_mask_uid_shapes_never_reveal_the_full_uid(self):
        self.assertEqual(reviews._mask_uid("2200000000005579"), "22…5579")
        self.assertEqual(reviews._mask_uid("1234567"), "12…4567")
        self.assertEqual(reviews._mask_uid("abc"), "…bc")
        self.assertEqual(reviews._mask_uid("ab"), "…")
        self.assertEqual(reviews._mask_uid(""), "")
        for raw in ("2200000000005579", "1234567", "abc"):
            self.assertNotEqual(reviews._mask_uid(raw), raw)

    def test_fetch_without_binding_returns_sync_409_before_any_run(self):
        http = self.start_http()
        status, payload = http("/api/reviews/fetch", {"shop": "unbound"})
        self.assertEqual(status, 409)
        self.assertEqual(payload, {"error": "当前店铺尚未绑定千牛账号，请先完成绑定",
                                   "code": "binding_required", "shop": "unbound", "taobao_available": False})
        self.assertEqual(self.sql("SELECT * FROM sync_runs"), [])
        self.assertEqual(self.bridge.opens, [])
        # 绑定校验在采集锁之前：锁被占着也应先报 binding_required
        with patch("miao.reviews.try_acquire_collection_lock", return_value=None):
            self.assertEqual(http("/api/reviews/fetch", {"shop": "unbound"})[1]["code"], "binding_required")

    def test_bind_probe_reports_match_and_each_failure_code(self):
        http = self.start_http()
        with patch("miao.review_bridge.probe_bridge", return_value=self.probe_facts()) as probe:
            status, payload = http("/api/reviews/bind/probe", {"shop": "shop-a"})
        self.assertEqual(status, 200)
        self.assertEqual(payload, {
            "ok": True, "shop": "shop-a", "matched": True, "bridge_version": "0.10.1",
            "detected_shop": "shop-a", "detected_account": "shop-a", "uid_masked": "22…5579", "code": None,
            "message": "已检测到取数桥 0.10.1，当前登录店铺「shop-a」与目标一致，可确认绑定。",
        })
        self.assertNotIn("2200000000005579", json.dumps(payload))
        probe.assert_called_once()

        cases = [
            (review_bridge.BridgeProbeError("bridge_unavailable"), "bridge_unavailable", "未检测到取数桥连接"),
            (review_bridge.BridgeProbeError("bridge_busy"), "bridge_busy", "占用"),
            (review_bridge.BridgeProbeError("bridge_upgrade_required", "0.10.0"), "bridge_upgrade_required",
             "当前版本 0.10.0，需要 >= 0.10.1"),
            (review_bridge.BridgeProbeError("probe_failed"), "probe_failed", "探测失败"),
        ]
        for error, code, message in cases:
            with self.subTest(code=code), patch("miao.review_bridge.probe_bridge", side_effect=error):
                status, payload = http("/api/reviews/bind/probe", {"shop": "shop-a"})
                self.assertEqual(status, 200)
                self.assertFalse(payload["ok"])
                self.assertFalse(payload["matched"])
                self.assertEqual(payload["code"], code)
                self.assertIn(message, payload["message"])
                self.assertIsNone(payload["uid_masked"])
        with patch("miao.review_bridge.probe_bridge", side_effect=review_bridge.BridgeProbeError(
                "bridge_upgrade_required", "0.10.0")):
            self.assertEqual(http("/api/reviews/bind/probe", {"shop": "shop-a"})[1]["bridge_version"], "0.10.0")

        with patch("miao.review_bridge.probe_bridge",
                   return_value=self.probe_facts(logged_in=False, uid="", nick="")):
            payload = http("/api/reviews/bind/probe", {"shop": "shop-a"})[1]
        self.assertEqual((payload["code"], payload["matched"]), ("not_logged_in", False))
        self.assertIn("请先在浏览器登录千牛", payload["message"])
        with patch("miao.review_bridge.probe_bridge", return_value=self.probe_facts(nick="别的旗舰店")):
            payload = http("/api/reviews/bind/probe", {"shop": "shop-a"})[1]
        self.assertEqual(payload["code"], "shop_mismatch")
        self.assertEqual(payload["detected_shop"], "别的旗舰店")
        self.assertIn("当前浏览器登录的是「别的旗舰店」，与目标店铺「shop-a」不一致", payload["message"])
        # 探测不写库
        self.assertEqual(self.binding_rows(), [("shop-a", "tenant-a", "chrome-a", None),
                                               ("shop-b", "tenant-b", "chrome-b", None)])

    def test_qianniu_sub_account_matches_its_main_shop_and_similar_shops_are_refused(self):
        """现场证据：千牛登录子账号「索利诺旗舰店:十月」时，主账号仍是「索利诺旗舰店」。"""
        shop = "索利诺旗舰店"
        self.assertEqual(reviews._account_parts("索利诺旗舰店:十月"), (shop, "十月"))
        self.assertEqual(reviews._account_parts("索利诺旗舰店：十月"), (shop, "十月"))
        self.assertEqual(reviews._account_parts(shop), (shop, None))
        for nick in (shop, f"{shop}:十月", f"{shop}：十月", f"{shop} "):
            with self.subTest(match=nick):
                self.assertTrue(reviews._shop_matches(shop, nick))
        for nick in (f"{shop}2:十月", f"{shop}二店:十月", "他店:十月", f"{shop}:", f"{shop}旗舰店", "", None,
                     f" {shop}:"):
            with self.subTest(refuse=nick):
                self.assertFalse(reviews._shop_matches(shop, nick))

        http = self.start_http()
        self.single_shop_db(keep_shop=None)     # 该店名还没有关注商品，只留单店环境
        with patch("miao.review_bridge.probe_bridge", return_value=self.probe_facts(
                nick=f"{shop}:十月", uid="2200000000001694")):
            status, payload = http("/api/reviews/bind/probe", {"shop": shop})
        self.assertEqual(status, 200)
        self.assertTrue(payload["ok"])
        self.assertTrue(payload["matched"])
        self.assertEqual(payload["detected_shop"], shop)                  # 主店铺名
        self.assertEqual(payload["detected_account"], f"{shop}:十月")      # 登录账号全名
        self.assertEqual(payload["uid_masked"], "22…1694")
        self.assertEqual(payload["message"],
                         f"已检测到取数桥 0.10.1，当前登录店铺「{shop}」（登录账号「{shop}:十月」）与目标一致，可确认绑定。")
        self.assertNotIn("2200000000001694", json.dumps(payload))

        # 前缀相似的其他店铺必须拒绝，且不写库
        for nick in (f"{shop}2:十月", f"{shop}二店:十月", "他店:十月"):
            with self.subTest(probe_refuse=nick), patch("miao.review_bridge.probe_bridge",
                                                        return_value=self.probe_facts(nick=nick)):
                status, payload = http("/api/reviews/bind/probe", {"shop": shop})
                self.assertEqual(status, 200)
                self.assertFalse(payload["ok"])
                self.assertEqual(payload["code"], "shop_mismatch")
                self.assertEqual(payload["detected_account"], nick)
                self.assertEqual(payload["detected_shop"], nick.split(":")[0])
                self.assertIn(f"当前浏览器登录的是「{nick}」，与目标店铺「{shop}」不一致", payload["message"])
                status, refused = http("/api/reviews/bind", {"shop": shop})
                self.assertEqual(status, 409)
                self.assertEqual(refused["code"], "shop_mismatch")
                self.assertEqual(refused["detected_account"], nick)
                self.assertEqual(self.binding_rows(), [])

        # 子账号可以完成绑定，之后 config 显示脱敏编号
        with patch("miao.review_bridge.probe_bridge", return_value=self.probe_facts(
                nick=f"{shop}:十月", uid="2200000000001694")):
            status, bound = http("/api/reviews/bind", {"shop": shop})
        self.assertEqual(status, 200)
        self.assertTrue(bound["bound"])
        self.assertEqual(bound["binding"]["uid_masked"], "22…1694")
        self.assertEqual(self.binding_rows(), [(shop, None, "inst-1", "2200000000001694")])

    def test_bind_endpoint_writes_masked_binding_and_clears_binding_error(self):
        http = self.start_http()
        self.single_shop_db()
        with write_connection(self.path) as conn, immediate_transaction(conn):
            conn.execute("INSERT INTO review_sync_state(shop, enabled) VALUES('shop-a', 1)")
            conn.execute("INSERT INTO sync_runs(run_id, job_id, trigger, started_at, status, summary) "
                         "VALUES('old-run', 'review', 'manual', ?, 'error', 'binding_required')", (self.time(),))
            conn.execute("UPDATE review_sync_state SET last_run_id='old-run' WHERE shop='shop-a'")
        self.assertEqual(http("/api/reviews/config?shop=shop-a")[1]["last_error"], "binding_required")

        with patch("miao.review_bridge.probe_bridge", return_value=self.probe_facts()) as probe:
            status, payload = http("/api/reviews/bind", {"shop": "shop-a"})
        self.assertEqual(status, 200)
        probe.assert_called_once()
        self.assertEqual(payload["ok"], True)
        self.assertEqual(payload["shop"], "shop-a")
        self.assertTrue(payload["bound"])
        self.assertEqual(payload["binding"]["shop"], "shop-a")
        self.assertEqual(payload["binding"]["uid_masked"], "22…5579")
        self.assertIsNotNone(payload["binding"]["bound_at"])
        self.assertEqual(payload["message"], "已完成「shop-a」千牛店铺绑定")
        self.assertNotIn("2200000000005579", json.dumps(payload))
        self.assertEqual(self.binding_rows(), [("shop-a", None, "inst-1", "2200000000005579")])
        after = http("/api/reviews/config?shop=shop-a")[1]
        self.assertTrue(after["bound"])
        self.assertEqual(after["binding"]["uid_masked"], "22…5579")
        self.assertIsNone(after["last_error"])
        self.assertEqual(http("/api/reviews?shop=shop-a")[1]["sync"]["bound"], True)

    def test_bind_then_fetch_is_accepted_and_collects(self):
        http = self.start_http()
        self.single_shop_db()
        self.bridge.load([[row("fresh")]])
        with patch("miao.review_bridge.probe_bridge", return_value=self.probe_facts(
                uid="shared-operator", instance="chrome-a")):
            self.assertEqual(http("/api/reviews/bind", {"shop": "shop-a"})[0], 200)
        status, accepted = http("/api/reviews/fetch", {"shop": "shop-a"})
        self.assertEqual(status, 202)
        self.assertEqual(accepted["accepted"], True)
        self.assertEqual(accepted["shop"], "shop-a")
        self.wait_idle()
        self.assertEqual(self.sql("SELECT status FROM sync_runs WHERE run_id=?", (accepted["run_id"],)), [("ok",)])
        self.assertEqual(self.sql("SELECT feed_id FROM watched_reviews"), [("fresh",)])

    def test_bind_refuses_mismatch_low_version_not_logged_in_and_conflicts(self):
        http = self.start_http()
        self.single_shop_db()
        cases = [
            ("shop_mismatch", self.probe_facts(nick="别的旗舰店"), "shop_mismatch", "不一致"),
            ("not_logged_in", self.probe_facts(logged_in=False, uid="", nick=""), "not_logged_in", "登录千牛"),
        ]
        for label, facts, code, message in cases:
            with self.subTest(case=label), patch("miao.review_bridge.probe_bridge", return_value=facts):
                status, payload = http("/api/reviews/bind", {"shop": "shop-a"})
                self.assertEqual(status, 409)
                self.assertFalse(payload["ok"])
                self.assertEqual(payload["code"], code)
                self.assertEqual(payload["error"], payload["message"])
                self.assertIn(message, payload["message"])
                self.assertIn("bridge_version", payload)
                self.assertIn("detected_shop", payload)
                self.assertIn("uid_masked", payload)
                self.assertEqual(self.binding_rows(), [])
        with patch("miao.review_bridge.probe_bridge", side_effect=review_bridge.BridgeProbeError(
                "bridge_upgrade_required", "0.10.0")):
            status, payload = http("/api/reviews/bind", {"shop": "shop-a"})
        self.assertEqual((status, payload["code"], payload["bridge_version"]), (409, "bridge_upgrade_required", "0.10.0"))
        self.assertIn("当前版本 0.10.0，需要 >= 0.10.1", payload["message"])
        self.assertEqual(self.binding_rows(), [])

        # 已有别的店铺配置时，UID 单店绑定被拒（单店防串店红线）
        with write_connection(self.path) as conn, immediate_transaction(conn):
            conn.execute("INSERT INTO watched_items(shop, item_id, enabled, added_at) VALUES('shop-b', '1001', 1, ?)",
                         (self.time(),))
        with patch("miao.review_bridge.probe_bridge", return_value=self.probe_facts()):
            status, payload = http("/api/reviews/bind", {"shop": "shop-a"})
        self.assertEqual(status, 409)
        self.assertEqual(payload["code"], "binding_conflict")
        self.assertIn("存在其他店铺", payload["message"])
        self.assertEqual(self.binding_rows(), [])
        # 已绑定同一 uid 的店铺可以重新绑定（幂等），换一个 uid 则拒绝
        with write_connection(self.path) as conn, immediate_transaction(conn):
            conn.execute("DELETE FROM watched_items WHERE shop='shop-b'")
        with patch("miao.review_bridge.probe_bridge", return_value=self.probe_facts()):
            self.assertEqual(http("/api/reviews/bind", {"shop": "shop-a"})[0], 200)
        with patch("miao.review_bridge.probe_bridge", return_value=self.probe_facts(uid="2299999999999999")):
            status, payload = http("/api/reviews/bind", {"shop": "shop-a"})
        self.assertEqual((status, payload["code"]), (409, "binding_conflict"))
        self.assertEqual(self.binding_rows(), [("shop-a", None, "inst-1", "2200000000005579")])

    def test_bind_endpoints_reject_unknown_fields_and_bad_shop(self):
        http = self.start_http()
        for path in ("/api/reviews/bind", "/api/reviews/bind/probe"):
            with self.subTest(path=path):
                self.assertEqual(http(path, {"shop": "shop-a", "uid": "forged-uid"})[0], 400)
                self.assertEqual(http(path, {})[0], 400)
                self.assertEqual(http(path, {"shop": "shop-a\n"})[0], 400)
                self.assertEqual(http(path + "?shop=shop-a", {"shop": "shop-a"})[0], 400)
                self.assertEqual(http(path, raw=b"{broken")[0], 400)
        self.assertEqual(self.bridge.opens, [])

    def test_auto_bind_shop_if_matched_binds_and_refreshes_instance_fail_closed(self):
        with write_connection(self.path) as conn, immediate_transaction(conn):
            conn.execute("DELETE FROM review_shop_bindings")
            conn.execute("DELETE FROM watched_items WHERE shop='shop-b'")
        # Unmatched shop nick must never bind.
        mismatched = {
            "browser_binding": "inst-cft-1",
            "current": {"loggedIn": True, "uid": "2200000000005579", "nick": "other-shop:sub"},
        }
        self.assertIsNone(reviews.auto_bind_shop_if_matched(self.path, "shop-a", listed=mismatched))
        self.assertEqual(self.binding_rows(), [])

        # Matched sub-account silently binds shop-a.
        matched = {
            "browser_binding": "inst-cft-1",
            "current": {"loggedIn": True, "uid": "2200000000005579", "nick": "shop-a:十月"},
        }
        bound = reviews.auto_bind_shop_if_matched(self.path, "shop-a", listed=matched)
        self.assertIsNotNone(bound)
        self.assertEqual(self.binding_rows(), [("shop-a", None, "inst-cft-1", "2200000000005579")])

        # Same shop migrated to new managed browser instance updates instance_id cleanly.
        migrated = {
            "browser_binding": "inst-cft-2",
            "current": {"loggedIn": True, "uid": "2200000000005579", "nick": "shop-a:十月"},
        }
        updated = reviews.auto_bind_shop_if_matched(self.path, "shop-a", listed=migrated)
        self.assertIsNotNone(updated)
        self.assertEqual(self.binding_rows(), [("shop-a", None, "inst-cft-2", "2200000000005579")])

    def test_probe_binding_wakes_managed_shop_browser_when_enabled(self):
        events = []

        class FakeMgr:
            def ensure_ready_for_collection(self, db_path):
                events.append(("wake", db_path))
                return {"ready": True, "managed": True}

            def mark_activity(self):
                events.append(("activity",))

        with patch("miao.browser.get_browser_config", return_value={"enabled": True}), \
             patch("miao.browser.get_manager", return_value=FakeMgr()), \
             patch("miao.review_bridge.probe_bridge", return_value=self.probe_facts()):
            payload = reviews.probe_binding("shop-a", db_path=self.path)
        self.assertTrue(payload["matched"])
        self.assertEqual(events, [("wake", self.path), ("activity",)])


class ReviewBridgeProbeTests(unittest.TestCase):
    """取数桥只读探测：走真实本机 HTTP 协议，但插件是离线替身，不联网、不开页面。"""

    EXTENSION = "gifdenhgccikkfbodclkdbohicghfhco"

    def setUp(self):
        tmp = self.enterContext(tempfile.TemporaryDirectory())
        self.lock_path = Path(tmp) / "bridge.lock"
        self.addCleanup(patch.stopall)
        patch.object(review_bridge, "_lock_path", return_value=self.lock_path).start()

    def isolate_ports(self, captured=None):
        """把探测监听绑到临时端口：既不用 47831-47840，也不让本机真实的浏览器扩展接进来。"""
        real_init = review_bridge._BridgeServer.__init__

        def init(server, instance_id, ports=review_bridge._PORTS, *, probe=False):
            real_init(server, instance_id, ports=(0,), probe=probe)
            if captured is not None:
                captured["server"] = server

        patch.object(review_bridge._BridgeServer, "__init__", init).start()

    def start_probe(self, timeout=10):
        captured = {}
        self.isolate_ports(captured)
        pool = ThreadPoolExecutor(max_workers=1)
        self.addCleanup(pool.shutdown)
        return pool.submit(review_bridge.probe_bridge, timeout=timeout), captured

    def extension_request(self, port, path, *, data=None, extension=None):
        conn = HTTPConnection("127.0.0.1", port, timeout=3)
        try:
            headers = {"X-Dmp-Bridge": extension or self.EXTENSION}
            conn.request("GET" if data is None else "POST", path,
                         body=None if data is None else json.dumps(data), headers=headers)
            response = conn.getresponse()
            raw = response.read()
            return response.status, json.loads(raw) if raw else None
        finally:
            conn.close()

    def wait_port(self, captured):
        for _ in range(500):
            server = captured.get("server")
            if server is not None and server.server_port:
                return server.server_port
            time.sleep(0.01)
        self.fail("probe bridge never started")

    def answer_probe(self, captured, *, version="0.10.1", instance="inst-9", account=None, reply_version=None):
        port = self.wait_port(captured)
        query = f"?v={version}&i={instance}"
        status, hello = self.extension_request(port, "/hello" + query)
        if status != 200:
            return port, status, None
        status, job = self.extension_request(port, "/next" + query + "&wait=5")
        self.assertEqual(status, 200)
        payload = {"id": job["id"], "instance": instance, "version": reply_version or version, "journal": [],
                   "accounts": {}, "browser": "Chrome 131",
                   "current": {"taobao": account if account is not None else {
                       "label": "淘宝/天猫", "nick": "shop-a", "uid": "2200000000005579", "loggedIn": True}}}
        self.assertEqual(self.extension_request(port, "/result", data=payload), (200, {}))
        return port, status, job

    def test_probe_reads_version_and_logged_in_account_from_hello_and_journal(self):
        queued, captured = self.start_probe()
        port, _, job = self.answer_probe(captured)
        self.assertEqual(job, {"journal": True, "id": job["id"], "to": "inst-9"})
        self.assertEqual(queued.result(timeout=5), {
            "version": "0.10.1", "instance": "inst-9", "uid": "2200000000005579",
            "nick": "shop-a", "logged_in": True,
        })
        self.assertEqual(captured["server"].instance_id, "inst-9")

    def test_probe_reports_not_logged_in_without_any_uid(self):
        queued, captured = self.start_probe()
        self.answer_probe(captured, account={"label": "淘宝/天猫", "nick": "", "uid": "", "loggedIn": False})
        facts = queued.result(timeout=5)
        self.assertEqual((facts["uid"], facts["nick"], facts["logged_in"]), ("", "", False))

    def test_probe_rejects_old_extension_and_reports_its_version(self):
        queued, captured = self.start_probe()
        port = self.wait_port(captured)
        status, _ = self.extension_request(port, "/hello?v=0.10.0&i=inst-9")
        self.assertEqual(status, 426)
        with self.assertRaises(review_bridge.BridgeProbeError) as caught:
            queued.result(timeout=5)
        self.assertEqual((caught.exception.code, caught.exception.version), ("bridge_upgrade_required", "0.10.0"))
        self.assertEqual(captured["server"].rejected_version, "0.10.0")

    def test_probe_without_extension_and_while_bridge_is_busy(self):
        self.isolate_ports()      # 不让本机真实扩展接进来，这条用例要的就是「没人应答」
        with self.assertRaises(review_bridge.BridgeProbeError) as caught:
            review_bridge.probe_bridge(timeout=0.3)
        self.assertEqual(caught.exception.code, "bridge_unavailable")
        lease = review_bridge.try_acquire_file_lock(self.lock_path)
        self.addCleanup(lease.close)
        with self.assertRaises(review_bridge.BridgeProbeError) as caught:
            review_bridge.probe_bridge(timeout=0.3)
        self.assertEqual(caught.exception.code, "bridge_busy")

    def test_probe_never_opens_a_page_or_asks_for_a_cookie(self):
        # 探测只发 journal 任务：不带 launch / cookie / url，插件不会打开任何页面或请求千牛接口
        queued, captured = self.start_probe()
        _, _, job = self.answer_probe(captured)
        self.assertEqual(set(job) - {"id", "to"}, {"journal"})
        queued.result(timeout=5)


if __name__ == "__main__":
    unittest.main()
