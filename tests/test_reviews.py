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
from unittest.mock import Mock, patch
from urllib.parse import urlencode

from miao import reviews, schema, server
from miao.collection_lock import collection_is_busy, collection_lock
from miao.config import CN
from miao.db import immediate_transaction, read_connection, write_connection


def row(feed, item="item-a", *, at=None, append=None, status=None, username="a***b"):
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


def counts(by_item):
    total = sum(by_item.values())
    return {"global_unhandled_negative": total, "unhandled_negative_by_item": by_item,
            "unhandled_negative": total, "by_item": by_item}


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
                    self.assertEqual(conn.execute("PRAGMA user_version").fetchone()[0], 3)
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
            self.assertEqual(conn.execute("PRAGMA user_version").fetchone()[0], 3)
            self.assertEqual(reviews._read_binding(conn, "s"), reviews.ShopBinding("tenant", "chrome"))
            self.assertEqual(conn.execute("SELECT enabled, baseline_at FROM review_sync_state").fetchone(), (1, "base"))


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
                      ("shop-a", "item-a", 1), ("shop-a", "item-b", 1),
                      ("shop-a", "item-disabled", 0), ("shop-b", "item-a", 1),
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
            self.assertEqual(self.run_fetch("unbound", live)[1]["last_error"], "binding_required")
            lock.assert_not_called()
            self.assertEqual(self.run_fetch("shop-a", live)[1]["last_error"], "bridge_unavailable")
            lock.assert_called_once()
        self.assertEqual(self.events(), [])

    def test_new_negative_row_with_append_falls_back_to_main_and_preserves_private_fields(self):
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
        self.assertEqual(by_type["main"]["emotion"], "negative")
        self.assertIsNone(by_type["append"]["emotion"])
        for item in by_type.values():
            for name in ("buyer_masked", "occurred_at", "seller_replied", "reply_content", "reply_at"):
                self.assertIsNone(item[name])
            self.assertEqual(item["labels"], [])
        self.assertEqual(self.sql("SELECT rate_type,emotion_code FROM watched_reviews ORDER BY rate_type"),
                         [("append", None), ("main", "13")])
        self.assertEqual(self.events(), [
            ("main", "main", "monitoring_disabled", reviews.get_config(self.path, "shop-a")["last_run_id"]),
        ])

    def test_qianniu_millisecond_date_is_normalized_without_guessing_other_units(self):
        self.assertEqual(reviews._source_time(1730000000123), "2024-10-27T11:33:20.123000+08:00")
        for raw in (None, True, 1730000000, 1730000000123000, 1730000000123.0, "1730000000123"):
            self.assertIsNone(reviews._source_time(raw))

    def test_verified_negative_status_maps_main_only_when_append_is_explicitly_absent(self):
        self.enable()
        unknown_append = row("unknown-append", status="13")
        unknown_append["rateContent"].pop("appendRate")
        self.bridge.load([[row("verified", status="13"), row("numeric", status=13),
                           row("unmapped", status="11"), unknown_append]])
        base_run, sync = self.run_fetch()
        self.assertIsNotNone(sync["baseline_at"])
        self.assertEqual(self.sql("SELECT feed_id, emotion, emotion_code FROM watched_reviews ORDER BY feed_id"),
                         [("numeric", None, "13"), ("unknown-append", None, "13"),
                          ("unmapped", None, "11"), ("verified", "negative", "13")])
        self.assertEqual(self.events(), [("verified", "main", "baseline", base_run)])

        self.now += timedelta(hours=1)
        self.bridge.load([[row("verified", status="13"), row("new-unverified-date", status="13"),
                           row("late-negative", status="13", at=self.time(minutes=-10))]])
        live_run, _ = self.run_fetch()
        self.assertEqual(self.events(), [
            ("late-negative", "main", None, live_run),
            ("new-unverified-date", "main", "historical_or_unproven", live_run),
            ("verified", "main", "baseline", base_run),
        ])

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

    def test_three_page_catchup_gap_and_repeated_page_preserve_anchor(self):
        self.enable()
        self.bridge.load([bulk("anchor")], total=80)
        self.run_fetch()
        one = [row("fresh"), *bulk("one", 19)]
        two = bulk("two")
        three = bulk("three", 19) + [row("anchor-18", "unwatched")]
        self.bridge.load([one, two, three], total=80)
        self.assertEqual(self.run_fetch()[1]["coverage"], "complete")
        self.assertEqual(self.bridge.calls, [1, 2, 3])
        confirmed = self.anchors()

        self.bridge.load([[row("gap-safe"), *bulk("gap", 19)], bulk("g2"), bulk("g3")], total=89)
        gap = self.run_fetch()[1]
        self.assertEqual(gap["coverage"], "coverage_gap")
        self.assertTrue(gap["coverage_gap"])
        self.assertEqual(self.bridge.calls, [1, 2, 3])
        self.assertEqual(self.anchors(), confirmed)

        repeated = [row("dup-safe"), *bulk("dupe", 19)]
        self.bridge.load([repeated, repeated], total=80)
        self.assertEqual(self.run_fetch()[1]["coverage"], "partial")
        self.assertEqual(self.bridge.calls, [1, 2])
        self.assertEqual(self.anchors(), confirmed)
        self.assertEqual(self.sql("SELECT feed_id FROM watched_reviews ORDER BY feed_id"),
                         [("dup-safe",), ("fresh",), ("gap-safe",)])

    def test_end_empty_and_inconsistent_pagination(self):
        self.bridge.load([[row("anchor")]])
        self.run_fetch()
        self.bridge.load([bulk("one"), bulk("end", 2)], total=22)
        self.assertEqual(self.run_fetch()[1]["coverage"], "complete")
        self.assertEqual(self.bridge.calls, [1, 2])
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

    def test_baseline_delayed_classification_old_negative_and_restart_dedup(self):
        self.enable()
        old_known = row("baseline", at=self.time(hours=-60))
        delayed = row("delayed", at=self.time(hours=-3))
        negative = reviews.ReviewFacts("negative")
        self.bridge.load([[old_known, delayed]], facts={
            ("baseline", "main"): negative, ("delayed", "main"): reviews.ReviewFacts("pending"),
        })
        base_run, _ = self.run_fetch()
        self.assertEqual(self.events(), [("baseline", "main", "baseline", base_run)])

        self.now += timedelta(hours=1)
        missed = row("missed", at=self.time(hours=-49))
        fresh = row("fresh", at=self.time(minutes=-15))
        facts = {(feed, "main"): negative for feed in ("baseline", "delayed", "fresh", "missed")}
        self.bridge.load([[old_known, delayed, fresh, missed]], facts=facts)
        new_run, _ = self.run_fetch()
        expected = [
            ("baseline", "main", "baseline", base_run), ("delayed", "main", None, new_run),
            ("fresh", "main", None, new_run), ("missed", "main", "outside_window", new_run),
        ]
        self.assertEqual(self.events(), expected)
        restarted = reviews.ReviewService(self.path, transport_factory=self.bridge.open, clock=lambda: self.now)
        self.run_fetch(service=restarted)
        self.assertEqual(self.events(), expected)
        with read_connection(self.path, row_factory=sqlite3.Row) as conn:
            eligible = reviews.eligible_alert_events(conn, "shop-a", new_run)
            self.assertEqual([event["feed_id"] for event in eligible], ["delayed", "fresh"])
            self.assertNotIn("main_order_id", eligible[0].keys())
            self.assertEqual(reviews.eligible_alert_events(conn, "shop-b", new_run), [])
        reviews.set_config(self.path, "shop-a", False)
        with read_connection(self.path, row_factory=sqlite3.Row) as conn:
            self.assertEqual(reviews.eligible_alert_events(conn, "shop-a", new_run), [])

    def test_48h_pending_cutoff_and_baseline_partial_stay_silent(self):
        self.enable()
        pending = row("pending")
        self.bridge.load([[pending, row("partial-neg")]], total=3, facts={
            ("partial-neg", "main"): reviews.ReviewFacts("negative"),
        })
        partial, state = self.run_fetch()
        self.assertIsNone(state["baseline_at"])
        self.assertEqual(self.events(), [("partial-neg", "main", "before_baseline", partial)])
        self.bridge.load([[pending]])
        self.run_fetch()
        self.now += timedelta(hours=49)
        self.bridge.load([[pending]], facts={("pending", "main"): reviews.ReviewFacts("negative")})
        self.run_fetch()
        self.assertEqual(self.events()[1][0:3], ("pending", "main", "historical_or_unproven"))

    def test_append_age_proof_and_independent_classification(self):
        self.enable()
        parent = row("parent", at=self.time(hours=-72))
        parent_pending = row("parent-pending", at=self.time(hours=-80))
        ambiguous = row("old-parent", append=append("old-append"))
        facts = {(name, "main"): reviews.ReviewFacts("positive") for name in ("parent", "parent-pending", "old-parent")}
        self.bridge.load([[parent, parent_pending]], facts=facts)
        self.run_fetch()

        self.now += timedelta(hours=1)
        parent["rateContent"]["appendRate"] = append("new-append")
        parent_pending["rateContent"]["appendRate"] = append("pending-append")
        dated = row("dated-parent", append=append("dated-append"))
        facts.update({
            ("new-append", "append"): reviews.ReviewFacts("negative"),
            ("old-append", "append"): reviews.ReviewFacts("negative"),
            ("pending-append", "append"): reviews.ReviewFacts("pending"),
            ("dated-append", "append"): reviews.ReviewFacts("negative", self.time(minutes=-12)),
        })
        self.bridge.load([[parent, parent_pending, ambiguous, dated]], facts=facts)
        run_id, _ = self.run_fetch()
        self.assertEqual(self.events(), [
            ("dated-append", "append", None, run_id), ("new-append", "append", None, run_id),
            ("old-append", "append", "append_age_unproven", run_id),
        ])
        self.assertEqual(self.sql("SELECT emotion FROM watched_reviews WHERE feed_id='parent'"), [("positive",)])

        self.now += timedelta(hours=1)
        facts[("pending-append", "append")] = reviews.ReviewFacts("negative")
        self.bridge.load([[parent, parent_pending, ambiguous, dated]], facts=facts)
        late_run, _ = self.run_fetch()
        self.assertEqual(self.events()[-1], ("pending-append", "append", None, late_run))

    def test_disabled_preview_is_silent_and_enable_starts_new_baseline(self):
        neg = reviews.ReviewFacts("negative")
        self.bridge.load([[row("preview")]], facts={("preview", "main"): neg})
        preview_run, before = self.run_fetch()
        self.assertFalse(before["enabled"])
        self.assertEqual(self.events(), [("preview", "main", "monitoring_disabled", preview_run)])
        self.assertIsNone(self.enable()["baseline_at"])
        self.bridge.load([[row("preview"), row("enabled-base")]],
                         facts={("preview", "main"): neg, ("enabled-base", "main"): neg})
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
                self.bridge.pages = [first, reviews.PageReply(envelope(2, bulk("second"), 70), good, drift)]
                self.assertEqual(self.run_fetch()[1]["last_error"], "identity_unverified")
                self.assertEqual(self.bridge.calls, [1, 2])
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

        later = self.now.replace(minute=25)
        self.service.scheduler_tick(later)
        self.assertEqual(self.bridge.calls, [1])
        self.run_fetch()
        self.assertEqual(self.bridge.calls, [1, 1])
        self.error_hook.assert_called_once()
        self.assertEqual(self.sql("SELECT * FROM watched_reviews"), [])

        self.bridge.load([[row("verified")]])
        _, recovered = self.run_fetch()
        self.assertEqual(recovered["status"], "ok")
        self.assertIsNone(recovered["paused_reason"])
        self.assertEqual(self.bridge.calls, [1])

        self.bridge.calls.clear()
        fired.clear()
        candidate = row("candidate", at=self.time())
        self.bridge.pages = [
            reviews.PageReply(envelope(1, [candidate, *bulk("new", 19)], 75), good, good,
                              {("candidate", "main"): reviews.ReviewFacts("negative")}),
            reviews.PageReply({"ret": ["FAIL_SYS_USER_VALIDATE::synthetic"]}, good, good),
        ]
        risk_run, paused = self.run_fetch()
        self.assertTrue(fired.wait(2))
        self.assertEqual(paused["paused_reason"], "risk")
        self.assertEqual(self.bridge.calls, [1, 2])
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
        negative = reviews.ReviewFacts("negative")
        self.bridge.load([[row("first", append=no_media_append), row("second", "item-b"),
                           row("hidden", "item-disabled"), main_with_image]], facts={
            (feed, "main"): negative for feed in ("first", "second", "hidden", "third")
        })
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
        self.assertEqual(first["counts"], counts({"item-a": 2, "item-b": 1}))
        ids, page = [], first
        while True:
            ids.extend(item["feed_id"] for item in page["items"])
            if not page["next_cursor"]:
                break
            params = urlencode({"shop": "shop-a", "limit": 1, "cursor": page["next_cursor"]})
            status, page = http("/api/reviews?" + params)
            self.assertEqual(status, 200)
        self.assertEqual(ids, ["third", "second", "first"])
        self.assertEqual(http("/api/reviews?shop=shop-a&item_id=item-a&cursor=" + first["next_cursor"])[0], 400)

        status, media = http("/api/reviews?shop=shop-a&filter=media_append")
        self.assertEqual(status, 200)
        self.assertEqual([item["feed_id"] for item in media["items"]], ["third", "append"])
        self.assertEqual(media["items"][0]["buyer_masked"], "a***b")
        self.assertEqual(media["counts"], first["counts"])
        other = http("/api/reviews?shop=shop-b&filter=all")[1]
        self.assertEqual(other["items"], [])
        self.assertEqual(other["counts"], counts({"item-a": 0}))

        body = {"shop": "shop-a", "feed_id": "second", "rate_type": "main", "handled": True}
        status, handled = http("/api/reviews/handle", body)
        self.assertEqual(status, 200)
        self.assertTrue(handled["handled"])
        self.assertEqual(http("/api/reviews/handle", body), (200, handled))
        filtered = http("/api/reviews?shop=shop-a&item_id=item-b&filter=all&handled=all")[1]
        self.assertEqual([item["feed_id"] for item in filtered["items"]], ["second"])
        self.assertTrue(filtered["items"][0]["handled"])
        self.assertEqual(filtered["counts"], counts({"item-a": 2, "item-b": 0}))
        self.assertEqual(http("/api/reviews/handle", {**body, "shop": "shop-b"})[0], 404)
        self.assertEqual(http("/api/reviews/config", {"shop": "shop-a", "enabled": False})[1]["enabled"], False)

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


if __name__ == "__main__":
    unittest.main()
