"""千牛已卖出订单只读适配器测试：接口解析、付款时间、商品 ID、错误与导出后备。"""
from __future__ import annotations

import copy
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

from miao import autofill_recovery
from miao import browser
from miao.collection_lock import CollectionBusy
from miao import db, schema
from miao import qianniu_managed_session as qms
from miao import qianniu_orders as qo
from miao import qianniu_page_import as qpi
from miao import supplements as sp

SHOP = "测试店铺"
OTHER_SHOP = "其他店铺"
ORDER = "9000000000000000001"
ORDER_OLD = "9000000000000000002"
ITEM = "100000000001"
ITEM_2 = "100000000002"
ORDER_REAL = "5127467979613004201"
ITEM_REAL = "1103152902343"
SUB_REAL_1 = "5127467979613004202"
SUB_REAL_2 = "5127467979613004203"
CREATE_TIME = "2026-12-17 09:40:37"
PAY_TIME = "2026-12-17 09:42:51"


class FakeResponse:
    def __init__(self, *, status=200, json_data=None, text=None, headers=None, url=""):
        self.status_code = status
        self._json_data = json_data
        self.text = text if text is not None else (
            json.dumps(json_data, ensure_ascii=False) if json_data is not None else ""
        )
        self.headers = headers or {}
        self.url = url

    def json(self):
        if self._json_data is None:
            raise ValueError("not json")
        return self._json_data


def list_payload(*orders):
    return {"error": "", "mainOrders": list(orders)}


def order_payload(
    order_id=ORDER,
    *,
    title="测试商品标题",
    sku="测试规格A",
    actual_fee="164.27",
    real_total="193.27",
    quantity="1",
    trade_id=None,
):
    sub = {
        "idStr": trade_id or order_id,
        "quantity": quantity,
        "priceInfo": {"realTotal": real_total},
        "itemInfo": {
            "title": title,
            "skuText": [{"visible": "SOLID", "name": "商品规格", "value": sku}],
        },
    }
    return {
        "id": order_id,
        "orderInfo": {"id": order_id, "createTime": CREATE_TIME},
        "payInfo": {"actualFee": actual_fee},
        "subOrders": [sub],
    }


def detail_payload(
    order_id=ORDER,
    *,
    seller=SHOP,
    title="测试商品标题",
    sku="测试规格A",
    paid_time=PAY_TIME,
    trade_id=None,
    item_sku=True,
):
    lines = [
        {"type": "namevalue", "value": {"name": "订单编号:", "value": order_id}},
        {"type": "namevalue", "value": {"name": "成交时间:", "value": CREATE_TIME}},
    ]
    if paid_time is not None:
        lines.append({"type": "namevalue", "value": {"name": "付款时间:", "value": paid_time}})
    sku_text = []
    if item_sku:
        sku_text = [{
            "type": "line",
            "content": [{
                "type": "namevalue",
                "value": {"name": "商品规格：", "value": sku},
            }],
        }]
    sub = {
        "idStr": trade_id or order_id,
        "quantity": "1",
        "priceInfo": "193.27<br>",
        "itemInfo": {
            "title": title,
            "skuText": sku_text,
            "snapUrl": f"//trade.taobao.com/trade/detail/tradeSnap.htm?tradeID={trade_id or order_id}",
            "itemUrl": (
                f"//trade.taobao.com/trade/detail/tradeSnap.htm"
                f"?tradeID={trade_id or order_id}&mi_id=test-mi-id"
            ),
        },
    }
    return {
        "mainOrder": {
            "seller": {"nick": seller, "id": 123},
            "orderInfo": {"lines": [{"type": "line", "content": lines}]},
            "subOrders": [sub],
        },
        "orderBar": {
            "nodes": [
                {"date": CREATE_TIME, "text": "买家下单"},
                {"date": paid_time or CREATE_TIME, "text": "买家付款"},
            ],
        },
    }


def same_item_order_payload(
    order_id=ORDER_REAL,
    *,
    item_id=ITEM_REAL,
    sids=(SUB_REAL_1, SUB_REAL_2),
    actual_fee="328.54",
    title="同款商品",
    sku="白色",
):
    """Build a realistic order with two distinct sub-orders for the same item."""
    order = order_payload(order_id, actual_fee=actual_fee)
    order["subOrders"] = []
    detail = detail_payload(order_id)
    detail["mainOrder"]["subOrders"] = []
    for sid in sids:
        order_sub = order_payload(
            order_id, trade_id=sid, quantity="1", title=title, sku=sku,
        )["subOrders"][0]
        detail_sub = detail_payload(
            order_id, trade_id=sid, title=title, sku=sku,
        )["mainOrder"]["subOrders"][0]
        if item_id is not None:
            order_sub["itemInfo"]["itemId"] = item_id
            detail_sub["itemInfo"]["itemId"] = item_id
        order["subOrders"].append(order_sub)
        detail["mainOrder"]["subOrders"].append(detail_sub)
    return order, detail


def attach_buyer(order, detail, encode_id, *, detail_encode_id=None):
    """模拟真实千牛列表/详情里的 buyer 对象（含敏感字段用于隐私边界测试）。"""
    list_buyer = {"nick": "隐私买家", "phone": "13800000000"}
    if encode_id is not None:
        list_buyer["encodeId"] = encode_id
    detail_buyer = {"nick": "隐私买家", "address": "秘密路1号"}
    value = encode_id if detail_encode_id is None else detail_encode_id
    if value is not None:
        detail_buyer["encodeId"] = value
    order["buyer"] = list_buyer
    detail["mainOrder"]["buyer"] = detail_buyer
    return order, detail


class FakeSession:
    def __init__(
        self,
        *,
        list_payloads=None,
        detail=None,
        snap_locations=None,
        list_response=None,
        detail_response=None,
        snap_response=None,
        get_error=None,
        post_error=None,
    ):
        self.list_payloads = list(list_payloads if list_payloads is not None else [list_payload(order_payload())])
        self.detail = detail if detail is not None else detail_payload()
        self.snap_locations = snap_locations if snap_locations is not None else {
            ORDER: f"https://detail.tmall.com/item.htm?_u=test&id={ITEM}",
        }
        self.list_response = list_response
        self.detail_response = detail_response
        self.snap_response = snap_response
        self.get_error = get_error
        self.post_error = post_error
        self.calls = []
        self.closed = False

    def post(self, url, data=None, headers=None, timeout=None, allow_redirects=True):
        self.calls.append(("POST", url, data, headers, timeout, allow_redirects))
        if self.post_error:
            raise self.post_error
        if self.list_response is not None:
            return self.list_response
        payload = self.list_payloads.pop(0) if self.list_payloads else list_payload()
        return FakeResponse(json_data=payload, url=url)

    def get(self, url, params=None, headers=None, timeout=None, allow_redirects=True):
        self.calls.append(("GET", url, params, allow_redirects))
        if self.get_error:
            raise self.get_error
        if url.startswith(qo.TRADE_SNAP_URL):
            if self.snap_response is not None:
                return self.snap_response
            trade_id = str((params or {}).get("tradeID") or "")
            location = self.snap_locations.get(trade_id)
            if location:
                return FakeResponse(status=302, headers={"Location": location}, url=url)
            return FakeResponse(status=200, text="", url=url)
        if url.startswith(qo.ORDER_DETAIL_URL):
            if self.detail_response is not None:
                return self.detail_response
            return FakeResponse(json_data=self.detail, url=url)
        raise AssertionError(f"unexpected GET {url}")

    def close(self):
        self.closed = True


class LiveLookupTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.db_path = Path(tmp.name) / "miao.sqlite3"
        with db.write_connection(self.db_path) as conn:
            schema.ensure_miao_schema(conn)
        self._env = patch.dict(os.environ, {}, clear=False)
        self._env.start()
        self.addCleanup(self._env.stop)
        for key in (
            "MIAO_QIANNIU_ORDER_EXPORT",
            "MIAO_QIANNIU_EXPORT_FILE",
            "MIAO_QIANNIU_EXPORT_DIR",
        ):
            os.environ.pop(key, None)

    def test_live_lookup_returns_contract_fields_and_payment_time(self):
        session = FakeSession()
        with patch.object(qo, "_open_session", return_value=session):
            result = qo.lookup_order(self.db_path, f" {SHOP} ", f" {ORDER} ")

        self.assertEqual(set(result), {"shop", "order_id", "items"})
        self.assertEqual((result["shop"], result["order_id"]), (SHOP, ORDER))
        self.assertEqual(len(result["items"]), 1)
        item = result["items"][0]
        self.assertEqual(set(item), {"item_id", "title", "sku", "paid_at", "amount", "units"})
        self.assertEqual(item, {
            "item_id": ITEM,
            "title": "测试商品标题",
            "sku": "测试规格A",
            "paid_at": "2026-12-17T09:42",
            "amount": 164.27,
            "units": 1,
        })
        # 必须用付款时间，不能用创建/成交时间。
        self.assertEqual(item["paid_at"], "2026-12-17T09:42")
        self.assertNotEqual(item["paid_at"], "2026-12-17T09:40")
        self.assertNotIn(CREATE_TIME, json.dumps(result, ensure_ascii=False))

        post_calls = [call for call in session.calls if call[0] == "POST"]
        self.assertEqual(len(post_calls), 1)
        form = post_calls[0][2]
        self.assertEqual(form["unionSearch"], ORDER)
        self.assertEqual(form["tabCode"], "latest3Months")
        self.assertEqual(form["action"], "itemlist/SoldQueryAction")
        self.assertTrue(session.closed)

        detail_calls = [call for call in session.calls if call[0] == "GET" and "orderDetailQianNiu" in call[1]]
        self.assertEqual(len(detail_calls), 1)
        self.assertIn(f"bizOrderId={ORDER}", detail_calls[0][1])
        snap_calls = [call for call in session.calls if call[0] == "GET" and "tradeSnap" in call[1]]
        self.assertEqual(len(snap_calls), 1)
        self.assertEqual(snap_calls[0][2]["tradeID"], ORDER)
        self.assertFalse(snap_calls[0][3])

    def test_lookup_never_writes_database(self):
        before = self.db_path.read_bytes()
        session = FakeSession()
        with patch.object(qo, "_open_session", return_value=session):
            qo.lookup_order(self.db_path, SHOP, ORDER)
        self.assertEqual(self.db_path.read_bytes(), before)

    def test_unpaid_order_returns_no_registrable_items_and_never_uses_create_time(self):
        detail = detail_payload(paid_time=None)
        detail["orderBar"]["nodes"] = [{"date": CREATE_TIME, "text": "买家下单"}]
        session = FakeSession(detail=detail)
        with patch.object(qo, "_open_session", return_value=session):
            result = qo.lookup_order(self.db_path, SHOP, ORDER)
        self.assertEqual(result["items"], [])
        self.assertNotIn(CREATE_TIME, json.dumps(result, ensure_ascii=False))

    def test_waiting_payment_node_with_date_is_not_treated_as_paid(self):
        detail = detail_payload(paid_time=None)
        detail["orderBar"]["nodes"] = [
            {"date": "2026-12-17 10:00:00", "text": "等待买家付款"},
        ]
        session = FakeSession(detail=detail)
        with patch.object(qo, "_open_session", return_value=session):
            result = qo.lookup_order(self.db_path, SHOP, ORDER)
        self.assertEqual(result["items"], [])
        self.assertNotIn("10:00", json.dumps(result, ensure_ascii=False))

    def test_payment_deadline_field_is_not_treated_as_paid(self):
        detail = detail_payload(paid_time=None)
        detail["mainOrder"]["orderInfo"] = {"lines": [{"type": "line", "content": [
            {"type": "namevalue", "value": {"name": "订单编号:", "value": ORDER}},
            {"type": "namevalue", "value": {"name": "最迟付款时间:", "value": "2026-12-01 10:00"}},
        ]}]}
        detail["orderBar"]["nodes"] = [{"date": CREATE_TIME, "text": "买家下单"}]
        session = FakeSession(detail=detail)
        with patch.object(qo, "_open_session", return_value=session):
            result = qo.lookup_order(self.db_path, SHOP, ORDER)
        self.assertEqual(result["items"], [])
        self.assertNotIn("10:00", json.dumps(result, ensure_ascii=False))

    def test_pending_status_blocks_paid_field_prefill(self):
        detail = detail_payload()
        detail["mainOrder"]["statusInfo"] = {"text": "订单状态: 等待买家付款"}
        session = FakeSession(detail=detail)
        with patch.object(qo, "_open_session", return_value=session):
            result = qo.lookup_order(self.db_path, SHOP, ORDER)
        self.assertEqual(result["items"], [])

    def test_conflicting_payment_times_are_not_prefilled(self):
        detail = detail_payload()
        detail["orderBar"]["nodes"][1]["date"] = "2026-12-17 09:43:51"
        session = FakeSession(detail=detail)
        with patch.object(qo, "_open_session", return_value=session):
            result = qo.lookup_order(self.db_path, SHOP, ORDER)
        self.assertEqual(result["items"], [])

    def test_duplicate_identical_list_and_detail_sub_orders_are_deduped(self):
        order = order_payload()
        order["subOrders"].append(dict(order["subOrders"][0]))
        detail = detail_payload()
        detail["mainOrder"]["subOrders"].append(dict(detail["mainOrder"]["subOrders"][0]))
        session = FakeSession(list_payloads=[list_payload(order)], detail=detail)
        with patch.object(qo, "_open_session", return_value=session):
            result = qo.lookup_order(self.db_path, SHOP, ORDER)
        self.assertEqual(len(result["items"]), 1)
        self.assertEqual(result["items"][0]["units"], 1)

    def test_detail_only_duplicate_sub_order_is_deduped(self):
        order = order_payload()
        order["subOrders"] = []
        detail = detail_payload()
        detail["mainOrder"]["subOrders"].append(dict(detail["mainOrder"]["subOrders"][0]))
        session = FakeSession(list_payloads=[list_payload(order)], detail=detail)
        with patch.object(qo, "_open_session", return_value=session):
            result = qo.lookup_order(self.db_path, SHOP, ORDER)
        self.assertEqual(len(result["items"]), 1)
        self.assertEqual(result["items"][0]["units"], 1)

    def test_conflicting_duplicate_sub_order_is_rejected(self):
        detail = detail_payload()
        duplicate = dict(detail["mainOrder"]["subOrders"][0])
        duplicate["quantity"] = "2"
        detail["mainOrder"]["subOrders"].append(duplicate)
        session = FakeSession(detail=detail)
        with patch.object(qo, "_open_session", return_value=session):
            with self.assertRaises(qo.LookupUnavailable):
                qo.lookup_order(self.db_path, SHOP, ORDER)

    def test_multiple_unidentified_sub_orders_are_rejected(self):
        order = order_payload()
        order["subOrders"] = [
            {"itemInfo": {"title": "无编号一"}, "quantity": "1"},
            {"itemInfo": {"title": "无编号二"}, "quantity": "1"},
        ]
        detail = detail_payload()
        detail["mainOrder"]["subOrders"] = []
        session = FakeSession(list_payloads=[list_payload(order)], detail=detail)
        with patch.object(qo, "_open_session", return_value=session):
            with self.assertRaises(qo.LookupUnavailable):
                qo.lookup_order(self.db_path, SHOP, ORDER)

    def test_snapshot_html_item_id_is_parsed_when_page_returns_200(self):
        detail = detail_payload()
        detail["mainOrder"]["subOrders"][0]["itemInfo"].pop("itemUrl", None)
        detail["mainOrder"]["subOrders"][0]["itemInfo"].pop("snapUrl", None)
        order = order_payload()
        order["subOrders"][0]["itemInfo"].pop("itemUrl", None)
        session = FakeSession(
            list_payloads=[list_payload(order)],
            detail=detail,
            snap_locations={},
            snap_response=FakeResponse(
                status=200,
                text='<script>var data = JSON.parse(\'{"itemSnapDO":{"itemId":1103152902343}}\');</script>',
            ),
        )
        with patch.object(qo, "_open_session", return_value=session):
            result = qo.lookup_order(self.db_path, SHOP, ORDER)
        self.assertEqual(result["items"][0]["item_id"], "1103152902343")
        snap_calls = [call for call in session.calls if call[0] == "GET" and "tradeSnap" in call[1]]
        self.assertEqual(snap_calls[0][2]["snapShot"], "true")

    def test_paid_time_is_normalized_to_beijing_minute(self):
        detail = detail_payload(paid_time="2026-12-17T01:42:51Z")
        session = FakeSession(detail=detail)
        with patch.object(qo, "_open_session", return_value=session):
            result = qo.lookup_order(self.db_path, SHOP, ORDER)
        self.assertEqual(result["items"][0]["paid_at"], "2026-12-17T09:42")

    def test_missing_item_id_stays_null_without_guessing_from_title(self):
        detail = detail_payload()
        detail["mainOrder"]["subOrders"][0]["itemInfo"]["itemUrl"] = (
            f"//trade.taobao.com/trade/detail/tradeSnap.htm?tradeID={ORDER}"
        )
        session = FakeSession(
            detail=detail,
            snap_response=FakeResponse(status=200, text="<html>没有商品链接</html>"),
        )
        with patch.object(qo, "_open_session", return_value=session):
            result = qo.lookup_order(self.db_path, SHOP, ORDER)
        self.assertIsNone(result["items"][0]["item_id"])
        self.assertEqual(result["items"][0]["title"], "测试商品标题")

    def test_missing_title_and_sku_stay_null(self):
        order = order_payload()
        order["subOrders"][0]["itemInfo"] = {}
        detail = detail_payload(item_sku=False)
        detail["mainOrder"]["subOrders"][0]["itemInfo"].pop("title", None)
        session = FakeSession(list_payloads=[list_payload(order)], detail=detail)
        with patch.object(qo, "_open_session", return_value=session):
            result = qo.lookup_order(self.db_path, SHOP, ORDER)
        item = result["items"][0]
        self.assertIsNone(item["title"])
        self.assertIsNone(item["sku"])
        self.assertEqual(item["item_id"], ITEM)

    def test_multiple_sub_orders_resolve_each_real_item_id(self):
        first = order_payload(title="商品一", sku="规格一", real_total="60.00", actual_fee="100.00")
        second = order_payload(
            title="商品二", sku="规格二", real_total="40.00", actual_fee="100.00",
            quantity="2", trade_id=ORDER + "1",
        )
        order = order_payload(actual_fee="100.00")
        order["subOrders"] = [first["subOrders"][0], second["subOrders"][0]]
        detail = detail_payload()
        detail["mainOrder"]["subOrders"] = [
            detail_payload(title="商品一", sku="规格一")["mainOrder"]["subOrders"][0],
            detail_payload(
                title="商品二", sku="规格二", trade_id=ORDER + "1",
            )["mainOrder"]["subOrders"][0],
        ]
        session = FakeSession(
            list_payloads=[list_payload(order)],
            detail=detail,
            snap_locations={
                ORDER: f"https://detail.tmall.com/item.htm?id={ITEM}",
                ORDER + "1": f"https://detail.tmall.com/item.htm?id={ITEM_2}",
            },
        )
        with patch.object(qo, "_open_session", return_value=session):
            result = qo.lookup_order(self.db_path, SHOP, ORDER)
        self.assertEqual([item["item_id"] for item in result["items"]], [ITEM, ITEM_2])
        self.assertEqual([item["title"] for item in result["items"]], ["商品一", "商品二"])
        self.assertEqual([item["units"] for item in result["items"]], [1, 2])
        # 多商品行不能把父单实付按比例分摊，也不能回退到原价。
        self.assertEqual([item["amount"] for item in result["items"]], [None, None])
        snap_calls = [call for call in session.calls if call[0] == "GET" and "tradeSnap" in call[1]]
        self.assertEqual([call[2]["tradeID"] for call in snap_calls], [ORDER, ORDER + "1"])

    def test_live_same_item_suborders_merge_and_use_parent_fee_once(self):
        order, detail = same_item_order_payload()
        session = FakeSession(list_payloads=[list_payload(order)], detail=detail)
        with patch.object(qo, "_open_session", return_value=session):
            result = qo.lookup_order(self.db_path, SHOP, ORDER_REAL)
        self.assertEqual(result, {
            "shop": SHOP,
            "order_id": ORDER_REAL,
            "items": [{
                "item_id": ITEM_REAL,
                "title": "同款商品",
                "sku": "白色",
                "paid_at": "2026-12-17T09:42",
                "amount": 328.54,
                "units": 2,
            }],
        })
        snap_calls = [call for call in session.calls if call[0] == "GET" and "tradeSnap" in call[1]]
        self.assertEqual(snap_calls, [])

    def test_live_same_item_suborders_resolved_from_snapshots_merge_once(self):
        order, detail = same_item_order_payload(item_id=None)
        session = FakeSession(
            list_payloads=[list_payload(order)],
            detail=detail,
            snap_locations={
                sid: f"https://detail.tmall.com/item.htm?id={ITEM_REAL}"
                for sid in (SUB_REAL_1, SUB_REAL_2)
            },
        )
        with patch.object(qo, "_open_session", return_value=session):
            result = qo.lookup_order(self.db_path, SHOP, ORDER_REAL)
        self.assertEqual(result["items"], [{
            "item_id": ITEM_REAL,
            "title": "同款商品",
            "sku": "白色",
            "paid_at": "2026-12-17T09:42",
            "amount": 328.54,
            "units": 2,
        }])
        snap_calls = [call for call in session.calls if call[0] == "GET" and "tradeSnap" in call[1]]
        self.assertEqual(
            sorted(call[2]["tradeID"] for call in snap_calls),
            sorted((SUB_REAL_1, SUB_REAL_2)),
        )

    def test_live_same_item_conflicting_descriptions_are_blank_after_merge(self):
        order, detail = same_item_order_payload()
        order["subOrders"][0]["itemInfo"]["title"] = "标题甲"
        order["subOrders"][0]["itemInfo"]["skuText"][0]["value"] = "白色"
        order["subOrders"][1]["itemInfo"]["title"] = "标题乙"
        order["subOrders"][1]["itemInfo"]["skuText"][0]["value"] = "黑色"
        session = FakeSession(list_payloads=[list_payload(order)], detail=detail)
        with patch.object(qo, "_open_session", return_value=session):
            result = qo.lookup_order(self.db_path, SHOP, ORDER_REAL)
        self.assertEqual(len(result["items"]), 1)
        self.assertEqual(result["items"][0]["item_id"], ITEM_REAL)
        self.assertIsNone(result["items"][0]["title"])
        self.assertIsNone(result["items"][0]["sku"])
        self.assertEqual(result["items"][0]["amount"], 328.54)
        self.assertEqual(result["items"][0]["units"], 2)

    def test_live_same_item_missing_units_merge_units_blank(self):
        order, detail = same_item_order_payload()
        order["subOrders"][1]["quantity"] = None
        detail["mainOrder"]["subOrders"][1]["quantity"] = None
        session = FakeSession(list_payloads=[list_payload(order)], detail=detail)
        with patch.object(qo, "_open_session", return_value=session):
            result = qo.lookup_order(self.db_path, SHOP, ORDER_REAL)
        self.assertEqual(len(result["items"]), 1)
        self.assertEqual(result["items"][0]["item_id"], ITEM_REAL)
        self.assertEqual(result["items"][0]["amount"], 328.54)
        self.assertIsNone(result["items"][0]["units"])

    def test_live_same_item_missing_or_conflicting_id_stays_separate_and_blank(self):
        order, detail = same_item_order_payload(item_id=None)
        session = FakeSession(
            list_payloads=[list_payload(order)],
            detail=detail,
            snap_locations={SUB_REAL_1: f"https://detail.tmall.com/item.htm?id={ITEM_REAL}"},
        )
        with patch.object(qo, "_open_session", return_value=session):
            result = qo.lookup_order(self.db_path, SHOP, ORDER_REAL)
        self.assertEqual([item["item_id"] for item in result["items"]], [ITEM_REAL, None])
        self.assertEqual([item["amount"] for item in result["items"]], [None, None])
        self.assertEqual([item["units"] for item in result["items"]], [1, 1])

        order, detail = same_item_order_payload()
        detail["mainOrder"]["subOrders"][0]["itemInfo"]["itemId"] = ITEM_2
        session = FakeSession(
            list_payloads=[list_payload(order)],
            detail=detail,
            snap_locations={SUB_REAL_1: f"https://detail.tmall.com/item.htm?id={ITEM_REAL}"},
        )
        with patch.object(qo, "_open_session", return_value=session):
            result = qo.lookup_order(self.db_path, SHOP, ORDER_REAL)
        self.assertEqual([item["item_id"] for item in result["items"]], [None, ITEM_REAL])
        self.assertEqual([item["amount"] for item in result["items"]], [None, None])
        snap_calls = [call for call in session.calls if call[0] == "GET" and "tradeSnap" in call[1]]
        self.assertEqual(snap_calls, [])

    def test_live_same_item_conflicting_parent_fees_stay_unallocated(self):
        order, detail = same_item_order_payload()
        detail["mainOrder"]["payInfo"] = {"actualFee": "300.00"}
        session = FakeSession(list_payloads=[list_payload(order)], detail=detail)
        with patch.object(qo, "_open_session", return_value=session):
            result = qo.lookup_order(self.db_path, SHOP, ORDER_REAL)
        self.assertEqual([item["item_id"] for item in result["items"]], [ITEM_REAL, ITEM_REAL])
        self.assertEqual([item["amount"] for item in result["items"]], [None, None])
        self.assertEqual([item["units"] for item in result["items"]], [1, 1])

    def test_live_same_item_extra_unaccounted_detail_suborders_keep_parent_fee_blank(self):
        order, detail = same_item_order_payload()
        extra = detail_payload(trade_id=SUB_REAL_2)["mainOrder"]["subOrders"][0]
        extra.pop("idStr", None)
        extra["itemInfo"]["itemId"] = ITEM_2
        detail["mainOrder"]["subOrders"].append(extra)
        session = FakeSession(list_payloads=[list_payload(order)], detail=detail)
        with patch.object(qo, "_open_session", return_value=session):
            result = qo.lookup_order(self.db_path, SHOP, ORDER_REAL)
        self.assertEqual(
            [(item["item_id"], item["amount"], item["units"]) for item in result["items"]],
            [(ITEM_REAL, None, 1), (ITEM_REAL, None, 1)],
        )

        order, detail = same_item_order_payload()
        order["subOrders"][1].pop("idStr", None)
        extra = detail_payload(trade_id="5127467979613004204")["mainOrder"]["subOrders"][0]
        extra["itemInfo"]["itemId"] = ITEM_2
        detail["mainOrder"]["subOrders"].append(extra)
        session = FakeSession(list_payloads=[list_payload(order)], detail=detail)
        with patch.object(qo, "_open_session", return_value=session):
            result = qo.lookup_order(self.db_path, SHOP, ORDER_REAL)
        self.assertEqual(
            [(item["item_id"], item["amount"], item["units"]) for item in result["items"]],
            [(ITEM_REAL, None, 1), (ITEM_REAL, None, 1)],
        )

    def test_supplement_lookup_same_item_result_stays_one_row(self):
        order, detail = same_item_order_payload()
        session = FakeSession(list_payloads=[list_payload(order)], detail=detail)
        with patch.object(qo, "_open_session", return_value=session):
            result = sp.lookup_order(self.db_path, {"shop": SHOP, "order_id": ORDER_REAL})
        self.assertEqual(len(result["items"]), 1)
        self.assertEqual(result["items"][0]["item_id"], ITEM_REAL)
        self.assertEqual(result["items"][0]["amount"], 328.54)
        self.assertEqual(result["items"][0]["units"], 2)

    def test_detail_sub_order_order_does_not_swap_item_fields(self):
        def sub(item_id, title, qty, sid):
            return {
                "idStr": sid,
                "quantity": qty,
                "priceInfo": {"total": "80"},
                "itemInfo": {"title": title, "itemId": item_id},
            }

        order = order_payload(actual_fee="100")
        order["subOrders"] = [
            sub(ITEM, "商品一", 2, "sub-A"),
            sub(ITEM_2, "商品二", 1, "sub-B"),
        ]
        detail = detail_payload()
        detail["mainOrder"]["subOrders"] = [
            sub(ITEM_2, "商品二", 1, "sub-B"),
            sub(ITEM, "商品一", 2, "sub-A"),
        ]
        session = FakeSession(list_payloads=[list_payload(order)], detail=detail)
        with patch.object(qo, "_open_session", return_value=session):
            result = qo.lookup_order(self.db_path, SHOP, ORDER)
        self.assertEqual(
            [(i["item_id"], i["title"], i["units"]) for i in result["items"]],
            [(ITEM, "商品一", 2), (ITEM_2, "商品二", 1)],
        )
        self.assertEqual([i["amount"] for i in result["items"]], [None, None])

    def test_order_history_tab_is_used_when_recent_tab_is_empty(self):
        session = FakeSession(list_payloads=[list_payload(), list_payload(order_payload(ORDER_OLD))])
        session.detail = detail_payload(ORDER_OLD)
        session.snap_locations = {ORDER_OLD: f"https://detail.tmall.com/item.htm?id={ITEM}"}
        with patch.object(qo, "_open_session", return_value=session):
            result = qo.lookup_order(self.db_path, SHOP, ORDER_OLD)
        self.assertEqual(result["order_id"], ORDER_OLD)
        posts = [call for call in session.calls if call[0] == "POST"]
        self.assertEqual([call[2]["tabCode"] for call in posts], ["latest3Months", "before3Months"])
        self.assertEqual(posts[1][2]["action"], "itemlist/SoldHisQueryAction")

    def test_not_found_is_value_error_and_lookup_error(self):
        session = FakeSession(list_payloads=[list_payload(), list_payload()])
        with patch.object(qo, "_open_session", return_value=session):
            with self.assertRaises(qo.OrderNotFound) as ctx:
                qo.lookup_order(self.db_path, SHOP, ORDER)
        self.assertIsInstance(ctx.exception, ValueError)
        self.assertIsInstance(ctx.exception, LookupError)
        self.assertIn("未找到订单", str(ctx.exception))
        self.assertEqual(
            [call[2]["tabCode"] for call in session.calls if call[0] == "POST"],
            ["latest3Months", "before3Months"],
        )

    def test_shop_mismatch_is_rejected_without_leaking_order_data(self):
        detail = detail_payload(seller=OTHER_SHOP)
        session = FakeSession(detail=detail)
        with patch.object(qo, "_open_session", return_value=session):
            with self.assertRaises(qo.OrderIdentityError) as ctx:
                qo.lookup_order(self.db_path, SHOP, ORDER)
        self.assertIsInstance(ctx.exception, ValueError)
        message = str(ctx.exception)
        self.assertIn("不一致", message)
        self.assertNotIn("测试商品标题", message)
        self.assertNotIn("测试规格A", message)

    def test_missing_seller_or_order_id_is_unavailable_not_success(self):
        detail = detail_payload()
        detail["mainOrder"].pop("seller", None)
        session = FakeSession(detail=detail)
        with patch.object(qo, "_open_session", return_value=session):
            with self.assertRaises(qo.LookupUnavailable) as ctx:
                qo.lookup_order(self.db_path, SHOP, ORDER)
        self.assertIsInstance(ctx.exception, RuntimeError)
        self.assertIn("缺少店铺信息", str(ctx.exception))

        detail = detail_payload()
        detail["mainOrder"]["orderInfo"]["lines"][0]["content"] = [
            {"type": "namevalue", "value": {"name": "成交时间:", "value": CREATE_TIME}},
        ]
        session = FakeSession(detail=detail)
        with patch.object(qo, "_open_session", return_value=session):
            with self.assertRaises(qo.LookupUnavailable) as ctx:
                qo.lookup_order(self.db_path, SHOP, ORDER)
        self.assertIn("缺少订单号", str(ctx.exception))

    def test_detail_order_id_mismatch_is_identity_error(self):
        detail = detail_payload()
        detail["mainOrder"]["orderInfo"]["lines"][0]["content"][0]["value"]["value"] = ORDER_OLD
        session = FakeSession(detail=detail)
        with patch.object(qo, "_open_session", return_value=session):
            with self.assertRaises(qo.OrderIdentityError):
                qo.lookup_order(self.db_path, SHOP, ORDER)

    def test_unknown_live_response_is_unavailable_not_not_found(self):
        session = FakeSession(
            list_response=FakeResponse(json_data={}, url=qo.ORDER_LIST_URL),
        )
        with patch.object(qo, "_open_session", return_value=session):
            with self.assertRaises(qo.LookupUnavailable) as ctx:
                qo.lookup_order(self.db_path, SHOP, ORDER)
        self.assertIsInstance(ctx.exception, RuntimeError)
        self.assertNotIsInstance(ctx.exception, qo.OrderNotFound)
        self.assertIn("格式异常", str(ctx.exception))

    def test_untrusted_item_link_is_never_accepted_as_item_id(self):
        self.assertIsNone(qo._extract_item_id_from_url("https://example.invalid/login?id=111111"))
        self.assertIsNone(
            qo._extract_item_id_from_url("https://detail.tmall.com.evil.com/item.htm?id=111111")
        )
        self.assertEqual(
            qo._extract_item_id_from_url("https://detail.tmall.com/item.htm?id=111111"),
            "111111",
        )
        detail = detail_payload()
        session = FakeSession(
            detail=detail,
            snap_response=FakeResponse(
                status=302,
                headers={"Location": "https://example.invalid/login?id=111111"},
            ),
        )
        with patch.object(qo, "_open_session", return_value=session):
            result = qo.lookup_order(self.db_path, SHOP, ORDER)
        self.assertIsNone(result["items"][0]["item_id"])

    def test_missing_sub_order_id_does_not_fall_back_to_parent_order_id(self):
        order = order_payload()
        order["subOrders"][0].pop("idStr", None)
        order["subOrders"][0]["itemInfo"] = {"title": "无子单号商品"}
        detail = detail_payload()
        detail["mainOrder"]["subOrders"][0].pop("idStr", None)
        detail["mainOrder"]["subOrders"][0]["itemInfo"] = {"title": "无子单号商品"}
        session = FakeSession(list_payloads=[list_payload(order)], detail=detail)
        with patch.object(qo, "_open_session", return_value=session):
            result = qo.lookup_order(self.db_path, SHOP, ORDER)
        self.assertIsNone(result["items"][0]["item_id"])
        self.assertFalse(
            [call for call in session.calls if call[0] == "GET" and "tradeSnap" in call[1]]
        )

    def test_parent_amount_is_never_allocated_across_multiple_items(self):
        a = {"priceInfo": {"total": "80"}}
        b = {"priceInfo": {"total": "20"}}
        self.assertEqual(qo._allocate_amounts(100, [a, b]), [None, None])
        self.assertEqual(qo._allocate_amounts(0.02, [a, b, a, b]), [None, None, None, None])
        self.assertEqual(qo._allocate_amounts(100, [a]), [100])

    def test_missing_actual_fee_never_falls_back_to_original_price(self):
        order = order_payload(actual_fee=None)
        session = FakeSession(list_payloads=[list_payload(order)])
        with patch.object(qo, "_open_session", return_value=session):
            result = qo.lookup_order(self.db_path, SHOP, ORDER)
        self.assertEqual(result["items"][0]["amount"], None)
        self.assertEqual(result["items"][0]["paid_at"], "2026-12-17T09:42")

    def test_conflicting_parent_actual_fees_are_not_used(self):
        order = order_payload(actual_fee="100")
        detail = detail_payload()
        detail["mainOrder"]["payInfo"] = {"actualFee": "90"}
        session = FakeSession(list_payloads=[list_payload(order)], detail=detail)
        with patch.object(qo, "_open_session", return_value=session):
            result = qo.lookup_order(self.db_path, SHOP, ORDER)
        self.assertEqual(result["items"][0]["amount"], None)

    def test_identity_error_is_preserved_by_supplement_layer(self):
        from miao import supplements

        with patch.object(qo, "_lookup_live", side_effect=qo.OrderIdentityError("店铺身份不一致")):
            with self.assertRaises(qo.OrderIdentityError):
                supplements.lookup_order(self.db_path, {"shop": SHOP, "order_id": ORDER})
        self.assertTrue(supplements.is_order_identity_error(qo.OrderIdentityError("x")))

    def test_login_expired_and_risk_errors_are_friendly_and_safe(self):
        login = FakeResponse(
            status=302,
            text="",
            headers={"Location": "https://login.taobao.com/member/login.jhtml?token=secret-token"},
            url="https://login.taobao.com/member/login.jhtml?token=secret-token",
        )
        session = FakeSession(list_response=login)
        with patch.object(qo, "_open_session", return_value=session):
            with self.assertRaises(qo.LookupUnavailable) as ctx:
                qo.lookup_order(self.db_path, SHOP, ORDER)
        self.assertIsInstance(ctx.exception, RuntimeError)
        message = str(ctx.exception)
        self.assertIn("登录", message)
        self.assertNotIn("secret-token", message)
        self.assertNotIn("cookie", message.lower())

        risk = FakeResponse(
            status=200,
            text="<html>rgv587_flag 滑块 验证码 buyer=隐私买家 token=secret-token</html>",
            url=qo.ORDER_LIST_URL,
        )
        session = FakeSession(list_response=risk)
        with patch.object(qo, "_open_session", return_value=session):
            with self.assertRaises(qo.LookupUnavailable) as ctx:
                qo.lookup_order(self.db_path, SHOP, ORDER)
        self.assertIsInstance(ctx.exception, RuntimeError)
        message = str(ctx.exception)
        self.assertIn("验证", message)
        self.assertNotIn("隐私买家", message)
        self.assertNotIn("secret-token", message)

    def test_need_auth_with_empty_orders_is_unavailable_not_not_found(self):
        cases = [
            {"error": "", "extra": {"needAuth": True, "durexURI": "https://secret.example/token=abc"}, "mainOrders": []},
            {"error": "", "extra": {"needAuth": "true"}, "mainOrders": []},
            {"error": "", "needAuth": True, "mainOrders": []},
            {"error": "", "data": {"extra": {"needAuth": True}, "mainOrders": []}},
            {"error": "", "extra": {"needAuth": True}},
        ]
        for payload in cases:
            with self.subTest(payload=payload):
                session = FakeSession(list_payloads=[payload])
                with patch.object(qo, "_open_session", return_value=session):
                    with self.assertRaises(qo.LookupUnavailable) as ctx:
                        qo.lookup_order(self.db_path, SHOP, ORDER)
                self.assertNotIsInstance(ctx.exception, qo.OrderNotFound)
                message = str(ctx.exception)
                self.assertIn("千牛订单查询需要重新授权", message)
                self.assertNotIn("secret.example", message)
                self.assertNotIn("token=abc", message)
                post_calls = [call for call in session.calls if call[0] == "POST"]
                self.assertEqual(len(post_calls), 1)

    def test_need_auth_false_still_returns_not_found_and_matching_order_still_succeeds(self):
        session = FakeSession(list_payloads=[
            {"error": "", "extra": {"needAuth": False}, "mainOrders": []},
            {"error": "", "extra": {"needAuth": "false"}, "mainOrders": []},
        ])
        with patch.object(qo, "_open_session", return_value=session):
            with self.assertRaises(qo.OrderNotFound):
                qo.lookup_order(self.db_path, SHOP, ORDER)
        post_calls = [call for call in session.calls if call[0] == "POST"]
        self.assertEqual(len(post_calls), 2)

        session_with_match = FakeSession(
            list_payloads=[{"error": "", "extra": {"needAuth": False}, "mainOrders": [order_payload()]}],
        )
        with patch.object(qo, "_open_session", return_value=session_with_match):
            result = qo.lookup_order(self.db_path, SHOP, ORDER)
        self.assertEqual(len(result["items"]), 1)

    def test_extra_need_auth_with_exact_list_match_continues_to_authorized_detail(self):
        order = order_payload()
        detail = detail_payload()
        session = FakeSession(
            list_payloads=[{
                "error": "",
                "extra": {"needAuth": True, "durexURI": "https://secret.example/token=abc"},
                "mainOrders": [order],
            }],
            detail=detail,
        )
        with patch.object(qo, "_open_session", return_value=session), \
                patch.object(qo, "_lookup_export",
                             side_effect=AssertionError("详情已确认时不应回退旧导出")):
            result = qo.lookup_order(self.db_path, SHOP, ORDER)
        self.assertEqual(result["shop"], SHOP)
        self.assertEqual(result["order_id"], ORDER)
        self.assertEqual(len(result["items"]), 1)
        self.assertEqual(result["items"][0]["item_id"], ITEM)
        detail_calls = [
            call for call in session.calls
            if call[0] == "GET" and call[1].startswith(qo.ORDER_DETAIL_URL)
        ]
        self.assertEqual(len(detail_calls), 1)
        self.assertNotIn("secret.example", json.dumps(result, ensure_ascii=False))

    def test_non_extra_need_auth_still_blocks_even_with_matching_order(self):
        payloads = (
            {"error": "", "needAuth": True, "mainOrders": [order_payload()]},
            {"error": "", "data": {"needAuth": True}, "mainOrders": [order_payload()]},
            {"error": "", "data": {"extra": {"needAuth": True}}, "mainOrders": [order_payload()]},
            {"error": "", "needAuth": True, "extra": {"needAuth": True}, "mainOrders": [order_payload()]},
        )
        for payload in payloads:
            with self.subTest(payload=payload):
                session = FakeSession(list_payloads=[payload])
                with patch.object(qo, "_open_session", return_value=session), \
                        patch.object(qo, "_lookup_export",
                                     side_effect=AssertionError("非 extra 标记不应回退旧导出")):
                    with self.assertRaises(qo.LookupUnavailable) as ctx:
                        qo.lookup_order(self.db_path, SHOP, ORDER)
                self.assertIn("千牛订单查询需要重新授权", str(ctx.exception))

    def test_extra_need_auth_exact_match_requires_independent_detail_confirmation(self):
        list_with_extra = {
            "error": "",
            "extra": {"needAuth": True},
            "mainOrders": [order_payload()],
        }
        cases = (
            ("detail_need_auth", {"extra": {"needAuth": True}}, "千牛订单查询需要重新授权"),
            ("missing_main_order", {"extra": {}}, "详情返回异常"),
            ("missing_seller", detail_payload(), "缺少店铺信息"),
            ("missing_order_id", detail_payload(), "缺少订单号"),
        )
        for name, detail, expected in cases:
            with self.subTest(case=name):
                if name == "missing_seller":
                    detail["mainOrder"].pop("seller", None)
                elif name == "missing_order_id":
                    detail["mainOrder"]["orderInfo"]["lines"][0]["content"] = [
                        {"type": "namevalue", "value": {"name": "成交时间:", "value": CREATE_TIME}},
                    ]
                session = FakeSession(list_payloads=[list_with_extra], detail=detail)
                with patch.object(qo, "_open_session", return_value=session), \
                        patch.object(qo, "_lookup_export",
                                     side_effect=AssertionError("详情不全不应回退旧导出")):
                    with self.assertRaises(qo.LookupUnavailable) as ctx:
                        qo.lookup_order(self.db_path, SHOP, ORDER)
                self.assertIn(expected, str(ctx.exception))

    def test_extra_need_auth_exact_match_rejects_shop_or_order_identity_mismatch(self):
        list_with_extra = {
            "error": "",
            "extra": {"needAuth": True},
            "mainOrders": [order_payload()],
        }
        cases = (
            ("shop", detail_payload(seller=OTHER_SHOP)),
            ("order", detail_payload()),
        )
        for name, detail in cases:
            with self.subTest(case=name):
                if name == "order":
                    detail["mainOrder"]["orderInfo"]["lines"][0]["content"][0]["value"]["value"] = ORDER_OLD
                session = FakeSession(list_payloads=[list_with_extra], detail=detail)
                with patch.object(qo, "_open_session", return_value=session), \
                        patch.object(qo, "_lookup_export",
                                     side_effect=AssertionError("身份冲突不应回退旧导出")):
                    with self.assertRaises(qo.OrderIdentityError):
                        qo.lookup_order(self.db_path, SHOP, ORDER)

    def test_extra_need_auth_detail_must_independently_confirm_payment(self):
        list_order = order_payload()
        # 即使列表带付款时间，也不能代替详情确认；详情未付款时不返回商品行。
        list_order["payInfo"]["payTime"] = "2026-12-17 09:42:51"
        list_with_extra = {
            "error": "",
            "extra": {"needAuth": True},
            "mainOrders": [list_order],
        }
        detail = detail_payload(paid_time=None)
        detail["orderBar"]["nodes"] = [{"date": CREATE_TIME, "text": "买家下单"}]
        session = FakeSession(list_payloads=[list_with_extra], detail=detail)
        with patch.object(qo, "_open_session", return_value=session), \
                patch.object(qo, "_lookup_export",
                             side_effect=AssertionError("详情未确认付款不应回退旧导出")):
            result = qo.lookup_order(self.db_path, SHOP, ORDER)
        self.assertEqual(result["items"], [])

    def test_extra_need_auth_without_exact_match_never_falls_back_to_export(self):
        payloads = (
            {"error": "", "extra": {"needAuth": True}, "mainOrders": []},
            {"error": "", "extra": {"needAuth": True}, "mainOrders": [order_payload(order_id=ORDER_OLD, trade_id=ORDER_OLD)]},
            {"error": "", "extra": {"needAuth": True}},
        )
        for payload in payloads:
            with self.subTest(payload=payload):
                session = FakeSession(list_payloads=[payload])
                with patch.object(qo, "_open_session", return_value=session), \
                        patch.object(qo, "_lookup_export",
                                     side_effect=AssertionError("空列表/无关单不应回退旧导出")):
                    with self.assertRaises(qo.LookupUnavailable) as ctx:
                        qo.lookup_order(self.db_path, SHOP, ORDER)
                self.assertIn("千牛订单查询需要重新授权", str(ctx.exception))

    def test_extra_need_auth_with_slider_or_abnormal_status_never_auto_relogin(self):
        # 非受管模式也应优先识别安全验证/异常状态，不进入详情或导出。
        cases = (
            FakeResponse(
                status=200,
                json_data={
                    "error": "",
                    "extra": {"needAuth": True, "message": "请拖动滑块完成安全验证"},
                    "mainOrders": [order_payload()],
                },
                url=qo.ORDER_LIST_URL,
            ),
            FakeResponse(
                status=403,
                json_data={"extra": {"needAuth": True}, "mainOrders": [order_payload()]},
                url=qo.ORDER_LIST_URL,
            ),
            FakeResponse(
                status=503,
                json_data={"extra": {"needAuth": True}, "mainOrders": [order_payload()]},
                url=qo.ORDER_LIST_URL,
            ),
        )
        for response in cases:
            with self.subTest(status=response.status_code):
                session = FakeSession(list_response=response)
                with patch.object(qo, "_open_session", return_value=session), \
                        patch.object(qo, "_lookup_export",
                                     side_effect=AssertionError("安全验证/异常状态不应回退旧导出")):
                    with self.assertRaises(qo.LookupUnavailable):
                        qo.lookup_order(self.db_path, SHOP, ORDER)

    def test_risk_marker_in_url_or_location_never_falls_back_to_export(self):
        cases = (
            FakeResponse(
                status=200,
                text="",
                url="https://login.taobao.com/punish?token=secret",
            ),
            FakeResponse(
                status=200,
                text="",
                headers={"Location": "https://trade.taobao.com/punish?token=secret"},
                url=qo.ORDER_LIST_URL,
            ),
            FakeResponse(
                status=302,
                text="",
                headers={"Location": "https://login.taobao.com/punish?token=secret"},
                url=qo.ORDER_LIST_URL,
            ),
            FakeResponse(
                status=200,
                json_data={
                    "error": "",
                    "extra": {"needAuth": True},
                    "mainOrders": [order_payload()],
                },
                url="https://trade.taobao.com/punish?token=secret",
            ),
        )
        for response in cases:
            with self.subTest(status=response.status_code, url=response.url):
                session = FakeSession(list_response=response)
                with patch.object(qo, "_open_session", return_value=session), \
                        patch.object(qo, "_lookup_export",
                                     side_effect=AssertionError("URL/Location 风控不应回退旧导出")):
                    with self.assertRaises(qo.LookupUnavailable) as ctx:
                        qo.lookup_order(self.db_path, SHOP, ORDER)
                message = str(ctx.exception)
                self.assertIn("验证", message)
                self.assertNotIn("secret", message)

    def test_detail_need_auth_without_main_order_reports_reauth(self):
        session = FakeSession(
            detail={"extra": {"needAuth": True}},
        )
        with patch.object(qo, "_open_session", return_value=session):
            with self.assertRaises(qo.LookupUnavailable) as ctx:
                qo.lookup_order(self.db_path, SHOP, ORDER)
        self.assertIn("千牛订单查询需要重新授权", str(ctx.exception))

    def test_provider_error_text_is_not_echoed(self):
        session = FakeSession(
            list_response=FakeResponse(
                status=200,
                json_data={"error": "token=secret-token buyer=隐私买家"},
                url=qo.ORDER_LIST_URL,
            )
        )
        with patch.object(qo, "_open_session", return_value=session):
            with self.assertRaises(qo.LookupUnavailable) as ctx:
                qo.lookup_order(self.db_path, SHOP, ORDER)
        message = str(ctx.exception)
        self.assertNotIn("secret-token", message)
        self.assertNotIn("隐私买家", message)

    def test_network_exception_is_wrapped_without_raw_details(self):
        session = FakeSession(post_error=RuntimeError("cookie=abc token=secret buyer=张三"))
        with patch.object(qo, "_open_session", return_value=session):
            with self.assertRaises(qo.LookupUnavailable) as ctx:
                qo.lookup_order(self.db_path, SHOP, ORDER)
        message = str(ctx.exception)
        self.assertIn("无法连接千牛", message)
        self.assertNotIn("cookie", message.lower())
        self.assertNotIn("secret", message)
        self.assertNotIn("张三", message)

    def test_output_whitelists_fields_and_drops_buyer_privacy(self):
        order = order_payload()
        order["buyer"] = {"nick": "隐私买家", "phone": "13800000000"}
        order["subOrders"][0]["itemInfo"]["buyer"] = "隐私买家"
        detail = detail_payload()
        detail["mainOrder"]["buyer"] = {"nick": "隐私买家", "address": "秘密路1号"}
        detail["mainOrder"]["seller"]["mail"] = "secret@example.com"
        session = FakeSession(list_payloads=[list_payload(order)], detail=detail)
        with patch.object(qo, "_open_session", return_value=session):
            result = qo.lookup_order(self.db_path, SHOP, ORDER)
        encoded = json.dumps(result, ensure_ascii=False)
        for secret in ("隐私买家", "13800000000", "秘密路1号", "secret@example.com", "buyer", "created_at"):
            self.assertNotIn(secret, encoded)

    def test_live_buyer_tag_is_same_for_same_buyer_and_store_and_hides_identifier(self):
        buyer_id = "ENC_BUYER_A_9f3c"
        order1, detail1 = order_payload(ORDER), detail_payload(ORDER)
        attach_buyer(order1, detail1, buyer_id)
        order2, detail2 = order_payload(ORDER_OLD), detail_payload(ORDER_OLD)
        attach_buyer(order2, detail2, buyer_id)
        sessions = [
            FakeSession(list_payloads=[list_payload(order1)], detail=detail1),
            FakeSession(list_payloads=[list_payload(order2)], detail=detail2),
        ]
        with patch.object(qo, "_open_session", side_effect=sessions):
            first = qo.lookup_order(self.db_path, SHOP, ORDER)
            second = qo.lookup_order(self.db_path, SHOP, ORDER_OLD)
        tag = first["buyer_tag"]
        self.assertIsInstance(tag, str)
        self.assertRegex(tag, r"^[0-9a-f]{64}$")
        self.assertEqual(second["buyer_tag"], tag)
        self.assertNotEqual(tag, buyer_id)
        self.assertNotIn(buyer_id, tag)
        encoded = json.dumps([first, second], ensure_ascii=False)
        for secret in (buyer_id, "隐私买家", "13800000000", "秘密路1号"):
            self.assertNotIn(secret, encoded)
        self.assertEqual(set(first), {"shop", "order_id", "items", "buyer_tag"})
        self.assertEqual(first["items"][0]["item_id"], ITEM)

        # 不同买家、不同店铺（即使 buyer.encodeId 相同）都不能得到相同标记。
        order3, detail3 = order_payload(ORDER), detail_payload(ORDER)
        attach_buyer(order3, detail3, "ENC_BUYER_B_other")
        order4, detail4 = order_payload(ORDER), detail_payload(ORDER, seller=OTHER_SHOP)
        attach_buyer(order4, detail4, buyer_id)
        sessions = [
            FakeSession(list_payloads=[list_payload(order3)], detail=detail3),
            FakeSession(list_payloads=[list_payload(order4)], detail=detail4),
        ]
        with patch.object(qo, "_open_session", side_effect=sessions):
            other_buyer = qo.lookup_order(self.db_path, SHOP, ORDER)
            other_shop = qo.lookup_order(self.db_path, OTHER_SHOP, ORDER)
        self.assertNotEqual(other_buyer["buyer_tag"], tag)
        self.assertNotEqual(other_shop["buyer_tag"], tag)
        self.assertEqual(other_shop["shop"], OTHER_SHOP)

    def test_live_buyer_tag_omitted_when_missing_inconsistent_or_invalid(self):
        buyer_id = "ENC_VALID_BUYER"
        cases = [
            ("missing-both", None, None),
            ("list-only", buyer_id, ""),
            ("detail-only", "", buyer_id),
            ("mismatch", buyer_id, "ENC_OTHER_BUYER"),
            ("guest-cn", "游客", "游客"),
            ("guest-en", "guest", "guest"),
            ("guest-anon", "anonymous", "anonymous"),
            ("masked-stars", "abc***def", "abc***def"),
            ("masked-unicode-ellipsis", "abc…xyz", "abc…xyz"),
            ("masked-unicode-cdots", "abc⋯xyz", "abc⋯xyz"),
            ("masked-dots", "abc...xyz", "abc...xyz"),
            ("masked-emdash", "abc—xyz", "abc—xyz"),
            ("masked-word", "masked-buyer", "masked-buyer"),
            ("placeholder-null", "null", "null"),
            ("placeholder-word", "placeholder", "placeholder"),
            ("placeholder-cn", "占位", "占位"),
            ("placeholder-zero", "0", "0"),
            ("whitespace", "   ", "   "),
            ("non-string", 12345, 12345),
        ]
        for label, list_value, detail_value in cases:
            with self.subTest(case=label):
                order, detail = order_payload(ORDER), detail_payload(ORDER)
                if list_value is not None or detail_value is not None:
                    attach_buyer(order, detail, list_value, detail_encode_id=detail_value)
                session = FakeSession(list_payloads=[list_payload(order)], detail=detail)
                with patch.object(qo, "_open_session", return_value=session):
                    result = qo.lookup_order(self.db_path, SHOP, ORDER)
                self.assertEqual(result["items"][0]["item_id"], ITEM)
                self.assertNotIn("buyer_tag", result)
                self.assertNotIn("buyer", json.dumps(result, ensure_ascii=False))

        # 显式游客标记即使 encodeId 看起来正常也不生成标记。
        order, detail = order_payload(ORDER), detail_payload(ORDER)
        attach_buyer(order, detail, buyer_id)
        order["buyer"]["isGuest"] = True
        session = FakeSession(list_payloads=[list_payload(order)], detail=detail)
        with patch.object(qo, "_open_session", return_value=session):
            result = qo.lookup_order(self.db_path, SHOP, ORDER)
        self.assertNotIn("buyer_tag", result)

    def test_live_buyer_tag_rejects_string_guest_flags_and_alias_conflicts(self):
        buyer_id = "ENC_FLAG_BUYER"

        def lookup(order, detail):
            session = FakeSession(list_payloads=[list_payload(order)], detail=detail)
            with patch.object(qo, "_open_session", return_value=session):
                return qo.lookup_order(self.db_path, SHOP, ORDER)

        for flag, value in (
            ("isGuest", "true"),
            ("isGuest", "TRUE"),
            ("isGuest", "1"),
            ("isGuest", "yes"),
            ("guest", "true"),
            ("guestUser", True),
            ("guestUser", "true"),
            ("guestUser", "TRUE"),
            ("guestUser", "1"),
            ("guestUser", "yes"),
            ("guest_user", True),
            ("guest_user", "true"),
            ("isVisitor", "true"),
            ("buyerType", "guest"),
        ):
            with self.subTest(flag=flag, value=value):
                order, detail = order_payload(ORDER), detail_payload(ORDER)
                attach_buyer(order, detail, buyer_id)
                order["buyer"][flag] = value
                result = lookup(order, detail)
                self.assertEqual(result["items"][0]["item_id"], ITEM)
                self.assertNotIn("buyer_tag", result)

        # 明确的 false 游客标志不阻止正常标签。
        order, detail = order_payload(ORDER), detail_payload(ORDER)
        attach_buyer(order, detail, buyer_id)
        order["buyer"]["isGuest"] = "false"
        self.assertIn("buyer_tag", lookup(order, detail))

        # 真实形态 guestUser/guest_user 为 false 时仍正常生成标签。
        for flag, value in (
            ("guestUser", False),
            ("guestUser", "false"),
            ("guest_user", False),
            ("guest_user", "false"),
        ):
            with self.subTest(allowed_flag=flag, allowed_value=value):
                order, detail = order_payload(ORDER), detail_payload(ORDER)
                attach_buyer(order, detail, buyer_id)
                order["buyer"][flag] = value
                detail["mainOrder"]["buyer"][flag] = value
                self.assertIn("buyer_tag", lookup(order, detail))

        # 详情侧真实形态的 guestUser 真值同样阻断标签。
        for flag, value in (
            ("guestUser", True),
            ("guestUser", "true"),
            ("guest_user", True),
            ("guest_user", "true"),
        ):
            with self.subTest(detail_flag=flag, detail_value=value):
                order, detail = order_payload(ORDER), detail_payload(ORDER)
                attach_buyer(order, detail, buyer_id)
                detail["mainOrder"]["buyer"][flag] = value
                self.assertNotIn("buyer_tag", lookup(order, detail))

        # encodeId 与 encode_id 冲突（任一订单对象）时不生成标签。
        for where in ("list", "detail"):
            with self.subTest(conflict=where):
                order, detail = order_payload(ORDER), detail_payload(ORDER)
                attach_buyer(order, detail, buyer_id)
                if where == "list":
                    order["buyer"]["encode_id"] = "ENC_CONFLICT"
                else:
                    detail["mainOrder"]["buyer"]["encode_id"] = "ENC_CONFLICT"
                self.assertNotIn("buyer_tag", lookup(order, detail))

        # 两个别名一致，或只提供 encode_id 时仍可生成标签。
        order, detail = order_payload(ORDER), detail_payload(ORDER)
        attach_buyer(order, detail, buyer_id)
        order["buyer"]["encode_id"] = buyer_id
        detail["mainOrder"]["buyer"]["encode_id"] = buyer_id
        tag = lookup(order, detail)["buyer_tag"]
        order, detail = order_payload(ORDER), detail_payload(ORDER)
        attach_buyer(order, detail, buyer_id)
        for buyer in (order["buyer"], detail["mainOrder"]["buyer"]):
            buyer["encode_id"] = buyer.pop("encodeId")
        self.assertEqual(lookup(order, detail)["buyer_tag"], tag)

    def test_cold_start_concurrent_key_initialization_is_stable(self):
        entered = threading.Event()
        release = threading.Event()
        results: dict[str, str | None] = {}

        def delayed_rng(size: int) -> bytes:
            if threading.current_thread().name == "request-A":
                entered.set()
                if not release.wait(3):
                    raise RuntimeError("fixture timeout")
                return b"A" * size
            return b"B" * size

        def tagged(name: str) -> None:
            fixture = {"buyer": {"encodeId": "ENC_RACE_BUYER"}}
            results[name] = qo._buyer_tag_for(fixture, fixture, SHOP)

        with patch.object(qo, "_BUYER_TAG_KEY", None), \
                patch.object(qo.secrets, "token_bytes", side_effect=delayed_rng):
            first = threading.Thread(target=tagged, args=("A",), name="request-A", daemon=True)
            second = threading.Thread(target=tagged, args=("B",), name="request-B", daemon=True)
            first.start()
            self.assertTrue(entered.wait(3))
            second.start()
            second.join(3)
            release.set()
            first.join(3)
            self.assertFalse(second.is_alive())
            self.assertFalse(first.is_alive())
            tagged("later")
        self.assertIsNotNone(results["A"])
        self.assertEqual(results["B"], results["A"])
        self.assertEqual(results["later"], results["A"])

    def test_subprocess_reuses_parent_key_via_env_and_never_leaks_in_command_line(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            scripts = root / "scripts"
            scripts.mkdir()
            (scripts / "tb.sh").write_text("#!/bin/sh\n", encoding="utf-8")
            completed = type("Completed", (), {
                "returncode": 0,
                "stdout": json.dumps({"result": {
                    "shop": SHOP, "order_id": ORDER, "items": [], "buyer_tag": "tag",
                }}),
                "stderr": "",
            })()
            with patch.object(qo, "ALIMAMA_ROOT", root), \
                    patch.object(qo.shutil, "which", return_value="/usr/bin/uv"), \
                    patch.object(qo.subprocess, "run", return_value=completed) as run, \
                    patch.object(qo, "_BUYER_TAG_KEY", None):
                qo._lookup_live_via_subprocess(self.db_path, SHOP, ORDER)
                qo._lookup_live_via_subprocess(self.db_path, SHOP, ORDER_OLD)
        self.assertEqual(run.call_count, 2)
        keys = [call.kwargs["env"][qo._BUYER_TAG_KEY_ENV] for call in run.call_args_list]
        self.assertRegex(keys[0], r"^[0-9a-f]{64}$")
        self.assertEqual(keys[0], keys[1])
        for call in run.call_args_list:
            command_text = " ".join(str(part) for part in call.args[0])
            self.assertNotIn(keys[0], command_text)
            self.assertNotIn(qo._BUYER_TAG_KEY_ENV, command_text)

    def test_subprocess_env_key_matches_parent_tag_across_orders(self):
        buyer_id = "ENC_CHILD_SAME_BUYER"
        order1, detail1 = order_payload(ORDER), detail_payload(ORDER)
        attach_buyer(order1, detail1, buyer_id)
        order2, detail2 = order_payload(ORDER_OLD), detail_payload(ORDER_OLD)
        attach_buyer(order2, detail2, buyer_id)
        with patch.object(qo, "_BUYER_TAG_KEY", None), \
                patch.dict(os.environ, {}, clear=False):
            os.environ.pop(qo._BUYER_TAG_KEY_ENV, None)
            parent_tag = qo._buyer_tag_for(order1, detail1["mainOrder"], SHOP)
            parent_tag2 = qo._buyer_tag_for(order2, detail2["mainOrder"], SHOP)
            parent_key = qo._BUYER_TAG_KEY.hex()
        self.assertEqual(parent_tag, parent_tag2)
        with patch.object(qo, "_BUYER_TAG_KEY", None), \
                patch.dict(os.environ, {qo._BUYER_TAG_KEY_ENV: parent_key}):
            child_tag = qo._buyer_tag_for(order1, detail1["mainOrder"], SHOP)
            child_tag2 = qo._buyer_tag_for(order2, detail2["mainOrder"], SHOP)
            child_other_shop = qo._buyer_tag_for(order1, detail1["mainOrder"], OTHER_SHOP)
        self.assertEqual(child_tag, parent_tag)
        self.assertEqual(child_tag2, parent_tag2)
        self.assertNotEqual(child_other_shop, parent_tag)

    def test_input_validation_rejects_bad_values_without_network(self):
        with patch.object(qo, "_open_session", side_effect=AssertionError("不应打开会话")):
            bad = [
                ("", ORDER),
                ("  ", ORDER),
                (123, ORDER),
                (SHOP, ""),
                (SHOP, "  "),
                (SHOP, 123),
                (SHOP, "bad id"),
                (SHOP, "bad\nid"),
                (SHOP, "abc"),
                (SHOP, "1" * 65),
                ("店" * 201, ORDER),
            ]
            for shop, order_id in bad:
                with self.subTest(shop=shop, order_id=order_id):
                    with self.assertRaises(ValueError):
                        qo.lookup_order(self.db_path, shop, order_id)

    def test_subprocess_fallback_is_used_when_cookie_module_missing(self):
        expected = {"shop": SHOP, "order_id": ORDER, "items": []}
        with patch.object(qo, "_open_session", side_effect=qo._NeedSubprocess()), \
                patch.object(qo, "_lookup_live_via_subprocess", return_value=expected) as subprocess_lookup:
            result = qo._lookup_live(self.db_path, SHOP, ORDER)
        self.assertEqual(result, expected)
        subprocess_lookup.assert_called_once_with(self.db_path, SHOP, ORDER)

    def test_subprocess_helper_parses_only_final_order_json(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            scripts = root / "scripts"
            scripts.mkdir()
            (scripts / "tb.sh").write_text("#!/bin/sh\n", encoding="utf-8")
            completed = type("Completed", (), {
                "returncode": 0,
                "stdout": json.dumps({"result": {"shop": SHOP, "order_id": ORDER, "items": []}}),
                "stderr": "",
            })()
            with patch.object(qo, "ALIMAMA_ROOT", root), \
                    patch.object(qo.shutil, "which", return_value="/usr/bin/uv"), \
                    patch.object(qo.subprocess, "run", return_value=completed) as run:
                result = qo._lookup_live_via_subprocess(self.db_path, SHOP, ORDER)
        self.assertEqual(result, {"shop": SHOP, "order_id": ORDER, "items": []})
        command = run.call_args[0][0]
        self.assertIn("--offline", command)
        self.assertIn("--python", command)
        self.assertIn("3.12", command)
        self.assertIn("browser-cookie3", command)
        self.assertIn("curl-cffi", command)

    def test_subprocess_helper_preserves_identity_error_type(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            scripts = root / "scripts"
            scripts.mkdir()
            (scripts / "tb.sh").write_text("#!/bin/sh\n", encoding="utf-8")
            completed = type("Completed", (), {
                "returncode": 0,
                "stdout": json.dumps({"identity_error": "当前千牛登录店铺与所选店铺不一致"}),
                "stderr": "",
            })()
            with patch.object(qo, "ALIMAMA_ROOT", root), \
                    patch.object(qo.shutil, "which", return_value="/usr/bin/uv"), \
                    patch.object(qo.subprocess, "run", return_value=completed):
                with self.assertRaises(qo.OrderIdentityError):
                    qo._lookup_live_via_subprocess(self.db_path, SHOP, ORDER)

    def test_subprocess_helper_preserves_unavailable_and_invalid_types(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            scripts = root / "scripts"
            scripts.mkdir()
            (scripts / "tb.sh").write_text("#!/bin/sh\n", encoding="utf-8")
            cases = [
                ({"unavailable_error": "千牛登录已失效"}, qo.LookupUnavailable),
                ({"invalid_error": "order_id 不是有效的订单号"}, ValueError),
            ]
            for payload, expected in cases:
                with self.subTest(payload=payload):
                    completed = type("Completed", (), {
                        "returncode": 0,
                        "stdout": json.dumps(payload),
                        "stderr": "",
                    })()
                    with patch.object(qo, "ALIMAMA_ROOT", root), \
                            patch.object(qo.shutil, "which", return_value="/usr/bin/uv"), \
                            patch.object(qo.subprocess, "run", return_value=completed):
                        with self.assertRaises(expected):
                            qo._lookup_live_via_subprocess(self.db_path, SHOP, ORDER)


class ExportFallbackTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp_path = Path(tmp.name)
        self.db_path = self.tmp_path / "miao.sqlite3"
        self._env = patch.dict(os.environ, {}, clear=False)
        self._env.start()
        self.addCleanup(self._env.stop)
        for key in (
            "MIAO_QIANNIU_ORDER_EXPORT",
            "MIAO_QIANNIU_EXPORT_FILE",
            "MIAO_QIANNIU_EXPORT_DIR",
        ):
            os.environ.pop(key, None)

    def write_csv(self, name, text, encoding="utf-8-sig"):
        path = self.tmp_path / name
        path.write_bytes(text.encode(encoding))
        return path

    def test_csv_fallback_when_live_channel_unavailable(self):
        csv_path = self.write_csv(
            "orders.csv",
            "订单编号,店铺名称,商品ID,宝贝标题,商品规格,付款时间,成交时间,买家实付金额,购买数量,买家昵称,收货人,手机号\n"
            f"{ORDER},{SHOP},{ITEM},导出商品,导出规格,2026-12-17 09:42:51,2026-12-17 09:42:37,164.27,2,隐私买家,张三,13800000000\n",
        )
        os.environ["MIAO_QIANNIU_ORDER_EXPORT"] = str(csv_path)
        with patch.object(
            qo, "_open_session",
            side_effect=qo._LiveUnavailable("未找到 Chrome 的千牛登录，请先在 Chrome 打开千牛并登录后重试"),
        ):
            result = qo.lookup_order(self.db_path, SHOP, ORDER)
        self.assertEqual(result, {
            "shop": SHOP,
            "order_id": ORDER,
            "items": [{
                "item_id": ITEM,
                "title": "导出商品",
                "sku": "导出规格",
                "paid_at": "2026-12-17T09:42",
                "amount": 164.27,
                "units": 2,
            }],
        })
        encoded = json.dumps(result, ensure_ascii=False)
        for secret in ("隐私买家", "张三", "13800000000", "2026-12-17 09:42:37"):
            self.assertNotIn(secret, encoded)

    def test_export_without_paid_time_column_is_unavailable_even_with_create_time(self):
        csv_path = self.write_csv(
            "orders.csv",
            "订单编号,店铺名称,商品ID,宝贝标题,成交时间,买家实付金额,购买数量\n"
            f"{ORDER},{SHOP},{ITEM},导出商品,2026-12-17 09:42:37,164.27,1\n",
        )
        os.environ["MIAO_QIANNIU_ORDER_EXPORT"] = str(csv_path)
        with patch.object(qo, "_open_session", side_effect=qo._LiveUnavailable("实时查询不可用")):
            with self.assertRaises(qo.LookupUnavailable) as ctx:
                qo.lookup_order(self.db_path, SHOP, ORDER)
        self.assertNotIn("2026-12-17 09:42:37", str(ctx.exception))

    def test_export_unpaid_row_returns_no_registrable_items(self):
        csv_path = self.write_csv(
            "orders.csv",
            "订单编号,店铺名称,商品ID,宝贝标题,付款时间,成交时间,买家实付金额,购买数量\n"
            f"{ORDER},{SHOP},{ITEM},导出商品,,2026-12-17 09:42:37,164.27,1\n",
        )
        os.environ["MIAO_QIANNIU_ORDER_EXPORT"] = str(csv_path)
        with patch.object(qo, "_open_session", side_effect=qo._LiveUnavailable("实时查询不可用")):
            result = qo.lookup_order(self.db_path, SHOP, ORDER)
        self.assertEqual(result["items"], [])
        self.assertNotIn("2026-12-17 09:42:37", json.dumps(result, ensure_ascii=False))

    def test_export_is_used_when_live_lookup_returns_not_found(self):
        csv_path = self.write_csv(
            "orders.csv",
            "订单编号,店铺名称,商品ID,宝贝标题,付款时间,买家实付金额,购买数量\n"
            f"{ORDER},{SHOP},{ITEM},导出商品,2026-12-17 09:42:51,88.5,1\n",
        )
        os.environ["MIAO_QIANNIU_ORDER_EXPORT"] = str(csv_path)
        session = FakeSession(list_payloads=[list_payload(), list_payload()])
        with patch.object(qo, "_open_session", return_value=session):
            result = qo.lookup_order(self.db_path, SHOP, ORDER)
        self.assertEqual(result["items"][0]["title"], "导出商品")
        self.assertEqual(result["items"][0]["amount"], 88.5)

    def test_default_export_directory_next_to_db_is_searched(self):
        export_dir = self.tmp_path / "qianniu_exports"
        export_dir.mkdir()
        (export_dir / "sold.csv").write_bytes(
            (
                "订单编号,店铺名称,商品ID,宝贝标题,付款时间,买家实付金额,购买数量\n"
                f"{ORDER},{SHOP},{ITEM},默认目录商品,2026-12-17 09:42:51,10,1\n"
            ).encode("gb18030")
        )
        with patch.object(qo, "_open_session", side_effect=qo._LiveUnavailable("实时查询不可用")):
            result = qo.lookup_order(self.db_path, SHOP, ORDER)
        self.assertEqual(result["items"][0]["title"], "默认目录商品")
        self.assertEqual(result["items"][0]["item_id"], ITEM)

    def test_export_item_id_can_come_from_official_item_link(self):
        csv_path = self.write_csv(
            "orders.csv",
            "订单编号,店铺名称,宝贝链接,宝贝标题,付款时间,买家实付金额,购买数量\n"
            f"{ORDER},{SHOP},https://detail.tmall.com/item.htm?id={ITEM},链接商品,2026-12-17 09:42:51,20,1\n",
        )
        os.environ["MIAO_QIANNIU_ORDER_EXPORT"] = str(csv_path)
        with patch.object(qo, "_open_session", side_effect=qo._LiveUnavailable("实时查询不可用")):
            result = qo.lookup_order(self.db_path, SHOP, ORDER)
        self.assertEqual(result["items"][0]["item_id"], ITEM)

    def test_export_shop_mismatch_does_not_return_other_shop_order(self):
        csv_path = self.write_csv(
            "orders.csv",
            "订单编号,店铺名称,商品ID,宝贝标题,付款时间,买家实付金额,购买数量\n"
            f"{ORDER},其他店铺,{ITEM},别家商品,2026-12-17 09:42:51,20,1\n",
        )
        os.environ["MIAO_QIANNIU_ORDER_EXPORT"] = str(csv_path)
        with patch.object(qo, "_open_session", side_effect=qo._LiveUnavailable("实时查询不可用")):
            with self.assertRaises(qo.OrderIdentityError):
                qo.lookup_order(self.db_path, SHOP, ORDER)

    def test_export_without_shop_column_is_unavailable_for_every_shop(self):
        csv_path = self.write_csv(
            "orders.csv",
            "订单编号,商品ID,宝贝标题,付款时间,买家实付金额,购买数量\n"
            f"{ORDER},{ITEM},无店铺商品,2026-12-17 09:42:51,20,1\n",
        )
        os.environ["MIAO_QIANNIU_ORDER_EXPORT"] = str(csv_path)
        with patch.object(qo, "_open_session", side_effect=qo._LiveUnavailable("实时查询不可用")):
            for shop in (SHOP, OTHER_SHOP):
                with self.subTest(shop=shop):
                    with self.assertRaises(qo.LookupUnavailable):
                        qo.lookup_order(self.db_path, shop, ORDER)

    def test_live_identity_conflict_never_falls_back_to_export(self):
        csv_path = self.write_csv(
            "orders.csv",
            "订单编号,店铺名称,商品ID,宝贝标题,付款时间,买家实付金额,购买数量\n"
            f"{ORDER},{SHOP},{ITEM},导出商品,2026-12-17 09:42:51,20,1\n",
        )
        os.environ["MIAO_QIANNIU_ORDER_EXPORT"] = str(csv_path)
        session = FakeSession(detail=detail_payload(seller=OTHER_SHOP))
        with patch.object(qo, "_open_session", return_value=session):
            with self.assertRaises(qo.OrderIdentityError):
                qo.lookup_order(self.db_path, SHOP, ORDER)

    def test_export_order_total_is_not_repeated_across_multiple_rows(self):
        csv_path = self.write_csv(
            "orders.csv",
            "订单编号,店铺名称,商品ID,宝贝标题,订单金额,付款时间,购买数量\n"
            f"{ORDER},{SHOP},{ITEM},商品一,100,2026-12-17 09:42:51,1\n"
            f"{ORDER},{SHOP},{ITEM_2},商品二,100,2026-12-17 09:42:51,1\n",
        )
        os.environ["MIAO_QIANNIU_ORDER_EXPORT"] = str(csv_path)
        with patch.object(qo, "_open_session", side_effect=qo._LiveUnavailable("实时查询不可用")):
            result = qo.lookup_order(self.db_path, SHOP, ORDER)
        self.assertEqual([item["item_id"] for item in result["items"]], [ITEM, ITEM_2])
        self.assertEqual([item["amount"] for item in result["items"]], [None, None])

    def test_export_buyer_paid_total_is_not_repeated_across_multiple_rows(self):
        csv_path = self.write_csv(
            "orders.csv",
            "订单编号,店铺名称,商品ID,宝贝标题,买家实付金额,付款时间,购买数量\n"
            f"{ORDER},{SHOP},{ITEM},商品一,100,2026-12-17 09:42:51,1\n"
            f"{ORDER},{SHOP},{ITEM_2},商品二,100,2026-12-17 09:42:51,1\n",
        )
        os.environ["MIAO_QIANNIU_ORDER_EXPORT"] = str(csv_path)
        with patch.object(qo, "_open_session", side_effect=qo._LiveUnavailable("实时查询不可用")):
            result = qo.lookup_order(self.db_path, SHOP, ORDER)
        self.assertEqual([item["amount"] for item in result["items"]], [None, None])

    def test_export_single_row_may_use_parent_amount(self):
        csv_path = self.write_csv(
            "orders.csv",
            "订单编号,店铺名称,商品ID,宝贝标题,订单金额,付款时间,购买数量\n"
            f"{ORDER},{SHOP},{ITEM},单商品,100,2026-12-17 09:42:51,1\n",
        )
        os.environ["MIAO_QIANNIU_ORDER_EXPORT"] = str(csv_path)
        with patch.object(qo, "_open_session", side_effect=qo._LiveUnavailable("实时查询不可用")):
            result = qo.lookup_order(self.db_path, SHOP, ORDER)
        self.assertEqual(result["items"][0]["amount"], 100)

    def test_export_uses_explicit_per_item_amount_for_multiple_rows(self):
        csv_path = self.write_csv(
            "orders.csv",
            "订单编号,店铺名称,商品ID,宝贝标题,商品实付金额,付款时间,购买数量\n"
            f"{ORDER},{SHOP},{ITEM},商品一,80,2026-12-17 09:42:51,2\n"
            f"{ORDER},{SHOP},{ITEM_2},商品二,20,2026-12-17 09:42:51,1\n",
        )
        os.environ["MIAO_QIANNIU_ORDER_EXPORT"] = str(csv_path)
        with patch.object(qo, "_open_session", side_effect=qo._LiveUnavailable("实时查询不可用")):
            result = qo.lookup_order(self.db_path, SHOP, ORDER)
        self.assertEqual([item["amount"] for item in result["items"]], [80, 20])

    def test_duplicate_export_sub_order_rows_are_deduped(self):
        csv_path = self.write_csv(
            "orders.csv",
            "店铺名称,订单编号,商品ID,子订单编号,付款时间,购买数量,订单金额,商品实付金额\n"
            f"{SHOP},{ORDER},{ITEM},S1,2026-12-17 09:42:51,2,100,80\n"
            f"{SHOP},{ORDER},{ITEM},S1,2026-12-17 09:42:51,2,100,80\n",
        )
        os.environ["MIAO_QIANNIU_ORDER_EXPORT"] = str(csv_path)
        with patch.object(qo, "_open_session", side_effect=qo._LiveUnavailable("实时查询不可用")):
            result = qo.lookup_order(self.db_path, SHOP, ORDER)
        self.assertEqual(len(result["items"]), 1)
        self.assertEqual(result["items"][0]["amount"], 80)
        self.assertEqual(result["items"][0]["units"], 2)

    def test_conflicting_duplicate_export_sub_order_rows_are_rejected(self):
        csv_path = self.write_csv(
            "orders.csv",
            "店铺名称,订单编号,商品ID,子订单编号,付款时间,购买数量,商品实付金额\n"
            f"{SHOP},{ORDER},{ITEM},S1,2026-12-17 09:42:51,2,80\n"
            f"{SHOP},{ORDER},{ITEM},S1,2026-12-17 09:42:51,3,90\n",
        )
        os.environ["MIAO_QIANNIU_ORDER_EXPORT"] = str(csv_path)
        with patch.object(qo, "_open_session", side_effect=qo._LiveUnavailable("实时查询不可用")):
            with self.assertRaises(qo.LookupUnavailable):
                qo.lookup_order(self.db_path, SHOP, ORDER)

    def test_export_same_item_distinct_sub_orders_merge_once_in_supplement_layer(self):
        csv_path = self.write_csv(
            "orders.csv",
            "店铺名称,订单编号,商品ID,子订单编号,付款时间,购买数量,商品实付金额\n"
            f"{SHOP},{ORDER},{ITEM},S1,2026-12-17 09:42:51,2,80\n"
            f"{SHOP},{ORDER},{ITEM},S2,2026-12-17 09:42:51,1,20\n",
        )
        os.environ["MIAO_QIANNIU_ORDER_EXPORT"] = str(csv_path)
        with patch.object(qo, "_open_session", side_effect=qo._LiveUnavailable("实时查询不可用")):
            result = sp.lookup_order(self.db_path, {"shop": SHOP, "order_id": ORDER})
        self.assertEqual(len(result["items"]), 1)
        self.assertEqual(result["items"][0]["amount"], 100)
        self.assertEqual(result["items"][0]["units"], 3)

    def test_export_same_item_without_sub_order_ids_is_not_stacked(self):
        csv_path = self.write_csv(
            "orders.csv",
            "店铺名称,订单编号,商品ID,付款时间,购买数量,商品实付金额\n"
            f"{SHOP},{ORDER},{ITEM},2026-12-17 09:42:51,2,80\n"
            f"{SHOP},{ORDER},{ITEM},2026-12-17 09:42:51,1,20\n",
        )
        os.environ["MIAO_QIANNIU_ORDER_EXPORT"] = str(csv_path)
        with patch.object(qo, "_open_session", side_effect=qo._LiveUnavailable("实时查询不可用")):
            with self.assertRaises(qo.LookupUnavailable):
                qo.lookup_order(self.db_path, SHOP, ORDER)

    def test_no_export_and_no_live_returns_friendly_error(self):
        with patch.object(qo, "_open_session", side_effect=qo._LiveUnavailable("未找到 Chrome 的千牛登录")):
            with self.assertRaises(qo.LookupUnavailable) as ctx:
                qo.lookup_order(self.db_path, SHOP, ORDER)
        self.assertIsInstance(ctx.exception, RuntimeError)
        self.assertIn("未找到 Chrome 的千牛登录", str(ctx.exception))


class PageImportTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp_path = Path(tmp.name)
        self.db_path = self.tmp_path / "miao.sqlite3"
        with db.write_connection(self.db_path) as conn:
            schema.ensure_miao_schema(conn)
        self._env = patch.dict(os.environ, {}, clear=False)
        self._env.start()
        self.addCleanup(self._env.stop)
        for key in (
            "MIAO_QIANNIU_ORDER_EXPORT",
            "MIAO_QIANNIU_EXPORT_FILE",
            "MIAO_QIANNIU_EXPORT_DIR",
        ):
            os.environ.pop(key, None)

    def page_payload(
        self,
        *,
        shop=SHOP,
        order_id=ORDER,
        order=None,
        detail=None,
        snapshots=None,
    ):
        return {
            "schema": qpi.PAGE_IMPORT_SCHEMA,
            "captured_at": "2026-12-17T12:00:00+08:00",
            "order_id": order_id,
            "shop": shop,
            "order": order if order is not None else order_payload(order_id),
            "detail": detail if detail is not None else detail_payload(order_id),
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

    def write_import(self, payload, name="qianniu-order.json"):
        path = self.tmp_path / name
        path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        os.environ["MIAO_QIANNIU_ORDER_EXPORT"] = str(path)
        return path

    def lookup(self, shop=SHOP, order_id=ORDER):
        with patch.object(qo, "_open_session", side_effect=qo._LiveUnavailable("实时查询不可用")):
            return qo.lookup_order(self.db_path, shop, order_id)

    def test_page_import_returns_contract_fields_and_drops_buyer_data(self):
        payload = self.page_payload()
        payload["order"]["buyer"] = {"nick": "PRIVATE_BUYER", "phone": "13800000000"}
        payload["detail"]["mainOrder"]["buyer"] = {"nick": "PRIVATE_BUYER", "address": "PRIVATE_ADDRESS"}
        self.write_import(payload)
        result = self.lookup()
        self.assertEqual(result, {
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
        encoded = json.dumps(result, ensure_ascii=False)
        for secret in ("PRIVATE_BUYER", "PRIVATE_ADDRESS", "13800000000"):
            self.assertNotIn(secret, encoded)

    def test_page_import_and_preview_never_return_buyer_tag(self):
        payload = self.page_payload()
        payload["order"]["buyer"] = {
            "encodeId": "ENC_IMPORT_BUYER", "nick": "PRIVATE_BUYER",
        }
        payload["detail"]["mainOrder"]["buyer"] = {
            "encodeId": "ENC_IMPORT_BUYER", "nick": "PRIVATE_BUYER",
        }
        preview = qo.preview_snapshot(SHOP, ORDER, payload)
        self.assertNotIn("buyer_tag", preview)
        self.assertNotIn("ENC_IMPORT_BUYER", json.dumps(preview, ensure_ascii=False))
        self.write_import(payload)
        result = self.lookup()
        self.assertNotIn("buyer_tag", result)
        encoded = json.dumps(result, ensure_ascii=False)
        for secret in ("ENC_IMPORT_BUYER", "PRIVATE_BUYER", "buyer"):
            self.assertNotIn(secret, encoded)

    def same_item_page_payload(self, *, snapshots=None, detail_fee=None, order=None, detail=None):
        if order is None or detail is None:
            order, detail = same_item_order_payload(item_id=None)
        detail["mainOrder"]["subOrders"] = list(reversed(detail["mainOrder"]["subOrders"]))
        if detail_fee is not None:
            detail["mainOrder"]["payInfo"] = {"actualFee": detail_fee}
        if snapshots is None:
            snapshots = {
                sid: {
                    "item_id": ITEM_REAL,
                    "trade_id": sid,
                    "order_id": ORDER_REAL,
                    "source": "itemSnapDO",
                }
                for sid in (SUB_REAL_1, SUB_REAL_2)
            }
        return self.page_payload(
            order=order,
            detail=detail,
            snapshots=snapshots,
            order_id=ORDER_REAL,
        )

    def test_page_import_merges_same_item_suborders_with_parent_fee_once(self):
        payload = self.same_item_page_payload()
        expected = {
            "shop": SHOP,
            "order_id": ORDER_REAL,
            "items": [{
                "item_id": ITEM_REAL,
                "title": "同款商品",
                "sku": "白色",
                "paid_at": "2026-12-17T09:42",
                "amount": 328.54,
                "units": 2,
            }],
        }
        self.assertEqual(qo.preview_snapshot(SHOP, ORDER_REAL, payload), expected)
        self.write_import(payload)
        self.assertEqual(self.lookup(order_id=ORDER_REAL), expected)

    def test_page_import_same_item_different_or_missing_id_stays_blank(self):
        payload = self.same_item_page_payload(snapshots={
            SUB_REAL_1: {
                "item_id": ITEM_REAL,
                "trade_id": SUB_REAL_1,
                "order_id": ORDER_REAL,
                "source": "itemSnapDO",
            },
            SUB_REAL_2: {
                "item_id": ITEM_2,
                "trade_id": SUB_REAL_2,
                "order_id": ORDER_REAL,
                "source": "itemSnapDO",
            },
        })
        result = qo.preview_snapshot(SHOP, ORDER_REAL, payload)
        self.assertEqual([item["item_id"] for item in result["items"]], [ITEM_REAL, ITEM_2])
        self.assertEqual([item["amount"] for item in result["items"]], [None, None])
        self.assertEqual([item["units"] for item in result["items"]], [1, 1])

        payload = self.same_item_page_payload(snapshots={
            SUB_REAL_1: {
                "item_id": ITEM_REAL,
                "trade_id": SUB_REAL_1,
                "order_id": ORDER_REAL,
                "source": "itemSnapDO",
            },
        })
        result = qo.preview_snapshot(SHOP, ORDER_REAL, payload)
        self.assertEqual([item["item_id"] for item in result["items"]], [ITEM_REAL, None])
        self.assertEqual([item["amount"] for item in result["items"]], [None, None])

    def test_page_import_same_item_conflicting_fees_stay_blank(self):
        payload = self.same_item_page_payload(detail_fee="300.00")
        result = qo.preview_snapshot(SHOP, ORDER_REAL, payload)
        self.assertEqual([item["item_id"] for item in result["items"]], [ITEM_REAL, ITEM_REAL])
        self.assertEqual([item["amount"] for item in result["items"]], [None, None])
        self.assertEqual([item["units"] for item in result["items"]], [1, 1])

    def test_page_import_same_item_unaccounted_suborders_keep_parent_fee_blank(self):
        payload = self.same_item_page_payload()
        extra = detail_payload(trade_id=SUB_REAL_2)["mainOrder"]["subOrders"][0]
        extra.pop("idStr", None)
        extra["itemInfo"]["itemId"] = ITEM_2
        payload["detail"]["mainOrder"]["subOrders"].append(extra)
        result = qo.preview_snapshot(SHOP, ORDER_REAL, payload)
        self.assertEqual(
            [(item["item_id"], item["amount"], item["units"]) for item in result["items"]],
            [(ITEM_REAL, None, 1), (ITEM_REAL, None, 1)],
        )

        payload = self.same_item_page_payload()
        payload["order"]["subOrders"][1].pop("idStr", None)
        payload["order"]["subOrders"][1]["itemInfo"]["itemId"] = ITEM_REAL
        extra = detail_payload(trade_id="5127467979613004204")["mainOrder"]["subOrders"][0]
        extra["itemInfo"]["itemId"] = ITEM_2
        payload["detail"]["mainOrder"]["subOrders"].append(extra)
        result = qo.preview_snapshot(SHOP, ORDER_REAL, payload)
        self.assertEqual(
            [(item["item_id"], item["amount"], item["units"]) for item in result["items"]],
            [(ITEM_REAL, None, 1), (ITEM_REAL, None, 1)],
        )

    def test_page_import_uses_snapshot_item_id_only_when_verified(self):
        self.write_import(self.page_payload(snapshots={}))
        self.assertIsNone(self.lookup()["items"][0]["item_id"])

        self.write_import(self.page_payload(snapshots={
            ORDER: {
                "item_id": ITEM,
                "trade_id": ORDER,
                "order_id": ORDER,
                "source": "itemSnapDO",
            },
        }), name="good-snapshot.json")
        self.assertEqual(self.lookup()["items"][0]["item_id"], ITEM)

        self.write_import(self.page_payload(snapshots={
            ORDER: {"itemId": ITEM, "tradeId": ORDER},
        }), name="alias-snapshot.json")
        self.assertEqual(self.lookup()["items"][0]["item_id"], ITEM)

        for label, entry in (
            ("old-string", ITEM),
            ("url", {
                "item_id": "https://example.invalid/item.htm?id=111111",
                "trade_id": ORDER,
                "source": "itemSnapDO",
            }),
            ("wrong-trade", {"item_id": ITEM, "trade_id": ORDER_OLD, "source": "itemSnapDO"}),
            ("wrong-order", {
                "item_id": ITEM,
                "trade_id": ORDER,
                "order_id": ORDER_OLD,
                "source": "itemSnapDO",
            }),
            ("missing-trade", {"item_id": ITEM}),
            ("bad-source", {"item_id": ITEM, "trade_id": ORDER, "source": "recommended"}),
        ):
            with self.subTest(case=label):
                self.write_import(self.page_payload(snapshots={ORDER: entry}), name=f"{label}.json")
                with self.assertRaises(qo.LookupUnavailable):
                    self.lookup()

    def test_page_import_root_shop_mismatch_is_identity_error(self):
        self.write_import(self.page_payload(shop=OTHER_SHOP))
        with self.assertRaises(qo.OrderIdentityError):
            self.lookup()

    def test_page_import_detail_seller_mismatch_is_identity_error(self):
        self.write_import(self.page_payload(detail=detail_payload(seller=OTHER_SHOP)))
        with self.assertRaises(qo.OrderIdentityError):
            self.lookup()

    def test_page_import_detail_order_id_mismatch_is_identity_error(self):
        self.write_import(self.page_payload(detail=detail_payload(order_id=ORDER_OLD)))
        with self.assertRaises(qo.OrderIdentityError):
            self.lookup()

    def test_page_import_list_order_id_mismatch_is_identity_error(self):
        payload = self.page_payload()
        payload["order"]["id"] = ORDER_OLD
        payload["order"]["payInfo"]["actualFee"] = "999"
        payload["detail"]["mainOrder"]["payInfo"] = {}
        self.write_import(payload)
        with self.assertRaises(qo.OrderIdentityError):
            self.lookup()
        with self.assertRaises(qo.OrderIdentityError):
            qo.preview_snapshot(SHOP, ORDER, payload)

        payload = self.page_payload()
        payload["order"]["orderInfo"]["id"] = ORDER_OLD
        with self.assertRaises(qo.OrderIdentityError):
            qo.preview_snapshot(SHOP, ORDER, payload)

        payload = self.page_payload()
        payload["order"]["orderInfo"] = {"lines": [{"type": "line", "content": [
            {"type": "namevalue", "value": {"name": "订单编号:", "value": ORDER_OLD}},
        ]}]}
        with self.assertRaises(qo.OrderIdentityError):
            qo.preview_snapshot(SHOP, ORDER, payload)

    def test_page_import_missing_list_order_id_is_unavailable(self):
        payload = self.page_payload()
        payload["order"].pop("id", None)
        payload["order"].pop("orderInfo", None)
        self.write_import(payload)
        with self.assertRaises(qo.LookupUnavailable):
            self.lookup()
        with self.assertRaises(qo.LookupUnavailable):
            qo.preview_snapshot(SHOP, ORDER, payload)

    def test_page_import_missing_identity_is_unavailable(self):
        detail = detail_payload()
        del detail["mainOrder"]["seller"]
        self.write_import(self.page_payload(detail=detail))
        with self.assertRaises(qo.LookupUnavailable):
            self.lookup()

        detail = detail_payload()
        detail["mainOrder"].pop("orderInfo", None)
        self.write_import(self.page_payload(detail=detail), name="missing-order-id.json")
        with self.assertRaises(qo.LookupUnavailable):
            self.lookup()

    def test_page_import_deadline_or_pending_or_conflict_returns_no_items(self):
        detail = detail_payload(paid_time=None)
        detail["mainOrder"]["orderInfo"] = {"lines": [{"type": "line", "content": [
            {"type": "namevalue", "value": {"name": "订单编号:", "value": ORDER}},
            {"type": "namevalue", "value": {"name": "最迟付款时间:", "value": "2026-12-01 10:00"}},
        ]}]}
        detail["orderBar"]["nodes"] = [{"date": CREATE_TIME, "text": "买家下单"}]
        self.write_import(self.page_payload(detail=detail), name="deadline.json")
        self.assertEqual(self.lookup()["items"], [])

        detail = detail_payload()
        detail["mainOrder"]["statusInfo"] = {"text": "订单状态: 等待买家付款"}
        self.write_import(self.page_payload(detail=detail), name="pending.json")
        self.assertEqual(self.lookup()["items"], [])

        detail = detail_payload()
        detail["orderBar"]["nodes"][1]["date"] = "2026-12-17 09:43:51"
        self.write_import(self.page_payload(detail=detail), name="conflict.json")
        self.assertEqual(self.lookup()["items"], [])

    def test_page_import_malformed_or_unknown_schema_is_unavailable(self):
        path = self.tmp_path / "broken.json"
        path.write_text("{not json", encoding="utf-8")
        os.environ["MIAO_QIANNIU_ORDER_EXPORT"] = str(path)
        with self.assertRaises(qo.LookupUnavailable) as ctx:
            self.lookup()
        self.assertIn("格式", str(ctx.exception))

        payload = self.page_payload()
        payload["schema"] = "unknown.v1"
        self.write_import(payload, name="unknown-schema.json")
        with self.assertRaises(qo.LookupUnavailable):
            self.lookup()

    def test_page_import_default_directory_next_to_db_is_searched(self):
        export_dir = self.tmp_path / "qianniu_exports"
        export_dir.mkdir()
        payload = self.page_payload()
        (export_dir / "qianniu-order.json").write_text(
            json.dumps(payload, ensure_ascii=False),
            encoding="utf-8",
        )
        result = self.lookup()
        self.assertEqual(result["items"][0]["item_id"], ITEM)

    def test_live_identity_conflict_never_falls_back_to_page_import(self):
        self.write_import(self.page_payload())
        session = FakeSession(detail=detail_payload(seller=OTHER_SHOP))
        with patch.object(qo, "_open_session", return_value=session):
            with self.assertRaises(qo.OrderIdentityError):
                qo.lookup_order(self.db_path, SHOP, ORDER)

    def test_page_import_for_other_order_is_not_used(self):
        self.write_import(self.page_payload(
            order_id=ORDER_OLD,
            order=order_payload(ORDER_OLD),
            detail=detail_payload(ORDER_OLD),
            snapshots={ORDER_OLD: {
                "item_id": ITEM,
                "trade_id": ORDER_OLD,
                "order_id": ORDER_OLD,
                "source": "itemSnapDO",
            }},
        ))
        session = FakeSession(list_payloads=[list_payload()])
        with patch.object(qo, "_open_session", return_value=session):
            with self.assertRaises(qo.OrderNotFound):
                qo.lookup_order(self.db_path, SHOP, ORDER)

    def test_preview_snapshot_matches_lookup_and_never_touches_network_or_disk(self):
        payload = self.page_payload()
        payload["order"]["buyer"] = {"nick": "PRIVATE_BUYER", "phone": "13800000000"}
        payload["detail"]["mainOrder"]["buyer"] = {"nick": "PRIVATE_BUYER"}
        before = copy.deepcopy(payload)
        with (
            patch.object(qo, "_open_session", side_effect=AssertionError("network")),
            patch.object(qo, "_read_page_import", side_effect=AssertionError("disk")),
            patch("builtins.open", side_effect=AssertionError("disk")),
            patch("socket.socket", side_effect=AssertionError("network")),
        ):
            result = qo.preview_snapshot(f" {SHOP} ", f" {ORDER} ", payload)
        self.assertEqual(payload, before)
        self.assertEqual(result, {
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

    def test_preview_snapshot_rejects_invalid_inputs_without_io(self):
        with patch("builtins.open", side_effect=AssertionError("disk")):
            for bad in (None, [], "path", Path("/tmp/qianniu.json")):
                with self.subTest(bad=type(bad).__name__):
                    with self.assertRaises(qo.LookupUnavailable):
                        qo.preview_snapshot(SHOP, ORDER, bad)
            payload = self.page_payload()
            payload.pop("schema")
            with self.assertRaises(qo.LookupUnavailable):
                qo.preview_snapshot(SHOP, ORDER, payload)
            payload = self.page_payload()
            payload["schema"] = "unknown.v1"
            with self.assertRaises(qo.LookupUnavailable):
                qo.preview_snapshot(SHOP, ORDER, payload)
            for key in ("order_id", "shop"):
                payload = self.page_payload()
                payload.pop(key)
                with self.subTest(missing=key):
                    with self.assertRaises(qo.LookupUnavailable):
                        qo.preview_snapshot(SHOP, ORDER, payload)
            payload = self.page_payload()
            with self.assertRaises(ValueError):
                qo.preview_snapshot("", ORDER, payload)
            with self.assertRaises(ValueError):
                qo.preview_snapshot(SHOP, "bad id!", payload)

    def test_preview_snapshot_identity_conflicts_are_identity_errors(self):
        cases = []
        payload = self.page_payload()
        payload["shop"] = OTHER_SHOP
        cases.append(("root-shop", payload))
        payload = self.page_payload()
        payload["order_id"] = ORDER_OLD
        cases.append(("root-order", payload))
        cases.append(("detail-seller", self.page_payload(detail=detail_payload(seller=OTHER_SHOP))))
        cases.append(("detail-order", self.page_payload(detail=detail_payload(order_id=ORDER_OLD))))
        for label, payload in cases:
            with self.subTest(case=label):
                with self.assertRaises(qo.OrderIdentityError):
                    qo.preview_snapshot(SHOP, ORDER, payload)

    def test_preview_snapshot_missing_identity_and_structure_is_unavailable(self):
        detail = detail_payload()
        del detail["mainOrder"]["seller"]
        with self.assertRaises(qo.LookupUnavailable):
            qo.preview_snapshot(SHOP, ORDER, self.page_payload(detail=detail))
        detail = detail_payload()
        detail["mainOrder"].pop("orderInfo", None)
        with self.assertRaises(qo.LookupUnavailable):
            qo.preview_snapshot(SHOP, ORDER, self.page_payload(detail=detail))
        payload = self.page_payload()
        payload.pop("order")
        with self.assertRaises(qo.LookupUnavailable):
            qo.preview_snapshot(SHOP, ORDER, payload)
        payload = self.page_payload()
        payload["detail"] = {}
        with self.assertRaises(qo.LookupUnavailable):
            qo.preview_snapshot(SHOP, ORDER, payload)
        payload = self.page_payload()
        payload["snapshots"] = []
        with self.assertRaises(qo.LookupUnavailable):
            qo.preview_snapshot(SHOP, ORDER, payload)

    def test_preview_snapshot_payment_and_dedupe_rules_match_page_import(self):
        detail = detail_payload(paid_time=None)
        detail["mainOrder"]["orderInfo"] = {"lines": [{"type": "line", "content": [
            {"type": "namevalue", "value": {"name": "订单编号:", "value": ORDER}},
            {"type": "namevalue", "value": {"name": "最迟付款时间:", "value": "2026-12-01 10:00"}},
        ]}]}
        detail["orderBar"]["nodes"] = [{"date": CREATE_TIME, "text": "买家下单"}]
        self.assertEqual(
            qo.preview_snapshot(SHOP, ORDER, self.page_payload(detail=detail))["items"],
            [],
        )
        detail = detail_payload()
        detail["mainOrder"]["statusInfo"] = {"text": "订单状态: 等待买家付款"}
        self.assertEqual(
            qo.preview_snapshot(SHOP, ORDER, self.page_payload(detail=detail))["items"],
            [],
        )
        detail = detail_payload()
        detail["orderBar"]["nodes"][1]["date"] = "2026-12-17 09:43:51"
        self.assertEqual(
            qo.preview_snapshot(SHOP, ORDER, self.page_payload(detail=detail))["items"],
            [],
        )
        order = order_payload()
        order["subOrders"].append(dict(order["subOrders"][0]))
        detail = detail_payload()
        detail["mainOrder"]["subOrders"].append(dict(detail["mainOrder"]["subOrders"][0]))
        result = qo.preview_snapshot(
            SHOP, ORDER, self.page_payload(order=order, detail=detail),
        )
        self.assertEqual(len(result["items"]), 1)
        self.assertEqual(result["items"][0]["units"], 1)
        detail = detail_payload()
        duplicate = dict(detail["mainOrder"]["subOrders"][0])
        duplicate["quantity"] = "2"
        detail["mainOrder"]["subOrders"].append(duplicate)
        with self.assertRaises(qo.LookupUnavailable):
            qo.preview_snapshot(SHOP, ORDER, self.page_payload(detail=detail))

    def test_preview_snapshot_rejects_untrusted_snapshot_without_request(self):
        payload = self.page_payload(snapshots={
            ORDER: "https://example.invalid/item.htm?id=111111",
        })
        with (
            patch.object(qo, "_open_session", side_effect=AssertionError("network")),
            patch("socket.socket", side_effect=AssertionError("network")),
        ):
            with self.assertRaises(qo.LookupUnavailable):
                qo.preview_snapshot(SHOP, ORDER, payload)

    def test_snapshot_html_parser_accepts_escaped_embedded_json(self):
        html = (
            'var data = JSON.parse(\'{\\"baseSnapDO\\":{\\"gsnapshot\\":\\"\\\\/\\\\/gsnapshot.alicdn.com\\"},'
            '\\"itemSnapDO\\":{\\"itemId\\":1103152902343,\\"invoice\\":\\"\\u6709\\"}}\');'
        )
        self.assertEqual(qo._item_id_from_snapshot_html(html), "1103152902343")
        self.assertIsNone(qo._item_id_from_snapshot_html("<html>没有商品</html>"))
        self.assertIsNone(qo._item_id_from_snapshot_html(
            '<script>recommended={"itemId":"333333"};</script>'
        ))

    def test_bookmarklet_is_fixed_readonly_and_never_exports_credentials(self):
        bookmarklet = qpi.bookmarklet()
        self.assertEqual(qpi.build_bookmarklet(), bookmarklet)
        self.assertTrue(bookmarklet.startswith("javascript:"))
        for endpoint in (
            "trade/itemlist/asyncSold.htm",
            "detail/orderDetailQianNiu.htm",
            "trade/detail/tradeSnap.htm",
        ):
            self.assertIn(endpoint, bookmarklet)
        hosts = set(re.findall(r"https://[^\"'/]+", bookmarklet))
        self.assertEqual(hosts, {"https://qn.taobao.com", "https://trade.taobao.com"})
        for forbidden in (
            "document.cookie",
            "localStorage",
            "chrome.",
            "eval(",
            "new Function",
            "http://",
        ):
            self.assertNotIn(forbidden, bookmarklet)
        self.assertIn("credentials: \"include\"", bookmarklet)
        self.assertIn("TextDecoder(\"gbk\")", bookmarklet)
        self.assertIn("location.pathname.replace", bookmarklet)
        self.assertIn("订单列表与详情的店铺信息不一致，已停止导出。", bookmarklet)
        self.assertIn("订单列表订单号与查询订单号不一致，已停止导出。", bookmarklet)
        self.assertIn("订单详情订单号与查询订单号不一致，已停止导出。", bookmarklet)
        self.assertNotIn("shop = nick(main) || nick(order)", bookmarklet)
        self.assertNotIn("if (!match) match = html.match(/itemId", bookmarklet)
        self.assertNotIn("slice(idx, idx + 12000)", bookmarklet)
        self.assertNotIn("blockHasId", bookmarklet)
        self.assertIn("JSON.parse(decodeJsString(raw))", bookmarklet)
        self.assertEqual(bookmarklet.count("redirect: \"error\""), 3)

    def test_bookmarklet_rejects_seller_conflict_and_unbound_snapshots(self):
        node = os.environ.get("QA_NODE") or shutil.which("node")
        if not node:
            self.skipTest("node is required to execute bookmarklet regression")
        bookmarklet = qpi.bookmarklet()
        self.assertTrue(bookmarklet.startswith("javascript:"))
        js_path = self.tmp_path / "bookmarklet.js"
        js_path.write_text(bookmarklet[len("javascript:"):], encoding="utf-8")
        harness_path = self.tmp_path / "bookmarklet_harness.cjs"
        harness_path.write_text(_BOOKMARKLET_HARNESS, encoding="utf-8")
        proc = subprocess.run(
            [node, str(harness_path), str(js_path)],
            capture_output=True,
            text=True,
            timeout=10,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        results = json.loads(proc.stdout)

        for name in (
            "valid_single",
            "valid_multi",
            "no_list_seller",
            "direct_tradeid",
            "valid_escaped",
        ):
            with self.subTest(case=name):
                result = results[name]
                self.assertIsNotNone(result["payload"], result["alerts"])
                for call in result["calls"]:
                    self.assertEqual(call["redirect"], "error")
                snapshots = result["payload"]["snapshots"]
                self.assertEqual(len(snapshots), 1)
                entry = next(iter(snapshots.values()))
                self.assertEqual(entry["item_id"], "111111")
                self.assertEqual(entry["source"], "itemSnapDO")
                self.assertEqual(entry["trade_id"], next(iter(snapshots)))
                encoded = json.dumps(result["payload"])
                self.assertNotIn("BUYER_SENTINEL", encoded)
                self.assertNotIn("ADDRESS_SENTINEL", encoded)

        self.assertEqual(
            results["valid_single"]["payload"]["order"]["seller"],
            {"nick": "SHOP_A"},
        )
        self.assertEqual(results["valid_single"]["payload"]["shop"], "SHOP_A")
        self.assertEqual(
            results["valid_single"]["payload"]["detail"]["mainOrder"]["seller"],
            {"nick": "SHOP_A"},
        )
        self.assertIsNone(results["no_list_seller"]["payload"]["order"]["seller"])
        self.assertEqual(results["no_list_seller"]["payload"]["shop"], "SHOP_A")
        self.assertEqual(
            results["no_list_seller"]["payload"]["detail"]["mainOrder"]["seller"],
            {"nick": "SHOP_A"},
        )
        self.assertEqual(
            results["valid_multi"]["payload"]["snapshots"]["123456789002"]["order_id"],
            "123456789001",
        )

        conflict = results["seller_conflict"]
        self.assertIsNone(conflict["payload"])
        self.assertEqual(len(conflict["calls"]), 2)
        self.assertFalse(any("tradeSnap" in call["url"] for call in conflict["calls"]))
        self.assertTrue(any("不一致" in alert for alert in conflict["alerts"]))

        wrong_trade = results["wrong_trade"]
        self.assertEqual(wrong_trade["payload"]["snapshots"], {})
        snapshot_calls = [call for call in wrong_trade["calls"] if "tradeSnap" in call["url"]]
        self.assertEqual(len(snapshot_calls), 1)
        self.assertIn("tradeID=123456789002", snapshot_calls[0]["url"])
        self.assertNotIn("123456789999", snapshot_calls[0]["url"])
        self.assertEqual(results["wrong_response"]["payload"]["snapshots"], {})
        self.assertEqual(results["multi_no_response_url"]["payload"]["snapshots"], {})
        self.assertEqual(results["generic_item"]["payload"]["snapshots"], {})
        self.assertEqual(results["neighbor_object"]["payload"]["snapshots"], {})
        self.assertEqual(results["conflicting_ids"]["payload"]["snapshots"], {})

        wrong_location = results["wrong_location"]
        self.assertIsNone(wrong_location["payload"])
        self.assertEqual(wrong_location["calls"], [])
        self.assertTrue(any("已卖出订单页面" in alert for alert in wrong_location["alerts"]))

        list_conflict = results["list_id_conflict"]
        self.assertIsNone(list_conflict["payload"])
        self.assertEqual(len(list_conflict["calls"]), 1)
        self.assertTrue(any("订单列表订单号" in alert for alert in list_conflict["alerts"]))
        detail_conflict = results["detail_id_conflict"]
        self.assertIsNone(detail_conflict["payload"])
        self.assertEqual(len(detail_conflict["calls"]), 2)
        self.assertTrue(any("订单详情订单号" in alert for alert in detail_conflict["alerts"]))


_BOOKMARKLET_HARNESS = r"""
const fs = require("fs");
const vm = require("vm");
const code = fs.readFileSync(process.argv[2], "utf8");
const ascii = obj => JSON.stringify(obj).replace(
  /[^\x00-\x7F]/g,
  ch => "\\u" + ch.charCodeAt(0).toString(16).padStart(4, "0")
);

async function run(cfg) {
  const orderId = cfg.orderId || "123456789001";
  const subId = cfg.subId || orderId;
  const calls = [];
  const alerts = [];
  let blob = null;
  class MockURL extends URL {
    static createObjectURL(x) { blob = x; return "blob:local"; }
    static revokeObjectURL() {}
  }
  const sub = {
    idStr: subId,
    quantity: 2,
    itemInfo: { title: "fixture", skuText: [], itemUrl: cfg.itemUrl || "" }
  };
  const order = {
    id: orderId,
    payInfo: { actualFee: 100 },
    subOrders: [sub],
    buyer: { nick: "BUYER_SENTINEL" }
  };
  if (cfg.listSeller) order.seller = { nick: cfg.listSeller };
  if (cfg.listOrderId !== undefined) order.id = cfg.listOrderId;
  if (cfg.listOrderInfoId !== undefined) order.orderInfo = { id: cfg.listOrderInfoId };
  const detail = {
    mainOrder: {
      seller: { nick: cfg.detailSeller || "SHOP_A" },
      payInfo: { actualFee: 100 },
      subOrders: [sub],
      orderInfo: [
        { name: "订单号", value: cfg.detailOrderId || orderId },
        { name: "付款时间", value: "2026-12-01 10:35" }
      ],
      buyer: { address: "ADDRESS_SENTINEL" }
    },
    orderBar: { nodes: [{ text: "买家付款", date: "2026-12-01 10:35:00" }] }
  };
  const ctx = {
    location: {
      origin: "https://qn.taobao.com",
      pathname: cfg.pathname || "/home.htm/trade-platform/tp/sold"
    },
    prompt: () => orderId,
    alert: x => alerts.push(String(x)),
    URL: MockURL,
    URLSearchParams,
    TextDecoder,
    Blob,
    fetch: async (url, options) => {
      const u = String(url);
      calls.push({
        url: u,
        method: (options && options.method) || "GET",
        redirect: (options && options.redirect) || "default"
      });
      let text = "";
      let responseUrl;
      if (u.includes("asyncSold")) {
        text = ascii({ mainOrders: [order] });
      } else if (u.includes("orderDetail")) {
        text = ascii(detail);
      } else {
        text = cfg.snapshotHtml || "";
        if (cfg.responseUrl === "request") responseUrl = u;
        else if (cfg.responseUrl) responseUrl = cfg.responseUrl;
      }
      return { ok: true, url: responseUrl, arrayBuffer: async () => Buffer.from(text) };
    },
    document: {
      createElement: () => ({ click() {}, remove() {} }),
      body: { appendChild() {} }
    },
    setTimeout: () => 0
  };
  await vm.runInNewContext(code, ctx, { timeout: 1000 });
  let payload = null;
  if (blob) payload = JSON.parse(await blob.text());
  return { alerts, calls, payload };
}

(async () => {
  const snap = '<script>itemSnapDO={"itemId":"111111","shopDetailUrl":"//trade.taobao.com/trade/json/asyncShopDetail.htm?biz_order_id=123456789001"};</script>';
  const directSnap = '<script>itemSnapDO={"tradeID":"123456789001","itemId":"111111"};</script>';
  const embedded = JSON.stringify({
    itemSnapDO: {
      itemId: "111111",
      shopDetailUrl: "//trade.taobao.com/trade/json/asyncShopDetail.htm?biz_order_id=123456789001"
    }
  });
  const escapedSnap = "<script>var data = JSON.parse('" +
    embedded.replace(/\\/g, "\\\\").replace(/'/g, "\\'").replace(/"/g, '\\"') +
    "');</script>";
  const out = {};
  out.valid_single = await run({ listSeller: "SHOP_A", detailSeller: "SHOP_A", snapshotHtml: snap });
  out.valid_multi = await run({ subId: "123456789002", listSeller: "SHOP_A", detailSeller: "SHOP_A", snapshotHtml: snap, responseUrl: "request" });
  out.direct_tradeid = await run({ listSeller: "SHOP_A", detailSeller: "SHOP_A", snapshotHtml: directSnap });
  out.valid_escaped = await run({ listSeller: "SHOP_A", detailSeller: "SHOP_A", snapshotHtml: escapedSnap });
  out.seller_conflict = await run({ listSeller: "SHOP_A", detailSeller: "SHOP_B", snapshotHtml: snap });
  out.wrong_trade = await run({
    subId: "123456789002",
    listSeller: "SHOP_A",
    detailSeller: "SHOP_A",
    itemUrl: "https://trade.taobao.com/trade/detail/tradeSnap.htm?tradeID=123456789999",
    snapshotHtml: '<script>itemSnapDO={"itemId":"222222"};</script>'
  });
  out.wrong_response = await run({
    subId: "123456789002",
    listSeller: "SHOP_A",
    detailSeller: "SHOP_A",
    snapshotHtml: snap,
    responseUrl: "https://trade.taobao.com/trade/detail/tradeSnap.htm?tradeID=123456789999&snapShot=true"
  });
  out.multi_no_response_url = await run({
    subId: "123456789002",
    listSeller: "SHOP_A",
    detailSeller: "SHOP_A",
    snapshotHtml: snap
  });
  out.generic_item = await run({
    listSeller: "SHOP_A",
    detailSeller: "SHOP_A",
    snapshotHtml: '<script>recommended={"itemId":"333333"};</script>'
  });
  out.neighbor_object = await run({
    subId: "123456789002",
    listSeller: "SHOP_A",
    detailSeller: "SHOP_A",
    snapshotHtml: '<script>itemSnapDO={"tradeID":"123456789999","itemId":"222222"};</script><script>related={"tradeID":"123456789002","itemId":"111111"};</script>'
  });
  out.conflicting_ids = await run({
    listSeller: "SHOP_A",
    detailSeller: "SHOP_A",
    snapshotHtml: '<script>itemSnapDO={"tradeID":"123456789001","itemId":"111111","bizOrderId":"123456789999"};</script>'
  });
  out.list_id_conflict = await run({
    listSeller: "SHOP_A",
    detailSeller: "SHOP_A",
    snapshotHtml: snap,
    listOrderInfoId: "123456789999"
  });
  out.detail_id_conflict = await run({
    listSeller: "SHOP_A",
    detailSeller: "SHOP_A",
    snapshotHtml: snap,
    detailOrderId: "123456789999"
  });
  out.wrong_location = await run({
    listSeller: "SHOP_A",
    detailSeller: "SHOP_A",
    snapshotHtml: snap,
    pathname: "/other-qianniu-page"
  });
  out.no_list_seller = await run({ detailSeller: "SHOP_A", snapshotHtml: snap });
  process.stdout.write(JSON.stringify(out));
})().catch(err => { console.error(err); process.exit(1); });
"""


class _CookieSink:
    def __init__(self):
        self.set_calls = []

    def set(self, name, value, domain=None):
        self.set_calls.append((name, value, domain))


class _CookieSession(FakeSession):
    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.cookies = _CookieSink()


class _FakeShopManager:
    def __init__(
        self,
        *,
        wake=None,
        generation=((4321,), 9222),
        ensure_error=None,
        effective_binding="a1b2c3d4",
        attempt_result=None,
        attempt_error=None,
        attempt_hook=None,
    ):
        self.wake = wake if wake is not None else {"managed": True, "ready": True}
        self.generation = generation
        self.ensure_error = ensure_error
        self.effective_binding = effective_binding
        self.attempt_result = attempt_result
        self.attempt_error = attempt_error
        self.attempt_hook = attempt_hook
        self.attempt_calls = []
        self.ensure_calls = []
        self.mark_calls = 0

    def ensure_ready_for_collection(self, db_path):
        self.ensure_calls.append(Path(db_path))
        if self.ensure_error is not None:
            raise self.ensure_error
        return dict(self.wake) if isinstance(self.wake, dict) else self.wake

    def session_generation(self, db_path):
        return self.generation

    def _load_persisted_state(self, profile_dir):
        if not isinstance(self.generation, (tuple, list)) or not self.generation:
            return {}
        pids = self.generation[0] or ()
        port = self.generation[1] if len(self.generation) > 1 else 0
        pid = 0
        for candidate in pids:
            if isinstance(candidate, bool):
                continue
            try:
                value = int(candidate)
            except (TypeError, ValueError):
                continue
            if value > 0:
                pid = value
                break
        if pid and isinstance(port, int) and not isinstance(port, bool):
            return {"pid": pid, "debug_port": port}
        return {}

    def is_running(self, db_path):
        pids = self.generation[0] if isinstance(self.generation, (tuple, list)) and self.generation else ()
        return bool(pids)

    def get_effective_binding(self, db_path):
        return self.effective_binding

    def mark_activity(self):
        self.mark_calls += 1

    def attempt_autofill_relogin(self, db_path, *, save_vault=True):
        self.attempt_calls.append((Path(db_path), bool(save_vault)))
        if self.attempt_hook is not None:
            self.attempt_hook()
        if self.attempt_error is not None:
            raise self.attempt_error
        if self.attempt_result is None:
            return {"ok": True, "reason": "recovered"}
        if callable(self.attempt_result):
            return self.attempt_result()
        return dict(self.attempt_result)


class _LegacyShopManager:
    """Fake manager without session_generation, to test profile-port fallback."""

    def __init__(self):
        self.mark_calls = 0
        self.ensure_calls = []

    def ensure_ready_for_collection(self, db_path):
        self.ensure_calls.append(Path(db_path))
        return {"managed": True, "ready": True}

    def is_running(self, db_path):
        return True

    def get_effective_binding(self, db_path):
        return "a1b2c3d4"

    def mark_activity(self):
        self.mark_calls += 1


class _FakeCdpClient:
    instances = []
    result = {"cookies": []}

    def __init__(self, ws_url, *, timeout=10.0):
        self.ws_url = ws_url
        self.timeout = timeout
        self.calls = []
        self.__class__.instances.append(self)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def send(self, method, params=None, *, timeout=10.0):
        self.calls.append((method, params, timeout))
        return copy.deepcopy(self.__class__.result)


class ManagedShopBrowserTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.db_path = self.root / "miao.sqlite3"
        with db.write_connection(self.db_path) as conn:
            schema.ensure_miao_schema(conn)
        self._env = patch.dict(os.environ, {}, clear=False)
        self._env.start()
        self.addCleanup(self._env.stop)
        for key in (
            "MIAO_QIANNIU_ORDER_EXPORT",
            "MIAO_QIANNIU_EXPORT_FILE",
            "MIAO_QIANNIU_EXPORT_DIR",
        ):
            os.environ.pop(key, None)
        _FakeCdpClient.instances = []
        _FakeCdpClient.result = {"cookies": []}
        detect = patch.object(
            browser, "detect_profile_instance_id", return_value="a1b2c3d4"
        )
        detect.start()
        self.addCleanup(detect.stop)

    def _write_config(self, key, *, enabled=True, platform=None, bind_instance=""):
        payload = {
            "enabled": bool(enabled),
            "platform": platform if platform is not None else browser._platform_name(),
            "bind_instance": bind_instance,
        }
        with db.write_connection(self.db_path) as conn:
            conn.execute(
                "INSERT INTO miao_settings(key, value_json, updated_at) VALUES(?, ?, ?) "
                "ON CONFLICT(key) DO UPDATE SET value_json=excluded.value_json, updated_at=excluded.updated_at",
                (key, json.dumps(payload, ensure_ascii=False), "2026-12-26T00:00:00+08:00"),
            )

    def _write_raw_config(self, key, raw):
        with db.write_connection(self.db_path) as conn:
            conn.execute("PRAGMA ignore_check_constraints = ON")
            conn.execute(
                "INSERT INTO miao_settings(key, value_json, updated_at) VALUES(?, ?, ?) "
                "ON CONFLICT(key) DO UPDATE SET value_json=excluded.value_json, updated_at=excluded.updated_at",
                (key, raw, "2026-12-26T00:00:00+08:00"),
            )

    def _enable_shop_config(self, *, bind_instance="a1b2c3d4"):
        self._write_config(
            "managed_browser_config", enabled=True, bind_instance=bind_instance
        )

    def _valid_cdp_cookies(self):
        return [
            {"domain": ".taobao.com", "name": "unb", "value": "secret-unb", "path": "/"},
            {"domain": ".taobao.com", "name": "cookie2", "value": "secret-cookie2", "path": "/"},
            {"domain": ".tmall.com", "name": "_tb_token_", "value": "secret-token", "path": "/"},
        ]

    def test_managed_shop_config_is_read_only_from_shop_role(self):
        self.assertFalse(qms.is_managed_shop_browser(self.db_path))
        self._write_config("managed_buyer_browser_config", enabled=True)
        self.assertFalse(qms.is_managed_shop_browser(self.db_path))
        self._enable_shop_config()
        self.assertTrue(qms.is_managed_shop_browser(self.db_path))
        self._write_config("managed_browser_config", enabled=True, platform="plan9")
        self.assertFalse(qms.is_managed_shop_browser(self.db_path))
        self.assertFalse(qms.is_managed_shop_browser(":memory:"))
        self.assertFalse(qms.is_managed_shop_browser(None))

    def test_load_managed_cookies_uses_shop_manager_and_filters_domains(self):
        self._enable_shop_config()
        manager = _FakeShopManager()
        raw = self._valid_cdp_cookies() + [
            {"domain": "eviltaobao.com", "name": "unb", "value": "evil", "path": "/"},
            {"domain": "taobao.com.evil.example", "name": "cookie2", "value": "evil2", "path": "/"},
            {"domain": ".example.com", "name": "cookie2", "value": "other", "path": "/"},
        ]
        with patch.object(browser, "get_manager", return_value=manager) as get_manager, \
                patch.object(qms, "_fetch_cdp_cookies", return_value=raw):
            cookies = qms.load_managed_shop_cookies(self.db_path)
        self.assertEqual(get_manager.call_args.kwargs.get("role"), "shop")
        self.assertEqual(manager.ensure_calls, [])
        self.assertEqual(manager.mark_calls, 1)
        names = {(domain, name) for domain, name, _ in cookies}
        self.assertIn((".taobao.com", "unb"), names)
        self.assertIn((".taobao.com", "cookie2"), names)
        self.assertIn((".tmall.com", "_tb_token_"), names)
        self.assertNotIn(("eviltaobao.com", "unb"), names)
        self.assertNotIn(("taobao.com.evil.example", "cookie2"), names)
        self.assertNotIn((".example.com", "cookie2"), names)

    def test_load_managed_cookies_prompts_for_login_window_when_not_ready(self):
        self._enable_shop_config()
        cases = (
            (_FakeShopManager(generation=((), 9222)), "打开店铺登录窗"),
            (_FakeShopManager(generation=((), None)), "打开店铺登录窗"),
            (_FakeShopManager(generation=None), "打开店铺登录窗"),
            (_FakeShopManager(generation=((4321,), 0)), "打开店铺登录窗"),
            (_FakeShopManager(generation=((4321,), 22)), "打开店铺登录窗"),
        )
        for manager, expected in cases:
            with self.subTest(manager=manager), \
                    patch.object(browser, "get_manager", return_value=manager), \
                    patch.object(qms, "_fetch_cdp_cookies", side_effect=AssertionError("不应连接 CDP")):
                with self.assertRaises(qms.ManagedSessionError) as ctx:
                    qms.load_managed_shop_cookies(self.db_path)
            self.assertIn(expected, str(ctx.exception))
            self.assertEqual(manager.mark_calls, 0)
            self.assertEqual(manager.ensure_calls, [])

    def test_load_managed_cookies_requires_unb_and_cookie2(self):
        self._enable_shop_config()
        manager = _FakeShopManager()
        cases = (
            [{"domain": ".taobao.com", "name": "unb", "value": "secret-only-unb", "path": "/"}],
            [{"domain": ".taobao.com", "name": "cookie2", "value": "secret-only-cookie2", "path": "/"}],
            [{"domain": ".example.com", "name": "unb", "value": "secret-other", "path": "/"},
             {"domain": ".example.com", "name": "cookie2", "value": "secret-other2", "path": "/"}],
        )
        for raw in cases:
            with self.subTest(raw=raw), \
                    patch.object(browser, "get_manager", return_value=manager), \
                    patch.object(qms, "_fetch_cdp_cookies", return_value=raw):
                with self.assertRaises(qms.ManagedSessionError) as ctx:
                    qms.load_managed_shop_cookies(self.db_path)
            message = str(ctx.exception)
            self.assertIn("打开店铺登录窗", message)
            self.assertNotIn("secret", message)

    def test_load_managed_cookies_rejects_residual_devtools_port_without_state(self):
        self._enable_shop_config()
        manager = _LegacyShopManager()
        profile_dir = self.root / "shop-profile"
        profile_dir.mkdir()
        with patch.object(browser, "get_manager", return_value=manager), \
                patch.object(browser, "get_profile_dir", return_value=profile_dir) as get_profile_dir, \
                patch.object(browser, "_read_devtools_active_port", return_value=9222), \
                patch.object(qms, "_fetch_cdp_cookies",
                             side_effect=AssertionError("残留端口文件不应连接 CDP")) as fetch:
            with self.assertRaises(qms.ManagedSessionError) as ctx:
                qms.load_managed_shop_cookies(self.db_path)
        self.assertIn("打开店铺登录窗", str(ctx.exception))
        get_profile_dir.assert_called_once_with(self.db_path, role="shop")
        fetch.assert_not_called()
        self.assertEqual(manager.mark_calls, 0)
        self.assertEqual(manager.ensure_calls, [])

    def test_zero_pid_never_uses_residual_profile_port_or_wakes_browser(self):
        self._enable_shop_config()
        stopped = _FakeShopManager(generation=((), 9333))
        profile_dir = self.root / "shop-profile"
        with patch.object(browser, "get_manager", return_value=stopped), \
                patch.object(browser, "get_profile_dir", return_value=profile_dir), \
                patch.object(qms, "_profile_active_port",
                             side_effect=AssertionError("零 PID 不应读取残留端口")), \
                patch.object(qms, "_fetch_cdp_cookies", side_effect=AssertionError("不应连接 CDP")):
            with self.assertRaises(qms.ManagedSessionError) as ctx:
                qms.load_managed_shop_cookies(self.db_path)
        self.assertIn("打开店铺登录窗", str(ctx.exception))
        self.assertEqual(stopped.ensure_calls, [])

    def test_three_tuple_generation_preserves_profile_path_and_rejects_mismatch(self):
        self._enable_shop_config()
        profile_dir = self.root / "shop-profile"
        manager = _FakeShopManager(generation=((4321,), None, profile_dir))
        manager._load_persisted_state = (
            lambda path: {"pid": 4321, "debug_port": 9333}
        )
        manager._resolve_debug_port = (
            lambda path: (_ for _ in ()).throw(AssertionError("不应信任缓存"))
        )
        with patch.object(browser, "get_manager", return_value=manager), \
                patch.object(browser, "get_profile_dir", return_value=profile_dir), \
                patch.object(qms, "_fetch_cdp_cookies",
                             return_value=self._valid_cdp_cookies()) as fetch:
            cookies = qms.load_managed_shop_cookies(self.db_path)
        self.assertTrue(cookies)
        fetch.assert_called_once_with(9333)
        self.assertEqual(manager.ensure_calls, [])

        other_profile = self.root / "other-profile"
        manager = _FakeShopManager(generation=((4321,), 9333, other_profile))
        with patch.object(browser, "get_manager", return_value=manager), \
                patch.object(browser, "get_profile_dir", return_value=profile_dir), \
                patch.object(qms, "_fetch_cdp_cookies",
                             side_effect=AssertionError("路径不一致不应连接 CDP")):
            with self.assertRaises(qms.ManagedSessionError) as ctx:
                qms.load_managed_shop_cookies(self.db_path)
        self.assertIn("打开店铺登录窗", str(ctx.exception))
        self.assertEqual(manager.ensure_calls, [])

    def test_active_pid_does_not_accept_persisted_port_from_another_pid(self):
        self._enable_shop_config()
        manager = browser.ManagedBrowserManager(role="shop")
        profile_dir = browser.get_profile_dir(self.db_path, role="shop")
        manager._save_persisted_state(profile_dir, 111, False, debug_port=9333)
        with patch.object(browser, "get_manager", return_value=manager), \
                patch.object(manager, "_active_pids", return_value=[222]), \
                patch.object(
                    manager, "_resolve_debug_port",
                    side_effect=AssertionError("不应信任缓存端口"),
                ), \
                patch.object(qms, "_fetch_cdp_cookies",
                             side_effect=AssertionError("不应连接旧 PID 端口")):
            with self.assertRaises(qms.ManagedSessionError) as ctx:
                qms.load_managed_shop_cookies(self.db_path)
        self.assertIn("打开店铺登录窗", str(ctx.exception))

    def test_real_manager_restart_uses_current_state_pair_not_cached_port(self):
        self._enable_shop_config()
        manager = browser.ManagedBrowserManager(role="shop")
        profile_dir = browser.get_profile_dir(self.db_path, role="shop")
        manager._save_persisted_state(profile_dir, 111, False, debug_port=41234)
        fetched = []

        def fetch(port):
            fetched.append(port)
            return self._valid_cdp_cookies()

        with patch.object(browser, "get_manager", return_value=manager), \
                patch.object(manager, "_active_pids", return_value=[111]), \
                patch.object(qms, "_fetch_cdp_cookies", side_effect=fetch):
            qms.load_managed_shop_cookies(self.db_path)
        self.assertEqual(fetched, [41234])

        manager._save_persisted_state(profile_dir, 222, False, debug_port=41235)
        manager._debug_port = 41234
        manager._tracked_profile = profile_dir
        profile_dir.mkdir(parents=True, exist_ok=True)
        (profile_dir / "DevToolsActivePort").write_text(
            "41234\n/devtools/browser/stale", encoding="utf-8"
        )
        with patch.object(browser, "get_manager", return_value=manager), \
                patch.object(manager, "_active_pids", return_value=[222]), \
                patch.object(qms, "_fetch_cdp_cookies", side_effect=fetch):
            qms.load_managed_shop_cookies(self.db_path)
        self.assertEqual(fetched, [41234, 41235])

    def test_residual_port_file_and_cache_rejected_without_matching_state(self):
        self._enable_shop_config()
        manager = browser.ManagedBrowserManager(role="shop")
        profile_dir = browser.get_profile_dir(self.db_path, role="shop")
        profile_dir.mkdir(parents=True, exist_ok=True)
        (profile_dir / "DevToolsActivePort").write_text(
            "41234\n/devtools/browser/stale", encoding="utf-8"
        )
        manager._debug_port = 41234
        manager._tracked_profile = profile_dir
        state_file = profile_dir / browser.STATE_FILENAME
        cases = (
            ("missing", None),
            ("old-pid", json.dumps({"pid": 111, "debug_port": 41234})),
        )
        for label, raw in cases:
            with self.subTest(label=label):
                if raw is None:
                    state_file.unlink(missing_ok=True)
                else:
                    state_file.write_text(raw, encoding="utf-8")
                with patch.object(browser, "get_manager", return_value=manager), \
                        patch.object(manager, "_active_pids", return_value=[222]), \
                        patch.object(
                            qms, "_fetch_cdp_cookies",
                            side_effect=AssertionError("残留端口不应连接 CDP"),
                        ) as fetch:
                    with self.assertRaises(qms.ManagedSessionError) as ctx:
                        qms.load_managed_shop_cookies(self.db_path)
                self.assertIn("打开店铺登录窗", str(ctx.exception))
                fetch.assert_not_called()

    def test_invalid_current_state_rejected_without_cached_or_file_port(self):
        self._enable_shop_config()
        manager = browser.ManagedBrowserManager(role="shop")
        profile_dir = browser.get_profile_dir(self.db_path, role="shop")
        profile_dir.mkdir(parents=True, exist_ok=True)
        (profile_dir / "DevToolsActivePort").write_text(
            "41234\n/devtools/browser/stale", encoding="utf-8"
        )
        manager._debug_port = 41234
        manager._tracked_profile = profile_dir
        state_file = profile_dir / browser.STATE_FILENAME
        cases = (
            "",
            "not-json",
            "[]",
            "{}",
            json.dumps({"pid": 222}),
            json.dumps({"debug_port": 41235}),
            json.dumps({"pid": "222", "debug_port": 41235}),
            json.dumps({"pid": 222, "debug_port": "41235"}),
            json.dumps({"pid": True, "debug_port": 41235}),
            json.dumps({"pid": 222, "debug_port": True}),
            json.dumps({"pid": 222, "debug_port": 0}),
            json.dumps({"pid": 222, "debug_port": 999}),
            json.dumps({"pid": 222, "debug_port": 65536}),
            json.dumps({"pid": 111, "debug_port": 41235}),
        )
        for raw in cases:
            with self.subTest(raw=raw):
                state_file.write_text(raw, encoding="utf-8")
                with patch.object(browser, "get_manager", return_value=manager), \
                        patch.object(manager, "_active_pids", return_value=[222]), \
                        patch.object(
                            qms, "_fetch_cdp_cookies",
                            side_effect=AssertionError("无效状态不应连接 CDP"),
                        ) as fetch:
                    with self.assertRaises(qms.ManagedSessionError) as ctx:
                        qms.load_managed_shop_cookies(self.db_path)
                self.assertIn("打开店铺登录窗", str(ctx.exception))
                fetch.assert_not_called()

    def test_cdp_fetch_uses_fixed_order_urls_on_loopback_page_target(self):
        paths = []

        def fake_json(port, path):
            paths.append(path)
            return [{
                "type": "page",
                "webSocketDebuggerUrl": f"ws://127.0.0.1:{port}/devtools/page/test",
            }]

        _FakeCdpClient.result = {"cookies": self._valid_cdp_cookies()}
        with patch.object(qms, "_local_cdp_json", side_effect=fake_json), \
                patch.object(qms, "_CdpClient", _FakeCdpClient):
            raw = qms._fetch_cdp_cookies(9222)
        self.assertTrue(raw)
        self.assertEqual(paths, ["/json/list"])
        self.assertEqual(len(_FakeCdpClient.instances), 1)
        instance = _FakeCdpClient.instances[0]
        self.assertEqual(instance.ws_url, "ws://127.0.0.1:9222/devtools/page/test")
        self.assertEqual(instance.calls[0][0], "Network.getCookies")
        self.assertEqual(
            instance.calls[0][1]["urls"],
            [qo.ORDER_LIST_URL, qo.ORDER_DETAIL_URL, qo.TRADE_SNAP_URL],
        )

    def test_cdp_client_is_resolved_from_existing_loopback_helper(self):
        _FakeCdpClient.result = {"cookies": self._valid_cdp_cookies()}
        urls = [qo.ORDER_LIST_URL, qo.ORDER_DETAIL_URL, qo.TRADE_SNAP_URL]
        with patch.object(autofill_recovery, "_LocalCdpClient", _FakeCdpClient):
            cookies = qms._cdp_cookies(
                "ws://127.0.0.1:9222/devtools/page/test",
                "Network.getCookies",
                {"urls": urls},
            )
        self.assertTrue(cookies)
        self.assertEqual(_FakeCdpClient.instances[0].calls[0][0], "Network.getCookies")
        self.assertEqual(_FakeCdpClient.instances[0].calls[0][1], {"urls": urls})

    def test_cdp_fetch_rejects_non_loopback_or_wrong_port_ws_url(self):
        def fake_json(port, path):
            return [{
                "type": "page",
                "webSocketDebuggerUrl": f"ws://127.0.0.1:{port + 1}/devtools/page/test",
            }, {
                "type": "page",
                "webSocketDebuggerUrl": f"ws://10.0.0.8:{port}/devtools/page/test",
            }]

        with patch.object(qms, "_local_cdp_json", side_effect=fake_json), \
                patch.object(qms, "_CdpClient", _FakeCdpClient):
            with self.assertRaises(qms.ManagedSessionError) as ctx:
                qms._fetch_cdp_cookies(9222)
        self.assertIn("打开店铺登录窗", str(ctx.exception))
        self.assertEqual(_FakeCdpClient.instances, [])

    def test_ws_url_validation_rejects_credentials_and_path_tricks(self):
        self.assertTrue(qms._valid_ws_url(
            "ws://127.0.0.1:9222/devtools/browser/abc-123", 9222, "/devtools/browser/"
        ))
        self.assertFalse(qms._valid_ws_url(
            "ws://user:pass@127.0.0.1:9222/devtools/browser/abc", 9222, "/devtools/browser/"
        ))
        self.assertFalse(qms._valid_ws_url(
            "ws://127.0.0.1:9222/devtools/browser/../page/x", 9222, "/devtools/browser/"
        ))
        self.assertFalse(qms._valid_ws_url(
            "ws://127.0.0.1:9222/devtools/browser/", 9222, "/devtools/browser/"
        ))
        self.assertFalse(qms._valid_ws_url(
            "wss://127.0.0.1:9222/devtools/browser/abc", 9222, "/devtools/browser/"
        ))
        self.assertFalse(qms._valid_ws_url(
            "ws://127.0.0.1:9222/devtools/browser/abc?x=1", 9222, "/devtools/browser/"
        ))

    def test_cdp_fetch_never_extracts_all_browser_cookies(self):
        def fake_json(port, path):
            return [{
                "type": "page",
                "webSocketDebuggerUrl": f"ws://localhost:{port}/devtools/page/test",
            }]

        _FakeCdpClient.result = {"cookies": self._valid_cdp_cookies()}
        with patch.object(qms, "_local_cdp_json", side_effect=fake_json), \
                patch.object(qms, "_CdpClient", _FakeCdpClient):
            raw = qms._fetch_cdp_cookies(9222)
        self.assertTrue(raw)
        calls = _FakeCdpClient.instances[0].calls
        self.assertEqual([call[0] for call in calls], ["Network.getCookies"])
        self.assertEqual(
            calls[0][1]["urls"],
            [qo.ORDER_LIST_URL, qo.ORDER_DETAIL_URL, qo.TRADE_SNAP_URL],
        )

    def test_cookie_domain_filter_is_strict(self):
        self.assertTrue(qms._is_taobao_domain(".taobao.com"))
        self.assertTrue(qms._is_taobao_domain("trade.taobao.com"))
        self.assertTrue(qms._is_taobao_domain(".tmall.com"))
        self.assertTrue(qms._is_taobao_domain(".alibaba.com"))
        self.assertTrue(qms._is_taobao_domain(".alimama.com"))
        self.assertFalse(qms._is_taobao_domain("eviltaobao.com"))
        self.assertFalse(qms._is_taobao_domain("taobao.com.evil.example"))
        self.assertFalse(qms._is_taobao_domain("taobao.com "))
        self.assertFalse(qms._is_taobao_domain(""))
        self.assertTrue(qms._cookie_path_in_scope("/"))
        self.assertFalse(qms._cookie_path_in_scope("/trade"))
        self.assertFalse(qms._cookie_path_in_scope("/trade/itemlist"))
        self.assertFalse(qms._cookie_path_in_scope("/detail"))
        self.assertFalse(qms._cookie_path_in_scope("/evil"))
        self.assertFalse(qms._cookie_path_in_scope("relative"))
        cookies = qms._filter_taobao_cookies([
            {"domain": ".taobao.com", "name": "unb", "value": "1", "path": "/"},
            {"domain": ".taobao.com", "name": "cookie2", "value": "2", "path": "/"},
            {"domain": ".taobao.com", "name": "list_only", "value": "x", "path": "/trade/itemlist"},
            {"domain": ".taobao.com", "name": "evil", "value": "3", "path": "/evil"},
            {"domain": "evil.example", "name": "evil2", "value": "4", "path": "/"},
        ])
        self.assertEqual({name for _, name, _ in cookies}, {"unb", "cookie2"})

    def test_non_root_cookie_path_is_excluded_before_http_jar(self):
        self._enable_shop_config()
        manager = _FakeShopManager()
        raw = self._valid_cdp_cookies() + [{
            "domain": ".taobao.com",
            "name": "list_only",
            "value": "secret-list-only",
            "path": "/trade/itemlist",
        }]
        with patch.object(browser, "get_manager", return_value=manager), \
                patch.object(qms, "_fetch_cdp_cookies", return_value=raw):
            cookies = qms.load_managed_shop_cookies(self.db_path)
        self.assertEqual(
            {name for _, name, _ in cookies},
            {"unb", "cookie2", "_tb_token_"},
        )
        session = _CookieSession()
        with patch.object(qo, "_new_session", return_value=session):
            qo._session_with_cookies(cookies)
        self.assertNotIn(
            "list_only",
            {name for name, _, _ in session.cookies.set_calls},
        )

    def test_managed_config_read_error_fails_closed_without_system_chrome(self):
        with patch.object(
            browser, "get_browser_config", side_effect=RuntimeError("config broken")
        ):
            with self.assertRaises(qms.ManagedSessionError) as ctx:
                qms.is_managed_shop_browser(self.db_path)
        self.assertIn("打开店铺登录窗", str(ctx.exception))
        self.assertNotIn("config broken", str(ctx.exception))

        with patch.object(
            browser, "get_browser_config", side_effect=RuntimeError("config broken")
        ), patch.object(qo, "_load_cookies", side_effect=AssertionError("不应读取系统 Chrome")), \
                patch.object(qo, "_lookup_live_via_subprocess",
                             side_effect=AssertionError("不应启动子进程")), \
                patch.object(qo, "_lookup_export",
                             side_effect=AssertionError("受管配置异常不应回退导出文件")):
            with self.assertRaises(qo.LookupUnavailable) as ctx:
                qo.lookup_order(self.db_path, SHOP, ORDER)
        self.assertNotIsInstance(ctx.exception, qo.OrderNotFound)
        self.assertIn("打开店铺登录窗", str(ctx.exception))
        self.assertNotIn("config broken", str(ctx.exception))

    def test_managed_config_malformed_or_unexpected_error_fails_closed(self):
        with patch.object(browser, "get_browser_config", return_value={"enabled": "yes"}):
            with self.assertRaises(qms.ManagedSessionError) as ctx:
                qms.is_managed_shop_browser(self.db_path)
        self.assertIn("打开店铺登录窗", str(ctx.exception))
        with patch.object(
            qms, "is_managed_shop_browser", side_effect=RuntimeError("boom")
        ), patch.object(qo, "_lookup_export",
                        side_effect=AssertionError("受管配置异常不应回退导出文件")):
            with self.assertRaises(qo.LookupUnavailable) as ctx:
                qo.lookup_order(self.db_path, SHOP, ORDER)
        self.assertIn("打开店铺登录窗", str(ctx.exception))

    def test_managed_malformed_stored_config_json_fails_closed(self):
        bad_values = (
            "{not-json",
            "[]",
            "\"enabled\"",
            json.dumps({"enabled": "true", "platform": browser._platform_name()}),
            json.dumps({"enabled": True, "platform": browser._platform_name(), "browser": 1}),
            json.dumps({"enabled": True, "platform": 123}),
        )
        for raw in bad_values:
            with self.subTest(raw=raw):
                self._write_raw_config("managed_browser_config", raw)
                with self.assertRaises(qms.ManagedSessionError) as ctx:
                    qms.is_managed_shop_browser(self.db_path)
                self.assertIn("打开店铺登录窗", str(ctx.exception))
                with patch.object(
                    qo, "_lookup_export",
                    side_effect=AssertionError("配置错误不应回退导出文件"),
                ), patch.object(
                    qo, "_load_cookies",
                    side_effect=AssertionError("配置错误不应读取系统 Chrome"),
                ):
                    with self.assertRaises(qo.LookupUnavailable) as ctx:
                        qo.lookup_order(self.db_path, SHOP, ORDER)
                self.assertIn("打开店铺登录窗", str(ctx.exception))
        self._enable_shop_config()
        self.assertTrue(qms.is_managed_shop_browser(self.db_path))

    def test_corrupt_sqlite_fails_closed_without_system_chrome_loader(self):
        corrupt = self.root / "corrupt.sqlite3"
        corrupt.write_bytes(b"not-a-real-db")
        with self.assertRaises(qms.ManagedSessionError) as ctx:
            qms.is_managed_shop_browser(corrupt)
        self.assertIn("打开店铺登录窗", str(ctx.exception))
        with patch.object(
            qo, "_load_cookies",
            side_effect=AssertionError("损坏 SQLite 不应回退系统 Chrome loader"),
        ), patch.object(
            qo, "_lookup_live_via_subprocess",
            side_effect=AssertionError("损坏 SQLite 不应启动子进程"),
        ), patch.object(
            qo, "_lookup_export",
            side_effect=AssertionError("损坏 SQLite 不应回退导出文件"),
        ):
            with self.assertRaises(qo.LookupUnavailable) as ctx:
                qo.lookup_order(corrupt, SHOP, ORDER)
        self.assertNotIsInstance(ctx.exception, qo.OrderNotFound)
        self.assertIn("打开店铺登录窗", str(ctx.exception))

    def test_managed_instance_must_match_shop_config_and_profile(self):
        self._enable_shop_config(bind_instance="a1b2c3d4")
        manager = _FakeShopManager(effective_binding="b2c3d4e5")
        with patch.object(browser, "get_manager", return_value=manager), \
                patch.object(qms, "_fetch_cdp_cookies",
                             side_effect=AssertionError("归属不一致不应连接 CDP")):
            with self.assertRaises(qms.ManagedSessionError) as ctx:
                qms.load_managed_shop_cookies(self.db_path)
        self.assertIn("打开店铺登录窗", str(ctx.exception))

        with patch.object(browser, "detect_profile_instance_id", return_value="b2c3d4e5"), \
                patch.object(browser, "get_manager", return_value=_FakeShopManager()), \
                patch.object(qms, "_fetch_cdp_cookies",
                             side_effect=AssertionError("归属不一致不应连接 CDP")):
            with self.assertRaises(qms.ManagedSessionError) as ctx:
                qms.load_managed_shop_cookies(self.db_path)
        self.assertIn("打开店铺登录窗", str(ctx.exception))

    def test_managed_manager_must_be_shop_role_and_fail_before_wake(self):
        self._enable_shop_config(bind_instance="a1b2c3d4")
        manager = _FakeShopManager()
        manager.role = "buyer"
        with patch.object(browser, "get_manager", return_value=manager), \
                patch.object(qms, "_fetch_cdp_cookies",
                             side_effect=AssertionError("不应唤醒或复用买家浏览器")):
            with self.assertRaises(qms.ManagedSessionError) as ctx:
                qms.load_managed_shop_cookies(self.db_path)
        self.assertIn("打开店铺登录窗", str(ctx.exception))
        self.assertEqual(manager.ensure_calls, [])

    def test_managed_instance_without_binding_or_detected_id_fails_closed(self):
        self._enable_shop_config(bind_instance="")
        with patch.object(browser, "detect_profile_instance_id", return_value=""), \
                patch.object(browser, "get_manager",
                             return_value=_FakeShopManager(effective_binding="")), \
                patch.object(qms, "_fetch_cdp_cookies",
                             side_effect=AssertionError("未确认归属不应连接 CDP")):
            with self.assertRaises(qms.ManagedSessionError) as ctx:
                qms.load_managed_shop_cookies(self.db_path)
        self.assertIn("打开店铺登录窗", str(ctx.exception))

    def test_real_shop_manager_fixed_port_resolves_without_devtools_active_port(self):
        self._enable_shop_config(bind_instance="a1b2c3d4")
        manager = browser.ManagedBrowserManager(role="shop")
        profile_dir = browser.get_profile_dir(self.db_path, role="shop")
        manager._save_persisted_state(
            profile_dir, os.getpid(), False, debug_port=9333
        )
        self.assertFalse((profile_dir / "DevToolsActivePort").exists())
        with patch.object(browser, "get_manager", return_value=manager) as get_manager, \
                patch.object(
                    manager, "ensure_ready_for_collection",
                    side_effect=AssertionError("查单不得唤醒或写入受管浏览器"),
                ), \
                patch.object(manager, "_active_pids", return_value=[os.getpid()]), \
                patch.object(
                    manager, "_resolve_debug_port",
                    side_effect=AssertionError("不应信任缓存端口"),
                ), \
                patch.object(qms, "_fetch_cdp_cookies",
                             return_value=self._valid_cdp_cookies()) as fetch:
            generation = manager.session_generation(self.db_path)
            self.assertEqual(generation, ((os.getpid(),), None))
            cookies = qms.load_managed_shop_cookies(self.db_path)
            fetch.assert_called_once_with(9333)
        self.assertTrue(cookies)
        self.assertEqual(get_manager.call_args.kwargs.get("role"), "shop")

    def test_managed_lookup_uses_shop_session_and_never_system_chrome_or_buyer(self):
        self._enable_shop_config()
        manager = _FakeShopManager()
        session = _CookieSession()
        manager_roles = []

        def get_manager(*, role="shop"):
            manager_roles.append(role)
            if role != "shop":
                raise AssertionError(f"不应访问 {role} 浏览器")
            return manager

        with patch.object(browser, "get_manager", side_effect=get_manager), \
                patch.object(qms, "_fetch_cdp_cookies", return_value=self._valid_cdp_cookies()), \
                patch.object(qo, "_load_cookies", side_effect=AssertionError("不应读取系统 Chrome")), \
                patch.object(qo, "_lookup_live_via_subprocess", side_effect=AssertionError("不应启动子进程")), \
                patch.object(qo, "_new_session", return_value=session):
            result = qo.lookup_order(self.db_path, SHOP, ORDER)
        self.assertEqual(result["shop"], SHOP)
        self.assertEqual(result["order_id"], ORDER)
        self.assertEqual(result["items"][0]["item_id"], ITEM)
        self.assertTrue(session.closed)
        self.assertEqual(manager_roles, ["shop"])
        self.assertEqual(manager.ensure_calls, [])
        self.assertEqual(manager.mark_calls, 1)
        set_names = {name for name, _, _ in session.cookies.set_calls}
        self.assertIn("unb", set_names)
        self.assertIn("cookie2", set_names)
        self.assertNotIn("evil", set_names)
        post_calls = [call for call in session.calls if call[0] == "POST"]
        self.assertTrue(post_calls)
        self.assertIs(post_calls[0][5], False)
        detail_calls = [
            call for call in session.calls
            if call[0] == "GET" and "orderDetailQianNiu" in call[1]
        ]
        self.assertTrue(detail_calls)
        self.assertIs(detail_calls[0][3], False)

    def test_managed_unavailable_raises_lookup_unavailable_not_order_not_found(self):
        self._enable_shop_config()
        manager = _FakeShopManager(generation=((), 0))
        before = self.db_path.read_bytes()
        with patch.object(browser, "get_manager", return_value=manager), \
                patch.object(qo, "_load_cookies", side_effect=AssertionError("不应读取系统 Chrome")), \
                patch.object(qo, "_lookup_live_via_subprocess", side_effect=AssertionError("不应启动子进程")):
            with self.assertRaises(qo.LookupUnavailable) as ctx:
                qo.lookup_order(self.db_path, SHOP, ORDER)
        self.assertNotIsInstance(ctx.exception, qo.OrderNotFound)
        self.assertIn("打开店铺登录窗", str(ctx.exception))
        self.assertEqual(self.db_path.read_bytes(), before)

    def test_managed_missing_login_cookies_raises_lookup_unavailable_with_prompt(self):
        self._enable_shop_config()
        manager = _FakeShopManager()
        with patch.object(browser, "get_manager", return_value=manager), \
                patch.object(qms, "_fetch_cdp_cookies", return_value=[
                    {"domain": ".taobao.com", "name": "unb", "value": "secret-only-unb", "path": "/"},
                ]), \
                patch.object(qo, "_load_cookies", side_effect=AssertionError("不应读取系统 Chrome")), \
                patch.object(qo, "_lookup_live_via_subprocess", side_effect=AssertionError("不应启动子进程")):
            with self.assertRaises(qo.LookupUnavailable) as ctx:
                qo.lookup_order(self.db_path, SHOP, ORDER)
        self.assertNotIsInstance(ctx.exception, qo.OrderNotFound)
        message = str(ctx.exception)
        self.assertIn("打开店铺登录窗", message)
        self.assertIn("未登录千牛", message)
        self.assertNotIn("secret", message)

    def test_managed_cdp_error_message_cannot_leak_cookie_value(self):
        self._enable_shop_config()
        manager = _FakeShopManager()
        with patch.object(browser, "get_manager", return_value=manager), \
                patch.object(qms, "load_managed_shop_cookies",
                             side_effect=qms.ManagedSessionError("bad secret-cookie-value")), \
                patch.object(qo, "_load_cookies", side_effect=AssertionError("不应读取系统 Chrome")):
            with self.assertRaises(qo.LookupUnavailable) as ctx:
                qo.lookup_order(self.db_path, SHOP, ORDER)
        message = str(ctx.exception)
        self.assertIn("打开店铺登录窗", message)
        self.assertNotIn("secret-cookie-value", message)

    def test_managed_login_or_reauth_failure_does_not_fall_back_to_export(self):
        self._enable_shop_config()
        manager = _FakeShopManager(generation=((), 0))
        with patch.object(browser, "get_manager", return_value=manager), \
                patch.object(qo, "_lookup_export",
                             side_effect=AssertionError("受管登录失败不应回退导出文件")):
            with self.assertRaises(qo.LookupUnavailable) as ctx:
                qo.lookup_order(self.db_path, SHOP, ORDER)
        self.assertIn("打开店铺登录窗", str(ctx.exception))

        need_auth = {"error": "", "extra": {"needAuth": True}, "mainOrders": []}
        session = FakeSession(list_payloads=[need_auth])
        with patch.object(qo, "_open_session", return_value=session), \
                patch.object(qo, "_lookup_export",
                             side_effect=AssertionError("受管授权不足不应回退导出文件")):
            with self.assertRaises(qo.LookupUnavailable) as ctx:
                qo.lookup_order(self.db_path, SHOP, ORDER)
        self.assertIn("打开店铺登录窗", str(ctx.exception))

    def test_managed_need_auth_list_and_detail_prompt_shop_login_window(self):
        self._enable_shop_config()
        need_auth = {"error": "", "extra": {"needAuth": True}, "mainOrders": []}
        session = FakeSession(list_payloads=[need_auth, need_auth])
        with patch.object(qo, "_open_session", return_value=session), \
                patch.object(qo, "_lookup_live_via_subprocess", side_effect=AssertionError("不应启动子进程")):
            with self.assertRaises(qo.LookupUnavailable) as ctx:
                qo.lookup_order(self.db_path, SHOP, ORDER)
        message = str(ctx.exception)
        self.assertIn("千牛订单查询需要重新授权", message)
        self.assertIn("打开店铺登录窗", message)
        self.assertNotIn("Chrome", message)

        detail_need_auth = {"extra": {"needAuth": True}}
        session = FakeSession(detail=detail_need_auth)
        with patch.object(qo, "_open_session", return_value=session), \
                patch.object(qo, "_lookup_live_via_subprocess", side_effect=AssertionError("不应启动子进程")):
            with self.assertRaises(qo.LookupUnavailable) as ctx:
                qo.lookup_order(self.db_path, SHOP, ORDER)
        message = str(ctx.exception)
        self.assertIn("千牛订单查询需要重新授权", message)
        self.assertIn("打开店铺登录窗", message)
        self.assertNotIn("Chrome", message)

    def test_managed_success_false_with_need_auth_takes_priority_and_blocks_export(self):
        self._enable_shop_config()
        cases = (
            {"success": False, "needAuth": True, "mainOrders": []},
            {"success": False, "extra": {"needAuth": True}, "error": "查询失败", "mainOrders": []},
            {"success": False, "data": {"needAuth": True}, "mainOrders": []},
        )
        for payload in cases:
            with self.subTest(payload=payload):
                session = FakeSession(list_payloads=[payload])
                with patch.object(qo, "_open_session", return_value=session), \
                        patch.object(qo, "_lookup_export",
                                     side_effect=AssertionError("授权不足不应回退导出文件")):
                    with self.assertRaises(qo.LookupUnavailable) as ctx:
                        qo.lookup_order(self.db_path, SHOP, ORDER)
                message = str(ctx.exception)
                self.assertIn("千牛订单查询需要重新授权", message)
                self.assertIn("打开店铺登录窗", message)
                self.assertNotIn("Chrome", message)

        detail_payload = {"success": False, "extra": {"needAuth": True}}
        session = FakeSession(detail=detail_payload)
        with patch.object(qo, "_open_session", return_value=session), \
                patch.object(qo, "_lookup_export",
                             side_effect=AssertionError("授权不足不应回退导出文件")):
            with self.assertRaises(qo.LookupUnavailable) as ctx:
                qo.lookup_order(self.db_path, SHOP, ORDER)
        message = str(ctx.exception)
        self.assertIn("千牛订单查询需要重新授权", message)
        self.assertIn("打开店铺登录窗", message)

    def test_managed_http_429_500_with_explicit_need_auth_blocks_export(self):
        self._enable_shop_config()
        responses = (
            FakeResponse(
                status=429,
                json_data={"error": "too many requests", "extra": {"needAuth": True}},
            ),
            FakeResponse(
                status=500,
                json_data={"success": False, "needAuth": True, "mainOrders": []},
            ),
            FakeResponse(
                status=500,
                text='{"error": "boom", "data": {"needAuth": true}}',
            ),
        )
        for response in responses:
            with self.subTest(status=response.status_code):
                session = FakeSession(list_response=response)
                with patch.object(qo, "_open_session", return_value=session), \
                        patch.object(
                            qo, "_lookup_export",
                            side_effect=AssertionError("HTTP 错误合并 needAuth 不应回退导出文件"),
                        ):
                    with self.assertRaises(qo.LookupUnavailable) as ctx:
                        qo.lookup_order(self.db_path, SHOP, ORDER)
                message = str(ctx.exception)
                self.assertIn("千牛订单查询需要重新授权", message)
                self.assertIn("打开店铺登录窗", message)

    def test_managed_need_auth_with_unrelated_orders_or_incomplete_detail_blocks_export(self):
        self._enable_shop_config()
        unrelated = order_payload(order_id=ORDER_OLD, trade_id=ORDER_OLD)
        session = FakeSession(list_payloads=[
            {"error": "", "extra": {"needAuth": True}, "mainOrders": [unrelated]},
            {"error": "", "extra": {"needAuth": True}, "mainOrders": [unrelated]},
        ])
        with patch.object(qo, "_open_session", return_value=session), \
                patch.object(qo, "_lookup_export",
                             side_effect=AssertionError("无关订单合并 needAuth 不应回退导出文件")):
            with self.assertRaises(qo.LookupUnavailable) as ctx:
                qo.lookup_order(self.db_path, SHOP, ORDER)
        message = str(ctx.exception)
        self.assertIn("千牛订单查询需要重新授权", message)
        self.assertIn("打开店铺登录窗", message)

        incomplete_detail = {
            "extra": {"needAuth": True},
            "mainOrder": {"id": ORDER, "orderInfo": {"id": ORDER}},
        }
        session = FakeSession(detail=incomplete_detail)
        with patch.object(qo, "_open_session", return_value=session), \
                patch.object(qo, "_lookup_export",
                             side_effect=AssertionError("不完整详情合并 needAuth 不应回退导出文件")):
            with self.assertRaises(qo.LookupUnavailable) as ctx:
                qo.lookup_order(self.db_path, SHOP, ORDER)
        message = str(ctx.exception)
        self.assertIn("千牛订单查询需要重新授权", message)
        self.assertIn("打开店铺登录窗", message)

    def test_managed_subprocess_and_system_chrome_cookie_fallback_are_blocked(self):
        self._enable_shop_config()
        with patch.object(qo, "_open_session", side_effect=qo._NeedSubprocess()), \
                patch.object(qo, "_lookup_live_via_subprocess", side_effect=AssertionError("不应启动子进程")):
            with self.assertRaises(qo.LookupUnavailable) as ctx:
                qo._lookup_live(self.db_path, SHOP, ORDER)
        self.assertIn("打开店铺登录窗", str(ctx.exception))
        with patch.object(qo, "_is_managed_shop_mode", return_value=True):
            with self.assertRaises(qo.LookupUnavailable) as ctx:
                qo._lookup_live_via_subprocess(self.db_path, SHOP, ORDER)
        self.assertIn("打开店铺登录窗", str(ctx.exception))
        with self.assertRaises(qo.LookupUnavailable) as ctx:
            qo._load_cookies(self.db_path)
        self.assertIn("打开店铺登录窗", str(ctx.exception))

    def test_managed_redirect_is_not_followed_and_blocks_export_fallback(self):
        self._enable_shop_config()
        session = FakeSession(
            list_response=FakeResponse(
                status=302,
                headers={"Location": "https://example.invalid/redirect"},
            )
        )
        with patch.object(qo, "_open_session", return_value=session), \
                patch.object(qo, "_lookup_export",
                             side_effect=AssertionError("受管跳转不应回退导出文件")):
            with self.assertRaises(qo.LookupUnavailable) as ctx:
                qo.lookup_order(self.db_path, SHOP, ORDER)
        self.assertIn("打开店铺登录窗", str(ctx.exception))
        post_calls = [call for call in session.calls if call[0] == "POST"]
        self.assertTrue(post_calls)
        self.assertIs(post_calls[0][5], False)

    def _write_shop_auto_config(
        self,
        *,
        auto_relogin=True,
        bind_instance="a1b2c3d4",
        include_auto_relogin=True,
    ):
        payload = {
            "enabled": True,
            "platform": browser._platform_name(),
            "bind_instance": bind_instance,
        }
        if include_auto_relogin:
            payload["auto_relogin"] = bool(auto_relogin)
        with db.write_connection(self.db_path) as conn:
            conn.execute(
                "INSERT INTO miao_settings(key, value_json, updated_at) VALUES(?, ?, ?) "
                "ON CONFLICT(key) DO UPDATE SET value_json=excluded.value_json, updated_at=excluded.updated_at",
                (
                    "managed_browser_config",
                    json.dumps(payload, ensure_ascii=False),
                    "2026-12-26T00:00:00+08:00",
                ),
            )

    def _insert_review_binding(self, *, shop=SHOP, instance_id="a1b2c3d4"):
        from miao import auth

        with db.write_connection(self.db_path) as conn:
            conn.execute(
                "INSERT INTO review_shop_bindings"
                "(platform, shop, tenant_id, instance_id, uid) VALUES(?, ?, ?, ?, ?)",
                (auth.current_platform(), shop, f"tenant-{shop}", instance_id, None),
            )

    def _binding_state(self):
        with db.read_connection(self.db_path) as conn:
            config = conn.execute(
                "SELECT value_json FROM miao_settings WHERE key='managed_browser_config'"
            ).fetchone()
            bindings = conn.execute(
                "SELECT platform, shop, tenant_id, instance_id, uid "
                "FROM review_shop_bindings ORDER BY platform, shop"
            ).fetchall()
        return (
            config[0] if config else None,
            [tuple(row) for row in bindings],
        )

    def test_managed_auto_relogin_success_rebuilds_session_and_retries_once(self):
        self._write_shop_auto_config()
        self._insert_review_binding()
        before = self._binding_state()
        manager = _FakeShopManager()
        need_auth = {"error": "", "extra": {"needAuth": True}, "mainOrders": []}
        first = FakeSession(list_payloads=[need_auth])
        second = FakeSession()
        sessions = iter([first, second])
        with patch.object(browser, "get_manager", return_value=manager), \
                patch.object(qo, "_open_session",
                             side_effect=lambda _db: next(sessions)) as open_session, \
                patch.object(qo, "_lookup_export",
                             side_effect=AssertionError("受管登录恢复不应回退导出")), \
                patch.object(browser, "save_browser_config",
                             side_effect=AssertionError("不得改写后台账号绑定")):
            result = qo.lookup_order(self.db_path, SHOP, ORDER)
        self.assertEqual(result["shop"], SHOP)
        self.assertEqual(result["order_id"], ORDER)
        self.assertEqual(result["items"][0]["item_id"], ITEM)
        self.assertEqual(open_session.call_count, 2)
        self.assertEqual(manager.attempt_calls, [(self.db_path, False)])
        self.assertEqual(manager.ensure_calls, [])
        self.assertTrue(first.closed)
        self.assertTrue(second.closed)
        self.assertEqual(self._binding_state(), before)

    def test_managed_auto_relogin_recovers_missing_cookie_session(self):
        self._write_shop_auto_config()
        self._insert_review_binding()
        manager = _FakeShopManager()
        second_session = _CookieSession()
        cookie_fetches = iter([
            [{"domain": ".taobao.com", "name": "unb", "value": "only-unb", "path": "/"}],
            self._valid_cdp_cookies(),
        ])
        with patch.object(browser, "get_manager", return_value=manager), \
                patch.object(qms, "_fetch_cdp_cookies",
                             side_effect=lambda _port: next(cookie_fetches)) as fetch, \
                patch.object(qo, "_new_session", return_value=second_session), \
                patch.object(qo, "_lookup_export",
                             side_effect=AssertionError("受管登录恢复不应回退导出")):
            result = qo.lookup_order(self.db_path, SHOP, ORDER)
        self.assertEqual(result["shop"], SHOP)
        self.assertEqual(fetch.call_count, 2)
        self.assertEqual(manager.attempt_calls, [(self.db_path, False)])
        self.assertEqual(manager.ensure_calls, [])

    def test_managed_auto_relogin_switch_off_and_missing_binding_do_not_retry(self):
        need_auth = {"error": "", "extra": {"needAuth": True}, "mainOrders": []}
        cases = (
            (False, True, "千牛订单查询需要重新授权"),
            (True, False, "千牛订单查询需要重新授权"),
        )
        for auto_relogin, with_binding, expected in cases:
            with self.subTest(auto_relogin=auto_relogin, with_binding=with_binding):
                if with_binding:
                    self._insert_review_binding()
                else:
                    with db.write_connection(self.db_path) as conn:
                        conn.execute("DELETE FROM review_shop_bindings")
                self._write_shop_auto_config(auto_relogin=auto_relogin)
                manager = _FakeShopManager()
                session = FakeSession(list_payloads=[need_auth])
                with patch.object(browser, "get_manager", return_value=manager), \
                        patch.object(qo, "_open_session", return_value=session), \
                        patch.object(qo, "_lookup_export",
                                     side_effect=AssertionError("不得回退导出")):
                    with self.assertRaises(qo.LookupUnavailable) as ctx:
                        qo.lookup_order(self.db_path, SHOP, ORDER)
                self.assertIn(expected, str(ctx.exception))
                self.assertEqual(manager.attempt_calls, [])

    def test_managed_auto_relogin_requires_matching_shop_binding(self):
        self._write_shop_auto_config()
        self._insert_review_binding(instance_id="ffffffff")
        manager = _FakeShopManager()
        need_auth = {"error": "", "extra": {"needAuth": True}, "mainOrders": []}
        session = FakeSession(list_payloads=[need_auth])
        with patch.object(browser, "get_manager", return_value=manager), \
                patch.object(qo, "_open_session", return_value=session):
            with self.assertRaises(qo.LookupUnavailable) as ctx:
                qo.lookup_order(self.db_path, SHOP, ORDER)
        message = str(ctx.exception)
        self.assertIn("绑定", message)
        self.assertIn("不一致", message)
        self.assertIn("打开店铺登录窗", message)
        self.assertEqual(manager.attempt_calls, [])

    def test_managed_auto_relogin_accepts_account_source_binding(self):
        self._write_shop_auto_config()
        manager = _FakeShopManager()
        need_auth = {"error": "", "extra": {"needAuth": True}, "mainOrders": []}
        first = FakeSession(list_payloads=[need_auth])
        second = FakeSession()
        sessions = iter([first, second])
        record = {
            "shop": SHOP,
            "enabled": True,
            "instance_id": "a1b2c3d4",
        }
        with patch.object(browser, "get_manager", return_value=manager), \
                patch("miao.account_sources.get_shop_source", return_value=record), \
                patch.object(qo, "_open_session",
                             side_effect=lambda _db: next(sessions)):
            result = qo.lookup_order(self.db_path, SHOP, ORDER)
        self.assertEqual(result["shop"], SHOP)
        self.assertEqual(manager.attempt_calls, [(self.db_path, False)])

    def test_managed_auto_relogin_challenge_fails_closed_without_leaking(self):
        self._write_shop_auto_config()
        self._insert_review_binding()
        manager = _FakeShopManager(attempt_result={
            "ok": False,
            "reason": "challenge",
            "message": "secret-cookie-value 滑块 token=secret",
        })
        need_auth = {"error": "", "extra": {"needAuth": True}, "mainOrders": []}
        session = FakeSession(list_payloads=[need_auth])
        with patch.object(browser, "get_manager", return_value=manager), \
                patch.object(qo, "_open_session", return_value=session) as open_session:
            with self.assertRaises(qo.LookupUnavailable) as ctx:
                qo.lookup_order(self.db_path, SHOP, ORDER)
        message = str(ctx.exception)
        self.assertIn("滑块", message)
        self.assertIn("验证", message)
        self.assertIn("打开店铺登录窗", message)
        self.assertNotIn("secret", message)
        self.assertEqual(manager.attempt_calls, [(self.db_path, False)])
        self.assertEqual(open_session.call_count, 1)

    def test_managed_auto_relogin_failure_has_cooldown(self):
        self._write_shop_auto_config()
        self._insert_review_binding()
        manager = _FakeShopManager(attempt_result={"ok": False, "reason": "challenge"})
        need_auth = {"error": "", "extra": {"needAuth": True}, "mainOrders": []}
        with patch.object(browser, "get_manager", return_value=manager), \
                patch.object(qo, "_open_session",
                             side_effect=lambda _db: FakeSession(list_payloads=[need_auth])):
            with self.assertRaises(qo.LookupUnavailable):
                qo.lookup_order(self.db_path, SHOP, ORDER)
            with self.assertRaises(qo.LookupUnavailable) as ctx:
                qo.lookup_order(self.db_path, SHOP, ORDER)
        self.assertIn("冷却", str(ctx.exception))
        self.assertIn("打开店铺登录窗", str(ctx.exception))
        self.assertEqual(manager.attempt_calls, [(self.db_path, False)])

    def test_managed_auto_relogin_retry_once_still_fails_clearly(self):
        self._write_shop_auto_config()
        self._insert_review_binding()
        manager = _FakeShopManager()
        need_auth = {"error": "", "extra": {"needAuth": True}, "mainOrders": []}
        sessions = iter([
            FakeSession(list_payloads=[need_auth]),
            FakeSession(list_payloads=[need_auth]),
        ])
        with patch.object(browser, "get_manager", return_value=manager), \
                patch.object(qo, "_open_session",
                             side_effect=lambda _db: next(sessions)) as open_session:
            with self.assertRaises(qo.LookupUnavailable) as ctx:
                qo.lookup_order(self.db_path, SHOP, ORDER)
        self.assertIn("打开店铺登录窗", str(ctx.exception))
        self.assertEqual(open_session.call_count, 2)
        self.assertEqual(manager.attempt_calls, [(self.db_path, False)])

    def test_managed_auto_relogin_skips_rate_limit_risk_and_identity_conflict(self):
        self._write_shop_auto_config()
        self._insert_review_binding()
        manager = _FakeShopManager()
        cases = (
            FakeResponse(
                status=429,
                json_data={
                    "error": "too many requests",
                    "extra": {"needAuth": True},
                    "mainOrders": [],
                },
                url=qo.ORDER_LIST_URL,
            ),
            FakeResponse(
                status=200,
                text="<html>rgv587_flag 滑块 验证码</html>",
                url=qo.ORDER_LIST_URL,
            ),
            FakeResponse(
                status=403,
                text="forbidden",
                url=qo.ORDER_LIST_URL,
            ),
        )
        for response in cases:
            with self.subTest(status=response.status_code):
                session = FakeSession(list_response=response)
                with patch.object(browser, "get_manager", return_value=manager), \
                        patch.object(qo, "_open_session", return_value=session):
                    with self.assertRaises(qo.LookupUnavailable) as ctx:
                        qo.lookup_order(self.db_path, SHOP, ORDER)
                self.assertIn("打开店铺登录窗", str(ctx.exception))
        self.assertEqual(manager.attempt_calls, [])

    def test_managed_auto_relogin_reports_not_cft_limitation(self):
        self._write_shop_auto_config()
        self._insert_review_binding()
        manager = _FakeShopManager(attempt_result={"ok": False, "reason": "not_cft"})
        need_auth = {"error": "", "extra": {"needAuth": True}, "mainOrders": []}
        session = FakeSession(list_payloads=[need_auth])
        with patch.object(browser, "get_manager", return_value=manager), \
                patch.object(qo, "_open_session", return_value=session):
            with self.assertRaises(qo.LookupUnavailable) as ctx:
                qo.lookup_order(self.db_path, SHOP, ORDER)
        message = str(ctx.exception)
        self.assertIn("自动补登", message)
        self.assertIn("千牛页面", message)
        self.assertIn("打开店铺登录窗", message)

    def test_managed_extra_need_auth_exact_match_after_relogin_uses_detail(self):
        self._write_shop_auto_config()
        self._insert_review_binding()
        manager = _FakeShopManager()
        need_auth = {"error": "", "extra": {"needAuth": True}, "mainOrders": []}
        first = FakeSession(list_payloads=[need_auth])
        second = FakeSession(
            list_payloads=[{
                "error": "",
                "extra": {"needAuth": True, "durexURI": "https://secret.example/token=abc"},
                "mainOrders": [order_payload()],
            }],
            detail=detail_payload(),
        )
        sessions = iter([first, second])
        with patch.object(browser, "get_manager", return_value=manager), \
                patch.object(qo, "_open_session",
                             side_effect=lambda _db: next(sessions)) as open_session, \
                patch.object(qo, "_lookup_export",
                             side_effect=AssertionError("补登后 extra.needAuth 精确命中应走详情")), \
                patch.object(browser, "save_browser_config",
                             side_effect=AssertionError("不得改写后台账号绑定")):
            result = qo.lookup_order(self.db_path, SHOP, ORDER)
        self.assertEqual(result["shop"], SHOP)
        self.assertEqual(result["order_id"], ORDER)
        self.assertEqual(result["items"][0]["item_id"], ITEM)
        self.assertEqual(open_session.call_count, 2)
        self.assertEqual(manager.attempt_calls, [(self.db_path, False)])
        self.assertNotIn("secret.example", json.dumps(result, ensure_ascii=False))

    def test_managed_extra_need_auth_exact_match_does_not_relogin(self):
        self._write_shop_auto_config()
        self._insert_review_binding()
        manager = _FakeShopManager()
        session = FakeSession(
            list_payloads=[{
                "error": "",
                "extra": {"needAuth": True},
                "mainOrders": [order_payload()],
            }],
            detail=detail_payload(),
        )
        with patch.object(browser, "get_manager", return_value=manager), \
                patch.object(qo, "_open_session", return_value=session), \
                patch.object(qo, "_lookup_export",
                             side_effect=AssertionError("精确命中详情有效时不应回退导出")):
            result = qo.lookup_order(self.db_path, SHOP, ORDER)
        self.assertEqual(result["items"][0]["item_id"], ITEM)
        self.assertEqual(manager.attempt_calls, [])

    def test_managed_auto_relogin_old_config_uses_main_default(self):
        # 旧配置没有 auto_relogin 字段时，main 的 get_browser_config 默认 True。
        self._write_shop_auto_config(include_auto_relogin=False)
        self._insert_review_binding()
        manager = _FakeShopManager()
        need_auth = {"error": "", "extra": {"needAuth": True}, "mainOrders": []}
        sessions = iter([
            FakeSession(list_payloads=[need_auth]),
            FakeSession(),
        ])
        with patch.object(browser, "get_manager", return_value=manager), \
                patch.object(qo, "_open_session",
                             side_effect=lambda _db: next(sessions)), \
                patch.object(qo, "_lookup_export",
                             side_effect=AssertionError("旧配置默认开启时不应回退导出")):
            result = qo.lookup_order(self.db_path, SHOP, ORDER)
        self.assertEqual(result["order_id"], ORDER)
        self.assertEqual(manager.attempt_calls, [(self.db_path, False)])

    def test_managed_auto_relogin_refuses_shared_instance_without_target_shop(self):
        self._write_shop_auto_config()
        # 同一实例被两个店铺共享；未指定目标店铺时无法确认应补登哪一个。
        self._insert_review_binding(shop=SHOP, instance_id="a1b2c3d4")
        self._insert_review_binding(shop=OTHER_SHOP, instance_id="a1b2c3d4")
        manager = _FakeShopManager()
        with patch.object(browser, "get_manager", return_value=manager):
            results = (
                qms.attempt_managed_shop_relogin(self.db_path),
                qms.attempt_managed_shop_relogin(self.db_path, ""),
                qms.attempt_managed_shop_relogin(self.db_path, "默认店铺"),
            )
        for result in results:
            self.assertFalse(result.get("ok"))
            self.assertFalse(result.get("attempted"))
            self.assertTrue(result.get("skipped"))
            self.assertEqual(result.get("reason"), "no_target_shop")
        self.assertEqual(manager.attempt_calls, [])

    def test_managed_shared_instance_without_server_current_shop_refuses_relogin(self):
        self._write_shop_auto_config()
        # 同一实例绑定两个店铺；服务端没有独立确认当前店铺时，请求店名不足。
        self._insert_review_binding(shop=SHOP, instance_id="a1b2c3d4")
        self._insert_review_binding(shop=OTHER_SHOP, instance_id="a1b2c3d4")
        manager = _FakeShopManager()
        need_auth = {"error": "", "extra": {"needAuth": True}, "mainOrders": []}
        session = FakeSession(list_payloads=[need_auth])
        with patch.object(browser, "get_manager", return_value=manager), \
                patch.object(qo, "_open_session", return_value=session), \
                patch.object(qo, "_lookup_export",
                             side_effect=AssertionError("共享实例未确认当前店铺不应回退导出")):
            with self.assertRaises(qo.LookupUnavailable) as ctx:
                qo.lookup_order(self.db_path, SHOP, ORDER)
        message = str(ctx.exception)
        self.assertIn("绑定", message)
        self.assertIn("拒绝自动补登", message)
        self.assertIn("打开店铺登录窗", message)
        self.assertEqual(manager.attempt_calls, [])

        with patch.object(browser, "get_manager", return_value=manager):
            result = qms.attempt_managed_shop_relogin(self.db_path, SHOP)
        self.assertFalse(result.get("ok"))
        self.assertFalse(result.get("attempted"))
        self.assertTrue(result.get("skipped"))
        self.assertEqual(result.get("reason"), "binding_mismatch")
        self.assertEqual(manager.attempt_calls, [])

    def test_managed_shared_instance_allows_only_matching_server_current_shop(self):
        self._write_shop_auto_config()
        self._insert_review_binding(shop=SHOP, instance_id="a1b2c3d4")
        self._insert_review_binding(shop=OTHER_SHOP, instance_id="a1b2c3d4")
        manager = _FakeShopManager()
        # 只有服务端/管理器明确确认当前店铺就是目标店铺时才允许继续。
        manager.current_shop = SHOP
        need_auth = {"error": "", "extra": {"needAuth": True}, "mainOrders": []}
        sessions = iter([
            FakeSession(list_payloads=[need_auth]),
            FakeSession(),
        ])
        with patch.object(browser, "get_manager", return_value=manager), \
                patch.object(qo, "_open_session",
                             side_effect=lambda _db: next(sessions)):
            result = qo.lookup_order(self.db_path, SHOP, ORDER)
        self.assertEqual(result["order_id"], ORDER)
        self.assertEqual(manager.attempt_calls, [(self.db_path, False)])

    def test_managed_shared_instance_rejects_mismatched_server_current_shop(self):
        self._write_shop_auto_config()
        self._insert_review_binding(shop=SHOP, instance_id="a1b2c3d4")
        self._insert_review_binding(shop=OTHER_SHOP, instance_id="a1b2c3d4")
        manager = _FakeShopManager()
        manager.current_shop = OTHER_SHOP
        need_auth = {"error": "", "extra": {"needAuth": True}, "mainOrders": []}
        session = FakeSession(list_payloads=[need_auth])
        with patch.object(browser, "get_manager", return_value=manager), \
                patch.object(qo, "_open_session", return_value=session):
            with self.assertRaises(qo.LookupUnavailable):
                qo.lookup_order(self.db_path, SHOP, ORDER)
        self.assertEqual(manager.attempt_calls, [])

    def test_managed_shared_instance_requires_configured_server_shop_match(self):
        self._write_shop_auto_config()
        self._insert_review_binding(shop=SHOP, instance_id="a1b2c3d4")
        self._insert_review_binding(shop=OTHER_SHOP, instance_id="a1b2c3d4")
        manager = _FakeShopManager()
        need_auth = {"error": "", "extra": {"needAuth": True}, "mainOrders": []}
        sessions = iter([
            FakeSession(list_payloads=[need_auth]),
            FakeSession(),
        ])
        with patch.object(browser, "get_manager", return_value=manager), \
                patch.object(qms, "_configured_auth_shop", return_value=SHOP), \
                patch.object(qo, "_open_session",
                             side_effect=lambda _db: next(sessions)):
            result = qo.lookup_order(self.db_path, SHOP, ORDER)
        self.assertEqual(result["order_id"], ORDER)
        self.assertEqual(manager.attempt_calls, [(self.db_path, False)])

    def test_managed_shared_account_source_bindings_refuse_relogin(self):
        self._write_shop_auto_config()
        manager = _FakeShopManager()
        target = {
            "shop": SHOP,
            "enabled": True,
            "instance_id": "a1b2c3d4",
        }
        shared = {
            "shops": [
                target,
                {
                    "shop": OTHER_SHOP,
                    "enabled": True,
                    "instance_id": "a1b2c3d4",
                },
            ],
            "platform": browser._platform_name(),
        }
        need_auth = {"error": "", "extra": {"needAuth": True}, "mainOrders": []}
        session = FakeSession(list_payloads=[need_auth])
        with patch.object(browser, "get_manager", return_value=manager), \
                patch("miao.account_sources.get_shop_source", return_value=target), \
                patch("miao.account_sources.list_sources", return_value=shared), \
                patch.object(qo, "_open_session", return_value=session):
            with self.assertRaises(qo.LookupUnavailable) as ctx:
                qo.lookup_order(self.db_path, SHOP, ORDER)
        self.assertIn("拒绝自动补登", str(ctx.exception))
        self.assertEqual(manager.attempt_calls, [])

    def test_managed_security_verification_and_abnormal_status_never_relogin(self):
        self._write_shop_auto_config()
        self._insert_review_binding()
        manager = _FakeShopManager()
        cases = (
            (
                "200_slider",
                FakeResponse(
                    status=200,
                    json_data={
                        "error": "",
                        "extra": {
                            "needAuth": True,
                            "message": "请拖动滑块完成安全验证",
                        },
                        "mainOrders": [order_payload()],
                    },
                    url=qo.ORDER_LIST_URL,
                ),
            ),
            (
                "403_need_auth",
                FakeResponse(
                    status=403,
                    json_data={"extra": {"needAuth": True}, "mainOrders": []},
                    url=qo.ORDER_LIST_URL,
                ),
            ),
            (
                "503_need_auth",
                FakeResponse(
                    status=503,
                    json_data={"extra": {"needAuth": True}, "mainOrders": []},
                    url=qo.ORDER_LIST_URL,
                ),
            ),
            (
                "429_login_url",
                FakeResponse(
                    status=429,
                    text="<html>请稍后重试</html>",
                    url="https://login.taobao.com/member/login.jhtml?token=secret",
                ),
            ),
            (
                "429_need_auth_login_url",
                FakeResponse(
                    status=429,
                    json_data={"extra": {"needAuth": True}},
                    url="https://login.taobao.com/member/login.jhtml?token=secret",
                ),
            ),
        )
        for name, response in cases:
            with self.subTest(case=name):
                session = FakeSession(list_response=response)
                with patch.object(browser, "get_manager", return_value=manager), \
                        patch.object(qo, "_open_session", return_value=session), \
                        patch.object(qo, "_lookup_export",
                                     side_effect=AssertionError("安全验证/异常状态不应回退导出")):
                    with self.assertRaises(qo.LookupUnavailable) as ctx:
                        qo.lookup_order(self.db_path, SHOP, ORDER)
                message = str(ctx.exception)
                self.assertNotIn("secret", message)
        self.assertEqual(manager.attempt_calls, [])

    def test_managed_risk_in_url_or_location_never_relogin(self):
        self._write_shop_auto_config()
        self._insert_review_binding()
        manager = _FakeShopManager()
        cases = (
            (
                "200_login_punish_url",
                FakeResponse(
                    status=200,
                    text="",
                    url="https://login.taobao.com/punish?token=secret",
                ),
            ),
            (
                "200_location_punish",
                FakeResponse(
                    status=200,
                    text="",
                    headers={"Location": "https://trade.taobao.com/punish?token=secret"},
                    url=qo.ORDER_LIST_URL,
                ),
            ),
            (
                "302_login_punish_location",
                FakeResponse(
                    status=302,
                    text="",
                    headers={"Location": "https://login.taobao.com/punish?token=secret"},
                    url=qo.ORDER_LIST_URL,
                ),
            ),
            (
                "200_need_auth_punish_url",
                FakeResponse(
                    status=200,
                    json_data={
                        "error": "",
                        "extra": {"needAuth": True},
                        "mainOrders": [order_payload()],
                    },
                    url="https://trade.taobao.com/punish?token=secret",
                ),
            ),
        )
        for name, response in cases:
            with self.subTest(case=name):
                session = FakeSession(list_response=response)
                with patch.object(browser, "get_manager", return_value=manager), \
                        patch.object(qo, "_open_session", return_value=session), \
                        patch.object(qo, "_lookup_export",
                                     side_effect=AssertionError("URL/Location 风控不应回退导出")):
                    with self.assertRaises(qo.LookupUnavailable) as ctx:
                        qo.lookup_order(self.db_path, SHOP, ORDER)
                message = str(ctx.exception)
                self.assertIn("验证", message)
                self.assertIn("打开店铺登录窗", message)
                self.assertNotIn("secret", message)
        self.assertEqual(manager.attempt_calls, [])

    def test_managed_non_200_logout_or_need_auth_never_relogin(self):
        self._write_shop_auto_config()
        self._insert_review_binding()
        manager = _FakeShopManager()
        cases = (
            (
                "201_extra_need_auth",
                FakeResponse(
                    status=201,
                    json_data={
                        "error": "",
                        "extra": {"needAuth": True},
                        "mainOrders": [],
                    },
                    url=qo.ORDER_LIST_URL,
                ),
            ),
            (
                "201_top_need_auth",
                FakeResponse(
                    status=201,
                    json_data={"success": False, "needAuth": True, "mainOrders": []},
                    url=qo.ORDER_LIST_URL,
                ),
            ),
            (
                "202_need_auth",
                FakeResponse(
                    status=202,
                    json_data={"extra": {"needAuth": True}},
                    url=qo.ORDER_LIST_URL,
                ),
            ),
            (
                "201_login_url",
                FakeResponse(
                    status=201,
                    text="",
                    url="https://login.taobao.com/member/login.jhtml?token=secret",
                ),
            ),
            (
                "302_location_login",
                FakeResponse(
                    status=302,
                    text="",
                    headers={
                        "Location": "https://login.taobao.com/member/login.jhtml?token=secret"
                    },
                    url=qo.ORDER_LIST_URL,
                ),
            ),
            (
                "302_url_login",
                FakeResponse(
                    status=302,
                    text="",
                    url="https://login.taobao.com/member/login.jhtml?token=secret",
                ),
            ),
            (
                "200_success_false_need_auth",
                FakeResponse(
                    status=200,
                    json_data={"success": False, "extra": {"needAuth": True}},
                    url=qo.ORDER_LIST_URL,
                ),
            ),
            (
                "200_error_need_auth",
                FakeResponse(
                    status=200,
                    json_data={"error": "查询失败", "extra": {"needAuth": True}},
                    url=qo.ORDER_LIST_URL,
                ),
            ),
        )
        for name, response in cases:
            with self.subTest(case=name):
                session = FakeSession(list_response=response)
                with patch.object(browser, "get_manager", return_value=manager), \
                        patch.object(qo, "_open_session", return_value=session), \
                        patch.object(qo, "_lookup_export",
                                     side_effect=AssertionError("非安全 200 掉登不应回退导出")):
                    with self.assertRaises(qo.LookupUnavailable) as ctx:
                        qo.lookup_order(self.db_path, SHOP, ORDER)
                message = str(ctx.exception)
                self.assertIn("打开店铺登录窗", message)
                self.assertNotIn("secret", message)
        self.assertEqual(manager.attempt_calls, [])

    def test_managed_normal_200_login_url_still_relogins_once(self):
        self._write_shop_auto_config()
        self._insert_review_binding()
        manager = _FakeShopManager()
        sessions = iter([
            FakeSession(list_response=FakeResponse(
                status=200,
                text="",
                url="https://login.taobao.com/member/login.jhtml?token=secret",
            )),
            FakeSession(),
        ])
        with patch.object(browser, "get_manager", return_value=manager), \
                patch.object(qo, "_open_session",
                             side_effect=lambda _db: next(sessions)) as open_session, \
                patch.object(qo, "_lookup_export",
                             side_effect=AssertionError("正常200掉登补登后不应回退导出")):
            result = qo.lookup_order(self.db_path, SHOP, ORDER)
        self.assertEqual(result["order_id"], ORDER)
        self.assertEqual(open_session.call_count, 2)
        self.assertEqual(manager.attempt_calls, [(self.db_path, False)])

    def test_managed_extra_need_auth_detail_incomplete_or_reauth_no_export(self):
        self._write_shop_auto_config()
        manager = _FakeShopManager()
        list_with_extra = {
            "error": "",
            "extra": {"needAuth": True},
            "mainOrders": [order_payload()],
        }
        detail_missing_seller = detail_payload()
        detail_missing_seller["mainOrder"].pop("seller", None)
        cases = (
            ("missing_seller", detail_missing_seller, "缺少店铺信息"),
            ("missing_main_order", {"extra": {}}, "详情返回异常"),
            ("detail_need_auth", {"extra": {"needAuth": True}}, "千牛订单查询需要重新授权"),
        )
        for name, detail, expected in cases:
            with self.subTest(case=name):
                session = FakeSession(list_payloads=[list_with_extra], detail=detail)
                with patch.object(browser, "get_manager", return_value=manager), \
                        patch.object(qo, "_open_session", return_value=session), \
                        patch.object(qo, "_lookup_export",
                                     side_effect=AssertionError("详情不全/拒绝授权不应回退导出")):
                    with self.assertRaises(qo.LookupUnavailable) as ctx:
                        qo.lookup_order(self.db_path, SHOP, ORDER)
                self.assertIn(expected, str(ctx.exception))
        self.assertEqual(manager.attempt_calls, [])

    def test_managed_auto_relogin_is_deduplicated_for_concurrent_callers(self):
        self._write_shop_auto_config()
        self._insert_review_binding()
        started = threading.Event()
        release = threading.Event()

        def hook():
            started.set()
            release.wait(timeout=5.0)

        manager = _FakeShopManager(attempt_hook=hook)
        results = []

        def worker():
            results.append(qms.attempt_managed_shop_relogin(self.db_path, SHOP))

        with patch.object(browser, "get_manager", return_value=manager):
            first = threading.Thread(target=worker)
            first.start()
            self.assertTrue(started.wait(timeout=5.0))
            second = threading.Thread(target=worker)
            second.start()
            time.sleep(0.05)
            release.set()
            first.join(timeout=5.0)
            second.join(timeout=5.0)
            third = qms.attempt_managed_shop_relogin(self.db_path, SHOP)
        self.assertEqual(len(results), 2)
        self.assertTrue(all(result.get("ok") for result in results))
        self.assertEqual(manager.attempt_calls, [(self.db_path, False)])
        self.assertFalse(third.get("ok"))
        self.assertEqual(third.get("reason"), "cooldown")
        self.assertEqual(manager.attempt_calls, [(self.db_path, False)])

    def test_non_managed_path_still_uses_chrome_cookie_loader(self):
        session = _CookieSession()
        with patch.object(qo, "_load_cookies",
                          return_value=[(".taobao.com", "unb", "u"), (".taobao.com", "cookie2", "c")]) as load, \
                patch.object(qo, "_new_session", return_value=session), \
                patch.object(qms, "load_managed_shop_cookies", side_effect=AssertionError("不应读取受管会话")), \
                patch.object(browser, "get_manager", side_effect=AssertionError("不应访问受管浏览器")):
            opened = qo._open_session(self.db_path)
        self.assertIs(opened, session)
        load.assert_called_once_with(self.db_path)
        self.assertEqual(
            {name for name, _, _ in session.cookies.set_calls},
            {"unb", "cookie2"},
        )


if __name__ == "__main__":
    unittest.main()
