"""Read-only review collection and the review API's SQLite contracts.

Live integration requires PR-A's exact-form, read-only BridgeSession context
and per-request tenant evidence. See open_live_transport for the handoff.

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
from contextlib import AbstractContextManager, contextmanager
from dataclasses import dataclass, field
from datetime import datetime, timedelta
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

from .collection_lock import (
    CollectionBusy, CollectionLease, collection_lock, recover_interrupted_runs, try_acquire_collection_lock,
    use_collection_lease,
)
from .config import CN
from .db import immediate_transaction, read_connection, write_connection
from .schema import ensure_miao_schema

JOB_ID = "reviews"
PAGE_SIZE = 20
MAX_PAGES = 3
FRESH_WINDOW = timedelta(hours=48)
ORDER_URL = "https://qn.taobao.com/home.htm/trade-platform/tp/sold"
EMOTIONS = {"negative", "positive", "neutral", "pending"}
RATE_TYPES = {"main", "append"}
LOGIN_CODES = {"FAIL_SYS_SESSION_EXPIRED", "FAIL_SYS_USER_NOT_LOGIN", "FAIL_SYS_SESSION_NOT_EXIST"}
RISK_CODES = {"FAIL_SYS_USER_VALIDATE", "FAIL_SYS_FLOWLIMIT", "FAIL_SYS_TRAFFIC_LIMIT",
              "FAIL_SYS_RGV587", "FAIL_SYS_EXCESSIVE_ACCESS"}
FAILURE_CODES = {"binding_required", "binding_changed", "bridge_unavailable", "config_changed",
                 "fetch_failed", "identity_unverified", "login", "risk", "source_conflict"}
LOG = logging.getLogger(__name__)


class ReviewFailure(RuntimeError):
    """Safe, fixed error code. Provider error messages stay out of the DB and logs."""

    def __init__(self, code: str):
        self.code = code if code in FAILURE_CODES else "fetch_failed"
        super().__init__(self.code)


class InvalidPage(ValueError):
    pass


@dataclass(frozen=True)
class ShopBinding:
    tenant_id: str
    instance_id: str


@dataclass(frozen=True)
class Identity:
    """Trusted current Qianniu tenant ID, selected instance and logged-in operator ID."""

    tenant_id: str
    instance_id: str
    operator_id: str


@dataclass(frozen=True)
class ReviewFacts:
    """Optional source-verified facts for exactly one (feed_id, rate_type).

    The observed render enum 13 is insufficient to attest per-rate classification.
    The provider may supply emotion once it has verified which source field applies
    to this specific main or append. Append days alone cannot attest occurred_at.
    """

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


def _identity(value: object) -> Identity:
    evidence = _mapping(value)
    return Identity(evidence.get("tenant_id"), evidence.get("instance_id"), evidence.get("operator_id"))


def _verify_identity(identity: Identity, binding: ShopBinding, expected: Identity | None = None) -> None:
    if (not isinstance(identity, Identity)
            or not all(_valid_key(v) for v in (identity.tenant_id, identity.instance_id, identity.operator_id))
            or (identity.tenant_id, identity.instance_id) != (binding.tenant_id, binding.instance_id)
            or (expected is not None and identity != expected)):
        raise ReviewFailure("identity_unverified")


class _BridgeTransport:
    def __init__(self, context):
        self.context = context

    def identity(self) -> Identity:
        return _identity(self.context.identity())

    def page(self, current: int) -> PageReply:
        # The PR-A context signs/sends the observed fixed-form mtop list via
        # BridgeSession. It owns the exact URL whitelist and supplies identity
        # captured around this very request, including both tenant IDs.
        if type(current) is not int or not 1 <= current <= MAX_PAGES:
            raise ValueError("无效的评价页码")
        form = {"data": _json({"jsonBody": _json({
            "pageType": "rateWait4PC", "pagination": {"current": current, "pageSize": PAGE_SIZE},
        })})}
        result = _mapping(self.context.read_review_page(form=form))
        facts = {}
        for raw in result.get("facts") or ():
            fact = _mapping(raw)
            key = (_source_id(fact.get("feed_id")), fact.get("rate_type"))
            if key[0] and isinstance(key[1], str) and key[1] in RATE_TYPES:
                facts[key] = ReviewFacts(fact.get("emotion"), fact.get("occurred_at"))
        return PageReply(result.get("payload"), _identity(result.get("before")), _identity(result.get("after")), facts)


@contextmanager
def open_live_transport(binding: ShopBinding):
    """Deployment gate and proposed PR-A provider API (importable on PYTHONPATH).

    tb.platforms.qianniu.reviews.open_verified_review_context(instance_id=...,
    env=..., switch_account=False) must expose identity() and read_review_page(
    form=...). The latter returns payload, before/after identity dicts and optional
    facts dicts in a list. Identity dicts contain tenant_id, instance_id and
    operator_id. The tenant evidence must describe the current store on the
    selected Chrome instance and span the list read. Account cookies or nick
    alone are insufficient. Use no implicit instance election or account switch.

    Only dispatch POST https://h5api.m.taobao.com/h5/mtop.rm.sellercenter.list.data.pc/1.0/
    through PR-A's exact form whitelist. PR-A must provide the signing/context,
    avoid logging raw responses, and surface login/risk without automatic retries.
    The old Alimama-only BridgeSession cannot satisfy this API.
    """
    try:
        from tb.platforms.qianniu.reviews import open_verified_review_context
        from tb.core.errors import AccountChanged, LoginExpired, PluginChanged, Redirected, RiskStopped, ShopChanged
    except ImportError:
        raise ReviewFailure("bridge_unavailable") from None

    env = dict(os.environ)
    env.pop("TB_ACCOUNT", None)
    env["TB_BROWSER"] = binding.instance_id
    try:
        with open_verified_review_context(instance_id=binding.instance_id, env=env, switch_account=False) as context:
            yield _BridgeTransport(context)
    except LoginExpired:
        raise ReviewFailure("login") from None
    except (Redirected, RiskStopped):
        raise ReviewFailure("risk") from None
    except (AccountChanged, PluginChanged, ShopChanged):
        raise ReviewFailure("identity_unverified") from None


def bind_shop(db_path: Path, *, shop: str, tenant_id: str, instance_id: str) -> None:
    """Local operator provisioning with independently verified stable store ID.

    Provision only with stable store evidence from the approved Qianniu context.
    Rebinding to another Chrome instance is allowed for the same tenant. Use a
    distinct local shop key for a different tenant, even if the operator is shared.
    """
    shop = _key(shop, "shop")
    binding = ShopBinding(_key(tenant_id, "tenant_id"), _key(instance_id, "instance_id"))
    with collection_lock(db_path), write_connection(db_path) as conn:
        ensure_miao_schema(conn)
        with immediate_transaction(conn):
            current = _read_binding(conn, shop)
            if (current is not None and current.tenant_id != binding.tenant_id) or conn.execute(
                "SELECT 1 FROM review_shop_bindings WHERE tenant_id=? AND shop<>?", (binding.tenant_id, shop),
            ).fetchone():
                raise ValueError("评价店铺已绑定其他店铺标识")
            conn.execute("""
                INSERT INTO review_shop_bindings VALUES (?, ?, ?)
                ON CONFLICT(shop) DO UPDATE SET instance_id=excluded.instance_id
            """, (shop, binding.tenant_id, binding.instance_id))


def _read_binding(conn: sqlite3.Connection, shop: str) -> ShopBinding | None:
    row = conn.execute("SELECT tenant_id, instance_id FROM review_shop_bindings WHERE shop=?", (shop,)).fetchone()
    return ShopBinding(*row) if row else None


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
    emotion = evidence.emotion if isinstance(evidence.emotion, str) and evidence.emotion in EMOTIONS else None
    raw_code = _source_id(raw_status)
    emotion_code = raw_code if raw_code and re.fullmatch(r"[0-9A-Za-z_:-]{1,40}", raw_code) else None
    return Review({
        **common, "feed_id": feed_id, "rate_type": rate_type, "parent_feed_id": parent_feed_id,
        "emotion": emotion, "emotion_code": emotion_code,
        "labels_json": "[]", "content": _text(record.get("content")),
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
    primary = _rate(common, main, "main", main_id, facts, raw_status=_mapping(row.get("emotionType")).get("status"))
    append_raw = rates.get("appendRate")
    primary.append_absent = "appendRate" in rates and append_raw is None
    append = _mapping(append_raw)
    append_id = _source_id(append.get("feedId"))
    anchor = (item_id, main_id)
    if append_id is None:
        return anchor, [primary], append_raw is None or append_raw == {}
    return anchor, [primary, _rate(common, append, "append", append_id, facts, parent_feed_id=main_id)], True


def _scan(transport: ReviewTransport, binding: ShopBinding, old_anchors: set[tuple[str, str]],
          has_baseline: bool) -> Scan:
    """Overlap can confirm continuity from any known shop-wide first-page anchor."""
    initial = transport.identity()
    _verify_identity(initial, binding)
    collected = []
    first_anchors = []
    seen = set()
    first_total = None
    coverage = "partial"
    for current in range(1, MAX_PAGES + 1):
        reply = transport.page(current)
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
    _verify_identity(transport.identity(), binding, initial)
    return Scan(coverage, first_anchors, collected, first_total is not None)


_UPSERT_REVIEW = """
    INSERT INTO watched_reviews
        (shop, feed_id, rate_type, item_id, item_title, parent_feed_id, order_id, main_order_id,
         buyer_masked, emotion, emotion_code, labels_json, content, media_json, occurred_at,
         append_days, first_seen_at, last_seen_at, negative_first_seen_at, sort_at,
         append_absent_at, append_new_at)
    VALUES
        (:shop, :feed_id, :rate_type, :item_id, :item_title, :parent_feed_id, :order_id, :main_order_id,
         :buyer_masked, :emotion, :emotion_code, :labels_json, :content, :media_json, :occurred_at,
         :append_days, :now, :now, :negative_at, COALESCE(:occurred_at, :now),
         :append_absent_at, :append_new_at)
    ON CONFLICT(shop, feed_id, rate_type) DO UPDATE SET
        item_title=COALESCE(excluded.item_title, watched_reviews.item_title),
        order_id=COALESCE(excluded.order_id, watched_reviews.order_id),
        main_order_id=COALESCE(excluded.main_order_id, watched_reviews.main_order_id),
        buyer_masked=COALESCE(excluded.buyer_masked, watched_reviews.buyer_masked),
        emotion=COALESCE(excluded.emotion, watched_reviews.emotion),
        emotion_code=COALESCE(excluded.emotion_code, watched_reviews.emotion_code),
        content=COALESCE(excluded.content, watched_reviews.content),
        media_json=excluded.media_json,
        occurred_at=COALESCE(excluded.occurred_at, watched_reviews.occurred_at),
        append_days=COALESCE(excluded.append_days, watched_reviews.append_days),
        last_seen_at=excluded.last_seen_at,
        negative_first_seen_at=COALESCE(watched_reviews.negative_first_seen_at, excluded.negative_first_seen_at),
        append_absent_at=excluded.append_absent_at,
        append_new_at=COALESCE(watched_reviews.append_new_at, excluded.append_new_at)
"""


def _review_row(conn: sqlite3.Connection, shop: str, feed_id: str, rate_type: str) -> sqlite3.Row | None:
    return conn.execute(
        "SELECT * FROM watched_reviews WHERE shop=? AND feed_id=? AND rate_type=?", (shop, feed_id, rate_type),
    ).fetchone()


def _silent_reason(state: sqlite3.Row, scan: Scan, record: dict, previous: sqlite3.Row | None,
                   append_new_at: str | None, now: str, cutoff: str, watched_since: str | None) -> str | None:
    if not state["enabled"]:
        return "monitoring_disabled"
    baseline = state["baseline_at"]
    if baseline is None:
        return "baseline" if scan.coverage == "complete" else "before_baseline"

    occurred_at = record["occurred_at"] or (previous["occurred_at"] if previous else None)
    earliest_new = max(baseline, cutoff, watched_since or "")
    if occurred_at and (occurred_at < cutoff or occurred_at > now):
        return "outside_window"

    if record["rate_type"] == "append":
        fresh = (occurred_at and earliest_new <= occurred_at <= now) or (
            append_new_at and earliest_new <= append_new_at <= now
        )
        return None if fresh else "append_age_unproven"

    if occurred_at and earliest_new <= occurred_at <= now:
        return None
    if (previous and previous["emotion"] in (None, "pending")
            and previous["first_seen_at"] >= max(cutoff, watched_since or "")
            and previous["last_seen_at"] >= baseline):
        return None
    return "historical_or_unproven"


def _persist_reviews(conn: sqlite3.Connection, state: sqlite3.Row, scan: Scan, run_id: str, at: datetime) -> None:
    """Persist safe rows and one immutable event per confirmed negative rate."""
    shop = state["shop"]
    now, cutoff = _stamp(at), _stamp(at - FRESH_WINDOW)
    watched = {
        row["item_id"]: _source_time(row["added_at"]) for row in conn.execute(
            "SELECT item_id, added_at FROM watched_items WHERE shop=? AND enabled=1", (shop,),
        )
    }
    parents = {}
    for review in scan.reviews:
        record = review.source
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
            absent_at = parent["append_absent_at"] if parent else None
            baseline = state["baseline_at"]
            if previous:
                append_new_at = previous["append_new_at"]
            elif absent_at and baseline and max(baseline, cutoff) <= absent_at <= now:
                append_new_at = now

        negative = record["emotion"] == "negative"
        conn.execute(_UPSERT_REVIEW, {
            **record, "shop": shop, "now": now, "negative_at": now if negative else None,
            "append_absent_at": now if review.append_absent else None, "append_new_at": append_new_at,
        })
        if negative:
            reason = _silent_reason(state, scan, record, previous, append_new_at, now, cutoff, watched[record["item_id"]])
            conn.execute("""
                INSERT OR IGNORE INTO review_alert_events
                    (shop, feed_id, rate_type, detected_at, silent_reason, batch_key)
                VALUES (?, ?, ?, ?, ?, ?)
            """, (shop, feed_id, rate_type, now, reason, run_id))


def eligible_alert_events(conn: sqlite3.Connection, shop: str, batch_key: str) -> list[sqlite3.Row]:
    """PR-C: call with a Row connection, one shop and one persistent batch key.

    A batch key is the committed sync_runs.run_id. Enumerate candidates using
    SELECT DISTINCT batch_key FROM review_alert_events WHERE shop=? AND silent_reason IS NULL.
    This returns review fields joined on (shop, feed_id, rate_type), excluding order
    IDs, and only while enabled for a currently watched product. Each rate has one
    event even if re-read, reclassified or handled. Delivery dedup belongs to PR-C.

    Synthetic rows for batch "run-a": ("demo", "main-1", "main", silent_reason="baseline")
    is silent, ("demo", "append-2", "append", silent_reason=NULL) can be notified.
    """
    return conn.execute("""
        SELECT e.shop, e.feed_id, e.rate_type, e.detected_at, e.batch_key,
               r.item_id, r.item_title, r.parent_feed_id, r.emotion, r.labels_json,
               r.content, r.media_json, r.occurred_at, r.handled_at
        FROM review_alert_events e
        JOIN watched_reviews r USING(shop, feed_id, rate_type)
        JOIN review_sync_state s USING(shop)
        JOIN watched_items w ON w.shop=e.shop AND w.item_id=r.item_id
        WHERE e.shop=? AND e.batch_key=? AND e.silent_reason IS NULL
          AND s.enabled=1 AND e.detected_at>=s.enabled_at AND w.enabled=1
        ORDER BY e.feed_id, e.rate_type
    """, (shop, batch_key)).fetchall()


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

    def start(self, shop: str, *, slot: str | None = None) -> dict | None:
        """Acquire the DB-wide process lease before persisting/accepting a review run."""
        shop = _key(shop, "shop")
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

    def _accept(self, shop: str, run_id: str, slot: str | None) -> sqlite3.Row | None:
        with write_connection(self.db_path, background=True, row_factory=sqlite3.Row) as conn, immediate_transaction(conn):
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
        outage = None
        coverage = None
        generation = start_state["config_generation"]
        try:
            with use_collection_lease(lease):
                try:
                    coverage = self._collect(shop, run_id, start_state)
                except ReviewFailure as exc:
                    outage = self._failed(shop, run_id, exc.code, generation)
                except Exception:
                    self._failed(shop, run_id, "fetch_failed", generation)
                    LOG.warning("评价采集失败")
                finally:
                    recover_interrupted_runs(self.db_path, run_id=run_id)
        finally:
            lease.close()
        if outage and self.on_sync_failure:
            try:
                self.on_sync_failure(self.db_path, shop, run_id, outage)
            except Exception:
                LOG.warning("评价采集暂停通知调用失败")
        # 只有成功落库的采集才推送本批次新差评；失败时账本不动，等下一次成功采集再补
        if coverage and self.on_run_complete:
            try:
                self.on_run_complete(self.db_path, shop, run_id, coverage)
            except Exception:
                LOG.warning("评价采集完成通知调用失败")

    def _collect(self, shop: str, run_id: str, start_state: sqlite3.Row) -> str:
        with read_connection(self.db_path) as conn:
            binding = _read_binding(conn, shop)
        if binding is None or not _valid_key(binding.tenant_id) or not _valid_key(binding.instance_id):
            raise ReviewFailure("binding_required")
        anchors = {tuple(key) for key in json.loads(start_state["anchors_json"])}
        with self.transport_factory(binding) as transport:
            result = _scan(transport, binding, anchors, start_state["baseline_at"] is not None)

        at = self.clock()
        now = _stamp(at)
        with write_connection(self.db_path, background=True, row_factory=sqlite3.Row) as conn, immediate_transaction(conn):
            if _read_binding(conn, shop) != binding:
                raise ReviewFailure("binding_changed")
            state = _state(conn, shop)
            if state["config_generation"] != start_state["config_generation"]:
                raise ReviewFailure("config_changed")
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

    def scheduler_tick(self, now: datetime) -> None:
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
                if self.start(shop, slot=slot):
                    return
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


def start_review_scheduler(service: ReviewService, stop_event: threading.Event) -> None:
    if not review_scheduler_enabled():
        return

    def loop() -> None:
        while not stop_event.wait(20):
            try:
                service.scheduler_tick(datetime.now(CN))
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
    if row is None:
        return {"status": "idle", "running": False, "last_run_id": None, "last_sync_at": None,
                "coverage": None, "coverage_gap": None, "paused_reason": None, "enabled": False,
                "last_error": None}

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
            "paused_reason": row["paused_reason"], "enabled": bool(row["enabled"]), "last_error": error}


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
        return {"shop": shop, "feed_id": feed_id, "rate_type": rate_type,
                "handled": handled, "handled_at": row["handled_at"]}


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
        "feed_id", "rate_type", "parent_feed_id", "item_id", "item_title", "emotion", "content",
        "occurred_at", "append_days", "buyer_masked", "main_order_id", "order_id", "handled_at",
        "reply_content", "reply_at", "first_seen_at",
    )}
    order = row["main_order_id"] or row["order_id"]
    return {
        **result, "labels": json.loads(row["labels_json"]), "media": json.loads(row["media_json"]),
        "copy_order_no": order, "qianniu_order_url": ORDER_URL if order else None,
        "handled": row["handled_at"] is not None,
        "seller_replied": None if row["seller_replied"] is None else bool(row["seller_replied"]),
    }


def list_reviews(db_path: Path, args: Mapping[str, list[str]]) -> dict:
    """Return a current-shop page. Unknown fields and exhausted cursors are JSON null.

    Defaults are negative, unhandled, and 20 rows. media_append is independent of
    emotion and matches any append or a main rate with recognized media. The cursor is opaque
    and bound to shop/item/filter/handled, with no tie between sort keys. Counts are
    shop-wide for enabled watched products and include zeroes for tracked items.
    """
    fields = query_fields(args, {"shop", "item_id", "filter", "handled", "limit", "cursor"})
    shop = fields["shop"]
    item_id = _key(fields["item_id"], "item_id") if "item_id" in fields else None
    view_filter, handled = fields.get("filter", "negative"), fields.get("handled", "unhandled")
    if view_filter not in ("negative", "all", "media_append") or handled not in ("unhandled", "all"):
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
    if view_filter == "negative":
        conditions.append("r.emotion='negative'")
    elif view_filter == "media_append":
        conditions.append("(r.rate_type='append' OR json_array_length(r.media_json)>0)")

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
        by_item = dict(conn.execute("""
            SELECT w.item_id, COUNT(r.feed_id)
            FROM watched_items w LEFT JOIN watched_reviews r
              ON r.shop=w.shop AND r.item_id=w.item_id AND r.emotion='negative' AND r.handled_at IS NULL
            WHERE w.shop=? AND w.enabled=1 GROUP BY w.item_id
            ORDER BY w.item_id
        """, (shop,)).fetchall())
        sync = _sync_view(conn, shop)

    next_cursor = None
    if len(rows) > page_size:
        last = rows[page_size - 1]
        next_cursor = _encode_cursor(scope, last["sort_at"], last["feed_id"], last["rate_type"])
    total = sum(by_item.values())
    counts = {"global_unhandled_negative": total, "unhandled_negative_by_item": by_item,
              "unhandled_negative": total, "by_item": by_item}  # Frozen frontend aliases.
    return {"shop": shop, "items": [_api_item(row) for row in rows[:page_size]], "next_cursor": next_cursor,
            "sync": sync, "counts": counts}
