"""Per-shop order-number exclusion lists for review management.

The exclusion list belongs to one shop and contains exact order-number strings
(1..32 ASCII digits, leading zeroes preserved).  A review is excluded when its
``main_order_id`` or ``order_id`` matches an entry of its own shop; append
reviews also inherit the order information (and therefore the exclusion state)
of the associated main review in the same shop and item.

``order_status_sql(alias="r")`` returns a self-contained SQLite expression over
``watched_reviews`` (aliased as ``alias``) that evaluates to:

* ``'normal'``         - no exclusion list for the shop, or a valid order number
                         exists and is not excluded;
* ``'excluded'``       - the shop has an exclusion list and one of the effective
                         order numbers matches it;
* ``'awaiting_order'`` - the shop has a non-empty exclusion list, but neither the
                         review nor its associated main review has a valid order
                         number (e.g. Taobao fallback rows waiting for an order
                         number to be backfilled).

The expression is dynamic: once an order number is backfilled on the review (or
its parent) the status is re-evaluated on the next query, and removing an entry
from the list immediately restores normal eligibility.  Both the exclusion
table primary key ``(shop, order_id)`` and the ``watched_reviews`` primary key
``(shop, feed_id, rate_type)`` are used by the correlated lookups, so callers can
embed the expression in ``SELECT`` / ``WHERE`` without adding joins.

This module deliberately does not import ``miao.reviews`` (which imports it for
filtering) to avoid circular imports.
"""
from __future__ import annotations

from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
import re
import sqlite3
import threading
from typing import Mapping

from .config import CN
from .db import immediate_transaction, read_connection, write_connection

MAX_ORDER_IDS = 500
MAX_ORDER_ID_LENGTH = 32
MAX_SHOP_LENGTH = 160
_ORDER_ID_RE = re.compile(r"[0-9]{1,32}")
_ALIAS_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
_VALID_ACTIONS = frozenset({"add", "remove"})
_SHOP_LOCKS: dict[tuple[str, str], threading.RLock] = {}
_SHOP_LOCKS_GUARD = threading.Lock()


def _shop_lock_key(db_path: Path | str, shop: str) -> tuple[str, str]:
    try:
        path = str(Path(db_path).expanduser().resolve())
    except (TypeError, OSError):
        path = str(db_path)
    return path, shop


def _shop_lock(db_path: Path | str, shop: str) -> threading.RLock:
    key = _shop_lock_key(db_path, shop)
    with _SHOP_LOCKS_GUARD:
        lock = _SHOP_LOCKS.get(key)
        if lock is None:
            lock = threading.RLock()
            _SHOP_LOCKS[key] = lock
        return lock


@contextmanager
def shop_exclusion_lock(db_path: Path | str, shop: str):
    """Serialize same-process exclusion commits and review dispatch for one shop.

    Callers must acquire this lock before opening a write transaction for the
    shop's exclusion list, and must not wait for it while holding a SQLite write
    transaction.  The lock is re-entrant for same-thread callbacks.
    """
    with _shop_lock(db_path, shop):
        yield


def _shop(value: object) -> str:
    """Validate a shop key the same way ``reviews.query_fields`` / ``body_fields`` does."""
    if not (isinstance(value, str) and 0 < len(value) <= MAX_SHOP_LENGTH
            and value.strip() == value and value.isprintable()):
        raise ValueError("无效的 shop")
    return value


def _shop_from_args(args: object) -> str:
    if not isinstance(args, Mapping) or set(args) != {"shop"}:
        raise ValueError("无效的排除名单查询参数")
    values = args["shop"]
    if (not isinstance(values, (list, tuple)) or len(values) != 1
            or not isinstance(values[0], str) or not values[0]):
        raise ValueError("无效的排除名单查询参数")
    return _shop(values[0])


def _parse_body(body: object) -> tuple[str, str, list[str]]:
    if not isinstance(body, dict) or set(body) != {"shop", "action", "order_ids"}:
        raise ValueError("无效的排除名单请求字段")
    shop = _shop(body["shop"])
    action = body["action"]
    if not isinstance(action, str) or action not in _VALID_ACTIONS:
        raise ValueError("action 必须为 add 或 remove")
    raw_ids = body["order_ids"]
    if not isinstance(raw_ids, list) or not 1 <= len(raw_ids) <= MAX_ORDER_IDS:
        raise ValueError(f"order_ids 必须包含 1 至 {MAX_ORDER_IDS} 个订单号")
    order_ids: list[str] = []
    seen: set[str] = set()
    for raw in raw_ids:
        if type(raw) is not str:
            raise ValueError("订单号必须为字符串")
        order_id = raw.strip()
        if not _ORDER_ID_RE.fullmatch(order_id):
            raise ValueError("订单号必须为 1 至 32 位 ASCII 数字")
        if order_id not in seen:
            seen.add(order_id)
            order_ids.append(order_id)
    return shop, action, order_ids


def _list_ids(conn: sqlite3.Connection, shop: str) -> list[str]:
    return [row[0] for row in conn.execute(
        "SELECT order_id FROM review_order_exclusions WHERE shop=? ORDER BY order_id", (shop,)
    )]


def silence_ineligible_alerts(conn: sqlite3.Connection, shop: str | None = None, *,
                              append_parent: tuple[str, str] | None = None) -> int:
    """Silence active events whose review is no longer alert-eligible.

    Scope is either one shop, a single parent's existing append reviews, or all
    shops (used by schema backfill).  The eligibility/reason SQL is shared with
    ``reviews.alert_eligible_sql`` so list changes, main-review re-fetches and
    notification checks agree on the same definition.
    """
    eligible = alert_eligible_sql("r")
    reason = alert_silence_reason_sql("r")
    filters = ["e.silent_reason IS NULL"]
    params: list[object] = []
    if shop is not None:
        filters.insert(0, "e.shop=?")
        params.append(shop)
    row_scope = ""
    if append_parent is not None:
        item_id, parent_feed_id = append_parent
        row_scope = " AND r.rate_type='append' AND r.item_id=? AND r.parent_feed_id=?"
        params.extend((item_id, parent_feed_id))
    cursor = conn.execute(f"""
        UPDATE review_alert_events AS e
        SET silent_reason = (
            SELECT {reason} FROM watched_reviews r
            WHERE r.shop=e.shop AND r.feed_id=e.feed_id AND r.rate_type=e.rate_type
        )
        WHERE {' AND '.join(filters)}
          AND EXISTS (
            SELECT 1 FROM watched_reviews r
            WHERE r.shop=e.shop AND r.feed_id=e.feed_id AND r.rate_type=e.rate_type
              {row_scope}
              AND NOT {eligible}
          )
    """, params)
    return max(cursor.rowcount, 0)


def sync_alert_hold(conn: sqlite3.Connection, shop: str | None = None, *,
                    append_parent: tuple[str, str] | None = None) -> int:
    """Persist per-review alert holds for one shop / parent's appends / all shops.

    * ever excluded -> permanently held (``excluded``), even after removal;
    * awaiting order -> held (``awaiting_order``) until a real order is backfilled;
    * a missing-order row that becomes normal only because the list was cleared
      keeps its hold and cannot replay old missing-order alerts.

    The WHERE clause only writes rows whose hold actually changes, so repeated
    no-op list operations do not rewrite every review in the shop.
    """
    hold = alert_hold_sql("r")
    filters: list[str] = []
    params: list[object] = []
    if shop is not None:
        filters.append("r.shop=?")
        params.append(shop)
    if append_parent is not None:
        item_id, parent_feed_id = append_parent
        filters.append("r.rate_type='append' AND r.item_id=? AND r.parent_feed_id=?")
        params.extend((item_id, parent_feed_id))
    where = " AND ".join(filters) if filters else "1"
    cursor = conn.execute(f"""
        UPDATE watched_reviews AS r SET alert_hold = {hold}
        WHERE {where} AND r.alert_hold IS NOT ({hold})
    """, params)
    return max(cursor.rowcount, 0)


def list_exclusions(db_path: Path, args: Mapping[str, list[str]]) -> dict:
    """Return ``{shop, order_ids}`` for the requested shop (same args shape as list_reviews)."""
    shop = _shop_from_args(args)
    with read_connection(db_path) as conn:
        return {"shop": shop, "order_ids": _list_ids(conn, shop)}


def update_exclusions(db_path: Path, body: object) -> dict:
    """Apply one atomic add/remove batch and return ``{shop, order_ids, changed}``.

    Every item is stripped of surrounding whitespace and validated before any SQL
    is executed, so an invalid batch changes nothing.  Duplicate items are
    idempotent; ``changed`` counts rows actually inserted or deleted.
    """
    shop, action, order_ids = _parse_body(body)
    now = datetime.now(CN).isoformat(timespec="microseconds")
    with shop_exclusion_lock(db_path, shop), write_connection(db_path) as conn, immediate_transaction(conn):
        changed = 0
        if action == "add":
            for order_id in order_ids:
                cursor = conn.execute(
                    "INSERT OR IGNORE INTO review_order_exclusions(shop, order_id, created_at) "
                    "VALUES(?, ?, ?)",
                    (shop, order_id, now),
                )
                changed += max(cursor.rowcount, 0)
        else:
            for order_id in order_ids:
                cursor = conn.execute(
                    "DELETE FROM review_order_exclusions WHERE shop=? AND order_id=?",
                    (shop, order_id),
                )
                changed += max(cursor.rowcount, 0)
        if changed:
            sync_alert_hold(conn, shop)
            silence_ineligible_alerts(conn, shop)
        current = _list_ids(conn, shop)
    return {"shop": shop, "order_ids": current, "changed": changed}


def _valid_order_sql(expr: str) -> str:
    """SQL predicate: ``expr`` is a valid 1..32 ASCII-digit order number string."""
    return (
        f"({expr} IS NOT NULL AND length({expr}) BETWEEN 1 AND {MAX_ORDER_ID_LENGTH} "
        f"AND {expr} GLOB '[0-9]*' AND {expr} NOT GLOB '*[^0-9]*')"
    )


def is_valid_order_id(value: object) -> bool:
    """True when ``value`` is a valid order number: 1..32 ASCII digits."""
    return isinstance(value, str) and _ORDER_ID_RE.fullmatch(value) is not None


def _inner_aliases(alias: str) -> tuple[str, str, str]:
    """Pick internal subquery aliases that never shadow the caller's outer alias.

    SQLite identifiers are case-insensitive, so the comparison folds case: an
    outer alias such as ``p`` / ``P`` / ``e`` / ``E`` / ``e0`` / ``E0`` must not
    be reused inside the generated subqueries.  The three names are also
    mutually distinct, even when the outer alias itself looks internal.
    """
    used = {alias.casefold()}
    chosen: list[str] = []
    for base in ("_miao_parent", "_miao_excl", "_miao_any"):
        name = base
        suffix = 0
        while name.casefold() in used:
            suffix += 1
            name = f"{base}_{suffix}"
        used.add(name.casefold())
        chosen.append(name)
    return chosen[0], chosen[1], chosen[2]


def order_status_sql(alias: str = "r") -> str:
    """Return the embeddable SQL expression for a ``watched_reviews`` row's order status.

    The expression returns ``'normal'`` / ``'excluded'`` / ``'awaiting_order'`` and
    only references ``alias`` plus the ``watched_reviews`` / ``review_order_exclusions``
    tables, so it works in both ``SELECT ... AS order_status`` and ``WHERE`` clauses.
    """
    if not isinstance(alias, str) or not _ALIAS_RE.fullmatch(alias):
        raise ValueError("无效的 SQL 别名")
    a = alias
    parent, excl, any_excl = _inner_aliases(a)
    valid_own = f"({_valid_order_sql(f'{a}.main_order_id')} OR {_valid_order_sql(f'{a}.order_id')})"
    parent_where = (
        f"{parent}.shop={a}.shop AND {parent}.feed_id={a}.parent_feed_id "
        f"AND {parent}.rate_type='main' AND {parent}.item_id={a}.item_id"
    )
    excluded = (
        f"EXISTS (SELECT 1 FROM review_order_exclusions {excl} WHERE {excl}.shop={a}.shop "
        f"AND {excl}.order_id={a}.main_order_id) "
        f"OR EXISTS (SELECT 1 FROM review_order_exclusions {excl} WHERE {excl}.shop={a}.shop "
        f"AND {excl}.order_id={a}.order_id) "
        f"OR ({a}.rate_type='append' AND ("
        f"EXISTS (SELECT 1 FROM watched_reviews {parent} JOIN review_order_exclusions {excl} "
        f"ON {excl}.shop={parent}.shop AND {excl}.order_id={parent}.main_order_id "
        f"WHERE {parent_where}) "
        f"OR EXISTS (SELECT 1 FROM watched_reviews {parent} JOIN review_order_exclusions {excl} "
        f"ON {excl}.shop={parent}.shop AND {excl}.order_id={parent}.order_id WHERE {parent_where})"
        f"))"
    )
    valid_parent = (
        f"({a}.rate_type='append' AND EXISTS (SELECT 1 FROM watched_reviews {parent} "
        f"WHERE {parent_where} AND ({_valid_order_sql(f'{parent}.main_order_id')} "
        f"OR {_valid_order_sql(f'{parent}.order_id')})))"
    )
    return (
        "CASE "
        f"WHEN NOT EXISTS (SELECT 1 FROM review_order_exclusions {any_excl} "
        f"WHERE {any_excl}.shop={a}.shop) THEN 'normal' "
        f"WHEN ({excluded}) THEN 'excluded' "
        f"WHEN NOT ({valid_own} OR {valid_parent}) THEN 'awaiting_order' "
        "ELSE 'normal' END"
    )


def has_valid_order_sql(alias: str = "r") -> str:
    """Return a predicate: this row has a valid own or inherited parent order number."""
    if not isinstance(alias, str) or not _ALIAS_RE.fullmatch(alias):
        raise ValueError("无效的 SQL 别名")
    a = alias
    parent, _, _ = _inner_aliases(a)
    valid_own = f"({_valid_order_sql(f'{a}.main_order_id')} OR {_valid_order_sql(f'{a}.order_id')})"
    parent_where = (
        f"{parent}.shop={a}.shop AND {parent}.feed_id={a}.parent_feed_id "
        f"AND {parent}.rate_type='main' AND {parent}.item_id={a}.item_id"
    )
    valid_parent = (
        f"({a}.rate_type='append' AND EXISTS (SELECT 1 FROM watched_reviews {parent} "
        f"WHERE {parent_where} AND ({_valid_order_sql(f'{parent}.main_order_id')} "
        f"OR {_valid_order_sql(f'{parent}.order_id')})))"
    )
    return f"({valid_own} OR {valid_parent})"


def alert_eligible_sql(alias: str = "r") -> str:
    """Return a predicate: this row may alert (normal and not historically held)."""
    if not isinstance(alias, str) or not _ALIAS_RE.fullmatch(alias):
        raise ValueError("无效的 SQL 别名")
    a = alias
    status = order_status_sql(a)
    valid = has_valid_order_sql(a)
    return (
        f"(({status})='normal' AND ({a}.alert_hold IS NULL "
        f"OR ({a}.alert_hold='awaiting_order' AND {valid})))"
    )


def alert_silence_reason_sql(alias: str = "r") -> str:
    """Return the stable silent_reason for an ineligible row."""
    if not isinstance(alias, str) or not _ALIAS_RE.fullmatch(alias):
        raise ValueError("无效的 SQL 别名")
    a = alias
    status = order_status_sql(a)
    return (
        f"CASE WHEN {a}.alert_hold='excluded' THEN 'excluded' "
        f"WHEN ({status})<>'normal' THEN ({status}) "
        f"WHEN {a}.alert_hold IS NOT NULL THEN {a}.alert_hold "
        f"ELSE 'excluded' END"
    )


def alert_hold_sql(alias: str = "r") -> str:
    """Return the CASE expression that transitions a row's persistent alert_hold."""
    if not isinstance(alias, str) or not _ALIAS_RE.fullmatch(alias):
        raise ValueError("无效的 SQL 别名")
    a = alias
    status = order_status_sql(a)
    valid = has_valid_order_sql(a)
    return (
        f"CASE WHEN ({status})='excluded' THEN 'excluded' "
        f"WHEN ({status})='awaiting_order' THEN COALESCE({a}.alert_hold, 'awaiting_order') "
        f"WHEN {a}.alert_hold='awaiting_order' AND {valid} THEN NULL "
        f"ELSE {a}.alert_hold END"
    )
