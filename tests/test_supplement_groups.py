"""补单合并组：存储、原子校验、整组操作、HTTP 契约与幂等迁移。"""
import http.client
import json
from decimal import Decimal
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import threading
import unittest
from urllib.parse import quote

from miao import db, schema, server, supplements

SHOP = "合并测试店"
OTHER_SHOP = "其他合并店"
BASE_FIELDS = {
    "shop", "item_id", "order_id", "paid_at", "amount", "units", "buyers", "uv", "channel",
}

LEGACY_CHANNEL_SCHEMA = """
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
    channel TEXT NOT NULL DEFAULT 'none' CHECK(channel IN ('none', 'ztc', 'search')),
    PRIMARY KEY(shop, item_id, order_id)
) WITHOUT ROWID;
CREATE INDEX supplement_orders_shop_paid_at
    ON supplement_orders(shop, paid_at);
"""


def order(order_id, paid_at, amount, units=1):
    return {
        "order_id": order_id,
        "paid_at": paid_at,
        "amount": amount,
        "units": units,
    }


def group_payload(orders, **overrides):
    base = {
        "shop": SHOP,
        "item_id": "101",
        "channel": "none",
        "buyers": 1,
        "uv": 1,
        "orders": orders,
    }
    base.update(overrides)
    return base


class SupplementGroupStorageTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.db_path = Path(tmp.name) / "miao.sqlite3"
        with db.write_connection(self.db_path) as conn:
            schema.ensure_miao_schema(conn)

    def test_fresh_schema_and_legacy_migrations_are_idempotent(self):
        with db.write_connection(self.db_path) as conn:
            self.assertIn("group_id", schema._columns(conn, "supplement_orders"))
            schema.ensure_miao_schema(conn)
            schema.ensure_miao_schema(conn)
            self.assertIn("group_id", schema._columns(conn, "supplement_orders"))
            self.assertEqual(conn.execute("PRAGMA user_version").fetchone()[0], schema.SCHEMA_VERSION)

        legacy_path = self.db_path.with_name("legacy-group.sqlite3")
        with db.write_connection(legacy_path) as conn:
            schema.ensure_miao_schema(conn)
            conn.execute("DROP TABLE supplement_orders")
            conn.executescript(LEGACY_CHANNEL_SCHEMA)
            with db.immediate_transaction(conn):
                conn.execute(
                    """
                    INSERT INTO supplement_orders
                        (shop, item_id, order_id, paid_at, amount, units, buyers, uv, channel)
                    VALUES (?, '101', 'OLD-1', '2026-11-26T10:30', 199.5, 2, 1, 0, 'ztc')
                    """,
                    (SHOP,),
                )
                conn.execute(
                    """
                    INSERT INTO supplement_orders
                        (shop, item_id, order_id, paid_at, amount, units, buyers, uv, channel)
                    VALUES (?, '101', 'OLD-2', '2026-11-26T09:00', 88, 1, 0, 1, 'none')
                    """,
                    (SHOP,),
                )
            self.assertNotIn("group_id", schema._columns(conn, "supplement_orders"))

            # 迁移前只读列表仍可读取旧记录，且旧记录不带 group_id 字段。
            with db.read_connection(legacy_path) as ro:
                before = supplements.list_orders(ro, SHOP)
            self.assertEqual([row["order_id"] for row in before], ["OLD-2", "OLD-1"])
            self.assertTrue(all(set(row) == BASE_FIELDS for row in before))

            schema.ensure_miao_schema(conn)
            schema.ensure_miao_schema(conn)
            self.assertEqual(conn.execute("PRAGMA user_version").fetchone()[0], schema.SCHEMA_VERSION)
            self.assertIn("group_id", schema._columns(conn, "supplement_orders"))

        with db.read_connection(legacy_path) as conn:
            after = supplements.list_orders(conn, SHOP)
        self.assertEqual(after, before)
        self.assertEqual(after[1]["channel"], "ztc")
        self.assertEqual((after[1]["amount"], after[1]["units"], after[1]["buyers"]),
                         (199.5, 2, 1))

    def test_legacy_table_without_channel_and_group_migrates_both(self):
        legacy_path = self.db_path.with_name("legacy-no-channel.sqlite3")
        with db.write_connection(legacy_path) as conn:
            schema.ensure_miao_schema(conn)
            conn.execute("DROP TABLE supplement_orders")
            conn.executescript("""
                CREATE TABLE supplement_orders (
                    shop TEXT NOT NULL,
                    item_id TEXT NOT NULL,
                    order_id TEXT NOT NULL,
                    paid_at TEXT NOT NULL,
                    amount NUMERIC NOT NULL,
                    units INTEGER NOT NULL,
                    buyers INTEGER NOT NULL,
                    uv INTEGER NOT NULL,
                    PRIMARY KEY(shop, item_id, order_id)
                ) WITHOUT ROWID;
                INSERT INTO supplement_orders
                    (shop, item_id, order_id, paid_at, amount, units, buyers, uv)
                VALUES ('合并测试店', '101', 'OLD', '2026-11-26T10:30', 10, 1, 1, 1);
            """)
            schema.ensure_miao_schema(conn)
            schema.ensure_miao_schema(conn)
            columns = schema._columns(conn, "supplement_orders")
            self.assertIn("channel", columns)
            self.assertIn("group_id", columns)
        with db.read_connection(legacy_path) as conn:
            rows = supplements.list_orders(conn, SHOP)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["channel"], "none")
        self.assertNotIn("group_id", rows[0])

    def test_add_group_stores_each_order_sorted_with_group_values_on_first(self):
        result = supplements.add_group(self.db_path, group_payload([
            order("ORDER-B", "2026-11-26T10:30", 164.27),
            order("ORDER-A", "2026-11-26T09:15", 88.5, units=2),
        ], channel="ztc", buyers=1, uv=1))
        group_id = result["group_id"]
        self.assertIsInstance(group_id, str)
        self.assertTrue(group_id.strip())
        self.assertEqual(result["shop"], SHOP)
        self.assertEqual(len(result["items"]), 2)

        with db.read_connection(self.db_path) as conn:
            items = supplements.list_orders(conn, SHOP)
        self.assertEqual([row["order_id"] for row in items], ["ORDER-A", "ORDER-B"])
        self.assertTrue(all(set(row) == BASE_FIELDS | {"group_id"} for row in items))
        self.assertEqual({row["group_id"] for row in items}, {group_id})
        self.assertTrue(all(row["channel"] == "ztc" for row in items))

        first, second = items
        self.assertEqual((first["buyers"], first["uv"]), (1, 1))
        self.assertEqual((second["buyers"], second["uv"]), (0, 0))
        self.assertEqual((first["amount"], first["units"], first["paid_at"]),
                         (88.5, 2, "2026-11-26T09:15"))
        self.assertEqual((second["amount"], second["units"], second["paid_at"]),
                         (164.27, 1, "2026-11-26T10:30"))

    def test_same_paid_at_uses_order_id_for_first_group_values(self):
        supplements.add_group(self.db_path, group_payload([
            order("ORDER-Z", "2026-11-26T10:30", 10),
            order("ORDER-A", "2026-11-26T10:30", 20),
        ], buyers=1, uv=0))
        with db.read_connection(self.db_path) as conn:
            items = supplements.list_orders(conn, SHOP)
        self.assertEqual([row["order_id"] for row in items], ["ORDER-A", "ORDER-Z"])
        self.assertEqual((items[0]["buyers"], items[0]["uv"]), (1, 0))
        self.assertEqual((items[1]["buyers"], items[1]["uv"]), (0, 0))

    def test_same_buyer_two_orders_two_and_three_units_total_five_and_count_once(self):
        result = supplements.add_group(self.db_path, group_payload([
            order("ORDER-1", "2026-11-26T09:00", 100, units=2),
            order("ORDER-2", "2026-11-26T10:00", 200, units=3),
        ], buyers=1, uv=1))
        with db.read_connection(self.db_path) as conn:
            items = supplements.list_orders(conn, SHOP)
        self.assertEqual(len(items), 2)
        self.assertEqual({row["group_id"] for row in items}, {result["group_id"]})
        self.assertEqual(
            [(row["order_id"], row["paid_at"], row["amount"], row["units"]) for row in items],
            [
                ("ORDER-1", "2026-11-26T09:00", 100, 2),
                ("ORDER-2", "2026-11-26T10:00", 200, 3),
            ],
        )
        # 同人两单合并：件数按各自明细合计 5，买家/访客只计一次。
        self.assertEqual(sum(row["units"] for row in items), 5)
        self.assertEqual(sum(row["buyers"] for row in items), 1)
        self.assertEqual(sum(row["uv"] for row in items), 1)

    def test_example_four_orders_two_groups_totals(self):
        first = supplements.add_group(self.db_path, group_payload([
            order("ORDER-1", "2026-11-26T09:00", 164.27),
            order("ORDER-2", "2026-11-26T10:00", 164.27),
        ], buyers=1, uv=1))
        second = supplements.add_group(self.db_path, group_payload([
            order("ORDER-3", "2026-11-26T11:00", 164.27),
            order("ORDER-4", "2026-11-26T12:00", 164.27),
        ], buyers=1, uv=1))
        self.assertNotEqual(first["group_id"], second["group_id"])
        self.assertEqual(set(first["items"][0]), BASE_FIELDS | {"group_id"})

        with db.read_connection(self.db_path) as conn:
            items = supplements.list_orders(conn, SHOP)
        self.assertEqual(len(items), 4)
        by_group = {}
        for item in items:
            by_group.setdefault(item["group_id"], []).append(item)
        self.assertEqual(len(by_group), 2)
        for rows in by_group.values():
            self.assertEqual(len(rows), 2)
            self.assertEqual(sum(Decimal(str(row["amount"])) for row in rows), Decimal("328.54"))
            self.assertEqual(sum(row["units"] for row in rows), 2)
            self.assertEqual(sum(row["buyers"] for row in rows), 1)
            self.assertEqual(sum(row["uv"] for row in rows), 1)
        self.assertEqual(sum(Decimal(str(row["amount"])) for row in items), Decimal("657.08"))
        self.assertEqual(sum(row["units"] for row in items), 4)
        self.assertEqual(sum(row["buyers"] for row in items), 2)
        self.assertEqual(sum(row["uv"] for row in items), 2)

    def test_server_generated_random_group_id_ignores_client_value(self):
        first = supplements.add_group(self.db_path, {
            **group_payload([
                order("ORDER-1", "2026-11-26T09:00", 10),
                order("ORDER-2", "2026-11-26T10:00", 10),
            ]),
            "group_id": "client-chosen",
        })
        second = supplements.add_group(self.db_path, {
            **group_payload([
                order("ORDER-3", "2026-11-26T11:00", 10),
                order("ORDER-4", "2026-11-26T12:00", 10),
            ]),
            "group_id": "client-chosen",
        })
        self.assertNotEqual(first["group_id"], "client-chosen")
        self.assertNotEqual(second["group_id"], "client-chosen")
        self.assertNotEqual(first["group_id"], second["group_id"])
        with db.read_connection(self.db_path) as conn:
            self.assertEqual(
                conn.execute(
                    "SELECT COUNT(*) FROM supplement_orders WHERE group_id = 'client-chosen'"
                ).fetchone()[0],
                0,
            )

    def test_add_group_validation_rejects_bad_payloads_without_writing(self):
        valid = group_payload([
            order("ORDER-1", "2026-11-26T09:00", 10),
            order("ORDER-2", "2026-11-26T10:00", 10),
        ])
        bad_cases = [
            None, [], "x",
            {k: v for k, v in valid.items() if k != "shop"},
            {k: v for k, v in valid.items() if k != "item_id"},
            {k: v for k, v in valid.items() if k != "orders"},
            {**valid, "orders": None},
            {**valid, "orders": "ORDER-1"},
            {**valid, "orders": []},
            {**valid, "orders": [order("ORDER-1", "2026-11-26T09:00", 10)]},
            {**valid, "orders": [
                order("ORDER-1", "2026-11-26T09:00", 10),
                order("ORDER-1", "2026-11-26T10:00", 10),
            ]},
            {**valid, "orders": [
                order("ORDER-1", "2026-11-26T09:00", 10),
                order("ORDER-2", "2026-11-27T10:00", 10),
            ]},
            {**valid, "orders": [
                order("ORDER-1", "2026-11-26T09:00", 10),
                order("ORDER-2", "2026-11-26 10:00", 10),
            ]},
            {**valid, "orders": [
                order("ORDER-1", "2026-11-26T09:00", 10),
                order("ORDER-2", "2026-11-26T10:00", -1),
            ]},
            {**valid, "orders": [
                order("ORDER-1", "2026-11-26T09:00", 10),
                order("ORDER-2", "2026-11-26T10:00", 10, units=0),
            ]},
            {**valid, "orders": [
                order("ORDER-1", "2026-11-26T09:00", 10),
                {"order_id": "ORDER-2", "paid_at": "2026-11-26T10:00", "amount": 10},
            ]},
            {**valid, "orders": [
                order("ORDER-1", "2026-11-26T09:00", 10),
                order("ORDER-2", "2026-11-26T10:00", 10),
                "not-a-dict",
            ]},
            {**valid, "orders": [
                order("ORDER-1", "2026-11-26T09:00", 10),
                {**order("ORDER-2", "2026-11-26T10:00", 10), "item_id": "202"},
            ]},
            {**valid, "orders": [
                order("ORDER-1", "2026-11-26T09:00", 10),
                {**order("ORDER-2", "2026-11-26T10:00", 10), "shop": OTHER_SHOP},
            ]},
            {**valid, "buyers": 2},
            {**valid, "uv": -1},
            {**valid, "buyers": True},
            {**valid, "uv": "1"},
            {**valid, "channel": "taobao"},
            {**valid, "channel": None},
            {**valid, "shop": "  "},
            {**valid, "item_id": 101},
        ]
        for bad in bad_cases:
            with self.subTest(payload=bad):
                with self.assertRaises(ValueError):
                    supplements.add_group(self.db_path, bad)
        with db.read_connection(self.db_path) as conn:
            self.assertEqual(supplements.list_orders(conn, SHOP), [])

    def test_add_group_rejects_existing_rows_atomically(self):
        supplements.add_order(self.db_path, {
            "shop": SHOP, "item_id": "101", "order_id": "ORDER-1",
            "paid_at": "2026-11-26T08:00", "amount": 50, "units": 1,
            "buyers": 1, "uv": 1, "channel": "none",
        })
        with self.assertRaises(supplements.SupplementDuplicate):
            supplements.add_group(self.db_path, group_payload([
                order("ORDER-2", "2026-11-26T09:00", 10),
                order("ORDER-1", "2026-11-26T10:00", 20),
            ]))
        with db.read_connection(self.db_path) as conn:
            items = supplements.list_orders(conn, SHOP)
        self.assertEqual([row["order_id"] for row in items], ["ORDER-1"])
        self.assertEqual(set(items[0]), BASE_FIELDS)
        self.assertEqual((items[0]["amount"], items[0]["paid_at"]), (50, "2026-11-26T08:00"))

        # 已属于其他合并组的订单也不能混入新组。
        first = supplements.add_group(self.db_path, group_payload([
            order("ORDER-3", "2026-11-26T11:00", 10),
            order("ORDER-4", "2026-11-26T12:00", 10),
        ]))
        with self.assertRaises(supplements.SupplementDuplicate):
            supplements.add_group(self.db_path, group_payload([
                order("ORDER-5", "2026-11-26T13:00", 10),
                order("ORDER-4", "2026-11-26T14:00", 10),
            ]))
        with db.read_connection(self.db_path) as conn:
            items = supplements.list_orders(conn, SHOP)
        self.assertEqual([row["order_id"] for row in items],
                         ["ORDER-1", "ORDER-3", "ORDER-4"])
        self.assertEqual(
            [row["order_id"] for row in items if row.get("group_id") == first["group_id"]],
            ["ORDER-3", "ORDER-4"],
        )

    def test_concurrent_add_group_duplicate_rejects_whole_group_atomically(self):
        barrier = threading.Barrier(2)
        outcomes = []
        lock = threading.Lock()

        def worker(orders):
            barrier.wait()
            try:
                supplements.add_group(self.db_path, group_payload(orders))
                outcome = "ok"
            except supplements.SupplementDuplicate:
                outcome = "duplicate"
            with lock:
                outcomes.append(outcome)

        threads = [
            threading.Thread(target=worker, args=([
                order("ORDER-1", "2026-11-26T09:00", 10),
                order("ORDER-2", "2026-11-26T10:00", 10),
            ],)),
            threading.Thread(target=worker, args=([
                order("ORDER-2", "2026-11-26T10:00", 10),
                order("ORDER-3", "2026-11-26T11:00", 10),
            ],)),
        ]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        self.assertEqual(sorted(outcomes), ["duplicate", "ok"])
        with db.read_connection(self.db_path) as conn:
            items = supplements.list_orders(conn, SHOP)
        order_ids = [row["order_id"] for row in items]
        self.assertIn(order_ids, (["ORDER-1", "ORDER-2"], ["ORDER-2", "ORDER-3"]))
        self.assertEqual(len({row["group_id"] for row in items}), 1)

    def test_add_group_transaction_rolls_back_on_insert_failure(self):
        with db.write_connection(self.db_path) as conn:
            conn.execute("""
                CREATE TRIGGER fail_second_group_order
                BEFORE INSERT ON supplement_orders
                WHEN NEW.order_id = 'ORDER-2'
                BEGIN
                    SELECT RAISE(ABORT, 'forced failure');
                END
            """)
        with self.assertRaises(sqlite3.IntegrityError):
            supplements.add_group(self.db_path, group_payload([
                order("ORDER-1", "2026-11-26T09:00", 10),
                order("ORDER-2", "2026-11-26T10:00", 10),
            ]))
        with db.read_connection(self.db_path) as conn:
            self.assertEqual(supplements.list_orders(conn, SHOP), [])

    def test_append_group_upgrades_standalone_and_inherits_channel_buyers_uv(self):
        supplements.add_order(self.db_path, {
            "shop": SHOP, "item_id": "101", "order_id": "ORDER-1",
            "paid_at": "2026-11-26T10:00", "amount": 100, "units": 2,
            "buyers": 1, "uv": 0, "channel": "ztc",
        })
        result = supplements.append_group(self.db_path, {
            "shop": SHOP, "item_id": "101", "anchor_order_id": "ORDER-1",
            "orders": [order("ORDER-2", "2026-11-26T11:00", 50, units=1)],
            # 追加请求里的渠道与组标记必须被忽略，继承原登记值。
            "channel": "search", "buyers": 0, "uv": 1,
        })
        group_id = result["group_id"]
        self.assertTrue(group_id)
        self.assertEqual(result["shop"], SHOP)
        self.assertEqual([row["order_id"] for row in result["items"]], ["ORDER-1", "ORDER-2"])
        with db.read_connection(self.db_path) as conn:
            items = supplements.list_orders(conn, SHOP)
        self.assertEqual([row["order_id"] for row in items], ["ORDER-1", "ORDER-2"])
        self.assertTrue(all(set(row) == BASE_FIELDS | {"group_id"} for row in items))
        self.assertEqual({row["group_id"] for row in items}, {group_id})
        self.assertTrue(all(row["channel"] == "ztc" for row in items))
        self.assertEqual((items[0]["buyers"], items[0]["uv"]), (1, 0))
        self.assertEqual((items[1]["buyers"], items[1]["uv"]), (0, 0))
        self.assertEqual(
            [(row["paid_at"], row["amount"], row["units"]) for row in items],
            [("2026-11-26T10:00", 100, 2), ("2026-11-26T11:00", 50, 1)],
        )

    def test_append_group_keeps_group_id_and_reorders_earlier_new_order_first(self):
        created = supplements.add_group(self.db_path, group_payload([
            order("ORDER-2", "2026-11-26T10:00", 10, units=1),
            order("ORDER-3", "2026-11-26T11:00", 20, units=2),
        ], channel="search", buyers=1, uv=1))
        group_id = created["group_id"]
        appended = supplements.append_group(self.db_path, {
            "shop": SHOP, "item_id": "101", "anchor_order_id": "ORDER-3",
            "orders": [order("ORDER-1", "2026-11-26T08:00", 5, units=3)],
        })
        self.assertEqual(appended["group_id"], group_id)
        with db.read_connection(self.db_path) as conn:
            items = supplements.list_orders(conn, SHOP)
        self.assertEqual([row["order_id"] for row in items],
                         ["ORDER-1", "ORDER-2", "ORDER-3"])
        self.assertEqual({row["group_id"] for row in items}, {group_id})
        self.assertTrue(all(row["channel"] == "search" for row in items))
        self.assertEqual(
            [(row["buyers"], row["uv"]) for row in items],
            [(1, 1), (0, 0), (0, 0)],
        )
        self.assertEqual(
            [(row["paid_at"], row["amount"], row["units"]) for row in items],
            [
                ("2026-11-26T08:00", 5, 3),
                ("2026-11-26T10:00", 10, 1),
                ("2026-11-26T11:00", 20, 2),
            ],
        )

        # 再次从任一已有成员追加（允许仅 1 笔）仍保留同一组 ID 与首笔组值。
        again = supplements.append_group(self.db_path, {
            "shop": SHOP, "item_id": "101", "anchor_order_id": "ORDER-2",
            "orders": [order("ORDER-4", "2026-11-26T12:00", 40, units=4)],
        })
        self.assertEqual(again["group_id"], group_id)
        with db.read_connection(self.db_path) as conn:
            items = supplements.list_orders(conn, SHOP)
        self.assertEqual([row["order_id"] for row in items],
                         ["ORDER-1", "ORDER-2", "ORDER-3", "ORDER-4"])
        self.assertEqual(
            [(row["buyers"], row["uv"]) for row in items],
            [(1, 1), (0, 0), (0, 0), (0, 0)],
        )

    def test_append_group_can_upgrade_with_earlier_order_and_zero_group_flags(self):
        supplements.add_order(self.db_path, {
            "shop": SHOP, "item_id": "101", "order_id": "ORDER-2",
            "paid_at": "2026-11-26T10:00", "amount": 10, "units": 1,
            "buyers": 0, "uv": 0, "channel": "none",
        })
        result = supplements.append_group(self.db_path, {
            "shop": SHOP, "item_id": "101", "anchor_order_id": "ORDER-2",
            "orders": [
                order("ORDER-1", "2026-11-26T09:00", 5, units=1),
                order("ORDER-3", "2026-11-26T11:00", 15, units=1),
            ],
        })
        with db.read_connection(self.db_path) as conn:
            items = supplements.list_orders(conn, SHOP)
        self.assertEqual([row["order_id"] for row in items],
                         ["ORDER-1", "ORDER-2", "ORDER-3"])
        self.assertEqual({row["group_id"] for row in items}, {result["group_id"]})
        # 原单 buyers/uv 为 0 时，升级后仍继承 0，而不是默认 1。
        self.assertEqual([(row["buyers"], row["uv"]) for row in items],
                         [(0, 0), (0, 0), (0, 0)])

    def test_append_group_rejects_missing_anchor_duplicates_and_cross_day(self):
        for order_id, paid_at, buyers, uv, channel in (
            ("ORDER-1", "2026-11-26T10:00", 1, 1, "ztc"),
            ("ORDER-9", "2026-11-26T12:00", 1, 0, "none"),
        ):
            supplements.add_order(self.db_path, {
                "shop": SHOP, "item_id": "101", "order_id": order_id,
                "paid_at": paid_at, "amount": 10, "units": 1,
                "buyers": buyers, "uv": uv, "channel": channel,
            })
        valid = {
            "shop": SHOP, "item_id": "101", "anchor_order_id": "ORDER-1",
            "orders": [order("ORDER-2", "2026-11-26T11:00", 20)],
        }
        bad_cases = [
            None, [], "x",
            {k: v for k, v in valid.items() if k != "shop"},
            {k: v for k, v in valid.items() if k != "item_id"},
            {k: v for k, v in valid.items() if k != "anchor_order_id"},
            {k: v for k, v in valid.items() if k != "orders"},
            {**valid, "anchor_order_id": "  "},
            {**valid, "anchor_order_id": "NOPE"},
            {**valid, "anchor_order_id": 1},
            {**valid, "shop": OTHER_SHOP},
            {**valid, "item_id": "202"},
            {**valid, "orders": None},
            {**valid, "orders": []},
            {**valid, "orders": [order("ORDER-2", "2026-11-26T11:00", 20),
                                 order("ORDER-2", "2026-11-26T12:00", 20)]},
            {**valid, "orders": [order("ORDER-1", "2026-11-26T11:00", 20)]},
            {**valid, "orders": [order("ORDER-9", "2026-11-26T11:00", 20)]},
            {**valid, "orders": [order("ORDER-2", "2026-11-27T11:00", 20)]},
            {**valid, "orders": [order("ORDER-2", "2026-11-26T11:00", 20),
                                 order("ORDER-3", "2026-11-27T11:00", 20)]},
            {**valid, "orders": [order("ORDER-2", "2026-11-26T11:00", -1)]},
            {**valid, "orders": [order("ORDER-2", "2026-11-26T11:00", 20, units=0)]},
            {**valid, "orders": [{**order("ORDER-2", "2026-11-26T11:00", 20),
                                  "item_id": "202"}]},
            {**valid, "orders": [{**order("ORDER-2", "2026-11-26T11:00", 20),
                                  "shop": OTHER_SHOP}]},
            {**valid, "orders": ["not-a-dict"]},
        ]
        for bad in bad_cases:
            with self.subTest(payload=bad):
                with self.assertRaises(ValueError):
                    supplements.append_group(self.db_path, bad)
        with db.read_connection(self.db_path) as conn:
            items = supplements.list_orders(conn, SHOP)
        self.assertEqual([row["order_id"] for row in items], ["ORDER-1", "ORDER-9"])
        self.assertTrue(all(set(row) == BASE_FIELDS for row in items))
        self.assertEqual(
            [(row["paid_at"], row["amount"], row["units"], row["buyers"], row["uv"],
              row["channel"]) for row in items],
            [
                ("2026-11-26T10:00", 10, 1, 1, 1, "ztc"),
                ("2026-11-26T12:00", 10, 1, 1, 0, "none"),
            ],
        )

    def test_append_group_transaction_rolls_back_on_insert_failure(self):
        supplements.add_order(self.db_path, {
            "shop": SHOP, "item_id": "101", "order_id": "ORDER-1",
            "paid_at": "2026-11-26T10:00", "amount": 10, "units": 1,
            "buyers": 1, "uv": 1, "channel": "ztc",
        })
        with db.write_connection(self.db_path) as conn:
            conn.execute("""
                CREATE TRIGGER fail_append_group_order
                BEFORE INSERT ON supplement_orders
                WHEN NEW.order_id = 'ORDER-2'
                BEGIN
                    SELECT RAISE(ABORT, 'forced failure');
                END
            """)
        with self.assertRaises(sqlite3.IntegrityError):
            supplements.append_group(self.db_path, {
                "shop": SHOP, "item_id": "101", "anchor_order_id": "ORDER-1",
                "orders": [order("ORDER-2", "2026-11-26T11:00", 20)],
            })
        with db.read_connection(self.db_path) as conn:
            items = supplements.list_orders(conn, SHOP)
        self.assertEqual([row["order_id"] for row in items], ["ORDER-1"])
        self.assertEqual(set(items[0]), BASE_FIELDS)
        self.assertEqual((items[0]["buyers"], items[0]["uv"]), (1, 1))

    def test_concurrent_append_group_duplicate_rejects_whole_append_atomically(self):
        supplements.add_order(self.db_path, {
            "shop": SHOP, "item_id": "101", "order_id": "ORDER-1",
            "paid_at": "2026-11-26T09:00", "amount": 10, "units": 1,
            "buyers": 1, "uv": 1, "channel": "ztc",
        })
        barrier = threading.Barrier(2)
        outcomes = []
        lock = threading.Lock()

        def worker(orders):
            barrier.wait()
            try:
                supplements.append_group(self.db_path, {
                    "shop": SHOP, "item_id": "101", "anchor_order_id": "ORDER-1",
                    "orders": orders,
                })
                outcome = "ok"
            except supplements.SupplementDuplicate:
                outcome = "duplicate"
            with lock:
                outcomes.append(outcome)

        threads = [
            threading.Thread(target=worker, args=([
                order("ORDER-2", "2026-11-26T10:00", 10),
                order("ORDER-3", "2026-11-26T11:00", 10),
            ],)),
            threading.Thread(target=worker, args=([
                order("ORDER-3", "2026-11-26T11:00", 10),
                order("ORDER-4", "2026-11-26T12:00", 10),
            ],)),
        ]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        self.assertEqual(sorted(outcomes), ["duplicate", "ok"])
        with db.read_connection(self.db_path) as conn:
            items = supplements.list_orders(conn, SHOP)
        order_ids = [row["order_id"] for row in items]
        self.assertIn(order_ids, (
            ["ORDER-1", "ORDER-2", "ORDER-3"],
            ["ORDER-1", "ORDER-3", "ORDER-4"],
        ))
        self.assertEqual(len({row["group_id"] for row in items}), 1)
        self.assertTrue(all(row["channel"] == "ztc" for row in items))

    def test_old_add_cannot_overwrite_group_members(self):
        result = supplements.add_group(self.db_path, group_payload([
            order("ORDER-1", "2026-11-26T09:00", 10),
            order("ORDER-2", "2026-11-26T10:00", 10),
        ], channel="ztc", buyers=1, uv=1))
        before = {row["order_id"]: row for row in result["items"]}
        with self.assertRaises(supplements.SupplementDuplicate):
            supplements.add_order(self.db_path, {
                "shop": SHOP, "item_id": "101", "order_id": "ORDER-1",
                "paid_at": "2026-11-27T09:00", "amount": 999, "units": 9,
                "buyers": 0, "uv": 0, "channel": "search",
            })
        with db.read_connection(self.db_path) as conn:
            after = {row["order_id"]: row for row in supplements.list_orders(conn, SHOP)}
        self.assertEqual(after, before)

    def test_set_channel_updates_whole_group_via_any_member(self):
        group = supplements.add_group(self.db_path, group_payload([
            order("ORDER-1", "2026-11-26T09:00", 10),
            order("ORDER-2", "2026-11-26T10:00", 10),
        ], channel="none"))
        supplements.add_order(self.db_path, {
            "shop": SHOP, "item_id": "101", "order_id": "SOLO",
            "paid_at": "2026-11-26T08:00", "amount": 5, "units": 1,
            "buyers": 1, "uv": 1, "channel": "none",
        })
        changed = supplements.set_channel(self.db_path, {
            "shop": SHOP, "item_id": "101", "order_id": "ORDER-2", "channel": "search",
        })
        self.assertEqual(changed, {
            "shop": SHOP, "item_id": "101", "order_id": "ORDER-2", "channel": "search",
        })
        with db.read_connection(self.db_path) as conn:
            items = {row["order_id"]: row for row in supplements.list_orders(conn, SHOP)}
        self.assertEqual(items["ORDER-1"]["channel"], "search")
        self.assertEqual(items["ORDER-2"]["channel"], "search")
        self.assertEqual(items["SOLO"]["channel"], "none")
        self.assertEqual(items["ORDER-1"]["group_id"], group["group_id"])
        self.assertNotIn("group_id", items["SOLO"])
        self.assertEqual((items["ORDER-1"]["buyers"], items["ORDER-1"]["uv"]), (1, 1))
        self.assertEqual((items["ORDER-2"]["buyers"], items["ORDER-2"]["uv"]), (0, 0))

        with self.assertRaises(ValueError):
            supplements.set_channel(self.db_path, {
                "shop": SHOP, "item_id": "101", "order_id": "NOPE", "channel": "ztc",
            })
        with db.read_connection(self.db_path) as conn:
            self.assertEqual(
                {row["order_id"]: row["channel"] for row in supplements.list_orders(conn, SHOP)},
                {"SOLO": "none", "ORDER-1": "search", "ORDER-2": "search"},
            )

    def test_remove_deletes_whole_group_via_any_member(self):
        group = supplements.add_group(self.db_path, group_payload([
            order("ORDER-1", "2026-11-26T09:00", 10),
            order("ORDER-2", "2026-11-26T10:00", 10),
        ]))
        supplements.add_order(self.db_path, {
            "shop": SHOP, "item_id": "101", "order_id": "SOLO",
            "paid_at": "2026-11-26T08:00", "amount": 5, "units": 1,
            "buyers": 1, "uv": 1, "channel": "none",
        })
        other = supplements.add_group(self.db_path, group_payload([
            order("ORDER-1", "2026-11-26T09:00", 10),
            order("ORDER-2", "2026-11-26T10:00", 10),
        ], shop=OTHER_SHOP))
        self.assertNotEqual(group["group_id"], other["group_id"])

        self.assertEqual(supplements.remove_order(self.db_path, {
            "shop": SHOP, "item_id": "101", "order_id": "ORDER-2",
        }), SHOP)
        with db.read_connection(self.db_path) as conn:
            self.assertEqual([row["order_id"] for row in supplements.list_orders(conn, SHOP)], ["SOLO"])
            self.assertEqual(len(supplements.list_orders(conn, OTHER_SHOP)), 2)
        # 重复删除保持幂等。
        self.assertEqual(supplements.remove_order(self.db_path, {
            "shop": SHOP, "item_id": "101", "order_id": "ORDER-2",
        }), SHOP)

    def test_buyer_tag_is_ignored_and_never_persisted(self):
        tag = "a" * 64
        payload = group_payload([
            {**order("ORDER-1", "2026-11-26T09:00", 10), "buyer_tag": tag},
            {**order("ORDER-2", "2026-11-26T10:00", 10), "buyer_tag": tag},
        ], buyer_tag=tag)
        supplements.add_group(self.db_path, payload)
        with db.read_connection(self.db_path) as conn:
            items = supplements.list_orders(conn, SHOP)
            self.assertNotIn("buyer_tag", schema._columns(conn, "supplement_orders"))
        encoded = json.dumps(items, ensure_ascii=False)
        self.assertNotIn("buyer_tag", encoded)
        self.assertNotIn(tag, encoded)
        self.assertNotIn(tag.encode("ascii"), self.db_path.read_bytes())
        self.assertEqual([(row["buyers"], row["uv"]) for row in items], [(1, 1), (0, 0)])


class SupplementGroupHttpTests(unittest.TestCase):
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
            "POST", "/api/supplements",
            json.dumps(payload, ensure_ascii=False).encode("utf-8"),
            {"Content-Type": "application/json"},
        )
        response = self.client.getresponse()
        return response.status, json.loads(response.read())

    def test_http_add_group_contract_and_standalone_compatibility(self):
        status, data = self.post({
            "action": "add_group",
            **group_payload([
                order("ORDER-2", "2026-11-26T10:30", 164.27),
                order("ORDER-1", "2026-11-26T09:00", 164.27),
            ], channel="ztc", buyers=1, uv=1, buyer_tag="b" * 64),
        })
        self.assertEqual(status, 200)
        self.assertEqual(set(data), {"items"})
        items = data["items"]
        self.assertEqual([row["order_id"] for row in items], ["ORDER-1", "ORDER-2"])
        self.assertTrue(all(set(row) == BASE_FIELDS | {"group_id"} for row in items))
        group_ids = {row["group_id"] for row in items}
        self.assertEqual(len(group_ids), 1)
        group_id = next(iter(group_ids))
        self.assertTrue(group_id)
        self.assertEqual((items[0]["buyers"], items[0]["uv"]), (1, 1))
        self.assertEqual((items[1]["buyers"], items[1]["uv"]), (0, 0))
        self.assertEqual([(row["amount"], row["units"], row["channel"]) for row in items],
                         [(164.27, 1, "ztc"), (164.27, 1, "ztc")])
        self.assertNotIn("buyer_tag", json.dumps(data, ensure_ascii=False))

        status, data = self.post({
            "action": "add", "shop": SHOP, "item_id": "101", "order_id": "SOLO",
            "paid_at": "2026-11-26T11:00", "amount": 10, "units": 1,
            "buyers": 1, "uv": 1,
        })
        self.assertEqual(status, 200)
        solo = next(row for row in data["items"] if row["order_id"] == "SOLO")
        self.assertEqual(set(solo), BASE_FIELDS)
        self.assertNotIn("group_id", solo)

        status, data = self.get("/api/supplements?shop=" + quote(SHOP))
        self.assertEqual(status, 200)
        self.assertEqual([row["order_id"] for row in data["items"]],
                         ["ORDER-1", "ORDER-2", "SOLO"])
        self.assertEqual(
            [row["order_id"] for row in data["items"] if "group_id" in row],
            ["ORDER-1", "ORDER-2"],
        )

    def test_http_add_group_validation_and_atomic_existing_rejection(self):
        status, data = self.post({
            "action": "add", "shop": SHOP, "item_id": "101", "order_id": "ORDER-1",
            "paid_at": "2026-11-26T08:00", "amount": 10, "units": 1,
            "buyers": 1, "uv": 1,
        })
        self.assertEqual(status, 200)
        before = data["items"]

        bad_payloads = [
            {"action": "add_group", **group_payload([
                order("ORDER-2", "2026-11-26T09:00", 10),
                order("ORDER-2", "2026-11-26T10:00", 10),
            ])},
            {"action": "add_group", **group_payload([
                order("ORDER-2", "2026-11-26T09:00", 10),
                order("ORDER-3", "2026-11-27T10:00", 10),
            ])},
            {"action": "add_group", **group_payload([
                order("ORDER-2", "2026-11-26T09:00", 10),
            ])},
            {"action": "add_group", **group_payload([
                order("ORDER-2", "2026-11-26T09:00", 10),
                order("ORDER-3", "2026-11-26T10:00", 10),
            ], buyers=2)},
            {"action": "add_group", "shop": SHOP, "item_id": "101",
             "buyers": 1, "uv": 1, "orders": "not-a-list"},
            {"action": "add_group"},
        ]
        status, error = self.post({
            "action": "add_group", **group_payload([
                order("ORDER-2", "2026-11-26T09:00", 10),
                order("ORDER-1", "2026-11-26T10:00", 10),
            ]),
        })
        self.assertEqual(status, 409)
        self.assertEqual(error, {
            "error": "该商品订单已登记，请勿重复登记",
            "code": "supplement_duplicate",
        })
        for payload in bad_payloads:
            with self.subTest(payload=payload):
                status, error = self.post(payload)
                self.assertEqual(status, 400)
                self.assertIn("error", error)
        status, data = self.get("/api/supplements?shop=" + quote(SHOP))
        self.assertEqual(status, 200)
        self.assertEqual(data["items"], before)

    def test_http_group_set_channel_remove_and_old_add_protection(self):
        status, data = self.post({
            "action": "add_group",
            **group_payload([
                order("ORDER-1", "2026-11-26T09:00", 164.27),
                order("ORDER-2", "2026-11-26T10:00", 164.27),
            ], buyers=1, uv=1),
        })
        self.assertEqual(status, 200)
        group_id = data["items"][0]["group_id"]

        # 旧 add 不得覆盖组成员。
        status, error = self.post({
            "action": "add", "shop": SHOP, "item_id": "101", "order_id": "ORDER-1",
            "paid_at": "2026-11-27T09:00", "amount": 999, "units": 9,
            "buyers": 0, "uv": 0, "channel": "search",
        })
        self.assertEqual(status, 409)
        self.assertEqual(error, {
            "error": "该商品订单已登记，请勿重复登记",
            "code": "supplement_duplicate",
        })

        # 传任一成员即可整组切换渠道。
        status, data = self.post({
            "action": "set_channel", "shop": SHOP, "item_id": "101",
            "order_id": "ORDER-2", "channel": "search",
        })
        self.assertEqual(status, 200)
        self.assertEqual({row["channel"] for row in data["items"]}, {"search"})
        self.assertEqual({row["group_id"] for row in data["items"]}, {group_id})
        self.assertEqual({(row["buyers"], row["uv"]) for row in data["items"]}, {(1, 1), (0, 0)})

        # 传任一成员即可整组删除。
        status, data = self.post({
            "action": "remove", "shop": SHOP, "item_id": "101", "order_id": "ORDER-1",
        })
        self.assertEqual(status, 200)
        self.assertEqual(data, {"items": []})

        status, error = self.post({"action": "unknown"})
        self.assertEqual(status, 400)
        self.assertIn("add_group", error["error"])
        self.assertIn("set_channel", error["error"])

    def test_http_append_group_contract_inheritance_reorder_and_errors(self):
        status, data = self.post({
            "action": "add", "shop": SHOP, "item_id": "101", "order_id": "ORDER-1",
            "paid_at": "2026-11-26T10:00", "amount": 100, "units": 2,
            "buyers": 1, "uv": 1, "channel": "ztc",
        })
        self.assertEqual(status, 200)
        self.assertEqual(set(data["items"][0]), BASE_FIELDS)

        status, data = self.post({
            "action": "append_group", "shop": SHOP, "item_id": "101",
            "anchor_order_id": "ORDER-1",
            "orders": [order("ORDER-2", "2026-11-26T08:00", 50, units=1)],
            "channel": "search", "buyers": 0, "uv": 0,
        })
        self.assertEqual(status, 200)
        self.assertEqual(set(data), {"items"})
        items = data["items"]
        self.assertEqual([row["order_id"] for row in items], ["ORDER-2", "ORDER-1"])
        self.assertTrue(all(set(row) == BASE_FIELDS | {"group_id"} for row in items))
        group_id = items[0]["group_id"]
        self.assertEqual({row["group_id"] for row in items}, {group_id})
        self.assertTrue(all(row["channel"] == "ztc" for row in items))
        self.assertEqual([(row["buyers"], row["uv"]) for row in items],
                         [(1, 1), (0, 0)])
        self.assertEqual(
            [(row["paid_at"], row["amount"], row["units"]) for row in items],
            [("2026-11-26T08:00", 50, 1), ("2026-11-26T10:00", 100, 2)],
        )

        status, data = self.post({
            "action": "append_group", "shop": SHOP, "item_id": "101",
            "anchor_order_id": "ORDER-1",
            "orders": [order("ORDER-3", "2026-11-26T12:00", 30, units=3)],
        })
        self.assertEqual(status, 200)
        self.assertEqual([row["order_id"] for row in data["items"]],
                         ["ORDER-2", "ORDER-1", "ORDER-3"])
        self.assertEqual({row["group_id"] for row in data["items"]}, {group_id})
        self.assertEqual(
            [(row["buyers"], row["uv"]) for row in data["items"]],
            [(1, 1), (0, 0), (0, 0)],
        )

        before = data["items"]
        bad_payloads = [
            {"action": "append_group", "shop": SHOP, "item_id": "101",
             "orders": [order("ORDER-4", "2026-11-26T13:00", 10)]},
            {"action": "append_group", "shop": SHOP, "item_id": "101",
             "anchor_order_id": "NOPE",
             "orders": [order("ORDER-4", "2026-11-26T13:00", 10)]},
            {"action": "append_group", "shop": SHOP, "item_id": "101",
             "anchor_order_id": "ORDER-1",
             "orders": [order("ORDER-4", "2026-11-27T13:00", 10)]},
            {"action": "append_group", "shop": SHOP, "item_id": "101",
             "anchor_order_id": "ORDER-1", "orders": []},
        ]
        status, error = self.post({
            "action": "append_group", "shop": SHOP, "item_id": "101",
            "anchor_order_id": "ORDER-1",
            "orders": [order("ORDER-2", "2026-11-26T13:00", 10)],
        })
        self.assertEqual(status, 409)
        self.assertEqual(error, {
            "error": "该商品订单已登记，请勿重复登记",
            "code": "supplement_duplicate",
        })
        for payload in bad_payloads:
            with self.subTest(payload=payload):
                status, error = self.post(payload)
                self.assertEqual(status, 400)
                self.assertIn("error", error)
        status, data = self.get("/api/supplements?shop=" + quote(SHOP))
        self.assertEqual(status, 200)
        self.assertEqual(data["items"], before)

        status, error = self.post({"action": "unknown"})
        self.assertEqual(status, 400)
        self.assertIn("append_group", error["error"])


if __name__ == "__main__":
    unittest.main()
