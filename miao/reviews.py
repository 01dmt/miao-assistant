"""Read-only review collection and the review API's SQLite contracts.

Live integration uses this repository's local Chrome bridge. Tenant evidence
is required unless an operator explicitly provisions a dedicated single shop.

Coverage QA: a good first page establishes the baseline without backfill. An
overlap with any previous shop-wide first-page key stops pagination, even if
there are younger-than-48-hour records beyond page 1. Only a missed confirmed
anchor can extend the read, to at most three pages. Failed advancement preserves
existing anchors and safe observations. The 48-hour alert rules apply to records
the list exposed and cannot recover late classifications or appends to an older
parent outside the pages read. A validated end or empty response covers the
current list, even when none of the old keys remain visible.
"""
from __future__ import annotations

import base64
import binascii
from contextlib import AbstractContextManager
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
import hashlib
import json
import logging
import os
from pathlib import Path
import re
import sqlite3
import sys
import threading
from typing import Callable, Mapping, Protocol
from urllib.parse import urlsplit
import uuid
import weakref

from . import ai
from .collection_lock import (
    CollectionBusy, CollectionLease, collection_lock, recover_interrupted_runs, try_acquire_collection_lock,
    use_collection_lease,
)
from .config import CN
from .db import immediate_transaction, read_connection, write_connection
from .schema import ensure_miao_schema
from .task_control import TaskCancelled, check_cancel

JOB_ID = "reviews"
PAGE_SIZE = 20
MAX_PAGES = 3
FRESH_WINDOW = timedelta(hours=48)
DELIVERY_WINDOW = timedelta(minutes=90)
ORDER_URL = "https://qn.taobao.com/home.htm/trade-platform/tp/sold"
RATE_TYPES = {"main", "append"}
_ACTIONABLE = "(r.alert_reason IS NOT NULL OR r.sentiment='pending')"
_REVIEW_FILTER_SQL = {
    "all": "1",
    "actionable": _ACTIONABLE,
    "pending": "r.sentiment='pending'",
    "media": "json_array_length(r.media_json)>0",
    "negative": "r.sentiment='non_positive'",
    "media_append": "(r.rate_type='append' OR json_array_length(r.media_json)>0)",
}
LOGIN_CODES = {"FAIL_SYS_SESSION_EXPIRED", "FAIL_SYS_USER_NOT_LOGIN", "FAIL_SYS_SESSION_NOT_EXIST"}
RISK_CODES = {"FAIL_SYS_USER_VALIDATE", "FAIL_SYS_FLOWLIMIT", "FAIL_SYS_TRAFFIC_LIMIT",
              "FAIL_SYS_RGV587", "FAIL_SYS_EXCESSIVE_ACCESS"}
FAILURE_CODES = {"binding_required", "binding_changed", "bridge_unavailable", "bridge_upgrade_required", "config_changed",
                 "fetch_failed", "identity_unverified", "login", "risk", "source_conflict"}
LOG = logging.getLogger(__name__)
_SENTIMENT_LOCKS: weakref.WeakValueDictionary = weakref.WeakValueDictionary()
_SENTIMENT_LOCKS_GUARD = threading.Lock()
_SENTIMENT_FIELDS = """r.feed_id, r.rate_type, r.content, r.order_id, r.main_order_id, r.buyer_masked,
                      r.ai_attempted_at, r.ai_model, r.ai_prompt_version"""


def _sentiment_lock(db_path: Path, shop: str):
    key = (db_path.resolve(), shop)
    with _SENTIMENT_LOCKS_GUARD:
        return _SENTIMENT_LOCKS.setdefault(key, threading.Lock())


class ReviewFailure(RuntimeError):
    """Safe, fixed error code. Provider error messages stay out of the DB and logs."""

    def __init__(self, code: str):
        self.code = code if code in FAILURE_CODES else "fetch_failed"
        super().__init__(self.code)


class InvalidPage(ValueError):
    pass


class ReclassifyRefused(RuntimeError):
    def __init__(self, code: str, error: str):
        self.code = code
        super().__init__(error)


class BindingRequired(RuntimeError):
    """该店铺还没有可用的千牛账号绑定：同步拒绝受理，不写 run_id、不排采集任务。"""

    code = "binding_required"

    def __init__(self, shop: str):
        self.shop = shop
        super().__init__("当前店铺尚未绑定千牛账号，请先完成绑定")


class BindingRefused(RuntimeError):
    """绑定核验未通过：直接携带给前端的 409 响应体。"""

    def __init__(self, payload: dict):
        self.payload = payload
        super().__init__(str(payload.get("message") or "绑定未通过"))


_BINDING_META_KEY = "review_binding_meta"
_PROBE_MESSAGES = {
    "bridge_busy": "本机取数桥正被其他采集任务占用，请稍后再试",
    "bridge_unavailable": "未检测到取数桥连接（请确认浏览器已打开并启用 taobao-cli 取数桥扩展）",
    "not_logged_in": "取数桥尚未检测到已登录的淘宝/千牛卖家账号（请先在浏览器登录千牛）",
    "probe_failed": "取数桥探测失败，请确认浏览器已打开后重试",
}


def _mask_uid(uid: object) -> str:
    """账号编号脱敏：前 2 后 4、中间省略；短编号只留末 2 位，绝不外泄完整编号。"""
    value = str(uid or "")
    if len(value) > 6:
        return f"{value[:2]}…{value[-4:]}"
    if len(value) > 2:
        return f"…{value[-2:]}"
    return "…" if value else ""


def _binding_meta(conn: sqlite3.Connection) -> dict:
    row = conn.execute("SELECT value_json FROM miao_settings WHERE key=?", (_BINDING_META_KEY,)).fetchone()
    if not row:
        return {}
    try:
        value = json.loads(row[0])
    except ValueError:
        return {}
    return value if isinstance(value, dict) else {}


def _bound_at(conn: sqlite3.Connection, shop: str) -> str | None:
    """绑定时间：绑定当时记下的时间；老绑定退回到开启评价监控的时间，都没有就是 None。"""
    entry = _binding_meta(conn).get(shop)
    if isinstance(entry, dict) and isinstance(entry.get("bound_at"), str):
        return entry["bound_at"]
    state = _state(conn, shop)
    return state["enabled_at"] if state else None


def _record_bound_at(conn: sqlite3.Connection, shop: str, at: str) -> None:
    meta = _binding_meta(conn)
    current = meta.get(shop)
    meta[shop] = {**(current if isinstance(current, dict) else {}), "bound_at": at}
    conn.execute(
        "INSERT INTO miao_settings(key, value_json, updated_at) VALUES(?, ?, ?) "
        "ON CONFLICT(key) DO UPDATE SET value_json=excluded.value_json, updated_at=excluded.updated_at",
        (_BINDING_META_KEY, _json(meta), at),
    )


@dataclass(frozen=True)
class ShopBinding:
    tenant_id: str | None
    instance_id: str
    uid: str | None = None


@dataclass(frozen=True)
class Identity:
    """Trusted current Qianniu tenant ID, selected instance and logged-in operator ID."""

    tenant_id: str | None
    instance_id: str
    operator_id: str


@dataclass(frozen=True)
class ReviewFacts:
    """Optional per-rate timing evidence. Provider sentiment is never used."""

    emotion: str | None = None
    occurred_at: str | None = None


@dataclass(frozen=True)
class PageReply:
    payload: object
    before: Identity
    after: Identity
    facts: Mapping[tuple[str, str], ReviewFacts] = field(default_factory=dict)


class ReviewTransport(Protocol):
    def identity(self) -> Identity: ...
    def page(self, current: int) -> PageReply: ...


TransportFactory = Callable[[ShopBinding], AbstractContextManager[ReviewTransport]]
FailureHook = Callable[[Path, str, str, str], None]


def _json(value: object) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def _stamp(value: datetime) -> str:
    return value.astimezone(CN).isoformat(timespec="microseconds")


def _source_time(value: object) -> str | None:
    # Qianniu mainRate.date uses an integer Unix timestamp in milliseconds.
    if type(value) is int and 10**12 <= value < 10**13:
        return _stamp(datetime(1970, 1, 1, tzinfo=timezone.utc) + timedelta(milliseconds=value))
    if not isinstance(value, str) or not re.fullmatch(
        r"\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}(?::\d{2}(?:\.\d{1,6})?)?(?:Z|[+-]\d{2}:\d{2})?", value,
    ):
        return None
    try:
        parsed = datetime.fromisoformat(value)
        return _stamp(parsed if parsed.tzinfo is not None else parsed.replace(tzinfo=CN))
    except (ValueError, OverflowError):
        return None


def _text(value: object) -> str | None:
    return value if isinstance(value, str) and value.strip() else None


def _valid_key(value: object, max_length: int = 160) -> bool:
    return (isinstance(value, str) and 0 < len(value) <= max_length
            and value.strip() == value and value.isprintable())


def _key(value: object, name: str) -> str:
    if not _valid_key(value):
        raise ValueError(f"无效的 {name}")
    return value


def _source_id(value: object) -> str | None:
    if type(value) is int and value >= 0:
        value = str(value)
    return value if _valid_key(value) else None


def _mapping(value: object) -> dict:
    return value if isinstance(value, dict) else {}


def _verify_identity(identity: Identity, binding: ShopBinding, expected: Identity | None = None) -> None:
    if (not isinstance(identity, Identity)
            or not _valid_key(identity.operator_id) or identity.instance_id != binding.instance_id
            or (binding.tenant_id is not None and identity.tenant_id != binding.tenant_id)
            or (binding.uid is not None and identity.operator_id != binding.uid)
            or (expected is not None and identity != expected)):
        raise ReviewFailure("identity_unverified")


def open_live_transport(binding: ShopBinding) -> AbstractContextManager[ReviewTransport]:
    from .review_bridge import open_transport

    return open_transport(binding)


def _require_single_shop(conn: sqlite3.Connection, shop: str) -> None:
    # Warehouse and live shops are selectable in the dashboard even without an
    # enabled review job. An existing binding also counts as configured.
    other_shop = conn.execute("""
        SELECT 1 FROM (
            SELECT shop FROM review_shop_bindings
            UNION ALL SELECT shop FROM review_sync_state WHERE enabled=1
            UNION ALL SELECT shop FROM watched_items WHERE enabled=1
            UNION ALL SELECT shop FROM warehouse_batch
            UNION ALL SELECT shop_name FROM live_item_batch
        ) WHERE trim(shop) NOT IN ('', ?) LIMIT 1
    """, (shop,)).fetchone()
    if other_shop:
        raise ReviewFailure("identity_unverified")

    setting = conn.execute("SELECT value_json FROM miao_settings WHERE key='auth_config'").fetchone()
    if setting:
        auth = json.loads(setting[0])
        if not isinstance(auth, dict) or ("profiles" in auth and not isinstance(auth["profiles"], dict)):
            raise ReviewFailure("identity_unverified")
        profiles = [auth, *auth.get("profiles", {}).values()]
        configured_ids = set()
        for profile in profiles:
            if not isinstance(profile, dict):
                raise ReviewFailure("identity_unverified")
            configured = str(profile.get("shop") or "").strip()
            if configured and configured != shop:
                raise ReviewFailure("identity_unverified")
            if profile.get("shop_uid"):
                configured_ids.add(str(profile["shop_uid"]).strip())
        if len(configured_ids) > 1:
            raise ReviewFailure("identity_unverified")


def bind_shop(db_path: Path, *, shop: str, instance_id: str, tenant_id: str | None = None,
              uid: str | None = None, single_shop: bool = False) -> None:
    """Provision verified tenant evidence or an explicitly dedicated operator.

    For UID mode, independently confirm that the Qianniu principal serves
    this one shop. Never populate uid from an unverified first response.
    """
    shop = _key(shop, "shop")
    instance_id = _key(instance_id, "instance_id")
    if tenant_id is not None:
        if uid is not None or single_shop:
            raise ValueError("店铺 ID 和单店 UID 绑定不能同时配置")
        binding = ShopBinding(_key(tenant_id, "tenant_id"), instance_id)
    elif single_shop is True:
        binding = ShopBinding(None, instance_id, _key(uid, "uid"))
    else:
        raise ValueError("未提供店铺 ID，UID 绑定需要显式确认单店模式")
    with collection_lock(db_path), write_connection(db_path) as conn:
        ensure_miao_schema(conn)
        with immediate_transaction(conn):
            current = _read_binding(conn, shop)
            if binding.uid is not None:
                try:
                    _require_single_shop(conn, shop)
                except ReviewFailure:
                    raise ValueError("存在其他店铺或店铺配置无法核验，必须绑定店铺 ID") from None
            if (current is not None and (
                (current.tenant_id is not None and current.tenant_id != binding.tenant_id)
                or (binding.uid is not None and current.uid != binding.uid)
            )) or conn.execute(
                "SELECT 1 FROM review_shop_bindings WHERE tenant_id=? AND shop<>?", (binding.tenant_id, shop),
            ).fetchone():
                raise ValueError("评价店铺已绑定其他店铺标识")
            conn.execute("""
                INSERT INTO review_shop_bindings (shop, tenant_id, instance_id, uid) VALUES (?, ?, ?, ?)
                ON CONFLICT(shop) DO UPDATE SET tenant_id=excluded.tenant_id,
                    instance_id=excluded.instance_id, uid=excluded.uid
            """, (shop, binding.tenant_id, binding.instance_id, binding.uid))
            _record_bound_at(conn, shop, _stamp(datetime.now(CN)))


def _read_binding(conn: sqlite3.Connection, shop: str) -> ShopBinding | None:
    row = conn.execute("SELECT tenant_id, instance_id, uid FROM review_shop_bindings WHERE shop=?", (shop,)).fetchone()
    return ShopBinding(*row) if row else None


def _binding_view(conn: sqlite3.Connection, shop: str) -> dict | None:
    """给前端的脱敏绑定态：只有店铺名、脱敏编号和绑定时间，绝不带原始 uid / tenant_id。"""
    binding = _read_binding(conn, shop)
    if (binding is None or not _valid_key(binding.instance_id)
            or not _valid_key(binding.tenant_id or binding.uid)):
        return None
    return {"shop": shop, "uid_masked": _mask_uid(binding.uid), "bound_at": _bound_at(conn, shop)}


@dataclass
class Review:
    source: dict
    append_absent: bool = False


@dataclass
class Scan:
    coverage: str
    anchors: list[tuple[str, str]]
    reviews: list[Review]
    scanned_first_page: bool


def _int(value: object) -> int | None:
    if type(value) is int and 0 <= value <= 2**63 - 1:
        return value
    if isinstance(value, str) and re.fullmatch(r"[0-9]{1,18}", value):
        return int(value)
    return None


def _response_page(payload: object, current: int) -> tuple[list, int, bool]:
    root = _mapping(payload)
    if "ret" in root:
        ret = root["ret"]
        if not isinstance(ret, list) or not ret or not all(isinstance(code, str) for code in ret):
            raise InvalidPage()
        codes = {code.split("::", 1)[0] for code in ret}
        if codes & RISK_CODES:
            raise ReviewFailure("risk")
        if codes & LOGIN_CODES:
            raise ReviewFailure("login")
        if codes != {"SUCCESS"}:
            raise InvalidPage()
    page = _mapping(_mapping(root.get("data")).get("data"))
    rows = page.get("dataSource")
    pagination = _mapping(page.get("pagination"))
    result_current, page_size, total = (_int(pagination.get(name)) for name in ("current", "pageSize", "total"))
    if result_current != current or page_size != PAGE_SIZE or total is None:
        raise InvalidPage()
    if not isinstance(rows, list) or len(rows) > PAGE_SIZE:
        raise InvalidPage()
    expected = max(0, min(PAGE_SIZE, total - (current - 1) * PAGE_SIZE))
    return rows, total, len(rows) == expected


def _media_url(value: object) -> str | None:
    if not _text(value) or any(c.isspace() or not c.isprintable() for c in value):
        return None
    url = "https:" + value if value.startswith("//") else value
    try:
        parsed = urlsplit(url)
        if parsed.scheme == "https" and parsed.hostname and parsed.username is None and parsed.password is None:
            return url
    except ValueError:
        pass
    return None


def _media(value: object) -> list[dict]:
    result = []
    if isinstance(value, list):
        for entry in value:
            media = _mapping(entry)
            thumbnail = _media_url(media.get("thumbnail"))
            video = _media_url(media.get("mp4Url"))
            if video or thumbnail:
                result.append({"type": "video" if video else "image",
                               "thumbnail_url": thumbnail, "url": video or thumbnail})
    return result


def _masked_buyer(value: object) -> str | None:
    if not isinstance(value, str) or not re.fullmatch(r"[^*＊\s]?[*＊]{2,}[^*＊\s]?", value):
        return None
    return value if len(value) <= 64 and value.isprintable() else None


def _rate(common: dict, record: dict, rate_type: str, feed_id: str, facts: Mapping,
          *, parent_feed_id: str | None = None, raw_status: object = None) -> Review:
    evidence = facts.get((feed_id, rate_type), ReviewFacts())
    raw_code = _source_id(raw_status)
    emotion_code = raw_code if raw_code and re.fullmatch(r"[0-9A-Za-z_:-]{1,40}", raw_code) else None
    return Review({
        **common, "feed_id": feed_id, "rate_type": rate_type, "parent_feed_id": parent_feed_id,
        "emotion_code": emotion_code, "labels_json": "[]",
        "content": record["content"] if isinstance(record.get("content"), str) else None,
        "media_json": _json(_media(record.get("mediaList"))),
        "occurred_at": (_source_time(evidence.occurred_at) or
                        (_source_time(record.get("date")) if rate_type == "main" else None)),
        "append_days": _int(record.get("days")) if rate_type == "append" else None,
    })


def _decode_row(value: object, facts: Mapping) -> tuple[tuple[str, str] | None, list[Review], bool]:
    row = _mapping(value)
    item = _mapping(row.get("itemInfo"))
    order = _mapping(row.get("orderInfo"))
    rates = _mapping(row.get("rateContent"))
    main = _mapping(rates.get("mainRate"))
    item_id, main_id = _source_id(item.get("itemId")), _source_id(main.get("feedId"))
    if item_id is None or main_id is None:
        return None, [], False
    common = {
        "item_id": item_id, "item_title": _text(item.get("title")),
        "order_id": _source_id(order.get("orderId")),
        "main_order_id": _source_id(order.get("mainOrderId")),
        "buyer_masked": _masked_buyer(_mapping(row.get("userInfo")).get("userName")),
    }
    raw_status = _mapping(row.get("emotionType")).get("status")
    primary = _rate(common, main, "main", main_id, facts, raw_status=raw_status)
    append_raw = rates.get("appendRate")
    primary.append_absent = "appendRate" in rates and append_raw is None
    append = _mapping(append_raw)
    append_id = _source_id(append.get("feedId"))
    anchor = (item_id, main_id)
    if append_id is None:
        return anchor, [primary], append_raw is None or append_raw == {}
    return anchor, [primary, _rate(common, append, "append", append_id, facts, parent_feed_id=main_id)], True


def _scan(transport: ReviewTransport, binding: ShopBinding, old_anchors: set[tuple[str, str]],
          has_baseline: bool, *, cancel_check=None) -> Scan:
    """Overlap can confirm continuity from any known shop-wide first-page anchor."""
    check_cancel(cancel_check)
    initial = transport.identity()
    _verify_identity(initial, binding)
    collected = []
    first_anchors = []
    seen = set()
    first_total = None
    coverage = "partial"
    for current in range(1, MAX_PAGES + 1):
        check_cancel(cancel_check)
        reply = transport.page(current)
        check_cancel(cancel_check)
        _verify_identity(reply.before, binding, initial)
        _verify_identity(reply.after, binding, initial)
        try:
            raw, total, valid = _response_page(reply.payload, current)
        except InvalidPage:
            coverage = "partial"
            break
        if current == 1:
            first_total = total
        else:
            valid = valid and total == first_total

        anchors = set()
        for row in raw:
            anchor, records, usable = _decode_row(row, reply.facts)
            if anchor is None or anchor in seen or anchor in anchors:
                valid = False
                continue
            anchors.add(anchor)
            if current == 1:
                first_anchors.append(anchor)
            collected.extend(records)
            valid = valid and usable

        seen.update(anchors)
        if not valid:
            coverage = "partial"
            break
        exhausted = current * PAGE_SIZE >= total
        if not has_baseline or exhausted or anchors & old_anchors:
            coverage = "complete"
            break
        coverage = "coverage_gap"
        if not old_anchors:
            # A previous empty list supplied no feed anchor to miss. Keep the
            # confirmed first-page keys without claiming coverage of later pages.
            break
    check_cancel(cancel_check)
    _verify_identity(transport.identity(), binding, initial)
    check_cancel(cancel_check)
    return Scan(coverage, first_anchors, collected, first_total is not None)


_UPSERT_REVIEW = """
    INSERT INTO watched_reviews
        (shop, feed_id, rate_type, item_id, item_title, parent_feed_id, order_id, main_order_id,
         buyer_masked, emotion_code, labels_json, content, media_json, occurred_at,
         append_days, first_seen_at, last_seen_at, sort_at, append_absent_at, append_new_at,
         sentiment, alert_reason, review_version, ai_queued_at, ai_error_code, notify_eligible_at)
    VALUES
        (:shop, :feed_id, :rate_type, :item_id, :item_title, :parent_feed_id, :order_id, :main_order_id,
         :buyer_masked, :emotion_code, :labels_json, :content, :media_json, :occurred_at,
         :append_days, :now, :now, COALESCE(:occurred_at, :now), :append_absent_at, :append_new_at,
         :sentiment, :alert_reason, :review_version, :ai_queued_at, :ai_error_code, :notify_eligible_at)
    ON CONFLICT(shop, feed_id, rate_type) DO UPDATE SET
        item_title=COALESCE(excluded.item_title, watched_reviews.item_title),
        order_id=COALESCE(excluded.order_id, watched_reviews.order_id),
        main_order_id=COALESCE(excluded.main_order_id, watched_reviews.main_order_id),
        buyer_masked=COALESCE(excluded.buyer_masked, watched_reviews.buyer_masked),
        emotion_code=COALESCE(excluded.emotion_code, watched_reviews.emotion_code),
        content=COALESCE(excluded.content, watched_reviews.content),
        media_json=excluded.media_json,
        occurred_at=COALESCE(excluded.occurred_at, watched_reviews.occurred_at),
        append_days=COALESCE(excluded.append_days, watched_reviews.append_days),
        last_seen_at=excluded.last_seen_at,
        append_absent_at=excluded.append_absent_at,
        append_new_at=COALESCE(watched_reviews.append_new_at, excluded.append_new_at),
        sentiment=excluded.sentiment,
        alert_reason=excluded.alert_reason,
        review_version=excluded.review_version,
        ai_error_code=excluded.ai_error_code
"""


def _review_row(conn: sqlite3.Connection, shop: str, feed_id: str, rate_type: str) -> sqlite3.Row | None:
    return conn.execute(
        "SELECT * FROM watched_reviews WHERE shop=? AND feed_id=? AND rate_type=?", (shop, feed_id, rate_type),
    ).fetchone()


def _recent_append_absence(parent: sqlite3.Row | None, baseline: str | None, cutoff: str, now: str) -> bool:
    absent_at = parent["append_absent_at"] if parent else None
    return bool(absent_at and baseline and max(baseline, cutoff) <= absent_at <= now)


def _eligible_since(state: sqlite3.Row, occurred_at: str | None, append_new_at: str | None,
                    now: str, cutoff: str, watched_since: str | None) -> str | None:
    baseline = state["baseline_at"]
    if not state["enabled"] or not baseline:
        return None
    source_time = occurred_at or append_new_at
    earliest = max(baseline, cutoff, watched_since or "", state["enabled_at"] or "")
    return now if source_time and earliest <= source_time <= now else None


def _alert_reason(sentiment: str, has_media: bool) -> str | None:
    if has_media:
        return "media_and_non_positive" if sentiment == "non_positive" else "media"
    return "non_positive" if sentiment == "non_positive" else None


def _record_alert(conn: sqlite3.Connection, shop: str, feed_id: str, rate_type: str, batch_key: str,
                  alert_reason: str, detected_at: str, silent_reason: str | None) -> bool:
    return bool(conn.execute("""
        INSERT OR IGNORE INTO review_alert_events
            (shop, feed_id, rate_type, detected_at, silent_reason, batch_key, alert_reason)
        VALUES (?, ?, ?, ?, ?, ?, ?)
    """, (shop, feed_id, rate_type, detected_at, silent_reason, batch_key, alert_reason)).rowcount)


def _media_silence(state: sqlite3.Row, scan: Scan, previous: sqlite3.Row | None,
                   eligible_at: str | None, at: datetime) -> str | None:
    if previous and previous["handled_at"]:
        return "handled"
    if not state["enabled"]:
        return "monitoring_disabled"
    if not state["baseline_at"]:
        return "baseline" if scan.coverage == "complete" else "before_baseline"
    if not eligible_at or eligible_at < max(state["baseline_at"], state["enabled_at"] or ""):
        return "historical_or_unproven"
    if _stamp(at - DELIVERY_WINDOW) >= eligible_at:
        return "review_expired"
    return None


def _persist_reviews(conn: sqlite3.Connection, state: sqlite3.Row, scan: Scan, run_id: str, at: datetime) -> None:
    """Persist watched reviews and queue eligible media before text classification."""
    shop = state["shop"]
    now, cutoff = _stamp(at), _stamp(at - FRESH_WINDOW)
    watched = {
        row["item_id"]: _source_time(row["added_at"]) for row in conn.execute(
            "SELECT item_id, added_at FROM watched_items WHERE shop=? AND enabled=1", (shop,),
        )
    }
    baseline = state["baseline_at"]
    parents = {}
    for review in scan.reviews:
        record = dict(review.source)
        if record["item_id"] not in watched:
            continue

        feed_id, rate_type = record["feed_id"], record["rate_type"]
        previous = _review_row(conn, shop, feed_id, rate_type)
        if previous and (previous["item_id"] != record["item_id"]
                         or previous["parent_feed_id"] != record["parent_feed_id"]):
            raise ReviewFailure("source_conflict")

        append_new_at = None
        if rate_type == "main":
            parents[feed_id] = previous
        else:
            parent = parents.get(record["parent_feed_id"])
            if previous:
                append_new_at = previous["append_new_at"]
            elif _recent_append_absence(parent, baseline, cutoff, now):
                append_new_at = now
        if previous and record["content"] is None:
            record["content"] = previous["content"]
        has_media = record["media_json"] != "[]"
        content_changed = previous is not None and previous["content"] != record["content"]
        has_text = _text(record["content"]) is not None
        cached = previous["sentiment"] if previous and not content_changed else None
        if cached in ("positive", "non_positive"):
            sentiment = cached
        elif has_media:
            sentiment = "not_applicable"
        else:
            sentiment = "pending" if has_text else "empty"
        alert_reason = _alert_reason(sentiment, has_media)
        changed = previous is not None and (content_changed or previous["media_json"] != record["media_json"]
                                            or previous["sentiment"] != sentiment
                                            or previous["alert_reason"] != alert_reason)
        eligible_at = previous["notify_eligible_at"] if previous else _eligible_since(
            state, record["occurred_at"], append_new_at, now, cutoff, watched[record["item_id"]],
        )
        conn.execute(_UPSERT_REVIEW, {
            **record, "shop": shop, "now": now, "sentiment": sentiment, "alert_reason": alert_reason,
            "review_version": previous["review_version"] + int(changed) if previous else 1,
            "ai_queued_at": previous["ai_queued_at"] if previous else now if baseline else None,
            "ai_error_code": ("content_changed" if content_changed and previous["ai_attempted_at"]
                              else previous["ai_error_code"] if previous and not content_changed else None),
            "notify_eligible_at": eligible_at,
            "append_absent_at": now if review.append_absent else None, "append_new_at": append_new_at,
        })
        if has_media:
            silence = _media_silence(state, scan, previous, eligible_at, at)
            _record_alert(conn, shop, feed_id, rate_type, run_id, alert_reason, eligible_at or now, silence)


def eligible_alert_events(conn: sqlite3.Connection, shop: str, batch_key: str) -> list[sqlite3.Row]:
    """Return active review events for a collection run or an AI classification batch."""
    return conn.execute("""
        SELECT e.shop, e.feed_id, e.rate_type, e.detected_at, e.batch_key,
               r.item_id, r.item_title, r.parent_feed_id, r.emotion, r.sentiment, e.alert_reason, r.labels_json,
               r.content, r.media_json, r.occurred_at, r.handled_at
        FROM review_alert_events e
        JOIN watched_reviews r USING(shop, feed_id, rate_type)
        JOIN review_sync_state s USING(shop)
        JOIN watched_items w ON w.shop=e.shop AND w.item_id=r.item_id
        WHERE e.shop=? AND e.batch_key=? AND e.silent_reason IS NULL AND e.alert_reason IS NOT NULL
          AND r.handled_at IS NULL
          AND s.enabled=1 AND e.detected_at>=s.enabled_at AND w.enabled=1
        ORDER BY e.feed_id, e.rate_type
    """, (shop, batch_key)).fetchall()


def _reserve_sentiment(conn: sqlite3.Connection, shop: str, rows: list[sqlite3.Row],
                       model: str, at: datetime) -> tuple[list[tuple[sqlite3.Row, str]], int]:
    claimed = []
    byte_count = consumed = 0
    for row in rows:
        text = ai.redact_review_text(row["content"] or "", (row["order_id"], row["main_order_id"], row["buyer_masked"]))
        size = len(_json(text).encode("utf-8"))
        key = (shop, row["feed_id"], row["rate_type"])
        if size > ai.REVIEW_BATCH_BYTES:
            conn.execute("""
                UPDATE watched_reviews SET ai_error_code='text_too_long'
                WHERE shop=? AND feed_id=? AND rate_type=? AND sentiment='pending'
                  AND handled_at IS NULL AND content IS ? AND ai_attempted_at IS ?
            """, (*key, row["content"], row["ai_attempted_at"]))
            consumed += 1
            continue
        if byte_count + size > ai.REVIEW_BATCH_BYTES:
            break
        reserved = conn.execute("""
            UPDATE watched_reviews AS r SET ai_attempted_at=?, ai_model=?, ai_prompt_version=?
            WHERE shop=? AND feed_id=? AND rate_type=? AND sentiment='pending'
              AND handled_at IS NULL AND content IS ? AND ai_attempted_at IS ?
              AND EXISTS (SELECT 1 FROM watched_items w WHERE w.shop=r.shop AND w.item_id=r.item_id AND w.enabled=1)
        """, (_stamp(at), model, ai.REVIEW_SENTIMENT_PROMPT_VERSION, *key, row["content"], row["ai_attempted_at"]))
        consumed += 1
        if reserved.rowcount:
            claimed.append((row, text))
            byte_count += size
    return claimed, consumed


def _claim_sentiment(db_path: Path, shop: str, model: str, at: datetime) -> tuple[list[tuple[sqlite3.Row, str]], int]:
    cutoff = _stamp(at - FRESH_WINDOW)
    with write_connection(db_path, background=True, row_factory=sqlite3.Row) as conn, immediate_transaction(conn):
        rows = conn.execute(f"""
            SELECT {_SENTIMENT_FIELDS}
            FROM watched_reviews r
            JOIN watched_items w USING (shop, item_id)
            JOIN review_sync_state s USING (shop)
            WHERE r.shop=? AND w.enabled=1 AND s.baseline_at IS NOT NULL
              AND r.sentiment='pending' AND r.handled_at IS NULL AND r.ai_attempted_at IS NULL
              AND r.ai_error_code IS NULL AND r.ai_queued_at>=? AND r.ai_queued_at>=s.baseline_at
            ORDER BY r.ai_queued_at, r.feed_id, r.rate_type LIMIT ?
        """, (shop, cutoff, ai.REVIEW_BATCH_SIZE)).fetchall()
        return _reserve_sentiment(conn, shop, rows, model, at)


def _store_sentiment(db_path: Path, shop: str, batch_key: str, claimed: list[tuple[sqlite3.Row, str]],
                     labels: dict[int, str], error: str | None, at: datetime, claimed_at: datetime, *,
                     manual: bool = False) -> dict[str, int]:
    counts = {"positive": 0, "non_positive": 0, "notified": 0}
    now = _stamp(at)
    claim = _stamp(claimed_at)
    cutoff = _stamp(at - DELIVERY_WINDOW)
    with write_connection(db_path, background=True, row_factory=sqlite3.Row) as conn, immediate_transaction(conn):
        state = _state(conn, shop)
        for index, (original, _) in enumerate(claimed):
            key = (shop, original["feed_id"], original["rate_type"])
            row = _review_row(conn, *key)
            if row is None or row["ai_attempted_at"] != claim:
                continue
            label = labels.get(index)
            if label not in ("positive", "non_positive") or row["content"] != original["content"]:
                code = "content_changed" if row["content"] != original["content"] else error or "invalid_model_output"
                conn.execute("UPDATE watched_reviews SET ai_error_code=? WHERE shop=? AND feed_id=? AND rate_type=?",
                             (code, *key))
                continue
            reason = _alert_reason(label, row["media_json"] != "[]")
            conn.execute("""
                UPDATE watched_reviews
                SET sentiment=?, alert_reason=?, ai_classified_at=?, ai_error_code=NULL,
                    review_version=review_version+1
                WHERE shop=? AND feed_id=? AND rate_type=?
            """, (label, reason, now, *key))
            counts[label] += 1
            eligible_at = row["notify_eligible_at"]
            if reason and not row["handled_at"] and state and state["enabled"] and state["baseline_at"] and eligible_at:
                allowed = max(state["baseline_at"], state["enabled_at"] or "") <= eligible_at and cutoff < eligible_at <= now
                watched = conn.execute("SELECT enabled FROM watched_items WHERE shop=? AND item_id=?",
                                       (shop, row["item_id"])).fetchone()
                if watched and watched["enabled"] and (not manual or (allowed and row["ai_queued_at"])):
                    silence = None if allowed else "review_expired"
                    if _record_alert(conn, *key, batch_key, reason, eligible_at, silence) and allowed:
                        counts["notified"] += 1
    return counts


def _ensure_state(conn: sqlite3.Connection, shop: str) -> None:
    conn.execute("INSERT OR IGNORE INTO review_sync_state(shop) VALUES(?)", (shop,))


def _state(conn: sqlite3.Connection, shop: str) -> sqlite3.Row | None:
    return conn.execute("SELECT * FROM review_sync_state WHERE shop=?", (shop,)).fetchone()


def _finish_run(conn: sqlite3.Connection, run_id: str, at: str, status: str, summary: str) -> None:
    conn.execute("""
        UPDATE sync_runs SET finished_at=?, status=?, summary=?
        WHERE run_id=? AND status='running'
    """, (at, status, summary, run_id))


class ReviewService:
    def __init__(self, db_path: Path, *, transport_factory: TransportFactory = open_live_transport,
                 on_sync_failure: FailureHook | None = None, clock: Callable[[], datetime] | None = None,
                 on_run_complete: Callable[[Path, str, str, str], None] | None = None):
        self.db_path = db_path
        self.transport_factory = transport_factory
        self.on_sync_failure = on_sync_failure
        self.on_run_complete = on_run_complete
        self.clock = clock or (lambda: datetime.now(CN))

    @staticmethod
    def _binding_token(conn, shop):
        binding = _read_binding(conn, shop)
        if (binding is None or not _valid_key(binding.instance_id)
                or not _valid_key(binding.tenant_id or binding.uid)):
            raise BindingRequired(shop)
        state = _state(conn, shop)
        generation = state["config_generation"] if state is not None else 0
        fingerprint = hashlib.sha256(_json([binding.instance_id, binding.tenant_id, binding.uid]).encode()).digest()
        return fingerprint, generation

    def _require_binding(self, shop: str) -> None:
        self.binding_token(shop)

    def binding_token(self, shop):
        with read_connection(self.db_path, row_factory=sqlite3.Row) as conn:
            conn.execute("BEGIN")
            return self._binding_token(conn, shop)

    def _verify_token(self, conn, shop, expected):
        if expected is None:
            return
        try:
            fingerprint, generation = self._binding_token(conn, shop)
        except BindingRequired:
            raise ReviewFailure("binding_changed") from None
        if fingerprint != expected[0]:
            raise ReviewFailure("binding_changed")
        if generation != expected[1]:
            raise ReviewFailure("config_changed")

    def start(self, shop: str, *, slot: str | None = None) -> dict | None:
        """Acquire the DB-wide process lease before persisting/accepting a review run."""
        shop = _key(shop, "shop")
        self._require_binding(shop)
        lease = try_acquire_collection_lock(self.db_path)
        if lease is None:
            raise CollectionBusy()
        run_id = uuid.uuid4().hex
        try:
            with use_collection_lease(lease):
                recover_interrupted_runs(self.db_path)
                accepted = self._accept(shop, run_id, slot)
            if not accepted:
                lease.close()
                return None
            worker = threading.Thread(
                target=self._worker, args=(shop, run_id, accepted, lease), name="miao-review-fetch", daemon=True,
            )
            worker.start()
        except BaseException:
            try:
                with use_collection_lease(lease):
                    recover_interrupted_runs(self.db_path, run_id=run_id)
            finally:
                lease.close()
            raise
        return {"accepted": True, "run_id": run_id, "shop": shop}

    def _accept(self, shop: str, run_id: str, slot: str | None, *, expected=None) -> sqlite3.Row | None:
        with write_connection(self.db_path, background=True, row_factory=sqlite3.Row) as conn, immediate_transaction(conn):
            self._verify_token(conn, shop, expected)
            _ensure_state(conn, shop)
            state = _state(conn, shop)
            if slot is not None and (not state["enabled"] or state["paused_reason"]
                                     or (state["last_scheduled_slot"] or "") >= slot):
                return None
            conn.execute("""
                INSERT INTO sync_runs(run_id, job_id, trigger, started_at, status)
                VALUES (?, ?, ?, ?, 'running')
            """, (run_id, JOB_ID, "manual" if slot is None else "schedule", _stamp(self.clock())))
            conn.execute("""
                UPDATE review_sync_state SET last_run_id=?, last_scheduled_slot=COALESCE(?, last_scheduled_slot)
                WHERE shop=?
            """, (run_id, slot, shop))
            return state

    def _worker(self, shop: str, run_id: str, start_state: sqlite3.Row, lease: CollectionLease) -> None:
        try:
            with use_collection_lease(lease):
                result = self.run_accepted(shop, run_id, start_state)
        finally:
            lease.close()
        self.after_collection(shop, run_id, result)

    def run_accepted(self, shop, run_id, start_state, *, expected=None, cancel_check=None, seal_commit=None):
        outage = coverage = reason = None
        generation = start_state["config_generation"]
        try:
            try:
                coverage = self._collect(shop, run_id, start_state, expected=expected,
                                         cancel_check=cancel_check, seal_commit=seal_commit)
            except TaskCancelled:
                raise
            except ReviewFailure as exc:
                reason = exc.code
            except Exception:
                reason = "fetch_failed"
                LOG.warning("评价采集失败")
            if reason is not None:
                if seal_commit is not None:
                    seal_commit()
                outage = self._failed(shop, run_id, reason, generation)
        except TaskCancelled as exc:
            with write_connection(self.db_path, background=True) as conn, immediate_transaction(conn):
                _finish_run(conn, run_id, _stamp(self.clock()), "error", exc.marker)
            raise
        finally:
            recover_interrupted_runs(self.db_path, run_id=run_id)
        status = "ok" if coverage == "complete" else ("partial" if coverage else "error")
        return {"status": status, "coverage": coverage, "reason": reason, "outage": outage}

    def after_collection(self, shop, run_id, result, *, submit_pending=None):
        outage = result["outage"]
        coverage = result["coverage"]
        if outage and self.on_sync_failure:
            try:
                self.on_sync_failure(self.db_path, shop, run_id, outage)
            except TaskCancelled:
                raise
            except Exception:
                LOG.warning("评价采集暂停通知调用失败")
        if coverage:
            self._notify_batch(shop, run_id, coverage)
            if submit_pending is None:
                self.process_pending(shop, delivered_batch=run_id)
            else:
                submit_pending(shop, run_id)

    def _notify_batch(self, shop: str, batch_key: str, coverage: str) -> None:
        if self.on_run_complete:
            try:
                self.on_run_complete(self.db_path, shop, batch_key, coverage)
            except TaskCancelled:
                raise
            except Exception:
                LOG.warning("评价采集完成通知调用失败")

    def _recover_unqueued_alerts(self, shop: str, delivered_batch: str | None) -> None:
        if not self.on_run_complete:
            return
        with read_connection(self.db_path) as conn:
            batches = conn.execute("""
                SELECT DISTINCT e.batch_key
                FROM review_alert_events e
                JOIN watched_reviews r USING (shop, feed_id, rate_type)
                JOIN review_sync_state s USING (shop)
                JOIN watched_items w USING (shop, item_id)
                WHERE e.shop=? AND e.silent_reason IS NULL AND e.alert_reason IS NOT NULL
                  AND r.handled_at IS NULL AND w.enabled=1 AND s.enabled=1
                  AND e.detected_at>=s.enabled_at AND e.detected_at>?
                  AND e.batch_key<>?
                  AND NOT EXISTS (
                      SELECT 1 FROM notification_delivery d WHERE d.shop=e.shop
                        AND d.scene='negative_review' AND d.event_key=e.batch_key
                  )
            """, (shop, _stamp(self.clock() - DELIVERY_WINDOW), delivered_batch or "")).fetchall()
        for (batch_key,) in batches:
            self._notify_batch(shop, batch_key, "complete")

    def process_pending(self, shop: str | None = None, *, delivered_batch: str | None = None,
                        cancel_check=None, seal_commit=None, progress_cb=None, strict=False) -> dict | None:
        """Drain new committed reviews, never retaining the browser or SQLite write lock."""
        try:
            if shop is None:
                with read_connection(self.db_path) as conn:
                    shops = [name for (name,) in conn.execute("SELECT shop FROM review_sync_state")]
            else:
                shops = [shop]
            still_pending = 0
            for name in shops:
                check_cancel(cancel_check)
                with _sentiment_lock(self.db_path, name):
                    check_cancel(cancel_check)
                    self._recover_unqueued_alerts(name, delivered_batch)
                    still_pending += self._classify_pending(name, cancel_check=cancel_check, progress_cb=progress_cb)
            if seal_commit is not None:
                seal_commit()
            if strict:
                return {"still_pending": still_pending}
        except TaskCancelled:
            raise
        except Exception:
            if strict:
                raise
            LOG.warning("评价待识别任务失败")

    def _classify_pending(self, shop: str, *, cancel_check=None, progress_cb=None) -> int:
        # 3 pages contain at most 120 main/append records. Larger backlogs resume
        # on the next collection or review-scene configuration save.
        still_pending = 0
        for batch_index in range(8):
            check_cancel(cancel_check)
            runtime = ai.get_review_sentiment_runtime(self.db_path)
            if not runtime["ai_ready"]:
                break
            check_cancel(cancel_check)
            claimed_at = self.clock()
            claimed, consumed = _claim_sentiment(self.db_path, shop, runtime["effective_model"], claimed_at)
            if not consumed:
                break
            still_pending += consumed - len(claimed)
            if not claimed:
                continue
            result = self._classify_batch(shop, claimed, runtime, claimed_at)
            check_cancel(cancel_check)
            if progress_cb is not None:
                progress_cb({"current_step": "正在处理待识别评价", "step_done": batch_index + 1, "step_total": 0})
            if result is None:
                still_pending += len(claimed)
                break
            still_pending += len(claimed) - result["positive"] - result["non_positive"]
        return still_pending

    def _classify_batch(self, shop: str, claimed: list[tuple[sqlite3.Row, str]],
                        runtime: dict, claimed_at: datetime, *, manual: bool = False,
                        seal_commit=None) -> dict[str, int] | None:
        error = None
        try:
            labels = ai.classify_review_sentiment(self.db_path, [text for _, text in claimed], runtime)
        except (ai.ReviewSentimentConfigChanged, TaskCancelled) as exc:
            with write_connection(self.db_path, background=True) as conn, immediate_transaction(conn):
                conn.executemany("""
                    UPDATE watched_reviews SET ai_attempted_at=?, ai_model=?, ai_prompt_version=?
                    WHERE shop=? AND feed_id=? AND rate_type=? AND ai_attempted_at=?
                """, [(row["ai_attempted_at"], row["ai_model"], row["ai_prompt_version"],
                       shop, row["feed_id"], row["rate_type"], _stamp(claimed_at)) for row, _ in claimed])
            if isinstance(exc, TaskCancelled):
                raise
            return None
        except Exception:
            labels, error = {}, "ai_request_failed"
        cancelled = None
        if seal_commit is not None:
            try:
                seal_commit()
            except TaskCancelled as exc:
                # A claimed batch must settle even when stopping before the final write.
                cancelled = exc
        batch_key = "review-ai-" + uuid.uuid4().hex
        counts = _store_sentiment(self.db_path, shop, batch_key, claimed, labels, error,
                                  self.clock(), claimed_at, manual=manual)
        if counts["notified"] or (labels and not manual):
            self._notify_batch(shop, batch_key, "complete")
        if cancelled is not None:
            raise cancelled
        return counts

    def validate_reclassify(self, body: object) -> tuple:
        if not isinstance(body, dict) or set(body) - {"shop", "item_id", "limit"}:
            raise ValueError("无效的评价补识别请求字段")
        shop = _key(body.get("shop"), "shop")
        raw_item_id = body.get("item_id", "")
        item_id = _key(raw_item_id, "item_id") if raw_item_id != "" else ""
        limit = body.get("limit", 50)
        if type(limit) is not int or not 1 <= limit <= 100:
            raise ValueError("limit 必须为 1 至 100 的整数")
        with read_connection(self.db_path) as conn:
            known_shop = conn.execute("""
                SELECT 1 FROM watched_items WHERE shop=?1
                UNION ALL SELECT 1 FROM review_sync_state WHERE shop=?1
                UNION ALL SELECT 1 FROM review_shop_bindings WHERE shop=?1
                UNION ALL SELECT 1 FROM warehouse_batch WHERE shop=?1
                UNION ALL SELECT 1 FROM live_item_batch WHERE shop_name=?1
                LIMIT 1
            """, (shop,)).fetchone()
        if known_shop is None:
            raise ValueError("无效的 shop")
        runtime = ai.get_review_sentiment_runtime(self.db_path)
        if not runtime["ai_ready"]:
            raise ReclassifyRefused("ai_not_configured", "尚未配置「评价情感判定」AI 模型，请先到 AI 配置页绑定模型")
        return shop, item_id, limit, runtime

    def reclassify(self, body: object, *, cancel_check=None, seal_commit=None, progress_cb=None) -> dict:
        check_cancel(cancel_check)
        shop, item_id, limit, runtime = self.validate_reclassify(body)
        lock = _sentiment_lock(self.db_path, shop)
        if not lock.acquire(blocking=False):
            raise ReclassifyRefused("reclassify_busy", "AI 补识别正在进行中，请稍候")
        try:
            return self._reclassify_pending(shop, item_id, limit, runtime, cancel_check=cancel_check,
                                            seal_commit=seal_commit, progress_cb=progress_cb)
        finally:
            lock.release()

    def _reclassify_pending(self, shop: str, item_id: str, limit: int, runtime: dict, *,
                            cancel_check=None, seal_commit=None, progress_cb=None) -> dict:
        scope = """
            FROM watched_reviews r JOIN watched_items w USING (shop, item_id)
            WHERE r.shop=? AND w.enabled=1 AND (?='' OR r.item_id=?)
              AND r.sentiment='pending' AND r.handled_at IS NULL
              AND TRIM(r.content, ' ' || char(9, 10, 11, 12, 13, 160, 12288))<>''
        """
        params = (shop, item_id, item_id)
        with read_connection(self.db_path, row_factory=sqlite3.Row) as conn:
            rows = conn.execute(f"""
                SELECT {_SENTIMENT_FIELDS} {scope}
                ORDER BY r.sort_at DESC, r.feed_id DESC, r.rate_type DESC LIMIT ?
            """, (*params, limit)).fetchall()

        totals = {"positive": 0, "non_positive": 0, "notified": 0}
        offset = 0
        while offset < len(rows):
            check_cancel(cancel_check)
            claimed_at = self.clock()
            with write_connection(self.db_path, background=True) as conn, immediate_transaction(conn):
                claimed, consumed = _reserve_sentiment(
                    conn, shop, rows[offset:offset + ai.REVIEW_BATCH_SIZE], runtime["effective_model"], claimed_at,
                )
            offset += consumed
            if claimed:
                result = self._classify_batch(
                    shop, claimed, runtime, claimed_at, manual=True,
                    seal_commit=seal_commit if offset >= len(rows) else None,
                )
                if result is None:
                    check_cancel(cancel_check)
                    break
                if offset >= len(rows):
                    seal_commit = None
                for key, count in result.items():
                    totals[key] += count
            if offset < len(rows):
                check_cancel(cancel_check)
            if progress_cb is not None:
                progress_cb({"current_step": "正在补识别评价", "step_done": offset, "step_total": len(rows)})
        if seal_commit is not None:
            seal_commit()

        with read_connection(self.db_path) as conn:
            conn.execute("BEGIN")
            remaining_pending = conn.execute(f"SELECT COUNT(*) {scope}", params).fetchone()[0]
            if rows:
                placeholders = ", ".join("(?, ?)" for _ in rows)
                keys = [value for row in rows for value in (row["feed_id"], row["rate_type"])]
                still_pending = conn.execute(f"""
                    SELECT COUNT(*) {scope} AND (r.feed_id, r.rate_type) IN (VALUES {placeholders})
                """, (*params, *keys)).fetchone()[0]
            else:
                still_pending = 0
        classified = totals["positive"] + totals["non_positive"]
        message = "当前没有需要 AI 补识别的待识别评价"
        if rows:
            message = f"AI 补识别完成：处理 {classified} 条（非正面 {totals['non_positive']} 条，纯好评 {totals['positive']} 条）"
            if still_pending:
                message += f"，另有 {still_pending} 条识别失败留在待识别"
        return {"ok": True, "shop": shop, "scanned": len(rows), "classified": classified, **totals,
                "still_pending": still_pending, "remaining_pending": remaining_pending, "message": message}

    def _collect(self, shop: str, run_id: str, start_state: sqlite3.Row, *,
                 expected=None, cancel_check=None, seal_commit=None) -> str:
        check_cancel(cancel_check)
        with read_connection(self.db_path, row_factory=sqlite3.Row) as conn:
            conn.execute("BEGIN")
            self._verify_token(conn, shop, expected)
            binding = _read_binding(conn, shop)
            if (binding is None or not _valid_key(binding.instance_id)
                    or not _valid_key(binding.tenant_id or binding.uid)):
                raise ReviewFailure("binding_required")
            if binding.uid is not None:
                _require_single_shop(conn, shop)
        anchors = {tuple(key) for key in json.loads(start_state["anchors_json"])}
        with self.transport_factory(binding) as transport:
            result = _scan(transport, binding, anchors, start_state["baseline_at"] is not None,
                           cancel_check=cancel_check)

        at = self.clock()
        now = _stamp(at)
        check_cancel(cancel_check)
        with write_connection(self.db_path, background=True, row_factory=sqlite3.Row) as conn, immediate_transaction(conn):
            if _read_binding(conn, shop) != binding:
                raise ReviewFailure("binding_changed")
            if binding.uid is not None:
                _require_single_shop(conn, shop)
            state = _state(conn, shop)
            if state["config_generation"] != start_state["config_generation"]:
                raise ReviewFailure("config_changed")
            if seal_commit is not None:
                seal_commit()
            _persist_reviews(conn, state, result, run_id, at)
            complete = result.coverage == "complete"
            save_anchors = complete or (not anchors and result.coverage == "coverage_gap")
            conn.execute("""
                UPDATE review_sync_state SET
                    baseline_at=CASE WHEN ? THEN COALESCE(baseline_at, ?) ELSE baseline_at END,
                    anchors_json=CASE WHEN ? THEN ? ELSE anchors_json END,
                    last_sync_at=COALESCE(?, last_sync_at), coverage=?,
                    paused_reason=CASE WHEN ? THEN NULL ELSE paused_reason END,
                    paused_at=CASE WHEN ? THEN NULL ELSE paused_at END
                WHERE shop=?
            """, (complete, now, save_anchors, _json(result.anchors), now if result.scanned_first_page else None,
                  result.coverage, complete, complete, shop))
            _finish_run(conn, run_id, now, "ok" if complete else "partial", result.coverage)
        return result.coverage

    def _failed(self, shop: str, run_id: str, code: str, generation: int) -> str | None:
        now = _stamp(self.clock())
        with write_connection(self.db_path, background=True, row_factory=sqlite3.Row) as conn, immediate_transaction(conn):
            _finish_run(conn, run_id, now, "error", code)
            if code in ("login", "risk"):
                state = _state(conn, shop)
                if not state["paused_reason"]:
                    conn.execute(
                        "UPDATE review_sync_state SET paused_reason=?, paused_at=? WHERE shop=?", (code, now, shop),
                    )
                    if state["enabled"] and state["config_generation"] == generation:
                        return code
        return None

    def scheduler_tick(self, now: datetime, *, submit=None) -> None:
        local = now.astimezone(CN)
        if not 25 <= local.minute <= 29:
            return
        slot = local.strftime("%Y-%m-%dT%H:25")
        with read_connection(self.db_path) as conn:
            shops = conn.execute("""
                SELECT s.shop FROM review_sync_state s JOIN review_shop_bindings b USING(shop)
                WHERE s.enabled=1 AND s.paused_reason IS NULL
                  AND (s.last_scheduled_slot IS NULL OR s.last_scheduled_slot<?)
                ORDER BY s.last_scheduled_slot, s.shop
            """, (slot,)).fetchall()
        for (shop,) in shops:
            try:
                if submit is not None:
                    submit(shop, slot=slot)
                elif self.start(shop, slot=slot):
                    return
            except BindingRequired:
                # 绑定在查询与受理之间被删掉：跳过这家店，别打断其他店的调度。
                continue
            except CollectionBusy:
                # Leave the shop due inside this slot, without recording acceptance.
                return


def review_scheduler_enabled(env: Mapping[str, str] = os.environ) -> bool:
    # macOS development hosts must never start automatic review collection.
    if sys.platform == "darwin":
        return False
    off = {"0", "no", "off", "false"}
    return (env.get("MIAO_ENABLE_REVIEW_SCHEDULER", "").strip().lower() in {"1", "yes", "on", "true"}
            and env.get("MIAO_ENABLE_HOURLY_SCHEDULER", "").strip().lower() not in off)


def start_review_scheduler(service: ReviewService, stop_event: threading.Event, *, submit=None) -> None:
    if not review_scheduler_enabled():
        return

    def loop() -> None:
        while not stop_event.wait(20):
            try:
                if submit is None:
                    service.scheduler_tick(datetime.now(CN))
                else:
                    service.scheduler_tick(datetime.now(CN), submit=submit)
            except Exception:
                LOG.warning("评价采集调度失败")

    threading.Thread(target=loop, name="miao-review-scheduler", daemon=True).start()


class ReviewNotFound(LookupError):
    pass


def _sync_view(conn: sqlite3.Connection, shop: str) -> dict:
    row = conn.execute("""
        SELECT s.*, r.status AS run_status, r.summary AS run_summary
        FROM review_sync_state s LEFT JOIN sync_runs r ON r.run_id=s.last_run_id
        WHERE s.shop=?
    """, (shop,)).fetchone()
    binding = _binding_view(conn, shop)
    if row is None:
        return {"status": "idle", "running": False, "last_run_id": None, "last_sync_at": None,
                "coverage": None, "coverage_gap": None, "paused_reason": None, "enabled": False,
                "last_error": None, "bound": binding is not None, "binding": binding}

    running = row["run_status"] == "running"
    if running:
        status = "running"
    elif row["paused_reason"]:
        status = "paused"
    else:
        status = row["run_status"] or "idle"

    error = None
    if row["run_status"] == "error":
        summary = row["run_summary"]
        error = summary if summary in FAILURE_CODES else "interrupted"
    # The frozen frontend reads coverage_gap separately to render its status note.
    gap = "本次评价与上次确认的评价未能接上" if row["coverage"] == "coverage_gap" else None
    return {"status": status, "running": running, "last_run_id": row["last_run_id"],
            "last_sync_at": row["last_sync_at"], "coverage": row["coverage"], "coverage_gap": gap,
            "paused_reason": row["paused_reason"], "enabled": bool(row["enabled"]), "last_error": error,
            "bound": binding is not None, "binding": binding}


def _config_view(conn: sqlite3.Connection, shop: str) -> dict:
    state = _state(conn, shop)
    return {"shop": shop, "enabled_at": state["enabled_at"] if state else None,
            "baseline_at": state["baseline_at"] if state else None, **_sync_view(conn, shop)}


def _recover_orphaned_review(db_path: Path, shop: str) -> None:
    with read_connection(db_path) as conn:
        running = conn.execute("""
            SELECT 1 FROM review_sync_state s JOIN sync_runs r ON r.run_id=s.last_run_id
            WHERE s.shop=? AND r.status='running'
        """, (shop,)).fetchone()
    if running:
        try:
            with collection_lock(db_path):
                pass  # The lease recovers interrupted runs before yielding.
        except CollectionBusy:
            pass


def get_config(db_path: Path, shop: str) -> dict:
    shop = _key(shop, "shop")
    _recover_orphaned_review(db_path, shop)
    with read_connection(db_path, row_factory=sqlite3.Row) as conn:
        conn.execute("BEGIN")
        return _config_view(conn, shop)


def set_config(db_path: Path, shop: str, enabled: bool) -> dict:
    shop = _key(shop, "shop")
    if type(enabled) is not bool:
        raise ValueError("enabled 必须为布尔值")
    with write_connection(db_path, row_factory=sqlite3.Row) as conn, immediate_transaction(conn):
        _ensure_state(conn, shop)
        conn.execute("""
            UPDATE review_sync_state SET enabled=?, enabled_at=?, baseline_at=NULL, anchors_json='[]',
                config_generation=config_generation+1
            WHERE shop=? AND enabled<>?
        """, (enabled, _stamp(datetime.now(CN)) if enabled else None, shop, enabled))
        return _config_view(conn, shop)


def _account_parts(nick: object) -> tuple[str, str | None]:
    """千牛昵称拆成（主账号, 子账号）：子账号是「主账号:子账号」，中英文冒号都认。

    没有冒号时返回 (昵称, None)：主账号登录。
    """
    text = str(nick or "").strip()
    for separator in (":", "："):
        if separator in text:
            head, _, tail = text.partition(separator)
            return head.strip(), tail.strip()
    return text, None


def _shop_matches(shop: str, nick: object) -> bool:
    """主账号昵称等于店铺名，或子账号的主账号严格等于店铺名（子账号名非空）才算同一店铺。

    前缀相似的其他店铺（「索利诺旗舰店2」「索利诺旗舰店二店:十月」「他店:十月」）一律不算。
    """
    head, sub = _account_parts(nick)
    if not head or head != shop.strip():
        return False
    return sub is None or bool(sub)


def _probe_message(shop: str, code: str, version: str | None, detected: str | None) -> str:
    if code == "bridge_upgrade_required":
        from .review_bridge import MIN_VERSION_TEXT

        return (f"取数桥扩展版本过低（当前版本 {version or '未知'}，"
                f"需要 >= {MIN_VERSION_TEXT}，请在扩展页点击刷新）")
    if code == "shop_mismatch":
        return (f"当前浏览器登录的是「{detected or '未知店铺'}」，与目标店铺「{shop}」不一致"
                "（为防串店拒绝绑定，请先切回正确店铺）")
    return _PROBE_MESSAGES.get(code, _PROBE_MESSAGES["probe_failed"])


def _probe_bridge(shop: str) -> tuple[dict | None, dict]:
    """跑一次只读握手探测，返回（探测结果，给前端的字段）。不写库、不发千牛评价请求。"""
    from . import review_bridge

    try:
        facts = review_bridge.probe_bridge()
    except review_bridge.BridgeProbeError as exc:
        return None, {"ok": False, "shop": shop, "matched": False, "bridge_version": exc.version,
                      "detected_shop": None, "detected_account": None, "uid_masked": None,
                      "code": exc.code, "message": _probe_message(shop, exc.code, exc.version, None)}
    version, account = facts["version"], facts["nick"] or None
    head, sub = _account_parts(account)
    detected = head or None                      # 主店铺名：子账号登录时也回主账号名
    uid_masked = _mask_uid(facts["uid"]) if facts["uid"] else None
    code = None
    if not facts["logged_in"]:
        code = "not_logged_in"
    elif not _shop_matches(shop, account):
        code = "shop_mismatch"
    if code is None:
        suffix = f"（登录账号「{account}」）" if sub else ""
        message = f"已检测到取数桥 {version}，当前登录店铺「{detected}」{suffix}与目标一致，可确认绑定。"
    else:
        message = _probe_message(shop, code, version, account)
    payload = {
        "ok": code is None, "shop": shop, "matched": code is None, "bridge_version": version,
        "detected_shop": detected, "detected_account": account, "uid_masked": uid_masked,
        "code": code, "message": message,
    }
    return (facts if code is None else None), payload


def probe_binding(shop: str) -> dict:
    """页面一键检测：只读握手探测当前浏览器里的取数桥与登录店铺，不写库。"""
    return _probe_bridge(_key(shop, "shop"))[1]


def _clear_binding_error(conn: sqlite3.Connection, shop: str) -> None:
    """绑定成功后清掉残留的 binding_required 错误态；其他失败原因（掉登录、风控）保留。"""
    row = conn.execute("""
        SELECT r.status AS status, r.summary AS summary
        FROM review_sync_state s JOIN sync_runs r ON r.run_id=s.last_run_id
        WHERE s.shop=?
    """, (shop,)).fetchone()
    if row and row["status"] == "error" and row["summary"] == "binding_required":
        conn.execute("UPDATE review_sync_state SET last_run_id=NULL WHERE shop=?", (shop,))


def bind_shop_from_bridge(db_path: Path, shop: str) -> dict:
    """页面一键绑定：后端亲自再探测一次，核验版本 / 登录 / 店铺一致后才写入绑定。

    前端传来的 uid 一律不采信；探测不通过就抛 BindingRefused（409），绝不写库。
    """
    shop = _key(shop, "shop")
    facts, payload = _probe_bridge(shop)
    if facts is None:
        raise BindingRefused({
            "ok": False, "code": payload["code"], "error": payload["message"], "message": payload["message"],
            "bridge_version": payload["bridge_version"], "detected_shop": payload["detected_shop"],
            "detected_account": payload["detected_account"], "uid_masked": payload["uid_masked"],
        })
    try:
        bind_shop(db_path, shop=shop, uid=facts["uid"], single_shop=True, instance_id=facts["instance"])
    except ValueError as exc:
        raise BindingRefused({
            "ok": False, "code": "binding_conflict", "error": str(exc), "message": str(exc),
            "bridge_version": facts["version"], "detected_shop": _account_parts(facts["nick"])[0] or None,
            "detected_account": facts["nick"] or None, "uid_masked": _mask_uid(facts["uid"]),
        }) from None
    with write_connection(db_path, row_factory=sqlite3.Row) as conn, immediate_transaction(conn):
        _clear_binding_error(conn, shop)
        binding = _binding_view(conn, shop)
    return {"ok": True, "shop": shop, "bound": True, "binding": binding,
            "message": f"已完成「{shop}」千牛店铺绑定"}


def handle(db_path: Path, shop: str, feed_id: str, rate_type: str, handled: bool) -> dict:
    shop, feed_id = _key(shop, "shop"), _key(feed_id, "feed_id")
    if not isinstance(rate_type, str) or rate_type not in RATE_TYPES:
        raise ValueError("rate_type 必须为 main 或 append")
    if type(handled) is not bool:
        raise ValueError("handled 必须为布尔值")
    with write_connection(db_path, row_factory=sqlite3.Row) as conn, immediate_transaction(conn):
        row = conn.execute("""
            UPDATE watched_reviews
            SET handled_at=CASE WHEN ? THEN COALESCE(handled_at, ?) ELSE NULL END
            WHERE shop=? AND feed_id=? AND rate_type=?
            RETURNING handled_at
        """, (handled, _stamp(datetime.now(CN)), shop, feed_id, rate_type)).fetchone()
        if row is None:
            raise ReviewNotFound("评价不存在")
        if handled:
            _silence_handled_event(conn, shop, feed_id, rate_type)
        return {"shop": shop, "feed_id": feed_id, "rate_type": rate_type,
                "handled": handled, "handled_at": row["handled_at"]}


def _silence_handled_event(conn: sqlite3.Connection, shop: str, feed_id: str, rate_type: str) -> None:
    conn.execute("""
        UPDATE review_alert_events SET silent_reason='handled'
        WHERE shop=? AND feed_id=? AND rate_type=? AND silent_reason IS NULL
    """, (shop, feed_id, rate_type))


def _review_counts(conn: sqlite3.Connection, shop: str) -> dict:
    columns = ("unhandled_actionable", "unhandled_pending", "unhandled_media", "unhandled_non_positive")
    rows = conn.execute(f"""
        SELECT w.item_id, COUNT(CASE WHEN {_ACTIONABLE} THEN 1 END),
               COUNT(CASE WHEN r.sentiment='pending' THEN 1 END),
               COUNT(CASE WHEN json_array_length(r.media_json)>0 THEN 1 END),
               COUNT(CASE WHEN r.sentiment='non_positive' THEN 1 END)
        FROM watched_items w
        LEFT JOIN watched_reviews r ON r.shop=w.shop AND r.item_id=w.item_id AND r.handled_at IS NULL
        WHERE w.shop=? AND w.enabled=1
        GROUP BY w.item_id ORDER BY w.item_id
    """, (shop,)).fetchall()
    by_item = {row[0]: dict(zip(columns, row[1:])) for row in rows}
    counts = {name: sum(values[name] for values in by_item.values()) for name in columns}
    negative = counts["unhandled_non_positive"]
    return {
        **counts, "by_item": by_item, "global_unhandled_negative": negative, "unhandled_negative": negative,
        "unhandled_negative_by_item": {item: values["unhandled_non_positive"] for item, values in by_item.items()},
    }


def handle_all(db_path: Path, body: object) -> dict:
    if (not isinstance(body, dict) or set(body) - {"shop", "item_id", "filter", "keys"}
            or not {"shop", "filter", "keys"} <= set(body)):
        raise ValueError("无效的批量通过请求字段")
    shop = _key(body["shop"], "shop")
    item_id = _key(body["item_id"], "item_id") if "item_id" in body else None
    view_filter, keys = body["filter"], body["keys"]
    if not isinstance(view_filter, str) or view_filter not in _REVIEW_FILTER_SQL:
        raise ValueError("无效的评价筛选参数")
    if not isinstance(keys, list) or not 1 <= len(keys) <= 100:
        raise ValueError("keys 必须包含 1 至 100 条已看到的评价")
    expected = {}
    for key in keys:
        if not isinstance(key, dict) or set(key) != {"feed_id", "rate_type", "review_version"}:
            raise ValueError("无效的评价键")
        feed_id, rate_type, version = _key(key["feed_id"], "feed_id"), key["rate_type"], key["review_version"]
        if (not isinstance(rate_type, str) or rate_type not in RATE_TYPES or type(version) is not int
                or not 1 <= version <= 2**63 - 1 or (feed_id, rate_type) in expected):
            raise ValueError("无效或重复的评价键")
        expected[(feed_id, rate_type)] = version

    skipped = []
    updated = already = 0
    with write_connection(db_path, row_factory=sqlite3.Row) as conn, immediate_transaction(conn):
        now = _stamp(datetime.now(CN))
        for (feed_id, rate_type), version in expected.items():
            row = conn.execute(f"""
                SELECT r.item_id, r.review_version, r.handled_at, w.enabled,
                       {_ACTIONABLE} AND ({_REVIEW_FILTER_SQL[view_filter]}) AS matches
                FROM watched_reviews r LEFT JOIN watched_items w USING(shop, item_id)
                WHERE r.shop=? AND r.feed_id=? AND r.rate_type=?
            """, (shop, feed_id, rate_type)).fetchone()
            if row is None:
                code = "not_found"
            elif not row["enabled"] or (item_id is not None and row["item_id"] != item_id):
                code = "out_of_scope"
            elif row["handled_at"]:
                already += 1
                continue
            elif row["review_version"] != version:
                code = "version_changed"
            elif not row["matches"]:
                code = "not_actionable"
            else:
                conn.execute("UPDATE watched_reviews SET handled_at=? WHERE shop=? AND feed_id=? AND rate_type=?",
                             (now, shop, feed_id, rate_type))
                _silence_handled_event(conn, shop, feed_id, rate_type)
                updated += 1
                continue
            skipped.append({"feed_id": feed_id, "rate_type": rate_type, "code": code})
        counts = _review_counts(conn, shop)
    return {"requested": len(keys), "updated": updated, "already_handled": already, "skipped": skipped, "counts": counts}


def query_fields(args: Mapping[str, list[str]], allowed: set[str]) -> dict:
    if set(args) - allowed or any(len(values) != 1 or not values[0] for values in args.values()):
        raise ValueError("无效的评价查询参数")
    fields = {name: values[0] for name, values in args.items()}
    fields["shop"] = _key(fields.get("shop"), "shop")
    return fields


def body_fields(body: object, fields: set[str]) -> dict:
    if not isinstance(body, dict) or set(body) != fields:
        raise ValueError("无效的评价请求字段")
    _key(body["shop"], "shop")
    return body


def _cursor(cursor: str, scope: str) -> tuple[str, str, str]:
    if len(cursor) > 1600 or not re.fullmatch(r"[A-Za-z0-9_-]+", cursor):
        raise ValueError("无效的 cursor")
    try:
        packed = base64.urlsafe_b64decode(cursor + "=" * (-len(cursor) % 4))
        version, saved_scope, sort_at, feed_id, rate_type = json.loads(packed)
        if (type(version) is int and version == 1 and saved_scope == scope and _source_time(sort_at) == sort_at
                and isinstance(sort_at, str) and _valid_key(feed_id)
                and isinstance(rate_type, str) and rate_type in RATE_TYPES
                and _encode_cursor(scope, sort_at, feed_id, rate_type) == cursor):
            return sort_at, feed_id, rate_type
    except (ValueError, TypeError, binascii.Error):
        pass
    raise ValueError("无效的 cursor")


def _encode_cursor(scope: str, sort_at: str, feed_id: str, rate_type: str) -> str:
    packed = _json([1, scope, sort_at, feed_id, rate_type]).encode()
    return base64.urlsafe_b64encode(packed).rstrip(b"=").decode()


def _api_item(row: sqlite3.Row) -> dict:
    result = {field: row[field] for field in (
        "feed_id", "rate_type", "parent_feed_id", "item_id", "item_title", "content",
        "occurred_at", "append_days", "buyer_masked", "main_order_id", "order_id", "handled_at",
        "reply_content", "reply_at", "first_seen_at", "sentiment", "alert_reason", "review_version",
    )}
    order = row["main_order_id"] or row["order_id"]
    return {
        **result, "labels": json.loads(row["labels_json"]), "media": json.loads(row["media_json"]),
        "emotion": {"non_positive": "negative", "positive": "positive", "pending": "pending"}.get(row["sentiment"]),
        "copy_order_no": order, "qianniu_order_url": ORDER_URL if order else None,
        "handled": row["handled_at"] is not None,
        "seller_replied": None if row["seller_replied"] is None else bool(row["seller_replied"]),
    }


def list_reviews(db_path: Path, args: Mapping[str, list[str]]) -> dict:
    """Return a current-shop page. Unknown fields and exhausted cursors are JSON null.

    Defaults are actionable, unhandled, and 20 rows. media_append is independent of
    emotion and matches any append or a main rate with recognized media. The cursor is opaque
    and bound to shop/item/filter/handled, with no tie between sort keys. Counts are
    shop-wide for enabled watched products and include zeroes for tracked items.
    """
    fields = query_fields(args, {"shop", "item_id", "filter", "handled", "limit", "cursor"})
    shop = fields["shop"]
    item_id = _key(fields["item_id"], "item_id") if "item_id" in fields else None
    view_filter, handled = fields.get("filter", "actionable"), fields.get("handled", "unhandled")
    if view_filter not in _REVIEW_FILTER_SQL or handled not in ("unhandled", "all"):
        raise ValueError("无效的评价筛选参数")
    limit = fields.get("limit", "20")
    if not re.fullmatch(r"[0-9]{1,3}", limit) or not 1 <= int(limit) <= 100:
        raise ValueError("limit 必须为 1 至 100 的整数")
    page_size = int(limit)

    conditions = ["r.shop=?", "w.enabled=1"]
    params = [shop]
    if item_id is not None:
        conditions.append("r.item_id=?")
        params.append(item_id)
    if handled == "unhandled":
        conditions.append("r.handled_at IS NULL")
    conditions.append(_REVIEW_FILTER_SQL[view_filter])

    scope = hashlib.sha256(_json([shop, item_id, view_filter, handled]).encode()).hexdigest()
    if "cursor" in fields:
        conditions.append("(r.sort_at, r.feed_id, r.rate_type)<(?, ?, ?)")
        params.extend(_cursor(fields["cursor"], scope))
    _recover_orphaned_review(db_path, shop)
    with read_connection(db_path, row_factory=sqlite3.Row) as conn:
        conn.execute("BEGIN")
        rows = conn.execute(f"""
            SELECT r.* FROM watched_reviews r JOIN watched_items w USING(shop, item_id)
            WHERE {' AND '.join(conditions)}
            ORDER BY r.sort_at DESC, r.feed_id DESC, r.rate_type DESC
            LIMIT ?
        """, (*params, page_size + 1)).fetchall()
        counts = _review_counts(conn, shop)
        sync = _sync_view(conn, shop)

    next_cursor = None
    if len(rows) > page_size:
        last = rows[page_size - 1]
        next_cursor = _encode_cursor(scope, last["sort_at"], last["feed_id"], last["rate_type"])
    return {"shop": shop, "items": [_api_item(row) for row in rows[:page_size]], "next_cursor": next_cursor,
            "sync": sync, "counts": counts}
