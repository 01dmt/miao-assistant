"""Offline tests for competitor SYCM market rank integration and HTTP API."""
from __future__ import annotations

from contextlib import contextmanager
from datetime import datetime, timedelta
import hashlib
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer
import json
from pathlib import Path
import sqlite3
import tempfile
import threading
import unittest
from unittest import mock

from miao import auth, competitors, market_rank, schema, server
from miao.config import CN
from miao.db import read_connection, write_connection

ITEM = "1088705488446"
CANONICAL = f"https://item.taobao.com/item.htm?id={ITEM}"
RAW = f"https://item.taobao.com/item.htm?id={ITEM}&utm_source=secret"
TIMEOUT_ERROR = market_rank.TIMEOUT_ERROR


class FakeSourceError(Exception):
    def __init__(self, code, message=""):
        self.code = code
        super().__init__(message)


class FakeSource:
    def __init__(self):
        self.fetch_calls = []
        self.uid_by_instance = {}
        self.result = {
            "title": "合成暖手宝",
            "main_images_1x1": ["https://img.example/1x1.jpg"],
            "main_images_3x4": ["https://img.example/3x4.jpg"],
            "main_video_url": "https://video.example/v.mp4",
            "skus": [{
                "sku_id": "s1", "name": "粉色", "image_url": "https://img.example/sku.jpg",
                "price": "39.90", "price_label": "39.90", "sale_price": "29.90",
                "sale_price_label": "29.90",
            }],
            "missing": [],
        }

    def uid_for(self, instance):
        return self.uid_by_instance.get(instance) or f"uid-{instance}"

    def probe_buyer(self, buyer_instance):
        return self.uid_for(buyer_instance)

    def buyer_fingerprint(self, uid):
        return hashlib.sha256(str(uid).encode("utf-8")).hexdigest()

    def normalize_item_url(self, raw_url):
        item_id = raw_url.split("id=", 1)[1].split("&", 1)[0]
        return item_id, f"https://item.taobao.com/item.htm?id={item_id}"

    def fetch_competitor(self, canonical_url, *, buyer_instance,
                         expected_buyer_fingerprint, rendered=False,
                         had_five_portraits=False):
        self.fetch_calls.append((canonical_url, buyer_instance, expected_buyer_fingerprint))
        current_fp = self.buyer_fingerprint(self.uid_for(buyer_instance))
        if current_fp != expected_buyer_fingerprint:
            raise FakeSourceError("identity_unverified")
        return json.loads(json.dumps(self.result))


class FakeClock:
    def __init__(self, start=None):
        self.value = start or datetime(2026, 1, 1, 10, 0, 0, tzinfo=CN)

    def __call__(self):
        return self.value

    def advance(self, **kwargs):
        self.value = self.value + timedelta(**kwargs)


def _rank(status="ranked", rank=12, cate_id="50002889", cate_name="暖手宝", **extra):
    value = {
        "item_id": ITEM,
        "status": status,
        "rank": rank,
        "cycle_cqc": 3,
        "cate_id": cate_id,
        "cate_name": cate_name,
        "update_time": "2026-01-01",
        "pay_byr_cnt": "100",
        "uv": "200",
        "error": "",
        "checked_at": "2026-01-01T10:00:00+08:00",
    }
    value.update(extra)
    return value


class FakeRankFetcher:
    def __init__(self):
        self.calls = []
        self.result = None
        self.error = None
        self.on_call = None

    def __call__(self, db_path, item_id, cate_id, *, cate_name=""):
        self.calls.append({
            "db_path": Path(db_path),
            "item_id": item_id,
            "cate_id": cate_id,
            "cate_name": cate_name,
        })
        if self.on_call is not None:
            self.on_call()
        if self.error is not None:
            raise self.error
        if self.result is None:
            return _rank(cate_id=cate_id or "", cate_name=cate_name or "")
        result = dict(self.result)
        result.setdefault("item_id", item_id)
        return result


class RankBase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / "miao.sqlite"
        with write_connection(self.path) as conn:
            schema.ensure_miao_schema(conn)
        self.source = FakeSource()
        self.clock = FakeClock()
        self.rank_fetcher = FakeRankFetcher()
        self.service = competitors.CompetitorService(
            self.path, source=self.source, clock=self.clock,
            scheduler_enabled=False, market_rank_fetcher=self.rank_fetcher,
        )

    def save(self, body):
        return competitors.save_item(self.path, body, service=self.service)

    def configure(self, instance="buyer-1"):
        return competitors.save_config(
            self.path, {"buyer_instance": instance}, service=self.service)

    def fingerprint(self, instance="buyer-1"):
        return self.source.buyer_fingerprint(self.source.uid_for(instance))

    def fetch(self):
        token = self.service.fetch_token(ITEM)
        return self.service.execute_fetch(token)

    def item(self):
        return self.service.list_competitors(ITEM)["items"][0]

    def db_row(self, sql, params=()):
        with read_connection(self.path, row_factory=sqlite3.Row) as conn:
            return conn.execute(sql, params).fetchone()


class NormalizeSnapshotTests(unittest.TestCase):
    def test_category_id_is_cleaned_to_ascii_positive_digits(self):
        for value, expected in (
            ("350213", "350213"),
            (" 350213 ", "350213"),
            (350213, "350213"),
            ("50002889", "50002889"),
        ):
            with self.subTest(value=value):
                snapshot = competitors._normalize_snapshot({"category_id": value})
                self.assertEqual(snapshot["category_id"], expected)

    def test_invalid_category_id_becomes_none(self):
        invalid = [
            None, "", " ", "0", "000", 0, -1, "-1", "abc", "350213abc",
            "35 0213", "３５０２１３", True, False, 3.5, 350213.0,
            "123456789012345678901", ["350213"], {"id": "350213"},
        ]
        for value in invalid:
            with self.subTest(value=value):
                snapshot = competitors._normalize_snapshot({"category_id": value})
                self.assertIsNone(snapshot["category_id"])

    def test_market_rank_dict_is_preserved_and_other_shapes_become_none(self):
        rank = _rank(rank=7)
        self.assertEqual(
            competitors._normalize_snapshot({"market_rank": rank})["market_rank"], rank)
        for value in (None, [], "ranked", 7, True):
            with self.subTest(value=value):
                self.assertIsNone(
                    competitors._normalize_snapshot({"market_rank": value})["market_rank"])

    def test_missing_rank_fields_default_to_none(self):
        snapshot = competitors._normalize_snapshot({"title": "合成暖手宝"})
        self.assertIsNone(snapshot["category_id"])
        self.assertIsNone(snapshot["market_rank"])


class CategoryStorageTests(RankBase):
    def test_create_update_clear_cate_id_and_cate_name(self):
        created = self.save({
            "url": RAW, "label": "竞品", "cate_id": "350213", "cate_name": "暖手宝",
        })
        self.assertEqual(created["cate_id"], "350213")
        self.assertEqual(created["cate_name"], "暖手宝")
        self.assertIsNone(created["market_rank"])
        self.assertEqual(created["item"]["cate_id"], "350213")

        # Editing only cate_name keeps cate_id.
        renamed = self.save({"url": RAW, "cate_name": "暖手宝 / 充电款"})
        self.assertEqual(renamed["cate_id"], "350213")
        self.assertEqual(renamed["cate_name"], "暖手宝 / 充电款")

        # Changing cate_id without a name clears the stale name.
        moved = self.save({"url": RAW, "cate_id": "50002889"})
        self.assertEqual(moved["cate_id"], "50002889")
        self.assertEqual(moved["cate_name"], "")

        # "" clears the category id (and the now-orphaned name).
        cleared = self.save({"url": RAW, "cate_id": ""})
        self.assertEqual(cleared["cate_id"], "")
        self.assertEqual(cleared["cate_name"], "")

    def test_partial_update_without_cate_fields_preserves_them(self):
        self.save({"url": RAW, "cate_id": "350213", "cate_name": "暖手宝"})
        updated = self.save({"url": RAW, "enabled": True, "label": "新备注"})
        self.assertEqual(updated["cate_id"], "350213")
        self.assertEqual(updated["cate_name"], "暖手宝")

    def test_invalid_cate_id_is_rejected(self):
        for value in ("abc", "0", "000", "-1", "35 0213", "３５０２１３",
                      "1" * 21, 350213, None, True, ["350213"]):
            with self.subTest(value=value):
                with self.assertRaises(competitors.CompetitorError) as ctx:
                    self.save({"url": RAW, "cate_id": value})
                self.assertEqual(ctx.exception.code, "invalid_cate_id")
                self.assertEqual(ctx.exception.status, 400)

    def test_invalid_cate_name_is_rejected(self):
        for value in (123, None, "x" * 201, "暖手\n宝"):
            with self.subTest(value=value):
                with self.assertRaises(competitors.CompetitorError) as ctx:
                    self.save({"url": RAW, "cate_name": value})
                self.assertEqual(ctx.exception.code, "invalid_cate_name")

    def test_item_view_falls_back_to_latest_snapshot_market_rank(self):
        self.save({"url": RAW})
        self.configure()
        self.source.result["category_id"] = "50002889"
        self.rank_fetcher.result = _rank(rank=15, cate_name="暖手宝")
        self.assertEqual(self.fetch()["status"], "ok")
        with write_connection(self.path) as conn:
            conn.execute(
                "UPDATE competitor_monitors SET latest_rank_json=NULL WHERE item_id=?",
                (ITEM,),
            )
        item = self.item()
        self.assertEqual(item["market_rank"]["rank"], 15)
        self.assertEqual(item["latest"]["market_rank"]["rank"], 15)

    def test_item_view_prefers_monitor_latest_rank_json(self):
        self.save({"url": RAW})
        self.configure()
        self.source.result["category_id"] = "50002889"
        self.rank_fetcher.result = _rank(rank=15, cate_name="暖手宝")
        self.fetch()
        timeout = _rank(status="timeout", rank=None, error=TIMEOUT_ERROR)
        with write_connection(self.path) as conn:
            conn.execute(
                "UPDATE competitor_monitors SET latest_rank_json=? WHERE item_id=?",
                (json.dumps(timeout, ensure_ascii=False), ITEM),
            )
        item = self.item()
        self.assertEqual(item["market_rank"]["status"], "timeout")
        self.assertEqual(item["latest"]["market_rank"]["rank"], 15)


class ExecuteFetchRankTests(RankBase):
    def setUp(self):
        super().setUp()
        self.save({"url": RAW})
        self.configure()

    def test_ranked_rank_is_attached_and_persisted(self):
        self.source.result["category_id"] = "50002889"
        self.rank_fetcher.result = _rank(rank=12, cate_name="暖手宝")
        result = self.fetch()
        self.assertEqual(result["status"], "ok")
        self.assertEqual(result["market_rank_status"], "ranked")
        self.assertEqual(result["market_rank"]["rank"], 12)
        self.assertNotIn("rank_error", result)
        self.assertEqual(self.rank_fetcher.calls, [{
            "db_path": self.service.db_path,
            "item_id": ITEM,
            "cate_id": "50002889",
            "cate_name": "",
        }])
        item = self.item()
        self.assertEqual(item["cate_id"], "50002889")
        self.assertEqual(item["cate_name"], "暖手宝")
        self.assertEqual(item["market_rank"]["rank"], 12)
        self.assertEqual(item["latest"]["market_rank"]["rank"], 12)
        self.assertIsNone(item["last_error"])
        snapshot = self.db_row(
            "SELECT market_rank_json FROM competitor_snapshots WHERE item_id=? "
            "ORDER BY snapshot_id DESC LIMIT 1", (ITEM,))
        self.assertEqual(json.loads(snapshot["market_rank_json"])["rank"], 12)
        monitor = self.db_row(
            "SELECT latest_rank_json, cate_id, cate_name FROM competitor_monitors "
            "WHERE item_id=?", (ITEM,))
        self.assertEqual(json.loads(monitor["latest_rank_json"])["rank"], 12)
        self.assertEqual(monitor["cate_id"], "50002889")
        self.assertEqual(monitor["cate_name"], "暖手宝")

    def test_unranked_rank_is_attached_and_persisted(self):
        self.source.result["category_id"] = "50002889"
        self.rank_fetcher.result = _rank(status="unranked", rank=None, error="")
        result = self.fetch()
        self.assertEqual(result["status"], "ok")
        self.assertEqual(result["market_rank_status"], "unranked")
        self.assertIsNone(result["market_rank"]["rank"])
        item = self.item()
        self.assertEqual(item["market_rank"]["status"], "unranked")
        self.assertEqual(item["latest"]["market_rank"]["status"], "unranked")

    def test_non_blocking_statuses_keep_capture_but_show_dash_silently(self):
        for idx, status in enumerate(("not_authorized", "no_category", "unavailable")):
            with self.subTest(status=status):
                self.clock.advance(minutes=1)
                self.source.result["category_id"] = str(50002889 + idx)
                self.rank_fetcher.result = _rank(
                    cate_id=str(50002889 + idx), status=status, rank=None, error="原因")
                result = self.fetch()
                self.assertEqual(result["status"], "ok")
                self.assertEqual(result["market_rank_status"], status)
                self.assertNotIn("rank_error", result)
                item = self.item()
                self.assertIsNone(item["last_error"])
                self.assertEqual(item["latest"]["market_rank"]["status"], status)
                config = self.db_row(
                    "SELECT paused_reason FROM competitor_config WHERE id=1")
                self.assertIsNone(config["paused_reason"])

    def test_not_authorized_skips_subsequent_fetches_until_clicked_and_authorized(self):
        calls = []

        def fake_fetcher(db_path, item_id, cate_id, *, cate_name="", force_refresh_cates=False):
            calls.append((item_id, cate_id, cate_name, force_refresh_cates))
            return dict(self.rank_fetcher.result)

        self.service.market_rank_fetcher = fake_fetcher
        self.source.result["category_id"] = "350213"
        self.rank_fetcher.result = _rank(
            cate_id="350213", cate_name="", status="not_authorized", rank=None,
            error="类目无市场排行权限")

        # 1. First capture checks SYCM and caches not_authorized.
        first = self.fetch()
        self.assertEqual(first["market_rank_status"], "not_authorized")
        self.assertEqual(len(calls), 1)
        self.assertFalse(calls[-1][3])

        # 2. Subsequent capture for the same category skips SYCM rank lookup entirely.
        self.clock.advance(minutes=1)
        second = self.fetch()
        self.assertEqual(second["status"], "ok")
        self.assertEqual(second["market_rank_status"], "not_authorized")
        self.assertEqual(len(calls), 1)

        # 3. Clicking "未开通" triggers manual refresh with force_refresh_cates=True;
        #    if still not_authorized, subsequent captures keep skipping.
        still_unauth = self.service.refresh_market_rank(ITEM)
        self.assertEqual(still_unauth["market_rank"]["status"], "not_authorized")
        self.assertEqual(len(calls), 2)
        self.assertTrue(calls[-1][3])

        self.clock.advance(minutes=1)
        third = self.fetch()
        self.assertEqual(third["market_rank_status"], "not_authorized")
        self.assertEqual(len(calls), 2)

        # 4. Once the shop authorizes the category, clicking "未开通" refreshes
        #    authorized cates, gets cate_name + rank, and resumes normal fetches.
        self.rank_fetcher.result = _rank(
            cate_id="350213", cate_name="电吹风", status="ranked", rank=19, error="")
        opened = self.service.refresh_market_rank(ITEM)
        self.assertEqual(opened["market_rank"]["status"], "ranked")
        self.assertEqual(opened["market_rank"]["rank"], 19)
        self.assertEqual(opened["market_rank"]["cate_name"], "电吹风")
        self.assertEqual(len(calls), 3)
        self.assertTrue(calls[-1][3])

        self.clock.advance(minutes=1)
        self.rank_fetcher.result = _rank(
            cate_id="350213", cate_name="电吹风", status="ranked", rank=15, error="")
        fourth = self.fetch()
        self.assertEqual(fourth["market_rank_status"], "ranked")
        self.assertEqual(fourth["market_rank"]["rank"], 15)
        self.assertEqual(len(calls), 4)
        self.assertFalse(calls[-1][3])

    def test_timeout_still_saves_snapshot_and_reports_rank_error(self):
        self.source.result["category_id"] = "50002889"
        self.rank_fetcher.result = _rank(
            status="timeout", rank=None, error=TIMEOUT_ERROR)
        with self.assertLogs("miao.competitors", level="WARNING") as captured:
            result = self.fetch()
        self.assertEqual(result["status"], "ok")
        self.assertEqual(result["rank_error"], TIMEOUT_ERROR)
        self.assertEqual(result["market_rank_status"], "timeout")
        self.assertEqual(result["market_rank"]["status"], "timeout")
        self.assertIsNone(result["market_rank"]["rank"])
        self.assertTrue(any("超时" in line for line in captured.output))
        item = self.item()
        self.assertIsNone(item["last_error"])
        self.assertEqual(item["latest"]["title"], "合成暖手宝")
        self.assertEqual(item["latest"]["market_rank"]["status"], "timeout")
        self.assertEqual(item["market_rank"]["status"], "timeout")
        snapshot = self.db_row(
            "SELECT market_rank_json FROM competitor_snapshots WHERE item_id=? "
            "ORDER BY snapshot_id DESC LIMIT 1", (ITEM,))
        self.assertEqual(json.loads(snapshot["market_rank_json"])["status"], "timeout")
        monitor = self.db_row(
            "SELECT latest_rank_json FROM competitor_monitors WHERE item_id=?", (ITEM,))
        self.assertEqual(json.loads(monitor["latest_rank_json"])["status"], "timeout")
        config = self.db_row(
            "SELECT paused_reason, last_error FROM competitor_config WHERE id=1")
        self.assertIsNone(config["paused_reason"])
        self.assertIsNone(config["last_error"])

    def test_fetcher_timeout_exception_is_reported_as_timeout(self):
        self.source.result["category_id"] = "50002889"
        self.rank_fetcher.error = TimeoutError("command timed out")
        result = self.fetch()
        self.assertEqual(result["status"], "ok")
        self.assertEqual(result["market_rank_status"], "timeout")
        self.assertEqual(result["rank_error"], TIMEOUT_ERROR)
        self.assertEqual(self.item()["latest"]["market_rank"]["status"], "timeout")

    def test_fetcher_non_timeout_exception_attaches_error_status(self):
        self.source.result["category_id"] = "50002889"
        self.rank_fetcher.error = RuntimeError("bridge exploded")
        result = self.fetch()
        self.assertEqual(result["status"], "ok")
        self.assertEqual(result["market_rank_status"], "error")
        self.assertNotIn("rank_error", result)
        item = self.item()
        self.assertIsNone(item["last_error"])
        self.assertEqual(item["latest"]["market_rank"]["status"], "error")

    def test_stored_category_is_used_when_snapshot_has_none(self):
        self.save({"url": RAW, "cate_id": "350213", "cate_name": "旧类目"})
        self.rank_fetcher.result = _rank(
            cate_id="350213", cate_name="新类目", rank=20)
        result = self.fetch()
        self.assertEqual(result["status"], "ok")
        self.assertEqual(self.rank_fetcher.calls[0]["cate_id"], "350213")
        self.assertEqual(self.rank_fetcher.calls[0]["cate_name"], "旧类目")
        item = self.item()
        self.assertEqual(item["cate_id"], "350213")
        self.assertEqual(item["cate_name"], "新类目")

    def test_invalid_snapshot_category_falls_back_to_stored_category(self):
        self.save({"url": RAW, "cate_id": "350213", "cate_name": "暖手宝"})
        self.source.result["category_id"] = "bad"
        self.rank_fetcher.result = _rank(cate_id="350213", rank=21)
        self.fetch()
        self.assertEqual(self.rank_fetcher.calls[0]["cate_id"], "350213")
        self.assertEqual(self.item()["cate_id"], "350213")

    def test_rank_lookup_runs_after_buyer_guard_release(self):
        self.source.result["category_id"] = "50002889"
        state = {"active": False, "rank_saw_active": None}

        @contextmanager
        def fake_guard(db_path, target_instance=""):
            state["active"] = True
            try:
                yield True
            finally:
                state["active"] = False

        def check():
            state["rank_saw_active"] = state["active"]

        self.rank_fetcher.on_call = check
        with mock.patch.object(competitors, "_buyer_browser_guard", fake_guard):
            result = self.fetch()
        self.assertEqual(result["status"], "ok")
        self.assertFalse(state["rank_saw_active"])
        self.assertEqual(len(self.rank_fetcher.calls), 1)

    def test_rank_change_between_snapshots_emits_market_rank_event(self):
        self.source.result["category_id"] = "50002889"
        self.rank_fetcher.result = _rank(rank=31)
        self.fetch()
        self.clock.advance(minutes=60)
        self.rank_fetcher.result = _rank(rank=27)
        self.fetch()
        item = self.item()
        events = [
            event for event in item["latest"]["changes"]["events"]
            if event["field"] == "market_rank"
        ]
        self.assertEqual(events, [{
            "field": "market_rank",
            "kind": "updated",
            "before": "#31",
            "after": "#27",
            "before_rank": 31,
            "after_rank": 27,
        }])


class RankFetcherSelectionTests(RankBase):
    def test_default_fetcher_only_used_for_real_source(self):
        live = competitors.CompetitorService(self.path, source=None)
        self.assertIs(live._rank_fetcher(), competitors._default_market_rank_fetcher)
        offline = competitors.CompetitorService(self.path, source=FakeSource())
        self.assertIsNone(offline._rank_fetcher())
        injected = competitors.CompetitorService(
            self.path, source=FakeSource(), market_rank_fetcher=self.rank_fetcher)
        self.assertIs(injected._rank_fetcher(), self.rank_fetcher)

    def test_fake_source_without_injected_fetcher_never_calls_live_rank(self):
        service = competitors.CompetitorService(
            self.path, source=self.source, clock=self.clock, scheduler_enabled=False)
        competitors.save_item(self.path, {"url": RAW}, service=service)
        competitors.save_config(
            self.path, {"buyer_instance": "buyer-1"}, service=service)
        with mock.patch.object(
                market_rank, "lookup_competitor_live_rank",
                side_effect=AssertionError("live rank must not run offline")):
            result = service.execute_fetch(service.fetch_token(ITEM))
        self.assertEqual(result["status"], "ok")
        self.assertNotIn("market_rank_status", result)
        item = service.list_competitors(ITEM)["items"][0]
        self.assertIsNone(item["market_rank"])
        self.assertIsNone(item["latest"]["market_rank"])

    def test_default_fetcher_uses_authorized_cates_and_configured_shop(self):
        rank = _rank(rank=9)
        cates = {"50002889": {"cate_id": "50002889", "cate_name": "暖手宝"}}
        with mock.patch.object(auth, "get_auth_config", return_value={"shop": "测试店铺"}), \
                mock.patch.object(market_rank, "get_authorized_cates",
                                  return_value=cates) as cates_mock, \
                mock.patch.object(market_rank, "lookup_competitor_live_rank",
                                  return_value=rank) as lookup_mock:
            result = competitors._default_market_rank_fetcher(
                self.path, ITEM, "50002889", cate_name="暖手宝")
        self.assertEqual(result, rank)
        cates_mock.assert_called_once_with(self.path, "测试店铺")
        lookup_mock.assert_called_once_with(
            self.path, ITEM, "50002889", cate_name="暖手宝", cates_map=cates)

    def test_default_fetcher_reports_timeout_from_cate_lookup(self):
        with mock.patch.object(auth, "get_auth_config", return_value={"shop": "测试店铺"}), \
                mock.patch.object(
                    market_rank, "get_authorized_cates",
                    side_effect=market_rank.MarketRankTimeoutError("timeout")), \
                mock.patch.object(
                    market_rank, "lookup_competitor_live_rank") as lookup_mock:
            result = competitors._default_market_rank_fetcher(
                self.path, ITEM, "50002889")
        self.assertEqual(result["status"], "timeout")
        self.assertEqual(result["error"], TIMEOUT_ERROR)
        lookup_mock.assert_not_called()

    def test_default_fetcher_falls_back_when_cate_lookup_fails(self):
        rank = _rank(rank=4)
        with mock.patch.object(auth, "get_auth_config", return_value={"shop": "测试店铺"}), \
                mock.patch.object(
                    market_rank, "get_authorized_cates",
                    side_effect=RuntimeError("bridge down")), \
                mock.patch.object(
                    market_rank, "lookup_competitor_live_rank",
                    return_value=rank) as lookup_mock:
            result = competitors._default_market_rank_fetcher(
                self.path, ITEM, "50002889")
        self.assertEqual(result, rank)
        lookup_mock.assert_called_once_with(
            self.path, ITEM, "50002889", cate_name="", cates_map=None)


class RefreshMarketRankTests(RankBase):
    def test_missing_item_raises_not_found(self):
        with self.assertRaises(competitors.CompetitorError) as ctx:
            self.service.refresh_market_rank("999999999")
        self.assertEqual(ctx.exception.code, "not_found")
        self.assertEqual(ctx.exception.status, 404)

    def test_no_category_returns_early_and_persists_status(self):
        self.save({"url": RAW})
        result = self.service.refresh_market_rank(ITEM)
        self.assertTrue(result["ok"])
        self.assertEqual(result["item_id"], ITEM)
        self.assertEqual(result["market_rank"]["status"], "no_category")
        self.assertIsNone(result["market_rank"]["rank"])
        self.assertEqual(result["market_rank"]["error"], competitors.NO_CATEGORY_MESSAGE)
        self.assertEqual(self.rank_fetcher.calls, [])
        monitor = self.db_row(
            "SELECT latest_rank_json FROM competitor_monitors WHERE item_id=?", (ITEM,))
        self.assertEqual(
            json.loads(monitor["latest_rank_json"])["status"], "no_category")
        self.assertEqual(self.item()["market_rank"]["status"], "no_category")

    def test_ranked_refresh_updates_null_snapshot_and_preserves_changes_json(self):
        self.save({"url": RAW, "cate_id": "50002889"})
        self.configure()
        # Capture once without rank so the latest snapshot has market_rank_json NULL.
        original = self.service.market_rank_fetcher
        self.service.market_rank_fetcher = None
        try:
            self.assertEqual(self.fetch()["status"], "ok")
        finally:
            self.service.market_rank_fetcher = original
        before = self.db_row(
            "SELECT snapshot_id, changes_json, market_rank_json FROM competitor_snapshots "
            "WHERE item_id=? ORDER BY snapshot_id DESC LIMIT 1", (ITEM,))
        self.assertIsNone(before["market_rank_json"])
        self.rank_fetcher.result = _rank(
            rank=8, cate_id="50002889", cate_name="暖手宝")
        result = self.service.refresh_market_rank(ITEM)
        self.assertTrue(result["ok"])
        self.assertEqual(result["market_rank"]["rank"], 8)
        self.assertEqual(self.rank_fetcher.calls[0]["cate_id"], "50002889")
        self.assertEqual(self.rank_fetcher.calls[0]["cate_name"], "")
        after = self.db_row(
            "SELECT snapshot_id, changes_json, market_rank_json FROM competitor_snapshots "
            "WHERE item_id=? ORDER BY snapshot_id DESC LIMIT 1", (ITEM,))
        self.assertEqual(after["snapshot_id"], before["snapshot_id"])
        self.assertEqual(after["changes_json"], before["changes_json"])
        self.assertEqual(json.loads(after["market_rank_json"])["rank"], 8)
        monitor = self.db_row(
            "SELECT latest_rank_json, cate_name FROM competitor_monitors WHERE item_id=?",
            (ITEM,))
        self.assertEqual(json.loads(monitor["latest_rank_json"])["rank"], 8)
        self.assertEqual(monitor["cate_name"], "暖手宝")
        item = self.item()
        self.assertEqual(item["market_rank"]["rank"], 8)
        self.assertEqual(item["latest"]["market_rank"]["rank"], 8)
        self.assertEqual(item["cate_name"], "暖手宝")

    def test_refresh_replaces_timeout_snapshot_with_ranked_result(self):
        self.save({"url": RAW, "cate_id": "50002889"})
        self.configure()
        self.rank_fetcher.result = _rank(
            status="timeout", rank=None, error=TIMEOUT_ERROR)
        self.fetch()
        before = self.db_row(
            "SELECT snapshot_id, changes_json, market_rank_json FROM competitor_snapshots "
            "WHERE item_id=? ORDER BY snapshot_id DESC LIMIT 1", (ITEM,))
        self.assertEqual(json.loads(before["market_rank_json"])["status"], "timeout")
        self.rank_fetcher.result = _rank(rank=5, cate_id="50002889")
        result = self.service.refresh_market_rank(ITEM)
        self.assertEqual(result["market_rank"]["status"], "ranked")
        after = self.db_row(
            "SELECT snapshot_id, changes_json, market_rank_json FROM competitor_snapshots "
            "WHERE item_id=? ORDER BY snapshot_id DESC LIMIT 1", (ITEM,))
        self.assertEqual(after["snapshot_id"], before["snapshot_id"])
        self.assertEqual(after["changes_json"], before["changes_json"])
        self.assertEqual(json.loads(after["market_rank_json"])["rank"], 5)

    def test_refresh_does_not_overwrite_existing_ranked_snapshot(self):
        self.save({"url": RAW, "cate_id": "50002889"})
        self.configure()
        self.rank_fetcher.result = _rank(rank=12, cate_id="50002889")
        self.fetch()
        before = self.db_row(
            "SELECT market_rank_json FROM competitor_snapshots WHERE item_id=? "
            "ORDER BY snapshot_id DESC LIMIT 1", (ITEM,))
        self.rank_fetcher.result = _rank(
            status="unranked", rank=None, cate_id="50002889", error="")
        result = self.service.refresh_market_rank(ITEM)
        self.assertEqual(result["market_rank"]["status"], "unranked")
        after = self.db_row(
            "SELECT market_rank_json FROM competitor_snapshots WHERE item_id=? "
            "ORDER BY snapshot_id DESC LIMIT 1", (ITEM,))
        self.assertEqual(after["market_rank_json"], before["market_rank_json"])
        item = self.item()
        self.assertEqual(item["market_rank"]["status"], "unranked")
        self.assertEqual(item["latest"]["market_rank"]["rank"], 12)

    def test_refresh_timeout_persists_and_raises_504(self):
        self.save({"url": RAW, "cate_id": "50002889"})
        self.rank_fetcher.result = _rank(
            status="timeout", rank=None, error=TIMEOUT_ERROR)
        with self.assertRaises(competitors.CompetitorError) as ctx:
            self.service.refresh_market_rank(ITEM)
        self.assertEqual(ctx.exception.code, "rank_timeout")
        self.assertEqual(ctx.exception.status, 504)
        self.assertEqual(ctx.exception.message, TIMEOUT_ERROR)
        self.assertEqual(ctx.exception.market_rank["status"], "timeout")
        monitor = self.db_row(
            "SELECT latest_rank_json FROM competitor_monitors WHERE item_id=?", (ITEM,))
        self.assertEqual(json.loads(monitor["latest_rank_json"])["status"], "timeout")
        item = self.item()
        self.assertEqual(item["market_rank"]["status"], "timeout")

    def test_refresh_non_timeout_failures_are_persisted_ok(self):
        self.save({"url": RAW, "cate_id": "50002889"})
        for status in ("not_authorized", "unavailable", "no_category", "error"):
            with self.subTest(status=status):
                self.rank_fetcher.result = _rank(status=status, rank=None, error="原因")
                result = self.service.refresh_market_rank(ITEM)
                self.assertTrue(result["ok"])
                self.assertEqual(result["market_rank"]["status"], status)
                self.assertEqual(self.item()["market_rank"]["status"], status)

    def test_refresh_with_fake_source_and_no_fetcher_stays_offline(self):
        service = competitors.CompetitorService(
            self.path, source=self.source, clock=self.clock, scheduler_enabled=False)
        competitors.save_item(
            self.path, {"url": RAW, "cate_id": "50002889"}, service=service)
        with mock.patch.object(
                market_rank, "lookup_competitor_live_rank",
                side_effect=AssertionError("live rank must not run offline")):
            result = service.refresh_market_rank(ITEM)
        self.assertTrue(result["ok"])
        self.assertEqual(result["market_rank"]["status"], "unavailable")

    def test_concurrent_cate_edit_discards_stale_rank(self):
        self.save({"url": RAW, "cate_id": "50002889", "cate_name": "暖手宝"})
        self.configure()
        original = self.service.market_rank_fetcher
        self.service.market_rank_fetcher = None
        try:
            self.assertEqual(self.fetch()["status"], "ok")
        finally:
            self.service.market_rank_fetcher = original
        before_snapshot = self.db_row(
            "SELECT snapshot_id, market_rank_json FROM competitor_snapshots "
            "WHERE item_id=? ORDER BY snapshot_id DESC LIMIT 1", (ITEM,))
        self.assertIsNone(before_snapshot["market_rank_json"])

        def edit_category():
            self.save({"url": RAW, "cate_id": "350213", "cate_name": "新类目"})

        self.rank_fetcher.on_call = edit_category
        self.rank_fetcher.result = _rank(
            rank=8, cate_id="50002889", cate_name="暖手宝")
        result = self.service.refresh_market_rank(ITEM)

        self.assertTrue(result["ok"])
        self.assertTrue(result["skipped"])
        self.assertEqual(result["reason"], "stale_state")
        self.assertEqual(result["item_id"], ITEM)
        self.assertIsNone(result["market_rank"])
        monitor = self.db_row(
            "SELECT cate_id, cate_name, config_generation, latest_rank_json "
            "FROM competitor_monitors WHERE item_id=?", (ITEM,))
        self.assertEqual(monitor["cate_id"], "350213")
        self.assertEqual(monitor["cate_name"], "新类目")
        self.assertEqual(monitor["config_generation"], 1)
        self.assertIsNone(monitor["latest_rank_json"])
        after_snapshot = self.db_row(
            "SELECT snapshot_id, market_rank_json FROM competitor_snapshots "
            "WHERE item_id=? ORDER BY snapshot_id DESC LIMIT 1", (ITEM,))
        self.assertEqual(after_snapshot["snapshot_id"], before_snapshot["snapshot_id"])
        self.assertIsNone(after_snapshot["market_rank_json"])
        item = self.item()
        self.assertEqual(item["cate_id"], "350213")
        self.assertIsNone(item["market_rank"])

    def test_concurrent_newer_snapshot_discards_stale_rank(self):
        self.save({"url": RAW, "cate_id": "50002889", "cate_name": "暖手宝"})
        self.configure()
        self.rank_fetcher.result = _rank(
            rank=12, cate_id="50002889", cate_name="暖手宝")
        self.assertEqual(self.fetch()["status"], "ok")
        before_snapshot = self.db_row(
            "SELECT snapshot_id FROM competitor_snapshots WHERE item_id=? "
            "ORDER BY snapshot_id DESC LIMIT 1", (ITEM,))

        def newer_capture():
            self.rank_fetcher.on_call = None
            self.service.market_rank_fetcher = None
            try:
                self.clock.advance(minutes=1)
                self.assertEqual(self.fetch()["status"], "ok")
            finally:
                self.service.market_rank_fetcher = self.rank_fetcher

        self.rank_fetcher.on_call = newer_capture
        self.rank_fetcher.result = _rank(
            rank=3, cate_id="50002889", cate_name="暖手宝")
        result = self.service.refresh_market_rank(ITEM)

        self.assertTrue(result["ok"])
        self.assertTrue(result["skipped"])
        self.assertEqual(result["reason"], "stale_state")
        after_snapshot = self.db_row(
            "SELECT snapshot_id, market_rank_json FROM competitor_snapshots "
            "WHERE item_id=? ORDER BY snapshot_id DESC LIMIT 1", (ITEM,))
        self.assertGreater(
            after_snapshot["snapshot_id"], before_snapshot["snapshot_id"])
        self.assertIsNone(after_snapshot["market_rank_json"])
        monitor = self.db_row(
            "SELECT latest_rank_json FROM competitor_monitors WHERE item_id=?",
            (ITEM,))
        self.assertEqual(json.loads(monitor["latest_rank_json"])["rank"], 12)
        self.assertEqual(result["market_rank"]["rank"], 12)
        self.assertEqual(self.item()["market_rank"]["rank"], 12)


class RankApiTests(RankBase):
    def setUp(self):
        super().setUp()
        self.httpd = ThreadingHTTPServer(
            ("127.0.0.1", 0),
            server.make_handler(self.path, competitor_service=self.service),
        )
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()
        self.port = self.httpd.server_address[1]
        self.addCleanup(self._stop)

    def _stop(self):
        self.httpd.shutdown()
        self.httpd.server_close()
        self.thread.join(5)

    def request(self, method, path, body=None):
        conn = HTTPConnection("127.0.0.1", self.port, timeout=5)
        headers = {}
        payload = None
        if body is not None:
            payload = json.dumps(body).encode("utf-8")
            headers["Content-Type"] = "application/json"
        conn.request(method, path, body=payload, headers=headers)
        resp = conn.getresponse()
        raw = resp.read().decode("utf-8")
        conn.close()
        return resp.status, json.loads(raw) if raw else None

    def test_post_rank_returns_rank_and_updated_item(self):
        status, created = self.request("POST", "/api/competitors/item", {
            "url": RAW, "cate_id": "50002889", "cate_name": "暖手宝",
        })
        self.assertEqual(status, 200)
        self.assertEqual(created["cate_id"], "50002889")
        self.assertEqual(created["cate_name"], "暖手宝")
        self.assertIsNone(created["market_rank"])
        self.rank_fetcher.result = _rank(rank=6, cate_name="暖手宝")
        status, payload = self.request(
            "POST", "/api/competitors/rank", {"item_id": ITEM})
        self.assertEqual(status, 200)
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["item_id"], ITEM)
        self.assertEqual(payload["market_rank"]["rank"], 6)
        self.assertEqual(payload["item"]["item_id"], ITEM)
        self.assertEqual(payload["item"]["cate_id"], "50002889")
        self.assertEqual(payload["item"]["cate_name"], "暖手宝")
        self.assertEqual(payload["item"]["market_rank"]["rank"], 6)
        self.assertNotIn("history", payload["item"])
        status, listing = self.request(
            "GET", f"/api/competitors?item_id={ITEM}")
        self.assertEqual(status, 200)
        item = listing["items"][0]
        self.assertEqual(item["cate_id"], "50002889")
        self.assertEqual(item["cate_name"], "暖手宝")
        self.assertEqual(item["market_rank"]["rank"], 6)

    def test_post_rank_timeout_returns_504_and_persists_state(self):
        self.request("POST", "/api/competitors/item", {
            "url": RAW, "cate_id": "50002889",
        })
        self.rank_fetcher.result = _rank(
            status="timeout", rank=None, error=TIMEOUT_ERROR)
        status, payload = self.request(
            "POST", "/api/competitors/rank", {"item_id": ITEM})
        self.assertEqual(status, 504)
        self.assertFalse(payload["ok"])
        self.assertEqual(payload["code"], "rank_timeout")
        self.assertEqual(payload["error"], TIMEOUT_ERROR)
        self.assertEqual(payload["item_id"], ITEM)
        self.assertEqual(payload["market_rank"]["status"], "timeout")
        status, listing = self.request("GET", f"/api/competitors?item_id={ITEM}")
        self.assertEqual(status, 200)
        self.assertEqual(listing["items"][0]["market_rank"]["status"], "timeout")

    def test_category_edit_does_not_revive_old_snapshot_rank(self):
        self.save({"url": RAW, "cate_id": "50002889", "cate_name": "旧类目"})
        self.configure()
        self.source.result["category_id"] = "50002889"
        self.rank_fetcher.result = _rank(
            rank=12, cate_id="50002889", cate_name="旧类目")
        self.assertEqual(self.fetch()["status"], "ok")
        status, payload = self.request("POST", "/api/competitors/item", {
            "url": RAW, "cate_id": "350213", "cate_name": "新类目",
        })
        self.assertEqual(status, 200)
        self.assertEqual(payload["cate_id"], "350213")
        self.assertEqual(payload["cate_name"], "新类目")
        self.assertIsNone(payload["market_rank"])
        status, listing = self.request("GET", f"/api/competitors?item_id={ITEM}")
        self.assertEqual(status, 200)
        item = listing["items"][0]
        self.assertEqual(item["cate_id"], "350213")
        self.assertIsNone(item["market_rank"])
        # The historical snapshot still belongs to the old category.
        self.assertEqual(item["latest"]["market_rank"]["cate_id"], "50002889")

    def test_clearing_category_does_not_revive_old_snapshot_rank(self):
        self.save({"url": RAW, "cate_id": "50002889", "cate_name": "旧类目"})
        self.configure()
        self.source.result["category_id"] = "50002889"
        self.rank_fetcher.result = _rank(
            rank=8, cate_id="50002889", cate_name="旧类目")
        self.assertEqual(self.fetch()["status"], "ok")
        status, payload = self.request("POST", "/api/competitors/item", {
            "url": RAW, "cate_id": "",
        })
        self.assertEqual(status, 200)
        self.assertEqual(payload["cate_id"], "")
        self.assertIsNone(payload["market_rank"])
        status, listing = self.request("GET", f"/api/competitors?item_id={ITEM}")
        self.assertEqual(status, 200)
        item = listing["items"][0]
        self.assertEqual(item["cate_id"], "")
        self.assertIsNone(item["market_rank"])
        # The historical snapshot keeps its rank for history views.
        self.assertEqual(item["latest"]["market_rank"]["rank"], 8)
        self.assertEqual(item["latest"]["market_rank"]["cate_id"], "50002889")

    def test_post_rank_timeout_with_concurrent_cate_edit_returns_504(self):
        self.save({"url": RAW, "cate_id": "50002889", "cate_name": "旧类目"})
        self.configure()
        self.source.result["category_id"] = "50002889"
        self.rank_fetcher.result = _rank(
            rank=12, cate_id="50002889", cate_name="旧类目")
        self.assertEqual(self.fetch()["status"], "ok")
        old_snapshot = self.db_row(
            "SELECT snapshot_id, market_rank_json FROM competitor_snapshots "
            "WHERE item_id=? ORDER BY snapshot_id DESC LIMIT 1", (ITEM,))
        self.assertEqual(json.loads(old_snapshot["market_rank_json"])["rank"], 12)

        def edit_category():
            self.save({"url": RAW, "cate_id": "350213", "cate_name": "新类目"})

        self.rank_fetcher.on_call = edit_category
        self.rank_fetcher.result = _rank(
            status="timeout", rank=None, cate_id="50002889",
            cate_name="旧类目", error=TIMEOUT_ERROR)
        status, payload = self.request(
            "POST", "/api/competitors/rank", {"item_id": ITEM})
        self.assertEqual(status, 504)
        self.assertFalse(payload["ok"])
        self.assertEqual(payload["code"], "rank_timeout")
        self.assertEqual(payload["error"], TIMEOUT_ERROR)
        monitor = self.db_row(
            "SELECT cate_id, cate_name, latest_rank_json "
            "FROM competitor_monitors WHERE item_id=?", (ITEM,))
        self.assertEqual(monitor["cate_id"], "350213")
        self.assertEqual(monitor["cate_name"], "新类目")
        self.assertIsNone(monitor["latest_rank_json"])
        after_snapshot = self.db_row(
            "SELECT snapshot_id, market_rank_json FROM competitor_snapshots "
            "WHERE item_id=? ORDER BY snapshot_id DESC LIMIT 1", (ITEM,))
        self.assertEqual(
            after_snapshot["snapshot_id"], old_snapshot["snapshot_id"])
        self.assertEqual(
            after_snapshot["market_rank_json"], old_snapshot["market_rank_json"])
        status, listing = self.request("GET", f"/api/competitors?item_id={ITEM}")
        self.assertEqual(status, 200)
        item = listing["items"][0]
        self.assertEqual(item["cate_id"], "350213")
        self.assertIsNone(item["market_rank"])

    def test_post_rank_missing_item_returns_404(self):
        status, payload = self.request(
            "POST", "/api/competitors/rank", {"item_id": "999999999"})
        self.assertEqual(status, 404)
        self.assertEqual(payload["code"], "not_found")

    def test_post_rank_validates_body_and_query(self):
        self.request("POST", "/api/competitors/item", {"url": RAW})
        for body in (
            {}, {"item_id": ""}, {"item_id": "   "}, {"item_id": 123},
            {"item_id": ITEM, "extra": 1}, [], "text",
        ):
            with self.subTest(body=body):
                status, payload = self.request(
                    "POST", "/api/competitors/rank", body)
                self.assertEqual(status, 400)
                self.assertIn(payload["code"], {"invalid_request", "invalid_item_id"})
        status, payload = self.request(
            "POST", f"/api/competitors/rank?item_id={ITEM}", {"item_id": ITEM})
        self.assertEqual(status, 400)
        self.assertEqual(payload["code"], "invalid_request")

    def test_post_rank_rejects_non_numeric_item_id(self):
        self.request("POST", "/api/competitors/item", {"url": RAW})
        for item_id in ("abc", "../../1", "0", "000", "", "１２３", "1" * 21):
            with self.subTest(item_id=item_id):
                status, payload = self.request(
                    "POST", "/api/competitors/rank", {"item_id": item_id})
                self.assertEqual(status, 400)
                self.assertEqual(payload["code"], "invalid_item_id")

    def test_post_item_passes_cate_fields_and_rejects_invalid(self):
        status, payload = self.request("POST", "/api/competitors/item", {
            "url": RAW, "cate_id": "350213", "cate_name": "暖手宝",
        })
        self.assertEqual(status, 200)
        self.assertEqual(payload["cate_id"], "350213")
        self.assertEqual(payload["cate_name"], "暖手宝")
        status, payload = self.request("POST", "/api/competitors/item", {
            "url": RAW, "cate_id": "abc",
        })
        self.assertEqual(status, 400)
        self.assertEqual(payload["code"], "invalid_cate_id")
        status, payload = self.request("POST", "/api/competitors/item", {
            "url": RAW, "cate_id": "",
        })
        self.assertEqual(status, 200)
        self.assertEqual(payload["cate_id"], "")


if __name__ == "__main__":
    unittest.main()
