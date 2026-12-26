"""补单成交渠道：存储、严格校验、HTTP 契约与旧库兼容迁移。"""
import http.client
import json
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import threading
import unittest
from urllib.parse import quote

from miao import db, schema, server, supplements

SHOP = "渠道测试店"
OTHER_SHOP = "其他渠道店"
LEGACY_SUPPLEMENTS_SCHEMA = """
CREATE TABLE supplement_orders (
    shop TEXT NOT NULL CHECK(length(trim(shop)) > 0),
    item_id TEXT NOT NULL CHECK(length(trim(item_id)) > 0),
    order_id TEXT NOT NULL CHECK(length(trim(order_id)) > 0),
    paid_at TEXT NOT NULL CHECK(
        paid_at GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]T[0-9][0-9]:[0-9][0-9]'
    ),
    amount NUMERIC NOT NULL CHECK(amount >= 0),
    units INTEGER NOT NULL CHECK(units > 0),
    buyers INTEGER NOT NULL CHECK(buyers IN (0, 1)),
    uv INTEGER NOT NULL CHECK(uv IN (0, 1)),
    PRIMARY KEY(shop, item_id, order_id)
) WITHOUT ROWID;
CREATE INDEX supplement_orders_shop_paid_at
    ON supplement_orders(shop, paid_at);
"""


def record(**overrides):
    base = {
        "shop": SHOP,
        "item_id": "101",
        "order_id": "ORDER-1",
        "paid_at": "2026-11-26T10:30",
        "amount": 199.5,
        "units": 2,
        "buyers": 1,
        "uv": 1,
    }
    base.update(overrides)
    return base


class SupplementChannelStorageTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.db_path = Path(tmp.name) / "miao.sqlite3"
        with db.write_connection(self.db_path) as conn:
            schema.ensure_miao_schema(conn)

    def test_default_channel_and_explicit_channels_round_trip(self):
        default = supplements.add_order(self.db_path, record())
        self.assertEqual(default["channel"], "none")
        supplements.add_order(self.db_path, record(order_id="ORDER-ZTC", channel="ztc"))
        supplements.add_order(self.db_path, record(order_id="ORDER-SEARCH", channel="search"))

        with db.read_connection(self.db_path) as conn:
            items = supplements.list_orders(conn, SHOP)
        self.assertEqual(
            {item["order_id"]: item["channel"] for item in items},
            {"ORDER-1": "none", "ORDER-ZTC": "ztc", "ORDER-SEARCH": "search"},
        )
        self.assertEqual(set(items[0]), {
            "shop", "item_id", "order_id", "paid_at", "amount", "units", "buyers", "uv", "channel",
        })

    def test_duplicate_add_never_overwrites_and_set_channel_is_explicit(self):
        supplements.add_order(self.db_path, record(channel="ztc"))
        for duplicate in (
            record(amount=300, units=3, buyers=0, uv=0),
            record(channel="search", amount=300, units=3),
            record(channel="none", amount=300, units=3),
        ):
            with self.subTest(duplicate=duplicate):
                with self.assertRaises(supplements.SupplementDuplicate):
                    supplements.add_order(self.db_path, duplicate)

        with db.read_connection(self.db_path) as conn:
            item = supplements.list_orders(conn, SHOP)[0]
        self.assertEqual(item["channel"], "ztc")
        self.assertEqual((item["amount"], item["units"], item["buyers"], item["uv"]),
                         (199.5, 2, 1, 1))

        # 新单未传 channel 默认 none。
        supplements.add_order(self.db_path, record(order_id="ORDER-NEW"))
        with db.read_connection(self.db_path) as conn:
            items = {row["order_id"]: row for row in supplements.list_orders(conn, SHOP)}
        self.assertEqual(items["ORDER-NEW"]["channel"], "none")
        self.assertEqual(items["ORDER-1"]["channel"], "ztc")

        # 已有记录只能通过显式 set_channel 修改渠道，其他字段保持不变。
        supplements.set_channel(self.db_path, {
            "shop": SHOP, "item_id": "101", "order_id": "ORDER-1", "channel": "search",
        })
        with db.read_connection(self.db_path) as conn:
            items = {row["order_id"]: row for row in supplements.list_orders(conn, SHOP)}
        self.assertEqual(items["ORDER-1"]["channel"], "search")
        self.assertEqual((items["ORDER-1"]["amount"], items["ORDER-1"]["units"]),
                         (199.5, 2))
        self.assertEqual(items["ORDER-NEW"]["channel"], "none")

    def test_validation_rejects_invalid_channel(self):
        invalid_channels = [
            "", " ", " ztc", "ztc ", "ZTC", "Search", "taobao", "None",
            None, 0, 1, True, False, ["ztc"], {"channel": "ztc"},
        ]
        for bad in invalid_channels:
            with self.subTest(channel=bad):
                with self.assertRaises(ValueError):
                    supplements.add_order(self.db_path, record(channel=bad))
        for bad in invalid_channels:
            with self.subTest(set_channel=bad):
                with self.assertRaises(ValueError):
                    supplements.validate_record(record(channel=bad))

        self.assertEqual(supplements.validate_record(record())["channel"], "none")
        with db.read_connection(self.db_path) as conn:
            self.assertEqual(supplements.list_orders(conn, SHOP), [])

    def test_database_check_constraint_rejects_unknown_channel(self):
        with db.write_connection(self.db_path) as conn:
            with self.assertRaises(sqlite3.IntegrityError):
                conn.execute(
                    """
                    INSERT INTO supplement_orders
                        (shop, item_id, order_id, paid_at, amount, units, buyers, uv, channel)
                    VALUES (?, '101', 'BAD', ?, 1, 1, 0, 0, 'taobao')
                    """,
                    (SHOP, "2026-11-26T10:30"),
                )
            with self.assertRaises(sqlite3.IntegrityError):
                conn.execute(
                    """
                    INSERT INTO supplement_orders
                        (shop, item_id, order_id, paid_at, amount, units, buyers, uv, channel)
                    VALUES (?, '101', 'NULL', ?, 1, 1, 0, 0, NULL)
                    """,
                    (SHOP, "2026-11-26T10:30"),
                )

    def test_set_channel_only_updates_existing_record(self):
        supplements.add_order(self.db_path, record(channel="ztc"))
        changed = supplements.set_channel(self.db_path, {
            "shop": SHOP, "item_id": "101", "order_id": "ORDER-1", "channel": "search",
        })
        self.assertEqual(changed, {
            "shop": SHOP, "item_id": "101", "order_id": "ORDER-1", "channel": "search",
        })
        with db.read_connection(self.db_path) as conn:
            item = supplements.list_orders(conn, SHOP)[0]
        self.assertEqual(item["channel"], "search")
        self.assertEqual((item["amount"], item["units"], item["buyers"], item["uv"]),
                         (199.5, 2, 1, 1))

        # 相同值幂等。
        supplements.set_channel(self.db_path, {
            "shop": SHOP, "item_id": "101", "order_id": "ORDER-1", "channel": "search",
        })

        # 不存在的记录不新增，返回错误。
        for payload in (
            {"shop": SHOP, "item_id": "101", "order_id": "NOPE", "channel": "ztc"},
            {"shop": OTHER_SHOP, "item_id": "101", "order_id": "ORDER-1", "channel": "ztc"},
        ):
            with self.subTest(payload=payload):
                with self.assertRaises(ValueError):
                    supplements.set_channel(self.db_path, payload)
        with db.read_connection(self.db_path) as conn:
            items = supplements.list_orders(conn, SHOP)
            self.assertEqual(len(items), 1)
            self.assertEqual(items[0]["channel"], "search")
            self.assertEqual(supplements.list_orders(conn, OTHER_SHOP), [])

        # 缺少或非法 channel 必须拒绝，且不改已有值。
        for bad in (
            {"shop": SHOP, "item_id": "101", "order_id": "ORDER-1"},
            {"shop": SHOP, "item_id": "101", "order_id": "ORDER-1", "channel": "taobao"},
            {"shop": SHOP, "item_id": "101", "order_id": "ORDER-1", "channel": None},
            {"shop": SHOP, "item_id": "101", "order_id": "ORDER-1", "channel": 1},
            {"shop": SHOP, "order_id": "ORDER-1", "channel": "ztc"},
        ):
            with self.subTest(payload=bad):
                with self.assertRaises(ValueError):
                    supplements.set_channel(self.db_path, bad)

        # 额外字段不影响合法的渠道修改。
        self.assertEqual(supplements.set_channel(self.db_path, {
            "shop": SHOP, "item_id": "101", "order_id": "ORDER-1",
            "channel": "ztc", "extra": 1,
        })["channel"], "ztc")

    def test_legacy_current_table_migrates_idempotently_and_preserves_rows(self):
        legacy_path = self.db_path.with_name("legacy-channel.sqlite3")
        with db.write_connection(legacy_path) as conn:
            schema.ensure_miao_schema(conn)
            conn.execute("DROP TABLE supplement_orders")
            conn.executescript(LEGACY_SUPPLEMENTS_SCHEMA)
            with db.immediate_transaction(conn):
                conn.execute(
                    """
                    INSERT INTO supplement_orders
                        (shop, item_id, order_id, paid_at, amount, units, buyers, uv)
                    VALUES (?, '101', 'OLD-1', '2026-11-26T10:30', 199.5, 2, 1, 0)
                    """,
                    (SHOP,),
                )
                conn.execute(
                    """
                    INSERT INTO supplement_orders
                        (shop, item_id, order_id, paid_at, amount, units, buyers, uv)
                    VALUES (?, '101', 'OLD-2', '2026-11-26T09:00', 88, 1, 0, 1)
                    """,
                    (SHOP,),
                )

            self.assertNotIn("channel", schema._columns(conn, "supplement_orders"))

            # 迁移前只读列表也不丢旧记录，渠道按默认 none 返回。
            with db.read_connection(legacy_path) as ro:
                before = supplements.list_orders(ro, SHOP)
            self.assertEqual([row["order_id"] for row in before], ["OLD-2", "OLD-1"])
            self.assertTrue(all(row["channel"] == "none" for row in before))

            schema.ensure_miao_schema(conn)
            schema.ensure_miao_schema(conn)
            self.assertEqual(conn.execute("PRAGMA user_version").fetchone()[0], schema.SCHEMA_VERSION)
            self.assertIn("channel", schema._columns(conn, "supplement_orders"))

        with db.read_connection(legacy_path) as conn:
            after = supplements.list_orders(conn, SHOP)
        self.assertEqual(after, before)
        self.assertEqual(after[1]["amount"], 199.5)
        self.assertEqual(after[1]["units"], 2)
        self.assertEqual((after[1]["buyers"], after[1]["uv"]), (1, 0))

        # 迁移后的旧记录可以正常切换渠道，其他字段不变。
        supplements.set_channel(legacy_path, {
            "shop": SHOP, "item_id": "101", "order_id": "OLD-1", "channel": "ztc",
        })
        with db.read_connection(legacy_path) as conn:
            rows = {row["order_id"]: row for row in supplements.list_orders(conn, SHOP)}
        self.assertEqual(rows["OLD-1"]["channel"], "ztc")
        self.assertEqual(rows["OLD-2"]["channel"], "none")
        self.assertEqual((rows["OLD-1"]["amount"], rows["OLD-1"]["units"]), (199.5, 2))

    def test_legacy_current_database_without_table_creates_channel_schema(self):
        legacy_path = self.db_path.with_name("legacy-empty.sqlite3")
        with db.write_connection(legacy_path) as conn:
            schema.ensure_miao_schema(conn)
            conn.execute("DROP TABLE supplement_orders")
            schema.ensure_miao_schema(conn)
            schema.ensure_miao_schema(conn)
            self.assertEqual(conn.execute("PRAGMA user_version").fetchone()[0], schema.SCHEMA_VERSION)
            self.assertIn("channel", schema._columns(conn, "supplement_orders"))
            self.assertEqual(supplements.list_orders(conn, SHOP), [])


class SupplementChannelHttpTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.db_path = Path(tmp.name) / "miao.sqlite3"
        srv = server.ThreadingHTTPServer(("127.0.0.1", 0), server.make_handler(self.db_path))
        self.addCleanup(srv.server_close)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.addCleanup(srv.shutdown)
        self.client = http.client.HTTPConnection(*srv.server_address, timeout=5)
        self.addCleanup(self.client.close)

    def get(self, path):
        self.client.request("GET", path)
        response = self.client.getresponse()
        return response.status, json.loads(response.read())

    def post(self, payload):
        self.client.request(
            "POST", "/api/supplements", json.dumps(payload, ensure_ascii=False).encode("utf-8"),
            {"Content-Type": "application/json"},
        )
        response = self.client.getresponse()
        return response.status, json.loads(response.read())

    def test_http_add_channel_duplicate_conflict_and_set_channel(self):
        status, data = self.post({"action": "add", **record()})
        self.assertEqual(status, 200)
        self.assertEqual(data["items"][0]["channel"], "none")

        status, data = self.post({"action": "add", **record(
            order_id="ORDER-ZTC", paid_at="2026-11-26T11:00", channel="ztc",
        )})
        self.assertEqual(status, 200)
        by_order = {row["order_id"]: row for row in data["items"]}
        self.assertEqual(by_order["ORDER-ZTC"]["channel"], "ztc")

        # 重复登记必须 409，不得覆盖原渠道或金额。
        status, data = self.post({"action": "add", **record(
            order_id="ORDER-ZTC", paid_at="2026-11-26T11:00", amount=300, units=3,
        )})
        self.assertEqual(status, 409)
        self.assertEqual(data, {
            "error": "该商品订单已登记，请勿重复登记",
            "code": "supplement_duplicate",
        })
        status, data = self.get("/api/supplements?shop=" + quote(SHOP))
        by_order = {row["order_id"]: row for row in data["items"]}
        self.assertEqual(
            (by_order["ORDER-ZTC"]["channel"], by_order["ORDER-ZTC"]["amount"],
             by_order["ORDER-ZTC"]["units"]),
            ("ztc", 199.5, 2),
        )

        # set_channel 只改渠道并返回同结构的当前店铺列表。
        status, data = self.post({
            "action": "set_channel", "shop": SHOP, "item_id": "101",
            "order_id": "ORDER-ZTC", "channel": "search",
        })
        self.assertEqual(status, 200)
        self.assertEqual(set(data), {"items"})
        changed = next(row for row in data["items"] if row["order_id"] == "ORDER-ZTC")
        self.assertEqual(changed["channel"], "search")
        self.assertEqual((changed["amount"], changed["units"], changed["buyers"], changed["uv"]),
                         (199.5, 2, 1, 1))
        self.assertEqual(len(data["items"]), 2)

        status, data = self.post({
            "action": "set_channel", "shop": SHOP, "item_id": "101",
            "order_id": "ORDER-ZTC", "channel": "none",
        })
        self.assertEqual(status, 200)
        changed = next(row for row in data["items"] if row["order_id"] == "ORDER-ZTC")
        self.assertEqual(changed["channel"], "none")

        status, data = self.get("/api/supplements?shop=" + quote(SHOP))
        self.assertEqual(status, 200)
        self.assertEqual(
            {row["order_id"]: row["channel"] for row in data["items"]},
            {"ORDER-1": "none", "ORDER-ZTC": "none"},
        )

    def test_http_set_channel_shop_isolation_and_errors(self):
        self.post({"action": "add", **record(channel="ztc")})
        self.post({"action": "add", **record(shop=OTHER_SHOP, channel="search")})

        status, data = self.post({
            "action": "set_channel", "shop": OTHER_SHOP, "item_id": "101",
            "order_id": "ORDER-1", "channel": "ztc",
        })
        self.assertEqual(status, 200)
        self.assertEqual(data["items"], [record(shop=OTHER_SHOP, channel="ztc")])
        self.assertEqual({row["channel"] for row in data["items"]}, {"ztc"})

        status, data = self.post({
            "action": "set_channel", "shop": SHOP, "item_id": "101",
            "order_id": "ORDER-1", "channel": "search",
        })
        self.assertEqual(status, 200)
        self.assertEqual(data["items"], [record(channel="search")])

        cases = [
            {"action": "set_channel", "shop": SHOP, "item_id": "101",
             "order_id": "NOPE", "channel": "ztc"},
            {"action": "set_channel", "shop": SHOP, "item_id": "101",
             "order_id": "ORDER-1", "channel": "taobao"},
            {"action": "set_channel", "shop": SHOP, "item_id": "101",
             "order_id": "ORDER-1", "channel": None},
            {"action": "set_channel", "shop": SHOP, "item_id": "101",
             "order_id": "ORDER-1", "channel": 1},
            {"action": "set_channel", "shop": SHOP, "item_id": "101",
             "order_id": "ORDER-1"},
            {"action": "set_channel", "shop": SHOP, "item_id": "101", "channel": "ztc"},
            {"action": "set_channel", "shop": SHOP, "order_id": "ORDER-1", "channel": "ztc"},
            {"action": "add", **record(order_id="ORDER-BAD", channel="taobao")},
            {"action": "add", **record(order_id="ORDER-BAD", channel=None)},
            {"action": "add", **record(order_id="ORDER-BAD", channel=" ztc")},
        ]
        for payload in cases:
            with self.subTest(payload=payload):
                status, error = self.post(payload)
                self.assertEqual(status, 400)
                self.assertIn("error", error)

        # 失败的 set_channel / add 不得修改或新增记录。
        status, data = self.get("/api/supplements?shop=" + quote(SHOP))
        self.assertEqual(status, 200)
        self.assertEqual(data["items"], [record(channel="search")])

        status, error = self.post({"action": "unknown"})
        self.assertEqual(status, 400)
        self.assertIn("set_channel", error["error"])


if __name__ == "__main__":
    unittest.main()
