"""关注商品自定义排序：迁移、CRUD、HTTP 契约与全链路传播。"""
import http.client
import json
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import threading
import unittest
from urllib.parse import urlencode

from miao import collector, db, notify, query, schema, server

SHOP = "测试店"
OTHER_SHOP = "A 其他店"
DAY = "2026-11-26"
SNAPSHOT = f"{DAY}T15:00:00+08:00"
LABELS = {"101": "春款", "102": "夏款", "103": "秋款", "104": "冬款"}
# 两个相邻整点快照，让 15:00 的增量跨度正好是 1 小时（异动窗口要求 0 < span <= 1.35）。
LIVE_SNAPSHOTS = ((f"{DAY}T14:00:00+08:00", 400), (SNAPSHOT, 800))


def _seed_batch(conn: sqlite3.Connection, dataset: str, observed_at: str, scope: str) -> None:
    conn.execute(
        "INSERT INTO warehouse_batch"
        "(shop, dataset, report_date, observed_at, scope, row_count, source_count, status, note)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, 'matched_count', '')",
        (SHOP, dataset, DAY, observed_at, scope, len(LABELS), len(LABELS)),
    )
    conn.executemany(
        "INSERT INTO warehouse_row"
        "(shop, dataset, report_date, scope, entity_id, title, attrs)"
        " VALUES (?, ?, ?, ?, ?, ?, ?)",
        (
            (SHOP, dataset, DAY, scope, iid, f"{label}商品标题", '{"state":"出售中"}')
            for iid, label in LABELS.items()
        ),
    )


def _seed_metric(conn: sqlite3.Connection, dataset: str, scope: str, metric: str, value: int) -> None:
    conn.executemany(
        "INSERT INTO warehouse_metric"
        "(shop, dataset, report_date, scope, entity_id, metric, value)"
        " VALUES (?, ?, ?, ?, ?, ?, ?)",
        ((SHOP, dataset, DAY, scope, iid, metric, value) for iid in LABELS),
    )


def seed_products(conn: sqlite3.Connection) -> None:
    """Catalog, two live snapshots and one settled daily batch covering every product."""
    _seed_batch(conn, "qn.item_catalog", SNAPSHOT, SNAPSHOT)
    _seed_batch(conn, "sycm.daily_items", SNAPSHOT, "rank")
    _seed_metric(conn, "sycm.daily_items", "rank", "itmUv", 800)
    for observed_at, uv in LIVE_SNAPSHOTS:
        _seed_batch(conn, "sycm.live_item_overview", observed_at, observed_at)
        _seed_metric(conn, "sycm.live_item_overview", observed_at, "itmUv", uv)
        _seed_metric(conn, "sycm.live_item_overview", observed_at, "payByrCnt", 0)


def hourly_labels(body: str) -> list[str]:
    """Product labels of the hourly report, in message order (「标签」 section headers)."""
    return [line[1:line.index("」")] for line in body.splitlines() if line.startswith("「")]


def daily_labels(body: str) -> list[str]:
    return [line[2:].split("  ")[0] for line in body.splitlines() if line.startswith("▸ ")]


def alert_labels(body: str) -> list[str]:
    return [line[2:].split(" · ")[0] for line in body.splitlines() if line.startswith("• ")]


class WatchedOrderTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.db_path = Path(tmp.name) / "miao.sqlite3"

    def seed_watches(self, item_ids=("101", "102", "103")):
        with db.write_connection(self.db_path) as conn:
            schema.ensure_miao_schema(conn)
            seed_products(conn)
        for iid in item_ids:
            collector.watch_add(self.db_path, SHOP, iid, LABELS[iid], verify_live=False)

    def sort_orders(self, shop=SHOP, *, enabled_only=False):
        sql = "SELECT item_id, sort_order FROM watched_items WHERE shop = ?"
        if enabled_only:
            sql += " AND enabled = 1"
        sql += " ORDER BY sort_order, added_at, item_id"
        with db.read_connection(self.db_path, row_factory=sqlite3.Row) as conn:
            return [(row["item_id"], row["sort_order"]) for row in conn.execute(sql, (shop,))]

    # 1. 老库迁移 ---------------------------------------------------------
    def test_legacy_migration_preserves_order_per_shop_and_is_idempotent(self):
        with sqlite3.connect(self.db_path) as conn:
            conn.executescript("""
                CREATE TABLE watched_items (
                    shop TEXT NOT NULL, item_id TEXT NOT NULL, alias TEXT NOT NULL DEFAULT '',
                    title TEXT NOT NULL DEFAULT '', enabled INTEGER NOT NULL DEFAULT 1,
                    added_at TEXT NOT NULL, PRIMARY KEY (shop, item_id)
                ) WITHOUT ROWID;
                INSERT INTO watched_items(shop, item_id, added_at) VALUES
                    ('甲', '101', '2026-11-25'),
                    ('甲', '103', '2026-11-24'),
                    ('甲', '102', '2026-11-24'),
                    ('乙', '104', '2026-11-23'),
                    ('乙', '101', '2026-11-25');
            """)
            schema.ensure_miao_schema(conn)
            rows = conn.execute(
                "SELECT shop, item_id, sort_order FROM watched_items ORDER BY shop, sort_order"
            ).fetchall()
            self.assertEqual(rows, [
                ("乙", "104", 0), ("乙", "101", 1),
                ("甲", "102", 0), ("甲", "103", 1), ("甲", "101", 2),
            ])
            conn.execute("UPDATE watched_items SET sort_order = 9 WHERE shop = '甲' AND item_id = '102'")
            schema.ensure_miao_schema(conn)
            self.assertEqual(conn.execute(
                "SELECT sort_order FROM watched_items WHERE shop = '甲' AND item_id = '102'"
            ).fetchone()[0], 9)

    # 2. 新增保尾、改别名保位 ---------------------------------------------
    def test_add_appends_tail_and_alias_update_keeps_position(self):
        self.seed_watches()
        self.assertEqual(self.sort_orders(enabled_only=True), [("101", 0), ("102", 1), ("103", 2)])
        collector.watch_add(self.db_path, SHOP, "104", LABELS["104"], verify_live=False)
        self.assertEqual(
            self.sort_orders(enabled_only=True),
            [("101", 0), ("102", 1), ("103", 2), ("104", 3)],
        )
        collector.watch_reorder(self.db_path, ["104", "102"], SHOP)
        collector.watch_update_alias(self.db_path, SHOP, "104", "冬款改名")
        collector.watch_add(self.db_path, SHOP, "104", "", verify_live=False)
        self.assertEqual(
            self.sort_orders(enabled_only=True),
            [("104", 0), ("102", 1), ("101", 2), ("103", 3)],
        )
        with db.read_connection(self.db_path, row_factory=sqlite3.Row) as conn:
            row = conn.execute(
                "SELECT alias FROM watched_items WHERE shop = ? AND item_id = '104'", (SHOP,)
            ).fetchone()
            self.assertEqual(row["alias"], "冬款改名")

    # 3. watch_reorder 契约 -----------------------------------------------
    def test_watch_reorder_cleans_input_and_compacts_positions(self):
        self.seed_watches()
        with db.write_connection(self.db_path) as conn:
            conn.executemany(
                "INSERT INTO watched_items(shop, item_id, enabled, added_at, sort_order)"
                " VALUES (?, ?, ?, ?, ?)",
                [(SHOP, "999", 0, SNAPSHOT, 8), (OTHER_SHOP, "103", 1, SNAPSHOT, 12)],
            )
        # trim、去重、空串丢弃；停用项与其他店铺的 ID 忽略；未提交项按原序追加
        self.assertEqual(
            collector.watch_reorder(self.db_path, [" 103 ", "", "103", "999", "102"], SHOP),
            ["103", "102", "101"],
        )
        self.assertEqual(self.sort_orders(enabled_only=True), [("103", 0), ("102", 1), ("101", 2)])
        # 未提交项保持原相对顺序并压紧到 0..n-1
        self.assertEqual(collector.watch_reorder(self.db_path, ["101"], SHOP), ["101", "103", "102"])
        self.assertEqual(self.sort_orders(enabled_only=True), [("101", 0), ("103", 1), ("102", 2)])
        # 停用项与其他店铺不受影响
        self.assertEqual(self.sort_orders(shop=OTHER_SHOP), [("103", 12)])
        self.assertEqual(self.sort_orders(), [("101", 0), ("103", 1), ("102", 2), ("999", 8)])
        # 全部未知 ID：返回当前顺序且不写库
        with db.write_connection(self.db_path) as conn:
            conn.execute(
                "UPDATE watched_items SET sort_order = 40 WHERE shop = ? AND item_id = '101'", (SHOP,)
            )
        self.assertEqual(collector.watch_reorder(self.db_path, ["888", "999"], SHOP),
                         ["103", "102", "101"])
        self.assertEqual(self.sort_orders(), [("103", 1), ("102", 2), ("999", 8), ("101", 40)])
        # 类型与空值校验
        for bad in ([], [" ", ""], "103", None, [103]):
            with self.subTest(item_ids=bad):
                with self.assertRaises(ValueError):
                    collector.watch_reorder(self.db_path, bad, SHOP)

    # 4. HTTP 契约 ---------------------------------------------------------
    def test_reorder_http_contract(self):
        self.seed_watches(("101", "102", "103", "104"))
        with db.write_connection(self.db_path) as conn:
            conn.execute(
                "INSERT INTO watched_items(shop, item_id, enabled, added_at, sort_order)"
                " VALUES (?, '103', 1, ?, 12)",
                (OTHER_SHOP, SNAPSHOT),
            )
        srv = server.ThreadingHTTPServer(("127.0.0.1", 0), server.make_handler(self.db_path))
        self.addCleanup(srv.server_close)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.addCleanup(srv.shutdown)
        client = http.client.HTTPConnection(*srv.server_address, timeout=5)
        self.addCleanup(client.close)

        def post(payload):
            client.request("POST", "/api/watched", json.dumps(payload),
                           {"Content-Type": "application/json"})
            response = client.getresponse()
            return response.status, json.loads(response.read())

        def get(path):
            client.request("GET", path)
            response = client.getresponse()
            return response.status, json.loads(response.read())

        # GET 暴露整数 sort_order
        status, data = get("/api/watched")
        self.assertEqual(status, 200)
        self.assertEqual(data["shop"], SHOP)
        self.assertEqual([(r["item_id"], r["sort_order"]) for r in data["items"]],
                         [("101", 0), ("102", 1), ("103", 2), ("104", 3)])
        self.assertTrue(all(isinstance(r["sort_order"], int) for r in data["items"]))

        # 5 种非法入参 → 400
        for invalid in ({}, {"item_ids": []}, {"item_ids": "104"}, {"item_ids": [" "]},
                        {"item_ids": [104]}):
            with self.subTest(payload=invalid):
                status, error = post({"action": "reorder", **invalid})
                self.assertEqual(status, 400)
                self.assertIn("error", error)

        # 省略 shop 按 GET 同规则解析默认店；返回与 GET 同形态的完整列表
        status, data = post({"action": "reorder", "item_ids": ["104", "101"]})
        self.assertEqual(status, 200)
        self.assertEqual(data["shop"], SHOP)
        self.assertEqual([(r["item_id"], r["sort_order"]) for r in data["items"]],
                         [("104", 0), ("101", 1), ("102", 2), ("103", 3)])
        self.assertEqual(get("/api/watched"), (200, data))

        # 多店铺隔离
        status, data = post({"action": "reorder", "shop": OTHER_SHOP, "item_ids": ["103"]})
        self.assertEqual(status, 200)
        self.assertEqual(data["shop"], OTHER_SHOP)
        self.assertEqual([(r["item_id"], r["sort_order"]) for r in data["items"]], [("103", 0)])
        self.assertEqual(get("/api/watched?" + urlencode({"shop": OTHER_SHOP})), (200, data))
        self.assertEqual(self.sort_orders(enabled_only=True),
                         [("104", 0), ("101", 1), ("102", 2), ("103", 3)])

    # 5. 全链路传播 --------------------------------------------------------
    def test_reorder_flows_through_boards_and_notification_messages(self):
        self.seed_watches(("101", "102", "103"))
        expected = ["103", "101", "102"]
        collector.watch_reorder(self.db_path, expected, SHOP)

        with db.read_connection(self.db_path, row_factory=sqlite3.Row) as conn:
            hourly = query.get_hourly_live(conn, SHOP)
            daily = query.get_watched_daily(conn, SHOP, DAY, DAY)
            ads = query.get_watched_campaigns(conn, SHOP)
            sku = query.get_watched_sku(conn, SHOP)
            title = query.get_watched_title(conn, SHOP)
            listed = query.list_watched_items(conn, SHOP)["items"]
        hourly_board = [row for row in hourly["link_hourly_board"] if row["watched"]]
        self.assertEqual([row["item_id"] for row in listed], expected)
        self.assertEqual([row["sort_order"] for row in listed], [0, 1, 2])
        self.assertEqual([row["item_id"] for row in hourly_board], expected)
        self.assertEqual([row["item_id"] for row in hourly["alerts"]], expected)
        self.assertEqual([row["item_id"] for row in daily["link_daily_board"]], expected)
        self.assertEqual([row["item_id"] for row in ads["items"]], expected)
        # 未指定商品时默认首项跟随自定义排序
        self.assertEqual(sku["item_id"], expected[0])
        self.assertEqual(title["item_id"], expected[0])

        labels = [LABELS[iid] for iid in expected]
        self.assertEqual(labels, ["秋款", "春款", "夏款"])
        hourly_body = notify.build_hourly_report_message(self.db_path)[2]
        daily_body = notify.build_daily_summary_message(self.db_path, DAY)[2]
        alert_body = notify.build_hourly_alert_message(self.db_path)[2]
        self.assertEqual(hourly_labels(hourly_body), labels)
        self.assertEqual(daily_labels(daily_body), labels)
        self.assertEqual(alert_labels(alert_body), labels)
        # 明确断言非空，避免 [] == [] 的假通过
        self.assertTrue(hourly_labels(hourly_body))
        self.assertTrue(daily_labels(daily_body))
        self.assertTrue(alert_labels(alert_body))

    def test_alert_order_prefers_item_order_over_severity(self):
        self.seed_watches(("101", "102", "103"))
        collector.watch_reorder(self.db_path, ["103", "101", "102"], SHOP)
        with db.read_connection(self.db_path, row_factory=sqlite3.Row) as conn:
            hourly = query.get_hourly_live(conn, SHOP)
        alerts = hourly["alerts"]
        self.assertEqual(len(alerts), 3)
        self.assertEqual([alert["item_id"] for alert in alerts], ["103", "101", "102"])
        self.assertTrue(all(alert["level"] == "warn" for alert in alerts))


if __name__ == "__main__":
    unittest.main()
