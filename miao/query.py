"""喵助理统一语义查询层（看板与 MCP 共用，严格只读）。"""
from __future__ import annotations

from datetime import date, datetime, timedelta
from decimal import Decimal, InvalidOperation
import json
import math
from pathlib import Path
import re
import sqlite3
from typing import Any

from . import _base_query as _bq
from .collector import daily_batch_coverage
from .config import ALIMAMA_FIELDS_PATH, CN, DEFAULT_ALERT_THRESHOLDS, DEFAULT_DB
from .report_metrics import round_roi

# Redirect base query defaults to 喵助理's own DB & alimama fields.json
_bq.DEFAULT_DB = DEFAULT_DB
_bq.ALIMAMA_FIELDS_PATH = ALIMAMA_FIELDS_PATH

connect_ro = _bq.connect_ro
get_meta = _bq.get_meta
get_overview = _bq.get_overview
get_live_overview = _bq.get_live_overview
get_products = _bq.get_products
get_product_detail = _bq.get_product_detail
get_campaigns = _bq.get_campaigns
get_dataset_explorer = _bq.get_dataset_explorer
get_data_health = _bq.get_data_health
list_watched_items = _bq.list_watched_items
_default_shop = _bq._default_shop


# Optional override used by tests and by callers that already loaded supplements.
list_orders = None

_SUPPLEMENT_CHANNELS = frozenset({"none", "ztc", "search"})


def _supplement_channel(value: Any) -> str:
    channel = str(value or "none").strip().lower()
    return channel if channel in _SUPPLEMENT_CHANNELS else "none"


def _supplement_group_id(value: Any) -> str:
    """Normalize an in-memory group marker; blank/missing means ungrouped."""
    if value is None or isinstance(value, bool):
        return ""
    return str(value).strip()


def _supplement_paid_at(value: Any) -> datetime | None:
    text = str(value or "").strip()
    if not text:
        return None
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return None
    return parsed.replace(tzinfo=CN) if parsed.tzinfo is None else parsed.astimezone(CN)


def _supplement_amount(value: Any) -> Decimal:
    if value is None or isinstance(value, bool):
        return Decimal(0)
    try:
        amount = Decimal(str(value))
    except (InvalidOperation, ValueError):
        return Decimal(0)
    return amount if amount.is_finite() else Decimal(0)


def _supplement_count(value: Any) -> int:
    if value is None or isinstance(value, bool):
        return 0
    try:
        return int(value)
    except (TypeError, ValueError, OverflowError):
        return 0


def _load_supplement_orders(conn: sqlite3.Connection, shop: str) -> list[dict[str, Any]]:
    """Read supplement records via miao.supplements.list_orders without requiring the table."""
    loader = globals().get("list_orders")
    if loader is None:
        try:
            from . import supplements
        except ImportError:
            return []
        loader = getattr(supplements, "list_orders", None)
        if loader is None:
            return []
    try:
        rows = loader(conn, shop)
    except sqlite3.OperationalError:
        return []
    return list(rows or [])


def _supplement_records(conn: sqlite3.Connection, shop: str) -> list[dict[str, Any]]:
    """Normalize and deduplicate records by (shop, item_id, order_id).

    Grouped members keep their own payment time, amount and units.  The
    group-level buyers/uv flags are normalized onto the first member (ordered
    by payment time then order id) so reports count them exactly once at the
    group's first payment time, and only the first member represents the
    group's order count.
    """
    seen: set[tuple[str, str, str]] = set()
    out: list[dict[str, Any]] = []
    active_shop = str(shop or "")
    for raw in _load_supplement_orders(conn, shop):
        if isinstance(raw, sqlite3.Row):
            rec = dict(raw)
        elif isinstance(raw, dict):
            rec = raw
        else:
            try:
                rec = dict(raw)
            except (TypeError, ValueError):
                continue
        rec_shop = str(rec.get("shop") or active_shop)
        if active_shop and rec_shop != active_shop:
            continue
        item_id = str(rec.get("item_id") or "").strip()
        if not item_id:
            continue
        order_id = str(rec.get("order_id") or "").strip()
        key = (rec_shop, item_id, order_id)
        if key in seen:
            continue
        paid_at = _supplement_paid_at(rec.get("paid_at"))
        if paid_at is None:
            continue
        seen.add(key)
        out.append({
            "item_id": item_id,
            "order_id": order_id,
            "channel": _supplement_channel(rec.get("channel")),
            "paid_at": paid_at,
            "date": paid_at.date().isoformat(),
            "amount": _supplement_amount(rec.get("amount")),
            "units": _supplement_count(rec.get("units")),
            "buyers": _supplement_count(rec.get("buyers")),
            "uv": _supplement_count(rec.get("uv")),
            "group_id": _supplement_group_id(rec.get("group_id")),
            "group_first": True,
        })
    groups: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for rec in out:
        if rec["group_id"]:
            groups.setdefault((rec["item_id"], rec["group_id"]), []).append(rec)
    for members in groups.values():
        members.sort(key=lambda rec: (rec["paid_at"], rec["order_id"]))
        buyers = max((member["buyers"] for member in members), default=0)
        uv = max((member["uv"] for member in members), default=0)
        for index, member in enumerate(members):
            member["group_first"] = index == 0
            member["buyers"] = buyers if index == 0 else 0
            member["uv"] = uv if index == 0 else 0
    out.sort(key=lambda rec: (rec["paid_at"], rec["item_id"], rec["order_id"]))
    return out


def _subtract_supplement_count(value: Any, deduction: int) -> Any:
    if value is None:
        return None
    if not deduction:
        return value
    if isinstance(value, int) and not isinstance(value, bool):
        if value < 0:
            return value
        result = value - deduction
        return result if result >= 0 else None
    try:
        base = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    if not math.isfinite(base):
        return None
    if base < 0:
        return value
    try:
        result = base - deduction
    except (TypeError, ValueError, OverflowError):
        return None
    if not math.isfinite(result) or result < 0:
        return None
    return result


def _subtract_supplement_amount(value: Any, deduction: Decimal) -> Any:
    if value is None:
        return None
    if not deduction:
        return value
    try:
        base = Decimal(str(value))
    except (InvalidOperation, ValueError, OverflowError):
        return None
    if not base.is_finite():
        return None
    if base < 0:
        return value
    result = base - deduction
    if not result.is_finite() or result < 0:
        return None
    try:
        numeric = float(result)
    except (TypeError, ValueError, OverflowError):
        return None
    return numeric if math.isfinite(numeric) else None


def _supplement_base_applicable(value: Any) -> bool:
    if value is None or isinstance(value, bool):
        return False
    try:
        base = Decimal(str(value))
    except (InvalidOperation, ValueError, OverflowError):
        return False
    return base.is_finite() and base >= 0


def _supplement_order_applies(metrics: dict[str, Any], order: dict[str, Any]) -> bool:
    return (
        (bool(order["amount"]) and _supplement_base_applicable(metrics.get("pay_amt")))
        or (bool(order["units"]) and _supplement_base_applicable(metrics.get("pay_units")))
        or (bool(order["buyers"]) and _supplement_base_applicable(metrics.get("pay_buyers")))
        or (bool(order["uv"]) and _supplement_base_applicable(metrics.get("uv")))
    )


def _supplement_order_key(order: dict[str, Any]) -> tuple[str, str]:
    return (str(order.get("item_id") or ""), str(order.get("order_id") or ""))


def _supplement_event_key(order: dict[str, Any]) -> tuple[str, str, str]:
    """Key of the order event used for order/buyer/visitor counting.

    A group is one order event at its first payment time; later members only
    contribute their own amount/units at their own payment time.
    """
    group_id = _supplement_group_id(order.get("group_id"))
    if group_id:
        return ("group", str(order.get("item_id") or ""), group_id)
    return ("order", str(order.get("item_id") or ""), str(order.get("order_id") or ""))


def _supplement_order_event_keys(
    orders: list[dict[str, Any]],
) -> set[tuple[str, str, str]]:
    """Order events whose first payment time is inside the given selection."""
    return {
        _supplement_event_key(order)
        for order in orders
        if order.get("group_first", True)
    }


def _supplement_followup_keys(
    applied: list[dict[str, Any]],
    selected: list[dict[str, Any]],
) -> set[tuple[str, str, str]]:
    """Groups counted before this window that still deducted amount/units here."""
    selected_events = _supplement_order_event_keys(selected)
    return {
        _supplement_event_key(order)
        for order in applied
        if _supplement_group_id(order.get("group_id"))
        and not order.get("group_first", True)
    } - selected_events


def _recompute_supplement_derived(metrics: dict[str, Any], channel: str) -> None:
    if f"{channel}_roi" in metrics:
        metrics[f"{channel}_roi"] = round_roi(
            metrics.get(f"{channel}_gmv"), metrics.get(f"{channel}_spend"),
        )
    if channel == "search" and "search_item_pay_rate" in metrics:
        metrics["search_item_pay_rate"] = _bq._round(
            _bq._safe_div(metrics.get("search_item_pay_buyers"), metrics.get("search_item_uv")), 4,
        )


def _deduct_ztc_channel(
    metrics: dict[str, Any], orders: list[dict[str, Any]],
) -> set[tuple[str, str, str]]:
    """Deduct ztc direct/attributed orders and attributed amount; keep spend and clicks."""
    if not orders:
        return set()
    dir_applies = (
        "ztc_dir_orders" in metrics
        and _supplement_base_applicable(metrics.get("ztc_dir_orders"))
    )
    attributed_keys = [
        key for key in ("ztc_attributed_orders", "ztc_ad_orders")
        if key in metrics and _supplement_base_applicable(metrics.get(key))
    ]
    gmv_applies = (
        "ztc_gmv" in metrics
        and _supplement_base_applicable(metrics.get("ztc_gmv"))
    )
    if not (dir_applies or attributed_keys or gmv_applies):
        return set()
    event_keys = _supplement_order_event_keys(orders)
    applied: set[tuple[str, str, str]] = set()
    for order in orders:
        if dir_applies or attributed_keys or (gmv_applies and order["amount"]):
            applied.add(_supplement_event_key(order))
    applied &= event_keys
    order_count = len(event_keys)
    changed = False
    if dir_applies and order_count:
        metrics["ztc_dir_orders"] = _subtract_supplement_count(
            metrics.get("ztc_dir_orders"), order_count,
        )
        changed = True
    for key in attributed_keys:
        if order_count:
            metrics[key] = _subtract_supplement_count(metrics.get(key), order_count)
            changed = True
    if gmv_applies:
        amount = sum((order["amount"] for order in orders), Decimal(0))
        if amount:
            metrics["ztc_gmv"] = _subtract_supplement_amount(metrics.get("ztc_gmv"), amount)
            changed = True
    if changed:
        _recompute_supplement_derived(metrics, "ztc")
    return applied


def _ztc_followup_keys(
    metrics: dict[str, Any], orders: list[dict[str, Any]],
) -> set[tuple[str, str, str]]:
    """Groups counted earlier whose later member deducted ztc gmv in this window."""
    if not orders:
        return set()
    gmv_applies = (
        "ztc_gmv" in metrics
        and _supplement_base_applicable(metrics.get("ztc_gmv"))
    )
    if not gmv_applies:
        return set()
    selected_events = _supplement_order_event_keys(orders)
    return {
        _supplement_event_key(order)
        for order in orders
        if _supplement_group_id(order.get("group_id"))
        and not order.get("group_first", True)
        and order["amount"]
    } - selected_events


def _deduct_search_channel(
    metrics: dict[str, Any], orders: list[dict[str, Any]],
) -> set[tuple[str, str, str]]:
    """Deduct search buyers/visitors from 手淘搜索-商品及其他 metrics."""
    if not orders:
        return set()
    buyers_applies = (
        "search_item_pay_buyers" in metrics
        and _supplement_base_applicable(metrics.get("search_item_pay_buyers"))
    )
    uv_applies = (
        "search_item_uv" in metrics
        and _supplement_base_applicable(metrics.get("search_item_uv"))
    )
    if not (buyers_applies or uv_applies):
        return set()
    event_keys = _supplement_order_event_keys(orders)
    applied = {
        _supplement_event_key(order) for order in orders
        if (buyers_applies and order["buyers"]) or (uv_applies and order["uv"])
    } & event_keys
    changed = False
    if buyers_applies:
        buyers = sum(order["buyers"] for order in orders)
        if buyers:
            metrics["search_item_pay_buyers"] = _subtract_supplement_count(
                metrics.get("search_item_pay_buyers"), buyers,
            )
            changed = True
    if uv_applies:
        uv = sum(order["uv"] for order in orders)
        if uv:
            metrics["search_item_uv"] = _subtract_supplement_count(
                metrics.get("search_item_uv"), uv,
            )
            changed = True
    if changed:
        _recompute_supplement_derived(metrics, "search")
    return applied


def _null_channel_deduction_fields(metrics: dict[str, Any], channel: str) -> None:
    """Leave channel metrics empty when their source window is missing or unreliable."""
    fields = (
        ("ztc_gmv", "ztc_dir_orders", "ztc_attributed_orders", "ztc_ad_orders")
        if channel == "ztc" else ("search_item_uv", "search_item_pay_buyers")
    )
    changed = False
    for key in fields:
        if key in metrics and metrics.get(key) is not None:
            metrics[key] = None
            changed = True
    if changed:
        _recompute_supplement_derived(metrics, channel)


def _apply_supplement_metrics(
    metrics: dict[str, Any], orders: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Deduct registered supplement orders from one report row's metric bucket."""
    applied = [order for order in orders if _supplement_order_applies(metrics, order)]
    if not applied:
        metrics["supplement_count"] = 0
        return []
    event_keys = _supplement_order_event_keys(orders)
    metrics["supplement_count"] = len(
        {_supplement_event_key(order) for order in applied} & event_keys
    )
    amount = sum((order["amount"] for order in applied), Decimal(0))
    units = sum(order["units"] for order in applied)
    buyers = sum(order["buyers"] for order in applied)
    uv = sum(order["uv"] for order in applied)
    if metrics.get("pay_amt") is not None and amount:
        try:
            base = Decimal(str(metrics["pay_amt"]))
        except (InvalidOperation, ValueError, OverflowError):
            base = None
        if base is not None and base.is_finite():
            if base < 0:
                pass
            else:
                result = float(base - amount)
                if not math.isfinite(result) or result < 0:
                    result = None
                metrics["pay_amt"] = result
        elif base is not None:
            metrics["pay_amt"] = None
    if units:
        metrics["pay_units"] = _subtract_supplement_count(metrics.get("pay_units"), units)
    if buyers:
        metrics["pay_buyers"] = _subtract_supplement_count(metrics.get("pay_buyers"), buyers)
    if uv:
        metrics["uv"] = _subtract_supplement_count(metrics.get("uv"), uv)
    return applied


def _apply_daily_supplements(
    conn: sqlite3.Connection,
    shop: str,
    board: list[dict[str, Any]],
    *,
    records: list[dict[str, Any]] | None = None,
) -> None:
    if not board:
        return
    grouped: dict[tuple[str, str], list[dict[str, Any]]] = {}
    source = _supplement_records(conn, shop) if records is None else records
    for rec in source:
        grouped.setdefault((rec["item_id"], rec["date"]), []).append(rec)
    for entry in board or []:
        iid = str(entry.get("item_id") or "")
        for row in entry.get("rows") or []:
            metrics = row.get("metrics")
            if not isinstance(metrics, dict):
                metrics = {}
                row["metrics"] = metrics
            orders = grouped.get((iid, str(row.get("date") or "")), [])
            applied = _apply_supplement_metrics(metrics, orders)
            if not orders:
                continue
            event_keys = _supplement_order_event_keys(orders)
            applied_keys = {
                _supplement_event_key(order) for order in applied
            } & event_keys
            ztc_orders = [order for order in orders if order["channel"] == "ztc"]
            if ztc_orders:
                applied_keys |= _deduct_ztc_channel(metrics, ztc_orders)
            search_orders = [order for order in orders if order["channel"] == "search"]
            if search_orders:
                applied_keys |= _deduct_search_channel(metrics, search_orders)
            metrics["supplement_count"] = len(applied_keys)


def _hourly_supplement_orders(
    orders: list[dict[str, Any]], timing: dict[str, Any] | None, mode: str,
) -> list[dict[str, Any]]:
    if not orders or not timing:
        return []
    current = _supplement_paid_at(timing.get("observed_at"))
    if current is None:
        return []
    if mode == "cumulative":
        return [order for order in orders if order["paid_at"] <= current]
    previous = _supplement_paid_at(timing.get("prev_snapshot_at"))
    if previous is not None:
        if current <= previous:
            return []
        return [order for order in orders if previous < order["paid_at"] <= current]
    return [order for order in orders if order["paid_at"] <= current]


def _hourly_timing_reliable(
    timing: dict[str, Any] | None,
    mode: str,
    *,
    row: dict[str, Any] | None = None,
    span_key: str | None = None,
) -> bool:
    if not isinstance(timing, dict):
        return False
    current = _supplement_paid_at(timing.get("observed_at"))
    if current is None:
        return False
    # A cumulative value is valid as of its own observation cutoff.  Different
    # previous observations only make the delta window unreliable.
    if mode == "cumulative":
        return True
    span: Any = None
    has_span = False
    if "span_hours" in timing:
        span = timing.get("span_hours")
        has_span = True
    elif row is not None and span_key and span_key in row:
        span = row.get(span_key)
        has_span = True
    if has_span:
        if span is None:
            return False
        try:
            span_value = float(span)
        except (TypeError, ValueError, OverflowError):
            return False
        if not math.isfinite(span_value) or span_value < 0:
            return False
    previous_raw = timing.get("prev_snapshot_at")
    if previous_raw:
        previous = _supplement_paid_at(previous_raw)
        if previous is None:
            return False
        if current <= previous:
            return False
    return True


def _hourly_channel_timing(row: dict[str, Any], channel: str) -> dict[str, Any] | None:
    windows = row.get("ad_channel_windows")
    if isinstance(windows, dict):
        if channel in windows:
            return windows.get(channel)
        return None
    return (row.get("source_observations") or {}).get("ad")


def _hourly_channel_orders_relevant(
    row: dict[str, Any],
    orders: list[dict[str, Any]],
    mode: str,
    channel: str,
) -> bool:
    """Whether a channel order can have reached the row's observation cutoff.

    An order after the latest observation is a future order and must not clear
    an already-known early value merely because the channel window is missing.
    """
    if not orders:
        return False
    source = "ad" if channel == "ztc" else "flow"
    timing = (row.get("source_observations") or {}).get(source)
    if not isinstance(timing, dict):
        return True
    current = _supplement_paid_at(timing.get("observed_at"))
    if current is None:
        return True
    if mode == "cumulative":
        return any(order["paid_at"] <= current for order in orders)
    previous = _supplement_paid_at(timing.get("prev_snapshot_at"))
    if previous is None or current <= previous:
        return any(order["paid_at"] <= current for order in orders)
    return any(previous < order["paid_at"] <= current for order in orders)


def _apply_hourly_channel_supplements(
    row: dict[str, Any],
    metrics: dict[str, Any],
    orders: list[dict[str, Any]],
    mode: str,
    base_applied: list[dict[str, Any]],
    base_selected: list[dict[str, Any]] | None = None,
    base_followup: set[tuple[str, str, str]] | None = None,
) -> None:
    if base_selected is None:
        base_selected = base_applied
    base_events = _supplement_order_event_keys(base_selected)
    applied_keys = {
        _supplement_event_key(order) for order in base_applied
    } & base_events
    followup_keys = set(base_followup or ())
    ztc_orders = [order for order in orders if order["channel"] == "ztc"]
    if ztc_orders:
        timing = _hourly_channel_timing(row, "ztc")
        reliable = _hourly_timing_reliable(timing, mode)
        if reliable and "ztc_active" in metrics and metrics.get("ztc_active") is None:
            reliable = False
        if not reliable:
            if _hourly_channel_orders_relevant(row, ztc_orders, mode, "ztc"):
                _null_channel_deduction_fields(metrics, "ztc")
        else:
            selected = _hourly_supplement_orders(ztc_orders, timing, mode)
            if selected:
                followup_keys |= _ztc_followup_keys(metrics, selected)
                applied_keys |= _deduct_ztc_channel(metrics, selected)
    search_orders = [order for order in orders if order["channel"] == "search"]
    if search_orders:
        timing = (row.get("source_observations") or {}).get("flow")
        availability = (row.get("source_availability") or {}).get("flow")
        reliable = availability not in ("missing", "partial") and _hourly_timing_reliable(
            timing, mode, row=row, span_key="flow_span_hours",
        )
        if not reliable:
            if _hourly_channel_orders_relevant(row, search_orders, mode, "search"):
                _null_channel_deduction_fields(metrics, "search")
        else:
            selected = _hourly_supplement_orders(search_orders, timing, mode)
            if selected:
                applied_keys |= _deduct_search_channel(metrics, selected)
    metrics["supplement_count"] = len(applied_keys)
    metrics["supplement_followup_count"] = len(followup_keys)


def _apply_hourly_supplements(conn: sqlite3.Connection, data: dict[str, Any]) -> None:
    shop = str(data.get("shop") or "")
    report_date = str(data.get("report_date") or "")
    grouped: dict[str, list[dict[str, Any]]] = {}
    for rec in _supplement_records(conn, shop):
        if rec["date"] == report_date:
            grouped.setdefault(rec["item_id"], []).append(rec)
    for entry in data.get("link_hourly_board") or []:
        iid = str(entry.get("item_id") or "")
        orders = grouped.get(iid, [])
        for row in entry.get("rows") or []:
            timing = (row.get("source_observations") or {}).get("rank")
            for name, mode in (("cumulative", "cumulative"), ("delta", "delta")):
                metrics = row.get(name)
                if not isinstance(metrics, dict):
                    metrics = {}
                    row[name] = metrics
                selected = _hourly_supplement_orders(orders, timing, mode)
                applied = _apply_supplement_metrics(metrics, selected)
                base_followup = _supplement_followup_keys(applied, selected)
                _apply_hourly_channel_supplements(
                    row, metrics, orders, mode, applied, selected, base_followup,
                )


def get_alert_thresholds(conn: sqlite3.Connection) -> dict[str, float]:
    out = dict(DEFAULT_ALERT_THRESHOLDS)
    try:
        row = conn.execute("SELECT value_json FROM miao_settings WHERE key = 'alert_thresholds'").fetchone()
        if row:
            saved = json.loads(row["value_json"])
            if isinstance(saved, dict):
                for k in out:
                    if k in saved and saved[k] is not None:
                        out[k] = float(saved[k])
    except (sqlite3.OperationalError, ValueError, TypeError):
        pass
    return out


def compute_hourly_alerts(
    hourly_data: dict[str, Any],
    thresholds: dict[str, float] | None = None,
) -> list[dict[str, Any]]:
    """Detect actionable hourly anomalies across watched products."""
    cfg = dict(DEFAULT_ALERT_THRESHOLDS)
    if thresholds:
        cfg.update(thresholds)

    alerts: list[dict[str, Any]] = []
    board = hourly_data.get("link_hourly_board") or []
    watched_rank = {
        str(item["item_id"]): position
        for position, item in enumerate(item for item in board if item.get("watched"))
    }
    for item in board:
        if not item.get("watched"):
            continue
        rows = [r for r in (item.get("rows") or []) if not r.get("missing")]
        if not rows:
            continue
        label = item.get("alias") or item.get("title") or item["item_id"]
        iid = item["item_id"]
        latest = rows[-1]
        prev = rows[-2] if len(rows) >= 2 else None
        d = latest.get("delta") or {}
        hr = latest.get("hour", "")

        def hourly_window(row, source, channel=None):
            if channel and channel in (row.get("ad_channel_windows") or {}):
                window = row["ad_channel_windows"][channel] or {}
                span = window.get("span_hours")
                return span is not None and 0 < span <= 1.35
            key = f"{source}_span_hours"
            if key not in row:
                return True  # Stored or synthetic payloads predating per-source windows.
            span = row[key]
            return span is not None and 0 < span <= 1.35

        # 1. 高花费零直接成交（直通车 / 人群 / 全站）
        for ch_key, ch_name in (("ztc", "直通车"), ("crowd", "人群推广"), ("site", "全站推广")):
            if not hourly_window(latest, "ad", ch_key):
                continue
            spend = d.get(f"{ch_key}_spend")
            orders = d.get(f"{ch_key}_dir_orders")
            if spend is not None and spend >= cfg["high_spend_zero_dir_orders"] and orders == 0:
                alerts.append({
                    "level": "danger",
                    "code": "high_spend_zero_dir_orders",
                    "item_id": iid,
                    "label": label,
                    "hour": hr,
                    "title": f"{label} · {hr} {ch_name}高花费零直接成交",
                    "detail": f"本小时花费 ¥{spend:.2f}，直接成交 0 笔（阈值 ¥{cfg['high_spend_zero_dir_orders']:.0f}）",
                })

            # 2. 花费突增
            if prev and hourly_window(prev, "ad", ch_key) and spend is not None and spend >= cfg["spend_spike_min_spend"]:
                p_spend = (prev.get("delta") or {}).get(f"{ch_key}_spend")
                if p_spend is not None and p_spend > 0:
                    ratio = (spend - p_spend) / p_spend
                    if ratio >= cfg["spend_spike_ratio"]:
                        alerts.append({
                            "level": "warn",
                            "code": "spend_spike",
                            "item_id": iid,
                            "label": label,
                            "hour": hr,
                            "title": f"{label} · {hr} {ch_name}花费突增 +{ratio * 100:.0f}%",
                            "detail": f"从上小时 ¥{p_spend:.2f} 升至 ¥{spend:.2f}，注意排查出价或预算节奏",
                        })

        # 3. 手淘搜索-商品及其他 拉升 / 出单
        s_uv = d.get("search_item_uv")
        s_pay = d.get("search_item_pay_buyers")
        if hourly_window(latest, "flow") and ((s_pay is not None and s_pay > 0) or (s_uv is not None and s_uv >= cfg["search_uv_spike"])):
            search_uv = f"+{int(s_uv)}" if s_uv is not None else "未知"
            search_pay = f"+{int(s_pay)} 人" if s_pay is not None else "未知"
            alerts.append({
                "level": "good",
                "code": "search_positive",
                "item_id": iid,
                "label": label,
                "hour": hr,
                "title": f"{label} · {hr} 手淘搜索-商品及其他起量",
                "detail": f"本小时搜索访客 {search_uv}，搜索成交 {search_pay}",
            })

        # 4. 高访客零支付转化预警
        uv = d.get("uv")
        pay_byr = d.get("pay_buyers")
        if hourly_window(latest, "rank") and uv is not None and uv >= cfg["low_cvr_min_uv"] and pay_byr == 0:
            cart = d.get("cart_cnt")
            alerts.append({
                "level": "warn",
                "code": "low_cvr",
                "item_id": iid,
                "label": label,
                "hour": hr,
                "title": f"{label} · {hr} 进店访客偏高但零支付",
                "detail": f"本小时单品访客 +{int(uv)}，支付人数 0" + (f"（加购 +{int(cart)}）" if cart is not None else ""),
            })

    rank = {"danger": 0, "warn": 1, "good": 2, "info": 3}
    alerts.sort(key=lambda a: (
        watched_rank.get(str(a["item_id"]), len(watched_rank)),
        rank.get(a["level"], 9),
        a["hour"],
        str(a["item_id"]),
    ))
    return alerts


def get_hourly_live(
    conn: sqlite3.Connection,
    shop: str | None = None,
    report_date: str | None = None,
    *,
    all_snapshots: bool = False,
    max_delay_minutes: int = 5,
) -> dict[str, Any]:
    data = _bq.get_hourly_live(
        conn, shop, report_date, all_snapshots=all_snapshots, max_delay_minutes=max_delay_minutes,
    )
    data.setdefault("link_hourly_board", [])
    data.setdefault("watched_items", [])
    _apply_hourly_supplements(conn, data)
    thresholds = get_alert_thresholds(conn)
    data["thresholds"] = thresholds
    data["alerts"] = compute_hourly_alerts(data, thresholds)
    return data


_DAILY_AD_FIELDS = {
    "spend": "charge", "gmv": "alipayInshopAmt", "impressions": "adPv", "clicks": "click",
    "dir_orders": "alipayDirNum", "carts": "cartInshopNum", "collects": "itemColInshopNum",
    "attributed_orders": "alipayInshopNum",
}


def _day_chunks(days: list[str], size: int = 400):
    for index in range(0, len(days), size):
        yield days[index:index + size]


def _daily_campaign_plans_batch(
    conn: sqlite3.Connection,
    shop: str,
    days,
    *,
    promo_index=None,
    promo_index_factory=None,
) -> dict[str, tuple[list[dict], str]]:
    """Load daily campaign plans for many days in two batched SQL queries."""
    day_list = list(dict.fromkeys(str(day) for day in days))
    results: dict[str, tuple[list[dict], str]] = {day: ([], "unavailable") for day in day_list}
    if not day_list:
        return results
    batches: dict[str, tuple] = {}
    for chunk in _day_chunks(day_list):
        placeholders = ",".join("?" for _ in chunk)
        for row in conn.execute(
            f"""
            SELECT report_date, status, row_count, source_count, note
            FROM warehouse_batch
            WHERE shop = ? AND dataset = 'alimama.campaigns' AND scope = ?
              AND report_date IN ({placeholders})
            """,
            (shop, _bq.DAILY_CAMPAIGN_SCOPE, *chunk),
        ):
            batches[str(row["report_date"])] = (
                row["status"], row["row_count"], row["source_count"], row["note"],
            )
    plan_days = [day for day in day_list if day in batches]
    plans_by_day: dict[str, dict[tuple[str, str], dict]] = {day: {} for day in plan_days}
    for chunk in _day_chunks(plan_days):
        placeholders = ",".join("?" for _ in chunk)
        for row in conn.execute(
            f"""
            SELECT r.report_date, r.entity_id, r.title, r.attrs, m.metric, m.value
            FROM warehouse_row r
            LEFT JOIN warehouse_metric m USING (shop, dataset, report_date, scope, entity_id)
            WHERE r.shop = ? AND r.dataset = 'alimama.campaigns' AND r.scope = ?
              AND r.report_date IN ({placeholders})
            ORDER BY r.report_date, (json_extract(r.attrs, '$.campaign_id') IS NOT NULL) DESC, r.entity_id
            """,
            (shop, _bq.DAILY_CAMPAIGN_SCOPE, *chunk),
        ):
            day = str(row["report_date"])
            plans = plans_by_day[day]
            entity = row["entity_id"]
            title = row["title"]
            attrs = json.loads(row["attrs"])
            if not isinstance(attrs, dict):
                continue
            cid = str(attrs.get("campaign_id") or entity)
            channel = _bq._campaign_channel(attrs, title or "")
            key = (channel, cid)
            plan = plans.setdefault(key, {
                "entity_id": entity, "campaign_id": cid, "title": title or cid,
                "channel": channel, "metrics": {},
            })
            metric = row["metric"]
            if metric is not None and entity == plan["entity_id"]:
                plan["metrics"][metric] = float(row["value"])
    for day in plan_days:
        coverage = daily_batch_coverage("alimama.campaigns", *batches[day])
        plans = plans_by_day[day]
        if not plans:
            results[day] = ([], coverage)
            continue
        if promo_index is None:
            promo_index = (
                promo_index_factory()
                if promo_index_factory is not None
                else _bq.PromoItemMapIndex(conn, shop)
            )
        mapping = promo_index.mapping_for(
            day, f"{day}T23:59:59.999999+08:00", allow_future_fallback=True,
        )
        ambiguous = _bq._ambiguous_campaign_ids(plans)
        for key, plan in plans.items():
            plan["item_ids"] = sorted(_bq._mapped_campaign_items(mapping, key, ambiguous))
        results[day] = (list(plans.values()), coverage)
    return results


def _daily_campaign_plans(
    conn: sqlite3.Connection, shop: str, day: str, *, promo_index=None,
) -> tuple[list[dict], str]:
    results = _daily_campaign_plans_batch(conn, shop, [day], promo_index=promo_index)
    return results.get(str(day), ([], "unavailable"))


def _sum_known(values) -> float | None:
    values = list(values)
    return sum(values) if all(value is not None for value in values) else None


def _aggregate_daily_plans(plans: list[dict]) -> dict:
    return {
        field: _sum_known(p["metrics"].get(metric) for p in plans)
        for field, metric in _DAILY_AD_FIELDS.items()
    }


def _plan_has_zero_impact(plan: dict) -> bool:
    metrics = plan.get("metrics") or {}
    spend = metrics.get("charge")
    if spend is None or spend != 0:
        return False
    return all(v == 0 for v in metrics.values() if v is not None)


def _watched_plan_totals(plans: list[dict], coverage: str, watched: set[str]) -> dict:
    selected = [p for p in plans if watched.intersection(p["item_ids"])]
    by_channel: dict[str, list[dict]] = {}
    for plan in selected:
        by_channel.setdefault(plan["channel"] or "unknown", []).append(plan)
    channels = {ch: _aggregate_daily_plans(rows) for ch, rows in by_channel.items()}
    shop_by_channel: dict[str, list[dict]] = {}
    for plan in plans:
        shop_by_channel.setdefault(plan["channel"] or "unknown", []).append(plan)
    tracked_unmapped = [
        p for p in plans
        if p["channel"] in ("ztc", "crowd", "site") and not p["item_ids"] and not _plan_has_zero_impact(p)
    ]
    unmapped = len(tracked_unmapped)
    unmapped_channels = {p["channel"] for p in tracked_unmapped}
    reliable = coverage in ("complete", "empty", "legacy") and not (unmapped and watched)
    return {
        "scope": _bq.DAILY_CAMPAIGN_SCOPE,
        "coverage": coverage,
        "plan_count": len(selected),
        "channels": channels,
        "shop_channels": {ch: _aggregate_daily_plans(rows) for ch, rows in shop_by_channel.items()},
        "spend": _sum_known(ch["spend"] for ch in channels.values()) if reliable else None,
        "attributed_gmv": _sum_known(ch["gmv"] for ch in channels.values()) if reliable else None,
        "unallocated_plan_count": sum(len(p["item_ids"]) > 1 for p in selected),
        "unmapped_plan_count": unmapped,
        "unmapped_channels": sorted(unmapped_channels),
    }


def _daily_item_ad_metrics(
    am: dict[str, list[dict]], coverage: str, unmapped_channels: set[str],
) -> tuple[dict[str, Any], dict[str, str]]:
    """Build one item's daily ad metrics and per-channel status from its plans."""
    ad_metrics: dict[str, Any] = {}
    channel_status: dict[str, str] = {}
    has_unknown = bool(am.get(""))
    for channel in ("ztc", "crowd", "site"):
        channel_plans = am.get(channel, [])
        if any(len(p["item_ids"]) > 1 for p in channel_plans):
            status = "unallocated"
        elif coverage in ("truncated", "failed", "unavailable"):
            status = coverage
        elif channel in unmapped_channels or has_unknown:
            status = "mapping_unknown"
        elif channel_plans:
            status = "available"
        else:
            status = "inactive"
        bucket = _aggregate_daily_plans(channel_plans) if status == "available" else {}
        if status == "available" and (bucket["spend"] is None or bucket["gmv"] is None):
            status = "missing_fields"
        channel_status[channel] = status
        ad_metrics[f"{channel}_active"] = status != "inactive"
        for field in _DAILY_AD_FIELDS:
            ad_metrics[f"{channel}_{field}"] = bucket.get(field)
        ad_metrics[f"{channel}_roi"] = round_roi(bucket.get("gmv"), bucket.get("spend"))
    return ad_metrics, channel_status


def _daily_applied_channel_orders(
    conn: sqlite3.Connection,
    shop: str,
    day: str,
    watched: set[str],
    plans: list[dict],
    coverage: str,
    unmapped_channels: set[str],
    *,
    records: list[dict] | None = None,
) -> list[dict]:
    """Return watched ztc supplement orders that actually applied to item metrics."""
    ad_by_item: dict[str, dict[str, list[dict]]] = {}
    for plan in plans:
        channel = plan["channel"]
        for iid in watched.intersection(plan["item_ids"]):
            ad_by_item.setdefault(iid, {}).setdefault(channel, []).append(plan)
    orders_by_item: dict[str, list[dict]] = {}
    source = _supplement_records(conn, shop) if records is None else records
    for rec in source:
        if rec["date"] != day or rec["item_id"] not in watched or rec["channel"] != "ztc":
            continue
        orders_by_item.setdefault(rec["item_id"], []).append(rec)
    applied: list[dict] = []
    for iid, orders in orders_by_item.items():
        ad_metrics, _ = _daily_item_ad_metrics(
            ad_by_item.get(iid, {}), coverage, unmapped_channels,
        )
        applied_keys = _deduct_ztc_channel(dict(ad_metrics), orders)
        if applied_keys:
            applied.extend(
                order for order in orders if _supplement_event_key(order) in applied_keys
            )
    return applied


def _apply_daily_ztc_order_totals(totals: dict, orders: list[dict], watched: set[str]) -> None:
    """Apply the same ztc order deductions to aggregate plan totals."""
    if not orders:
        return
    for group in ("channels", "shop_channels"):
        bucket = (totals.get(group) or {}).get("ztc")
        if not isinstance(bucket, dict):
            continue
        metrics = {
            "ztc_gmv": bucket.get("gmv"),
            "ztc_dir_orders": bucket.get("dir_orders"),
            "ztc_attributed_orders": bucket.get("attributed_orders"),
        }
        _deduct_ztc_channel(metrics, orders)
        bucket["gmv"] = metrics["ztc_gmv"]
        bucket["dir_orders"] = metrics["ztc_dir_orders"]
        bucket["attributed_orders"] = metrics["ztc_attributed_orders"]
    channels = totals.get("channels") or {}
    reliable = totals.get("coverage") in ("complete", "empty", "legacy") and not (
        totals.get("unmapped_plan_count") and watched
    )
    totals["spend"] = _sum_known(ch["spend"] for ch in channels.values()) if reliable else None
    totals["attributed_gmv"] = _sum_known(ch["gmv"] for ch in channels.values()) if reliable else None


def _daily_watched_ad_totals(
    conn: sqlite3.Connection,
    shop: str,
    day: str,
    watched: set[str],
    plans: list[dict],
    coverage: str,
    *,
    records: list[dict] | None = None,
) -> dict:
    totals = _watched_plan_totals(plans, coverage, watched)
    orders = _daily_applied_channel_orders(
        conn, shop, day, watched, plans, coverage,
        set(totals.get("unmapped_channels") or ()),
        records=records,
    )
    _apply_daily_ztc_order_totals(totals, orders, watched)
    return totals


def query_watched_daily_ad_totals(
    conn: sqlite3.Connection, day: str, shop: str | None = None,
) -> dict[str, Any]:
    """Return unique 15-day attribution plan totals for the enabled watched set."""
    active_shop = _default_shop(conn, shop)
    watched = {str(r[0]) for r in conn.execute(
        "SELECT item_id FROM watched_items WHERE shop=? AND enabled=1", (active_shop,),
    )}
    plans, coverage = _daily_campaign_plans(conn, active_shop, day)
    return {
        "shop": active_shop, "day": day,
        **_daily_watched_ad_totals(conn, active_shop, day, watched, plans, coverage),
    }


def get_watched_daily(
    conn: sqlite3.Connection,
    shop: str | None = None,
    start_date: str | None = None,
    end_date: str | None = None,
) -> dict[str, Any]:
    """Build per-link daily operating board strictly from settled daily datasets.

    Uses only settled `sycm.daily_items` + `alimama.campaigns` (never mixes intraday
    hourly live snapshots into the daily table).
    """
    active_shop = _default_shop(conn, shop)

    # 1. Load watched items & catalog metadata
    watched_order: dict[str, int] = {}
    watched_alias: dict[str, str] = {}
    watched_pict: dict[str, str] = {}
    link_titles: dict[str, str] = {}
    try:
        for r in _bq._read_latest_qn_catalog(conn, active_shop):
            if r["item_id"]:
                link_titles[str(r["item_id"])] = r["title"] or str(r["item_id"])
    except sqlite3.OperationalError:
        pass
    try:
        for idx, r in enumerate(
            conn.execute(
                "SELECT item_id, alias, title, pict_url FROM watched_items WHERE shop = ? AND enabled = 1"
                " ORDER BY sort_order ASC, added_at ASC, item_id ASC",
                (active_shop,),
            )
        ):
            iid = str(r["item_id"])
            watched_order[iid] = idx
            if r["alias"]:
                watched_alias[iid] = str(r["alias"])
            if r["pict_url"]:
                watched_pict[iid] = str(r["pict_url"])
            if r["title"] and iid not in link_titles:
                link_titles[iid] = str(r["title"])
    except sqlite3.OperationalError:
        pass

    # Discover all settled daily dates
    daily_dates: set[str] = set()
    try:
        for r in conn.execute(
            """
            SELECT DISTINCT report_date
            FROM warehouse_batch
            WHERE shop = ? AND ((dataset = 'sycm.daily_items' AND scope = 'rank')
                           OR (dataset = 'alimama.campaigns' AND scope = ?))
              AND (row_count > 0 OR status = 'empty')
            """,
            (active_shop, _bq.DAILY_CAMPAIGN_SCOPE),
        ):
            daily_dates.add(str(r["report_date"]))
    except sqlite3.OperationalError:
        pass

    all_dates_full = sorted(daily_dates)
    min_date = all_dates_full[0] if all_dates_full else None
    max_date = all_dates_full[-1] if all_dates_full else None

    settled_dates = [
        d for d in all_dates_full
        if (not start_date or d >= start_date) and (not end_date or d <= end_date)
    ]

    # Per-item per-date metrics map: item_id -> date -> row dict
    per_item_days: dict[str, dict[str, dict[str, Any]]] = {iid: {} for iid in watched_order}

    ad_totals_by_day: dict[str, dict] = {}
    supplement_records: list[dict[str, Any]] = []

    # 2. Load settled daily dates from sycm.daily_items + alimama.campaigns
    if settled_dates:
        placeholders = ",".join("?" for _ in settled_dates)
        # The earliest selected date may need its predecessor's rank to compute
        # the same fallback CQC as a wider date range.  Load only that one date
        # for the fallback calculation, never as a board row.
        rank_dates = list(settled_dates)
        prev_settled_market_rank_date: str | None = None
        try:
            prev_row = conn.execute(
                "SELECT MAX(report_date) FROM warehouse_batch "
                "WHERE shop = ? AND dataset = 'sycm.daily_market_rank' AND scope = 'rank' "
                "AND report_date < ? "
                "AND status IN ('matched_count', 'returned', 'empty', 'partial', 'error')",
                (active_shop, settled_dates[0]),
            ).fetchone()
            if prev_row and prev_row[0]:
                prev_settled_market_rank_date = str(prev_row[0])
                rank_dates.insert(0, prev_settled_market_rank_date)
        except sqlite3.OperationalError:
            pass
        rank_placeholders = ",".join("?" for _ in rank_dates)
        # 2a. sycm.daily_items
        item_metrics_by_day: dict[tuple[str, str], dict[str, float]] = {}
        try:
            for r in conn.execute(
                f"""
                SELECT report_date, entity_id, metric, value
                FROM warehouse_metric
                WHERE shop = ? AND dataset = 'sycm.daily_items' AND scope = 'rank' AND report_date IN ({placeholders})
                  AND metric IN ('payAmt', 'sucRefundAmt', 'rfdSucGoodsAmt', 'itmUv', 'payItmCnt', 'payByrCnt', 'itemCartCnt', 'itemCltByrCnt', 'seGuideUv', 'seGuidePayByrCnt')
                """,
                (active_shop, *settled_dates),
            ):
                iid = str(r["entity_id"])
                if watched_order and iid not in watched_order:
                    continue
                item_metrics_by_day.setdefault((iid, str(r["report_date"])), {})[str(r["metric"])] = float(r["value"])
        except sqlite3.OperationalError:
            pass

        ad_by_item_day: dict[tuple[str, str], dict[str, list[dict]]] = {}
        candidate_iids = set(watched_order) or {key[0] for key in item_metrics_by_day}
        daily_plans = _daily_campaign_plans_batch(
            conn, active_shop, settled_dates,
        )
        watched_set = set(watched_order)
        supplement_records = _supplement_records(conn, active_shop)
        supplement_by_day: dict[str, list[dict]] = {}
        for rec in supplement_records:
            if rec["item_id"] in watched_set and rec["channel"] == "ztc":
                supplement_by_day.setdefault(rec["date"], []).append(rec)
        for dt in settled_dates:
            plans, coverage = daily_plans.get(dt, ([], "unavailable"))
            ad_totals_by_day[dt] = _daily_watched_ad_totals(
                conn, active_shop, dt, watched_set, plans, coverage,
                records=supplement_by_day.get(dt, []),
            )
            ad_totals_by_day[dt]["plans"] = plans
            for campaign in plans:
                ch = campaign["channel"]
                for iid in candidate_iids.intersection(campaign["item_ids"]):
                    ad_by_item_day.setdefault((iid, dt), {}).setdefault(ch, []).append(campaign)

        # 2c. sycm.daily_item_flow -> exact 无线端「手淘搜索-商品及其他」settled daily UV & payByrCnt
        flow_fetched: set[tuple[str, str]] = set()
        flow_empty: set[tuple[str, str]] = set()
        flow_search_item: dict[tuple[str, str], dict[str, float]] = {}
        try:
            for r in conn.execute(
                f"""
                SELECT report_date, scope, row_count, status
                FROM warehouse_batch
                WHERE shop = ? AND dataset = 'sycm.daily_item_flow' AND report_date IN ({placeholders})
                """,
                (active_shop, *settled_dates),
            ):
                if r["status"] in ("matched_count", "returned", "empty"):
                    parts = str(r["scope"] or "").split(":")
                    if len(parts) >= 3 and parts[0] == "day":
                        key = (parts[2], str(r["report_date"]))
                        flow_fetched.add(key)
                        if r["status"] == "empty" and r["row_count"] == 0:
                            flow_empty.add(key)
            for r in conn.execute(
                f"""
                SELECT r.report_date,
                       json_extract(r.attrs, '$.item_id') AS item_id,
                       m.metric,
                       m.value
                FROM warehouse_row r
                JOIN warehouse_batch b USING (shop, dataset, report_date, scope)
                LEFT JOIN warehouse_metric m
                  ON m.shop = r.shop AND m.dataset = r.dataset
                 AND m.report_date = r.report_date AND m.scope = r.scope
                 AND m.entity_id = r.entity_id
                 AND m.metric IN ('uv', 'payByrCnt')
                WHERE r.shop = ? AND r.dataset = 'sycm.daily_item_flow'
                  AND r.report_date IN ({placeholders})
                  AND json_extract(r.attrs, '$.pageName') = '手淘搜索-商品及其他'
                  AND b.status IN ('matched_count', 'returned', 'empty')
                """,
                (active_shop, *settled_dates),
            ):
                iid = str(r["item_id"] or "").strip()
                if not iid:
                    continue
                if watched_order and iid not in watched_order:
                    continue
                flow = flow_search_item.setdefault((iid, str(r["report_date"])), {})
                if r["metric"] is not None:
                    flow[str(r["metric"])] = float(r["value"])
        except sqlite3.OperationalError:
            pass

        # 2d. sycm.daily_market_rank -> 市场排行（日榜）排名与环比
        market_rank_by_item_day: dict[tuple[str, str], dict[str, Any]] = {}
        try:
            for r in conn.execute(
                f"""
                SELECT r.report_date, r.entity_id, r.attrs,
                       MAX(CASE WHEN m.metric = 'cateRankId' THEN m.value END) AS cate_rank_id,
                       MAX(CASE WHEN m.metric = 'cateRankCycleCqc' THEN m.value END) AS cate_rank_cqc
                FROM warehouse_row r
                JOIN warehouse_batch b USING (shop, dataset, report_date, scope)
                LEFT JOIN warehouse_metric m
                  ON m.shop = r.shop AND m.dataset = r.dataset
                 AND m.report_date = r.report_date AND m.scope = r.scope
                 AND m.entity_id = r.entity_id
                 AND m.metric IN ('cateRankId', 'cateRankCycleCqc')
                WHERE r.shop = ? AND r.dataset = 'sycm.daily_market_rank'
                  AND r.scope = 'rank' AND r.report_date IN ({rank_placeholders})
                  AND b.status IN ('matched_count', 'returned', 'empty', 'partial', 'error')
                GROUP BY r.report_date, r.entity_id, r.attrs
                """,
                (active_shop, *rank_dates),
            ):
                iid = str(r["entity_id"] or "").strip()
                if not iid:
                    continue
                if watched_order and iid not in watched_order:
                    continue
                try:
                    attrs = json.loads(r["attrs"] or "{}")
                except (TypeError, ValueError):
                    attrs = {}
                if not isinstance(attrs, dict):
                    attrs = {}
                rank_value = r["cate_rank_id"]
                status = str(
                    attrs.get("status") or ("ranked" if rank_value is not None else "missing")
                ).strip().lower() or "missing"
                rank_int = None
                if status == "ranked" and rank_value is not None:
                    try:
                        rank_int = int(round(float(rank_value)))
                    except (TypeError, ValueError):
                        rank_int = None
                cqc = None
                if r["cate_rank_cqc"] is not None:
                    try:
                        cqc = int(round(float(r["cate_rank_cqc"])))
                    except (TypeError, ValueError):
                        cqc = None
                market_rank_by_item_day[(iid, str(r["report_date"]))] = {
                    "status": status,
                    "rank": rank_int,
                    "cqc": cqc,
                    "cate_id": str(attrs.get("cate_id") or attrs.get("cateId") or ""),
                    "cate_name": str(attrs.get("cate_name") or ""),
                    "error": str(attrs.get("error") or ""),
                }
        except sqlite3.OperationalError:
            pass

        for iid in candidate_iids:
            for dt in settled_dates:
                im = item_metrics_by_day.get((iid, dt))
                am = ad_by_item_day.get((iid, dt))
                fm = flow_search_item.get((iid, dt))
                has_flow_day = (iid, dt) in flow_fetched
                if not im and not am and not has_flow_day:
                    continue
                im = im or {}
                am = am or {}
                ad_metrics, channel_status = _daily_item_ad_metrics(
                    am,
                    ad_totals_by_day[dt]["coverage"],
                    set(ad_totals_by_day[dt].get("unmapped_channels") or ()),
                )
                confirmed_empty = (iid, dt) in flow_empty and fm is None
                search_uv = 0.0 if confirmed_empty else (fm or {}).get("uv")
                search_pay = 0.0 if confirmed_empty else (fm or {}).get("payByrCnt")
                market_rank = market_rank_by_item_day.get((iid, dt)) or {
                    "status": "missing", "rank": None, "cqc": None,
                    "cate_id": "", "cate_name": "", "error": "",
                }
                market_rank_cqc = market_rank.get("cqc")
                if market_rank_cqc is None and market_rank.get("status") == "ranked":
                    if dt == settled_dates[0] and prev_settled_market_rank_date:
                        prev_day = prev_settled_market_rank_date
                    else:
                        try:
                            prev_day = (date.fromisoformat(dt) - timedelta(days=1)).isoformat()
                        except ValueError:
                            prev_day = ""
                    prev_market_rank = market_rank_by_item_day.get((iid, prev_day)) or {}
                    prev_rank_value = prev_market_rank.get("rank")
                    curr_rank_value = market_rank.get("rank")
                    prev_cate = str(prev_market_rank.get("cate_id") or "").strip()
                    curr_cate = str(market_rank.get("cate_id") or "").strip()
                    same_cate = not (prev_cate and curr_cate) or prev_cate == curr_cate
                    if (
                        prev_market_rank.get("status") == "ranked"
                        and prev_rank_value is not None
                        and curr_rank_value is not None
                        and same_cate
                    ):
                        market_rank_cqc = int(prev_rank_value) - int(curr_rank_value)
                per_item_days.setdefault(iid, {})[dt] = {
                    "date": dt,
                    "source": "daily",
                    "snapshot_time": None,
                    "ad_channel_status": channel_status,
                    "ad_attribution_scope": _bq.DAILY_CAMPAIGN_SCOPE,
                    "metrics": {
                        "pay_amt": im.get("payAmt"),
                        "refund_amt": im.get("sucRefundAmt"),
                        "pay_refund_amt": im.get("rfdSucGoodsAmt"),
                        "uv": im.get("itmUv"),
                        "pay_units": im.get("payItmCnt"),
                        "pay_buyers": im.get("payByrCnt"),
                        "cart_cnt": im.get("itemCartCnt"),
                        "collect_cnt": im.get("itemCltByrCnt"),
                        "search_item_uv": search_uv,
                        "search_item_pay_buyers": search_pay,
                        "market_rank": market_rank.get("rank") if market_rank.get("status") == "ranked" else None,
                        "market_rank_status": market_rank.get("status") or "missing",
                        "market_rank_cqc": market_rank_cqc,
                        "market_rank_cate_name": market_rank.get("cate_name") or "",
                        "market_rank_error": market_rank.get("error") or "",
                        **ad_metrics,
                    },
                }

    ordered_iids = sorted(
        per_item_days.keys(),
        key=lambda iid: (0 if iid in watched_order else 1, watched_order.get(iid, 999999), iid),
    )
    board: list[dict[str, Any]] = []
    for iid in ordered_iids:
        day_map = per_item_days[iid]
        rows = [day_map[d] for d in sorted(day_map.keys())]
        board.append({
            "item_id": iid,
            "title": link_titles.get(iid, iid),
            "alias": watched_alias.get(iid, ""),
            "pict_url": watched_pict.get(iid, ""),
            "watched": iid in watched_order,
            "rows": rows,
        })

    # Compute missing settled daily dates over recent 30 days (up to yesterday)
    yesterday = datetime.now(CN).date() - timedelta(days=1)
    recent_30 = [(yesterday - timedelta(days=i)).isoformat() for i in range(29, -1, -1)]
    settled_sycm: set[str] = set()
    empty_sycm: set[str] = set()
    settled_ad: set[str] = set()
    empty_ad: set[str] = set()
    settled_flow: set[tuple[str, str]] = set()
    empty_flow: set[tuple[str, str]] = set()
    try:
        for r in conn.execute(
            """
            SELECT dataset, report_date, scope, row_count, status, source_count, note
            FROM warehouse_batch
            WHERE shop = ? AND dataset IN ('sycm.daily_items', 'alimama.campaigns', 'sycm.daily_item_flow')
            """,
            (active_shop,),
        ):
            ds = str(r["dataset"])
            report_day = str(r["report_date"])
            if ds == "sycm.daily_items" and r["scope"] == "rank":
                cov = daily_batch_coverage(ds, r["status"], r["row_count"], r["source_count"], r["note"])
                if cov in ("complete", "empty"):
                    settled_sycm.add(report_day)
                    if cov == "empty":
                        empty_sycm.add(report_day)
            elif ds == "alimama.campaigns" and r["scope"] == _bq.DAILY_CAMPAIGN_SCOPE:
                cov = daily_batch_coverage(ds, r["status"], r["row_count"], r["source_count"], r["note"])
                if cov in ("complete", "empty"):
                    settled_ad.add(report_day)
                    if cov == "empty":
                        empty_ad.add(report_day)
            elif ds == "sycm.daily_item_flow" and r["status"] in ("matched_count", "returned", "empty"):
                parts = str(r["scope"] or "").split(":")
                if len(parts) >= 3 and parts[0] == "day":
                    key = (parts[2], report_day)
                    settled_flow.add(key)
                    if r["status"] == "empty" and int(r["row_count"] or 0) == 0:
                        empty_flow.add(key)
    except sqlite3.OperationalError:
        pass
    watched_iids_list = list(watched_order.keys())
    missing_set = {
        d for d in recent_30
        if (d not in settled_sycm)
        or (d not in settled_ad)
        or any((iid, d) not in settled_flow for iid in watched_iids_list)
    }
    # Settled day whose tracked non-zero campaigns still lack an item mapping:
    # daily attribution is incomplete until the official mapping backfill runs.
    if watched_iids_list:
        for d in recent_30:
            totals = ad_totals_by_day.get(d)
            if totals and int(totals.get("unmapped_plan_count") or 0) > 0:
                missing_set.add(d)
    # Yesterday settled as "empty" across sycm, alimama and every watched item's
    # flow is almost certainly a collection miss, not a confirmed no-delivery day.
    # Older empty days stay settled so historical no-delivery days are not retried.
    yesterday_iso = yesterday.isoformat()
    if (
        watched_iids_list
        and yesterday_iso in empty_sycm
        and yesterday_iso in empty_ad
        and all((iid, yesterday_iso) in empty_flow for iid in watched_iids_list)
    ):
        missing_set.add(yesterday_iso)
    missing_daily_dates = [d for d in recent_30 if d in missing_set]
    _apply_daily_supplements(conn, active_shop, board, records=supplement_records)

    return {
        "shop": active_shop,
        "date_range": {"min_date": min_date, "max_date": max_date},
        "available_dates": all_dates_full,
        "missing_daily_dates": missing_daily_dates,
        "link_daily_board": board,
        "daily_ad_totals": ad_totals_by_day,
    }


def get_watched_sku(
    conn: sqlite3.Connection,
    shop: str | None = None,
    item_id: str | None = None,
    *,
    mode: str = "live",
    start_date: str | None = None,
    end_date: str | None = None,
) -> dict[str, Any]:
    """Read cached SKU sales/inventory rows from `sycm.sku_sales` for a watched item and window."""
    active_shop = _default_shop(conn, shop)
    watched = list_watched_items(conn, active_shop, include_candidates=False).get("items") or []
    target_iid = str(item_id or "").strip()
    if not target_iid and watched:
        target_iid = str(watched[0]["item_id"])

    mode_clean = "live" if str(mode or "live").strip().lower() == "live" else "range"
    today_iso = datetime.now(CN).date().isoformat()
    yesterday_iso = (datetime.now(CN).date() - timedelta(days=1)).isoformat()
    s_str = str(start_date or yesterday_iso).strip() if mode_clean != "live" else today_iso
    e_str = str(end_date or s_str).strip() if mode_clean != "live" else s_str

    if mode_clean == "live":
        scope = f"live:{target_iid}"
    elif s_str == e_str:
        scope = f"day:{s_str}:{target_iid}"
    else:
        scope = f"range:{s_str}_{e_str}:{target_iid}"

    batch = None
    rows_out: list[dict[str, Any]] = []
    if target_iid:
        try:
            if mode_clean == "live":
                batch = conn.execute(
                    """
                    SELECT report_date, observed_at, row_count, status, note
                    FROM warehouse_batch
                    WHERE shop = ? AND dataset = 'sycm.sku_sales' AND report_date = ? AND scope = ?
                    ORDER BY observed_at DESC LIMIT 1
                    """,
                    (active_shop, today_iso, scope),
                ).fetchone()
            else:
                batch = conn.execute(
                    """
                    SELECT report_date, observed_at, row_count, status, note
                    FROM warehouse_batch
                    WHERE shop = ? AND dataset = 'sycm.sku_sales' AND scope = ?
                    ORDER BY observed_at DESC LIMIT 1
                    """,
                    (active_shop, scope),
                ).fetchone()
        except sqlite3.OperationalError:
            batch = None

        if batch is not None:
            r_date = str(batch["report_date"])
            meta_map: dict[str, dict[str, Any]] = {}
            for r in conn.execute(
                """
                SELECT entity_id, title, attrs
                FROM warehouse_row
                WHERE shop = ? AND dataset = 'sycm.sku_sales' AND report_date = ? AND scope = ?
                """,
                (active_shop, r_date, scope),
            ):
                attrs = {}
                try:
                    attrs = json.loads(r["attrs"] or "{}")
                except ValueError:
                    pass
                meta_map[str(r["entity_id"])] = {
                    "sku_id": str(attrs.get("sku_id") or r["entity_id"]),
                    "sku_name": str(attrs.get("sku_name") or r["title"] or r["entity_id"]),
                    "update_time": str(attrs.get("update_time") or ""),
                    "fetch_mode": str(attrs.get("mode") or mode_clean),
                }

            metrics_map: dict[str, dict[str, float]] = {}
            for r in conn.execute(
                """
                SELECT entity_id, metric, value
                FROM warehouse_metric
                WHERE shop = ? AND dataset = 'sycm.sku_sales' AND report_date = ? AND scope = ?
                """,
                (active_shop, r_date, scope),
            ):
                metrics_map.setdefault(str(r["entity_id"]), {})[str(r["metric"])] = float(r["value"])

            for eid, meta in meta_map.items():
                mm = metrics_map.get(eid, {})
                pay_amt = mm.get("payAmt")
                pay_units = mm.get("payItmCnt")
                pay_buyers = mm.get("payByrCnt")
                cart_cnt = mm.get("cartCnt")
                unit_price = (pay_amt / pay_units) if (pay_amt is not None and pay_units and pay_units > 0) else None
                rows_out.append({
                    "sku_id": meta["sku_id"],
                    "sku_name": meta["sku_name"],
                    "pay_amt": round(pay_amt, 2) if pay_amt is not None else None,
                    "pay_units": pay_units,
                    "pay_buyers": pay_buyers,
                    "cart_cnt": cart_cnt,
                    "unit_price": round(unit_price, 2) if unit_price is not None else None,
                    "current_stock": mm.get("currentStockCnt"),
                    "recent7_pay_cnt": mm.get("recent7PayCnt"),
                    "sell_rate": mm.get("sellRate"),
                    "stock_days": mm.get("stockDays"),
                })

    total_pay_amt = round(sum(r["pay_amt"] or 0.0 for r in rows_out), 2)
    total_pay_units = sum(r["pay_units"] or 0.0 for r in rows_out)
    total_pay_buyers = sum(r["pay_buyers"] or 0.0 for r in rows_out)
    total_cart_cnt = sum(r["cart_cnt"] or 0.0 for r in rows_out)
    total_stock = sum(r["current_stock"] or 0.0 for r in rows_out) if any(r["current_stock"] is not None for r in rows_out) else None
    total_recent7 = sum(r["recent7_pay_cnt"] or 0.0 for r in rows_out) if any(r["recent7_pay_cnt"] is not None for r in rows_out) else None

    for r in rows_out:
        r["amt_share"] = (r["pay_amt"] / total_pay_amt) if (r["pay_amt"] is not None and total_pay_amt > 0) else None
        r["unit_share"] = (r["pay_units"] / total_pay_units) if (r["pay_units"] is not None and total_pay_units > 0) else None

    rows_out.sort(key=lambda r: (-(r["pay_amt"] or 0.0), -(r["pay_units"] or 0.0), -(r["cart_cnt"] or 0.0), r["sku_id"]))

    return {
        "shop": active_shop,
        "item_id": target_iid,
        "mode": mode_clean,
        "start_date": s_str,
        "end_date": e_str,
        "scope": scope,
        "has_data": batch is not None,
        "observed_at": str(batch["observed_at"]) if batch is not None else None,
        "note": str(batch["note"]) if batch is not None else "",
        "totals": {
            "sku_count": len(rows_out),
            "pay_amt": total_pay_amt,
            "pay_units": total_pay_units,
            "pay_buyers": total_pay_buyers,
            "cart_cnt": total_cart_cnt,
            "current_stock": total_stock,
            "recent7_pay_cnt": total_recent7,
        },
        "rows": rows_out,
    }


def _dedupe_roots(items: list[str] | None) -> list[str]:
    out: list[str] = []
    seen: set[str] = set()
    for item in items or []:
        rw = str(item or "").strip()
        if rw and rw.lower() not in seen:
            seen.add(rw.lower())
            out.append(rw)
    return out


def get_title_analysis_roots(conn: sqlite3.Connection, shop: str, item_id: str) -> list[str] | None:
    iid = str(item_id or "").strip()
    if not iid:
        return None
    key = f"title_analysis_roots:{shop}:{iid}"
    try:
        row = conn.execute("SELECT value_json FROM miao_settings WHERE key = ?", (key,)).fetchone()
        if row:
            saved = json.loads(row["value_json"])
            if isinstance(saved, list):
                return _dedupe_roots([x for x in saved if isinstance(x, str)])
    except (sqlite3.OperationalError, ValueError, TypeError):
        pass
    return None


def compute_root_word_analysis(
    words: list[dict[str, Any]],
    se_keywords: list[dict[str, Any]],
    extra_roots: list[str] | None = None,
    custom_roots: list[str] | None = None,
) -> dict[str, Any]:
    """Pivot-table style root-word analysis: aggregate se_keyword metrics per root word."""
    default_words = _dedupe_roots([str(w.get("word") or "") for w in (words or [])])
    title_word_set = {w.lower() for w in default_words}
    roots: list[tuple[str, bool]] = []
    seen: set[str] = set()
    base_roots = _dedupe_roots(custom_roots) if custom_roots is not None else default_words
    for rw in base_roots:
        low = rw.lower()
        if low not in seen:
            seen.add(low)
            roots.append((rw, low in title_word_set))
    for rw in _dedupe_roots(extra_roots):
        low = rw.lower()
        if low not in seen:
            seen.add(low)
            roots.append((rw, low in title_word_set))

    rows: list[dict[str, Any]] = []
    for root_word, in_title in roots:
        needle = root_word.lower()
        uv_sum = 0.0
        pay_sum = 0.0
        clt_sum = 0.0
        cart_sum = 0.0
        matched: list[dict[str, Any]] = []
        for sk in se_keywords or []:
            kw = str(sk.get("keyword") or "")
            if needle in kw.lower():
                u = float(sk.get("uv") or 0.0)
                p = float(sk.get("pay_buyers") or 0.0)
                c = float(sk.get("collect_buyers") or 0.0)
                ca = float(sk.get("cart_cnt") or 0.0)
                uv_sum += u
                pay_sum += p
                clt_sum += c
                cart_sum += ca
                matched.append({
                    "keyword": kw,
                    "uv": u,
                    "pay_buyers": p,
                    "pay_rate": sk.get("pay_rate"),
                    "cart_cnt": ca,
                })
        matched.sort(key=lambda x: (-x["uv"], -x["pay_buyers"]))
        rows.append({
            "root": root_word,
            "in_title": in_title,
            "matched_count": len(matched),
            "uv": uv_sum,
            "pay_buyers": pay_sum,
            "pay_rate": (pay_sum / uv_sum) if uv_sum > 0 else None,
            "collect_buyers": clt_sum,
            "cart_cnt": cart_sum,
            "matched_keywords": matched,
        })

    rows.sort(key=lambda r: (-r["uv"], -r["pay_buyers"], r["root"]))

    # Grand total across all search keywords (deduplicated at search-term level)
    total_uv = sum(float(sk.get("uv") or 0.0) for sk in (se_keywords or []))
    total_pay = sum(float(sk.get("pay_buyers") or 0.0) for sk in (se_keywords or []))
    total_clt = sum(float(sk.get("collect_buyers") or 0.0) for sk in (se_keywords or []))
    total_cart = sum(float(sk.get("cart_cnt") or 0.0) for sk in (se_keywords or []))

    # Sum of roots (Excel pivot table style)
    root_uv_sum = sum(r["uv"] for r in rows)
    root_pay_sum = sum(r["pay_buyers"] for r in rows)

    return {
        "rows": rows,
        "totals": {
            "search_term_count": len(se_keywords or []),
            "uv": total_uv,
            "pay_buyers": total_pay,
            "pay_rate": (total_pay / total_uv) if total_uv > 0 else None,
            "collect_buyers": total_clt,
            "cart_cnt": total_cart,
            "root_uv_sum": root_uv_sum,
            "root_pay_sum": root_pay_sum,
            "root_pay_rate": (root_pay_sum / root_uv_sum) if root_uv_sum > 0 else None,
        },
    }


def get_watched_title(
    conn: sqlite3.Connection,
    shop: str | None = None,
    item_id: str | None = None,
    *,
    start_date: str | None = None,
    end_date: str | None = None,
    extra_roots: list[str] | None = None,
    custom_roots: list[str] | None = None,
) -> dict[str, Any]:
    """Read cached title analysis & keyword lists from `sycm.title_analysis`."""
    active_shop = _default_shop(conn, shop)
    watched = list_watched_items(conn, active_shop, include_candidates=False).get("items") or []
    target_iid = str(item_id or "").strip()
    if not target_iid and watched:
        target_iid = str(watched[0]["item_id"])

    yesterday_iso = (datetime.now(CN).date() - timedelta(days=1)).isoformat()
    s_str = str(start_date or (datetime.now(CN).date() - timedelta(days=7)).isoformat()).strip()
    e_str = str(end_date or yesterday_iso).strip()
    scope = f"{s_str}_{e_str}:{target_iid}"

    batch = None
    bundle: dict[str, Any] = {}
    if target_iid:
        try:
            batch = conn.execute(
                """
                SELECT report_date, observed_at, note
                FROM warehouse_batch
                WHERE shop = ? AND dataset = 'sycm.title_analysis' AND scope = ?
                ORDER BY observed_at DESC LIMIT 1
                """,
                (active_shop, scope),
            ).fetchone()
        except sqlite3.OperationalError:
            batch = None

        if batch is not None:
            row = conn.execute(
                """
                SELECT attrs FROM warehouse_row
                WHERE shop = ? AND dataset = 'sycm.title_analysis' AND report_date = ? AND scope = ?
                LIMIT 1
                """,
                (active_shop, str(batch["report_date"]), scope),
            ).fetchone()
            if row and row["attrs"]:
                try:
                    bundle = json.loads(row["attrs"])
                except ValueError:
                    bundle = {}

    words_list = bundle.get("words") or []
    se_list = bundle.get("se_keyword") or []
    has_search_export = bundle.get("se_keyword_source") == "sycm_export"
    default_roots = _dedupe_roots([str(w.get("word") or "") for w in words_list])
    saved_roots = get_title_analysis_roots(conn, active_shop, target_iid) if custom_roots is None else _dedupe_roots(custom_roots)
    effective_roots = list(saved_roots) if saved_roots is not None else list(default_roots)
    if extra_roots:
        effective_roots = _dedupe_roots(effective_roots + list(extra_roots))
    root_analysis = {"rows": [], "totals": {}}
    if has_search_export:
        root_analysis = compute_root_word_analysis(
            words_list,
            se_list,
            extra_roots=extra_roots,
            custom_roots=saved_roots,
        )

    # Collect cached historical title analysis snapshots and single-day dates for this item
    history_records: list[dict[str, Any]] = []
    avail_single_dates_set: set[str] = set()
    if target_iid:
        try:
            suffix = f":{target_iid}"
            seen_scopes: set[str] = set()
            for r in conn.execute(
                """
                SELECT b.scope, b.report_date, b.observed_at, b.note, r.attrs
                FROM warehouse_batch b
                LEFT JOIN warehouse_row r
                  ON r.shop = b.shop AND r.dataset = b.dataset
                 AND r.report_date = b.report_date AND r.scope = b.scope
                WHERE b.shop = ? AND b.dataset = 'sycm.title_analysis'
                  AND b.row_count > 0 AND b.scope LIKE ?
                ORDER BY b.observed_at DESC
                """,
                (active_shop, f"%{suffix}"),
            ):
                sc = str(r["scope"] or "")
                if not sc.endswith(suffix) or sc in seen_scopes:
                    continue
                rng = sc[:-len(suffix)]
                if "_" not in rng:
                    continue
                hs, he = rng.split("_", 1)
                if len(hs) != 10 or len(he) != 10:
                    continue
                seen_scopes.add(sc)
                try:
                    d_days = (date.fromisoformat(he) - date.fromisoformat(hs)).days + 1
                except ValueError:
                    d_days = 0
                if hs == he:
                    avail_single_dates_set.add(hs)
                rec_bundle: dict[str, Any] = {}
                if r["attrs"]:
                    try:
                        rec_bundle = json.loads(r["attrs"])
                    except ValueError:
                        rec_bundle = {}
                history_records.append({
                    "scope": sc,
                    "start_date": hs,
                    "end_date": he,
                    "days": d_days,
                    "observed_at": str(r["observed_at"] or ""),
                    "word_count": len(rec_bundle.get("words") or []),
                    "search_term_count": len(rec_bundle.get("se_keyword") or []),
                    "has_search_export": rec_bundle.get("se_keyword_source") == "sycm_export",
                })
        except sqlite3.OperationalError:
            pass
    avail_single_dates = sorted(avail_single_dates_set, reverse=True)

    # Load latest cached market search rank for this item's category (or shop fallback)
    today_iso = datetime.now(CN).date().isoformat()
    item_cate_id = ""
    if target_iid:
        try:
            crow = conn.execute(
                """
                SELECT attrs FROM warehouse_row
                WHERE shop = ? AND dataset = 'sycm.daily_items' AND entity_id = ?
                ORDER BY report_date DESC LIMIT 1
                """,
                (active_shop, target_iid),
            ).fetchone()
            if crow and crow["attrs"]:
                cattrs = json.loads(crow["attrs"])
                cid_val = cattrs.get("cateId") or cattrs.get("cateLevel2Id")
                if cid_val:
                    item_cate_id = str(cid_val).strip()
            if not item_cate_id:
                srow = conn.execute(
                    "SELECT value_json FROM miao_settings WHERE key = ?",
                    (f"item_cate:{active_shop}:{target_iid}",),
                ).fetchone()
                if srow and srow["value_json"]:
                    saved_c = json.loads(srow["value_json"])
                    if isinstance(saved_c, dict) and saved_c.get("cate_id"):
                        item_cate_id = str(saved_c["cate_id"]).strip()
        except (sqlite3.OperationalError, ValueError, TypeError):
            pass

    rank_batch = None
    rank_bundle: dict[str, Any] = {}
    try:
        if item_cate_id:
            rank_batch = conn.execute(
                """
                SELECT report_date, scope, observed_at, note
                FROM warehouse_batch
                WHERE shop = ? AND dataset = 'sycm.market_search_rank' AND scope = ? AND row_count > 0
                ORDER BY report_date DESC, observed_at DESC LIMIT 1
                """,
                (active_shop, item_cate_id),
            ).fetchone()
        elif not target_iid:
            rank_batch = conn.execute(
                """
                SELECT report_date, scope, observed_at, note
                FROM warehouse_batch
                WHERE shop = ? AND dataset = 'sycm.market_search_rank' AND row_count > 0
                ORDER BY report_date DESC, observed_at DESC LIMIT 1
                """,
                (active_shop,),
            ).fetchone()
        if rank_batch is not None:
            rrow = conn.execute(
                """
                SELECT attrs FROM warehouse_row
                WHERE shop = ? AND dataset = 'sycm.market_search_rank'
                  AND report_date = ? AND scope = ?
                LIMIT 1
                """,
                (active_shop, str(rank_batch["report_date"]), str(rank_batch["scope"])),
            ).fetchone()
            if rrow and rrow["attrs"]:
                try:
                    rank_bundle = json.loads(rrow["attrs"])
                except ValueError:
                    rank_bundle = {}
    except sqlite3.OperationalError:
        rank_batch = None

    has_today_rank = bool(
        rank_batch is not None
        and rank_bundle
        and (
            str(rank_batch["report_date"]) == yesterday_iso
            or str(rank_batch["observed_at"] or "")[:10] == today_iso
        )
        and (not item_cate_id or str(rank_batch["scope"]) == item_cate_id)
    )
    market_search_rank = {
        "cate_id": item_cate_id or str(rank_bundle.get("cate_id") or (rank_batch["scope"] if rank_batch else "")),
        "cate_name": str(rank_bundle.get("cate_name") or ""),
        "has_data": bool(rank_bundle),
        "has_today_data": has_today_rank,
        "data_date": str(rank_bundle.get("data_date") or (rank_batch["report_date"] if rank_batch else "")),
        "observed_at": str(rank_batch["observed_at"]) if rank_batch is not None else None,
        "windows": rank_bundle.get("windows") or {},
    }

    return {
        "shop": active_shop,
        "item_id": target_iid,
        "start_date": s_str,
        "end_date": e_str,
        "scope": scope,
        "has_data": batch is not None and bool(bundle),
        "available_single_dates": avail_single_dates,
        "history_records": history_records,
        "observed_at": str(batch["observed_at"]) if batch is not None else None,
        "note": str(batch["note"]) if batch is not None else "",
        "words": words_list,
        "default_roots": default_roots,
        "analysis_roots": effective_roots,
        "has_custom_roots": saved_roots is not None,
        "recommend": bundle.get("recommend") or {},
        "se_keyword": se_list,
        "has_search_export": has_search_export,
        "core_keyword": bundle.get("core_keyword") or [],
        "prop_keyword": bundle.get("prop_keyword") or [],
        "root_analysis": root_analysis,
        "market_search_rank": market_search_rank,
    }


def list_sync_jobs(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    try:
        rows = conn.execute(
            "SELECT * FROM sync_jobs ORDER BY schedule_hourly DESC, job_id ASC"
        ).fetchall()
    except sqlite3.OperationalError:
        return []
    out = []
    for r in rows:
        d = dict(r)
        try:
            d["capabilities"] = json.loads(d.pop("capabilities_json"))
        except ValueError:
            d["capabilities"] = []
        d["schedule_hourly"] = bool(d["schedule_hourly"])
        d["enabled"] = bool(d["enabled"])
        out.append(d)
    return out


def list_sync_runs(conn: sqlite3.Connection, limit: int = 20) -> list[dict[str, Any]]:
    try:
        rows = conn.execute(
            "SELECT * FROM sync_runs ORDER BY started_at DESC LIMIT ?",
            (max(1, min(int(limit), 100)),),
        ).fetchall()
        return [dict(r) for r in rows]
    except sqlite3.OperationalError:
        return []


_READONLY_SQL_RE = re.compile(r"^\s*(SELECT|WITH|PRAGMA\s+table_info)\b", re.I)
_FORBIDDEN_SQL_RE = re.compile(r"\b(INSERT|UPDATE|DELETE|DROP|ALTER|CREATE|REPLACE|ATTACH|DETACH|VACUUM)\b", re.I)


def execute_readonly_sql(
    conn: sqlite3.Connection,
    sql: str,
    limit: int = 200,
) -> dict[str, Any]:
    """Safely execute a read-only SQL query for Agent ad-hoc exploration."""
    clean = sql.strip().rstrip(";")
    if not clean or not _READONLY_SQL_RE.match(clean) or _FORBIDDEN_SQL_RE.search(clean):
        raise ValueError("仅允许只读 SELECT / WITH 查询语句。")
    limit = max(1, min(int(limit), 500))
    cur = conn.execute(clean)
    cols = [d[0] for d in (cur.description or [])]
    rows = [dict(zip(cols, r)) for r in cur.fetchmany(limit)]
    truncated = cur.fetchone() is not None
    return {"columns": cols, "row_count": len(rows), "truncated": truncated, "rows": rows}


def _normalize_ad_scene(scene: str | None, biz: str | None, title: str | None) -> str:
    s = (scene or "").strip()
    b = (biz or "").strip()
    t = (title or "").strip()
    if "全站" in s or b in ("wholesite", "onebpSite") or "全站" in t:
        return "货品全站推广"
    if "人群" in s or b in ("crowd", "onebpDisplay") or "人群" in t:
        return "精准人群推广"
    if "关键词" in s or b in ("keyword", "onebpSearch") or "关键词" in t:
        return "关键词推广"
    return s or b or "其他推广"


def get_watched_campaigns(
    conn: sqlite3.Connection,
    shop: str | None = None,
    start_date: str | None = None,
    end_date: str | None = None,
    hourly_date: str | None = None,
) -> dict[str, Any]:
    """Return watched products grouped with all mapped Alimama campaigns (historical + latest live + hourly)."""
    active_shop = _default_shop(conn, shop)
    min_d, max_d = _bq._date_bounds(conn, active_shop)
    # Also consider alimama.campaigns bounds if wider than default bounds
    camp_bounds = conn.execute(
        "SELECT MIN(report_date) AS min_d, MAX(report_date) AS max_d FROM warehouse_batch WHERE shop = ? AND dataset = 'alimama.campaigns' AND scope = '15d'",
        (active_shop,),
    ).fetchone()
    if camp_bounds:
        if camp_bounds["min_d"] and (not min_d or camp_bounds["min_d"] < min_d):
            min_d = camp_bounds["min_d"]
        if camp_bounds["max_d"] and (not max_d or camp_bounds["max_d"] > max_d):
            max_d = camp_bounds["max_d"]
    s = start_date or min_d or ""
    e = end_date or max_d or ""

    # Load watched items (including pict_url & qn_state)
    watched_list: list[dict[str, Any]] = []
    try:
        watched_rows = conn.execute(
            """
            SELECT w.item_id, w.alias, w.title AS watched_title, w.pict_url, w.added_at
            FROM watched_items w
            WHERE w.shop = ? AND w.enabled = 1
            ORDER BY w.sort_order ASC, w.added_at ASC, w.item_id ASC
            """,
            (active_shop,),
        ).fetchall()
        catalog_by_id: dict[str, dict[str, Any]] = {}
        watched_ids = [str(r["item_id"]) for r in watched_rows]
        if watched_ids:
            try:
                for catalog_row in _bq._read_latest_qn_catalog(conn, active_shop, item_ids=watched_ids):
                    catalog_by_id[str(catalog_row.get("item_id"))] = catalog_row
            except sqlite3.OperationalError:
                catalog_by_id = {}
        for r in watched_rows:
            iid = r["item_id"]
            catalog_row = catalog_by_id.get(str(iid)) or {}
            watched_title = r["watched_title"]
            catalog_title = catalog_row.get("title")
            if watched_title:
                title = watched_title
            elif catalog_title is not None:
                title = catalog_title
            else:
                title = iid
            watched_list.append({
                "item_id": iid,
                "alias": r["alias"],
                "title": title,
                "pict_url": r["pict_url"],
                "added_at": r["added_at"],
                "qn_state": catalog_row.get("state"),
            })
    except sqlite3.OperationalError:
        watched_info = list_watched_items(conn, active_shop, include_candidates=False)
        watched_list = watched_info.get("items", [])

    # Latest live snapshot timestamp & available hourly/daily dates
    avail_daily_dates = [
        r["report_date"]
        for r in conn.execute(
            """
            SELECT DISTINCT report_date
            FROM warehouse_batch
            WHERE shop = ? AND dataset = 'alimama.campaigns' AND scope = '15d' AND row_count > 0
            ORDER BY report_date DESC
            """,
            (active_shop,),
        )
    ]
    avail_hourly_dates = [
        r["report_date"]
        for r in conn.execute(
            """
            SELECT DISTINCT report_date
            FROM warehouse_batch
            WHERE shop = ? AND dataset = 'alimama.live_campaigns' AND status = 'matched_count'
            ORDER BY report_date DESC
            """,
            (active_shop,),
        )
    ]
    target_hourly_date = hourly_date if (hourly_date in avail_hourly_dates) else (avail_hourly_dates[0] if avail_hourly_dates else "")

    latest_live_row = conn.execute(
        """
        SELECT MAX(scope) AS scope
        FROM warehouse_batch
        WHERE shop = ? AND dataset = 'alimama.live_campaigns' AND status = 'matched_count'
        """,
        (active_shop,),
    ).fetchone()
    latest_live_scope = latest_live_row["scope"] if latest_live_row else None

    # Hourly snapshots for target_hourly_date
    hourly_slots: list[tuple[str, str]] = []
    hourly_snap_data = {}
    hourly_observed = {}
    hourly_fields = {
        "spend": ("charge", 2), "impressions": ("adPv", 0), "clicks": ("click", 0),
        "carts": ("cartInshopNum", 0), "collects": ("itemColInshopNum", 0),
        "dir_orders": ("alipayDirNum", 0), "attributed": ("alipayInshopAmt", 2),
        "orders": ("alipayInshopNum", 0),
    }
    hourly_budget_map: dict[str, dict[str, float | None]] = {}
    if target_hourly_date:
        # Load hourly campaign budget snapshots from alimama.campaign_status on target_hourly_date
        for r in conn.execute(
            """
            SELECT e.observed_at, e.entity_id, e.attrs, e.title,
                   json_extract(e.attrs, '$.dayBudget') AS day_budget
            FROM warehouse_entities e
            WHERE e.shop = ? AND e.dataset = 'alimama.campaign_status'
              AND e.report_date = ?
            ORDER BY e.observed_at ASC
            """,
            (active_shop, target_hourly_date),
        ):
            obs = str(r["observed_at"] or "")
            if len(obs) >= 13:
                hr_key = obs[11:13] + ":00"
                val = r["day_budget"]
                if val is not None:
                    try:
                        hourly_budget_map.setdefault(hr_key, {})[_bq._campaign_key(r)] = float(val)
                    except (TypeError, ValueError):
                        pass
        hourly_observed = {
            r["scope"]: r["observed_at"] for r in conn.execute(
                """
                SELECT scope, observed_at FROM warehouse_batch
                WHERE shop = ? AND dataset = 'alimama.live_campaigns'
                  AND report_date = ? AND status = 'matched_count'
                """,
                (active_shop, target_hourly_date),
            )
        }
        hourly_slots = _bq._pick_hourly_slots(list(hourly_observed))
        hourly_snap_data = _bq._read_live_entities(
            conn, active_shop, target_hourly_date, "alimama.live_campaigns", hourly_slots, hourly_fields,
        )

    # Use business-day membership for each historical contribution.
    historical: dict[tuple[str, str], list[dict]] = {}
    item_history: dict[str, dict[tuple[str, str], list[dict]]] = {}
    historical_days = [day for day in avail_daily_dates if s <= day <= e]
    promo_index: _bq.PromoItemMapIndex | None = None

    def get_promo_index() -> _bq.PromoItemMapIndex:
        nonlocal promo_index
        if promo_index is None:
            promo_index = _bq.PromoItemMapIndex(conn, active_shop)
        return promo_index

    daily_plans = _daily_campaign_plans_batch(
        conn, active_shop, historical_days, promo_index_factory=get_promo_index,
    )
    for day in historical_days:
        plans, coverage = daily_plans.get(day, ([], "unavailable"))
        for plan in plans:
            key = (plan["channel"], plan["campaign_id"])
            plan["coverage"] = coverage
            historical.setdefault(key, []).append(plan)
            for iid in plan["item_ids"]:
                item_history.setdefault(iid, {}).setdefault(key, []).append(plan)

    def rollup(plans: list[dict]) -> dict:
        sums = _aggregate_daily_plans(plans)
        sums["attributed_amount"] = sums.pop("gmv")
        return {**sums, "title": plans[0]["title"], "active_days": len(plans)}

    hist_map = {key: rollup(plans) for key, plans in historical.items()}

    status_map = _bq._latest_campaign_status(conn, active_shop)

    # Latest live campaign snapshot
    live_map: dict[str, dict[str, Any]] = {}
    if latest_live_scope:
        for r in conn.execute(
            """
            SELECT e.entity_id, e.attrs, e.title, e.report_date,
                   COALESCE(json_extract(e.attrs, '$.observed_at'), e.observed_at) AS live_observed_at,
                   json_extract(e.attrs, '$.originalSceneName') AS scene,
                   json_extract(e.attrs, '$.bizCode') AS biz_code,
                   MAX(CASE WHEN v.metric = 'charge' THEN v.value END) AS live_spend,
                   MAX(CASE WHEN v.metric = 'adPv' THEN v.value END) AS live_impressions,
                   MAX(CASE WHEN v.metric = 'click' THEN v.value END) AS live_clicks,
                   MAX(CASE WHEN v.metric = 'cartInshopNum' THEN v.value END) AS live_carts,
                   MAX(CASE WHEN v.metric = 'itemColInshopNum' THEN v.value END) AS live_collects,
                   MAX(CASE WHEN v.metric = 'alipayDirNum' THEN v.value END) AS live_dir_orders,
                   MAX(CASE WHEN v.metric = 'alipayInshopAmt' THEN v.value END) AS live_attributed,
                   MAX(CASE WHEN v.metric = 'alipayInshopNum' THEN v.value END) AS live_orders
            FROM warehouse_entities e
            LEFT JOIN warehouse_metric v USING (shop, dataset, report_date, scope, entity_id)
            WHERE e.shop = ? AND e.dataset = 'alimama.live_campaigns' AND e.scope = ?
            GROUP BY e.entity_id, e.title, e.observed_at, e.attrs
            """,
            (active_shop, latest_live_scope),
        ):
            live_map[_bq._campaign_key(r)] = dict(r)

    all_known_cids = set(hist_map) | set(status_map) | set(live_map)
    ambiguous = _bq._ambiguous_campaign_ids(all_known_cids)
    if promo_index is None and (status_map or live_map or any(hourly_snap_data.values())):
        get_promo_index()
    latest_mapping = promo_index.latest_mapping() if promo_index is not None else {}
    effective_mappings: dict[tuple[str, str | None], dict] = {}

    def effective_items(day, key, at, ambiguous_ids):
        snapshot = (day, at)
        mapping = effective_mappings.get(snapshot)
        if mapping is None:
            mapping = promo_index.mapping_for(day, at) if promo_index is not None else {}
            effective_mappings[snapshot] = mapping
        return _bq._mapped_campaign_items(mapping, key, ambiguous_ids)

    live_items_by_key = {
        key: effective_items(row["report_date"], key, row["live_observed_at"], ambiguous)
        for key, row in live_map.items()
    }

    def _build_campaign_row(cid: tuple[str, str], iid: str) -> dict[str, Any]:
        item_plans = item_history.get(iid, {}).get(cid, [])
        h = rollup(item_plans) if item_plans else None
        st = status_map.get(cid)
        live_item_ids = live_items_by_key.get(cid, set())
        lv = live_map.get(cid) if iid in live_item_ids else None
        title = (
            (st and st.get("title"))
            or (lv and lv.get("title"))
            or (h and h.get("title"))
            or cid[1]
        )
        scene = _normalize_ad_scene(
            (st and st.get("scene")) or (lv and lv.get("scene")),
            (lv and lv.get("biz_code")) or {"ztc": "onebpSearch", "crowd": "onebpDisplay", "site": "onebpSite"}.get(cid[0]),
            title,
        )
        h_spend = h["spend"] if h else None
        h_imp = h["impressions"] if h else None
        h_clk = h["clicks"] if h else None
        h_attr = h["attributed_amount"] if h else None
        h_ord = h["attributed_orders"] if h else None

        l_spend = lv["live_spend"] if lv else None
        l_imp = lv["live_impressions"] if lv else None
        l_clk = lv["live_clicks"] if lv else None
        l_attr = lv["live_attributed"] if lv else None
        l_ord = lv["live_orders"] if lv else None

        return {
            "campaign_id": cid[1],
            "channel": cid[0],
            "historical_unallocated": any(len(p["item_ids"]) > 1 for p in item_plans),
            "historical_incomplete": any(p["coverage"] not in ("complete", "legacy") for p in item_plans),
            "live_unallocated": bool(lv) and len(live_item_ids) > 1,
            "title": title,
            "scene": scene,
            "display_status": st["display_status"] if st else None,
            "day_budget": _bq._round(st["day_budget"], 2) if (st and st.get("day_budget") is not None) else None,
            "status_observed_at": st["status_observed_at"] if st else None,
            "unit_count": _bq._promo_unit_count(latest_mapping, cid, iid, ambiguous),
            "active_days": int(h["active_days"]) if h else 0,
            "spend": _bq._round(h_spend, 2),
            "impressions": int(round(h_imp)) if h_imp is not None else None,
            "clicks": int(round(h_clk)) if h_clk is not None else None,
            "ctr": _bq._round(_bq._safe_div(h_clk, h_imp), 4),
            "cpc": _bq._round(_bq._safe_div(h_spend, h_clk), 2),
            "cvr": _bq._round(_bq._safe_div(h_ord, h_clk), 4),
            "carts": int(round(h["carts"])) if (h and h["carts"] is not None) else None,
            "collects": int(round(h["collects"])) if (h and h["collects"] is not None) else None,
            "dir_orders": int(round(h["dir_orders"])) if (h and h["dir_orders"] is not None) else None,
            "attributed_amount": _bq._round(h_attr, 2),
            "attributed_orders": int(round(h_ord)) if h_ord is not None else None,
            "roi": round_roi(h_attr, h_spend),
            "live_observed_at": lv["live_observed_at"] if lv else None,
            "live_spend": _bq._round(l_spend, 2),
            "live_impressions": int(round(l_imp)) if l_imp is not None else None,
            "live_clicks": int(round(l_clk)) if l_clk is not None else None,
            "live_ctr": _bq._round(_bq._safe_div(l_clk, l_imp), 4),
            "live_cpc": _bq._round(_bq._safe_div(l_spend, l_clk), 2),
            "live_carts": int(round(lv["live_carts"])) if (lv and lv["live_carts"] is not None) else None,
            "live_collects": int(round(lv["live_collects"])) if (lv and lv["live_collects"] is not None) else None,
            "live_dir_orders": int(round(lv["live_dir_orders"])) if (lv and lv["live_dir_orders"] is not None) else None,
            "live_attributed": _bq._round(l_attr, 2),
            "live_orders": int(round(l_ord)) if l_ord is not None else None,
            "live_roi": round_roi(l_attr, l_spend),
        }

    items_out: list[dict[str, Any]] = []
    for w in watched_list:
        iid = str(w["item_id"])
        mapped = set(item_history.get(iid, {}))
        mapped.update(key for key in all_known_cids if (
            iid in _bq._mapped_campaign_items(latest_mapping, key, ambiguous)
            or iid in live_items_by_key.get(key, ())
        ))
        camp_rows = [_build_campaign_row(key, iid) for key in mapped]
        camp_rows.sort(
            key=lambda x: (
                float(x["live_spend"] or 0),
                float(x["spend"] or 0),
                1 if x["display_status"] == "start" else 0,
                x["campaign_id"],
            ),
            reverse=True,
        )

        hist_rows = [c for c in camp_rows if c["active_days"]]
        live_rows = [c for c in camp_rows if c["live_observed_at"]]
        hist_unallocated = any(c["historical_unallocated"] for c in hist_rows)
        live_unallocated = any(c["live_unallocated"] for c in live_rows)
        hist_unavailable = hist_unallocated or any(c["historical_incomplete"] for c in hist_rows)

        def item_total(rows, key, unavailable):
            return _sum_known(c[key] for c in rows) if rows and not unavailable else None

        h_spend, h_imp, h_clk, h_carts, h_cols, h_dir, h_attr, h_ord = (
            item_total(hist_rows, field, hist_unavailable) for field in (
                "spend", "impressions", "clicks", "carts", "collects", "dir_orders",
                "attributed_amount", "attributed_orders",
            )
        )
        l_spend, l_imp, l_clk, l_carts, l_cols, l_dir, l_attr, l_ord = (
            item_total(live_rows, field, live_unallocated) for field in (
                "live_spend", "live_impressions", "live_clicks", "live_carts", "live_collects",
                "live_dir_orders", "live_attributed", "live_orders",
            )
        )

        scene_summary = []
        for scene in {c["scene"] for c in camp_rows}:
            campaigns = [c for c in camp_rows if c["scene"] == scene]
            hist = [c for c in hist_rows if c["scene"] == scene]
            live = [c for c in live_rows if c["scene"] == scene]
            historical_unknown = any(c["historical_unallocated"] or c["historical_incomplete"] for c in hist)
            live_unknown = any(c["live_unallocated"] for c in live)
            spend = item_total(hist, "spend", historical_unknown)
            attributed = item_total(hist, "attributed_amount", historical_unknown)
            live_spend = item_total(live, "live_spend", live_unknown)
            live_attributed = item_total(live, "live_attributed", live_unknown)
            scene_summary.append({
                "scene": scene, "campaign_count": len(campaigns),
                "active_count": sum(c["display_status"] == "start" for c in campaigns),
                "spend": spend, "attributed_amount": attributed, "roi": round_roi(attributed, spend),
                "live_spend": live_spend, "live_attributed": live_attributed,
                "live_roi": round_roi(live_attributed, live_spend),
            })
        scene_summary.sort(key=lambda x: (x["live_spend"] or 0, x["spend"] or 0), reverse=True)

        # Build per-item hourly campaign series for target_hourly_date
        item_hourly: list[dict[str, Any]] = []
        prev_ts: str | None = None
        prev_map: dict[tuple[str, str], dict[str, Any]] = {}
        previous_membership = {}
        for hour_label, ts in hourly_slots:
            snap_all = hourly_snap_data.get(ts, {})
            slot_ambiguous = ambiguous | _bq._ambiguous_campaign_ids(snap_all)
            observed = hourly_observed[ts]
            prev_observed = hourly_observed.get(prev_ts)
            regressed = _bq._observation_regressed(observed, prev_observed)
            membership = {
                key: effective_items(target_hourly_date, key, row["observed_at"] or observed, slot_ambiguous)
                for key, row in snap_all.items()
            }
            cur_map = {key: row for key, row in snap_all.items() if iid in membership[key]}
            slot_cids = cur_map.keys() | prev_map.keys()
            cum_unallocated = any(membership.get(key) != {iid} for key in cur_map)
            delta_unallocated = cum_unallocated or (bool(prev_ts) and any(
                membership.get(key) != previous_membership.get(key) for key in slot_cids
            ))
            window = _bq._snapshot_window(target_hourly_date, ts, observed, prev_observed, prev_ts)
            hr_budgets = hourly_budget_map.get(hour_label, {})
            slot_camps = []
            budget_values = []
            for cid in sorted(slot_cids):
                cur, prv = cur_map.get(cid), prev_map.get(cid)
                meta = cur or prv
                budget = hr_budgets.get(cid)
                if budget is not None:
                    budget_values.append(budget)
                campaign_window = _bq._snapshot_window(
                    target_hourly_date, ts, (cur or {}).get("observed_at") or observed,
                    (prv or {}).get("observed_at") or prev_observed, prev_ts,
                )
                measures = _bq._snapshot_measures(cur, prv, campaign_window, hourly_fields)
                attrs = meta["attrs"]
                slot_camps.append({
                    "campaign_id": cid[1], "channel": cid[0], "title": meta["title"],
                    "scene": _normalize_ad_scene(attrs.get("originalSceneName"), attrs.get("bizCode"), meta["title"]),
                    "day_budget": _bq._round(budget, 2),
                    **campaign_window, **measures,
                    **{f"{mode}_{key}": value for mode in ("cum", "delta")
                       for key, value in _bq._ad_ratios(measures, mode).items()},
                })
            slot_camps.sort(key=lambda x: (x["delta_spend"] or 0, x["cum_spend"] or 0), reverse=True)
            if slot_camps:
                budget_total = _bq._round(sum(budget_values), 2) if budget_values and not cum_unallocated else None
                result = {"hour": hour_label, "day_budget": budget_total, **window,
                          "unallocated": cum_unallocated or delta_unallocated, "campaigns": slot_camps}
                for mode, name, unallocated in (
                    ("cum", "cumulative", cum_unallocated), ("delta", "delta", delta_unallocated),
                ):
                    sums = (_bq._aggregate_measures(slot_camps, mode, hourly_fields, require_same_window=mode == "delta")
                            if not unallocated else dict.fromkeys(hourly_fields))
                    ratios = _bq._ad_ratios(sums)
                    sums["attributed_amount"] = sums.pop("attributed")
                    sums["attributed_orders"] = sums.pop("orders")
                    result[name] = {"day_budget": budget_total, **sums, **ratios}
                item_hourly.append(result)
            if not regressed:
                prev_ts, prev_map, previous_membership = ts, cur_map, membership

        items_out.append(
            {
                "item_id": iid,
                "alias": w.get("alias") or "",
                "title": w.get("title") or iid,
                "pict_url": w.get("pict_url") or "",
                "qn_state": w.get("qn_state"),
                "added_at": w.get("added_at"),
                "summary": {
                    "campaign_count": len(camp_rows),
                    "historical_unallocated": hist_unallocated,
                    "live_unallocated": live_unallocated,
                    "active_campaign_count": sum(1 for c in camp_rows if c["display_status"] == "start"),
                    "spend": _bq._round(h_spend, 2),
                    "impressions": h_imp,
                    "clicks": h_clk,
                    "ctr": _bq._round(_bq._safe_div(h_clk, h_imp), 4),
                    "cpc": _bq._round(_bq._safe_div(h_spend, h_clk), 2),
                    "carts": h_carts,
                    "collects": h_cols,
                    "dir_orders": h_dir,
                    "attributed_amount": _bq._round(h_attr, 2),
                    "attributed_orders": h_ord,
                    "roi": round_roi(h_attr, h_spend),
                    "live_spend": _bq._round(l_spend, 2),
                    "live_impressions": l_imp,
                    "live_clicks": l_clk,
                    "live_ctr": _bq._round(_bq._safe_div(l_clk, l_imp), 4),
                    "live_cpc": _bq._round(_bq._safe_div(l_spend, l_clk), 2),
                    "live_carts": l_carts,
                    "live_collects": l_cols,
                    "live_dir_orders": l_dir,
                    "live_attributed": _bq._round(l_attr, 2),
                    "live_orders": l_ord,
                    "live_roi": round_roi(l_attr, l_spend),
                },
                "scenes": scene_summary,
                "campaigns": camp_rows,
                "hourly": item_hourly,
            }
        )

    return {
        "shop": active_shop,
        "period": {"start_date": s, "end_date": e},
        "latest_live_observed_at": latest_live_scope,
        "ad_attribution_scope": _bq.DAILY_CAMPAIGN_SCOPE,
        "available_daily_dates": avail_daily_dates,
        "hourly_date": target_hourly_date,
        "available_hourly_dates": avail_hourly_dates,
        "watched_count": len(items_out),
        "items": items_out,
        "warnings": [
            "商品与计划归属使用指标时点已生效的推广单元映射。共享计划明细为计划口径，商品合计留空。",
            "上方投放总览支持「盘中实时快照」与「历史区间汇总」切换；下方小时粒度明细按整点展示所属计划的当日累计或小时增量（缺失整点不填 0）。",
        ],
    }
