"""补单查单同商品多 SKU 契约：sku_details 保留、汇总、白名单、去重与隐私。"""
from __future__ import annotations

import copy
import json
import os
from pathlib import Path
import tempfile
import types
import unittest
from unittest.mock import patch

from miao import db, qianniu_orders as qo, qianniu_page_import as qpi, schema, supplements as sp

SHOP = "测试店铺"
ORDER = "5127978385018000637"
ITEM = "1103152902343"
SUB_1 = "5127978385018000638"
SUB_2 = "5127978385018000639"
SUB_3 = "5127978385018000640"
SKU_A = "皓月白"
SKU_B = "介绍"
PAY_TIME = "2026-12-17 09:42:51"
CREATE_TIME = "2026-12-17 09:40:37"


class FakeResponse:
    def __init__(self, *, json_data=None, status=200, url=""):
        self.status_code = status
        self._json_data = json_data
        self.text = json.dumps(json_data, ensure_ascii=False) if json_data is not None else ""
        self.headers = {}
        self.url = url

    def json(self):
        if self._json_data is None:
            raise ValueError("not json")
        return self._json_data


class FakeSession:
    def __init__(self, order, detail):
        self.order = order
        self.detail = detail
        self.calls = []
        self.closed = False

    def post(self, url, data=None, headers=None, timeout=None, allow_redirects=True):
        self.calls.append(("POST", url, data))
        return FakeResponse(json_data={"mainOrders": [self.order]}, url=url)

    def get(self, url, params=None, headers=None, timeout=None, allow_redirects=True):
        self.calls.append(("GET", url, params))
        return FakeResponse(json_data=self.detail, url=url)

    def close(self):
        self.closed = True


class FakeAdapter:
    def __init__(self, result):
        self.result = result
        self.calls = []

    def lookup_order(self, *args, **kwargs):
        self.calls.append((args, kwargs))
        return self.result


class FakePreviewAdapter:
    def __init__(self, result):
        self.result = result
        self.calls = []

    def preview_snapshot(self, shop, order_id, snapshot):
        self.calls.append((shop, order_id, snapshot))
        return self.result


class FakeBatchAdapter:
    def __init__(self, mapping):
        self.mapping = mapping
        self.calls = []

    def lookup_orders(self, db_path, shop, order_ids):
        self.calls.append((db_path, shop, list(order_ids)))
        return self.mapping, False


def _list_sub(sid, sku, quantity="1", *, item_id=ITEM, title="同款商品"):
    sku_text = []
    if sku is not None:
        sku_text = [{"visible": "SOLID", "name": "商品规格", "value": sku}]
    return {
        "idStr": sid,
        "quantity": quantity,
        "priceInfo": {"realTotal": "164.27"},
        "itemInfo": {
            "itemId": item_id,
            "title": title,
            "skuText": sku_text,
        },
    }


def _detail_sub(sid, sku, quantity="1", *, item_id=ITEM, title="同款商品"):
    sku_text = []
    if sku is not None:
        sku_text = [{
            "type": "line",
            "content": [{
                "type": "namevalue",
                "value": {"name": "商品规格：", "value": sku},
            }],
        }]
    return {
        "idStr": sid,
        "quantity": quantity,
        "priceInfo": "164.27<br>",
        "itemInfo": {
            "itemId": item_id,
            "title": title,
            "skuText": sku_text,
        },
    }


def build_order(
    order_id=ORDER,
    *,
    skus=(SKU_A, SKU_B),
    quantities=None,
    sids=None,
    item_id=ITEM,
    title="同款商品",
    fee="328.54",
    detail_fee=None,
):
    quantities = tuple(quantities or ("1",) * len(skus))
    sids = tuple(sids or (SUB_1, SUB_2, SUB_3)[:len(skus)])
    order = {
        "id": order_id,
        "orderInfo": {"id": order_id, "createTime": CREATE_TIME},
        "payInfo": {"actualFee": fee},
        "subOrders": [
            _list_sub(sid, sku, quantity, item_id=item_id, title=title)
            for sid, sku, quantity in zip(sids, skus, quantities)
        ],
    }
    detail = {
        "mainOrder": {
            "seller": {"nick": SHOP, "id": 123},
            "orderInfo": {"lines": [{"type": "line", "content": [
                {"type": "namevalue", "value": {"name": "订单编号:", "value": order_id}},
                {"type": "namevalue", "value": {"name": "成交时间:", "value": CREATE_TIME}},
                {"type": "namevalue", "value": {"name": "付款时间:", "value": PAY_TIME}},
            ]}]},
            "subOrders": [
                _detail_sub(sid, sku, quantity, item_id=item_id, title=title)
                for sid, sku, quantity in zip(sids, skus, quantities)
            ],
        },
        "orderBar": {"nodes": [
            {"date": CREATE_TIME, "text": "买家下单"},
            {"date": PAY_TIME, "text": "买家付款"},
        ]},
    }
    if detail_fee is not None:
        detail["mainOrder"]["payInfo"] = {"actualFee": detail_fee}
    return order, detail


def page_snapshot(order, detail, *, order_id=ORDER, shop=SHOP, item_id=ITEM):
    snapshots = {
        sub["idStr"]: {
            "item_id": item_id,
            "trade_id": sub["idStr"],
            "order_id": order_id,
            "source": "itemSnapDO",
        }
        for sub in order["subOrders"]
        if isinstance(sub, dict) and sub.get("idStr")
    }
    return {
        "schema": qpi.PAGE_IMPORT_SCHEMA,
        "captured_at": "2026-12-17T09:43:00+08:00",
        "order_id": order_id,
        "shop": shop,
        "order": order,
        "detail": detail,
        "snapshots": snapshots,
    }


class SkuDetailsContractTests(unittest.TestCase):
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
        self._managed = patch.object(qo, "_is_managed_shop_mode", return_value=False)
        self._managed.start()
        self.addCleanup(self._managed.stop)

    def expected_multi_item(self, *, amount=328.54, units=2):
        return {
            "item_id": ITEM,
            "title": "同款商品",
            "sku": None,
            "paid_at": "2026-12-17T09:42",
            "amount": amount,
            "units": units,
            "sku_details": [
                {"sku": SKU_A, "units": 1},
                {"sku": SKU_B, "units": 1},
            ],
        }

    def live_session(self, order, detail):
        return FakeSession(order, detail)

    def test_reported_order_merges_two_skus_into_one_row_with_details(self):
        order, detail = build_order()
        with patch.object(qo, "_open_session", side_effect=lambda *a, **k: self.live_session(order, detail)):
            result = qo.lookup_order(self.db_path, SHOP, ORDER)
        self.assertEqual(result, {
            "shop": SHOP,
            "order_id": ORDER,
            "items": [self.expected_multi_item()],
        })
        with patch.object(qo, "_open_session", side_effect=lambda *a, **k: self.live_session(order, detail)):
            via_supplements = sp.lookup_order(
                self.db_path, {"shop": SHOP, "order_id": ORDER}
            )
        self.assertEqual(via_supplements["items"], [self.expected_multi_item()])

    def test_single_batch_and_snapshot_paths_return_the_same_sku_details(self):
        order, detail = build_order()
        snapshot = page_snapshot(order, detail)
        expected_items = [self.expected_multi_item()]

        preview = qo.preview_snapshot(SHOP, ORDER, snapshot)
        self.assertEqual(preview["items"], expected_items)
        supplement_preview = sp.preview_order({
            "shop": SHOP,
            "order_id": ORDER,
            "snapshot": snapshot,
        })
        self.assertEqual(supplement_preview["items"], expected_items)

        with patch.object(qo, "_open_session", side_effect=lambda *a, **k: self.live_session(order, detail)):
            single = qo.lookup_order(self.db_path, SHOP, ORDER)
        self.assertEqual(single["items"], expected_items)

        with patch.object(qo, "_open_session", side_effect=lambda *a, **k: self.live_session(order, detail)):
            batch_results, halted = qo.lookup_orders(self.db_path, SHOP, [ORDER])
        self.assertFalse(halted)
        self.assertEqual(batch_results[ORDER]["items"], expected_items)

        with patch.object(qo, "_open_session", side_effect=lambda *a, **k: self.live_session(order, detail)):
            supplement_batch = sp.lookup_orders(
                self.db_path, {"shop": SHOP, "order_ids": [ORDER]}
            )
        self.assertFalse(supplement_batch["halted"])
        self.assertEqual(supplement_batch["results"][0]["items"], expected_items)

    def test_same_sku_units_sum_and_single_spec_keeps_legacy_shape(self):
        order, detail = build_order(
            skus=(SKU_A, SKU_A, SKU_B),
            quantities=("1", "2", "1"),
            sids=(SUB_1, SUB_2, SUB_3),
        )
        result = qo.preview_snapshot(SHOP, ORDER, page_snapshot(order, detail))
        self.assertEqual(result["items"], [{
            "item_id": ITEM,
            "title": "同款商品",
            "sku": None,
            "paid_at": "2026-12-17T09:42",
            "amount": 328.54,
            "units": 4,
            "sku_details": [
                {"sku": SKU_A, "units": 3},
                {"sku": SKU_B, "units": 1},
            ],
        }])

        order, detail = build_order(
            skus=(SKU_A, SKU_A), quantities=("1", "2"),
        )
        result = qo.preview_snapshot(SHOP, ORDER, page_snapshot(order, detail))
        self.assertEqual(result["items"], [{
            "item_id": ITEM,
            "title": "同款商品",
            "sku": SKU_A,
            "paid_at": "2026-12-17T09:42",
            "amount": 328.54,
            "units": 3,
        }])

        legacy = {
            "shop": SHOP,
            "order_id": ORDER,
            "items": [
                {"item_id": ITEM, "title": "商品A", "sku": SKU_A,
                 "paid_at": "2026-12-17T09:42", "amount": 100, "units": 1},
                {"item_id": ITEM, "title": "商品A", "sku": SKU_B,
                 "paid_at": "2026-12-17T09:42", "amount": 100, "units": 1},
            ],
        }
        with patch.object(sp, "qianniu_orders", FakeAdapter(legacy)):
            legacy_result = sp.lookup_order(
                self.db_path, {"shop": SHOP, "order_id": ORDER}
            )
        self.assertEqual(legacy_result["items"], [{
            "item_id": ITEM,
            "title": "商品A",
            "sku": None,
            "paid_at": "2026-12-17T09:42",
            "amount": 200,
            "units": 2,
            "sku_details": [
                {"sku": SKU_A, "units": 1},
                {"sku": SKU_B, "units": 1},
            ],
        }])

    def test_legacy_adapter_rows_synthesize_details_and_aggregate_same_sku(self):
        raw = {
            "shop": SHOP,
            "order_id": ORDER,
            "items": [
                {"item_id": ITEM, "title": "商品A", "sku": SKU_A,
                 "paid_at": "2026-12-17T09:42", "amount": 10, "units": 1},
                {"item_id": ITEM, "title": "商品A", "sku": SKU_B,
                 "paid_at": "2026-12-17T09:42", "amount": 20, "units": 2},
                {"item_id": ITEM, "title": "商品A", "sku": SKU_A,
                 "paid_at": "2026-12-17T09:42", "amount": 30, "units": 2},
                {"item_id": "300000000002", "title": "商品B", "sku": "S",
                 "paid_at": "2026-12-17T09:42", "amount": 5, "units": 1},
                {"item_id": "300000000002", "title": "商品B", "sku": "S",
                 "paid_at": "2026-12-17T09:42", "amount": 5, "units": 3},
                {"item_id": "300000000003", "title": "商品C", "sku": "C",
                 "paid_at": "2026-12-17T09:42", "amount": 5, "units": 1},
                {"item_id": "300000000003", "title": "商品C", "sku": "C",
                 "paid_at": "2026-12-17T09:42", "amount": 5, "units": None},
                {"item_id": "300000000004", "title": "商品D", "sku": None,
                 "paid_at": "2026-12-17T09:42", "amount": 5, "units": 1},
                {"item_id": "300000000004", "title": "商品D", "sku": "D",
                 "paid_at": "2026-12-17T09:42", "amount": 5, "units": 2},
                {"item_id": "300000000005", "title": "商品E", "sku": None,
                 "paid_at": "2026-12-17T09:42", "amount": 5, "units": 1},
                {"item_id": "300000000005", "title": "商品E", "sku": None,
                 "paid_at": "2026-12-17T09:42", "amount": 5, "units": 2},
            ],
        }
        with patch.object(sp, "qianniu_orders", FakeAdapter(raw)):
            result = sp.lookup_order(
                self.db_path, {"shop": SHOP, "order_id": ORDER}
            )
        self.assertEqual(result["items"], [
            {
                "item_id": ITEM,
                "title": "商品A",
                "sku": None,
                "paid_at": "2026-12-17T09:42",
                "amount": 60,
                "units": 5,
                "sku_details": [
                    {"sku": SKU_A, "units": 3},
                    {"sku": SKU_B, "units": 2},
                ],
            },
            {
                "item_id": "300000000002",
                "title": "商品B",
                "sku": "S",
                "paid_at": "2026-12-17T09:42",
                "amount": 10,
                "units": 4,
            },
            {
                "item_id": "300000000003",
                "title": "商品C",
                "sku": "C",
                "paid_at": "2026-12-17T09:42",
                "amount": 10,
                "units": None,
                "sku_details": [{"sku": "C", "units": None}],
            },
            {
                "item_id": "300000000004",
                "title": "商品D",
                "sku": None,
                "paid_at": "2026-12-17T09:42",
                "amount": 10,
                "units": 3,
                "sku_details": [
                    {"sku": None, "units": 1},
                    {"sku": "D", "units": 2},
                ],
            },
            {
                "item_id": "300000000005",
                "title": "商品E",
                "sku": None,
                "paid_at": "2026-12-17T09:42",
                "amount": 10,
                "units": 3,
            },
        ])

    def test_single_row_duplicate_sku_details_entries_are_aggregated(self):
        raw = {
            "shop": SHOP,
            "order_id": ORDER,
            "items": [{
                "item_id": ITEM,
                "title": "商品A",
                "sku": None,
                "paid_at": "2026-12-17T09:42",
                "amount": 328.54,
                "units": 4,
                "sku_details": [
                    {"sku": SKU_A, "units": 1, "buyer": "PRIVATE"},
                    {"sku": SKU_A, "units": 2},
                    {"sku": SKU_B, "units": 1},
                    {"sku": SKU_B, "units": None},
                ],
            }],
        }
        with patch.object(sp, "qianniu_orders", FakeAdapter(raw)):
            result = sp.lookup_order(
                self.db_path, {"shop": SHOP, "order_id": ORDER}
            )
        self.assertEqual(result["items"], [{
            "item_id": ITEM,
            "title": "商品A",
            "sku": None,
            "paid_at": "2026-12-17T09:42",
            "amount": 328.54,
            "units": 4,
            "sku_details": [
                {"sku": SKU_A, "units": 3},
                {"sku": SKU_B, "units": None},
            ],
        }])
        self.assertNotIn("PRIVATE", json.dumps(result, ensure_ascii=False))

    def test_legacy_adapter_details_are_synthesized_in_preview_and_batch(self):
        raw = {
            "shop": SHOP,
            "order_id": ORDER,
            "items": [
                {"item_id": ITEM, "title": "商品A", "sku": SKU_A,
                 "paid_at": "2026-12-17T09:42", "amount": 10, "units": 1},
                {"item_id": ITEM, "title": "商品A", "sku": SKU_B,
                 "paid_at": "2026-12-17T09:42", "amount": 20, "units": 2},
            ],
        }
        expected = [{
            "item_id": ITEM,
            "title": "商品A",
            "sku": None,
            "paid_at": "2026-12-17T09:42",
            "amount": 30,
            "units": 3,
            "sku_details": [
                {"sku": SKU_A, "units": 1},
                {"sku": SKU_B, "units": 2},
            ],
        }]
        with patch.object(sp, "qianniu_orders", FakePreviewAdapter(raw)):
            preview = sp.preview_order({
                "shop": SHOP,
                "order_id": ORDER,
                "snapshot": {"schema": qpi.PAGE_IMPORT_SCHEMA},
            })
        self.assertEqual(preview["items"], expected)
        with patch.object(sp, "qianniu_orders", FakeBatchAdapter({ORDER: raw})):
            batch = sp.lookup_orders(
                self.db_path, {"shop": SHOP, "order_ids": [ORDER]}
            )
        self.assertEqual(batch["results"][0]["items"], expected)

    def test_partial_missing_sku_or_units_stay_null_without_guessing(self):
        order, detail = build_order(skus=(SKU_A, None), quantities=("1", "2"))
        result = qo.preview_snapshot(SHOP, ORDER, page_snapshot(order, detail))
        self.assertEqual(result["items"], [{
            "item_id": ITEM,
            "title": "同款商品",
            "sku": None,
            "paid_at": "2026-12-17T09:42",
            "amount": 328.54,
            "units": 3,
            "sku_details": [
                {"sku": SKU_A, "units": 1},
                {"sku": None, "units": 2},
            ],
        }])

        order, detail = build_order(skus=(SKU_A, SKU_A), quantities=("1", None))
        result = qo.preview_snapshot(SHOP, ORDER, page_snapshot(order, detail))
        self.assertEqual(result["items"], [{
            "item_id": ITEM,
            "title": "同款商品",
            "sku": SKU_A,
            "paid_at": "2026-12-17T09:42",
            "amount": 328.54,
            "units": None,
            "sku_details": [{"sku": SKU_A, "units": None}],
        }])

        order, detail = build_order(skus=(None, None), quantities=("1", "2"))
        result = qo.preview_snapshot(SHOP, ORDER, page_snapshot(order, detail))
        self.assertEqual(result["items"], [{
            "item_id": ITEM,
            "title": "同款商品",
            "sku": None,
            "paid_at": "2026-12-17T09:42",
            "amount": 328.54,
            "units": 3,
        }])

    def test_supplement_whitelist_only_keeps_sku_and_units(self):
        raw = {
            "shop": SHOP,
            "order_id": ORDER,
            "buyer_nick": "隐私买家",
            "receiver": {"name": "张三", "mobile": "13800000000"},
            "items": [{
                "item_id": ITEM,
                "title": "同款商品",
                "sku": None,
                "paid_at": "2026-12-17T09:42",
                "amount": 328.54,
                "units": 3,
                "sku_details": [
                    {"sku": f" {SKU_A} ", "units": "2", "buyer": "PRIVATE_BUYER",
                     "phone": "13900000000", "raw": {"token": "secret-token"}},
                    {"sku": SKU_B, "units": 1.0, "address": "秘密路1号"},
                    "not-a-dict",
                ],
                "receiver_phone": "13800000000",
                "created_at": "2020-01-01T00:00",
            }],
        }
        before = self.db_path.read_bytes()
        with patch.object(sp, "qianniu_orders", FakeAdapter(raw)):
            result = sp.lookup_order(self.db_path, {"shop": SHOP, "order_id": ORDER})
        self.assertEqual(result["items"], [{
            "item_id": ITEM,
            "title": "同款商品",
            "sku": None,
            "paid_at": "2026-12-17T09:42",
            "amount": 328.54,
            "units": 3,
            "sku_details": [
                {"sku": SKU_A, "units": 2},
                {"sku": SKU_B, "units": 1},
            ],
        }])
        encoded = json.dumps(result, ensure_ascii=False)
        for secret in (
            "隐私买家", "张三", "13800000000", "13900000000", "秘密路1号",
            "PRIVATE_BUYER", "secret-token", "buyer", "phone", "address", "raw",
            "receiver", "created_at",
        ):
            self.assertNotIn(secret, encoded)
        self.assertEqual(self.db_path.read_bytes(), before)

    def test_supplement_secondary_aggregation_sums_same_sku_and_keeps_missing_null(self):
        raw = {
            "shop": SHOP,
            "order_id": ORDER,
            "items": [
                {"item_id": ITEM, "title": "商品A", "sku": None,
                 "paid_at": "2026-12-17T09:42", "amount": 80.1, "units": 2,
                 "sku_details": [
                     {"sku": SKU_A, "units": 1, "buyer": "PRIVATE"},
                     {"sku": SKU_B, "units": 1},
                 ]},
                {"item_id": int(ITEM), "title": "商品A", "sku": None,
                 "paid_at": "2026-12-17T09:42:59+08:00", "amount": "19.9", "units": "1",
                 "sku_details": [
                     {"sku": SKU_A, "units": 2},
                     {"sku": SKU_B, "units": None},
                 ]},
            ],
        }
        with patch.object(sp, "qianniu_orders", FakeAdapter(raw)):
            result = sp.lookup_order(self.db_path, {"shop": SHOP, "order_id": ORDER})
        self.assertEqual(result["items"], [{
            "item_id": ITEM,
            "title": "商品A",
            "sku": None,
            "paid_at": "2026-12-17T09:42",
            "amount": 100,
            "units": 3,
            "sku_details": [
                {"sku": SKU_A, "units": 3},
                {"sku": SKU_B, "units": None},
            ],
        }])
        self.assertNotIn("PRIVATE", json.dumps(result, ensure_ascii=False))

    def test_conflict_rows_and_export_rows_keep_sku_details(self):
        order, detail = build_order(detail_fee="300.00")
        snapshot = page_snapshot(order, detail)
        adapter_result = qo.preview_snapshot(SHOP, ORDER, snapshot)
        self.assertEqual(
            [item["sku_details"] for item in adapter_result["items"]],
            [
                [{"sku": SKU_A, "units": 1}],
                [{"sku": SKU_B, "units": 1}],
            ],
        )
        merged = sp.preview_order({
            "shop": SHOP,
            "order_id": ORDER,
            "snapshot": snapshot,
        })
        self.assertEqual(merged["items"], [{
            "item_id": ITEM,
            "title": "同款商品",
            "sku": None,
            "paid_at": "2026-12-17T09:42",
            "amount": None,
            "units": 2,
            "sku_details": [
                {"sku": SKU_A, "units": 1},
                {"sku": SKU_B, "units": 1},
            ],
        }])

        csv_path = Path(self.db_path).parent / "orders.csv"
        csv_path.write_text(
            "店铺名称,订单编号,商品ID,子订单编号,商品规格,付款时间,购买数量,商品实付金额\n"
            f"{SHOP},{ORDER},{ITEM},{SUB_1},{SKU_A},2026-12-17 09:42:51,1,164.27\n"
            f"{SHOP},{ORDER},{ITEM},{SUB_2},{SKU_B},2026-12-17 09:42:51,1,164.27\n",
            encoding="utf-8-sig",
        )
        os.environ["MIAO_QIANNIU_ORDER_EXPORT"] = str(csv_path)
        with patch.object(
            qo, "_open_session",
            side_effect=qo._LiveUnavailable("实时查询不可用"),
        ):
            exported = qo.lookup_order(self.db_path, SHOP, ORDER)
        self.assertEqual(exported["items"], [{
            "item_id": ITEM,
            "title": None,
            "sku": None,
            "paid_at": "2026-12-17T09:42",
            "amount": 328.54,
            "units": 2,
            "sku_details": [
                {"sku": SKU_A, "units": 1},
                {"sku": SKU_B, "units": 1},
            ],
        }])
        with patch.object(
            qo, "_open_session",
            side_effect=qo._LiveUnavailable("实时查询不可用"),
        ):
            via_supplements = sp.lookup_order(
                self.db_path, {"shop": SHOP, "order_id": ORDER}
            )
        self.assertEqual(via_supplements["items"], exported["items"])

    def test_duplicate_suborders_do_not_double_units_or_sku_details(self):
        order, detail = build_order()
        order["subOrders"].append(copy.deepcopy(order["subOrders"][0]))
        detail["mainOrder"]["subOrders"].append(
            copy.deepcopy(detail["mainOrder"]["subOrders"][0])
        )
        result = qo.preview_snapshot(SHOP, ORDER, page_snapshot(order, detail))
        self.assertEqual(result["items"], [self.expected_multi_item()])

        conflict_order, conflict_detail = build_order()
        conflicting = copy.deepcopy(conflict_order["subOrders"][0])
        conflicting["itemInfo"]["skuText"][0]["value"] = SKU_B
        conflict_order["subOrders"].append(conflicting)
        with self.assertRaises(qo.LookupUnavailable):
            qo.preview_snapshot(
                SHOP, ORDER, page_snapshot(conflict_order, conflict_detail)
            )

        csv_path = Path(self.db_path).parent / "duplicate.csv"
        csv_path.write_text(
            "店铺名称,订单编号,商品ID,子订单编号,商品规格,付款时间,购买数量,商品实付金额\n"
            f"{SHOP},{ORDER},{ITEM},{SUB_1},{SKU_A},2026-12-17 09:42:51,1,164.27\n"
            f"{SHOP},{ORDER},{ITEM},{SUB_1},{SKU_A},2026-12-17 09:42:51,1,164.27\n"
            f"{SHOP},{ORDER},{ITEM},{SUB_2},{SKU_B},2026-12-17 09:42:51,1,164.27\n",
            encoding="utf-8-sig",
        )
        os.environ["MIAO_QIANNIU_ORDER_EXPORT"] = str(csv_path)
        with patch.object(
            qo, "_open_session",
            side_effect=qo._LiveUnavailable("实时查询不可用"),
        ):
            exported = qo.lookup_order(self.db_path, SHOP, ORDER)
        self.assertEqual(exported["items"][0]["units"], 2)
        self.assertEqual(exported["items"][0]["sku_details"], [
            {"sku": SKU_A, "units": 1},
            {"sku": SKU_B, "units": 1},
        ])

    def test_registration_keeps_amount_units_buyers_uv_and_channel_once(self):
        order, detail = build_order()
        with patch.object(qo, "_open_session", side_effect=lambda *a, **k: self.live_session(order, detail)):
            preview = sp.lookup_order(
                self.db_path, {"shop": SHOP, "order_id": ORDER}
            )
        item = preview["items"][0]
        record = sp.add_order(self.db_path, {
            "shop": preview["shop"],
            "item_id": item["item_id"],
            "order_id": preview["order_id"],
            "paid_at": item["paid_at"],
            "amount": item["amount"],
            "units": item["units"],
            "buyers": 1,
            "uv": 1,
            "channel": "search",
        })
        self.assertEqual(
            (record["amount"], record["units"], record["buyers"], record["uv"], record["channel"]),
            (328.54, 2, 1, 1, "search"),
        )
        with db.read_connection(self.db_path) as conn:
            records = sp.list_orders(conn, SHOP)
        self.assertEqual(len(records), 1)
        self.assertEqual(
            (records[0]["amount"], records[0]["units"],
             records[0]["buyers"], records[0]["uv"], records[0]["channel"]),
            (328.54, 2, 1, 1, "search"),
        )


if __name__ == "__main__":
    unittest.main()
