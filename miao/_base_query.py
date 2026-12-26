#!/usr/bin/env python3
"""Read-only semantic & full-data query layer for the local shop SQLite database.

Designed to be shared by both the local dashboard server and future Agent/MCP tools.
Uses only Python's standard library.
"""
from __future__ import annotations

from bisect import bisect_right
from collections import Counter
from datetime import date, datetime, timedelta
import json
from pathlib import Path
import re
import sqlite3
from typing import Any

from .db import open_read_connection
from .config import CN
from .report_metrics import round_roi

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_DB = ROOT / "data" / "shop_data.sqlite3"
ALIMAMA_FIELDS_PATH = ROOT / "tb" / "platforms" / "alimama" / "fields.json"
DAILY_CAMPAIGN_SCOPE = "15d"
OFFICIAL_MAPPING_SCOPE_PREFIX = "report:campaign_promotion:"
_OFFICIAL_MAPPING_ATTR_MARKER = '%"report_campaign_promotion"%'
_ISO_DATE_RE = re.compile(r"\d{4}-\d{2}-\d{2}")


def _official_mapping_range(scope: Any) -> tuple[str, str] | None:
    """Return (start, end) for official campaign×promotion backfill scopes."""
    text = str(scope or "")
    if not text.startswith(OFFICIAL_MAPPING_SCOPE_PREFIX):
        return None
    dates: list[str] = []
    for token in _ISO_DATE_RE.findall(text[len(OFFICIAL_MAPPING_SCOPE_PREFIX):]):
        try:
            date.fromisoformat(token)
        except ValueError:
            continue
        dates.append(token)
    if not dates:
        return None
    if len(dates) == 1:
        return dates[0], dates[0]
    start, end = dates[0], dates[1]
    return (start, end) if start <= end else None


def _official_attrs_day(attrs: dict) -> tuple[str, str] | None:
    """Official per-day rows carry their own report_date inside attrs."""
    day = attrs.get("report_date")
    if not isinstance(day, str) or not _ISO_DATE_RE.fullmatch(day):
        return None
    try:
        date.fromisoformat(day)
    except ValueError:
        return None
    return day, day


def _official_snapshot_validity(
    report_date: str,
    scope: str,
    parsed: tuple[str, str],
    scope_dates: dict[str, set[str]],
    *,
    per_day: bool = False,
) -> tuple[str, str] | None:
    """Return the dates an official mapping snapshot may be applied to.

    Official backfills historically stored one batch for a whole range at the
    range start. If a collector stores one batch per day while reusing the
    range scope, each batch only proves its own report_date, never the range.
    """
    start, end = parsed
    report_date = str(report_date)
    if per_day:
        return (report_date, report_date) if start <= report_date <= end else None
    if start == end:
        return (start, end) if report_date == start else None
    dates = scope_dates.get(str(scope)) or set()
    if len(dates) > 1:
        return (report_date, report_date) if start <= report_date <= end else None
    # A single legacy batch for a cross-day scope covers the whole range; it is
    # never an exact single-day snapshot (exact-day batches win over it).
    return (start, end) if start <= report_date <= end else None


def _campaign_channel(attrs: dict, title: str = "") -> str:
    for field in ("bizCode", "originalBizCode", "biz"):
        channel = {
            "onebpSearch": "ztc", "keyword": "ztc",
            "onebpDisplay": "crowd", "crowd": "crowd",
            "onebpSite": "site", "wholesite": "site",
        }.get(attrs.get(field))
        if channel:
            return channel
    scene = str(attrs.get("originalSceneName") or attrs.get("scene1Name") or attrs.get("scene") or "")
    if "关键词" in scene:
        return "ztc"
    if "人群" in scene:
        return "crowd"
    if "全站" in scene or "全站" in title:
        return "site"
    return ""


def _campaign_key(row: sqlite3.Row) -> tuple[str, str]:
    attrs = json.loads(row["attrs"])
    return _campaign_channel(attrs, row["title"] or ""), str(attrs.get("campaign_id") or row["entity_id"])


def _latest_campaign_status(conn: sqlite3.Connection, shop: str) -> dict:
    rows = conn.execute(
        """
        SELECT e.entity_id, e.title, e.attrs, e.scope,
               json_extract(e.attrs, '$.originalSceneName') AS scene,
               json_extract(e.attrs, '$.displayStatus') AS display_status,
               json_extract(e.attrs, '$.dayBudget') AS day_budget,
               e.observed_at AS status_observed_at
        FROM warehouse_entities e
        WHERE e.shop = ? AND e.dataset = 'alimama.campaign_status'
          AND e.scope IN (
            SELECT MAX(scope) FROM warehouse_batch
            WHERE shop = ? AND dataset = 'alimama.campaign_status' AND status IN ('matched_count', 'empty')
            GROUP BY substr(scope, 1, instr(scope, '/') - 1)
          )
        """,
        (shop, shop),
    )
    statuses = {}
    for row in rows:
        channel, cid = _campaign_key(row)
        if not channel:
            channel = _campaign_channel({"biz": row["scope"].partition("/")[0]})
        statuses[(channel, cid)] = dict(row)
    return statuses


def _latest_campaign_live(conn: sqlite3.Connection, shop: str) -> dict:
    rows = conn.execute(
        """
        SELECT l.*, r.entity_id, r.attrs
        FROM latest_ad_campaign_live l
        JOIN warehouse_row r ON r.shop=l.shop AND r.dataset='alimama.live_campaigns'
          AND r.report_date=l.report_date AND r.entity_id=l.campaign_id
          AND r.scope=(
              SELECT MAX(scope) FROM warehouse_batch
              WHERE shop=l.shop AND dataset='alimama.live_campaigns' AND status='matched_count'
          )
        WHERE l.shop=?
        ORDER BY COALESCE(l.spend, 0) DESC, l.title
        """,
        (shop,),
    )
    return {_campaign_key(row): dict(row) for row in rows}


def _promo_item_map(
    conn: sqlite3.Connection,
    shop: str,
    day: str,
    at: str | None = None,
    *,
    allow_future_fallback: bool = False,
) -> dict:
    """Resolve each campaign's effective item mapping for (day, at).

    1. Exact-day official Alimama campaign×promotion backfill snapshots win.
       Official snapshots are date-scoped and never carry across days.
    2. Remaining campaigns prefer their most recent live `alimama.promo_units`
       snapshot on or before (day, at), so paused/offline campaigns keep their last
       known item_id mapping without overriding campaigns updated in newer snapshots.
    3. Legacy cross-day official range snapshots fill campaigns still missing after
       live snapshots; they are never treated as exact single-day mappings.
    4. When `allow_future_fallback=True` (used for historical settled daily reports),
       live campaigns that have no snapshot on or before (day, at) fall back to their
       earliest recorded live snapshot after (day, at).
    """
    day = str(day)
    mapping: dict[tuple[str, str], Counter] = {}
    resolved_snapshot: dict[tuple[str, str], tuple[str, str]] = {}

    official_rows = conn.execute(
        """
        SELECT b.report_date, b.scope, julianday(b.observed_at) AS obs_jd, r.attrs
        FROM warehouse_batch b
        JOIN warehouse_row r
          ON r.shop = b.shop AND r.dataset = b.dataset
         AND r.report_date = b.report_date AND r.scope = b.scope
        WHERE b.shop = ? AND b.dataset = 'alimama.promo_units'
          AND b.status IN ('matched_count', 'returned', 'empty')
          AND (b.scope LIKE ? OR r.attrs LIKE ?)
        """,
        (shop, f"{OFFICIAL_MAPPING_SCOPE_PREFIX}%", _OFFICIAL_MAPPING_ATTR_MARKER),
    ).fetchall()
    if official_rows:
        scope_dates: dict[str, set[str]] = {}
        for report_date, scope, _, _ in official_rows:
            scope_dates.setdefault(str(scope), set()).add(str(report_date))
        snapshots: dict[tuple[str, str], dict[str, Any]] = {}
        for report_date, scope, obs_jd, raw_attrs in official_rows:
            report_date = str(report_date)
            scope = str(scope)
            attrs = json.loads(raw_attrs)
            if not isinstance(attrs, dict):
                continue
            parsed = _official_mapping_range(scope)
            if parsed is None and attrs.get("source") == "report_campaign_promotion":
                parsed = _official_attrs_day(attrs)
            if parsed is None or not (attrs.get("item_id") and attrs.get("campaign_id")):
                continue
            snap = snapshots.get((report_date, scope))
            if snap is None:
                snap = {
                    "report_date": report_date, "scope": scope, "obs_jd": obs_jd,
                    "parsed": parsed, "items": {}, "per_day": bool(attrs.get("report_date")),
                }
                snapshots[(report_date, scope)] = snap
            elif attrs.get("report_date"):
                snap["per_day"] = True
            key = (_campaign_channel(attrs), str(attrs["campaign_id"]))
            snap["items"].setdefault(key, Counter())[str(attrs["item_id"])] += 1
        exact_snaps = []
        range_snaps = []
        for snap in snapshots.values():
            valid = _official_snapshot_validity(
                snap["report_date"], snap["scope"], snap["parsed"], scope_dates,
                per_day=bool(snap.get("per_day")),
            )
            if valid is None or not (valid[0] <= day <= valid[1]):
                continue
            rank = (snap["report_date"], _obs_sort_key(snap["obs_jd"]), snap["scope"])
            (exact_snaps if valid[0] == valid[1] == day else range_snaps).append((rank, snap))
        exact_snaps.sort(key=lambda item: item[0], reverse=True)
        range_snaps.sort(key=lambda item: item[0], reverse=True)
        for _, snap in exact_snaps:
            for key, counter in snap["items"].items():
                if key not in mapping:
                    mapping[key] = Counter(counter)
    exact_keys = set(mapping)

    official_filter = "b.scope NOT LIKE ? AND r.attrs NOT LIKE ?"
    official_params = (f"{OFFICIAL_MAPPING_SCOPE_PREFIX}%", _OFFICIAL_MAPPING_ATTR_MARKER)
    rows = conn.execute(
        f"""
        SELECT b.report_date, b.scope, r.attrs
        FROM warehouse_batch b
        JOIN warehouse_row r
          ON r.shop = b.shop AND r.dataset = b.dataset
         AND r.report_date = b.report_date AND r.scope = b.scope
        WHERE b.shop = ? AND b.dataset = 'alimama.promo_units'
          AND b.status IN ('matched_count', 'returned', 'empty')
          AND b.report_date <= ? AND (? IS NULL OR julianday(b.observed_at) <= julianday(?))
          AND {official_filter}
        ORDER BY b.report_date DESC, julianday(b.observed_at) DESC, b.scope DESC
        """,
        (shop, day, at, at, *official_params),
    )
    for report_date, scope, raw_attrs in rows:
        attrs = json.loads(raw_attrs)
        if not isinstance(attrs, dict):
            continue
        if not (attrs.get("item_id") and attrs.get("campaign_id")):
            continue
        key = (_campaign_channel(attrs), str(attrs["campaign_id"]))
        if key in exact_keys:
            continue
        snap = (str(report_date), str(scope))
        first_snap = resolved_snapshot.get(key)
        if first_snap is None:
            resolved_snapshot[key] = snap
        elif first_snap != snap:
            continue
        mapping.setdefault(key, Counter())[str(attrs["item_id"])] += 1

    if official_rows:
        for _, snap in range_snaps:
            for key, counter in snap["items"].items():
                if key not in mapping:
                    mapping[key] = Counter(counter)
    blocked_future = set(mapping)

    if allow_future_fallback:
        future_rows = conn.execute(
            f"""
            SELECT b.report_date, b.scope, r.attrs
            FROM warehouse_batch b
            JOIN warehouse_row r
              ON r.shop = b.shop AND r.dataset = b.dataset
             AND r.report_date = b.report_date AND r.scope = b.scope
            WHERE b.shop = ? AND b.dataset = 'alimama.promo_units'
              AND b.status IN ('matched_count', 'returned', 'empty')
              AND (b.report_date > ? OR (? IS NOT NULL AND julianday(b.observed_at) > julianday(?)))
              AND {official_filter}
            ORDER BY b.report_date ASC, julianday(b.observed_at) ASC, b.scope ASC
            """,
            (shop, day, at, at, *official_params),
        )
        for report_date, scope, raw_attrs in future_rows:
            attrs = json.loads(raw_attrs)
            if not isinstance(attrs, dict):
                continue
            if not (attrs.get("item_id") and attrs.get("campaign_id")):
                continue
            key = (_campaign_channel(attrs), str(attrs["campaign_id"]))
            if key in blocked_future:
                continue
            snap = (str(report_date), str(scope))
            first_snap = resolved_snapshot.get(key)
            if first_snap is None:
                resolved_snapshot[key] = snap
            elif first_snap != snap:
                continue
            mapping.setdefault(key, Counter())[str(attrs["item_id"])] += 1
    return mapping


def _obs_sort_key(value: float | None) -> float:
    """Ascending sort key matching SQLite `ORDER BY julianday(observed_at) ASC`."""
    return float("-inf") if value is None else float(value)


class PromoItemMapIndex:
    """Preloaded in-memory index of `alimama.promo_units` snapshots for one shop.

    Loads every promo-unit row once in a single SQL query, parses each attrs JSON
    exactly once, and resolves `mapping_for(day, at, allow_future_fallback=...)`
    with per-campaign binary searches (no SQL and no JSON parsing per query).
    Results are identical to `_promo_item_map`.
    """

    def __init__(
        self,
        conn: sqlite3.Connection,
        shop: str,
        *,
        max_day: str | None = None,
        max_at: str | None = None,
    ):
        self.conn = conn
        self.shop = shop
        self.max_day = max_day
        self.max_at = max_at
        self._target_jd_cache: dict[str, float | None] = {}
        self._cache: dict[tuple[str, str | None, bool], dict[tuple[str, str], Counter]] = {}
        self._latest_cache: dict[tuple[str, str], Counter] | None = None
        snapshot_obs: dict[tuple[str, str], float | None] = {}
        grouped: dict[tuple[str, str], dict[tuple[str, str], Counter]] = {}
        official_grouped: dict[tuple[str, str], dict[str, Any]] = {}
        official_scope_dates: dict[str, set[str]] = {}
        sql = """
            SELECT b.report_date, b.scope, julianday(b.observed_at) AS obs_jd, r.attrs
            FROM warehouse_batch b
            JOIN warehouse_row r
              ON r.shop = b.shop AND r.dataset = b.dataset
             AND r.report_date = b.report_date AND r.scope = b.scope
            WHERE b.shop = ? AND b.dataset = 'alimama.promo_units'
              AND b.status IN ('matched_count', 'returned', 'empty')
        """
        params: list[Any] = [shop]
        if max_day is not None:
            sql += " AND b.report_date <= ?"
            params.append(str(max_day))
        if max_at is not None:
            sql += " AND julianday(b.observed_at) <= julianday(?)"
            params.append(str(max_at))
        sql += " ORDER BY b.report_date ASC, julianday(b.observed_at) ASC, b.scope ASC"
        for report_date, scope, obs_jd, raw_attrs in conn.execute(sql, params):
            attrs = json.loads(raw_attrs)
            if not isinstance(attrs, dict):
                continue
            report_date = str(report_date)
            scope = str(scope)
            parsed = _official_mapping_range(scope)
            raw_text = str(raw_attrs).lower()
            official_marker = _OFFICIAL_MAPPING_ATTR_MARKER.strip("%").lower() in raw_text
            if parsed is not None or attrs.get("source") == "report_campaign_promotion" or official_marker:
                official_scope_dates.setdefault(scope, set()).add(report_date)
                if parsed is None and attrs.get("source") == "report_campaign_promotion":
                    parsed = _official_attrs_day(attrs)
                if parsed is None or not (attrs.get("item_id") and attrs.get("campaign_id")):
                    continue
                official_snap = official_grouped.get((report_date, scope))
                if official_snap is None:
                    official_snap = {
                        "report_date": report_date, "scope": scope, "obs_jd": obs_jd,
                        "parsed": parsed, "items": {}, "per_day": bool(attrs.get("report_date")),
                    }
                    official_grouped[(report_date, scope)] = official_snap
                elif attrs.get("report_date"):
                    official_snap["per_day"] = True
                key = (_campaign_channel(attrs), str(attrs["campaign_id"]))
                official_snap["items"].setdefault(key, Counter())[str(attrs["item_id"])] += 1
                continue
            if not (attrs.get("item_id") and attrs.get("campaign_id")):
                continue
            key = (_campaign_channel(attrs), str(attrs["campaign_id"]))
            snap = (report_date, scope)
            snapshot_obs[snap] = obs_jd
            per_key = grouped.setdefault(key, {})
            counter = per_key.get(snap)
            if counter is None:
                counter = Counter()
                per_key[snap] = counter
            counter[str(attrs["item_id"])] += 1
        self._keys: dict[tuple[str, str], dict[str, Any]] = {}
        for key, snapshots in grouped.items():
            ordered = sorted(
                snapshots.items(),
                key=lambda item: (item[0][0], _obs_sort_key(snapshot_obs[item[0]]), item[0][1]),
            )
            report_dates: list[str] = []
            blocks: list[list[tuple[float | None, str, Counter]]] = []
            for (report_date, scope), counter in ordered:
                if not report_dates or report_dates[-1] != report_date:
                    report_dates.append(report_date)
                    blocks.append([])
                blocks[-1].append((snapshot_obs[(report_date, scope)], scope, counter))
            obs_keys = [
                [_obs_sort_key(entry[0]) for entry in block]
                for block in blocks
            ]
            self._keys[key] = {
                "report_dates": report_dates,
                "blocks": blocks,
                "obs_keys": obs_keys,
            }
        self._official: list[dict[str, Any]] = []
        for official_snap in official_grouped.values():
            valid = _official_snapshot_validity(
                official_snap["report_date"], official_snap["scope"],
                official_snap["parsed"], official_scope_dates,
                per_day=bool(official_snap.get("per_day")),
            )
            if valid is None:
                continue
            official_snap["start"], official_snap["end"] = valid
            self._official.append(official_snap)

    def _target_jd(self, at: str) -> float | None:
        if at not in self._target_jd_cache:
            row = self.conn.execute("SELECT julianday(?)", (at,)).fetchone()
            self._target_jd_cache[at] = row[0] if row is not None else None
        return self._target_jd_cache[at]

    @staticmethod
    def _last_at_or_before(block, obs_keys, target_jd: float):
        index = bisect_right(obs_keys, target_jd) - 1
        if index >= 0 and block[index][0] is not None:
            return block[index]
        return None

    def _past_entry(self, data, day: str, target_jd: float | None, at_is_none: bool):
        hi = bisect_right(data["report_dates"], day)
        if hi <= 0:
            return None
        blocks = data["blocks"]
        if at_is_none:
            return blocks[hi - 1][-1]
        if target_jd is None:
            return None
        obs_keys = data["obs_keys"]
        for index in range(hi - 1, -1, -1):
            entry = self._last_at_or_before(blocks[index], obs_keys[index], target_jd)
            if entry is not None:
                return entry
        return None

    def _future_entry(self, data, day: str, target_jd: float | None, at_is_none: bool):
        report_dates = data["report_dates"]
        blocks = data["blocks"]
        hi = bisect_right(report_dates, day)
        if at_is_none or target_jd is None:
            return blocks[hi][0] if hi < len(blocks) else None
        obs_keys = data["obs_keys"]
        for index in range(0, hi):
            block = blocks[index]
            position = bisect_right(obs_keys[index], target_jd)
            if position < len(block):
                return block[position]
        return blocks[hi][0] if hi < len(blocks) else None

    def mapping_for(
        self,
        day: str,
        at: str | None = None,
        *,
        allow_future_fallback: bool = False,
    ) -> dict[tuple[str, str], Counter]:
        """Resolve each campaign's effective item mapping for (day, at).

        Results are cached internally and returned as defensive copies so callers
        cannot mutate the shared cache.
        """
        day = str(day)
        cache_key = (day, at, bool(allow_future_fallback))
        mapping = self._cache.get(cache_key)
        if mapping is None:
            at_is_none = at is None
            target_jd = None if at_is_none else self._target_jd(at)
            mapping = {}
            exact_official = []
            range_official = []
            for snap in self._official:
                if not (snap["start"] <= day <= snap["end"]):
                    continue
                rank = (snap["report_date"], _obs_sort_key(snap["obs_jd"]), snap["scope"])
                if snap["start"] == snap["end"] == day:
                    exact_official.append((rank, snap))
                else:
                    range_official.append((rank, snap))
            exact_official.sort(key=lambda item: item[0], reverse=True)
            range_official.sort(key=lambda item: item[0], reverse=True)
            for _, snap in exact_official:
                for key, counter in snap["items"].items():
                    if key not in mapping:
                        mapping[key] = counter
            exact_keys = set(mapping)
            for key, data in self._keys.items():
                if key in exact_keys:
                    continue
                entry = self._past_entry(data, day, target_jd, at_is_none)
                if entry is not None:
                    mapping[key] = entry[2]
            for _, snap in range_official:
                for key, counter in snap["items"].items():
                    if key not in mapping:
                        mapping[key] = counter
            if allow_future_fallback:
                blocked = set(mapping)
                for key, data in self._keys.items():
                    if key in blocked:
                        continue
                    entry = self._future_entry(data, day, target_jd, at_is_none)
                    if entry is not None:
                        mapping[key] = entry[2]
            self._cache[cache_key] = mapping
        return {key: Counter(counter) for key, counter in mapping.items()}

    def latest_mapping(self) -> dict[tuple[str, str], Counter]:
        """Latest known mapping per campaign, ignoring date-range validity.

        Only for display/association (for example the campaigns list unit count).
        Daily/hourly attribution must use `mapping_for(day, at)` so an official
        backfill never leaks onto dates it did not report.
        """
        if self._latest_cache is None:
            mapping: dict[tuple[str, str], Counter] = {}
            official_ranks: dict[tuple[str, str], tuple[str, float, str]] = {}
            for snap in self._official:
                rank = (snap["report_date"], _obs_sort_key(snap["obs_jd"]), snap["scope"])
                for key, counter in snap["items"].items():
                    current = official_ranks.get(key)
                    if current is None or rank > current:
                        official_ranks[key] = rank
                        mapping[key] = counter
            for key, data in self._keys.items():
                report_dates = data["report_dates"]
                hi = bisect_right(report_dates, "9999-12-31")
                if hi <= 0:
                    continue
                entry = data["blocks"][hi - 1][-1]
                live_rank = (
                    report_dates[hi - 1], _obs_sort_key(entry[0]), entry[1],
                )
                current = official_ranks.get(key)
                if current is None or live_rank > current:
                    mapping[key] = entry[2]
            self._latest_cache = mapping
        return {key: Counter(counter) for key, counter in self._latest_cache.items()}


def _sqlite_max_timestamp(conn: sqlite3.Connection, values) -> str | None:
    """Return the value with the greatest SQLite `julianday(value)`, if any."""
    unique = list(dict.fromkeys(str(value) for value in values if value))
    best_value: str | None = None
    best_jd = None
    for start in range(0, len(unique), 400):
        chunk = unique[start:start + 400]
        sql = "SELECT value, julianday(value) AS jd FROM (SELECT ? AS value"
        sql += " UNION ALL SELECT ?" * (len(chunk) - 1) + ")"
        for value, jd in conn.execute(sql, chunk):
            if jd is not None and (best_jd is None or jd > best_jd):
                best_jd = jd
                best_value = value
    return best_value


def _campaign_has_zero_impact(campaign: dict, mode: str, fields) -> bool:
    spend = campaign.get(f"{mode}_spend")
    if spend is None or spend != 0:
        return False
    for field in fields:
        val = campaign.get(f"{mode}_{field}")
        if val is not None and val != 0:
            return False
    return True


def _mapped_campaign_items(mapping: dict, key: tuple[str, str], ambiguous_ids: set[str]) -> set[str]:
    channel, cid = key
    if key in mapping:
        return set(mapping[key])
    if cid not in ambiguous_ids and not any((other, cid) in mapping for other in ("ztc", "crowd", "site") if other != channel):
        return set(mapping.get(("", cid), ()))
    return set()


def _promo_unit_count(mapping: dict, key: tuple[str, str], iid: str, ambiguous_ids: set[str]) -> int:
    if iid in _mapped_campaign_items(mapping, key, ambiguous_ids):
        return mapping.get(key, mapping.get(("", key[1]), {})).get(iid, 0)
    return 0


def _ambiguous_campaign_ids(keys) -> set[str]:
    channels_by_id: dict[str, set[str]] = {}
    for channel, cid in keys:
        channels_by_id.setdefault(cid, set()).add(channel)
    return {cid for cid, channels in channels_by_id.items() if len(channels) > 1}


# Common SYCM & Alimama Chinese field labels (supplementing fields.json & metric_dictionary)
BUILTIN_METRIC_LABELS: dict[str, tuple[str, str]] = {
    # SYCM shop & item
    "payAmt": ("支付金额", "amt"),
    "netPaymentAmount": ("净支付金额", "amt"),
    "payByrCnt": ("支付买家数", "int"),
    "payOldByrCnt": ("支付老买家数", "int"),
    "newPayByrCnt": ("支付新买家数", "int"),
    "payItmCnt": ("支付件数", "int"),
    "payOrdCnt": ("支付子订单数", "int"),
    "payPct": ("客单价", "amt"),
    "payRate": ("支付转化率", "pct"),
    "uv": ("访客数", "int"),
    "pv": ("浏览量", "int"),
    "itmUv": ("商品访客数", "int"),
    "itmPv": ("商品浏览量", "int"),
    "miniDetailUv": ("微详情访客数", "int"),
    "uvAvgValue": ("UV 价值", "amt"),
    "cartCnt": ("加购件数", "int"),
    "cartItemCnt": ("加购件数", "int"),
    "cartByrCnt": ("加购人数", "int"),
    "itemCartCnt": ("商品加购件数", "int"),
    "itemCartByrCnt": ("商品加购人数", "int"),
    "cltItmCnt": ("收藏件数", "int"),
    "itemCltByrCnt": ("商品收藏人数", "int"),
    "visitCartRate": ("访问加购率", "pct"),
    "visitCltRate": ("访问收藏率", "pct"),
    "crtAmt": ("下单金额", "amt"),
    "crtByrCnt": ("下单买家数", "int"),
    "crtItmQty": ("下单件数", "int"),
    "crtRate": ("下单转化率", "pct"),
    "sucRefundAmt": ("成功退款金额", "amt"),
    "rfdSucAmt": ("成功退款金额", "amt"),
    "rfdSucGoodsAmt": ("商品成功退款额", "amt"),
    "sucRefundRate": ("退款率", "pct"),
    "ordRfdRate": ("订单退款率", "pct"),
    "payAmtRfdRate": ("支付金额退款率", "pct"),
    "stayTime": ("平均停留时长(s)", "num"),
    "stayTimeAvg": ("平均停留时长(s)", "num"),
    "itmStayTime": ("商品停留时长(s)", "num"),
    "itmBounceRate": ("商品跳出率", "pct"),
    "seGuideUv": ("搜索引导访客", "int"),
    "seGuidePayByrCnt": ("搜索引导买家", "int"),
    "seGuidePayRate": ("搜索引导转化率", "pct"),
    "taoSeUv": ("淘内搜索访客", "int"),
    "taoRecUv": ("淘内推荐访客", "int"),
    "p4pExpendAmt": ("直通车花费", "amt"),
    "zzExpendAmt": ("引力魔方花费", "amt"),
    "tkExpendAmt": ("淘宝客花费", "amt"),
    "admCostFamtQzt": ("全站推广花费", "amt"),
    "feedCharge": ("信息流花费", "amt"),
    "livePayAmt": ("直播支付金额", "amt"),
    "olderPayAmt": ("老客支付金额", "amt"),
    "rePurchasePayAmount": ("复购支付金额", "amt"),
    "visitedItemCnt": ("被访问商品数", "int"),
    "paidItemCnt": ("有支付商品数", "int"),
    "payAmtRatio": ("支付金额占比", "pct"),
    "mtdPayAmt": ("月累计支付额", "amt"),
    "mtdPayItmCnt": ("月累计支付件数", "int"),
    "ytdPayAmt": ("年累计支付额", "amt"),
    # SYCM refund / sales summaries
    "itemCaseCrtCnt": ("退款申请笔数", "int"),
    "itemCaseEndSucAmt": ("成功退款金额", "amt"),
    "itemCaseEndSucCnt": ("成功退款笔数", "int"),
    "itemCaseEndSucRate": ("退款成功率", "pct"),
    "itemOrdPayCnt1d": ("当日支付订单数", "int"),
    "itemPayAmt1d": ("当日支付金额", "amt"),
    "itemSlrResCnt": ("商家响应笔数", "int"),
    "shopPayAmt1d": ("店铺支付金额", "amt"),
    "shopPayItmCnt1d": ("店铺支付件数", "int"),
    "shopPayUsrCnt1d": ("店铺支付人数", "int"),
    "servPayAmt1d": ("客服询单支付额", "amt"),
    "servPayItmCnt1d": ("客服询单支付件数", "int"),
    "servPayUsrCnt1d": ("客服询单支付人数", "int"),
    "silentPayAmt1d": ("静默支付金额", "amt"),
    "silentPayItmCnt1d": ("静默支付件数", "int"),
    "silentPayUsrCnt1d": ("静默支付人数", "int"),
    # Alimama charge summary & extra
    "totalCharge": ("账户总花费", "amt"),
    "searchCharge": ("搜索推广花费", "amt"),
    "displayCharge": ("展示推广花费", "amt"),
    "siteSceneCharge": ("全站推广花费", "amt"),
    "onebpSiteCharge": ("全站(OneBP)花费", "amt"),
    "contentSceneCharge": ("内容推广花费", "amt"),
    "crowdSceneCharge": ("人群推广花费", "amt"),
    "itemSceneCharge": ("商品推广花费", "amt"),
    "shopSceneCharge": ("店铺推广花费", "amt"),
    "activitySceneCharge": ("活动推广花费", "amt"),
    "agencySceneCharge": ("代理推广花费", "amt"),
    "inshopUv": ("进店访客数", "int"),
    "inshopPotentialUv": ("引导潜客数", "int"),
    "newAlipayInshopUv": ("成交新客数", "int"),
    "itemColInshopNum": ("宝贝收藏数", "int"),
    "shopColDirNum": ("店铺收藏数", "int"),
    "cartDirNum": ("直接加购数", "int"),
    "cartIndirNum": ("间接加购数", "int"),
    "alipayDirAmt": ("直接成交金额", "amt"),
    "alipayIndirAmt": ("间接成交金额", "amt"),
    "alipayIndirNum": ("间接成交笔数", "int"),
}


def connect_ro(db_path: Path | str = DEFAULT_DB) -> sqlite3.Connection:
    """Open SQLite database in read-only mode."""
    path = Path(db_path).expanduser().resolve()
    if not path.is_file():
        raise FileNotFoundError(f"数据库不存在：{path}")
    return open_read_connection(path, row_factory=sqlite3.Row)


def load_metric_catalog(conn: sqlite3.Connection) -> dict[str, dict[str, str]]:
    """Merge builtin labels, alimama fields.json, and DB metric_dictionary."""
    catalog: dict[str, dict[str, str]] = {
        k: {"label": v[0], "fmt": v[1], "unit": ""} for k, v in BUILTIN_METRIC_LABELS.items()
    }
    if ALIMAMA_FIELDS_PATH.is_file():
        try:
            raw = json.loads(ALIMAMA_FIELDS_PATH.read_text(encoding="utf-8"))
            for k, info in raw.items():
                if k.startswith("_") or not isinstance(info, dict):
                    continue
                if info.get("cn"):
                    catalog[k] = {
                        "label": str(info["cn"]),
                        "fmt": str(info.get("fmt") or "num"),
                        "unit": "",
                    }
        except (OSError, ValueError):
            pass
    try:
        for r in conn.execute("SELECT metric_code, name, unit FROM metric_dictionary"):
            unit = r["unit"] or ""
            fmt = "amt" if "元" in unit else ("pct" if "比例" in unit or "%" in unit else "int")
            catalog[r["metric_code"]] = {"label": r["name"], "fmt": fmt, "unit": unit}
    except sqlite3.OperationalError:
        pass
    return catalog


def _safe_div(num: float | None, den: float | None) -> float | None:
    if num is None or den is None or den == 0:
        return None
    return num / den


def _round(val: float | None, digits: int = 2) -> float | None:
    return None if val is None else round(val, digits)


def _default_shop(conn: sqlite3.Connection, shop: str | None) -> str:
    if shop:
        return shop
    row = conn.execute("SELECT shop FROM warehouse_batch LIMIT 1").fetchone()
    if row and row["shop"]:
        return row["shop"]
    row = conn.execute("SELECT shop_name FROM live_item_batch LIMIT 1").fetchone()
    if row and row["shop_name"]:
        return row["shop_name"]
    try:
        row = conn.execute("SELECT shop FROM watched_items WHERE enabled = 1 LIMIT 1").fetchone()
        if row and row["shop"]:
            return row["shop"]
    except sqlite3.OperationalError:
        pass
    return "默认店铺"


def _date_bounds(conn: sqlite3.Connection, shop: str) -> tuple[str | None, str | None]:
    row = conn.execute(
        """
        SELECT MIN(report_date) AS min_d, MAX(report_date) AS max_d
        FROM warehouse_batch
        WHERE shop = ? AND dataset IN ('sycm.daily_shop', 'alimama.daily_charge') AND row_count > 0
        """,
        (shop,),
    ).fetchone()
    if row and row["min_d"] and row["max_d"]:
        return row["min_d"], row["max_d"]
    row = conn.execute(
        "SELECT MIN(report_date) AS min_d, MAX(report_date) AS max_d FROM warehouse_batch WHERE shop = ? AND row_count > 0",
        (shop,),
    ).fetchone()
    return (row["min_d"], row["max_d"]) if row else (None, None)


def get_meta(conn: sqlite3.Connection, shop: str | None = None) -> dict[str, Any]:
    shops = [r["shop"] for r in conn.execute("SELECT DISTINCT shop FROM warehouse_batch ORDER BY shop")]
    for r in conn.execute("SELECT DISTINCT shop_name FROM live_item_batch ORDER BY shop_name"):
        if r["shop_name"] not in shops:
            shops.append(r["shop_name"])
    try:
        for r in conn.execute("SELECT DISTINCT shop FROM watched_items WHERE enabled = 1 ORDER BY shop"):
            if r["shop"] and r["shop"] not in shops:
                shops.append(r["shop"])
    except sqlite3.OperationalError:
        pass
    active_shop = _default_shop(conn, shop)
    min_d, max_d = _date_bounds(conn, active_shop)

    datasets = []
    for r in conn.execute("SELECT * FROM warehouse_coverage ORDER BY dataset"):
        datasets.append(dict(r))

    latest_observed = conn.execute(
        "SELECT MAX(observed_at) AS ts FROM warehouse_batch WHERE shop = ?", (active_shop,)
    ).fetchone()["ts"]
    latest_live = conn.execute(
        "SELECT MAX(snapshot_at) AS ts FROM live_item_batch WHERE shop_name = ?", (active_shop,)
    ).fetchone()["ts"]

    return {
        "shops": shops,
        "active_shop": active_shop,
        "history_range": {"min_date": min_d, "max_date": max_d},
        "latest_observed_at": max([x for x in (latest_observed, latest_live) if x], default=None),
        "datasets": datasets,
        "metric_catalog": load_metric_catalog(conn),
    }


def _period_summary(
    conn: sqlite3.Connection, shop: str, start_date: str, end_date: str
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    rows = conn.execute(
        """
        WITH shop_d AS (
          SELECT report_date,
                 MAX(CASE WHEN metric = 'payAmt' THEN value END) AS revenue,
                 MAX(CASE WHEN metric = 'netPaymentAmount' THEN value END) AS net_revenue,
                 MAX(CASE WHEN metric = 'uv' THEN value END) AS uv,
                 MAX(CASE WHEN metric = 'pv' THEN value END) AS pv,
                 MAX(CASE WHEN metric = 'payByrCnt' THEN value END) AS buyers,
                 MAX(CASE WHEN metric = 'payOrdCnt' THEN value END) AS orders,
                 MAX(CASE WHEN metric = 'payItmCnt' THEN value END) AS units,
                 MAX(CASE WHEN metric = 'payRate' THEN value END) AS pay_rate,
                 MAX(CASE WHEN metric = 'payPct' THEN value END) AS pay_pct,
                 MAX(CASE WHEN metric = 'sucRefundAmt' THEN value END) AS refund_amt,
                 MAX(CASE WHEN metric = 'rfdSucAmt' THEN value END) AS rfd_suc_amt,
                 MAX(CASE WHEN metric = 'sucRefundRate' THEN value END) AS refund_rate
          FROM warehouse_values
          WHERE shop = ? AND dataset = 'sycm.daily_shop' AND report_date BETWEEN ? AND ?
          GROUP BY report_date
        ), ad_d AS (
          SELECT report_date,
                 MAX(CASE WHEN metric = 'totalCharge' THEN value END) AS ad_spend,
                 MAX(CASE WHEN metric = 'searchCharge' THEN value END) AS search_spend,
                 MAX(CASE WHEN metric = 'displayCharge' THEN value END) AS display_spend,
                 MAX(CASE WHEN metric = 'siteSceneCharge' THEN value END) AS site_spend,
                 MAX(CASE WHEN metric = 'contentSceneCharge' THEN value END) AS content_spend
          FROM warehouse_values
          WHERE shop = ? AND dataset = 'alimama.daily_charge' AND report_date BETWEEN ? AND ?
          GROUP BY report_date
        ), dates AS (
          SELECT report_date FROM shop_d
          UNION
          SELECT report_date FROM ad_d
        )
        SELECT d.report_date,
               s.revenue, s.net_revenue, s.uv, s.pv, s.buyers, s.orders, s.units,
               s.pay_rate, s.pay_pct,
               COALESCE(s.refund_amt, s.rfd_suc_amt) AS refund_amt,
               s.refund_rate,
               a.ad_spend, a.search_spend, a.display_spend, a.site_spend, a.content_spend
        FROM dates d
        LEFT JOIN shop_d s USING (report_date)
        LEFT JOIN ad_d a USING (report_date)
        ORDER BY d.report_date
        """,
        (shop, start_date, end_date, shop, start_date, end_date),
    ).fetchall()

    daily = []
    tot_rev = tot_spend = tot_uv = tot_buyers = tot_orders = tot_units = tot_refund = 0.0
    has_rev = has_spend = has_refund = False
    for r in rows:
        rev = r["revenue"]
        spend = r["ad_spend"]
        ref = r["refund_amt"]
        if rev is not None:
            tot_rev += rev
            has_rev = True
        if spend is not None:
            tot_spend += spend
            has_spend = True
        if ref is not None:
            tot_refund += ref
            has_refund = True
        tot_uv += r["uv"] or 0
        tot_buyers += r["buyers"] or 0
        tot_orders += r["orders"] or 0
        tot_units += r["units"] or 0
        daily.append(
            {
                "report_date": r["report_date"],
                "revenue": _round(rev, 2),
                "net_revenue": _round(r["net_revenue"], 2),
                "ad_spend": _round(spend, 2),
                "roas": _round(_safe_div(rev, spend), 2),
                "ad_ratio": _round(_safe_div(spend, rev), 4),
                "uv": r["uv"],
                "pv": r["pv"],
                "buyers": r["buyers"],
                "orders": r["orders"],
                "units": r["units"],
                "pay_rate": _round(r["pay_rate"], 4),
                "pay_pct": _round(r["pay_pct"], 2),
                "refund_amt": _round(ref, 2),
                "refund_rate": _round(r["refund_rate"], 4),
                "search_spend": _round(r["search_spend"], 2),
                "display_spend": _round(r["display_spend"], 2),
                "site_spend": _round(r["site_spend"], 2),
                "content_spend": _round(r["content_spend"], 2),
            }
        )

    summary = {
        "days": len(daily),
        "revenue": _round(tot_rev, 2) if has_rev else None,
        "ad_spend": _round(tot_spend, 2) if has_spend else None,
        "roas": _round(_safe_div(tot_rev, tot_spend), 2) if (has_rev and has_spend) else None,
        "ad_ratio": _round(_safe_div(tot_spend, tot_rev), 4) if (has_rev and has_spend) else None,
        "uv_sum": int(tot_uv) if daily else None,
        "buyers_sum": int(tot_buyers) if daily else None,
        "orders": int(tot_orders) if daily else None,
        "units": int(tot_units) if daily else None,
        "avg_order_value": _round(_safe_div(tot_rev, tot_orders), 2) if (has_rev and tot_orders) else None,
        "refund_amt": _round(tot_refund, 2) if has_refund else None,
        "refund_ratio": _round(_safe_div(tot_refund, tot_rev), 4) if (has_rev and has_refund) else None,
    }
    return daily, summary


def get_overview(
    conn: sqlite3.Connection,
    shop: str | None = None,
    start_date: str | None = None,
    end_date: str | None = None,
) -> dict[str, Any]:
    active_shop = _default_shop(conn, shop)
    min_d, max_d = _date_bounds(conn, active_shop)
    s = start_date or min_d or ""
    e = end_date or max_d or ""
    daily, summary = _period_summary(conn, active_shop, s, e) if (s and e) else ([], {})

    # Previous period comparison (same length immediately before start_date)
    prev_summary = None
    prev_period = None
    if s and e:
        d1, d2 = date.fromisoformat(s), date.fromisoformat(e)
        span = (d2 - d1).days + 1
        p_end = d1 - timedelta(days=1)
        p_start = p_end - timedelta(days=span - 1)
        prev_daily, prev_sum = _period_summary(conn, active_shop, p_start.isoformat(), p_end.isoformat())
        if prev_daily:
            prev_summary = prev_sum
            prev_period = {"start_date": p_start.isoformat(), "end_date": p_end.isoformat(), "days": len(prev_daily)}

    # Channel breakdown from alimama.daily_charge
    channel_rows = conn.execute(
        """
        SELECT metric, ROUND(SUM(value), 2) AS spend
        FROM warehouse_values
        WHERE shop = ? AND dataset = 'alimama.daily_charge'
          AND report_date BETWEEN ? AND ?
          AND metric != 'totalCharge'
        GROUP BY metric
        HAVING SUM(value) > 0
        ORDER BY spend DESC
        """,
        (active_shop, s, e),
    ).fetchall()
    catalog = load_metric_catalog(conn)
    channels = [
        {
            "metric": r["metric"],
            "label": catalog.get(r["metric"], {}).get("label", r["metric"]),
            "spend": r["spend"],
        }
        for r in channel_rows
    ]

    # Top categories (note: parent/child coexist, returned as-is with warning)
    cat_rows = conn.execute(
        """
        SELECT entity_id AS category_id, MAX(title) AS title,
               ROUND(SUM(CASE WHEN metric = 'payAmt' THEN value ELSE 0 END), 2) AS revenue,
               SUM(CASE WHEN metric = 'payItmCnt' THEN value ELSE 0 END) AS units,
               SUM(CASE WHEN metric = 'itmUv' THEN value ELSE 0 END) AS uv
        FROM warehouse_values
        WHERE shop = ? AND dataset = 'sycm.daily_categories' AND report_date BETWEEN ? AND ?
        GROUP BY entity_id
        ORDER BY revenue DESC
        LIMIT 20
        """,
        (active_shop, s, e),
    ).fetchall()

    return {
        "shop": active_shop,
        "period": {"start_date": s, "end_date": e},
        "summary": summary,
        "previous_period": prev_period,
        "previous_summary": prev_summary,
        "daily": daily,
        "channels": channels,
        "categories": [dict(r) for r in cat_rows],
        "warnings": [
            "综合 ROAS = 生意参谋全店支付额 ÷ 万相台账户总花费，为跨平台经营指标，不等同于万相台 15 天归因 ROI。",
            "多日访客数/买家数为日度加总（未跨日去重），品类排行父子类目并存不可跨层级加总。",
        ],
    }


def get_live_overview(conn: sqlite3.Connection, shop: str | None = None) -> dict[str, Any]:
    active_shop = _default_shop(conn, shop)

    # 1. Latest sycm.live_shop
    sycm_batch = conn.execute(
        """
        SELECT report_date, scope, observed_at, status, note
        FROM warehouse_batch
        WHERE shop = ? AND dataset = 'sycm.live_shop'
        ORDER BY report_date DESC, observed_at DESC LIMIT 1
        """,
        (active_shop,),
    ).fetchone()
    sycm_live: dict[str, Any] = {"available": False}
    if sycm_batch:
        metrics = {
            r["metric"]: r["value"]
            for r in conn.execute(
                """
                SELECT metric, value FROM warehouse_metric
                WHERE shop = ? AND dataset = 'sycm.live_shop' AND report_date = ? AND scope = ?
                """,
                (active_shop, sycm_batch["report_date"], sycm_batch["scope"]),
            )
        }
        sycm_live = {
            "available": True,
            "report_date": sycm_batch["report_date"],
            "observed_at": sycm_batch["observed_at"],
            "status": sycm_batch["status"],
            "metrics": metrics,
        }

    # 2. Latest alimama.live_total
    ad_total_batch = conn.execute(
        """
        SELECT report_date, scope, observed_at, status
        FROM warehouse_batch
        WHERE shop = ? AND dataset = 'alimama.live_total'
        ORDER BY report_date DESC, observed_at DESC LIMIT 1
        """,
        (active_shop,),
    ).fetchone()
    ad_live_total: dict[str, Any] = {"available": False}
    if ad_total_batch:
        metrics = {
            r["metric"]: r["value"]
            for r in conn.execute(
                """
                SELECT metric, value FROM warehouse_metric
                WHERE shop = ? AND dataset = 'alimama.live_total' AND report_date = ? AND scope = ?
                """,
                (active_shop, ad_total_batch["report_date"], ad_total_batch["scope"]),
            )
        }
        ad_live_total = {
            "available": True,
            "report_date": ad_total_batch["report_date"],
            "observed_at": ad_total_batch["observed_at"],
            "metrics": metrics,
        }

    # 3. Latest alimama.live_hours
    hours_batch = conn.execute(
        """
        SELECT report_date, scope, observed_at
        FROM warehouse_batch
        WHERE shop = ? AND dataset = 'alimama.live_hours'
        ORDER BY report_date DESC, observed_at DESC LIMIT 1
        """,
        (active_shop,),
    ).fetchone()
    ad_hours = []
    if hours_batch:
        h_rows = conn.execute(
            """
            SELECT r.entity_id AS hour, r.title,
                   MAX(CASE WHEN m.metric = 'charge' THEN m.value END) AS spend,
                   MAX(CASE WHEN m.metric = 'adPv' THEN m.value END) AS impressions,
                   MAX(CASE WHEN m.metric = 'click' THEN m.value END) AS clicks,
                   MAX(CASE WHEN m.metric = 'alipayInshopAmt' THEN m.value END) AS attributed_amount,
                   MAX(CASE WHEN m.metric = 'roi' THEN m.value END) AS roi
            FROM warehouse_row r
            LEFT JOIN warehouse_metric m USING (shop, dataset, report_date, scope, entity_id)
            WHERE r.shop = ? AND r.dataset = 'alimama.live_hours' AND r.report_date = ? AND r.scope = ?
            GROUP BY r.entity_id, r.title
            ORDER BY CAST(r.entity_id AS INTEGER), r.entity_id
            """,
            (active_shop, hours_batch["report_date"], hours_batch["scope"]),
        ).fetchall()
        ad_hours = [dict(r) for r in h_rows]

    # 4. Latest alimama.live_campaigns + latest campaign_status
    campaign_statuses = _latest_campaign_status(conn, active_shop)
    live_campaigns = []
    for key, row in _latest_campaign_live(conn, active_shop).items():
        d = {name: value for name, value in row.items() if name not in ("entity_id", "attrs", "shop")}
        d["channel"], d["campaign_id"] = key
        status = campaign_statuses.get(key, {})
        for field in ("display_status", "day_budget", "status_observed_at"):
            d[field] = status.get(field)
        d["ctr"] = _round(_safe_div(d["clicks"], d["impressions"]), 4)
        d["cpc"] = _round(_safe_div(d["spend"], d["clicks"]), 2)
        d["roi"] = round_roi(d["attributed_amount"], d["spend"])
        live_campaigns.append(d)

    # 5. Latest live_item_snapshot
    live_item_batch = conn.execute(
        """
        SELECT snapshot_at, fetched_at, report_date, declared_count, row_count
        FROM live_item_batch
        WHERE shop_name = ?
        ORDER BY snapshot_at DESC LIMIT 1
        """,
        (active_shop,),
    ).fetchone()
    live_items = []
    live_items_meta = None
    if live_item_batch:
        live_items_meta = dict(live_item_batch)
        rows = conn.execute(
            """
            SELECT s.position, s.item_id, s.title,
                   c.state AS qn_state, c.price AS qn_price, c.stock AS qn_stock,
                   s.itmUv, s.itmPv, s.payAmt, s.payByrCnt, s.payItmCnt, s.payRate,
                   s.payPct, s.itemCartCnt, s.itemCartByrCnt, s.itemCltByrCnt,
                   s.visitCartRate, s.visitCltRate, s.taoSeUv, s.taoRecUv
            FROM live_item_snapshot s
            LEFT JOIN latest_qn_catalog c ON c.shop = s.shop_name AND c.item_id = s.item_id
            WHERE s.shop_name = ? AND s.snapshot_at = ?
            ORDER BY s.position
            """,
            (active_shop, live_item_batch["snapshot_at"]),
        ).fetchall()
        live_items = [dict(r) for r in rows]

    return {
        "shop": active_shop,
        "sycm_live_shop": sycm_live,
        "alimama_live_total": ad_live_total,
        "alimama_live_hours": {
            "observed_at": hours_batch["observed_at"] if hours_batch else None,
            "report_date": hours_batch["report_date"] if hours_batch else None,
            "rows": ad_hours,
        },
        "alimama_live_campaigns": {
            "observed_at": live_campaigns[0]["observed_at"] if live_campaigns else None,
            "rows": live_campaigns,
        },
        "sycm_live_items": {
            "meta": live_items_meta,
            "rows": live_items,
        },
        "warnings": [
            "各模块为独立盘中快照，采集时点不同，禁止跨快照或跨平台直接相加。",
            "生意参谋商品实时榜仅返回有上榜数据的商品，未上榜不等于 0；榜内汇总不等于全店大盘。",
        ],
    }


def get_products(
    conn: sqlite3.Connection,
    shop: str | None = None,
    start_date: str | None = None,
    end_date: str | None = None,
) -> dict[str, Any]:
    active_shop = _default_shop(conn, shop)
    min_d, max_d = _date_bounds(conn, active_shop)
    s = start_date or min_d or ""
    e = end_date or max_d or ""

    rows = conn.execute(
        """
        WITH catalog AS (
          SELECT item_id, title, state, price, stock, sales_30d, observed_at
          FROM latest_qn_catalog WHERE shop = ?
        ), sales AS (
          SELECT entity_id AS item_id, MAX(title) AS title,
                 COUNT(DISTINCT report_date) AS active_days,
                 SUM(CASE WHEN metric = 'payAmt' THEN value ELSE 0 END) AS revenue,
                 SUM(CASE WHEN metric = 'payItmCnt' THEN value ELSE 0 END) AS units,
                 SUM(CASE WHEN metric = 'itmUv' THEN value ELSE 0 END) AS uv,
                 SUM(CASE WHEN metric = 'payByrCnt' THEN value ELSE 0 END) AS buyers,
                 SUM(CASE WHEN metric = 'itemCartCnt' THEN value ELSE 0 END) AS cart_cnt
          FROM warehouse_values
          WHERE shop = ? AND dataset = 'sycm.daily_items' AND report_date BETWEEN ? AND ?
          GROUP BY entity_id
        ), ads AS (
          SELECT CASE WHEN instr(entity_id, ':') > 0
                      THEN substr(entity_id, instr(entity_id, ':') + 1)
                      ELSE entity_id END AS item_id,
                 MAX(title) AS title,
                 SUM(CASE WHEN metric = 'charge' THEN value ELSE 0 END) AS ad_spend,
                 SUM(CASE WHEN metric = 'alipayInshopAmt' THEN value ELSE 0 END) AS ad_revenue,
                 MAX(CASE WHEN metric = 'alipayInshopAmt' AND value IS NOT NULL THEN 1 END) AS has_ad_revenue,
                 SUM(CASE WHEN metric = 'click' THEN value ELSE 0 END) AS ad_clicks,
                 SUM(CASE WHEN metric = 'adPv' THEN value ELSE 0 END) AS ad_impressions
          FROM warehouse_values
          WHERE shop = ? AND dataset = 'alimama.daily_items' AND report_date BETWEEN ? AND ?
          GROUP BY 1
        ), refunds AS (
          SELECT entity_id AS item_id,
                 SUM(CASE WHEN metric = 'itemCaseEndSucAmt' THEN value ELSE 0 END) AS refund_amt,
                 SUM(CASE WHEN metric = 'itemCaseEndSucCnt' THEN value ELSE 0 END) AS refund_cnt
          FROM warehouse_values
          WHERE shop = ? AND dataset = 'sycm.daily_refund_items' AND report_date BETWEEN ? AND ?
          GROUP BY entity_id
        ), live AS (
          SELECT item_id, snapshot_at, itmUv AS live_uv, payAmt AS live_revenue, payItmCnt AS live_units
          FROM live_item_snapshot
          WHERE shop_name = ? AND snapshot_at = (
            SELECT MAX(snapshot_at) FROM live_item_batch WHERE shop_name = ?
          )
        ), all_ids AS (
          SELECT item_id FROM catalog
          UNION SELECT item_id FROM sales
          UNION SELECT item_id FROM ads
          UNION SELECT item_id FROM refunds
          UNION SELECT item_id FROM live
        )
        SELECT a.item_id,
               COALESCE(c.title, s.title, ad.title, a.item_id) AS title,
               COALESCE(c.state, '未在主档') AS state,
               c.price, c.stock, c.sales_30d,
               s.active_days, s.revenue, s.units, s.uv, s.buyers, s.cart_cnt,
               ad.ad_spend, ad.ad_revenue, ad.has_ad_revenue, ad.ad_clicks, ad.ad_impressions,
               r.refund_amt, r.refund_cnt,
               l.live_uv, l.live_revenue, l.live_units, l.snapshot_at AS live_snapshot_at
        FROM all_ids a
        LEFT JOIN catalog c USING (item_id)
        LEFT JOIN sales s USING (item_id)
        LEFT JOIN ads ad USING (item_id)
        LEFT JOIN refunds r USING (item_id)
        LEFT JOIN live l USING (item_id)
        ORDER BY COALESCE(s.revenue, 0) DESC, COALESCE(ad.ad_spend, 0) DESC, a.item_id
        """,
        (active_shop, active_shop, s, e, active_shop, s, e, active_shop, s, e, active_shop, active_shop),
    ).fetchall()

    items = []
    for r in rows:
        d = dict(r)
        d["revenue"] = _round(d["revenue"], 2)
        d["ad_roi"] = round_roi(d["ad_revenue"] if d.pop("has_ad_revenue") else None, d["ad_spend"])
        d["ad_spend"] = _round(d["ad_spend"], 2)
        d["ad_revenue"] = _round(d["ad_revenue"], 2)
        d["refund_amt"] = _round(d["refund_amt"], 2)
        d["total_roas"] = _round(_safe_div(d["revenue"], d["ad_spend"]), 2)
        d["refund_share"] = _round(_safe_div(d["refund_amt"], d["revenue"]), 4)
        d["cvr_est"] = _round(_safe_div(d["buyers"], d["uv"]), 4)
        items.append(d)

    return {
        "shop": active_shop,
        "period": {"start_date": s, "end_date": e},
        "count": len(items),
        "rows": items,
    }


def get_product_detail(
    conn: sqlite3.Connection,
    item_id: str,
    shop: str | None = None,
    start_date: str | None = None,
    end_date: str | None = None,
) -> dict[str, Any]:
    active_shop = _default_shop(conn, shop)
    min_d, max_d = _date_bounds(conn, active_shop)
    s = start_date or min_d or ""
    e = end_date or max_d or ""

    daily = conn.execute(
        """
        WITH s_d AS (
          SELECT report_date,
                 MAX(CASE WHEN metric = 'payAmt' THEN value END) AS revenue,
                 MAX(CASE WHEN metric = 'payItmCnt' THEN value END) AS units,
                 MAX(CASE WHEN metric = 'itmUv' THEN value END) AS uv,
                 MAX(CASE WHEN metric = 'payByrCnt' THEN value END) AS buyers
          FROM warehouse_values
          WHERE shop = ? AND dataset = 'sycm.daily_items' AND entity_id = ? AND report_date BETWEEN ? AND ?
          GROUP BY report_date
        ), a_d AS (
          SELECT report_date,
                 SUM(CASE WHEN metric = 'charge' THEN value ELSE 0 END) AS ad_spend,
                 SUM(CASE WHEN metric = 'alipayInshopAmt' THEN value ELSE 0 END) AS ad_revenue,
                 SUM(CASE WHEN metric = 'click' THEN value ELSE 0 END) AS clicks
          FROM warehouse_values
          WHERE shop = ? AND dataset = 'alimama.daily_items'
            AND (entity_id = ? OR entity_id LIKE '%:' || ?)
            AND report_date BETWEEN ? AND ?
          GROUP BY report_date
        ), dates AS (
          SELECT report_date FROM s_d UNION SELECT report_date FROM a_d
        )
        SELECT d.report_date, s_d.revenue, s_d.units, s_d.uv, s_d.buyers,
               a_d.ad_spend, a_d.ad_revenue, a_d.clicks
        FROM dates d
        LEFT JOIN s_d USING (report_date)
        LEFT JOIN a_d USING (report_date)
        ORDER BY d.report_date
        """,
        (active_shop, item_id, s, e, active_shop, item_id, item_id, s, e),
    ).fetchall()

    skus = conn.execute(
        """
        SELECT entity_id AS sku_id, title, attrs, observed_at
        FROM warehouse_entities
        WHERE shop = ? AND dataset = 'qn.sku_catalog'
          AND json_extract(attrs, '$.item_id') = ?
        ORDER BY entity_id
        """,
        (active_shop, item_id),
    ).fetchall()

    units = conn.execute(
        """
        SELECT entity_id, title, attrs, observed_at
        FROM warehouse_entities
        WHERE shop = ? AND dataset = 'alimama.promo_units'
          AND (json_extract(attrs, '$.itemId') = ? OR entity_id LIKE '%:' || ?)
        ORDER BY entity_id
        """,
        (active_shop, item_id, item_id),
    ).fetchall()

    return {
        "shop": active_shop,
        "item_id": item_id,
        "period": {"start_date": s, "end_date": e},
        "daily": [dict(r) for r in daily],
        "skus": [{**dict(r), "attrs": json.loads(r["attrs"])} for r in skus],
        "promo_units": [{**dict(r), "attrs": json.loads(r["attrs"])} for r in units],
    }


def get_campaigns(
    conn: sqlite3.Connection,
    shop: str | None = None,
    start_date: str | None = None,
    end_date: str | None = None,
) -> dict[str, Any]:
    active_shop = _default_shop(conn, shop)
    min_d, max_d = _date_bounds(conn, active_shop)
    bounds = conn.execute(
        "SELECT MIN(report_date), MAX(report_date) FROM warehouse_batch "
        "WHERE shop=? AND dataset='alimama.campaigns' AND scope=?", (active_shop, DAILY_CAMPAIGN_SCOPE),
    ).fetchone()
    min_d = min((day for day in (min_d, bounds[0]) if day), default=None)
    max_d = max((day for day in (max_d, bounds[1]) if day), default=None)
    s = start_date or min_d or ""
    e = end_date or max_d or ""

    historical = {}
    for row in conn.execute(
        """
        SELECT r.report_date, r.entity_id, r.title, r.attrs,
               MAX(CASE WHEN m.metric = 'charge' THEN m.value END) AS spend,
               MAX(CASE WHEN m.metric = 'adPv' THEN m.value END) AS impressions,
               MAX(CASE WHEN m.metric = 'click' THEN m.value END) AS clicks,
               MAX(CASE WHEN m.metric = 'cartInshopNum' THEN m.value END) AS carts,
               MAX(CASE WHEN m.metric = 'alipayInshopAmt' THEN m.value END) AS attributed_amount,
               MAX(CASE WHEN m.metric = 'alipayInshopNum' THEN m.value END) AS attributed_orders
        FROM warehouse_row r
        LEFT JOIN warehouse_metric m USING (shop, dataset, report_date, scope, entity_id)
        WHERE r.shop=? AND r.dataset='alimama.campaigns' AND r.scope=? AND r.report_date BETWEEN ? AND ?
        GROUP BY r.report_date, r.entity_id
        ORDER BY (json_extract(r.attrs, '$.campaign_id') IS NOT NULL) DESC, r.report_date DESC
        """,
        (active_shop, DAILY_CAMPAIGN_SCOPE, s, e),
    ):
        historical.setdefault(_campaign_key(row), {}).setdefault(row["report_date"], row)

    statuses = _latest_campaign_status(conn, active_shop)
    live = _latest_campaign_live(conn, active_shop)
    campaigns = []
    for key in sorted(historical.keys() | statuses.keys() | live.keys()):
        hist = list(historical.get(key, {}).values())
        status_row = statuses.get(key, {})
        live_row = live.get(key, {})
        channel, cid = key
        d = {
            "campaign_id": cid, "channel": channel,
            "title": (hist[0]["title"] if hist else None) or status_row.get("title") or live_row.get("title") or cid,
            "scene": status_row.get("scene") or live_row.get("scene") or "",
            "display_status": status_row.get("display_status"), "day_budget": status_row.get("day_budget"),
            "active_days": len(hist) if hist else None,
            "live_spend": live_row.get("spend"), "live_attributed": live_row.get("attributed_amount"),
            "live_observed_at": live_row.get("observed_at"),
        }
        for field in ("spend", "impressions", "clicks", "carts", "attributed_amount", "attributed_orders"):
            values = [row[field] for row in hist]
            d[field] = sum(values) if values and None not in values else None
        d["roi"] = round_roi(d["attributed_amount"], d["spend"])
        d["spend"] = _round(d["spend"], 2)
        d["attributed_amount"] = _round(d["attributed_amount"], 2)
        d["live_spend"] = _round(d["live_spend"], 2)
        d["ctr"] = _round(_safe_div(d["clicks"], d["impressions"]), 4)
        d["cpc"] = _round(_safe_div(d["spend"], d["clicks"]), 2)
        d["cvr"] = _round(_safe_div(d["attributed_orders"], d["clicks"]), 4)
        campaigns.append(d)

    campaigns.sort(key=lambda row: (-(row["spend"] or 0), -(row["live_spend"] or 0), row["campaign_id"]))

    # Scene daily summary
    scene_rows = conn.execute(
        """
        SELECT scope AS scene,
               COUNT(DISTINCT report_date) AS days,
               SUM(CASE WHEN metric = 'charge' THEN value END) AS spend,
               SUM(CASE WHEN metric = 'alipayInshopAmt' THEN value END) AS attributed_amount,
               SUM(CASE WHEN metric = 'click' THEN value ELSE 0 END) AS clicks,
               SUM(CASE WHEN metric = 'adPv' THEN value ELSE 0 END) AS impressions
        FROM warehouse_values
        WHERE shop = ? AND dataset = 'alimama.daily_scenes' AND report_date BETWEEN ? AND ?
        GROUP BY scope
        ORDER BY spend DESC
        """,
        (active_shop, s, e),
    ).fetchall()
    scenes = []
    for r in scene_rows:
        d = dict(r)
        d["roi"] = round_roi(d["attributed_amount"], d["spend"])
        d["spend"] = _round(d["spend"], 2)
        d["attributed_amount"] = _round(d["attributed_amount"], 2)
        scenes.append(d)

    return {
        "shop": active_shop,
        "period": {"start_date": s, "end_date": e},
        "count": len(campaigns),
        "ad_attribution_scope": DAILY_CAMPAIGN_SCOPE,
        "rows": campaigns,
        "scenes": scenes,
    }


def get_dataset_explorer(
    conn: sqlite3.Connection,
    dataset: str,
    shop: str | None = None,
    start_date: str | None = None,
    end_date: str | None = None,
    scope: str | None = None,
    search: str | None = None,
    limit: int = 200,
    offset: int = 0,
) -> dict[str, Any]:
    """Return full pivoted wide rows for ANY dataset in the database."""
    active_shop = _default_shop(conn, shop)
    catalog = load_metric_catalog(conn)
    meta_row = conn.execute("SELECT * FROM dataset_catalog WHERE dataset = ?", (dataset,)).fetchone()
    meta = dict(meta_row) if meta_row else {"dataset": dataset, "source": "", "grain": "", "boundary": ""}
    limit = max(1, min(int(limit), 2000))
    offset = max(0, int(offset))

    if dataset == "sycm.live_item_rank":
        return _explore_live_item_rank(conn, meta, catalog, active_shop, start_date, end_date, scope, search, limit, offset)

    # Available scopes for this dataset
    scopes = [
        r["scope"]
        for r in conn.execute(
            "SELECT DISTINCT scope FROM warehouse_batch WHERE shop = ? AND dataset = ? ORDER BY scope DESC",
            (active_shop, dataset),
        )
    ]

    where = ["r.shop = ?", "r.dataset = ?"]
    params: list[Any] = [active_shop, dataset]
    if start_date:
        where.append("r.report_date >= ?")
        params.append(start_date)
    if end_date:
        where.append("r.report_date <= ?")
        params.append(end_date)
    if scope:
        where.append("r.scope = ?")
        params.append(scope)
    if search:
        where.append("(r.entity_id LIKE ? OR COALESCE(r.title, '') LIKE ? OR r.attrs LIKE ?)")
        like = f"%{search}%"
        params.extend([like, like, like])
    where_sql = " AND ".join(where)

    total = conn.execute(f"SELECT COUNT(*) AS c FROM warehouse_row r WHERE {where_sql}", params).fetchone()["c"]
    base_rows = conn.execute(
        f"""
        SELECT r.report_date, b.observed_at, r.scope, r.entity_id, r.title, r.attrs, b.status AS batch_status
        FROM warehouse_row r
        JOIN warehouse_batch b USING (shop, dataset, report_date, scope)
        WHERE {where_sql}
        ORDER BY r.report_date DESC, b.observed_at DESC, r.scope DESC, r.entity_id
        LIMIT ? OFFSET ?
        """,
        [*params, limit, offset],
    ).fetchall()

    # Fetch metrics for the returned page of rows
    row_keys = [(r["report_date"], r["scope"], r["entity_id"]) for r in base_rows]
    metrics_map: dict[tuple[str, str, str], dict[str, Any]] = {}
    metric_names: list[str] = []
    metric_set: set[str] = set()
    if row_keys:
        # Query metrics for matching dates/scopes in batch
        dates = sorted({k[0] for k in row_keys})
        scps = sorted({k[1] for k in row_keys})
        d_ph = ",".join("?" for _ in dates)
        s_ph = ",".join("?" for _ in scps)
        key_set = set(row_keys)
        for m in conn.execute(
            f"""
            SELECT report_date, scope, entity_id, metric, value
            FROM warehouse_metric
            WHERE shop = ? AND dataset = ?
              AND report_date IN ({d_ph}) AND scope IN ({s_ph})
            ORDER BY metric
            """,
            [active_shop, dataset, *dates, *scps],
        ):
            k = (m["report_date"], m["scope"], m["entity_id"])
            if k not in key_set:
                continue
            metrics_map.setdefault(k, {})[m["metric"]] = m["value"]
            if m["metric"] not in metric_set:
                metric_set.add(m["metric"])
                metric_names.append(m["metric"])

    # Collect attr keys across returned rows
    attr_keys: list[str] = []
    attr_set: set[str] = set()
    parsed_attrs: list[dict[str, Any]] = []
    for r in base_rows:
        try:
            obj = json.loads(r["attrs"]) if r["attrs"] else {}
        except ValueError:
            obj = {}
        if not isinstance(obj, dict):
            obj = {"raw": obj}
        parsed_attrs.append(obj)
        for k in obj.keys():
            if k not in attr_set:
                attr_set.add(k)
                attr_keys.append(k)

    columns = [
        {"key": "report_date", "label": "日期", "kind": "meta", "fmt": "text"},
        {"key": "scope", "label": "批次/范围", "kind": "meta", "fmt": "text"},
        {"key": "entity_id", "label": "实体 ID", "kind": "meta", "fmt": "text"},
        {"key": "title", "label": "名称", "kind": "meta", "fmt": "text"},
        {"key": "observed_at", "label": "采集时间", "kind": "meta", "fmt": "text"},
    ]
    for ak in attr_keys:
        columns.append({"key": f"attr.{ak}", "label": ak, "kind": "attr", "fmt": "text"})
    for mk in metric_names:
        info = catalog.get(mk, {})
        columns.append(
            {
                "key": mk,
                "label": info.get("label", mk),
                "raw_key": mk,
                "kind": "metric",
                "fmt": info.get("fmt", "num"),
            }
        )

    out_rows = []
    for r, attrs in zip(base_rows, parsed_attrs):
        k = (r["report_date"], r["scope"], r["entity_id"])
        rec: dict[str, Any] = {
            "report_date": r["report_date"],
            "scope": r["scope"],
            "entity_id": r["entity_id"],
            "title": r["title"] or "",
            "observed_at": r["observed_at"],
            "batch_status": r["batch_status"],
        }
        for ak in attr_keys:
            v = attrs.get(ak)
            rec[f"attr.{ak}"] = json.dumps(v, ensure_ascii=False) if isinstance(v, (dict, list)) else v
        mvals = metrics_map.get(k, {})
        for mk in metric_names:
            rec[mk] = mvals.get(mk)
        out_rows.append(rec)

    return {
        "shop": active_shop,
        "dataset": dataset,
        "meta": meta,
        "scopes": scopes,
        "total": total,
        "limit": limit,
        "offset": offset,
        "columns": columns,
        "rows": out_rows,
    }


def _explore_live_item_rank(
    conn: sqlite3.Connection,
    meta: dict[str, Any],
    catalog: dict[str, dict[str, str]],
    shop: str,
    start_date: str | None,
    end_date: str | None,
    scope: str | None,
    search: str | None,
    limit: int,
    offset: int,
) -> dict[str, Any]:
    scopes = [
        r["snapshot_at"]
        for r in conn.execute(
            "SELECT snapshot_at FROM live_item_batch WHERE shop_name = ? ORDER BY snapshot_at DESC",
            (shop,),
        )
    ]
    where = ["b.shop_name = ?"]
    params: list[Any] = [shop]
    if start_date:
        where.append("b.report_date >= ?")
        params.append(start_date)
    if end_date:
        where.append("b.report_date <= ?")
        params.append(end_date)
    if scope:
        where.append("b.snapshot_at = ?")
        params.append(scope)
    if search:
        where.append("(i.item_id LIKE ? OR i.title LIKE ?)")
        like = f"%{search}%"
        params.extend([like, like])
    where_sql = " AND ".join(where)

    total = conn.execute(
        f"SELECT COUNT(*) AS c FROM live_item i JOIN live_item_batch b USING (shop_id, snapshot_at) WHERE {where_sql}",
        params,
    ).fetchone()["c"]
    base_rows = conn.execute(
        f"""
        SELECT b.report_date, b.snapshot_at, b.fetched_at, i.shop_id, i.position, i.item_id, i.title
        FROM live_item i
        JOIN live_item_batch b USING (shop_id, snapshot_at)
        WHERE {where_sql}
        ORDER BY b.snapshot_at DESC, i.position ASC
        LIMIT ? OFFSET ?
        """,
        [*params, limit, offset],
    ).fetchall()

    metric_names: list[str] = []
    metric_set: set[str] = set()
    metrics_map: dict[tuple[str, str, str], dict[str, Any]] = {}
    if base_rows:
        snaps = sorted({r["snapshot_at"] for r in base_rows})
        ph = ",".join("?" for _ in snaps)
        for m in conn.execute(
            f"""
            SELECT shop_id, snapshot_at, item_id, metric_code, value
            FROM live_item_metric
            WHERE snapshot_at IN ({ph})
            ORDER BY metric_code
            """,
            snaps,
        ):
            k = (m["shop_id"], m["snapshot_at"], m["item_id"])
            metrics_map.setdefault(k, {})[m["metric_code"]] = m["value"]
            if m["metric_code"] not in metric_set:
                metric_set.add(m["metric_code"])
                metric_names.append(m["metric_code"])

    columns = [
        {"key": "report_date", "label": "日期", "kind": "meta", "fmt": "text"},
        {"key": "scope", "label": "快照时间", "kind": "meta", "fmt": "text"},
        {"key": "position", "label": "排名", "kind": "meta", "fmt": "int"},
        {"key": "entity_id", "label": "商品 ID", "kind": "meta", "fmt": "text"},
        {"key": "title", "label": "商品标题", "kind": "meta", "fmt": "text"},
    ]
    for mk in metric_names:
        info = catalog.get(mk, {})
        columns.append(
            {
                "key": mk,
                "label": info.get("label", mk),
                "raw_key": mk,
                "kind": "metric",
                "fmt": info.get("fmt", "num"),
            }
        )

    out_rows = []
    for r in base_rows:
        k = (r["shop_id"], r["snapshot_at"], r["item_id"])
        rec: dict[str, Any] = {
            "report_date": r["report_date"],
            "scope": r["snapshot_at"],
            "position": r["position"],
            "entity_id": r["item_id"],
            "title": r["title"],
        }
        mvals = metrics_map.get(k, {})
        for mk in metric_names:
            rec[mk] = mvals.get(mk)
        out_rows.append(rec)

    return {
        "shop": shop,
        "dataset": "sycm.live_item_rank",
        "meta": meta,
        "scopes": scopes,
        "total": total,
        "limit": limit,
        "offset": offset,
        "columns": columns,
        "rows": out_rows,
    }


def get_data_health(conn: sqlite3.Connection, shop: str | None = None) -> dict[str, Any]:
    active_shop = _default_shop(conn, shop)
    coverage = [dict(r) for r in conn.execute("SELECT * FROM warehouse_coverage ORDER BY dataset")]
    gaps = [
        dict(r)
        for r in conn.execute(
            """
            SELECT dataset, report_date, observed_at, scope, row_count, source_count, status, note
            FROM warehouse_batch
            WHERE shop = ? AND status IN ('partial', 'missing', 'error')
            ORDER BY dataset, report_date DESC
            """,
            (active_shop,),
        )
    ]
    recent_batches = [
        dict(r)
        for r in conn.execute(
            """
            SELECT dataset, report_date, observed_at, scope, row_count, source_count, status, note
            FROM warehouse_batch
            WHERE shop = ?
            ORDER BY observed_at DESC, report_date DESC
            LIMIT 60
            """,
            (active_shop,),
        )
    ]
    live_batches = [
        dict(r)
        for r in conn.execute(
            """
            SELECT shop_name, report_date, snapshot_at, fetched_at, declared_count, row_count
            FROM live_item_batch
            WHERE shop_name = ?
            ORDER BY snapshot_at DESC
            LIMIT 20
            """,
            (active_shop,),
        )
    ]
    return {
        "shop": active_shop,
        "coverage": coverage,
        "gaps": gaps,
        "recent_batches": recent_batches,
        "live_batches": live_batches,
    }


def _local_time(ts: str) -> datetime:
    value = datetime.fromisoformat(ts.replace("Z", "+00:00"))
    return value.astimezone(CN) if value.tzinfo else value.replace(tzinfo=CN)


def _pick_hourly_slots(
    timestamps: list[str],
    *,
    all_snapshots: bool = False,
    max_delay_minutes: int = 5,
) -> list[tuple[str, str]]:
    """Select snapshot slots for hourly display.

    - Default (all_snapshots=False): strict on-the-hour mode — only accept snapshots within
      `max_delay_minutes` after :00 (i.e. HH:00:00 .. HH:05:00), keeping the earliest per hour.
    - Full-granularity mode (all_snapshots=True): keep every distinct snapshot timestamp
      labeled at HH:MM (or HH:MM:SS if multiple snapshots share the same minute).
    """
    times = sorted((_local_time(ts), ts) for ts in set(timestamps))
    if all_snapshots:
        hm_counts: dict[str, int] = {}
        for dt, _ in times:
            hm = dt.strftime("%H:%M")
            hm_counts[hm] = hm_counts.get(hm, 0) + 1
        out: list[tuple[str, str]] = []
        used: set[str] = set()
        for dt, ts in times:
            hm = dt.strftime("%H:%M")
            label = dt.strftime("%H:%M:%S") if hm_counts[hm] > 1 else hm
            if label in used:
                label = f"{label}.{dt.microsecond:06d}"
                while label in used:
                    label += "+"
            used.add(label)
            out.append((label, ts))
        return out

    max_sec = max(0, int(max_delay_minutes)) * 60
    seen: dict[str, str] = {}
    for dt, ts in times:
        if dt.minute * 60 + dt.second + dt.microsecond / 1_000_000 > max_sec:
            continue
        seen.setdefault(dt.strftime("%H:00"), ts)
    return list(seen.items())


def _snapshot_window(
    report_date: str, scope: str, observed_at: str, previous: str | None, previous_scope: str | None,
) -> dict[str, Any]:
    day_start = datetime.fromisoformat(report_date).replace(tzinfo=CN)
    end = _local_time(observed_at)
    start = _local_time(previous) if previous else day_start
    seconds = (end - start).total_seconds()

    def label(dt: datetime) -> str:
        fmt = "%H:%M" if not dt.second else "%H:%M:%S"
        return dt.strftime(fmt if dt.date() == day_start.date() else f"%m-%d {fmt}")

    return {
        "logical_slot": scope,
        "prev_logical_slot": previous_scope,
        "snapshot_at": observed_at,
        "observed_at": observed_at,
        "prev_snapshot_at": previous,
        "window": f"{label(start)} → {label(end)}" if seconds >= 0 else None,
        "span_hours": round(seconds / 3600, 2) if seconds >= 0 else None,
        "starts_at_midnight": previous is None,
    }


def _observation_regressed(observed_at: str | None, previous_at: str | None) -> bool:
    """Whether a snapshot's observation time is older than the accepted baseline."""
    if not observed_at or not previous_at:
        return False
    return _local_time(observed_at) < _local_time(previous_at)


def _snapshot_delta(current: float | None, previous: float | None, window: dict[str, Any]) -> float | None:
    if current is None or window["span_hours"] is None:
        return None
    if window["starts_at_midnight"]:
        return current
    if _local_time(window["observed_at"]) == _local_time(window["prev_snapshot_at"]):
        return None
    return current - previous if previous is not None else None


def _measurement(value: float | None, digits: int = 0) -> float | int | None:
    if value is None:
        return None
    return round(value, digits) if digits else int(round(value))


def _complete_sum(values) -> float | None:
    total = 0.0
    for value in values:
        if value is None:
            return None
        total += value
    return total


def _warehouse_snapshots(
    conn: sqlite3.Connection, shop: str, dataset: str, report_date: str, *, all_snapshots: bool,
) -> dict[str, dict[str, Any]]:
    day = date.fromisoformat(report_date)
    # Legacy runs stored the capture time as scope. A late read still belongs to its explicit report date.
    last_day = day + timedelta(days=1) if all_snapshots else day
    return {
        row["scope"]: dict(row)
        for row in conn.execute(
            """SELECT scope, observed_at, row_count, status, note LIKE '%[实时任务时槽]%' AS job_slot,
                      note LIKE '%[全站实时缺失]' AS site_missing
               FROM warehouse_batch
               WHERE shop = ? AND dataset = ? AND report_date = ?
                 AND status IN ('matched_count', 'returned', 'empty', 'partial')""",
            (shop, dataset, report_date),
        )
        if day <= _local_time(row["scope"]).date() <= last_day
    }


def _batch_availability(batch, count):
    if batch["status"] == "partial" or count != batch["row_count"]:
        return "partial"
    return "available" if count else "empty"


def _read_live_entities(conn, shop, report_date, dataset, slots, fields):
    if not slots:
        return {}
    scopes = [scope for _, scope in slots]
    placeholders = ",".join("?" for _ in scopes)
    metrics = {metric: key for key, (metric, _) in fields.items()}
    pivot = ", ".join(f"MAX(CASE WHEN v.metric = ? THEN v.value END) AS {key}" for key in fields)
    snapshots = {}
    for row in conn.execute(
        f"""SELECT e.scope, e.entity_id, e.title, e.attrs, {pivot}
            FROM warehouse_entities e
            LEFT JOIN warehouse_metric v USING (shop, dataset, report_date, scope, entity_id)
            WHERE e.shop = ? AND e.report_date = ? AND e.dataset = ? AND e.scope IN ({placeholders})
            GROUP BY e.scope, e.entity_id, e.title, e.attrs
            ORDER BY (json_extract(e.attrs, '$.campaign_id') IS NOT NULL) DESC, e.entity_id""",
        [*metrics, shop, report_date, dataset, *scopes],
    ):
        attrs = json.loads(row["attrs"] or "{}")
        entity = row["entity_id"]
        title = row["title"] or entity
        if dataset == "alimama.live_campaigns":
            entity = (_campaign_channel(attrs, title), str(attrs.get("campaign_id") or entity))
        snapshots.setdefault(row["scope"], {}).setdefault(entity, {
            "title": title, "attrs": attrs,
            "observed_at": attrs.get("observed_at"),
            **{key: row[key] for key in fields},
        })
    return snapshots


def _snapshot_measures(current, previous, window, fields):
    current, previous = current or {}, previous or {}
    return {
        f"{mode}_{field}": _measurement(value, digits)
        for field, (_, digits) in fields.items()
        for mode, value in (
            ("cum", current.get(field)),
            ("delta", _snapshot_delta(current.get(field), previous.get(field), window)),
        )
    }


def _aggregate_measures(records, mode, fields, *, require_same_window):
    windows = {(r["prev_snapshot_at"], r["observed_at"]) for r in records}
    return {
        key: _measurement(_complete_sum(r[f"{mode}_{key}"] for r in records), digits)
        if not require_same_window or len(windows) <= 1 else None
        for key, (_, digits) in fields.items()
    }


def _ad_ratios(metrics, mode=None):
    def get(key):
        return metrics[f"{mode}_{key}" if mode else key]

    return {
        "ctr": _round(_safe_div(get("clicks"), get("impressions")), 4),
        "cpc": _round(_safe_div(get("spend"), get("clicks")), 2),
        "roi": round_roi(get("attributed"), get("spend")),
    }


def _align_hourly_sources(*streams: list[dict[str, Any]], all_snapshots: bool) -> dict[str, tuple]:
    """Match one snapshot per source by logical slot, then nearest legacy observation."""
    if not all_snapshots:
        indexed = [{s["hour"]: s for s in stream} for stream in streams]
        return {hour: tuple(index.get(hour) for index in indexed) for hour in sorted(set().union(*indexed))}

    groups: dict[str, list] = {}
    for index, stream in enumerate(streams):
        scopes = {scope: key for key, group in groups.items() for slot in group if slot is not None
                  for scope in slot.get("related_slots", [slot["logical_slot"]])}
        unmatched = []
        for slot in sorted(stream, key=lambda s: s["logical_slot"] not in groups):
            scope = slot["logical_slot"]
            key = scopes.get(scope)
            if key is not None and groups[key][index] is None:
                groups[key][index] = slot
            else:
                unmatched.append(slot)
        candidates = []
        for slot in unmatched:
            observed = _local_time(slot["observed_at"])
            for scope, group in groups.items():
                if group[index] is not None:
                    continue
                if slot.get("job_slot") and any(s and s.get("job_slot") for s in group):
                    continue
                distance = min(abs((observed - _local_time(s["observed_at"])).total_seconds())
                               for s in group if s is not None)
                if distance <= 90:
                    candidates.append((distance, scope, slot["logical_slot"]))
        remaining = {slot["logical_slot"]: slot for slot in unmatched}
        for _, scope, source_scope in sorted(candidates):
            if groups[scope][index] is None and source_scope in remaining:
                groups[scope][index] = remaining.pop(source_scope)
        for scope, slot in remaining.items():
            groups[scope] = [None] * len(streams)
            groups[scope][index] = slot
    return {hour: tuple(groups[scope]) for hour, scope in _pick_hourly_slots(list(groups), all_snapshots=True)}


_QN_CATALOG_BASE_COLUMNS = ("item_id", "title", "state", "price", "stock", "sales_30d")
_QN_CATALOG_CANDIDATE_ORDER = (
    "ORDER BY CASE WHEN state = '出售中' THEN 0 ELSE 1 END, "
    "COALESCE(CAST(sales_30d AS INTEGER), 0) DESC, item_id"
)
# Normalized sqlite_master.sql of the built-in latest_qn_catalog view (schema.py).
# Anything else (custom view, legacy table, modified view) is queried directly.
_CANONICAL_LATEST_QN_CATALOG_VIEW_SQL = (
    "create view latest_qn_catalog as select e.shop, e.observed_at, e.entity_id as item_id, e.title, "
    "json_extract(e.attrs, '$.state') as state, json_extract(e.attrs, '$.price') as price, "
    "json_extract(e.attrs, '$.stock') as stock, json_extract(e.attrs, '$.sales_30d') as sales_30d, "
    "e.attrs from warehouse_entities e where e.dataset = 'qn.item_catalog' and e.scope = ( "
    "select max(b.scope) from warehouse_batch b where b.shop = e.shop and b.dataset = e.dataset "
    "and instr(b.scope, '/') = 0 and b.status in ('matched_count', 'empty') )"
)


def _normalized_sql(sql: Any) -> str:
    """Normalize SQL whitespace/keyword case while preserving quoted literals verbatim."""
    text = str(sql or "")
    out: list[str] = []
    pending_space = False
    index = 0
    length = len(text)

    def emit(piece: str) -> None:
        nonlocal pending_space
        if pending_space and out and piece:
            out.append(" ")
        pending_space = False
        out.append(piece)

    while index < length:
        ch = text[index]
        if ch in ("'", '"'):
            quote = ch
            start = index
            index += 1
            while index < length:
                if text[index] == quote:
                    if index + 1 < length and text[index + 1] == quote:
                        index += 2
                        continue
                    index += 1
                    break
                index += 1
            emit(text[start:index])
            continue
        if ch in ("[", "`"):
            close = "]" if ch == "[" else "`"
            start = index
            index += 1
            while index < length:
                if text[index] == close:
                    if close == "`" and index + 1 < length and text[index + 1] == close:
                        index += 2
                        continue
                    index += 1
                    break
                index += 1
            emit(text[start:index])
            continue
        if ch.isspace():
            pending_space = True
            index += 1
            continue
        emit(ch.lower())
        index += 1
    return "".join(out).strip()


def _latest_qn_catalog_relation(conn: sqlite3.Connection) -> tuple[str | None, str | None]:
    try:
        row = conn.execute(
            "SELECT type, sql FROM sqlite_master WHERE name = 'latest_qn_catalog'"
        ).fetchone()
    except sqlite3.OperationalError:
        return None, None
    if row is None:
        return None, None
    return (
        str(row[0]) if row[0] else None,
        str(row[1]) if row[1] else None,
    )


def _is_canonical_latest_qn_catalog_view(relation_type: str | None, sql: str | None) -> bool:
    return (
        relation_type == "view"
        and _normalized_sql(sql) == _CANONICAL_LATEST_QN_CATALOG_VIEW_SQL
    )


def _latest_qn_catalog_batches(conn: sqlite3.Connection, shop: str) -> list[sqlite3.Row]:
    """All `qn.item_catalog` batches sharing the view's MAX(scope)."""
    return conn.execute(
        """
        WITH max_scope AS (
          SELECT MAX(scope) AS scope
          FROM warehouse_batch
          WHERE shop = ? AND dataset = 'qn.item_catalog'
            AND instr(scope, '/') = 0 AND status IN ('matched_count', 'empty')
        )
        SELECT report_date, scope, observed_at
        FROM warehouse_batch
        WHERE shop = ? AND dataset = 'qn.item_catalog'
          AND scope = (SELECT scope FROM max_scope)
        ORDER BY report_date DESC, scope DESC
        """,
        (shop, shop),
    ).fetchall()


def _latest_qn_catalog_batch(conn: sqlite3.Connection, shop: str) -> sqlite3.Row | None:
    """Representative latest `qn.item_catalog` batch (use `_latest_qn_catalog_batches` for all)."""
    batches = _latest_qn_catalog_batches(conn, shop)
    return batches[0] if batches else None


def _read_latest_qn_catalog_warehouse(
    conn: sqlite3.Connection,
    shop: str,
    *,
    item_ids: list[str] | None = None,
    include_attrs: bool = False,
    order_candidates: bool = False,
) -> list[dict[str, Any]]:
    """Canonical-view fast path using the warehouse primary key prefix."""
    fields = [
        "b.shop AS shop",
        "b.observed_at AS observed_at",
        "r.entity_id AS item_id",
        "r.title AS title",
        "json_extract(r.attrs, '$.state') AS state",
        "json_extract(r.attrs, '$.price') AS price",
        "json_extract(r.attrs, '$.stock') AS stock",
        "json_extract(r.attrs, '$.sales_30d') AS sales_30d",
    ]
    if include_attrs:
        fields.append("r.attrs AS attrs")
    params: list[Any] = [shop, shop]
    id_clause = ""
    if item_ids is not None:
        id_clause = f" AND r.entity_id IN ({','.join('?' for _ in item_ids)})"
        params.extend(item_ids)
    order_clause = (
        " " + _QN_CATALOG_CANDIDATE_ORDER
        if order_candidates
        else " ORDER BY b.report_date ASC, r.entity_id ASC"
    )
    sql = f"""
        WITH max_scope AS MATERIALIZED (
          SELECT MAX(scope) AS scope
          FROM warehouse_batch
          WHERE shop = ? AND dataset = 'qn.item_catalog'
            AND instr(scope, '/') = 0 AND status IN ('matched_count', 'empty')
        ),
        target_batches AS MATERIALIZED (
          SELECT shop, dataset, report_date, scope, observed_at
          FROM warehouse_batch
          WHERE shop = ? AND dataset = 'qn.item_catalog'
            AND scope = (SELECT scope FROM max_scope)
        )
        SELECT {', '.join(fields)}
        FROM target_batches b
        JOIN warehouse_row r
          ON r.shop = b.shop AND r.dataset = b.dataset
         AND r.report_date = b.report_date AND r.scope = b.scope
        WHERE 1 = 1{id_clause}
        {order_clause}
    """
    return [dict(row) for row in conn.execute(sql, params).fetchall()]


def _read_latest_qn_catalog_from_relation(
    conn: sqlite3.Connection,
    shop: str,
    *,
    item_ids: list[str] | None = None,
    include_attrs: bool = False,
    order_candidates: bool = False,
) -> list[dict[str, Any]]:
    columns = {row[1] for row in conn.execute("PRAGMA table_info(latest_qn_catalog)")}
    if not columns or "item_id" not in columns:
        return []
    selected = []
    if "shop" in columns:
        selected.append("shop")
    selected.append("item_id")
    for name in ("title", "state", "price", "stock", "sales_30d", "observed_at"):
        if name in columns:
            selected.append(name)
    if include_attrs and "attrs" in columns:
        selected.append("attrs")
    if "pict_url" in columns:
        selected.append("pict_url")
    where = ["shop = ?"]
    params: list[Any] = [shop]
    if item_ids is not None:
        if not item_ids:
            return []
        where.append(f"item_id IN ({','.join('?' for _ in item_ids)})")
        params.extend(item_ids)
    order = ""
    if order_candidates:
        if {"state", "sales_30d", "item_id"} <= columns:
            order = " " + _QN_CATALOG_CANDIDATE_ORDER
        elif "item_id" in columns:
            order = " ORDER BY item_id"
    elif {"report_date", "item_id"} <= columns:
        order = " ORDER BY report_date ASC, item_id ASC"
    elif {"observed_at", "item_id"} <= columns:
        order = " ORDER BY observed_at ASC, item_id ASC"
    elif "item_id" in columns:
        order = " ORDER BY item_id"
    rows = conn.execute(
        f"SELECT {', '.join(selected)} FROM latest_qn_catalog WHERE {' AND '.join(where)}{order}",
        params,
    ).fetchall()
    out = []
    for row in rows:
        item = dict(row)
        for name in _QN_CATALOG_BASE_COLUMNS:
            item.setdefault(name, None)
        out.append(item)
    return out


def _read_latest_qn_catalog(
    conn: sqlite3.Connection,
    shop: str,
    *,
    item_ids: list[str] | None = None,
    include_attrs: bool = False,
    order_candidates: bool = False,
) -> list[dict[str, Any]]:
    """Read the latest `qn.item_catalog` snapshot without scanning older snapshots.

    Only the canonical built-in `latest_qn_catalog` view is accelerated through the
    warehouse primary key prefix; custom views and legacy tables are always read
    through `latest_qn_catalog` itself so their semantics are preserved.
    """
    ids: list[str] | None = None
    if item_ids is not None:
        ids = list(dict.fromkeys(str(iid) for iid in item_ids if iid is not None))
        if not ids:
            return []
    relation_type, relation_sql = _latest_qn_catalog_relation(conn)
    if _is_canonical_latest_qn_catalog_view(relation_type, relation_sql):
        try:
            return _read_latest_qn_catalog_warehouse(
                conn, shop, item_ids=ids, include_attrs=include_attrs,
                order_candidates=order_candidates,
            )
        except sqlite3.OperationalError:
            pass
    if relation_type is None:
        return []
    try:
        return _read_latest_qn_catalog_from_relation(
            conn, shop, item_ids=ids, include_attrs=include_attrs,
            order_candidates=order_candidates,
        )
    except sqlite3.OperationalError:
        return []


def list_watched_items(
    conn: sqlite3.Connection, shop: str | None = None, *, include_candidates: bool = True,
) -> dict[str, Any]:
    """Return watched products and (optionally) candidate catalog items for the shop."""
    active_shop = _default_shop(conn, shop)
    watched: list[dict[str, Any]] = []
    watched_columns: set[str] = set()
    try:
        watched_columns = {row[1] for row in conn.execute("PRAGMA table_info(watched_items)")}
        has_sort = "sort_order" in watched_columns
        order = "w.sort_order, w.added_at, w.item_id" if has_sort else "w.added_at, w.item_id"
        select_fields = [
            "w.item_id", "w.alias", "w.title AS watched_title",
            "w.pict_url", "w.enabled", "w.added_at",
        ]
        if has_sort:
            select_fields.append("w.sort_order AS sort_order")
        rows = conn.execute(
            f"""
            SELECT {", ".join(select_fields)}
            FROM watched_items w
            WHERE w.shop = ? AND w.enabled = 1
            ORDER BY {order}
            """,
            (active_shop,),
        ).fetchall()
        catalog_by_id: dict[str, dict[str, Any]] = {}
        watched_ids = [str(r["item_id"]) for r in rows]
        if watched_ids:
            try:
                for catalog_row in _read_latest_qn_catalog(conn, active_shop, item_ids=watched_ids):
                    catalog_by_id[str(catalog_row.get("item_id"))] = catalog_row
            except sqlite3.OperationalError:
                catalog_by_id = {}
        watched = []
        for position, r in enumerate(rows):
            iid = r["item_id"]
            watched_title = r["watched_title"]
            catalog_row = catalog_by_id.get(str(iid)) or {}
            catalog_title = catalog_row.get("title")
            if watched_title:
                title = watched_title
            elif catalog_title is not None:
                title = catalog_title
            else:
                title = iid
            item: dict[str, Any] = {
                "item_id": iid,
                "alias": r["alias"],
                "title": title,
                "pict_url": r["pict_url"],
                "enabled": r["enabled"],
                "added_at": r["added_at"],
            }
            item["sort_order"] = int(r["sort_order"]) if has_sort else position
            item["qn_state"] = catalog_row.get("state")
            watched.append(item)
    except sqlite3.OperationalError:
        watched = []

    candidates: list[dict[str, Any]] = []
    if include_candidates:
        try:
            crows = _read_latest_qn_catalog(
                conn, active_shop, include_attrs=True, order_candidates=True,
            )
            watched_pictures: dict[str, str] = {}
            if "pict_url" in watched_columns:
                try:
                    for row in conn.execute(
                        "SELECT item_id, pict_url FROM watched_items WHERE shop = ?",
                        (active_shop,),
                    ):
                        if row[1]:
                            watched_pictures[str(row[0])] = str(row[1]).strip()
                except sqlite3.OperationalError:
                    watched_pictures = {}
            for r in crows:
                item = {
                    "item_id": r.get("item_id"),
                    "title": r.get("title"),
                    "state": r.get("state"),
                    "price": r.get("price"),
                    "stock": r.get("stock"),
                    "sales_30d": r.get("sales_30d"),
                }
                attrs_raw = r.get("attrs")
                direct_pict = str(r.get("pict_url", "") or "").strip()
                pict_url = watched_pictures.get(str(item["item_id"]), "")
                if not pict_url:
                    pict_url = direct_pict
                if not pict_url and attrs_raw:
                    try:
                        attrs = json.loads(attrs_raw) if isinstance(attrs_raw, str) else attrs_raw
                    except (TypeError, ValueError):
                        attrs = None
                    if isinstance(attrs, dict):
                        for key in (
                            "pict_url", "pictUrl", "pic_url", "picUrl",
                            "image_url", "imageUrl", "main_image", "mainImage",
                            "main_pic", "mainPic",
                        ):
                            value = attrs.get(key)
                            if value:
                                pict_url = str(value).strip()
                                if pict_url:
                                    break
                    if pict_url.startswith("//"):
                        pict_url = "https:" + pict_url
                item["pict_url"] = pict_url
                candidates.append(item)
        except sqlite3.OperationalError:
            candidates = []

    return {"shop": active_shop, "items": watched, "candidates": candidates}


def get_hourly_live(
    conn: sqlite3.Connection,
    shop: str | None = None,
    report_date: str | None = None,
    *,
    all_snapshots: bool = False,
    max_delay_minutes: int = 5,
) -> dict[str, Any]:
    """Compute hourly-granularity deltas from same-day cumulative snapshots."""
    active_shop = _default_shop(conn, shop)

    dates_set: set[str] = set()
    for r in conn.execute(
        """SELECT DISTINCT report_date FROM warehouse_batch
           WHERE shop = ? AND dataset IN ('alimama.live_campaigns', 'sycm.live_item_flow', 'sycm.live_item_overview',
                                          'sycm.live_market_rank')
             AND status IN ('matched_count', 'returned', 'empty', 'partial')""",
        (active_shop,),
    ):
        dates_set.add(r["report_date"])
    for r in conn.execute(
        "SELECT DISTINCT report_date FROM live_item_batch WHERE shop_name = ?",
        (active_shop,),
    ):
        dates_set.add(r["report_date"])
    available_dates = sorted(dates_set, reverse=True)
    target_date = report_date if (report_date in dates_set) else (available_dates[0] if available_dates else "")

    if not target_date:
        return {
            "shop": active_shop,
            "report_date": "",
            "requested_report_date": report_date,
            "available_dates": [],
            "all_snapshots": bool(all_snapshots),
            "max_delay_minutes": max_delay_minutes,
            "ad_hourly": [],
            "item_hourly": [],
            "flow_hourly": [],
            "link_hourly_board": [],
            "source_availability": {
                name: {"first_hour": None, "last_hour": None, "first_observed_at": None, "last_observed_at": None,
                       "missing_hours": [], "partial_hours": []}
                for name in ("rank", "ad", "flow")
            },
            "warnings": ["当前尚无盘中实时快照数据。"],
        }

    # Ad snapshots share a logical collection slot with SYCM when written by the same job.
    ad_scopes = _warehouse_snapshots(conn, active_shop, "alimama.live_campaigns", target_date, all_snapshots=all_snapshots)
    ad_slots = _pick_hourly_slots(list(ad_scopes), all_snapshots=all_snapshots, max_delay_minutes=max_delay_minutes)
    ad_fields = {
        "spend": ("charge", 2),
        "impressions": ("adPv", 0),
        "clicks": ("click", 0),
        "carts": ("cartInshopNum", 0),
        "collects": ("itemColInshopNum", 0),
        "attributed": ("alipayInshopAmt", 2),
        "orders": ("alipayInshopNum", 0),
        "dir_orders": ("alipayDirNum", 0),
    }
    ad_snap_data = _read_live_entities(conn, active_shop, target_date, "alimama.live_campaigns", ad_slots, ad_fields)
    ad_hourly = []
    prev_ad_ts = None
    prev_ad_scope = None
    prev_ad_map = {}
    prev_ad_availability = None
    prev_site_missing = False
    accepted_ad_at: dict[Any, str] = {}
    accepted_ad_scope: dict[Any, str] = {}
    for hour, scope in ad_slots:
        observed_at = ad_scopes[scope]["observed_at"]
        cur_map = ad_snap_data.get(scope, {})
        availability = _batch_availability(ad_scopes[scope], len(cur_map))
        site_missing = bool(ad_scopes[scope]["site_missing"])
        regressed = _observation_regressed(observed_at, prev_ad_ts)
        window = _snapshot_window(target_date, scope, observed_at, prev_ad_ts, prev_ad_scope)
        campaigns = []
        next_prev_ad_map: dict[Any, dict[str, Any]] = {}
        next_accepted_ad_at = dict(accepted_ad_at)
        next_accepted_ad_scope = dict(accepted_ad_scope)
        for cid in cur_map.keys() | prev_ad_map.keys():
            cur = cur_map.get(cid)
            prv = prev_ad_map.get(cid)
            meta = cur or prv
            cur_at = (cur or {}).get("observed_at") or observed_at
            accepted_at = accepted_ad_at.get(cid)
            plan_regressed = bool(
                cur is not None and _observation_regressed(cur_at, accepted_at)
            )
            campaign_window = _snapshot_window(
                target_date, scope, cur_at,
                accepted_at or (prv or {}).get("observed_at") or prev_ad_ts,
                accepted_ad_scope.get(cid) or prev_ad_scope,
            )
            measures = _snapshot_measures(cur, prv, campaign_window, ad_fields)
            attrs = meta["attrs"]
            campaigns.append({
                "campaign_id": cid[1],
                "channel": cid[0],
                "title": meta["title"],
                "scene": attrs.get("originalSceneName") or attrs.get("scene1Name") or "",
                "biz_code": attrs.get("bizCode") or "",
                "present": cur is not None,
                "previous_present": prv is not None,
                **campaign_window,
                **measures,
                **{f"{mode}_{key}": value for mode in ("cum", "delta")
                   for key, value in _ad_ratios(measures, mode).items()},
            })
            if not regressed and cur is not None:
                if plan_regressed:
                    if prv is not None:
                        next_prev_ad_map[cid] = prv
                else:
                    next_prev_ad_map[cid] = cur
                    next_accepted_ad_at[cid] = cur_at
                    next_accepted_ad_scope[cid] = scope
        campaigns.sort(key=lambda c: (-(c["delta_spend"] or 0), -(c["cum_spend"] or 0), c["campaign_id"]))

        def ad_total(mode: str) -> dict[str, Any]:
            records = [] if mode == "cum" and availability == "empty" else campaigns
            total = _aggregate_measures(records, mode, ad_fields, require_same_window=(mode == "delta"))
            if availability == "partial" or site_missing or (
                mode == "delta" and (prev_ad_availability == "partial" or prev_site_missing)
            ):
                total = dict.fromkeys(total)
            ratios = _ad_ratios(total)
            return {
                "spend": total["spend"],
                "impressions": total["impressions"],
                "clicks": total["clicks"],
                "attributed_amount": total["attributed"],
                **ratios,
            }

        ad_hourly.append({
            "hour": hour, **window,
            "job_slot": bool(ad_scopes[scope]["job_slot"]),
            "availability": "partial" if site_missing else availability,
            "batch_availability": availability,
            "prev_availability": prev_ad_availability,
            "site_missing": site_missing,
            "prev_site_missing": prev_site_missing,
            "delta": ad_total("delta"),
            "cumulative": {**ad_total("cum"), "campaign_count": len(cur_map)},
            "campaigns": campaigns,
        })
        if not regressed:
            prev_ad_ts, prev_ad_map, prev_ad_availability = observed_at, next_prev_ad_map, availability
            prev_ad_scope, prev_site_missing = scope, site_missing
            accepted_ad_at, accepted_ad_scope = next_accepted_ad_at, next_accepted_ad_scope

    # Keep a separate sequence for ranked and direct item observations before merging slots.
    rank_scopes = {
        r["snapshot_at"]: dict(r) for r in conn.execute(
            """SELECT snapshot_at, snapshot_at AS observed_at, row_count,
                      CASE WHEN row_count = declared_count THEN 'matched_count' ELSE 'partial' END AS status,
                      0 AS job_slot
               FROM live_item_batch WHERE shop_name = ? AND report_date = ?""",
            (active_shop, target_date),
        )
        if _local_time(r["snapshot_at"]).date().isoformat() == target_date
    }
    overview_scopes = _warehouse_snapshots(conn, active_shop, "sycm.live_item_overview", target_date, all_snapshots=all_snapshots)
    rank_slots = _pick_hourly_slots(list(rank_scopes), all_snapshots=all_snapshots, max_delay_minutes=max_delay_minutes)
    overview_slots = _pick_hourly_slots(list(overview_scopes), all_snapshots=all_snapshots, max_delay_minutes=max_delay_minutes)
    item_fields = {metric: (metric, 2 if metric == "payAmt" else 0) for metric in (
        "payAmt", "payByrCnt", "payItmCnt", "itmPv", "itmUv", "itemCartCnt", "itemCltByrCnt", "taoSeUv", "taoRecUv",
    )}
    item_rates = {"payRate": ("payRate", 4), "payPct": ("payPct", 2)}
    rank_data: dict[str, dict[str, Any]] = {}
    if rank_slots:
        selected = [scope for _, scope in rank_slots]
        placeholders = ",".join("?" for _ in selected)
        for row in conn.execute(
            f"""SELECT * FROM live_item_snapshot WHERE shop_name = ? AND report_date = ?
                AND snapshot_at IN ({placeholders}) ORDER BY shop_id""",
            [active_shop, target_date, *selected],
        ):
            rank_data.setdefault(row["snapshot_at"], {})[row["item_id"]] = dict(row)
    overview_data = _read_live_entities(
        conn, active_shop, target_date, "sycm.live_item_overview", overview_slots, {**item_fields, **item_rates},
    )
    # 市场排行（实时）与单品实时总览同任务同时槽写入；无数据时所有行默认 missing。
    market_rank_scopes = _warehouse_snapshots(
        conn, active_shop, "sycm.live_market_rank", target_date, all_snapshots=all_snapshots,
    )
    # Index by exact logical scope; never collapse/fallback by hour label.
    market_rank_data = _read_live_entities(
        conn, active_shop, target_date, "sycm.live_market_rank",
        [(scope, scope) for scope in market_rank_scopes],
        {"cate_rank": ("cateRankId", 0)},
    )

    def item_stream(slots, scopes, data, source):
        stream = []
        previous: dict[str, Any] = {}
        accepted_at_by_item: dict[str, Any] = {}
        accepted_scope_by_item: dict[str, Any] = {}
        previous_at = None
        previous_scope = None
        previous_availability = None
        for hour, scope in slots:
            current = data.get(scope, {})
            batch = scopes[scope]
            observed = batch["observed_at"]
            batch_regressed = _observation_regressed(observed, previous_at)
            items = {}
            next_previous: dict[str, Any] = {}
            next_accepted_at = dict(accepted_at_by_item)
            next_accepted_scope = dict(accepted_scope_by_item)
            for iid in current.keys() | previous.keys():
                cur, prv = current.get(iid), previous.get(iid)
                at = (cur or {}).get("observed_at") or observed
                prev_at = accepted_at_by_item.get(iid) or ((prv or {}).get("observed_at") or previous_at)
                prev_scope = accepted_scope_by_item.get(iid) or previous_scope
                item_regressed = bool(
                    cur is not None and _observation_regressed(at, accepted_at_by_item.get(iid))
                )
                window = _snapshot_window(target_date, scope, at, prev_at, prev_scope)
                value = cur or {}
                pay_pct = value.get("payPct")
                if source == "overview" and pay_pct is None:
                    pay_pct = _safe_div(value.get("payAmt"), value.get("payByrCnt"))
                items[iid] = {
                    "item_id": iid, "title": (cur or prv)["title"] or iid,
                    "present": cur is not None, "source": source,
                    **window, **_snapshot_measures(cur, prv, window, item_fields),
                    "cum_payRate": _round(value.get("payRate"), 4),
                    "cum_payPct": _round(pay_pct, 2),
                }
                if not batch_regressed and cur is not None:
                    if item_regressed:
                        if prv is not None:
                            next_previous[iid] = prv
                    else:
                        next_previous[iid] = cur
                        next_accepted_at[iid] = at
                        next_accepted_scope[iid] = scope
            availability = _batch_availability(batch, len(current))
            stream.append({
                "hour": hour, **_snapshot_window(target_date, scope, observed, previous_at, previous_scope), "items": items,
                "availability": availability, "prev_availability": previous_availability,
                "job_slot": bool(batch["job_slot"]),
            })
            if not batch_regressed:
                previous = next_previous
                accepted_at_by_item = next_accepted_at
                accepted_scope_by_item = next_accepted_scope
                previous_at, previous_scope = observed, scope
                previous_availability = availability
        return stream

    rank_stream = item_stream(rank_slots, rank_scopes, rank_data, "rank")
    overview_stream = item_stream(overview_slots, overview_scopes, overview_data, "overview")
    item_hourly = []
    item_total_fields = {key: item_fields[key] for key in ("payAmt", "payItmCnt", "itmPv", "itemCartCnt", "itmUv")}
    for hour, (rank, overview) in _align_hourly_sources(rank_stream, overview_stream, all_snapshots=all_snapshots).items():
        primary = rank or overview
        items = dict(rank["items"]) if rank else {}
        for iid, item in (overview["items"].items() if overview else ()):
            if item["present"] or iid not in items:
                items[iid] = item
        records = sorted(items.values(), key=lambda it: (-(it["delta_payAmt"] or 0), -(it["delta_itmPv"] or 0), it["item_id"]))
        present = [it for it in records if it["present"]]
        partial = any(s and s["availability"] == "partial" for s in (rank, overview))
        prev_partial = any(s and s["prev_availability"] == "partial" for s in (rank, overview))
        delta = (dict.fromkeys(item_total_fields) if partial or prev_partial else
                 _aggregate_measures(records, "delta", item_total_fields, require_same_window=True))
        cumulative = (dict.fromkeys(item_total_fields) if partial else
                      _aggregate_measures(records if present else [], "cum", item_total_fields, require_same_window=False))
        delta["itmUv_diff"] = delta.pop("itmUv")
        cumulative["itmUv_sum"] = cumulative.pop("itmUv")
        item_hourly.append({
            **primary, "hour": hour, "items": records, "item_count": len(present),
            "availability": "partial" if partial else ("available" if present else "empty"),
            "delta": delta, "cumulative": cumulative,
            "related_slots": [s["logical_slot"] for s in (rank, overview) if s is not None],
            "job_slot": bool(overview and overview["job_slot"]),
        })

    # A confirmed empty flow response has a marker per item; a missing item/channel stays unknown.
    flow_scopes = _warehouse_snapshots(conn, active_shop, "sycm.live_item_flow", target_date, all_snapshots=all_snapshots)
    flow_slots = _pick_hourly_slots(list(flow_scopes), all_snapshots=all_snapshots, max_delay_minutes=max_delay_minutes)
    flow_fields = {"uv": ("uv", 0), "payByrCnt": ("payByrCnt", 0), "payAmt": ("payAmt", 2)}
    flow_rates = {"uvRatio": ("uvRatio", 4), "payRate": ("payRate", 4)}
    flow_data = _read_live_entities(
        conn, active_shop, target_date, "sycm.live_item_flow", flow_slots, {**flow_fields, **flow_rates},
    )
    flow_names = {
        "search_all": "手淘搜索", "search_item": "手淘搜索-商品及其他",
        "search_video": "手淘搜索-短视频", "keyword_ad": "关键词推广", "crowd_ad": "人群推广",
        "recommend": "手淘推荐", "ad": "广告流量", "platform": "平台流量",
    }
    flow_hourly = []
    prev_fl_at = None
    prev_fl_scope = None
    previous_flow = {}
    prev_fl_at_by_item: dict[str, Any] = {}
    prev_fl_scope_by_item: dict[str, Any] = {}
    for hour, scope in flow_slots:
        observed = flow_scopes[scope]["observed_at"]
        batch_regressed = _observation_regressed(observed, prev_fl_at)
        current_flow: dict[str, dict[str, Any]] = {}
        for eid, row in flow_data.get(scope, {}).items():
            attrs = row["attrs"]
            iid = str(attrs.get("item_id") or eid.split(":")[0])
            item = current_flow.setdefault(iid, {
                "title": attrs.get("item_title") or iid, "observed_at": row.get("observed_at") or observed,
                "channels": {},
            })
            if not attrs.get("empty_response"):
                pid = str(attrs.get("pageId") or eid.split(":", 1)[-1])
                item["channels"][pid] = row
        items = {}
        next_previous_flow: dict[str, dict[str, Any]] = {}
        next_prev_fl_at = dict(prev_fl_at_by_item)
        next_prev_fl_scope = dict(prev_fl_scope_by_item)
        for iid in current_flow.keys() | previous_flow.keys():
            cur, prv = current_flow.get(iid, {}), previous_flow.get(iid, {})
            cur_at = cur.get("observed_at") or observed
            prev_at = prev_fl_at_by_item.get(iid) or (prv.get("observed_at") or prev_fl_at)
            prev_scope = prev_fl_scope_by_item.get(iid) or prev_fl_scope
            item_regressed = bool(
                cur and _observation_regressed(cur_at, prev_fl_at_by_item.get(iid))
            )
            window = _snapshot_window(
                target_date, scope, cur_at, prev_at, prev_scope,
            )
            cur_channels, prv_channels = cur.get("channels", {}), prv.get("channels", {})
            channels = []
            for pid in cur_channels.keys() | prv_channels.keys():
                c, p = cur_channels.get(pid), prv_channels.get(pid)
                attrs = (c or p)["attrs"]
                name = str(attrs.get("pageName") or pid)
                channels.append({
                    "pageId": pid, "pPageId": str(attrs.get("pPageId") or ""), "pageLevel": attrs.get("pageLevel"),
                    "pageName": name, "path": str(attrs.get("path") or name),
                    **_snapshot_measures(c, p, window, flow_fields),
                    "cum_uvRatio": _round((c or {}).get("uvRatio"), 4),
                    "cum_payRate": _round((c or {}).get("payRate"), 4),
                })
            channels.sort(key=lambda c: (c["path"].split(" > ")[0], -(c["cum_uv"] or 0), c["pageLevel"] or 9, c["pageId"]))
            by_name = {c["pageName"]: c for c in channels}
            empty = bool(cur) and not cur_channels
            empty_delta = empty and (window["starts_at_midnight"] or (prv and not prv_channels))
            summary = {
                key: {
                    f"{mode}_{field}": 0 if known_empty else by_name.get(name, {}).get(f"{mode}_{field}")
                    for mode, known_empty in (("cum", empty), ("delta", empty_delta))
                    for field in ("uv", "payByrCnt")
                }
                for key, name in flow_names.items()
            }
            items[iid] = {
                "item_id": iid, "title": (cur or prv)["title"], **window,
                "availability": "missing" if not cur else ("available" if cur_channels else "empty"),
                "summary": summary, "channels": channels,
            }
            if not batch_regressed and cur:
                if item_regressed:
                    if prv:
                        next_previous_flow[iid] = prv
                else:
                    next_previous_flow[iid] = cur
                    next_prev_fl_at[iid] = cur_at
                    next_prev_fl_scope[iid] = scope
        availability = _batch_availability(flow_scopes[scope], len(flow_data.get(scope, {})))
        if availability == "available" and not any(it["channels"] for it in current_flow.values()):
            availability = "empty"
        flow_hourly.append({
            "hour": hour, **_snapshot_window(target_date, scope, observed, prev_fl_at, prev_fl_scope),
            "job_slot": bool(flow_scopes[scope]["job_slot"]),
            "availability": availability,
            "items": items,
        })
        if not batch_regressed:
            previous_flow = next_previous_flow
            prev_fl_at_by_item = next_prev_fl_at
            prev_fl_scope_by_item = next_prev_fl_scope
            prev_fl_at, prev_fl_scope = observed, scope

    # --- 4. Unified per-link hourly operating board (combines rank + flow + keyword-ad campaigns) ---
    ad_by_scope_item = {}
    ad_unknown_mapping_by_scope = {}
    mappings_by_time = {}
    promo_index: PromoItemMapIndex | None = None
    mapping_times: list[str] = []
    for slot in ad_hourly:
        for campaign in slot["campaigns"]:
            if not campaign["channel"]:
                continue
            for value in (campaign["observed_at"], campaign["prev_snapshot_at"]):
                if value:
                    mapping_times.append(value)
    promo_max_at = _sqlite_max_timestamp(conn, mapping_times)
    for slot in ad_hourly:
        by_item = {}
        unknown_mapping = {"cumulative": set(), "delta": set()}
        keys = {(c["channel"], c["campaign_id"]) for c in slot["campaigns"]}
        ambiguous = _ambiguous_campaign_ids(keys)
        for campaign in slot["campaigns"]:
            channel = campaign["channel"]
            if not channel:
                continue
            key = (channel, campaign["campaign_id"])
            current_at = campaign["observed_at"]
            previous_at = campaign["prev_snapshot_at"] or current_at
            for observed_at in (current_at, previous_at):
                if observed_at not in mappings_by_time:
                    if promo_index is None:
                        promo_index = PromoItemMapIndex(
                            conn, active_shop, max_day=target_date, max_at=promo_max_at,
                        )
                    mappings_by_time[observed_at] = promo_index.mapping_for(target_date, observed_at)
            current_items = _mapped_campaign_items(mappings_by_time[current_at], key, ambiguous)
            previous_items = _mapped_campaign_items(mappings_by_time[previous_at], key, ambiguous)
            # A shop-level plan without an effective mapping cannot prove zero for any product,
            # unless the unmapped campaign itself has strictly zero spend and zero other metrics.
            if campaign["present"] and not current_items:
                if not _campaign_has_zero_impact(campaign, "cum", ad_fields):
                    unknown_mapping["cumulative"].add(channel)
                if not _campaign_has_zero_impact(campaign, "delta", ad_fields):
                    unknown_mapping["delta"].add(channel)
            if campaign["previous_present"] and not previous_items:
                if not _campaign_has_zero_impact(campaign, "delta", ad_fields):
                    unknown_mapping["delta"].add(channel)
            for iid in current_items | previous_items:
                by_item.setdefault(iid, {}).setdefault(channel, []).append({
                    **campaign,
                    "cum_unallocated": current_items != {iid},
                    "delta_unallocated": current_items != {iid} or previous_items != {iid},
                })
        ad_by_scope_item[slot["logical_slot"]] = by_item
        ad_unknown_mapping_by_scope[slot["logical_slot"]] = unknown_mapping

    grouped = _align_hourly_sources(item_hourly, ad_hourly, flow_hourly, all_snapshots=all_snapshots)
    all_hours = list(grouped)
    if not all_snapshots and all_hours:
        now_cn = datetime.now(CN)
        start_h = min(1, int(all_hours[0][:2]))
        end_h = int(all_hours[-1][:2])
        if target_date == now_cn.date().isoformat():
            end_h = max(end_h, now_cn.hour)
        all_hours = [f"{h:02d}:00" for h in range(start_h, end_h + 1)]

    source_availability = {}
    for index, name in enumerate(("rank", "ad", "flow")):
        available = [h for h in all_hours if grouped.get(h, (None, None, None))[index] is not None]
        source_availability[name] = {
            "first_hour": available[0] if available else None,
            "last_hour": available[-1] if available else None,
            "first_observed_at": grouped[available[0]][index]["observed_at"] if available else None,
            "last_observed_at": grouped[available[-1]][index]["observed_at"] if available else None,
            "missing_hours": [h for h in all_hours if h not in available],
            "partial_hours": [h for h in available if grouped[h][index]["availability"] == "partial"],
        }

    # Collect all known links & titles
    link_titles: dict[str, str] = {}
    link_rank_score: dict[str, float] = {}
    for r in _read_latest_qn_catalog(conn, active_shop):
        link_titles[r["item_id"]] = r["title"] or r["item_id"]
    for s in item_hourly:
        for it in s["items"]:
            link_titles[it["item_id"]] = it["title"] or link_titles.get(it["item_id"], it["item_id"])
            link_rank_score[it["item_id"]] = max(link_rank_score.get(it["item_id"], 0.0), float(it.get("cum_payAmt") or 0) * 100 + float(it.get("cum_itmUv") or 0))
    for s in flow_hourly:
        for iid, it in s["items"].items():
            link_titles[iid] = it["title"] or link_titles.get(iid, iid)
            link_rank_score.setdefault(iid, 0.0)
    for by_item in ad_by_scope_item.values():
        for iid in by_item:
            link_rank_score.setdefault(iid, 0.0)

    # Prioritize watched items at the top of link_hourly_board
    watched_order: dict[str, int] = {}
    watched_alias: dict[str, str] = {}
    watched_pict: dict[str, str] = {}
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
                watched_alias[iid] = r["alias"]
            if r["pict_url"]:
                watched_pict[iid] = r["pict_url"]
            if r["title"] and iid not in link_titles:
                link_titles[iid] = r["title"]
            link_rank_score.setdefault(iid, 0.0)
    except sqlite3.OperationalError:
        pass

    ordered_links = sorted(
        link_rank_score.keys(),
        key=lambda iid: (0 if iid in watched_order else 1, watched_order.get(iid, 999999), -link_rank_score[iid], iid),
    )
    link_hourly_board: list[dict[str, Any]] = []
    item_keys = {
        "pay_amt": "payAmt", "uv": "itmUv", "pay_units": "payItmCnt", "pay_buyers": "payByrCnt",
        "cart_cnt": "itemCartCnt", "collect_cnt": "itemCltByrCnt",
    }
    flow_keys = {
        "search": "search_all", "search_item": "search_item", "search_video": "search_video",
        "ztc_flow": "keyword_ad", "crowd_flow": "crowd_ad",
    }
    ad_keys = {"attributed": "gmv", "orders": "ad_orders"}
    for iid in ordered_links:
        rows_out = []
        market_rank_by_hour: dict[str, dict[str, Any]] = {}
        for hr in all_hours:
            slot = grouped.get(hr, (None, None, None))[0]
            record = None
            candidates: list[str] = []
            if slot:
                slot_scope = str(slot.get("logical_slot") or "")
                if slot_scope:
                    candidates.append(slot_scope)
                candidates.extend(str(scope) for scope in slot.get("related_slots") or [])
                slot_rec = next((it for it in slot["items"] if it["item_id"] == iid), None)
                if slot_rec is not None:
                    rec_scope = str(slot_rec.get("logical_slot") or "")
                    if rec_scope:
                        candidates.append(rec_scope)
            for scope in candidates:
                if scope and scope in market_rank_data:
                    record = market_rank_data[scope].get(iid)
                    if record is not None:
                        break
            if record is None:
                market_rank_by_hour[hr] = {
                    "status": "missing", "rank": None, "cate_name": "",
                    "update_time": "", "error": "",
                }
                continue
            attrs = record.get("attrs") or {}
            rank_value = record.get("cate_rank")
            mr_status = str(
                attrs.get("status") or ("ranked" if rank_value is not None else "missing")
            ).strip().lower() or "missing"
            mr_rank = None
            if mr_status == "ranked" and rank_value is not None:
                try:
                    mr_rank = int(round(float(rank_value)))
                except (TypeError, ValueError):
                    mr_rank = None
            market_rank_by_hour[hr] = {
                "status": mr_status,
                "rank": mr_rank,
                "cate_name": str(attrs.get("cate_name") or ""),
                "update_time": str(attrs.get("updateTime") or attrs.get("update_time") or ""),
                "error": str(attrs.get("error") or ""),
            }
        for hour_index, hr in enumerate(all_hours):
            it_slot, ad_slot, fl_slot = grouped.get(hr, (None, None, None))
            it_rec = next((it for it in it_slot["items"] if it["item_id"] == iid), None) if it_slot else None
            fl_rec = fl_slot["items"].get(iid) if fl_slot else None
            ad_channels = ad_by_scope_item.get(ad_slot["logical_slot"], {}).get(iid, {}) if ad_slot else {}
            unknown_mapping = ad_unknown_mapping_by_scope[ad_slot["logical_slot"]] if ad_slot else {}
            if not (it_rec or fl_rec or ad_channels) and (all_snapshots or iid not in watched_order):
                continue

            rank_timing = it_rec
            flow_timing = fl_rec
            timings = {
                "rank": rank_timing, "ad": ad_slot, "flow": flow_timing,
            }
            present_rank = it_rec and it_rec["present"]
            present_flow = fl_rec and fl_rec["availability"] != "missing"
            missing = not (present_rank or present_flow or any(
                c["present"] for camps in ad_channels.values() for c in camps
            ))
            coverage = {
                "rank": "available" if present_rank else "missing",
                "flow": fl_rec["availability"] if fl_rec else "missing",
                "ad": ad_slot["availability"] if ad_slot else "missing",
            }
            ad_channel_windows = {}
            for channel, camps in ad_channels.items():
                # Cumulative channel metrics need only a common observation cutoff.
                # Delta metrics still require a common full window; their measures are
                # already emptied by _aggregate_measures when those windows differ.
                observed = {c["observed_at"] for c in camps}
                windows = {(c["prev_snapshot_at"], c["observed_at"]): c for c in camps}
                if len(observed) != 1:
                    ad_channel_windows[channel] = None
                elif len(windows) == 1:
                    ad_channel_windows[channel] = {
                        field: next(iter(windows.values()))[field]
                        for field in ("window", "span_hours", "observed_at", "prev_snapshot_at",
                                      "logical_slot", "prev_logical_slot")
                    }
                else:
                    sample = camps[0]
                    ad_channel_windows[channel] = {
                        "window": None,
                        "span_hours": None,
                        "observed_at": sample["observed_at"],
                        "prev_snapshot_at": None,
                        "logical_slot": sample["logical_slot"],
                        "prev_logical_slot": None,
                    }
            row = {
                "hour": hr, "missing": missing,
                **{f"{name}_window": timing["window"] if timing else None for name, timing in timings.items()},
                **{f"{name}_span_hours": timing["span_hours"] if timing else None for name, timing in timings.items()},
                "span_hours": max((t["span_hours"] for t in timings.values()
                                   if t and t["span_hours"] is not None), default=None),
                "source_availability": coverage,
                "source_observations": {
                    name: {field: timing[field] for field in ("logical_slot", "prev_logical_slot", "observed_at", "prev_snapshot_at")}
                    if timing else None for name, timing in timings.items()
                },
                "ad_channel_windows": ad_channel_windows,
                "ad_unallocated_channels": {
                    name: sorted(unknown_mapping.get(name, set()) | {
                        channel for channel, camps in ad_channels.items()
                        if any(c[f"{mode}_unallocated"] for c in camps)
                    })
                    for name, mode in (("cumulative", "cum"), ("delta", "delta"))
                },
            }
            mr = market_rank_by_hour.get(hr) or {
                "status": "missing", "rank": None, "cate_name": "",
                "update_time": "", "error": "",
            }
            mr_rank = mr["rank"] if mr["status"] == "ranked" else None
            prev_mr = market_rank_by_hour.get(all_hours[hour_index - 1]) if hour_index > 0 else None
            prev_rank = None
            if prev_mr and prev_mr.get("status") == "ranked" and prev_mr.get("rank") is not None:
                prev_rank = int(prev_mr["rank"])
            row.update({
                "market_rank": mr_rank,
                "market_rank_status": mr["status"],
                "market_rank_delta": (
                    prev_rank - mr_rank if prev_rank is not None and mr_rank is not None else None
                ),
                "market_rank_cate_name": mr["cate_name"],
                "market_rank_update_time": mr["update_time"],
                "market_rank_error": mr["error"],
            })
            if ad_channel_windows and all(window is not None for window in ad_channel_windows.values()):
                windows = list(ad_channel_windows.values())
                row["ad_window"] = " / ".join(dict.fromkeys(window["window"] for window in windows if window["window"])) or None
                row["ad_span_hours"] = max((w["span_hours"] for w in windows if w["span_hours"] is not None), default=None)
                row["span_hours"] = max((row[f"{name}_span_hours"] for name in timings
                                         if row[f"{name}_span_hours"] is not None), default=None)
            for mode, name in (("cum", "cumulative"), ("delta", "delta")):
                metrics = {key: (it_rec or {}).get(f"{mode}_{field}") for key, field in item_keys.items()}
                summary = fl_rec["summary"] if fl_rec else {}
                for key, field in flow_keys.items():
                    values = summary.get(field, {})
                    metrics[f"{key}_uv"] = values.get(f"{mode}_uv")
                    metrics[f"{key}_pay_buyers"] = values.get(f"{mode}_payByrCnt")
                for channel in ("ztc", "crowd", "site"):
                    # A disappeared row still identifies the participating channel, but cannot be valued.
                    camps = ad_channels.get(channel, [])
                    site_missing = channel == "site" and ad_slot and (
                        ad_slot["site_missing"] or (mode == "delta" and ad_slot["prev_site_missing"])
                    )
                    complete = ad_slot and not site_missing and ad_slot["batch_availability"] != "partial" and (
                        mode == "cum" or ad_slot["prev_availability"] != "partial"
                    )
                    unallocated = channel in row["ad_unallocated_channels"][name]
                    metrics[f"{channel}_active"] = True if camps or unallocated else (False if complete else None)
                    resolved = complete and camps and not unallocated
                    sums = _aggregate_measures(camps, mode, ad_fields, require_same_window=(mode == "delta")) if resolved else {}
                    metrics.update({f"{channel}_{ad_keys.get(key, key)}": sums.get(key) for key in ad_fields})
                    metrics[f"{channel}_roi"] = round_roi(sums.get("attributed"), sums.get("spend"))
                row[name] = metrics
            rows_out.append(row)
        if rows_out or iid in watched_order:
            link_hourly_board.append({
                "item_id": iid,
                "title": link_titles.get(iid, iid),
                "alias": watched_alias.get(iid, ""),
                "pict_url": watched_pict.get(iid, ""),
                "watched": iid in watched_order,
                "ztc_campaign_count": len({
                    c["campaign_id"] for by_item in ad_by_scope_item.values()
                    for c in by_item.get(iid, {}).get("ztc", ())
                }),
                "rows": rows_out,
            })

    return {
        "shop": active_shop,
        "report_date": target_date,
        "requested_report_date": report_date,
        "available_dates": available_dates,
        "all_snapshots": bool(all_snapshots),
        "max_delay_minutes": max_delay_minutes,
        "link_hourly_board": link_hourly_board,
        "ad_hourly": ad_hourly,
        "item_hourly": item_hourly,
        "flow_hourly": flow_hourly,
        "source_availability": source_availability,
        "warnings": [
            "各来源增量按实际观测区间减去上一个有效快照；当日首个快照覆盖 00:00 至该快照。缺整点、丢行或缺字段可导致空值。",
            "已知负修订保留原符号。共享广告计划在缺少商品级分摊依据时保留计划级数据，商品级对应渠道指标留空。",
            "口径对照：访客/支付人数/加购/收藏来自生意参谋实时商品榜；搜索访客/搜索成交来自生意参谋单品实时流量来源（手淘搜索=商品及其他+短视频）；直通车花费/直通车加购/点击/成交笔数来自万相台「关键词推广」关联计划实时报表，直通车访客/直通车支付人数优先取生意参谋「关键词推广」来源 UV 与支付买家数。",
        ],
    }
