"""Read-only competitor product monitoring backed by SQLite and the shared queue.

This module stores monitored product links (keyed by the canonical item id),
a bounded time-series of snapshots, and one explicit buyer-side browser
instance.  Collection runs through the application's global task queue so it
shares the database collection lease with every other collection path.  It
never uses the seller session, cookies or tokens, and never stores raw input
URLs, tracking parameters or raw source error text.

Public HTTP helpers:
    list_competitors(db_path, args) -> {"items": [...], "config": {...}}
    save_item(db_path, body)        -> item object
    save_config(db_path, body)      -> {"ok": True, "config": {...}}
    submit_fetch(queue, service, item_id, trigger="manual") -> accepted task
"""
from __future__ import annotations

from collections.abc import Mapping
from contextlib import contextmanager
from datetime import datetime, timedelta
import hashlib
import inspect
import json
import logging
import os
from pathlib import Path
import random
import re
import sqlite3
import sys
import threading
import time
from typing import Any, Callable
from urllib.parse import urlsplit
import uuid

from . import browser
from .collection_lock import CollectionBusy, collection_lock
from .competitor_changes import add_description_changes, compare_snapshots, snapshot_values
from .config import CN
from .db import immediate_transaction, read_connection, write_connection
from .task_control import TaskCancelled

LOG = logging.getLogger(__name__)

DEFAULT_INTERVAL_MINUTES = 60
MIN_INTERVAL_MINUTES = 15
MAX_INTERVAL_MINUTES = 1440
MAX_HISTORY = 20
MAX_LABEL_LENGTH = 500
MAX_URL_LENGTH = 4096
MAX_INSTANCE_LENGTH = 128
MAX_ITEM_ID_LENGTH = 128
TASK_JOB_ID = "competitor_fetch"
TASK_NAME = "竞品采集"
CROSS_ITEM_COOLDOWN_MIN_SECONDS = 16.0
CROSS_ITEM_COOLDOWN_MAX_SECONDS = 24.0
_LAST_BUYER_FETCH_LOCK = threading.Lock()
_LAST_BUYER_FETCH_AT: float = 0.0
_LAST_BUYER_FETCH_ITEM: str = ""
_RISK_STAGES = ("identity", "item_html", "sku_html", "item_page", "shop_page", "desc_page", "degraded", "gallery_truncated")
_PAUSE_CODES = frozenset({
    "login", "identity_unverified", "risk", "buyer_identity_conflict",
})
_ITEM_PAUSE_CODES = frozenset({"permission_denied"})

_MESSAGES = {
    "invalid_request": "无效的竞品监控请求",
    "invalid_url": "无效的商品链接",
    "invalid_label": "无效的备注名称",
    "invalid_enabled": "enabled 必须为布尔值",
    "invalid_interval": f"采集间隔须为 {MIN_INTERVAL_MINUTES} 至 {MAX_INTERVAL_MINUTES} 分钟的整数",
    "invalid_item_id": "无效的商品 ID",
    "invalid_featured_sku": "请选择当前快照中的 SKU",
    "invalid_cate_id": "无效的类目 ID",
    "invalid_cate_name": "无效的类目名称",
    "invalid_buyer_instance": "请显式填写有效的浏览器实例编号",
    "buyer_instance_required": "请先设置竞品采集使用的浏览器实例",
    "buyer_identity_required": "请重新保存浏览器实例以完成买家身份核验",
    "buyer_identity_conflict": "该浏览器实例或账号已用于商家店铺绑定，请使用独立买家身份",
    "buyer_changed": "当前登录的个人账号与绑定不符，请登录原账号后重新核验",
    "identity_unverified": "买家浏览器身份核验失败，请先完成登录或验证",
    "login": "买家浏览器未登录，请先登录",
    "risk": "买家浏览器遇到平台验证，请先人工处理",
    "permission_denied": "买家浏览器无权访问该商品页面",
    "not_found": "商品页面不存在或已下架",
    "bridge_unavailable": "取数桥未连接，请检查浏览器与取数桥",
    "bridge_upgrade_required": "取数桥版本过低，请更新后重试",
    "source_conflict": "商品页面跳转到了其他商品，已放弃本次采集",
    "parse_failed": "商品页面解析失败",
    "sku_prices_truncated": "疑似页面价格未下发完整（多数 SKU 缺失价格），本次未覆盖上次快照，请重试或点击「打开页面补充」",
    "competitor_not_found": "竞品监控不存在",
    "source_unavailable": "竞品采集组件暂不可用",
    "config_changed": "配置已变更，已放弃本次采集结果",
    "not_due": "尚未到下次采集时间",
    "fetch_failed": "竞品采集失败",
}
_SAFE_CODE = re.compile(r"[A-Za-z][A-Za-z0-9_-]{0,47}")
_CATE_ID_RE = re.compile(r"[0-9]{1,20}")
_RANK_ITEM_ID_RE = re.compile(r"[0-9]{1,20}")
INVALID_ITEM_ID_MESSAGE = "商品 ID 必须为 1-20 位正整数"
MAX_CATE_NAME_LENGTH = 200
NO_CATEGORY_MESSAGE = "暂未识别该商品所属叶子类目，请先抓取商品页或填写类目 ID"


class CompetitorError(Exception):
    """Fixed-code API error; never carries raw URLs or upstream error text."""

    def __init__(self, code: str, message: str | None = None, status: int = 400):
        self.code = code
        self.message = message or _MESSAGES.get(code, "竞品监控请求失败")
        self.status = status
        super().__init__(self.message)

    def payload(self) -> dict:
        return {"error": self.message, "code": self.code, "message": self.message}


def _load_competitor_source():
    """Lazily import the parallel worker's source module (injectable in tests)."""
    try:
        from . import competitor_source
        return competitor_source
    except (ImportError, AttributeError):
        raise CompetitorError("source_unavailable", status=503) from None


def _buyer_browser_manager():
    """Return the dedicated buyer browser manager (never the shop manager)."""
    try:
        return browser.get_buyer_manager()
    except Exception:
        LOG.warning("读取托管买家浏览器管理器失败", exc_info=True)
        return None


def _buyer_browser_config(db_path: Path) -> Mapping:
    """Read the buyer-role managed browser config (never the shop role)."""
    try:
        cfg = browser.get_browser_config(db_path, role="buyer")
    except Exception:
        LOG.warning("读取托管买家浏览器配置失败", exc_info=True)
        return {}
    return cfg if isinstance(cfg, Mapping) else {}


def _call_buyer_get_status(
    mgr, db_path: Path, *, nonblocking: bool, max_age: float,
) -> Mapping:
    """Call ``mgr.get_status`` while tolerating older test doubles."""
    getter = mgr.get_status
    try:
        params = inspect.signature(getter).parameters
        var_kw = any(p.kind == inspect.Parameter.VAR_KEYWORD for p in params.values())
    except (TypeError, ValueError):
        params = None
        var_kw = True
    call_kwargs: dict[str, Any] = {}
    if params is None or var_kw or "include_memory" in params:
        call_kwargs["include_memory"] = False
    if params is None or var_kw or "max_age" in params:
        call_kwargs["max_age"] = max_age
    if params is None or var_kw or "nonblocking" in params:
        call_kwargs["nonblocking"] = nonblocking
    try:
        return getter(db_path, **call_kwargs)
    except TypeError as exc:
        if not any(k in call_kwargs for k in ("max_age", "nonblocking")):
            raise
        text = str(exc)
        if "unexpected keyword" not in text and "got an unexpected" not in text:
            raise
        retry_kwargs: dict[str, Any] = {}
        if "include_memory" in call_kwargs:
            retry_kwargs["include_memory"] = False
        return getter(db_path, **retry_kwargs)


def _buyer_browser_status(
    db_path: Path,
    *,
    nonblocking: bool = True,
    max_age: float = 2.0,
    skip_if_disabled: bool = False,
) -> dict:
    """Read-only managed buyer browser status; never raises into competitor reads."""
    cfg = _buyer_browser_config(db_path)
    if skip_if_disabled and not bool(cfg.get("enabled")):
        return {}
    mgr = _buyer_browser_manager()
    if mgr is None:
        return {}
    getter = getattr(mgr, "get_status", None)
    if not callable(getter):
        return {}
    try:
        status = _call_buyer_get_status(
            mgr, db_path, nonblocking=nonblocking, max_age=max_age,
        )
    except Exception:
        LOG.warning("读取托管买家浏览器状态失败", exc_info=True)
        return {}
    result = dict(status) if isinstance(status, Mapping) else {}
    if result and (
        result.get("pending")
        or not isinstance(result.get("config"), Mapping)
    ):
        pending_cfg = result.get("config")
        merged_cfg = dict(pending_cfg) if isinstance(pending_cfg, Mapping) else {}
        # Cold/busy placeholders fall back to a default config (enabled=False);
        # the persisted config is authoritative for the real enabled state.
        merged_cfg["enabled"] = bool(cfg.get("enabled"))
        bind = str(cfg.get("bind_instance") or "").strip()
        if bind:
            merged_cfg["bind_instance"] = bind
        result["config"] = merged_cfg
    return result


def _buyer_browser_summary(db_path: Path, status: Mapping | None = None) -> dict:
    """Lightweight read-only summary of the managed buyer browser for buyer views."""
    status = status if isinstance(status, Mapping) else {}
    cfg = _buyer_browser_config(db_path)
    cfg = cfg if isinstance(cfg, Mapping) else {}
    cfg_enabled = bool(cfg.get("enabled"))
    status_pending = bool(status.get("pending"))
    # A cold/busy placeholder carries a default config; never let its
    # placeholder enabled=False overwrite the real persisted enabled=True.
    enabled = cfg_enabled
    if status and not status_pending:
        status_cfg = status.get("config")
        if isinstance(status_cfg, Mapping) and "enabled" in status_cfg:
            enabled = bool(status_cfg.get("enabled"))
        elif "enabled" in status:
            enabled = bool(status.get("enabled"))
    pending = bool(status_pending or not status or status.get("supported") is None)
    if status.get("supported") is not None:
        supported = bool(status.get("supported"))
    elif pending or not enabled:
        # No synchronous browser/desktop probe in the GET request thread.
        supported = None
    else:
        try:
            supported = bool(browser.is_supported("buyer", db_path=db_path))
        except Exception:
            supported = False
    if not pending and "virtual_display_available" in status:
        virtual_available = bool(status.get("virtual_display_available"))
    elif pending or not enabled:
        # Unknown until a non-blocking probe finishes; the caller sees pending.
        virtual_available = None
    else:
        try:
            virtual_available = bool(
                sys.platform.startswith("linux")
                and not browser._has_linux_display()
                and browser.virtual_display.is_available()
            )
        except Exception:
            virtual_available = False
    cft = status.get("cft")
    return {
        "role": status.get("role") or "buyer",
        "supported": supported,
        "pending": pending,
        "visible": bool(status.get("visible")),
        "running": bool(status.get("running")),
        "enabled": enabled,
        "virtual_display_available": virtual_available,
        "cft": dict(cft) if isinstance(cft, Mapping) else {},
        "effective_binding": str(status.get("effective_binding") or ""),
        "detected_instance_id": str(status.get("detected_instance_id") or ""),
    }


def _normalize_instance_id(value: object) -> str:
    return value.strip().lower() if isinstance(value, str) else ""


def _iter_instance_ids(value: object):
    """Yield candidate instance ids from sets/lists/mappings/dicts."""
    if isinstance(value, str):
        yield value
    elif isinstance(value, Mapping):
        for key, child in value.items():
            if isinstance(key, str):
                yield key
            if isinstance(child, str):
                yield child
            elif isinstance(child, (Mapping, list, tuple, set, frozenset)):
                yield from _iter_instance_ids(child)
    elif isinstance(value, (list, tuple, set, frozenset)):
        for item in value:
            yield from _iter_instance_ids(item)


def _local_merchant_instances(db_path: Path) -> set[str]:
    """Collect shop Profile/config/authorized shop browser instance ids."""
    instances: set[str] = set()

    def add(value: object) -> None:
        text = _normalize_instance_id(value)
        if text:
            instances.add(text)

    try:
        profile_dir = browser.get_profile_dir(db_path, role="shop")
        detector = getattr(browser, "detect_profile_instance_id", None)
        if callable(detector):
            add(detector(profile_dir))
    except Exception:
        LOG.debug("读取店铺专用 Profile 实例失败", exc_info=True)
    try:
        shop_cfg = browser.get_browser_config(db_path, role="shop")
        if isinstance(shop_cfg, Mapping):
            add(shop_cfg.get("bind_instance"))
    except Exception:
        LOG.debug("读取店铺浏览器配置失败", exc_info=True)
    try:
        known_instances, _ = CompetitorService(db_path)._known_merchant_identities()
        for instance in known_instances:
            add(instance)
    except Exception:
        LOG.debug("读取店铺授权绑定实例失败", exc_info=True)
    return instances


def _buyer_instance_conflict(db_path: Path, target_instance: str = "") -> bool:
    """Whether ``target_instance`` belongs to any shop Profile/config/authorization."""
    target = _normalize_instance_id(target_instance)
    if not target:
        return False
    checker = getattr(browser, "is_buyer_instance_conflict", None)
    if callable(checker):
        try:
            if checker(db_path, target_instance):
                return True
        except Exception:
            LOG.warning("检查买家浏览器实例冲突失败，使用本地判定", exc_info=True)
    collector = getattr(browser, "collect_merchant_instances", None)
    if callable(collector):
        try:
            collected = collector(db_path)
        except Exception:
            LOG.warning("读取店铺浏览器实例集合失败，使用本地判定", exc_info=True)
        else:
            if any(_normalize_instance_id(item) == target
                   for item in _iter_instance_ids(collected)):
                return True
    return target in _local_merchant_instances(db_path)


def _buyer_managed_state(db_path: Path, target_instance: str = "") -> tuple[object, bool]:
    """Whether ``target_instance`` is the enabled managed buyer browser profile."""
    mgr = _buyer_browser_manager()
    if mgr is None:
        return None, False
    cfg = _buyer_browser_config(db_path)
    if not cfg.get("enabled"):
        return mgr, False
    if target_instance:
        getter = getattr(mgr, "get_effective_binding", None)
        bound = ""
        if callable(getter):
            try:
                bound = _normalize_instance_id(getter(db_path))
            except Exception:
                LOG.warning("读取托管买家浏览器绑定失败", exc_info=True)
                bound = ""
        if bound != _normalize_instance_id(target_instance):
            return mgr, False
    return mgr, True


def _ensure_buyer_browser_ready(db_path: Path, target_instance: str = "") -> bool:
    """Silently wake the managed buyer browser when it owns ``target_instance``.

    Returns ``True`` when the managed buyer profile was engaged, ``False`` when
    the browser is disabled or ``target_instance`` belongs to an external
    browser (external Chrome is never disturbed).  A ``target_instance`` that
    belongs to the shop Profile/config/authorization is rejected as
    ``buyer_identity_conflict`` instead of being treated as external.  A
    managed profile that cannot become ready fails with the existing
    ``bridge_unavailable`` code.
    """
    if target_instance and _buyer_instance_conflict(db_path, target_instance):
        raise CompetitorError("buyer_identity_conflict", status=409)
    mgr, active = _buyer_managed_state(db_path, target_instance)
    if not active or mgr is None:
        return False
    try:
        wake = mgr.ensure_ready_for_collection(db_path)
    except CompetitorError:
        raise
    except Exception:
        LOG.warning("托管买家浏览器唤醒失败", exc_info=True)
        raise CompetitorError("bridge_unavailable", status=409) from None
    if isinstance(wake, Mapping) and wake.get("managed") and not wake.get("ready"):
        LOG.warning("托管买家浏览器未就绪：%s", wake.get("error") or "unknown")
        if str(wake.get("code") or "").strip() == "buyer_identity_conflict":
            raise CompetitorError("buyer_identity_conflict", status=409)
        raise CompetitorError("bridge_unavailable", status=409)
    return True


def _mark_buyer_activity(mgr: object) -> None:
    marker = getattr(mgr, "mark_activity", None)
    if not callable(marker):
        return
    try:
        marker()
    except Exception:
        LOG.debug("标记托管买家浏览器活动失败", exc_info=True)


@contextmanager
def _buyer_browser_guard(db_path: Path, target_instance: str = ""):
    """Wake the managed buyer browser before probing and refresh activity after."""
    mgr = _buyer_browser_manager()
    active = False
    try:
        active = _ensure_buyer_browser_ready(db_path, target_instance)
        yield active
    finally:
        if active and mgr is not None:
            _mark_buyer_activity(mgr)


def _default_clock() -> datetime:
    return datetime.now(CN)


def now_cn(value: datetime | None = None) -> datetime:
    if value is None:
        return datetime.now(CN)
    if value.tzinfo is None:
        return value.replace(tzinfo=CN)
    return value.astimezone(CN)


def stamp(value: datetime | None = None) -> str:
    return now_cn(value).isoformat(timespec="seconds")


def _parse_stamp(value: object) -> datetime | None:
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=CN)
    return parsed.astimezone(CN)


def _is_due_at(next_run_at: object, now: datetime) -> bool:
    parsed = _parse_stamp(next_run_at)
    return parsed is None or parsed <= now_cn(now)


def _next_run(now: datetime, interval_minutes: int) -> str:
    return stamp(now_cn(now) + timedelta(minutes=int(interval_minutes)))


def _instance_value(value: object) -> str:
    if not (isinstance(value, str) and 0 < len(value) <= MAX_INSTANCE_LENGTH
            and value.strip() == value and value.isprintable()
            and not any(ch.isspace() for ch in value)):
        raise CompetitorError("invalid_buyer_instance")
    return value


def _probe_uid_value(value: object) -> str:
    if not (isinstance(value, str) and 0 < len(value) <= 160
            and value.strip() == value and value.isprintable()):
        raise CompetitorError("identity_unverified", status=409)
    return value


def _probe_nick_value(value: object) -> str:
    if not isinstance(value, str):
        return ""
    text = value.strip()
    if not text or len(text) > 160 or not text.isprintable():
        return ""
    return text


def _probe_identity_values(value: object) -> tuple[str, str]:
    """Accept the legacy UID string or an identity mapping/tuple from the source."""
    if isinstance(value, Mapping):
        uid = _probe_uid_value(value.get("uid"))
        nick = _probe_nick_value(value.get("nick"))
    elif isinstance(value, (tuple, list)) and len(value) == 2:
        uid = _probe_uid_value(value[0])
        nick = _probe_nick_value(value[1])
    else:
        uid = _probe_uid_value(value)
        nick = _probe_nick_value(getattr(value, "nick", ""))
    uid = str(uid)
    if nick and _is_subaccount_nick(nick):
        raise CompetitorError("identity_unverified", status=409)
    return uid, nick


def _fingerprint_value(value: object) -> str:
    if not (isinstance(value, str) and 0 < len(value) <= 128
            and value.strip() == value and value.isprintable()
            and not any(ch.isspace() for ch in value)):
        raise CompetitorError("identity_unverified", status=409)
    return value


def _clean_item_id(value: object, *, code: str = "invalid_item_id") -> str:
    if not (isinstance(value, str) and 0 < len(value) <= MAX_ITEM_ID_LENGTH
            and value.strip() == value and value.isprintable()
            and not any(ch.isspace() for ch in value)):
        raise CompetitorError(code)
    return value


def _clean_rank_item_id(value: object) -> str:
    """Rank lookups only accept a positive ASCII numeric item id (1..20 digits)."""
    if (isinstance(value, str) and _RANK_ITEM_ID_RE.fullmatch(value)
            and int(value) > 0):
        return value
    raise CompetitorError("invalid_item_id", INVALID_ITEM_ID_MESSAGE, status=400)


def _clean_label(value: object) -> str:
    if not isinstance(value, str):
        raise CompetitorError("invalid_label")
    text = value.strip()
    if len(text) > MAX_LABEL_LENGTH:
        raise CompetitorError("invalid_label")
    if any(ch.isprintable() is False for ch in text):
        raise CompetitorError("invalid_label")
    return text


def _category_id_text(value: object) -> str | None:
    """Return a clean ASCII positive category id string, or ``None``."""
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, int):
        text = str(value)
    elif isinstance(value, str):
        text = value.strip()
    else:
        return None
    if not _CATE_ID_RE.fullmatch(text) or int(text) <= 0:
        return None
    return text


def _clean_cate_id_input(value: object) -> str:
    """Validate an explicit cate_id edit: "" clears, 1..20 ASCII digits sets."""
    if not isinstance(value, str):
        raise CompetitorError("invalid_cate_id")
    text = value.strip()
    if text == "":
        return ""
    if not _CATE_ID_RE.fullmatch(text) or int(text) <= 0:
        raise CompetitorError("invalid_cate_id")
    return text


def _clean_cate_name_input(value: object) -> str:
    if not isinstance(value, str):
        raise CompetitorError("invalid_cate_name")
    text = value.strip()
    if len(text) > MAX_CATE_NAME_LENGTH:
        raise CompetitorError("invalid_cate_name")
    if any(ch.isprintable() is False for ch in text):
        raise CompetitorError("invalid_cate_name")
    return text


def _json_dict_value(value: object) -> dict | None:
    if isinstance(value, dict):
        return value
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        parsed = json.loads(value)
    except (TypeError, ValueError, RecursionError):
        return None
    return parsed if isinstance(parsed, dict) else None


def _row_value(row: object, column: str, default=None):
    """Read a column from a sqlite3.Row or legacy mapping without raising."""
    keys = getattr(row, "keys", None)
    if callable(keys):
        try:
            if column not in keys():
                return default
        except (TypeError, ValueError):
            pass
    try:
        value = row[column]  # type: ignore[index]
    except (KeyError, IndexError, TypeError):
        getter = getattr(row, "get", None)
        if callable(getter):
            try:
                return getter(column, default)
            except (TypeError, ValueError):
                return default
        return default
    return default if value is None else value


def _is_subaccount_nick(value: object) -> bool:
    return isinstance(value, str) and (":" in value or "：" in value)


def _discovery_uid_value(value: object) -> str:
    if isinstance(value, bool):
        return ""
    if isinstance(value, int):
        value = str(value)
    if not isinstance(value, str):
        return ""
    text = value.strip()
    if not text or len(text) > 160 or not text.isprintable():
        return ""
    return text


def _discovery_label_value(row: Mapping, instance: str, uid: str) -> str:
    for key in ("nick", "label", "name"):
        value = row.get(key)
        if not isinstance(value, str):
            continue
        text = value.strip()
        if not text or len(text) > 160 or not text.isprintable():
            continue
        if uid and text == uid:
            continue
        if _is_subaccount_nick(text):
            continue
        return text
    return instance


def _discovery_failure_payload(listed: object = None) -> dict:
    """Fixed safe discovery failure; raw bridge output never leaves this module."""
    text = ""
    if isinstance(listed, Mapping):
        for key in ("output", "message", "error"):
            value = listed.get(key)
            if isinstance(value, str):
                text += " " + value
    code = "bridge_unavailable"
    if "版本过低" in text or "升级" in text or "更新后" in text:
        code = "bridge_upgrade_required"
    elif "先登录" in text or "未登录" in text or "扫码登录" in text:
        code = "login"
    elif "验证" in text or "风控" in text:
        code = "risk"
    message = _MESSAGES.get(code, _MESSAGES["bridge_unavailable"])
    return {"instances": [], "ok": False, "code": code, "message": message, "error": message}


def _snapshot_json_list(value: object) -> list | None:
    try:
        data = json.loads(value) if isinstance(value, str) else None
    except (ValueError, TypeError):
        return None
    return data if isinstance(data, list) else None


def _has_evidence_value(value: object) -> bool:
    if value is None:
        return False
    if isinstance(value, str):
        return bool(value.strip())
    return True


def _coverage_from_snapshot(row: sqlite3.Row) -> dict | None:
    item_id = row["item_id"]
    captured_at = row["captured_at"]
    if not (isinstance(item_id, str) and item_id
            and isinstance(captured_at, str) and captured_at):
        return None
    one = _snapshot_json_list(row["main_images_1x1_json"])
    three = _snapshot_json_list(row["main_images_3x4_json"])
    skus_raw = _snapshot_json_list(row["skus_json"])
    if one is None or three is None or skus_raw is None:
        return None
    video = row["main_video_url"]
    has_video = isinstance(video, str) and bool(video.strip())
    skus = [entry for entry in skus_raw if isinstance(entry, dict)]
    if not (one or three or has_video or skus):
        return None
    return {
        "item_id": item_id,
        "captured_at": captured_at,
        "main_images_1x1": int(len(one)),
        "main_images_3x4": int(len(three)),
        "main_video": bool(has_video),
        "skus": int(len(skus)),
        "sku_images": int(sum(1 for sku in skus if _has_evidence_value(sku.get("image_url")))),
        "sku_prices": int(sum(1 for sku in skus if _has_evidence_value(sku.get("price")))),
        "sku_sale_prices": int(sum(1 for sku in skus if _has_evidence_value(sku.get("sale_price")))),
    }


def _clean_interval(value: object) -> int:
    if type(value) is not int or not MIN_INTERVAL_MINUTES <= value <= MAX_INTERVAL_MINUTES:
        raise CompetitorError("invalid_interval")
    return value


def _safe_error_code(value: object) -> str:
    if isinstance(value, str):
        code = value.strip()
        if _SAFE_CODE.fullmatch(code):
            return code
    return "fetch_failed"


def _source_error_code(exc: BaseException) -> str:
    return _safe_error_code(getattr(exc, "code", None))


def _normalize_media_list(value: object) -> list:
    if not isinstance(value, (list, tuple)):
        return []
    return list(value)


def _normalize_skus(value: object) -> list:
    if not isinstance(value, (list, tuple)):
        return []
    skus = []
    for entry in value:
        if isinstance(entry, dict):
            skus.append(dict(entry))
    return skus


def _normalize_missing(value: object) -> list:
    if not isinstance(value, (list, tuple)):
        return []
    return [str(entry) for entry in value if isinstance(entry, str)]


_SHOP_ICON_KEY_RE = re.compile(r"^[0-9a-f]{24}$")
_SHOP_ICON_MAX_BYTES = 512 * 1024
_SHOP_ICON_MIME_BY_EXT = {
    ".jpg": "image/jpeg",
    ".png": "image/png",
    ".webp": "image/webp",
    ".gif": "image/gif",
}
_SHOP_ICON_ALLOWED_HOSTS = frozenset({
    "img.alicdn.com", "gw.alicdn.com", "img1.alicdn.com", "img2.alicdn.com",
    "img3.alicdn.com", "img4.alicdn.com", "gd1.alicdn.com", "gd2.alicdn.com",
    "gd3.alicdn.com", "gd4.alicdn.com", "cbu01.alicdn.com",
})


def _detect_shop_icon_ext(raw: bytes) -> tuple[str, str] | None:
    if raw.startswith(b"\x89PNG\r\n\x1a\n"):
        return ".png", "image/png"
    if raw.startswith(b"\xff\xd8\xff"):
        return ".jpg", "image/jpeg"
    if len(raw) >= 12 and raw[:4] == b"RIFF" and raw[8:12] == b"WEBP":
        return ".webp", "image/webp"
    if raw.startswith((b"GIF87a", b"GIF89a")):
        return ".gif", "image/gif"
    return None


def _clean_shop_name(value: object) -> str:
    if not isinstance(value, str):
        return ""
    text = re.sub(r"\s+", " ", value).strip()
    return text[:120]


def _clean_shop_icon_url(value: object) -> str:
    if not isinstance(value, str):
        return ""
    raw = value.strip()
    if not raw or len(raw) > 2048:
        return ""
    if raw.startswith("//"):
        raw = "https:" + raw
    try:
        parsed = urlsplit(raw)
    except ValueError:
        return ""
    if parsed.scheme not in ("https", "http"):
        return ""
    host = (parsed.hostname or "").lower()
    if host not in _SHOP_ICON_ALLOWED_HOSTS:
        return ""
    return "https://" + raw.split("://", 1)[1] if parsed.scheme == "http" else raw


def shop_icon_cache_key(shop_name: str) -> str:
    clean = _clean_shop_name(shop_name).lower()
    if not clean:
        return ""
    return hashlib.sha256(clean.encode("utf-8")).hexdigest()[:24]


def get_shop_icons_dir(db_path: Path) -> Path:
    return db_path.parent / "competitor_shop_icons"


def read_cached_shop_icon(db_path: Path, key: str) -> tuple[bytes, str] | None:
    clean_key = str(key or "").strip().lower()
    if not _SHOP_ICON_KEY_RE.fullmatch(clean_key):
        return None
    icons_dir = get_shop_icons_dir(db_path)
    for ext, mime in _SHOP_ICON_MIME_BY_EXT.items():
        candidate = icons_dir / f"{clean_key}{ext}"
        if candidate.is_file():
            try:
                with candidate.open("rb") as fh:
                    raw = fh.read(_SHOP_ICON_MAX_BYTES + 1)
                if len(raw) <= _SHOP_ICON_MAX_BYTES and _detect_shop_icon_ext(raw) == (ext, mime):
                    return raw, mime
            except OSError:
                return None
    return None


def cache_shop_icon(db_path: Path, shop_name: str, icon_url: str = "") -> str:
    """Cache competitor shop icon keyed by shop_name; same shop_name reuses local cache directly."""
    key = shop_icon_cache_key(shop_name)
    if not key:
        return ""
    if read_cached_shop_icon(db_path, key) is not None:
        return f"/api/competitors/shop-icon?key={key}"
    clean_url = _clean_shop_icon_url(icon_url)
    if not clean_url:
        return ""
    from urllib.request import Request, urlopen
    req = Request(clean_url, headers={"User-Agent": "Mozilla/5.0"})
    try:
        with urlopen(req, timeout=6) as resp:
            raw = resp.read(_SHOP_ICON_MAX_BYTES + 1)
    except Exception:
        return ""
    if not raw or len(raw) > _SHOP_ICON_MAX_BYTES:
        return ""
    detected = _detect_shop_icon_ext(raw)
    if not detected:
        return ""
    ext, _ = detected
    try:
        icons_dir = get_shop_icons_dir(db_path)
        icons_dir.mkdir(parents=True, exist_ok=True)
        for old_ext in _SHOP_ICON_MIME_BY_EXT:
            if old_ext != ext:
                old_file = icons_dir / f"{key}{old_ext}"
                if old_file.exists():
                    old_file.unlink()
        target = icons_dir / f"{key}{ext}"
        tmp_path = icons_dir / f".{key}{ext}.tmp"
        tmp_path.write_bytes(raw)
        tmp_path.replace(target)
        return f"/api/competitors/shop-icon?key={key}"
    except OSError:
        return ""


def _resolve_shop_icon_url(
    conn: sqlite3.Connection,
    shop_name: str,
    own_icon: str,
    db_path: Path | None,
) -> str:
    clean_name = _clean_shop_name(shop_name)
    if clean_name and db_path is not None:
        key = shop_icon_cache_key(clean_name)
        if key and read_cached_shop_icon(db_path, key) is not None:
            return f"/api/competitors/shop-icon?key={key}"
    clean_own = _clean_shop_icon_url(own_icon)
    if clean_own:
        return clean_own
    if clean_name:
        peer = conn.execute(
            "SELECT shop_icon FROM competitor_monitors WHERE shop_name=? AND shop_icon!='' LIMIT 1",
            (clean_name,),
        ).fetchone()
        if peer is not None:
            return _clean_shop_icon_url(peer[0])
    return ""


def _normalize_snapshot(payload: Mapping) -> dict:
    title = payload.get("title")
    video = payload.get("main_video_url")
    detail_images = payload.get("detail_images")
    if not (isinstance(detail_images, list) and 1 <= len(detail_images) <= 80 and all(
        isinstance(image, dict) and isinstance(image.get("url"), str)
        and isinstance(image.get("sha256"), str) and re.fullmatch(r"[0-9a-f]{64}", image["sha256"])
        for image in detail_images
    )):
        detail_images = None
    market_rank = payload.get("market_rank")
    return {
        "title": title if isinstance(title, str) else "",
        "shop_name": _clean_shop_name(payload.get("shop_name")),
        "shop_icon": _clean_shop_icon_url(payload.get("shop_icon")),
        "main_images_1x1": _normalize_media_list(payload.get("main_images_1x1")),
        "main_images_3x4": _normalize_media_list(payload.get("main_images_3x4")),
        "main_video_url": video if isinstance(video, str) else None,
        "skus": _normalize_skus(payload.get("skus")),
        "missing": _normalize_missing(payload.get("missing")),
        "detail_images": detail_images,
        "category_id": _category_id_text(payload.get("category_id")),
        "market_rank": dict(market_rank) if isinstance(market_rank, Mapping) else None,
    }


def _rank_result(
    item_id: object,
    cate_id: object = "",
    cate_name: object = "",
    *,
    status: str = "unranked",
    rank: int | None = None,
    cycle_cqc: int | None = None,
    update_time: str = "",
    pay_byr_cnt: str = "",
    uv: str = "",
    error: str = "",
    checked_at: str = "",
) -> dict:
    """Build the fixed market-rank payload stored in latest_rank_json."""
    return {
        "item_id": item_id if isinstance(item_id, str) else str(item_id or ""),
        "status": status,
        "rank": rank,
        "cycle_cqc": cycle_cqc,
        "cate_id": cate_id if isinstance(cate_id, str) else str(cate_id or ""),
        "cate_name": cate_name if isinstance(cate_name, str) else str(cate_name or ""),
        "update_time": update_time if isinstance(update_time, str) else str(update_time or ""),
        "pay_byr_cnt": pay_byr_cnt if isinstance(pay_byr_cnt, str) else str(pay_byr_cnt or ""),
        "uv": uv if isinstance(uv, str) else str(uv or ""),
        "error": error if isinstance(error, str) else str(error or ""),
        "checked_at": checked_at if isinstance(checked_at, str) and checked_at else stamp(),
    }


def _rank_timeout_text() -> str:
    try:
        from . import market_rank
        return market_rank.TIMEOUT_ERROR
    except Exception:
        return "生意参谋榜单排名查询超时"


def _is_rank_timeout(exc: BaseException) -> bool:
    if isinstance(exc, TimeoutError):
        return True
    try:
        from . import market_rank
        return market_rank.is_timeout_error(exc)
    except Exception:
        return False


def _default_market_rank_fetcher(
    db_path: Path | str,
    item_id: str,
    cate_id: str,
    *,
    cate_name: str = "",
    force_refresh_cates: bool = False,
) -> dict:
    """Default live SYCM rank lookup for a single competitor item."""
    from . import market_rank

    shop = "默认店铺"
    try:
        from . import auth
        configured = auth.get_auth_config(db_path).get("shop")
        if isinstance(configured, str) and configured.strip():
            shop = configured.strip()
    except Exception:
        LOG.debug("读取店铺名称失败，使用默认类目缓存键", exc_info=True)
    cates = None
    if cate_id:
        try:
            if force_refresh_cates:
                cates = market_rank.get_authorized_cates(db_path, shop, force=True)
            else:
                cates = market_rank.get_authorized_cates(db_path, shop)
        except TaskCancelled:
            raise
        except Exception as exc:
            if market_rank.is_timeout_error(exc):
                return _rank_result(
                    item_id, cate_id, cate_name, status="timeout",
                    error=market_rank.TIMEOUT_ERROR)
            LOG.warning("读取生意参谋授权类目失败：%s", exc.__class__.__name__)
            cates = None
    return market_rank.lookup_competitor_live_rank(
        db_path, item_id, cate_id, cate_name=cate_name, cates_map=cates)


def competitor_scheduler_enabled(env: Mapping[str, str] | None = None, *, platform: str | None = None) -> bool:
    """Return whether unattended competitor collection may run on this host.

    macOS is always disabled for unattended collection (development host), and
    the existing hourly-scheduler off switch also disables it.  Non-macOS hosts
    enable it by default like the built-in hourly scheduler, unless explicitly
    turned off with MIAO_ENABLE_COMPETITOR_SCHEDULER=0.
    """
    plat = sys.platform if platform is None else platform
    if plat == "darwin":
        return False
    environ = os.environ if env is None else env
    raw = str(environ.get("MIAO_ENABLE_COMPETITOR_SCHEDULER") or "").strip().lower()
    if raw in {"0", "false", "no", "off"}:
        return False
    hourly = str(environ.get("MIAO_ENABLE_HOURLY_SCHEDULER") or "").strip().lower()
    if hourly in {"0", "false", "no", "off"}:
        return False
    if raw in {"1", "true", "yes", "on"}:
        return True
    return True


def _snapshot_view(row: sqlite3.Row) -> dict:
    values = snapshot_values(row)
    values["snapshot_id"] = row["snapshot_id"]
    values["changes"] = json.loads(row["changes_json"]) if row["changes_json"] else None
    return values


def _latest_snapshot_row(conn, item_id, fingerprint=None):
    # 商品监控历史按 item_id 独立存储，切换买家账号不隐藏或清空已有商品快照。
    return conn.execute(
        "SELECT * FROM competitor_snapshots WHERE item_id=? "
        "ORDER BY snapshot_id DESC LIMIT 1", (item_id,),
    ).fetchone()


@contextmanager
def _capture_transaction(db_path):
    """Retry a transient macOS SQLite open/BEGIN failure once on a fresh connection.

    The fetch has already finished. Never replay the body, a commit or a platform read.
    """
    for attempt in range(2):
        entered = False
        try:
            with write_connection(db_path, row_factory=sqlite3.Row) as conn, immediate_transaction(conn):
                entered = True
                yield conn
            return
        except sqlite3.OperationalError as exc:
            if (entered or attempt or sys.platform != "darwin"
                    or str(exc) != "disk I/O error"):
                raise
            LOG.warning("竞品采集结果写入前 SQLite 打开事务失败，重新连接一次")
            time.sleep(0.05)


def _state_value(state: sqlite3.Row | None, key: str):
    return state[key] if state is not None else None


def _state_item_paused(state: sqlite3.Row | None) -> bool:
    return state is not None and state["last_error"] in _ITEM_PAUSE_CODES


def _snapshot_rank_matches_category(snapshot_rank: object, monitor_cate_id: object) -> bool:
    """Whether a snapshot's rank belongs to the monitor's current category."""
    if not isinstance(snapshot_rank, dict):
        return False
    monitor = (monitor_cate_id.strip() if isinstance(monitor_cate_id, str)
               else str(monitor_cate_id or "").strip())
    cate = snapshot_rank.get("cate_id")
    snapshot_cate = cate.strip() if isinstance(cate, str) else ""
    return snapshot_cate == monitor


def _item_view(conn: sqlite3.Connection, row: sqlite3.Row, latest: sqlite3.Row | None,
               state: sqlite3.Row | None, last_change: sqlite3.Row | None,
               *, db_path: Path | None = None) -> dict:
    last_success = _state_value(state, "last_success_at")
    # A removed capture may leave the state timestamp ahead of all retained
    # snapshots. Never attribute another buyer's capture to this account.
    if last_success and latest is not None and last_success > latest["captured_at"]:
        retained = conn.execute(
            "SELECT captured_at FROM competitor_snapshots WHERE item_id=? "
            "AND buyer_fingerprint=? ORDER BY snapshot_id DESC LIMIT 1",
            (row["item_id"], state["buyer_fingerprint"])).fetchone()
        last_success = retained["captured_at"] if retained else None
    latest_view = _snapshot_view(latest) if latest is not None else None
    monitor_cate_id = _row_value(row, "cate_id", "") or ""
    shop_name = _clean_shop_name(_row_value(row, "shop_name", ""))
    shop_icon = _resolve_shop_icon_url(conn, shop_name, _row_value(row, "shop_icon", ""), db_path)
    market_rank = _json_dict_value(_row_value(row, "latest_rank_json"))
    if market_rank is None and latest_view is not None:
        snapshot_rank = latest_view.get("market_rank")
        if _snapshot_rank_matches_category(snapshot_rank, monitor_cate_id):
            market_rank = snapshot_rank
    return {
        "item_id": row["item_id"],
        "url": row["url"],
        "label": row["label"] or "",
        "shop_name": shop_name,
        "shop_icon": shop_icon,
        "created_at": _row_value(row, "created_at"),
        "cate_id": monitor_cate_id,
        "cate_name": _row_value(row, "cate_name", "") or "",
        "market_rank": market_rank,
        "featured_sku_id": row["featured_sku_id"],
        "enabled": bool(row["enabled"]),
        "interval_minutes": int(row["interval_minutes"]),
        "last_checked_at": _state_value(state, "last_checked_at"),
        "last_success_at": last_success,
        "next_run_at": _state_value(state, "next_run_at"),
        "last_error": _state_value(state, "last_error"),
        **({"risk_stage": state["risk_stage"]} if state is not None
           and state["last_error"] == "risk" and state["risk_stage"] in _RISK_STAGES else {}),
        "latest": latest_view,
        "last_change": ({"snapshot_id": last_change["snapshot_id"], "captured_at": last_change["captured_at"],
                         "events": json.loads(last_change["changes_json"])["events"]}
                        if last_change is not None else None),
    }


def _last_change_row(conn, item_id, fingerprint=None):
    return conn.execute(
        "SELECT snapshot_id, captured_at, changes_json FROM competitor_snapshots "
        "WHERE item_id=? AND json_array_length(changes_json, '$.events') > 0 "
        "ORDER BY snapshot_id DESC LIMIT 1", (item_id,),
    ).fetchone()


def _config_view(conn: sqlite3.Connection, *, scheduler_enabled: bool) -> dict:
    row = conn.execute(
        "SELECT buyer_instance FROM competitor_config WHERE id=1"
    ).fetchone()
    return {
        "buyer_instance": (row["buyer_instance"] if row is not None else "") or "",
        "scheduler_enabled": bool(scheduler_enabled),
    }


_PROFILE_KEY = "competitor_buyer_display"


def _buyer_profile(conn, generation):
    from . import auth
    data, _ = auth._read_setting(conn, _PROFILE_KEY)
    if (data.get("generation") != generation
            or not re.fullmatch(r"[a-f0-9]{32}", str(data.get("key", "")))
            or not re.fullmatch(r"(?:[0-9]{2}…[0-9]{4}|…(?:[0-9]{2})?)", str(data.get("uid_masked", "")))):
        return {}
    return data


def _save_buyer_profile(conn, profile, now):
    from . import auth
    if profile:
        auth._write_setting(conn, _PROFILE_KEY, profile, now)
    else:
        conn.execute("DELETE FROM miao_settings WHERE key=?", (_PROFILE_KEY,))


def _prepare_buyer_profile(db_path, instance, uid, fingerprint):
    """Download before entering the write transaction. Never use the buyer UID as a filename."""
    from . import auth, reviews
    if not re.fullmatch(r"[0-9]{1,32}", uid):
        return {}
    with read_connection(db_path, row_factory=sqlite3.Row) as conn:
        old_instance, old_fp, generation, _ = _read_config(conn)
        old = _buyer_profile(conn, generation) if (old_instance, old_fp) == (instance, fingerprint) else {}
    key = old.get("key") or uuid.uuid4().hex
    return {"key": key, "uid_masked": reviews._mask_uid(uid),
            "avatar": auth._cache_avatar(db_path, uid, "buyer-" + key)}


def _buyer_binding_view(conn: sqlite3.Connection) -> tuple[dict, str]:
    """Current dedicated buyer binding view plus its verified fingerprint."""
    row = conn.execute(
        "SELECT buyer_instance, buyer_fingerprint, buyer_label, verified_at, last_error, "
        "paused_reason, updated_at, config_generation FROM competitor_config WHERE id=1"
    ).fetchone()
    if row is None:
        return {
            "instance_id": "", "label": "", "status": "unconfigured",
            "verified_at": None, "last_error": None,
        }, ""
    instance = row["buyer_instance"] or ""
    fingerprint = row["buyer_fingerprint"] or ""
    if not instance:
        return {
            "instance_id": "", "label": "", "status": "unconfigured",
            "verified_at": None, "last_error": None,
        }, ""
    from . import account_cache
    label = row["buyer_label"] or account_cache.configured_label("buyer", instance) or instance
    paused_reason = row["paused_reason"]
    if paused_reason:
        status = "paused"
    elif fingerprint:
        status = "verified"
    else:
        status = "pending"
    verified_at = row["verified_at"] or (
        row["updated_at"] if fingerprint and row["updated_at"] else None
    )
    last_error = paused_reason or row["last_error"] or None
    if status == "verified" and last_error in {
        "bridge_unavailable", "bridge_upgrade_required", "source_unavailable", "fetch_failed",
    }:
        status = last_error
    profile = _buyer_profile(conn, row["config_generation"]) if fingerprint else {}
    display = {}
    if profile:
        display = {"uid_masked": profile["uid_masked"], "profile_key": profile["key"]}
        if profile.get("avatar"):
            display["avatar_url"] = "/api/auth/avatar?buyer=" + profile["key"]
    return {
        **display,
        "instance_id": instance,
        "label": label,
        "status": status,
        "verified_at": verified_at,
        "last_error": last_error,
    }, fingerprint


def _coverage_view(conn: sqlite3.Connection, fingerprint: str) -> dict | None:
    """Latest valid snapshot evidence for the currently verified fingerprint only."""
    if not fingerprint:
        return None
    rows = conn.execute(
        "SELECT item_id, captured_at, main_images_1x1_json, main_images_3x4_json, "
        "main_video_url, skus_json FROM competitor_snapshots "
        "WHERE buyer_fingerprint=? ORDER BY snapshot_id DESC",
        (fingerprint,),
    )
    for row in rows:
        view = _coverage_from_snapshot(row)
        if view is not None:
            return view
    return None


def _read_config(conn: sqlite3.Connection) -> tuple[str, str, int, str | None]:
    row = conn.execute(
        "SELECT buyer_instance, buyer_fingerprint, config_generation, paused_reason "
        "FROM competitor_config WHERE id=1"
    ).fetchone()
    if row is None:
        return "", "", 0, None
    return (
        row["buyer_instance"] or "",
        row["buyer_fingerprint"] or "",
        int(row["config_generation"] or 0),
        row["paused_reason"],
    )


def _read_state(conn: sqlite3.Connection, item_id: str,
                fingerprint: str) -> sqlite3.Row | None:
    return conn.execute(
        "SELECT * FROM competitor_states WHERE item_id=? AND buyer_fingerprint=?",
        (item_id, fingerprint),
    ).fetchone()


def _task_finished(task: object) -> bool:
    completion = getattr(task, "completion", None)
    if completion is not None and completion.is_set():
        return True
    return getattr(task, "state", None) in {
        "done", "failed", "partial", "cancelled", "skipped", "removed",
    }


class CompetitorService:
    """Storage, scheduling metadata and fetch execution for one database."""

    def __init__(self, db_path: Path | str, *, source=None,
                 clock: Callable[[], datetime] | None = None,
                 scheduler_enabled: bool | None = None,
                 market_rank_fetcher: Callable[..., dict] | None = None):
        self.db_path = Path(db_path).expanduser().resolve()
        self.source = source
        self.clock = clock
        self.market_rank_fetcher = market_rank_fetcher
        self._scheduler_enabled_override = scheduler_enabled
        self._inflight: dict[str, object] = {}
        self._inflight_lock = threading.Lock()
        # Keep UI polling out of the short SQLite capture transaction.
        # Browser work and platform reads never hold this lock.
        self._snapshot_lock = threading.Lock()
        self._buyer_id = None  # Full ID stays in memory and is never included in polling responses.

    # --- time / source / config -------------------------------------------
    def current_time(self) -> datetime:
        return now_cn(self.clock() if self.clock is not None else _default_clock())

    def scheduler_enabled(self) -> bool:
        if self._scheduler_enabled_override is not None:
            return bool(self._scheduler_enabled_override)
        return competitor_scheduler_enabled()

    def _source_module(self):
        if self.source is not None:
            return self.source
        return _load_competitor_source()

    def _rank_fetcher(self):
        """Return the SYCM rank fetcher, or ``None`` when it must stay offline.

        Mirrors ``reviews.ReviewService._taobao_scanner``: an injected
        ``market_rank_fetcher`` always wins; otherwise the live SYCM lookup is
        only used with the real source (``source is None``), so offline tests
        that inject a fake ``source`` never shell out to a live browser.
        """
        if self.market_rank_fetcher is not None:
            return self.market_rank_fetcher
        if self.source is None:
            return _default_market_rank_fetcher
        return None

    def _call_rank_fetcher(self, fetcher, item_id: str, cate_id: str,
                           cate_name: str, *,
                           force_refresh_cates: bool = False) -> object:
        try:
            params = inspect.signature(fetcher).parameters
        except (TypeError, ValueError):
            return fetcher(self.db_path, item_id, cate_id, cate_name=cate_name)
        has_var_kw = any(
            p.kind == inspect.Parameter.VAR_KEYWORD for p in params.values())
        kwargs: dict[str, Any] = {}
        if "cate_name" in params or has_var_kw:
            kwargs["cate_name"] = cate_name
        if force_refresh_cates and ("force_refresh_cates" in params or has_var_kw):
            kwargs["force_refresh_cates"] = True
        return fetcher(self.db_path, item_id, cate_id, **kwargs)

    def _lookup_rank(self, fetcher, item_id: str, cate_id: str,
                     cate_name: str, *,
                     force_refresh_cates: bool = False) -> dict:
        """Run the rank lookup and always return a normalized rank dict."""
        try:
            result = self._call_rank_fetcher(
                fetcher, item_id, cate_id, cate_name,
                force_refresh_cates=force_refresh_cates)
        except TaskCancelled:
            raise
        except Exception as exc:
            if _is_rank_timeout(exc):
                LOG.warning("竞品 %s 生意参谋榜单排名查询超时", item_id)
                return _rank_result(
                    item_id, cate_id, cate_name, status="timeout",
                    error=_rank_timeout_text())
            LOG.warning("竞品 %s 生意参谋榜单排名查询失败：%s", item_id, exc.__class__.__name__)
            return _rank_result(
                item_id, cate_id, cate_name, status="error",
                error="生意参谋榜单排名查询失败")
        if not isinstance(result, Mapping):
            return _rank_result(
                item_id, cate_id, cate_name, status="error",
                error="生意参谋榜单排名查询失败")
        normalized = dict(result)
        normalized.setdefault("item_id", item_id)
        normalized.setdefault("status", "error")
        normalized.setdefault("rank", None)
        normalized.setdefault("cate_id", cate_id)
        normalized.setdefault("cate_name", cate_name)
        normalized.setdefault("error", "")
        normalized.setdefault("checked_at", stamp())
        if normalized.get("status") == "timeout":
            normalized["rank"] = None
            if not normalized.get("error"):
                normalized["error"] = _rank_timeout_text()
        return normalized

    def _cached_not_authorized_rank(self, item_id: str, cate_id: str) -> dict | None:
        """Return cached ``not_authorized`` rank when this item's category is already known unauthorized.

        Subsequent captures skip SYCM rank lookups for unauthorized categories
        until the user explicitly triggers a manual rank refresh (or the item's
        category changes).
        """
        if not cate_id:
            return None
        with read_connection(self.db_path, row_factory=sqlite3.Row) as conn:
            conn.execute("BEGIN")
            row = conn.execute(
                "SELECT cate_id, cate_name, latest_rank_json FROM competitor_monitors WHERE item_id=?",
                (item_id,),
            ).fetchone()
        if row is None:
            return None
        stored_cate_id = str(row["cate_id"] or "").strip()
        if stored_cate_id != cate_id:
            return None
        cached = _json_dict_value(row["latest_rank_json"])
        if not isinstance(cached, dict) or cached.get("status") != "not_authorized":
            return None
        cached_cate_id = str(cached.get("cate_id") or "").strip()
        if cached_cate_id and cached_cate_id != cate_id:
            return None
        return _rank_result(
            item_id,
            cate_id,
            str(cached.get("cate_name") or row["cate_name"] or "").strip(),
            status="not_authorized",
            error=str(cached.get("error") or "类目无市场排行权限"),
            checked_at=str(cached.get("checked_at") or stamp()),
        )

    def _resolve_rank_category(self, item_id: str, snapshot: Mapping) -> tuple[str, str]:
        """Prefer the freshly captured category, else the stored monitor category."""
        snapshot_cate_id = snapshot.get("category_id") or ""
        stored_cate_id = ""
        stored_cate_name = ""
        with read_connection(self.db_path, row_factory=sqlite3.Row) as conn:
            conn.execute("BEGIN")
            row = conn.execute(
                "SELECT cate_id, cate_name FROM competitor_monitors WHERE item_id=?",
                (item_id,),
            ).fetchone()
        if row is not None:
            stored_cate_id = row["cate_id"] or ""
            stored_cate_name = row["cate_name"] or ""
        if snapshot_cate_id:
            cate_name = stored_cate_name if stored_cate_id == snapshot_cate_id else ""
            return snapshot_cate_id, cate_name
        return stored_cate_id, stored_cate_name

    def _normalize_url(self, raw: object) -> tuple[str, str]:
        if not (isinstance(raw, str) and 0 < len(raw) <= MAX_URL_LENGTH and raw.strip() == raw
                and all(ord(ch) >= 32 and ord(ch) != 127 for ch in raw)):
            raise CompetitorError("invalid_url")
        try:
            module = self._source_module()
            normalizer = getattr(module, "normalize_item_url", None)
            if not callable(normalizer):
                raise CompetitorError("source_unavailable", status=503)
            result = normalizer(raw)
        except CompetitorError:
            raise
        except Exception:
            raise CompetitorError("invalid_url") from None
        if not isinstance(result, (tuple, list)) or len(result) != 2:
            raise CompetitorError("invalid_url")
        item_id, canonical_url = result
        try:
            item_id = _clean_item_id(item_id)
        except CompetitorError:
            raise CompetitorError("invalid_url") from None
        if not (isinstance(canonical_url, str) and 0 < len(canonical_url) <= MAX_URL_LENGTH
                and canonical_url.strip() == canonical_url and canonical_url.isprintable()
                and all(ord(ch) >= 32 and ord(ch) != 127 for ch in canonical_url)):
            raise CompetitorError("invalid_url")
        return item_id, canonical_url

    def _probe_identity_details(self, instance: str) -> tuple[str, str, str]:
        """Probe UID/nick in memory and derive a non-reversible fingerprint."""
        try:
            module = self._source_module()
        except CompetitorError:
            raise
        identity_probe = getattr(module, "probe_buyer_identity", None)
        probe = getattr(module, "probe_buyer", None)
        fingerprint = getattr(module, "buyer_fingerprint", None)
        if (not callable(identity_probe) and not callable(probe)) or not callable(fingerprint):
            raise CompetitorError("source_unavailable", status=503)
        try:
            raw = probe(instance) if callable(probe) else identity_probe(instance)
            uid, nick = _probe_identity_values(raw)
        except TaskCancelled:
            raise
        except CompetitorError:
            raise
        except Exception as exc:
            code = _source_error_code(exc)
            if code not in {
                "login", "identity_unverified", "risk", "permission_denied",
                "not_found", "bridge_unavailable", "bridge_upgrade_required",
                "fetch_failed", "parse_failed", "source_conflict",
            }:
                code = "identity_unverified"
            raise CompetitorError(code, status=409) from None
        try:
            value = _fingerprint_value(fingerprint(uid))
        except TaskCancelled:
            raise
        except CompetitorError:
            raise
        except Exception:
            raise CompetitorError("identity_unverified", status=409) from None
        return uid, value, nick

    def _probe_identity(self, instance: str) -> tuple[str, str]:
        """Backward-compatible UID/fingerprint probe helper."""
        uid, fingerprint, _ = self._probe_identity_details(instance)
        return uid, fingerprint

    def _known_merchant_identities(
        self, conn: sqlite3.Connection | None = None, *, strict: bool = False,
    ) -> tuple[set[str], set[str]]:
        """Return merchant-bound browser instances and seller UIDs from local state.

        When ``strict`` is true, local state read failures are re-raised instead
        of being treated as "no merchant bindings", so callers can fail closed.
        """
        instances: set[str] = set()
        uids: set[str] = set()

        def add_instance(value: object) -> None:
            if (isinstance(value, str) and 0 < len(value) <= 160
                    and value.strip() == value and value.isprintable()
                    and not any(ch.isspace() for ch in value)):
                instances.add(value)

        def add_uid(value: object) -> None:
            if isinstance(value, int) and not isinstance(value, bool):
                value = str(value)
            if isinstance(value, str):
                text = value.strip()
                if text and len(text) <= 160 and text.isprintable():
                    uids.add(text)

        def walk(value: object) -> None:
            if isinstance(value, dict):
                for key, child in value.items():
                    name = str(key).lower()
                    if name in {"browser_binding", "instance_id", "bind_instance"}:
                        add_instance(child)
                    elif name in {"uid", "current_uid", "shop_uid", "operator_id"}:
                        add_uid(child)
                    if isinstance(child, (dict, list)):
                        walk(child)
            elif isinstance(value, list):
                for child in value:
                    walk(child)

        def collect(db: sqlite3.Connection) -> None:
            from . import auth

            try:
                for instance_id, uid in db.execute(
                    "SELECT instance_id, uid FROM review_shop_bindings"
                ):
                    add_instance(instance_id)
                    add_uid(uid)
            except sqlite3.Error:
                if strict:
                    raise
            current_source_key = f"account_sources:{auth.current_platform()}"
            for key, raw in db.execute("SELECT key, value_json FROM miao_settings"):
                if not isinstance(key, str):
                    continue
                if key == current_source_key:
                    try:
                        data = json.loads(raw) if isinstance(raw, str) else {}
                    except (ValueError, TypeError):
                        if strict:
                            raise
                        continue
                    shops = data.get("shops") if isinstance(data, dict) else None
                    if not isinstance(shops, dict):
                        continue
                    for raw_rec in shops.values():
                        if not isinstance(raw_rec, dict) or raw_rec.get("enabled") is not True:
                            continue
                        add_instance(raw_rec.get("instance_id"))
                        add_uid(raw_rec.get("shop_uid"))
                        add_uid(raw_rec.get("operator_uid"))
                    continue
                base = key.split(":", 1)[0]
                if base not in {
                    "auth_config", "auth_last_check", "auth_account_checks",
                    "managed_browser_config",
                }:
                    continue
                try:
                    data = json.loads(raw) if isinstance(raw, str) else {}
                except (ValueError, TypeError):
                    if strict:
                        raise
                    continue
                walk(data)
                if base == "auth_account_checks" and isinstance(data, dict):
                    for account_key in data:
                        add_uid(account_key)

        if conn is not None:
            try:
                collect(conn)
            except sqlite3.Error:
                if strict:
                    raise
            return instances, uids
        if strict and not Path(self.db_path).is_file():
            # 尚未初始化数据库时不存在任何本地商家身份记录。
            return instances, uids
        try:
            with read_connection(self.db_path) as own:
                own.execute("BEGIN")
                collect(own)
        except (OSError, sqlite3.Error):
            if strict:
                raise
        return instances, uids

    def _known_merchant_names(
        self, conn: sqlite3.Connection | None = None, *, strict: bool = False,
    ) -> set[str]:
        """Return local seller nick/shop labels that identify a merchant account.

        When ``strict`` is true, local state read failures are re-raised instead
        of being treated as "no merchant labels", so callers can fail closed.
        """
        names: set[str] = set()

        def add_name(value: object) -> None:
            if isinstance(value, str):
                text = value.strip()
                if text and len(text) <= 160 and text.isprintable():
                    names.add(text)

        def walk(value: object) -> None:
            if isinstance(value, dict):
                for key, child in value.items():
                    if str(key).lower() in {"nick", "name", "shop", "account"}:
                        add_name(child)
                    if isinstance(child, (dict, list)):
                        walk(child)
            elif isinstance(value, list):
                for child in value:
                    walk(child)

        def collect(db: sqlite3.Connection) -> None:
            from . import auth

            try:
                for (shop,) in db.execute("SELECT shop FROM review_shop_bindings"):
                    add_name(shop)
            except sqlite3.Error:
                if strict:
                    raise
            current_source_key = f"account_sources:{auth.current_platform()}"
            for key, raw in db.execute("SELECT key, value_json FROM miao_settings"):
                if not isinstance(key, str):
                    continue
                if key == current_source_key:
                    try:
                        data = json.loads(raw) if isinstance(raw, str) else {}
                    except (ValueError, TypeError):
                        if strict:
                            raise
                        continue
                    shops = data.get("shops") if isinstance(data, dict) else None
                    if not isinstance(shops, dict):
                        continue
                    for shop_key, raw_rec in shops.items():
                        if not isinstance(raw_rec, dict) or raw_rec.get("enabled") is not True:
                            continue
                        add_name(shop_key)
                        add_name(raw_rec.get("shop"))
                        add_name(raw_rec.get("nickname"))
                    continue
                base = key.split(":", 1)[0]
                if base not in {"auth_config", "auth_last_check", "auth_account_checks"}:
                    continue
                try:
                    data = json.loads(raw) if isinstance(raw, str) else {}
                except (ValueError, TypeError):
                    if strict:
                        raise
                    continue
                walk(data)

        if conn is not None:
            try:
                collect(conn)
            except sqlite3.Error:
                if strict:
                    raise
            return names
        if strict and not Path(self.db_path).is_file():
            # 尚未初始化数据库时不存在任何本地商家身份记录。
            return names
        try:
            with read_connection(self.db_path) as own:
                own.execute("BEGIN")
                collect(own)
        except (OSError, sqlite3.Error):
            if strict:
                raise
        return names

    def _runtime_identity_conflict(
        self, instance: object, fingerprint: object,
        conn: sqlite3.Connection | None = None,
    ) -> bool:
        """Whether the stored buyer instance/fingerprint now matches merchant data."""
        if not isinstance(instance, str) or not instance:
            return False
        merchant_instances, merchant_uids = self._known_merchant_identities(conn)
        if instance in merchant_instances:
            return True
        if not isinstance(fingerprint, str) or not fingerprint or not merchant_uids:
            return False
        try:
            module = self._source_module()
        except CompetitorError:
            # The subsequent source call fails closed without reading the platform.
            return False
        hash_fn = getattr(module, "buyer_fingerprint", None)
        if not callable(hash_fn):
            return True
        for uid in sorted(merchant_uids):
            try:
                known = _fingerprint_value(hash_fn(uid))
            except TaskCancelled:
                raise
            except Exception:
                return True
            if known == fingerprint:
                return True
        return False

    # --- reads ------------------------------------------------------------
    def list_competitors(self, item_id: str | None = None) -> dict:
        if item_id is not None:
            item_id = _clean_item_id(item_id, code="invalid_request")
        with self._snapshot_lock, read_connection(self.db_path, row_factory=sqlite3.Row) as conn:
            conn.execute("BEGIN")
            config = _config_view(conn, scheduler_enabled=self.scheduler_enabled())
            _, fingerprint, _, _ = _read_config(conn)
            rows = conn.execute(
                "SELECT * FROM competitor_monitors ORDER BY rowid"
            ).fetchall()
            items = []
            found = None
            for row in rows:
                latest = _latest_snapshot_row(conn, row["item_id"], fingerprint)
                state = _read_state(conn, row["item_id"], fingerprint)
                view = _item_view(
                    conn, row, latest, state,
                    _last_change_row(conn, row["item_id"], fingerprint),
                    db_path=self.db_path,
                )
                items.append(view)
                if item_id is not None and row["item_id"] == item_id:
                    found = view
            payload: dict[str, Any] = {"items": items, "config": config}
            if item_id is not None:
                if found is None:
                    raise CompetitorError("competitor_not_found", status=404)
                history_rows = conn.execute(
                    "SELECT * FROM competitor_snapshots "
                    "WHERE item_id=? "
                    "ORDER BY snapshot_id DESC LIMIT ?",
                    (item_id, MAX_HISTORY),
                ).fetchall()
                history = [_snapshot_view(row) for row in history_rows]
                found["history"] = history
                payload["history"] = history
            return payload

    def _item_response(self, conn: sqlite3.Connection, item_id: str) -> dict:
        row = conn.execute(
            "SELECT * FROM competitor_monitors WHERE item_id=?", (item_id,)
        ).fetchone()
        if row is None:
            raise CompetitorError("competitor_not_found", status=404)
        _, fingerprint, _, _ = _read_config(conn)
        latest = _latest_snapshot_row(conn, item_id, fingerprint)
        state = _read_state(conn, item_id, fingerprint)
        view = _item_view(
            conn, row, latest, state,
            _last_change_row(conn, item_id, fingerprint),
            db_path=self.db_path,
        )
        return {**view, "item": view}

    # --- writes -----------------------------------------------------------
    def save_item(self, body: object) -> dict:
        if not isinstance(body, dict):
            raise CompetitorError("invalid_request")
        allowed = {"url", "label", "enabled", "interval_minutes", "featured_sku_id",
                   "cate_id", "cate_name"}
        if not set(body) <= allowed:
            raise CompetitorError("invalid_request")
        if "url" not in body:
            raise CompetitorError("invalid_url")
        item_id, canonical_url = self._normalize_url(body["url"])
        label_given = "label" in body
        label = _clean_label(body["label"]) if label_given else None
        enabled_given = "enabled" in body
        enabled = body["enabled"] if enabled_given else None
        if enabled_given and type(enabled) is not bool:
            raise CompetitorError("invalid_enabled")
        interval_given = "interval_minutes" in body
        interval = _clean_interval(body["interval_minutes"]) if interval_given else None
        featured = body.get("featured_sku_id", "")
        if not isinstance(featured, str) or len(featured) > MAX_ITEM_ID_LENGTH:
            raise CompetitorError("invalid_featured_sku")
        cate_id_given = "cate_id" in body
        cate_id = _clean_cate_id_input(body["cate_id"]) if cate_id_given else None
        cate_name_given = "cate_name" in body
        cate_name = _clean_cate_name_input(body["cate_name"]) if cate_name_given else None
        now = self.current_time()
        now_text = stamp(now)
        with write_connection(self.db_path, row_factory=sqlite3.Row) as conn, immediate_transaction(conn):
            _, fingerprint, _, _ = _read_config(conn)
            row = conn.execute(
                "SELECT * FROM competitor_monitors WHERE item_id=?", (item_id,)
            ).fetchone()
            if featured:
                latest = _latest_snapshot_row(conn, item_id, fingerprint)
                skus = _snapshot_json_list(latest["skus_json"]) if latest is not None else []
                if not any(isinstance(sku, dict) and sku.get("sku_id") == featured for sku in (skus or [])):
                    raise CompetitorError("invalid_featured_sku")
            if row is None:
                new_enabled = bool(enabled) if enabled_given else False
                new_interval = interval if interval_given else DEFAULT_INTERVAL_MINUTES
                new_label = label if label_given else ""
                new_cate_id = cate_id if cate_id_given else ""
                new_cate_name = cate_name if cate_name_given else ""
                enabled_at = now_text if new_enabled else None
                next_run = _next_run(now, new_interval) if new_enabled else None
                conn.execute(
                    """
                    INSERT INTO competitor_monitors(
                        item_id, url, label, enabled, interval_minutes, config_generation,
                        enabled_at, created_at, updated_at, next_run_at, cate_id, cate_name
                    ) VALUES(?, ?, ?, ?, ?, 0, ?, ?, ?, ?, ?, ?)
                    """,
                    (item_id, canonical_url, new_label, int(new_enabled), new_interval,
                     enabled_at, now_text, now_text, next_run, new_cate_id, new_cate_name),
                )
                conn.execute(
                    "INSERT OR REPLACE INTO competitor_states("
                    "item_id, buyer_fingerprint, next_run_at) VALUES(?, ?, ?)",
                    (item_id, fingerprint, next_run),
                )
            else:
                old_enabled = bool(row["enabled"])
                old_interval = int(row["interval_minutes"])
                old_label = row["label"] or ""
                old_url = row["url"]
                old_cate_id = _row_value(row, "cate_id", "") or ""
                old_cate_name = _row_value(row, "cate_name", "") or ""
                new_enabled = enabled if enabled_given else old_enabled
                new_interval = interval if interval_given else old_interval
                new_label = label if label_given else old_label
                new_cate_id = cate_id if cate_id_given else old_cate_id
                if cate_name_given:
                    new_cate_name = cate_name
                elif cate_id_given and new_cate_id != old_cate_id:
                    new_cate_name = ""
                else:
                    new_cate_name = old_cate_name
                cate_changed = new_cate_id != old_cate_id
                changed = (new_enabled != old_enabled or new_interval != old_interval
                           or new_label != old_label or canonical_url != old_url
                           or cate_changed)
                generation = int(row["config_generation"]) + (1 if changed else 0)
                enabled_at = row["enabled_at"]
                next_run = row["next_run_at"]
                if new_enabled != old_enabled:
                    if new_enabled:
                        enabled_at = now_text
                        next_run = _next_run(now, new_interval)
                    else:
                        enabled_at = None
                        next_run = None
                elif new_enabled and new_interval != old_interval:
                    next_run = _next_run(now, new_interval)
                elif not new_enabled:
                    next_run = None
                conn.execute(
                    """
                    UPDATE competitor_monitors SET
                        url=?, label=?, enabled=?, interval_minutes=?, config_generation=?,
                        enabled_at=?, updated_at=?, next_run_at=?, cate_id=?, cate_name=?,
                        latest_rank_json=CASE WHEN ? THEN NULL ELSE latest_rank_json END
                    WHERE item_id=?
                    """,
                    (canonical_url, new_label, int(new_enabled), new_interval, generation,
                     enabled_at, now_text, next_run, new_cate_id, new_cate_name,
                     int(cate_changed), item_id),
                )
                state = _read_state(conn, item_id, fingerprint)
                state_next_run = (
                    state["next_run_at"] if state is not None
                    else (next_run if new_enabled else None)
                )
                if _state_item_paused(state):
                    # Enabling or editing an item is not a permission
                    # re-verification; keep its per-item pause until a manual
                    # fetch succeeds.
                    state_next_run = None
                elif new_enabled != old_enabled:
                    state_next_run = (_next_run(now, new_interval)
                                      if new_enabled else None)
                elif new_enabled and new_interval != old_interval:
                    state_next_run = _next_run(now, new_interval)
                elif not new_enabled:
                    state_next_run = None
                conn.execute(
                    "INSERT INTO competitor_states("
                    "item_id, buyer_fingerprint, next_run_at) VALUES(?, ?, ?) "
                    "ON CONFLICT(item_id, buyer_fingerprint) DO UPDATE SET "
                    "next_run_at=excluded.next_run_at",
                    (item_id, fingerprint, state_next_run),
                )
            if "featured_sku_id" in body:
                conn.execute("UPDATE competitor_monitors SET featured_sku_id=? WHERE item_id=?",
                             (featured, item_id))
            return self._item_response(conn, item_id)

    def get_buyer(self, *, skip_disabled_browser: bool = False) -> dict:
        """Read the dedicated buyer binding and latest local coverage (no platform I/O)."""
        with read_connection(self.db_path, row_factory=sqlite3.Row) as conn:
            conn.execute("BEGIN")
            binding, fingerprint = _buyer_binding_view(conn)
            coverage = (_coverage_view(conn, fingerprint)
                        if binding["status"] != "unconfigured" else None)
        payload = {
            "binding": binding,
            "coverage": coverage,
        }
        if skip_disabled_browser:
            status = _buyer_browser_status(
                self.db_path, nonblocking=True, max_age=2.0, skip_if_disabled=True,
            )
            if status:
                payload["buyer_browser"] = status
        else:
            status = _buyer_browser_status(
                self.db_path, nonblocking=True, max_age=2.0,
            )
            payload["buyer_browser"] = status
        payload["browser"] = _buyer_browser_summary(self.db_path, status)
        return payload

    def buyer_status(self) -> dict:
        """Local, lightweight status for the connection indicator. No browser I/O."""
        with read_connection(self.db_path, row_factory=sqlite3.Row) as conn:
            return _buyer_binding_view(conn)[0]

    def reveal_buyer_id(self, body: object) -> dict:
        if not isinstance(body, dict) or set(body) != {"profile_key"}:
            raise CompetitorError("invalid_request")
        with collection_lock(self.db_path):
            binding = self.buyer_status()
            key = binding.get("profile_key")
            if not key or body["profile_key"] != key:
                raise CompetitorError("config_changed", status=409)
            if binding["status"] == "paused":
                raise CompetitorError("identity_unverified", status=409)
            if not self._buyer_id or self._buyer_id[0] != key:
                # After a restart recover the ID only on explicit request and recheck identity.
                result = self.check_buyer({"buyer_instance": binding["instance_id"]})
                if not result["ok"]:
                    raise CompetitorError(result["code"], status=409)
            if not self._buyer_id or self._buyer_id[0] != key:
                raise CompetitorError("config_changed", status=409)
            return {"uid": self._buyer_id[1]}

    def check_buyer(self, body: object) -> dict:
        """Probe only the bound identity. Never create or replace a binding."""
        if not isinstance(body, dict) or set(body) != {"buyer_instance"}:
            raise CompetitorError("invalid_request")
        requested = _instance_value(body["buyer_instance"])
        with collection_lock(self.db_path):
            with read_connection(self.db_path, row_factory=sqlite3.Row) as conn:
                instance, expected, generation, _ = _read_config(conn)
            if requested != instance:
                raise CompetitorError("config_changed", status=409)
            if not expected:
                raise CompetitorError("buyer_identity_required", status=409)
            failure = None
            try:
                with _buyer_browser_guard(self.db_path, instance):
                    if self._runtime_identity_conflict(instance, expected):
                        raise CompetitorError("buyer_identity_conflict", status=409)
                    uid, actual, nick = self._probe_identity_details(instance)
                    instances, uids = self._known_merchant_identities()
                    if instance in instances or uid in uids or (nick and nick in self._known_merchant_names()):
                        raise CompetitorError("buyer_identity_conflict", status=409)
                    if actual != expected:
                        raise CompetitorError("buyer_changed", status=409)
            except CompetitorError as exc:
                # Item errors cannot describe a failed identity-only request.
                failure = ("fetch_failed" if exc.code in {
                    "permission_denied", "not_found", "parse_failed", "source_conflict"
                } else exc.code)
            profile = {} if failure else _prepare_buyer_profile(self.db_path, instance, uid, expected)
            current = self.current_time()
            now = stamp(current)
            with write_connection(self.db_path, row_factory=sqlite3.Row) as conn, immediate_transaction(conn):
                if _read_config(conn)[:3] != (instance, expected, generation):
                    raise CompetitorError("config_changed", status=409)
                if failure is None:
                    instances, uids = self._known_merchant_identities(conn)
                    names = self._known_merchant_names(conn)
                    if (instance in instances or uid in uids
                            or (nick and nick in names)
                            or self._runtime_identity_conflict(instance, expected, conn)):
                        failure = "buyer_identity_conflict"
                        profile = {}
                if failure is None:
                    if profile:
                        _save_buyer_profile(conn, {**profile, "generation": generation}, now)
                    conn.execute("UPDATE competitor_config SET verified_at=?, last_error=NULL, "
                                 "paused_reason=NULL, paused_at=NULL WHERE id=1", (now,))
                    # Re-verification clears a global pause; restore the next
                    # schedule slot for enabled monitors that are not paused
                    # individually (mirrors save_buyer's rebind recovery).
                    monitors = conn.execute(
                        "SELECT item_id, enabled, interval_minutes FROM competitor_monitors"
                    ).fetchall()
                    for monitor in monitors:
                        state = _read_state(conn, monitor["item_id"], expected)
                        if state is None:
                            next_run = (
                                _next_run(current, int(monitor["interval_minutes"]))
                                if monitor["enabled"] else None
                            )
                            conn.execute(
                                "INSERT INTO competitor_states(item_id, buyer_fingerprint, "
                                "next_run_at) VALUES(?, ?, ?)",
                                (monitor["item_id"], expected, next_run),
                            )
                        elif (monitor["enabled"] and not state["next_run_at"]
                              and not _state_item_paused(state)):
                            conn.execute(
                                "UPDATE competitor_states SET next_run_at=? "
                                "WHERE item_id=? AND buyer_fingerprint=?",
                                (_next_run(current, int(monitor["interval_minutes"])),
                                 monitor["item_id"], expected),
                            )
                elif failure in _PAUSE_CODES or failure == "buyer_changed":
                    conn.execute("UPDATE competitor_config SET last_error=?, paused_reason=?, "
                                 "paused_at=? WHERE id=1", (failure, failure, now))
                else:
                    conn.execute("UPDATE competitor_config SET last_error=? WHERE id=1", (failure,))
            self._buyer_id = (profile["key"], uid) if profile else None
            return {"ok": failure is None, "code": failure, **self.get_buyer()}

    def save_config(self, body: object) -> dict:
        """Legacy /api/competitors/config contract: only {buyer_instance}."""
        with collection_lock(self.db_path):
            return self._save_binding(body, allow_label=False)

    def save_buyer(self, body: object) -> dict:
        """Explicitly select (or clear) the dedicated buyer for account & connections."""
        with collection_lock(self.db_path):
            self._save_binding(body, allow_label=True)
            return {"ok": True, **self.get_buyer()}

    def _save_binding(self, body: object, *, allow_label: bool) -> dict:
        if not isinstance(body, dict):
            raise CompetitorError("invalid_request")
        allowed = {"buyer_instance"} | ({"buyer_label"} if allow_label else set())
        if "buyer_instance" not in body or not set(body) <= allowed:
            raise CompetitorError("invalid_request")
        raw_instance = body["buyer_instance"]
        label_given = bool(allow_label and "buyer_label" in body)
        label = _clean_label(body["buyer_label"]) if label_given else ""
        profile = {}
        if raw_instance == "":
            instance = ""
            fingerprint = ""
        else:
            instance = _instance_value(raw_instance)
            merchant_instances, merchant_uids = self._known_merchant_identities()
            if instance in merchant_instances:
                # Do not even probe a browser instance already known to be a
                # merchant binding.
                raise CompetitorError("buyer_identity_conflict", status=409)
            if merchant_uids:
                with read_connection(self.db_path, row_factory=sqlite3.Row) as check_conn:
                    check_conn.execute("BEGIN")
                    stored_instance, stored_fp, _, _ = _read_config(check_conn)
                if (stored_instance == instance and stored_fp
                        and self._runtime_identity_conflict(instance, stored_fp)):
                    # The existing binding for this exact browser instance
                    # already conflicts; reject before probing the platform.
                    raise CompetitorError("buyer_identity_conflict", status=409)
            with _buyer_browser_guard(self.db_path, instance):
                uid, fingerprint, nick = self._probe_identity_details(instance)
                merchant_instances, merchant_uids = self._known_merchant_identities()
                merchant_names = self._known_merchant_names()
                if (instance in merchant_instances or uid in merchant_uids
                        or (nick and nick in merchant_names)):
                    # Keep the raw UID, nickname and fingerprint out of the error
                    # and logs.
                    raise CompetitorError("buyer_identity_conflict", status=409)
            profile = _prepare_buyer_profile(self.db_path, instance, uid, fingerprint)
        now = self.current_time()
        now_text = stamp(now)
        with write_connection(self.db_path, row_factory=sqlite3.Row) as conn, immediate_transaction(conn):
            if instance:
                merchant_instances, merchant_uids = self._known_merchant_identities(conn)
                merchant_names = self._known_merchant_names(conn)
                if (instance in merchant_instances or uid in merchant_uids
                        or (nick and nick in merchant_names)):
                    raise CompetitorError("buyer_identity_conflict", status=409)
            conn.execute(
                "INSERT OR IGNORE INTO competitor_config("
                "id, buyer_instance, buyer_fingerprint, config_generation, updated_at) "
                "VALUES(1, '', '', 0, ?)",
                (now_text,),
            )
            row = conn.execute(
                "SELECT buyer_instance, buyer_fingerprint, buyer_label "
                "FROM competitor_config WHERE id=1"
            ).fetchone()
            old_instance = row["buyer_instance"] or ""
            old_fingerprint = row["buyer_fingerprint"] or ""
            old_label = row["buyer_label"] or ""
            changed = old_instance != instance or old_fingerprint != fingerprint
            if instance:
                new_label = label if label_given else (
                    old_label if old_instance == instance else ""
                )
                conn.execute(
                    "UPDATE competitor_config SET buyer_instance=?, buyer_fingerprint=?, "
                    "buyer_label=?, verified_at=?, last_error=NULL, "
                    "config_generation=config_generation+?, paused_reason=NULL, paused_at=NULL, "
                    "updated_at=? WHERE id=1",
                    (instance, fingerprint, new_label, now_text, 1 if changed else 0, now_text),
                )
                # Every bound identity owns its own schedule/status records.
                # A new identity starts isolated from prior last_error /
                # last_success values and gets a fresh next-run deadline.
                monitors = conn.execute(
                    "SELECT item_id, enabled, interval_minutes FROM competitor_monitors"
                ).fetchall()
                for monitor in monitors:
                    state = _read_state(conn, monitor["item_id"], fingerprint)
                    if state is None:
                        next_run = (_next_run(now, int(monitor["interval_minutes"]))
                                    if monitor["enabled"] else None)
                        conn.execute(
                            "INSERT INTO competitor_states("
                            "item_id, buyer_fingerprint, next_run_at) VALUES(?, ?, ?)",
                            (monitor["item_id"], fingerprint, next_run),
                        )
                    elif (monitor["enabled"] and not state["next_run_at"]
                          and not _state_item_paused(state)):
                        conn.execute(
                            "UPDATE competitor_states SET next_run_at=? "
                            "WHERE item_id=? AND buyer_fingerprint=?",
                            (_next_run(now, int(monitor["interval_minutes"])),
                             monitor["item_id"], fingerprint),
                        )
            else:
                conn.execute(
                    "UPDATE competitor_config SET buyer_instance='', buyer_fingerprint='', "
                    "buyer_label='', verified_at=NULL, last_error=NULL, "
                    "config_generation=config_generation+?, paused_reason=NULL, paused_at=NULL, "
                    "updated_at=? WHERE id=1",
                    (1 if changed else 0, now_text),
                )
            if profile:
                profile["generation"] = _read_config(conn)[2]
            _save_buyer_profile(conn, profile, now_text)
            config = _config_view(conn, scheduler_enabled=self.scheduler_enabled())
        self._buyer_id = (profile["key"], uid) if profile else None
        return {"ok": True, "config": config, "buyer_instance": config["buyer_instance"]}

    def discover_buyers(self, *, env: Mapping[str, str] | None = None) -> dict:
        """Read-only local bridge instance discovery for explicit buyer selection.

        Never binds a candidate, never switches accounts and never returns raw
        UIDs, fingerprints, cookies or raw bridge diagnostics.
        """
        with collection_lock(self.db_path):
            try:
                with _buyer_browser_guard(self.db_path):
                    return self._discover_buyers_locked(env=env)
            except CompetitorError as exc:
                if exc.code == "bridge_unavailable":
                    return _discovery_failure_payload()
                raise

    def _discover_buyers_locked(self, *, env: Mapping[str, str] | None = None) -> dict:
        from . import auth

        if env is None:
            try:
                env = auth.bridge_discovery_env(self.db_path)
            except TaskCancelled:
                raise
            except CollectionBusy:
                raise
            except Exception:
                return _discovery_failure_payload()
        try:
            listed = auth._run_bridge_account_op("list", "", dict(env), timeout=25)
        except TaskCancelled:
            raise
        except CollectionBusy:
            raise
        except Exception:
            return _discovery_failure_payload()
        if not isinstance(listed, Mapping) or listed.get("ok") is False:
            return _discovery_failure_payload(listed)
        raw_instances = listed.get("instances")
        if not isinstance(raw_instances, list):
            raw_instances = []
            current = listed.get("current")
            if isinstance(current, Mapping):
                entry = dict(current)
                raw_id = (listed.get("browser_binding")
                          or listed.get("instance") or entry.get("id"))
                if raw_id is not None:
                    entry.setdefault("id", raw_id)
                    raw_instances = [entry]

        merchant_instances, merchant_uids = self._known_merchant_identities()
        merchant_names = self._known_merchant_names()
        fingerprint_fn = None
        merchant_fingerprints: set[str] = set()
        if merchant_uids:
            try:
                fingerprint_fn = getattr(self._source_module(), "buyer_fingerprint", None)
            except Exception:
                fingerprint_fn = None
            if callable(fingerprint_fn):
                for merchant_uid in merchant_uids:
                    try:
                        value = fingerprint_fn(merchant_uid)
                    except Exception:
                        continue
                    if isinstance(value, str) and value:
                        merchant_fingerprints.add(value)

        instances: list[dict] = []
        seen: set[str] = set()
        for raw in raw_instances:
            if not isinstance(raw, Mapping):
                continue
            raw_id = raw.get("id") if raw.get("id") is not None else raw.get("instance_id")
            if not isinstance(raw_id, str):
                continue
            try:
                instance = _instance_value(raw_id)
            except CompetitorError:
                continue
            if instance in seen or instance in merchant_instances:
                continue
            uid = _discovery_uid_value(raw.get("uid"))
            if uid and uid in merchant_uids:
                continue
            if uid and callable(fingerprint_fn):
                try:
                    fp = fingerprint_fn(uid)
                except Exception:
                    fp = ""
                if isinstance(fp, str) and fp in merchant_fingerprints:
                    continue
            if any(_is_subaccount_nick(raw.get(key))
                   for key in ("nick", "label", "name")):
                continue
            if any(isinstance(raw.get(key), str)
                   and raw.get(key).strip() in merchant_names
                   for key in ("nick", "label", "name")):
                continue
            logged_raw = (raw.get("loggedIn") if "loggedIn" in raw
                          else raw.get("logged_in"))
            logged_in = logged_raw is True or logged_raw == 1
            if logged_in and not uid:
                continue
            if not logged_in and raw.get("uid") not in (None, "") and not uid:
                continue
            instances.append({
                "instance_id": instance,
                "label": _discovery_label_value(raw, instance, uid),
                "logged_in": bool(logged_in),
            })
            seen.add(instance)
        return {"instances": instances}

    # --- fetch execution --------------------------------------------------
    def fetch_token(self, item_id: object, *, trigger: str = "manual",
                    now: datetime | None = None) -> dict | None:
        item_id = _clean_item_id(item_id)
        if trigger not in {"manual", "schedule"}:
            raise CompetitorError("invalid_request")
        current = now_cn(now) if now is not None else self.current_time()
        if trigger == "schedule" and not self.scheduler_enabled():
            return None
        with read_connection(self.db_path, row_factory=sqlite3.Row) as conn:
            conn.execute("BEGIN")
            row = conn.execute(
                "SELECT * FROM competitor_monitors WHERE item_id=?", (item_id,)
            ).fetchone()
            if row is None:
                raise CompetitorError("competitor_not_found", status=404)
            buyer_instance, fingerprint, config_generation, paused_reason = _read_config(conn)
            if not buyer_instance:
                raise CompetitorError("buyer_instance_required", status=409)
            if not fingerprint:
                raise CompetitorError("buyer_identity_required", status=409)
            state = _read_state(conn, item_id, fingerprint)
            next_run_at = state["next_run_at"] if state is not None else None
            if trigger == "schedule":
                if paused_reason:
                    return None
                if _state_item_paused(state):
                    return None
                if not row["enabled"]:
                    return None
                if not _is_due_at(next_run_at, current):
                    return None
            return {
                "item_id": item_id,
                "url": row["url"],
                "buyer_instance": buyer_instance,
                "buyer_fingerprint": fingerprint,
                "config_generation": int(row["config_generation"]),
                "global_generation": config_generation,
                "next_run_at": next_run_at,
                "paused_reason": paused_reason,
                "trigger": trigger,
            }

    def retry_token(self, item_id: object, *, original_trigger: str = "manual",
                    now: datetime | None = None) -> dict | None:
        """Build a fresh retry token preserving the original task trigger.

        A retry is explicitly requested by the user, so it does not reuse an
        expired ``next_run_at`` or due check.  It still binds to the current
        identity and config generations, refuses to run while the risk hold is
        active, and returns ``None`` when paused.  Scheduled-origin retries
        retain their scheduler-switch gate; manual-origin retries stay on the
        existing manual path and are not gated by the scheduler switch.
        """
        if original_trigger not in {"manual", "schedule"}:
            raise CompetitorError("invalid_request")
        item_id = _clean_item_id(item_id)
        with read_connection(self.db_path, row_factory=sqlite3.Row) as conn:
            conn.execute("BEGIN")
            row = conn.execute(
                "SELECT * FROM competitor_monitors WHERE item_id=?", (item_id,)
            ).fetchone()
            if row is None:
                raise CompetitorError("competitor_not_found", status=404)
            buyer_instance, fingerprint, config_generation, paused_reason = _read_config(conn)
            if not buyer_instance:
                raise CompetitorError("buyer_instance_required", status=409)
            if not fingerprint:
                raise CompetitorError("buyer_identity_required", status=409)
            if paused_reason:
                return None
            state = _read_state(conn, item_id, fingerprint)
            if original_trigger == "schedule" and _state_item_paused(state):
                return None
            next_run_at = state["next_run_at"] if state is not None else None
            return {
                "item_id": item_id,
                "url": row["url"],
                "buyer_instance": buyer_instance,
                "buyer_fingerprint": fingerprint,
                "config_generation": int(row["config_generation"]),
                "global_generation": config_generation,
                "next_run_at": next_run_at,
                "paused_reason": None,
                "trigger": original_trigger,
                "original_trigger": original_trigger,
            }

    def _item_permission_paused(self, item_id: object) -> bool:
        item_id = _clean_item_id(item_id)
        with read_connection(self.db_path, row_factory=sqlite3.Row) as conn:
            conn.execute("BEGIN")
            _, fingerprint, _, _ = _read_config(conn)
            if not fingerprint:
                return False
            return _state_item_paused(_read_state(conn, item_id, fingerprint))

    def _token_mismatch(self, conn: sqlite3.Connection, token: Mapping,
                        trigger: str, now: datetime) -> str | None:
        row = conn.execute(
            "SELECT * FROM competitor_monitors WHERE item_id=?", (token["item_id"],)
        ).fetchone()
        if row is None:
            return "config_changed"
        buyer_instance, fingerprint, config_generation, paused_reason = _read_config(conn)
        if (int(row["config_generation"]) != token["config_generation"]
                or config_generation != token["global_generation"]
                or buyer_instance != token["buyer_instance"]
                or fingerprint != (token.get("buyer_fingerprint") or "")):
            return "config_changed"
        retry_original = token.get("original_trigger")
        if retry_original == "schedule" and not self.scheduler_enabled():
            return "scheduler_disabled"
        if trigger == "schedule" and retry_original is None:
            if not self.scheduler_enabled():
                return "scheduler_disabled"
            if paused_reason:
                return "identity_paused"
            if not row["enabled"]:
                return "not_due"
            state = _read_state(conn, token["item_id"], fingerprint)
            if _state_item_paused(state):
                return "not_due"
            next_run_at = state["next_run_at"] if state is not None else None
            if next_run_at != token.get("next_run_at"):
                return "not_due"
            if not _is_due_at(next_run_at, now):
                return "not_due"
        else:
            if (trigger == "schedule" or retry_original == "schedule"):
                if _state_item_paused(
                        _read_state(conn, token["item_id"], fingerprint)):
                    return "not_due"
            if "paused_reason" in token:
                # A manual token created while already paused is the explicit
                # recovery path; a pause that appeared after the token was
                # built must not be cleared or bypassed by an in-flight
                # snapshot.
                if paused_reason and paused_reason != (token.get("paused_reason") or None):
                    return "identity_paused"
            elif paused_reason:
                return "identity_paused"
        return None

    @staticmethod
    def _had_five_portraits(conn, item_id: str) -> bool:
        # The gallery belongs to the product. Use retained successful captures
        # even if the most recent one was missing all media.
        return conn.execute(
            "SELECT 1 FROM competitor_snapshots WHERE item_id=? "
            "AND json_array_length(main_images_3x4_json)=5 LIMIT 1", (item_id,)
        ).fetchone() is not None

    @staticmethod
    def _had_multi_sku_prices(conn, item_id: str) -> bool:
        rows = conn.execute(
            "SELECT skus_json FROM competitor_snapshots WHERE item_id=? "
            "ORDER BY snapshot_id DESC LIMIT 5",
            (item_id,),
        ).fetchall()
        for row in rows:
            raw = row["skus_json"] if isinstance(row, sqlite3.Row) else row[0]
            if not isinstance(raw, str) or not raw:
                continue
            try:
                skus = json.loads(raw)
            except (TypeError, ValueError):
                continue
            if not isinstance(skus, list):
                continue
            priced = sum(
                1 for sku in skus
                if isinstance(sku, dict)
                and (_has_evidence_value(sku.get("price"))
                     or _has_evidence_value(sku.get("sale_price")))
            )
            if priced >= 2:
                return True
        return False

    @staticmethod
    def _snapshot_sku_prices_truncated(snapshot: Mapping) -> bool:
        skus = snapshot.get("skus")
        if not isinstance(skus, list) or len(skus) < 3:
            return False
        priced = sum(
            1 for sku in skus
            if isinstance(sku, dict)
            and (_has_evidence_value(sku.get("price"))
                 or _has_evidence_value(sku.get("sale_price")))
        )
        return priced <= 1

    @staticmethod
    def _known_media_hints(conn, item_id: str) -> tuple[dict[str, str], dict[str, str]]:
        """Load known detail image sha256 hashes and main image ratios from DB."""
        def _load_list(raw) -> list:
            if not isinstance(raw, str) or not raw:
                return []
            try:
                parsed = json.loads(raw)
                return parsed if isinstance(parsed, list) else []
            except (TypeError, ValueError):
                return []

        detail_hashes: dict[str, str] = {}
        image_ratios: dict[str, str] = {}
        latest = conn.execute(
            "SELECT main_images_1x1_json, main_images_3x4_json FROM competitor_snapshots "
            "WHERE item_id=? ORDER BY snapshot_id DESC LIMIT 1",
            (item_id,),
        ).fetchone()
        if latest is not None:
            for url in _load_list(latest["main_images_1x1_json"]):
                if isinstance(url, str) and url:
                    image_ratios[url] = "1x1"
            for url in _load_list(latest["main_images_3x4_json"]):
                if isinstance(url, str) and url:
                    image_ratios[url] = "3x4"
        detail_row = conn.execute(
            "SELECT detail_images_json FROM competitor_snapshots "
            "WHERE item_id=? AND detail_images_json IS NOT NULL "
            "ORDER BY snapshot_id DESC LIMIT 1",
            (item_id,),
        ).fetchone()
        if detail_row is not None:
            for entry in _load_list(detail_row["detail_images_json"]):
                if (isinstance(entry, dict)
                        and isinstance(entry.get("url"), str)
                        and isinstance(entry.get("sha256"), str)
                        and entry["url"] and entry["sha256"]):
                    detail_hashes[entry["url"]] = entry["sha256"]
        return detail_hashes, image_ratios

    def _precheck(self, token: Mapping, trigger: str, now: datetime) -> tuple[str | None, bool]:
        with read_connection(self.db_path, row_factory=sqlite3.Row) as conn:
            conn.execute("BEGIN")
            mismatch = self._token_mismatch(conn, token, trigger, now)
            if mismatch is not None:
                return mismatch, False
            return None, self._had_five_portraits(conn, token["item_id"])

    def _prune(self, conn: sqlite3.Connection, item_id: str,
               fingerprint: str = "") -> None:
        conn.execute(
            """
            DELETE FROM competitor_snapshots
            WHERE item_id=? AND snapshot_id NOT IN (
                SELECT snapshot_id FROM competitor_snapshots
                WHERE item_id=? ORDER BY snapshot_id DESC LIMIT ?
            )
            AND snapshot_id != COALESCE((
                SELECT snapshot_id FROM competitor_snapshots
                WHERE item_id=? AND detail_images_json IS NOT NULL
                ORDER BY snapshot_id DESC LIMIT 1
            ), -1)
            """,
            (item_id, item_id, MAX_HISTORY, item_id),
        )

    def _record_failure_txn(self, conn: sqlite3.Connection, token: Mapping,
                            failure_code: str, checked_at: str,
                            now: datetime, *, risk_stage=None) -> dict:
        row = conn.execute(
            "SELECT * FROM competitor_monitors WHERE item_id=?", (token["item_id"],)
        ).fetchone()
        fingerprint = token.get("buyer_fingerprint") or ""
        state = _read_state(conn, token["item_id"], fingerprint)
        global_pause = failure_code in _PAUSE_CODES
        item_pause = failure_code in _ITEM_PAUSE_CODES
        was_item_paused = _state_item_paused(state)
        keep_item_pause = item_pause or (was_item_paused and not global_pause)
        recorded_code = failure_code
        if failure_code != "risk" or risk_stage not in _RISK_STAGES:
            risk_stage = None
        if was_item_paused and not global_pause and not item_pause:
            # A failed manual verification must not accidentally lift an
            # existing per-item permission pause.
            recorded_code = state["last_error"]
        next_run = (None if global_pause or keep_item_pause or not row["enabled"]
                    else _next_run(now, int(row["interval_minutes"])))
        conn.execute(
            """
            INSERT INTO competitor_states(
                item_id, buyer_fingerprint, last_checked_at, last_error, next_run_at, risk_stage
            ) VALUES(?, ?, ?, ?, ?, ?)
            ON CONFLICT(item_id, buyer_fingerprint) DO UPDATE SET
                last_checked_at=excluded.last_checked_at,
                last_error=excluded.last_error,
                risk_stage=excluded.risk_stage,
                next_run_at=excluded.next_run_at
            """,
            (token["item_id"], fingerprint, checked_at, recorded_code, next_run, risk_stage),
        )
        if global_pause:
            conn.execute(
                "UPDATE competitor_config SET paused_reason=?, paused_at=?, last_error=? WHERE id=1",
                (failure_code, checked_at, failure_code),
            )
        else:
            conn.execute(
                "UPDATE competitor_config SET last_error=? WHERE id=1",
                (recorded_code,),
            )
        return {"status": "error", "ok": False, "item_id": token["item_id"],
                "code": failure_code, "error": failure_code}

    def _commit_success(self, token: Mapping, snapshot: Mapping, trigger: str,
                        now: datetime, cancel_check=None) -> dict:
        if cancel_check is not None:
            cancel_check()
        captured_at = stamp(now)
        with self._snapshot_lock, _capture_transaction(self.db_path) as conn:
            mismatch = self._token_mismatch(conn, token, trigger, now)
            if mismatch is not None:
                return {"status": "skipped", "reason": mismatch, "item_id": token["item_id"],
                        "ok": True}
            fingerprint = token.get("buyer_fingerprint") or ""
            if self._runtime_identity_conflict(
                    token.get("buyer_instance") or "", fingerprint, conn):
                # The merchant binding changed while the platform response was
                # in flight.  Never persist that response; record the identity
                # conflict and pause unattended collection instead.
                return self._record_failure_txn(
                    conn, token, "buyer_identity_conflict", captured_at, now)
            row = conn.execute(
                "SELECT * FROM competitor_monitors WHERE item_id=?", (token["item_id"],)
            ).fetchone()
            # Recheck inside the transaction for alternate sources and concurrent updates.
            if (len(snapshot["main_images_3x4"]) == 3
                    and self._had_five_portraits(conn, token["item_id"])):
                return self._record_failure_txn(
                    conn, token, "risk", captured_at, now, risk_stage="gallery_truncated")
            if (self._snapshot_sku_prices_truncated(snapshot)
                    and self._had_multi_sku_prices(conn, token["item_id"])):
                return self._record_failure_txn(
                    conn, token, "sku_prices_truncated", captured_at, now)
            previous = _latest_snapshot_row(conn, token["item_id"], fingerprint)
            changes = compare_snapshots(snapshot_values(previous) if previous else None, snapshot)
            if snapshot["detail_images"]:
                baseline = conn.execute(
                    "SELECT * FROM competitor_snapshots WHERE item_id=? "
                    "AND detail_images_json IS NOT NULL ORDER BY snapshot_id DESC LIMIT 1",
                    (token["item_id"],),
                ).fetchone()
            else:
                baseline = None
            if not token.get("rendered") and not snapshot["detail_images"]:
                changes["detail_status"] = "not_requested"
            else:
                add_description_changes(changes, snapshot_values(baseline) if baseline else None,
                                        snapshot["detail_images"])
            market_rank = snapshot.get("market_rank")
            market_rank_json = (
                json.dumps(dict(market_rank), ensure_ascii=False)
                if isinstance(market_rank, Mapping) else None
            )
            conn.execute(
                """
                INSERT INTO competitor_snapshots(
                    item_id, captured_at, config_generation, buyer_fingerprint, title,
                    main_images_1x1_json, main_images_3x4_json, main_video_url,
                    skus_json, missing_json, changes_json, detail_images_json,
                    market_rank_json
                ) VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    token["item_id"], captured_at, int(token["config_generation"]),
                    fingerprint,
                    snapshot["title"],
                    json.dumps(snapshot["main_images_1x1"], ensure_ascii=False),
                    json.dumps(snapshot["main_images_3x4"], ensure_ascii=False),
                    snapshot["main_video_url"],
                    json.dumps(snapshot["skus"], ensure_ascii=False),
                    json.dumps(snapshot["missing"], ensure_ascii=False),
                    json.dumps(changes, ensure_ascii=False),
                    json.dumps(snapshot["detail_images"], ensure_ascii=False) if snapshot["detail_images"] else None,
                    market_rank_json,
                ),
            )
            self._prune(conn, token["item_id"], fingerprint)
            category_id = snapshot.get("category_id")
            old_cate_id = _row_value(row, "cate_id", "") or ""
            rank_cate_name = ""
            if isinstance(market_rank, Mapping):
                raw_name = market_rank.get("cate_name")
                if isinstance(raw_name, str) and raw_name.strip():
                    rank_cate_name = raw_name.strip()
            if category_id:
                if rank_cate_name:
                    conn.execute(
                        "UPDATE competitor_monitors SET cate_id=?, cate_name=? WHERE item_id=?",
                        (category_id, rank_cate_name, token["item_id"]),
                    )
                elif category_id != old_cate_id:
                    conn.execute(
                        "UPDATE competitor_monitors SET cate_id=?, cate_name='' WHERE item_id=?",
                        (category_id, token["item_id"]),
                    )
                else:
                    conn.execute(
                        "UPDATE competitor_monitors SET cate_id=? WHERE item_id=?",
                        (category_id, token["item_id"]),
                    )
            elif rank_cate_name:
                conn.execute(
                    "UPDATE competitor_monitors SET cate_name=? WHERE item_id=?",
                    (rank_cate_name, token["item_id"]),
                )
            if market_rank_json is not None:
                conn.execute(
                    "UPDATE competitor_monitors SET latest_rank_json=? WHERE item_id=?",
                    (market_rank_json, token["item_id"]),
                )
            shop_name = _clean_shop_name(snapshot.get("shop_name"))
            shop_icon = _clean_shop_icon_url(snapshot.get("shop_icon"))
            if shop_name and shop_icon:
                conn.execute(
                    "UPDATE competitor_monitors SET shop_name=?, shop_icon=? WHERE item_id=?",
                    (shop_name, shop_icon, token["item_id"]),
                )
            elif shop_name:
                conn.execute(
                    "UPDATE competitor_monitors SET shop_name=? WHERE item_id=?",
                    (shop_name, token["item_id"]),
                )
            elif shop_icon:
                conn.execute(
                    "UPDATE competitor_monitors SET shop_icon=? WHERE item_id=?",
                    (shop_icon, token["item_id"]),
                )
            next_run = (_next_run(now, int(row["interval_minutes"]))
                        if row["enabled"] else None)
            conn.execute(
                """
                INSERT INTO competitor_states(
                    item_id, buyer_fingerprint, last_checked_at, last_success_at,
                    next_run_at, last_error
                ) VALUES(?, ?, ?, ?, ?, NULL)
                ON CONFLICT(item_id, buyer_fingerprint) DO UPDATE SET
                    last_checked_at=excluded.last_checked_at,
                    last_success_at=excluded.last_success_at,
                    next_run_at=excluded.next_run_at,
                    last_error=NULL, risk_stage=NULL
                """,
                (token["item_id"], fingerprint, captured_at, captured_at, next_run),
            )
            conn.execute(
                "UPDATE competitor_config SET paused_reason=NULL, paused_at=NULL, last_error=NULL, "
                "verified_at=? WHERE id=1", (captured_at,)
            )
        return {"status": "ok", "ok": True, "item_id": token["item_id"],
                "captured_at": captured_at, "snapshot": {**snapshot, "changes": changes}}

    def _commit_failure(self, token: Mapping, code: str, trigger: str,
                        now: datetime, *, risk_stage=None) -> dict:
        failure_code = _safe_error_code(code)
        checked_at = stamp(now)
        with self._snapshot_lock, _capture_transaction(self.db_path) as conn:
            mismatch = self._token_mismatch(conn, token, trigger, now)
            if mismatch is not None:
                return {"status": "skipped", "reason": mismatch, "item_id": token["item_id"],
                        "ok": True}
            if self._runtime_identity_conflict(
                    token.get("buyer_instance") or "",
                    token.get("buyer_fingerprint") or "", conn):
                failure_code = "buyer_identity_conflict"
            return self._record_failure_txn(
                conn, token, failure_code, checked_at, now, risk_stage=risk_stage)

    def _wait_buyer_cooldown(self, item_id: str, *, cancel_check=None) -> None:
        """Enforce a gentle cooldown between live buyer fetches to avoid Taobao risk triggers."""
        if self.source is not None:
            return
        with _LAST_BUYER_FETCH_LOCK:
            last_at = _LAST_BUYER_FETCH_AT
        if last_at <= 0:
            return
        target_gap = random.uniform(
            CROSS_ITEM_COOLDOWN_MIN_SECONDS, CROSS_ITEM_COOLDOWN_MAX_SECONDS)
        remaining = (last_at + target_gap) - time.monotonic()
        if remaining <= 0:
            return
        LOG.info("竞品 %s 抓取前冷却 %.1f 秒（防风控错峰）", item_id, remaining)
        end = time.monotonic() + remaining
        while True:
            if cancel_check is not None:
                cancel_check()
            left = end - time.monotonic()
            if left <= 0:
                break
            time.sleep(min(0.5, left))

    def _record_buyer_fetch_finished(self, item_id: str) -> None:
        if self.source is not None:
            return
        global _LAST_BUYER_FETCH_AT, _LAST_BUYER_FETCH_ITEM
        with _LAST_BUYER_FETCH_LOCK:
            _LAST_BUYER_FETCH_AT = time.monotonic()
            _LAST_BUYER_FETCH_ITEM = str(item_id or "")

    def execute_fetch(self, token: Mapping, *, trigger: str | None = None,
                      cancel_check=None) -> dict:
        trigger = trigger or token.get("trigger") or "manual"
        if cancel_check is not None:
            cancel_check()
        now = self.current_time()
        mismatch, had_five = self._precheck(token, trigger, now)
        if mismatch is not None:
            return {"status": "skipped", "reason": mismatch, "item_id": token["item_id"],
                    "ok": True}
        if self._runtime_identity_conflict(
                token.get("buyer_instance") or "",
                token.get("buyer_fingerprint") or ""):
            # Recheck local merchant bindings immediately before any platform
            # read; the same check runs again inside the snapshot transaction.
            return self._commit_failure(
                token, "buyer_identity_conflict", trigger, self.current_time())
        self._wait_buyer_cooldown(token["item_id"], cancel_check=cancel_check)
        try:
            with _buyer_browser_guard(self.db_path, token["buyer_instance"]):
                module = self._source_module()
                fetcher = getattr(module, "fetch_competitor", None)
                if not callable(fetcher):
                    raise CompetitorError("source_unavailable", status=503)
                options = {}
                if token.get("rendered") and trigger == "manual":
                    options["rendered"] = True
                if had_five:
                    options["had_five_portraits"] = True
                try:
                    sig_params = inspect.signature(fetcher).parameters
                    accepts_kw = any(
                        p.kind == inspect.Parameter.VAR_KEYWORD
                        for p in sig_params.values()
                    )
                except (TypeError, ValueError):
                    sig_params = {}
                    accepts_kw = False
                if (accepts_kw or "known_detail_hashes" in sig_params
                        or "known_image_ratios" in sig_params
                        or "had_multi_sku_prices" in sig_params):
                    with read_connection(self.db_path, row_factory=sqlite3.Row) as conn:
                        known_detail_hashes, known_image_ratios = self._known_media_hints(
                            conn, token["item_id"]
                        )
                        had_multi_sku_prices = self._had_multi_sku_prices(conn, token["item_id"])
                    if known_detail_hashes and (accepts_kw or "known_detail_hashes" in sig_params):
                        options["known_detail_hashes"] = known_detail_hashes
                    if known_image_ratios and (accepts_kw or "known_image_ratios" in sig_params):
                        options["known_image_ratios"] = known_image_ratios
                    if had_multi_sku_prices and (accepts_kw or "had_multi_sku_prices" in sig_params):
                        options["had_multi_sku_prices"] = True
                payload = fetcher(
                    token["url"],
                    buyer_instance=token["buyer_instance"],
                    expected_buyer_fingerprint=token.get("buyer_fingerprint") or "",
                    **options,
                )
        except TaskCancelled:
            raise
        except CompetitorError as exc:
            return self._commit_failure(token, exc.code, trigger, self.current_time())
        except Exception as exc:
            return self._commit_failure(token, _source_error_code(exc), trigger,
                                        self.current_time(), risk_stage=getattr(exc, "risk_stage", None))
        finally:
            self._record_buyer_fetch_finished(token["item_id"])
        if cancel_check is not None:
            cancel_check()
        if not isinstance(payload, Mapping):
            return self._commit_failure(token, "fetch_failed", trigger, self.current_time())
        snapshot = _normalize_snapshot(payload)
        if snapshot.get("shop_name"):
            cache_shop_icon(self.db_path, snapshot["shop_name"], snapshot.get("shop_icon") or "")
        # The buyer capture is already complete and _buyer_browser_guard has
        # been released above, so the shop SYCM rank lookup never holds the
        # buyer browser lease.
        market_rank = None
        rank_fetcher = self._rank_fetcher()
        if rank_fetcher is not None:
            cate_id, cate_name = self._resolve_rank_category(token["item_id"], snapshot)
            cached_unauth = self._cached_not_authorized_rank(token["item_id"], cate_id)
            if cached_unauth is not None:
                market_rank = cached_unauth
            else:
                market_rank = self._lookup_rank(
                    rank_fetcher, token["item_id"], cate_id, cate_name)
            snapshot["market_rank"] = market_rank
        result = self._commit_success(token, snapshot, trigger, self.current_time(),
                                      cancel_check=cancel_check)
        if isinstance(market_rank, Mapping):
            result = {
                **result,
                "market_rank": market_rank,
                "market_rank_status": market_rank.get("status"),
            }
            if market_rank.get("status") == "timeout":
                error = market_rank.get("error") or _rank_timeout_text()
                LOG.warning(
                    "竞品 %s 生意参谋榜单排名查询超时，已保留本次商品快照：%s",
                    token["item_id"], error,
                )
                result["rank_error"] = error
        return result

    def _persist_rank_result(self, item_id: str, result: Mapping, *,
                             before_gen: int, before_cate_id: str,
                             before_snapshot_id: int | None) -> dict | None:
        """Persist a manual rank refresh without touching changes_json.

        Returns a ``stale_state`` payload when the monitor was edited or a
        newer capture landed while the lookup was in flight; otherwise returns
        ``None`` after persisting.
        """
        rank_json = json.dumps(dict(result), ensure_ascii=False)
        raw_name = result.get("cate_name")
        cate_name = raw_name.strip() if isinstance(raw_name, str) and raw_name.strip() else ""
        status = result.get("status")
        with self._snapshot_lock, write_connection(
                self.db_path, row_factory=sqlite3.Row) as conn, immediate_transaction(conn):
            current = conn.execute(
                "SELECT cate_id, cate_name, config_generation, latest_rank_json "
                "FROM competitor_monitors WHERE item_id=?",
                (item_id,),
            ).fetchone()
            if current is None:
                raise CompetitorError("not_found", status=404)
            latest = conn.execute(
                "SELECT snapshot_id, market_rank_json FROM competitor_snapshots "
                "WHERE item_id=? ORDER BY snapshot_id DESC LIMIT 1",
                (item_id,),
            ).fetchone()
            cur_latest_id = latest["snapshot_id"] if latest is not None else None
            if (int(current["config_generation"] or 0) != before_gen
                    or str(current["cate_id"] or "") != before_cate_id
                    or cur_latest_id != before_snapshot_id):
                cur_cate_id = current["cate_id"] or ""
                current_rank = _json_dict_value(current["latest_rank_json"])
                if current_rank is None and latest is not None:
                    snapshot_rank = _json_dict_value(latest["market_rank_json"])
                    if _snapshot_rank_matches_category(snapshot_rank, cur_cate_id):
                        current_rank = snapshot_rank
                return {
                    "ok": True,
                    "skipped": True,
                    "reason": "stale_state",
                    "item_id": item_id,
                    "market_rank": current_rank,
                }
            if cate_name:
                conn.execute(
                    "UPDATE competitor_monitors SET latest_rank_json=?, cate_name=? "
                    "WHERE item_id=?",
                    (rank_json, cate_name, item_id),
                )
            else:
                conn.execute(
                    "UPDATE competitor_monitors SET latest_rank_json=? WHERE item_id=?",
                    (rank_json, item_id),
                )
            if status not in {"ranked", "unranked"}:
                return None
            if before_snapshot_id is None:
                return None
            snapshot = conn.execute(
                "SELECT snapshot_id, market_rank_json FROM competitor_snapshots "
                "WHERE snapshot_id=? AND item_id=?",
                (before_snapshot_id, item_id),
            ).fetchone()
            if snapshot is None:
                return None
            existing_raw = snapshot["market_rank_json"]
            existing = _json_dict_value(existing_raw)
            replaceable = (
                existing_raw is None
                or (isinstance(existing_raw, str) and not existing_raw.strip())
                or existing is None
                or existing.get("status") == "timeout"
            )
            if not replaceable:
                return None
            conn.execute(
                "UPDATE competitor_snapshots SET market_rank_json=? WHERE snapshot_id=?",
                (rank_json, snapshot["snapshot_id"]),
            )
            return None

    def refresh_market_rank(self, item_id: object) -> dict:
        """Manually refresh one competitor item's SYCM live market rank."""
        item_id = _clean_rank_item_id(item_id)
        with read_connection(self.db_path, row_factory=sqlite3.Row) as conn:
            conn.execute("BEGIN")
            row = conn.execute(
                "SELECT cate_id, cate_name, config_generation FROM competitor_monitors "
                "WHERE item_id=?",
                (item_id,),
            ).fetchone()
            latest = conn.execute(
                "SELECT snapshot_id FROM competitor_snapshots WHERE item_id=? "
                "ORDER BY snapshot_id DESC LIMIT 1",
                (item_id,),
            ).fetchone() if row is not None else None
        if row is None:
            raise CompetitorError("not_found", status=404)
        before_gen = int(row["config_generation"] or 0)
        before_cate_id = str(row["cate_id"] or "")
        before_snapshot_id = latest["snapshot_id"] if latest is not None else None
        expected = {
            "before_gen": before_gen,
            "before_cate_id": before_cate_id,
            "before_snapshot_id": before_snapshot_id,
        }
        cate_id = before_cate_id
        cate_name = row["cate_name"] or ""
        if not cate_id:
            result = _rank_result(
                item_id, "", cate_name, status="no_category",
                error=NO_CATEGORY_MESSAGE,
            )
            stale = self._persist_rank_result(item_id, result, **expected)
            if stale is not None:
                return stale
            return {"ok": True, "item_id": item_id, "market_rank": result}
        fetcher = self._rank_fetcher()
        if fetcher is None:
            result = _rank_result(
                item_id, cate_id, cate_name, status="unavailable",
                error="店铺生意参谋未登录或取数桥未连接",
            )
            stale = self._persist_rank_result(item_id, result, **expected)
            if stale is not None:
                return stale
            return {"ok": True, "item_id": item_id, "market_rank": result}
        result = self._lookup_rank(
            fetcher, item_id, cate_id, cate_name, force_refresh_cates=True)
        stale = self._persist_rank_result(item_id, result, **expected)
        if result.get("status") == "timeout":
            error = result.get("error") or _rank_timeout_text()
            exc = CompetitorError("rank_timeout", error, status=504)
            exc.market_rank = result  # type: ignore[attr-defined]
            raise exc
        if stale is not None:
            return stale
        return {"ok": True, "item_id": item_id, "market_rank": result}

    # --- in-flight / scheduling ------------------------------------------
    def _clear_inflight(self, item_id: str, task_id: str | None = None) -> None:
        with self._inflight_lock:
            current = self._inflight.get(item_id)
            if current is not None and (task_id is None or getattr(current, "id", None) == task_id):
                self._inflight.pop(item_id, None)

    def _existing_inflight(self, item_id: str):
        with self._inflight_lock:
            task = self._inflight.get(item_id)
            if task is None:
                return None
            if _task_finished(task):
                self._inflight.pop(item_id, None)
                return None
            return task

    def _register_inflight(self, item_id: str, task: object) -> None:
        with self._inflight_lock:
            self._inflight[item_id] = task

    def due_items(self, now: datetime | None = None) -> list[str]:
        current = now_cn(now) if now is not None else self.current_time()
        with read_connection(self.db_path, row_factory=sqlite3.Row) as conn:
            conn.execute("BEGIN")
            buyer_instance, fingerprint, _, paused_reason = _read_config(conn)
            if not buyer_instance or not fingerprint or paused_reason:
                return []
            rows = conn.execute(
                "SELECT m.item_id, s.next_run_at, s.last_error FROM competitor_monitors m "
                "LEFT JOIN competitor_states s ON s.item_id=m.item_id "
                "AND s.buyer_fingerprint=? WHERE m.enabled=1",
                (fingerprint,),
            ).fetchall()
        due = []
        for row in rows:
            if row["last_error"] in _ITEM_PAUSE_CODES:
                continue
            if _is_due_at(row["next_run_at"], current):
                due.append((_parse_stamp(row["next_run_at"]) or datetime.min.replace(tzinfo=CN),
                            row["item_id"]))
        due.sort(key=lambda entry: (entry[0], entry[1]))
        return [item_id for _, item_id in due]

    def scheduler_tick(self, now: datetime | None = None, *, submit=None) -> list[str]:
        current = now_cn(now) if now is not None else self.current_time()
        if not self.scheduler_enabled():
            return []
        if submit is None:
            from .task_queue import get_queue

            queue = get_queue(self.db_path)
            submit = lambda item_id: submit_fetch(  # noqa: E731
                queue, self, item_id, trigger="schedule", now=current)
        attempted: list[str] = []
        for item_id in self.due_items(current):
            if not self.scheduler_enabled():
                break
            try:
                submit(item_id)
            except Exception:
                # CollectionBusy / queue errors: keep the item due for the next tick.
                break
            attempted.append(item_id)
        return attempted


def _scheduler_loop(service: CompetitorService, stop_event: threading.Event, submit) -> None:
    while not stop_event.wait(20):
        try:
            service.scheduler_tick(submit=submit)
        except Exception:
            LOG.warning("竞品采集调度失败")


def start_competitor_scheduler(service: CompetitorService, stop_event: threading.Event, *,
                               submit=None) -> threading.Thread | None:
    """Start the unattended scheduler on production hosts (disabled on macOS)."""
    if not service.scheduler_enabled():
        return None
    thread = threading.Thread(
        target=_scheduler_loop, args=(service, stop_event, submit),
        name="miao-competitor-scheduler", daemon=True,
    )
    thread.start()
    return thread


def _account_sources():
    from . import account_sources
    return account_sources


def _buyer_binding(db_path: Path | str):
    return _account_sources().buyer_binding(db_path)


def submit_fetch(queue, service: CompetitorService, item_id: object, *,
                 trigger: str = "manual", now: datetime | None = None,
                 rendered: bool = False) -> dict | None:
    """Submit one competitor fetch through the global task queue (async)."""
    from .task_queue import CollectionBinding, QueueError, Task, TaskSpec

    def original_trigger_for(spec) -> str:
        args = dict(getattr(spec, "args", ()) or ())
        saved = args.get("trigger")
        return saved if saved in {"manual", "schedule"} else trigger

    def read_binding():
        binding = _buyer_binding(service.db_path)
        if binding is not None and (
                not isinstance(binding, CollectionBinding)
                or binding.role != "buyer"
                or binding.shop is not None):
            raise ValueError("invalid buyer binding")
        return binding

    item_id = _clean_item_id(item_id)
    if not isinstance(rendered, bool) or (rendered and trigger != "manual"):
        raise CompetitorError("invalid_request")
    token = service.fetch_token(item_id, trigger=trigger, now=now)
    if token is None:
        return None
    token["rendered"] = rendered
    try:
        binding = read_binding()
    except (ValueError, ImportError):
        raise CompetitorError("identity_unverified", status=409) from None
    spec = TaskSpec(
        "sync", "schedule" if trigger == "schedule" else "ui",
        TASK_JOB_ID, None, {"trigger": trigger},
        dedupe_key=f"competitor:{item_id}",
        binding=binding,
    )

    def execute(task):
        if task.spec.binding is None:
            try:
                current_binding = read_binding()
            except (ValueError, ImportError):
                raise QueueError("source_unverified") from None
            if current_binding is not None:
                raise QueueError("source_unverified")
        if getattr(task.spec, "source", None) == "retry":
            original_trigger = original_trigger_for(task.spec)
            if (original_trigger == "schedule"
                    and not service.scheduler_enabled()):
                return {"status": "skipped", "reason": "scheduler_disabled",
                        "item_id": item_id, "ok": True}
            if (original_trigger == "schedule"
                    and service._item_permission_paused(item_id)):
                return {"status": "skipped", "reason": "not_due",
                        "item_id": item_id, "ok": True}
            try:
                retry_token = service.retry_token(
                    item_id, original_trigger=original_trigger)
            except CompetitorError as exc:
                return {"status": "skipped", "reason": exc.code,
                        "item_id": item_id, "ok": True}
            if retry_token is None:
                if (original_trigger == "schedule"
                        and service._item_permission_paused(item_id)):
                    return {"status": "skipped", "reason": "not_due",
                            "item_id": item_id, "ok": True}
                return {"status": "skipped", "reason": "identity_paused",
                        "item_id": item_id, "ok": True}
            retry_token["rendered"] = rendered
            return service.execute_fetch(
                retry_token, trigger=original_trigger, cancel_check=task.check)
        return service.execute_fetch(token, trigger=trigger, cancel_check=task.check)

    def validate(retry_spec):
        # Explicit retries build a fresh executable task for the current
        # binding/generation/risk state rather than reusing an expired scheduled
        # token.  Unavailable or unsafe conditions stay non-retryable.
        original_trigger = original_trigger_for(retry_spec)
        if (original_trigger == "schedule"
                and not service.scheduler_enabled()):
            raise QueueError("not_retryable")
        if (original_trigger == "schedule"
                and service._item_permission_paused(item_id)):
            raise QueueError("not_retryable")
        try:
            retry_token = service.retry_token(
                item_id, original_trigger=original_trigger)
        except CompetitorError:
            raise QueueError("not_retryable") from None
        if retry_token is None or service._runtime_identity_conflict(
                retry_token["buyer_instance"], retry_token["buyer_fingerprint"]):
            raise QueueError("not_retryable")
        try:
            current_binding = read_binding()
        except (ValueError, ImportError):
            raise QueueError("source_unverified") from None
        if current_binding != retry_spec.binding:
            raise QueueError("source_unverified")

    task = Task(spec, execute, validate=validate, name=TASK_NAME)
    accepted = queue.submit_batch([task])
    if accepted is None:
        return None
    if accepted is not task:
        if trigger == "schedule":
            return None
        response = queue.accepted_response(accepted)
        response.update({"item_id": item_id, "reused": True})
        return response
    response = queue.accepted_response(accepted)
    response["item_id"] = item_id
    return response


def _default_service(db_path: Path | str) -> CompetitorService:
    return CompetitorService(db_path)


def list_competitors(db_path: Path | str, args: Mapping | None = None, *,
                     service: CompetitorService | None = None) -> dict:
    item_id = None
    if args:
        if not isinstance(args, Mapping) or set(args) - {"item_id"}:
            raise CompetitorError("invalid_request")
        values = args.get("item_id")
        if values is not None:
            if (not isinstance(values, (list, tuple)) or len(values) != 1
                    or not isinstance(values[0], str) or not values[0]):
                raise CompetitorError("invalid_request")
            item_id = values[0]
    return (service or _default_service(db_path)).list_competitors(item_id)


def save_item(db_path: Path | str, body: object, *,
              service: CompetitorService | None = None) -> dict:
    return (service or _default_service(db_path)).save_item(body)


def refresh_market_rank(db_path: Path | str, item_id: object, *,
                        service: CompetitorService | None = None) -> dict:
    return (service or _default_service(db_path)).refresh_market_rank(item_id)


def save_config(db_path: Path | str, body: object, *,
                service: CompetitorService | None = None) -> dict:
    return (service or _default_service(db_path)).save_config(body)


def get_buyer(db_path: Path | str, *,
              service: CompetitorService | None = None,
              skip_disabled_browser: bool = False) -> dict:
    return (service or _default_service(db_path)).get_buyer(
        skip_disabled_browser=skip_disabled_browser,
    )


def save_buyer(db_path: Path | str, body: object, *,
               service: CompetitorService | None = None) -> dict:
    return (service or _default_service(db_path)).save_buyer(body)


def reverify_buyer(db_path: Path | str, body: object, *,
                   service: CompetitorService | None = None) -> dict:
    """Re-probe the already bound buyer identity without replacing the binding."""
    return (service or _default_service(db_path)).check_buyer(body)


def discover_buyers(db_path: Path | str, *,
                    service: CompetitorService | None = None,
                    env: Mapping[str, str] | None = None) -> dict:
    return (service or _default_service(db_path)).discover_buyers(env=env)


get_competitor_buyer = get_buyer
save_competitor_buyer = save_buyer
discover_competitor_buyers = discover_buyers


def get_competitors(db_path: Path | str, args: Mapping | None = None, *,
                    service: CompetitorService | None = None) -> dict:
    return list_competitors(db_path, args, service=service)


def due_items(db_path: Path | str, now: datetime | None = None, *,
              service: CompetitorService | None = None) -> list[str]:
    return (service or _default_service(db_path)).due_items(now)


def scheduler_tick(db_path: Path | str, now: datetime | None = None, *, submit=None,
                   service: CompetitorService | None = None) -> list[str]:
    return (service or _default_service(db_path)).scheduler_tick(now, submit=submit)


start_scheduler = start_competitor_scheduler
