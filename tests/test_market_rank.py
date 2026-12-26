"""Offline tests for SYCM market rank core module and schema extensions."""
from __future__ import annotations

import json
from pathlib import Path
import sqlite3
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from miao import market_rank, schema
from miao.db import immediate_transaction, read_connection, write_connection
from miao.schema import ensure_miao_schema

ITEM = "1088705488446"
OTHER = "1088705488447"
SHOP = "测试店"
CATE = "350213"
CATE_INFO_PAYLOAD = {
    "code": 0,
    "data": [
        [50002768, 350213, "电吹风", 2, "free", "Y", 50002768, "个人护理/保健/按摩器材"],
        [50002768, 350214, "剃须刀", "2", "free", "Y", 50002768, "个人护理/保健/按摩器材"],
    ],
}
CATE_MAP = market_rank.parse_cate_info(CATE_INFO_PAYLOAD)


class FakeCollectionError(RuntimeError):
    """Mimic collector.CollectionError without importing collector."""

    def __init__(self, category: str, detail: str = ""):
        self.category = category
        self.endpoint = "/mc/mq/mkt/item/live/rank.json"
        self.detail = detail
        super().__init__(f"生意参谋 · {detail}")


def rank_row(
    item_id: str,
    rank: int | None,
    *,
    cycle: int | None = None,
    is_self: bool = False,
    shop: str = SHOP,
    pay: str = "10 ~ 50",
    uv: str = "100 ~ 250",
    title: str = "测试商品",
) -> dict:
    cate_rank: dict = {"value": rank}
    if cycle is not None:
        cate_rank["cycleCqc"] = cycle
    return {
        "itemId": {"value": str(item_id)},
        "cateRankId": cate_rank,
        "isSelfItem": {"value": is_self},
        "payByrCnt": {"value": pay},
        "uv": {"value": uv},
        "item": {"title": title},
        "shop": {"title": shop},
    }


def nested_payload(rows: list[dict], record_count: int | None = None, update_time: str = "2026-12-27 04:11:43") -> dict:
    return {
        "code": 0,
        "data": {
            "updateTime": update_time,
            "data": {
                "recordCount": len(rows) if record_count is None else record_count,
                "data": rows,
            },
        },
    }


def flat_payload(rows: list[dict], update_time: str = "2026-12-27 04:11:43") -> dict:
    return {"code": 0, "data": {"updateTime": update_time, "data": rows}}


class CateInfoTests(unittest.TestCase):
    def test_parse_cate_info_tuple_entries(self):
        parsed = market_rank.parse_cate_info(CATE_INFO_PAYLOAD)
        self.assertEqual(set(parsed), {"350213", "350214"})
        entry = parsed["350213"]
        self.assertEqual(entry["cate_id"], "350213")
        self.assertEqual(entry["cate_name"], "电吹风")
        self.assertEqual(entry["cate_flag"], "2")
        self.assertEqual(entry["parent_cate_id"], "50002768")
        self.assertEqual(entry["root_cate_id"], "50002768")
        self.assertEqual(entry["root_cate_name"], "个人护理/保健/按摩器材")
        self.assertEqual(entry["full_name"], "个人护理/保健/按摩器材 > 电吹风")
        self.assertTrue(entry["is_leaf"])
        self.assertEqual(entry["version"], "free")

    def test_parse_cate_info_accepts_direct_list_and_dict_entries(self):
        parsed = market_rank.parse_cate_info([
            {"cateId": 350213, "cateName": "电吹风", "cateFlag": 2, "isLeaf": "Y",
             "rootCateId": 50002768, "rootCateName": "个护"},
        ])
        self.assertEqual(parsed["350213"]["cate_flag"], "2")
        self.assertTrue(parsed["350213"]["is_leaf"])
        self.assertEqual(market_rank.parse_cate_info({"code": 0, "data": None}), {})

    def test_parse_cate_info_error_classification(self):
        cases = [
            ({"code": 5810, "msg": "You must login system first."}, "login"),
            ({"code": 1, "msg": "触发滑块验证"}, "risk"),
            ({"code": 403, "msg": "无权限访问该市场类目"}, "permission"),
        ]
        for payload, category in cases:
            with self.subTest(category=category):
                with self.assertRaises(market_rank.MarketRankApiError) as ctx:
                    market_rank.parse_cate_info(payload)
                self.assertEqual(ctx.exception.category, category)

    def test_get_authorized_cates_caches_24h_and_force_refreshes(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "miao.sqlite3"
            with write_connection(db) as conn:
                ensure_miao_schema(conn)
            calls: list[tuple[str, dict]] = []

            def fake(path, params):
                calls.append((path, dict(params)))
                return CATE_INFO_PAYLOAD

            first = market_rank.get_authorized_cates(db, SHOP, api_caller=fake)
            self.assertIn(CATE, first)
            self.assertEqual(len(calls), 1)
            self.assertEqual(calls[0][0], market_rank.CATE_INFO_PATH)
            self.assertEqual(calls[0][1], {"marketVersion": "free"})

            second = market_rank.get_authorized_cates(db, SHOP, api_caller=fake)
            self.assertEqual(second, first)
            self.assertEqual(len(calls), 1)

            with read_connection(db) as conn:
                row = conn.execute(
                    "SELECT value_json, updated_at FROM miao_settings WHERE key=?",
                    (f"sycm_market_cates:{SHOP}",),
                ).fetchone()
            self.assertIsNotNone(row)
            self.assertIn("350213", json.loads(row[0]))

            market_rank.get_authorized_cates(db, SHOP, api_caller=fake, force=True)
            self.assertEqual(len(calls), 2)

            # Expire the cache by 25 hours and verify it refetches.
            with write_connection(db) as conn:
                conn.execute(
                    "UPDATE miao_settings SET updated_at='2000-01-01T00:00:00+08:00' WHERE key=?",
                    (f"sycm_market_cates:{SHOP}",),
                )
            market_rank.get_authorized_cates(db, SHOP, api_caller=fake)
            self.assertEqual(len(calls), 3)

    def test_get_authorized_cates_timeout_is_not_swallowed(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "miao.sqlite3"
            with write_connection(db) as conn:
                ensure_miao_schema(conn)

            def timeout(path, params):
                raise TimeoutError("timed out")

            with self.assertRaises(market_rank.MarketRankTimeoutError):
                market_rank.get_authorized_cates(db, SHOP, api_caller=timeout)


class RankParsingTests(unittest.TestCase):
    def test_parse_nested_response(self):
        payload = nested_payload([rank_row(ITEM, 12, cycle=-3, is_self=True)])
        rows, record_count, update_time = market_rank.parse_rank_rows(payload)
        self.assertEqual(record_count, 1)
        self.assertEqual(update_time, "2026-12-27 04:11:43")
        self.assertEqual(rows, [{
            "item_id": ITEM,
            "rank": 12,
            "cycle_cqc": -3,
            "is_self": True,
            "pay_byr_cnt": "10 ~ 50",
            "uv": "100 ~ 250",
            "item_title": "测试商品",
            "shop_title": SHOP,
        }])

    def test_parse_flat_list_and_empty_shapes(self):
        rows, record_count, update_time = market_rank.parse_rank_rows(
            flat_payload([rank_row(ITEM, 8)])
        )
        self.assertEqual(len(rows), 1)
        self.assertIsNone(record_count)
        self.assertEqual(update_time, "2026-12-27 04:11:43")

        rows, record_count, _ = market_rank.parse_rank_rows(flat_payload([]))
        self.assertEqual(rows, [])
        self.assertIsNone(record_count)

        rows, record_count, _ = market_rank.parse_rank_rows(
            {"code": 0, "data": {"updateTime": "t", "data": {"recordCount": 0, "data": []}}}
        )
        self.assertEqual(rows, [])
        self.assertEqual(record_count, 0)

    def test_parse_string_bools_and_cycle_cqc(self):
        payload = nested_payload([{
            "itemId": {"value": int(ITEM)},
            "cateRankId": {"value": "7", "cycleCqc": 4},
            "isSelfItem": {"value": "true"},
            "payByrCnt": {"value": "8"},
            "uv": {"value": "100 ~ 250"},
            "item": {"title": "标题"},
            "shop": {"title": SHOP},
        }])
        rows, _, _ = market_rank.parse_rank_rows(payload)
        self.assertEqual(rows[0]["item_id"], ITEM)
        self.assertEqual(rows[0]["rank"], 7)
        self.assertEqual(rows[0]["cycle_cqc"], 4)
        self.assertTrue(rows[0]["is_self"])
        self.assertEqual(rows[0]["pay_byr_cnt"], "8")

    def test_parse_code_error_raises_classified_api_error(self):
        for payload, category in (
            ({"code": 5810, "msg": "请重新登录"}, "login"),
            ({"code": 1, "msg": "操作过于频繁，请稍后再试"}, "risk"),
            ({"code": 403, "msg": "该功能未开通"}, "permission"),
            ({"code": 500, "msg": "系统繁忙"}, "unavailable"),
            ({"code": 999, "msg": "未知业务错误"}, "platform"),
        ):
            with self.subTest(category=category):
                with self.assertRaises(market_rank.MarketRankApiError) as ctx:
                    market_rank.parse_rank_rows(payload)
                self.assertEqual(ctx.exception.category, category)

    def test_parse_nested_envelope_code_and_missing_list_container(self):
        with self.assertRaises(market_rank.MarketRankApiError) as ctx:
            market_rank.parse_rank_rows({
                "code": 0,
                "data": {"code": 504, "message": "timeout"},
            })
        self.assertEqual(ctx.exception.category, "timeout")

        for payload in (
            {"code": 0, "data": {"data": {"code": 504}}},
            {"code": 0, "data": {"data": {"code": "408"}}},
        ):
            with self.subTest(payload=payload):
                with self.assertRaises(market_rank.MarketRankApiError) as ctx:
                    market_rank.parse_rank_rows(payload)
                self.assertEqual(ctx.exception.category, "timeout")

        for payload in (
            {"code": 0, "data": {"updateTime": "t"}},
            {"code": 0, "data": {"data": {"recordCount": 0}}},
            {"code": 0},
            {"code": 0, "data": None},
        ):
            with self.subTest(payload=payload):
                with self.assertRaises(market_rank.MarketRankApiError) as ctx:
                    market_rank.parse_rank_rows(payload)
                self.assertEqual(ctx.exception.category, "response")

    def test_parse_malformed_rows_raise_response_error(self):
        for payload in (
            {"code": 0, "data": [None]},
            {"code": 0, "data": [{}]},
            {"code": 0, "data": {"data": [{"itemId": ITEM}, None]}},
        ):
            with self.subTest(payload=payload):
                with self.assertRaises(market_rank.MarketRankApiError) as ctx:
                    market_rank.parse_rank_rows(payload)
                self.assertEqual(ctx.exception.category, "response")

    def test_parse_explicit_empty_list_containers_stay_valid(self):
        self.assertEqual(market_rank.parse_rank_rows({"code": 0, "data": []})[0], [])
        self.assertEqual(
            market_rank.parse_rank_rows({"code": 0, "data": {"data": [], "recordCount": 0}})[0],
            [],
        )


class FetchTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.db = Path(self.tmp.name) / "miao.sqlite3"
        with write_connection(self.db) as conn:
            ensure_miao_schema(conn)

    def test_live_rank_params_contract(self):
        calls: list[tuple[str, dict]] = []

        def fake(path, params):
            calls.append((path, dict(params)))
            return nested_payload([rank_row(ITEM, 5)])

        rows, record_count, update_time = market_rank.fetch_live_rank(
            self.db, CATE, keyword=ITEM, day="2026-12-26", api_caller=fake,
        )
        self.assertEqual(len(rows), 1)
        self.assertEqual(record_count, 1)
        self.assertEqual(update_time, "2026-12-27 04:11:43")
        self.assertEqual(calls[0][0], market_rank.LIVE_RANK_PATH)
        params = calls[0][1]
        self.assertEqual(params["dateRange"], "2026-12-26|2026-12-26")
        self.assertEqual(params["dateType"], "today")
        self.assertEqual(str(params["pageSize"]), "20")
        self.assertEqual(str(params["page"]), "1")
        self.assertEqual(params["cateId"], CATE)
        self.assertEqual(params["cateFlag"], "2")
        self.assertEqual(params["rankType"], "gmv")
        self.assertEqual(params["minPrice"], "")
        self.assertEqual(params["maxPrice"], "")
        self.assertEqual(params["priceSeg"], "")
        self.assertEqual(str(params["sellerType"]), "-1")
        self.assertEqual(params["keyWord"], ITEM)
        self.assertEqual(params["indexCode"], "payByrCnt,uv")
        self.assertEqual(params["marketVersion"], "free")

    def test_daily_rank_params_and_cycle(self):
        calls: list[tuple[str, dict]] = []

        def fake(path, params):
            calls.append((path, dict(params)))
            return nested_payload([rank_row(ITEM, 9, cycle=-2)], update_time="2026-12-26 08:00:00")

        rows, _, update_time = market_rank.fetch_daily_rank(
            self.db, CATE, "2026-12-26", keyword=ITEM, cate_flag="3", api_caller=fake,
        )
        self.assertEqual(calls[0][0], market_rank.DAILY_RANK_PATH)
        params = calls[0][1]
        self.assertEqual(params["dateType"], "day")
        self.assertEqual(params["dateRange"], "2026-12-26|2026-12-26")
        self.assertEqual(params["cateFlag"], "3")
        self.assertEqual(rows[0]["cycle_cqc"], -2)
        self.assertEqual(update_time, "2026-12-26 08:00:00")

    def test_timeout_variants_raise_market_rank_timeout(self):
        def raise_timeout_error(path, params):
            raise TimeoutError("request timed out")

        def raise_subprocess_timeout(path, params):
            raise subprocess.TimeoutExpired(cmd="sycm", timeout=60)

        def raise_collection_timeout(path, params):
            raise FakeCollectionError("timeout", "命令执行超过 60 秒")

        def raise_chinese_timeout(path, params):
            raise RuntimeError("生意参谋接口超时")

        for caller in (
            raise_timeout_error,
            raise_subprocess_timeout,
            raise_collection_timeout,
            raise_chinese_timeout,
        ):
            with self.subTest(caller=caller.__name__):
                with self.assertRaises(market_rank.MarketRankTimeoutError):
                    market_rank.fetch_live_rank(self.db, CATE, keyword=ITEM, api_caller=caller)

    def test_api_caller_signature_variants(self):
        seen: list[dict] = []

        def two_args(path, params):
            seen.append({"path": path, "params": params})
            return nested_payload([rank_row(ITEM, 3)])

        def three_args(db_path, path, params):
            self.assertEqual(db_path, self.db)
            seen.append({"path": path, "params": params})
            return nested_payload([rank_row(ITEM, 3)])

        def keyword_args(path, params, *, db_path=None, on_retry=None):
            self.assertEqual(db_path, self.db)
            self.assertIsNotNone(on_retry)
            seen.append({"path": path, "params": params})
            return nested_payload([rank_row(ITEM, 3)])

        def cli_style(platform, argv_tail, **kwargs):
            self.assertEqual(platform, "sycm")
            self.assertEqual(argv_tail[0], "api")
            self.assertEqual(argv_tail[1], market_rank.LIVE_RANK_PATH)
            self.assertIn("--referer", argv_tail)
            self.assertIn("--param", argv_tail)
            seen.append({"argv": argv_tail})
            return nested_payload([rank_row(ITEM, 3)])

        for caller in (two_args, three_args, keyword_args, cli_style):
            with self.subTest(caller=caller.__name__):
                rows, _, _ = market_rank.fetch_live_rank(
                    self.db, CATE, keyword=ITEM, api_caller=caller,
                    on_retry=lambda *args: None,
                )
                self.assertEqual(rows[0]["rank"], 3)
        self.assertEqual(len(seen), 4)

    def test_default_caller_builds_sycm_cli_argv(self):
        captured: list[tuple] = []

        def fake_cli(platform, argv_tail, **kwargs):
            captured.append((platform, list(argv_tail), dict(kwargs)))
            return nested_payload([rank_row(ITEM, 4)])

        with patch("miao.collector._call_json_cli", side_effect=fake_cli):
            rows, _, _ = market_rank.fetch_live_rank(
                self.db, CATE, keyword=ITEM, day="2026-12-26",
                on_retry=lambda *args: None,
            )
        self.assertEqual(rows[0]["rank"], 4)
        platform, argv, kwargs = captured[0]
        self.assertEqual(platform, "sycm")
        self.assertEqual(argv[:2], ["api", market_rank.LIVE_RANK_PATH])
        referer_index = argv.index("--referer")
        self.assertEqual(argv[referer_index + 1], market_rank.PAGE_REFERER)
        params = dict(argv[i + 1].split("=", 1) for i, part in enumerate(argv) if part == "--param")
        self.assertEqual(params["cateId"], CATE)
        self.assertEqual(params["dateType"], "today")
        self.assertEqual(params["keyWord"], ITEM)
        self.assertEqual(kwargs["db_path"], self.db)
        self.assertIsNotNone(kwargs["on_retry"])


class LookupWatchedTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.db = Path(self.tmp.name) / "miao.sqlite3"
        with write_connection(self.db) as conn:
            ensure_miao_schema(conn)

    def test_no_category_and_not_authorized_make_no_requests(self):
        calls: list[dict] = []

        def fake(path, params):
            calls.append(dict(params))
            return flat_payload([])

        result = market_rank.lookup_watched_ranks(
            self.db, SHOP,
            [(ITEM, "", ""), (OTHER, "999999", "")],
            delay=0, api_caller=fake, cates_map=CATE_MAP,
        )
        self.assertEqual(calls, [])
        self.assertEqual(result[ITEM]["status"], "no_category")
        self.assertIsNone(result[ITEM]["rank"])
        self.assertEqual(result[OTHER]["status"], "not_authorized")
        self.assertIsNone(result[OTHER]["rank"])
        self.assertEqual(result[OTHER]["error"], market_rank.NOT_AUTHORIZED_ERROR)
        self.assertTrue(result[ITEM]["checked_at"])

    def test_single_item_queries_item_keyword_directly(self):
        calls: list[dict] = []

        def fake(path, params):
            calls.append(dict(params))
            return nested_payload([rank_row(ITEM, 6)])

        result = market_rank.lookup_watched_ranks(
            self.db, SHOP, [(ITEM, CATE, "电吹风")], delay=0, api_caller=fake,
        )
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0]["keyWord"], ITEM)
        entry = result[ITEM]
        self.assertEqual(entry["status"], "ranked")
        self.assertEqual(entry["rank"], 6)
        self.assertEqual(entry["cate_id"], CATE)
        self.assertEqual(entry["cate_name"], "电吹风")
        self.assertEqual(entry["pay_byr_cnt"], "10 ~ 50")
        self.assertEqual(entry["uv"], "100 ~ 250")
        self.assertEqual(entry["update_time"], "2026-12-27 04:11:43")
        self.assertEqual(entry["error"], "")

    def test_shop_probe_miss_falls_through_to_exact_id_search(self):
        calls: list[dict] = []

        def fake(path, params):
            calls.append(dict(params))
            if params["keyWord"] == SHOP:
                return nested_payload([
                    rank_row(ITEM, 5, is_self=True, shop=SHOP),
                    rank_row("999", 9, is_self=False, shop=SHOP),
                ], record_count=2)
            if params["keyWord"] == OTHER:
                return nested_payload([])
            raise AssertionError(f"unexpected per-item query: {params}")

        result = market_rank.lookup_watched_ranks(
            self.db, SHOP, [(ITEM, CATE, "电吹风"), (OTHER, CATE, "电吹风")],
            delay=0, api_caller=fake,
        )
        self.assertEqual([call["keyWord"] for call in calls], [SHOP, OTHER])
        self.assertEqual(calls[0]["keyWord"], SHOP)
        self.assertEqual(result[ITEM]["status"], "ranked")
        self.assertEqual(result[ITEM]["rank"], 5)
        self.assertEqual(result[OTHER]["status"], "unranked")
        self.assertIsNone(result[OTHER]["rank"])

    def test_shop_keyword_zero_records_falls_back_to_items(self):
        calls: list[dict] = []

        def fake(path, params):
            calls.append(dict(params))
            if params["keyWord"] == SHOP:
                return {"code": 0, "data": {"updateTime": "t", "data": {"recordCount": 0, "data": []}}}
            if params["keyWord"] == ITEM:
                return nested_payload([rank_row(ITEM, 5, is_self=True)])
            if params["keyWord"] == OTHER:
                return nested_payload([])
            raise AssertionError(params)

        result = market_rank.lookup_watched_ranks(
            self.db, SHOP, [(ITEM, CATE, "电吹风"), (OTHER, CATE, "电吹风")],
            delay=0, api_caller=fake,
        )
        self.assertEqual([call["keyWord"] for call in calls], [SHOP, ITEM, OTHER])
        self.assertEqual(result[ITEM]["status"], "ranked")
        self.assertEqual(result[OTHER]["status"], "unranked")

    def test_shop_keyword_truncated_falls_back_to_items(self):
        calls: list[dict] = []

        def fake(path, params):
            calls.append(dict(params))
            if params["keyWord"] == SHOP:
                return nested_payload([rank_row(ITEM, 5, is_self=True)], record_count=25)
            return flat_payload([])

        result = market_rank.lookup_watched_ranks(
            self.db, SHOP, [(ITEM, CATE, "电吹风"), (OTHER, CATE, "电吹风")],
            delay=0, api_caller=fake,
        )
        self.assertEqual([call["keyWord"] for call in calls], [SHOP, OTHER])
        self.assertEqual(result[ITEM]["status"], "ranked")
        self.assertEqual(result[ITEM]["rank"], 5)
        self.assertEqual(result[OTHER]["status"], "unranked")

    def test_shop_probe_without_record_count_falls_back_to_items(self):
        calls: list[str] = []

        def fake(path, params):
            calls.append(params["keyWord"])
            if params["keyWord"] == SHOP:
                # Missing recordCount cannot prove completeness even with one row.
                return {"code": 0, "data": {"data": [
                    rank_row(ITEM, 5, is_self=True, shop=SHOP),
                ]}}
            return nested_payload([rank_row(params["keyWord"], 4)])

        result = market_rank.lookup_watched_ranks(
            self.db, SHOP, [(ITEM, CATE, "电吹风"), (OTHER, CATE, "电吹风")],
            delay=0, api_caller=fake,
        )
        self.assertEqual(calls, [SHOP, OTHER])
        self.assertEqual(result[ITEM]["status"], "ranked")
        self.assertEqual(result[ITEM]["rank"], 5)
        self.assertEqual(result[OTHER]["status"], "ranked")

    def test_nested_envelope_timeout_code_marks_status_timeout(self):
        for payload in (
            {"code": 0, "data": {"data": {"code": 504, "message": "timeout"}}},
            {"code": 0, "data": {"data": {"code": 504}}},
            {"code": 0, "data": {"data": {"code": "408"}}},
        ):
            with self.subTest(payload=payload):
                result = market_rank.lookup_watched_ranks(
                    self.db, SHOP, [(ITEM, CATE, "电吹风")], delay=0,
                    api_caller=lambda path, params, p=payload: p,
                )
                self.assertEqual(result[ITEM]["status"], "timeout")
                self.assertEqual(result[ITEM]["error"], market_rank.TIMEOUT_ERROR)

    def test_missing_row_list_container_is_error_not_unranked(self):
        for payload in (
            {"code": 0, "data": {"updateTime": "t"}},
            {"code": 0},
            {"code": 0, "data": None},
        ):
            with self.subTest(payload=payload):
                result = market_rank.lookup_watched_ranks(
                    self.db, SHOP, [(ITEM, CATE, "电吹风")], delay=0,
                    api_caller=lambda path, params, p=payload: p,
                )
                self.assertEqual(result[ITEM]["status"], "error")
                self.assertIsNone(result[ITEM]["rank"])

    def test_exact_item_search_paginates_and_finds_item(self):
        calls: list[tuple[str, str]] = []

        def fake(path, params):
            calls.append((params["keyWord"], str(params["page"])))
            if str(params["page"]) == "1":
                return nested_payload([rank_row(OTHER, 3)], record_count=25)
            return nested_payload([rank_row(ITEM, 7)], record_count=25)

        result = market_rank.lookup_watched_ranks(
            self.db, SHOP, [(ITEM, CATE, "电吹风")], delay=0, api_caller=fake,
        )
        self.assertEqual(calls, [(ITEM, "1"), (ITEM, "2")])
        self.assertEqual(result[ITEM]["status"], "ranked")
        self.assertEqual(result[ITEM]["rank"], 7)

    def test_exact_item_search_truncated_pages_surface_coverage_error(self):
        pages: list[int] = []

        def fake(path, params):
            page = int(params["page"])
            pages.append(page)
            base = 9000 + (page - 1) * 20
            rows = [rank_row(str(base + idx), idx + 1) for idx in range(20)]
            return nested_payload(rows, record_count=150)

        result = market_rank.lookup_watched_ranks(
            self.db, SHOP, [(ITEM, CATE, "电吹风")], delay=0, api_caller=fake,
        )
        self.assertEqual(pages, [1, 2, 3, 4, 5])
        self.assertEqual(result[ITEM]["status"], "error")
        self.assertIsNone(result[ITEM]["rank"])
        self.assertEqual(result[ITEM]["error"], market_rank.INCOMPLETE_SEARCH_ERROR)

    def test_exact_item_search_repeated_page_marks_incomplete(self):
        pages: list[int] = []

        def fake(path, params):
            page = int(params["page"])
            pages.append(page)
            return nested_payload([rank_row(OTHER, 3)], record_count=2)

        result = market_rank.lookup_watched_ranks(
            self.db, SHOP, [(ITEM, CATE, "电吹风")], delay=0, api_caller=fake,
        )
        self.assertEqual(pages, [1, 2])
        self.assertEqual(result[ITEM]["status"], "error")
        self.assertIsNone(result[ITEM]["rank"])
        self.assertEqual(result[ITEM]["error"], market_rank.INCOMPLETE_SEARCH_ERROR)

    def test_flat_list_full_first_page_continues_to_find_item(self):
        pages: list[int] = []
        page_size = market_rank.RANK_PAGE_SIZE

        def fake(path, params):
            page = int(params["page"])
            pages.append(page)
            if page == 1:
                rows = [rank_row(str(9000 + idx), idx + 1) for idx in range(page_size)]
                return flat_payload(rows)
            return flat_payload([rank_row(ITEM, 7)])

        result = market_rank.lookup_watched_ranks(
            self.db, SHOP, [(ITEM, CATE, "电吹风")], delay=0, api_caller=fake,
        )
        self.assertEqual(pages, [1, 2])
        self.assertEqual(result[ITEM]["status"], "ranked")
        self.assertEqual(result[ITEM]["rank"], 7)

    def test_flat_list_full_pages_until_cap_marks_incomplete(self):
        pages: list[int] = []
        page_size = market_rank.RANK_PAGE_SIZE

        def fake(path, params):
            page = int(params["page"])
            pages.append(page)
            base = 9000 + (page - 1) * page_size
            rows = [rank_row(str(base + idx), idx + 1) for idx in range(page_size)]
            return flat_payload(rows)

        result = market_rank.lookup_watched_ranks(
            self.db, SHOP, [(ITEM, CATE, "电吹风")], delay=0, api_caller=fake,
        )
        self.assertEqual(pages, list(range(1, market_rank.RANK_MAX_PAGES + 1)))
        self.assertEqual(result[ITEM]["status"], "error")
        self.assertIsNone(result[ITEM]["rank"])
        self.assertEqual(result[ITEM]["error"], market_rank.INCOMPLETE_SEARCH_ERROR)

    def test_shop_keyword_without_own_match_falls_back(self):
        calls: list[dict] = []

        def fake(path, params):
            calls.append(dict(params))
            if params["keyWord"] == SHOP:
                return nested_payload([rank_row(OTHER, 2, is_self=False, shop="别家店")], record_count=1)
            return nested_payload([rank_row(params["keyWord"], 4)])

        result = market_rank.lookup_watched_ranks(
            self.db, SHOP, [(ITEM, CATE, "电吹风"), (OTHER, CATE, "电吹风")],
            delay=0, api_caller=fake,
        )
        self.assertEqual([call["keyWord"] for call in calls], [SHOP, ITEM, OTHER])
        self.assertEqual(result[ITEM]["status"], "ranked")
        self.assertEqual(result[OTHER]["status"], "ranked")

    def test_timeout_marks_timeout_and_never_unranked(self):
        def fake(path, params):
            raise TimeoutError("timed out")

        result = market_rank.lookup_watched_ranks(
            self.db, SHOP, [(ITEM, CATE, "电吹风")], delay=0, api_caller=fake,
        )
        entry = result[ITEM]
        self.assertEqual(entry["status"], "timeout")
        self.assertIsNone(entry["rank"])
        self.assertEqual(entry["error"], "生意参谋榜单排名查询超时")

    def test_shop_probe_timeout_marks_group_timeout(self):
        calls: list[dict] = []

        def fake(path, params):
            calls.append(dict(params))
            raise FakeCollectionError("timeout", "命令执行超过 60 秒")

        result = market_rank.lookup_watched_ranks(
            self.db, SHOP, [(ITEM, CATE, "电吹风"), (OTHER, CATE, "电吹风")],
            delay=0, api_caller=fake,
        )
        self.assertEqual(len(calls), 1)
        for item_id in (ITEM, OTHER):
            self.assertEqual(result[item_id]["status"], "timeout")
            self.assertEqual(result[item_id]["error"], "生意参谋榜单排名查询超时")

    def test_flat_empty_list_is_unranked_not_timeout(self):
        def fake(path, params):
            return flat_payload([])

        result = market_rank.lookup_watched_ranks(
            self.db, SHOP, [(ITEM, CATE, "电吹风")], delay=0, api_caller=fake,
        )
        self.assertEqual(result[ITEM]["status"], "unranked")
        self.assertEqual(result[ITEM]["error"], "")

    def test_daily_mode_uses_offline_endpoint_and_cycle_cqc(self):
        calls: list[tuple[str, dict]] = []

        def fake(path, params):
            calls.append((path, dict(params)))
            return nested_payload([rank_row(ITEM, 11, cycle=3)], update_time="2026-12-26 09:00:00")

        result = market_rank.lookup_watched_ranks(
            self.db, SHOP, [(ITEM, CATE, "电吹风")], mode="daily", day="2026-12-26",
            delay=0, api_caller=fake,
        )
        self.assertEqual(calls[0][0], market_rank.DAILY_RANK_PATH)
        self.assertEqual(calls[0][1]["dateType"], "day")
        self.assertEqual(calls[0][1]["dateRange"], "2026-12-26|2026-12-26")
        self.assertEqual(result[ITEM]["status"], "ranked")
        self.assertEqual(result[ITEM]["cycle_cqc"], 3)

    def test_cancel_check_stops_before_requests(self):
        def cancel():
            raise RuntimeError("cancelled")

        def fake(path, params):
            raise AssertionError("should not be called")

        with self.assertRaisesRegex(RuntimeError, "cancelled"):
            market_rank.lookup_watched_ranks(
                self.db, SHOP, [(ITEM, CATE, "电吹风")], delay=0,
                api_caller=fake, cancel_check=cancel,
            )

    def test_groups_by_category_and_uses_cates_map_cate_flag(self):
        calls: list[dict] = []

        def fake(path, params):
            calls.append(dict(params))
            return nested_payload([rank_row(params["keyWord"], 7)])

        cates_map = {
            CATE: {"cate_id": CATE, "cate_name": "电吹风", "cate_flag": "3"},
            "350214": {"cate_id": "350214", "cate_name": "剃须刀", "cate_flag": "2"},
        }
        result = market_rank.lookup_watched_ranks(
            self.db, SHOP,
            [(ITEM, CATE, ""), (OTHER, "350214", "剃须刀")],
            delay=0, api_caller=fake, cates_map=cates_map,
        )
        self.assertEqual(len(calls), 2)
        flags = {call["cateId"]: call["cateFlag"] for call in calls}
        self.assertEqual(flags, {CATE: "3", "350214": "2"})
        self.assertEqual(result[ITEM]["cate_name"], "电吹风")
        self.assertEqual(result[ITEM]["status"], "ranked")


class LookupCompetitorTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.db = Path(self.tmp.name) / "miao.sqlite3"
        with write_connection(self.db) as conn:
            ensure_miao_schema(conn)

    def test_ranked_live_lookup_uses_exact_item_keyword_and_cate_flag(self):
        calls: list[dict] = []

        def fake(path, params):
            calls.append(dict(params))
            return nested_payload([rank_row(ITEM, 13, is_self=False, shop="竞品店")])

        result = market_rank.lookup_competitor_live_rank(
            self.db, ITEM, CATE, cate_name="", shop="竞品店", day="2026-12-26",
            api_caller=fake, cates_map=CATE_MAP,
        )
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0]["keyWord"], ITEM)
        self.assertEqual(calls[0]["cateId"], CATE)
        self.assertEqual(calls[0]["cateFlag"], "2")
        self.assertEqual(calls[0]["dateType"], "today")
        self.assertEqual(result["status"], "ranked")
        self.assertEqual(result["rank"], 13)
        self.assertEqual(result["cate_name"], "电吹风")
        self.assertEqual(result["error"], "")

    def test_unranked_shapes(self):
        for payload in (
            flat_payload([]),
            {"code": 0, "data": {"updateTime": "t", "data": {"recordCount": 0, "data": []}}},
            nested_payload([rank_row(OTHER, 1)]),
        ):
            with self.subTest(payload=payload):
                result = market_rank.lookup_competitor_live_rank(
                    self.db, ITEM, CATE, api_caller=lambda path, params, p=payload: p,
                )
                self.assertEqual(result["status"], "unranked")
                self.assertIsNone(result["rank"])
                self.assertEqual(result["error"], "")

    def test_no_category_skips_request(self):
        def fake(path, params):
            raise AssertionError("should not be called")

        result = market_rank.lookup_competitor_live_rank(
            self.db, ITEM, "", api_caller=fake,
        )
        self.assertEqual(result["status"], "no_category")
        self.assertIsNone(result["rank"])
        self.assertEqual(result["cate_id"], "")

    def test_not_authorized_skips_request(self):
        def fake(path, params):
            raise AssertionError("should not be called")

        result = market_rank.lookup_competitor_live_rank(
            self.db, ITEM, "999999", cate_name="其他", api_caller=fake, cates_map=CATE_MAP,
        )
        self.assertEqual(result["status"], "not_authorized")
        self.assertIsNone(result["rank"])
        self.assertEqual(result["error"], "该商品类目不在当前店铺生意参谋市场排行权限内")

    def test_timeout(self):
        def fake(path, params):
            raise TimeoutError("timed out")

        result = market_rank.lookup_competitor_live_rank(
            self.db, ITEM, CATE, api_caller=fake,
        )
        self.assertEqual(result["status"], "timeout")
        self.assertIsNone(result["rank"])
        self.assertEqual(result["error"], "生意参谋榜单排名查询超时")

    def test_login_and_bridge_unavailable(self):
        for category in ("login", "bridge"):
            with self.subTest(category=category):
                def fake(path, params, cat=category):
                    raise FakeCollectionError(cat, "未连接")

                result = market_rank.lookup_competitor_live_rank(
                    self.db, ITEM, CATE, api_caller=fake,
                )
                self.assertEqual(result["status"], "unavailable")
                self.assertIsNone(result["rank"])
                self.assertEqual(result["error"], "店铺生意参谋未登录或取数桥未连接")

    def test_api_login_code_is_unavailable(self):
        result = market_rank.lookup_competitor_live_rank(
            self.db, ITEM, CATE,
            api_caller=lambda path, params: {"code": 5810, "msg": "You must login system first."},
        )
        self.assertEqual(result["status"], "unavailable")
        self.assertEqual(result["error"], "店铺生意参谋未登录或取数桥未连接")

    def test_permission_error_maps_to_not_authorized(self):
        result = market_rank.lookup_competitor_live_rank(
            self.db, ITEM, CATE,
            api_caller=lambda path, params: {"code": 403, "msg": "无权限访问该市场类目"},
        )
        self.assertEqual(result["status"], "not_authorized")
        self.assertEqual(result["error"], market_rank.NOT_AUTHORIZED_ERROR)

    def test_generic_error_status(self):
        def fake(path, params):
            raise RuntimeError("boom")

        result = market_rank.lookup_competitor_live_rank(
            self.db, ITEM, CATE, api_caller=fake,
        )
        self.assertEqual(result["status"], "error")
        self.assertIsNone(result["rank"])
        self.assertIn("boom", result["error"])

    def test_cates_map_none_skips_authorization_check(self):
        result = market_rank.lookup_competitor_live_rank(
            self.db, ITEM, CATE,
            api_caller=lambda path, params: nested_payload([rank_row(ITEM, 2)]),
        )
        self.assertEqual(result["status"], "ranked")
        self.assertEqual(result["rank"], 2)

    def test_exact_search_paginates_to_find_item(self):
        pages: list[int] = []

        def fake(path, params):
            page = int(params["page"])
            pages.append(page)
            if page == 1:
                return nested_payload([rank_row(OTHER, 3)], record_count=25)
            return nested_payload([rank_row(ITEM, 9)], record_count=25)

        result = market_rank.lookup_competitor_live_rank(
            self.db, ITEM, CATE, api_caller=fake, delay=0,
        )
        self.assertEqual(pages, [1, 2])
        self.assertEqual(result["status"], "ranked")
        self.assertEqual(result["rank"], 9)

    def test_exact_search_truncated_surfaces_coverage_error(self):
        pages: list[int] = []

        def fake(path, params):
            page = int(params["page"])
            pages.append(page)
            base = 9000 + (page - 1) * 20
            rows = [rank_row(str(base + idx), idx + 1) for idx in range(20)]
            return nested_payload(rows, record_count=150)

        result = market_rank.lookup_competitor_live_rank(
            self.db, ITEM, CATE, api_caller=fake, delay=0,
        )
        self.assertEqual(pages, [1, 2, 3, 4, 5])
        self.assertEqual(result["status"], "error")
        self.assertEqual(result["error"], market_rank.INCOMPLETE_SEARCH_ERROR)


class DisplayTests(unittest.TestCase):
    def test_format_rank_display(self):
        self.assertEqual(market_rank.format_rank_display(12, "ranked"), "#12")
        self.assertEqual(market_rank.format_rank_display(12, "RANKED"), "#12")
        self.assertEqual(market_rank.format_rank_display(None, "ranked"), "—")
        self.assertEqual(market_rank.format_rank_display(None, "unranked"), "-")
        self.assertEqual(market_rank.format_rank_display(None, "timeout"), "超时")
        self.assertEqual(market_rank.format_rank_display(12, "not_authorized"), "—")
        self.assertEqual(market_rank.format_rank_display(12, "error"), "—")


class SchemaTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.db = Path(self.tmp.name) / "miao.sqlite3"

    def test_fresh_schema_has_market_rank_catalog_capability_and_columns(self):
        with write_connection(self.db) as conn:
            ensure_miao_schema(conn)
            ensure_miao_schema(conn)
            self.assertEqual(conn.execute("PRAGMA user_version").fetchone()[0], 8)
            self.assertEqual(schema.SCHEMA_VERSION, 8)
            datasets = {
                row[0] for row in conn.execute(
                    "SELECT dataset FROM dataset_catalog WHERE dataset LIKE 'sycm.%market_rank'"
                )
            }
            self.assertEqual(datasets, {"sycm.live_market_rank", "sycm.daily_market_rank"})
            catalog = dict(conn.execute(
                "SELECT dataset, source FROM dataset_catalog WHERE dataset IN "
                "('sycm.live_market_rank', 'sycm.daily_market_rank')"
            ).fetchall())
            self.assertEqual(catalog["sycm.live_market_rank"], "生意参谋 / 市场排行（实时）")
            self.assertEqual(catalog["sycm.daily_market_rank"], "生意参谋 / 市场排行（日榜）")
            caps = json.loads(conn.execute(
                "SELECT capabilities_json FROM sync_jobs WHERE job_id='watched_hourly'"
            ).fetchone()[0])
            self.assertIn("sycm.market_rank_live", caps)
            monitor_cols = {row[1] for row in conn.execute("PRAGMA table_info(competitor_monitors)")}
            snapshot_cols = {row[1] for row in conn.execute("PRAGMA table_info(competitor_snapshots)")}
            self.assertTrue({"cate_id", "cate_name", "latest_rank_json"} <= monitor_cols)
            self.assertIn("market_rank_json", snapshot_cols)

    def test_existing_v8_database_is_repaired_idempotently(self):
        with write_connection(self.db) as conn:
            ensure_miao_schema(conn)
            with immediate_transaction(conn):
                conn.execute("ALTER TABLE competitor_monitors DROP COLUMN cate_id")
                conn.execute("ALTER TABLE competitor_monitors DROP COLUMN cate_name")
                conn.execute("ALTER TABLE competitor_monitors DROP COLUMN latest_rank_json")
                conn.execute("ALTER TABLE competitor_snapshots DROP COLUMN market_rank_json")
                conn.execute(
                    "UPDATE sync_jobs SET capabilities_json=? WHERE job_id='watched_hourly'",
                    (json.dumps(
                        ["sycm.item_overview", "sycm.item_flow", "alimama.live_campaigns"],
                        ensure_ascii=False,
                    ),),
                )
                conn.execute(
                    "DELETE FROM schema_migrations WHERE key=?",
                    (schema.WATCHED_HOURLY_MIGRATION_KEY,),
                )
                conn.execute("DELETE FROM dataset_catalog WHERE dataset LIKE 'sycm.%market_rank'")
                conn.execute(
                    "INSERT INTO competitor_monitors(item_id, url, created_at, updated_at) "
                    "VALUES(?, 'https://item.taobao.com/item.htm?id=1', 't', 't')",
                    ("1",),
                )
        with write_connection(self.db) as conn:
            ensure_miao_schema(conn)
            ensure_miao_schema(conn)
            self.assertEqual(conn.execute("PRAGMA user_version").fetchone()[0], 8)
            monitor_cols = {row[1] for row in conn.execute("PRAGMA table_info(competitor_monitors)")}
            snapshot_cols = {row[1] for row in conn.execute("PRAGMA table_info(competitor_snapshots)")}
            self.assertTrue({"cate_id", "cate_name", "latest_rank_json"} <= monitor_cols)
            self.assertIn("market_rank_json", snapshot_cols)
            old_row = conn.execute(
                "SELECT cate_id, cate_name, latest_rank_json FROM competitor_monitors WHERE item_id='1'"
            ).fetchone()
            self.assertEqual(tuple(old_row), ("", "", None))
            caps = json.loads(conn.execute(
                "SELECT capabilities_json FROM sync_jobs WHERE job_id='watched_hourly'"
            ).fetchone()[0])
            self.assertTrue({"sycm.item_overview", "sycm.item_flow", "sycm.market_rank_live"} <= set(caps))
            datasets = {
                row[0] for row in conn.execute(
                    "SELECT dataset FROM dataset_catalog WHERE dataset LIKE 'sycm.%market_rank'"
                )
            }
            self.assertEqual(datasets, {"sycm.live_market_rank", "sycm.daily_market_rank"})

    def test_old_v7_database_gets_market_rank_columns_on_upgrade(self):
        with write_connection(self.db) as conn:
            ensure_miao_schema(conn)
            with immediate_transaction(conn):
                conn.execute("ALTER TABLE competitor_monitors DROP COLUMN cate_id")
                conn.execute("ALTER TABLE competitor_monitors DROP COLUMN cate_name")
                conn.execute("ALTER TABLE competitor_monitors DROP COLUMN latest_rank_json")
                conn.execute("ALTER TABLE competitor_snapshots DROP COLUMN market_rank_json")
                conn.execute(
                    "UPDATE sync_jobs SET capabilities_json=? WHERE job_id='watched_hourly'",
                    (json.dumps(
                        ["sycm.item_overview", "sycm.item_flow", "alimama.live_campaigns"],
                        ensure_ascii=False,
                    ),),
                )
                conn.execute(
                    "DELETE FROM schema_migrations WHERE key=?",
                    (schema.WATCHED_HOURLY_MIGRATION_KEY,),
                )
                conn.execute("PRAGMA user_version=7")
        with write_connection(self.db) as conn:
            ensure_miao_schema(conn)
            self.assertEqual(conn.execute("PRAGMA user_version").fetchone()[0], 8)
            monitor_cols = {row[1] for row in conn.execute("PRAGMA table_info(competitor_monitors)")}
            snapshot_cols = {row[1] for row in conn.execute("PRAGMA table_info(competitor_snapshots)")}
            self.assertTrue({"cate_id", "cate_name", "latest_rank_json"} <= monitor_cols)
            self.assertIn("market_rank_json", snapshot_cols)
            caps = json.loads(conn.execute(
                "SELECT capabilities_json FROM sync_jobs WHERE job_id='watched_hourly'"
            ).fetchone()[0])
            self.assertIn("sycm.market_rank_live", caps)
            datasets = {
                row[0] for row in conn.execute(
                    "SELECT dataset FROM dataset_catalog WHERE dataset LIKE 'sycm.%market_rank'"
                )
            }
            self.assertEqual(datasets, {"sycm.live_market_rank", "sycm.daily_market_rank"})

    def test_custom_watched_hourly_job_capabilities_are_never_rewritten(self):
        with write_connection(self.db) as conn:
            ensure_miao_schema(conn)
            with immediate_transaction(conn):
                conn.execute(
                    "UPDATE sync_jobs SET capabilities_json=? WHERE job_id='watched_hourly'",
                    (json.dumps(["sycm.item_overview"], ensure_ascii=False),),
                )
        with write_connection(self.db) as conn:
            ensure_miao_schema(conn)
            ensure_miao_schema(conn)
            caps = json.loads(conn.execute(
                "SELECT capabilities_json FROM sync_jobs WHERE job_id='watched_hourly'"
            ).fetchone()[0])
            self.assertEqual(caps, ["sycm.item_overview"])

    def test_additive_custom_watched_hourly_job_is_never_modified(self):
        additive = [
            "sycm.item_overview", "sycm.item_flow", "alimama.live_campaigns",
            "sycm.item_trend",
        ]
        with write_connection(self.db) as conn:
            ensure_miao_schema(conn)
            with immediate_transaction(conn):
                conn.execute(
                    "DELETE FROM schema_migrations WHERE key=?",
                    (schema.WATCHED_HOURLY_MIGRATION_KEY,),
                )
                conn.execute(
                    "UPDATE sync_jobs SET capabilities_json=? WHERE job_id='watched_hourly'",
                    (json.dumps(additive, ensure_ascii=False),),
                )
        with write_connection(self.db) as conn:
            ensure_miao_schema(conn)
            caps = json.loads(conn.execute(
                "SELECT capabilities_json FROM sync_jobs WHERE job_id='watched_hourly'"
            ).fetchone()[0])
            self.assertEqual(caps, additive)

    def test_watched_hourly_is_not_reupgraded_after_one_time_migration(self):
        legacy_trio = [
            "sycm.item_overview", "sycm.item_flow", "alimama.live_campaigns",
        ]
        with write_connection(self.db) as conn:
            ensure_miao_schema(conn)
            marker = conn.execute(
                "SELECT value_json FROM schema_migrations WHERE key=?",
                (schema.WATCHED_HOURLY_MIGRATION_KEY,),
            ).fetchone()
            self.assertIsNotNone(marker)
            self.assertEqual(json.loads(marker[0]), "1")
            with immediate_transaction(conn):
                conn.execute(
                    "UPDATE sync_jobs SET capabilities_json=? WHERE job_id='watched_hourly'",
                    (json.dumps(legacy_trio, ensure_ascii=False),),
                )
        with write_connection(self.db) as conn:
            ensure_miao_schema(conn)
            ensure_miao_schema(conn)
            caps = json.loads(conn.execute(
                "SELECT capabilities_json FROM sync_jobs WHERE job_id='watched_hourly'"
            ).fetchone()[0])
            self.assertEqual(caps, legacy_trio)


if __name__ == "__main__":
    unittest.main()
