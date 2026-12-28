"""Read-only review collection and the review API's SQLite contracts.

Live integration uses this repository's local Chrome bridge. Tenant evidence
is required unless an operator explicitly provisions a dedicated single shop.

Each scan reads only the first page. A valid Qianniu page establishes a
baseline or replaces the previous shop-wide anchors. Without overlap, report
a gap unless the entire list fits on this page. A partial page never advances
the anchors. Appends to older parents outside the page may be missed.
"""
from __future__ import annotations

import base64
import binascii
from contextlib import AbstractContextManager, contextmanager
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

from . import ai, review_text
from .collection_lock import (
    CollectionBusy, CollectionLease, collection_lock, recover_interrupted_runs, try_acquire_collection_lock,
    use_collection_lease,
)
from .config import CN
from .db import immediate_transaction, read_connection, write_connection
from .review_exclusions import (
    alert_eligible_sql, has_valid_order_sql, is_valid_order_id, order_status_sql,
)
from .schema import ensure_miao_schema
from .task_control import TaskCancelled, check_cancel, collection_check

JOB_ID = "reviews"
PAGE_SIZE = 20
FRESH_WINDOW = timedelta(hours=48)
DELIVERY_WINDOW = timedelta(minutes=90)
ORDER_URL = "https://qn.taobao.com/home.htm/trade-platform/tp/sold"
RATE_TYPES = {"main", "append"}
# 评价筛选口径（分页 / 计数 / 批量通过共用同一份语义，别在各处另写一份）：
#   negative      所有非正面：sentiment='non_positive'（有没有媒体都一样，含带图的非正面）；
#   media_review  待复核：有媒体且不是非正面（正面 / 无有效文字 / 待 AI 都算）；
#   pending       待识别：sentiment='pending'（含带图/视频的待识别）；
#   actionable    待处理：上面三类并集；列表里「非正面 → 待复核 → 待识别」三级优先，
#                 组内最新优先（_ACTIONABLE_TIER），跨页也保持同一顺序；
#   all           全部最新（不分情绪，只管排序）；
#   media / media_append 旧筛选，语义保持不变。
# 平台默认模板（watched_reviews.is_default=1）**无媒体**时一律隐藏（_HIDDEN_DEFAULT）：
# 默认不进列表页、不进任何 unhandled 计数、不算待处理；带图/视频的默认文案仍有媒体
# （media_review 待复核），不算隐藏。hidden 判定只看 is_default 与有没有媒体，跟情绪无关。
_HAS_MEDIA = "COALESCE(json_array_length(r.media_json),0)>0"
# 旧库里平台占位句也可能曾被 AI 判成非正面。保留历史数据，筛选时忽略这类结果。
_NON_POSITIVE = "(r.is_default=0 AND r.sentiment='non_positive')"
_PENDING_TEXT = "(r.is_default=0 AND r.sentiment='pending')"
_HIDDEN_DEFAULT = f"(COALESCE(r.is_default,0)=1 AND NOT ({_HAS_MEDIA}))"
_MEDIA_REVIEW = f"({_HAS_MEDIA} AND NOT {_NON_POSITIVE})"
# 待处理 = 非正面 / 待复核 / 待识别 的并集，且必须是「可见」的行（无媒体默认模板不在其列）。
_ACTIONABLE = f"({_NON_POSITIVE} OR {_HAS_MEDIA} OR {_PENDING_TEXT})"
# 待处理列表的全局优先序：非正面(0) → 待复核(1) → 待识别(2)。组内按 sort_at 最新优先。
_ACTIONABLE_TIER = f"(CASE WHEN {_NON_POSITIVE} THEN 0 WHEN {_HAS_MEDIA} THEN 1 ELSE 2 END)"
# 待处理列表的游标排序：先 tier 再 (sort_at, feed_id, rate_type) 最新优先，跨页不漏不重。
_TIERED_ORDER_BY = f"{_ACTIONABLE_TIER} ASC, r.sort_at DESC, r.feed_id DESC, r.rate_type DESC"
_LATEST_ORDER_BY = "r.sort_at DESC, r.feed_id DESC, r.rate_type DESC"
# 订单号排除名单（按 shop 独立）的动态判定：normal / excluded / awaiting_order。
# 统一由 review_exclusions.order_status_sql 生成，列表 / 计数 / 批量 / AI / 提醒共用同一口径：
# 名单为空时全部 normal（旧逻辑不变）；已排除与待补单号只允许在「全部」及各自专属筛选里查看，
# 不进入待办计数、批量处理、AI 自动 / 手动或媒体 / 负面提醒。
_ORDER_STATUS = order_status_sql("r")
_ORDER_NORMAL = f"({_ORDER_STATUS}='normal')"
_ORDER_EXCLUDED = f"({_ORDER_STATUS}='excluded')"
_ORDER_AWAITING = f"({_ORDER_STATUS}='awaiting_order')"
_ORDER_VALID = has_valid_order_sql("r")


# 提醒资格在 normal 之上再叠加持久化的 alert_hold：
# 曾被排除的行永久不再提醒；曾待补单号的行只有补到真实订单号后才恢复按新鲜度提醒；
# 名单清空但依旧缺号的旧记录保持静默，不会批量补发。
_ALERT_ELIGIBLE = alert_eligible_sql("r")
_REVIEW_FILTER_SQL = {
    "all": "1",
    "actionable": f"({_ACTIONABLE} AND {_ORDER_NORMAL})",
    "pending": f"({_PENDING_TEXT} AND {_ORDER_NORMAL})",
    "media": f"({_HAS_MEDIA} AND {_ORDER_NORMAL})",
    "negative": f"({_NON_POSITIVE} AND {_ORDER_NORMAL})",
    "media_append": f"((r.rate_type='append' OR {_HAS_MEDIA}) AND {_ORDER_NORMAL})",
    "media_review": f"({_MEDIA_REVIEW} AND {_ORDER_NORMAL})",
    "excluded": _ORDER_EXCLUDED,
    "awaiting_order": _ORDER_AWAITING,
}
# 可批量处理 / 进入待办的范围：必须同时是 normal 状态。
_ACTIONABLE_NORMAL = f"({_ACTIONABLE} AND {_ORDER_NORMAL})"
# 待处理（actionable）才用全局优先序；其余筛选都按最新排序（语义不变）。
_TIERED_FILTERS = frozenset({"actionable"})
LOGIN_CODES = {"FAIL_SYS_SESSION_EXPIRED", "FAIL_SYS_USER_NOT_LOGIN", "FAIL_SYS_SESSION_NOT_EXIST"}
RISK_CODES = {"FAIL_SYS_USER_VALIDATE", "FAIL_SYS_FLOWLIMIT", "FAIL_SYS_TRAFFIC_LIMIT",
              "FAIL_SYS_RGV587", "FAIL_SYS_EXCESSIVE_ACCESS"}
FAILURE_CODES = {"binding_required", "binding_changed", "bridge_unavailable", "bridge_upgrade_required", "config_changed",
                 "fetch_failed", "identity_unverified", "login", "risk", "source_conflict"}
# 千牛取数失败后可以改用淘宝官网的关键词：登录失效、普通取数失败、取数桥不可用 / 版本过低。
# 风控（risk）与身份核验（identity_unverified）绝不回退绕过。
TAOBAO_FALLBACK_CODES = {"login", "fetch_failed", "bridge_unavailable", "bridge_upgrade_required"}
SOURCE_QIANNIU, SOURCE_TAOBAO = "qianniu", "taobao"
LOG = logging.getLogger(__name__)
_SENTIMENT_LOCKS: weakref.WeakValueDictionary = weakref.WeakValueDictionary()
_SENTIMENT_LOCKS_GUARD = threading.Lock()
_SENTIMENT_FIELDS = """r.feed_id, r.rate_type, r.content, r.order_id, r.main_order_id, r.buyer_masked,
                      r.ai_attempted_at, r.ai_model, r.ai_prompt_version, r.item_title,
                      COALESCE(NULLIF(TRIM(w.title), ''), r.item_title) AS product_title,
                      COALESCE(pc.strengths, '') AS product_strengths,
                      COALESCE(pc.weaknesses, '') AS product_weaknesses"""


def _sentiment_lock(db_path: Path, shop: str):
    key = (db_path.resolve(), shop)
    with _SENTIMENT_LOCKS_GUARD:
        return _SENTIMENT_LOCKS.setdefault(key, threading.Lock())


class ReviewFailure(RuntimeError):
    """Safe, fixed error code. Provider error messages stay out of the DB and logs."""

    def __init__(self, code: str):
        self.code = code if code in FAILURE_CODES else "fetch_failed"
        super().__init__(self.code)


class TaobaoFallbackFailure(ReviewFailure):
    """千牛取数失败后官网也没成功：仍以官网的固定错误码结束本次运行。"""

    def __init__(self, code: str, fallback_reason: str | None):
        super().__init__(code)
        self.fallback_reason = fallback_reason


class SyncFailure(str):
    """暂停通知用的失败码（字符串等价），附带本次失败的实际来源语境。

    ``source``: ``qianniu`` / ``taobao``（最后失败的那条路径）；
    ``fallback_attempted``: 千牛失败后是否真的尝试过淘宝官网；
    ``fallback_reason``: 成功时本会记下的回退固定码（无则 None）。
    旧 hook 只把它当固定码字符串比较，仍然兼容。
    """

    def __new__(cls, code: str, *, source: str | None = None, fallback_attempted: bool = False,
                fallback_reason: str | None = None):
        obj = super().__new__(cls, code)
        obj.code = code
        obj.source = source
        obj.fallback_attempted = fallback_attempted
        obj.fallback_reason = fallback_reason
        return obj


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


def _binding_meta_key() -> str:
    from . import auth
    return auth.device_key("review_binding_meta")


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
    row = conn.execute("SELECT value_json FROM miao_settings WHERE key=?", (_binding_meta_key(),)).fetchone()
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
        (_binding_meta_key(), _json(meta), at),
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


TAOBAO_ITEM_ID_MAX = 20


def _taobao_item_id(value: object) -> bool:
    """可走淘宝官网的商品 ID：ASCII 1–20 位纯数字（与 miao.review_taobao 的扫描契约一致）。

    关注列表里残留的旧值 / 非数字值不能算“官网可用目标”，否则会先 202 再在采集时失败。
    """
    return (isinstance(value, str) and 0 < len(value) <= TAOBAO_ITEM_ID_MAX
            and value.isascii() and value.isdigit())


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
            from . import auth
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
                """SELECT 1 FROM review_shop_bindings
                   WHERE (tenant_id=? AND shop<>?)
                      OR (shop=? AND tenant_id IS NOT NULL AND tenant_id IS NOT ?)""",
                (binding.tenant_id, shop, shop, binding.tenant_id),
            ).fetchone():
                raise ValueError("评价店铺已绑定其他店铺标识")
            conn.execute("""
                INSERT INTO review_shop_bindings (platform, shop, tenant_id, instance_id, uid) VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(platform, shop) DO UPDATE SET tenant_id=excluded.tenant_id,
                    instance_id=excluded.instance_id, uid=excluded.uid
            """, (auth.current_platform(), shop, binding.tenant_id, binding.instance_id, binding.uid))
            if current != binding:
                last, stamp = auth._read_setting(conn, "auth_last_check")
                if (last.get("platform_checks") or {}).get("shop") == shop:
                    last.pop("platform_checks")
                    auth._write_setting(conn, "auth_last_check", last, stamp)
            _record_bound_at(conn, shop, _stamp(datetime.now(CN)))


def _read_binding(conn: sqlite3.Connection, shop: str) -> ShopBinding | None:
    from . import auth
    row = conn.execute("SELECT tenant_id, instance_id, uid FROM review_shop_bindings WHERE platform=? AND shop=?",
                       (auth.current_platform(), shop)).fetchone()
    return ShopBinding(*row) if row else None


def _valid_binding(binding: ShopBinding | None) -> bool:
    """可用的千牛绑定：实例与（店铺 ID 或单店 UID）都是合法键。"""
    return bool(binding is not None and _valid_key(binding.instance_id)
                and _valid_key(binding.tenant_id or binding.uid))


def _binding_view(conn: sqlite3.Connection, shop: str) -> dict | None:
    """给前端的脱敏绑定态：只有店铺名、脱敏编号和绑定时间，绝不带原始 uid / tenant_id。"""
    binding = _read_binding(conn, shop)
    if not _valid_binding(binding):
        return None
    return {"shop": shop, "uid_masked": _mask_uid(binding.uid), "bound_at": _bound_at(conn, shop)}


def _taobao_targets(conn: sqlite3.Connection, shop: str) -> list[str]:
    """本店启用的关注商品 ID：淘宝官网只按这些商品的最新页公开评价采集，不是全店。

    只保留符合官网扫描契约的商品 ID（ASCII 1-20 位数字）；其余存量值不算可用目标。
    """
    return [row[0] for row in conn.execute(
        "SELECT item_id FROM watched_items WHERE shop=? AND enabled=1 ORDER BY sort_order, item_id", (shop,),
    ) if _taobao_item_id(row[0])]


def _taobao_available(conn: sqlite3.Connection, shop: str) -> bool:
    """有可用关注商品即具备官网采集条件（未绑千牛也能手动 / 定时走官网）。"""
    return bool(_taobao_targets(conn, shop))


def _taobao_scan_limit() -> int:
    """官网单次扫描的商品上限（与采集层 MAX_ITEMS 对齐，取不到时退回 30）。"""
    try:
        from . import review_taobao

        limit = getattr(review_taobao, "MAX_ITEMS", None)
        if isinstance(limit, int) and limit > 0:
            return limit
    except Exception:  # noqa: BLE001 - 模块缺失时按默认上限处理（扫描本身会报 fetch_failed）
        pass
    return 30


def _taobao_batch(targets: list[str], cursor: int) -> tuple[list[str], int, bool]:
    """本轮要发给官网扫描的商品批次（按游标轮转）→ (batch, next_cursor, covered_all)。

    官网单次最多扫 ``_taobao_scan_limit()`` 个商品；超过时按游标轮转，
    让每个关注商品都能轮到，同时每次结果只能是部分覆盖。
    """
    total = len(targets)
    if total == 0:
        return [], 0, True
    limit = _taobao_scan_limit()
    if total <= limit:
        return list(targets), cursor % total, True
    start = cursor % total
    batch = [targets[(start + i) % total] for i in range(limit)]
    return batch, (start + limit) % total, False


def _taobao_anchor_state(value: object) -> dict[str, dict]:
    """官网每个商品最近一次成功首页的锚点与观测时间 → ``{item_id: {"anchors": [...], "seen_at": ...}}``。

    结构：``{"1001": {"anchors": ["feed1", ...], "seen_at": "..."}}``（anchors 为该商品
    首页主评的顺序列表，最新在前）。旧版（v5 未发布前）的 ``[[item, feed], ...]`` 列表没有
    观测时间，按无记录处理（无法证明“同日增量”的全静默）。
    """
    try:
        data = json.loads(value or "[]")
    except (TypeError, ValueError):
        return {}
    if not isinstance(data, dict):
        return {}
    out: dict[str, dict] = {}
    for item_id, entry in data.items():
        if not isinstance(item_id, str) or not isinstance(entry, dict):
            continue
        anchors = [feed for feed in entry.get("anchors") or [] if isinstance(feed, str)]
        seen_at = entry.get("seen_at") if isinstance(entry.get("seen_at"), str) else None
        out[item_id] = {"anchors": anchors, "seen_at": seen_at}
    return out


def _taobao_anchor_merge(previous_json: str, anchors: list[tuple[str, str]], seen_at: str,
                         empty_items: tuple[str, ...] = ()) -> dict[str, dict]:
    """把本次扫描的首页锚点并进官网观测状态：本次扫到的商品刷新，轮转未采的商品保留原锚点。

    ``empty_items`` 是本次被验证为空首页的商品：记为 ``anchors=[]`` 的成功观测（有观测时间），
    之后同日第一条新主评能凭这次空观测判断“是新出现的”。
    """
    merged = _taobao_anchor_state(previous_json)
    grouped: dict[str, list[str]] = {}
    for item_id, feed in anchors:
        grouped.setdefault(item_id, []).append(feed)
    for item_id, feeds in grouped.items():
        merged[item_id] = {"anchors": feeds, "seen_at": seen_at}
    for item_id in empty_items:
        if isinstance(item_id, str) and item_id not in grouped:
            merged[item_id] = {"anchors": [], "seen_at": seen_at}
    return merged


def _taobao_anchor_gap(previous: dict[str, dict], current: dict[str, list[str]]) -> bool:
    """本次首页锚点与上次成功观测的首页锚点是否断档（同商品完全无重叠）。

    只看本轮扫到首页的商品；首次观测（无旧锚点）不算断档。
    """
    for item_id, anchors in current.items():
        old = previous.get(item_id)
        if not old or not old.get("anchors") or not anchors:
            continue
        if not set(old["anchors"]) & set(anchors):
            return True
    return False


def _taobao_same_day_new(state: sqlite3.Row, review: Review, record: dict, *, anchor_state: dict[str, dict],
                         current_anchors: dict[str, list[str]], watched_since: str | None, at: datetime) -> bool:
    """只精确到天的“当日新主评”，能否按本次发现时间判断通知。

    官网 feedbackDate 只有年月日（零点），同日新增可能因为零点早于启用/关注时间而被当成历史静默。
    只有能证明它是本次首页真正新增的主评时才放行：
    * 已启用监控，且这条是当日（CN）的 date-only 主评；
    * 同一商品以前成功观测过（首页锚点 + 观测时间），观测发生在启用 / 关注之后；
    * 上次观测确认首页为空（0 条）时：本次首页的所有主评都是新出现的；
    * 否则此次首页锚点须与上次首页锚点有重叠（连续，没有断档换页），且这条新主评在首页顺序里
      确实排在旧锚点之前（最新在前）；
    * 本地从未有过它（新行），并且不能是历史老评价。
    """
    if not review.date_only or record["rate_type"] != "main":
        return False
    if not state["enabled"] or not state["enabled_at"] or not _monitor_baseline(state):
        return False
    occurred = record["occurred_at"]
    if not occurred or occurred[:10] != _stamp(at)[:10]:
        return False
    previous = anchor_state.get(record["item_id"])
    if not previous or not previous["seen_at"]:
        return False
    if previous["seen_at"] < max(state["enabled_at"], watched_since or ""):
        return False
    current = current_anchors.get(record["item_id"]) or []
    if not current:
        return False
    feed = record["feed_id"]
    if feed not in current:
        return False
    if not previous["anchors"]:
        # 上次成功观测 = 已确认的空首页（0 条主评）：本次首页出现的主评全是新观测量。
        return True
    overlap = set(current) & set(previous["anchors"])
    if not overlap:
        return False
    first_old = min(current.index(anchor) for anchor in overlap)
    return current.index(feed) < first_old


def _monitor_baseline(state: sqlite3.Row) -> str | None:
    """监控基线：千牛全店基线与官网（本店关注商品）基线中**最早**的一个。

    基线一旦建立（不论来源）就不再往后跳：千牛接替官网时不能把已排队的文本过滤掉，
    也不能让官网早已开始监控的评价突然失去资格。
    """
    values = [value for value in (state["baseline_at"], state["taobao_baseline_at"]) if value]
    return min(values) if values else None


def _local_pause(row: sqlite3.Row) -> str | None:
    from . import auth
    if row["device_pauses"] is None:
        return row["paused_reason"]
    return json.loads(row["device_pauses"]).get(auth.current_platform(), [None])[0]


def _set_pause(conn: sqlite3.Connection, shop: str, reason: str | None, at: str | None) -> None:
    """Called in the same write transaction as the run. Mirror the latest edit for old readers."""
    from . import auth
    row = conn.execute("SELECT device_pauses, paused_reason FROM review_sync_state WHERE shop=?", (shop,)).fetchone()
    if not row:
        return
    pauses = json.loads(row[0] or "{}")
    system = auth.current_platform()
    if reason:
        pauses[system] = [reason, at]
    elif system in pauses:
        del pauses[system]
    elif row[0] is not None or row[1] is None:
        return
    conn.execute("UPDATE review_sync_state SET device_pauses=?, paused_reason=?, paused_at=? WHERE shop=?",
                 (_json(pauses), reason, at, shop))


def _schedule_due(paused_reason: str | None, bound: bool, has_items: bool) -> bool:
    """定时采集是否该跑这家店：绑定了千牛，或者有可走官网的关注商品。

    `login` 暂停是千牛登录失效导致的旧状态；有官网采集条件时仍可按时跑官网来恢复
    （成功即清除暂停）。风控（risk）等其他暂停仍由定时跳过。
    """
    if paused_reason is None:
        return bound or has_items
    return paused_reason == "login" and has_items


@dataclass
class Review:
    source: dict
    append_absent: bool = False
    # 官网接口的 feedbackDate 只有年月日、没有时分秒：这条评价的时间被截到当天零点。
    date_only: bool = False


@dataclass
class Scan:
    coverage: str
    anchors: list[tuple[str, str]]
    reviews: list[Review]
    scanned_first_page: bool
    # 商品首页被验证为空（有效首页、0 条主评）：独立记为一次成功的空观测（无锚点对）。
    empty_items: tuple[str, ...] = ()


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


def _media_subset(incoming_json: str, previous_json: str) -> bool:
    """官网的媒体列表是不是已采到媒体的子集（是同值空集不算：那只走 ``== "[]"`` 的保护）。"""
    try:
        incoming = json.loads(incoming_json or "[]")
        previous = json.loads(previous_json or "[]")
    except (TypeError, ValueError):
        return False
    if not isinstance(incoming, list) or not isinstance(previous, list) or not incoming:
        return False
    return all(entry in previous for entry in incoming)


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
    """Read the shop-wide first page once, even when no old anchor remains."""
    check_cancel(cancel_check)
    initial = transport.identity()
    _verify_identity(initial, binding)
    check_cancel(cancel_check)
    reply = transport.page(1)
    check_cancel(cancel_check)
    _verify_identity(reply.before, binding, initial)
    _verify_identity(reply.after, binding, initial)
    _verify_identity(transport.identity(), binding, initial)
    check_cancel(cancel_check)
    try:
        raw, total, valid = _response_page(reply.payload, 1)
    except InvalidPage:
        return Scan("partial", [], [], False)

    collected = []
    anchors = []
    seen = set()
    for row in raw:
        anchor, records, usable = _decode_row(row, reply.facts)
        if anchor is None or anchor in seen:
            valid = False
            continue
        seen.add(anchor)
        anchors.append(anchor)
        collected.extend(records)
        valid = valid and usable

    if not valid:
        coverage = "partial"
    elif has_baseline and total > PAGE_SIZE and seen.isdisjoint(old_anchors):
        coverage = "coverage_gap"
    else:
        coverage = "complete"
    return Scan(coverage, anchors, collected, True)


_UPSERT_REVIEW = """
    INSERT INTO watched_reviews
        (shop, feed_id, rate_type, item_id, item_title, parent_feed_id, order_id, main_order_id,
         buyer_masked, emotion_code, labels_json, content, media_json, occurred_at,
         append_days, first_seen_at, last_seen_at, sort_at, append_absent_at, append_new_at,
         sentiment, alert_reason, review_version, ai_queued_at, ai_error_code, notify_eligible_at, is_default)
    VALUES
        (:shop, :feed_id, :rate_type, :item_id, :item_title, :parent_feed_id, :order_id, :main_order_id,
         :buyer_masked, :emotion_code, :labels_json, :content, :media_json, :occurred_at,
         :append_days, :now, :now, COALESCE(:occurred_at, :now), :append_absent_at, :append_new_at,
         :sentiment, :alert_reason, :review_version, :ai_queued_at, :ai_error_code, :notify_eligible_at,
         :is_default)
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
        ai_queued_at=excluded.ai_queued_at,
        ai_error_code=excluded.ai_error_code,
        is_default=excluded.is_default
"""


def _review_row(conn: sqlite3.Connection, shop: str, feed_id: str, rate_type: str) -> sqlite3.Row | None:
    return conn.execute(
        "SELECT * FROM watched_reviews WHERE shop=? AND feed_id=? AND rate_type=?", (shop, feed_id, rate_type),
    ).fetchone()


def _review_row_with_status(conn: sqlite3.Connection, shop: str, feed_id: str,
                            rate_type: str) -> sqlite3.Row | None:
    return conn.execute(f"""
        SELECT r.*, {_ORDER_STATUS} AS order_status
        FROM watched_reviews r WHERE r.shop=? AND r.feed_id=? AND r.rate_type=?
    """, (shop, feed_id, rate_type)).fetchone()


def _review_order_status(conn: sqlite3.Connection, shop: str, feed_id: str, rate_type: str) -> str:
    row = conn.execute(f"""
        SELECT {_ORDER_STATUS} FROM watched_reviews r
        WHERE r.shop=? AND r.feed_id=? AND r.rate_type=?
    """, (shop, feed_id, rate_type)).fetchone()
    return row[0] if row is not None else "normal"


def _apply_alert_hold(conn: sqlite3.Connection, shop: str, feed_id: str,
                      rate_type: str) -> tuple[str, str | None, bool]:
    """Update the row's persistent alert hold and return ``(order_status, silence_reason, released)``.

    ``silence_reason`` is None only when the row is alert-eligible.  Excluded rows
    are permanently held even after leaving the list; awaiting-order rows are held
    until a real order is backfilled, so clearing the list alone does not replay
    old missing-order alerts.  ``released`` is True only when an awaiting-order
    hold just cleared because a valid order was backfilled.
    """
    row = conn.execute(f"""
        SELECT {_ORDER_STATUS}, r.alert_hold, {_ORDER_VALID}
        FROM watched_reviews r WHERE r.shop=? AND r.feed_id=? AND r.rate_type=?
    """, (shop, feed_id, rate_type)).fetchone()
    if row is None:
        return "normal", None, False
    order_status, hold, has_order = row[0], row[1], bool(row[2])
    if order_status == "excluded":
        new_hold = "excluded"
    elif order_status == "awaiting_order":
        new_hold = "excluded" if hold == "excluded" else "awaiting_order"
    elif hold == "awaiting_order" and has_order:
        new_hold = None
    else:
        new_hold = hold
    if new_hold != hold:
        conn.execute("""
            UPDATE watched_reviews SET alert_hold=?
            WHERE shop=? AND feed_id=? AND rate_type=?
        """, (new_hold, shop, feed_id, rate_type))
    if order_status == "excluded" or new_hold == "excluded":
        silence = "excluded"
    elif order_status == "awaiting_order":
        silence = "awaiting_order"
    elif new_hold == "awaiting_order" and not has_order:
        silence = "awaiting_order"
    else:
        silence = None
    released = hold == "awaiting_order" and new_hold is None and order_status == "normal"
    return order_status, silence, released


def _silence_inactive_alert(conn: sqlite3.Connection, shop: str, feed_id: str, rate_type: str,
                            reason: str | None) -> None:
    """把不再可投递的旧提醒事件静默，移出名单后也不批量重发。"""
    if not reason:
        return
    conn.execute("""
        UPDATE review_alert_events SET silent_reason=?
        WHERE shop=? AND feed_id=? AND rate_type=? AND silent_reason IS NULL
    """, (reason, shop, feed_id, rate_type))


def _append_alias_row(conn: sqlite3.Connection, shop: str, item_id: str, parent_feed_id: str | None,
                      feed_id: str) -> sqlite3.Row | None:
    """无独立 ID 的追评（官网用 主评 ID + append 作为代用键）跨源归并的候选行。

    同一店 + 商品 + 父主评下**唯一**一条追评，且其中一方的追评 ID 就是主评 ID：
    * 官网代用键（``feed_id == parent_feed_id``）进来，已存的是千牛独立 ID 的追评 → 归并到它；
    * 千牛独立 ID 进来，已存的是官网代用键的追评 → 归并到它。
    第一次归并后把已确认的独立追评 ID 记在行的 ``alias_feed_id`` 上：之后只与**同一**独立
    ID 归并，另一个不同的独立 ID 按独立记录入库（不覆盖已归并的那条）。不止一条追评、
    或两侧 id 都独立（真实不同追评）时不猜，按新行处理。
    """
    if not parent_feed_id:
        return None
    rows = conn.execute("""
        SELECT * FROM watched_reviews
        WHERE shop=? AND item_id=? AND rate_type='append' AND parent_feed_id=?
    """, (shop, item_id, parent_feed_id)).fetchall()
    if feed_id == parent_feed_id:
        # 官网代用键（无独立 ID）进来：同主评下唯一条独立追评才归并；多条时只认已确认过的那条。
        if len(rows) == 1 and rows[0]["feed_id"] != parent_feed_id:
            return rows[0]
        bound = [row for row in rows if row["alias_feed_id"]]
        return bound[0] if len(bound) == 1 else None
    # 千牛独立追评 ID 进来：已确认过该 ID 的行 → 归并；否则只归并还没确认过独立 ID 的代用键行。
    bound = [row for row in rows if row["alias_feed_id"] == feed_id]
    if len(bound) == 1:
        return bound[0]
    if len(rows) == 1 and rows[0]["feed_id"] == parent_feed_id and rows[0]["alias_feed_id"] is None:
        return rows[0]
    return None


def _recent_append_absence(parent: sqlite3.Row | None, baseline: str | None, cutoff: str, now: str) -> bool:
    absent_at = parent["append_absent_at"] if parent else None
    return bool(absent_at and baseline and max(baseline, cutoff) <= absent_at <= now)


def _eligible_since(state: sqlite3.Row, occurred_at: str | None, append_new_at: str | None,
                    now: str, cutoff: str, watched_since: str | None) -> str | None:
    baseline = _monitor_baseline(state)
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


def _promote_unproven_alert(conn: sqlite3.Connection, shop: str, feed_id: str, rate_type: str) -> bool:
    """旧事件是否只是“证据不足”且没有被送达过：只有这种才允许用新证据单向提升为待投递。

    已处理、首扫历史（baseline / before_baseline）、过期（review_expired）等记录保持原决策。
    投递按**稳定评价事件**核验成员：同一批的投递消息只包含当时可投递的事件（同批
    ``silent_reason IS NULL`` 且 ``alert_reason IS NOT NULL``，或已被处理成 ``handled``
    的稳定评价事件），批号本身不能证明本条被发送。本条仍是 ``historical_or_unproven``
    静默，说明它不在成员里——同批其它评价的已发送不阻拦本条的提升。只有同批没有任何
    可归因的成员（无从证实，含未知/在途状态 sent / uncertain / sending）时才保守地
    当作可能已送达，保留原防重语义。
    """
    event = conn.execute("""
        SELECT silent_reason, batch_key FROM review_alert_events
        WHERE shop=? AND feed_id=? AND rate_type=?
    """, (shop, feed_id, rate_type)).fetchone()
    if event is None:
        return True  # 旧行没有事件（如无图文本只存了行资格）：可以直接补资格
    if event["silent_reason"] != "historical_or_unproven":
        return False
    delivered = conn.execute("""
        SELECT 1 FROM notification_delivery
        WHERE shop=? AND scene='negative_review' AND event_key=?
          AND state IN ('sent', 'uncertain', 'sending')
        LIMIT 1
    """, (shop, event["batch_key"])).fetchone()
    if delivered is None:
        return True
    member = conn.execute("""
        SELECT 1 FROM review_alert_events
        WHERE shop=? AND batch_key=?
          AND (silent_reason='handled' OR (silent_reason IS NULL AND alert_reason IS NOT NULL))
          AND NOT (feed_id=? AND rate_type=?)
        LIMIT 1
    """, (shop, event["batch_key"], feed_id, rate_type)).fetchone()
    return member is not None


def _media_silence(state: sqlite3.Row, scan: Scan, previous: sqlite3.Row | None,
                   eligible_at: str | None, at: datetime) -> str | None:
    if previous and previous["handled_at"]:
        return "handled"
    if not state["enabled"]:
        return "monitoring_disabled"
    baseline = _monitor_baseline(state)
    if not baseline:
        return "baseline" if scan.coverage == "complete" else "before_baseline"
    if not eligible_at or eligible_at < max(baseline, state["enabled_at"] or ""):
        return "historical_or_unproven"
    if _stamp(at - DELIVERY_WINDOW) >= eligible_at:
        return "review_expired"
    return None


def _record_released_alert(conn: sqlite3.Connection, state: sqlite3.Row,
                           previous: sqlite3.Row | None, shop: str, feed_id: str, rate_type: str,
                           alert_reason: str | None, eligible_at: str | None, at: datetime,
                           batch_key: str) -> bool:
    """Create the one deferred alert when an awaiting-order hold clears.

    Text reviews classified while awaiting were never given an event; after a
    fresh valid order backfills, mirror the normal text-classification gate
    (monitoring enabled, baseline, delivery window, handled state) so the
    review can notify at most once and expired/handled rows stay silent.
    """
    if not alert_reason or previous is None or previous["handled_at"] or not state["enabled"]:
        return False
    baseline = _monitor_baseline(state)
    if not baseline or not eligible_at:
        return False
    now = _stamp(at)
    cutoff = _stamp(at - DELIVERY_WINDOW)
    allowed = max(baseline, state["enabled_at"] or "") <= eligible_at and cutoff < eligible_at <= now
    silence = None if allowed else "review_expired"
    return _record_alert(conn, shop, feed_id, rate_type, batch_key, alert_reason, eligible_at, silence)


def _persist_reviews(conn: sqlite3.Connection, state: sqlite3.Row, scan: Scan, run_id: str, at: datetime,
                     *, source: str = SOURCE_QIANNIU) -> None:
    """Persist watched reviews and queue eligible media before text classification.

    Cross-source protection: a 淘宝官网 row re-observed for an existing 千牛 row
    never erases the richer fields (media, official emotion code, append
    absence evidence, reply, handled state). The upsert already keeps handled /
    sort / reply columns; here taobao observations do not clear media or
    append-absence evidence they cannot see.
    """
    shop = state["shop"]
    now, cutoff = _stamp(at), _stamp(at - FRESH_WINDOW)
    watched = {
        row["item_id"]: _source_time(row["added_at"]) for row in conn.execute(
            "SELECT item_id, added_at FROM watched_items WHERE shop=? AND enabled=1", (shop,),
        )
    }
    baseline = _monitor_baseline(state)
    anchor_state = (_taobao_anchor_state(state["taobao_anchors_json"])
                    if source == SOURCE_TAOBAO else {})
    current_anchors: dict[str, list[str]] = {}
    for item_id, feed in (scan.anchors if source == SOURCE_TAOBAO else []):
        current_anchors.setdefault(item_id, []).append(feed)
    parents = {}
    changed_main_parents: set[tuple[str, str]] = set()
    for review in scan.reviews:
        record = dict(review.source)
        if record["item_id"] not in watched:
            continue

        feed_id, rate_type = record["feed_id"], record["rate_type"]
        previous = _review_row(conn, shop, feed_id, rate_type)
        if previous is None and rate_type == "append":
            alias = _append_alias_row(conn, shop, record["item_id"], record.get("parent_feed_id"), feed_id)
            if alias is not None:
                # 无独立 ID 的追评（官网 主评ID+append 代用键）与另一侧独立追评 ID 是同一条：
                # 归并到已有行（保留已处理状态与更全数据），不按新行重复入库 / 重复通知。
                if alias["alias_feed_id"] is None:
                    # 第一次归并：记下确认的独立追评 ID，之后只与同一独立 ID 归并（B 不再覆盖 A）。
                    bound = (alias["feed_id"] if alias["feed_id"] != record.get("parent_feed_id")
                             else feed_id)
                    conn.execute("""
                        UPDATE watched_reviews SET alias_feed_id=?
                        WHERE shop=? AND feed_id=? AND rate_type='append'
                    """, (bound, shop, alias["feed_id"]))
                    alias = _review_row(conn, shop, alias["feed_id"], "append")
                feed_id = alias["feed_id"]
                record["feed_id"] = feed_id
                previous = alias
        if previous and (previous["item_id"] != record["item_id"]
                         or previous["parent_feed_id"] != record["parent_feed_id"]):
            raise ReviewFailure("source_conflict")

        if previous and source == SOURCE_TAOBAO and getattr(review, "date_only", False) and previous["occurred_at"]:
            # 官网只有日期（当天零点）：不覆盖千牛已采到的精确时间。
            record["occurred_at"] = previous["occurred_at"]

        append_new_at = None
        if rate_type == "main":
            parents[feed_id] = previous
        else:
            parent = parents.get(record["parent_feed_id"])
            if previous:
                append_new_at = previous["append_new_at"]
            elif _recent_append_absence(parent, baseline, cutoff, now):
                append_new_at = now
        if previous and previous["content"] != record["content"]:
            # 两个来源互补时，真实短评也比长占位句更有用。只有两侧都是真实正文才比较长度。
            incoming, saved = record["content"], previous["content"]
            incoming_text = review_text.has_effective_text(incoming) and not review_text.is_default_review_text(incoming)
            saved_text = review_text.has_effective_text(saved) and not previous["is_default"]
            if not review_text.has_effective_text(incoming) or (saved_text and not incoming_text):
                record["content"] = saved
            elif saved_text and source == SOURCE_TAOBAO and len(incoming) <= len(saved):
                record["content"] = saved
            elif incoming_text and previous["is_default"] and not previous["handled_at"]:
                # 旧版曾把占位句送去判定。它的尝试记录不能拦住第一次出现的真实反馈。
                conn.execute("""
                    UPDATE watched_reviews SET ai_queued_at=?, ai_attempted_at=NULL, ai_classified_at=NULL,
                        ai_model=NULL, ai_prompt_version=NULL, ai_error_code=NULL
                    WHERE shop=? AND feed_id=? AND rate_type=?
                """, (now, shop, feed_id, rate_type))
                previous = _review_row(conn, shop, feed_id, rate_type)
        if previous and source == SOURCE_TAOBAO and record["media_json"] == "[]":
            # 官网商品页不一定展示全部实拍；不用空值抹掉已采到的媒体。
            record["media_json"] = previous["media_json"]
        if (previous and source == SOURCE_TAOBAO and record["media_json"] != previous["media_json"]
                and record["media_json"] != "[]" and _media_subset(record["media_json"], previous["media_json"])):
            # 官网只能看到一部分实拍（非空子集）：也不拿它覆盖已采到的更全媒体。
            record["media_json"] = previous["media_json"]
        append_absent_at = now if review.append_absent else None
        if previous and source == SOURCE_TAOBAO and not review.append_absent and previous["append_absent_at"]:
            # 官网不推断追评缺失，保留千牛留下的缺失证据（包括它的观测时间）。
            append_absent_at = previous["append_absent_at"]
        has_media = record["media_json"] != "[]"
        content_changed = previous is not None and previous["content"] != record["content"]
        has_text = review_text.has_effective_text(record["content"])
        is_default = 1 if review_text.is_default_review_text(record["content"]) else 0
        # 平台默认模板（无意义占位句）：不进 AI、不算纯文待处理；带图/视频的仍保留待复核（media 事件）。
        # 有真实文字（含带图/视频）→ 走 AI（pending，等人工补或下一次采集自动判定）；
        # 无有效文字但带图/视频 → not_applicable（保持原媒体待复核语义）；无文字无媒体 → empty。
        cached = previous["sentiment"] if previous and not content_changed else None
        if is_default:
            sentiment = "not_applicable" if has_media else "empty"
        elif cached in ("positive", "non_positive"):
            sentiment = cached
        elif has_text:
            sentiment = "pending"
        elif has_media:
            sentiment = "not_applicable"
        else:
            sentiment = "empty"
        alert_reason = _alert_reason(sentiment, has_media)
        changed = previous is not None and (content_changed or previous["media_json"] != record["media_json"]
                                            or previous["sentiment"] != sentiment
                                            or previous["alert_reason"] != alert_reason)
        eligible_at = previous["notify_eligible_at"] if previous else _eligible_since(
            state, record["occurred_at"], append_new_at, now, cutoff, watched[record["item_id"]],
        )
        if (previous is None and eligible_at is None and source == SOURCE_TAOBAO
                and _taobao_same_day_new(state, review, record, anchor_state=anchor_state,
                                         current_anchors=current_anchors,
                                         watched_since=watched[record["item_id"]], at=at)):
            # 官网只有日期（零点）的当日新主评：能证明是本次首页新增时按发现时间（now）判断通知。
            eligible_at = _eligible_since(state, now, None, now, cutoff, watched[record["item_id"]])
        promoted = False
        if (previous is not None and previous["notify_eligible_at"] is None
                and previous["handled_at"] is None and eligible_at is None
                and previous["occurred_at"] != record["occurred_at"]):
            # 上次证据不足被静默（如官网 date-only 在基线之前），这次拿到可信精确时间：
            # 只做“未发送且证据不足 → 待投递”的单向提升；已通知 / 已处理 / 首扫历史 / 过期记录不动。
            # 必须真的拿到「更精确的时间」（occurred_at 变了）才提升：基线里刚看到的行（occurred_at
            # 没变）只是首次基线的历史记录，不能借提升补发（首次基线不补发）。
            fresh = _eligible_since(state, record["occurred_at"], append_new_at, now, cutoff,
                                    watched[record["item_id"]])
            if fresh and _promote_unproven_alert(conn, shop, feed_id, rate_type):
                eligible_at = fresh
                promoted = True
        conn.execute(_UPSERT_REVIEW, {
            **record, "shop": shop, "now": now, "sentiment": sentiment, "alert_reason": alert_reason,
            "review_version": previous["review_version"] + int(changed) if previous else 1,
            "ai_queued_at": (previous["ai_queued_at"] if previous else None) or (
                now if sentiment == "pending" else None),
            "ai_error_code": ("content_changed" if content_changed and previous["ai_attempted_at"]
                              else previous["ai_error_code"] if previous and not content_changed else None),
            "notify_eligible_at": eligible_at,
            "append_absent_at": append_absent_at, "append_new_at": append_new_at,
            "is_default": is_default,
        })
        # 订单号可能在本次采集里被补齐（例如淘宝回退合并千牛补号），必须在写入后按真实订单重新判定。
        order_status, alert_silence, hold_released = _apply_alert_hold(conn, shop, feed_id, rate_type)
        if alert_silence:
            # 已排除 / 待补单号 / 历史 hold：保留评价、AI 结果与处理状态，但不生成提醒；旧的可投递事件静默。
            _silence_inactive_alert(conn, shop, feed_id, rate_type, alert_silence)
        if rate_type == "main":
            if previous is None:
                order_changed = (record.get("main_order_id") is not None
                                 or record.get("order_id") is not None)
            else:
                # 与 _UPSERT_REVIEW 的 COALESCE 保持一致：本次为 NULL 时沿用旧订单号，实际未变不处理。
                new_main_order = (record.get("main_order_id") if record.get("main_order_id") is not None
                                  else previous["main_order_id"])
                new_order = (record.get("order_id") if record.get("order_id") is not None
                             else previous["order_id"])
                order_changed = (new_main_order != previous["main_order_id"]
                                 or new_order != previous["order_id"])
            if order_changed:
                # 仅重抓主评也会改变已有追评的动态排除状态：末尾按主键逐条同步，避免全店扫描。
                changed_main_parents.add((record["item_id"], feed_id))
        if promoted and order_status == "normal":
            # 资格是首次观测时定下的，冲突更新不会改它；单向提升要显式写入。
            conn.execute("""
                UPDATE watched_reviews SET notify_eligible_at=?
                WHERE shop=? AND feed_id=? AND rate_type=? AND notify_eligible_at IS NULL
            """, (eligible_at, shop, feed_id, rate_type))
        if has_media and alert_silence is None:
            silence = _media_silence(state, scan, previous, eligible_at, at)
            _record_alert(conn, shop, feed_id, rate_type, run_id, alert_reason, eligible_at or now, silence)
        if hold_released and alert_silence is None and alert_reason and not has_media:
            # 缺号纯文本已在 hold 期间由 AI 判成非正面：补到有效号后按同一提醒窗口/状态补建唯一事件。
            _record_released_alert(conn, state, previous, shop, feed_id, rate_type,
                                   alert_reason, eligible_at, at, run_id)
        if promoted and alert_silence is None:
            # 稳定事件：把旧的“证据不足”事件提升为本次可投递事件（换成本批 batch_key，detected_at=确认时间）。
            updated = conn.execute("""
                UPDATE review_alert_events SET silent_reason=NULL, batch_key=?, detected_at=?, alert_reason=?
                WHERE shop=? AND feed_id=? AND rate_type=? AND silent_reason='historical_or_unproven'
            """, (run_id, eligible_at, alert_reason, shop, feed_id, rate_type)).rowcount
            if not updated and alert_reason:
                # 无图文本行在静默期已由 AI 判为非正面时还没有事件（当时没有通知资格，
                # _store_sentiment 不会建事件，也不会重入自动队列）→ 本次资格提升补建唯一事件。
                _record_alert(conn, shop, feed_id, rate_type, run_id, alert_reason, eligible_at, None)
    for item_id, parent_feed_id in sorted(changed_main_parents):
        append_rows = conn.execute("""
            SELECT * FROM watched_reviews
            WHERE shop=? AND item_id=? AND parent_feed_id=? AND rate_type='append'
            ORDER BY feed_id
        """, (shop, item_id, parent_feed_id)).fetchall()
        for append in append_rows:
            append_feed_id = append["feed_id"]
            _, alert_silence, hold_released = _apply_alert_hold(
                conn, shop, append_feed_id, "append")
            if alert_silence:
                _silence_inactive_alert(conn, shop, append_feed_id, "append", alert_silence)
            elif hold_released and append["alert_reason"]:
                # 未重抓的追评也可能在缺号期间已带媒体或已判非正面：正常补号后按
                # 新鲜度、处理状态和监控开关补建唯一事件，重复采集保持幂等。
                _record_released_alert(
                    conn, state, append, shop, append_feed_id, "append",
                    append["alert_reason"], append["notify_eligible_at"], at, run_id,
                )


def eligible_alert_events(conn: sqlite3.Connection, shop: str, batch_key: str) -> list[sqlite3.Row]:
    """Return active review events for a collection run or an AI classification batch."""
    return conn.execute(f"""
        SELECT e.shop, e.feed_id, e.rate_type, e.detected_at, e.batch_key,
               r.item_id, r.item_title, r.parent_feed_id, r.emotion, r.sentiment, e.alert_reason, r.labels_json,
               r.content, r.media_json, r.occurred_at, r.handled_at
        FROM review_alert_events e
        JOIN watched_reviews r USING(shop, feed_id, rate_type)
        JOIN review_sync_state s USING(shop)
        JOIN watched_items w ON w.shop=e.shop AND w.item_id=r.item_id
        WHERE e.shop=? AND e.batch_key=? AND e.silent_reason IS NULL AND e.alert_reason IS NOT NULL
          AND {_ALERT_ELIGIBLE}
          AND r.handled_at IS NULL AND (r.is_default=0 OR r.media_json<>'[]')
          AND s.enabled=1 AND e.detected_at>=s.enabled_at AND w.enabled=1
        ORDER BY e.feed_id, e.rate_type
    """, (shop, batch_key)).fetchall()


def _row_get(row: sqlite3.Row, key: str, default: object = "") -> object:
    try:
        return row[key]
    except (IndexError, KeyError):
        return default


def _row_private_values(row: sqlite3.Row) -> tuple[str, ...]:
    return tuple(
        str(_row_get(row, key, "") or "").strip()
        for key in ("order_id", "main_order_id", "buyer_masked")
    )


def _batch_private_values(rows: list[sqlite3.Row]) -> tuple[str, ...]:
    values: list[str] = []
    seen: set[str] = set()
    for row in rows:
        for value in _row_private_values(row):
            if len(value) >= 2 and value not in seen:
                seen.add(value)
                values.append(value)
    return tuple(values)


def _raw_review_product(row: sqlite3.Row) -> dict[str, str]:
    return {
        "title": str(_row_get(row, "product_title") or _row_get(row, "item_title") or ""),
        "strengths": str(_row_get(row, "product_strengths") or ""),
        "weaknesses": str(_row_get(row, "product_weaknesses") or ""),
    }


def _review_product_context(row: sqlite3.Row,
                            private_values: tuple[str, ...] | None = None) -> dict[str, str]:
    private = _row_private_values(row) if private_values is None else tuple(private_values)

    def clean(value: object) -> str:
        text = str(value or "").strip()
        return ai.redact_review_text(text, private).strip() if text else ""

    return {key: clean(value) for key, value in _raw_review_product(row).items()}


def _reserve_sentiment(conn: sqlite3.Connection, shop: str, rows: list[sqlite3.Row],
                       model: str, at: datetime, notes: str = "") -> tuple[list[tuple[sqlite3.Row, str]], int]:
    claimed_rows: list[sqlite3.Row] = []
    consumed = 0

    def reserve(row: sqlite3.Row) -> bool:
        key = (shop, row["feed_id"], row["rate_type"])
        reserved = conn.execute(f"""
            UPDATE watched_reviews AS r SET ai_attempted_at=?, ai_model=?, ai_prompt_version=?
            WHERE r.shop=? AND r.feed_id=? AND r.rate_type=? AND r.sentiment='pending' AND r.is_default=0
              AND r.handled_at IS NULL AND r.content IS ? AND r.ai_attempted_at IS ?
              AND {_ORDER_NORMAL}
              AND EXISTS (SELECT 1 FROM watched_items w WHERE w.shop=r.shop AND w.item_id=r.item_id AND w.enabled=1)
        """, (_stamp(at), model, ai.REVIEW_SENTIMENT_PROMPT_VERSION, *key, row["content"], row["ai_attempted_at"]))
        return bool(reserved.rowcount)

    for row in rows:
        key = (shop, row["feed_id"], row["rate_type"])
        minimal_payload = ai.build_review_sentiment_payload(
            "", [(row["content"] or "", {})],
            private_values=_row_private_values(row), trim=True,
        )
        if ai.review_sentiment_payload_bytes(minimal_payload) > ai.REVIEW_BATCH_BYTES:
            conn.execute(f"""
                UPDATE watched_reviews AS r SET ai_error_code='text_too_long'
                WHERE r.shop=? AND r.feed_id=? AND r.rate_type=? AND r.sentiment='pending' AND r.is_default=0
                  AND r.handled_at IS NULL AND r.content IS ? AND r.ai_attempted_at IS ?
                  AND {_ORDER_NORMAL}
            """, (*key, row["content"], row["ai_attempted_at"]))
            consumed += 1
            continue
        candidate_rows = claimed_rows + [row]
        private_values = _batch_private_values(candidate_rows)
        entries = [(candidate["content"] or "", _raw_review_product(candidate)) for candidate in candidate_rows]
        full_payload = ai.build_review_sentiment_payload(
            notes, entries, private_values=private_values, trim=False,
        )
        if ai.review_sentiment_payload_bytes(full_payload) <= ai.REVIEW_BATCH_BYTES:
            if reserve(row):
                claimed_rows.append(row)
            consumed += 1
            continue
        if claimed_rows:
            break
        # 单条正文本身仍可识别，但完整背景放不下：独占一批，分类时保留正文并
        # 公平缩减 notes / 优劣势，避免反复领取或直接判 text_too_long。
        reserved = reserve(row)
        consumed += 1
        if reserved:
            claimed_rows.append(row)
            break
    if not claimed_rows:
        return [], consumed
    private_values = _batch_private_values(claimed_rows)
    claimed = [
        (row, ai.redact_review_text(row["content"] or "", private_values))
        for row in claimed_rows
    ]
    return claimed, consumed


def _claim_sentiment(db_path: Path, shop: str, model: str, at: datetime) -> tuple[list[tuple[sqlite3.Row, str]], int]:
    # 旧基线可能没有排队时间。识别与提醒分别判断，历史行只更新分类。
    notes = ai.get_review_sentiment_notes(db_path)
    with write_connection(db_path, background=True, row_factory=sqlite3.Row) as conn, immediate_transaction(conn):
        rows = conn.execute(f"""
            SELECT {_SENTIMENT_FIELDS}
            FROM watched_reviews r
            JOIN watched_items w USING (shop, item_id)
            LEFT JOIN review_product_context pc ON pc.shop = r.shop AND pc.item_id = r.item_id
            WHERE r.shop=? AND w.enabled=1
              AND r.sentiment='pending' AND r.handled_at IS NULL AND r.ai_attempted_at IS NULL
              AND r.ai_error_code IS NULL AND r.is_default=0
              AND {_ORDER_NORMAL}
              AND TRIM(r.content, ' ' || char(9, 10, 11, 12, 13, 160, 12288))<>''
            ORDER BY r.ai_queued_at DESC, r.feed_id, r.rate_type LIMIT ?
        """, (shop, ai.REVIEW_BATCH_SIZE)).fetchall()
        return _reserve_sentiment(conn, shop, rows, model, at, notes)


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
            row = _review_row_with_status(conn, *key)
            if row is None or row["ai_attempted_at"] != claim:
                continue
            order_status = row["order_status"]
            if order_status != "normal":
                # 领取后进入排除名单 / 变回待补单号：丢弃在途结果、错误与统计，
                # 恢复本次领取前的尝试信息（自动领取前通常为空），移出名单后可再次识别。
                # 只在本次领取仍未被并发更新替换时恢复，避免覆盖其他写入。
                conn.execute("""
                    UPDATE watched_reviews
                    SET ai_attempted_at=?, ai_model=?, ai_prompt_version=?
                    WHERE shop=? AND feed_id=? AND rate_type=? AND ai_attempted_at=?
                """, (original["ai_attempted_at"], original["ai_model"],
                      original["ai_prompt_version"], *key, claim))
                continue
            _, alert_silence, _ = _apply_alert_hold(conn, *key)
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
            if alert_silence:
                # 曾被排除 / 曾待补单号且仍未补号：AI 结果与待办照常恢复，但历史评价不补发提醒。
                _silence_inactive_alert(conn, *key, alert_silence)
            elif reason == "media_and_non_positive":
                # 带图待复核的行被 AI 判成非正面：优先非正面（同一条事件换成本因，绝不新增事件 / 重复提醒）。
                conn.execute("""
                    UPDATE review_alert_events SET alert_reason='media_and_non_positive'
                    WHERE shop=? AND feed_id=? AND rate_type=? AND alert_reason='media'
                """, key)
            eligible_at = row["notify_eligible_at"]
            baseline = _monitor_baseline(state) if state else None
            if (reason and alert_silence is None and not row["handled_at"]
                    and state and state["enabled"] and baseline and eligible_at):
                allowed = max(baseline, state["enabled_at"] or "") <= eligible_at and cutoff < eligible_at <= now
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


def _scan_taobao_live(item_ids: list[str], *, instance_id: str | None = None) -> Scan:
    """淘宝官网公开评价采集（延迟导入，未安装该模块时按取数失败处理）。

    ``scan_taobao`` 的 ``instance_id`` 是仅关键字参数，这里必须用关键字传入。
    """
    from .review_taobao import scan_taobao

    return scan_taobao(item_ids, instance_id=instance_id)


# 官网扫描工厂的契约：scanner(item_ids, *, instance_id=None) -> Scan（同 scan_taobao）。
TaobaoFactory = Callable[..., Scan]


def _scheduled_slot(state: sqlite3.Row, now: datetime) -> str | None:
    """One due slot per shop. Never replay missed intervals after a long pause."""
    if not state["enabled"]:
        return None
    minutes = state["interval_minutes"]
    current = now.astimezone(CN)
    last = state["last_scheduled_slot"]
    # The original hourly schedule starts at :25. Preserve this first window for
    # shops without an automatic run. Custom schedules start one interval after enable.
    if not last and minutes == 60 and not state["last_start"]:
        if not 25 <= current.minute <= 29:
            return None
        due = current.replace(minute=25, second=0, microsecond=0)
    else:
        raw = last or state["enabled_at"]
        if not raw:
            return None
        anchor = datetime.fromisoformat(raw)
        if anchor.tzinfo is None:
            anchor = anchor.replace(tzinfo=CN)
        anchor = anchor.astimezone(CN)
        due = anchor + timedelta(minutes=minutes)
    if state["last_start"]:
        # Include manual refreshes and slow requests in the cooldown.
        previous = datetime.fromisoformat(state["last_finish"] or state["last_start"])
        due = max(due, previous.astimezone(CN) + timedelta(minutes=minutes))
    if current < due:
        return None
    # Stable id during retries in the same window, even if the queue is busy.
    due += ((current - due) // timedelta(minutes=minutes)) * timedelta(minutes=minutes)
    return due.strftime("%Y-%m-%dT%H:%M")


_SCHEDULE_QUERY = """
    SELECT s.*, r.started_at AS last_start, r.finished_at AS last_finish
    FROM review_sync_state s LEFT JOIN sync_runs r ON r.run_id=s.last_run_id
"""


class ReviewService:
    def __init__(self, db_path: Path, *, transport_factory: TransportFactory = open_live_transport,
                 taobao_factory: TaobaoFactory | None = None,
                 on_sync_failure: FailureHook | None = None, clock: Callable[[], datetime] | None = None,
                 on_run_complete: Callable[[Path, str, str, str], None] | None = None):
        self.db_path = db_path
        self.transport_factory = transport_factory
        self.taobao_factory = taobao_factory
        self.on_sync_failure = on_sync_failure
        self.on_run_complete = on_run_complete
        self.clock = clock or (lambda: datetime.now(CN))
        self._pending_shops: dict[str, str] = {}

    def _taobao_scanner(self) -> TaobaoFactory | None:
        """官网采集能力：显式注入的工厂，或默认千牛取数通道时用真实官网采集。

        自定义 transport_factory 的测试（未给 taobao_factory）不启用官网路径，
        保证既有离线测试不会意外联网。
        """
        if self.taobao_factory is not None:
            return self.taobao_factory
        if self.transport_factory is open_live_transport:
            return _scan_taobao_live
        return None

    @staticmethod
    def _binding_token(conn, shop):
        binding = _read_binding(conn, shop)
        targets = _taobao_targets(conn, shop)
        if not _valid_binding(binding) and not targets:
            raise BindingRequired(shop)
        state = _state(conn, shop)
        generation = state["config_generation"] if state is not None else 0
        identity = [binding.instance_id, binding.tenant_id, binding.uid] if binding else None
        fingerprint = hashlib.sha256(_json([identity, targets]).encode()).digest()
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

    def start(self, shop: str, *, slot: str | None = None, scheduled_at: datetime | None = None) -> dict | None:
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
                accepted = self._accept(shop, run_id, slot, scheduled_at=scheduled_at)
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

    def _accept(self, shop: str, run_id: str, slot: str | None, *, expected=None, scheduled_at=None) -> sqlite3.Row | None:
        with write_connection(self.db_path, background=True, row_factory=sqlite3.Row) as conn, immediate_transaction(conn):
            _ensure_state(conn, shop)
            state = _state(conn, shop)
            if slot is not None:
                bound = _valid_binding(_read_binding(conn, shop))
                due = _schedule_due(_local_pause(state), bound, _taobao_available(conn, shop))
                scheduled = conn.execute(_SCHEDULE_QUERY + " WHERE s.shop=?", (shop,)).fetchone()
                if not due or _scheduled_slot(scheduled, scheduled_at or self.clock()) != slot:
                    return None
                if expected is not None and state["config_generation"] != expected[1]:
                    return None
            self._verify_token(conn, shop, expected)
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
        outage = coverage = reason = context = fallback_reason = None
        generation = start_state["config_generation"]
        try:
            try:
                coverage = self._collect(shop, run_id, start_state, expected=expected,
                                         cancel_check=cancel_check, seal_commit=seal_commit)
            except TaskCancelled:
                raise
            except ReviewFailure as exc:
                reason = exc.code
                context = getattr(exc, "sync_context", None)
                fallback_reason = getattr(exc, "fallback_reason", None)
            except Exception:
                reason = "fetch_failed"
                LOG.warning("评价采集失败")
            if reason is not None:
                if seal_commit is not None:
                    seal_commit()
                outage = self._failed(shop, run_id, reason, generation, context=context, fallback_reason=fallback_reason)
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
            batches = conn.execute(f"""
                SELECT DISTINCT e.batch_key
                FROM review_alert_events e
                JOIN watched_reviews r USING (shop, feed_id, rate_type)
                JOIN review_sync_state s USING (shop)
                JOIN watched_items w USING (shop, item_id)
                WHERE e.shop=? AND e.silent_reason IS NULL AND e.alert_reason IS NOT NULL
                  AND {_ALERT_ELIGIBLE}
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
        # Limit background recognition to eight batches. Larger backlogs resume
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
            rows = [row for row, _ in claimed]
            batch = ai.ReviewSentimentBatch(
                [text for _, text in claimed],
                [_raw_review_product(row) for row in rows],
                private_values=_batch_private_values(rows),
            )
            labels = ai.classify_review_sentiment(self.db_path, batch, runtime)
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
        except ai.ReviewPayloadTooLong:
            labels, error = {}, "text_too_long"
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
        scope = f"""
            FROM watched_reviews r JOIN watched_items w USING (shop, item_id)
            LEFT JOIN review_product_context pc ON pc.shop = r.shop AND pc.item_id = r.item_id
            WHERE r.shop=? AND w.enabled=1 AND (?='' OR r.item_id=?)
              AND r.sentiment='pending' AND r.handled_at IS NULL AND r.is_default=0
              AND {_ORDER_NORMAL}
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
        notes = ai.get_review_sentiment_notes(self.db_path)
        while offset < len(rows):
            check_cancel(cancel_check)
            claimed_at = self.clock()
            with write_connection(self.db_path, background=True) as conn, immediate_transaction(conn):
                claimed, consumed = _reserve_sentiment(
                    conn, shop, rows[offset:offset + ai.REVIEW_BATCH_SIZE],
                    runtime["effective_model"], claimed_at, notes,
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
        """Run collection and annotate any ReviewFailure with where it actually failed."""
        context = {"source": SOURCE_QIANNIU, "fallback_attempted": False, "fallback_reason": None}
        try:
            return self._collect_run(shop, run_id, start_state, context, expected, cancel_check, seal_commit)
        except ReviewFailure as exc:
            if getattr(exc, "sync_context", None) is None:
                exc.sync_context = context
            raise

    def _collect_run(self, shop: str, run_id: str, start_state: sqlite3.Row, context: dict,
                     expected, cancel_check, seal_commit) -> str:
        check_cancel(cancel_check)
        with read_connection(self.db_path, row_factory=sqlite3.Row) as conn:
            conn.execute("BEGIN")
            self._verify_token(conn, shop, expected)
            binding = _read_binding(conn, shop)
            valid_binding = _valid_binding(binding)
            if valid_binding and binding.uid is not None:
                _require_single_shop(conn, shop)
            targets = _taobao_targets(conn, shop)
        from . import login_recovery
        scanner = self._taobao_scanner()
        result = None
        source = SOURCE_QIANNIU
        fallback_code = None
        batch: list[str] = []
        next_cursor = 0
        covered_all = True
        is_live_run = self.transport_factory is open_live_transport or scanner is _scan_taobao_live
        with _managed_shop_browser_session(self.db_path if is_live_run else None) as managed_ready:
            if not valid_binding and managed_ready and self.transport_factory is open_live_transport:
                if auto_bind_shop_if_matched(self.db_path, shop, probe_if_missing=True):
                    with read_connection(self.db_path, row_factory=sqlite3.Row) as conn:
                        binding = _read_binding(conn, shop)
                        valid_binding = _valid_binding(binding)
                        if valid_binding and binding.uid is not None:
                            _require_single_shop(conn, shop)
            if valid_binding:
                anchors = {tuple(key) for key in json.loads(start_state["anchors_json"])}
                def read_seller():
                    with self.transport_factory(binding) as transport:
                        return _scan(transport, binding, anchors, start_state["baseline_at"] is not None,
                                       cancel_check=cancel_check)
                try:
                    result = login_recovery.run(self.db_path, shop, SOURCE_QIANNIU, read_seller,
                                                ReviewFailure, cancel_check)
                except login_recovery.Paused as exc:
                    raise ReviewFailure("risk" if exc.reason in ("risk", "challenge") else "login") from None
                except ReviewFailure as exc:
                    # 登录失效 / 普通取数失败（含取数桥不可用）才能改走官网；风控与身份核验不回退。
                    if exc.code in TAOBAO_FALLBACK_CODES and targets and scanner is not None:
                        fallback_code = exc.code
                        result = None
                    else:
                        raise
                if (result is not None and not result.scanned_first_page and not result.reviews
                        and targets and scanner is not None):
                    # 千牛第一页无效、一条数据都没拿到：不当作“部分成功”，按普通取数失败改走官网。
                    fallback_code = "fetch_failed"
                    result = None
            elif not targets or scanner is None:
                raise ReviewFailure("binding_required")
            else:
                fallback_code = "binding_required"
            if result is None:
                source = SOURCE_TAOBAO
                context.update(source=SOURCE_TAOBAO, fallback_attempted=bool(valid_binding),
                               fallback_reason=fallback_code)
                batch, next_cursor, covered_all = _taobao_batch(targets, start_state["taobao_cursor"])
                token = collection_check.set(cancel_check)
                try:
                    check_cancel(cancel_check)
                    def read_buyer():
                        shared = login_recovery.selected(self.db_path, shop)
                        if shared and scanner is _scan_taobao_live:
                            from .review_taobao import scan_taobao
                            return scan_taobao(batch, instance_id=shared.instance_id, expected_uid=shared.uid)
                        return scanner(batch, instance_id=binding.instance_id if valid_binding else None)
                    result = login_recovery.run(self.db_path, shop, SOURCE_TAOBAO, read_buyer,
                                                ReviewFailure, cancel_check)
                except login_recovery.Paused as exc:
                    raise TaobaoFallbackFailure("risk" if exc.reason in ("risk", "challenge") else "login",
                                                fallback_code) from None
                except ReviewFailure as exc:
                    raise TaobaoFallbackFailure(exc.code, fallback_code) from None
                finally:
                    collection_check.reset(token)

        check_cancel(cancel_check)
        at = self.clock()
        now = _stamp(at)
        if source == SOURCE_QIANNIU:
            report_coverage = result.coverage
        else:
            # 官网单次只扫一批关注商品（超过上限时按游标轮转）：分批结果只能算部分覆盖。
            report_coverage = result.coverage if covered_all else "partial"
        complete = report_coverage == "complete"
        current_anchor_map: dict[str, list[str]] = {}
        for item_id, feed in (result.anchors if source == SOURCE_TAOBAO else []):
            current_anchor_map.setdefault(item_id, []).append(feed)
        with write_connection(self.db_path, background=True, row_factory=sqlite3.Row) as conn, immediate_transaction(conn):
            current_binding = _read_binding(conn, shop)
            if current_binding != binding or _valid_binding(current_binding) != valid_binding:
                # 绑定在采集期间变化（含原先无绑定、现在有了绑定）都不能把这次结果写进新配置代次。
                raise ReviewFailure("binding_changed")
            if valid_binding and binding.uid is not None:
                _require_single_shop(conn, shop)
            state = _state(conn, shop)
            if state["config_generation"] != start_state["config_generation"]:
                raise ReviewFailure("config_changed")
            if source == SOURCE_TAOBAO and _taobao_targets(conn, shop) != targets:
                # 关注商品目标集在采集期间变了：这批官网结果对不上当前要监控的商品。
                raise ReviewFailure("config_changed")
            if (source == SOURCE_TAOBAO and report_coverage == "complete"
                    and _taobao_anchor_gap(_taobao_anchor_state(state["taobao_anchors_json"]),
                                           current_anchor_map)):
                # 官网首页锚点与上次成功观测的首页锚点完全不重叠：断档（例如高峰超过 20 条窗口），
                # 不能把这次当成“和上次接上”。
                report_coverage = "coverage_gap"
                complete = False
            if seal_commit is not None:
                seal_commit()
            _persist_reviews(conn, state, result, run_id, at, source=source)
            first_page = now if result.scanned_first_page else None
            if source == SOURCE_QIANNIU:
                # 断档时仍以前后两次有效首页作比较，避免一直拿已翻出首页的旧评价判断。
                save_anchors = complete or result.coverage == "coverage_gap"
                conn.execute("""
                    UPDATE review_sync_state SET
                        baseline_at=CASE WHEN ? THEN COALESCE(baseline_at, ?) ELSE baseline_at END,
                        anchors_json=CASE WHEN ? THEN ? ELSE anchors_json END,
                        last_sync_at=COALESCE(?, last_sync_at), coverage=?,
                        last_source='qianniu', fallback_reason=NULL, last_error_source=NULL
                    WHERE shop=?
                """, (complete, now, save_anchors, _json(result.anchors), first_page,
                      report_coverage, shop))
            else:
                # 官网只能覆盖本店启用的关注商品：不写千牛全店 anchors_json，也不设千牛全店基线。
                # 官网的监控起始时间只要拿到有效页就建（受 30 商品上限轮转时永远不会 complete），
                # 基线之前的老评价因此不会被补发（_eligible_since 按基线筛）。
                # 首页锚点按商品合并（轮转未采到的商品保留原锚点与观测时间）并记下观测时间，
                # 供“只精确到天的当日新主评”证明本次新增。
                merged_anchors = (_taobao_anchor_merge(state["taobao_anchors_json"], result.anchors, now,
                                                       tuple(getattr(result, "empty_items", ()) or ()))
                                  if result.scanned_first_page else None)
                conn.execute("""
                    UPDATE review_sync_state SET
                        taobao_baseline_at=CASE WHEN ? THEN COALESCE(taobao_baseline_at, ?) ELSE taobao_baseline_at END,
                        taobao_anchors_json=CASE WHEN ? THEN ? ELSE taobao_anchors_json END,
                        taobao_cursor=?,
                        last_sync_at=COALESCE(?, last_sync_at), coverage=?,
                        last_source='taobao', fallback_reason=?, last_error_source=NULL
                    WHERE shop=?
                """, (result.scanned_first_page, now,
                      merged_anchors is not None, _json(merged_anchors) if merged_anchors is not None else None,
                      next_cursor, first_page, report_coverage,
                      fallback_code, shop))
            clear_pause = complete if source == SOURCE_QIANNIU else result.scanned_first_page
            if clear_pause:
                _set_pause(conn, shop, None, None)
            _finish_run(conn, run_id, now, "ok" if complete else "partial", report_coverage)
        return report_coverage

    def _failed(self, shop: str, run_id: str, code: str, generation: int, *,
                fallback_reason: str | None = None, context: dict | None = None) -> SyncFailure | None:
        context = context or {}
        now = _stamp(self.clock())
        with write_connection(self.db_path, background=True, row_factory=sqlite3.Row) as conn, immediate_transaction(conn):
            _finish_run(conn, run_id, now, "error", code)
            state = _state(conn, shop)
            # 旧 run 只收尾自己这一行：配置代次已变（开关切换 / 重设）就不再写当前配置的暂停与回退字段，
            # 也不发通知；否则旧快照能把新代次的状态改掉。
            current = state is not None and state["config_generation"] == generation
            if current:
                # 本次失败来自哪条采集路径（千牛 / 淘宝官网）：不能靠 last_source 推断。
                source = context.get("source")
                conn.execute("UPDATE review_sync_state SET last_error_source=? WHERE shop=?",
                             (source if source in (SOURCE_QIANNIU, SOURCE_TAOBAO) else None, shop))
            if current and fallback_reason is not None:
                # 回退也没成功：清掉旧的 fallback_reason，避免把上次的“已回退”当成本次结果。
                conn.execute("UPDATE review_sync_state SET fallback_reason=NULL WHERE shop=?", (shop,))
            if current and code in ("login", "risk"):
                previous_pause = _local_pause(state)
                # 旧 login 暂停（千牛登录失效，定时会按官网条件重试）遇到风控必须升级为 risk，
                # 否则会一直保持 login 被定时反复重试。风控也不降级回 login。
                upgrade = code == "risk" and previous_pause == "login"
                if not previous_pause or upgrade:
                    _set_pause(conn, shop, code, now)
                    if state["enabled"]:
                        return SyncFailure(code, source=context.get("source"),
                                           fallback_attempted=bool(context.get("fallback_attempted")),
                                           fallback_reason=context.get("fallback_reason"))
        return None

    def scheduler_tick(self, now: datetime, *, submit=None) -> None:
        from . import login_recovery
        if login_recovery.status(self.db_path)["paused"]:
            return
        with read_connection(self.db_path, row_factory=sqlite3.Row) as conn:
            rows = conn.execute(_SCHEDULE_QUERY + """
                WHERE s.enabled=1 ORDER BY s.last_scheduled_slot, s.shop
            """).fetchall()
            due = {}
            for row in rows:
                slot = _scheduled_slot(row, now)
                if slot and _schedule_due(_local_pause(row), _valid_binding(_read_binding(conn, row["shop"])),
                                          _taobao_available(conn, row["shop"])):
                    due[row["shop"]] = slot

        # Preserve FIFO when the shared collection lease is busy. Keep at most
        # one current intent per shop and drop disabled/paused/obsolete entries.
        self._pending_shops = {shop: due[shop] for shop in self._pending_shops if shop in due}
        self._pending_shops.update(due)
        for shop, slot in list(self._pending_shops.items()):
            try:
                if submit is not None:
                    submit(shop, slot=slot)
                elif self.start(shop, slot=slot, scheduled_at=now):
                    del self._pending_shops[shop]
                    return
            except BindingRequired:
                pass
            except CollectionBusy:
                return
            del self._pending_shops[shop]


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


def _taobao_rotation_view(conn: sqlite3.Connection, shop: str, row: sqlite3.Row | None) -> dict:
    """官网轮转进度：单次最多扫 ``limit`` 个商品，超出的按游标分批，逐轮覆盖全部关注商品。"""
    total = len(_taobao_targets(conn, shop))
    limit = _taobao_scan_limit()
    rotating = total > limit
    cursor = row["taobao_cursor"] if row is not None else 0
    return {"cursor": cursor % total if total else 0, "total": total, "limit": limit,
            "rotating": rotating}


def _sync_view(conn: sqlite3.Connection, shop: str) -> dict:
    row = conn.execute("""
        SELECT s.*, r.status AS run_status, r.summary AS run_summary
        FROM review_sync_state s LEFT JOIN sync_runs r ON r.run_id=s.last_run_id
        WHERE s.shop=?
    """, (shop,)).fetchone()
    binding = _binding_view(conn, shop)
    available = _taobao_available(conn, shop)
    rotation = _taobao_rotation_view(conn, shop, row)
    if row is None:
        return {"status": "idle", "running": False, "last_run_id": None, "last_sync_at": None,
                "coverage": None, "coverage_gap": None, "paused_reason": None, "enabled": False,
                "last_error": None, "last_error_source": None, "bound": binding is not None, "binding": binding,
                "taobao_available": available, "taobao_rotation": rotation,
                "last_source": None, "fallback_reason": None}

    pause = _local_pause(row)
    running = row["run_status"] == "running"
    if running:
        status = "running"
    elif pause:
        status = "paused"
    else:
        status = row["run_status"] or "idle"

    error = None
    if row["run_status"] == "error":
        summary = row["run_summary"]
        error = summary if summary in FAILURE_CODES else "interrupted"
    if error in ("login", "risk") and not pause and row["device_pauses"] is not None:
        # A different OS owns that failed login, or this one has already recovered.
        error = None
        status = "idle"
    # The frozen frontend reads coverage_gap separately to render its status note.
    gap = "本次评价与上次确认的评价未能接上" if row["coverage"] == "coverage_gap" else None
    return {"status": status, "running": running, "last_run_id": row["last_run_id"],
            "last_sync_at": row["last_sync_at"], "coverage": row["coverage"], "coverage_gap": gap,
            "paused_reason": pause, "enabled": bool(row["enabled"]), "last_error": error,
            "last_error_source": row["last_error_source"] if error else None,
            "bound": binding is not None, "binding": binding,
            "taobao_available": available, "taobao_rotation": rotation,
            "last_source": row["last_source"], "fallback_reason": row["fallback_reason"]}


def _config_view(conn: sqlite3.Connection, shop: str) -> dict:
    state = _state(conn, shop)
    return {"shop": shop, "enabled_at": state["enabled_at"] if state else None,
            "interval_minutes": state["interval_minutes"] if state else 60,
            "scheduler_enabled": review_scheduler_enabled(),
            "baseline_at": _monitor_baseline(state) if state else None, **_sync_view(conn, shop)}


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


def set_interval(db_path: Path, shop: str, interval_minutes: int) -> dict:
    shop = _key(shop, "shop")
    if type(interval_minutes) is not int or not 5 <= interval_minutes <= 1440:
        raise ValueError("监控间隔须为 5 至 1440 分钟的整数")
    with write_connection(db_path, row_factory=sqlite3.Row) as conn, immediate_transaction(conn):
        _ensure_state(conn, shop)
        conn.execute("UPDATE review_sync_state SET interval_minutes=? WHERE shop=?", (interval_minutes, shop))
        return _config_view(conn, shop)


def set_config(db_path: Path, shop: str, enabled: bool) -> dict:
    shop = _key(shop, "shop")
    if type(enabled) is not bool:
        raise ValueError("enabled 必须为布尔值")
    with write_connection(db_path, row_factory=sqlite3.Row) as conn, immediate_transaction(conn):
        _ensure_state(conn, shop)
        conn.execute("""
            UPDATE review_sync_state SET enabled=?, enabled_at=?, last_scheduled_slot=NULL, baseline_at=NULL, anchors_json='[]',
                taobao_baseline_at=NULL, taobao_anchors_json='[]', taobao_cursor=0,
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


@contextmanager
def _managed_shop_browser_session(db_path: Path | None):
    """按需唤醒已启用的店铺内置无感后台浏览器，用完刷新活跃时间。"""
    if db_path is None:
        yield False
        return
    from . import browser as managed_browser

    try:
        cfg = managed_browser.get_browser_config(db_path, role="shop")
    except Exception:
        yield False
        return
    if not cfg.get("enabled"):
        yield False
        return
    mgr = managed_browser.get_manager()
    wake = mgr.ensure_ready_for_collection(db_path)
    try:
        yield bool(wake.get("ready"))
    finally:
        mgr.mark_activity()


def _facts_from_listed(shop: str, listed: object) -> dict[str, str] | None:
    if not isinstance(listed, dict):
        return None
    current = listed.get("current")
    if not isinstance(current, dict) or not current.get("loggedIn"):
        return None
    uid = str(current.get("uid") or "").strip()
    nick = str(current.get("nick") or "").strip()
    instance = str(listed.get("browser_binding") or "").strip()
    if not uid or not instance or not _shop_matches(shop, nick):
        return None
    return {"uid": uid, "nick": nick, "instance": instance}


def auto_bind_shop_if_matched(
    db_path: Path,
    shop: str,
    *,
    listed: object = None,
    probe_if_missing: bool = False,
) -> dict | None:
    """四平台共用店铺账号时，静默完成或刷新千牛店铺防串店绑定；任何不匹配/冲突一律 fail-closed 不写入。"""
    shop_name = str(shop or "").strip()
    if not shop_name:
        return None
    from . import login_recovery
    try:
        if login_recovery.status(db_path)["enabled"]:
            return None
        with read_connection(db_path, row_factory=sqlite3.Row) as conn:
            existing = _read_binding(conn, shop_name)
        valid_existing = _valid_binding(existing)
    except Exception:
        return None

    facts = _facts_from_listed(shop_name, listed)
    if facts is not None:
        if (valid_existing
                and existing is not None
                and existing.uid == facts["uid"]
                and existing.instance_id == facts["instance"]):
            return None
    elif not valid_existing and probe_if_missing:
        probed, _ = _probe_bridge(shop_name)
        if probed is None:
            return None
        facts = probed
    else:
        return None

    try:
        bind_shop(
            db_path,
            shop=shop_name,
            uid=facts["uid"],
            single_shop=True,
            instance_id=facts["instance"],
        )
        with write_connection(db_path, row_factory=sqlite3.Row) as conn, immediate_transaction(conn):
            _clear_binding_error(conn, shop_name)
            return _binding_view(conn, shop_name)
    except ValueError:
        return None


def probe_binding(shop: str, *, db_path: Path | None = None) -> dict:
    """页面一键检测：只读握手探测当前浏览器里的取数桥与登录店铺，不写库。"""
    with _managed_shop_browser_session(db_path):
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
    from . import login_recovery
    if login_recovery.status(db_path)["enabled"]:
        raise ValueError("重新绑定前，请先在账号与连接关闭共享登录")
    with _managed_shop_browser_session(db_path):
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
    """按商品统计未处理的评价数（只算可见行：无媒体默认模板只进 unhandled_default）。

    unhandled_actionable / unhandled_pending / unhandled_non_positive / unhandled_media_review
    都排除了隐藏的默认评价（``_HIDDEN_DEFAULT``），隐藏了多少单独记在 ``unhandled_default``；
    ``unhandled_media``（旧字段）本来就是「有媒体」的计数，隐藏的默认评价没有媒体，不受影响。
    """
    columns = ("unhandled_actionable", "unhandled_pending", "unhandled_media", "unhandled_non_positive",
               "unhandled_media_review", "unhandled_default")
    rows = conn.execute(f"""
        SELECT w.item_id,
               COUNT(CASE WHEN {_ACTIONABLE} THEN 1 END),
               COUNT(CASE WHEN {_PENDING_TEXT} THEN 1 END),
               COUNT(CASE WHEN {_HAS_MEDIA} THEN 1 END),
               COUNT(CASE WHEN {_NON_POSITIVE} AND NOT {_HIDDEN_DEFAULT} THEN 1 END),
               COUNT(CASE WHEN {_MEDIA_REVIEW} AND NOT {_HIDDEN_DEFAULT} THEN 1 END),
               COUNT(CASE WHEN {_HIDDEN_DEFAULT} THEN 1 END)
        FROM watched_items w
        LEFT JOIN watched_reviews r ON r.shop=w.shop AND r.item_id=w.item_id AND r.handled_at IS NULL
            AND {_ORDER_NORMAL}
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
                       {_ACTIONABLE_NORMAL} AND ({_REVIEW_FILTER_SQL[view_filter]}) AS matches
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


def _cursor(cursor: str, scope: str) -> tuple[int | None, str, str, str]:
    """解码并校验游标：返回 ``(tier, sort_at, feed_id, rate_type)``。

    ``tier`` 只在「待处理（actionable）全局优先序」里出现（0 非正面 / 1 待复核 / 2 待识别），
    其它筛选（统一按最新排序）用 ``None``。游标绑定 scope（shop / item_id / filter / handled /
    hide_default）与排序方式，换了筛选、商品维度或默认隐藏开关都解不出来（400）。
    版本 2 起带排序档位；版本 1 的旧格式一律视为无效（scope 也已变）。
    """
    if len(cursor) > 1600 or not re.fullmatch(r"[A-Za-z0-9_-]+", cursor):
        raise ValueError("无效的 cursor")
    try:
        packed = base64.urlsafe_b64decode(cursor + "=" * (-len(cursor) % 4))
        decoded = json.loads(packed)
        if not isinstance(decoded, list) or len(decoded) != 6:
            raise ValueError("无效的 cursor")
        version, saved_scope, tier, sort_at, feed_id, rate_type = decoded
        if (type(version) is int and version == 2 and saved_scope == scope
                and (tier is None or (type(tier) is int and 0 <= tier <= 2))
                and isinstance(sort_at, str) and _source_time(sort_at) == sort_at
                and _valid_key(feed_id) and isinstance(rate_type, str) and rate_type in RATE_TYPES
                and _encode_cursor(scope, sort_at, feed_id, rate_type, tier) == cursor):
            return tier, sort_at, feed_id, rate_type
    except (ValueError, TypeError, binascii.Error):
        pass
    raise ValueError("无效的 cursor")


def _encode_cursor(scope: str, sort_at: str, feed_id: str, rate_type: str,
                   tier: int | None = None) -> str:
    packed = _json([2, scope, tier, sort_at, feed_id, rate_type]).encode()
    return base64.urlsafe_b64encode(packed).rstrip(b"=").decode()


def _api_item(row: sqlite3.Row) -> dict:
    keys = row.keys()
    main_order_id, order_id = row["main_order_id"], row["order_id"]
    context_main = row["context_main_order_id"] if "context_main_order_id" in keys else None
    context_order = row["context_order_id"] if "context_order_id" in keys else None
    if row["rate_type"] == "append":
        # 追评继承同店同商品关联主评的订单信息：自身字段缺失或为旧版采集写入的
        # 无效占位值时，优先继承主评的有效订单号，保证复制单号与 SQL 口径一致。
        if not is_valid_order_id(main_order_id):
            if is_valid_order_id(context_main) or not main_order_id:
                main_order_id = context_main
        if not is_valid_order_id(order_id):
            if is_valid_order_id(context_order) or not order_id:
                order_id = context_order
    result = {field: row[field] for field in (
        "feed_id", "rate_type", "parent_feed_id", "item_id", "item_title", "content",
        "occurred_at", "append_days", "buyer_masked", "main_order_id", "order_id", "handled_at",
        "reply_content", "reply_at", "first_seen_at", "sentiment", "alert_reason", "review_version",
    )}
    result.update(main_order_id=main_order_id, order_id=order_id)
    order = main_order_id or order_id
    if row["rate_type"] == "append" and not is_valid_order_id(order):
        # 旧追评可能带非数字占位号：若主评侧有有效号码则优先复制有效号码，
        # 否则保留旧行为（非数字值原样返回）以兼容历史数据与旧测试。
        for candidate in (main_order_id, order_id, context_main, context_order):
            if is_valid_order_id(candidate):
                order = candidate
                break
    order_status = row["order_status"] if "order_status" in keys else "normal"
    if row["is_default"]:
        has_media = bool(json.loads(row["media_json"]))
        result.update(sentiment="not_applicable" if has_media else "empty",
                      alert_reason="media" if has_media else None)
    return {
        **result, "labels": json.loads(row["labels_json"]), "media": json.loads(row["media_json"]),
        "emotion": {"non_positive": "negative", "positive": "positive", "pending": "pending"}.get(result["sentiment"]),
        "order_status": order_status,
        "copy_order_no": order, "qianniu_order_url": ORDER_URL if order else None,
        "handled": row["handled_at"] is not None,
        "is_default": bool(row["is_default"]),
        "seller_replied": None if row["seller_replied"] is None else bool(row["seller_replied"]),
    }


def _hide_default_flag(fields: Mapping[str, str]) -> bool:
    """``hide_default``：默认 1（隐藏无媒体默认模板），只认 0 / 1 两个值。"""
    value = fields.get("hide_default", "1")
    if value not in ("0", "1"):
        raise ValueError("hide_default 必须为 0 或 1")
    return value == "1"


def list_reviews(db_path: Path, args: Mapping[str, list[str]]) -> dict:
    """Return a current-shop page. Unknown fields and exhausted cursors are JSON null.

    Defaults are actionable, unhandled, 20 rows and hide_default=1. media_append is
    independent of emotion and matches any append or a main rate with recognized media.
    ``excluded`` / ``awaiting_order`` are dedicated filters for the shop's order-number
    exclusion list; those rows stay visible in ``all`` but never enter counts, batch
    handling, AI classification or alerts. Every item carries ``order_status``
    (``normal`` / ``excluded`` / ``awaiting_order``).
    ``actionable`` is globally ordered non_positive → media_review → pending (then latest
    inside each tier), before SQL LIMIT, so a non-positive old review is never squeezed
    out of page 1 by newer media or pending rows. ``hide_default=1`` drops platform
    default templates with no media from every page and unhandled count (they still count
    in ``unhandled_default``); defaults with media stay visible for review. The cursor is
    opaque and bound to shop/item/filter/handled/hide_default and to the ordering
    (tiered for actionable), so a cursor reused with another filter/item or hidden mode
    is refused. Counts are shop-wide for enabled watched products and include zeroes.
    """
    fields = query_fields(args, {"shop", "item_id", "filter", "handled", "limit", "cursor", "hide_default"})
    shop = fields["shop"]
    item_id = _key(fields["item_id"], "item_id") if "item_id" in fields else None
    view_filter, handled = fields.get("filter", "actionable"), fields.get("handled", "unhandled")
    if view_filter not in _REVIEW_FILTER_SQL or handled not in ("unhandled", "all"):
        raise ValueError("无效的评价筛选参数")
    hide_default = _hide_default_flag(fields)
    limit = fields.get("limit", "20")
    if not re.fullmatch(r"[0-9]{1,3}", limit) or not 1 <= int(limit) <= 100:
        raise ValueError("limit 必须为 1 至 100 的整数")
    page_size = int(limit)
    tiered = view_filter in _TIERED_FILTERS
    order_by = _TIERED_ORDER_BY if tiered else _LATEST_ORDER_BY

    conditions = ["r.shop=?", "w.enabled=1"]
    params = [shop]
    if item_id is not None:
        conditions.append("r.item_id=?")
        params.append(item_id)
    if handled == "unhandled":
        conditions.append("r.handled_at IS NULL")
    if hide_default:
        conditions.append(f"NOT {_HIDDEN_DEFAULT}")
    conditions.append(_REVIEW_FILTER_SQL[view_filter])

    # scope 绑定 shop / item_id / filter（排序方式由 filter 决定）/ handled / hide_default：串用旧游标一律 400。
    scope = hashlib.sha256(_json([shop, item_id, view_filter, handled, hide_default]).encode()).hexdigest()
    if "cursor" in fields:
        tier, sort_at, feed_id, rate_type = _cursor(fields["cursor"], scope)
        if tiered and tier is None or not tiered and tier is not None:
            raise ValueError("无效的 cursor")
        if tiered:
            conditions.append(f"({_ACTIONABLE_TIER}>? OR ({_ACTIONABLE_TIER}=? AND "
                              "(r.sort_at, r.feed_id, r.rate_type)<(?, ?, ?)))")
            params.extend([tier, tier, sort_at, feed_id, rate_type])
        else:
            conditions.append("(r.sort_at, r.feed_id, r.rate_type)<(?, ?, ?)")
            params.extend([sort_at, feed_id, rate_type])
    _recover_orphaned_review(db_path, shop)
    with read_connection(db_path, row_factory=sqlite3.Row) as conn:
        conn.execute("BEGIN")
        rows = conn.execute(f"""
            SELECT r.*, {_ORDER_STATUS} AS order_status{f', {_ACTIONABLE_TIER} AS tier_rank' if tiered else ''},
                   p.feed_id AS context_id, p.content AS context_content,
                   p.occurred_at AS context_time, p.is_default AS context_default,
                   p.main_order_id AS context_main_order_id, p.order_id AS context_order_id
            FROM watched_reviews r JOIN watched_items w USING(shop, item_id)
            LEFT JOIN watched_reviews p ON r.rate_type='append' AND p.rate_type='main'
                AND p.shop=r.shop AND p.item_id=r.item_id AND p.feed_id=r.parent_feed_id
            WHERE {' AND '.join(conditions)}
            ORDER BY {order_by}
            LIMIT ?
        """, (*params, page_size + 1)).fetchall()
        counts = _review_counts(conn, shop)
        sync = _sync_view(conn, shop)
        # 商品切换卡始终展示本店所有关注商品，包括当前筛选下没有评价的商品。
        contexts = {}
        if "cursor" not in fields:
            contexts = {
                row["item_id"]: {"strengths": row["strengths"], "weaknesses": row["weaknesses"]}
                for row in conn.execute("""
                    SELECT pc.item_id, pc.strengths, pc.weaknesses
                    FROM review_product_context pc JOIN watched_items w USING (shop, item_id)
                    WHERE pc.shop=? AND w.enabled=1
                """, (shop,))
            }

    next_cursor = None
    if len(rows) > page_size:
        last = rows[page_size - 1]
        next_cursor = _encode_cursor(scope, last["sort_at"], last["feed_id"], last["rate_type"],
                                     last["tier_rank"] if tiered else None)
    # 主评只提供展示上下文，不增加列表条目，也不带可操作的主评键。
    items = []
    for row in rows[:page_size]:
        item = _api_item(row)
        if row["rate_type"] == "append":
            item["parent_review"] = None if row["context_id"] is None else {
                "content": row["context_content"], "occurred_at": row["context_time"],
                "is_default": bool(row["context_default"]),
            }
        items.append(item)
    result = {"shop": shop, "items": items, "next_cursor": next_cursor,
              "sync": sync, "counts": counts}
    if "cursor" not in fields:
        result["product_contexts"] = contexts
    return result
