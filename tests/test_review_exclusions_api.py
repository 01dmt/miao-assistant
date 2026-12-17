"""Offline tests for the per-shop review order exclusion list and its HTTP API.

All shops, order numbers and reviews here are synthetic.
"""
from __future__ import annotations

from http.client import HTTPConnection
from http.server import ThreadingHTTPServer
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import sqlite3
import tempfile
import threading
import unittest

from miao import review_exclusions, reviews, schema, server
from miao.db import immediate_transaction, read_connection, write_connection


class ExclusionBase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / "miao.sqlite"
        with write_connection(self.path) as conn:
            schema.ensure_miao_schema(conn)

    def sql(self, query, params=()):
        with read_connection(self.path) as conn:
            return [tuple(row) for row in conn.execute(query, params)]

    def add_item(self, shop="shop-a", item_id="1001"):
        with write_connection(self.path) as conn, immediate_transaction(conn):
            conn.execute(
                "INSERT OR IGNORE INTO watched_items(shop,item_id,enabled,added_at) VALUES(?,?,1,'t')",
                (shop, item_id),
            )

    def add_review(self, shop, feed_id, rate_type="main", *, item_id="1001", parent=None,
                   order_id=None, main_order_id=None, sort_at="2026-01-01T00:00:00.000000+08:00",
                   sentiment="pending", handled_at=None, content="合成评价"):
        with write_connection(self.path) as conn, immediate_transaction(conn):
            conn.execute(
                """
                INSERT INTO watched_reviews(shop,feed_id,rate_type,item_id,parent_feed_id,order_id,
                    main_order_id,content,labels_json,media_json,first_seen_at,last_seen_at,sort_at,
                    sentiment,handled_at)
                VALUES(?,?,?,?,?,?,?,?, '[]','[]','t','t',?,?,?)
                """,
                (shop, feed_id, rate_type, item_id, parent, order_id, main_order_id, content,
                 sort_at, sentiment, handled_at),
            )

    def statuses(self, shop="shop-a", alias="r"):
        sql = review_exclusions.order_status_sql(alias)
        with read_connection(self.path) as conn:
            return {
                row[0]: row[1]
                for row in conn.execute(
                    f"SELECT {alias}.feed_id, {sql} FROM watched_reviews {alias} "
                    f"WHERE {alias}.shop=? ORDER BY {alias}.feed_id",
                    (shop,),
                )
            }


class SchemaMigrationTests(ExclusionBase):
    def test_fresh_schema_creates_exclusions_table_idempotently(self):
        with write_connection(self.path) as conn:
            schema.ensure_miao_schema(conn)
            schema.ensure_miao_schema(conn)
        columns = self.sql("PRAGMA table_info(review_order_exclusions)")
        self.assertEqual([(row[1], row[2], row[3], row[5]) for row in columns], [
            ("shop", "TEXT", 1, 1),
            ("order_id", "TEXT", 1, 2),
            ("created_at", "TEXT", 1, 0),
        ])
        table_sql = self.sql(
            "SELECT sql FROM sqlite_master WHERE type='table' AND name='review_order_exclusions'"
        )[0][0]
        self.assertIn("WITHOUT ROWID", table_sql)
        self.assertEqual(self.sql("PRAGMA user_version")[0][0], schema.SCHEMA_VERSION)

    def test_old_v7_database_without_table_is_repaired_without_losing_data(self):
        self.add_item()
        self.add_review("shop-a", "keep", order_id="123")
        with write_connection(self.path) as conn, immediate_transaction(conn):
            conn.execute("DROP TABLE review_order_exclusions")
        self.assertFalse(self.sql(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='review_order_exclusions'"
        ))
        with write_connection(self.path) as conn:
            schema.ensure_miao_schema(conn)
            schema.ensure_miao_schema(conn)
        self.assertEqual(self.sql("PRAGMA user_version")[0][0], schema.SCHEMA_VERSION)
        self.assertEqual(self.sql("SELECT order_id FROM watched_reviews WHERE feed_id='keep'"), [("123",)])
        self.assertEqual(review_exclusions.list_exclusions(self.path, {"shop": ["shop-a"]}),
                         {"shop": "shop-a", "order_ids": []})
        self.assertEqual(review_exclusions.update_exclusions(
            self.path, {"shop": "shop-a", "action": "add", "order_ids": ["123"]}
        )["changed"], 1)

    def test_old_v5_database_upgrades_and_gets_exclusions_table(self):
        old_path = Path(self.tmp.name) / "v5.sqlite"
        with write_connection(old_path) as conn:
            with immediate_transaction(conn):
                schema._migrate_initial(conn)
                schema._run_schema(conn, schema.REVIEW_SCHEMA)
                schema._run_schema(conn, schema.REVIEW_BINDING_SCHEMA)
                schema._run_schema(conn, schema.REVIEW_SENTIMENT_SCHEMA)
                schema._run_schema(conn, schema.REVIEW_SOURCE_SCHEMA)
                conn.execute("PRAGMA user_version=5")
                conn.execute("""
                    INSERT INTO watched_reviews(shop,feed_id,rate_type,item_id,order_id,labels_json,
                        media_json,first_seen_at,last_seen_at,sort_at,sentiment)
                    VALUES('shop-a','legacy','main','1001','77','[]','[]','t','t','t','pending')
                """)
        with write_connection(old_path) as conn:
            schema.ensure_miao_schema(conn)
            schema.ensure_miao_schema(conn)
        with read_connection(old_path) as conn:
            self.assertEqual(conn.execute("PRAGMA user_version").fetchone()[0], schema.SCHEMA_VERSION)
            self.assertEqual(conn.execute("SELECT order_id FROM watched_reviews").fetchone(), ("77",))
        self.assertEqual(review_exclusions.list_exclusions(old_path, {"shop": ["shop-a"]}),
                         {"shop": "shop-a", "order_ids": []})

    def test_table_check_constraint_rejects_invalid_order_ids(self):
        with write_connection(self.path) as conn:
            for bad in ("", "abc", "１２３", "123456789012345678901234567890123"):
                with self.subTest(bad=bad), self.assertRaises(sqlite3.IntegrityError):
                    conn.execute(
                        "INSERT INTO review_order_exclusions(shop,order_id,created_at) VALUES('s',?,'t')",
                        (bad,),
                    )
            conn.execute(
                "INSERT INTO review_order_exclusions(shop,order_id,created_at) VALUES('s','00123','t')"
            )
        self.assertEqual(self.sql("SELECT order_id FROM review_order_exclusions"), [("00123",)])


class ExclusionStoreTests(ExclusionBase):
    def test_add_list_remove_is_idempotent_and_shop_isolated(self):
        self.assertEqual(review_exclusions.list_exclusions(self.path, {"shop": ["shop-a"]}),
                         {"shop": "shop-a", "order_ids": []})
        added = review_exclusions.update_exclusions(self.path, {
            "shop": "shop-a", "action": "add",
            "order_ids": [" 00123 ", "456", "00123", "\t789\n"],
        })
        self.assertEqual(added, {"shop": "shop-a", "order_ids": ["00123", "456", "789"], "changed": 3})
        self.assertEqual(review_exclusions.list_exclusions(self.path, {"shop": ["shop-a"]}),
                         {"shop": "shop-a", "order_ids": ["00123", "456", "789"]})
        # 幂等：重复添加不新增也不改动。
        self.assertEqual(review_exclusions.update_exclusions(self.path, {
            "shop": "shop-a", "action": "add", "order_ids": ["00123", " 456 "],
        }), {"shop": "shop-a", "order_ids": ["00123", "456", "789"], "changed": 0})
        # 店铺隔离：同一订单号在另一家店独立存在。
        self.assertEqual(review_exclusions.update_exclusions(self.path, {
            "shop": "shop-b", "action": "add", "order_ids": ["456", "999"],
        }), {"shop": "shop-b", "order_ids": ["456", "999"], "changed": 2})
        self.assertEqual(review_exclusions.list_exclusions(self.path, {"shop": ["shop-a"]})["order_ids"],
                         ["00123", "456", "789"])
        # 只删除本店条目，重复删除 changed=0。
        self.assertEqual(review_exclusions.update_exclusions(self.path, {
            "shop": "shop-a", "action": "remove", "order_ids": ["456", "999"],
        }), {"shop": "shop-a", "order_ids": ["00123", "789"], "changed": 1})
        self.assertEqual(review_exclusions.update_exclusions(self.path, {
            "shop": "shop-a", "action": "remove", "order_ids": ["456"],
        })["changed"], 0)
        self.assertEqual(review_exclusions.list_exclusions(self.path, {"shop": ["shop-b"]})["order_ids"],
                         ["456", "999"])
        created = self.sql("SELECT shop, order_id, created_at FROM review_order_exclusions ORDER BY shop, order_id")
        self.assertTrue(all(row[2] for row in created))
        self.assertEqual([(row[0], row[1]) for row in created],
                         [("shop-a", "00123"), ("shop-a", "789"), ("shop-b", "456"), ("shop-b", "999")])

    def test_valid_boundaries_and_leading_zeroes(self):
        thirty_two = "0" + "1" * 31
        result = review_exclusions.update_exclusions(self.path, {
            "shop": "shop-a", "action": "add",
            "order_ids": ["0001", thirty_two, "\u3000007\u3000"],
        })
        self.assertEqual(result["changed"], 3)
        self.assertIn("0001", result["order_ids"])
        self.assertIn("007", result["order_ids"])
        self.assertIn(thirty_two, result["order_ids"])
        # 500 项整批接受；超过 500 项整批拒绝且不写入任何一项。
        ids = [f"{i:04d}" for i in range(500)]
        self.assertEqual(review_exclusions.update_exclusions(self.path, {
            "shop": "shop-b", "action": "add", "order_ids": ids,
        })["changed"], 500)
        with self.assertRaises(ValueError):
            review_exclusions.update_exclusions(self.path, {
                "shop": "shop-c", "action": "add", "order_ids": ids + ["500"],
            })
        self.assertEqual(review_exclusions.list_exclusions(self.path, {"shop": ["shop-c"]})["order_ids"], [])

    def test_invalid_batch_rejects_every_item(self):
        base = {"shop": "shop-a", "action": "add", "order_ids": ["123"]}
        invalid_bodies = [
            None, [], "x", 1,
            {}, {"shop": "shop-a", "action": "add"},
            {**base, "extra": 1},
            {**base, "shop": ""}, {**base, "shop": " shop-a"}, {**base, "shop": "shop-a\n"},
            {**base, "shop": "s" * 161}, {**base, "shop": 1},
            {**base, "action": "delete"}, {**base, "action": None}, {**base, "action": "ADD"},
            {**base, "order_ids": "123"}, {**base, "order_ids": ("123",)}, {**base, "order_ids": []},
            {**base, "order_ids": [123]}, {**base, "order_ids": [True]}, {**base, "order_ids": [None]},
            {**base, "order_ids": [""]}, {**base, "order_ids": ["   "]},
            {**base, "order_ids": ["123", "12a"]}, {**base, "order_ids": ["12 34"]},
            {**base, "order_ids": ["12\n3"]}, {**base, "order_ids": ["+123"]},
            {**base, "order_ids": ["-123"]}, {**base, "order_ids": ["1.0"]},
            {**base, "order_ids": ["１２３"]}, {**base, "order_ids": ["١٢٣"]},
            {**base, "order_ids": ["1" * 33]},
        ]
        for body in invalid_bodies:
            with self.subTest(body=body), self.assertRaises(ValueError):
                review_exclusions.update_exclusions(self.path, body)
            self.assertEqual(review_exclusions.list_exclusions(self.path, {"shop": ["shop-a"]})["order_ids"], [])
        # 同一批中先有合法项、后有非法项：整批拒绝，不落库任何一项。
        with self.assertRaises(ValueError):
            review_exclusions.update_exclusions(self.path, {
                "shop": "shop-a", "action": "add", "order_ids": ["123", "456", "bad"],
            })
        self.assertEqual(review_exclusions.list_exclusions(self.path, {"shop": ["shop-a"]})["order_ids"], [])
        # remove 也走同一套校验。
        with self.assertRaises(ValueError):
            review_exclusions.update_exclusions(self.path, {
                "shop": "shop-a", "action": "remove", "order_ids": ["bad"],
            })

    def test_list_args_validation(self):
        for args in ({}, {"shop": []}, {"shop": [""]}, {"shop": ["shop-a", "shop-b"]},
                     {"shop": [" shop-a"]}, {"shop": ["shop-a\n"]}, {"shop": ["s" * 161]},
                     {"shop": "shop-a"}, {"shop": [1]}, {"shop": ["shop-a"], "extra": ["1"]}):
            with self.subTest(args=args), self.assertRaises(ValueError):
                review_exclusions.list_exclusions(self.path, args)

    def test_concurrent_batches_stay_consistent(self):
        def worker(index):
            return review_exclusions.update_exclusions(self.path, {
                "shop": "shop-a", "action": "add",
                "order_ids": [f"{index:03d}", f"{(index + 1) % 12:03d}"],
            })

        with ThreadPoolExecutor(max_workers=6) as pool:
            results = list(pool.map(worker, range(12)))
        expected = sorted({f"{i:03d}" for i in range(12)})
        self.assertEqual(review_exclusions.list_exclusions(self.path, {"shop": ["shop-a"]})["order_ids"],
                         expected)
        # 每个订单号在多批中重复出现，但全库只插入一次。
        self.assertEqual(sum(result["changed"] for result in results), 12)

    def add_event(self, shop, feed_id, rate_type="main", *, silent_reason=None, batch_key="batch-1"):
        with write_connection(self.path) as conn, immediate_transaction(conn):
            conn.execute(
                """
                INSERT INTO review_alert_events(shop,feed_id,rate_type,detected_at,silent_reason,
                    batch_key,alert_reason)
                VALUES(?,?,?,?,?,?,'non_positive')
                """,
                (shop, feed_id, rate_type, "2026-01-01T00:00:00.000000+08:00", silent_reason, batch_key),
            )

    def event_silence(self):
        return {
            (row[0], row[1], row[2]): row[3]
            for row in self.sql(
                "SELECT shop, feed_id, rate_type, silent_reason FROM review_alert_events"
            )
        }

    def test_add_silences_old_deliverable_events_and_remove_does_not_resurrect(self):
        for shop in ("shop-a", "shop-b"):
            self.add_item(shop)
        self.add_review("shop-a", "hit-order", order_id="123")
        self.add_review("shop-a", "hit-parent", order_id="555")
        self.add_review("shop-a", "hit-append", rate_type="append", parent="hit-parent")
        self.add_review("shop-a", "awaiting", order_id=None)
        self.add_review("shop-a", "normal", order_id="999")
        self.add_review("shop-a", "already-silenced", order_id="123")
        self.add_review("shop-b", "other-shop", order_id="123")
        self.add_event("shop-a", "hit-order")
        self.add_event("shop-a", "hit-parent")
        self.add_event("shop-a", "hit-append", rate_type="append")
        self.add_event("shop-a", "awaiting")
        self.add_event("shop-a", "normal")
        self.add_event("shop-a", "already-silenced", silent_reason="handled")
        self.add_event("shop-b", "other-shop")

        result = review_exclusions.update_exclusions(self.path, {
            "shop": "shop-a", "action": "add", "order_ids": ["123", "555"],
        })
        self.assertEqual(result["changed"], 2)
        self.assertEqual(self.event_silence(), {
            ("shop-a", "hit-order", "main"): "excluded",
            ("shop-a", "hit-parent", "main"): "excluded",
            ("shop-a", "hit-append", "append"): "excluded",
            ("shop-a", "awaiting", "main"): "awaiting_order",
            ("shop-a", "normal", "main"): None,
            ("shop-a", "already-silenced", "main"): "handled",
            ("shop-b", "other-shop", "main"): None,
        })
        # 尚未派发就立刻移出名单：已静默的旧事件保持静默，不因恢复 normal 而复活。
        review_exclusions.update_exclusions(self.path, {
            "shop": "shop-a", "action": "remove", "order_ids": ["123", "555"],
        })
        self.assertEqual(self.event_silence(), {
            ("shop-a", "hit-order", "main"): "excluded",
            ("shop-a", "hit-parent", "main"): "excluded",
            ("shop-a", "hit-append", "append"): "excluded",
            ("shop-a", "awaiting", "main"): "awaiting_order",
            ("shop-a", "normal", "main"): None,
            ("shop-a", "already-silenced", "main"): "handled",
            ("shop-b", "other-shop", "main"): None,
        })


class OrderStatusSqlTests(ExclusionBase):
    def setUp(self):
        super().setUp()
        for shop in ("shop-a", "shop-b"):
            self.add_item(shop)
        self.add_review("shop-a", "m-order", order_id="00123")
        self.add_review("shop-a", "m-main", main_order_id="888", order_id="999")
        self.add_review("shop-a", "m-normal", order_id="456")
        self.add_review("shop-a", "m-none")
        self.add_review("shop-a", "m-bad", order_id="abc")
        self.add_review("shop-a", "m-long", order_id="1" * 33)
        self.add_review("shop-a", "m-32", order_id="2" * 32)
        self.add_review("shop-a", "a-parent-excluded", rate_type="append", parent="m-order")
        self.add_review("shop-a", "a-parent-normal", rate_type="append", parent="m-normal")
        self.add_review("shop-a", "a-own-excluded", rate_type="append", parent="m-none", order_id="888")
        self.add_review("shop-a", "a-none", rate_type="append", parent="m-none")
        self.add_review("shop-a", "a-orphan", rate_type="append", parent="ghost")
        self.add_review("shop-b", "other-shop", order_id="00123")

    def test_empty_list_keeps_all_rows_normal(self):
        statuses = self.statuses("shop-a")
        self.assertTrue(statuses)
        self.assertEqual(set(statuses.values()), {"normal"})

    def test_non_empty_list_matches_own_and_parent_order_numbers(self):
        review_exclusions.update_exclusions(self.path, {
            "shop": "shop-a", "action": "add", "order_ids": ["00123", "888", "456", "2" * 32],
        })
        self.assertEqual(self.statuses("shop-a"), {
            "a-none": "awaiting_order",
            "a-orphan": "awaiting_order",
            "a-own-excluded": "excluded",
            "a-parent-excluded": "excluded",
            "a-parent-normal": "excluded",
            "m-32": "excluded",
            "m-bad": "awaiting_order",
            "m-long": "awaiting_order",
            "m-main": "excluded",
            "m-none": "awaiting_order",
            "m-normal": "excluded",
            "m-order": "excluded",
        })
        # 另一家店完全不受影响。
        self.assertEqual(self.statuses("shop-b"), {"other-shop": "normal"})
        sql = review_exclusions.order_status_sql("r")
        with read_connection(self.path) as conn:
            excluded = [row[0] for row in conn.execute(
                f"SELECT r.feed_id FROM watched_reviews r WHERE r.shop='shop-a' AND {sql}='excluded' "
                "ORDER BY r.feed_id")]
            awaiting = [row[0] for row in conn.execute(
                f"SELECT r.feed_id FROM watched_reviews r WHERE r.shop='shop-a' AND {sql}='awaiting_order' "
                "ORDER BY r.feed_id")]
        self.assertEqual(excluded, ["a-own-excluded", "a-parent-excluded", "a-parent-normal",
                                    "m-32", "m-main", "m-normal", "m-order"])
        self.assertEqual(awaiting, ["a-none", "a-orphan", "m-bad", "m-long", "m-none"])

    def test_status_is_dynamic_after_backfill_and_removal(self):
        review_exclusions.update_exclusions(self.path, {
            "shop": "shop-a", "action": "add", "order_ids": ["00123"],
        })
        self.assertEqual(self.statuses("shop-a")["m-none"], "awaiting_order")
        self.assertEqual(self.statuses("shop-a")["m-normal"], "normal")
        # 补号后立即按真实订单判定（excluded / normal）。
        with write_connection(self.path) as conn, immediate_transaction(conn):
            conn.execute("UPDATE watched_reviews SET order_id='00123' WHERE shop='shop-a' AND feed_id='m-none'")
            conn.execute("UPDATE watched_reviews SET main_order_id='00123' WHERE shop='shop-a' AND feed_id='m-normal'")
        self.assertEqual(self.statuses("shop-a")["m-none"], "excluded")
        self.assertEqual(self.statuses("shop-a")["m-normal"], "excluded")
        # 主评补号后，追评继承并退出 awaiting_order。
        with write_connection(self.path) as conn, immediate_transaction(conn):
            conn.execute("UPDATE watched_reviews SET order_id='777' WHERE shop='shop-a' AND feed_id='m-none'")
        self.assertEqual(self.statuses("shop-a")["a-none"], "normal")
        # 移出名单立即恢复正常资格（不保留 excluded 缓存）。
        review_exclusions.update_exclusions(self.path, {
            "shop": "shop-a", "action": "remove", "order_ids": ["00123"],
        })
        self.assertEqual(set(self.statuses("shop-a").values()), {"normal"})

    def test_exact_string_match_preserves_leading_zeroes(self):
        self.add_review("shop-a", "plain-123", order_id="123")
        self.add_review("shop-a", "with-zero", order_id="0123")
        review_exclusions.update_exclusions(self.path, {
            "shop": "shop-a", "action": "add", "order_ids": ["123"],
        })
        statuses = self.statuses("shop-a")
        self.assertEqual(statuses["plain-123"], "excluded")
        self.assertEqual(statuses["with-zero"], "normal")
        review_exclusions.update_exclusions(self.path, {
            "shop": "shop-a", "action": "add", "order_ids": ["0123"],
        })
        self.assertEqual(self.statuses("shop-a")["with-zero"], "excluded")

    def test_alias_validation_and_embedding(self):
        for alias in ("", "r; DROP TABLE watched_reviews", "r.r", "1r", "r-1", None, 1):
            with self.subTest(alias=alias), self.assertRaises(ValueError):
                review_exclusions.order_status_sql(alias)
        expression = review_exclusions.order_status_sql("x")
        with read_connection(self.path) as conn:
            rows = conn.execute(
                f"SELECT x.feed_id, {expression} AS order_status FROM watched_reviews x "
                "WHERE x.shop='shop-a' ORDER BY x.feed_id"
            ).fetchall()
        self.assertEqual({row[1] for row in rows}, {"normal"})

    def test_expression_uses_primary_key_indexes(self):
        review_exclusions.update_exclusions(self.path, {
            "shop": "shop-a", "action": "add", "order_ids": ["00123"],
        })
        expression = review_exclusions.order_status_sql("r")
        with read_connection(self.path) as conn:
            plan = "\n".join(
                str(row[3]) for row in conn.execute(
                    f"EXPLAIN QUERY PLAN SELECT r.feed_id, {expression} FROM watched_reviews r "
                    f"WHERE r.shop='shop-a' AND {expression}='excluded'"
                )
            )
        self.assertIn("USING PRIMARY KEY (shop=? AND order_id=?)", plan)
        self.assertIn("USING PRIMARY KEY (shop=? AND feed_id=? AND rate_type=?)", plan)
        self.assertNotIn("SCAN ", plan)


class ExclusionsHttpTests(ExclusionBase):
    def setUp(self):
        super().setUp()
        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.make_handler(self.path))
        self.port = self.httpd.server_port
        self.thread = threading.Thread(
            target=self.httpd.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True
        )
        self.thread.start()
        self.addCleanup(self.httpd.server_close)
        self.addCleanup(self.thread.join, 2)
        self.addCleanup(self.httpd.shutdown)

    def request(self, path, body=None, *, raw=None, headers=None):
        conn = HTTPConnection("127.0.0.1", self.port, timeout=5)
        try:
            hdrs = {"Content-Type": "application/json", **(headers or {})}
            if raw is not None:
                conn.request("POST", path, body=raw, headers=hdrs)
            elif body is not None:
                conn.request("POST", path, body=json.dumps(body), headers=hdrs)
            else:
                conn.request("GET", path, headers=hdrs)
            response = conn.getresponse()
            payload = response.read()
            try:
                data = json.loads(payload)
            except ValueError:
                data = payload
            return response.status, data
        finally:
            conn.close()

    def test_http_get_and_post_crud(self):
        status, data = self.request("/api/reviews/exclusions?shop=shop-a")
        self.assertEqual((status, data), (200, {"shop": "shop-a", "order_ids": []}))
        status, data = self.request("/api/reviews/exclusions", {
            "shop": "shop-a", "action": "add", "order_ids": [" 00123 ", "456", "00123"],
        })
        self.assertEqual(status, 200)
        self.assertEqual(data, {"shop": "shop-a", "order_ids": ["00123", "456"], "changed": 2})
        self.assertEqual(set(data), {"shop", "order_ids", "changed"})
        self.assertEqual(self.request("/api/reviews/exclusions?shop=shop-a")[1],
                         {"shop": "shop-a", "order_ids": ["00123", "456"]})
        # 幂等
        self.assertEqual(self.request("/api/reviews/exclusions", {
            "shop": "shop-a", "action": "add", "order_ids": ["456"],
        })[1]["changed"], 0)
        # 店铺隔离
        self.assertEqual(self.request("/api/reviews/exclusions", {
            "shop": "shop-b", "action": "add", "order_ids": ["789"],
        })[1], {"shop": "shop-b", "order_ids": ["789"], "changed": 1})
        self.assertEqual(self.request("/api/reviews/exclusions?shop=shop-a")[1]["order_ids"], ["00123", "456"])
        self.assertEqual(self.request("/api/reviews/exclusions", {
            "shop": "shop-a", "action": "remove", "order_ids": ["00123", "999"],
        })[1], {"shop": "shop-a", "order_ids": ["456"], "changed": 1})
        self.assertEqual(self.request("/api/reviews/exclusions?shop=shop-b")[1]["order_ids"], ["789"])
        # 响应只暴露必要字段，不返回 created_at 等内部信息。
        self.assertEqual(set(self.request("/api/reviews/exclusions?shop=shop-a")[1]), {"shop", "order_ids"})

    def test_http_invalid_queries_and_bodies(self):
        for query in ("", "shop=", "shop=shop-a&shop=shop-b", "shop=shop-a&extra=1",
                      "shop=%20shop-a", "shop=shop-a%0A", "shop=%FF"):
            with self.subTest(query=query):
                self.assertEqual(self.request("/api/reviews/exclusions?" + query)[0], 400)
        invalid_bodies = [
            {}, [], {"shop": "shop-a", "action": "add"},
            {"shop": "shop-a", "action": "add", "order_ids": [], "extra": 1},
            {"shop": "", "action": "add", "order_ids": ["1"]},
            {"shop": "shop-a", "action": "bad", "order_ids": ["1"]},
            {"shop": "shop-a", "action": "add", "order_ids": []},
            {"shop": "shop-a", "action": "add", "order_ids": ["1"] * 501},
            {"shop": "shop-a", "action": "add", "order_ids": ["1" * 33]},
            {"shop": "shop-a", "action": "add", "order_ids": [1]},
            {"shop": "shop-a", "action": "add", "order_ids": ["123", "bad"]},
        ]
        for body in invalid_bodies:
            with self.subTest(body=body):
                self.assertEqual(self.request("/api/reviews/exclusions", body)[0], 400)
        self.assertEqual(self.request("/api/reviews/exclusions", raw=b"{broken")[0], 400)
        self.assertEqual(self.request("/api/reviews/exclusions?shop=shop-a", {
            "shop": "shop-a", "action": "add", "order_ids": ["1"],
        })[0], 400)
        self.assertEqual(self.request("/api/reviews/exclusions?shop=shop-a")[1]["order_ids"], [])

    def test_http_rejects_oversized_body(self):
        conn = HTTPConnection("127.0.0.1", self.port, timeout=5)
        try:
            conn.putrequest("POST", "/api/reviews/exclusions")
            conn.putheader("Content-Type", "application/json")
            conn.putheader("Content-Length", "131073")
            conn.endheaders()
            response = conn.getresponse()
            self.assertEqual(response.status, 400)
            response.read()
        finally:
            conn.close()
        # 合法但较大的 500 项请求仍可接受。
        ids = [f"{i:04d}" for i in range(500)]
        status, data = self.request("/api/reviews/exclusions", {
            "shop": "shop-a", "action": "add", "order_ids": ids,
        })
        self.assertEqual((status, data["changed"]), (200, 500))

    def test_http_same_origin_write_protection(self):
        origin = f"http://127.0.0.1:{self.port}"
        body = {"shop": "shop-a", "action": "add", "order_ids": ["123"]}
        for headers in (
            {"Origin": "http://evil.example"},
            {"Origin": "null"},
            {"Origin": "not a url"},
            {"Sec-Fetch-Site": "cross-site"},
            {"Sec-Fetch-Site": "same-site", "Origin": origin},
        ):
            with self.subTest(headers=headers):
                status, data = self.request("/api/reviews/exclusions", body, headers=headers)
                self.assertEqual(status, 403)
                self.assertIn("error", data)
        self.assertEqual(self.request("/api/reviews/exclusions?shop=shop-a")[1]["order_ids"], [])
        for headers in (
            {"Origin": origin},
            {"Origin": origin, "Sec-Fetch-Site": "same-origin"},
            {"Sec-Fetch-Site": "none"},
        ):
            with self.subTest(headers=headers):
                status, _ = self.request("/api/reviews/exclusions", body, headers=headers)
                self.assertEqual(status, 200)
        self.assertEqual(self.request("/api/reviews/exclusions?shop=shop-a")[1]["order_ids"], ["123"])
        # 同源校验只作用于新名单 POST，其他既有 POST 路由不受影响。
        status, data = self.request(
            "/api/reviews/config",
            {"shop": "shop-a", "enabled": True},
            headers={"Origin": "http://evil.example"},
        )
        self.assertEqual(status, 200)
        self.assertTrue(data["enabled"])

    def test_http_add_then_immediate_remove_does_not_resurrect_events(self):
        self.add_item()
        self.add_review("shop-a", "hit", order_id="123")
        with write_connection(self.path) as conn, immediate_transaction(conn):
            conn.execute("""
                INSERT INTO review_alert_events(shop,feed_id,rate_type,detected_at,silent_reason,
                    batch_key,alert_reason)
                VALUES('shop-a','hit','main','2026-01-01T00:00:00.000000+08:00',NULL,'b1','non_positive')
            """)
        self.assertEqual(self.request("/api/reviews/exclusions", {
            "shop": "shop-a", "action": "add", "order_ids": ["123"],
        })[0], 200)
        self.assertEqual(self.sql(
            "SELECT silent_reason FROM review_alert_events WHERE shop='shop-a' AND feed_id='hit'"
        ), [("excluded",)])
        self.assertEqual(self.request("/api/reviews/exclusions", {
            "shop": "shop-a", "action": "remove", "order_ids": ["123"],
        })[0], 200)
        self.assertEqual(self.sql(
            "SELECT silent_reason FROM review_alert_events WHERE shop='shop-a' AND feed_id='hit'"
        ), [("excluded",)])


class ListReviewsIntegrationTests(ExclusionBase):
    """Cross-check that list_reviews exposes the helper's statuses and filters."""

    def setUp(self):
        super().setUp()
        self.add_item()
        self.add_review("shop-a", "normal-1", order_id="111", sentiment="non_positive",
                        sort_at="2026-01-03T00:00:00.000000+08:00")
        self.add_review("shop-a", "excluded-1", order_id="222", sentiment="non_positive",
                        sort_at="2026-01-02T00:00:00.000000+08:00")
        self.add_review("shop-a", "awaiting-1", sentiment="non_positive",
                        sort_at="2026-01-01T00:00:00.000000+08:00")
        self.add_review("shop-a", "excluded-handled", order_id="222", handled_at="2026-01-01T00:00:00+08:00",
                        sentiment="non_positive", sort_at="2025-12-31T00:00:00.000000+08:00")

    def test_list_reviews_filters_and_keeps_original_rows(self):
        review_exclusions.update_exclusions(self.path, {
            "shop": "shop-a", "action": "add", "order_ids": ["222"],
        })
        all_page = reviews.list_reviews(self.path, {"shop": ["shop-a"], "filter": ["all"], "handled": ["all"]})
        by_id = {item["feed_id"]: item for item in all_page["items"]}
        self.assertEqual(by_id["normal-1"]["order_status"], "normal")
        self.assertEqual(by_id["excluded-1"]["order_status"], "excluded")
        self.assertEqual(by_id["excluded-handled"]["order_status"], "excluded")
        self.assertEqual(by_id["awaiting-1"]["order_status"], "awaiting_order")
        # excluded / awaiting_order 专属筛选默认 handled=all 时都能看到原评价与处理状态。
        excluded = reviews.list_reviews(self.path, {
            "shop": ["shop-a"], "filter": ["excluded"], "handled": ["all"],
        })
        self.assertEqual({item["feed_id"] for item in excluded["items"]},
                         {"excluded-1", "excluded-handled"})
        self.assertTrue(next(i for i in excluded["items"] if i["feed_id"] == "excluded-handled")["handled"])
        awaiting = reviews.list_reviews(self.path, {
            "shop": ["shop-a"], "filter": ["awaiting_order"], "handled": ["all"],
        })
        self.assertEqual([item["feed_id"] for item in awaiting["items"]], ["awaiting-1"])
        # 待办计数和待处理筛选不含 excluded / awaiting_order。
        actionable = reviews.list_reviews(self.path, {
            "shop": ["shop-a"], "filter": ["actionable"], "handled": ["all"],
        })
        self.assertEqual([item["feed_id"] for item in actionable["items"]], ["normal-1"])
        self.assertEqual(actionable["counts"]["unhandled_non_positive"], 1)
        self.assertEqual(all_page["counts"]["unhandled_actionable"], 1)


if __name__ == "__main__":
    unittest.main()
