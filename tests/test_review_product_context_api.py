"""Offline tests for per-shop watched-item product context API and schema.

All shops, items and text are synthetic.  Tests use temporary SQLite databases
and a local ephemeral HTTP server; no real database, AI, network or port 4320
service is touched.
"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer
import json
from pathlib import Path
import sqlite3
import tempfile
import threading
import unittest
from urllib.parse import quote, urlencode

from miao import review_product_context, schema, server
from miao.db import immediate_transaction, read_connection, write_connection

SHOP = "合成旗舰店"
SHOP_B = "另一合成店"
SHOP_C = "未上架合成店"
ITEM = "1001"
ITEM_B = "1002"
ITEM_DISABLED = "2001"


class ProductContextBase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / "miao.sqlite"
        with write_connection(self.path) as conn:
            schema.ensure_miao_schema(conn)

    def sql(self, query, params=()):
        with read_connection(self.path) as conn:
            return [tuple(row) for row in conn.execute(query, params)]

    def add_item(self, shop=SHOP, item_id=ITEM, enabled=1, title="合成商品"):
        with write_connection(self.path) as conn, immediate_transaction(conn):
            conn.execute(
                "INSERT OR REPLACE INTO watched_items(shop,item_id,title,enabled,added_at) "
                "VALUES(?,?,?,?,'2026-01-01T00:00:00+08:00')",
                (shop, item_id, title, enabled),
            )

    def add_review(self, shop=SHOP, feed_id="feed-1", item_id=ITEM):
        with write_connection(self.path) as conn, immediate_transaction(conn):
            conn.execute(
                """
                INSERT INTO watched_reviews(shop,feed_id,rate_type,item_id,content,labels_json,
                    media_json,first_seen_at,last_seen_at,sort_at,sentiment)
                VALUES(?,?,'main',?,?, '[]','[]','t','t','2026-01-01T00:00:00.000000+08:00','non_positive')
                """,
                (shop, feed_id, item_id, "合成评价"),
            )

    def context_row(self, shop=SHOP, item_id=ITEM):
        rows = self.sql(
            "SELECT shop, item_id, strengths, weaknesses FROM review_product_context "
            "WHERE shop=? AND item_id=?",
            (shop, item_id),
        )
        return rows[0] if rows else None

    def get(self, shop=SHOP, item_id=ITEM):
        return review_product_context.get_product_context(
            self.path, {"shop": [shop], "item_id": [item_id]}
        )

    def save(self, strengths="", weaknesses="", *, shop=SHOP, item_id=ITEM):
        return review_product_context.update_product_context(self.path, {
            "shop": shop, "item_id": item_id,
            "strengths": strengths, "weaknesses": weaknesses,
        })


class ProductContextSchemaTests(ProductContextBase):
    def test_fresh_schema_creates_table_idempotently(self):
        with write_connection(self.path) as conn:
            schema.ensure_miao_schema(conn)
            schema.ensure_miao_schema(conn)
        columns = self.sql("PRAGMA table_info(review_product_context)")
        self.assertEqual(
            [(row[1], row[2], row[3], row[5]) for row in columns],
            [
                ("shop", "TEXT", 0, 1),
                ("item_id", "TEXT", 0, 2),
                ("strengths", "TEXT", 1, 0),
                ("weaknesses", "TEXT", 1, 0),
            ],
        )
        self.assertEqual(self.sql("PRAGMA user_version")[0][0], schema.SCHEMA_VERSION)
        self.assertEqual(self.sql("SELECT COUNT(*) FROM review_product_context")[0][0], 0)

        with write_connection(self.path) as conn:
            for bad in ((None, "x"), ("x", None)):
                with self.subTest(bad=bad), self.assertRaises(sqlite3.IntegrityError):
                    conn.execute(
                        "INSERT INTO review_product_context(shop,item_id,strengths,weaknesses) "
                        "VALUES('s','i',?,?)",
                        bad,
                    )
            conn.execute(
                "INSERT INTO review_product_context(shop,item_id,strengths,weaknesses) "
                "VALUES('s','i','a','b')"
            )
            with self.assertRaises(sqlite3.IntegrityError):
                conn.execute(
                    "INSERT INTO review_product_context(shop,item_id,strengths,weaknesses) "
                    "VALUES('s','i','c','d')"
                )
            conn.execute(
                "INSERT INTO review_product_context(shop,item_id,strengths,weaknesses) "
                "VALUES('s','j','c','d')"
            )
            conn.execute(
                "INSERT INTO review_product_context(shop,item_id,strengths,weaknesses) "
                "VALUES('t','i','e','f')"
            )
        self.assertEqual(self.sql("SELECT COUNT(*) FROM review_product_context")[0][0], 3)

    def test_old_v7_database_without_table_is_repaired_without_losing_data(self):
        self.add_item()
        self.add_review()
        with write_connection(self.path) as conn, immediate_transaction(conn):
            conn.execute(
                "INSERT INTO review_order_exclusions(shop,order_id,created_at) VALUES(?,?,?)",
                (SHOP, "123", "t"),
            )
            conn.execute("DROP TABLE review_product_context")
        self.assertFalse(self.sql(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='review_product_context'"
        ))
        with write_connection(self.path) as conn:
            schema.ensure_miao_schema(conn)
            schema.ensure_miao_schema(conn)
        self.assertEqual(self.sql("PRAGMA user_version")[0][0], schema.SCHEMA_VERSION)
        self.assertEqual(self.sql("SELECT COUNT(*) FROM watched_reviews")[0][0], 1)
        self.assertEqual(
            self.sql("SELECT order_id FROM review_order_exclusions WHERE shop=?", (SHOP,)),
            [("123",)],
        )
        self.assertEqual(self.get(), {
            "shop": SHOP, "item_id": ITEM, "strengths": "", "weaknesses": "",
        })
        self.save("风力很大", "噪音偏大")
        with write_connection(self.path) as conn:
            schema.ensure_miao_schema(conn)
        self.assertEqual(self.context_row(), (SHOP, ITEM, "风力很大", "噪音偏大"))

    def test_old_v5_database_upgrades_and_gets_table(self):
        old_path = Path(self.tmp.name) / "v5.sqlite"
        with write_connection(old_path) as conn:
            with immediate_transaction(conn):
                schema._migrate_initial(conn)
                schema._run_schema(conn, schema.REVIEW_SCHEMA)
                schema._run_schema(conn, schema.REVIEW_BINDING_SCHEMA)
                schema._run_schema(conn, schema.REVIEW_SENTIMENT_SCHEMA)
                schema._run_schema(conn, schema.REVIEW_SOURCE_SCHEMA)
                conn.execute("PRAGMA user_version=5")
                conn.execute(
                    "INSERT INTO watched_items(shop,item_id,enabled,added_at) VALUES(?,?,1,'t')",
                    (SHOP, ITEM),
                )
                conn.execute("""
                    INSERT INTO watched_reviews(shop,feed_id,rate_type,item_id,order_id,labels_json,
                        media_json,first_seen_at,last_seen_at,sort_at,sentiment)
                    VALUES(?,'legacy','main',?,'77','[]','[]','t','t','t','pending')
                """, (SHOP, ITEM))
        with write_connection(old_path) as conn:
            schema.ensure_miao_schema(conn)
            schema.ensure_miao_schema(conn)
        with read_connection(old_path) as conn:
            self.assertEqual(conn.execute("PRAGMA user_version").fetchone()[0], schema.SCHEMA_VERSION)
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM watched_reviews").fetchone()[0], 1)
            self.assertEqual(
                conn.execute(
                    "SELECT COUNT(*) FROM sqlite_master WHERE type='table' "
                    "AND name='review_product_context'"
                ).fetchone()[0],
                1,
            )
        result = review_product_context.update_product_context(old_path, {
            "shop": SHOP, "item_id": ITEM, "strengths": "优点", "weaknesses": "缺点",
        })
        self.assertEqual(result["strengths"], "优点")
        self.assertEqual(
            review_product_context.get_product_context(
                old_path, {"shop": [SHOP], "item_id": [ITEM]}
            )["weaknesses"],
            "缺点",
        )


class ProductContextStoreTests(ProductContextBase):
    def test_save_read_update_clear_and_trim_multiline(self):
        self.add_item()
        self.assertEqual(self.get(), {
            "shop": SHOP, "item_id": ITEM, "strengths": "", "weaknesses": "",
        })
        saved = self.save("  风力很大\n续航久  ", "\n噪音偏大\t")
        self.assertEqual(saved, {
            "shop": SHOP, "item_id": ITEM,
            "strengths": "风力很大\n续航久", "weaknesses": "噪音偏大",
        })
        self.assertEqual(self.get(), saved)
        self.assertEqual(self.context_row(), (SHOP, ITEM, "风力很大\n续航久", "噪音偏大"))

        # 单边留空仍保留另一侧；两边都留空即清除记录。
        self.assertEqual(self.save("  只留优点  ", "   "), {
            "shop": SHOP, "item_id": ITEM, "strengths": "只留优点", "weaknesses": "",
        })
        self.assertEqual(self.context_row(), (SHOP, ITEM, "只留优点", ""))
        self.assertEqual(self.save("", "只留劣势"), {
            "shop": SHOP, "item_id": ITEM, "strengths": "", "weaknesses": "只留劣势",
        })
        self.assertEqual(self.save(" \n\t ", ""), {
            "shop": SHOP, "item_id": ITEM, "strengths": "", "weaknesses": "",
        })
        self.assertIsNone(self.context_row())
        self.assertEqual(self.get(), {
            "shop": SHOP, "item_id": ITEM, "strengths": "", "weaknesses": "",
        })
        # 重复清空幂等。
        self.assertEqual(self.save("", ""), {
            "shop": SHOP, "item_id": ITEM, "strengths": "", "weaknesses": "",
        })
        self.assertIsNone(self.context_row())

    def test_shop_and_item_isolation_and_enabled_scope(self):
        self.add_item(SHOP, ITEM)
        self.add_item(SHOP, ITEM_B)
        self.add_item(SHOP_B, ITEM)
        self.add_item(SHOP, ITEM_DISABLED, enabled=0)
        self.save("A-强", "A-弱")
        self.save("B-强", "B-弱", shop=SHOP_B)
        self.save("A2-强", "A2-弱", item_id=ITEM_B)
        self.assertEqual(self.get(), {
            "shop": SHOP, "item_id": ITEM, "strengths": "A-强", "weaknesses": "A-弱",
        })
        self.assertEqual(self.get(SHOP_B, ITEM), {
            "shop": SHOP_B, "item_id": ITEM, "strengths": "B-强", "weaknesses": "B-弱",
        })
        self.assertEqual(self.get(SHOP, ITEM_B), {
            "shop": SHOP, "item_id": ITEM_B, "strengths": "A2-强", "weaknesses": "A2-弱",
        })
        self.assertEqual(set(self.sql(
            "SELECT shop,item_id,strengths,weaknesses FROM review_product_context"
        )), {
            (SHOP, ITEM, "A-强", "A-弱"),
            (SHOP, ITEM_B, "A2-强", "A2-弱"),
            (SHOP_B, ITEM, "B-强", "B-弱"),
        })
        # 停用关注商品、未关注商品、另一家店没有的关注商品均不允许读写。
        for shop, item_id in ((SHOP, ITEM_DISABLED), (SHOP, "9999"), (SHOP_C, ITEM)):
            with self.subTest(shop=shop, item_id=item_id):
                with self.assertRaises(ValueError):
                    self.get(shop, item_id)
                with self.assertRaises(ValueError):
                    self.save("x", "y", shop=shop, item_id=item_id)
        self.assertEqual(self.sql("SELECT COUNT(*) FROM review_product_context")[0][0], 3)

    def test_boundaries_and_invalid_inputs_never_write(self):
        self.add_item()
        self.save("基线", "基线弱")
        exact = "优" * 500
        multiline = "行" * 249 + "\n" + "行" * 250
        self.assertEqual(len(multiline), 500)
        self.save("  " + exact + "  ", "\n" + multiline + "\t")
        self.assertEqual(self.get()["strengths"], exact)
        self.assertEqual(self.get()["weaknesses"], multiline)
        # 内部全角空格、emoji 属合法文本。
        self.save("风力\u3000很大 👍", "噪音\u3000偏大")
        self.assertEqual(self.get()["strengths"], "风力\u3000很大 👍")
        composed = "维修方便 👩‍🔧\n家庭适用 👨‍👩‍👧‍👦\n彩虹 🏳️‍🌈"
        self.save(composed, "1️⃣ 档位清晰 ❤️")
        self.assertEqual(self.get()["strengths"], composed)
        self.assertEqual(self.get()["weaknesses"], "1️⃣ 档位清晰 ❤️")

        base = {"shop": SHOP, "item_id": ITEM, "strengths": "新", "weaknesses": "新弱"}
        invalid_bodies = [
            None, [], "x", 1, True,
            {}, {"shop": SHOP, "item_id": ITEM},
            {**base, "extra": ""},
            {**base, "shop": ""}, {**base, "shop": " " + SHOP}, {**base, "shop": SHOP + "\n"},
            {**base, "shop": "店" * 161}, {**base, "shop": 1}, {**base, "shop": None},
            {**base, "item_id": ""}, {**base, "item_id": ITEM + " "}, {**base, "item_id": "1" * 161},
            {**base, "item_id": 1001},
            {**base, "strengths": 1}, {**base, "strengths": None}, {**base, "strengths": True},
            {**base, "strengths": ["x"]}, {**base, "weaknesses": {}},
            {**base, "strengths": "x" * 501}, {**base, "weaknesses": "弱" * 501},
            {**base, "strengths": "a\x00b"}, {**base, "strengths": "a\x0bb"},
            {**base, "weaknesses": "\ufeffx"}, {**base, "strengths": "\ud800"},
            {**base, "strengths": "a\x0cb"}, {**base, "strengths": "a\u200bb"},
            {**base, "weaknesses": "a\u202eb"}, {**base, "strengths": "\uffff"},
            {**base, "shop": "\ud800"},
        ]
        for body in invalid_bodies:
            with self.subTest(body=body):
                with self.assertRaises(ValueError):
                    review_product_context.update_product_context(self.path, body)
        self.assertEqual(self.context_row(), (SHOP, ITEM, composed, "1️⃣ 档位清晰 ❤️"))

        invalid_args = [
            None, [], "x", {}, {"shop": [SHOP]}, {"item_id": [ITEM]},
            {"shop": [SHOP], "item_id": [ITEM], "extra": [""]},
            {"shop": [SHOP, SHOP], "item_id": [ITEM]},
            {"shop": [SHOP], "item_id": [ITEM, ITEM]},
            {"shop": [], "item_id": [ITEM]}, {"shop": [""], "item_id": [ITEM]},
            {"shop": [1], "item_id": [ITEM]}, {"shop": [None], "item_id": [ITEM]},
            {"shop": [" " + SHOP], "item_id": [ITEM]},
            {"shop": ["店" * 161], "item_id": [ITEM]},
            {"shop": [SHOP], "item_id": ["\ud800"]},
        ]
        for args in invalid_args:
            with self.subTest(args=args):
                with self.assertRaises(ValueError):
                    review_product_context.get_product_context(self.path, args)

    def test_save_does_not_modify_reviews_or_other_tables(self):
        self.add_item()
        self.add_review()
        with write_connection(self.path) as conn, immediate_transaction(conn):
            conn.execute(
                "INSERT INTO review_order_exclusions(shop,order_id,created_at) VALUES(?,?,?)",
                (SHOP, "123", "t"),
            )
        reviews_before = self.sql("SELECT * FROM watched_reviews ORDER BY shop, feed_id, rate_type")
        exclusions_before = self.sql("SELECT * FROM review_order_exclusions ORDER BY shop, order_id")
        self.save("优点", "劣势")
        self.save("", "")
        self.assertEqual(
            self.sql("SELECT * FROM watched_reviews ORDER BY shop, feed_id, rate_type"),
            reviews_before,
        )
        self.assertEqual(
            self.sql("SELECT * FROM review_order_exclusions ORDER BY shop, order_id"),
            exclusions_before,
        )

    def test_concurrent_writes_keep_strengths_and_weaknesses_paired(self):
        self.add_item()
        pairs = [(f"强{i}", f"弱{i}") for i in range(24)]

        def write(pair):
            return self.save(pair[0], pair[1])

        def read(_):
            data = self.get()
            return data["strengths"], data["weaknesses"]

        with ThreadPoolExecutor(max_workers=8) as pool:
            writes = list(pool.map(write, pairs))
            reads = list(pool.map(read, range(24)))
        self.assertEqual(len(writes), len(pairs))
        for strengths, weaknesses in reads:
            if strengths or weaknesses:
                index = strengths.removeprefix("强")
                self.assertEqual(weaknesses, f"弱{index}")
        final = self.get()
        self.assertIn((final["strengths"], final["weaknesses"]), set(pairs))


class ProductContextHttpTests(ProductContextBase):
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

    def path_for(self, shop=SHOP, item_id=ITEM):
        return "/api/reviews/product-context?" + urlencode({"shop": shop, "item_id": item_id})

    def test_review_cards_include_enabled_products_even_without_reviews(self):
        self.add_item()
        self.add_item(item_id=ITEM_B)
        self.add_item(shop=SHOP_B)
        self.save("风力很大", "线短")
        self.save("异店", shop=SHOP_B)
        self.add_item(item_id=ITEM_DISABLED)
        self.save("已停用", item_id=ITEM_DISABLED)
        self.add_item(item_id=ITEM_DISABLED, enabled=0)
        url = "/api/reviews?" + urlencode({"shop": SHOP, "item_id": ITEM_B})
        status, data = self.request(url)
        self.assertEqual(status, 200)
        self.assertEqual(data["items"], [])
        self.assertEqual(data["product_contexts"], {ITEM: {"strengths": "风力很大", "weaknesses": "线短"}})
        self.save()
        self.assertEqual(self.request(url)[1]["product_contexts"], {})

    def test_http_get_post_roundtrip_clear_and_isolation(self):
        self.add_item(SHOP, ITEM)
        self.add_item(SHOP, ITEM_B)
        self.add_item(SHOP_B, ITEM)
        path = self.path_for()
        status, data = self.request(path)
        self.assertEqual((status, data), (200, {
            "shop": SHOP, "item_id": ITEM, "strengths": "", "weaknesses": "",
        }))
        self.assertEqual(set(data), {"shop", "item_id", "strengths", "weaknesses"})
        body = {
            "shop": SHOP, "item_id": ITEM,
            "strengths": "  风力很大\n续航久  ", "weaknesses": "噪音偏大",
        }
        status, data = self.request("/api/reviews/product-context", body)
        self.assertEqual(status, 200)
        self.assertEqual(data, {
            "shop": SHOP, "item_id": ITEM,
            "strengths": "风力很大\n续航久", "weaknesses": "噪音偏大",
        })
        self.assertEqual(self.request(path)[1], data)
        self.assertEqual(self.context_row(), (SHOP, ITEM, "风力很大\n续航久", "噪音偏大"))

        self.assertEqual(self.request("/api/reviews/product-context", {
            "shop": SHOP_B, "item_id": ITEM, "strengths": "另一店", "weaknesses": "",
        })[1], {
            "shop": SHOP_B, "item_id": ITEM, "strengths": "另一店", "weaknesses": "",
        })
        self.assertEqual(self.request("/api/reviews/product-context", {
            "shop": SHOP, "item_id": ITEM_B, "strengths": "", "weaknesses": "另一商品",
        })[1], {
            "shop": SHOP, "item_id": ITEM_B, "strengths": "", "weaknesses": "另一商品",
        })
        self.assertEqual(self.request(path)[1]["strengths"], "风力很大\n续航久")
        self.assertEqual(self.request(self.path_for(SHOP_B, ITEM))[1]["strengths"], "另一店")
        self.assertEqual(self.request(self.path_for(SHOP, ITEM_B))[1]["weaknesses"], "另一商品")

        status, data = self.request("/api/reviews/product-context", {
            "shop": SHOP, "item_id": ITEM, "strengths": " \n ", "weaknesses": "",
        })
        self.assertEqual((status, data), (200, {
            "shop": SHOP, "item_id": ITEM, "strengths": "", "weaknesses": "",
        }))
        self.assertIsNone(self.context_row())
        self.assertEqual(self.request(path)[1]["strengths"], "")
        self.assertEqual(self.context_row(SHOP_B, ITEM), (SHOP_B, ITEM, "另一店", ""))
        self.assertEqual(self.context_row(SHOP, ITEM_B), (SHOP, ITEM_B, "", "另一商品"))

    def test_http_rejects_invalid_and_repeated_queries(self):
        self.add_item(SHOP, ITEM)
        self.add_item(SHOP, ITEM_DISABLED, enabled=0)
        q_shop, q_item = quote(SHOP, safe=""), quote(ITEM, safe="")
        q_shop_b, q_shop_c = quote(SHOP_B, safe=""), quote(SHOP_C, safe="")
        bad_queries = [
            "", "shop=" + q_shop, "item_id=" + q_item,
            "shop=&item_id=", "shop=&item_id=" + q_item, "shop=" + q_shop + "&item_id=",
            "shop=" + q_shop + "&item_id=" + q_item + "&extra=1",
            "shop=" + q_shop + "&shop=" + q_shop + "&item_id=" + q_item,
            "shop=" + q_shop + "&item_id=" + q_item + "&item_id=" + quote(ITEM_B),
            "shop=%20" + q_shop + "&item_id=" + q_item,
            "shop=" + q_shop + "%0A&item_id=" + q_item,
            "shop=" + q_shop + "&item_id=%FF",
            "shop=%FF&item_id=" + q_item,
            "shop=" + q_shop + "&item_id=" + ITEM_DISABLED,
            "shop=" + q_shop + "&item_id=9999",
            "shop=" + q_shop_c + "&item_id=" + q_item,
            "shop=" + q_shop_b + "&item_id=" + quote(ITEM_B),
        ]
        for query in bad_queries:
            with self.subTest(query=query):
                status, data = self.request("/api/reviews/product-context?" + query)
                self.assertEqual(status, 400)
                self.assertIn("error", data)
        self.assertEqual(self.sql("SELECT COUNT(*) FROM review_product_context")[0][0], 0)

    def test_http_accepts_composed_emoji_and_newlines(self):
        self.add_item(SHOP, ITEM)
        strengths = "维修方便 👩‍🔧\n家庭适用 👨‍👩‍👧‍👦\n彩虹 🏳️‍🌈"
        weaknesses = "1️⃣ 档位说明\n❤️ 外观"
        status, data = self.request("/api/reviews/product-context", {
            "shop": SHOP, "item_id": ITEM,
            "strengths": "  " + strengths + "  ",
            "weaknesses": weaknesses,
        })
        self.assertEqual(status, 200)
        self.assertEqual(data, {
            "shop": SHOP, "item_id": ITEM,
            "strengths": strengths, "weaknesses": weaknesses,
        })
        self.assertEqual(self.request(self.path_for())[1], data)
        self.assertEqual(self.context_row(), (SHOP, ITEM, strengths, weaknesses))

    def test_http_rejects_duplicate_json_keys_only_on_product_context(self):
        self.add_item(SHOP, ITEM)
        self.request("/api/reviews/product-context", {
            "shop": SHOP, "item_id": ITEM, "strengths": "基线", "weaknesses": "基线弱",
        })

        def raw_pairs(*pairs):
            return ("{" + ",".join(
                f"{json.dumps(key)}:{json.dumps(value)}" for key, value in pairs
            ) + "}").encode("utf-8")

        duplicates = [
            # 前一项非法、后一项合法：旧实现按 json.loads 后者覆盖后仍写入，必须整体拒绝。
            raw_pairs(
                ("shop", SHOP), ("item_id", ITEM),
                ("strengths", 123), ("strengths", "合法"), ("weaknesses", "弱"),
            ),
            raw_pairs(
                ("shop", SHOP), ("item_id", ITEM),
                ("strengths", "合法"), ("weaknesses", ["x"]), ("weaknesses", "弱"),
            ),
            raw_pairs(
                ("shop", 1), ("shop", SHOP), ("item_id", ITEM),
                ("strengths", "合法"), ("weaknesses", "弱"),
            ),
            raw_pairs(
                ("shop", SHOP), ("item_id", 1), ("item_id", ITEM),
                ("strengths", "合法"), ("weaknesses", "弱"),
            ),
            raw_pairs(
                ("shop", SHOP), ("item_id", ITEM),
                ("strengths", "A"), ("strengths", "B"), ("weaknesses", "弱"),
            ),
            raw_pairs(
                ("shop", SHOP), ("item_id", ITEM),
                ("strengths", "A"), ("weaknesses", "弱"), ("extra", 1), ("extra", 2),
            ),
            (
                '{"shop":' + json.dumps(SHOP) + ',"item_id":' + json.dumps(ITEM)
                + ',"strengths":"A","\\u0073trengths":"B","weaknesses":"弱"}'
            ).encode("utf-8"),
        ]
        for raw in duplicates:
            with self.subTest(raw=raw):
                status, data = self.request("/api/reviews/product-context", raw=raw)
                self.assertEqual(status, 400)
                self.assertIn("error", data)
        self.assertEqual(self.context_row(), (SHOP, ITEM, "基线", "基线弱"))

        # 重复键严格校验只作用于新商品语境 POST，既有 POST 路由保持原有 json.loads 行为。
        raw = ('{"shop":' + json.dumps(SHOP) + ',"enabled":false,"enabled":true}').encode("utf-8")
        status, data = self.request("/api/reviews/config", raw=raw)
        self.assertEqual(status, 200)
        self.assertTrue(data["enabled"])

    def test_http_rejects_invalid_bodies_and_oversized_body(self):
        self.add_item(SHOP, ITEM)
        self.add_item(SHOP, ITEM_DISABLED, enabled=0)
        self.request("/api/reviews/product-context", {
            "shop": SHOP, "item_id": ITEM, "strengths": "基线", "weaknesses": "基线弱",
        })
        base = {"shop": SHOP, "item_id": ITEM, "strengths": "新", "weaknesses": "新弱"}
        invalid_bodies = [
            {}, [], "x", 1, None,
            {**base, "extra": ""}, {"shop": SHOP, "item_id": ITEM},
            {**base, "shop": ""}, {**base, "shop": " " + SHOP}, {**base, "item_id": ITEM + "\n"},
            {**base, "shop": 1}, {**base, "item_id": 1001},
            {**base, "strengths": 1}, {**base, "strengths": None}, {**base, "strengths": True},
            {**base, "weaknesses": ["x"]}, {**base, "strengths": {}},
            {**base, "strengths": "x" * 501}, {**base, "weaknesses": "弱" * 501},
            {**base, "strengths": "a\x00b"}, {**base, "weaknesses": "\ufeffx"},
            {**base, "strengths": "\ud800"}, {**base, "strengths": "a\x0bb"},
            {**base, "weaknesses": "a\u200bb"}, {**base, "strengths": "a\u202eb"},
            {**base, "strengths": "\uffff"},
            {**base, "shop": SHOP, "item_id": ITEM_DISABLED},
            {**base, "shop": SHOP_B, "item_id": ITEM_B},
            {**base, "shop": SHOP_C, "item_id": ITEM},
        ]
        for body in invalid_bodies:
            with self.subTest(body=body):
                status, data = self.request("/api/reviews/product-context", body)
                self.assertEqual(status, 400)
                self.assertIn("error", data)
        self.assertEqual(self.request("/api/reviews/product-context", raw=b"{broken")[0], 400)
        self.assertEqual(
            self.request("/api/reviews/product-context", raw=b'{"shop":"\xff"}')[0], 400
        )
        self.assertEqual(self.request("/api/reviews/product-context", raw=b"")[0], 400)
        self.assertEqual(self.request(self.path_for(), base)[0], 400)
        self.assertEqual(self.context_row(), (SHOP, ITEM, "基线", "基线弱"))

        # 合法边界：500 字整（含多行）接受。
        exact = "优" * 250 + "\n" + "优" * 249
        status, data = self.request("/api/reviews/product-context", {
            "shop": SHOP, "item_id": ITEM, "strengths": "  " + exact + "  ", "weaknesses": "弱" * 500,
        })
        self.assertEqual(status, 200)
        self.assertEqual(data["strengths"], exact)
        self.assertEqual(data["weaknesses"], "弱" * 500)

        conn = HTTPConnection("127.0.0.1", self.port, timeout=5)
        try:
            conn.putrequest("POST", "/api/reviews/product-context")
            conn.putheader("Content-Type", "application/json")
            conn.putheader("Content-Length", "131073")
            conn.endheaders()
            response = conn.getresponse()
            self.assertEqual(response.status, 400)
            response.read()
        finally:
            conn.close()

    def test_http_same_origin_write_protection_and_existing_routes(self):
        self.add_item(SHOP, ITEM)
        origin = f"http://127.0.0.1:{self.port}"
        body = {"shop": SHOP, "item_id": ITEM, "strengths": "同源", "weaknesses": "允许"}
        for headers in (
            {"Origin": "http://evil.example"},
            {"Origin": "null"},
            {"Origin": "not a url"},
            {"Origin": origin, "Sec-Fetch-Site": "cross-site"},
            {"Origin": origin, "Sec-Fetch-Site": "same-site"},
            {"Sec-Fetch-Site": "cross-site"},
        ):
            with self.subTest(headers=headers):
                status, data = self.request("/api/reviews/product-context", body, headers=headers)
                self.assertEqual(status, 403)
                self.assertIn("error", data)
        self.assertIsNone(self.context_row())
        for headers in (
            {"Origin": origin},
            {"Origin": origin, "Sec-Fetch-Site": "same-origin"},
            {"Sec-Fetch-Site": "none"},
            {},
        ):
            with self.subTest(headers=headers):
                status, data = self.request("/api/reviews/product-context", body, headers=headers)
                self.assertEqual(status, 200)
                self.assertEqual(data["strengths"], "同源")
        self.assertEqual(self.context_row(), (SHOP, ITEM, "同源", "允许"))
        # GET 读接口不受同源写保护影响。
        self.assertEqual(
            self.request(self.path_for(), headers={"Origin": "http://evil.example"})[0], 200
        )
        # 既有评价配置写接口行为保持不变（不会被新路由的跨源校验误伤）。
        status, data = self.request(
            "/api/reviews/config",
            {"shop": SHOP, "enabled": True},
            headers={"Origin": "http://evil.example"},
        )
        self.assertEqual(status, 200)
        self.assertTrue(data["enabled"])

    def test_http_concurrent_posts_keep_pair_atomic(self):
        self.add_item()
        pairs = [(f"强{i}", f"弱{i}") for i in range(12)]

        def post(pair):
            status, data = self.request("/api/reviews/product-context", {
                "shop": SHOP, "item_id": ITEM, "strengths": pair[0], "weaknesses": pair[1],
            })
            return status, data

        with ThreadPoolExecutor(max_workers=6) as pool:
            results = list(pool.map(post, pairs))
        for status, data in results:
            self.assertEqual(status, 200)
            self.assertIn((data["strengths"], data["weaknesses"]), set(pairs))
        final = self.request(self.path_for())[1]
        self.assertIn((final["strengths"], final["weaknesses"]), set(pairs))


if __name__ == "__main__":
    unittest.main()
