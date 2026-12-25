"""Exact-equivalence and performance tests for PromoItemMapIndex and catalog fast paths."""
from __future__ import annotations

from datetime import date, timedelta
import json
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import time
import unittest
from unittest.mock import patch

from miao import _base_query as bq
from miao import query
from miao.schema import ensure_miao_schema


SHOP = "性能测试店"

BIZ_BY_CHANNEL = {
    "ztc": "onebpSearch",
    "crowd": "onebpDisplay",
    "site": "onebpSite",
}


def _insert_batch(
    conn: sqlite3.Connection,
    dataset: str,
    report_date: str,
    scope: str,
    observed_at: str,
    rows: list[tuple[str, str, dict]],
    *,
    status: str = "matched_count",
    note: str = "",
    shop: str = SHOP,
) -> None:
    conn.execute(
        "INSERT OR REPLACE INTO warehouse_batch"
        "(shop, dataset, report_date, observed_at, scope, row_count, source_count, status, note)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (shop, dataset, report_date, observed_at, scope, len(rows), len(rows), status, note),
    )
    if rows:
        conn.executemany(
            "INSERT OR REPLACE INTO warehouse_row"
            "(shop, dataset, report_date, scope, entity_id, title, attrs)"
            " VALUES (?, ?, ?, ?, ?, ?, ?)",
            [
                (
                    shop,
                    dataset,
                    report_date,
                    scope,
                    str(entity_id),
                    title,
                    json.dumps(attrs, ensure_ascii=False),
                )
                for entity_id, title, attrs in rows
            ],
        )


def _promo_row(entity_id, channel, campaign_id, item_id, extra=None):
    attrs: dict = {}
    if channel:
        attrs["bizCode"] = BIZ_BY_CHANNEL[channel]
    if campaign_id is not None:
        attrs["campaign_id"] = campaign_id
    if item_id is not None:
        attrs["item_id"] = item_id
    if extra:
        attrs.update(extra)
    return (str(entity_id), "", attrs)


class _TempDbCase(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.db_path = Path(tmp.name) / "perf.sqlite3"
        self.conn = sqlite3.connect(self.db_path)
        self.conn.row_factory = sqlite3.Row
        self.addCleanup(self.conn.close)
        ensure_miao_schema(self.conn)

    def timed(self, fn):
        started = time.perf_counter()
        result = fn()
        return result, time.perf_counter() - started


class PromoItemMapEquivalenceTests(_TempDbCase):
    def seed_tricky_promo_units(self):
        # 2026-12-08: multiple snapshots in one day, same campaign_id across channels,
        # unknown channel, missing item_id, scene-inferred channel, ignored statuses.
        _insert_batch(
            self.conn, "alimama.promo_units", "2026-12-08",
            "2026-12-08T09:00:00+08:00", "2026-12-08T09:00:00+08:00",
            [
                _promo_row("a1", "ztc", "c1", "itemA"),
                _promo_row("a2", "crowd", "c1", "itemC"),
                _promo_row("a3", "ztc", "c2", "itemA"),
                _promo_row("a4", "", "c3", "itemX"),
                _promo_row("a5", "ztc", "c4", None),
                ("a6", "", {"campaign_id": "c15", "item_id": "itemN", "originalSceneName": "关键词推广"}),
                ("a7", "", {"campaign_id": "c16", "item_id": "itemO", "scene1Name": "人群定向"}),
            ],
        )
        _insert_batch(
            self.conn, "alimama.promo_units", "2026-12-08",
            "2026-12-08T15:00:00+08:00", "2026-12-08T15:00:00+08:00",
            [
                _promo_row("b1", "ztc", "c1", "itemB"),
                _promo_row("b2", "crowd", "c1", "itemD"),
                _promo_row("b3", "site", "c5", "itemS"),
            ],
        )
        # Non-final statuses must be ignored entirely.
        _insert_batch(
            self.conn, "alimama.promo_units", "2026-12-08",
            "2026-12-08T18:00:00+08:00", "2026-12-08T18:00:00+08:00",
            [_promo_row("p1", "ztc", "c1", "itemZ")],
            status="partial",
        )
        _insert_batch(
            self.conn, "alimama.promo_units", "2026-12-08",
            "2026-12-08T19:00:00+08:00", "2026-12-08T19:00:00+08:00",
            [_promo_row("m1", "ztc", "c1", "itemZ2")],
            status="missing",
        )
        # 2026-12-09: c2 updated, c6 first appears; a second snapshot whose observed_at
        # is later than its report_date (backfilled) to exercise non-monotonic obs ordering.
        _insert_batch(
            self.conn, "alimama.promo_units", "2026-12-09",
            "s-early", "2026-12-09T08:00:00+08:00",
            [
                _promo_row("e1", "ztc", "c2", "itemB"),
                _promo_row("e2", "ztc", "c6", "itemF"),
            ],
        )
        _insert_batch(
            self.conn, "alimama.promo_units", "2026-12-09",
            "s-late", "2026-12-12T10:00:00+08:00",
            [_promo_row("e3", "ztc", "c7", "itemG")],
        )
        # 2026-12-10: two scopes sharing the exact same instant (different observed_at
        # string formats) plus a later snapshot and an invalid observed_at snapshot.
        _insert_batch(
            self.conn, "alimama.promo_units", "2026-12-10",
            "scope-a", "2026-12-10T09:00:00+08:00",
            [_promo_row("f1", "ztc", "c2", "itemA")],
        )
        _insert_batch(
            self.conn, "alimama.promo_units", "2026-12-10",
            "scope-b", "2026-12-10 01:00:00",
            [_promo_row("f2", "ztc", "c2", "itemB")],
        )
        _insert_batch(
            self.conn, "alimama.promo_units", "2026-12-10",
            "2026-12-10T15:00:00+08:00", "2026-12-10T15:00:00+08:00",
            [_promo_row("f3", "site", "c8", "itemH")],
        )
        _insert_batch(
            self.conn, "alimama.promo_units", "2026-12-10",
            "invalid-obs", "not-a-timestamp",
            [_promo_row("f4", "ztc", "c9", "itemI")],
        )
        # 2026-12-11: c1 updated; c10 has duplicate item rows to test Counter counts.
        _insert_batch(
            self.conn, "alimama.promo_units", "2026-12-11",
            "2026-12-11T09:00:00+08:00", "2026-12-11T09:00:00+08:00",
            [
                _promo_row("g1", "ztc", "c1", "itemB2"),
                _promo_row("g2", "ztc", "c10", "itemJ"),
                _promo_row("g3", "ztc", "c10", "itemJ"),
                _promo_row("g4", "ztc", "c10", "itemJ2"),
            ],
        )
        # 2026-12-12: c3 (unknown channel) updated, c11 first appears.
        _insert_batch(
            self.conn, "alimama.promo_units", "2026-12-12",
            "2026-12-12T09:00:00+08:00", "2026-12-12T09:00:00+08:00",
            [
                _promo_row("h1", "", "c3", "itemY"),
                _promo_row("h2", "ztc", "c11", "itemK"),
            ],
        )
        # 2026-12-13: report_date is later than observed_at (early observation).
        _insert_batch(
            self.conn, "alimama.promo_units", "2026-12-13",
            "2026-12-13T09:00:00+08:00", "2026-12-10T00:00:00+08:00",
            [_promo_row("i1", "ztc", "c12", "itemL")],
        )
        # 2026-12-14: falsy item_id is ignored.
        _insert_batch(
            self.conn, "alimama.promo_units", "2026-12-14",
            "2026-12-14T09:00:00+08:00", "2026-12-14T09:00:00+08:00",
            [
                _promo_row("j1", "ztc", "c13", "itemM"),
                _promo_row("j2", "ztc", "c14", 0),
            ],
        )
        self.conn.commit()

    def test_mapping_for_matches_legacy_scan_across_full_grid(self):
        self.seed_tricky_promo_units()
        index = bq.PromoItemMapIndex(self.conn, SHOP)
        days = [
            "2026-12-06", "2026-12-07", "2026-12-08", "2026-12-09",
            "2026-12-10", "2026-12-11", "2026-12-12", "2026-12-13",
            "2026-12-14", "2026-12-15", "9999-12-31",
        ]
        timestamps = [
            None,
            "2026-12-08T00:00:00+08:00",
            "2026-12-09T09:00:00+08:00",
            "2026-12-10T09:00:00+08:00",
            "2026-12-10 01:00:00",
            "2026-12-10T15:00:00+08:00",
            "2026-12-10T23:59:59.999999+08:00",
            "2026-12-11T09:00:00+08:00",
            "2026-12-12T12:00:00+08:00",
            "not-a-timestamp",
        ]
        for day in days:
            for at in timestamps:
                for allow_future in (False, True):
                    expected = bq._promo_item_map(
                        self.conn, SHOP, day, at, allow_future_fallback=allow_future,
                    )
                    actual = index.mapping_for(day, at, allow_future_fallback=allow_future)
                    self.assertEqual(
                        actual, expected,
                        f"mismatch for day={day!r} at={at!r} allow_future={allow_future}",
                    )

    def test_specific_edge_cases(self):
        self.seed_tricky_promo_units()
        index = bq.PromoItemMapIndex(self.conn, SHOP)

        latest = index.mapping_for("2026-12-11")
        self.assertEqual(latest[("ztc", "c1")], {"itemB2": 1})
        # Paused campaign keeps its older crowd mapping.
        self.assertEqual(latest[("crowd", "c1")], {"itemD": 1})
        # Same instant tie is resolved by scope DESC ("scope-b" > "scope-a").
        self.assertEqual(latest[("ztc", "c2")], {"itemB": 1})
        # Invalid observed_at still resolves when at is None.
        self.assertEqual(latest[("ztc", "c9")], {"itemI": 1})
        # Scene-derived channels.
        self.assertEqual(latest[("ztc", "c15")], {"itemN": 1})
        self.assertEqual(latest[("crowd", "c16")], {"itemO": 1})
        # Counter counts multiple rows for the same item in one snapshot.
        self.assertEqual(latest[("ztc", "c10")], {"itemJ": 2, "itemJ2": 1})

        # Before any snapshot: no mapping unless future fallback is requested.
        self.assertEqual(index.mapping_for("2026-12-07"), {})
        fallback = index.mapping_for("2026-12-07", allow_future_fallback=True)
        self.assertEqual(fallback[("ztc", "c1")], {"itemA": 1})
        self.assertEqual(fallback[("ztc", "c6")], {"itemF": 1})
        # Within 2026-12-10, NULL obs sorts first ascending: invalid-obs snapshot wins
        # for c9; for c2 the same-instant tie resolves to scope-a in ascending order.
        self.assertEqual(fallback[("ztc", "c9")], {"itemI": 1})
        self.assertEqual(fallback[("ztc", "c2")], {"itemA": 1})

        # Backfilled snapshot (report_date <= day, obs > at) is not past, but is a
        # future candidate; early-observed future report_date also falls back.
        at = "2026-12-11T09:00:00+08:00"
        past_only = index.mapping_for("2026-12-11", at)
        self.assertNotIn(("ztc", "c7"), past_only)
        self.assertNotIn(("ztc", "c12"), past_only)
        with_future = index.mapping_for("2026-12-11", at, allow_future_fallback=True)
        self.assertEqual(with_future[("ztc", "c7")], {"itemG": 1})
        self.assertEqual(with_future[("ztc", "c12")], {"itemL": 1})
        # c1's 2026-12-11T09:00 snapshot is exactly at the target instant.
        self.assertEqual(with_future[("ztc", "c1")], {"itemB2": 1})

    def test_construction_runs_one_query_and_parses_json_once(self):
        self.seed_tricky_promo_units()
        expected_rows = self.conn.execute(
            "SELECT COUNT(*) FROM warehouse_batch b"
            " JOIN warehouse_row r ON r.shop=b.shop AND r.dataset=b.dataset"
            "  AND r.report_date=b.report_date AND r.scope=b.scope"
            " WHERE b.shop=? AND b.dataset='alimama.promo_units'"
            "  AND b.status IN ('matched_count','returned','empty')",
            (SHOP,),
        ).fetchone()[0]
        trace: list[str] = []
        self.conn.set_trace_callback(trace.append)
        loads: list[str] = []
        real_loads = json.loads
        try:
            with patch.object(
                bq.json,
                "loads",
                side_effect=lambda text, *a, **k: (loads.append(text), real_loads(text, *a, **k))[1],
            ):
                index = bq.PromoItemMapIndex(self.conn, SHOP)
        finally:
            self.conn.set_trace_callback(None)
        self.assertEqual(len(trace), 1)
        self.assertIn("alimama.promo_units", trace[0])
        self.assertEqual(len(loads), expected_rows)

        trace.clear()
        loads.clear()
        self.conn.set_trace_callback(trace.append)
        try:
            with patch.object(
                bq.json,
                "loads",
                side_effect=lambda text, *a, **k: (loads.append(text), real_loads(text, *a, **k))[1],
            ):
                first = index.mapping_for("2026-12-10", "2026-12-10T09:00:00+08:00")
                again = index.mapping_for("2026-12-10", "2026-12-10T09:00:00+08:00")
                future = index.mapping_for(
                    "2026-12-10", "2026-12-10T09:00:00+08:00", allow_future_fallback=True,
                )
        finally:
            self.conn.set_trace_callback(None)
        self.assertEqual(loads, [])
        # Only the cached SELECT julianday(?) target lookup may execute SQL.
        self.assertLessEqual(len(trace), 1)
        self.assertTrue(all("julianday" in statement for statement in trace))
        self.assertEqual(first, again)
        self.assertIsNot(first, again)
        self.assertNotEqual(first, future)
        self.assertEqual(first[("ztc", "c1")], {"itemB": 1})

    def test_mapping_for_returns_defensive_copies(self):
        self.seed_tricky_promo_units()
        index = bq.PromoItemMapIndex(self.conn, SHOP)
        at = "2026-12-10T09:00:00+08:00"
        first = index.mapping_for("2026-12-10", at)
        self.assertEqual(first[("ztc", "c1")], {"itemB": 1})
        first[("ztc", "c1")]["itemB"] = 999
        first[("ztc", "c1")]["injected"] = 1
        first.pop(("crowd", "c1"), None)
        second = index.mapping_for("2026-12-10", at)
        self.assertIsNot(first, second)
        self.assertIsNot(first[("ztc", "c1")], second[("ztc", "c1")])
        self.assertEqual(second[("ztc", "c1")], {"itemB": 1})
        self.assertIn(("crowd", "c1"), second)

    def test_non_dict_json_attrs_are_ignored(self):
        with self.conn:
            _insert_batch(
                self.conn, "alimama.promo_units", "2026-12-08",
                "2026-12-08T09:00:00+08:00", "2026-12-08T09:00:00+08:00",
                [
                    _promo_row("ok1", "ztc", "c1", "itemA"),
                    ("bad-array", "", []),
                    ("bad-string", "", "not-an-object"),
                    ("bad-null", "", None),
                ],
            )
            _insert_batch(
                self.conn, "alimama.promo_units", "2026-12-20",
                "2026-12-20T09:00:00+08:00", "2026-12-20T09:00:00+08:00",
                [
                    ("future-bad", "", []),
                    _promo_row("future-ok", "ztc", "c2", "itemB"),
                ],
            )
        at = "2026-12-08T23:59:59.999999+08:00"
        legacy = bq._promo_item_map(
            self.conn, SHOP, "2026-12-08", at, allow_future_fallback=True,
        )
        index = bq.PromoItemMapIndex(self.conn, SHOP)
        actual = index.mapping_for("2026-12-08", at, allow_future_fallback=True)
        self.assertEqual(actual, legacy)
        self.assertEqual(actual[("ztc", "c1")], {"itemA": 1})
        self.assertEqual(actual[("ztc", "c2")], {"itemB": 1})

    def test_bounded_index_excludes_later_days_and_observed_times(self):
        self.seed_tricky_promo_units()
        max_day = "2026-12-10"
        max_at = "2026-12-10T15:00:00+08:00"
        trace: list[str] = []
        self.conn.set_trace_callback(trace.append)
        try:
            index = bq.PromoItemMapIndex(
                self.conn, SHOP, max_day=max_day, max_at=max_at,
            )
            actual = index.mapping_for(max_day, max_at)
        finally:
            self.conn.set_trace_callback(None)
        expected = bq._promo_item_map(self.conn, SHOP, max_day, max_at)
        self.assertEqual(actual, expected)
        self.assertNotIn(("ztc", "c11"), actual)
        self.assertTrue(
            any(
                "b.report_date <=" in statement
                and "julianday(b.observed_at) <= julianday(" in statement
                for statement in trace
            ),
            trace,
        )


class LatestQnCatalogTests(_TempDbCase):
    DAY_OLD = "2026-10-01"
    DAY_NEW = "2026-10-15"
    OLD_AT = f"{DAY_OLD}T09:00:00+08:00"
    NEW_AT = f"{DAY_NEW}T09:00:00+08:00"

    def seed_catalog(self):
        with self.conn:
            _insert_batch(
                self.conn, "qn.item_catalog", self.DAY_OLD, self.OLD_AT, self.OLD_AT,
                [
                    ("i1", "旧标题1", {"state": "出售中", "sales_30d": 1}),
                    ("old-only", "旧商品", {"state": "出售中", "sales_30d": 99}),
                ],
            )
            _insert_batch(
                self.conn, "qn.item_catalog", self.DAY_NEW, self.NEW_AT, self.NEW_AT,
                [
                    ("i1", "新标题1", {"state": "出售中", "sales_30d": 30, "price": 10,
                                       "stock": 5, "pict_url": "//img.example/i1.jpg"}),
                    ("i2", "新标题2", {"state": "已下架", "sales_30d": 5}),
                    ("i3", "新标题3", {"state": "出售中", "sales_30d": 20}),
                    ("i4", "新标题4", {"state": "出售中", "sales_30d": 20}),
                ],
            )
            self.conn.executemany(
                "INSERT INTO watched_items(shop, item_id, alias, title, pict_url, enabled, added_at, sort_order)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                [
                    (SHOP, "i1", "主推", "", "", 1, self.NEW_AT, 0),
                    (SHOP, "i2", "", "自定义标题2", "https://img.example/w2.jpg", 1, self.NEW_AT, 1),
                    (SHOP, "i3", "", "", "", 0, self.NEW_AT, 2),
                ],
            )

    def test_list_watched_items_include_candidates_false_skips_catalog_candidates(self):
        self.seed_catalog()
        data = bq.list_watched_items(self.conn, SHOP, include_candidates=False)
        self.assertEqual(data["candidates"], [])
        self.assertEqual([item["item_id"] for item in data["items"]], ["i1", "i2"])
        first, second = data["items"]
        self.assertEqual(first["title"], "新标题1")
        self.assertEqual(first["qn_state"], "出售中")
        self.assertEqual(first["sort_order"], 0)
        # Explicit watched title wins over catalog title.
        self.assertEqual(second["title"], "自定义标题2")
        self.assertEqual(second["qn_state"], "已下架")
        self.assertEqual(second["pict_url"], "https://img.example/w2.jpg")

    def test_list_watched_items_candidates_use_latest_snapshot_and_ordering(self):
        self.seed_catalog()
        trace: list[str] = []
        self.conn.set_trace_callback(trace.append)
        try:
            data = bq.list_watched_items(self.conn, SHOP, include_candidates=True)
        finally:
            self.conn.set_trace_callback(None)
        candidates = data["candidates"]
        # Only the latest snapshot's catalog rows are returned (old-only is absent).
        self.assertEqual([c["item_id"] for c in candidates], ["i1", "i3", "i4", "i2"])
        self.assertEqual(candidates[0]["title"], "新标题1")
        self.assertEqual(candidates[0]["pict_url"], "https://img.example/i1.jpg")
        self.assertEqual(candidates[0]["state"], "出售中")
        self.assertEqual(candidates[0]["sales_30d"], 30)
        # Disabled watched item i3 reuses its watched picture (empty here) but keeps catalog data.
        self.assertEqual(candidates[1]["item_id"], "i3")
        self.assertEqual(candidates[1]["pict_url"], "")
        # The fast path never scans latest_qn_catalog view.
        self.assertTrue(trace)
        self.assertFalse(
            any("FROM latest_qn_catalog" in statement for statement in trace),
            trace,
        )
        self.assertTrue(
            any(
                "JOIN warehouse_row r" in statement
                and "r.report_date = b.report_date" in statement
                and "r.scope = b.scope" in statement
                for statement in trace
            ),
            trace,
        )

    def test_read_latest_qn_catalog_item_ids_and_attrs(self):
        self.seed_catalog()
        rows = bq._read_latest_qn_catalog(self.conn, SHOP, item_ids=["i2"])
        self.assertEqual([row["item_id"] for row in rows], ["i2"])
        self.assertEqual(rows[0]["title"], "新标题2")
        self.assertEqual(rows[0]["observed_at"], self.NEW_AT)
        self.assertNotIn("attrs", rows[0])
        rows_with_attrs = bq._read_latest_qn_catalog(
            self.conn, SHOP, item_ids=["i2"], include_attrs=True,
        )
        self.assertIn("attrs", rows_with_attrs[0])
        self.assertEqual(json.loads(rows_with_attrs[0]["attrs"])["state"], "已下架")
        self.assertEqual(bq._read_latest_qn_catalog(self.conn, SHOP, item_ids=[]), [])
        # Watched-only lookup returns the catalog title for items missing a watched title.
        self.assertEqual(
            bq._read_latest_qn_catalog(self.conn, SHOP, item_ids=["i1"])[0]["title"],
            "新标题1",
        )

    def test_custom_latest_qn_catalog_table_fallback(self):
        old_path = Path(self.db_path).with_name("old.sqlite3")
        with sqlite3.connect(old_path) as conn:
            conn.executescript(
                """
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
                "INSERT INTO latest_qn_catalog VALUES (?, 'legacy-1', '旧库标题', '出售中', 1, 2, 3)",
                (SHOP,),
            )
        old_conn = sqlite3.connect(old_path)
        old_conn.row_factory = sqlite3.Row
        self.addCleanup(old_conn.close)
        rows = bq._read_latest_qn_catalog(old_conn, SHOP)
        self.assertEqual([row["item_id"] for row in rows], ["legacy-1"])
        self.assertEqual(rows[0]["title"], "旧库标题")
        self.assertEqual(rows[0]["state"], "出售中")
        self.assertEqual(bq._read_latest_qn_catalog(old_conn, SHOP, item_ids=["missing"]), [])

    def test_multi_report_date_same_max_scope_returns_all_batches(self):
        with self.conn:
            _insert_batch(
                self.conn, "qn.item_catalog", "2026-10-01", "shared-max-scope",
                "2026-10-01T09:00:00+08:00",
                [
                    ("i1", "旧标题1", {"state": "出售中", "sales_30d": 1}),
                    ("old-only", "旧商品", {"state": "出售中", "sales_30d": 99}),
                ],
            )
            _insert_batch(
                self.conn, "qn.item_catalog", "2026-10-15", "shared-max-scope",
                "2026-10-15T09:00:00+08:00",
                [
                    ("i1", "新标题1", {"state": "出售中", "sales_30d": 30}),
                    ("i2", "新标题2", {"state": "已下架", "sales_30d": 5}),
                ],
            )
        view_rows = [
            dict(row) for row in self.conn.execute(
                "SELECT * FROM latest_qn_catalog WHERE shop = ?", (SHOP,),
            )
        ]
        fast_rows = bq._read_latest_qn_catalog(self.conn, SHOP, include_attrs=True)
        self.assertEqual(len(view_rows), 4)
        self.assertEqual(len(fast_rows), 4)

        def sort_key(row):
            return (row["item_id"], row["observed_at"], row["title"])

        self.assertEqual(sorted(fast_rows, key=sort_key), sorted(view_rows, key=sort_key))
        self.assertEqual(
            {row["item_id"] for row in fast_rows}, {"i1", "old-only", "i2"},
        )
        candidates = bq.list_watched_items(self.conn, SHOP)["candidates"]
        self.assertEqual(
            {c["item_id"] for c in candidates}, {"i1", "old-only", "i2"},
        )

    def test_custom_latest_qn_catalog_view_is_not_bypassed(self):
        with self.conn:
            # Canonical warehouse rows that a warehouse fast path would wrongly return.
            _insert_batch(
                self.conn, "qn.item_catalog", self.DAY_NEW, self.NEW_AT, self.NEW_AT,
                [("i1", "仓库标题", {"state": "出售中", "sales_30d": 10})],
            )
            self.conn.execute("DROP VIEW latest_qn_catalog")
            self.conn.execute(
                "CREATE TABLE custom_catalog_source"
                "(shop TEXT, observed_at TEXT, item_id TEXT, title TEXT, state TEXT,"
                " price NUMERIC, stock NUMERIC, sales_30d NUMERIC, attrs TEXT)"
            )
            self.conn.execute(
                "INSERT INTO custom_catalog_source VALUES"
                " (?, 'custom-at', 'custom-1', '自定义视图商品', '出售中', 9.5, 7, 123,"
                "  '{\"state\":\"出售中\"}')",
                (SHOP,),
            )
            self.conn.execute(
                "CREATE VIEW latest_qn_catalog AS SELECT * FROM custom_catalog_source"
            )
        trace: list[str] = []
        self.conn.set_trace_callback(trace.append)
        try:
            rows = bq._read_latest_qn_catalog(
                self.conn, SHOP, include_attrs=True, order_candidates=True,
            )
        finally:
            self.conn.set_trace_callback(None)
        self.assertEqual([row["item_id"] for row in rows], ["custom-1"])
        self.assertEqual(rows[0]["title"], "自定义视图商品")
        self.assertFalse(any("target_batches" in statement for statement in trace), trace)
        self.assertTrue(
            any("FROM latest_qn_catalog" in statement for statement in trace), trace,
        )
        candidates = bq.list_watched_items(self.conn, SHOP)["candidates"]
        self.assertEqual([c["item_id"] for c in candidates], ["custom-1"])

    def test_custom_view_with_uppercase_json_path_literal_is_not_bypassed(self):
        with self.conn:
            _insert_batch(
                self.conn, "qn.item_catalog", self.DAY_NEW, self.NEW_AT, self.NEW_AT,
                [("i1", "仓库标题", {"state": "出售中", "sales_30d": 10})],
            )
            self.conn.execute(
                "INSERT INTO watched_items"
                "(shop, item_id, alias, title, pict_url, enabled, added_at, sort_order)"
                " VALUES (?, 'i1', '', '', '', 1, ?, 0)",
                (SHOP, self.NEW_AT),
            )
            self.conn.execute("DROP VIEW latest_qn_catalog")
            self.conn.execute(
                """
                CREATE VIEW latest_qn_catalog AS
                    SELECT e.shop, e.observed_at, e.entity_id AS item_id, e.title,
                           json_extract(e.attrs, '$.STATE') AS state,
                           json_extract(e.attrs, '$.price') AS price,
                           json_extract(e.attrs, '$.stock') AS stock,
                           json_extract(e.attrs, '$.sales_30d') AS sales_30d,
                           e.attrs
                    FROM warehouse_entities e
                    WHERE e.dataset = 'qn.item_catalog' AND e.scope = (
                      SELECT MAX(b.scope) FROM warehouse_batch b
                      WHERE b.shop = e.shop AND b.dataset = e.dataset
                        AND instr(b.scope, '/') = 0 AND b.status IN ('matched_count', 'empty')
                    )
                """
            )
        direct = self.conn.execute(
            "SELECT state FROM latest_qn_catalog WHERE shop = ? AND item_id = 'i1'",
            (SHOP,),
        ).fetchone()
        self.assertIsNone(direct["state"])
        trace: list[str] = []
        self.conn.set_trace_callback(trace.append)
        try:
            data = bq.list_watched_items(self.conn, SHOP)
        finally:
            self.conn.set_trace_callback(None)
        self.assertEqual(data["items"][0]["item_id"], "i1")
        self.assertIsNone(data["items"][0]["qn_state"])
        candidate = next(c for c in data["candidates"] if c["item_id"] == "i1")
        self.assertIsNone(candidate["state"])
        self.assertTrue(
            any("FROM latest_qn_catalog" in statement for statement in trace), trace,
        )
        self.assertFalse(any("target_batches" in statement for statement in trace), trace)

    def test_candidate_ordering_matches_sqlite_integer_cast(self):
        rows = [
            ("a-20", "二十", {"state": "出售中", "sales_30d": "20"}),
            ("b-20f", "二十点九", {"state": "出售中", "sales_30d": "20.9"}),
            ("c-fullwidth", "全角", {"state": "出售中", "sales_30d": "１２"}),
            ("d-huge-short", "大数1", {
                "state": "出售中", "sales_30d": "999999999999999999999999999999",
            }),
            ("e-huge-long", "大数2", {
                "state": "出售中",
                "sales_30d": "1234567890123456789012345678901234567890",
            }),
            ("f-five", "五", {"state": "出售中", "sales_30d": 5}),
            ("g-offline", "下架", {"state": "已下架", "sales_30d": 999}),
            ("h-null", "空", {"state": "出售中"}),
            ("i-negative", "负", {"state": "出售中", "sales_30d": -5}),
        ]
        with self.conn:
            _insert_batch(
                self.conn, "qn.item_catalog", self.DAY_NEW, self.NEW_AT, self.NEW_AT, rows,
            )
            self.conn.execute(
                "INSERT INTO warehouse_row"
                "(shop, dataset, report_date, scope, entity_id, title, attrs)"
                " VALUES (?, 'qn.item_catalog', ?, ?, 'j-inf', '无穷', ?)",
                (SHOP, self.DAY_NEW, self.NEW_AT,
                 '{"state":"出售中","sales_30d":1e999}'),
            )
        expected = [
            row["item_id"] for row in self.conn.execute(
                "SELECT item_id FROM latest_qn_catalog WHERE shop = ? "
                "ORDER BY CASE WHEN state = '出售中' THEN 0 ELSE 1 END, "
                "COALESCE(CAST(sales_30d AS INTEGER), 0) DESC, item_id",
                (SHOP,),
            )
        ]
        candidates = bq.list_watched_items(self.conn, SHOP)["candidates"]
        self.assertEqual([c["item_id"] for c in candidates], expected)
        # SQLite only parses ASCII digits; Python's \d would treat full-width digits as 12.
        self.assertEqual(
            self.conn.execute("SELECT CAST('１２' AS INTEGER)").fetchone()[0], 0,
        )


class HourlyLiveRegressionTests(_TempDbCase):
    DAY = "2026-12-01"
    NEXT_DAY = "2026-12-02"
    CAMPAIGNS = [
        ("c1", "ztc", BIZ_BY_CHANNEL["ztc"], "i1"),
        ("c2", "crowd", BIZ_BY_CHANNEL["crowd"], "i2"),
    ]

    def seed_live_day(self, *, promo_extra_rows=None, promo_next_day_rows=None):
        with self.conn:
            self.conn.executemany(
                "INSERT INTO watched_items(shop, item_id, alias, title, pict_url, enabled, added_at, sort_order)"
                " VALUES (?, ?, '', ?, '', 1, ?, ?)",
                [
                    (SHOP, "i1", "商品i1", f"{self.DAY}T00:00:00+08:00", 0),
                    (SHOP, "i2", "商品i2", f"{self.DAY}T00:00:00+08:00", 1),
                ],
            )
            promo_rows = [
                _promo_row(cid, channel, cid, item_id)
                for cid, channel, _biz, item_id in self.CAMPAIGNS
            ]
            if promo_extra_rows:
                promo_rows.extend(promo_extra_rows)
            _insert_batch(
                self.conn, "alimama.promo_units", self.DAY,
                f"{self.DAY}T00:00:00+08:00", f"{self.DAY}T00:00:00+08:00",
                promo_rows,
            )
            if promo_next_day_rows:
                _insert_batch(
                    self.conn, "alimama.promo_units", self.NEXT_DAY,
                    f"{self.NEXT_DAY}T00:00:00+08:00", f"{self.NEXT_DAY}T00:00:00+08:00",
                    promo_next_day_rows,
                )
            live_batches = []
            live_rows = []
            live_metrics = []
            for hour in (0, 1):
                stamp = f"{self.DAY}T{hour:02d}:00:00+08:00"
                live_batches.append(
                    (SHOP, "alimama.live_campaigns", self.DAY, stamp, stamp,
                     len(self.CAMPAIGNS), len(self.CAMPAIGNS), "matched_count", ""),
                )
                for cid, _channel, biz, _item_id in self.CAMPAIGNS:
                    live_rows.append((
                        SHOP, "alimama.live_campaigns", self.DAY, stamp, cid, f"计划{cid}",
                        json.dumps({"campaign_id": cid, "bizCode": biz}, ensure_ascii=False),
                    ))
                    charge = 100 + hour * 10 + (0 if cid == "c1" else 1)
                    for metric, value in (
                        ("charge", charge), ("adPv", 1000), ("click", 50),
                        ("alipayInshopAmt", 200), ("alipayInshopNum", 4),
                    ):
                        live_metrics.append((
                            SHOP, "alimama.live_campaigns", self.DAY, stamp, cid,
                            metric, value, None, None, None,
                        ))
            self.conn.executemany(
                "INSERT INTO warehouse_batch"
                "(shop, dataset, report_date, observed_at, scope, row_count, source_count, status, note)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                live_batches,
            )
            self.conn.executemany(
                "INSERT INTO warehouse_row"
                "(shop, dataset, report_date, scope, entity_id, title, attrs)"
                " VALUES (?, ?, ?, ?, ?, ?, ?)",
                live_rows,
            )
            self.conn.executemany(
                "INSERT INTO warehouse_metric"
                "(shop, dataset, report_date, scope, entity_id, metric, value, cycle_raw, sync_raw, year_sync_raw)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                live_metrics,
            )

    def test_hourly_live_tolerates_non_dict_promo_attrs(self):
        self.seed_live_day(
            promo_extra_rows=[
                ("bad-array", "", []),
                ("bad-string", "", "not-an-object"),
            ],
            promo_next_day_rows=[("future-bad", "", [])],
        )
        result = query.get_hourly_live(self.conn, SHOP, report_date=self.DAY)
        self.assertEqual(len(result["ad_hourly"]), 2)
        self.assertEqual(len(result["link_hourly_board"]), 2)
        self.assertTrue(all(item["watched"] for item in result["link_hourly_board"]))

    def test_queries_skip_promo_index_when_no_campaigns_exist(self):
        with self.conn:
            self.conn.execute(
                "INSERT INTO watched_items"
                "(shop, item_id, alias, title, pict_url, enabled, added_at, sort_order)"
                " VALUES (?, 'i1', '', '', '', 1, ?, 0)",
                (SHOP, f"{self.DAY}T00:00:00+08:00"),
            )
        with patch.object(
            bq, "PromoItemMapIndex", side_effect=AssertionError("unexpected promo index build"),
        ):
            daily = query.get_watched_daily(self.conn, SHOP)
            campaigns = query.get_watched_campaigns(self.conn, SHOP)
        self.assertEqual(daily["daily_ad_totals"], {})
        self.assertEqual(campaigns["watched_count"], 1)
        self.assertEqual(campaigns["items"][0]["campaigns"], [])

    def test_hourly_live_day1_does_not_scan_future_promo_history(self):
        history_days = 210
        promo_campaigns = 40
        snapshots_per_day = 12
        start = date(2026, 3, 1)
        days = [(start + timedelta(days=i)).isoformat() for i in range(history_days)]
        campaign_ids = [f"c{i}" for i in range(1, promo_campaigns + 1)]
        with self.conn:
            self.conn.executemany(
                "INSERT INTO watched_items(shop, item_id, alias, title, pict_url, enabled, added_at, sort_order)"
                " VALUES (?, ?, '', ?, '', 1, ?, ?)",
                [
                    (SHOP, "i1", "商品i1", f"{days[0]}T00:00:00+08:00", 0),
                    (SHOP, "i2", "商品i2", f"{days[0]}T00:00:00+08:00", 1),
                ],
            )
            batch_rows = []
            row_rows = []
            for day in days:
                for hour in range(snapshots_per_day):
                    stamp = f"{day}T{hour:02d}:00:00+08:00"
                    batch_rows.append(
                        (SHOP, "alimama.promo_units", day, stamp, stamp,
                         promo_campaigns, promo_campaigns, "matched_count", ""),
                    )
                    for index, cid in enumerate(campaign_ids):
                        channel = ("ztc", "crowd", "site")[index % 3]
                        attrs = json.dumps({
                            "bizCode": BIZ_BY_CHANNEL[channel],
                            "campaign_id": cid,
                            "item_id": f"i{(index % 2) + 1}",
                        }, ensure_ascii=False)
                        row_rows.append((
                            SHOP, "alimama.promo_units", day, stamp, cid, cid, attrs,
                        ))
                if len(row_rows) >= 20000:
                    self.conn.executemany(
                        "INSERT INTO warehouse_batch"
                        "(shop, dataset, report_date, observed_at, scope, row_count, source_count, status, note)"
                        " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                        batch_rows,
                    )
                    self.conn.executemany(
                        "INSERT INTO warehouse_row"
                        "(shop, dataset, report_date, scope, entity_id, title, attrs)"
                        " VALUES (?, ?, ?, ?, ?, ?, ?)",
                        row_rows,
                    )
                    batch_rows.clear()
                    row_rows.clear()
            if batch_rows or row_rows:
                self.conn.executemany(
                    "INSERT INTO warehouse_batch"
                    "(shop, dataset, report_date, observed_at, scope, row_count, source_count, status, note)"
                    " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    batch_rows,
                )
                self.conn.executemany(
                    "INSERT INTO warehouse_row"
                    "(shop, dataset, report_date, scope, entity_id, title, attrs)"
                    " VALUES (?, ?, ?, ?, ?, ?, ?)",
                    row_rows,
                )

            day1 = days[0]
            live_batches = []
            live_rows = []
            live_metrics = []
            for hour in (0, 1):
                stamp = f"{day1}T{hour:02d}:00:00+08:00"
                live_batches.append(
                    (SHOP, "alimama.live_campaigns", day1, stamp, stamp, 2, 2, "matched_count", ""),
                )
                for cid, channel in (("c1", "ztc"), ("c2", "crowd")):
                    live_rows.append((
                        SHOP, "alimama.live_campaigns", day1, stamp, cid, f"计划{cid}",
                        json.dumps({
                            "campaign_id": cid, "bizCode": BIZ_BY_CHANNEL[channel],
                        }, ensure_ascii=False),
                    ))
                    for metric, value in (
                        ("charge", 100 + hour * 10), ("adPv", 1000), ("click", 50),
                        ("alipayInshopAmt", 200), ("alipayInshopNum", 4),
                    ):
                        live_metrics.append((
                            SHOP, "alimama.live_campaigns", day1, stamp, cid,
                            metric, value, None, None, None,
                        ))
            self.conn.executemany(
                "INSERT INTO warehouse_batch"
                "(shop, dataset, report_date, observed_at, scope, row_count, source_count, status, note)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                live_batches,
            )
            self.conn.executemany(
                "INSERT INTO warehouse_row"
                "(shop, dataset, report_date, scope, entity_id, title, attrs)"
                " VALUES (?, ?, ?, ?, ?, ?, ?)",
                live_rows,
            )
            self.conn.executemany(
                "INSERT INTO warehouse_metric"
                "(shop, dataset, report_date, scope, entity_id, metric, value, cycle_raw, sync_raw, year_sync_raw)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                live_metrics,
            )

        trace: list[str] = []
        self.conn.set_trace_callback(trace.append)
        try:
            result, seconds = self.timed(
                lambda: query.get_hourly_live(self.conn, SHOP, report_date=day1),
            )
        finally:
            self.conn.set_trace_callback(None)
        promo_sqls = [statement for statement in trace if "alimama.promo_units" in statement]
        self.assertTrue(promo_sqls)
        self.assertTrue(
            all(
                "b.report_date <=" in statement
                and "julianday(b.observed_at) <= julianday(" in statement
                for statement in promo_sqls
            ),
            promo_sqls,
        )
        self.assertEqual(len(result["ad_hourly"]), 2)
        self.assertEqual(result["ad_hourly"][-1]["cumulative"]["spend"], 220)
        self.assertEqual(result["ad_hourly"][-1]["delta"]["spend"], 20)
        print(f"\nday-1 bounded hourly benchmark: {seconds * 1000:.1f}ms")
        self.assertLess(seconds, 0.05, f"day-1 get_hourly_live took {seconds:.3f}s")


class QueryPerformanceBenchmarkTests(_TempDbCase):
    BASE_DAY = date(2026, 9, 1)
    NUM_DAYS = 45
    HOURS = list(range(0, 24, 2))  # 12 snapshots/day
    CAMPAIGN_COUNT = 40
    WATCHED_ITEMS = ["i1", "i2", "i3", "i4", "i5"]
    AD_METRICS = (
        "charge", "alipayInshopAmt", "adPv", "click",
        "alipayDirNum", "cartInshopNum", "itemColInshopNum", "alipayInshopNum",
    )

    def campaigns(self):
        result = []
        for index in range(1, self.CAMPAIGN_COUNT + 1):
            channel = ("ztc", "crowd", "site")[index % 3]
            item_id = self.WATCHED_ITEMS[(index - 1) % len(self.WATCHED_ITEMS)]
            result.append((f"c{index}", channel, BIZ_BY_CHANNEL[channel], item_id, index))
        return result

    def seed_benchmark(self):
        days = [(self.BASE_DAY + timedelta(days=i)).isoformat() for i in range(self.NUM_DAYS)]
        campaigns = self.campaigns()
        with self.conn:
            # 1. Promo units: 45 days x 12 snapshots/day x 40 rows = 21,600 rows.
            batch_rows = []
            promo_rows = []
            for day in days:
                for hour in self.HOURS:
                    stamp = f"{day}T{hour:02d}:00:00+08:00"
                    batch_rows.append(
                        (SHOP, "alimama.promo_units", day, stamp, stamp, len(campaigns), len(campaigns),
                         "matched_count", ""),
                    )
                    for cid, channel, biz, item_id, _ in campaigns:
                        attrs = json.dumps(
                            {"bizCode": biz, "campaign_id": cid, "item_id": item_id},
                            ensure_ascii=False,
                        )
                        promo_rows.append((SHOP, "alimama.promo_units", day, stamp, cid, cid, attrs))
            self.conn.executemany(
                "INSERT INTO warehouse_batch"
                "(shop, dataset, report_date, observed_at, scope, row_count, source_count, status, note)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                batch_rows,
            )
            self.conn.executemany(
                "INSERT INTO warehouse_row"
                "(shop, dataset, report_date, scope, entity_id, title, attrs)"
                " VALUES (?, ?, ?, ?, ?, ?, ?)",
                promo_rows,
            )

            # 2. Watched items + 45 days of settled daily items and campaigns.
            self.conn.executemany(
                "INSERT INTO watched_items(shop, item_id, alias, title, pict_url, enabled, added_at, sort_order)"
                " VALUES (?, ?, '', ?, '', 1, ?, ?)",
                [
                    (SHOP, item_id, f"商品{item_id}", f"{days[0]}T00:00:00+08:00", idx)
                    for idx, item_id in enumerate(self.WATCHED_ITEMS)
                ],
            )
            daily_batches = []
            daily_item_rows = []
            daily_item_metrics = []
            campaign_batches = []
            campaign_rows = []
            campaign_metrics = []
            for day in days:
                stamp = f"{day}T23:00:00+08:00"
                daily_batches.append(
                    (SHOP, "sycm.daily_items", day, stamp, "rank", len(self.WATCHED_ITEMS),
                     len(self.WATCHED_ITEMS), "matched_count", ""),
                )
                for item_id in self.WATCHED_ITEMS:
                    daily_item_rows.append((SHOP, "sycm.daily_items", day, "rank", item_id, f"商品{item_id}", "{}"))
                    for metric, value in (
                        ("payAmt", 1000), ("sucRefundAmt", 50), ("rfdSucGoodsAmt", 0),
                        ("itmUv", 500), ("payItmCnt", 20), ("payByrCnt", 18),
                        ("itemCartCnt", 30), ("itemCltByrCnt", 12),
                        ("seGuideUv", 80), ("seGuidePayByrCnt", 6),
                    ):
                        daily_item_metrics.append(
                            (SHOP, "sycm.daily_items", day, "rank", item_id, metric, value, None, None, None),
                        )
                campaign_batches.append(
                    (SHOP, "alimama.campaigns", day, stamp, "15d", len(campaigns), len(campaigns),
                     "matched_count", ""),
                )
                for cid, channel, biz, item_id, index in campaigns:
                    campaign_rows.append(
                        (SHOP, "alimama.campaigns", day, "15d", cid, f"计划{cid}",
                         json.dumps({"campaign_id": cid, "bizCode": biz, "item_id": item_id}, ensure_ascii=False)),
                    )
                    for metric, value in (
                        ("charge", 100 + index),
                        ("alipayInshopAmt", 200 + index * 2),
                        ("adPv", 1000),
                        ("click", 50),
                        ("alipayDirNum", 2),
                        ("cartInshopNum", 3),
                        ("itemColInshopNum", 1),
                        ("alipayInshopNum", 4),
                    ):
                        campaign_metrics.append(
                            (SHOP, "alimama.campaigns", day, "15d", cid, metric, value, None, None, None),
                        )
            self.conn.executemany(
                "INSERT INTO warehouse_batch"
                "(shop, dataset, report_date, observed_at, scope, row_count, source_count, status, note)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                daily_batches + campaign_batches,
            )
            self.conn.executemany(
                "INSERT INTO warehouse_row"
                "(shop, dataset, report_date, scope, entity_id, title, attrs)"
                " VALUES (?, ?, ?, ?, ?, ?, ?)",
                daily_item_rows + campaign_rows,
            )
            self.conn.executemany(
                "INSERT INTO warehouse_metric"
                "(shop, dataset, report_date, scope, entity_id, metric, value, cycle_raw, sync_raw, year_sync_raw)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                daily_item_metrics + campaign_metrics,
            )

            # 3. 24 hourly live campaign snapshots on the final day.
            target_day = days[-1]
            hourly_batches = []
            hourly_rows = []
            hourly_metrics = []
            for hour in range(24):
                stamp = f"{target_day}T{hour:02d}:00:00+08:00"
                hourly_batches.append(
                    (SHOP, "alimama.live_campaigns", target_day, stamp, stamp,
                     len(campaigns), len(campaigns), "matched_count", ""),
                )
                for cid, channel, biz, item_id, index in campaigns:
                    hourly_rows.append(
                        (SHOP, "alimama.live_campaigns", target_day, stamp, cid, f"计划{cid}",
                         json.dumps({"campaign_id": cid, "bizCode": biz, "item_id": item_id}, ensure_ascii=False)),
                    )
                    charge = 100 + index + hour * 10
                    for metric, value in (
                        ("charge", charge),
                        ("alipayInshopAmt", 200 + index * 2 + hour * 20),
                        ("adPv", 1000 + hour * 100),
                        ("click", 50 + hour * 5),
                        ("alipayDirNum", 2 + hour),
                        ("cartInshopNum", 3 + hour),
                        ("itemColInshopNum", 1 + hour),
                        ("alipayInshopNum", 4 + hour),
                    ):
                        hourly_metrics.append(
                            (SHOP, "alimama.live_campaigns", target_day, stamp, cid, metric, value, None, None, None),
                        )
            self.conn.executemany(
                "INSERT INTO warehouse_batch"
                "(shop, dataset, report_date, observed_at, scope, row_count, source_count, status, note)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                hourly_batches,
            )
            self.conn.executemany(
                "INSERT INTO warehouse_row"
                "(shop, dataset, report_date, scope, entity_id, title, attrs)"
                " VALUES (?, ?, ?, ?, ?, ?, ?)",
                hourly_rows,
            )
            self.conn.executemany(
                "INSERT INTO warehouse_metric"
                "(shop, dataset, report_date, scope, entity_id, metric, value, cycle_raw, sync_raw, year_sync_raw)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                hourly_metrics,
            )

    def test_end_to_end_queries_are_fast_and_accurate(self):
        self.seed_benchmark()
        campaigns = self.campaigns()
        daily_spend = sum(100 + index for _, _, _, _, index in campaigns)
        daily_gmv = sum(200 + index * 2 for _, _, _, _, index in campaigns)

        daily, daily_seconds = self.timed(lambda: query.get_watched_daily(self.conn, SHOP))
        campaigns_result, campaigns_seconds = self.timed(lambda: query.get_watched_campaigns(self.conn, SHOP))
        hourly, hourly_seconds = self.timed(lambda: query.get_hourly_live(self.conn, SHOP))

        # Accurate daily totals across all 45 settled days.
        self.assertEqual(len(daily["link_daily_board"]), len(self.WATCHED_ITEMS))
        self.assertEqual(len(daily["daily_ad_totals"]), self.NUM_DAYS)
        for day, totals in daily["daily_ad_totals"].items():
            self.assertEqual(totals["spend"], daily_spend, day)
            self.assertEqual(totals["attributed_gmv"], daily_gmv, day)
        first_row = daily["link_daily_board"][0]["rows"][0]
        self.assertEqual(first_row["metrics"]["pay_amt"], 1000)

        # Campaigns view returns all 40 campaigns and the 45-day history.
        self.assertEqual(campaigns_result["watched_count"], len(self.WATCHED_ITEMS))
        self.assertEqual(len(campaigns_result["items"]), len(self.WATCHED_ITEMS))
        self.assertEqual(len(campaigns_result["items"][0]["campaigns"]), 8)

        # Hourly view has 24 slots, accurate cumulative totals and mapped watched links.
        self.assertEqual(len(hourly["ad_hourly"]), 24)
        last_cumulative = hourly["ad_hourly"][-1]["cumulative"]
        expected_last_spend = sum(100 + index + 23 * 10 for _, _, _, _, index in campaigns)
        self.assertEqual(last_cumulative["spend"], expected_last_spend)
        self.assertEqual(hourly["ad_hourly"][-1]["delta"]["spend"], sum(10 for _ in campaigns))
        self.assertEqual(len(hourly["link_hourly_board"]), len(self.WATCHED_ITEMS))
        self.assertTrue(all(item["watched"] for item in hourly["link_hourly_board"]))

        timings = {
            "get_watched_daily": daily_seconds,
            "get_watched_campaigns": campaigns_seconds,
            "get_hourly_live": hourly_seconds,
        }
        print("\nbenchmark timings:", {key: f"{value * 1000:.1f}ms" for key, value in timings.items()})
        for name, seconds in timings.items():
            self.assertLess(seconds, 1.0, f"{name} took {seconds:.3f}s")
            self.assertLess(seconds, 0.5, f"{name} took {seconds:.3f}s (expected well under 500ms)")


if __name__ == "__main__":
    unittest.main()
