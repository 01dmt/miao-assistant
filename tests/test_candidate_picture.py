"""候选商品图片：同店精确匹配、旧库兼容与候选保留。"""
import json
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import unittest

from miao import _base_query as bq
from miao import db, schema

SHOP = "测试店"
OTHER_SHOP = "其他店"
ITEM = "300000000001"
OTHER_ITEM = "300000000002"
DAY = "2026-11-26"
SNAPSHOT = f"{DAY}T15:00:00+08:00"


class CandidatePictureTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.db_path = Path(tmp.name) / "miao.sqlite3"
        with db.write_connection(self.db_path) as conn:
            schema.ensure_miao_schema(conn)

    def seed_catalog(self, shop, items):
        """Seed latest_qn_catalog through the warehouse tables."""
        with db.write_connection(self.db_path) as conn:
            conn.execute(
                "INSERT OR REPLACE INTO warehouse_batch"
                "(shop, dataset, report_date, observed_at, scope, row_count, source_count, status, note)"
                " VALUES (?, 'qn.item_catalog', ?, ?, ?, ?, ?, 'matched_count', '')",
                (shop, DAY, SNAPSHOT, SNAPSHOT, len(items), len(items)),
            )
            conn.executemany(
                "INSERT OR REPLACE INTO warehouse_row"
                "(shop, dataset, report_date, scope, entity_id, title, attrs)"
                " VALUES (?, 'qn.item_catalog', ?, ?, ?, ?, ?)",
                [
                    (shop, DAY, SNAPSHOT, iid, title, json.dumps(attrs, ensure_ascii=False))
                    for iid, (title, attrs) in items.items()
                ],
            )

    def seed_watched(self, shop, item_id, pict_url="", *, enabled=1):
        with db.write_connection(self.db_path) as conn:
            conn.execute(
                "INSERT OR REPLACE INTO watched_items"
                "(shop, item_id, alias, title, pict_url, enabled, added_at, sort_order)"
                " VALUES (?, ?, '', ?, ?, ?, ?, 0)",
                (shop, item_id, item_id, pict_url, enabled, SNAPSHOT),
            )

    def listed(self, shop=SHOP):
        with db.read_connection(self.db_path, row_factory=sqlite3.Row) as conn:
            return bq.list_watched_items(conn, shop)

    def test_unwatched_candidate_returns_same_shop_catalog_picture(self):
        self.seed_catalog(SHOP, {
            ITEM: ("有图候选", {"state": "出售中", "pict_url": "https://img.example/candidate.jpg"}),
        })

        data = self.listed()

        self.assertEqual(data["items"], [])
        self.assertEqual(len(data["candidates"]), 1)
        self.assertEqual(data["candidates"][0]["item_id"], ITEM)
        self.assertEqual(data["candidates"][0]["pict_url"], "https://img.example/candidate.jpg")

    def test_protocol_relative_catalog_picture_matches_watch_add_normalization(self):
        self.seed_catalog(SHOP, {
            ITEM: ("候选", {"state": "出售中", "pictUrl": "//img.example/candidate.jpg"}),
        })

        candidate = self.listed()["candidates"][0]

        self.assertEqual(candidate["pict_url"], "https://img.example/candidate.jpg")

    def test_disabled_same_shop_watched_picture_is_reused_without_cross_shop_leak(self):
        self.seed_catalog(SHOP, {
            ITEM: ("候选", {"state": "出售中"}),
            OTHER_ITEM: ("无图候选", {"state": "出售中"}),
        })
        self.seed_watched(SHOP, ITEM, "https://img.example/same-shop.jpg", enabled=0)
        self.seed_watched(OTHER_SHOP, ITEM, "https://img.example/other-shop.jpg")
        self.seed_watched(OTHER_SHOP, OTHER_ITEM, "https://img.example/other-only.jpg")

        data = self.listed()
        by_id = {row["item_id"]: row for row in data["candidates"]}

        self.assertEqual(data["items"], [])
        self.assertEqual(by_id[ITEM]["pict_url"], "https://img.example/same-shop.jpg")
        self.assertEqual(by_id[OTHER_ITEM]["pict_url"], "")

    def test_missing_picture_keeps_candidate_present(self):
        self.seed_catalog(SHOP, {
            ITEM: ("无图候选", {"state": "出售中", "price": 99}),
        })

        candidates = self.listed()["candidates"]

        self.assertEqual([row["item_id"] for row in candidates], [ITEM])
        self.assertEqual(candidates[0]["pict_url"], "")

    def test_old_database_without_picture_columns_still_returns_candidates(self):
        old_path = self.db_path.with_name("old.sqlite3")
        with sqlite3.connect(old_path) as conn:
            conn.executescript(
                """
                CREATE TABLE watched_items (
                    shop TEXT NOT NULL,
                    item_id TEXT NOT NULL,
                    alias TEXT NOT NULL DEFAULT '',
                    title TEXT NOT NULL DEFAULT '',
                    enabled INTEGER NOT NULL DEFAULT 1,
                    added_at TEXT NOT NULL,
                    PRIMARY KEY (shop, item_id)
                ) WITHOUT ROWID;
                CREATE TABLE latest_qn_catalog (
                    shop TEXT NOT NULL,
                    item_id TEXT NOT NULL,
                    title TEXT,
                    state TEXT,
                    price NUMERIC,
                    stock NUMERIC,
                    sales_30d NUMERIC
                );
                """
            )
            conn.execute(
                "INSERT INTO latest_qn_catalog"
                "(shop, item_id, title, state, price, stock, sales_30d)"
                " VALUES (?, ?, '旧库候选', '出售中', 1, 2, 3)",
                (SHOP, ITEM),
            )

        with db.read_connection(old_path, row_factory=sqlite3.Row) as conn:
            data = bq.list_watched_items(conn, SHOP)

        self.assertEqual([row["item_id"] for row in data["candidates"]], [ITEM])
        self.assertEqual(data["candidates"][0]["pict_url"], "")


if __name__ == "__main__":
    unittest.main()
