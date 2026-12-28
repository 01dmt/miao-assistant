"""Offline tests for competitor category extraction and market-rank diffing."""
from __future__ import annotations

import json
import sqlite3
from pathlib import Path
import sys
import unittest

# Sibling test modules (for example test_competitor_capture) import helpers by
# bare module name from this directory.
sys.path.insert(0, str(Path(__file__).resolve().parent))

from miao import competitor_changes as changes
from miao import competitor_source as source

ITEM_ID = "1088705488446"


def _html_with(data) -> str:
    raw = json.dumps(data, ensure_ascii=False)
    return (
        "<!doctype html><html><head><title>商品</title></head><body>"
        "<script>window.__ICE_APP_CONTEXT__ = " + raw + ";</script>"
        "</body></html>"
    )


def _payload(detail_extra=None, item_extra=None):
    item = {
        "itemId": ITEM_ID,
        "title": "合成暖手宝",
    }
    if item_extra:
        item.update(item_extra)
    res = {"item": item}
    if detail_extra:
        res.update(detail_extra)
    return {"appData": None, "loaderData": {"home": {"data": {"res": res}}}}


def _market_rank(status="ranked", rank=31, **extra):
    value = {
        "status": status,
        "rank": rank,
        "cate_id": "50002889",
        "cate_name": "暖手宝",
        "update_time": "2026-01-01",
        "pay_byr_cnt": "100",
        "uv": "200",
        "error": "",
        "checked_at": "2026-01-01T10:00:00+08:00",
    }
    value.update(extra)
    return value


def _row(**overrides):
    row = {
        "captured_at": "2026-01-01T10:00:00+08:00",
        "title": "合成暖手宝",
        "main_images_1x1_json": json.dumps(["https://img.alicdn.com/1x1.jpg"]),
        "main_images_3x4_json": json.dumps(["https://img.alicdn.com/3x4.jpg"]),
        "main_video_url": None,
        "skus_json": json.dumps([{
            "sku_id": "9001", "name": "象牙白", "price": "29.90",
            "sale_price": "39.90", "image_url": "https://img.alicdn.com/sku.jpg",
        }]),
        "missing_json": json.dumps([]),
        "detail_images_json": None,
    }
    row.update(overrides)
    return row


def _snapshot(captured_at="2026-01-01T10:00:00+08:00", market_rank=None,
              include_market_rank=False, **overrides):
    row = _row(captured_at=captured_at, **overrides)
    if include_market_rank:
        row["market_rank_json"] = json.dumps(market_rank, ensure_ascii=False)
    return changes.snapshot_values(row)


class CategoryExtractionTests(unittest.TestCase):
    def test_extracts_common_category_keys_from_item_and_detail(self):
        for key in ("categoryId", "catId", "cateId", "leafCatId", "category_id"):
            with self.subTest(key=key, location="item"):
                self.assertEqual(
                    source._extract_category_id({"itemId": ITEM_ID, key: "350213"}, None),
                    "350213")
            with self.subTest(key=key, location="detail"):
                self.assertEqual(
                    source._extract_category_id(None, {key: "50002889"}),
                    "50002889")
            with self.subTest(key=key, location="nested_item"):
                self.assertEqual(
                    source._extract_category_id(
                        None, {"item": {"itemId": ITEM_ID, key: "50002889"}}),
                    "50002889")

    def test_accepts_clean_positive_integers_and_rejects_junk(self):
        self.assertEqual(source._extract_category_id({"categoryId": 350213}, None), "350213")
        self.assertEqual(source._extract_category_id({"categoryId": "350213"}, None), "350213")
        self.assertEqual(source._extract_category_id({"categoryId": " 350213 "}, None), "350213")
        invalid = [
            None, "", " ", "0", 0, "000", True, False, -1, "-1", "abc", "350213abc",
            "35 0213", "３５０２１３", 3.5, 350213.0, "123456789012345678901",
            ["350213"], {"id": "350213"},
        ]
        for value in invalid:
            with self.subTest(value=value):
                self.assertIsNone(
                    source._extract_category_id({"categoryId": value}, None))

    def test_skips_invalid_alias_and_uses_next_valid_node(self):
        self.assertEqual(
            source._extract_category_id(
                {"itemId": ITEM_ID, "categoryId": "0", "catId": "bad"},
                {"categoryId": "50002889"}),
            "50002889")
        # Item wins over detail when both are valid.
        self.assertEqual(
            source._extract_category_id(
                {"itemId": ITEM_ID, "categoryId": "350213"},
                {"categoryId": "50002889"}),
            "350213")

    def test_extracts_tmall_ssr_nested_leaf_category_and_ignores_service_category_id(self):
        detail = {
            "services": {
                "allServices": [
                    {"categoryId": "201358439", "name": "只换不修"},
                ],
            },
            "pcTrade": {"pcBuyParams": {"rootCatId": "50002768"}},
            "componentsVO": {
                "xsRedPacketParamVO": {
                    "xsRedPocketParams": {
                        "rootCategory": "50002768",
                        "leafCategory": "350213",
                    }
                }
            },
        }
        self.assertEqual(
            source._extract_category_id({"itemId": ITEM_ID}, detail),
            "350213",
        )
        # Without leafCategory, service categoryId must never be treated as the item category.
        detail_only_services = {
            "services": {
                "allServices": [{"categoryId": "201358439"}],
            }
        }
        self.assertIsNone(
            source._extract_category_id({"itemId": ITEM_ID}, detail_only_services)
        )

    def test_build_result_includes_category_id_without_touching_missing(self):
        item = {"itemId": ITEM_ID, "title": "合成暖手宝", "categoryId": 350213}
        result = source._build_result(item, {"item": item}, ITEM_ID)
        self.assertEqual(result["category_id"], "350213")
        self.assertNotIn("category_id", result["missing"])

        result = source._build_result(
            {"itemId": ITEM_ID, "title": "合成暖手宝"}, None, ITEM_ID)
        self.assertIsNone(result["category_id"])
        self.assertNotIn("category_id", result["missing"])

    def test_parse_page_extracts_category_from_ice_html_payload(self):
        data = _payload(item_extra={"categoryId": "350213"})
        result = source._parse_page(_html_with(data), ITEM_ID)
        self.assertEqual(result["category_id"], "350213")
        self.assertNotIn("category_id", result["missing"])

    def test_parse_page_extracts_detail_level_alias(self):
        data = _payload(detail_extra={"catId": 50002889})
        result = source._parse_page(_html_with(data), ITEM_ID)
        self.assertEqual(result["category_id"], "50002889")

    def test_merge_html_probe_preserves_or_fills_category_id(self):
        result = {"category_id": "350213"}
        source._merge_html_probe_prices(result, {"category_id": "50002889", "skus": []})
        self.assertEqual(result["category_id"], "350213")

        result = {"category_id": None}
        source._merge_html_probe_prices(result, {"category_id": "50002889", "skus": []})
        self.assertEqual(result["category_id"], "50002889")

        result = {"category_id": "350213"}
        source._merge_html_probe_prices(result, {"category_id": "bad", "skus": []})
        self.assertEqual(result["category_id"], "350213")


class SnapshotValuesTests(unittest.TestCase):
    def test_reads_market_rank_json_from_dict_row(self):
        rank = _market_rank(rank=27)
        values = changes.snapshot_values(_row(market_rank_json=json.dumps(rank)))
        self.assertEqual(values["market_rank"], rank)

    def test_legacy_dict_row_without_column_returns_none(self):
        values = changes.snapshot_values(_row())
        self.assertIn("market_rank", values)
        self.assertIsNone(values["market_rank"])

    def test_reads_market_rank_json_from_sqlite_row_and_legacy_table(self):
        conn = sqlite3.connect(":memory:")
        conn.row_factory = sqlite3.Row
        try:
            conn.execute(
                "CREATE TABLE snapshots (captured_at, title, main_images_1x1_json, "
                "main_images_3x4_json, main_video_url, skus_json, missing_json, "
                "detail_images_json)")
            conn.execute(
                "INSERT INTO snapshots VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                tuple(_row().values()))
            legacy = conn.execute("SELECT * FROM snapshots").fetchone()
            values = changes.snapshot_values(legacy)
            self.assertIsNone(values["market_rank"])
            self.assertEqual(values["title"], "合成暖手宝")

            conn.execute("ALTER TABLE snapshots ADD COLUMN market_rank_json")
            rank = _market_rank(rank=9)
            conn.execute("UPDATE snapshots SET market_rank_json=?",
                         (json.dumps(rank),))
            row = conn.execute("SELECT * FROM snapshots").fetchone()
            self.assertEqual(changes.snapshot_values(row)["market_rank"], rank)
        finally:
            conn.close()

    def test_invalid_or_non_dict_market_rank_json_becomes_none(self):
        for raw in (None, "", "not json", "null", "[]", '"text"', "42"):
            with self.subTest(raw=raw):
                values = changes.snapshot_values(_row(market_rank_json=raw))
                self.assertIsNone(values["market_rank"])

    def test_market_rank_already_dict_is_preserved(self):
        rank = _market_rank()
        values = changes.snapshot_values(_row(market_rank_json=rank))
        self.assertEqual(values["market_rank"], rank)


class ComparableRankTests(unittest.TestCase):
    def test_ranked_and_unranked_are_comparable(self):
        self.assertEqual(
            changes._comparable_rank({"market_rank": _market_rank(rank=31)}),
            (True, "#31", 31))
        self.assertEqual(
            changes._comparable_rank({"market_rank": _market_rank(status="unranked", rank=None)}),
            (True, "-", None))
        # Unranked ignores any stale rank value.
        self.assertEqual(
            changes._comparable_rank({"market_rank": _market_rank(status="unranked", rank=7)}),
            (True, "-", None))

    def test_non_comparable_statuses_and_bad_ranks(self):
        cases = [
            None,
            {},
            {"market_rank": None},
            {"market_rank": {}},
            {"market_rank": _market_rank(status="timeout", rank=None)},
            {"market_rank": _market_rank(status="not_authorized", rank=None)},
            {"market_rank": _market_rank(status="no_category", rank=None)},
            {"market_rank": _market_rank(status="unavailable", rank=None)},
            {"market_rank": _market_rank(status="error", rank=None)},
            {"market_rank": _market_rank(status="ranked", rank=0)},
            {"market_rank": _market_rank(status="ranked", rank=-3)},
            {"market_rank": _market_rank(status="ranked", rank=True)},
            {"market_rank": _market_rank(status="ranked", rank="5")},
            {"market_rank": _market_rank(status="ranked", rank=5.0)},
            {"market_rank": _market_rank(status="ranked", rank=None)},
        ]
        for snapshot in cases:
            with self.subTest(snapshot=snapshot):
                self.assertEqual(changes._comparable_rank(snapshot), (False, None, None))


class CompareSnapshotsMarketRankTests(unittest.TestCase):
    def _events(self, comparison):
        return [event for event in comparison["events"] if event["field"] == "market_rank"]

    def test_legacy_snapshots_without_market_rank_are_not_marked_unavailable(self):
        previous = _snapshot()
        current = _snapshot(captured_at="2026-01-02T10:00:00+08:00")
        comparison = changes.compare_snapshots(previous, current)
        self.assertNotIn("market_rank", comparison["unavailable"])
        self.assertEqual(self._events(comparison), [])

    def test_rank_improvement_emits_updated_event(self):
        previous = _snapshot(include_market_rank=True,
                             market_rank=_market_rank(rank=31))
        current = _snapshot(captured_at="2026-01-02T10:00:00+08:00",
                            include_market_rank=True,
                            market_rank=_market_rank(rank=27))
        comparison = changes.compare_snapshots(previous, current)
        self.assertEqual(self._events(comparison), [{
            "field": "market_rank", "kind": "updated",
            "before": "#31", "after": "#27",
            "before_rank": 31, "after_rank": 27,
        }])
        self.assertNotIn("market_rank", comparison["unavailable"])

    def test_rank_worsening_emits_updated_event(self):
        previous = _snapshot(include_market_rank=True,
                             market_rank=_market_rank(rank=27))
        current = _snapshot(captured_at="2026-01-02T10:00:00+08:00",
                            include_market_rank=True,
                            market_rank=_market_rank(rank=31))
        self.assertEqual(self._events(changes.compare_snapshots(previous, current)), [{
            "field": "market_rank", "kind": "updated",
            "before": "#27", "after": "#31",
            "before_rank": 27, "after_rank": 31,
        }])

    def test_cross_category_rank_comparison_is_unavailable(self):
        previous = _snapshot(
            include_market_rank=True,
            market_rank=_market_rank(rank=31, cate_id="350213"))
        current = _snapshot(
            captured_at="2026-01-02T10:00:00+08:00",
            include_market_rank=True,
            market_rank=_market_rank(rank=12, cate_id="50002889"))
        comparison = changes.compare_snapshots(previous, current)
        self.assertEqual(self._events(comparison), [])
        self.assertIn("market_rank", comparison["unavailable"])

    def test_same_rank_emits_no_event(self):
        previous = _snapshot(include_market_rank=True,
                             market_rank=_market_rank(rank=31))
        current = _snapshot(captured_at="2026-01-02T10:00:00+08:00",
                            include_market_rank=True,
                            market_rank=_market_rank(rank=31))
        comparison = changes.compare_snapshots(previous, current)
        self.assertEqual(self._events(comparison), [])
        self.assertNotIn("market_rank", comparison["unavailable"])

    def test_unranked_transitions_use_dash_label(self):
        ranked = _snapshot(include_market_rank=True,
                           market_rank=_market_rank(rank=5))
        unranked = _snapshot(captured_at="2026-01-02T10:00:00+08:00",
                             include_market_rank=True,
                             market_rank=_market_rank(status="unranked", rank=None))
        self.assertEqual(self._events(changes.compare_snapshots(ranked, unranked)), [{
            "field": "market_rank", "kind": "updated",
            "before": "#5", "after": "-",
            "before_rank": 5, "after_rank": None,
        }])
        self.assertEqual(self._events(changes.compare_snapshots(unranked, ranked)), [{
            "field": "market_rank", "kind": "updated",
            "before": "-", "after": "#5",
            "before_rank": None, "after_rank": 5,
        }])
        self.assertEqual(
            self._events(changes.compare_snapshots(unranked, unranked)), [])

    def test_non_comparable_market_rank_is_unavailable(self):
        ranked = _snapshot(include_market_rank=True,
                           market_rank=_market_rank(rank=5))
        for status in ("timeout", "not_authorized", "no_category",
                       "unavailable", "error"):
            with self.subTest(status=status):
                failed = _snapshot(
                    captured_at="2026-01-02T10:00:00+08:00",
                    include_market_rank=True,
                    market_rank=_market_rank(status=status, rank=None))
                comparison = changes.compare_snapshots(ranked, failed)
                self.assertIn("market_rank", comparison["unavailable"])
                self.assertEqual(self._events(comparison), [])

    def test_one_side_missing_market_rank_is_unavailable_when_other_present(self):
        legacy = _snapshot()
        ranked = _snapshot(captured_at="2026-01-02T10:00:00+08:00",
                           include_market_rank=True,
                           market_rank=_market_rank(rank=5))
        self.assertIn("market_rank",
                      changes.compare_snapshots(legacy, ranked)["unavailable"])
        self.assertIn("market_rank",
                      changes.compare_snapshots(ranked, legacy)["unavailable"])

    def test_baseline_has_no_market_rank_events(self):
        current = _snapshot(include_market_rank=True,
                            market_rank=_market_rank(rank=5))
        comparison = changes.compare_snapshots(None, current)
        self.assertIsNone(comparison["baseline_at"])
        self.assertEqual(comparison["events"], [])
        self.assertEqual(comparison["unavailable"], [])

    def test_other_changes_still_reported_alongside_market_rank(self):
        previous = _snapshot(title="旧标题", include_market_rank=True,
                             market_rank=_market_rank(rank=31))
        current = _snapshot(captured_at="2026-01-02T10:00:00+08:00",
                            title="新标题", include_market_rank=True,
                            market_rank=_market_rank(rank=27))
        comparison = changes.compare_snapshots(previous, current)
        fields = {event["field"] for event in comparison["events"]}
        self.assertEqual(fields, {"title", "market_rank"})

    def test_snapshot_values_integration_reads_market_rank_json(self):
        previous = _snapshot(include_market_rank=True,
                             market_rank=_market_rank(rank=31))
        current = _snapshot(captured_at="2026-01-02T10:00:00+08:00",
                            include_market_rank=True,
                            market_rank=_market_rank(rank=27))
        self.assertEqual(previous["market_rank"]["rank"], 31)
        comparison = changes.compare_snapshots(previous, current)
        self.assertEqual(self._events(comparison)[0]["before"], "#31")
        self.assertEqual(self._events(comparison)[0]["after"], "#27")


if __name__ == "__main__":
    unittest.main()
