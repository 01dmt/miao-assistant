"""补单登记批量查单 API：mock 适配器、顺序/去重/上限、错误隔离与全局阻断。"""
from __future__ import annotations

import base64
import http.client
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import threading
import types
import unittest
from unittest.mock import patch

from miao import db, schema, server, supplements

SHOP = "测试店"
OTHER_SHOP = "其他店"
ORDER_A = "000123"
ORDER_B = "5127467979613004201"
ORDER_C = "5127467979613004202"
ITEM_A = "300000000001"
ITEM_B = "300000000002"
TAG = "a" * 64


def raw_order(order_id, item_id=ITEM_A, *, amount=10, units=1, buyer_tag=None):
    payload = {
        "shop": SHOP,
        "order_id": order_id,
        "buyer_nick": "隐私买家",
        "receiver": {"name": "张三", "mobile": "13800000000"},
        "items": [{
            "item_id": item_id,
            "title": "  测试商品  ",
            "sku": "红色/L",
            "paid_at": "2026-11-26T10:30:45+08:00",
            "amount": amount,
            "units": units,
            "buyer": "隐私买家",
        }],
    }
    if buyer_tag is not None:
        payload["buyer_tag"] = buyer_tag
    return payload


_UNSET = object()


class FakeBatchAdapter:
    def __init__(self, mapping=None, halted=False, outcome=_UNSET, error=None):
        self.mapping = mapping if mapping is not None else {}
        self.halted = halted
        self.outcome = outcome
        self.error = error
        self.calls = []

    def lookup_orders(self, db_path, shop, order_ids):
        self.calls.append((db_path, shop, list(order_ids)))
        if self.error is not None:
            raise self.error
        if self.outcome is not _UNSET:
            return self.outcome
        return self.mapping, self.halted


class FakeSingleAdapter:
    def __init__(self, results=None, error=None):
        self.results = results if results is not None else {}
        self.error = error
        self.calls = []

    def lookup_order(self, db_path, shop, order_id):
        self.calls.append((db_path, shop, order_id))
        value = self.results.get(order_id)
        if isinstance(value, BaseException):
            raise value
        if callable(value):
            return value(db_path, shop, order_id)
        return value


class BatchHttpTests(unittest.TestCase):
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

    def post(self, payload):
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.client.request(
            "POST", "/api/supplements/lookup", body,
            {"Content-Type": "application/json"},
        )
        response = self.client.getresponse()
        return response.status, json.loads(response.read())

    def post_raw_with_host(self, body: bytes, host: str | None, headers: dict | None = None):
        self.client.putrequest(
            "POST", "/api/supplements/lookup", skip_host=True, skip_accept_encoding=True,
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

    def seed_database(self):
        with db.write_connection(self.db_path) as conn:
            schema.ensure_miao_schema(conn)
            conn.execute(
                "INSERT INTO watched_items(shop, item_id, alias, title, enabled, added_at, sort_order)"
                " VALUES (?, ?, ?, ?, 1, ?, 0)",
                (SHOP, ITEM_A, "已关注", "测试商品", "2026-11-26T00:00:00+08:00"),
            )
            conn.execute(
                "INSERT INTO supplement_orders(shop, item_id, order_id, paid_at, amount, units,"
                " buyers, uv, channel) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (SHOP, ITEM_A, ORDER_A, "2026-11-26T10:30", 10, 1, 1, 1, "none"),
            )
        return self.db_path.read_bytes()

    def test_batch_contract_skips_registered_dedupes_and_never_writes(self):
        before = self.seed_database()
        adapter = FakeBatchAdapter({
            ORDER_A: raw_order(ORDER_A, ITEM_A, amount=10, units=2, buyer_tag=TAG),
            ORDER_B: raw_order(ORDER_B, ITEM_B, amount="¥19.50", units=1),
        })
        with patch.object(supplements, "qianniu_orders", adapter), \
                patch.object(supplements, "write_connection", side_effect=AssertionError("批量查单不得写库")), \
                patch.object(supplements, "add_order", side_effect=AssertionError("批量查单不得自动登记")):
            status, data = self.post({
                "shop": f" {SHOP} ",
                "order_ids": [
                    f" {ORDER_A} ", "", "   ", ORDER_B, ORDER_A, "\t" + ORDER_B + "\n",
                ],
            })
        self.assertEqual(status, 200)
        self.assertEqual(set(data), {"shop", "results", "halted"})
        self.assertEqual(data["shop"], SHOP)
        self.assertIs(data["halted"], False)
        # 查前命中 ORDER_A：跳过千牛，仅把未登记的 ORDER_B 交给适配器。
        self.assertEqual(adapter.calls, [(self.db_path, SHOP, [ORDER_B])])
        self.assertEqual([entry["order_id"] for entry in data["results"]], [ORDER_A, ORDER_B])
        self.assertEqual(data["results"][0], {
            "shop": SHOP,
            "order_id": ORDER_A,
            "items": [],
            "skipped_registered": True,
            "registered_items": [{
                "shop": SHOP,
                "item_id": ITEM_A,
                "order_id": ORDER_A,
                "paid_at": "2026-11-26T10:30",
                "amount": 10,
                "units": 1,
                "buyers": 1,
                "uv": 1,
                "channel": "none",
            }],
        })
        self.assertEqual(data["results"][1], {
            "shop": SHOP,
            "order_id": ORDER_B,
            "items": [{
                "item_id": ITEM_B,
                "title": "测试商品",
                "sku": "红色/L",
                "paid_at": "2026-11-26T10:30",
                "amount": 19.5,
                "units": 1,
            }],
        })
        encoded = json.dumps(data, ensure_ascii=False)
        for secret in ("隐私买家", "张三", "13800000000", "buyer_nick", "receiver"):
            self.assertNotIn(secret, encoded)
        self.assertEqual(self.db_path.read_bytes(), before)

    def test_batch_aggregates_same_item_suborders_per_order(self):
        adapter = FakeBatchAdapter({
            ORDER_A: {
                "shop": SHOP,
                "order_id": ORDER_A,
                "items": [
                    {"item_id": ITEM_A, "title": "商品A", "sku": "红/L",
                     "paid_at": "2026-11-26T10:30", "amount": 80.1, "units": 2},
                    {"item_id": int(ITEM_A), "title": "商品A", "sku": "红/L",
                     "paid_at": "2026-11-26T10:30:59+08:00", "amount": "19.9", "units": "1"},
                ],
            },
            ORDER_B: {
                "shop": SHOP,
                "order_id": ORDER_B,
                "items": [
                    {"item_id": ITEM_B, "title": "商品B", "sku": None,
                     "paid_at": None, "amount": 5, "units": 1},
                ],
            },
        })
        with patch.object(supplements, "qianniu_orders", adapter):
            status, data = self.post({"shop": SHOP, "order_ids": [ORDER_A, ORDER_B]})
        self.assertEqual(status, 200)
        self.assertEqual(data["results"][0]["items"], [{
            "item_id": ITEM_A,
            "title": "商品A",
            "sku": "红/L",
            "paid_at": "2026-11-26T10:30",
            "amount": 100,
            "units": 3,
        }])
        self.assertEqual(data["results"][1]["items"][0]["item_id"], ITEM_B)

    def test_batch_validation_rejects_bad_payload_without_calling_adapter(self):
        adapter = FakeBatchAdapter({})
        too_many = [f"{index:04d}" for index in range(31)]
        cases = [
            {},
            {"shop": SHOP},
            {"order_ids": [ORDER_A]},
            {"shop": None, "order_ids": [ORDER_A]},
            {"shop": 123, "order_ids": [ORDER_A]},
            {"shop": "", "order_ids": [ORDER_A]},
            {"shop": "店" * 201, "order_ids": [ORDER_A]},
            {"shop": SHOP, "order_ids": None},
            {"shop": SHOP, "order_ids": ORDER_A},
            {"shop": SHOP, "order_ids": {"0": ORDER_A}},
            {"shop": SHOP, "order_ids": []},
            {"shop": SHOP, "order_ids": ["", "   "]},
            {"shop": SHOP, "order_ids": too_many},
            {"shop": SHOP, "order_ids": [ORDER_A, 123]},
            {"shop": SHOP, "order_ids": [ORDER_A, True]},
            {"shop": SHOP, "order_ids": [ORDER_A, None]},
            {"shop": SHOP, "order_ids": [ORDER_A, "bad\nid"]},
            {"shop": SHOP, "order_ids": [ORDER_A, "单" * 201]},
            {"shop": SHOP, "order_id": ORDER_A, "order_ids": [ORDER_B]},
            {"shop": SHOP, "order_id": None, "order_ids": [ORDER_B]},
        ]
        with patch.object(supplements, "qianniu_orders", adapter):
            for payload in cases:
                with self.subTest(payload=payload):
                    status, data = self.post(payload)
                    self.assertEqual(status, 400)
                    self.assertIn("error", data)
            status, data = self.post_raw_with_host(
                b"[1, 2, 3]", f"127.0.0.1:{self.port}",
            )
            self.assertEqual(status, 400)
            self.assertIn("error", data)
        self.assertEqual(adapter.calls, [])

    def test_batch_accepts_exactly_thirty_unique_orders(self):
        ids = [f"{index:04d}" for index in range(30)]
        adapter = FakeBatchAdapter({order_id: raw_order(order_id) for order_id in ids})
        with patch.object(supplements, "qianniu_orders", adapter):
            status, data = self.post({"shop": SHOP, "order_ids": ids})
        self.assertEqual(status, 200)
        self.assertEqual(len(data["results"]), 30)
        self.assertEqual([entry["order_id"] for entry in data["results"]], ids)
        self.assertEqual(adapter.calls, [(self.db_path, SHOP, ids)])

    def test_single_order_errors_do_not_bleed_and_are_sanitized(self):
        class OrderIdentityError(ValueError):
            pass

        adapter = FakeBatchAdapter({
            "A": raw_order("A"),
            "B": ValueError("order_id 不是有效的订单号"),
            "C": RuntimeError("token=secret buyer=张三"),
            "D": None,
            "E": LookupError("not found"),
            "F": OrderIdentityError("订单与店铺身份不一致 token=secret"),
            "G": {"shop": OTHER_SHOP, "order_id": "G", "items": [
                {"item_id": ITEM_A, "title": "不该泄露的订单"},
            ]},
            "H": raw_order("H", ITEM_B),
        })
        adapter.OrderIdentityError = OrderIdentityError
        with patch.object(supplements, "qianniu_orders", adapter):
            status, data = self.post({
                "shop": SHOP,
                "order_ids": ["A", "B", "C", "D", "E", "F", "G", "H"],
            })
        self.assertEqual(status, 200)
        self.assertIs(data["halted"], False)
        self.assertEqual([entry["order_id"] for entry in data["results"]],
                         ["A", "B", "C", "D", "E", "F", "G", "H"])
        results = {entry["order_id"]: entry for entry in data["results"]}
        self.assertEqual(results["A"]["items"][0]["item_id"], ITEM_A)
        self.assertEqual(results["H"]["items"][0]["item_id"], ITEM_B)
        for order_id in ("B", "C", "F", "G"):
            self.assertEqual(set(results[order_id]), {"shop", "order_id", "error"})
            self.assertEqual(results[order_id]["shop"], SHOP)
            self.assertTrue(results[order_id]["error"])
        for order_id in ("D", "E"):
            self.assertEqual(results[order_id], {"shop": SHOP, "order_id": order_id, "items": []})
        encoded = json.dumps(data, ensure_ascii=False)
        for secret in ("secret", "token", "张三", "buyer", "不该泄露的订单"):
            self.assertNotIn(secret, encoded)

    def test_global_block_halts_and_stops_returning_unprocessed_orders(self):
        adapter = FakeBatchAdapter({
            ORDER_A: raw_order(ORDER_A),
            ORDER_B: RuntimeError("千牛订单查询需要重新授权，请打开店铺登录窗后重试"),
        }, halted=True)
        with patch.object(supplements, "qianniu_orders", adapter):
            status, data = self.post({
                "shop": SHOP, "order_ids": [ORDER_A, ORDER_B, ORDER_C],
            })
        self.assertEqual(status, 200)
        self.assertIs(data["halted"], True)
        self.assertEqual([entry["order_id"] for entry in data["results"]],
                         [ORDER_A, ORDER_B])
        self.assertEqual(data["results"][0]["items"][0]["item_id"], ITEM_A)
        self.assertIn("error", data["results"][1])
        self.assertNotIn("order_id", data["results"][1].get("items", {}))

    def test_single_order_contract_and_retry_endpoint_are_preserved(self):
        adapter = FakeSingleAdapter({ORDER_A: raw_order(ORDER_A, buyer_tag=TAG)})
        with patch.object(supplements, "qianniu_orders", adapter):
            status, data = self.post({"shop": SHOP, "order_id": ORDER_A})
        self.assertEqual(status, 200)
        self.assertEqual(set(data), {"shop", "order_id", "items", "buyer_tag"})
        self.assertEqual(data["order_id"], ORDER_A)
        self.assertEqual(data["buyer_tag"], TAG)
        self.assertEqual(adapter.calls, [(self.db_path, SHOP, ORDER_A)])

        # 单号 + 批量参数互斥：不得误走单号或批量分支。
        adapter = FakeSingleAdapter({ORDER_A: raw_order(ORDER_A)})
        with patch.object(supplements, "qianniu_orders", adapter):
            status, data = self.post({
                "shop": SHOP, "order_id": ORDER_A, "order_ids": [ORDER_B],
            })
        self.assertEqual(status, 400)
        self.assertIn("error", data)
        self.assertEqual(adapter.calls, [])

    def test_fallback_adapter_with_only_single_lookup_keeps_order_isolation(self):
        adapter = FakeSingleAdapter({
            ORDER_A: raw_order(ORDER_A),
            ORDER_B: ValueError("order_id 不是有效的订单号"),
            ORDER_C: raw_order(ORDER_C, ITEM_B),
        })
        with patch.object(supplements, "qianniu_orders", adapter):
            status, data = self.post({
                "shop": SHOP, "order_ids": [ORDER_A, ORDER_B, ORDER_C],
            })
        self.assertEqual(status, 200)
        self.assertIs(data["halted"], False)
        self.assertEqual([entry["order_id"] for entry in data["results"]],
                         [ORDER_A, ORDER_B, ORDER_C])
        self.assertEqual(adapter.calls, [
            (self.db_path, SHOP, ORDER_A),
            (self.db_path, SHOP, ORDER_B),
            (self.db_path, SHOP, ORDER_C),
        ])
        self.assertEqual(data["results"][0]["items"][0]["item_id"], ITEM_A)
        self.assertIn("error", data["results"][1])
        self.assertEqual(data["results"][2]["items"][0]["item_id"], ITEM_B)

    def test_fallback_runtime_error_sets_halted_and_skips_remaining(self):
        adapter = FakeSingleAdapter({
            ORDER_A: raw_order(ORDER_A),
            ORDER_B: RuntimeError("千牛登录已失效，请打开店铺登录窗重新登录千牛后重试"),
            ORDER_C: raw_order(ORDER_C, ITEM_B),
        })
        with patch.object(supplements, "qianniu_orders", adapter):
            status, data = self.post({
                "shop": SHOP, "order_ids": [ORDER_A, ORDER_B, ORDER_C],
            })
        self.assertEqual(status, 200)
        self.assertIs(data["halted"], True)
        self.assertEqual([entry["order_id"] for entry in data["results"]],
                         [ORDER_A, ORDER_B])
        self.assertEqual(adapter.calls, [
            (self.db_path, SHOP, ORDER_A),
            (self.db_path, SHOP, ORDER_B),
        ])

    def test_lazy_adapter_imports_batch_module_and_supports_missing_batch_api(self):
        module = types.SimpleNamespace(
            lookup_orders=FakeBatchAdapter({ORDER_A: raw_order(ORDER_A)}).lookup_orders,
        )
        with patch.object(supplements, "qianniu_orders", supplements._LazyQianniuOrders()), \
                patch.object(supplements.importlib, "import_module", return_value=module):
            status, data = self.post({"shop": SHOP, "order_ids": [ORDER_A]})
        self.assertEqual(status, 200)
        self.assertEqual(data["results"][0]["items"][0]["item_id"], ITEM_A)

        legacy = types.SimpleNamespace(
            lookup_order=FakeSingleAdapter({ORDER_B: raw_order(ORDER_B)}).lookup_order,
        )
        with patch.object(supplements, "qianniu_orders", supplements._LazyQianniuOrders()), \
                patch.object(supplements.importlib, "import_module", return_value=legacy):
            status, data = self.post({"shop": SHOP, "order_ids": [ORDER_B]})
        self.assertEqual(status, 200)
        self.assertEqual(data["results"][0]["items"][0]["item_id"], ITEM_A)

    def test_adapter_unavailable_or_malformed_batch_response_is_safe_503(self):
        for outcome in (
            None,
            ({},),
            ({}, False, 1),
            ([], False),
            ("bad", False),
        ):
            with self.subTest(outcome=outcome):
                adapter = FakeBatchAdapter(outcome=outcome)
                with patch.object(supplements, "qianniu_orders", adapter):
                    status, data = self.post({"shop": SHOP, "order_ids": [ORDER_A]})
                self.assertEqual(status, 503)
                self.assertEqual(data.get("code"), "lookup_unavailable")

        with patch.object(supplements, "qianniu_orders", None), \
                patch.object(supplements.importlib, "import_module", side_effect=ImportError("missing")):
            status, data = self.post({"shop": SHOP, "order_ids": [ORDER_A]})
        self.assertEqual(status, 503)
        self.assertEqual(data.get("code"), "lookup_unavailable")

        with patch.object(supplements, "qianniu_orders", types.SimpleNamespace()):
            status, data = self.post({"shop": SHOP, "order_ids": [ORDER_A]})
        self.assertEqual(status, 503)
        self.assertEqual(data.get("code"), "lookup_unavailable")

        adapter = FakeBatchAdapter(error=RuntimeError("token=secret buyer=张三"))
        with patch.object(supplements, "qianniu_orders", adapter):
            status, data = self.post({"shop": SHOP, "order_ids": [ORDER_A]})
        self.assertEqual(status, 503)
        self.assertEqual(data.get("code"), "lookup_unavailable")
        encoded = json.dumps(data, ensure_ascii=False)
        for secret in ("token", "secret", "张三", "buyer"):
            self.assertNotIn(secret, encoded)

    def test_batch_without_auth_requires_loopback_and_local_host(self):
        body = json.dumps({"shop": SHOP, "order_ids": [ORDER_A]}).encode("utf-8")
        adapter = FakeBatchAdapter({ORDER_A: raw_order(ORDER_A)})
        with patch.object(supplements, "qianniu_orders", adapter):
            for host in (None, "", "evil.example:4320", "192.168.1.10:4320"):
                with self.subTest(host=host):
                    status, data = self.post_raw_with_host(body, host)
                    self.assertEqual(status, 403)
                    self.assertEqual(data.get("code"), "lookup_local_only")
            for header in ("X-Forwarded-For", "X-Real-IP", "Forwarded"):
                with self.subTest(header=header):
                    status, data = self.post_raw_with_host(
                        body, f"localhost:{self.port}", {header: "203.0.113.9"},
                    )
                    self.assertEqual(status, 403)
                    self.assertEqual(data.get("code"), "lookup_local_only")
            self.assertEqual(adapter.calls, [])
            status, data = self.post_raw_with_host(
                body, f"localhost:{self.port}",
            )
            self.assertEqual(status, 200)
            self.assertEqual(len(adapter.calls), 1)

    def test_batch_with_password_still_requires_basic_auth(self):
        srv = server.ThreadingHTTPServer(
            ("127.0.0.1", 0), server.make_handler(self.db_path, password="test-pass"),
        )
        self.addCleanup(srv.server_close)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.addCleanup(srv.shutdown)
        conn = http.client.HTTPConnection(*srv.server_address, timeout=5)
        self.addCleanup(conn.close)
        body = json.dumps({"shop": SHOP, "order_ids": [ORDER_A]}).encode("utf-8")
        adapter = FakeBatchAdapter({ORDER_A: raw_order(ORDER_A)})
        with patch.object(supplements, "qianniu_orders", adapter):
            conn.request("POST", "/api/supplements/lookup", body, {"Content-Type": "application/json"})
            response = conn.getresponse()
            response.read()
            self.assertEqual(response.status, 401)
            self.assertEqual(adapter.calls, [])

            auth = base64.b64encode(b"user:test-pass").decode("ascii")
            conn.request(
                "POST", "/api/supplements/lookup", body,
                {"Content-Type": "application/json", "Authorization": f"Basic {auth}"},
            )
            response = conn.getresponse()
            data = json.loads(response.read())
            self.assertEqual(response.status, 200)
            self.assertEqual(data["results"][0]["order_id"], ORDER_A)


class BatchUnitTests(unittest.TestCase):
    def test_direct_batch_call_accepts_shop_and_order_ids_arguments(self):
        adapter = FakeBatchAdapter({ORDER_A: raw_order(ORDER_A)})
        with patch.object(supplements, "qianniu_orders", adapter):
            data = supplements.lookup_orders("unused.sqlite3", SHOP, [ORDER_A])
        self.assertEqual(data, {
            "shop": SHOP,
            "results": [{
                "shop": SHOP,
                "order_id": ORDER_A,
                "items": [{
                    "item_id": ITEM_A,
                    "title": "测试商品",
                    "sku": "红色/L",
                    "paid_at": "2026-11-26T10:30",
                    "amount": 10,
                    "units": 1,
                }],
            }],
            "halted": False,
        })
        self.assertEqual(adapter.calls, [("unused.sqlite3", SHOP, [ORDER_A])])
        self.assertIs(supplements.lookup_batch, supplements.lookup_orders)

    def test_direct_batch_validates_non_object_payload(self):
        for payload in (None, [], "x", 1):
            with self.subTest(payload=payload):
                with self.assertRaises(ValueError):
                    supplements.lookup_orders("unused.sqlite3", payload)

    def test_halted_response_can_still_include_every_returned_entry(self):
        adapter = FakeBatchAdapter({
            ORDER_A: raw_order(ORDER_A),
            ORDER_B: RuntimeError("检测到滑块或安全验证，请完成验证后重试"),
        }, halted=True)
        with patch.object(supplements, "qianniu_orders", adapter):
            data = supplements.lookup_orders(
                "unused.sqlite3", {"shop": SHOP, "order_ids": [ORDER_A, ORDER_B]},
            )
        self.assertIs(data["halted"], True)
        self.assertEqual([entry["order_id"] for entry in data["results"]],
                         [ORDER_A, ORDER_B])
        self.assertIn("error", data["results"][1])


if __name__ == "__main__":
    unittest.main()
