"""补单登记订单号只读查千牛：HTTP 契约、mock 适配器、隐私与零写库。"""
from __future__ import annotations

import base64
import contextlib
import copy
import http.client
import json
from datetime import datetime
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import threading
import types
import unittest
from unittest.mock import patch

from miao import db, qianniu_orders, qianniu_page_import, schema, server, supplements
from miao.config import CN

SHOP = "测试店"
OTHER_SHOP = "其他店"
ORDER = "ORDER-20261126-001"
ORDER_2 = "ORDER-20261126-002"
ORDER_3 = "ORDER-20261126-003"
ITEM = "300000000001"
OTHER_ITEM = "300000000002"
CREATE_TIME = "2026-12-17 09:40:00"
PAY_TIME = "2026-12-17 09:42:51"
REAL_ORDER = "5127467979613004201"
REAL_ITEM = "1103152902343"
REAL_SUB_1 = "5127467979613004202"
REAL_SUB_2 = "5127467979613004203"


def page_snapshot(shop=SHOP, order_id=ORDER, *, snapshots=None):
    """Build one minimal valid Qianniu page export object for preview tests."""
    sub = {
        "idStr": order_id,
        "quantity": "1",
        "priceInfo": {"realTotal": "193.27"},
        "itemInfo": {
            "title": "测试商品标题",
            "skuText": [{"visible": "SOLID", "name": "商品规格", "value": "测试规格A"}],
        },
    }
    detail_sub = {
        "idStr": order_id,
        "quantity": "1",
        "priceInfo": "193.27<br>",
        "itemInfo": {
            "title": "测试商品标题",
            "skuText": [{
                "type": "line",
                "content": [{
                    "type": "namevalue",
                    "value": {"name": "商品规格：", "value": "测试规格A"},
                }],
            }],
        },
    }
    return {
        "schema": qianniu_page_import.PAGE_IMPORT_SCHEMA,
        "captured_at": "2026-12-17T09:43:00+08:00",
        "order_id": order_id,
        "shop": shop,
        "order": {
            "id": order_id,
            "orderInfo": {"id": order_id, "createTime": CREATE_TIME},
            "payInfo": {"actualFee": "164.27"},
            "subOrders": [sub],
        },
        "detail": {
            "mainOrder": {
                "seller": {"nick": shop, "id": 123},
                "orderInfo": {"lines": [{"type": "line", "content": [
                    {"type": "namevalue", "value": {"name": "订单编号:", "value": order_id}},
                    {"type": "namevalue", "value": {"name": "成交时间:", "value": CREATE_TIME}},
                    {"type": "namevalue", "value": {"name": "付款时间:", "value": PAY_TIME}},
                ]}]},
                "subOrders": [detail_sub],
            },
            "orderBar": {"nodes": [
                {"date": CREATE_TIME, "text": "买家下单"},
                {"date": PAY_TIME, "text": "买家付款"},
            ]},
        },
        "snapshots": (
            {order_id: {
                "item_id": ITEM,
                "trade_id": order_id,
                "order_id": order_id,
                "source": "itemSnapDO",
            }}
            if snapshots is None
            else snapshots
        ),
    }


def real_same_item_snapshot():
    """Real reported shape: two sub-orders for one item, parent actualFee 328.54."""
    snapshot = page_snapshot(order_id=REAL_ORDER)
    snapshot["order"]["payInfo"]["actualFee"] = "328.54"

    def sub(sid):
        return {
            "idStr": sid,
            "quantity": "1",
            "itemInfo": {
                "itemId": REAL_ITEM,
                "title": "实测同款商品",
                "skuText": [{"visible": "SOLID", "name": "商品规格", "value": "白色"}],
            },
        }

    snapshot["order"]["subOrders"] = [sub(REAL_SUB_1), sub(REAL_SUB_2)]
    snapshot["detail"]["mainOrder"]["subOrders"] = [sub(REAL_SUB_2), sub(REAL_SUB_1)]
    snapshot["snapshots"] = {
        sid: {
            "item_id": REAL_ITEM,
            "trade_id": sid,
            "order_id": REAL_ORDER,
            "source": "itemSnapDO",
        }
        for sid in (REAL_SUB_1, REAL_SUB_2)
    }
    return snapshot


def supplement_record(order_id=ORDER, item_id=ITEM, **overrides):
    base = {
        "shop": SHOP,
        "item_id": item_id,
        "order_id": order_id,
        "paid_at": "2026-11-26T10:30",
        "amount": 10,
        "units": 1,
        "buyers": 1,
        "uv": 1,
        "channel": "none",
    }
    base.update(overrides)
    return base


class FakeAdapter:
    def __init__(self, result=None, error=None):
        self.result = result
        self.error = error
        self.calls = []

    def lookup_order(self, *args, **kwargs):
        self.calls.append((args, kwargs))
        if self.error is not None:
            raise self.error
        return self.result


class FakePreviewAdapter:
    def __init__(self, result=None, error=None):
        self.result = result
        self.error = error
        self.calls = []

    def preview_snapshot(self, shop, order_id, snapshot):
        self.calls.append((shop, order_id, snapshot))
        if self.error is not None:
            raise self.error
        return self.result


class FakeBatchAdapter:
    def __init__(self, mapping=None, halted=False):
        self.mapping = mapping if mapping is not None else {}
        self.halted = halted
        self.calls = []

    def lookup_orders(self, db_path, shop, order_ids):
        self.calls.append((db_path, shop, list(order_ids)))
        return self.mapping, self.halted


class LookupHttpTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.db_path = Path(tmp.name) / "miao.sqlite3"
        srv = server.ThreadingHTTPServer(("127.0.0.1", 0), server.make_handler(self.db_path))
        self.addCleanup(srv.server_close)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.addCleanup(srv.shutdown)
        self.port = srv.server_address[1]
        self.client = http.client.HTTPConnection(*srv.server_address, timeout=5)
        self.addCleanup(self.client.close)

    def post_raw(self, body: bytes):
        self.client.request("POST", "/api/supplements/lookup", body, {"Content-Type": "application/json"})
        response = self.client.getresponse()
        return response.status, json.loads(response.read())

    def lookup(self, payload):
        return self.post_raw(json.dumps(payload, ensure_ascii=False).encode("utf-8"))

    def post_raw_with_host(
        self, body: bytes, host: str | None, headers: dict | None = None,
        path: str = "/api/supplements/lookup",
    ):
        self.client.putrequest(
            "POST", path, skip_host=True, skip_accept_encoding=True,
        )
        if host is not None:
            self.client.putheader("Host", host)
        for name, value in (headers or {}).items():
            self.client.putheader(name, value)
        self.client.putheader("Content-Type", "application/json")
        self.client.putheader("Content-Length", str(len(body)))
        self.client.endheaders(body)
        response = self.client.getresponse()
        return response.status, json.loads(response.read())

    def post_preview_raw(self, body: bytes, headers: dict | None = None):
        self.client.request(
            "POST",
            "/api/supplements/preview",
            body,
            {"Content-Type": "application/json", **(headers or {})},
        )
        response = self.client.getresponse()
        return response.status, json.loads(response.read())

    def post_preview(self, payload):
        return self.post_preview_raw(json.dumps(payload, ensure_ascii=False).encode("utf-8"))

    def get_with_host(self, path: str, host: str | None, headers: dict | None = None):
        self.client.putrequest("GET", path, skip_host=True, skip_accept_encoding=True)
        if host is not None:
            self.client.putheader("Host", host)
        for name, value in (headers or {}).items():
            self.client.putheader(name, value)
        self.client.endheaders()
        response = self.client.getresponse()
        return response.status, json.loads(response.read())

    def seed_database(self):
        with db.write_connection(self.db_path) as conn:
            schema.ensure_miao_schema(conn)
            conn.execute(
                "INSERT INTO watched_items(shop, item_id, alias, title, enabled, added_at, sort_order)"
                " VALUES (?, ?, ?, ?, 1, ?, 0)",
                (SHOP, ITEM, "已关注", "标题同名商品", "2026-11-26T00:00:00+08:00"),
            )
        with db.read_connection(self.db_path) as conn:
            watched = conn.execute("SELECT COUNT(*) FROM watched_items").fetchone()[0]
            supplements_count = conn.execute("SELECT COUNT(*) FROM supplement_orders").fetchone()[0]
        return self.db_path.read_bytes(), watched, supplements_count

    def test_lookup_contract_whitelists_fields_and_never_writes(self):
        before, watched_before, supplements_before = self.seed_database()
        adapter = FakeAdapter({
            "shop": SHOP,
            "order_id": ORDER,
            "buyer_nick": "隐私买家",
            "receiver": {"name": "张三", "mobile": "13800000000", "address": "杭州市秘密路1号"},
            "items": [
                {
                    "item_id": 300000000001,
                    "itemId": "ignored-alias",
                    "title": "  真实商品标题  ",
                    "sku": "颜色:红;尺码:L",
                    "paid_at": "2026-11-26T10:30:45+08:00",
                    "paidAt": "2099-01-01T00:00",
                    "amount": "¥199.50",
                    "units": "2",
                    "buyer_nick": "买家A",
                    "receiver_phone": "13900000000",
                    "created_at": "2020-01-01T00:00",
                    "raw": {"secret": "token-abc"},
                },
                {
                    # 真实商品 ID 缺失时保持 null，绝不按同名标题猜关注商品的 ID。
                    "title": "标题同名商品",
                    "sku": "",
                    "paid_at": None,
                    "created_at": "2026-11-26T09:00",
                    "amount": 0,
                    "units": 1,
                    "buyer": "隐私",
                },
                {
                    "item_id": OTHER_ITEM,
                    "title": "UTC 订单",
                    "paid_at": "2026-11-26T02:30:00Z",
                    "amount": 88,
                    "units": 3.0,
                },
            ],
        })
        with patch.object(supplements, "qianniu_orders", adapter):
            status, data = self.lookup({"shop": SHOP, "order_id": ORDER})

        self.assertEqual(status, 200)
        self.assertEqual(set(data), {"shop", "order_id", "items"})
        self.assertEqual((data["shop"], data["order_id"]), (SHOP, ORDER))
        self.assertEqual(adapter.calls, [((self.db_path, SHOP, ORDER), {})])
        self.assertEqual(len(data["items"]), 3)
        for item in data["items"]:
            self.assertEqual(
                set(item),
                {"item_id", "title", "sku", "paid_at", "amount", "units"},
            )

        first, second, third = data["items"]
        self.assertEqual(first, {
            "item_id": "300000000001",
            "title": "真实商品标题",
            "sku": "颜色:红;尺码:L",
            "paid_at": "2026-11-26T10:30",
            "amount": 199.5,
            "units": 2,
        })
        self.assertEqual(second, {
            "item_id": None,
            "title": "标题同名商品",
            "sku": None,
            "paid_at": None,
            "amount": 0,
            "units": 1,
        })
        self.assertEqual(third, {
            "item_id": OTHER_ITEM,
            "title": "UTC 订单",
            "sku": None,
            "paid_at": "2026-11-26T10:30",
            "amount": 88,
            "units": 3,
        })

        encoded = json.dumps(data, ensure_ascii=False)
        for secret in (
            "隐私买家", "张三", "13800000000", "杭州市秘密路", "买家A", "13900000000",
            "token-abc", "buyer_nick", "receiver", "receiver_phone", "created_at",
            "itemId", "paidAt", "raw",
        ):
            self.assertNotIn(secret, encoded)

        self.assertEqual(self.db_path.read_bytes(), before)
        with db.read_connection(self.db_path) as conn:
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM watched_items").fetchone()[0], watched_before)
            self.assertEqual(
                conn.execute("SELECT COUNT(*) FROM supplement_orders").fetchone()[0],
                supplements_before,
            )

    def test_lookup_does_not_touch_database_when_uninitialized(self):
        before = self.db_path.read_bytes()
        adapter = FakeAdapter({
            "shop": SHOP,
            "order_id": ORDER,
            "items": [{"item_id": ITEM, "title": "未关注商品", "sku": None,
                       "paid_at": "2026-11-26T10:30", "amount": 10, "units": 1}],
        })
        with patch.object(supplements, "qianniu_orders", adapter), \
                patch.object(supplements, "write_connection", side_effect=AssertionError("lookup 不得写库")), \
                patch.object(supplements, "add_order", side_effect=AssertionError("lookup 不得自动登记")):
            status, data = self.lookup({"shop": SHOP, "order_id": ORDER})
        self.assertEqual(status, 200)
        self.assertEqual(data["items"][0]["item_id"], ITEM)
        self.assertEqual(self.db_path.read_bytes(), before)
        with db.read_connection(self.db_path) as conn:
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM watched_items").fetchone()[0], 0)
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM supplement_orders").fetchone()[0], 0)

    def test_lookup_returns_optional_buyer_tag_without_persisting_or_leaking_buyer_id(self):
        before, watched_before, supplements_before = self.seed_database()
        tag = "a" * 64
        adapter = FakeAdapter({
            "shop": SHOP,
            "order_id": ORDER,
            "buyer_tag": tag,
            "buyer_encode_id": "ENC_PRIVATE_BUYER",
            "buyer": {"encodeId": "ENC_PRIVATE_BUYER", "nick": "隐私买家"},
            "items": [{
                "item_id": ITEM,
                "title": "商品",
                "sku": "S",
                "paid_at": "2026-11-26T10:30",
                "amount": 10,
                "units": 1,
            }],
        })
        with patch.object(supplements, "qianniu_orders", adapter):
            status, data = self.lookup({"shop": SHOP, "order_id": ORDER})
        self.assertEqual(status, 200)
        self.assertEqual(set(data), {"shop", "order_id", "items", "buyer_tag"})
        self.assertEqual(data["buyer_tag"], tag)
        encoded = json.dumps(data, ensure_ascii=False)
        for secret in ("ENC_PRIVATE_BUYER", "隐私买家", "buyer_encode_id"):
            self.assertNotIn(secret, encoded)
        self.assertEqual(self.db_path.read_bytes(), before)
        with db.read_connection(self.db_path) as conn:
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM watched_items").fetchone()[0], watched_before)
            self.assertEqual(
                conn.execute("SELECT COUNT(*) FROM supplement_orders").fetchone()[0],
                supplements_before,
            )

        # 登记接口忽略客户端多传的 buyer_tag，不落库也不改变 buyers/uv。
        record = supplements.add_order(self.db_path, {
            "shop": SHOP,
            "item_id": ITEM,
            "order_id": ORDER,
            "paid_at": "2026-11-26T10:30",
            "amount": 10,
            "units": 1,
            "buyers": 1,
            "uv": 1,
            "buyer_tag": tag,
        })
        self.assertNotIn("buyer_tag", record)
        with db.read_connection(self.db_path) as conn:
            records = supplements.list_orders(conn, SHOP)
        self.assertEqual(len(records), 1)
        self.assertNotIn("buyer_tag", records[0])
        self.assertEqual((records[0]["buyers"], records[0]["uv"]), (1, 1))

    def test_lookup_drops_unsafe_buyer_tag_and_preview_never_returns_it(self):
        for bad in (
            None, 123, "", "   ", "bad\ntag", "has space", "x" * 129,
            "RAW_TEST_ID_NOT_HASH", "a" * 63, "A" * 64, "g" * 64, " " + "a" * 64,
        ):
            with self.subTest(bad=bad):
                adapter = FakeAdapter({
                    "shop": SHOP,
                    "order_id": ORDER,
                    "items": [],
                    "buyer_tag": bad,
                })
                with patch.object(supplements, "qianniu_orders", adapter):
                    status, data = self.lookup({"shop": SHOP, "order_id": ORDER})
                self.assertEqual(status, 200)
                self.assertEqual(set(data), {"shop", "order_id", "items"})

        snapshot = page_snapshot()
        snapshot["order"]["buyer"] = {"encodeId": "ENC_PREVIEW_BUYER", "nick": "隐私买家"}
        snapshot["detail"]["mainOrder"]["buyer"] = {"encodeId": "ENC_PREVIEW_BUYER"}
        preview_adapter = FakePreviewAdapter({
            "shop": SHOP,
            "order_id": ORDER,
            "buyer_tag": "b" * 64,
            "items": [{
                "item_id": ITEM,
                "title": "测试商品标题",
                "sku": "测试规格A",
                "paid_at": "2026-12-17T09:42",
                "amount": 164.27,
                "units": 1,
            }],
        })
        with patch.object(supplements, "qianniu_orders", preview_adapter):
            status, data = self.post_preview({
                "shop": SHOP,
                "order_id": ORDER,
                "snapshot": snapshot,
            })
        self.assertEqual(status, 200)
        self.assertNotIn("buyer_tag", data)
        encoded = json.dumps(data, ensure_ascii=False)
        for secret in ("ENC_PREVIEW_BUYER", "隐私买家", "buyer"):
            self.assertNotIn(secret, encoded)

    def test_validation_rejects_bad_payload_without_calling_adapter(self):
        adapter = FakeAdapter({"shop": SHOP, "order_id": ORDER, "items": []})
        cases = [
            {},
            {"shop": SHOP},
            {"order_id": ORDER},
            {"shop": None, "order_id": ORDER},
            {"shop": 123, "order_id": ORDER},
            {"shop": SHOP, "order_id": None},
            {"shop": SHOP, "order_id": 123},
            {"shop": "  ", "order_id": ORDER},
            {"shop": SHOP, "order_id": "  "},
            {"shop": SHOP, "order_id": "bad\nid"},
            {"shop": "店" * 201, "order_id": ORDER},
            {"shop": SHOP, "order_id": "单" * 201},
        ]
        with patch.object(supplements, "qianniu_orders", adapter):
            for payload in cases:
                with self.subTest(payload=payload):
                    status, data = self.lookup(payload)
                    self.assertEqual(status, 400)
                    self.assertIn("error", data)
            status, data = self.post_raw(json.dumps([1, 2, 3]).encode("utf-8"))
            self.assertEqual(status, 400)
            self.assertIn("error", data)
            status, data = self.post_raw(b"{")
            self.assertEqual(status, 400)
            self.assertIn("error", data)
        self.assertEqual(adapter.calls, [])

    def test_strict_shop_and_order_matching_refuses_mismatched_result(self):
        mismatched = [
            {"shop": OTHER_SHOP, "order_id": ORDER, "items": [
                {"item_id": ITEM, "title": "不该泄露的订单"},
            ]},
            {"shop": SHOP + "2", "order_id": ORDER, "items": [
                {"item_id": ITEM, "title": "不该泄露的订单"},
            ]},
            {"shop": SHOP, "order_id": ORDER + "0", "items": [
                {"item_id": ITEM, "title": "不该泄露的订单"},
            ]},
            {"shop": OTHER_SHOP, "order_id": ORDER, "items": []},
        ]
        for result in mismatched:
            with self.subTest(result=result):
                adapter = FakeAdapter(result)
                with patch.object(supplements, "qianniu_orders", adapter):
                    status, data = self.lookup({"shop": SHOP, "order_id": ORDER})
                self.assertEqual(status, 409)
                self.assertEqual(data.get("code"), "shop_order_mismatch")
                self.assertIn("error", data)
                self.assertNotIn("不该泄露的订单", json.dumps(data, ensure_ascii=False))
                self.assertEqual(adapter.calls, [((self.db_path, SHOP, ORDER), {})])

        # 精确匹配才返回；兼容适配器返回的字符串/整数编号。
        adapter = FakeAdapter({
            "shop": SHOP,
            "order_id": ORDER,
            "items": [{"item_id": ITEM, "title": "正常订单", "sku": "S",
                       "paid_at": "2026-11-26T10:30", "amount": 1, "units": 1}],
        })
        with patch.object(supplements, "qianniu_orders", adapter):
            status, data = self.lookup({"shop": f" {SHOP} ", "order_id": f" {ORDER} "})
        self.assertEqual(status, 200)
        self.assertEqual((data["shop"], data["order_id"]), (SHOP, ORDER))
        self.assertEqual(data["items"][0]["title"], "正常订单")

    def test_paid_at_beijing_normalization_and_missing_values_stay_null(self):
        beijing_ms = int(datetime(2026, 11, 26, 10, 30, tzinfo=CN).timestamp() * 1000)
        beijing_s = beijing_ms // 1000
        raw_items = [
            {"item_id": "1", "paid_at": "2026-11-26T10:30"},
            {"item_id": "2", "paid_at": "2026-11-26 10:30"},
            {"item_id": "3", "paid_at": "2026-11-26T10:30:59"},
            {"item_id": "4", "paid_at": "2026-11-26T02:30:00Z"},
            {"item_id": "5", "paid_at": "2026-11-26T10:30:00+08:00"},
            {"item_id": "6", "paid_at": "2026-11-26T10:30:00+0800"},
            {"item_id": "7", "paid_at": beijing_ms},
            {"item_id": "8", "paid_at": str(beijing_ms)},
            {"item_id": "9", "paid_at": beijing_s},
            {"item_id": "10", "paid_at": None, "created_at": "2026-11-26T09:00"},
            {"item_id": "11", "created_at": "2026-11-26T09:00"},
            {"item_id": "12", "paid_at": ""},
            {"item_id": "13", "paid_at": "2026-02-30T10:30"},
            {"item_id": "14", "paid_at": "2026-11-26T24:00"},
            {"item_id": "15", "paid_at": "2026-11-26"},
            {"item_id": "16", "paid_at": 123},
            {"item_id": "17", "paid_at": True},
        ]
        adapter = FakeAdapter({"shop": SHOP, "order_id": ORDER, "items": raw_items})
        with patch.object(supplements, "qianniu_orders", adapter):
            status, data = self.lookup({"shop": SHOP, "order_id": ORDER})
        self.assertEqual(status, 200)
        paid = [item["paid_at"] for item in data["items"]]
        self.assertEqual(paid[:9], ["2026-11-26T10:30"] * 9)
        self.assertEqual(paid[9:], [None] * 8)

        for index, item in enumerate(data["items"], start=1):
            self.assertIsNone(item["sku"])
            self.assertIsNone(item["title"])
            self.assertIsNone(item["amount"])
            self.assertIsNone(item["units"])
            self.assertEqual(item["item_id"], str(index))

    def test_adapter_errors_are_safe_and_not_found_is_empty(self):
        # 适配器异常可能带 token/买家信息，响应只给固定错误。
        adapter = FakeAdapter(error=RuntimeError("secret token=abc buyer=张三"))
        with patch.object(supplements, "qianniu_orders", adapter):
            status, data = self.lookup({"shop": SHOP, "order_id": ORDER})
        self.assertEqual(status, 503)
        self.assertEqual(data.get("code"), "lookup_unavailable")
        encoded = json.dumps(data, ensure_ascii=False)
        self.assertNotIn("secret", encoded)
        self.assertNotIn("token", encoded)
        self.assertNotIn("张三", encoded)

        # 未找到：保持契约结构，items 为空。
        for result in (None, [], {"shop": SHOP, "order_id": ORDER, "items": []}):
            with self.subTest(result=result):
                adapter = FakeAdapter(result)
                with patch.object(supplements, "qianniu_orders", adapter):
                    status, data = self.lookup({"shop": SHOP, "order_id": ORDER})
                self.assertEqual(status, 200)
                self.assertEqual(data, {"shop": SHOP, "order_id": ORDER, "items": []})

        adapter = FakeAdapter(error=LookupError("not found"))
        with patch.object(supplements, "qianniu_orders", adapter):
            status, data = self.lookup({"shop": SHOP, "order_id": ORDER})
        self.assertEqual(status, 200)
        self.assertEqual(data, {"shop": SHOP, "order_id": ORDER, "items": []})

        # 适配器缺失或返回格式异常：安全报错，不暴露内部细节。
        for result in ({"items": "nope"}, {"items": [123]}):
            with self.subTest(result=result):
                adapter = FakeAdapter(result)
                with patch.object(supplements, "qianniu_orders", adapter):
                    status, data = self.lookup({"shop": SHOP, "order_id": ORDER})
                self.assertEqual(status, 503)
                self.assertEqual(data.get("code"), "lookup_unavailable")

        with patch.object(supplements, "qianniu_orders", None), \
                patch.object(supplements.importlib, "import_module", side_effect=ImportError("missing")):
            status, data = self.lookup({"shop": SHOP, "order_id": ORDER})
        self.assertEqual(status, 503)
        self.assertEqual(data.get("code"), "lookup_unavailable")

        with patch.object(supplements, "qianniu_orders", types.SimpleNamespace()):
            status, data = self.lookup({"shop": SHOP, "order_id": ORDER})
        self.assertEqual(status, 503)
        self.assertEqual(data.get("code"), "lookup_unavailable")

    def test_same_item_suborders_merge_and_deduct_buyer_visitor_once(self):
        adapter = FakeAdapter({
            "shop": SHOP,
            "order_id": ORDER,
            "items": [
                {"item_id": ITEM, "title": "商品A", "sku": "红/L",
                 "paid_at": "2026-11-26T10:30", "amount": 80.1, "units": 2},
                {"item_id": int(ITEM), "title": "商品A", "sku": "红/L",
                 "paid_at": "2026-11-26T10:30:59+08:00", "amount": "19.9", "units": "1"},
                {"item_id": OTHER_ITEM, "title": "商品B", "sku": "蓝/M",
                 "paid_at": "2026-11-26T10:30", "amount": 5, "units": 1},
                {"item_id": "300000000003", "title": "精度商品", "sku": "S",
                 "paid_at": "2026-11-26T10:30", "amount": 0.1, "units": 1},
                {"item_id": "300000000003", "title": "精度商品", "sku": "S",
                 "paid_at": "2026-11-26T10:30", "amount": 0.2, "units": 1},
                {"title": "无ID子单", "sku": None, "paid_at": None, "amount": 1, "units": 1},
                {"title": "无ID子单", "sku": None, "paid_at": None, "amount": 2, "units": 2},
            ],
        })
        with patch.object(supplements, "qianniu_orders", adapter):
            status, data = self.lookup({"shop": SHOP, "order_id": ORDER})

        self.assertEqual(status, 200)
        self.assertEqual(len(data["items"]), 5)
        self.assertEqual(data["items"][0], {
            "item_id": ITEM,
            "title": "商品A",
            "sku": "红/L",
            "paid_at": "2026-11-26T10:30",
            "amount": 100,
            "units": 3,
        })
        self.assertEqual(data["items"][1]["item_id"], OTHER_ITEM)
        self.assertEqual(data["items"][2], {
            "item_id": "300000000003",
            "title": "精度商品",
            "sku": "S",
            "paid_at": "2026-11-26T10:30",
            "amount": 0.3,
            "units": 2,
        })
        # 缺少真实商品 ID 的行保持独立，绝不按标题合并或猜测 ID。
        self.assertEqual([item["item_id"] for item in data["items"][3:]], [None, None])
        self.assertEqual([item["title"] for item in data["items"][3:]], ["无ID子单", "无ID子单"])

        merged = data["items"][0]
        supplements.add_order(self.db_path, {
            "shop": SHOP,
            "item_id": merged["item_id"],
            "order_id": ORDER,
            "paid_at": merged["paid_at"],
            "amount": merged["amount"],
            "units": merged["units"],
            "buyers": 1,
            "uv": 1,
        })
        with db.read_connection(self.db_path) as conn:
            records = supplements.list_orders(conn, SHOP)
        self.assertEqual(len(records), 1)
        self.assertEqual(
            (records[0]["amount"], records[0]["units"], records[0]["buyers"], records[0]["uv"]),
            (100, 3, 1, 1),
        )

    def test_missing_or_conflicting_suborder_fields_stay_empty_for_review(self):
        adapter = FakeAdapter({
            "shop": SHOP,
            "order_id": ORDER,
            "items": [
                {"item_id": ITEM, "title": "商品A", "sku": "红/L",
                 "paid_at": "2026-11-26T10:30", "amount": 10, "units": 1},
                {"item_id": ITEM, "title": "商品A", "sku": "蓝/M",
                 "paid_at": "2026-11-26T10:31", "amount": None, "units": 2},
                {"item_id": OTHER_ITEM, "title": "标题1", "sku": "S1",
                 "paid_at": "2026-11-26T10:30", "amount": 10, "units": 1},
                {"item_id": OTHER_ITEM, "title": "标题2", "sku": "S1",
                 "paid_at": "2026-11-26T10:30", "amount": 20, "units": 3},
                {"item_id": "300000000003", "title": None, "sku": None,
                 "paid_at": None, "amount": None, "units": None},
                {"item_id": "300000000003", "title": None, "sku": None,
                 "paid_at": None, "amount": None, "units": None},
            ],
        })
        with patch.object(supplements, "qianniu_orders", adapter):
            status, data = self.lookup({"shop": SHOP, "order_id": ORDER})

        self.assertEqual(status, 200)
        self.assertEqual(data["items"][0], {
            "item_id": ITEM,
            "title": "商品A",
            "sku": None,
            "paid_at": None,
            "amount": None,
            "units": 3,
            "sku_details": [
                {"sku": "红/L", "units": 1},
                {"sku": "蓝/M", "units": 2},
            ],
        })
        self.assertEqual(data["items"][1], {
            "item_id": OTHER_ITEM,
            "title": None,
            "sku": "S1",
            "paid_at": "2026-11-26T10:30",
            "amount": 30,
            "units": 4,
        })
        self.assertEqual(data["items"][2], {
            "item_id": "300000000003",
            "title": None,
            "sku": None,
            "paid_at": None,
            "amount": None,
            "units": None,
        })

    def test_adapter_error_types_map_to_400_409_503_without_leaking(self):
        adapter = FakeAdapter(error=ValueError("order_id 不是有效的订单号"))
        with patch.object(supplements, "qianniu_orders", adapter):
            status, data = self.lookup({"shop": SHOP, "order_id": ORDER})
        self.assertEqual(status, 400)
        self.assertIn("订单号", data["error"])

        adapter = FakeAdapter(error=ValueError("token=secret buyer=张三"))
        with patch.object(supplements, "qianniu_orders", adapter):
            status, data = self.lookup({"shop": SHOP, "order_id": ORDER})
        self.assertEqual(status, 400)
        encoded = json.dumps(data, ensure_ascii=False)
        for secret in ("secret", "token", "张三", "buyer"):
            self.assertNotIn(secret, encoded)

        class OrderIdentityError(ValueError):
            pass

        adapter = FakeAdapter(error=OrderIdentityError("请求店铺与账号不一致 token=secret"))
        adapter.OrderIdentityError = OrderIdentityError
        with patch.object(supplements, "qianniu_orders", adapter):
            status, data = self.lookup({"shop": SHOP, "order_id": ORDER})
        self.assertEqual(status, 409)
        self.assertEqual(data.get("code"), "shop_order_mismatch")
        self.assertIn("error", data)
        self.assertNotIn("token", json.dumps(data, ensure_ascii=False))
        self.assertNotIn("secret", json.dumps(data, ensure_ascii=False))

        adapter = FakeAdapter(error=RuntimeError("token=secret buyer=张三"))
        with patch.object(supplements, "qianniu_orders", adapter):
            status, data = self.lookup({"shop": SHOP, "order_id": ORDER})
        self.assertEqual(status, 503)
        self.assertEqual(data.get("code"), "lookup_unavailable")
        encoded = json.dumps(data, ensure_ascii=False)
        for secret in ("secret", "token", "张三"):
            self.assertNotIn(secret, encoded)

    def test_lookup_skips_registered_order_and_returns_full_local_records(self):
        first = supplements.add_order(self.db_path, supplement_record())
        second = supplements.add_order(self.db_path, supplement_record(
            item_id=OTHER_ITEM, amount=5, units=2,
        ))
        group = supplements.add_group(self.db_path, {
            "shop": SHOP, "item_id": "300000000003", "channel": "search",
            "buyers": 1, "uv": 1,
            "orders": [
                {"order_id": "GROUP-A", "paid_at": "2026-11-26T11:00",
                 "amount": 1, "units": 1},
                {"order_id": "GROUP-B", "paid_at": "2026-11-26T12:00",
                 "amount": 2, "units": 1},
            ],
        })

        adapter = FakeAdapter(error=AssertionError("查前命中不得访问千牛"))
        with patch.object(supplements, "qianniu_orders", adapter):
            status, data = self.lookup({"shop": SHOP, "order_id": ORDER})
        self.assertEqual(status, 200)
        self.assertEqual((data["shop"], data["order_id"]), (SHOP, ORDER))
        self.assertEqual(data["items"], [])
        self.assertIs(data["skipped_registered"], True)
        self.assertEqual(data["registered_items"], [first, second])
        self.assertEqual(adapter.calls, [])

        # 合并组成员也按原始订单号命中跳过，并返回该单完整的本地记录（含 group_id）。
        adapter = FakeAdapter(error=AssertionError("查前命中不得访问千牛"))
        with patch.object(supplements, "qianniu_orders", adapter):
            status, data = self.lookup({"shop": SHOP, "order_id": "GROUP-B"})
        self.assertEqual(status, 200)
        self.assertEqual(data["items"], [])
        self.assertIs(data["skipped_registered"], True)
        self.assertEqual(data["registered_items"], [
            row for row in group["items"] if row["order_id"] == "GROUP-B"
        ])
        self.assertIn("group_id", data["registered_items"][0])
        self.assertEqual(adapter.calls, [])

    def test_lookup_precheck_is_shop_isolated(self):
        supplements.add_order(self.db_path, supplement_record(shop=OTHER_SHOP))
        adapter = FakeAdapter({
            "shop": SHOP,
            "order_id": ORDER,
            "items": [{
                "item_id": ITEM, "title": "商品", "sku": "S",
                "paid_at": "2026-11-26T10:30", "amount": 10, "units": 1,
            }],
        })
        with patch.object(supplements, "qianniu_orders", adapter):
            status, data = self.lookup({"shop": SHOP, "order_id": ORDER})
        self.assertEqual(status, 200)
        self.assertEqual(data["items"][0]["item_id"], ITEM)
        self.assertNotIn("registered_items", data)
        self.assertNotIn("skipped_registered", data)
        self.assertEqual(len(adapter.calls), 1)

        adapter = FakeAdapter(error=AssertionError("查前命中不得访问千牛"))
        with patch.object(supplements, "qianniu_orders", adapter):
            status, data = self.lookup({"shop": OTHER_SHOP, "order_id": ORDER})
        self.assertEqual(status, 200)
        self.assertIs(data["skipped_registered"], True)
        self.assertEqual(data["registered_items"][0]["shop"], OTHER_SHOP)
        self.assertEqual(adapter.calls, [])

    def test_single_recheck_keeps_items_and_marks_registered(self):
        registered = supplements.add_order(self.db_path, supplement_record())
        adapter = FakeAdapter({
            "shop": SHOP,
            "order_id": ORDER,
            "items": [
                {"item_id": ITEM, "title": "商品A", "sku": "S",
                 "paid_at": "2026-11-26T10:30", "amount": 10, "units": 1},
                {"item_id": OTHER_ITEM, "title": "商品B", "sku": None,
                 "paid_at": "2026-11-26T10:30", "amount": 5, "units": 2},
            ],
        })
        with patch.object(supplements, "qianniu_orders", adapter):
            status, data = self.lookup({
                "shop": SHOP, "order_id": ORDER, "recheck_registered": True,
            })
        self.assertEqual(status, 200)
        self.assertEqual([item["item_id"] for item in data["items"]], [ITEM, OTHER_ITEM])
        self.assertEqual(data["registered_items"], [registered])
        self.assertNotIn("skipped_registered", data)
        self.assertEqual(len(adapter.calls), 1)

        # 显式 recheck 只在单查支持；非法值或批量传参直接 400。
        adapter = FakeAdapter({"shop": SHOP, "order_id": ORDER, "items": []})
        with patch.object(supplements, "qianniu_orders", adapter):
            for bad in (1, "true", None, [], {}):
                with self.subTest(recheck_registered=bad):
                    status, data = self.lookup({
                        "shop": SHOP, "order_id": ORDER, "recheck_registered": bad,
                    })
                    self.assertEqual(status, 400)
                    self.assertIn("error", data)
            self.assertEqual(adapter.calls, [])

            status, data = self.lookup({
                "shop": SHOP, "order_ids": [ORDER], "recheck_registered": True,
            })
        self.assertEqual(status, 400)
        self.assertIn("error", data)
        self.assertEqual(adapter.calls, [])

    def test_batch_all_registered_skips_adapter_resolution(self):
        first = supplements.add_order(self.db_path, supplement_record(order_id=ORDER))
        second = supplements.add_order(self.db_path, supplement_record(order_id=ORDER_2))
        with patch.object(
            supplements, "_batch_lookup_adapter",
            side_effect=AssertionError("批次全部命中不得解析或调用适配器"),
        ):
            status, data = self.lookup({
                "shop": SHOP, "order_ids": [ORDER, ORDER_2],
            })
        self.assertEqual(status, 200)
        self.assertEqual(data["shop"], SHOP)
        self.assertIs(data["halted"], False)
        self.assertEqual([entry["order_id"] for entry in data["results"]], [ORDER, ORDER_2])
        for entry, record in zip(data["results"], (first, second)):
            self.assertEqual(entry["items"], [])
            self.assertIs(entry["skipped_registered"], True)
            self.assertEqual(entry["registered_items"], [record])

    def test_batch_mixed_skips_registered_and_filters_adapter_input_in_order(self):
        registered = supplements.add_order(
            self.db_path, supplement_record(order_id=ORDER_2),
        )
        adapter = FakeBatchAdapter({
            ORDER: {
                "shop": SHOP, "order_id": ORDER,
                "items": [{"item_id": ITEM, "title": "商品A", "sku": "S",
                           "paid_at": "2026-11-26T10:30", "amount": 10, "units": 1}],
            },
            ORDER_3: {
                "shop": SHOP, "order_id": ORDER_3,
                "items": [{"item_id": OTHER_ITEM, "title": "商品B", "sku": None,
                           "paid_at": "2026-11-26T10:30", "amount": 5, "units": 2}],
            },
        })
        with patch.object(supplements, "qianniu_orders", adapter):
            status, data = self.lookup({
                "shop": SHOP,
                "order_ids": [
                    f" {ORDER} ", ORDER_2, ORDER, ORDER_3, f" {ORDER_2} ",
                ],
            })
        self.assertEqual(status, 200)
        self.assertEqual(adapter.calls, [(self.db_path, SHOP, [ORDER, ORDER_3])])
        self.assertEqual(
            [entry["order_id"] for entry in data["results"]],
            [ORDER, ORDER_2, ORDER_3],
        )
        self.assertEqual(data["results"][0]["items"][0]["item_id"], ITEM)
        self.assertNotIn("registered_items", data["results"][0])
        self.assertIs(data["results"][1]["skipped_registered"], True)
        self.assertEqual(data["results"][1]["registered_items"], [registered])
        self.assertEqual(data["results"][2]["items"][0]["item_id"], OTHER_ITEM)

    def test_single_lookup_marks_registration_added_during_lookup(self):
        holder = {}

        class RegisteringAdapter:
            def __init__(self):
                self.calls = []

            def lookup_order(self, db_path, shop, order_id):
                self.calls.append((db_path, shop, order_id))
                # 查询期间另一请求登记同单商品：写库必须能成功（查单不持锁）。
                holder["record"] = supplements.add_order(
                    db_path, supplement_record(),
                )
                return {
                    "shop": shop,
                    "order_id": order_id,
                    "items": [{
                        "item_id": ITEM, "title": "商品", "sku": "S",
                        "paid_at": "2026-11-26T10:30", "amount": 10, "units": 1,
                    }],
                }

        adapter = RegisteringAdapter()
        with patch.object(supplements, "qianniu_orders", adapter):
            status, data = self.lookup({"shop": SHOP, "order_id": ORDER})
        self.assertEqual(status, 200)
        self.assertEqual(len(adapter.calls), 1)
        self.assertEqual(data["items"][0]["item_id"], ITEM)
        self.assertEqual(data["registered_items"], [holder["record"]])
        self.assertNotIn("skipped_registered", data)

    def test_batch_lookup_marks_registration_added_during_lookup(self):
        holder = {}

        class RegisteringBatchAdapter:
            def __init__(self):
                self.calls = []

            def lookup_orders(self, db_path, shop, order_ids):
                self.calls.append((db_path, shop, list(order_ids)))
                holder["record"] = supplements.add_order(
                    db_path, supplement_record(order_id=ORDER),
                )
                return {
                    ORDER: {
                        "shop": shop, "order_id": ORDER,
                        "items": [{"item_id": ITEM, "title": "商品", "sku": "S",
                                   "paid_at": "2026-11-26T10:30", "amount": 10, "units": 1}],
                    },
                }, False

        adapter = RegisteringBatchAdapter()
        with patch.object(supplements, "qianniu_orders", adapter):
            status, data = self.lookup({
                "shop": SHOP, "order_ids": [ORDER, ORDER_2],
            })
        self.assertEqual(status, 200)
        self.assertEqual(adapter.calls, [(self.db_path, SHOP, [ORDER, ORDER_2])])
        self.assertEqual(data["results"][0]["items"][0]["item_id"], ITEM)
        self.assertEqual(data["results"][0]["registered_items"], [holder["record"]])
        self.assertEqual(data["results"][1], {
            "shop": SHOP, "order_id": ORDER_2, "items": [],
        })

    def test_preview_keeps_items_and_marks_registered_items_after_parsing(self):
        registered = supplements.add_order(self.db_path, supplement_record())
        adapter = FakePreviewAdapter({
            "shop": SHOP,
            "order_id": ORDER,
            "items": [{
                "item_id": ITEM, "title": "测试商品标题", "sku": "测试规格A",
                "paid_at": "2026-12-17T09:42", "amount": 164.27, "units": 1,
            }],
        })
        snapshot = page_snapshot()
        with patch.object(supplements, "qianniu_orders", adapter):
            status, data = self.post_preview({
                "shop": SHOP, "order_id": ORDER, "snapshot": snapshot,
            })
        self.assertEqual(status, 200)
        self.assertEqual(data["items"][0]["item_id"], ITEM)
        self.assertEqual(data["registered_items"], [registered])
        self.assertNotIn("skipped_registered", data)
        self.assertEqual(len(adapter.calls), 1)

        holder = {}
        db_path = self.db_path

        class RegisteringPreviewAdapter(FakePreviewAdapter):
            def preview_snapshot(self, shop, order_id, snapshot):
                self.calls.append((shop, order_id, snapshot))
                holder["record"] = supplements.add_order(
                    db_path, supplement_record(order_id=ORDER_3),
                )
                return {
                    "shop": shop,
                    "order_id": order_id,
                    "items": [{
                        "item_id": OTHER_ITEM, "title": "测试商品标题", "sku": "测试规格A",
                        "paid_at": "2026-12-17T09:42", "amount": 164.27, "units": 1,
                    }],
                }

        registering = RegisteringPreviewAdapter()
        with patch.object(supplements, "qianniu_orders", registering):
            status, data = self.post_preview({
                "shop": SHOP, "order_id": ORDER_3, "snapshot": snapshot,
            })
        self.assertEqual(status, 200)
        self.assertEqual(data["items"][0]["item_id"], OTHER_ITEM)
        self.assertEqual(data["registered_items"], [holder["record"]])

    def test_lookup_db_check_errors_are_not_silently_ignored(self):
        adapter = FakeAdapter({"shop": SHOP, "order_id": ORDER, "items": []})
        with patch.object(
            supplements, "read_connection",
            side_effect=sqlite3.OperationalError("disk I/O error"),
        ), patch.object(supplements, "qianniu_orders", adapter):
            status, data = self.lookup({"shop": SHOP, "order_id": ORDER})
        self.assertEqual(status, 503)
        self.assertEqual(data.get("code"), "lookup_unavailable")
        self.assertEqual(adapter.calls, [])

        # 查后重读失败同样必须报错，不得把上游结果静默当成无重复返回。
        real_read = supplements.read_connection
        calls = {"count": 0}

        @contextlib.contextmanager
        def flaky_read(path, **kwargs):
            calls["count"] += 1
            if calls["count"] >= 2:
                raise sqlite3.OperationalError("disk I/O error")
            with real_read(path, **kwargs) as conn:
                yield conn

        adapter = FakeAdapter({
            "shop": SHOP,
            "order_id": ORDER,
            "items": [{"item_id": ITEM, "title": "商品", "sku": "S",
                       "paid_at": "2026-11-26T10:30", "amount": 10, "units": 1}],
        })
        with patch.object(supplements, "read_connection", side_effect=flaky_read), \
                patch.object(supplements, "qianniu_orders", adapter):
            status, data = self.lookup({"shop": SHOP, "order_id": ORDER})
        self.assertEqual(status, 503)
        self.assertEqual(data.get("code"), "lookup_unavailable")
        self.assertEqual(len(adapter.calls), 1)

        preview_adapter = FakePreviewAdapter({
            "shop": SHOP,
            "order_id": ORDER,
            "items": [{"item_id": ITEM, "title": "商品", "sku": "S",
                       "paid_at": "2026-12-17T09:42", "amount": 10, "units": 1}],
        })
        with patch.object(
            supplements, "read_connection",
            side_effect=sqlite3.OperationalError("disk I/O error"),
        ), patch.object(supplements, "qianniu_orders", preview_adapter):
            status, data = self.post_preview({
                "shop": SHOP, "order_id": ORDER, "snapshot": page_snapshot(),
            })
        self.assertEqual(status, 503)
        self.assertEqual(data.get("code"), "lookup_unavailable")
        self.assertEqual(len(preview_adapter.calls), 1)

    def test_lookup_without_auth_requires_loopback_and_local_host(self):
        body = json.dumps({"shop": SHOP, "order_id": ORDER}).encode("utf-8")
        adapter = FakeAdapter({"shop": SHOP, "order_id": ORDER, "items": []})
        with patch.object(supplements, "qianniu_orders", adapter):
            for host in (
                None,
                "",
                "evil.example:4320",
                "192.168.1.10:4320",
                "localhost.evil.example",
                "localhost:4320@evil.example",
            ):
                with self.subTest(host=host):
                    status, data = self.post_raw_with_host(body, host)
                    self.assertEqual(status, 403)
                    self.assertEqual(data.get("code"), "lookup_local_only")
                    self.assertIn("error", data)
            self.assertEqual(adapter.calls, [])

            for header in ("X-Forwarded-For", "X-Real-IP", "Forwarded"):
                with self.subTest(header=header):
                    status, data = self.post_raw_with_host(
                        body, f"localhost:{self.port}", {header: "203.0.113.9"},
                    )
                    self.assertEqual(status, 403)
                    self.assertEqual(data.get("code"), "lookup_local_only")
            self.assertEqual(adapter.calls, [])

            for host in (
                f"localhost:{self.port}",
                f"127.0.0.1:{self.port}",
                f"[::1]:{self.port}",
                f"LOCALHOST.:{self.port}",
            ):
                with self.subTest(host=host):
                    status, data = self.post_raw_with_host(body, host)
                    self.assertEqual(status, 200)
                    self.assertEqual(data, {"shop": SHOP, "order_id": ORDER, "items": []})
            self.assertEqual(len(adapter.calls), 4)

        self.assertTrue(server._local_lookup_allowed(("127.0.0.1", 1), "localhost:4320", ""))
        self.assertTrue(server._local_lookup_allowed(("::1", 1, 0, 0), "[::1]:4320", ""))
        self.assertTrue(server._local_lookup_allowed(("::ffff:127.0.0.1", 1), "127.0.0.1:4320", ""))
        self.assertFalse(server._local_lookup_allowed(("203.0.113.9", 1), "localhost:4320", ""))
        self.assertFalse(server._local_lookup_allowed(("127.0.0.1", 1), "evil.example:4320", ""))
        self.assertFalse(server._local_lookup_allowed(("127.0.0.1", 1), None, ""))
        self.assertFalse(server._local_lookup_allowed(
            ("127.0.0.1", 1), "localhost:4320", "", proxied=True,
        ))
        self.assertTrue(server._local_lookup_allowed(("203.0.113.9", 1), "evil.example:4320", "secret"))

    def test_preview_snapshot_uses_page_parser_whitelist_and_never_touches_disk_or_network(self):
        snapshot = page_snapshot()
        snapshot["order"]["buyer"] = {"nick": "隐私买家", "phone": "13800000000"}
        snapshot["detail"]["mainOrder"]["buyer"] = {"nick": "隐私买家", "address": "秘密地址"}
        snapshot["receiver"] = {"name": "张三", "mobile": "13900000000"}
        before = self.db_path.read_bytes()
        with patch.object(qianniu_orders, "_open_session", side_effect=AssertionError("network")), \
                patch.object(qianniu_orders, "_read_page_import", side_effect=AssertionError("disk")), \
                patch.object(qianniu_orders, "lookup_order", side_effect=AssertionError("lookup_order")), \
                patch.object(supplements, "write_connection", side_effect=AssertionError("write")):
            status, data = self.post_preview({
                "shop": SHOP,
                "order_id": ORDER,
                "snapshot": snapshot,
            })
        self.assertEqual(status, 200)
        self.assertEqual(data, {
            "shop": SHOP,
            "order_id": ORDER,
            "items": [{
                "item_id": ITEM,
                "title": "测试商品标题",
                "sku": "测试规格A",
                "paid_at": "2026-12-17T09:42",
                "amount": 164.27,
                "units": 1,
            }],
        })
        encoded = json.dumps(data, ensure_ascii=False)
        for secret in (
            "隐私买家", "13800000000", "张三", "13900000000", "秘密地址",
            "buyer", "receiver",
        ):
            self.assertNotIn(secret, encoded)
        self.assertEqual(self.db_path.read_bytes(), before)

    def test_preview_merges_same_item_suborders_and_keeps_conflicts_empty(self):
        snapshot = page_snapshot()

        def list_sub(sid, quantity):
            return {
                "idStr": sid,
                "quantity": quantity,
                "priceInfo": {"realTotal": "80"},
                "itemInfo": {
                    "itemId": ITEM,
                    "title": "测试商品标题",
                    "skuText": [{"visible": "SOLID", "name": "商品规格", "value": "测试规格A"}],
                },
            }

        def detail_sub(sid, quantity):
            return {
                "idStr": sid,
                "quantity": quantity,
                "priceInfo": "80<br>",
                "itemInfo": {
                    "itemId": ITEM,
                    "title": "测试商品标题",
                    "skuText": [{
                        "type": "line",
                        "content": [{
                            "type": "namevalue",
                            "value": {"name": "商品规格：", "value": "测试规格A"},
                        }],
                    }],
                },
            }

        snapshot["order"]["subOrders"] = [list_sub("sub-A", "2"), list_sub("sub-B", "1")]
        snapshot["detail"]["mainOrder"]["subOrders"] = [
            detail_sub("sub-A", "2"), detail_sub("sub-B", "1"),
        ]
        status, data = self.post_preview({
            "shop": SHOP,
            "order_id": ORDER,
            "snapshot": snapshot,
        })
        self.assertEqual(status, 200)
        self.assertEqual(len(data["items"]), 1)
        self.assertEqual(data["items"][0], {
            "item_id": ITEM,
            "title": "测试商品标题",
            "sku": "测试规格A",
            "paid_at": "2026-12-17T09:42",
            "amount": 164.27,
            "units": 3,
        })

    def test_preview_real_same_item_suborders_merge_parent_fee_once(self):
        snapshot = real_same_item_snapshot()
        status, data = self.post_preview({
            "shop": SHOP,
            "order_id": REAL_ORDER,
            "snapshot": snapshot,
        })
        self.assertEqual(status, 200)
        self.assertEqual(data, {
            "shop": SHOP,
            "order_id": REAL_ORDER,
            "items": [{
                "item_id": REAL_ITEM,
                "title": "实测同款商品",
                "sku": "白色",
                "paid_at": "2026-12-17T09:42",
                "amount": 328.54,
                "units": 2,
            }],
        })
        item = data["items"][0]
        supplements.add_order(self.db_path, {
            "shop": SHOP,
            "item_id": item["item_id"],
            "order_id": REAL_ORDER,
            "paid_at": item["paid_at"],
            "amount": item["amount"],
            "units": item["units"],
            "buyers": 1,
            "uv": 1,
        })
        with db.read_connection(self.db_path) as conn:
            records = supplements.list_orders(conn, SHOP)
        self.assertEqual(len(records), 1)
        self.assertEqual((records[0]["buyers"], records[0]["uv"]), (1, 1))

        conflict = copy.deepcopy(snapshot)
        conflict["detail"]["mainOrder"]["payInfo"] = {"actualFee": "300.00"}
        status, data = self.post_preview({
            "shop": SHOP,
            "order_id": REAL_ORDER,
            "snapshot": conflict,
        })
        self.assertEqual(status, 200)
        self.assertEqual(len(data["items"]), 1)
        self.assertIsNone(data["items"][0]["amount"])
        self.assertEqual(data["items"][0]["units"], 2)

        different = copy.deepcopy(snapshot)
        different["order"]["subOrders"][1]["itemInfo"]["itemId"] = OTHER_ITEM
        different["detail"]["mainOrder"]["subOrders"][0]["itemInfo"]["itemId"] = OTHER_ITEM
        status, data = self.post_preview({
            "shop": SHOP,
            "order_id": REAL_ORDER,
            "snapshot": different,
        })
        self.assertEqual(status, 200)
        self.assertEqual(
            [item["item_id"] for item in data["items"]],
            [REAL_ITEM, OTHER_ITEM],
        )
        self.assertEqual([item["amount"] for item in data["items"]], [None, None])

    def test_preview_real_same_item_unaccounted_suborders_keep_parent_fee_blank(self):
        snapshot = real_same_item_snapshot()
        extra = copy.deepcopy(snapshot["detail"]["mainOrder"]["subOrders"][0])
        extra.pop("idStr", None)
        extra["itemInfo"]["itemId"] = OTHER_ITEM
        snapshot["detail"]["mainOrder"]["subOrders"].append(extra)
        status, data = self.post_preview({
            "shop": SHOP,
            "order_id": REAL_ORDER,
            "snapshot": snapshot,
        })
        self.assertEqual(status, 200)
        self.assertEqual(
            [(item["item_id"], item["amount"], item["units"]) for item in data["items"]],
            [(REAL_ITEM, None, 2)],
        )

        snapshot = real_same_item_snapshot()
        snapshot["order"]["subOrders"][1].pop("idStr", None)
        extra = copy.deepcopy(snapshot["detail"]["mainOrder"]["subOrders"][0])
        extra["idStr"] = "5127467979613004204"
        extra["itemInfo"]["itemId"] = OTHER_ITEM
        snapshot["detail"]["mainOrder"]["subOrders"].append(extra)
        status, data = self.post_preview({
            "shop": SHOP,
            "order_id": REAL_ORDER,
            "snapshot": snapshot,
        })
        self.assertEqual(status, 200)
        self.assertEqual(
            [(item["item_id"], item["amount"], item["units"]) for item in data["items"]],
            [(REAL_ITEM, None, 2)],
        )

    def test_lookup_real_same_item_suborders_merge_parent_fee_once(self):
        snapshot = real_same_item_snapshot()

        class Session:
            def post(self, url, data=None, headers=None, timeout=None):
                return types.SimpleNamespace(
                    status_code=200,
                    headers={},
                    text="",
                    url=url,
                    json=lambda: {"mainOrders": [snapshot["order"]]},
                )

            def get(self, url, params=None, headers=None, timeout=None, allow_redirects=True):
                return types.SimpleNamespace(
                    status_code=200,
                    headers={},
                    text="",
                    url=url,
                    json=lambda: snapshot["detail"],
                )

        with patch.object(qianniu_orders, "_open_session", return_value=Session()):
            status, data = self.lookup({"shop": SHOP, "order_id": REAL_ORDER})
        self.assertEqual(status, 200)
        self.assertEqual(data, {
            "shop": SHOP,
            "order_id": REAL_ORDER,
            "items": [{
                "item_id": REAL_ITEM,
                "title": "实测同款商品",
                "sku": "白色",
                "paid_at": "2026-12-17T09:42",
                "amount": 328.54,
                "units": 2,
            }],
        })

    def test_preview_adapter_error_mapping_and_supplement_aggregation(self):
        adapter = FakePreviewAdapter({
            "shop": SHOP,
            "order_id": ORDER,
            "items": [
                {"item_id": ITEM, "title": "商品A", "sku": "红/L",
                 "paid_at": "2026-12-17T09:42", "amount": 80.1, "units": 2,
                 "buyer": "PRIVATE_BUYER"},
                {"item_id": int(ITEM), "title": "商品A", "sku": "蓝/M",
                 "paid_at": "2026-12-17T09:42:59+08:00", "amount": "19.9", "units": "1",
                 "receiver": "PRIVATE_ADDRESS"},
            ],
        })
        payload = {"shop": SHOP, "order_id": ORDER, "snapshot": page_snapshot()}
        with patch.object(supplements, "qianniu_orders", adapter):
            status, data = self.post_preview(payload)
        self.assertEqual(status, 200)
        self.assertEqual(adapter.calls, [(SHOP, ORDER, payload["snapshot"])])
        self.assertEqual(data["items"], [{
            "item_id": ITEM,
            "title": "商品A",
            "sku": None,
            "paid_at": "2026-12-17T09:42",
            "amount": 100,
            "units": 3,
            "sku_details": [
                {"sku": "红/L", "units": 2},
                {"sku": "蓝/M", "units": 1},
            ],
        }])
        self.assertNotIn("PRIVATE", json.dumps(data, ensure_ascii=False))

        class OrderIdentityError(ValueError):
            pass

        cases = [
            (OrderIdentityError("请求店铺与账号不一致 token=secret"), 409, "shop_order_mismatch"),
            (ValueError("order_id 不是有效的订单号"), 400, None),
            (ValueError("token=secret buyer=张三"), 400, None),
            (RuntimeError("token=secret buyer=张三"), 503, "lookup_unavailable"),
        ]
        for error, expected_status, expected_code in cases:
            with self.subTest(error=type(error).__name__):
                adapter = FakePreviewAdapter(error=error)
                adapter.OrderIdentityError = OrderIdentityError
                with patch.object(supplements, "qianniu_orders", adapter):
                    status, data = self.post_preview(payload)
                self.assertEqual(status, expected_status)
                if expected_code:
                    self.assertEqual(data.get("code"), expected_code)
                encoded = json.dumps(data, ensure_ascii=False)
                for secret in ("token", "secret", "张三", "buyer"):
                    self.assertNotIn(secret, encoded)

        # 预览只走 preview_snapshot，绝不回退到可能联网/落盘的 lookup_order。
        lookup_only = FakeAdapter({"shop": SHOP, "order_id": ORDER, "items": []})
        with patch.object(supplements, "qianniu_orders", lookup_only):
            status, data = self.post_preview(payload)
        self.assertEqual(status, 503)
        self.assertEqual(data.get("code"), "lookup_unavailable")
        self.assertEqual(lookup_only.calls, [])

    def test_preview_rejects_bad_payload_and_snapshot_identity_conflicts(self):
        adapter = FakePreviewAdapter({"shop": SHOP, "order_id": ORDER, "items": []})
        with patch.object(supplements, "qianniu_orders", adapter):
            for payload in (
                {},
                {"shop": SHOP, "order_id": ORDER},
                {"shop": SHOP, "order_id": ORDER, "snapshot": None},
                {"shop": SHOP, "order_id": ORDER, "snapshot": []},
                {"shop": SHOP, "order_id": ORDER, "snapshot": "path.json"},
                {"shop": "", "order_id": ORDER, "snapshot": page_snapshot()},
                {"shop": SHOP, "order_id": "", "snapshot": page_snapshot()},
            ):
                with self.subTest(payload=payload):
                    status, data = self.post_preview(payload)
                    self.assertEqual(status, 400)
                    self.assertIn("error", data)
            self.assertEqual(adapter.calls, [])

        cases = []
        snapshot = page_snapshot()
        snapshot.pop("schema")
        cases.append((snapshot, 503, "lookup_unavailable"))
        snapshot = page_snapshot()
        snapshot["schema"] = "unknown.v1"
        cases.append((snapshot, 503, "lookup_unavailable"))
        snapshot = page_snapshot(shop=OTHER_SHOP)
        cases.append((snapshot, 409, "shop_order_mismatch"))
        snapshot = page_snapshot(order_id=ORDER + "-OLD")
        cases.append((snapshot, 409, "shop_order_mismatch"))
        snapshot = page_snapshot()
        snapshot["detail"]["mainOrder"]["seller"]["nick"] = OTHER_SHOP
        cases.append((snapshot, 409, "shop_order_mismatch"))
        snapshot = page_snapshot()
        snapshot["detail"]["mainOrder"]["orderInfo"]["lines"][0]["content"][0]["value"]["value"] = ORDER + "-OLD"
        cases.append((snapshot, 409, "shop_order_mismatch"))
        snapshot = page_snapshot()
        snapshot["detail"]["mainOrder"].pop("seller")
        cases.append((snapshot, 503, "lookup_unavailable"))
        for snapshot, expected_status, expected_code in cases:
            with self.subTest(status=expected_status, schema=snapshot.get("schema")):
                status, data = self.post_preview({
                    "shop": SHOP,
                    "order_id": ORDER,
                    "snapshot": snapshot,
                })
                self.assertEqual(status, expected_status)
                self.assertEqual(data.get("code"), expected_code)

    def test_preview_body_limit_is_one_megabyte(self):
        raw = json.dumps({
            "shop": SHOP,
            "order_id": ORDER,
            "snapshot": page_snapshot(),
        }, ensure_ascii=False).encode("utf-8")
        exact = b" " * (1024 * 1024 - len(raw)) + raw
        self.assertEqual(len(exact), 1024 * 1024)
        status, data = self.post_preview_raw(exact)
        self.assertEqual(status, 200)
        self.assertEqual(data["items"][0]["item_id"], ITEM)

        status, data = self.post_preview_raw(b" " * (1024 * 1024 + 1))
        self.assertEqual(status, 413)
        self.assertEqual(data.get("code"), "payload_too_large")

    def test_preview_and_bookmarklet_require_loopback_and_local_host_without_auth(self):
        adapter = FakePreviewAdapter({"shop": SHOP, "order_id": ORDER, "items": []})
        preview_body = json.dumps({
            "shop": SHOP,
            "order_id": ORDER,
            "snapshot": page_snapshot(),
        }, ensure_ascii=False).encode("utf-8")
        with patch.object(supplements, "qianniu_orders", adapter):
            for host in (None, "", "evil.example:4320", "192.168.1.10:4320"):
                with self.subTest(route="preview", host=host):
                    status, data = self.post_raw_with_host(
                        preview_body, host, path="/api/supplements/preview",
                    )
                    self.assertEqual(status, 403)
                    self.assertEqual(data.get("code"), "lookup_local_only")
            for header in ("X-Forwarded-For", "X-Real-IP", "Forwarded"):
                with self.subTest(route="preview", header=header):
                    status, data = self.post_raw_with_host(
                        preview_body,
                        f"localhost:{self.port}",
                        {header: "203.0.113.9"},
                        path="/api/supplements/preview",
                    )
                    self.assertEqual(status, 403)
                    self.assertEqual(data.get("code"), "lookup_local_only")
            self.assertEqual(adapter.calls, [])
            status, data = self.post_raw_with_host(
                preview_body, f"localhost:{self.port}", path="/api/supplements/preview",
            )
            self.assertEqual(status, 200)
            self.assertEqual(len(adapter.calls), 1)

        for host in (None, "", "evil.example:4320"):
            with self.subTest(route="bookmarklet", host=host):
                status, data = self.get_with_host("/api/supplements/bookmarklet", host)
                self.assertEqual(status, 403)
                self.assertEqual(data.get("code"), "lookup_local_only")
        for header in ("X-Forwarded-For", "X-Real-IP", "Forwarded"):
            with self.subTest(route="bookmarklet", header=header):
                status, data = self.get_with_host(
                    "/api/supplements/bookmarklet",
                    f"localhost:{self.port}",
                    {header: "203.0.113.9"},
                )
                self.assertEqual(status, 403)
                self.assertEqual(data.get("code"), "lookup_local_only")
        status, data = self.get_with_host(
            "/api/supplements/bookmarklet", f"localhost:{self.port}",
        )
        self.assertEqual(status, 200)
        self.assertEqual(set(data), {"bookmarklet"})
        self.assertEqual(data["bookmarklet"], qianniu_page_import.build_bookmarklet())
        self.assertTrue(data["bookmarklet"].startswith("javascript:"))
        for endpoint in (
            "trade/itemlist/asyncSold.htm",
            "detail/orderDetailQianNiu.htm",
            "trade/detail/tradeSnap.htm",
        ):
            self.assertIn(endpoint, data["bookmarklet"])
        self.assertNotIn("document.cookie", data["bookmarklet"])
        with patch.object(supplements, "bookmarklet", side_effect=RuntimeError("token=secret")):
            status, data = self.get_with_host(
                "/api/supplements/bookmarklet", f"localhost:{self.port}",
            )
        self.assertEqual(status, 503)
        self.assertEqual(data.get("code"), "lookup_unavailable")
        encoded = json.dumps(data, ensure_ascii=False)
        self.assertNotIn("token", encoded)
        self.assertNotIn("secret", encoded)

    def test_lookup_with_password_still_requires_basic_auth(self):
        srv = server.ThreadingHTTPServer(
            ("127.0.0.1", 0), server.make_handler(self.db_path, password="test-pass"),
        )
        self.addCleanup(srv.server_close)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.addCleanup(srv.shutdown)
        conn = http.client.HTTPConnection(*srv.server_address, timeout=5)
        self.addCleanup(conn.close)
        body = json.dumps({"shop": SHOP, "order_id": ORDER}).encode("utf-8")
        adapter = FakeAdapter({"shop": SHOP, "order_id": ORDER, "items": []})
        with patch.object(supplements, "qianniu_orders", adapter):
            conn.request("POST", "/api/supplements/lookup", body, {"Content-Type": "application/json"})
            response = conn.getresponse()
            response.read()
            self.assertEqual(response.status, 401)
            self.assertEqual(adapter.calls, [])

            auth = base64.b64encode(b"user:test-pass").decode("ascii")
            conn.request(
                "POST",
                "/api/supplements/lookup",
                body,
                {"Content-Type": "application/json", "Authorization": f"Basic {auth}"},
            )
            response = conn.getresponse()
            data = json.loads(response.read())
            self.assertEqual(response.status, 200)
            self.assertEqual(data["items"], [])

            conn.request("GET", "/api/supplements/bookmarklet")
            response = conn.getresponse()
            response.read()
            self.assertEqual(response.status, 401)
            conn.request(
                "GET",
                "/api/supplements/bookmarklet",
                headers={"Authorization": f"Basic {auth}"},
            )
            response = conn.getresponse()
            data = json.loads(response.read())
            self.assertEqual(response.status, 200)
            self.assertIn("javascript:", data["bookmarklet"])

            preview_adapter = FakePreviewAdapter({"shop": SHOP, "order_id": ORDER, "items": []})
            preview_body = json.dumps({
                "shop": SHOP,
                "order_id": ORDER,
                "snapshot": page_snapshot(),
            }, ensure_ascii=False).encode("utf-8")
            with patch.object(supplements, "qianniu_orders", preview_adapter):
                conn.request(
                    "POST", "/api/supplements/preview", preview_body,
                    {"Content-Type": "application/json"},
                )
                response = conn.getresponse()
                response.read()
                self.assertEqual(response.status, 401)
                self.assertEqual(preview_adapter.calls, [])
                conn.request(
                    "POST",
                    "/api/supplements/preview",
                    preview_body,
                    {"Content-Type": "application/json", "Authorization": f"Basic {auth}"},
                )
                response = conn.getresponse()
                data = json.loads(response.read())
                self.assertEqual(response.status, 200)
                self.assertEqual(data["items"], [])


class LookupUnitTests(unittest.TestCase):
    def test_legacy_database_without_supplement_table_reads_as_unregistered(self):
        with TemporaryDirectory() as tmp:
            legacy_path = Path(tmp) / "legacy.sqlite3"
            conn = sqlite3.connect(legacy_path)
            conn.execute("CREATE TABLE unrelated (id INTEGER)")
            conn.commit()
            conn.close()
            before = legacy_path.read_bytes()

            adapter = FakeAdapter({
                "shop": SHOP,
                "order_id": ORDER,
                "items": [{"item_id": ITEM, "title": "商品", "sku": "S",
                           "paid_at": "2026-11-26T10:30", "amount": 10, "units": 1}],
            })
            with patch.object(supplements, "qianniu_orders", adapter):
                single = supplements.lookup_order(
                    legacy_path, {"shop": SHOP, "order_id": ORDER},
                )
            self.assertEqual(single["items"][0]["item_id"], ITEM)
            self.assertNotIn("registered_items", single)

            batch_adapter = FakeBatchAdapter({
                ORDER: {
                    "shop": SHOP, "order_id": ORDER,
                    "items": [{"item_id": ITEM, "title": "商品", "sku": "S",
                               "paid_at": "2026-11-26T10:30", "amount": 10, "units": 1}],
                },
            })
            with patch.object(supplements, "qianniu_orders", batch_adapter):
                batch = supplements.lookup_orders(
                    legacy_path, {"shop": SHOP, "order_ids": [ORDER]},
                )
            self.assertEqual(batch["results"][0]["items"][0]["item_id"], ITEM)
            self.assertNotIn("registered_items", batch["results"][0])

            preview_adapter = FakePreviewAdapter({
                "shop": SHOP,
                "order_id": ORDER,
                "items": [{"item_id": ITEM, "title": "商品", "sku": "S",
                           "paid_at": "2026-12-17T09:42", "amount": 10, "units": 1}],
            })
            with patch.object(supplements, "qianniu_orders", preview_adapter):
                preview = supplements.preview_order(legacy_path, {
                    "shop": SHOP, "order_id": ORDER, "snapshot": page_snapshot(),
                })
            self.assertEqual(preview["items"][0]["item_id"], ITEM)
            self.assertNotIn("registered_items", preview)
            self.assertEqual(legacy_path.read_bytes(), before)

    def test_corrupt_database_raises_instead_of_reading_as_unregistered(self):
        with TemporaryDirectory() as tmp:
            broken_path = Path(tmp) / "broken.sqlite3"
            broken_path.write_bytes(b"not a sqlite database")
            adapter = FakeAdapter({
                "shop": SHOP, "order_id": ORDER, "items": [],
            })
            with patch.object(supplements, "qianniu_orders", adapter):
                with self.assertRaises(sqlite3.DatabaseError):
                    supplements.lookup_order(
                        broken_path, {"shop": SHOP, "order_id": ORDER},
                    )
            self.assertEqual(adapter.calls, [])

    def test_direct_lookup_accepts_shop_and_order_arguments(self):
        adapter = FakeAdapter({
            "shop": SHOP,
            "order_id": ORDER,
            "items": [{"item_id": ITEM, "title": "直接调用", "sku": None,
                       "paid_at": "2026-11-26T10:30", "amount": 12.5, "units": 1}],
        })
        with patch.object(supplements, "qianniu_orders", adapter):
            data = supplements.lookup_order("unused.sqlite3", SHOP, ORDER)
        self.assertEqual(data["shop"], SHOP)
        self.assertEqual(data["order_id"], ORDER)
        self.assertEqual(data["items"][0]["item_id"], ITEM)
        self.assertEqual(adapter.calls, [(("unused.sqlite3", SHOP, ORDER), {})])

    def test_direct_lookup_validates_non_object_payload(self):
        for payload in (None, [], "x", 1):
            with self.subTest(payload=payload):
                with self.assertRaises(ValueError):
                    supplements.lookup_order("unused.sqlite3", payload)

    def test_amount_and_units_edge_values_are_null_when_invalid(self):
        adapter = FakeAdapter({
            "shop": SHOP,
            "order_id": ORDER,
            "items": [
                {"item_id": "1", "amount": -1, "units": 0},
                {"item_id": "2", "amount": float("nan"), "units": -1},
                {"item_id": "3", "amount": float("inf"), "units": 1.5},
                {"item_id": "4", "amount": True, "units": True},
                {"item_id": "5", "amount": "abc", "units": "x"},
                {"item_id": "6", "amount": 1e308, "units": 2 ** 63},
                {"item_id": "7", "amount": "1,299.50元", "units": "4"},
            ],
        })
        with patch.object(supplements, "qianniu_orders", adapter):
            data = supplements.lookup_order("unused.sqlite3", {"shop": SHOP, "order_id": ORDER})
        amounts = [item["amount"] for item in data["items"]]
        units = [item["units"] for item in data["items"]]
        self.assertEqual(amounts[:6], [None] * 6)
        self.assertEqual(units[:6], [None] * 6)
        self.assertEqual(amounts[6], 1299.5)
        self.assertEqual(units[6], 4)

    def test_direct_identity_error_type_is_preserved_and_aggregation_limits_hold(self):
        class OrderIdentityError(ValueError):
            pass

        adapter = FakeAdapter(error=OrderIdentityError("店铺身份不一致"))
        adapter.OrderIdentityError = OrderIdentityError
        with patch.object(supplements, "qianniu_orders", adapter):
            with self.assertRaises(OrderIdentityError):
                supplements.lookup_order("unused.sqlite3", {"shop": SHOP, "order_id": ORDER})

        adapter = FakeAdapter({
            "shop": SHOP,
            "order_id": ORDER,
            "items": [
                {"item_id": ITEM, "amount": supplements.MAX_AMOUNT, "units": supplements.MAX_UNITS},
                {"item_id": ITEM, "amount": 1, "units": 1},
            ],
        })
        with patch.object(supplements, "qianniu_orders", adapter):
            data = supplements.lookup_order("unused.sqlite3", {"shop": SHOP, "order_id": ORDER})
        self.assertEqual(data["items"][0]["amount"], None)
        self.assertEqual(data["items"][0]["units"], None)

    def test_direct_preview_accepts_payload_forms_and_aggregates(self):
        adapter = FakePreviewAdapter({
            "shop": SHOP,
            "order_id": ORDER,
            "items": [
                {"item_id": ITEM, "title": "商品", "sku": "S",
                 "paid_at": "2026-12-17T09:42", "amount": 10, "units": 1},
                {"item_id": int(ITEM), "title": "商品", "sku": "S",
                 "paid_at": "2026-12-17T09:42", "amount": 5, "units": 2},
            ],
        })
        snapshot = page_snapshot()
        with patch.object(supplements, "qianniu_orders", adapter):
            data = supplements.preview_order({
                "shop": SHOP,
                "order_id": ORDER,
                "snapshot": snapshot,
            })
            alias = supplements.preview_snapshot(SHOP, ORDER, snapshot)
            with_db_arg = supplements.preview_order("unused.sqlite3", {
                "shop": SHOP,
                "order_id": ORDER,
                "snapshot": snapshot,
            })
        expected = {
            "shop": SHOP,
            "order_id": ORDER,
            "items": [{
                "item_id": ITEM,
                "title": "商品",
                "sku": "S",
                "paid_at": "2026-12-17T09:42",
                "amount": 15,
                "units": 3,
            }],
        }
        self.assertEqual(data, expected)
        self.assertEqual(alias, expected)
        self.assertEqual(with_db_arg, expected)
        self.assertEqual(len(adapter.calls), 3)

    def test_direct_bookmarklet_returns_fixed_javascript_string(self):
        expected = qianniu_page_import.build_bookmarklet()
        self.assertEqual(supplements.bookmarklet(), expected)
        self.assertEqual(supplements.build_bookmarklet(), expected)
        self.assertTrue(expected.startswith("javascript:"))
        with patch.object(
            qianniu_page_import, "bookmarklet", return_value="javascript:(()=>{})();",
        ):
            self.assertEqual(supplements.bookmarklet(), "javascript:(()=>{})();")
        with patch.object(supplements, "qianniu_page_import", None), \
                patch.object(supplements.importlib, "import_module", side_effect=ImportError("missing")):
            with self.assertRaises(supplements.LookupUnavailable):
                supplements.bookmarklet()


if __name__ == "__main__":
    unittest.main()
