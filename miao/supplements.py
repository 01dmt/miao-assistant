"""关注商品补单登记：存储、校验与查询。"""
from __future__ import annotations

from datetime import datetime
from decimal import Decimal, InvalidOperation
import importlib
import math
import re
import sqlite3
from typing import Any
import uuid

from .config import CN
from .db import immediate_transaction, write_connection
from .schema import ensure_miao_schema

_PAID_AT_RE = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}")
_LOOKUP_PAID_AT_RE = re.compile(
    r"\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}(?::\d{2}(?:\.\d{1,6})?)?(?:Z|[+-]\d{2}:?\d{2})?"
)
MAX_AMOUNT = 100_000_000
MAX_UNITS = 1_000_000
MAX_LOOKUP_KEY = 200
CHANNELS = ("none", "ztc", "search")
DEFAULT_CHANNEL = "none"
_LOOKUP_SENSITIVE_RE = re.compile(
    r"(?i)token|cookie|authorization|password|passwd|secret|buyer|nick|phone|mobile|address|"
    r"买家|昵称|手机|电话|地址|隐私|https?://"
)


class _LazyQianniuOrders:
    """Import the separately supplied Qianniu adapter only when lookup is used."""

    def lookup_order(self, db_path, shop: str, order_id: str):
        module = importlib.import_module(f"{__package__}.qianniu_orders")
        return module.lookup_order(db_path, shop, order_id)


# The Qianniu order adapter is supplied separately. Keep imports lazy/tolerant so
# the supplement storage feature keeps working when the adapter is absent.
try:
    from . import qianniu_orders
except Exception:  # pragma: no cover - adapter is optional at import time
    qianniu_orders = _LazyQianniuOrders()
try:
    from . import qianniu_page_import
except Exception:  # pragma: no cover - page import tool is optional at import time
    qianniu_page_import = None


class LookupShopMismatch(ValueError):
    """The adapter returned an order that does not match the requested shop/order."""


class LookupUnavailable(RuntimeError):
    """Qianniu lookup adapter is missing or failed; only a safe message is exposed."""


def _safe_lookup_error(exc: BaseException, fallback: str) -> str:
    """Keep adapter error text useful while never echoing credentials/privacy."""
    text = str(exc).strip()
    if not text or len(text) > 200:
        return fallback
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in text):
        return fallback
    if _LOOKUP_SENSITIVE_RE.search(text):
        return fallback
    return text


def safe_lookup_error(exc: BaseException, fallback: str) -> str:
    return _safe_lookup_error(exc, fallback)


def _order_identity_error_types(adapter: object | None = None) -> tuple[type[BaseException], ...]:
    candidates: list[object] = []
    if adapter is not None:
        candidates.append(getattr(adapter, "OrderIdentityError", None))
    candidates.append(getattr(qianniu_orders, "OrderIdentityError", None))
    try:
        module = importlib.import_module(f"{__package__}.qianniu_orders")
    except Exception:
        module = None
    if module is not None:
        candidates.append(getattr(module, "OrderIdentityError", None))
    return tuple(cls for cls in candidates if isinstance(cls, type))


def is_order_identity_error(exc: BaseException, adapter: object | None = None) -> bool:
    """Return True for adapter shop/order identity conflicts (mapped to 409)."""
    if isinstance(exc, LookupShopMismatch):
        return True
    if isinstance(exc, ValueError) and type(exc).__name__ == "OrderIdentityError":
        return True
    return any(isinstance(exc, cls) for cls in _order_identity_error_types(adapter))


def _text(payload: dict[str, Any], key: str) -> str:
    value = payload.get(key)
    if not isinstance(value, str):
        raise ValueError(f"{key} 必须为字符串")
    value = value.strip()
    if not value:
        raise ValueError(f"{key} 不能为空")
    return value


def _paid_at(payload: dict[str, Any]) -> str:
    value = payload.get("paid_at")
    if not isinstance(value, str) or not _PAID_AT_RE.fullmatch(value):
        raise ValueError("paid_at 必须为北京时间 YYYY-MM-DDTHH:mm")
    try:
        datetime.strptime(value, "%Y-%m-%dT%H:%M")
    except ValueError:
        raise ValueError("paid_at 不是有效的北京时间") from None
    return value


def _amount(payload: dict[str, Any]) -> int | float:
    value = payload.get("amount")
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError("amount 必须为数字")
    if value < 0 or (isinstance(value, float) and not math.isfinite(value)):
        raise ValueError("amount 必须为非负有限数字")
    if value > MAX_AMOUNT:
        raise ValueError(f"amount 不能超过 {MAX_AMOUNT}")
    return value


def _integer(
    payload: dict[str, Any], key: str, *, minimum: int | None = None, maximum: int | None = None,
) -> int:
    value = payload.get(key)
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{key} 必须为整数")
    if minimum is not None and value < minimum:
        raise ValueError(f"{key} 必须为正整数" if minimum == 1 else f"{key} 必须大于等于 {minimum}")
    if maximum is not None and value > maximum:
        raise ValueError(f"{key} 不能超过 {maximum}")
    return value


def _flag(payload: dict[str, Any], key: str) -> int:
    value = payload.get(key)
    if isinstance(value, bool) or not isinstance(value, int) or value not in (0, 1):
        raise ValueError(f"{key} 必须为整数 0 或 1")
    return value


def _channel(payload: dict[str, Any], *, required: bool = False) -> str | None:
    if "channel" not in payload:
        if required:
            raise ValueError("缺少 channel")
        return None
    value = payload.get("channel")
    if not isinstance(value, str):
        raise ValueError("channel 必须为字符串")
    if value not in CHANNELS:
        raise ValueError("channel 仅支持 none / ztc / search")
    return value


def validate_record(payload: object) -> dict[str, Any]:
    """Validate and normalize an add payload into a supplement record."""
    if not isinstance(payload, dict):
        raise ValueError("补单记录必须为 JSON 对象")
    return {
        "shop": _text(payload, "shop"),
        "item_id": _text(payload, "item_id"),
        "order_id": _text(payload, "order_id"),
        "paid_at": _paid_at(payload),
        "amount": _amount(payload),
        "units": _integer(payload, "units", minimum=1, maximum=MAX_UNITS),
        "buyers": _flag(payload, "buyers"),
        "uv": _flag(payload, "uv"),
        "channel": _channel(payload) or DEFAULT_CHANNEL,
    }


def _group_order(payload: object, shop: str, item_id: str) -> dict[str, Any]:
    if not isinstance(payload, dict):
        raise ValueError("orders 每项必须为 JSON 对象")
    if payload.get("shop") is not None and _text(payload, "shop") != shop:
        raise ValueError("合并订单必须为同店同商品")
    if payload.get("item_id") is not None and _text(payload, "item_id") != item_id:
        raise ValueError("合并订单必须为同店同商品")
    return {
        "order_id": _text(payload, "order_id"),
        "paid_at": _paid_at(payload),
        "amount": _amount(payload),
        "units": _integer(payload, "units", minimum=1, maximum=MAX_UNITS),
    }


def validate_group(payload: object) -> dict[str, Any]:
    """Validate an add_group payload: one shop/item, one Beijing day, unique orders."""
    if not isinstance(payload, dict):
        raise ValueError("补单合并记录必须为 JSON 对象")
    shop = _text(payload, "shop")
    item_id = _text(payload, "item_id")
    channel = _channel(payload) or DEFAULT_CHANNEL
    buyers = _flag(payload, "buyers")
    uv = _flag(payload, "uv")
    raw_orders = payload.get("orders")
    if not isinstance(raw_orders, list):
        raise ValueError("orders 必须为数组")
    if len(raw_orders) < 2:
        raise ValueError("orders 至少需要两个不同订单号")
    orders = [_group_order(raw, shop, item_id) for raw in raw_orders]
    order_ids = [order["order_id"] for order in orders]
    if len(set(order_ids)) != len(order_ids):
        raise ValueError("orders 包含重复订单号")
    if len({order["paid_at"][:10] for order in orders}) != 1:
        raise ValueError("合并订单必须为同一北京时间付款日")
    orders.sort(key=lambda order: (order["paid_at"], order["order_id"]))
    return {
        "shop": shop,
        "item_id": item_id,
        "channel": channel,
        "buyers": buyers,
        "uv": uv,
        "orders": orders,
    }


def validate_append(payload: object) -> dict[str, Any]:
    """Validate an append_group payload (new orders only, anchored by one existing order)."""
    if not isinstance(payload, dict):
        raise ValueError("补单追加记录必须为 JSON 对象")
    shop = _text(payload, "shop")
    item_id = _text(payload, "item_id")
    anchor_order_id = _text(payload, "anchor_order_id")
    raw_orders = payload.get("orders")
    if not isinstance(raw_orders, list):
        raise ValueError("orders 必须为数组")
    if len(raw_orders) < 1:
        raise ValueError("orders 至少需要一个新订单号")
    orders = [_group_order(raw, shop, item_id) for raw in raw_orders]
    order_ids = [order["order_id"] for order in orders]
    if len(set(order_ids)) != len(order_ids):
        raise ValueError("orders 包含重复订单号")
    orders.sort(key=lambda order: (order["paid_at"], order["order_id"]))
    return {
        "shop": shop,
        "item_id": item_id,
        "anchor_order_id": anchor_order_id,
        "orders": orders,
    }


def _resolve_shop(conn: sqlite3.Connection, shop: object) -> str:
    if shop is None or (isinstance(shop, str) and not shop.strip()):
        for sql in (
            "SELECT shop FROM warehouse_batch LIMIT 1",
            "SELECT shop_name FROM live_item_batch LIMIT 1",
            "SELECT shop FROM watched_items WHERE enabled = 1 LIMIT 1",
        ):
            try:
                row = conn.execute(sql).fetchone()
            except sqlite3.OperationalError:
                continue
            if row and row[0]:
                return str(row[0])
        return "默认店铺"
    if not isinstance(shop, str):
        raise ValueError("shop 必须为字符串")
    return shop.strip()


def _record(row: tuple) -> dict[str, Any]:
    channel = row[8]
    record = {
        "shop": str(row[0]),
        "item_id": str(row[1]),
        "order_id": str(row[2]),
        "paid_at": str(row[3]),
        "amount": row[4],
        "units": int(row[5]),
        "buyers": int(row[6]),
        "uv": int(row[7]),
        "channel": channel if channel in CHANNELS else DEFAULT_CHANNEL,
    }
    if len(row) > 9 and row[9] is not None:
        group_id = str(row[9]).strip()
        if group_id:
            record["group_id"] = group_id
    return record


def list_orders(conn: sqlite3.Connection, shop: str | None = None) -> list[dict[str, Any]]:
    """Return supplement records for one shop; missing tables read as empty."""
    try:
        active_shop = _resolve_shop(conn, shop)
        columns = {row[1] for row in conn.execute("PRAGMA table_info(supplement_orders)")}
        if not columns:
            return []
        channel_expr = "channel" if "channel" in columns else "'none'"
        group_expr = "group_id" if "group_id" in columns else "NULL"
        rows = conn.execute(
            f"""
            SELECT shop, item_id, order_id, paid_at, amount, units, buyers, uv,
                   {channel_expr}, {group_expr}
            FROM supplement_orders
            WHERE shop = ?
            ORDER BY paid_at ASC, order_id ASC
            """,
            (active_shop,),
        ).fetchall()
    except sqlite3.OperationalError:
        return []
    return [_record(row) for row in rows]


def add_order(db_path, payload: object) -> dict[str, Any]:
    """Insert or update one unique (shop, item_id, order_id) supplement record."""
    record = validate_record(payload)
    channel_given = isinstance(payload, dict) and "channel" in payload
    with write_connection(db_path) as conn:
        ensure_miao_schema(conn)
        with immediate_transaction(conn):
            existing = conn.execute(
                """
                SELECT channel, group_id FROM supplement_orders
                WHERE shop = ? AND item_id = ? AND order_id = ?
                """,
                (record["shop"], record["item_id"], record["order_id"]),
            ).fetchone()
            if existing is not None and existing[1]:
                raise ValueError("该订单属于合并组，不能单独修改")
            if not channel_given:
                # 旧客户端未传 channel：更新其他字段时保留已选渠道。
                if existing and existing[0] in CHANNELS:
                    record["channel"] = existing[0]
            conn.execute(
                """
                INSERT INTO supplement_orders
                    (shop, item_id, order_id, paid_at, amount, units, buyers, uv, channel)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(shop, item_id, order_id) DO UPDATE SET
                    paid_at = excluded.paid_at,
                    amount = excluded.amount,
                    units = excluded.units,
                    buyers = excluded.buyers,
                    uv = excluded.uv,
                    channel = excluded.channel
                """,
                (
                    record["shop"], record["item_id"], record["order_id"],
                    record["paid_at"], record["amount"], record["units"],
                    record["buyers"], record["uv"], record["channel"],
                ),
            )
    return record


def _new_group_id(conn: sqlite3.Connection) -> str:
    for _ in range(16):
        group_id = uuid.uuid4().hex
        hit = conn.execute(
            "SELECT 1 FROM supplement_orders WHERE group_id = ? LIMIT 1",
            (group_id,),
        ).fetchone()
        if hit is None:
            return group_id
    raise RuntimeError("无法生成唯一的合并组标识")


def add_group(db_path, payload: object) -> dict[str, Any]:
    """Atomically register several same-day orders for one item as a group."""
    group = validate_group(payload)
    shop = group["shop"]
    item_id = group["item_id"]
    with write_connection(db_path) as conn:
        ensure_miao_schema(conn)
        with immediate_transaction(conn):
            for order in group["orders"]:
                existing = conn.execute(
                    """
                    SELECT 1 FROM supplement_orders
                    WHERE shop = ? AND item_id = ? AND order_id = ?
                    """,
                    (shop, item_id, order["order_id"]),
                ).fetchone()
                if existing is not None:
                    raise ValueError("订单已存在，不能加入合并组")
            group_id = _new_group_id(conn)
            records: list[dict[str, Any]] = []
            for index, order in enumerate(group["orders"]):
                buyers = group["buyers"] if index == 0 else 0
                uv = group["uv"] if index == 0 else 0
                conn.execute(
                    """
                    INSERT INTO supplement_orders
                        (shop, item_id, order_id, paid_at, amount, units,
                         buyers, uv, channel, group_id)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        shop, item_id, order["order_id"], order["paid_at"],
                        order["amount"], order["units"], buyers, uv,
                        group["channel"], group_id,
                    ),
                )
                records.append({
                    "shop": shop,
                    "item_id": item_id,
                    "order_id": order["order_id"],
                    "paid_at": order["paid_at"],
                    "amount": order["amount"],
                    "units": order["units"],
                    "buyers": buyers,
                    "uv": uv,
                    "channel": group["channel"],
                    "group_id": group_id,
                })
    return {
        "shop": shop,
        "item_id": item_id,
        "group_id": group_id,
        "items": records,
    }


def append_group(db_path, payload: object) -> dict[str, Any]:
    """Append new same-day orders to an existing record or group atomically."""
    request = validate_append(payload)
    shop = request["shop"]
    item_id = request["item_id"]
    anchor_order_id = request["anchor_order_id"]
    with write_connection(db_path) as conn:
        ensure_miao_schema(conn)
        with immediate_transaction(conn):
            anchor = conn.execute(
                """
                SELECT paid_at, buyers, uv, channel, group_id
                FROM supplement_orders
                WHERE shop = ? AND item_id = ? AND order_id = ?
                """,
                (shop, item_id, anchor_order_id),
            ).fetchone()
            if anchor is None:
                raise ValueError("锚点订单不存在")
            anchor_date = str(anchor[0])[:10]
            if {order["paid_at"][:10] for order in request["orders"]} != {anchor_date}:
                raise ValueError("追加订单必须与原订单同一北京时间付款日")

            existing_group = str(anchor[4]).strip() if anchor[4] is not None else ""
            if existing_group:
                members = conn.execute(
                    """
                    SELECT buyers, uv FROM supplement_orders
                    WHERE shop = ? AND item_id = ? AND group_id = ?
                    """,
                    (shop, item_id, existing_group),
                ).fetchall()
                group_buyers = max((int(row[0]) for row in members), default=0)
                group_uv = max((int(row[1]) for row in members), default=0)
                group_id = existing_group
            else:
                group_buyers = int(anchor[1])
                group_uv = int(anchor[2])
                group_id = _new_group_id(conn)
            channel = anchor[3] if anchor[3] in CHANNELS else DEFAULT_CHANNEL

            for order in request["orders"]:
                existing = conn.execute(
                    """
                    SELECT 1 FROM supplement_orders
                    WHERE shop = ? AND item_id = ? AND order_id = ?
                    """,
                    (shop, item_id, order["order_id"]),
                ).fetchone()
                if existing is not None:
                    raise ValueError("订单已存在，不能追加到合并组")

            if not existing_group:
                conn.execute(
                    """
                    UPDATE supplement_orders SET group_id = ?
                    WHERE shop = ? AND item_id = ? AND order_id = ?
                    """,
                    (group_id, shop, item_id, anchor_order_id),
                )
            for order in request["orders"]:
                conn.execute(
                    """
                    INSERT INTO supplement_orders
                        (shop, item_id, order_id, paid_at, amount, units,
                         buyers, uv, channel, group_id)
                    VALUES (?, ?, ?, ?, ?, ?, 0, 0, ?, ?)
                    """,
                    (
                        shop, item_id, order["order_id"], order["paid_at"],
                        order["amount"], order["units"], channel, group_id,
                    ),
                )
            conn.execute(
                """
                UPDATE supplement_orders SET buyers = 0, uv = 0, channel = ?
                WHERE shop = ? AND item_id = ? AND group_id = ?
                """,
                (channel, shop, item_id, group_id),
            )
            first = conn.execute(
                """
                SELECT order_id FROM supplement_orders
                WHERE shop = ? AND item_id = ? AND group_id = ?
                ORDER BY paid_at ASC, order_id ASC
                LIMIT 1
                """,
                (shop, item_id, group_id),
            ).fetchone()
            if first is not None:
                conn.execute(
                    """
                    UPDATE supplement_orders SET buyers = ?, uv = ?
                    WHERE shop = ? AND item_id = ? AND order_id = ?
                    """,
                    (group_buyers, group_uv, shop, item_id, first[0]),
                )
            rows = conn.execute(
                """
                SELECT shop, item_id, order_id, paid_at, amount, units,
                       buyers, uv, channel, group_id
                FROM supplement_orders
                WHERE shop = ? AND item_id = ? AND group_id = ?
                ORDER BY paid_at ASC, order_id ASC
                """,
                (shop, item_id, group_id),
            ).fetchall()
            records = [_record(row) for row in rows]
    return {
        "shop": shop,
        "item_id": item_id,
        "group_id": group_id,
        "items": records,
    }


def set_channel(db_path, payload: object) -> dict[str, Any]:
    """Change only the channel of an existing supplement record."""
    if not isinstance(payload, dict):
        raise ValueError("补单记录必须为 JSON 对象")
    shop = _text(payload, "shop")
    item_id = _text(payload, "item_id")
    order_id = _text(payload, "order_id")
    channel = _channel(payload, required=True)
    with write_connection(db_path) as conn:
        ensure_miao_schema(conn)
        with immediate_transaction(conn):
            existing = conn.execute(
                """
                SELECT group_id FROM supplement_orders
                WHERE shop = ? AND item_id = ? AND order_id = ?
                """,
                (shop, item_id, order_id),
            ).fetchone()
            if existing is None:
                raise ValueError("补单记录不存在")
            if existing[0]:
                cur = conn.execute(
                    """
                    UPDATE supplement_orders SET channel = ?
                    WHERE shop = ? AND group_id = ?
                    """,
                    (channel, shop, existing[0]),
                )
            else:
                cur = conn.execute(
                    """
                    UPDATE supplement_orders SET channel = ?
                    WHERE shop = ? AND item_id = ? AND order_id = ?
                    """,
                    (channel, shop, item_id, order_id),
                )
            if cur.rowcount == 0:
                raise ValueError("补单记录不存在")
    return {"shop": shop, "item_id": item_id, "order_id": order_id, "channel": channel}


def remove_order(db_path, payload: object) -> str:
    """Delete a supplement record by (shop, item_id, order_id) and return its shop."""
    if not isinstance(payload, dict):
        raise ValueError("补单记录必须为 JSON 对象")
    shop = _text(payload, "shop")
    item_id = _text(payload, "item_id")
    order_id = _text(payload, "order_id")
    with write_connection(db_path) as conn:
        ensure_miao_schema(conn)
        with immediate_transaction(conn):
            existing = conn.execute(
                """
                SELECT group_id FROM supplement_orders
                WHERE shop = ? AND item_id = ? AND order_id = ?
                """,
                (shop, item_id, order_id),
            ).fetchone()
            if existing is not None and existing[0]:
                conn.execute(
                    "DELETE FROM supplement_orders WHERE shop = ? AND group_id = ?",
                    (shop, existing[0]),
                )
            else:
                conn.execute(
                    "DELETE FROM supplement_orders WHERE shop = ? AND item_id = ? AND order_id = ?",
                    (shop, item_id, order_id),
                )
    return shop


def _lookup_key(payload: dict[str, Any], key: str) -> str:
    value = payload.get(key)
    if not isinstance(value, str):
        raise ValueError(f"{key} 必须为字符串")
    value = value.strip()
    if not value:
        raise ValueError(f"{key} 不能为空")
    if len(value) > MAX_LOOKUP_KEY or any(ord(ch) < 32 for ch in value):
        raise ValueError(f"无效的 {key}")
    return value


def _lookup_buyer_tag(raw: object) -> str | None:
    """只透传适配器按本模块约定生成的 64 位小写十六进制匿名标记。"""
    if not isinstance(raw, dict):
        return None
    value = raw.get("buyer_tag")
    if not isinstance(value, str) or not re.fullmatch(r"[0-9a-f]{64}", value):
        return None
    return value


def _lookup_adapter():
    adapter = qianniu_orders
    if adapter is None:
        try:
            adapter = importlib.import_module(f"{__package__}.qianniu_orders")
        except Exception:
            raise LookupUnavailable("千牛订单查询暂不可用，请稍后重试") from None
    if not callable(getattr(adapter, "lookup_order", None)):
        raise LookupUnavailable("千牛订单查询暂不可用，请稍后重试")
    return adapter


def _lookup_id(value: object) -> str | None:
    """Return a real item ID as text; never infer an ID from a title."""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, int):
        return str(value)
    if isinstance(value, str):
        text = value.strip()
        return text or None
    return None


def _lookup_string(value: object) -> str | None:
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, str):
        text = value.strip()
        return text or None
    if isinstance(value, int):
        return str(value)
    return None


def _lookup_paid_at(value: object) -> str | None:
    """Normalize a real payment time to Beijing YYYY-MM-DDTHH:mm.

    Missing/unparseable values stay null; callers must never substitute an
    order creation time for the payment time.
    """
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, datetime):
        try:
            dt = value.replace(tzinfo=CN) if value.tzinfo is None else value
            return dt.astimezone(CN).strftime("%Y-%m-%dT%H:%M")
        except (ValueError, OverflowError):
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
    if isinstance(value, str):
        text = value.strip()
        if not text:
            return None
        if re.fullmatch(r"\d{10}|\d{13}", text):
            return _lookup_paid_at(int(text))
        if not _LOOKUP_PAID_AT_RE.fullmatch(text):
            return None
        iso = text[:-1] + "+00:00" if text.endswith("Z") else text
        if re.search(r"[+-]\d{4}$", iso):
            iso = f"{iso[:-5]}{iso[-5:-2]}:{iso[-2:]}"
        try:
            dt = datetime.fromisoformat(iso)
        except (ValueError, OverflowError):
            return None
        try:
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=CN)
            return dt.astimezone(CN).strftime("%Y-%m-%dT%H:%M")
        except (ValueError, OverflowError):
            return None
    return None


def _lookup_amount(value: object) -> int | float | None:
    """Return a non-negative finite yuan amount, or null when absent/invalid."""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, Decimal):
        if not value.is_finite():
            return None
        dec = value
    elif isinstance(value, int):
        if value < 0 or value > MAX_AMOUNT:
            return None
        return value
    elif isinstance(value, float):
        if not math.isfinite(value) or value < 0 or value > MAX_AMOUNT:
            return None
        return value
    elif isinstance(value, str):
        text = value.strip().replace("¥", "").replace("￥", "").replace(",", "")
        if text.endswith("元"):
            text = text[:-1].strip()
        if not text:
            return None
        try:
            dec = Decimal(text)
        except (InvalidOperation, ValueError):
            return None
        if not dec.is_finite():
            return None
    else:
        return None
    if dec < 0 or dec > Decimal(str(MAX_AMOUNT)):
        return None
    if dec == dec.to_integral_value():
        return int(dec)
    return float(dec)


def _lookup_units(value: object) -> int | None:
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value if 1 <= value <= MAX_UNITS else None
    if isinstance(value, float):
        if not math.isfinite(value) or not value.is_integer():
            return None
        value = int(value)
        return value if 1 <= value <= MAX_UNITS else None
    if isinstance(value, str):
        text = value.strip()
        if re.fullmatch(r"[0-9]{1,9}", text):
            value = int(text)
            return value if 1 <= value <= MAX_UNITS else None
    return None


def _lookup_item(item: object) -> dict[str, Any]:
    if not isinstance(item, dict):
        raise LookupUnavailable("千牛订单查询返回格式无效")

    def pick(*keys: str) -> object:
        for key in keys:
            if key in item:
                return item[key]
        return None

    # Explicit output whitelist: buyer, receiver, phone, address, raw provider
    # fields and order creation timestamps must never leave this layer.
    return {
        "item_id": _lookup_id(pick("item_id", "itemId")),
        "title": _lookup_string(pick("title")),
        "sku": _lookup_string(pick("sku")),
        "paid_at": _lookup_paid_at(pick("paid_at", "paidAt")),
        "amount": _lookup_amount(pick("amount")),
        "units": _lookup_units(pick("units")),
    }


def _lookup_consensus(values: list[object]) -> object:
    """Keep a field only when every sub-order agrees on a non-empty value."""
    first = values[0]
    if first is None:
        return None
    if all(value is not None and value == first for value in values):
        return first
    return None


def _lookup_amount_total(values: list[object]) -> int | float | None:
    if any(value is None for value in values):
        return None
    total = Decimal(0)
    for value in values:
        total += Decimal(str(value))
    if total < 0 or total > Decimal(str(MAX_AMOUNT)):
        return None
    if total == total.to_integral_value():
        return int(total)
    return float(total)


def _lookup_units_total(values: list[object]) -> int | None:
    if any(value is None for value in values):
        return None
    total = sum(int(value) for value in values)
    if total < 1 or total > MAX_UNITS:
        return None
    return total


def _merge_lookup_items(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Merge multiple sub-orders that point at the same real item ID.

    Amounts and units are summed only when every sub-order supplies them;
    missing or conflicting descriptive fields stay null for manual verification.
    Returning one row per item ID also ensures the buyer/visitor deduction is
    applied once when the merged supplement record is registered.
    """
    groups: dict[str, list[dict[str, Any]]] = {}
    order: list[tuple[str, object]] = []
    for item in items:
        item_id = item.get("item_id")
        if item_id is None:
            order.append(("single", item))
            continue
        if item_id not in groups:
            groups[item_id] = []
            order.append(("group", item_id))
        groups[item_id].append(item)

    merged: list[dict[str, Any]] = []
    for kind, value in order:
        if kind == "single":
            merged.append(value)  # type: ignore[arg-type]
            continue
        rows = groups[str(value)]
        if len(rows) == 1:
            merged.append(dict(rows[0]))
            continue
        merged.append({
            "item_id": str(value),
            "title": _lookup_consensus([row["title"] for row in rows]),
            "sku": _lookup_consensus([row["sku"] for row in rows]),
            "paid_at": _lookup_consensus([row["paid_at"] for row in rows]),
            "amount": _lookup_amount_total([row["amount"] for row in rows]),
            "units": _lookup_units_total([row["units"] for row in rows]),
        })
    return merged


def _lookup_items(raw: object, shop: str, order_id: str) -> list[dict[str, Any]]:
    if raw is None:
        return []
    if isinstance(raw, dict):
        container = raw
        if "items" not in container and isinstance(container.get("order"), dict):
            container = container["order"]
        elif "items" not in container and isinstance(container.get("data"), dict):
            container = container["data"]
        for key, expected in (("shop", shop), ("order_id", order_id)):
            if key in container and container[key] is not None:
                actual = container[key]
                if isinstance(actual, bool) or not isinstance(actual, (str, int)):
                    raise LookupShopMismatch("订单与店铺不匹配")
                if str(actual).strip() != expected:
                    raise LookupShopMismatch("订单与店铺不匹配")
        items = container.get("items")
        if items is None:
            if any(key in container for key in ("item_id", "itemId", "title", "sku", "paid_at", "paidAt")):
                items = [container]
            else:
                items = []
    elif isinstance(raw, (list, tuple)):
        items = list(raw)
    else:
        raise LookupUnavailable("千牛订单查询返回格式无效")
    if not isinstance(items, list):
        raise LookupUnavailable("千牛订单查询返回格式无效")
    return _merge_lookup_items([_lookup_item(item) for item in items])


def lookup_order(db_path, payload: object = None, order_id: str | None = None) -> dict[str, Any]:
    """Read-only Qianniu order lookup for supplement registration.

    Accepts ``{shop, order_id}`` (or ``lookup_order(db_path, shop, order_id)``)
    and calls the separately supplied adapter. It never opens the local SQLite
    database, never registers a supplement and never adds a watched item.
    When the live adapter supplies a safe top-level ``buyer_tag``, it is passed
    through unchanged; page import/export previews never include it.
    """
    if isinstance(payload, str) and order_id is not None:
        payload = {"shop": payload, "order_id": order_id}
    if not isinstance(payload, dict):
        raise ValueError("查单请求必须为 JSON 对象")
    shop = _lookup_key(payload, "shop")
    order = _lookup_key(payload, "order_id")
    adapter = _lookup_adapter()
    try:
        raw = adapter.lookup_order(db_path, shop, order)
    except LookupError as exc:
        if is_order_identity_error(exc, adapter):
            raise
        raw = None
    except ValueError as exc:
        if is_order_identity_error(exc, adapter):
            raise
        raise ValueError(_safe_lookup_error(exc, "查单参数无效")) from None
    except RuntimeError as exc:
        raise LookupUnavailable(
            _safe_lookup_error(exc, "千牛订单查询暂不可用，请稍后重试")
        ) from None
    except Exception:
        # Provider/bridge errors may carry tokens or buyer data: expose nothing.
        raise LookupUnavailable("千牛订单查询失败，请稍后重试") from None
    items = _lookup_items(raw, shop, order)
    result: dict[str, Any] = {"shop": shop, "order_id": order, "items": items}
    buyer_tag = _lookup_buyer_tag(raw)
    if buyer_tag is not None:
        result["buyer_tag"] = buyer_tag
    return result


def _preview_adapter():
    adapter = qianniu_orders
    if adapter is None or isinstance(adapter, _LazyQianniuOrders):
        try:
            adapter = importlib.import_module(f"{__package__}.qianniu_orders")
        except Exception:
            raise LookupUnavailable("千牛订单查询暂不可用，请稍后重试") from None
    return adapter


def _run_preview_parser(adapter, parser, args):
    try:
        return parser(*args)
    except LookupError as exc:
        if is_order_identity_error(exc, adapter):
            raise
        return None
    except ValueError as exc:
        if is_order_identity_error(exc, adapter):
            raise
        raise ValueError(_safe_lookup_error(exc, "查单参数无效")) from None
    except RuntimeError as exc:
        raise LookupUnavailable(
            _safe_lookup_error(exc, "千牛页面导入暂不可用，请稍后重试")
        ) from None
    except Exception:
        raise LookupUnavailable("千牛页面导入失败，请稍后重试") from None


def preview_order(payload: object, *args) -> dict[str, Any]:
    """Preview one Qianniu page-import snapshot entirely in memory.

    Reuses the adapter's strict page snapshot validation and the same output
    whitelist/sub-order aggregation as :func:`lookup_order`. It never reads or
    writes files, never opens SQLite and never touches the network.
    """
    if len(args) == 2 and isinstance(args[1], dict):
        payload = {"shop": payload, "order_id": args[0], "snapshot": args[1]}
    elif args and isinstance(args[0], dict):
        payload = args[0]
    if not isinstance(payload, dict):
        raise ValueError("查单预览请求必须为 JSON 对象")
    shop = _lookup_key(payload, "shop")
    order = _lookup_key(payload, "order_id")
    snapshot = payload.get("snapshot")
    if not isinstance(snapshot, dict):
        raise ValueError("snapshot 必须为 JSON 对象")
    adapter = _preview_adapter()
    parser = getattr(adapter, "preview_snapshot", None)
    if not callable(parser):
        raise LookupUnavailable("千牛页面导入暂不可用，请稍后重试")
    raw = _run_preview_parser(adapter, parser, (shop, order, snapshot))
    items = _lookup_items(raw, shop, order)
    return {"shop": shop, "order_id": order, "items": items}


preview_snapshot = preview_order


def bookmarklet() -> str:
    """Return the fixed, read-only Qianniu page import javascript bookmarklet."""
    module = qianniu_page_import
    if module is None:
        try:
            module = importlib.import_module(f"{__package__}.qianniu_page_import")
        except Exception:
            raise LookupUnavailable("千牛查单书签暂不可用，请稍后重试") from None
    builder = getattr(module, "bookmarklet", None)
    if not callable(builder):
        builder = getattr(module, "build_bookmarklet", None)
    if not callable(builder):
        raise LookupUnavailable("千牛查单书签暂不可用，请稍后重试")
    try:
        value = builder()
    except Exception as exc:
        raise LookupUnavailable(
            _safe_lookup_error(exc, "千牛查单书签暂不可用，请稍后重试")
        ) from None
    if isinstance(value, str) and value.strip():
        return value
    raise LookupUnavailable("千牛查单书签暂不可用，请稍后重试")


build_bookmarklet = bookmarklet


# Backwards-friendly aliases for callers that use the feature name.
add_supplement = add_order
add_supplement_group = add_group
append_supplement_group = append_group
remove_supplement = remove_order
set_order_channel = set_channel
