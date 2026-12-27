"""A/B 测试记录管理与时段效果对比引擎。

支持：
- 记录每次运营改动（换主图、改标题、调价、详情页、投流策略等）及其起止时间；
- 基于本地整点累计快照，精确计算测试时段表现，并与：
  1. 相邻前一时段（改动前等长相邻时段）
  2. 昨日同时段（消除日内波峰波谷周期影响）
  进行全维度指标对比（访客、转化、加购、收藏、手淘搜索、投流点击率/花费/直接成交/ROI）及逐小时趋势对照。
- 严格遵守口径规范：缺失整点返回 None，绝不填 0；转化率/点击率/ROI 均由时段聚合分子分母重算。
"""
from __future__ import annotations

from datetime import datetime, timedelta
from pathlib import Path
import sqlite3
from typing import Any
import uuid

from .db import write_connection
from . import _base_query as _bq
from . import query as mq
from .config import CN
from .report_metrics import calculate_paid_metrics, round_roi
from .schema import ensure_miao_schema

CHANGE_TYPES = ("主图", "标题", "详情页", "价格/促销", "投流策略", "SKU/活动", "其他")
VALID_STATUSES = ("running", "completed")
VALID_VERDICTS = ("pending", "positive", "neutral", "negative")

# Additive base metrics aggregated via cum(end) - cum(start)
_ITEM_ADDITIVE_KEYS = (
    "uv",
    "pay_amt",
    "pay_buyers",
    "pay_units",
    "cart_cnt",
    "collect_cnt",
    "search_uv",
    "search_item_uv",
    "search_pay_buyers",
    "search_item_pay_buyers",
)

_CHANNEL_ADDITIVE_SUFFIXES = (
    "spend",
    "impressions",
    "clicks",
    "gmv",
    "dir_orders",
    "ad_orders",
    "carts",
    "collects",
)

_AD_CHANNELS = ("ztc", "crowd", "site", "video")


def _safe_div(num: float | None, den: float | None) -> float | None:
    if num is None or den is None or den == 0:
        return None
    return num / den


def _round(val: float | None, digits: int = 2) -> float | None:
    if val is None:
        return None
    return round(float(val), digits)


def normalize_hour_iso(raw: str | None) -> str:
    """Normalize a datetime string to 'YYYY-MM-DDTHH:00' (supports 'YYYY-MM-DD 24:00')."""
    text = str(raw or "").strip()
    if not text:
        return ""
    text = text.replace(" ", "T")
    # Handle explicit 24:00 -> next day 00:00
    if len(text) >= 16 and text[11:16] == "24:00":
        base_day = datetime.strptime(text[:10], "%Y-%m-%d")
        nxt = base_day + timedelta(days=1)
        return nxt.strftime("%Y-%m-%dT00:00")
    if len(text) == 10:
        dt = datetime.strptime(text, "%Y-%m-%d")
        return dt.strftime("%Y-%m-%dT00:00")
    # Strip timezone suffix if present
    clean = text[:16]
    dt = datetime.strptime(clean, "%Y-%m-%dT%H:%M")
    return dt.strftime("%Y-%m-%dT%H:00")


def _parse_hour_dt(iso_str: str) -> datetime:
    norm = normalize_hour_iso(iso_str)
    if not norm:
        raise ValueError("时间不能为空")
    return datetime.strptime(norm, "%Y-%m-%dT%H:%M")


def _format_window_label(start_dt: datetime, end_dt: datetime) -> str:
    s_day = start_dt.strftime("%m-%d")
    s_hm = start_dt.strftime("%H:%M")
    if end_dt.hour == 0 and end_dt.minute == 0 and end_dt > start_dt:
        prev_day = (end_dt - timedelta(days=1)).strftime("%m-%d")
        if prev_day == s_day:
            return f"{s_day} {s_hm} ~ 24:00"
        return f"{s_day} {s_hm} ~ {prev_day} 24:00"
    e_day = end_dt.strftime("%m-%d")
    e_hm = end_dt.strftime("%H:%M")
    if s_day == e_day:
        return f"{s_day} {s_hm} ~ {e_hm}"
    return f"{s_day} {s_hm} ~ {e_day} {e_hm}"


def _resolve_shop(conn: sqlite3.Connection, shop: str | None) -> str:
    if shop and shop.strip():
        return shop.strip()
    return _bq._default_shop(conn, None)


def _load_item_meta(conn: sqlite3.Connection, shop: str) -> dict[str, dict[str, str]]:
    meta: dict[str, dict[str, str]] = {}
    try:
        for r in conn.execute("SELECT item_id, title FROM latest_qn_catalog WHERE shop = ?", (shop,)):
            iid = str(r["item_id"] or "")
            if iid:
                meta[iid] = {"title": str(r["title"] or iid), "alias": "", "pict_url": ""}
    except sqlite3.OperationalError:
        pass
    try:
        for r in conn.execute(
            "SELECT item_id, alias, title, pict_url FROM watched_items WHERE shop = ?",
            (shop,),
        ):
            iid = str(r["item_id"] or "")
            if not iid:
                continue
            cur = meta.setdefault(iid, {"title": iid, "alias": "", "pict_url": ""})
            if r["title"]:
                cur["title"] = str(r["title"])
            if r["alias"]:
                cur["alias"] = str(r["alias"])
            if r["pict_url"]:
                cur["pict_url"] = str(r["pict_url"])
    except sqlite3.OperationalError:
        pass
    return meta


def list_ab_tests(
    conn: sqlite3.Connection,
    shop: str | None = None,
    item_id: str | None = None,
    status: str | None = None,
) -> dict[str, Any]:
    active_shop = _resolve_shop(conn, shop)
    item_meta = _load_item_meta(conn, active_shop)

    clauses = ["shop = ?"]
    params: list[Any] = [active_shop]
    if item_id and item_id.strip():
        clauses.append("item_id = ?")
        params.append(item_id.strip())
    if status and status.strip() in VALID_STATUSES:
        clauses.append("status = ?")
        params.append(status.strip())

    rows: list[dict[str, Any]] = []
    try:
        sql = f"""
            SELECT test_id, shop, item_id, name, change_type, start_at, end_at,
                   status, verdict, note, conclusion, created_at, updated_at
            FROM ab_tests
            WHERE {' AND '.join(clauses)}
            ORDER BY CASE WHEN status = 'running' THEN 0 ELSE 1 END, start_at DESC, created_at DESC
        """
        for r in conn.execute(sql, params):
            iid = str(r["item_id"])
            im = item_meta.get(iid, {})
            start_at = str(r["start_at"])
            end_at = str(r["end_at"] or "")
            window_label = ""
            duration_hours: int | None = None
            try:
                sdt = _parse_hour_dt(start_at)
                if end_at:
                    edt = _parse_hour_dt(end_at)
                    window_label = _format_window_label(sdt, edt)
                    duration_hours = max(0, int(round((edt - sdt).total_seconds() / 3600)))
                else:
                    window_label = f"{sdt.strftime('%m-%d %H:%M')} ~ 进行中"
            except ValueError:
                window_label = f"{start_at} ~ {end_at or '进行中'}"
            rows.append({
                "test_id": str(r["test_id"]),
                "shop": str(r["shop"]),
                "item_id": iid,
                "item_title": im.get("title") or iid,
                "item_alias": im.get("alias") or "",
                "item_pict_url": im.get("pict_url") or "",
                "name": str(r["name"]),
                "change_type": str(r["change_type"] or "主图"),
                "start_at": start_at,
                "end_at": end_at,
                "window_label": window_label,
                "duration_hours": duration_hours,
                "status": str(r["status"]),
                "verdict": str(r["verdict"]),
                "note": str(r["note"] or ""),
                "conclusion": str(r["conclusion"] or ""),
                "created_at": str(r["created_at"]),
                "updated_at": str(r["updated_at"]),
            })
    except sqlite3.OperationalError:
        rows = []

    watched = _bq.list_watched_items(conn, active_shop).get("items") or []
    return {
        "shop": active_shop,
        "tests": rows,
        "watched_items": watched,
        "change_types": list(CHANGE_TYPES),
    }


def save_ab_test(db_path: Path, payload: dict[str, Any]) -> dict[str, Any]:
    """Create or update an A/B test record."""
    item_id = str(payload.get("item_id") or "").strip()
    name = str(payload.get("name") or "").strip()
    if not item_id:
        raise ValueError("请选择或填写测试商品 ID")
    if not name:
        raise ValueError("请填写测试名称（如：更换清凉场景主图 v2）")

    start_at = normalize_hour_iso(payload.get("start_at"))
    if not start_at:
        raise ValueError("请填写测试开始时间")
    end_at = normalize_hour_iso(payload.get("end_at"))
    sdt = _parse_hour_dt(start_at)
    if end_at:
        edt = _parse_hour_dt(end_at)
        if edt <= sdt:
            raise ValueError("结束时间必须晚于开始时间")
        if (edt - sdt).total_seconds() > 7 * 24 * 3600:
            raise ValueError("单次 A/B 测试时长上限为 7 天（168 小时）")

    change_type = str(payload.get("change_type") or "主图").strip() or "主图"
    status = str(payload.get("status") or ("completed" if end_at else "running")).strip()
    if status not in VALID_STATUSES:
        status = "completed" if end_at else "running"
    verdict = str(payload.get("verdict") or "pending").strip()
    if verdict not in VALID_VERDICTS:
        verdict = "pending"
    note = str(payload.get("note") or "").strip()
    conclusion = str(payload.get("conclusion") or "").strip()

    now_iso = datetime.now(CN).isoformat(timespec="seconds")
    test_id = str(payload.get("test_id") or "").strip() or f"ab_{uuid.uuid4().hex[:12]}"

    with write_connection(db_path) as conn:
        conn.row_factory = sqlite3.Row
        ensure_miao_schema(conn)
        shop = _resolve_shop(conn, payload.get("shop"))
        existing = conn.execute("SELECT test_id, created_at FROM ab_tests WHERE test_id = ?", (test_id,)).fetchone()
        if existing:
            conn.execute(
                """
                UPDATE ab_tests
                SET shop = ?, item_id = ?, name = ?, change_type = ?, start_at = ?, end_at = ?,
                    status = ?, verdict = ?, note = ?, conclusion = ?, updated_at = ?
                WHERE test_id = ?
                """,
                (shop, item_id, name, change_type, start_at, end_at, status, verdict, note, conclusion, now_iso, test_id),
            )
            created_at = str(existing["created_at"])
        else:
            conn.execute(
                """
                INSERT INTO ab_tests
                (test_id, shop, item_id, name, change_type, start_at, end_at, status, verdict, note, conclusion, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (test_id, shop, item_id, name, change_type, start_at, end_at, status, verdict, note, conclusion, now_iso, now_iso),
            )
            created_at = now_iso

    return {
        "test_id": test_id,
        "shop": shop,
        "item_id": item_id,
        "name": name,
        "change_type": change_type,
        "start_at": start_at,
        "end_at": end_at,
        "status": status,
        "verdict": verdict,
        "note": note,
        "conclusion": conclusion,
        "created_at": created_at,
        "updated_at": now_iso,
    }


def update_ab_test_verdict(
    db_path: Path,
    test_id: str,
    *,
    status: str | None = None,
    verdict: str | None = None,
    conclusion: str | None = None,
    end_at: str | None = None,
) -> dict[str, Any]:
    tid = str(test_id or "").strip()
    if not tid:
        raise ValueError("缺少 test_id")
    now_iso = datetime.now(CN).isoformat(timespec="seconds")
    with write_connection(db_path) as conn:
        conn.row_factory = sqlite3.Row
        ensure_miao_schema(conn)
        row = conn.execute("SELECT * FROM ab_tests WHERE test_id = ?", (tid,)).fetchone()
        if not row:
            raise FileNotFoundError(f"未找到测试记录：{tid}")
        new_status = status if (status in VALID_STATUSES) else str(row["status"])
        new_verdict = verdict if (verdict in VALID_VERDICTS) else str(row["verdict"])
        new_conclusion = str(conclusion).strip() if conclusion is not None else str(row["conclusion"] or "")
        new_end_at = str(row["end_at"] or "")
        if end_at is not None:
            new_end_at = normalize_hour_iso(end_at)
            if new_end_at:
                sdt = _parse_hour_dt(str(row["start_at"]))
                edt = _parse_hour_dt(new_end_at)
                if edt <= sdt:
                    raise ValueError("结束时间必须晚于开始时间")
        conn.execute(
            """
            UPDATE ab_tests
            SET status = ?, verdict = ?, conclusion = ?, end_at = ?, updated_at = ?
            WHERE test_id = ?
            """,
            (new_status, new_verdict, new_conclusion, new_end_at, now_iso, tid),
        )
        updated = conn.execute("SELECT * FROM ab_tests WHERE test_id = ?", (tid,)).fetchone()
        return dict(updated)


def delete_ab_test(db_path: Path, test_id: str) -> None:
    tid = str(test_id or "").strip()
    if not tid:
        raise ValueError("缺少 test_id")
    with write_connection(db_path) as conn:
        ensure_miao_schema(conn)
        conn.execute("DELETE FROM ab_tests WHERE test_id = ?", (tid,))


# ---------------------------------------------------------------------------
# Window metrics & comparison computation
# ---------------------------------------------------------------------------

def _split_day_segments(start_dt: datetime, end_dt: datetime) -> list[tuple[str, int, int]]:
    """Split [start_dt, end_dt) into (YYYY-MM-DD, start_hour, end_hour) segments with 0 <= start_hour < end_hour <= 24."""
    segs: list[tuple[str, int, int]] = []
    cur = start_dt
    while cur < end_dt:
        day_str = cur.strftime("%Y-%m-%d")
        next_midnight = (cur.replace(hour=0, minute=0, second=0, microsecond=0)) + timedelta(days=1)
        seg_end = min(end_dt, next_midnight)
        h1 = cur.hour
        h2 = 24 if seg_end == next_midnight else seg_end.hour
        if h2 > h1:
            segs.append((day_str, h1, h2))
        cur = seg_end
    return segs


def _find_latest_snapshot_dt(conn: sqlite3.Connection, shop: str, after_dt: datetime) -> datetime | None:
    """Find the latest hourly snapshot datetime (>= after_dt) available for the shop."""
    min_date = after_dt.strftime("%Y-%m-%d")
    candidates: list[str] = []
    for sql in (
        "SELECT MAX(scope) AS ts FROM warehouse_batch WHERE shop = ? AND dataset IN ('sycm.live_item_overview', 'sycm.live_item_flow', 'alimama.live_campaigns') AND report_date >= ?",
        "SELECT MAX(snapshot_at) AS ts FROM live_item_batch WHERE shop_name = ? AND report_date >= ?",
    ):
        try:
            row = conn.execute(sql, (shop, min_date)).fetchone()
            if row and row["ts"]:
                candidates.append(str(row["ts"]))
        except sqlite3.OperationalError:
            pass
    best: datetime | None = None
    for ts in candidates:
        try:
            dt = _parse_hour_dt(ts)
            if best is None or dt > best:
                best = dt
        except ValueError:
            continue
    return best


def _extract_item_hourly_rows(
    hourly_cache: dict[str, dict[str, Any]],
    conn: sqlite3.Connection,
    shop: str,
    day_str: str,
    item_id: str,
) -> dict[int, dict[str, Any]]:
    """Return {hour_int: row_dict} (non-missing rows only) for item_id on day_str."""
    if day_str not in hourly_cache:
        hourly_cache[day_str] = mq.get_hourly_live(
            conn, shop, day_str, all_snapshots=False, max_delay_minutes=20
        )
    data = hourly_cache[day_str]
    if data.get("report_date") != day_str:
        return {}
    board = data.get("link_hourly_board") or []
    rec = next((x for x in board if str(x.get("item_id")) == item_id), None)
    if not rec:
        return {}
    out: dict[int, dict[str, Any]] = {}
    for row in rec.get("rows") or []:
        if row.get("missing"):
            continue
        hr = str(row.get("hour") or "")
        if len(hr) >= 2 and hr[:2].isdigit():
            out[int(hr[:2])] = row
    return out


def _empty_metrics_dict() -> dict[str, float | None]:
    keys = [
        *_ITEM_ADDITIVE_KEYS,
        "pay_rate", "cart_rate", "collect_rate", "aov", "search_item_pay_rate",
        "ad_spend", "ad_impressions", "ad_clicks", "ad_ctr", "ad_cpc",
        "ad_gmv", "ad_roi", "ad_dir_orders", "ad_orders", "ad_carts", "ad_collects", "ad_cart_rate",
    ]
    for ch in _AD_CHANNELS:
        for suf in _CHANNEL_ADDITIVE_SUFFIXES:
            keys.append(f"{ch}_{suf}")
        keys.extend([f"{ch}_ctr", f"{ch}_cpc", f"{ch}_roi"])
    return {k: None for k in keys}


def _finalize_derived_metrics(m: dict[str, float | None]) -> dict[str, float | None]:
    """Compute aggregate ad totals and all ratio metrics from summed numerators/denominators."""
    paid = calculate_paid_metrics(m)
    m["ad_roi"] = paid["roi"]
    for ch in _AD_CHANNELS:
        m[f"{ch}_roi"] = round_roi(m.get(f"{ch}_gmv"), m.get(f"{ch}_spend"))

    # Aggregate ad channels (ztc + crowd + site)
    for suf in _CHANNEL_ADDITIVE_SUFFIXES:
        vals = [m.get(f"{ch}_{suf}") for ch in _AD_CHANNELS if m.get(f"{ch}_{suf}") is not None]
        if vals:
            total = sum(vals)
            m[f"ad_{suf}"] = _round(total, 2) if suf in ("spend", "gmv") else int(round(total))
        else:
            m[f"ad_{suf}"] = None

    # Round base item metrics
    for k in _ITEM_ADDITIVE_KEYS:
        if m.get(k) is not None:
            m[k] = _round(m[k], 2) if k == "pay_amt" else int(round(m[k]))
    for ch in _AD_CHANNELS:
        for suf in _CHANNEL_ADDITIVE_SUFFIXES:
            k = f"{ch}_{suf}"
            if m.get(k) is not None:
                m[k] = _round(m[k], 2) if suf in ("spend", "gmv") else int(round(m[k]))

    # Ratio metrics
    m["pay_rate"] = _round(_safe_div(m["pay_buyers"], m["uv"]), 4)
    m["cart_rate"] = _round(_safe_div(m["cart_cnt"], m["uv"]), 4)
    m["collect_rate"] = _round(_safe_div(m["collect_cnt"], m["uv"]), 4)
    m["aov"] = _round(_safe_div(m["pay_amt"], m["pay_buyers"]), 2)
    m["search_item_pay_rate"] = _round(_safe_div(m["search_item_pay_buyers"], m["search_item_uv"]), 4)

    m["ad_ctr"] = _round(_safe_div(m["ad_clicks"], m["ad_impressions"]), 4)
    m["ad_cpc"] = _round(_safe_div(m["ad_spend"], m["ad_clicks"]), 2)
    m["ad_cart_rate"] = _round(_safe_div(m["ad_carts"], m["ad_clicks"]), 4)

    for ch in _AD_CHANNELS:
        m[f"{ch}_ctr"] = _round(_safe_div(m[f"{ch}_clicks"], m[f"{ch}_impressions"]), 4)
        m[f"{ch}_cpc"] = _round(_safe_div(m[f"{ch}_spend"], m[f"{ch}_clicks"]), 2)
    return m


def _compute_per_hour_metrics(totals: dict[str, float | None], covered_hours: int) -> dict[str, float | None]:
    if covered_hours <= 0:
        return _empty_metrics_dict()
    out = dict(totals)
    additive_keys = [
        *_ITEM_ADDITIVE_KEYS,
        *(f"ad_{s}" for s in _CHANNEL_ADDITIVE_SUFFIXES),
        *(f"{ch}_{s}" for ch in _AD_CHANNELS for s in _CHANNEL_ADDITIVE_SUFFIXES),
    ]
    for k in additive_keys:
        if out.get(k) is not None:
            out[k] = _round(float(out[k]) / covered_hours, 2)
    return out


def _compute_window_stats(
    hourly_cache: dict[str, dict[str, Any]],
    conn: sqlite3.Connection,
    shop: str,
    item_id: str,
    start_dt: datetime,
    end_dt: datetime,
) -> dict[str, Any]:
    """Compute exact window metrics over [start_dt, end_dt) using per-day cumulative snapshots."""
    planned_hours = max(0, int(round((end_dt - start_dt).total_seconds() / 3600)))
    segments = _split_day_segments(start_dt, end_dt)

    all_add_keys = [
        *_ITEM_ADDITIVE_KEYS,
        *(f"{ch}_{suf}" for ch in _AD_CHANNELS for suf in _CHANNEL_ADDITIVE_SUFFIXES),
    ]
    sums: dict[str, float] = {}
    has_key: set[str] = set()
    unknown_keys: set[str] = set()
    covered_hours = 0
    segment_notes: list[str] = []

    for day_str, h1, h2 in segments:
        day_rows = _extract_item_hourly_rows(hourly_cache, conn, shop, day_str, item_id)
        if not day_rows:
            segment_notes.append(f"{day_str[5:]} {h1:02d}:00~{h2:02d}:00 无快照")
            continue

        avail_hours = sorted(day_rows.keys())
        # Pick end slot: exact h2 if present, else latest available slot in (h1, h2]
        end_candidates = [h for h in avail_hours if h1 < h <= h2]
        if not end_candidates:
            segment_notes.append(f"{day_str[5:]} {h1:02d}:00~{h2:02d}:00 无快照")
            continue
        end_h = end_candidates[-1]

        if h1 == 0:
            start_h = 0
            start_cum: dict[str, Any] = {}
        else:
            # Need start boundary snapshot at h1 (or earliest available slot in [h1, end_h))
            start_candidates = [h for h in avail_hours if h1 <= h < end_h]
            if not start_candidates:
                segment_notes.append(f"{day_str[5:]} 缺少 {h1:02d}:00 起始快照")
                continue
            start_h = start_candidates[0]
            start_cum = day_rows[start_h].get("cumulative") or {}

        end_cum = day_rows[end_h].get("cumulative") or {}
        seg_cov = end_h - start_h
        if seg_cov <= 0:
            continue
        covered_hours += seg_cov
        if start_h != h1 or end_h != h2:
            segment_notes.append(f"{day_str[5:]} 实际覆盖 {start_h:02d}:00~{end_h:02d}:00（{seg_cov}h/{h2 - h1}h）")

        for k in all_add_keys:
            ev = end_cum.get(k)
            if ev is None:
                continue
            if start_h == 0:
                sv = 0.0
            else:
                sv = start_cum.get(k)
                if sv is None:
                    channel = k.split("_", 1)[0]
                    if channel in _AD_CHANNELS and start_cum.get(f"{channel}_active") is False:
                        # An explicitly inactive ad channel had zero cumulative spend at start_h.
                        sv = 0.0
                    else:
                        # A null start value (missing source or over-deducted supplement)
                        # cannot be treated as zero in the cumulative difference.
                        unknown_keys.add(k)
                        continue
            sums[k] = sums.get(k, 0.0) + (float(ev) - float(sv))
            has_key.add(k)

    metrics = _empty_metrics_dict()
    for k in has_key:
        if k not in unknown_keys:
            metrics[k] = sums[k]
    _finalize_derived_metrics(metrics)

    per_hour = _compute_per_hour_metrics(metrics, covered_hours)
    return {
        "start_at": start_dt.strftime("%Y-%m-%dT%H:00"),
        "end_at": end_dt.strftime("%Y-%m-%dT%H:00"),
        "label": _format_window_label(start_dt, end_dt),
        "planned_hours": planned_hours,
        "covered_hours": covered_hours,
        "partial": 0 < covered_hours < planned_hours,
        "missing": covered_hours == 0,
        "notes": segment_notes,
        "totals": metrics,
        "per_hour": per_hour,
    }


_RATE_METRICS = {
    "pay_rate", "cart_rate", "collect_rate", "search_item_pay_rate",
    "ad_ctr", "ad_cart_rate", "ztc_ctr", "crowd_ctr", "site_ctr",
}


def _compute_comparison_map(
    cur_metrics: dict[str, float | None],
    base_metrics: dict[str, float | None],
) -> dict[str, dict[str, float | None]]:
    out: dict[str, dict[str, float | None]] = {}
    for k, cv in cur_metrics.items():
        bv = base_metrics.get(k)
        if cv is None or bv is None:
            out[k] = {"diff": None, "pct": None, "pp": None}
            continue
        diff = float(cv) - float(bv)
        if k in _RATE_METRICS:
            out[k] = {
                "diff": _round(diff, 4),
                "pct": _round(diff / bv, 4) if bv > 0 else None,
                "pp": _round(diff * 100, 2),
            }
        else:
            out[k] = {
                "diff": _round(diff, 2),
                "pct": _round(diff / bv, 4) if bv > 0 else None,
                "pp": None,
            }
    return out


def _extract_slot_metrics(
    hourly_cache: dict[str, dict[str, Any]],
    conn: sqlite3.Connection,
    shop: str,
    day_str: str,
    item_id: str,
    hr_int: int,
) -> dict[str, float | None]:
    if hr_int < 1 or hr_int > 23:
        return {}
    day_rows = _extract_item_hourly_rows(hourly_cache, conn, shop, day_str, item_id)
    row = day_rows.get(hr_int)
    if not row:
        return {}
    # Guard against multi-hour cumulative jumps being plotted as a single-hour delta
    # (e.g. if the first snapshot of the day is at 17:00, its delta is 00:00->17:00 = 17h).
    span = row.get("span_hours")
    if hr_int > 1 and (span is None or float(span) > 1.6):
        return {}
    d = row.get("delta") or {}
    ad_spend = ad_imp = ad_clk = ad_dir = None
    for ch in _AD_CHANNELS:
        sp = d.get(f"{ch}_spend")
        im = d.get(f"{ch}_impressions")
        cl = d.get(f"{ch}_clicks")
        dr = d.get(f"{ch}_dir_orders")
        if sp is not None:
            ad_spend = (ad_spend or 0.0) + float(sp)
        if im is not None:
            ad_imp = (ad_imp or 0.0) + float(im)
        if cl is not None:
            ad_clk = (ad_clk or 0.0) + float(cl)
        if dr is not None:
            ad_dir = (ad_dir or 0.0) + float(dr)
    uv = d.get("uv")
    pay_byr = d.get("pay_buyers")
    cart_cnt = d.get("cart_cnt")
    return {
        "uv": uv,
        "pay_amt": d.get("pay_amt"),
        "pay_buyers": pay_byr,
        "pay_units": d.get("pay_units"),
        "pay_rate": _round(_safe_div(pay_byr, uv), 4),
        "cart_cnt": cart_cnt,
        "cart_rate": _round(_safe_div(cart_cnt, uv), 4),
        "search_item_uv": d.get("search_item_uv"),
        "search_item_pay_buyers": d.get("search_item_pay_buyers"),
        "ad_spend": _round(ad_spend, 2) if ad_spend is not None else None,
        "ad_clicks": int(round(ad_clk)) if ad_clk is not None else None,
        "ad_impressions": int(round(ad_imp)) if ad_imp is not None else None,
        "ad_ctr": _round(_safe_div(ad_clk, ad_imp), 4),
        "ad_dir_orders": int(round(ad_dir)) if ad_dir is not None else None,
        "ad_roi": calculate_paid_metrics(d)["roi"],
    }


def _build_hourly_series(
    hourly_cache: dict[str, dict[str, Any]],
    conn: sqlite3.Connection,
    shop: str,
    item_id: str,
    start_dt: datetime,
    end_dt: datetime,
) -> list[dict[str, Any]]:
    """Build hour-by-hour series comparing each hour in [start_dt, end_dt) with yesterday's same hour."""
    series: list[dict[str, Any]] = []
    cur = start_dt
    while cur < end_dt:
        nxt = cur + timedelta(hours=1)
        slot_day = cur.strftime("%Y-%m-%d")
        slot_hour = cur.hour + 1  # e.g., 00:00->01:00 is stored under hour 01:00
        yest_day = (cur - timedelta(days=1)).strftime("%Y-%m-%d")

        test_slot = _extract_slot_metrics(hourly_cache, conn, shop, slot_day, item_id, slot_hour)
        yest_slot = _extract_slot_metrics(hourly_cache, conn, shop, yest_day, item_id, slot_hour)
        label = f"{slot_day[5:]} {slot_hour:02d}:00" if (end_dt - start_dt).total_seconds() > 24 * 3600 else f"{slot_hour:02d}:00"
        series.append({
            "hour_label": label,
            "window": f"{cur.strftime('%H:00')}~{nxt.strftime('%H:00')}",
            "date": slot_day,
            "hour": slot_hour,
            "in_test": True,
            "test": test_slot,
            "yesterday": yest_slot,
        })
        cur = nxt
    return series


def _build_day_curve_series(
    hourly_cache: dict[str, dict[str, Any]],
    conn: sqlite3.Connection,
    shop: str,
    item_id: str,
    start_dt: datetime,
    end_dt: datetime,
    fallback_series: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """For single-day tests, return full 01:00..23:00 day curve vs yesterday with in_test flags."""
    same_day = (
        start_dt.strftime("%Y-%m-%d") == end_dt.strftime("%Y-%m-%d")
        or (end_dt.hour == 0 and end_dt.minute == 0 and (end_dt - timedelta(days=1)).strftime("%Y-%m-%d") == start_dt.strftime("%Y-%m-%d"))
    )
    if not same_day:
        return fallback_series

    day_str = start_dt.strftime("%Y-%m-%d")
    yest_str = (start_dt - timedelta(days=1)).strftime("%Y-%m-%d")
    start_h = start_dt.hour
    end_h = 24 if (end_dt.hour == 0 and end_dt > start_dt) else end_dt.hour

    out: list[dict[str, Any]] = []
    for hr in range(1, 24):
        in_test = (start_h < hr <= end_h)
        out.append({
            "hour_label": f"{hr:02d}:00",
            "window": f"{hr - 1:02d}:00~{hr:02d}:00",
            "date": day_str,
            "hour": hr,
            "in_test": in_test,
            "test": _extract_slot_metrics(hourly_cache, conn, shop, day_str, item_id, hr),
            "yesterday": _extract_slot_metrics(hourly_cache, conn, shop, yest_str, item_id, hr),
        })
    return out


def _build_insights(
    test_win: dict[str, Any],
    adj_win: dict[str, Any],
    yest_win: dict[str, Any],
    vs_adj: dict[str, dict[str, float | None]],
    vs_yest: dict[str, dict[str, float | None]],
) -> list[dict[str, str]]:
    """Generate concise, objective insight bullets comparing test window vs yesterday & adjacent."""
    insights: list[dict[str, str]] = []
    if test_win["missing"]:
        insights.append({
            "level": "info",
            "title": "测试时段尚无整点快照",
            "detail": "当前所选时间段内未查询到整点入库数据，请等待整点采集完成或点击右上角「立即采集」。",
        })
        return insights

    def _fmt_pct(val: float | None) -> str:
        if val is None:
            return "—"
        sign = "+" if val > 0 else ""
        return f"{sign}{val * 100:.1f}%"

    def _fmt_pp(val: float | None) -> str:
        if val is None:
            return "—"
        sign = "+" if val > 0 else ""
        return f"{sign}{val:.2f}pp"

    # 1. Compare vs Yesterday Same Window (eliminates time-of-day seasonality)
    if not yest_win["missing"]:
        y_parts: list[str] = []
        y_score = 0
        for key, label, is_rate in (
            ("uv", "访客", False),
            ("pay_amt", "支付金额", False),
            ("pay_rate", "支付转化率", True),
            ("cart_rate", "加购率", True),
            ("search_item_uv", "手淘搜索访客", False),
            ("ad_ctr", "推广点击率", True),
            ("ad_roi", "投流ROI", False),
        ):
            c = vs_yest.get(key) or {}
            if is_rate and c.get("pp") is not None:
                y_parts.append(f"{label} {_fmt_pp(c['pp'])}")
                if c["pp"] >= 0.3:
                    y_score += 1
                elif c["pp"] <= -0.3:
                    y_score -= 1
            elif not is_rate and c.get("pct") is not None:
                y_parts.append(f"{label} {_fmt_pct(c['pct'])}")
                if c["pct"] >= 0.1:
                    y_score += 1
                elif c["pct"] <= -0.1:
                    y_score -= 1
        if y_parts:
            lvl = "good" if y_score >= 2 else ("danger" if y_score <= -2 else "info")
            insights.append({
                "level": lvl,
                "title": f"对比昨日同时段（{yest_win['label']}）",
                "detail": "，".join(y_parts),
            })

    # 2. Compare vs Adjacent Previous Window
    if not adj_win["missing"]:
        a_parts: list[str] = []
        a_score = 0
        for key, label, is_rate in (
            ("uv", "访客", False),
            ("pay_amt", "支付金额", False),
            ("pay_rate", "支付转化率", True),
            ("cart_rate", "加购率", True),
            ("ad_ctr", "推广点击率", True),
        ):
            c = vs_adj.get(key) or {}
            if is_rate and c.get("pp") is not None:
                a_parts.append(f"{label} {_fmt_pp(c['pp'])}")
                if c["pp"] >= 0.3:
                    a_score += 1
                elif c["pp"] <= -0.3:
                    a_score -= 1
            elif not is_rate and c.get("pct") is not None:
                a_parts.append(f"{label} {_fmt_pct(c['pct'])}")
                if c["pct"] >= 0.1:
                    a_score += 1
                elif c["pct"] <= -0.1:
                    a_score -= 1
        if a_parts:
            lvl = "good" if a_score >= 2 else ("warn" if a_score <= -2 else "info")
            note = "（已按小时均值折算，因相邻时段覆盖小时数不同）" if adj_win["covered_hours"] != test_win["covered_hours"] else ""
            insights.append({
                "level": lvl,
                "title": f"对比相邻前时段（{adj_win['label']}）{note}",
                "detail": "，".join(a_parts),
            })

    return insights


def get_ab_test_report(
    conn: sqlite3.Connection,
    test_id: str,
    shop: str | None = None,
) -> dict[str, Any]:
    """Compute full comparison report for an A/B test record."""
    tid = str(test_id or "").strip()
    if not tid:
        raise ValueError("缺少 test_id")
    row = conn.execute("SELECT * FROM ab_tests WHERE test_id = ?", (tid,)).fetchone()
    if not row:
        raise FileNotFoundError(f"未找到测试记录：{tid}")

    active_shop = str(row["shop"] or _resolve_shop(conn, shop))
    item_id = str(row["item_id"])
    item_meta = _load_item_meta(conn, active_shop).get(item_id, {})

    start_dt = _parse_hour_dt(str(row["start_at"]))
    raw_end_at = str(row["end_at"] or "")
    auto_resolved_end = False
    if raw_end_at:
        end_dt = _parse_hour_dt(raw_end_at)
    else:
        latest_dt = _find_latest_snapshot_dt(conn, active_shop, start_dt)
        if latest_dt and latest_dt > start_dt:
            end_dt = latest_dt
            auto_resolved_end = True
        else:
            # Default to at least 1 hour window for display when no snapshot yet
            now_cn = datetime.now(CN).replace(tzinfo=None, minute=0, second=0, microsecond=0)
            end_dt = now_cn if now_cn > start_dt else (start_dt + timedelta(hours=1))
            auto_resolved_end = True

    duration = end_dt - start_dt
    adj_start = start_dt - duration
    adj_end = start_dt
    yest_start = start_dt - timedelta(days=1)
    yest_end = end_dt - timedelta(days=1)

    hourly_cache: dict[str, dict[str, Any]] = {}
    test_win = _compute_window_stats(hourly_cache, conn, active_shop, item_id, start_dt, end_dt)
    adj_win = _compute_window_stats(hourly_cache, conn, active_shop, item_id, adj_start, adj_end)
    yest_win = _compute_window_stats(hourly_cache, conn, active_shop, item_id, yest_start, yest_end)

    vs_adj_totals = _compute_comparison_map(test_win["totals"], adj_win["totals"])
    vs_adj_per_hour = _compute_comparison_map(test_win["per_hour"], adj_win["per_hour"])
    vs_yest_totals = _compute_comparison_map(test_win["totals"], yest_win["totals"])
    vs_yest_per_hour = _compute_comparison_map(test_win["per_hour"], yest_win["per_hour"])

    # Use per_hour for adjacent insight if covered_hours differ (e.g. 12h vs 11h when 23:00 is day's last slot)
    adj_cmp_for_insight = vs_adj_per_hour if adj_win["covered_hours"] != test_win["covered_hours"] else vs_adj_totals
    yest_cmp_for_insight = vs_yest_per_hour if yest_win["covered_hours"] != test_win["covered_hours"] else vs_yest_totals
    insights = _build_insights(test_win, adj_win, yest_win, adj_cmp_for_insight, yest_cmp_for_insight)

    hourly_series = _build_hourly_series(hourly_cache, conn, active_shop, item_id, start_dt, end_dt)
    day_curve = _build_day_curve_series(hourly_cache, conn, active_shop, item_id, start_dt, end_dt, hourly_series)

    return {
        "shop": active_shop,
        "test": {
            "test_id": str(row["test_id"]),
            "shop": active_shop,
            "item_id": item_id,
            "item_title": item_meta.get("title") or item_id,
            "item_alias": item_meta.get("alias") or "",
            "item_pict_url": item_meta.get("pict_url") or "",
            "name": str(row["name"]),
            "change_type": str(row["change_type"] or "主图"),
            "start_at": str(row["start_at"]),
            "end_at": raw_end_at,
            "effective_end_at": end_dt.strftime("%Y-%m-%dT%H:00"),
            "auto_resolved_end": auto_resolved_end,
            "window_label": _format_window_label(start_dt, end_dt),
            "duration_hours": max(1, int(round(duration.total_seconds() / 3600))),
            "status": str(row["status"]),
            "verdict": str(row["verdict"]),
            "note": str(row["note"] or ""),
            "conclusion": str(row["conclusion"] or ""),
            "created_at": str(row["created_at"]),
            "updated_at": str(row["updated_at"]),
        },
        "windows": {
            "test": test_win,
            "adjacent_prev": adj_win,
            "yesterday_same": yest_win,
        },
        "comparisons": {
            "vs_adjacent_prev": {
                "totals": vs_adj_totals,
                "per_hour": vs_adj_per_hour,
            },
            "vs_yesterday_same": {
                "totals": vs_yest_totals,
                "per_hour": vs_yest_per_hour,
            },
        },
        "insights": insights,
        "hourly_series": hourly_series,
        "day_curve": day_curve,
    }


def _aggregate_daily_rows(rows: list[dict[str, Any]]) -> dict[str, float | None]:
    """Aggregate a list of get_watched_daily rows into unified A/B KPI metrics."""
    m = _empty_metrics_dict()
    if not rows:
        return m
    sums: dict[str, float] = {}
    has_k: set[str] = set()
    for r in rows:
        rm = r.get("metrics") or {}
        for k in (
            "uv", "pay_amt", "pay_buyers", "pay_units", "cart_cnt", "collect_cnt",
            "search_item_uv", "search_item_pay_buyers",
        ):
            v = rm.get(k)
            if v is not None:
                sums[k] = sums.get(k, 0.0) + float(v)
                has_k.add(k)
        for ch in _AD_CHANNELS:
            for suf in ("spend", "impressions", "clicks", "gmv", "dir_orders", "carts", "collects"):
                k = f"{ch}_{suf}"
                v = rm.get(k)
                if v is not None:
                    sums[k] = sums.get(k, 0.0) + float(v)
                    has_k.add(k)
    for k in has_k:
        m[k] = sums[k]
    return _finalize_derived_metrics(m)


def _daily_row_to_point(r: dict[str, Any]) -> dict[str, float | None]:
    rm = r.get("metrics") or {}
    uv = rm.get("uv")
    pay_byr = rm.get("pay_buyers")
    cart_cnt = rm.get("cart_cnt")
    ad_spend = ad_imp = ad_clk = ad_dir = None
    for ch in _AD_CHANNELS:
        sp = rm.get(f"{ch}_spend")
        im = rm.get(f"{ch}_impressions")
        cl = rm.get(f"{ch}_clicks")
        dr = rm.get(f"{ch}_dir_orders")
        if sp is not None:
            ad_spend = (ad_spend or 0.0) + float(sp)
        if im is not None:
            ad_imp = (ad_imp or 0.0) + float(im)
        if cl is not None:
            ad_clk = (ad_clk or 0.0) + float(cl)
        if dr is not None:
            ad_dir = (ad_dir or 0.0) + float(dr)
    return {
        "uv": int(round(uv)) if uv is not None else None,
        "pay_amt": _round(rm.get("pay_amt"), 2),
        "pay_buyers": int(round(pay_byr)) if pay_byr is not None else None,
        "pay_units": int(round(rm["pay_units"])) if rm.get("pay_units") is not None else None,
        "pay_rate": _round(_safe_div(pay_byr, uv), 4),
        "cart_cnt": int(round(cart_cnt)) if cart_cnt is not None else None,
        "cart_rate": _round(_safe_div(cart_cnt, uv), 4),
        "search_item_uv": int(round(rm["search_item_uv"])) if rm.get("search_item_uv") is not None else None,
        "search_item_pay_buyers": int(round(rm["search_item_pay_buyers"])) if rm.get("search_item_pay_buyers") is not None else None,
        "ad_spend": _round(ad_spend, 2) if ad_spend is not None else None,
        "ad_impressions": int(round(ad_imp)) if ad_imp is not None else None,
        "ad_clicks": int(round(ad_clk)) if ad_clk is not None else None,
        "ad_ctr": _round(_safe_div(ad_clk, ad_imp), 4),
        "ad_dir_orders": int(round(ad_dir)) if ad_dir is not None else None,
        "ad_roi": calculate_paid_metrics(rm)["roi"],
    }


def get_item_overview_curve(
    conn: sqlite3.Connection,
    item_id: str,
    shop: str | None = None,
    *,
    granularity: str = "live",
    report_date: str | None = None,
    days: int = 14,
    test_id: str | None = None,
) -> dict[str, Any]:
    """Return single-link overview KPIs + recent curve in either 'live' (hourly) or 'daily' granularity."""
    active_shop = _resolve_shop(conn, shop)
    iid = str(item_id or "").strip()
    if not iid:
        raise ValueError("缺少 item_id")

    gran = "daily" if str(granularity or "").strip().lower() == "daily" else "live"

    # Load all tests for this item so we can annotate the curve with test windows/markers
    item_tests = list_ab_tests(conn, shop=active_shop, item_id=iid).get("tests") or []
    selected_test = next((t for t in item_tests if t["test_id"] == test_id), None) if test_id else None

    if gran == "live":
        hourly_cache: dict[str, dict[str, Any]] = {}
        probe = mq.get_hourly_live(
            conn, active_shop, report_date or None, all_snapshots=False, max_delay_minutes=20
        )
        avail_dates = probe.get("available_dates") or []
        target_date = probe.get("report_date") or ""
        if target_date:
            hourly_cache[target_date] = probe

        # When no explicit date is requested, prefer the latest date that has multi-hour snapshots
        # AND yesterday comparison snapshots so both curves (today vs yesterday) render cleanly.
        if not report_date and avail_dates:
            avail_set = set(avail_dates)
            for cand in avail_dates[:14]:
                c_rows = _extract_item_hourly_rows(hourly_cache, conn, active_shop, cand, iid)
                if len(c_rows) < 3:
                    continue
                y_cand = (datetime.strptime(cand, "%Y-%m-%d") - timedelta(days=1)).strftime("%Y-%m-%d")
                if y_cand in avail_set:
                    y_rows = _extract_item_hourly_rows(hourly_cache, conn, active_shop, y_cand, iid)
                    if len(y_rows) >= 3:
                        target_date = cand
                        break

        if not target_date:
            return {
                "shop": active_shop,
                "item_id": iid,
                "granularity": "live",
                "target_date": "",
                "available_dates": [],
                "latest_hour": None,
                "kpis": {
                    "totals": _empty_metrics_dict(),
                    "baseline": _empty_metrics_dict(),
                    "vs_baseline": {},
                    "baseline_label": "较前日同时段",
                },
                "series": [],
                "markers": [],
            }

        day_rows = _extract_item_hourly_rows(hourly_cache, conn, active_shop, target_date, iid)
        avail_hours = sorted(day_rows.keys())
        latest_h = avail_hours[-1] if avail_hours else 0

        # Determine highlight test window on target_date (prefer selected_test if on target_date, else first test on target_date)
        hl_test = None
        if selected_test and str(selected_test.get("start_at") or "").startswith(target_date):
            hl_test = selected_test
        else:
            hl_test = next((t for t in item_tests if str(t.get("start_at") or "").startswith(target_date)), None)

        hl_start_h = hl_end_h = None
        if hl_test:
            try:
                sdt = _parse_hour_dt(hl_test["start_at"])
                hl_start_h = sdt.hour
                if hl_test.get("end_at"):
                    edt = _parse_hour_dt(hl_test["end_at"])
                    hl_end_h = 24 if (edt.hour == 0 and edt > sdt) else edt.hour
                else:
                    hl_end_h = latest_h or 23
            except ValueError:
                pass

        # Compute today [00:00, latest_h] vs yesterday [00:00, latest_h]
        day_dt = datetime.strptime(target_date, "%Y-%m-%d")
        if latest_h > 0:
            end_dt = day_dt + timedelta(hours=latest_h)
            today_win = _compute_window_stats(hourly_cache, conn, active_shop, iid, day_dt, end_dt)
            yest_win = _compute_window_stats(hourly_cache, conn, active_shop, iid, day_dt - timedelta(days=1), end_dt - timedelta(days=1))
            totals = today_win["totals"]
            baseline = yest_win["totals"]
            vs_base = _compute_comparison_map(totals, baseline)
        else:
            totals = _empty_metrics_dict()
            baseline = _empty_metrics_dict()
            vs_base = {}

        yest_date = (day_dt - timedelta(days=1)).strftime("%Y-%m-%d")
        series: list[dict[str, Any]] = []
        for hr in range(1, 24):
            in_test = bool(hl_start_h is not None and hl_end_h is not None and (hl_start_h < hr <= hl_end_h))
            series.append({
                "hour_label": f"{hr:02d}:00",
                "window": f"{hr - 1:02d}:00~{hr:02d}:00",
                "date": target_date,
                "hour": hr,
                "in_test": in_test,
                "test": _extract_slot_metrics(hourly_cache, conn, active_shop, target_date, iid, hr),
                "yesterday": _extract_slot_metrics(hourly_cache, conn, active_shop, yest_date, iid, hr),
            })

        return {
            "shop": active_shop,
            "item_id": iid,
            "granularity": "live",
            "target_date": target_date,
            "yesterday_date": yest_date,
            "available_dates": avail_dates,
            "latest_hour": f"{latest_h:02d}:00" if latest_h > 0 else None,
            "highlight_test": hl_test,
            "kpis": {
                "totals": totals,
                "baseline": baseline,
                "vs_baseline": vs_base,
                "baseline_label": f"较前日同时段 (00:00~{latest_h:02d}:00)" if latest_h > 0 else "较前日同时段",
            },
            "series": series,
            "markers": [],
        }

    # Daily granularity (recent N settled days)
    span_days = max(3, min(int(days or 14), 60))
    daily_data = mq.get_watched_daily(conn, active_shop)
    board = daily_data.get("link_daily_board") or daily_data.get("board") or []
    rec = next((b for b in board if str(b.get("item_id")) == iid), None)
    all_rows = (rec.get("rows") or []) if rec else []

    cur_rows = all_rows[-span_days:] if all_rows else []
    prev_rows = all_rows[-(span_days * 2):-span_days] if len(all_rows) > span_days else []

    totals = _aggregate_daily_rows(cur_rows)
    baseline = _aggregate_daily_rows(prev_rows)
    vs_base = _compute_comparison_map(totals, baseline)

    tests_by_day: dict[str, list[dict[str, Any]]] = {}
    for t in item_tests:
        d_str = str(t.get("start_at") or "")[:10]
        if d_str:
            tests_by_day.setdefault(d_str, []).append({
                "test_id": t["test_id"],
                "name": t["name"],
                "change_type": t["change_type"],
                "verdict": t["verdict"],
                "status": t["status"],
                "window_label": t["window_label"],
            })

    series = []
    for r in cur_rows:
        dt = str(r["date"])
        d_tests = tests_by_day.get(dt) or []
        series.append({
            "hour_label": dt[5:],
            "window": dt,
            "date": dt,
            "in_test": bool(d_tests),
            "test": _daily_row_to_point(r),
            "yesterday": {},
            "tests": d_tests,
        })

    return {
        "shop": active_shop,
        "item_id": iid,
        "granularity": "daily",
        "days": span_days,
        "start_date": cur_rows[0]["date"] if cur_rows else "",
        "end_date": cur_rows[-1]["date"] if cur_rows else "",
        "kpis": {
            "totals": totals,
            "baseline": baseline,
            "vs_baseline": vs_base,
            "baseline_label": f"较前 {len(prev_rows)} 天" if prev_rows else "较上一周期",
        },
        "series": series,
    }
