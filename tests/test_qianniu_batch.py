"""千牛批量查单适配器测试：单会话、请求次数、漏单、乱序、部分失败、风控与隐私。

所有测试均为隔离模拟：临时 SQLite、假 HTTP 会话，不访问真实数据、不读取
Mac 主目录下的 Chrome 配置，也不启动子进程或访问网络。
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

from miao import browser
from miao import db, schema
from miao import qianniu_managed_session as qms
from miao import qianniu_orders as qo

SHOP = "测试店铺"
OTHER_SHOP = "其他店铺"
ITEM = "100000000001"
ITEM_2 = "100000000002"
CREATE_TIME = "2026-12-17 09:40:37"
PAY_TIME = "2026-12-17 09:42:51"


def oid(index: int) -> str:
    return f"900000000000000{index:04d}"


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


class _CookieJar:
    def __init__(self):
        self.set_calls = []

    def set(self, name, value, domain=None, **kwargs):
        self.set_calls.append((name, value, domain))


def list_payload(*orders):
    return {"error": "", "mainOrders": list(orders)}


def list_order(
    order_id,
    *,
    item_id=ITEM,
    title="测试商品标题",
    sku="测试规格A",
    fee="164.27",
    seller=SHOP,
    buyer_encode=None,
    buyer_nick="隐私买家",
    buyer_phone="13800000000",
):
    sub = {
        "idStr": order_id,
        "quantity": "1",
        "priceInfo": {"realTotal": "193.27"},
        "itemInfo": {
            "itemId": item_id,
            "title": title,
            "skuText": [{"visible": "SOLID", "name": "商品规格", "value": sku}],
        },
    }
    order = {
        "id": order_id,
        "orderInfo": {"id": order_id, "createTime": CREATE_TIME},
        "payInfo": {"actualFee": fee},
        "subOrders": [sub],
    }
    if seller is not None:
        order["seller"] = {"nick": seller}
    if buyer_encode is not None:
        order["buyer"] = {
            "nick": buyer_nick,
            "phone": buyer_phone,
            "encodeId": buyer_encode,
        }
    return order


def detail_order(
    order_id,
    *,
    item_id=ITEM,
    title="测试商品标题",
    sku="测试规格A",
    seller=SHOP,
    paid_time=PAY_TIME,
    buyer_encode=None,
    buyer_nick="隐私买家",
    buyer_address="秘密路1号",
):
    lines = [
        {"type": "namevalue", "value": {"name": "订单编号:", "value": order_id}},
        {"type": "namevalue", "value": {"name": "成交时间:", "value": CREATE_TIME}},
    ]
    if paid_time is not None:
        lines.append(
            {"type": "namevalue", "value": {"name": "付款时间:", "value": paid_time}}
        )
    sub = {
        "idStr": order_id,
        "quantity": "1",
        "priceInfo": "193.27<br>",
        "itemInfo": {
            "itemId": item_id,
            "title": title,
            "skuText": [{
                "type": "line",
                "content": [{
                    "type": "namevalue",
                    "value": {"name": "商品规格：", "value": sku},
                }],
            }],
        },
    }
    main = {
        "orderInfo": {"lines": [{"type": "line", "content": lines}]},
        "subOrders": [sub],
    }
    if seller is not None:
        main["seller"] = {"nick": seller, "id": 123}
    if buyer_encode is not None:
        main["buyer"] = {
            "nick": buyer_nick,
            "address": buyer_address,
            "encodeId": buyer_encode,
        }
    nodes = [{"date": CREATE_TIME, "text": "买家下单"}]
    if paid_time is not None:
        nodes.append({"date": paid_time, "text": "买家付款"})
    return {
        "mainOrder": main,
        "orderBar": {"nodes": nodes},
    }


def _respond(value, url):
    if isinstance(value, Exception):
        raise value
    if isinstance(value, FakeResponse):
        return value
    return FakeResponse(json_data=value, url=url)


class BatchSession:
    """Fake managed session: routes overview / precise list / detail requests."""

    def __init__(
        self,
        *,
        overview=None,
        precise=None,
        details=None,
        snap_response=None,
        detail_delay=0.0,
    ):
        self.overview = overview if overview is not None else list_payload()
        self.precise = dict(precise or {})
        self.details = dict(details or {})
        self.snap_response = snap_response
        self.detail_delay = detail_delay
        self.calls = []
        self.closed = False
        self.active_detail = 0
        self.max_active_detail = 0
        self.cookies = _CookieJar()

    def post(self, url, data=None, headers=None, timeout=None, allow_redirects=True):
        form = dict(data or {})
        self.calls.append(("POST", url, form, allow_redirects))
        union = str(form.get("unionSearch") or "")
        if not union:
            return _respond(self.overview, url)
        tab = str(form.get("tabCode") or "")
        value = self.precise.get((union, tab))
        if value is None:
            value = self.precise.get(union)
        if value is None:
            value = list_payload()
        return _respond(value, url)

    def get(self, url, params=None, headers=None, timeout=None, allow_redirects=True):
        self.calls.append(("GET", url, dict(params or {}), allow_redirects))
        if url.startswith(qo.ORDER_DETAIL_URL):
            query = parse_qs(urlsplit(url).query)
            order_id = (query.get("bizOrderId") or [""])[0]
            self.active_detail += 1
            self.max_active_detail = max(self.max_active_detail, self.active_detail)
            try:
                if self.detail_delay:
                    time.sleep(self.detail_delay)
                value = self.details.get(order_id, detail_order(order_id))
                return _respond(value, url)
            finally:
                self.active_detail -= 1
        if url.startswith(qo.TRADE_SNAP_URL):
            if self.snap_response is not None:
                return _respond(self.snap_response, url)
            return FakeResponse(
                status=302,
                headers={"Location": f"https://detail.tmall.com/item.htm?id={ITEM}"},
                url=url,
            )
        raise AssertionError(f"unexpected GET {url}")

    def close(self):
        self.closed = True

    def posts(self):
        return [call for call in self.calls if call[0] == "POST"]

    def detail_order_ids(self):
        result = []
        for call in self.calls:
            if call[0] == "GET" and call[1].startswith(qo.ORDER_DETAIL_URL):
                query = parse_qs(urlsplit(call[1]).query)
                result.append((query.get("bizOrderId") or [""])[0])
        return result

    def snapshot_trade_ids(self):
        result = []
        for call in self.calls:
            if call[0] == "GET" and call[1].startswith(qo.TRADE_SNAP_URL):
                result.append(str(call[2].get("tradeID") or ""))
        return result


class BatchLookupTestCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.db_path = Path(tmp.name) / "miao.sqlite3"
        self._env = patch.dict(os.environ, {}, clear=False)
        self._env.start()
        self.addCleanup(self._env.stop)
        for key in (
            "MIAO_QIANNIU_ORDER_EXPORT",
            "MIAO_QIANNIU_EXPORT_FILE",
            "MIAO_QIANNIU_EXPORT_DIR",
        ):
            os.environ.pop(key, None)
        for target in ("_load_cookies", "_lookup_live_via_subprocess"):
            patcher = patch.object(
                qo,
                target,
                side_effect=AssertionError("批量测试不应访问系统 Chrome 或启动子进程"),
            )
            patcher.start()
            self.addCleanup(patcher.stop)

    def _run_managed(
        self,
        sessions,
        order_ids,
        *,
        relogin=None,
        export=None,
    ):
        sessions = list(sessions)
        calls = {"open": 0, "relogin": []}

        def open_session(_db):
            calls["open"] += 1
            if not sessions:
                raise AssertionError("意外的额外受管会话创建")
            return sessions.pop(0)

        def attempt_relogin(db_path, shop):
            calls["relogin"].append((db_path, shop))
            if relogin is None:
                return {
                    "ok": False,
                    "attempted": False,
                    "skipped": True,
                    "reason": "disabled",
                }
            if callable(relogin):
                return relogin(db_path, shop)
            return relogin

        if export is None:
            export_kwargs = {"return_value": None}
        else:
            export_kwargs = {"side_effect": export}
        with patch.object(qo, "_is_managed_shop_mode", return_value=True), \
                patch.object(qo, "_open_session", side_effect=open_session), \
                patch.object(qo, "_attempt_managed_relogin", side_effect=attempt_relogin), \
                patch.object(qo, "_lookup_export", **export_kwargs) as export_mock:
            result, halted = qo.lookup_orders(self.db_path, SHOP, order_ids)
        return result, halted, calls, export_mock, sessions

    def _write_shop_config(self, *, auto_relogin=True):
        payload = {
            "enabled": True,
            "platform": browser._platform_name(),
            "bind_instance": "a1b2c3d4",
            "auto_relogin": bool(auto_relogin),
        }
        with db.write_connection(self.db_path) as conn:
            schema.ensure_miao_schema(conn)
            conn.execute(
                "INSERT INTO miao_settings(key, value_json, updated_at) VALUES(?, ?, ?) "
                "ON CONFLICT(key) DO UPDATE SET value_json=excluded.value_json, "
                "updated_at=excluded.updated_at",
                (
                    "managed_browser_config",
                    json.dumps(payload, ensure_ascii=False),
                    "2026-12-26T00:00:00+08:00",
                ),
            )

    # ------------------------------------------------------------------
    # 单会话、请求次数、只返回目标订单
    # ------------------------------------------------------------------

    def test_managed_batch_one_session_overview_contract_and_target_details(self):
        targets = [oid(1), oid(2), oid(3)]
        fillers = [list_order(oid(100 + index)) for index in range(12)]
        overview = list_payload(
            fillers[0],
            list_order(targets[2], buyer_encode="enc-3"),
            fillers[1],
            list_order(targets[0], buyer_encode="enc-1"),
            *fillers[2:],
            list_order(targets[1], item_id=ITEM_2, buyer_encode="enc-2"),
        )
        self.assertEqual(len(overview["mainOrders"]), 15)
        session = BatchSession(
            overview=overview,
            details={
                targets[0]: detail_order(targets[0], buyer_encode="enc-1"),
                targets[1]: detail_order(
                    targets[1], item_id=ITEM_2, buyer_encode="enc-2"
                ),
                targets[2]: detail_order(targets[2], buyer_encode="enc-3"),
            },
        )
        result, halted, calls, export_mock, remaining = self._run_managed(
            [session],
            targets,
            export=AssertionError("目标订单均由实时详情确认，不应回退旧导出"),
        )
        self.assertFalse(halted)
        self.assertEqual(calls["open"], 1)
        self.assertEqual(calls["relogin"], [])
        self.assertEqual(remaining, [])
        self.assertTrue(session.closed)
        self.assertFalse(export_mock.called)

        posts = session.posts()
        self.assertEqual(len(posts), 1)
        form = posts[0][2]
        self.assertEqual(form["unionSearch"], "")
        self.assertEqual(form["tabCode"], "latest3Months")
        self.assertEqual(form["action"], "itemlist/SoldQueryAction")
        self.assertEqual(form["pageSize"], "15")
        self.assertEqual(form["pageNum"], "1")
        self.assertIs(posts[0][3], False)

        self.assertEqual(session.detail_order_ids(), targets)
        self.assertEqual(list(result), targets)
        for index, order_id in enumerate(targets, start=1):
            value = result[order_id]
            self.assertIsInstance(value, dict)
            self.assertEqual(value["shop"], SHOP)
            self.assertEqual(value["order_id"], order_id)
            self.assertEqual(len(value["items"]), 1)
            self.assertRegex(value["buyer_tag"], r"^[0-9a-f]{64}$")
        self.assertEqual(result[targets[0]]["items"][0]["item_id"], ITEM)
        self.assertEqual(result[targets[1]]["items"][0]["item_id"], ITEM_2)
        # 概览页里的其他 12 个非目标订单不得出现在结果中。
        for filler in fillers:
            self.assertNotIn(filler["id"], result)
        self.assertFalse(
            any(
                call[0] == "GET" and call[1].startswith(qo.ORDER_DETAIL_URL)
                and parse_qs(urlsplit(call[1]).query)["bizOrderId"][0] not in targets
                for call in session.calls
            )
        )
        # 批量只读查询不创建/改写本地数据库。
        self.assertFalse(self.db_path.exists())

    # ------------------------------------------------------------------
    # 漏单：概览缺失走逐单精确补查，近三月与三月前都要覆盖
    # ------------------------------------------------------------------

    def test_managed_batch_missing_orders_precise_lookup_and_not_found(self):
        o1, o2, o3 = oid(1), oid(2), oid(3)
        overview = list_payload(
            list_order(o1, buyer_encode="enc-1"),
            *[list_order(oid(200 + index)) for index in range(14)],
        )
        precise = {
            (o2, "latest3Months"): list_payload(),
            (o2, "before3Months"): list_payload(
                list_order(o2, buyer_encode="enc-2")
            ),
            (o3, "latest3Months"): list_payload(),
            (o3, "before3Months"): list_payload(),
        }
        session = BatchSession(
            overview=overview,
            precise=precise,
            details={
                o1: detail_order(o1, buyer_encode="enc-1"),
                o2: detail_order(o2, buyer_encode="enc-2"),
            },
        )
        result, halted, calls, export_mock, _ = self._run_managed([session], [o1, o2, o3])
        self.assertFalse(halted)
        self.assertEqual(calls["open"], 1)
        # 只有实时确认不存在的订单按单笔兼容语义尝试本地导出。
        self.assertEqual(
            [call.args[2] for call in export_mock.call_args_list], [o3]
        )

        posts = session.posts()
        self.assertEqual(len(posts), 5)  # 1 概览 + o2 两次精确 + o3 两次精确
        precise_forms = [
            call[2] for call in posts if call[2]["unionSearch"]
        ]
        self.assertEqual(
            [(form["unionSearch"], form["tabCode"]) for form in precise_forms],
            [
                (o2, "latest3Months"),
                (o2, "before3Months"),
                (o3, "latest3Months"),
                (o3, "before3Months"),
            ],
        )
        for form in precise_forms:
            self.assertEqual(form["pageSize"], "15")
            self.assertEqual(form["pageNum"], "1")
        self.assertEqual(session.detail_order_ids(), [o1, o2])
        self.assertEqual(list(result), [o1, o2, o3])
        self.assertIsInstance(result[o1], dict)
        self.assertIsInstance(result[o2], dict)
        self.assertIsNone(result[o3])
        self.assertEqual(result[o2]["items"][0]["item_id"], ITEM)

    # ------------------------------------------------------------------
    # 乱序与去重：按输入顺序逐个返回
    # ------------------------------------------------------------------

    def test_managed_batch_dedupes_and_preserves_input_order(self):
        o1, o2, o3 = oid(1), oid(2), oid(3)
        overview = list_payload(
            list_order(o2),
            list_order(o3),
            list_order(o1),
        )
        session = BatchSession(
            overview=overview,
            details={
                o1: detail_order(o1),
                o2: detail_order(o2),
                o3: detail_order(o3),
            },
        )
        result, halted, _, _, _ = self._run_managed(
            [session],
            [o3, o1, o3, f" {o1} ", o2],
        )
        self.assertFalse(halted)
        self.assertEqual(list(result), [o3, o1, o2])
        self.assertEqual(session.detail_order_ids(), [o3, o1, o2])
        for order_id in (o3, o1, o2):
            self.assertEqual(result[order_id]["order_id"], order_id)
        self.assertEqual(len(session.posts()), 1)

    # ------------------------------------------------------------------
    # 详情并发限制为 1
    # ------------------------------------------------------------------

    def test_managed_batch_detail_concurrency_is_one(self):
        targets = [oid(1), oid(2), oid(3), oid(4)]
        overview = list_payload(*[list_order(order_id) for order_id in targets])
        session = BatchSession(
            overview=overview,
            details={order_id: detail_order(order_id) for order_id in targets},
            detail_delay=0.01,
        )
        result, halted, _, _, _ = self._run_managed([session], targets)
        self.assertFalse(halted)
        self.assertEqual(list(result), targets)
        self.assertEqual(session.max_active_detail, 1)
        self.assertEqual(session.detail_order_ids(), targets)

    # ------------------------------------------------------------------
    # 列表 extra.needAuth=true 且精确命中：必须独立查详情
    # ------------------------------------------------------------------

    def test_managed_batch_extra_need_auth_exact_match_requires_detail(self):
        o1, o2 = oid(1), oid(2)
        secret_url = "https://secret.example/token=abc"
        overview = {
            "error": "",
            "extra": {"needAuth": True, "durexURI": secret_url},
            "mainOrders": [
                list_order(o1, buyer_encode="enc-1"),
                list_order(oid(300)),
            ],
        }
        # 缺单精确补查同样带 extra.needAuth，但精确命中后仍必须独立查详情。
        precise = {
            (o2, "latest3Months"): {
                "error": "",
                "extra": {"needAuth": True, "durexURI": secret_url},
                "mainOrders": [list_order(o2, buyer_encode="enc-2")],
            },
        }
        session = BatchSession(
            overview=overview,
            precise=precise,
            details={
                o1: detail_order(o1, buyer_encode="enc-1"),
                o2: detail_order(o2, buyer_encode="enc-2"),
            },
        )
        result, halted, calls, export_mock, _ = self._run_managed(
            [session],
            [o1, o2],
            export=AssertionError("详情已独立确认时不应回退旧导出"),
        )
        self.assertFalse(halted)
        self.assertEqual(calls["relogin"], [])
        self.assertFalse(export_mock.called)
        self.assertEqual(session.detail_order_ids(), [o1, o2])
        self.assertEqual(
            [call[2]["unionSearch"] for call in session.posts()],
            ["", o2],
        )
        self.assertIsInstance(result[o1], dict)
        self.assertIsInstance(result[o2], dict)
        self.assertRegex(result[o1]["buyer_tag"], r"^[0-9a-f]{64}$")
        encoded = json.dumps(result, ensure_ascii=False)
        self.assertNotIn("secret.example", encoded)
        self.assertNotIn("token=abc", encoded)

    def test_managed_batch_overview_empty_with_extra_need_auth_still_halts(self):
        overview = {
            "error": "",
            "extra": {
                "needAuth": True,
                "durexURI": "https://secret.example/token=abc",
            },
            "mainOrders": [],
        }
        session = BatchSession(overview=overview)
        result, halted, calls, export_mock, _ = self._run_managed(
            [session],
            [oid(1), oid(2)],
            export=AssertionError("授权不足不应回退旧导出"),
        )
        self.assertTrue(halted)
        self.assertEqual(calls["relogin"], [(self.db_path, SHOP)])
        self.assertFalse(export_mock.called)
        self.assertEqual(session.detail_order_ids(), [])
        self.assertEqual(len(session.posts()), 1)  # 不再逐单精确补查
        self.assertEqual(list(result), [oid(1), oid(2)])
        for value in result.values():
            self.assertIsInstance(value, qo.LookupUnavailable)
            message = str(value)
            self.assertIn("千牛订单查询需要重新授权", message)
            self.assertIn("打开店铺登录窗", message)
            self.assertNotIn("secret.example", message)
            self.assertNotIn("token=abc", message)

    def test_managed_batch_overview_extra_need_auth_non_targets_precise_lookup(self):
        """实机回归：首屏 15 条无关单且仅 extra.needAuth，目标不在首屏。"""
        targets = [oid(1), oid(2), oid(3)]
        fillers = [
            list_order(oid(500 + index), buyer_encode=f"filler-{index}")
            for index in range(15)
        ]
        overview = {
            "error": "",
            "extra": {
                "needAuth": True,
                "durexURI": "https://secret.example/token=abc",
            },
            "mainOrders": fillers,
        }
        precise = {
            # 精确查命中时 extra.needAuth 仍可延后，但必须独立查详情校验。
            (targets[0], "latest3Months"): {
                "error": "",
                "extra": {"needAuth": True},
                "mainOrders": [list_order(targets[0], buyer_encode="enc-1")],
            },
            (targets[1], "latest3Months"): list_payload(),
            (targets[1], "before3Months"): {
                "error": "",
                "extra": {"needAuth": True},
                "mainOrders": [list_order(targets[1], buyer_encode="enc-2")],
            },
            (targets[2], "latest3Months"): list_payload(),
            (targets[2], "before3Months"): list_payload(
                list_order(targets[2], buyer_encode="enc-3")
            ),
        }
        session = BatchSession(
            overview=overview,
            precise=precise,
            details={
                targets[0]: detail_order(targets[0], buyer_encode="enc-1"),
                targets[1]: detail_order(targets[1], buyer_encode="enc-2"),
                targets[2]: detail_order(targets[2], buyer_encode="enc-3"),
            },
        )
        result, halted, calls, export_mock, _ = self._run_managed(
            [session],
            targets,
            export=AssertionError("精确查与详情已命中，不应回退旧导出"),
        )
        self.assertFalse(halted)
        self.assertEqual(calls["open"], 1)
        self.assertEqual(calls["relogin"], [])
        self.assertFalse(export_mock.called)
        self.assertTrue(session.closed)

        self.assertEqual(
            [(call[2]["unionSearch"], call[2]["tabCode"]) for call in session.posts()],
            [
                ("", "latest3Months"),
                (targets[0], "latest3Months"),
                (targets[1], "latest3Months"),
                (targets[1], "before3Months"),
                (targets[2], "latest3Months"),
                (targets[2], "before3Months"),
            ],
        )
        # 只为三笔目标取详情，绝不从首屏 15 条无关订单生成明细。
        self.assertEqual(session.detail_order_ids(), targets)
        self.assertEqual(list(result), targets)
        for order_id in targets:
            self.assertIsInstance(result[order_id], dict)
            self.assertEqual(result[order_id]["order_id"], order_id)
            self.assertEqual(len(result[order_id]["items"]), 1)
            self.assertRegex(result[order_id]["buyer_tag"], r"^[0-9a-f]{64}$")
        encoded = json.dumps(result, ensure_ascii=False)
        for filler in fillers:
            self.assertNotIn(filler["id"], encoded)
        self.assertNotIn("secret.example", encoded)
        self.assertNotIn("token=abc", encoded)

    def test_managed_batch_overview_explicit_rejection_or_risk_still_halts(self):
        fillers = [list_order(oid(600 + index)) for index in range(15)]
        cases = {
            "success_false": {
                "error": "",
                "success": False,
                "extra": {"needAuth": True},
                "mainOrders": fillers,
            },
            "root_need_auth": {
                "error": "",
                "needAuth": True,
                "extra": {"needAuth": True},
                "mainOrders": fillers,
            },
            "error_login": {
                "error": "请重新登录",
                "extra": {"needAuth": True},
                "mainOrders": fillers,
            },
        }
        for name, overview in cases.items():
            with self.subTest(case=name):
                session = BatchSession(overview=overview)
                result, halted, _, export_mock, _ = self._run_managed(
                    [session],
                    [oid(1), oid(2)],
                    export=AssertionError("明确拒绝不应回退旧导出"),
                )
                self.assertTrue(halted)
                self.assertFalse(export_mock.called)
                self.assertEqual(session.detail_order_ids(), [])
                self.assertEqual(len(session.posts()), 1)
                for value in result.values():
                    self.assertIsInstance(value, qo.LookupUnavailable)

        risk_overview = FakeResponse(
            status=200,
            json_data={
                "error": "",
                "extra": {"needAuth": True},
                "mainOrders": fillers,
            },
            url="https://trade.taobao.com/punish?token=secret-risk",
        )
        session = BatchSession(overview=risk_overview)
        result, halted, _, export_mock, _ = self._run_managed(
            [session],
            [oid(1), oid(2)],
            export=AssertionError("风控验证不应回退旧导出"),
        )
        self.assertTrue(halted)
        self.assertFalse(export_mock.called)
        self.assertEqual(session.detail_order_ids(), [])
        self.assertEqual(len(session.posts()), 1)
        for value in result.values():
            self.assertIsInstance(value, qo.LookupUnavailable)
            message = str(value)
            self.assertIn("验证", message)
            self.assertNotIn("secret-risk", message)

    def test_managed_batch_precise_extra_need_auth_without_match_still_halts(self):
        o1, o2 = oid(1), oid(2)
        session = BatchSession(
            overview=list_payload(),
            precise={
                (o1, "latest3Months"): {
                    "error": "",
                    "extra": {"needAuth": True},
                    "mainOrders": [list_order(oid(700))],
                },
            },
        )
        result, halted, _, export_mock, _ = self._run_managed(
            [session],
            [o1, o2],
            export=AssertionError("精确查授权不足不应回退旧导出"),
        )
        self.assertTrue(halted)
        self.assertFalse(export_mock.called)
        self.assertEqual(session.detail_order_ids(), [])
        self.assertEqual(
            [(call[2]["unionSearch"], call[2]["tabCode"]) for call in session.posts()],
            [("", "latest3Months"), (o1, "latest3Months")],
        )
        for order_id in (o1, o2):
            self.assertIsInstance(result[order_id], qo.LookupUnavailable)
            self.assertIn("重新授权", str(result[order_id]))

    def test_managed_batch_extra_need_auth_detail_rejects_reauth_and_halts(self):
        o1, o2 = oid(1), oid(2)
        overview = {
            "error": "",
            "extra": {"needAuth": True},
            "mainOrders": [list_order(o1)],
        }
        session = BatchSession(
            overview=overview,
            details={o1: {"extra": {"needAuth": True}}},
        )
        result, halted, calls, export_mock, _ = self._run_managed(
            [session],
            [o1, o2],
            export=AssertionError("详情拒绝授权不应回退旧导出"),
        )
        self.assertTrue(halted)
        self.assertEqual(calls["relogin"], [(self.db_path, SHOP)])
        self.assertFalse(export_mock.called)
        self.assertEqual(session.detail_order_ids(), [o1])
        self.assertEqual(
            [call[2]["unionSearch"] for call in session.posts()], [""]
        )
        for order_id in (o1, o2):
            self.assertIsInstance(result[order_id], qo.LookupUnavailable)
            self.assertIn("千牛订单查询需要重新授权", str(result[order_id]))

    # ------------------------------------------------------------------
    # 部分失败：单笔详情失败不阻断其他订单，也不回退导出
    # ------------------------------------------------------------------

    def test_managed_batch_partial_detail_failures_do_not_halt_others(self):
        o1, o2, o3, o4 = oid(1), oid(2), oid(3), oid(4)
        overview = list_payload(*[list_order(order_id) for order_id in (o1, o2, o3, o4)])
        missing_seller = detail_order(o2)
        missing_seller["mainOrder"].pop("seller")
        session = BatchSession(
            overview=overview,
            details={
                o1: detail_order(o1),
                o2: missing_seller,
                o3: {"extra": {}},
                o4: detail_order(o4),
            },
        )
        result, halted, calls, export_mock, _ = self._run_managed(
            [session],
            [o1, o2, o3, o4],
            export=AssertionError("详情阶段失败不应回退旧导出"),
        )
        self.assertFalse(halted)
        self.assertEqual(calls["relogin"], [])
        self.assertFalse(export_mock.called)
        self.assertEqual(session.detail_order_ids(), [o1, o2, o3, o4])
        self.assertIsInstance(result[o1], dict)
        self.assertIsInstance(result[o4], dict)
        self.assertIsInstance(result[o2], qo.LookupUnavailable)
        self.assertIn("缺少店铺信息", str(result[o2]))
        self.assertIsInstance(result[o3], qo.LookupUnavailable)
        self.assertIn("详情返回异常", str(result[o3]))

    def test_managed_batch_detail_http_500_is_isolated_per_order(self):
        o1, o2, o3 = oid(1), oid(2), oid(3)
        overview = list_payload(*[list_order(order_id) for order_id in (o1, o2, o3)])
        session = BatchSession(
            overview=overview,
            details={
                o1: FakeResponse(status=500, json_data={"error": "boom"}),
                o2: detail_order(o2),
                o3: detail_order(o3),
            },
        )
        result, halted, calls, export_mock, _ = self._run_managed(
            [session],
            [o1, o2, o3],
            export=AssertionError("详情普通 HTTP 失败不应回退旧导出"),
        )
        self.assertFalse(halted)
        self.assertEqual(calls["relogin"], [])
        self.assertFalse(export_mock.called)
        self.assertEqual(session.detail_order_ids(), [o1, o2, o3])
        self.assertIsInstance(result[o1], qo.LookupUnavailable)
        self.assertIn("HTTP 500", str(result[o1]))
        self.assertIsInstance(result[o2], dict)
        self.assertIsInstance(result[o3], dict)

    def test_managed_batch_detail_http_500_with_need_auth_still_halts(self):
        o1, o2 = oid(1), oid(2)
        overview = list_payload(list_order(o1), list_order(o2))
        session = BatchSession(
            overview=overview,
            details={
                o1: FakeResponse(
                    status=500,
                    json_data={"error": "boom", "extra": {"needAuth": True}},
                ),
            },
        )
        result, halted, calls, export_mock, _ = self._run_managed(
            [session],
            [o1, o2],
            export=AssertionError("授权失败不应回退旧导出"),
        )
        self.assertTrue(halted)
        self.assertEqual(calls["relogin"], [])
        self.assertFalse(export_mock.called)
        self.assertEqual(session.detail_order_ids(), [o1])
        for order_id in (o1, o2):
            self.assertIsInstance(result[order_id], qo.LookupUnavailable)
            self.assertIn("重新授权", str(result[order_id]))

    def test_managed_batch_precise_list_http_500_is_isolated_per_order(self):
        o1, o2 = oid(1), oid(2)
        session = BatchSession(
            overview=list_payload(),
            precise={
                (o1, "latest3Months"): FakeResponse(
                    status=500, json_data={"error": "boom"}
                ),
                (o2, "latest3Months"): list_payload(list_order(o2)),
            },
            details={o2: detail_order(o2)},
        )
        result, halted, calls, export_mock, _ = self._run_managed(
            [session],
            [o1, o2],
            export=AssertionError("精确查普通 HTTP 失败不应回退旧导出"),
        )
        self.assertFalse(halted)
        self.assertEqual(calls["relogin"], [])
        self.assertFalse(export_mock.called)
        self.assertEqual(session.detail_order_ids(), [o2])
        self.assertIsInstance(result[o1], qo.LookupUnavailable)
        self.assertIn("HTTP 500", str(result[o1]))
        self.assertIsInstance(result[o2], dict)

    def test_managed_batch_snapshot_auth_risk_halts_without_relogin_or_export(self):
        o1, o2, o3 = oid(1), oid(2), oid(3)
        cases = (
            (
                "403_slider",
                FakeResponse(
                    status=403,
                    text="<html>rgv587_flag 滑块 验证码</html>",
                    url=qo.TRADE_SNAP_URL,
                ),
                "验证",
            ),
            (
                "403_plain",
                FakeResponse(status=403, text="forbidden", url=qo.TRADE_SNAP_URL),
                "拒绝访问",
            ),
            (
                "302_login",
                FakeResponse(
                    status=302,
                    headers={
                        "Location": "https://login.taobao.com/member/login.jhtml?token=secret"
                    },
                    url=qo.TRADE_SNAP_URL,
                ),
                "登录已失效",
            ),
            (
                "200_punish_url",
                FakeResponse(
                    status=200,
                    text="<html>请稍后重试</html>",
                    url="https://trade.taobao.com/punish?token=secret",
                ),
                "验证",
            ),
        )
        for name, snap_response, expected in cases:
            with self.subTest(case=name):
                overview = list_payload(
                    *[list_order(order_id, item_id=None) for order_id in (o1, o2, o3)]
                )
                session = BatchSession(
                    overview=overview,
                    details={
                        order_id: detail_order(order_id, item_id=None)
                        for order_id in (o1, o2, o3)
                    },
                    snap_response=snap_response,
                )
                result, halted, calls, export_mock, _ = self._run_managed(
                    [session],
                    [o1, o2, o3],
                    export=AssertionError("快照授权/风控不应回退旧导出"),
                )
                self.assertTrue(halted)
                self.assertEqual(calls["relogin"], [])
                self.assertFalse(export_mock.called)
                # 第一笔快照授权/风控即全局停止，不继续后续订单。
                self.assertEqual(session.detail_order_ids(), [o1])
                self.assertEqual(session.snapshot_trade_ids(), [o1])
                for order_id in (o1, o2, o3):
                    self.assertIsInstance(result[order_id], qo.LookupUnavailable)
                    message = str(result[order_id])
                    self.assertIn(expected, message)
                    self.assertIn("打开店铺登录窗", message)
                    self.assertNotIn("secret", message)
                self.assertIs(result[o1], result[o2])
                self.assertIs(result[o2], result[o3])

    def test_managed_single_lookup_snapshot_403_keeps_legacy_preview_semantics(self):
        o1 = oid(1)
        session = BatchSession(
            precise={
                (o1, "latest3Months"): list_payload(list_order(o1, item_id=None)),
            },
            details={o1: detail_order(o1, item_id=None)},
            snap_response=FakeResponse(
                status=403,
                text="<html>rgv587_flag 滑块 验证码</html>",
                url=qo.TRADE_SNAP_URL,
            ),
        )
        with patch.object(qo, "_is_managed_shop_mode", return_value=True), \
                patch.object(qo, "_open_session", return_value=session):
            result = qo.lookup_order(self.db_path, SHOP, o1)
        self.assertEqual(result["order_id"], o1)
        self.assertIsNone(result["items"][0]["item_id"])
        self.assertEqual(session.snapshot_trade_ids(), [o1])

    def test_managed_batch_snapshot_403_preserves_previous_results_and_stops_rest(self):
        o1, o2, o3 = oid(1), oid(2), oid(3)
        overview = list_payload(
            list_order(o1),
            list_order(o2, item_id=None),
            list_order(o3, item_id=None),
        )
        session = BatchSession(
            overview=overview,
            details={
                o1: detail_order(o1),
                o2: detail_order(o2, item_id=None),
                o3: detail_order(o3, item_id=None),
            },
            snap_response=FakeResponse(
                status=403,
                text="<html>滑块 验证码</html>",
                url=qo.TRADE_SNAP_URL,
            ),
        )
        result, halted, calls, export_mock, _ = self._run_managed(
            [session],
            [o1, o2, o3],
            export=AssertionError("快照风控不应回退旧导出"),
        )
        self.assertTrue(halted)
        self.assertEqual(calls["relogin"], [])
        self.assertFalse(export_mock.called)
        self.assertEqual(session.detail_order_ids(), [o1, o2])
        self.assertEqual(session.snapshot_trade_ids(), [o2])
        self.assertIsInstance(result[o1], dict)
        self.assertIsInstance(result[o2], qo.LookupUnavailable)
        self.assertIs(result[o2], result[o3])
        self.assertIn("验证", str(result[o2]))

    # ------------------------------------------------------------------
    # 风控/授权失败：halted=true，停止后续订单，不补登，不回退旧导出
    # ------------------------------------------------------------------

    def test_managed_batch_access_denied_halts_and_stops_remaining(self):
        o1, o2, o3 = oid(1), oid(2), oid(3)
        overview = list_payload(*[list_order(order_id) for order_id in (o1, o2, o3)])
        session = BatchSession(
            overview=overview,
            details={
                o1: detail_order(o1),
                o2: FakeResponse(
                    status=403,
                    json_data={"extra": {"needAuth": True}, "mainOrders": []},
                ),
            },
        )
        result, halted, calls, export_mock, _ = self._run_managed(
            [session],
            [o1, o2, o3],
            export=AssertionError("拒绝访问不应回退旧导出"),
        )
        self.assertTrue(halted)
        self.assertEqual(calls["relogin"], [])
        self.assertFalse(export_mock.called)
        self.assertEqual(session.detail_order_ids(), [o1, o2])
        self.assertIsInstance(result[o1], dict)
        for order_id in (o2, o3):
            self.assertIsInstance(result[order_id], qo.LookupUnavailable)
            message = str(result[order_id])
            self.assertIn("拒绝访问", message)
            self.assertIn("打开店铺登录窗", message)
        self.assertIs(result[o2], result[o3])

    def test_managed_batch_risk_verification_halts_without_leaking_or_relogin(self):
        o1, o2 = oid(1), oid(2)
        overview = list_payload(list_order(o1), list_order(o2))
        risk_detail = FakeResponse(
            status=200,
            json_data={
                "extra": {"needAuth": True},
                "mainOrder": detail_order(o1)["mainOrder"],
            },
            url="https://trade.taobao.com/punish?token=secret-token",
        )
        session = BatchSession(overview=overview, details={o1: risk_detail})
        result, halted, calls, export_mock, _ = self._run_managed(
            [session],
            [o1, o2],
            export=AssertionError("风控验证不应回退旧导出"),
        )
        self.assertTrue(halted)
        self.assertEqual(calls["relogin"], [])
        self.assertFalse(export_mock.called)
        self.assertEqual(session.detail_order_ids(), [o1])
        self.assertIsInstance(result[o1], qo.LookupUnavailable)
        message = str(result[o1])
        self.assertIn("验证", message)
        self.assertIn("打开店铺登录窗", message)
        self.assertNotIn("secret-token", message)
        self.assertIs(result[o2], result[o1])

    def test_managed_batch_shop_identity_mismatch_halts_remaining(self):
        o1, o2 = oid(1), oid(2)
        overview = list_payload(list_order(o1), list_order(o2))
        session = BatchSession(
            overview=overview,
            details={
                o1: detail_order(o1, seller=OTHER_SHOP),
                o2: detail_order(o2),
            },
        )
        result, halted, calls, export_mock, _ = self._run_managed(
            [session],
            [o1, o2],
            export=AssertionError("店铺身份冲突不应回退旧导出"),
        )
        self.assertTrue(halted)
        self.assertEqual(calls["relogin"], [])
        self.assertFalse(export_mock.called)
        self.assertEqual(session.detail_order_ids(), [o1])
        self.assertIsInstance(result[o1], qo.OrderIdentityError)
        self.assertIn("当前千牛登录店铺", str(result[o1]))
        self.assertIs(result[o2], result[o1])

    def test_managed_batch_config_error_fails_closed_without_export(self):
        o1, o2 = oid(1), oid(2)
        with patch.object(
            qo,
            "_is_managed_shop_mode",
            side_effect=qo._ManagedSessionUnavailable(qo._MANAGED_NEED_AUTH_ERROR),
        ), patch.object(
            qo,
            "_open_session",
            side_effect=AssertionError("配置错误不应创建会话"),
        ), patch.object(
            qo,
            "_lookup_export",
            side_effect=AssertionError("配置错误不应回退旧导出"),
        ):
            result, halted = qo.lookup_orders(self.db_path, SHOP, [o1, o2])
        self.assertTrue(halted)
        self.assertEqual(list(result), [o1, o2])
        for order_id in (o1, o2):
            self.assertIsInstance(result[order_id], qo.LookupUnavailable)
            self.assertIn("打开店铺登录窗", str(result[order_id]))

    def test_managed_batch_never_uses_subprocess_or_export_when_session_missing(self):
        o1, o2 = oid(1), oid(2)
        with patch.object(qo, "_is_managed_shop_mode", return_value=True), \
                patch.object(qo, "_open_session", side_effect=qo._NeedSubprocess()), \
                patch.object(
                    qo,
                    "_lookup_live_via_subprocess",
                    side_effect=AssertionError("受管模式不应启动子进程"),
                ), \
                patch.object(
                    qo,
                    "_lookup_export",
                    side_effect=AssertionError("受管会话不可用不应回退旧导出"),
                ):
            result, halted = qo.lookup_orders(self.db_path, SHOP, [o1, o2])
        self.assertTrue(halted)
        self.assertEqual(list(result), [o1, o2])
        for order_id in (o1, o2):
            self.assertIsInstance(result[order_id], qo.LookupUnavailable)
            self.assertIn("打开店铺登录窗", str(result[order_id]))
            self.assertNotIn("Chrome", str(result[order_id]))

    def test_managed_batch_overview_generic_error_falls_back_to_precise_lookup(self):
        o1 = oid(1)
        session = BatchSession(
            overview=FakeResponse(status=200, text=""),
            precise={o1: list_payload(list_order(o1, buyer_encode="enc-1"))},
            details={o1: detail_order(o1, buyer_encode="enc-1")},
        )
        result, halted, calls, export_mock, _ = self._run_managed(
            [session],
            [o1],
            export=AssertionError("精确补查已命中，不应回退旧导出"),
        )
        self.assertFalse(halted)
        self.assertFalse(export_mock.called)
        self.assertEqual(calls["open"], 1)
        self.assertEqual(
            [(call[2]["unionSearch"], call[2]["tabCode"]) for call in session.posts()],
            [("", "latest3Months"), (o1, "latest3Months")],
        )
        self.assertEqual(session.detail_order_ids(), [o1])
        self.assertIsInstance(result[o1], dict)
        self.assertEqual(result[o1]["order_id"], o1)

    # ------------------------------------------------------------------
    # 明确掉登：按现有门控至多恢复一次并重建会话
    # ------------------------------------------------------------------

    def _clear_logout_response(self):
        return FakeResponse(
            status=200,
            text="",
            url="https://login.taobao.com/member/login.jhtml?token=secret-login",
        )

    def test_managed_batch_clear_logout_recovers_once_and_rebuilds_session(self):
        o1, o2 = oid(1), oid(2)
        overview = list_payload(
            list_order(o1, buyer_encode="enc-1"),
            list_order(o2, buyer_encode="enc-2"),
        )
        first = BatchSession(
            overview=overview,
            details={o1: self._clear_logout_response()},
        )
        second = BatchSession(
            overview=list_payload(),
            details={
                o1: detail_order(o1, buyer_encode="enc-1"),
                o2: detail_order(o2, buyer_encode="enc-2"),
            },
        )
        result, halted, calls, export_mock, remaining = self._run_managed(
            [first, second],
            [o1, o2],
            relogin={"ok": True, "attempted": True, "reason": "recovered"},
            export=AssertionError("掉登恢复后不应回退旧导出"),
        )
        self.assertFalse(halted)
        self.assertEqual(calls["open"], 2)
        self.assertEqual(calls["relogin"], [(self.db_path, SHOP)])
        self.assertEqual(remaining, [])
        self.assertFalse(export_mock.called)
        self.assertTrue(first.closed)
        self.assertTrue(second.closed)
        # 概览只拉一次；重建会话后重试当前订单详情，并继续后续订单。
        self.assertEqual(len(first.posts()), 1)
        self.assertEqual(second.posts(), [])
        self.assertEqual(first.detail_order_ids(), [o1])
        self.assertEqual(second.detail_order_ids(), [o1, o2])
        self.assertIsInstance(result[o1], dict)
        self.assertIsInstance(result[o2], dict)
        self.assertNotIn(
            "secret-login", json.dumps(result, ensure_ascii=False)
        )

    def test_managed_batch_second_logout_after_recovery_halts_at_most_once(self):
        o1, o2, o3 = oid(1), oid(2), oid(3)
        overview = list_payload(*[list_order(order_id) for order_id in (o1, o2, o3)])
        first = BatchSession(
            overview=overview,
            details={o1: self._clear_logout_response()},
        )
        second = BatchSession(
            overview=list_payload(),
            details={
                o1: detail_order(o1),
                o2: self._clear_logout_response(),
            },
        )
        result, halted, calls, export_mock, _ = self._run_managed(
            [first, second],
            [o1, o2, o3],
            relogin={"ok": True, "attempted": True, "reason": "recovered"},
            export=AssertionError("掉登失败不应回退旧导出"),
        )
        self.assertTrue(halted)
        self.assertEqual(calls["open"], 2)
        self.assertEqual(calls["relogin"], [(self.db_path, SHOP)])
        self.assertFalse(export_mock.called)
        self.assertEqual(second.detail_order_ids(), [o1, o2])
        self.assertIsInstance(result[o1], dict)
        for order_id in (o2, o3):
            self.assertIsInstance(result[order_id], qo.LookupUnavailable)
            self.assertIn("自动补登后仍未恢复千牛登录", str(result[order_id]))
        self.assertIs(result[o2], result[o3])

    def test_managed_batch_relogin_failure_halts_with_safe_message(self):
        o1, o2 = oid(1), oid(2)
        overview = list_payload(list_order(o1), list_order(o2))
        session = BatchSession(
            overview=overview,
            details={o1: self._clear_logout_response()},
        )
        result, halted, calls, export_mock, _ = self._run_managed(
            [session],
            [o1, o2],
            relogin={"ok": False, "attempted": True, "reason": "challenge"},
            export=AssertionError("自动补登失败不应回退旧导出"),
        )
        self.assertTrue(halted)
        self.assertEqual(calls["open"], 1)
        self.assertEqual(calls["relogin"], [(self.db_path, SHOP)])
        self.assertFalse(export_mock.called)
        self.assertEqual(session.detail_order_ids(), [o1])
        for order_id in (o1, o2):
            self.assertIsInstance(result[order_id], qo.LookupUnavailable)
            message = str(result[order_id])
            self.assertIn("滑块", message)
            self.assertIn("打开店铺登录窗", message)
            self.assertNotIn("secret-login", message)

    # ------------------------------------------------------------------
    # 隐私：不返回买家原始标识、昵称、地址、电话或 token
    # ------------------------------------------------------------------

    def test_managed_batch_privacy_hides_buyer_identity_and_tokens(self):
        o1, o2 = oid(1), oid(2)
        secret_url = "https://secret.example/token=abc"
        overview = list_payload(
            list_order(
                o1,
                buyer_encode="buyer-secret-1",
                buyer_nick="隐私买家甲",
                buyer_phone="13800000001",
            ),
            list_order(
                o2,
                buyer_encode="buyer-secret-2",
                buyer_nick="隐私买家乙",
                buyer_phone="13800000002",
            ),
            list_order(oid(300), buyer_encode="other-buyer", buyer_phone="13900000000"),
        )
        overview["extra"] = {"durexURI": secret_url}
        detail1 = detail_order(
            o1,
            buyer_encode="buyer-secret-1",
            buyer_nick="隐私买家甲",
            buyer_address="秘密路1号",
        )
        detail1["extra"] = {"durexURI": secret_url}
        detail2 = detail_order(
            o2,
            buyer_encode="buyer-secret-2",
            buyer_nick="隐私买家乙",
            buyer_address="秘密路2号",
        )
        session = BatchSession(overview=overview, details={o1: detail1, o2: detail2})
        result, halted, _, _, _ = self._run_managed([session], [o1, o2])
        self.assertFalse(halted)
        encoded = json.dumps(result, ensure_ascii=False)
        for secret in (
            "隐私买家",
            "13800000001",
            "13800000002",
            "13900000000",
            "秘密路1号",
            "秘密路2号",
            "buyer-secret-1",
            "buyer-secret-2",
            "other-buyer",
            "secret.example",
            "token=abc",
        ):
            self.assertNotIn(secret, encoded)
        self.assertRegex(result[o1]["buyer_tag"], r"^[0-9a-f]{64}$")
        self.assertRegex(result[o2]["buyer_tag"], r"^[0-9a-f]{64}$")
        self.assertNotEqual(result[o1]["buyer_tag"], result[o2]["buyer_tag"])

    # ------------------------------------------------------------------
    # 与单笔结果一致：buyer_tag、同商品金额与数量逻辑
    # ------------------------------------------------------------------

    def _same_item_payloads(self, order_id):
        sub_ids = [f"{order_id}02", f"{order_id}03"]
        order = list_order(order_id, fee="328.54", buyer_encode="same-buyer")
        order["subOrders"] = []
        detail = detail_order(order_id, buyer_encode="same-buyer")
        detail["mainOrder"]["subOrders"] = []
        for sub_id in sub_ids:
            order_sub = list_order(
                order_id, fee="328.54", buyer_encode="same-buyer"
            )["subOrders"][0]
            order_sub["idStr"] = sub_id
            order_sub["itemInfo"]["itemId"] = ITEM
            order_sub["itemInfo"]["title"] = "同款商品"
            order_sub["itemInfo"]["skuText"] = [{
                "visible": "SOLID", "name": "商品规格", "value": "白色",
            }]
            detail_sub = detail_order(
                order_id, buyer_encode="same-buyer"
            )["mainOrder"]["subOrders"][0]
            detail_sub["idStr"] = sub_id
            detail_sub["itemInfo"]["itemId"] = ITEM
            detail_sub["itemInfo"]["title"] = "同款商品"
            detail_sub["itemInfo"]["skuText"] = [{
                "type": "line",
                "content": [{
                    "type": "namevalue",
                    "value": {"name": "商品规格：", "value": "白色"},
                }],
            }]
            order["subOrders"].append(order_sub)
            detail["mainOrder"]["subOrders"].append(detail_sub)
        return order, detail

    def test_managed_batch_result_matches_single_lookup_including_same_item_amount(self):
        order_id = oid(1)
        order, detail = self._same_item_payloads(order_id)
        batch_session = BatchSession(
            overview=list_payload(order),
            details={order_id: detail},
        )
        batch_result, halted, _, _, _ = self._run_managed(
            [batch_session], [order_id]
        )
        self.assertFalse(halted)

        single_session = BatchSession(
            overview=list_payload(order),
            precise={order_id: list_payload(order)},
            details={order_id: detail},
        )
        with patch.object(qo, "_is_managed_shop_mode", return_value=True), \
                patch.object(qo, "_open_session", return_value=single_session):
            single_result = qo.lookup_order(self.db_path, SHOP, order_id)
        self.assertEqual(batch_result[order_id], single_result)
        items = batch_result[order_id]["items"]
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["item_id"], ITEM)
        self.assertEqual(items[0]["amount"], 328.54)
        self.assertEqual(items[0]["units"], 2)
        self.assertRegex(batch_result[order_id]["buyer_tag"], r"^[0-9a-f]{64}$")

    # ------------------------------------------------------------------
    # 输入校验与无效订单号
    # ------------------------------------------------------------------

    def test_lookup_orders_validates_batch_shape(self):
        with self.assertRaises(ValueError):
            qo.lookup_orders(self.db_path, SHOP, "not-a-list")
        with self.assertRaises(ValueError):
            qo.lookup_orders(self.db_path, SHOP, [])
        with self.assertRaises(ValueError):
            qo.lookup_orders(self.db_path, SHOP, [oid(index) for index in range(31)])
        with self.assertRaises(ValueError):
            qo.lookup_orders(self.db_path, SHOP, [oid(1), 123])
        with self.assertRaises(ValueError):
            qo.lookup_orders(self.db_path, SHOP, [oid(1), "   "])
        with self.assertRaises(ValueError):
            qo.lookup_orders(self.db_path, "", [oid(1)])
        with self.assertRaises(ValueError):
            qo.lookup_orders(self.db_path, SHOP, "123")

    def test_lookup_orders_invalid_id_is_per_order_error_without_halt(self):
        o1 = oid(1)
        session = BatchSession(
            overview=list_payload(list_order(o1)),
            details={o1: detail_order(o1)},
        )
        result, halted, calls, _, _ = self._run_managed(
            [session],
            [o1, "bad id!", o1],
        )
        self.assertFalse(halted)
        self.assertEqual(calls["open"], 1)
        self.assertEqual(list(result), [o1, "bad id!"])
        self.assertIsInstance(result[o1], dict)
        self.assertIsInstance(result["bad id!"], ValueError)

    def test_lookup_orders_all_invalid_never_opens_session(self):
        with patch.object(
            qo,
            "_open_session",
            side_effect=AssertionError("全部无效订单号不应创建会话"),
        ), patch.object(
            qo,
            "_is_managed_shop_mode",
            side_effect=AssertionError("全部无效订单号不应读取受管配置"),
        ):
            result, halted = qo.lookup_orders(self.db_path, SHOP, ["bad id!"])
        self.assertFalse(halted)
        self.assertEqual(list(result), ["bad id!"])
        self.assertIsInstance(result["bad id!"], ValueError)

    def test_lookup_orders_dedupes_thirty_duplicates_into_one_lookup(self):
        o1 = oid(1)
        session = BatchSession(
            overview=list_payload(list_order(o1)),
            details={o1: detail_order(o1)},
        )
        result, halted, _, _, _ = self._run_managed(
            [session], [o1] * 30
        )
        self.assertFalse(halted)
        self.assertEqual(list(result), [o1])
        self.assertEqual(session.detail_order_ids(), [o1])

    # ------------------------------------------------------------------
    # 非受管兼容：单笔语义保留，授权阻断 halted，普通失败回退导出
    # ------------------------------------------------------------------

    def test_unmanaged_batch_keeps_single_lookup_semantics_and_halts_on_auth(self):
        o1, o2, o3, o4 = oid(1), oid(2), oid(3), oid(4)
        raw_result = {"shop": SHOP, "order_id": o1, "items": []}
        live_calls = []

        def fake_live(_db, _shop, order_id):
            live_calls.append(order_id)
            if order_id == o1:
                return raw_result
            if order_id == o2:
                return None
            if order_id == o3:
                raise qo._NoExportUnavailable(qo._need_auth_error(False))
            raise AssertionError(f"halted 后不应继续查询 {order_id}")

        with patch.object(qo, "_is_managed_shop_mode", return_value=False), \
                patch.object(qo, "_lookup_live", side_effect=fake_live), \
                patch.object(qo, "_lookup_export", return_value=None) as export_mock:
            result, halted = qo.lookup_orders(self.db_path, SHOP, [o1, o2, o3, o4])
        self.assertTrue(halted)
        self.assertEqual(live_calls, [o1, o2, o3])
        self.assertEqual([call.args[2] for call in export_mock.call_args_list], [o2])
        self.assertEqual(list(result), [o1, o2, o3, o4])
        self.assertEqual(result[o1], raw_result)
        self.assertIsNone(result[o2])
        self.assertIsInstance(result[o3], qo._NoExportUnavailable)
        self.assertIn("重新授权", str(result[o3]))
        self.assertIs(result[o4], result[o3])

    def test_unmanaged_batch_generic_live_error_falls_back_to_export(self):
        o1 = oid(1)
        exported = {"shop": SHOP, "order_id": o1, "items": []}
        with patch.object(qo, "_is_managed_shop_mode", return_value=False), \
                patch.object(
                    qo,
                    "_lookup_live",
                    side_effect=qo._LiveUnavailable("实时查询不可用"),
                ), \
                patch.object(qo, "_lookup_export", return_value=exported):
            result, halted = qo.lookup_orders(self.db_path, SHOP, [o1])
        self.assertFalse(halted)
        self.assertEqual(result[o1], exported)

    def test_unmanaged_batch_identity_error_is_per_order_not_halt(self):
        o1, o2 = oid(1), oid(2)
        raw = {"shop": SHOP, "order_id": o2, "items": []}

        def fake_live(_db, _shop, order_id):
            if order_id == o1:
                raise qo.OrderIdentityError("订单详情与查询订单号不一致，请确认订单号后重试")
            return raw

        with patch.object(qo, "_is_managed_shop_mode", return_value=False), \
                patch.object(qo, "_lookup_live", side_effect=fake_live), \
                patch.object(qo, "_lookup_export", return_value=None):
            result, halted = qo.lookup_orders(self.db_path, SHOP, [o1, o2])
        self.assertFalse(halted)
        self.assertIsInstance(result[o1], qo.OrderIdentityError)
        self.assertEqual(result[o2], raw)

    # ------------------------------------------------------------------
    # 真实受管配置检测（临时数据库）下也只有一个受管会话
    # ------------------------------------------------------------------

    def test_lookup_orders_uses_real_managed_config_and_one_shop_session(self):
        self._write_shop_config()
        o1 = oid(1)
        session = BatchSession(
            overview=list_payload(list_order(o1, buyer_encode="enc-1")),
            details={o1: detail_order(o1, buyer_encode="enc-1")},
        )
        cookie_loads = []

        def load_cookies(_db):
            cookie_loads.append(True)
            return [
                (".taobao.com", "unb", "secret-unb"),
                (".taobao.com", "cookie2", "secret-cookie2"),
            ]

        with patch.object(qms, "load_managed_shop_cookies", side_effect=load_cookies), \
                patch.object(qo, "_new_session", return_value=session), \
                patch.object(qo, "_lookup_export", return_value=None):
            result, halted = qo.lookup_orders(self.db_path, SHOP, [o1])
        self.assertFalse(halted)
        self.assertEqual(len(cookie_loads), 1)
        self.assertIsInstance(result[o1], dict)
        self.assertEqual(result[o1]["order_id"], o1)
        self.assertTrue(session.closed)
        self.assertEqual(
            {name for name, _, _ in session.cookies.set_calls},
            {"unb", "cookie2"},
        )
        self.assertEqual(len(session.posts()), 1)
        self.assertEqual(session.detail_order_ids(), [o1])


if __name__ == "__main__":
    unittest.main()
