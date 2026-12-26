"""关注商品补单登记：存储、校验、HTTP 契约与迁移。"""
import http.client
import json
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import threading
import unittest
from urllib.parse import quote

from miao import db, query, schema, server, supplements

SHOP = "测试店"
OTHER_SHOP = "其他店"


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


class SupplementStorageTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.db_path = Path(tmp.name) / "miao.sqlite3"
        with db.write_connection(self.db_path) as conn:
            schema.ensure_miao_schema(conn)

    def test_list_orders_without_table_returns_empty(self):
        raw = sqlite3.connect(":memory:")
        self.addCleanup(raw.close)
        self.assertEqual(supplements.list_orders(raw, SHOP), [])
        self.assertEqual(supplements.list_orders(raw, None), [])

    def test_fresh_schema_and_legacy_v4_database_create_supplement_table(self):
        with db.read_connection(self.db_path) as conn:
            self.assertEqual(supplements.list_orders(conn, SHOP), [])

        legacy_path = self.db_path.with_name("legacy-v4.sqlite3")
        with db.write_connection(legacy_path) as conn:
            with db.immediate_transaction(conn):
                schema._migrate_initial(conn)
                schema._run_schema(conn, schema.REVIEW_SCHEMA)
                schema._run_schema(conn, schema.REVIEW_BINDING_SCHEMA)
                schema._run_schema(conn, schema.REVIEW_SENTIMENT_SCHEMA)
                conn.execute("PRAGMA user_version=4")
            self.assertEqual(conn.execute("PRAGMA user_version").fetchone()[0], 4)
            self.assertEqual(conn.execute(
                "SELECT COUNT(*) FROM sqlite_master WHERE type='table' AND name='supplement_orders'"
            ).fetchone()[0], 0)
            schema.ensure_miao_schema(conn)
            schema.ensure_miao_schema(conn)
            self.assertEqual(conn.execute("PRAGMA user_version").fetchone()[0], schema.SCHEMA_VERSION)
            self.assertEqual(conn.execute(
                "SELECT COUNT(*) FROM sqlite_master WHERE type='table' AND name='supplement_orders'"
            ).fetchone()[0], 1)
        with db.read_connection(legacy_path) as conn:
            self.assertEqual(supplements.list_orders(conn, SHOP), [])

    def test_add_list_update_and_shop_isolation(self):
        first = supplements.add_order(self.db_path, record())
        self.assertEqual(first, {**record(), "channel": "none"})
        supplements.add_order(self.db_path, record(
            order_id="ORDER-2", paid_at="2026-11-26T09:00", amount=88, units=1, buyers=0, uv=1,
        ))
        supplements.add_order(self.db_path, record(shop=OTHER_SHOP, order_id="ORDER-1"))

        with db.read_connection(self.db_path) as conn:
            items = supplements.list_orders(conn, SHOP)
            other = supplements.list_orders(conn, OTHER_SHOP)
        self.assertEqual([r["order_id"] for r in items], ["ORDER-2", "ORDER-1"])
        self.assertEqual([r["shop"] for r in other], [OTHER_SHOP])
        self.assertEqual(set(items[0]), {
            "shop", "item_id", "order_id", "paid_at", "amount", "units", "buyers", "uv", "channel",
        })
        self.assertEqual(items[0]["channel"], "none")
        self.assertIsInstance(items[1]["amount"], (int, float))
        self.assertEqual(items[1]["amount"], 199.5)

        # 同一店铺、商品、单号已登记：再次添加必须拒绝，禁止覆盖原记录。
        with self.assertRaises(supplements.SupplementDuplicate) as ctx:
            supplements.add_order(self.db_path, record(amount=300, units=3, buyers=0, uv=0))
        self.assertEqual(str(ctx.exception), "该商品订单已登记，请勿重复登记")
        with db.read_connection(self.db_path) as conn:
            items = supplements.list_orders(conn, SHOP)
        self.assertEqual(len(items), 2)
        original = next(r for r in items if r["order_id"] == "ORDER-1")
        self.assertEqual((original["amount"], original["units"],
                          original["buyers"], original["uv"]),
                         (199.5, 2, 1, 1))

    def test_same_order_other_item_and_other_shop_are_independent(self):
        supplements.add_order(self.db_path, record())
        supplements.add_order(self.db_path, record(item_id="202", amount=50, units=1))
        supplements.add_order(self.db_path, record(shop=OTHER_SHOP, item_id="303"))
        with db.read_connection(self.db_path) as conn:
            same_shop = supplements.list_orders(conn, SHOP)
            other_shop = supplements.list_orders(conn, OTHER_SHOP)
        self.assertEqual(
            [(r["item_id"], r["order_id"]) for r in same_shop],
            [("101", "ORDER-1"), ("202", "ORDER-1")],
        )
        self.assertEqual([r["item_id"] for r in other_shop], ["303"])
        with self.assertRaises(supplements.SupplementDuplicate):
            supplements.add_order(self.db_path, record(item_id="202"))

    def test_concurrent_add_order_allows_exactly_one_insert(self):
        barrier = threading.Barrier(2)
        outcomes = []
        lock = threading.Lock()

        def worker(amount):
            barrier.wait()
            try:
                supplements.add_order(self.db_path, record(amount=amount, units=1))
                outcome = "ok"
            except supplements.SupplementDuplicate:
                outcome = "duplicate"
            with lock:
                outcomes.append(outcome)

        threads = [
            threading.Thread(target=worker, args=(amount,))
            for amount in (10, 20)
        ]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        self.assertEqual(sorted(outcomes), ["duplicate", "ok"])
        with db.read_connection(self.db_path) as conn:
            items = supplements.list_orders(conn, SHOP)
        self.assertEqual(len(items), 1)
        self.assertIn(items[0]["amount"], (10, 20))

    def test_remove_by_key_and_missing_is_idempotent(self):
        supplements.add_order(self.db_path, record())
        self.assertEqual(supplements.remove_order(self.db_path, {
            "shop": SHOP, "item_id": "101", "order_id": "ORDER-1",
        }), SHOP)
        self.assertEqual(supplements.remove_order(self.db_path, {
            "shop": SHOP, "item_id": "101", "order_id": "ORDER-1",
        }), SHOP)
        with db.read_connection(self.db_path) as conn:
            self.assertEqual(supplements.list_orders(conn, SHOP), [])

    def test_daily_report_linkage_adds_supplement_count_and_deducts(self):
        day = "2026-11-26"
        with db.write_connection(self.db_path) as conn:
            conn.execute(
                "INSERT INTO watched_items(shop, item_id, alias, title, enabled, added_at, sort_order)"
                " VALUES (?, '101', '测试', '测试', 1, ?, 0)",
                (SHOP, day + "T00:00:00+08:00"),
            )
            conn.execute(
                "INSERT INTO warehouse_batch"
                "(shop, dataset, report_date, observed_at, scope, row_count, source_count, status, note)"
                " VALUES (?, 'sycm.daily_items', ?, ?, 'rank', 1, 1, 'matched_count', '')",
                (SHOP, day, day + "T09:00:00+08:00"),
            )
            conn.execute(
                "INSERT INTO warehouse_row(shop, dataset, report_date, scope, entity_id, title, attrs)"
                " VALUES (?, 'sycm.daily_items', ?, 'rank', '101', '测试', '{}')",
                (SHOP, day),
            )
            conn.executemany(
                "INSERT INTO warehouse_metric"
                "(shop, dataset, report_date, scope, entity_id, metric, value)"
                " VALUES (?, 'sycm.daily_items', ?, 'rank', '101', ?, ?)",
                [(SHOP, day, metric, value) for metric, value in (
                    ("payAmt", 1000), ("itmUv", 100), ("payItmCnt", 10), ("payByrCnt", 5),
                    ("itemCartCnt", 20), ("itemCltByrCnt", 8), ("sucRefundAmt", 0),
                    ("rfdSucGoodsAmt", 0), ("seGuideUv", 10), ("seGuidePayByrCnt", 1),
                )],
            )
        supplements.add_order(self.db_path, record(paid_at=day + "T10:30", amount=100, units=2))
        with db.read_connection(self.db_path, row_factory=sqlite3.Row) as conn:
            daily = query.get_watched_daily(conn, SHOP, day, day)
        metrics = daily["link_daily_board"][0]["rows"][0]["metrics"]
        self.assertEqual(metrics["supplement_count"], 1)
        self.assertEqual(metrics["pay_amt"], 900)
        self.assertEqual(metrics["pay_units"], 8)
        self.assertEqual(metrics["pay_buyers"], 4)
        self.assertEqual(metrics["uv"], 99)

    def test_validation_rejects_bad_records(self):
        bad_cases = [
            None, [], "x",
            record(shop=None), record(shop=123), record(shop="  "),
            record(item_id=None), record(item_id=101), record(item_id=" "),
            record(order_id=None), record(order_id=123), record(order_id=""),
            record(paid_at="2026-11-26 10:30"),
            record(paid_at="2026-11-26T10:30:00"),
            record(paid_at="2026-11-26T10:30+08:00"),
            record(paid_at="2026-02-30T10:30"),
            record(paid_at="2026-11-26T24:00"),
            record(paid_at=123),
            record(amount="199.5"), record(amount=True), record(amount=-0.01),
            record(amount=float("nan")), record(amount=float("inf")),
            record(amount=1e308), record(amount=supplements.MAX_AMOUNT + 1),
            record(amount=10 ** 400),
            record(units=0), record(units=-1), record(units=1.0),
            record(units=True), record(units="1"),
            record(units=2 ** 63), record(units=supplements.MAX_UNITS + 1),
            record(buyers=-1), record(buyers=2), record(buyers=True),
            record(buyers=0.0), record(buyers="1"),
            record(uv=-1), record(uv=2), record(uv=True), record(uv="0"),
        ]
        for bad in bad_cases:
            with self.subTest(payload=bad):
                with self.assertRaises(ValueError):
                    supplements.add_order(self.db_path, bad)
        missing_cases = []
        for key in ("shop", "item_id", "order_id", "paid_at", "amount", "units", "buyers", "uv"):
            payload = record()
            payload.pop(key)
            missing_cases.append(payload)
        for bad in missing_cases:
            with self.subTest(missing=set(record()) - set(bad)):
                with self.assertRaises(ValueError):
                    supplements.add_order(self.db_path, bad)
        with db.read_connection(self.db_path) as conn:
            self.assertEqual(supplements.list_orders(conn, SHOP), [])


class SupplementHttpTests(unittest.TestCase):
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

    def test_http_add_list_remove_contract(self):
        status, data = self.get("/api/supplements?shop=" + quote(SHOP))
        self.assertEqual((status, data), (200, {"items": []}))

        status, data = self.post({"action": "add", **record()})
        self.assertEqual(status, 200)
        self.assertEqual(set(data), {"items"})
        self.assertEqual(data["items"], [{**record(), "channel": "none"}])

        status, data = self.post({"action": "add", **record(
            order_id="ORDER-2", paid_at="2026-11-26T11:00", amount=50, units=1, buyers=0, uv=1,
        )})
        self.assertEqual(status, 200)
        self.assertEqual([r["order_id"] for r in data["items"]], ["ORDER-1", "ORDER-2"])

        status, data = self.post({"action": "add", **record(shop=OTHER_SHOP)})
        self.assertEqual(status, 200)
        self.assertEqual(data["items"], [{**record(shop=OTHER_SHOP), "channel": "none"}])

        status, data = self.get("/api/supplements?shop=" + quote(SHOP))
        self.assertEqual(status, 200)
        self.assertEqual(len(data["items"]), 2)
        self.assertTrue(all(r["shop"] == SHOP for r in data["items"]))

        status, data = self.post({
            "action": "remove", "shop": SHOP, "item_id": "101", "order_id": "ORDER-1",
        })
        self.assertEqual(status, 200)
        self.assertEqual([r["order_id"] for r in data["items"]], ["ORDER-2"])

        # 返回同结构；删除不存在的单号也返回当前列表。
        status, data = self.post({
            "action": "remove", "shop": SHOP, "item_id": "101", "order_id": "NOPE",
        })
        self.assertEqual(status, 200)
        self.assertEqual([r["order_id"] for r in data["items"]], ["ORDER-2"])

        status, data = self.get("/api/supplements?shop=" + quote(OTHER_SHOP))
        self.assertEqual(status, 200)
        self.assertEqual(len(data["items"]), 1)

    def test_http_rejects_invalid_action_and_payload(self):
        cases = [
            {"action": "unknown"},
            {"action": "add"},
            {"action": "add", **record(paid_at="2026-11-26 10:30")},
            {"action": "add", **record(units=0)},
            {"action": "add", **record(buyers=2)},
            {"action": "add", **record(uv=2)},
            {"action": "add", **record(amount="100")},
            {"action": "remove", "shop": SHOP},
            {"action": "remove", "shop": SHOP, "order_id": "ORDER-1"},
            {"action": "remove", "order_id": "ORDER-1"},
            {"action": "remove", "shop": SHOP, "order_id": 1},
        ]
        for payload in cases:
            with self.subTest(payload=payload):
                status, error = self.post(payload)
                self.assertEqual(status, 400)
                self.assertIn("error", error)

        # 非对象 JSON 也返回 400。
        self.client.request(
            "POST", "/api/supplements", json.dumps([1, 2, 3]).encode("utf-8"),
            {"Content-Type": "application/json"},
        )
        response = self.client.getresponse()
        self.assertEqual(response.status, 400)
        self.assertIn("error", json.loads(response.read()))

    def test_http_rejects_over_limit_amount_and_units(self):
        cases = [
            record(amount=1e308),
            record(amount=supplements.MAX_AMOUNT + 1),
            record(amount=10 ** 400),
            record(units=9223372036854775808),
            record(units=supplements.MAX_UNITS + 1),
        ]
        for payload in cases:
            with self.subTest(payload=payload):
                status, error = self.post({"action": "add", **payload})
                self.assertEqual(status, 400)
                self.assertIn("error", error)

        # 超限写入不得落库。
        status, data = self.get("/api/supplements?shop=" + quote(SHOP))
        self.assertEqual((status, data), (200, {"items": []}))

        # 上限本身仍可登记。
        status, data = self.post({"action": "add", **record(
            amount=supplements.MAX_AMOUNT, units=supplements.MAX_UNITS,
        )})
        self.assertEqual(status, 200)
        self.assertEqual(data["items"][0]["amount"], supplements.MAX_AMOUNT)
        self.assertEqual(data["items"][0]["units"], supplements.MAX_UNITS)

    def test_http_duplicate_add_returns_conflict_contract(self):
        status, data = self.post({"action": "add", **record()})
        self.assertEqual(status, 200)
        before = data["items"]

        status, data = self.post({"action": "add", **record(
            paid_at="2026-11-27T09:00", amount=300, units=3, buyers=0, uv=0, channel="search",
        )})
        self.assertEqual(status, 409)
        self.assertEqual(data, {
            "error": "该商品订单已登记，请勿重复登记",
            "code": "supplement_duplicate",
        })
        status, data = self.get("/api/supplements?shop=" + quote(SHOP))
        self.assertEqual(status, 200)
        self.assertEqual(data["items"], before)

        # 同店同单号不同商品、跨店同单号均允许分别登记。
        status, data = self.post({"action": "add", **record(item_id="202")})
        self.assertEqual(status, 200)
        self.assertEqual(len(data["items"]), 2)
        status, data = self.post({"action": "add", **record(shop=OTHER_SHOP)})
        self.assertEqual(status, 200)
        self.assertEqual([row["shop"] for row in data["items"]], [OTHER_SHOP])


if __name__ == "__main__":
    unittest.main()
