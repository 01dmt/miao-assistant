"""千牛已卖出订单只读查询适配器。

数据来源是千牛/淘宝卖家后台页面实际使用的只读接口：

* 已卖出订单列表：``POST https://trade.taobao.com/trade/itemlist/asyncSold.htm``
* 订单详情：``GET https://trade.taobao.com/detail/orderDetailQianNiu.htm``
* 商品快照：``GET https://trade.taobao.com/trade/detail/tradeSnap.htm``
  （只读取 302 Location 或快照 HTML 内嵌的 ``itemSnapDO.itemId``，不跟随到商品页）

本模块只读：不写数据库、不登记补单、不按标题猜商品 ID、不按数组下标关联子单、
不估算或分摊父单实付（同一可信商品 ID 的多个子单合并为一行时，父单实付只使用一次）、
不把创建时间当付款时间、未付款不返回可登记项，并要求店铺与订单号有正向一致证据；
也不记录或返回买家昵称、地址、电话、cookie/token 等隐私或凭据。
实时查询在列表与详情的 ``buyer.encodeId`` 非空一致且非游客/遮罩/占位时，可额外返回
同店同进程会话的不可逆匿名 ``buyer_tag``，仅用于提示疑似同一买家，不返回原始标识。

登录态沿用本机 Chrome 里已登录的千牛账号（与 alimama 在 Mac 上的只读取数方式一致）。
Mac 服务进程若没有 ``browser_cookie3``，会借助现有 alimama 的 uv 环境在子进程内完成查询，
只把最终订单字段返回给服务进程，不导出 cookie/token。

实时通道不可用时可配置本地千牛「已卖出订单」导出文件作为后备：

* ``MIAO_QIANNIU_ORDER_EXPORT`` / ``MIAO_QIANNIU_EXPORT_FILE``：文件或目录
* ``MIAO_QIANNIU_EXPORT_DIR``：目录
* 默认还会查找 ``<db_path 所在目录>/qianniu_exports/``

导出文件支持 CSV/TSV（UTF-8 或 GB18030）以及可选的 XLSX/XLS。
付款时间只认「付款时间/支付时间」列，绝不使用「成交时间/创建时间」代替。

当前授权本地取数桥没有 ``trade.taobao.com`` 订单接口，因此另外支持受限的
「千牛已登录页面用户主动导入」：由用户点击固定书签生成 JSON 快照（只读固定接口、
不导出 cookie/token/买家隐私），放到导出目录后由本适配器严格校验并读取。
生成工具见 ``miao.qianniu_page_import``；它不是自动实时查询，快照不会自动刷新。
页面文件预览可调用 ``preview_snapshot(shop, order_id, snapshot)``，对已解析的
快照字典复用同一套严格校验，不联网、不读写磁盘，并返回与 ``lookup_order`` 相同结构。
"""
from __future__ import annotations

import csv
import hashlib
import hmac
import io
import json
import math
import os
import re
import secrets
import shutil
import sqlite3
import subprocess
import sys
import threading
from datetime import datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any, Callable, Iterable
from urllib.parse import parse_qs, quote, urljoin, urlsplit

from .config import ALIMAMA_ROOT, CN
from .qianniu_page_import import PAGE_IMPORT_SCHEMA

ORDER_LIST_URL = (
    "https://trade.taobao.com/trade/itemlist/asyncSold.htm"
    "?event_submit_do_query=1&_input_charset=utf8"
)
ORDER_DETAIL_URL = "https://trade.taobao.com/detail/orderDetailQianNiu.htm"
TRADE_SNAP_URL = "https://trade.taobao.com/trade/detail/tradeSnap.htm"
REFERER = "https://qn.taobao.com/home.htm/trade-platform/tp/sold"
USER_AGENT = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
)
TIMEOUT = 25
_BUYER_TAG_KEY_ENV = "MIAO_QIANNIU_BUYER_TAG_KEY"
_BUYER_TAG_KEY: bytes | None = None
_BUYER_TAG_KEY_LOCK = threading.Lock()

_TRUSTED_ITEM_HOSTS = {
    "item.taobao.com",
    "detail.tmall.com",
    "item.tmall.com",
    "detail.tmall.hk",
}
_PAID_NODE_TEXTS = {
    "买家付款",
    "买家已付款",
    "买家付款成功",
    "已付款",
    "付款成功",
}
_PAID_DETAIL_FIELD_NAMES = {"付款时间", "支付时间", "付款日期", "支付日期"}
_STATUS_FIELD_NAMES = {
    "订单状态",
    "交易状态",
    "付款状态",
    "支付状态",
    "买家付款状态",
    "订单付款状态",
}
_PENDING_PAYMENT_MARKERS = (
    "等待买家付款",
    "等待买家支付",
    "等待买家确认付款",
    "等待付款",
    "待付款",
    "未付款",
    "未支付",
    "买家未付款",
    "WAITBUYERPAY",
    "WAITBUYERPAYMENT",
    "UNPAID",
    "NOTPAID",
)

_RISK_MARKERS = (
    "rgv587_flag",
    "_____tmd_____",
    "/punish",
    "滑块",
    "验证码",
    "操作过于频繁",
    "异常请求",
)
_LOGIN_MARKERS = ("请重新登录", "登录已失效", "登录失效", "login.taobao.com", "login.tmall.com")


class OrderNotFound(LookupError, ValueError):
    """订单不存在、不在当前店铺，或没有匹配到真实订单号。

    同时继承 ``LookupError`` 和 ``ValueError``：
    - 直接调用方按任务契约可用 ``ValueError`` 捕获；
    - 补单层把 ``LookupError`` 当作“未找到”（返回空 items），不会把普通未找到当成服务故障。
    """


class OrderIdentityError(ValueError):
    """千牛登录店铺/订单号与请求不一致，需要用户切换店铺或核对订单号。"""


class LookupUnavailable(RuntimeError):
    """查询源不可用或返回无法识别的响应；消息可直接展示，不含凭据或买家隐私。"""


# 保留内部旧名，子进程和既有调用方仍可捕获同一类异常。
_LiveUnavailable = LookupUnavailable


class _NeedSubprocess(Exception):
    """当前 Python 进程没有 browser_cookie3，需要借 alimama 的 uv 环境查询。"""


def _validate_shop(shop: object) -> str:
    if not isinstance(shop, str):
        raise ValueError("shop 必须为字符串")
    value = shop.strip()
    if not value:
        raise ValueError("shop 不能为空")
    if len(value) > 200 or any(ord(ch) < 32 for ch in value):
        raise ValueError("无效的 shop")
    return value


def _validate_order_id(order_id: object) -> str:
    if not isinstance(order_id, str):
        raise ValueError("order_id 必须为字符串")
    value = order_id.strip()
    if not value:
        raise ValueError("order_id 不能为空")
    if len(value) > 64 or any(ord(ch) < 32 for ch in value):
        raise ValueError("无效的 order_id")
    # 真实千牛订单号是数字；保留字母/短横线只是为了兼容测试或外部引用格式，
    # 但必须至少含一位数字，明显非法的值不会发出网络请求。
    if not re.fullmatch(r"[0-9A-Za-z_-]+", value) or not any(ch.isdigit() for ch in value):
        raise ValueError("order_id 不是有效的订单号")
    return value


def _clean_text(value: object) -> str | None:
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, str):
        text = value.strip()
        return text or None
    if isinstance(value, (int, float)):
        return str(value)
    return None


_GUEST_BUYER_MARKERS = (
    "游客", "匿名", "guest", "anonymous", "anon",
)
_MASKED_BUYER_MARKERS = (
    "*", "＊", "•", "·", "…", "⋯", "‥", "﹏", "●", "■", "◆", "...", "．．．", "。。。",
    "—", "–", "masked", "mask", "hidden", "脱敏", "隐藏",
)
_PLACEHOLDER_BUYER_VALUES = {
    "null", "none", "nil", "undefined", "nan", "n/a", "unknown", "dummy",
    "todo", "tbd", "待定", "待补充", "暂无", "暂无数据", "无", "无数据", "空",
    "缺失", "未知", "未提供", "未返回", "未获取", "占位", "占位符", "placeholder", "0",
}
_PLACEHOLDER_BUYER_FRAGMENTS = (
    "placeholder", "占位", "未知", "未提供", "未返回", "未获取", "待补充",
)


def _buyer_tag_key() -> bytes:
    """进程级随机会话密钥；uv 子进程通过环境变量复用父进程密钥。"""
    global _BUYER_TAG_KEY
    key = _BUYER_TAG_KEY
    if key is not None:
        return key
    env_key = os.environ.get(_BUYER_TAG_KEY_ENV, "").strip()
    if re.fullmatch(r"[0-9a-fA-F]{64}", env_key):
        candidate = bytes.fromhex(env_key)
    else:
        candidate = secrets.token_bytes(32)
    # 只提交首个完成初始化的密钥；并发冷启动时其他候选值被丢弃，
    # 确保同一进程内所有请求（包括先返回的请求）拿到同一个密钥。
    with _BUYER_TAG_KEY_LOCK:
        if _BUYER_TAG_KEY is None:
            _BUYER_TAG_KEY = candidate
        return _BUYER_TAG_KEY


def _buyer_flag_is_true(value: object) -> bool:
    if value is True:
        return True
    if value is None or value is False:
        return False
    if isinstance(value, (int, float)):
        return value == 1
    if isinstance(value, str):
        text = value.strip().casefold()
        if not text or text in {"false", "0", "no", "n", "off", "否", "不是", "非游客"}:
            return False
        return True
    return False


def _buyer_encode_id(container: object) -> str | None:
    """只读取真实订单列表/详情中的 buyer.encodeId，并过滤无效占位值。"""
    if not isinstance(container, dict):
        return None
    buyer = container.get("buyer")
    if not isinstance(buyer, dict):
        return None
    if any(
        _buyer_flag_is_true(buyer.get(key))
        for key in (
            "isGuest", "guest", "guestUser", "guest_user",
            "isVisitor", "visitor", "anonymous", "isAnonymous",
        )
    ):
        return None
    buyer_type = buyer.get("buyerType")
    if isinstance(buyer_type, str):
        normalized_type = buyer_type.strip().casefold()
        if normalized_type in {"guest", "visitor", "anonymous", "游客", "匿名"}:
            return None
    raw = buyer.get("encodeId")
    alias = buyer.get("encode_id")
    if raw is not None and alias is not None:
        primary_text = _clean_text(raw)
        alias_text = _clean_text(alias)
        if primary_text is None or alias_text is None or primary_text != alias_text:
            return None
    elif raw is None:
        raw = alias
    if not isinstance(raw, str):
        return None
    text = _clean_text(raw)
    if not text or len(text) > 512:
        return None
    if any(ord(ch) < 32 or ord(ch) == 127 or ch.isspace() for ch in text):
        return None
    if not any(ch.isalnum() for ch in text):
        return None
    lowered = text.casefold()
    if lowered in _PLACEHOLDER_BUYER_VALUES or re.fullmatch(r"0+", text):
        return None
    if any(marker in text or marker in lowered for marker in _GUEST_BUYER_MARKERS):
        return None
    if any(marker in text or marker in lowered for marker in _MASKED_BUYER_MARKERS):
        return None
    if any(fragment in lowered or fragment in text for fragment in _PLACEHOLDER_BUYER_FRAGMENTS):
        return None
    return text


def _buyer_tag_for(order: object, main_order: object, shop: str) -> str | None:
    """列表与详情 buyer.encodeId 一致时生成同店不可逆匿名标记，否则不返回。"""
    list_id = _buyer_encode_id(order)
    detail_id = _buyer_encode_id(main_order)
    if not list_id or not detail_id or list_id != detail_id:
        return None
    message = b"miao-buyer-tag-v1\x00" + shop.encode("utf-8") + b"\x00" + list_id.encode("utf-8")
    return hmac.new(_buyer_tag_key(), message, hashlib.sha256).hexdigest()


def _parse_int(value: object) -> int | None:
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        if not math.isfinite(value) or not value.is_integer():
            return None
        return int(value)
    if isinstance(value, str):
        text = value.strip()
        if re.fullmatch(r"[+-]?[0-9]+", text):
            try:
                return int(text)
            except ValueError:
                return None
    return None


def _parse_amount(value: object) -> int | float | None:
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, Decimal):
        dec = value
    elif isinstance(value, int):
        return value if value >= 0 else None
    elif isinstance(value, float):
        if not math.isfinite(value) or value < 0:
            return None
        return value
    elif isinstance(value, str):
        text = value.strip()
        text = re.sub(r"<[^>]*>", "", text)
        text = text.replace("¥", "").replace("￥", "").replace(",", "").replace("，", "").strip()
        if text.endswith("元"):
            text = text[:-1].strip()
        if not text:
            return None
        try:
            dec = Decimal(text)
        except (InvalidOperation, ValueError):
            return None
    else:
        return None
    if not dec.is_finite() or dec < 0:
        return None
    if dec == dec.to_integral_value():
        return int(dec)
    return float(dec)


def _parse_units(value: object) -> int | None:
    units = _parse_int(value)
    if units is None or units < 1:
        return None
    return units


def _format_beijing_minute(value: object) -> str | None:
    """把付款时间规范成北京时间 ``YYYY-MM-DDTHH:mm``；缺失或无效返回 None。"""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        if isinstance(value, float) and not math.isfinite(value):
            return None
        if 10**12 <= value < 10**13:
            seconds = float(value) / 1000.0
        elif 10**9 <= value < 10**10:
            seconds = float(value)
        else:
            return None
        try:
            return datetime.fromtimestamp(seconds, tz=CN).astimezone(CN).strftime("%Y-%m-%dT%H:%M")
        except (ValueError, OverflowError, OSError):
            return None
    if not isinstance(value, str):
        return None
    text = value.strip()
    if not text:
        return None
    if re.fullmatch(r"\d{10}|\d{13}", text):
        return _format_beijing_minute(int(text))
    text = re.sub(r"<[^>]*>", "", text).strip()
    if not text:
        return None
    if ":" not in text and "：" not in text:
        return None
    text = text.replace("：", ":")
    text = text.replace("年", "-").replace("月", "-").replace("日", " ").replace("/", "-")
    text = re.sub(r"\s+", " ", text).strip()
    iso = text
    if iso.endswith("Z"):
        iso = iso[:-1] + "+00:00"
    if re.search(r"[+-]\d{4}$", iso):
        iso = f"{iso[:-5]}{iso[-5:-2]}:{iso[-2:]}"
    dt: datetime | None = None
    for candidate in (iso, iso.replace(" ", "T", 1)):
        try:
            dt = datetime.fromisoformat(candidate)
            break
        except (ValueError, OverflowError):
            continue
    if dt is None:
        for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%d"):
            try:
                dt = datetime.strptime(text, fmt)
                break
            except (ValueError, OverflowError):
                continue
    if dt is None:
        return None
    try:
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=CN)
        return dt.astimezone(CN).strftime("%Y-%m-%dT%H:%M")
    except (ValueError, OverflowError):
        return None


def _walk_namevalues(value: object) -> Iterable[tuple[str, object]]:
    if isinstance(value, dict):
        name = value.get("name")
        if isinstance(name, str) and "value" in value:
            yield name, value.get("value")
        for child in value.values():
            yield from _walk_namevalues(child)
    elif isinstance(value, (list, tuple)):
        for child in value:
            yield from _walk_namevalues(child)


def _extract_sku(item_info: dict[str, Any]) -> str | None:
    if not isinstance(item_info, dict):
        return None
    pairs: list[tuple[str, str]] = []
    sku_text = item_info.get("skuText")
    if isinstance(sku_text, (list, tuple, dict)):
        for name, value in _walk_namevalues(sku_text):
            clean_name = name.strip().rstrip(":：").strip()
            clean_value = _clean_text(value)
            if clean_value:
                pairs.append((clean_name, clean_value))
    if not pairs:
        for key in ("skuName", "sku_name", "sku"):
            value = item_info.get(key)
            if isinstance(value, str) and value.strip():
                pairs.append(("", value.strip()))
                break
    if not pairs:
        return None
    output: list[str] = []
    seen: set[str] = set()
    for name, value in pairs:
        if not name or name.lower() in ("sku", "商品规格", "规格"):
            text = value
        else:
            text = f"{name}：{value}"
        if text not in seen:
            seen.add(text)
            output.append(text)
    return "; ".join(output) if output else None


def _normalized_label(value: object) -> str:
    return re.sub(r"[\s:：]+", "", str(value or ""))


def _normalized_status_text(value: object) -> str:
    text = _clean_text(value) or ""
    return re.sub(r"[\s:：，,。.;；/|]+", "", text).upper()


def _is_pending_payment_text(value: object) -> bool:
    text = _normalized_status_text(value)
    return bool(text) and any(marker in text for marker in _PENDING_PAYMENT_MARKERS)


def _iter_text_values(value: object) -> Iterable[str]:
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for child in value.values():
            yield from _iter_text_values(child)
    elif isinstance(value, (list, tuple)):
        for child in value:
            yield from _iter_text_values(child)


def _has_pending_payment(
    main_order: dict[str, Any],
    order_bar: object = None,
    order: dict[str, Any] | None = None,
) -> bool:
    """明确待付状态优先于任何付款时间，避免未付款订单被误登记。"""
    if isinstance(order_bar, dict):
        nodes = order_bar.get("nodes")
        if isinstance(nodes, list):
            for node in nodes:
                if isinstance(node, dict) and _is_pending_payment_text(node.get("text")):
                    return True
    for container in (main_order, order):
        if not isinstance(container, dict):
            continue
        for text in _iter_text_values(container.get("statusInfo")):
            if _is_pending_payment_text(text):
                return True
        for name, value in _walk_namevalues(container.get("orderInfo")):
            label = _normalized_label(name)
            if label in _STATUS_FIELD_NAMES or label in _PAID_DETAIL_FIELD_NAMES:
                if _is_pending_payment_text(value):
                    return True
        if _is_pending_payment_text(container.get("tradeStatus")):
            return True
    return False


def _extract_paid_at(
    main_order: dict[str, Any],
    order_bar: object = None,
    order: dict[str, Any] | None = None,
) -> str | None:
    """只从精确付款字段或精确「买家付款」节点取时间，待付或时间冲突一律不预填。"""
    if _has_pending_payment(main_order, order_bar, order):
        return None
    candidates: set[str] = set()
    for container in (main_order, order):
        if not isinstance(container, dict):
            continue
        for name, value in _walk_namevalues(container.get("orderInfo")):
            # 精确白名单：绝不把「最迟付款时间」「最后付款时间」等期限字段当已付款。
            if _normalized_label(name) not in _PAID_DETAIL_FIELD_NAMES:
                continue
            paid = _format_beijing_minute(value)
            if paid:
                candidates.add(paid)
    if isinstance(order_bar, dict):
        nodes = order_bar.get("nodes")
        if isinstance(nodes, list):
            for node in nodes:
                if not isinstance(node, dict):
                    continue
                text = _normalized_label(node.get("text"))
                # 必须是明确的已付款节点；「等待买家付款」等状态不能当付款时间。
                if text in _PAID_NODE_TEXTS:
                    paid = _format_beijing_minute(node.get("date"))
                    if paid:
                        candidates.add(paid)
    for container in (main_order, order):
        if not isinstance(container, dict):
            continue
        pay_info = container.get("payInfo")
        if isinstance(pay_info, dict):
            for key in ("payTime", "paymentTime", "paidAt", "paid_at"):
                paid = _format_beijing_minute(pay_info.get(key))
                if paid:
                    candidates.add(paid)
        for key in ("payTime", "paymentTime", "paidAt", "paid_at"):
            paid = _format_beijing_minute(container.get(key))
            if paid:
                candidates.add(paid)
    if len(candidates) == 1:
        return next(iter(candidates))
    # 没有任何已付款证据，或多个来源给出不同付款时间（冲突证据）时不预填。
    return None


def _extract_order_id_from_detail(main_order: dict[str, Any]) -> str | None:
    ids: list[str] = []
    for name, value in _walk_namevalues(main_order.get("orderInfo")):
        if "子订单" in name or "子单号" in name:
            continue
        if "订单编号" in name or "订单号" in name:
            text = _clean_text(value)
            if text and text not in ids:
                ids.append(text)
    return ids[0] if len(ids) == 1 else None


def _extract_seller_nick(main_order: dict[str, Any]) -> str | None:
    seller = main_order.get("seller")
    if isinstance(seller, dict):
        nick = _clean_text(seller.get("nick"))
        if nick:
            return nick
    for key in ("sellerNick", "seller_nick"):
        nick = _clean_text(main_order.get(key))
        if nick:
            return nick
    return None


def _verify_detail_identity(main_order: dict[str, Any], shop: str, order_id: str) -> None:
    """要求详情有正向的卖家店铺和订单号证据；缺失视为不可用，冲突视为身份错误。"""
    seller = _extract_seller_nick(main_order)
    if not seller:
        raise LookupUnavailable("千牛订单详情缺少店铺信息，无法确认订单归属，请稍后重试")
    if seller.strip() != shop:
        raise OrderIdentityError(
            f"当前千牛登录店铺为「{seller.strip()}」，与所选店铺「{shop}」不一致，请切换店铺后重试"
        )
    detail_order_id = _extract_order_id_from_detail(main_order)
    if not detail_order_id:
        raise LookupUnavailable("千牛订单详情缺少订单号，无法确认订单归属，请稍后重试")
    if detail_order_id != order_id:
        raise OrderIdentityError("订单详情与查询订单号不一致，请确认订单号后重试")


def _allocate_amounts(actual_fee: int | float | None, subs: list[dict[str, Any]]) -> list[int | float | None]:
    """不再按比例分摊父单实付。

    父单实付只适用于已确认只有一个商品行的订单；多商品行时无法从父单金额可靠
    拆分到每个子单，返回 None，由人工核对。函数名保留以兼容旧调用。
    """
    if not subs:
        return []
    if len(subs) == 1:
        return [actual_fee]
    return [None for _ in subs]


def _order_ids_of(order: dict[str, Any]) -> list[str]:
    ids: list[str] = []

    def add(value: object) -> None:
        text = _clean_text(value)
        if text and text not in ids:
            ids.append(text)

    for key in ("id", "orderId", "order_id", "bizOrderId"):
        add(order.get(key))
    order_info = order.get("orderInfo")
    if isinstance(order_info, dict):
        for key in ("id", "orderId", "order_id", "bizOrderId"):
            add(order_info.get(key))
    for name, value in _walk_namevalues(order_info):
        if "子订单" in name or "子单号" in name:
            continue
        if "订单编号" in name or "订单号" in name:
            add(value)
    return ids


def _order_id_of(order: dict[str, Any]) -> str | None:
    ids = _order_ids_of(order)
    return ids[0] if ids else None


def _find_exact_order(orders: object, order_id: str) -> dict[str, Any] | None:
    if not isinstance(orders, list):
        return None
    for order in orders:
        if isinstance(order, dict) and _order_id_of(order) == order_id:
            return order
    return None


def _form_payload(order_id: str, tab_code: str, action: str) -> dict[str, str]:
    return {
        "isQnNew": "true",
        "isHideNick": "true",
        "prePageNo": "1",
        "sifg": "0",
        "action": action,
        "close": "0",
        "pageNum": "1",
        "tabCode": tab_code,
        "useCheckcode": "false",
        "errorCheckcode": "false",
        "payDateBegin": "0",
        "rateStatus": "ALL",
        "unionSearch": order_id,
        "buyerNick": "",
        "orderStatus": "ALL",
        "pageSize": "15",
        "dateEnd": "0",
        "endTimeBegin": "0",
        "endTimeEnd": "0",
        "rxOldFlag": "0",
        "rxSendFlag": "0",
        "dateBegin": "0",
        "tradeTag": "0",
        "rxHasSendFlag": "0",
        "auctionType": "0",
        "sellerNick": "",
        "notifySendGoodsType": "ALL",
        "sellerMemoFlag": "0",
        "useOrderInfo": "false",
        "logisticsService": "ALL",
        "o2oDeliveryType": "ALL",
        "rxAuditFlag": "0",
        "auctionId": "",
        "queryOrder": "desc",
        "holdStatus": "0",
        "rxElectronicAuditFlag": "0",
        "bizOrderId": "",
        "queryMore": "false",
        "payDateEnd": "0",
        "rxWaitSendflag": "0",
        "sellerMemo": "0",
        "queryBizType": "ALL",
        "rxElectronicAllFlag": "0",
        "rxSuccessflag": "0",
        "unionSearchTotalNum": "0",
        "refund": "ALL",
        "unionSearchPageNum": "0",
        "yushouStatus": "ALL",
        "deliveryTimeType": "ALL",
        "payMethodType": "ALL",
        "orderType": "ALL",
        "appName": "ALL",
        "isRiskOrder": "0",
    }


def _headers() -> dict[str, str]:
    return {
        "Referer": REFERER,
        "Accept": "application/json, text/plain, */*",
        "Accept-Language": "zh-CN,zh;q=0.9",
    }


def _new_session():
    try:
        from curl_cffi import requests as curl_requests  # type: ignore
        return curl_requests.Session(impersonate="chrome")
    except Exception:
        pass
    try:
        import requests  # type: ignore
        session = requests.Session()
        session.headers.update({"User-Agent": USER_AGENT})
        return session
    except Exception:
        raise _LiveUnavailable("缺少网络请求组件，无法查询千牛订单") from None


def _chrome_cookie_file(profile: str) -> str | None:
    profile = profile.strip()
    if not profile:
        return None
    home = Path.home()
    if sys.platform == "darwin":
        base = home / "Library" / "Application Support" / "Google" / "Chrome"
    elif os.name == "nt":
        base = Path(os.environ.get("LOCALAPPDATA") or home / "AppData" / "Local") / "Google" / "Chrome" / "User Data"
    else:
        base = home / ".config" / "google-chrome"
    for candidate in (base / profile / "Network" / "Cookies", base / profile / "Cookies"):
        if candidate.is_file():
            return str(candidate)
    return None


def _chrome_profile_from_db(db_path: object) -> str:
    if not db_path or str(db_path) == ":memory:":
        return ""
    try:
        path = Path(db_path).expanduser()
        if not path.is_file():
            return ""
        conn = sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=1)
        try:
            row = conn.execute(
                "SELECT value_json FROM miao_settings WHERE key = ?", ("auth_config",)
            ).fetchone()
        finally:
            conn.close()
        if not row:
            return ""
        data = json.loads(row[0])
        if not isinstance(data, dict):
            return ""
        profiles = data.get("profiles")
        if isinstance(profiles, dict):
            local = {"darwin": "macos", "win32": "windows"}.get(sys.platform, "linux")
            profile = profiles.get(local)
            if isinstance(profile, dict):
                value = profile.get("chrome_profile")
                if isinstance(value, str):
                    return value.strip()
        value = data.get("chrome_profile")
        return value.strip() if isinstance(value, str) else ""
    except Exception:
        return ""


def _load_cookies(db_path: object = None) -> list[tuple[str, str, str]]:
    try:
        import browser_cookie3  # type: ignore
    except ImportError:
        raise _NeedSubprocess() from None
    except Exception:
        raise _LiveUnavailable("未找到可用的千牛登录读取组件，请在本机 Chrome 登录千牛后重试") from None
    profile = (
        os.environ.get("MIAO_QIANNIU_CHROME_PROFILE")
        or os.environ.get("ALIMAMA_CHROME_PROFILE")
        or _chrome_profile_from_db(db_path)
        or ""
    ).strip()
    try:
        cookie_file = _chrome_cookie_file(profile) if profile else None
        jar = browser_cookie3.chrome(cookie_file=cookie_file) if cookie_file else browser_cookie3.chrome()
    except Exception:
        raise _LiveUnavailable("未找到 Chrome 的千牛登录，请先在 Chrome 打开千牛并登录后重试") from None
    cookies: list[tuple[str, str, str]] = []
    names: set[str] = set()
    for cookie in jar:
        domain = getattr(cookie, "domain", "") or ""
        if not any(part in domain for part in ("taobao.com", "tmall.com", "alibaba.com", "alimama.com")):
            continue
        name = str(getattr(cookie, "name", "") or "")
        value = str(getattr(cookie, "value", "") or "")
        if not name:
            continue
        cookies.append((domain or ".taobao.com", name, value))
        names.add(name)
    if not cookies or "unb" not in names or "cookie2" not in names:
        raise _LiveUnavailable("未找到千牛登录（Chrome 里未登录千牛），请先在 Chrome 打开千牛并登录后重试")
    return cookies


def _session_with_cookies(cookies: object):
    session = _new_session()
    if isinstance(cookies, dict):
        items = [(".taobao.com", str(name), str(value)) for name, value in cookies.items()]
    else:
        items = list(cookies or [])
    for item in items:
        if not isinstance(item, (list, tuple)) or len(item) != 3:
            continue
        domain, name, value = item
        try:
            session.cookies.set(str(name), str(value), domain=str(domain or ".taobao.com"))
        except Exception:
            continue
    return session


def _open_session(db_path: object = None):
    cookies = _load_cookies(db_path)
    return _session_with_cookies(cookies)


def _response_status(response: object) -> int:
    try:
        return int(getattr(response, "status_code", 0) or 0)
    except (TypeError, ValueError):
        return 0


def _response_text(response: object) -> str:
    text = getattr(response, "text", "")
    if isinstance(text, bytes):
        try:
            return text.decode("utf-8", errors="replace")
        except Exception:
            return ""
    return text if isinstance(text, str) else ""


def _response_url(response: object) -> str:
    url = getattr(response, "url", "")
    return url if isinstance(url, str) else str(url or "")


def _check_response(response: object, *, allow_redirect: bool = False) -> None:
    status = _response_status(response)
    url = _response_url(response)
    if any(marker in url for marker in _LOGIN_MARKERS):
        raise _LiveUnavailable("千牛登录已失效，请先在 Chrome 打开千牛并登录后重试")
    if status in (301, 302, 303, 307, 308):
        if allow_redirect:
            return
        location = ""
        headers = getattr(response, "headers", {}) or {}
        try:
            location = headers.get("Location") or headers.get("location") or ""
        except Exception:
            location = ""
        if any(marker in str(location) for marker in _LOGIN_MARKERS):
            raise _LiveUnavailable("千牛登录已失效，请先在 Chrome 打开千牛并登录后重试")
        raise _LiveUnavailable("千牛返回了跳转，请稍后重试")
    if status in (401, 403):
        raise _LiveUnavailable("千牛拒绝访问，请先在 Chrome 打开千牛确认登录并完成验证后重试")
    if status and status >= 400:
        raise _LiveUnavailable(f"千牛接口暂时不可用（HTTP {status}），请稍后重试")
    text = _response_text(response)
    stripped = text.lstrip()
    if not stripped.startswith(("{", "[")):
        if any(marker in text for marker in _RISK_MARKERS):
            raise _LiveUnavailable("千牛要求验证，请先在浏览器打开千牛完成验证后重试")
        if any(marker in text for marker in ("请重新登录", "登录已失效", "登录失效")):
            raise _LiveUnavailable("千牛登录已失效，请先在 Chrome 打开千牛并登录后重试")


def _payload_from_response(response: object) -> dict[str, Any]:
    _check_response(response)
    data: object = None
    json_method = getattr(response, "json", None)
    if callable(json_method):
        try:
            data = json_method()
        except Exception:
            data = None
    if not isinstance(data, dict):
        text = _response_text(response)
        if not text.strip():
            raise _LiveUnavailable("千牛返回空内容，请稍后重试")
        try:
            data = json.loads(text)
        except Exception:
            start = text.find("{")
            end = text.rfind("}")
            if start >= 0 and end > start:
                try:
                    data = json.loads(text[start:end + 1])
                except Exception:
                    data = None
    if not isinstance(data, dict):
        raise _LiveUnavailable("千牛返回格式异常，请稍后重试")
    error = data.get("error")
    if error:
        if isinstance(error, str) and any(marker in error for marker in _LOGIN_MARKERS):
            raise _LiveUnavailable("千牛登录已失效，请先在 Chrome 打开千牛并登录后重试")
        if isinstance(error, str) and any(marker in error for marker in _RISK_MARKERS):
            raise _LiveUnavailable("千牛要求验证，请先在浏览器打开千牛完成验证后重试")
        raise _LiveUnavailable("千牛订单查询失败，请稍后重试")
    if data.get("success") is False:
        raise _LiveUnavailable("千牛订单查询失败，请稍后重试")
    return data


def _request_json(session, method: str, url: str, *, form: dict[str, str] | None = None) -> dict[str, Any]:
    try:
        if method == "POST":
            response = session.post(url, data=form, headers=_headers(), timeout=TIMEOUT)
        else:
            response = session.get(url, headers=_headers(), timeout=TIMEOUT)
    except Exception:
        raise _LiveUnavailable("无法连接千牛，请检查网络或稍后重试") from None
    return _payload_from_response(response)


def _find_live_order(session, order_id: str) -> dict[str, Any] | None:
    tabs = (
        ("latest3Months", "itemlist/SoldQueryAction"),
        ("before3Months", "itemlist/SoldHisQueryAction"),
    )
    for tab_code, action in tabs:
        payload = _request_json(
            session,
            "POST",
            ORDER_LIST_URL,
            form=_form_payload(order_id, tab_code, action),
        )
        orders = payload.get("mainOrders")
        if orders is None and isinstance(payload.get("data"), dict):
            orders = payload["data"].get("mainOrders")
        if not isinstance(orders, list):
            raise LookupUnavailable("千牛订单列表返回格式异常，请稍后重试")
        if any(not isinstance(order, dict) for order in orders):
            raise LookupUnavailable("千牛订单列表返回格式异常，请稍后重试")
        found = _find_exact_order(orders, order_id)
        if found is not None:
            return found
    return None


def _fetch_order_detail(session, order_id: str) -> dict[str, Any]:
    url = (
        f"{ORDER_DETAIL_URL}?bizOrderId={quote(order_id)}"
        "&sifg=0&isQnNew=true&isHideNick=true"
    )
    return _request_json(session, "GET", url)


def _extract_item_id_from_url(value: object) -> str | None:
    text = _clean_text(value)
    if not text:
        return None
    if text.startswith("//"):
        text = "https:" + text
    try:
        parsed = urlsplit(text)
        host = (parsed.hostname or "").lower()
    except Exception:
        return None
    if parsed.scheme not in ("http", "https"):
        return None
    if host not in _TRUSTED_ITEM_HOSTS:
        return None
    path = parsed.path or ""
    match = re.fullmatch(r"/item/(\d{6,20})\.htm", path)
    if match:
        return match.group(1)
    if path not in ("/item.htm", "/item.htm/"):
        return None
    query = parse_qs(parsed.query)
    for key in ("id", "itemId", "item_id"):
        values = query.get(key)
        if values and re.fullmatch(r"\d{6,20}", values[0]):
            return values[0]
    return None


def _item_id_from_trusted_urls_in_text(text: str) -> str | None:
    cleaned = text.replace("\\/", "/").replace("&amp;", "&")
    for match in re.finditer(r"(?:https?:)?//[^\s\"'<>]+", cleaned):
        item_id = _extract_item_id_from_url(match.group(0))
        if item_id:
            return item_id
    return None


def _item_id_from_snapshot_html(text: str) -> str | None:
    """快照页 200 HTML 内嵌 JSON 的 itemSnapDO.itemId；只接受数字 ID。"""
    if not text:
        return None
    match = re.search(r"itemSnapDO[\s\S]{0,5000}?itemId[^0-9]{0,12}(\d{6,20})", text)
    return match.group(1) if match else None


def _direct_item_id(item_info: dict[str, Any]) -> str | None:
    for key in ("itemId", "item_id", "auctionId", "auction_id"):
        value = _clean_text(item_info.get(key))
        if value and re.fullmatch(r"\d{6,20}", value):
            return value
    for key in ("itemUrl", "auctionUrl", "snapUrl"):
        item_id = _extract_item_id_from_url(item_info.get(key))
        if item_id:
            return item_id
    return None


def _mi_id_from_item_info(item_info: dict[str, Any]) -> str | None:
    for key in ("itemUrl", "auctionUrl"):
        text = _clean_text(item_info.get(key))
        if not text:
            continue
        if text.startswith("//"):
            text = "https:" + text
        try:
            parsed = urlsplit(text)
            host = (parsed.hostname or "").lower()
            if host != "trade.taobao.com" or parsed.path != "/trade/detail/tradeSnap.htm":
                continue
            values = parse_qs(parsed.query).get("mi_id")
        except Exception:
            values = None
        if values and values[0]:
            return values[0]
    return None


def _resolve_item_id(session, trade_id: str | None, mi_id: str | None = None) -> str | None:
    if not trade_id or not re.fullmatch(r"\d{6,30}", str(trade_id)):
        return None
    params = {"tradeID": str(trade_id), "snapShot": "true"}
    if mi_id:
        params["mi_id"] = mi_id
    try:
        response = session.get(
            TRADE_SNAP_URL,
            params=params,
            headers=_headers(),
            timeout=TIMEOUT,
            allow_redirects=False,
        )
    except Exception:
        return None
    status = _response_status(response)
    headers = getattr(response, "headers", {}) or {}
    if status in (301, 302, 303, 307, 308):
        try:
            location = headers.get("Location") or headers.get("location") or ""
        except Exception:
            location = ""
        if location:
            full = urljoin(TRADE_SNAP_URL, str(location))
            item_id = _extract_item_id_from_url(full)
            if item_id:
                return item_id
    # 个别情况下快照页会返回 200 并在页面脚本里带真实商品链接；只接受可信商品链接，不猜标题。
    url_id = _extract_item_id_from_url(_response_url(response))
    if url_id:
        return url_id
    text = _response_text(response)
    return _item_id_from_snapshot_html(text) or _item_id_from_trusted_urls_in_text(text)


def _sub_order_id(sub_order: object) -> str | None:
    if not isinstance(sub_order, dict):
        return None
    for key in ("idStr", "subOrderId", "sub_order_id", "orderItemId", "id"):
        value = _clean_text(sub_order.get(key))
        if value:
            return value
    return None


def _sub_order_fingerprint(sub: dict[str, Any]) -> str:
    """只比较会影响查单结果的内容，避免无关字段差异被误判为冲突。"""
    return json.dumps(
        {
            "id": _sub_order_id(sub),
            "quantity": sub.get("quantity"),
            "itemInfo": sub.get("itemInfo"),
        },
        ensure_ascii=False,
        sort_keys=True,
        default=str,
    )


def _dedupe_sub_orders(subs: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """按真实子单 ID 去重；同一 ID 内容冲突则拒绝，绝不叠加。"""
    seen: dict[str, str] = {}
    deduped: list[dict[str, Any]] = []
    for sub in subs:
        sid = _sub_order_id(sub)
        if not sid:
            deduped.append(sub)
            continue
        fingerprint = _sub_order_fingerprint(sub)
        if sid in seen:
            if seen[sid] != fingerprint:
                raise LookupUnavailable("千牛订单子单编号重复且内容冲突，无法确认商品，请稍后重试")
            continue
        seen[sid] = fingerprint
        deduped.append(sub)
    return deduped


def _index_sub_orders(subs: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    deduped = _dedupe_sub_orders(subs)
    return {sid: sub for sub in deduped if (sid := _sub_order_id(sub))}


def _merge_sub_orders(
    list_subs: list[dict[str, Any]],
    detail_subs: list[dict[str, Any]],
) -> list[tuple[str | None, dict[str, Any] | None, dict[str, Any] | None]]:
    """只按真实子单 ID 合并列表与详情子单，绝不按数组下标关联。"""
    list_subs = _dedupe_sub_orders(list_subs)
    detail_subs = _dedupe_sub_orders(detail_subs)
    if sum(1 for sub in list_subs if _sub_order_id(sub) is None) > 1:
        raise LookupUnavailable("千牛订单列表子单缺少编号，无法区分重复商品，请稍后重试")
    if sum(1 for sub in detail_subs if _sub_order_id(sub) is None) > 1:
        raise LookupUnavailable("千牛订单详情子单缺少编号，无法区分重复商品，请稍后重试")
    if not list_subs:
        return [(_sub_order_id(sub), None, sub) for sub in detail_subs]
    _index_sub_orders(list_subs)
    detail_by_id = _index_sub_orders(detail_subs)
    list_has_unidentified = any(_sub_order_id(sub) is None for sub in list_subs)
    list_ids = {_sub_order_id(sub) for sub in list_subs}
    list_ids.discard(None)
    merged: list[tuple[str | None, dict[str, Any] | None, dict[str, Any] | None]] = []
    used_detail: set[str] = set()
    for sub in list_subs:
        sid = _sub_order_id(sub)
        detail_sub = detail_by_id.get(sid) if sid else None
        if sid and detail_sub is not None:
            used_detail.add(sid)
        merged.append((sid, sub, detail_sub))
    if list_has_unidentified:
        # 列表子单缺少真实 ID 时无法与详情子单可靠关联；宁可不补详情行，也不能重复返回。
        return merged
    for detail_sub in detail_subs:
        sid = _sub_order_id(detail_sub)
        if not sid or sid in used_detail or sid in list_ids:
            continue
        merged.append((sid, None, detail_sub))
    return merged


def _sub_orders_fully_accounted(
    list_subs: list[dict[str, Any]],
    detail_subs: list[dict[str, Any]],
    merged: list[tuple[str | None, dict[str, Any] | None, dict[str, Any] | None]],
) -> bool:
    """确认原始列表与详情的每条去重子单都被合并结果完整覆盖且可核实。"""
    deduped_list = _dedupe_sub_orders(list_subs)
    deduped_detail = _dedupe_sub_orders(detail_subs)
    if any(_sub_order_id(sub) is None for sub in deduped_list) or any(
        _sub_order_id(sub) is None for sub in deduped_detail
    ):
        return False
    merged_list = [sub for _, sub, _ in merged if sub is not None]
    merged_detail = [detail_sub for _, _, detail_sub in merged if detail_sub is not None]
    if len(merged_list) != len(deduped_list) or len(merged_detail) != len(deduped_detail):
        return False
    return (
        {id(sub) for sub in merged_list} == {id(sub) for sub in deduped_list}
        and {id(sub) for sub in merged_detail} == {id(sub) for sub in deduped_detail}
    )


def _seller_nick_from_order(order: dict[str, Any]) -> str | None:
    seller = order.get("seller")
    if isinstance(seller, dict):
        nick = _clean_text(seller.get("nick"))
        if nick:
            return nick
    for key in ("sellerNick", "seller_nick"):
        nick = _clean_text(order.get(key))
        if nick:
            return nick
    return None


def _quantity_units(sub: dict[str, Any] | None) -> int | None:
    if not isinstance(sub, dict):
        return None
    return _parse_units(sub.get("quantity"))


def _consensus_value(values: list[object]) -> object:
    """只在所有子单都给出相同非空值时保留字段，否则留空供人工核对。"""
    if not values:
        return None
    first = values[0]
    if first is None:
        return None
    if all(value is not None and value == first for value in values):
        return first
    return None


def _consolidate_same_item_items(
    items: list[dict[str, Any]],
    actual_fee: int | float | None,
    *,
    amount_conflict: bool,
) -> list[dict[str, Any]]:
    """同一父单下所有去重子单都指向同一可信商品时，合并成一行。

    父单实付只放在合并后的这一行一次，不按数量或子单价格估算分摊；
    不同商品、缺少可信商品 ID、子单未完整核实或存在金额冲突时保持原样，金额留空。
    """
    if len(items) < 2 or amount_conflict:
        return items
    item_ids = [item.get("item_id") for item in items]
    if any(
        not isinstance(item_id, str) or not re.fullmatch(r"\d{6,20}", item_id)
        for item_id in item_ids
    ):
        return items
    if len(set(item_ids)) != 1:
        return items
    units_values = [item.get("units") for item in items]
    if any(not isinstance(units, int) or isinstance(units, bool) or units < 1 for units in units_values):
        units = None
    else:
        units = sum(units_values)
    return [{
        "item_id": item_ids[0],
        "title": _consensus_value([item.get("title") for item in items]),
        "sku": _consensus_value([item.get("sku") for item in items]),
        "paid_at": _consensus_value([item.get("paid_at") for item in items]),
        "amount": actual_fee,
        "units": units,
    }]


def _build_lookup_result(
    shop: str,
    order_id: str,
    order: dict[str, Any],
    main_order: dict[str, Any],
    order_bar: object,
    resolve_item_id: Callable[[str, dict[str, Any], dict[str, Any]], str | None],
    *,
    include_buyer_tag: bool = False,
) -> dict[str, Any]:
    """把实时/页面快照的列表与详情统一校验、去重、汇总成补单预览字段。"""
    list_order_ids = _order_ids_of(order)
    if not list_order_ids:
        raise LookupUnavailable("千牛订单列表缺少订单号，无法确认订单归属，请稍后重试")
    if any(list_order_id != order_id for list_order_id in list_order_ids):
        raise OrderIdentityError("订单列表与查询订单号不一致，请确认订单号后重试")
    list_seller = _seller_nick_from_order(order)
    if list_seller and list_seller != shop:
        raise OrderIdentityError(
            f"当前千牛登录店铺为「{list_seller}」，与所选店铺「{shop}」不一致，请切换店铺后重试"
        )
    _verify_detail_identity(main_order, shop, order_id)
    buyer_tag = _buyer_tag_for(order, main_order, shop) if include_buyer_tag else None
    list_subs = order.get("subOrders")
    detail_subs = main_order.get("subOrders")
    if not isinstance(list_subs, list) or not isinstance(detail_subs, list):
        raise LookupUnavailable("千牛订单子单返回格式异常，请稍后重试")
    if any(not isinstance(sub, dict) for sub in list_subs) or any(
        not isinstance(sub, dict) for sub in detail_subs
    ):
        raise LookupUnavailable("千牛订单子单返回格式异常，请稍后重试")
    paid_at = _extract_paid_at(main_order, order_bar, order)
    if paid_at is None:
        # 没有真实已付款时间（或明确待付/时间冲突）时，不返回可登记商品行。
        result: dict[str, Any] = {"shop": shop, "order_id": order_id, "items": []}
        if buyer_tag is not None:
            result["buyer_tag"] = buyer_tag
        return result
    pay_info = order.get("payInfo")
    list_fee = _parse_amount(pay_info.get("actualFee")) if isinstance(pay_info, dict) else None
    detail_pay_info = main_order.get("payInfo")
    detail_fee = (
        _parse_amount(detail_pay_info.get("actualFee"))
        if isinstance(detail_pay_info, dict)
        else None
    )
    fee_conflict = list_fee is not None and detail_fee is not None and list_fee != detail_fee
    actual_fee = None if fee_conflict else (list_fee if list_fee is not None else detail_fee)
    merged = _merge_sub_orders(list_subs, detail_subs)
    fee_attributable = _sub_orders_fully_accounted(list_subs, detail_subs, merged)
    representative_subs = [
        sub if sub is not None else (detail_sub if detail_sub is not None else {})
        for _, sub, detail_sub in merged
    ]
    items: list[dict[str, Any]] = []
    for sid, sub, detail_sub in merged:
        item_info = sub.get("itemInfo") if isinstance(sub, dict) and isinstance(sub.get("itemInfo"), dict) else {}
        detail_info = (
            detail_sub.get("itemInfo")
            if isinstance(detail_sub, dict) and isinstance(detail_sub.get("itemInfo"), dict)
            else {}
        )
        title = _clean_text(item_info.get("title")) or _clean_text(detail_info.get("title"))
        sku = _extract_sku(item_info) or _extract_sku(detail_info)
        list_item_id = _direct_item_id(item_info)
        detail_item_id = _direct_item_id(detail_info)
        if list_item_id and detail_item_id and list_item_id != detail_item_id:
            item_id = None
            item_id_conflict = True
            fee_attributable = False
        else:
            item_id = detail_item_id or list_item_id
            item_id_conflict = False
        if not item_id and sid and not item_id_conflict:
            resolved = resolve_item_id(sid, detail_info, item_info)
            if resolved and re.fullmatch(r"\d{6,20}", str(resolved)):
                item_id = str(resolved)
        list_units = _quantity_units(sub)
        detail_units = _quantity_units(detail_sub)
        units = list_units if list_units is not None else detail_units
        items.append({
            "item_id": item_id,
            "title": title,
            "sku": sku,
            "paid_at": paid_at,
            "amount": None,
            "units": units,
        })
    effective_fee = actual_fee if fee_attributable else None
    amounts = _allocate_amounts(effective_fee, representative_subs)
    for index, item in enumerate(items):
        item["amount"] = amounts[index] if index < len(amounts) else None
    items = _consolidate_same_item_items(
        items,
        effective_fee,
        amount_conflict=fee_conflict or not fee_attributable,
    )
    result = {"shop": shop, "order_id": order_id, "items": items}
    if buyer_tag is not None:
        result["buyer_tag"] = buyer_tag
    return result


def _lookup_live(db_path: object, shop: str, order_id: str) -> dict[str, Any] | None:
    try:
        session = _open_session(db_path)
    except _NeedSubprocess:
        if os.environ.get("MIAO_QIANNIU_IN_SUBPROCESS") == "1":
            raise _LiveUnavailable("未检测到可用的千牛登录读取组件，请先在 Chrome 打开千牛并登录后重试") from None
        return _lookup_live_via_subprocess(db_path, shop, order_id)
    try:
        order = _find_live_order(session, order_id)
        if order is None:
            return None
        detail = _fetch_order_detail(session, order_id)
        main_order = detail.get("mainOrder")
        if not isinstance(main_order, dict):
            raise _LiveUnavailable("千牛订单详情返回异常，请稍后重试")
        def resolve_item_id(
            sid: str,
            detail_info: dict[str, Any],
            item_info: dict[str, Any],
        ) -> str | None:
            return _resolve_item_id(
                session,
                sid,
                _mi_id_from_item_info(detail_info) or _mi_id_from_item_info(item_info),
            )

        return _build_lookup_result(
            shop,
            order_id,
            order,
            main_order,
            detail.get("orderBar"),
            resolve_item_id,
            include_buyer_tag=True,
        )
    finally:
        close = getattr(session, "close", None)
        if callable(close):
            try:
                close()
            except Exception:
                pass


def _lookup_live_via_subprocess(db_path: object, shop: str, order_id: str) -> dict[str, Any] | None:
    """Mac 服务进程没有 browser_cookie3 时，借 alimama 的 uv 依赖环境查询。

    子进程只输出最终订单字段；cookie 只在子进程内存里用于向淘宝发请求，不导出到父进程。
    """
    launcher = ALIMAMA_ROOT / "scripts" / "tb.sh"
    if not launcher.is_file():
        raise _LiveUnavailable("未检测到可用的千牛登录读取组件，请先在 Chrome 打开千牛并登录后重试")
    uv = shutil.which("uv")
    if not uv:
        for candidate in ("~/.local/bin/uv", "~/.cargo/bin/uv", "/opt/homebrew/bin/uv", "/usr/local/bin/uv"):
            path = Path(candidate).expanduser()
            if path.is_file():
                uv = str(path)
                break
    if not uv:
        raise _LiveUnavailable("未找到 uv，无法读取 Chrome 的千牛登录；请先在 Chrome 登录千牛或配置本地导出文件")
    script = (
        "import json, sys\n"
        "from miao.qianniu_orders import (\n"
        "    LookupUnavailable, OrderIdentityError, OrderNotFound, _lookup_live,\n"
        ")\n"
        "try:\n"
        "    result = _lookup_live(sys.argv[1], sys.argv[2], sys.argv[3])\n"
        "    sys.stdout.write(json.dumps({'result': result}, ensure_ascii=False))\n"
        "except OrderIdentityError as exc:\n"
        "    sys.stdout.write(json.dumps({'identity_error': str(exc)}, ensure_ascii=False))\n"
        "except OrderNotFound as exc:\n"
        "    sys.stdout.write(json.dumps({'not_found_error': str(exc)}, ensure_ascii=False))\n"
        "except LookupUnavailable as exc:\n"
        "    sys.stdout.write(json.dumps({'unavailable_error': str(exc)}, ensure_ascii=False))\n"
        "except ValueError as exc:\n"
        "    sys.stdout.write(json.dumps({'invalid_error': str(exc)}, ensure_ascii=False))\n"
        "except Exception:\n"
        "    sys.stdout.write(json.dumps({'unavailable_error': '千牛订单查询失败，请稍后重试'}, ensure_ascii=False))\n"
    )
    repo_root = str(Path(__file__).resolve().parent.parent)
    env = dict(os.environ)
    existing = env.get("PYTHONPATH", "")
    env["PYTHONPATH"] = repo_root + (os.pathsep + existing if existing else "")
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    env["MIAO_QIANNIU_IN_SUBPROCESS"] = "1"
    env[_BUYER_TAG_KEY_ENV] = _buyer_tag_key().hex()
    command = [
        uv, "run", "-q", "--no-project", "--offline",
        "--python", "3.12",
        "--with", "browser-cookie3", "--with", "curl-cffi",
        "python", "-c", script, str(db_path or ""), shop, order_id,
    ]
    try:
        completed = subprocess.run(
            command,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=45,
            env=env,
            cwd=str(ALIMAMA_ROOT),
        )
    except Exception:
        raise _LiveUnavailable("读取千牛登录超时或失败，请稍后重试") from None
    if completed.returncode != 0:
        raise _LiveUnavailable("读取千牛登录失败，请先在 Chrome 打开千牛并登录后重试")
    try:
        payload = json.loads((completed.stdout or "").strip())
    except Exception:
        raise _LiveUnavailable("千牛订单查询返回异常，请稍后重试") from None
    if not isinstance(payload, dict):
        raise _LiveUnavailable("千牛订单查询返回异常，请稍后重试")
    if payload.get("identity_error"):
        raise OrderIdentityError(str(payload["identity_error"]))
    if payload.get("not_found_error"):
        raise OrderNotFound(str(payload["not_found_error"]))
    if payload.get("unavailable_error"):
        raise LookupUnavailable(str(payload["unavailable_error"]))
    if payload.get("invalid_error"):
        raise ValueError(str(payload["invalid_error"]))
    # 兼容旧子进程返回的 error 字段，按不可用处理。
    if payload.get("error"):
        raise LookupUnavailable(str(payload["error"]))
    result = payload.get("result")
    return result if isinstance(result, dict) else None


# ---------------------------------------------------------------------------
# 本地导出文件后备
# ---------------------------------------------------------------------------

def _norm_header(value: object) -> str:
    text = str(value or "").replace("\ufeff", "").strip().lower()
    return re.sub(r"[^0-9a-z\u4e00-\u9fff]+", "", text)


_ORDER_KEYS = (
    "订单编号", "订单号", "订单id", "主订单编号", "订单号码", "交易订单号", "orderid",
)
_SUB_ORDER_KEYS = (
    "子订单编号", "子订单号", "子单编号", "子单号", "子订单id", "子单id",
    "suborderid", "sub_order_id", "orderitemid",
)
_ITEM_KEYS = (
    "商品id", "宝贝id", "商品编号", "宝贝编号", "itemid", "商品id号", "宝贝id号",
)
_LINK_KEYS = ("宝贝链接", "商品链接", "itemurl", "商品url")
_TITLE_KEYS = ("宝贝标题", "商品标题", "标题", "商品名称", "宝贝名称", "title")
_SKU_KEYS = ("商品规格", "sku", "skuname", "规格", "销售属性", "商品属性", "sku名称")
_SKU_EXTRA_KEYS = ("颜色分类", "尺码", "颜色", "尺寸")
_PAID_KEYS = ("付款时间", "支付时间", "付款日期", "paidat", "paymenttime", "paytime")
_ITEM_AMOUNT_KEYS = (
    "商品实付金额", "商品实付", "单品实付金额", "单品实付",
    "子单实付金额", "子单实付", "itemamount",
)
_AMOUNT_KEYS = (
    "买家实付金额", "买家实付", "用户实付", "实付款", "实付金额", "支付金额",
    "订单实付金额", "成交金额", "订单金额", "订单总额", "商家实收", "amount",
)
_UNITS_KEYS = ("购买数量", "宝贝数量", "数量", "件数", "商品数量", "units", "quantity", "num")
_SHOP_KEYS = ("店铺名称", "店铺名", "卖家店铺名称", "卖家店铺", "店铺", "shop", "shopname")


def _first_value(row: dict[str, str], keys: Iterable[str]) -> str | None:
    for key in keys:
        value = row.get(key)
        if isinstance(value, str):
            text = value.strip()
            if text:
                return text
    return None


def _export_sku(row: dict[str, str]) -> str | None:
    value = _first_value(row, _SKU_KEYS)
    if value:
        return value
    values: list[str] = []
    for key in _SKU_EXTRA_KEYS:
        text = _first_value(row, (key,))
        if text and text not in values:
            values.append(text)
    return "; ".join(values) if values else None


def _export_item(row: dict[str, str], *, allow_order_amount: bool = False) -> dict[str, Any]:
    item_id = _first_value(row, _ITEM_KEYS)
    if item_id:
        text = item_id.strip().strip("'\"")
        if text.startswith("="):
            text = text[1:].strip().strip("'\"")
        if re.fullmatch(r"\d+\.0+", text):
            text = text.split(".", 1)[0]
        if not re.fullmatch(r"\d{6,20}", text):
            text = _extract_item_id_from_url(text) or ""
        item_id = text if re.fullmatch(r"\d{6,20}", text) else None
    if not item_id:
        link = _first_value(row, _LINK_KEYS)
        item_id = _extract_item_id_from_url(link) if link else None
    amount_text = _first_value(row, _ITEM_AMOUNT_KEYS)
    if amount_text is None and allow_order_amount:
        amount_text = _first_value(row, _AMOUNT_KEYS)
    return {
        "item_id": item_id,
        "title": _first_value(row, _TITLE_KEYS),
        "sku": _export_sku(row),
        "paid_at": _format_beijing_minute(_first_value(row, _PAID_KEYS)),
        "amount": _parse_amount(amount_text),
        "units": _parse_units(_first_value(row, _UNITS_KEYS)),
    }


def _normalized_row(headers: list[object], values: list[object]) -> dict[str, str]:
    row: dict[str, str] = {}
    for index, header in enumerate(headers):
        key = _norm_header(header)
        if not key:
            continue
        value = values[index] if index < len(values) else ""
        text = "" if value is None else str(value).strip()
        if key not in row or (not row[key] and text):
            row[key] = text
    return row


def _iter_csv_rows(path: Path) -> Iterable[dict[str, str]]:
    raw = path.read_bytes()
    text: str | None = None
    for encoding in ("utf-8-sig", "gb18030"):
        try:
            text = raw.decode(encoding)
            break
        except UnicodeDecodeError:
            continue
    if text is None:
        return
    sample = text[:4096]
    delimiter = "\t" if path.suffix.lower() == ".tsv" else ","
    try:
        dialect = csv.Sniffer().sniff(sample, delimiters=",\t;")
        delimiter = dialect.delimiter
    except csv.Error:
        pass
    reader = csv.reader(io.StringIO(text), delimiter=delimiter)
    try:
        headers = next(reader)
    except StopIteration:
        return
    for values in reader:
        if not any(str(v or "").strip() for v in values):
            continue
        yield _normalized_row(headers, values)


def _iter_xlsx_rows(path: Path) -> Iterable[dict[str, str]]:
    try:
        import openpyxl  # type: ignore
    except Exception:
        return
    try:
        workbook = openpyxl.load_workbook(path, read_only=True, data_only=True)
    except Exception:
        return
    try:
        for sheet in workbook.worksheets:
            rows = sheet.iter_rows(values_only=True)
            try:
                headers = list(next(rows))
            except StopIteration:
                continue
            for values in rows:
                if not any(v is not None and str(v).strip() for v in values):
                    continue
                yield _normalized_row(headers, list(values))
    finally:
        try:
            workbook.close()
        except Exception:
            pass


def _iter_xls_rows(path: Path) -> Iterable[dict[str, str]]:
    try:
        import xlrd  # type: ignore
    except Exception:
        return
    try:
        workbook = xlrd.open_workbook(str(path), on_demand=True)
    except Exception:
        return
    try:
        for sheet in workbook.sheets():
            if sheet.nrows == 0:
                continue
            headers = [sheet.cell_value(0, col) for col in range(sheet.ncols)]
            for row_index in range(1, sheet.nrows):
                values = [sheet.cell_value(row_index, col) for col in range(sheet.ncols)]
                if not any(str(v or "").strip() for v in values):
                    continue
                yield _normalized_row(headers, values)
    finally:
        try:
            workbook.release_resources()
        except Exception:
            pass


def _iter_export_rows(path: Path) -> Iterable[dict[str, str]]:
    suffix = path.suffix.lower()
    if suffix in (".csv", ".tsv", ".txt"):
        yield from _iter_csv_rows(path)
    elif suffix == ".xlsx":
        yield from _iter_xlsx_rows(path)
    elif suffix == ".xls":
        yield from _iter_xls_rows(path)


def _export_paths(db_path: object) -> list[Path]:
    raw = (
        os.environ.get("MIAO_QIANNIU_ORDER_EXPORT")
        or os.environ.get("MIAO_QIANNIU_EXPORT_FILE")
        or os.environ.get("MIAO_QIANNIU_EXPORT_DIR")
        or ""
    ).strip()
    roots: list[Path] = []
    if raw:
        parts = [p.strip() for p in re.split(r"[\n" + re.escape(os.pathsep) + r"]", raw) if p.strip()]
        for part in parts:
            path = Path(part).expanduser()
            if path.is_file():
                roots.append(path)
            elif path.is_dir():
                roots.extend(_supported_export_files(path))
    else:
        if db_path and str(db_path) != ":memory:":
            try:
                base = Path(db_path).expanduser().resolve().parent
            except Exception:
                base = None
            if base is not None:
                candidate = base / "qianniu_exports"
                if candidate.is_dir():
                    roots.extend(_supported_export_files(candidate))
    # 去重，保持顺序
    seen: set[str] = set()
    paths: list[Path] = []
    for path in roots:
        key = str(path)
        if key not in seen:
            seen.add(key)
            paths.append(path)
    return paths


def _supported_export_files(directory: Path) -> list[Path]:
    try:
        files = [
            p for p in directory.iterdir()
            if p.is_file() and p.suffix.lower() in (".csv", ".tsv", ".txt", ".xlsx", ".xls", ".json")
        ]
    except OSError:
        return []
    def _mtime(path: Path) -> float:
        try:
            return path.stat().st_mtime
        except OSError:
            return 0.0

    files.sort(key=_mtime, reverse=True)
    return files[:50]


def _export_row_sub_order_id(row: dict[str, str]) -> str | None:
    return _first_value(row, _SUB_ORDER_KEYS)


def _export_row_fingerprint(row: dict[str, str]) -> tuple[str, ...]:
    return (
        _first_value(row, _ORDER_KEYS) or "",
        _first_value(row, _SHOP_KEYS) or "",
        _first_value(row, _ITEM_KEYS) or "",
        _first_value(row, _LINK_KEYS) or "",
        _first_value(row, _TITLE_KEYS) or "",
        _export_sku(row) or "",
        _first_value(row, _PAID_KEYS) or "",
        _first_value(row, _ITEM_AMOUNT_KEYS) or "",
        _first_value(row, _AMOUNT_KEYS) or "",
        _first_value(row, _UNITS_KEYS) or "",
    )


def _dedupe_export_rows(rows: list[dict[str, str]]) -> list[dict[str, str]]:
    """按子订单编号去重；同编号内容冲突拒绝，无法区分的完全相同行不重复叠加。"""
    seen_by_sid: dict[str, tuple[str, ...]] = {}
    seen_without_sid: set[tuple[str, ...]] = set()
    deduped: list[dict[str, str]] = []
    for row in rows:
        sid = _export_row_sub_order_id(row)
        fingerprint = _export_row_fingerprint(row)
        if sid:
            if sid in seen_by_sid:
                if seen_by_sid[sid] != fingerprint:
                    raise LookupUnavailable("导出文件子订单编号重复且内容不一致，无法确认商品，请重新导出")
                continue
            seen_by_sid[sid] = fingerprint
        else:
            if fingerprint in seen_without_sid:
                continue
            seen_without_sid.add(fingerprint)
        deduped.append(row)
    return deduped


_MAX_PAGE_IMPORT_BYTES = 2 * 1024 * 1024


def _validate_page_import_payload(payload: object) -> dict[str, Any]:
    """校验已解析的页面快照根字段；文件导入与内存预览共用同一套严格规则。"""
    if not isinstance(payload, dict) or payload.get("schema") != PAGE_IMPORT_SCHEMA:
        raise LookupUnavailable("千牛页面导入文件格式无法识别，请重新生成")
    if not isinstance(payload.get("order_id"), str) or not payload["order_id"].strip():
        raise LookupUnavailable("千牛页面导入文件缺少订单号，请重新生成")
    if not isinstance(payload.get("shop"), str) or not payload["shop"].strip():
        raise LookupUnavailable("千牛页面导入文件缺少店铺信息，无法确认订单归属，请重新生成")
    return payload


def _read_page_import(path: Path) -> dict[str, Any]:
    try:
        size = path.stat().st_size
    except OSError:
        raise LookupUnavailable("千牛页面导入文件无法读取，请重新生成") from None
    if size <= 0 or size > _MAX_PAGE_IMPORT_BYTES:
        raise LookupUnavailable("千牛页面导入文件为空或过大，请重新生成")
    try:
        payload = json.loads(path.read_text(encoding="utf-8-sig"))
    except Exception:
        raise LookupUnavailable("千牛页面导入文件格式无法识别，请重新生成") from None
    return _validate_page_import_payload(payload)


def _lookup_page_import(payload: dict[str, Any], shop: str, order_id: str) -> dict[str, Any] | None:
    root_order = _clean_text(payload.get("order_id"))
    if root_order != order_id:
        return None
    root_shop = _clean_text(payload.get("shop"))
    if not root_shop:
        raise LookupUnavailable("千牛页面导入文件缺少店铺信息，无法确认订单归属，请重新生成")
    if root_shop != shop:
        raise OrderIdentityError("页面导入快照属于其他店铺，与所选店铺不一致，请切换店铺后重试")
    order = payload.get("order")
    detail = payload.get("detail")
    if not isinstance(order, dict) or not isinstance(detail, dict):
        raise LookupUnavailable("千牛页面导入文件格式无法识别，请重新生成")
    main_order = detail.get("mainOrder")
    if not isinstance(main_order, dict):
        raise LookupUnavailable("千牛页面导入文件缺少订单详情，请重新生成")
    snapshots = payload.get("snapshots")
    if snapshots is None:
        snapshots = {}
    if not isinstance(snapshots, dict):
        raise LookupUnavailable("千牛页面导入文件格式无法识别，请重新生成")

    def verified_snapshot_item_id(sid: str) -> str | None:
        raw = snapshots.get(sid)
        if raw is None:
            return None
        if not isinstance(raw, dict):
            raise LookupUnavailable(
                "千牛页面导入快照缺少可信的商品归属验证，请重新在千牛页面生成快照"
            )
        item_id = _clean_text(raw.get("item_id") if "item_id" in raw else raw.get("itemId"))
        trade_id = _clean_text(
            raw.get("trade_id")
            if "trade_id" in raw
            else raw.get("tradeId")
            if "tradeId" in raw
            else raw.get("tradeID")
        )
        source = _clean_text(raw.get("source"))
        snapshot_order = _clean_text(
            raw.get("order_id") if "order_id" in raw else raw.get("orderId")
        )
        if (
            not item_id
            or not re.fullmatch(r"\d{6,20}", item_id)
            or trade_id != sid
            or (source is not None and source != "itemSnapDO")
            or (("order_id" in raw or "orderId" in raw) and snapshot_order != order_id)
        ):
            raise LookupUnavailable(
                "千牛页面导入快照缺少可信的商品归属验证，请重新在千牛页面生成快照"
            )
        return item_id

    for sid, raw in snapshots.items():
        if not isinstance(sid, str) or not sid:
            raise LookupUnavailable("千牛页面导入文件格式无法识别，请重新生成")
        verified_snapshot_item_id(sid)

    def resolve_item_id(
        sid: str,
        detail_info: dict[str, Any],
        item_info: dict[str, Any],
    ) -> str | None:
        # 导入快照只接受带明确子单/订单归属验证的数字商品 ID；绝不根据 URL 再发请求。
        return verified_snapshot_item_id(sid)

    return _build_lookup_result(
        shop,
        order_id,
        order,
        main_order,
        detail.get("orderBar"),
        resolve_item_id,
    )


def preview_snapshot(shop: str, order_id: str, snapshot: dict[str, Any]) -> dict[str, Any]:
    """校验并预览已解析的千牛页面导入快照，返回与 ``lookup_order`` 相同的结构。

    只做内存校验：不访问网络、不读取或写入文件、不打开数据库。
    根 schema、店铺/订单号、详情店铺/订单号、付款时间、金额和子单去重规则
    与页面 JSON 导入分支完全一致。
    """
    clean_shop = _validate_shop(shop)
    clean_order = _validate_order_id(order_id)
    payload = _validate_page_import_payload(snapshot)
    if _clean_text(payload.get("order_id")) != clean_order:
        raise OrderIdentityError("页面导入快照属于其他订单，与当前订单不一致，请重新生成")
    result = _lookup_page_import(payload, clean_shop, clean_order)
    if result is None:
        raise OrderIdentityError("页面导入快照属于其他订单，与当前订单不一致，请重新生成")
    return result


def _lookup_export(db_path: object, shop: str, order_id: str) -> dict[str, Any] | None:
    paths = _export_paths(db_path)
    if not paths:
        return None
    valid_files = 0
    unverified = False
    invalid_files = 0
    invalid_import_files = 0
    for path in paths:
        if path.suffix.lower() == ".json":
            try:
                payload = _read_page_import(path)
            except LookupUnavailable:
                invalid_files += 1
                invalid_import_files += 1
                continue
            valid_files += 1
            if _clean_text(payload.get("order_id")) != order_id:
                continue
            page_result = _lookup_page_import(payload, shop, order_id)
            if page_result is not None:
                return page_result
            continue
        try:
            rows = list(_iter_export_rows(path))
        except Exception:
            invalid_files += 1
            continue
        if not rows:
            invalid_files += 1
            continue
        if not any(any(key in row for key in _ORDER_KEYS) for row in rows):
            invalid_files += 1
            continue
        valid_files += 1
        matched_rows: list[dict[str, str]] = []
        file_unverified = False
        for row in rows:
            row_order_id = _first_value(row, _ORDER_KEYS)
            if not row_order_id or row_order_id != order_id:
                continue
            row_shop = _first_value(row, _SHOP_KEYS)
            if not row_shop:
                file_unverified = True
                continue
            if row_shop != shop:
                raise OrderIdentityError("订单属于其他店铺，与所选店铺不一致，请切换店铺后重试")
            matched_rows.append(row)
        if file_unverified:
            unverified = True
            continue
        if not matched_rows:
            continue
        if not any(any(key in row for key in _PAID_KEYS) for row in matched_rows):
            raise LookupUnavailable("导出文件缺少付款时间列，无法确认是否已付款")
        matched_rows = _dedupe_export_rows(matched_rows)
        allow_order_amount = len(matched_rows) == 1
        entries: list[tuple[str | None, dict[str, Any]]] = []
        for row in matched_rows:
            item = _export_item(row, allow_order_amount=allow_order_amount)
            if item["paid_at"] is None:
                # 未付款或付款时间无效的行不能成为可登记项。
                continue
            entries.append((_export_row_sub_order_id(row), item))
        # 同一商品出现多行时，必须能由不同子订单编号证明它们是不同子单；
        # 缺编号的重复行无法区分，宁可不返回，也不能让补单层把数量/金额叠加。
        by_item: dict[str, list[str | None]] = {}
        for sid, item in entries:
            item_id = item["item_id"]
            if item_id is None:
                continue
            by_item.setdefault(str(item_id), []).append(sid)
        for sids in by_item.values():
            if len(sids) > 1 and any(not sid for sid in sids):
                raise LookupUnavailable("导出文件缺少子订单编号，且同一商品出现多行，无法确认是否重复，请重新导出")
        missing_item_sids = [sid for sid, item in entries if item["item_id"] is None]
        if len(missing_item_sids) > 1 and any(not sid for sid in missing_item_sids):
            raise LookupUnavailable("导出文件缺少子订单编号，且存在多行无法识别商品，无法确认是否重复，请重新导出")
        return {
            "shop": shop,
            "order_id": order_id,
            "items": [item for _, item in entries],
        }
    if unverified:
        raise LookupUnavailable("导出文件缺少店铺信息，无法确认订单归属，请稍后重试")
    if valid_files == 0 and invalid_files:
        if invalid_import_files == invalid_files:
            raise LookupUnavailable("千牛页面导入文件格式无法识别，请重新在千牛页面生成快照")
        raise LookupUnavailable("导出文件格式无法识别，请确认是千牛已卖出订单导出")
    return None


def lookup_order(db_path, shop: str, order_id: str) -> dict[str, Any]:
    """只读查询一笔千牛已卖出订单，返回补单预览所需字段。

    返回 ``{"shop", "order_id", "items": [{item_id, title, sku, paid_at, amount, units}]}``。
    查不到订单抛出同时属于 ``ValueError`` 与 ``LookupError`` 的 ``OrderNotFound``；
    店铺或订单号身份不一致抛出 ``OrderIdentityError``（也是 ``ValueError``，供补单层映射 409）；
    输入非法抛出 ``ValueError``；其他不可用或未知响应抛出带中文友好提示的
    ``LookupUnavailable``（``RuntimeError``）。
    绝不写数据库、绝不自动登记补单。
    """
    clean_shop = _validate_shop(shop)
    clean_order = _validate_order_id(order_id)
    live_error: str | None = None
    live_not_found: str | None = None
    export_error: str | None = None
    result: dict[str, Any] | None = None
    try:
        result = _lookup_live(db_path, clean_shop, clean_order)
    except OrderIdentityError:
        # 店铺/订单身份冲突必须保留类型，交给补单层映射为 409，不能悄悄用导出文件掩盖。
        raise
    except _LiveUnavailable as exc:
        live_error = str(exc)
    except OrderNotFound as exc:
        live_not_found = str(exc)
    except ValueError as exc:
        # 非法输入必须保留 ValueError，不能被当成“服务不可用”。
        raise ValueError(str(exc)) from None
    except Exception:
        # 不把底层异常（可能含请求细节）直接暴露给调用方。
        live_error = "千牛订单查询失败，请稍后重试"
    if result is not None:
        return result
    try:
        exported = _lookup_export(db_path, clean_shop, clean_order)
    except OrderIdentityError:
        raise
    except LookupUnavailable as exc:
        export_error = str(exc)
        exported = None
    except Exception:
        export_error = "导出文件读取失败，请稍后重试"
        exported = None
    if exported is not None:
        return exported
    if live_error and export_error:
        raise LookupUnavailable(f"{live_error}；{export_error}")
    if live_error:
        raise LookupUnavailable(
            f"{live_error}；也可在已登录千牛已卖出订单页使用受限导入书签生成快照后重试"
        )
    if export_error:
        raise LookupUnavailable(export_error)
    if live_not_found:
        raise OrderNotFound(live_not_found)
    raise OrderNotFound(f"未找到订单 {clean_order}，请确认订单号和店铺是否正确")
