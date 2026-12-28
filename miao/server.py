"""喵助理本地 Web 服务（127.0.0.1，零外部依赖）。"""
from __future__ import annotations

import argparse
import base64
from collections.abc import Mapping
from contextlib import ExitStack, contextmanager
import csv
from datetime import datetime, timedelta
import hmac
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import ipaddress
import inspect
import io
import json
import logging
import mimetypes
import os
from pathlib import Path
import re
import sqlite3
import stat
import subprocess
import sys
import threading
import time
from typing import Any, Callable
from urllib.parse import parse_qs, quote, urlparse, urlsplit
from urllib.request import urlopen
import uuid
import webbrowser

from .collection_lock import (
    CollectionBusy, collection_is_busy, collection_lock,
)
from .db import initialize_journal, local_storage_confirmed, read_connection, write_connection
from . import (
    ab_test, ai, auth, backup, browser, collector, competitors, db, login_recovery, notify, query as mq,
    review_assets, review_exclusions, review_product_context, reviews, supplements, sysops, tray, updater,
)
from .config import ALIMAMA_ROOT, CN, DEFAULT_DB, ROOT
from .schema import ensure_miao_schema
from .task_queue import CollectionBinding, QueueError, Task, TaskSpec, encode_summary, get_queue

try:
    from . import cft_runtime
except ImportError:
    cft_runtime = None
_INITIAL_CFT_RUNTIME = cft_runtime
_INITIAL_BROWSER_CFT_RUNTIME = getattr(browser, "cft_runtime", None)

WEB_DIR = ROOT / "web"

_SYNC_LOCK = threading.Lock()
_EMPTY_SYNC: dict[str, object] = {
    "running": False,
    "job_id": None,
    "job_name": None,
    "step_done": 0,
    "step_total": 0,
    "current_step": "",
    "logs": [],
    "last_result": None,
}
_ACTIVE_SYNCS: dict[Path, dict[str, object]] = {}
_INFLIGHT_FETCHES = 0
RESTART_LEAD_SECONDS = 180
PREVIEW_BODY_LIMIT = 1024 * 1024
JSON_BODY_LIMIT = 128 * 1024


class _PayloadTooLargeError(ValueError):
    """Raised when a JSON request body exceeds JSON_BODY_LIMIT."""

    def __init__(self, length: int):
        self.length = int(length)
        super().__init__(f"请求体不能超过 {JSON_BODY_LIMIT // 1024}KB")


class MiaoHTTPServer(ThreadingHTTPServer):
    """HTTP server tuned for many short-lived browser connections."""

    daemon_threads = True
    allow_reuse_address = True
    request_queue_size = 64


_BASE_THREADING_HTTP_SERVER = ThreadingHTTPServer


def _is_loopback_ip(value: object) -> bool:
    if not isinstance(value, str):
        return False
    text = value.strip()
    if not text:
        return False
    try:
        address = ipaddress.ip_address(text.split("%", 1)[0])
    except ValueError:
        return False
    if isinstance(address, ipaddress.IPv6Address) and address.ipv4_mapped is not None:
        address = address.ipv4_mapped
    return address.is_loopback


def _is_local_host_header(value: object) -> bool:
    if not isinstance(value, str):
        return False
    text = value.strip()
    if not text or any(ord(ch) < 32 or ch.isspace() for ch in text):
        return False
    try:
        parsed = urlsplit(f"//{text}")
        _ = parsed.port
    except ValueError:
        return False
    if parsed.path or parsed.query or parsed.fragment or parsed.username or parsed.password:
        return False
    hostname = parsed.hostname
    if not hostname:
        return False
    if hostname.rstrip(".").lower() == "localhost":
        return True
    return _is_loopback_ip(hostname)


def _local_lookup_allowed(
    client_address: object, host_header: object, password: str, *, proxied: bool = False,
) -> bool:
    """When auth is off, only local loopback callers with a local Host may lookup."""
    if password:
        return True
    if proxied:
        return False
    client_host = ""
    if isinstance(client_address, (tuple, list)) and client_address:
        client_host = client_address[0]
    return _is_loopback_ip(client_host) and _is_local_host_header(host_header)


def _sync_snapshot(db_path: Path) -> dict[str, object]:
    path = db_path.expanduser().resolve()
    with _SYNC_LOCK:
        return dict(_ACTIVE_SYNCS.get(path, _EMPTY_SYNC))


@contextmanager
def _track_inflight_fetch():
    global _INFLIGHT_FETCHES
    with _SYNC_LOCK:
        _INFLIGHT_FETCHES += 1
    try:
        yield
    finally:
        with _SYNC_LOCK:
            _INFLIGHT_FETCHES = max(0, _INFLIGHT_FETCHES - 1)


def _has_macos_launchd_hourly() -> bool:
    """Return True when macOS external launchd hourly agent plist is installed."""
    if sys.platform != "darwin":
        return False
    plist = Path.home() / "Library" / "LaunchAgents" / "com.miao-assistant.hourly-sync.plist"
    return plist.is_file()


def resolve_builtin_hourly_scheduler(
    env: dict[str, str] | None = None,
    *,
    has_external_launchd: bool | None = None,
) -> tuple[bool, str]:
    """Decide whether the built-in hourly scheduler should run.

    1. Explicit MIAO_ENABLE_HOURLY_SCHEDULER env var wins (1/true/yes/on vs 0/false/no/off).
    2. If macOS external launchd plist is installed, stay off by default to avoid duplicate runs.
    3. Otherwise (Windows, Docker/NAS, Linux, or macOS without launchd), enable by default so
       watched items are collected automatically every hour out of the box.
    """
    environ = os.environ if env is None else env
    raw = (environ.get("MIAO_ENABLE_HOURLY_SCHEDULER") or "").strip().lower()
    if raw in ("1", "true", "yes", "on"):
        return True, "env"
    if raw in ("0", "false", "no", "off"):
        return False, "env_disabled"
    ext = _has_macos_launchd_hourly() if has_external_launchd is None else has_external_launchd
    if ext:
        return False, "launchd"
    return True, "builtin_default"


def _list_enabled_hourly_job_ids(db_path: Path) -> list[str]:
    if not db_path.is_file():
        return []
    try:
        with read_connection(db_path) as conn:
            rows = conn.execute(
                """
                SELECT job_id FROM sync_jobs
                WHERE enabled=1 AND schedule_hourly=1
                ORDER BY CASE WHEN job_id='watched_hourly' THEN 0 ELSE 1 END, job_id
                """
            ).fetchall()
            return [str(r[0]) for r in rows if r and r[0]]
    except sqlite3.OperationalError:
        return []


def _has_enabled_hourly_jobs(db_path: Path) -> bool:
    return bool(_list_enabled_hourly_job_ids(db_path))


def _has_run_started_since(db_path: Path, since_iso: str, job_id: str | None = None) -> bool:
    if not db_path.is_file():
        return False
    try:
        with read_connection(db_path) as conn:
            if job_id:
                row = conn.execute(
                    "SELECT 1 FROM sync_runs WHERE job_id = ? AND started_at >= ? LIMIT 1",
                    (job_id, since_iso),
                ).fetchone()
            else:
                row = conn.execute(
                    "SELECT 1 FROM sync_runs WHERE started_at >= ? LIMIT 1",
                    (since_iso,),
                ).fetchone()
            return row is not None
    except sqlite3.OperationalError:
        return False


def check_restart_safety(
    db_path: Path,
    now: datetime | None = None,
    *,
    active_sync: dict[str, object] | None = None,
    inflight_fetches: int | None = None,
    lead_seconds: int = RESTART_LEAD_SECONDS,
    attempted_daily_slots: set[str] | None = None,
    attempted_hourly_slots: set[str] | None = None,
) -> tuple[bool, str]:
    """Return (is_safe, reason). Defers hot-update restart while a job is running or about to start."""
    sync_snapshot = _sync_snapshot(db_path) if active_sync is None else active_sync
    with _SYNC_LOCK:
        inflight = _INFLIGHT_FETCHES if inflight_fetches is None else inflight_fetches

    if sync_snapshot.get("running"):
        job_name = str(sync_snapshot.get("job_name") or sync_snapshot.get("job_id") or "采集任务")
        return False, f"当前有采集任务正在运行（{job_name}），完成后将自动重启"

    if inflight > 0:
        return False, "当前有商品数据拉取正在执行，完成后将自动重启"

    activity = get_queue(db_path).busy_snapshot()
    if activity["running"] or activity["queued"] or activity["observed"]:
        return False, "当前有任务正在执行或等待，完成后将自动重启"

    if collection_is_busy(db_path):
        return False, "当前有采集或账号会话操作正在执行，完成后将自动重启"

    cur = now or datetime.now(CN)
    lead_min = max(1, (lead_seconds + 59) // 60)
    daily_done = attempted_daily_slots or set()
    hourly_done = attempted_hourly_slots or set()

    # 1. Hourly scheduled jobs run at 01:00 .. 23:00
    if _has_enabled_hourly_jobs(db_path):
        # Next upcoming :00 boundary
        next_hour_dt = cur.replace(minute=0, second=0, microsecond=0) + timedelta(hours=1)
        if 1 <= next_hour_dt.hour <= 23:
            delta = (next_hour_dt - cur).total_seconds()
            if 0 < delta <= lead_seconds:
                return (
                    False,
                    f"距离下一次整点计划任务（{next_hour_dt.strftime('%H:%M')}）不足 {lead_min} 分钟，任务结束后将自动重启",
                )
        # First 60s of an hourly trigger slot (allow cron/launchd/scheduler to kick off)
        if 1 <= cur.hour <= 23 and cur.minute == 0:
            slot = cur.strftime("%Y-%m-%d-%H")
            hour_start = cur.replace(minute=0, second=0, microsecond=0).isoformat(timespec="seconds")
            if slot not in hourly_done and not _has_run_started_since(db_path, hour_start):
                return (
                    False,
                    f"正处于整点计划任务触发窗口（{cur.strftime('%H:00')}），任务结束后将自动重启",
                )

    # 2. Built-in daily settled backfill runs at 09:05 and 12:05 (only when dates are missing)
    for target_hour in (9, 12):
        slot = f"{cur.strftime('%Y-%m-%d')}-{target_hour:02d}"
        if slot in daily_done:
            continue
        target_dt = cur.replace(hour=target_hour, minute=5, second=0, microsecond=0)
        delta = (target_dt - cur).total_seconds()
        if -60 <= delta <= lead_seconds:
            try:
                missing = collector.find_missing_daily_dates(db_path, lookback_days=7)
            except Exception:
                missing = []
            if missing:
                return (
                    False,
                    f"距离 {target_hour:02d}:05 自动日结补抓不足 {lead_min} 分钟，任务结束后将自动重启",
                )

    return True, ""


def try_begin_restart(db_path: Path, **kwargs) -> tuple[bool, str]:
    safe, reason = check_restart_safety(db_path, **kwargs)
    if not safe:
        return safe, reason
    queue = get_queue(db_path)
    if not queue.begin_restart():
        return False, "任务队列状态已变化，请稍后重试"
    try:
        if not collection_is_busy(db_path):
            return True, ""
    except BaseException:
        queue.abort_restart()
        raise
    queue.abort_restart()
    return False, "当前有采集或账号会话操作正在执行，完成后将自动重启"


def _first(qs: dict[str, list[str]], key: str, default: str | None = None) -> str | None:
    vals = qs.get(key)
    if not vals:
        return default
    v = vals[0].strip()
    return v if v else default


def _browser_role(value: object) -> str:
    """Strictly validate an explicitly supplied managed-browser role."""
    if not isinstance(value, str):
        raise ValueError("不支持的浏览器角色")
    role = value.strip()
    if role not in ("shop", "buyer"):
        raise ValueError("不支持的浏览器角色")
    return role


def _query_browser_role(parsed) -> str:
    """Only a missing role query key defaults to shop; blank/invalid is an error."""
    args = parse_qs(parsed.query, keep_blank_values=True)
    if "role" not in args:
        return "shop"
    values = args["role"]
    if len(values) != 1:
        raise ValueError("不支持的浏览器角色")
    return _browser_role(values[0])


def _body_browser_role(body: dict) -> str:
    """Only a missing role body key defaults to shop; blank/invalid is an error."""
    if "role" not in body:
        return "shop"
    return _browser_role(body.get("role"))


def _browser_manager(role: str = "shop"):
    """Return the role's managed browser manager (never fall back to shop)."""
    role = _browser_role(role)
    if role == "buyer":
        return browser.get_buyer_manager()
    return browser.get_manager(role="shop")


def _accepts_kwarg(fn, name: str) -> bool:
    """Whether ``fn`` can be called with keyword ``name`` (tolerates test doubles)."""
    try:
        params = inspect.signature(fn).parameters
    except (TypeError, ValueError):
        return False
    if name in params:
        return True
    return any(p.kind == inspect.Parameter.VAR_KEYWORD for p in params.values())


def _split_etag_list(value: str) -> list[str]:
    """Split an If-None-Match value on commas outside quoted ETags."""
    parts: list[str] = []
    buf: list[str] = []
    in_quotes = False
    for ch in value:
        if ch == '"':
            in_quotes = not in_quotes
            buf.append(ch)
            continue
        if ch == "," and not in_quotes:
            parts.append("".join(buf))
            buf = []
            continue
        buf.append(ch)
    if buf or value:
        parts.append("".join(buf))
    return parts


def _if_none_match_matches(header_values: list[str], etag: str) -> bool:
    """Weak comparison for repeated/comma-separated If-None-Match headers."""
    for raw in header_values:
        for token in _split_etag_list(str(raw)):
            candidate = token.strip()
            if not candidate:
                continue
            if candidate == "*":
                return True
            if candidate[:2].lower() == "w/":
                candidate = candidate[2:].strip()
            if candidate == etag:
                return True
    return False


def _call_browser_get_status(
    mgr,
    db_path: Path,
    *,
    include_memory: bool = False,
    max_age: float = 0.0,
    nonblocking: bool = False,
    force_refresh: bool = False,
):
    """Call ``mgr.get_status`` while tolerating older/fake signatures in tests."""
    getter = mgr.get_status
    try:
        params = inspect.signature(getter).parameters
        var_kw = any(p.kind == inspect.Parameter.VAR_KEYWORD for p in params.values())
    except (TypeError, ValueError):
        params = None
        var_kw = True
    if params is None:
        call_kwargs: dict[str, Any] = {
            "include_memory": include_memory,
            "max_age": max_age,
            "nonblocking": nonblocking,
            "force_refresh": bool(force_refresh),
        }
    else:
        call_kwargs = {}
        if var_kw or "include_memory" in params:
            call_kwargs["include_memory"] = include_memory
        if var_kw or "max_age" in params:
            call_kwargs["max_age"] = max_age
        if var_kw or "nonblocking" in params:
            call_kwargs["nonblocking"] = nonblocking
        if var_kw or "force_refresh" in params:
            call_kwargs["force_refresh"] = bool(force_refresh)
    try:
        return getter(db_path, **call_kwargs)
    except TypeError as exc:
        if not any(k in call_kwargs for k in ("max_age", "nonblocking", "force_refresh")):
            raise
        text = str(exc)
        if "unexpected keyword" not in text and "got an unexpected" not in text:
            raise
        retry_kwargs: dict[str, Any] = {}
        if "include_memory" in call_kwargs:
            retry_kwargs["include_memory"] = include_memory
        return getter(db_path, **retry_kwargs)


def _call_list_watched_items(
    conn, shop, *, include_candidates: bool = True,
):
    """Call ``mq.list_watched_items`` with the lite-mode flag when supported."""
    lister = mq.list_watched_items
    if _accepts_kwarg(lister, "include_candidates"):
        return lister(conn, shop, include_candidates=include_candidates)
    return lister(conn, shop)


def _save_browser_config_for_role(
    db_path: Path, payload: dict[str, Any], role: str,
) -> dict[str, Any]:
    role = _browser_role(role)
    return browser.save_browser_config(db_path, payload, role=role)


def _browser_profile_dir(db_path: Path, role: str) -> Path:
    role = _browser_role(role)
    return browser.get_profile_dir(db_path, role=role)


def _cft_runtime_module():
    """Resolve the CfT runtime module, honoring test doubles patched on server or browser."""
    server_runtime = globals().get("cft_runtime")
    browser_runtime = getattr(browser, "cft_runtime", None)
    if server_runtime is not None and server_runtime is not _INITIAL_CFT_RUNTIME:
        return server_runtime
    if browser_runtime is not None and browser_runtime is not _INITIAL_BROWSER_CFT_RUNTIME:
        return browser_runtime
    return server_runtime if server_runtime is not None else browser_runtime


def _cft_install_failure_message(payload: object) -> str:
    """Return a non-empty error message when an install response/state indicates immediate failure."""
    if not isinstance(payload, dict):
        return ""
    if payload.get("ok") is False:
        return str(payload.get("error") or payload.get("message") or "Chrome for Testing 安装启动失败")
    status_text = str(payload.get("status") or "").strip().lower()
    stage_text = str(payload.get("stage") or "").strip().lower()
    if status_text == "error" or stage_text == "error":
        return str(payload.get("error") or payload.get("message") or "Chrome for Testing 安装失败")
    error_text = str(payload.get("error") or "").strip()
    if error_text and payload.get("installing") is not True:
        return error_text
    return ""


def _buyer_browser_status(
    db_path: Path, *, nonblocking: bool = True, max_age: float = 3.0,
) -> dict[str, Any]:
    try:
        status = _call_browser_get_status(
            _browser_manager("buyer"),
            db_path,
            nonblocking=nonblocking,
            max_age=max_age,
        )
    except Exception:
        logging.getLogger(__name__).warning("读取托管买家浏览器状态失败", exc_info=True)
        return {}
    return dict(status) if isinstance(status, dict) else {}


def _browser_manager_is_running(mgr, db_path: Path) -> bool:
    """Read whether the managed browser process is running, tolerating test doubles."""
    checker = getattr(mgr, "is_running", None)
    if not callable(checker):
        return True
    try:
        return bool(checker(db_path))
    except Exception:
        logging.getLogger(__name__).warning("读取专用浏览器运行状态失败", exc_info=True)
        return True


def _buyer_profile_instance_candidates(db_path: Path) -> tuple[str, str]:
    """Return ``(detected_profile_instance, configured_bind_instance)`` for the buyer Profile."""
    detected = ""
    detector = getattr(browser, "detect_profile_instance_id", None)
    if callable(detector):
        try:
            detected = str(detector(_browser_profile_dir(db_path, "buyer")) or "").strip()
        except Exception:
            logging.getLogger(__name__).warning("读取买家 Profile 实例编号失败", exc_info=True)
            detected = ""
    configured = ""
    try:
        cfg = browser.get_browser_config(db_path, role="buyer")
    except Exception:
        cfg = {}
    if isinstance(cfg, dict):
        configured = str(cfg.get("bind_instance") or "").strip()
    return detected, configured


def _enable_stopped_buyer_browser(db_path: Path, mgr) -> dict[str, Any] | None:
    """Enable buyer wake mode from an already-closed browser window.

    Returns a hide-like success payload when the buyer Profile exposes a valid
    non-conflicting instance id, a conflict error payload when it conflicts with
    the shop role, or ``None`` when no local instance can be identified so the
    caller can keep the legacy sync_from_bridge / hide error paths.
    """
    detected, configured = _buyer_profile_instance_candidates(db_path)
    candidate = detected or configured
    if not candidate:
        return None
    try:
        status = mgr.get_status(db_path)
    except Exception:
        status = {}
    status = dict(status) if isinstance(status, dict) else {}
    if competitors._buyer_instance_conflict(db_path, candidate):
        return {
            "ok": False,
            "code": "buyer_identity_conflict",
            "error": "买家浏览器实例与店铺专用浏览器实例冲突，已拒绝开启按需唤醒；请为买家浏览器单独加载取数桥插件并重新登录",
            "status": status,
        }
    config_payload: dict[str, Any] = {"enabled": True}
    # Only rewrite a stale persisted binding; an empty binding already resolves to
    # the freshly detected Profile instance via get_effective_binding().
    if detected and configured and detected != configured:
        config_payload["bind_instance"] = detected
    _save_browser_config_for_role(db_path, config_payload, "buyer")
    if not str(status.get("effective_binding") or "").strip():
        status["effective_binding"] = candidate
    return {
        "ok": True,
        "already_stopped": True,
        "affected_windows": 0,
        "closed_tabs": 0,
        "instance_id": candidate,
        "message": "买家专用浏览器已关闭，已启用无感后台并按需唤醒",
        "status": status,
    }


def _verify_buyer_hide_binding(
    db_path: Path, mgr, res: dict[str, Any],
) -> dict[str, Any]:
    """Require a valid non-conflicting buyer binding before enabling wake mode."""
    if not isinstance(res, dict):
        return {"ok": False, "error": "买家专用浏览器隐藏失败"}
    if not res.get("ok"):
        return res
    status = res.get("status")
    if not isinstance(status, dict):
        try:
            status = mgr.get_status(db_path)
        except Exception:
            status = {}
    binding = str(status.get("effective_binding") or "").strip()
    detected_binding = str(status.get("detected_instance_id") or "").strip()
    conflict = bool(status.get("conflict"))
    if not conflict:
        for candidate in (binding, detected_binding):
            if candidate and competitors._buyer_instance_conflict(db_path, candidate):
                conflict = True
                break
    if conflict:
        return {
            **res,
            "ok": False,
            "code": "buyer_identity_conflict",
            "error": "买家浏览器实例与店铺专用浏览器实例冲突，已拒绝开启按需唤醒；请为买家浏览器单独加载取数桥插件并重新登录",
            "status": status,
        }
    if not binding:
        return {
            **res,
            "ok": False,
            "code": "identity_unverified",
            "error": "未识别到有效的买家浏览器实例编号，未开启按需唤醒；请先在买家专用浏览器中加载取数桥插件并重新登录买家账号",
            "status": status,
        }
    return {**res, "status": status}


def _buyer_hide_effective_binding(res: dict[str, Any]) -> str:
    """Pick the buyer browser instance id reported by a hide action response."""
    status = res.get("status")
    status = status if isinstance(status, dict) else {}
    for value in (
        res.get("instance_id"),
        status.get("effective_binding"),
        status.get("detected_instance_id"),
    ):
        if isinstance(value, str) and value.strip():
            return value.strip()
    return ""


_BUYER_CHANGED_ERROR = (
    "当前登录的个人账号与原绑定不符，请登录原账号，或在「管理个人账号」中点击「切换个人号」"
)


def _browser_config_snapshot(db_path: Path, role: str = "buyer") -> dict[str, Any]:
    """Capture the persisted browser enabled/bind_instance state."""
    try:
        raw = browser.get_browser_config(db_path, role=role)
    except Exception:
        raw = {}
    cfg = dict(raw) if isinstance(raw, dict) else {}
    return {
        "enabled": bool(cfg.get("enabled", False)),
        "bind_instance": str(cfg.get("bind_instance") or "").strip(),
    }


def _rollback_browser_config(
    db_path: Path, mgr, prev: dict[str, Any], role: str = "buyer",
) -> dict[str, Any]:
    """Restore browser bind_instance after a failed hide/sync step without re-enabling."""
    try:
        raw = browser.get_browser_config(db_path, role=role)
    except Exception:
        raw = {}
    cur = dict(raw) if isinstance(raw, dict) else {}
    prev = dict(prev) if isinstance(prev, dict) else {}
    prev_enabled = bool(prev.get("enabled", False))
    prev_bind = str(prev.get("bind_instance") or "").strip()
    cur_enabled = bool(cur.get("enabled", False))
    cur_bind = str(cur.get("bind_instance") or "").strip()
    rollback: dict[str, Any] = {}
    if not prev_enabled and cur_enabled:
        rollback["enabled"] = False
    if cur_bind != prev_bind:
        rollback["bind_instance"] = prev_bind
    if rollback:
        try:
            _save_browser_config_for_role(db_path, rollback, role)
        except Exception:
            logging.getLogger(__name__).warning(
                "回滚专用浏览器配置失败", exc_info=True
            )
            # 回滚写库失败时绝不能留下 enabled=True：买家角色或当前已启用都强制安全禁用。
            if str(role).strip() == "buyer" or cur_enabled:
                try:
                    _save_browser_config_for_role(
                        db_path, {"enabled": False}, role,
                    )
                except Exception:
                    logging.getLogger(__name__).warning(
                        "兜底回滚专用浏览器启用状态失败", exc_info=True
                    )
    try:
        return mgr.get_status(db_path)
    except Exception:
        return {}


def _rollback_buyer_browser_config(
    db_path: Path, mgr, prev: dict[str, Any],
) -> dict[str, Any]:
    """Restore buyer enabled/bind_instance after a failed post-hide binding sync."""
    return _rollback_browser_config(db_path, mgr, prev, "buyer")


def _finalize_hide_failure(
    db_path: Path, mgr, res: Any, prev_cfg: dict[str, Any], role: str = "buyer",
) -> dict[str, Any]:
    """Roll back written config and refresh status for a failed hide/sync response."""
    base = res if isinstance(res, dict) else {
        "ok": False,
        "error": "专用浏览器隐藏失败",
    }
    if base.get("ok"):
        return base
    return {**base, "status": _rollback_browser_config(db_path, mgr, prev_cfg, role)}


def _finalize_buyer_hide_sync(
    db_path: Path, mgr, res: Any, prev_cfg: dict[str, Any],
) -> Any:
    """Roll back config and refresh status when post-hide binding sync failed."""
    if not isinstance(res, dict) or res.get("binding_synced") is not False:
        return res
    return {**res, "status": _rollback_buyer_browser_config(db_path, mgr, prev_cfg)}


def _apply_buyer_hide_binding_sync(
    db_path: Path, mgr, res: Any, competitor_service,
    prev_cfg: dict[str, Any], *, allow_switch: bool,
) -> Any:
    """Sync the buyer binding after hide and roll back config on any failure."""
    try:
        synced = _sync_buyer_binding_after_hide(
            db_path, mgr, res, competitor_service, allow_switch=allow_switch,
        )
    except Exception as exc:
        base = res if isinstance(res, dict) else {}
        synced = _buyer_binding_sync_failure(
            base, str(getattr(exc, "code", "") or ""),
            str(exc) or "同步买家绑定失败",
        )
    return _finalize_buyer_hide_sync(db_path, mgr, synced, prev_cfg)


def _buyer_binding_sync_failure(
    res: dict[str, Any], code: str, error: str,
) -> dict[str, Any]:
    """Build a stable binding-sync failure payload (conflict keeps its fixed code)."""
    payload: dict[str, Any] = {
        **res,
        "binding_synced": False,
        "binding_error": error,
        "binding_error_code": code,
    }
    if code == "buyer_identity_conflict":
        payload["code"] = "buyer_identity_conflict"
    return payload


def _buyer_binding_fingerprint_state(db_path: Path) -> bool | None:
    """Whether the stored buyer binding has a verified fingerprint.

    ``None`` means the state could not be read, so callers stay on the strict
    re-verification path instead of treating it as a legacy fingerprint-less row.
    """
    try:
        with read_connection(db_path, row_factory=sqlite3.Row) as conn:
            conn.execute("BEGIN")
            _instance, fingerprint, _generation, _paused = competitors._read_config(conn)
    except Exception:
        logging.getLogger(__name__).warning("读取买家绑定指纹失败", exc_info=True)
        return None
    return bool(str(fingerprint or "").strip())


def _sync_buyer_binding_after_hide(
    db_path: Path, mgr, res: dict[str, Any], competitor_service,
    *, allow_switch: bool = False,
) -> dict[str, Any]:
    """Save the hidden buyer browser instance as the competitor buyer binding.

    The hide action already succeeded (wake mode enabled), so binding sync errors
    are reported on the response without turning the action into a failure.
    ``collection_lock`` is re-entrant on the same thread, so ``save_buyer`` can
    safely take its own lease while the caller holds one.

    When a binding already exists and ``allow_switch`` is false, the current
    account is re-verified against the stored fingerprint instead of silently
    replacing the binding with a different personal account.
    """
    effective_binding = _buyer_hide_effective_binding(res)
    if not effective_binding:
        return res
    try:
        existing = competitors.get_buyer(db_path, service=competitor_service)
    except Exception as exc:
        return _buyer_binding_sync_failure(
            res, str(getattr(exc, "code", "") or ""),
            str(exc) or "同步买家绑定失败",
        )
    binding = existing.get("binding") if isinstance(existing, dict) else {}
    existing_instance = ""
    old_label = ""
    if isinstance(binding, dict):
        existing_instance = str(binding.get("instance_id") or "").strip()
        old_label = str(binding.get("label") or "").strip()

    if existing_instance and not allow_switch:
        if effective_binding.strip().lower() != existing_instance.strip().lower():
            return _buyer_binding_sync_failure(
                res, "buyer_changed", _BUYER_CHANGED_ERROR,
            )
        fingerprint_state = _buyer_binding_fingerprint_state(db_path)
        if fingerprint_state is None:
            return _buyer_binding_sync_failure(
                res, "internal_error",
                "无法读取买家绑定指纹，已拒绝更新买家绑定，请稍后重试",
            )
        # 仅当数据库行明确存在同实例绑定且指纹为空时才允许首次补录；
        # 已有指纹（即使状态文案残留）或读库异常都必须走严格核验。
        needs_fingerprint_backfill = fingerprint_state is False
        if not needs_fingerprint_backfill:
            try:
                reverified = competitors.reverify_buyer(
                    db_path,
                    {"buyer_instance": effective_binding},
                    service=competitor_service,
                )
            except Exception as exc:
                code = str(getattr(exc, "code", "") or "buyer_changed")
                error = (
                    _BUYER_CHANGED_ERROR if code == "buyer_changed"
                    else (str(exc) or "核验买家身份失败")
                )
                return _buyer_binding_sync_failure(res, code, error)
            if not isinstance(reverified, dict) or not reverified.get("ok"):
                code = str(
                    reverified.get("code") if isinstance(reverified, dict) else ""
                ) or "buyer_changed"
                error = (
                    _BUYER_CHANGED_ERROR if code == "buyer_changed"
                    else str(
                        (reverified or {}).get("error")
                        if isinstance(reverified, dict) else ""
                    ) or "核验买家身份失败"
                )
                return _buyer_binding_sync_failure(res, code, error)
            try:
                status = mgr.get_status(db_path)
            except Exception:
                status = res.get("status")
            return {
                **res,
                "binding_synced": True,
                "buyer": reverified,
                "status": status,
            }

    try:
        save_payload: dict[str, Any] = {"buyer_instance": effective_binding}
        if old_label:
            save_payload["buyer_label"] = old_label
        saved_buyer = competitors.save_buyer(
            db_path, save_payload, service=competitor_service,
        )
    except Exception as exc:
        return _buyer_binding_sync_failure(
            res, str(getattr(exc, "code", "") or ""),
            str(exc) or "同步买家绑定失败",
        )
    try:
        status = mgr.get_status(db_path)
    except Exception:
        status = res.get("status")
    return {
        **res,
        "binding_synced": True,
        "buyer": saved_buyer,
        "status": status,
    }


def _reject_duplicate_json_keys(pairs):
    """Build a JSON object while refusing duplicate keys (strict new routes only)."""
    obj = {}
    for key, value in pairs:
        if key in obj:
            raise ValueError("请求包含重复字段")
        obj[key] = value
    return obj


def _same_origin_write(headers) -> bool:
    """Reject cross-origin browser writes on the review exclusion POST route.

    Browsers attach ``Origin`` to POST requests and ``Sec-Fetch-Site`` to modern
    requests.  A present but mismatched origin (or ``Origin: null``) is refused;
    clients without those headers (CLI/tests) remain compatible.  Other POST
    routes keep their existing behavior unchanged.
    """
    site = (headers.get("Sec-Fetch-Site") or "").strip().lower()
    if site and site not in ("same-origin", "none"):
        return False
    origin = headers.get("Origin")
    if origin is None:
        return True
    origin = origin.strip()
    if not origin or origin.lower() == "null":
        return False
    host_header = (headers.get("Host") or "").strip()
    if not host_header:
        return False
    try:
        origin_parts = urlsplit(origin)
        host_parts = urlsplit(f"//{host_header}")
        if origin_parts.scheme not in ("http", "https") or not origin_parts.hostname:
            return False
        if not host_parts.hostname or origin_parts.hostname.lower() != host_parts.hostname.lower():
            return False
        origin_port = origin_parts.port or (443 if origin_parts.scheme == "https" else 80)
        host_port = host_parts.port
        if host_port is None:
            host_port = 443 if origin_parts.scheme == "https" else 80
        return origin_port == host_port
    except ValueError:
        return False


def _int_param(qs: dict[str, list[str]], key: str, default: int) -> int:
    raw = _first(qs, key)
    if raw is None:
        return default
    try:
        return int(raw)
    except ValueError:
        return default


_SOURCE_ERROR_SENSITIVE = re.compile(
    r"""Traceback|\bFile\s+["']|https?://|\b[\w-]*(?:cookie|authorization|bearer|token|password|secret|"""
    r"""api[ _-]?key|access[ _-]?key|private[ _-]?key|session[ _-]?(?:id|key)|csrf|xsrf|_m_h5_tk)[\w-]*|"""
    r"""密钥|密码|令牌|凭证""", re.I,
)


def _account_sources():
    from . import account_sources
    return account_sources


def _safe_source_error(exc: BaseException, fallback: str = "店铺账号绑定请求失败") -> str:
    try:
        first_line = re.split(r"[\r\n\u2028\u2029]", str(exc or ""), maxsplit=1)[0].strip()
    except Exception:
        return fallback
    if not first_line or _SOURCE_ERROR_SENSITIVE.search(first_line):
        return fallback
    return first_line[:384]


def _validate_shop_binding(binding, shop: str | None) -> CollectionBinding | None:
    if binding is None:
        return None
    if not isinstance(binding, CollectionBinding) or binding.role != "shop" or binding.shop != shop:
        raise ValueError("店铺绑定与请求店铺不符")
    return binding


def _resolve_shop_and_binding(db_path: Path, shop: str | None) -> tuple[str, CollectionBinding | None]:
    explicit = shop.strip() if isinstance(shop, str) and shop.strip() else None
    try:
        sources = _account_sources()
        if explicit is not None:
            binding = _validate_shop_binding(sources.shop_binding(db_path, explicit), explicit)
            if binding is not None:
                return explicit, binding
            resolved = collector.submission_shop(db_path, explicit)
            binding = _validate_shop_binding(sources.shop_binding(db_path, resolved), resolved)
            return resolved, binding
        resolved = collector.submission_shop(db_path, None)
        binding = _validate_shop_binding(sources.shop_binding(db_path, resolved), resolved)
        return resolved, binding
    except ImportError:
        raise QueueError("source_unverified") from None


def _check_unbound_shop_state(db_path: Path, shop: str | None) -> None:
    if not shop:
        return
    try:
        current = _validate_shop_binding(_account_sources().shop_binding(db_path, shop), shop)
    except (ValueError, ImportError):
        raise QueueError("source_unverified") from None
    if current is not None:
        raise QueueError("source_unverified")


def _validate_auth_source_body(body: object) -> dict:
    if not isinstance(body, dict):
        raise ValueError("请求参数无效")
    action = body.get("action")
    if type(action) is not str:
        raise ValueError("请求参数无效")
    if action == "bind":
        if set(body) != {"action", "shop", "shop_uid", "instance_id", "expected_version"}:
            raise ValueError("请求参数无效")
        shop = body["shop"]
        shop_uid = body["shop_uid"]
        instance_id = body["instance_id"]
        expected_version = body["expected_version"]
        if not (type(shop) is str and 0 < len(shop) <= 160
                and shop.strip() == shop and shop.isprintable()):
            raise ValueError("请求参数无效")
        if not (type(shop_uid) is str and 0 < len(shop_uid) <= 160
                and shop_uid.strip() == shop_uid and shop_uid.isprintable()
                and not any(ch.isspace() for ch in shop_uid)):
            raise ValueError("请求参数无效")
        if not (type(instance_id) is str and 0 < len(instance_id) <= 128
                and instance_id.strip() == instance_id and instance_id.isprintable()
                and not any(ch.isspace() for ch in instance_id)):
            raise ValueError("请求参数无效")
        if type(expected_version) is not int or not 0 <= expected_version <= 2**53 - 1:
            raise ValueError("请求参数无效")
        return {
            "action": "bind",
            "shop": shop,
            "shop_uid": shop_uid,
            "instance_id": instance_id,
            "expected_version": expected_version,
        }
    if action == "disable":
        if set(body) != {"action", "shop", "expected_version"}:
            raise ValueError("请求参数无效")
        shop = body["shop"]
        expected_version = body["expected_version"]
        if not (type(shop) is str and 0 < len(shop) <= 160
                and shop.strip() == shop and shop.isprintable()):
            raise ValueError("请求参数无效")
        if type(expected_version) is not int or not 0 <= expected_version <= 2**53 - 1:
            raise ValueError("请求参数无效")
        return {
            "action": "disable",
            "shop": shop,
            "expected_version": expected_version,
        }
    raise ValueError("请求参数无效")


def _sync_task(db_path, spec):
    queue = get_queue(db_path)
    jid = spec.job_id

    def start(task):
        with _SYNC_LOCK:
            state = _ACTIVE_SYNCS.setdefault(queue.db_path, dict(_EMPTY_SYNC))
            state.update(running=True, job_id=jid, job_name=task.name, step_done=0, step_total=0,
                         current_step="正在准备采集任务...", logs=[])

    def stop(task, result, error):
        with _SYNC_LOCK:
            state = _ACTIVE_SYNCS.get(queue.db_path)
            if state is not None:
                if result is not None:
                    state.update(last_result=result, logs=result.get("logs", [])[-(40 if spec.kind == "daily" else 30):])
                elif error is not None:
                    state["last_result"] = {"job_id": jid, "status": "error", "summary": str(error)}
                state.update(running=False, job_id=None, current_step="")

    def execute(task):
        if task.spec.binding is None:
            _check_unbound_shop_state(db_path, task.spec.shop)
        args = dict(task.spec.args)
        hour_start = args.pop("hour_start", None)
        if hour_start:
            now_slot = datetime.now(CN).replace(minute=0, second=0, microsecond=0).isoformat(timespec="seconds")
            if now_slot != hour_start:
                return {"status": "skipped", "reason": "hour_expired"}
            if jid not in collector.recheck_hourly_jobs(db_path, hour_start):
                return {"status": "skipped", "reason": "not_due"}

        def progress(event):
            queue.report(task, event)
            with _SYNC_LOCK:
                state = _ACTIVE_SYNCS[queue.db_path]
                for key in ("job_name", "step_done", "step_total", "current_step", "logs"):
                    if key in event:
                        state[key] = event[key]

        hooks = dict(progress_cb=progress, cancel_check=task.check,
                     seal_commit=lambda: queue.seal(task),
                     on_run_id=lambda run_id: queue.report(task, run_id=run_id))
        if spec.kind == "daily":
            return collector.backfill_daily_settled(db_path, shop=task.spec.shop, **args, **hooks)
        return collector.run_sync_job(db_path, jid, shop=task.spec.shop, **args, **hooks)

    def validate(retry_spec):
        try:
            current = _validate_shop_binding(
                _account_sources().shop_binding(db_path, retry_spec.shop), retry_spec.shop
            )
        except (ValueError, ImportError):
            raise QueueError("source_unverified") from None
        if current != retry_spec.binding:
            raise QueueError("source_unverified")
        if current is None:
            try:
                collector.submission_shop(db_path, retry_spec.shop)
            except collector.CollectionError:
                raise QueueError("not_retryable") from None

    return Task(spec, execute, validate=validate, on_start=start, on_finish=stop)


def _submit_sync_tasks(db_path, tasks, queue_mode):
    queue = get_queue(db_path)
    try:
        first = queue.submit_batch(tasks, immediate=not queue_mode)
    except QueueError as exc:
        if queue_mode or exc.code not in {"queue_busy", "queue_paused", "collection_busy"}:
            raise
        return {"accepted": False, "running": exc.code != "queue_paused", "job_id": None,
                "code": exc.code, "message": str(exc)}
    if first is None:
        return {"accepted": False, "running": False, "job_id": None, "no_due": True}
    if queue_mode:
        return queue.accepted_response(first)
    return {"accepted": True, "running": True, "job_id": first.spec.job_id,
            "message": "已开始采集，实时进度同步中..."}


def _trigger_async_sync(
    db_path: Path, job_id: str, *, trigger: str = "ui", shop: str | None = None,
    queue_mode: bool = False,
) -> dict:
    return _trigger_async_sync_jobs(db_path, [job_id], trigger=trigger, shop=shop, queue_mode=queue_mode)


def _trigger_async_sync_jobs(
    db_path: Path, job_ids: list[str], *, trigger: str = "ui", shop: str | None = None,
    hour_start: str | None = None, queue_mode: bool = False,
) -> dict:
    clean_ids = [jid for jid in job_ids if jid]
    if hour_start is not None:
        # A session mutation may hold a lease without owning a run. Let that
        # short operation finish before the scheduler fixes an account.
        with read_connection(db_path) as conn:
            running = {jid for (jid,) in conn.execute("SELECT job_id FROM sync_runs WHERE status='running'")}
        if not running and collection_is_busy(db_path) and not get_queue(db_path).busy_snapshot()["running"]:
            return {"accepted": False, "running": True, "job_id": None, "code": "collection_busy"}
        due = set(collector.hourly_jobs_due(db_path, hour_start))
        clean_ids = [jid for jid in _list_enabled_hourly_job_ids(db_path) if jid in due or jid in running]
    if not clean_ids:
        return {"accepted": False, "running": False, "job_id": None,
                **({"no_due": True} if hour_start else {"message": "没有可执行的采集任务"})}
    shop, binding = _resolve_shop_and_binding(db_path, shop)
    source = "schedule" if trigger.startswith("schedule") else "ui"
    tasks = [_sync_task(db_path, TaskSpec("sync", source, jid, shop,
                                        {"trigger": trigger, "hour_start": hour_start},
                                        hour_start, binding=binding))
             for jid in clean_ids]
    return _submit_sync_tasks(db_path, tasks, queue_mode)


def _trigger_async_daily_backfill(
    db_path: Path, lookback_days: int = 30, dates: list[str] | None = None, *, trigger: str = "ui",
    shop: str | None = None, queue_mode: bool = False, slot: str | None = None,
) -> dict:
    shop, binding = _resolve_shop_and_binding(db_path, shop)
    spec = TaskSpec("daily", "schedule" if trigger.startswith("schedule") else "ui",
                    "daily_backfill", shop, {"trigger": trigger, "dates": dates,
                                             "lookback_days": lookback_days},
                    slot, binding=binding)
    return _submit_sync_tasks(db_path, [_sync_task(db_path, spec)], queue_mode)


_AUTO_REVIEW = object()


def _submit_review_ai(queue, service, *, body=_AUTO_REVIEW, shop=None, delivered_batch=None, parent_id=None,
                      legacy=False):
    if body is _AUTO_REVIEW:
        spec = TaskSpec("review_ai", "auto", shop=shop, args={"delivered_batch": delivered_batch},
                        parent_id=parent_id)
    else:
        shop, item_id, limit, _ = service.validate_reclassify(body)
        spec = TaskSpec("review_ai", "ui", shop=shop, args={"item_id": item_id, "limit": limit})

    def execute(task):
        args = dict(task.spec.args)
        hooks = dict(cancel_check=task.check, seal_commit=lambda: queue.seal(task),
                     progress_cb=lambda event: queue.report(task, event))
        if "limit" in args:
            return service.reclassify({"shop": task.spec.shop, **args}, **hooks)
        return service.process_pending(task.spec.shop, **args, **hooks, strict=True)

    def validate(retry_spec):
        args = dict(retry_spec.args)
        if "limit" in args:
            try:
                service.validate_reclassify({"shop": retry_spec.shop, **args})
            except reviews.ReclassifyRefused:
                raise QueueError("ai_not_configured") from None
            except ValueError:
                raise QueueError("not_retryable") from None

    try:
        task = queue.submit(spec, execute, immediate=legacy, parallel=legacy, validate=validate,
                            defer_full_scan=body is _AUTO_REVIEW and shop is None)
    except QueueError as exc:
        if legacy and exc.code == "reclassify_busy":
            raise reviews.ReclassifyRefused(exc.code, str(exc)) from None
        raise
    if legacy:
        if task.error is not None:
            raise task.error
        return task.result
    return queue.accepted_response(task) if task else None


def _submit_review_fetch(queue, service, shop, *, slot=None, legacy=False):
    shop = reviews._key(shop, "shop")
    expected = service.binding_token(shop)
    spec = TaskSpec("review_fetch", "schedule" if slot else "ui", reviews.JOB_ID, shop, slot=slot)

    def prepare(task):
        slot = task.spec.slot
        run_id = uuid.uuid4().hex
        state = service._accept(shop, run_id, slot, expected=expected)
        if state is not None:
            queue.report(task, run_id=run_id)
        return state

    def execute(task, state):
        if state is None:
            return {"status": "skipped", "reason": "not_due"}
        queue.report(task, {"current_step": "正在读取评价"})
        return service.run_accepted(shop, task.run_id, state, expected=expected, cancel_check=task.check,
                                    seal_commit=lambda: queue.seal(task))

    def after(task, result):
        if task.run_id is None:
            return

        def submit_pending(name, run_id):
            try:
                _submit_review_ai(queue, service, shop=name, delivered_batch=run_id, parent_id=task.id)
            except QueueError:
                logging.getLogger(__name__).warning("评价待识别任务暂未入队")

        service.after_collection(shop, task.run_id, result, submit_pending=submit_pending)

    def validate(_):
        try:
            unchanged = service.binding_token(shop) == expected
        except reviews.BindingRequired:
            unchanged = False
        if not unchanged:
            raise QueueError("binding_changed")

    try:
        task = queue.submit(spec, execute, immediate=legacy, prepare=prepare, after=after, validate=validate)
    except QueueError as exc:
        if legacy and exc.code in {"collection_busy", "queue_busy"}:
            raise CollectionBusy() from None
        raise
    if task is None:
        return None
    if legacy:
        return {"accepted": True, "shop": shop, "run_id": task.run_id}
    return queue.accepted_response(task)


def _review_sync_failure_text(reason: str, source: str | None, fallback_attempted: bool) -> tuple[str, str]:
    """暂停通知文案：按实际失败来源（千牛 / 淘宝官网）与是否真的回退过分情况，绝不张冠李戴。"""
    what = {"login": "登录状态已失效", "risk": "遇到风控或拦截"}[reason]
    if source == "taobao":
        if fallback_attempted:
            return f"千牛取数失败后已自动改用淘宝官网采集关注商品评价，但淘宝官网{what}。", \
                   "请确认千牛与淘宝登录状态后手动采集。"
        return f"淘宝官网采集关注商品评价时{what}。", "请确认淘宝登录状态后手动采集。"
    if source == "qianniu":
        return f"千牛全店评价采集{what}。", "请确认千牛登录状态与页面后手动采集。"
    return f"评价采集{what}。", "请确认登录状态与页面后手动采集。"


def _notify_review_sync_failure(db_path: Path, shop: str, run_id: str, reason: str) -> None:
    """Review outage entry hook. Route to the existing scene independently of hourly sync."""
    # reason 是 SyncFailure（字符串等价于固定码），带实际失败来源与是否尝试过回退；
    # 没有语境的旧调用按通用描述处理，不臆测是千牛还是官网失败。
    state = login_recovery.status(db_path)
    if state.get("paused"):
        paused_shop = (state.get("shop") or "").strip()
        if not paused_shop or paused_shop == shop:
            return
        try:
            binding = _validate_shop_binding(_account_sources().shop_binding(db_path, shop), shop)
        except (ValueError, ImportError):
            binding = None
        if binding is None:
            return
    detail, action = _review_sync_failure_text(
        reason, getattr(reason, "source", None), bool(getattr(reason, "fallback_attempted", False)),
    )
    notify.dispatch_notification(
        db_path, "评价采集已暂停", detail + action,
        level="timeSensitive", event="sync_failure", scene="sync_failure",
    )


def _notify_review_run_complete(db_path: Path, shop: str, run_id: str, coverage: str) -> None:
    """评价采集完成后的差评推送入口；没有订阅或本批没有新差评时静默返回。"""
    notify.notify_review_batch(db_path, shop=shop, batch_key=run_id)


def make_handler(
    db_path: Path,
    web_dir: Path = WEB_DIR,
    repo_root: Path = ROOT,
    on_restart: Callable[[], dict[str, Any] | None] | None = None,
    on_shutdown: Callable[[], None] | None = None,
    port: int = 4320,
    startup_dir: Path | None = None,
    desktop_dir: Path | None = None,
    password: str = "",
    boot_id: str | None = None,
    running_version: str | None = None,
    get_restart_status: Callable[[], dict[str, Any]] | None = None,
    review_service: reviews.ReviewService | None = None,
    competitor_service: competitors.CompetitorService | None = None,
):
    data_dir = db_path.parent
    instance_boot_id = boot_id or uuid.uuid4().hex[:12]
    initial_running_version = running_version or str(updater.load_local_version(repo_root).get("version") or "0.0.0")
    # Ensure Miao database & schema exist on fresh install
    db_path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    with write_connection(db_path) as conn:
        initialize_journal(conn, local_storage=local_storage_confirmed(db_path))
        ensure_miao_schema(conn)
    try:
        with collection_lock(db_path):
            pass  # Recover orphaned sync_runs without interfering with another collector.
    except CollectionBusy:
        pass
    queue = get_queue(db_path)
    review_service = review_service or reviews.ReviewService(
        db_path, on_sync_failure=_notify_review_sync_failure, on_run_complete=_notify_review_run_complete,
    )
    competitor_service = competitor_service or competitors.CompetitorService(db_path)

    class MiaoHandler(BaseHTTPRequestHandler):
        def log_message(self, fmt: str, *args) -> None:
            if getattr(self, "path", "").startswith(
                ("/api/reviews", "/api/competitors", "/api/auth/competitor-buyer", "/api/auth/sources", "/api/auth/avatar")
            ):
                return
            if len(args) > 1 and str(args[1]).startswith(("4", "5")):
                super().log_message(fmt, *args)

        def _log_slow_api(self, method: str, started: float) -> None:
            try:
                elapsed_ms = (time.monotonic() - started) * 1000.0
                path = urlparse(getattr(self, "path", "")).path
                if not path.startswith("/api/"):
                    return
                try:
                    threshold = float(os.environ.get("MIAO_SLOW_API_MS", "300"))
                except (TypeError, ValueError):
                    threshold = 300.0
                if elapsed_ms >= threshold:
                    print(
                        f"[SLOW API] {method} {path} {elapsed_ms:.1f}ms",
                        file=sys.stderr,
                        flush=True,
                    )
            except Exception:
                pass

        def _check_basic_auth(self) -> bool:
            if not password:
                return True
            header = self.headers.get("Authorization") or ""
            if header.startswith("Basic "):
                try:
                    decoded = base64.b64decode(header[6:].strip()).decode("utf-8", errors="ignore")
                    _, _, pwd = decoded.partition(":")
                    if hmac.compare_digest(pwd, password):
                        return True
                except Exception:
                    pass
            body = b"Unauthorized"
            self.send_response(HTTPStatus.UNAUTHORIZED)
            self.send_header("Cache-Control", "no-store")
            self.send_header("WWW-Authenticate", 'Basic realm="Miao Assistant"')
            self.send_header("Content-Type", "text/plain; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def _send_file(self, target: Path, content_type: str, download_name: str | None = None,
                       *, cache: str = "no-store") -> None:
            size = target.stat().st_size
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(size))
            self.send_header("Cache-Control", cache)
            self.send_header("X-Content-Type-Options", "nosniff")
            if download_name:
                suffix = Path(download_name).suffix
                fallback = "download" + (suffix if suffix.isascii() else "")
                encoded = quote(download_name, safe="")
                self.send_header(
                    "Content-Disposition",
                    f'attachment; filename="{fallback}"; filename*=UTF-8\'\'{encoded}',
                )
            self.end_headers()
            with target.open("rb") as fh:
                while True:
                    chunk = fh.read(65536)
                    if not chunk:
                        break
                    self.wfile.write(chunk)
            return False

        def _send_json(
            self, payload: object, status: int = HTTPStatus.OK, *, compact=False, close: bool = False,
        ) -> None:
            body = encode_summary(payload) if compact else json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(body)))
            if close:
                self.send_header("Connection", "close")
                self.close_connection = True
            if getattr(getattr(self, "_task_observation", None), "state", None) == "failed":
                self.send_header("X-Miao-Task-Error-Recorded", "1")
            self.end_headers()
            self.wfile.write(body)

        @contextmanager
        def _observe_fetch(self, kind, shop):
            with queue.observe(kind, shop) as observation:
                self._task_observation = observation
                with _track_inflight_fetch():
                    yield observation

        def _read_json(self, *, reject_duplicate_keys: bool = False) -> dict:
            lengths = self.headers.get_all("Content-Length", [])
            if self.headers.get("Transfer-Encoding") is not None or len(lengths) > 1:
                raise ValueError("无效的请求体长度")
            raw_length = (lengths[0] if lengths else "0").strip()
            if not raw_length.isascii() or not raw_length.isdecimal():
                raise ValueError("无效的请求体长度")
            length = int(raw_length)
            if length > JSON_BODY_LIMIT:
                raise _PayloadTooLargeError(length)
            if length > 0:
                raw_bytes = self.rfile.read(length)
                if len(raw_bytes) != length:
                    raise ValueError("请求体不完整")
                raw = raw_bytes.decode("utf-8")
            else:
                raw = "{}"
            if reject_duplicate_keys:
                return json.loads(raw, object_pairs_hook=_reject_duplicate_json_keys)
            return json.loads(raw)

        def _lookup_access_allowed(self) -> bool:
            return _local_lookup_allowed(
                self.client_address,
                self.headers.get("Host"),
                password,
                proxied=any(
                    self.headers.get(name)
                    for name in ("Forwarded", "X-Forwarded-For", "X-Real-IP")
                ),
            )

        def _read_preview_json(self):
            lengths = self.headers.get_all("Content-Length", [])
            if self.headers.get("Transfer-Encoding") is not None or len(lengths) != 1:
                raise ValueError("无效的查单预览请求")
            raw_length = lengths[0].strip()
            if not raw_length.isascii() or not raw_length.isdecimal():
                raise ValueError("无效的查单预览请求")
            length = int(raw_length)
            if length > PREVIEW_BODY_LIMIT:
                return None, length
            if length < 1:
                raise ValueError("查单预览请求必须为 JSON 对象")
            raw = self.rfile.read(length)
            if len(raw) != length:
                raise ValueError("查单预览请求不完整")
            try:
                return json.loads(raw.decode("utf-8")), None
            except (ValueError, UnicodeDecodeError, RecursionError):
                raise ValueError("查单预览请求必须为 JSON 对象") from None

        def _drain_preview_body(self, length: int) -> None:
            remaining = min(length, PREVIEW_BODY_LIMIT * 4)
            try:
                self.connection.settimeout(0.25)
                while remaining > 0:
                    chunk = self.rfile.read(min(remaining, 65536))
                    if not chunk:
                        break
                    remaining -= len(chunk)
            except Exception:
                pass

        def _drain_oversize_body(self, length: int) -> None:
            remaining = min(max(int(length), 0), JSON_BODY_LIMIT * 2)
            try:
                self.connection.settimeout(0.25)
                while remaining > 0:
                    chunk = self.rfile.read(min(remaining, 65536))
                    if not chunk:
                        break
                    remaining -= len(chunk)
            except Exception:
                pass

        def _task_control_body(self, parsed):
            if "?" in self.path or parsed.params:
                raise QueueError("invalid_request", 400)
            if (len(self.headers.get_all("Content-Type", [])) != 1
                    or self.headers.get_content_type() != "application/json"):
                raise QueueError("unsupported_media_type", 415)
            lengths = self.headers.get_all("Content-Length", [])
            if self.headers.get("Transfer-Encoding") is not None or len(lengths) != 1:
                raise QueueError("invalid_request", 400)
            try:
                raw_length = lengths[0].strip()
                if not raw_length.isascii() or not raw_length.isdecimal():
                    raise ValueError
                length = int(raw_length)
            except ValueError:
                raise QueueError("invalid_request", 400) from None
            if length > 4096:
                raise QueueError("too_large", 413)
            if length < 1:
                raise QueueError("invalid_request", 400)

            def unique(pairs):
                result = dict(pairs)
                if len(result) != len(pairs):
                    raise ValueError("duplicate JSON key")
                return result

            try:
                raw = self.rfile.read(length)
                if len(raw) != length:
                    raise ValueError
                return json.loads(raw.decode("utf-8"), object_pairs_hook=unique)
            except (ValueError, RecursionError):
                raise QueueError("invalid_request", 400) from None

        def _send_csv(self, filename: str, columns: list[dict], rows: list[dict]) -> None:
            buf = io.StringIO()
            buf.write("\ufeff")
            writer = csv.writer(buf)
            writer.writerow([f"{c['label']} ({c['key']})" if c["label"] != c["key"] else c["key"] for c in columns])
            for r in rows:
                writer.writerow(["" if r.get(c["key"]) is None else r.get(c["key"]) for c in columns])
            body = buf.getvalue().encode("utf-8")
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", "text/csv; charset=utf-8")
            self.send_header("Content-Disposition", f'attachment; filename="{filename}"')
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def _send_file(self, target: Path, content_type: str, download_name: str | None = None,
                       *, cache: str = "no-store") -> None:
            size = target.stat().st_size
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(size))
            self.send_header("Cache-Control", cache)
            self.send_header("X-Content-Type-Options", "nosniff")
            if download_name:
                suffix = Path(download_name).suffix
                fallback = "download" + (suffix if suffix.isascii() else "")
                encoded = quote(download_name, safe="")
                self.send_header(
                    "Content-Disposition",
                    f'attachment; filename="{fallback}"; filename*=UTF-8\'\'{encoded}',
                )
            self.end_headers()
            with target.open("rb") as fh:
                while True:
                    chunk = fh.read(65536)
                    if not chunk:
                        break
                    self.wfile.write(chunk)

        def _serve_static(self, rel_path: str) -> None:
            target = (web_dir / (rel_path or "index.html")).resolve()
            if not str(target).startswith(str(web_dir.resolve())):
                self.send_error(HTTPStatus.NOT_FOUND, "Not Found")
                return
            try:
                pre_st = os.stat(target)
            except OSError:
                self.send_error(HTTPStatus.NOT_FOUND, "Not Found")
                return
            if not stat.S_ISREG(pre_st.st_mode):
                self.send_error(HTTPStatus.NOT_FOUND, "Not Found")
                return
            try:
                fh = target.open("rb")
            except OSError:
                self.send_error(HTTPStatus.NOT_FOUND, "Not Found")
                return
            with fh:
                stat_result = os.fstat(fh.fileno())
                if not stat.S_ISREG(stat_result.st_mode):
                    self.send_error(HTTPStatus.NOT_FOUND, "Not Found")
                    return
                etag = f'"{stat_result.st_mtime_ns:x}-{stat_result.st_size:x}"'
                if _if_none_match_matches(
                    self.headers.get_all("If-None-Match", []) or [], etag
                ):
                    self.send_response(HTTPStatus.NOT_MODIFIED)
                    self.send_header("ETag", etag)
                    self.send_header("Cache-Control", "no-cache")
                    self.end_headers()
                    return
                ctype, _ = mimetypes.guess_type(str(target))
                ctype = ctype or "application/octet-stream"
                if ctype.startswith("text/") or ctype in ("application/javascript", "application/json", "image/svg+xml"):
                    ctype = f"{ctype}; charset=utf-8"
                body = fh.read()
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", ctype)
            self.send_header("Cache-Control", "no-cache")
            self.send_header("ETag", etag)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def _send_file(self, target: Path, content_type: str, download_name: str | None = None,
                       *, cache: str = "no-store") -> None:
            size = target.stat().st_size
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(size))
            self.send_header("Cache-Control", cache)
            self.send_header("X-Content-Type-Options", "nosniff")
            if download_name:
                suffix = Path(download_name).suffix
                fallback = "download" + (suffix if suffix.isascii() else "")
                encoded = quote(download_name, safe="")
                self.send_header(
                    "Content-Disposition",
                    f'attachment; filename="{fallback}"; filename*=UTF-8\'\'{encoded}',
                )
            self.end_headers()
            with target.open("rb") as fh:
                while True:
                    chunk = fh.read(65536)
                    if not chunk:
                        break
                    self.wfile.write(chunk)

        def do_GET(self) -> None:
            started = time.monotonic()
            try:
                self._handle_get()
            finally:
                self._log_slow_api("GET", started)

        def _handle_get(self) -> None:
            if not self._check_basic_auth():
                return
            parsed = urlparse(self.path)
            path = parsed.path
            qs = parse_qs(parsed.query)
            if path == "/api/supplements/bookmarklet" and not self._lookup_access_allowed():
                self._send_json(
                    {"error": "查单接口仅允许本机访问", "code": "lookup_local_only"},
                    HTTPStatus.FORBIDDEN,
                    close=True,
                )
                return
            if not path.startswith("/api/"):
                self._serve_static(path.lstrip("/") or "index.html")
                return
            try:
                if path == "/api/tasks/summary":
                    self._send_json(queue.summary(), compact=True)
                    return
                if path == "/api/tasks/detail":
                    self._send_json(queue.detail())
                    return
                if path == "/api/reviews/exclusions":
                    try:
                        args = parse_qs(parsed.query, keep_blank_values=True, errors="strict", max_num_fields=1)
                        self._send_json(review_exclusions.list_exclusions(db_path, args))
                    except ValueError as exc:
                        self._send_json({"error": str(exc)}, HTTPStatus.BAD_REQUEST)
                    return
                if path == "/api/reviews/product-context":
                    try:
                        # GET 仅允许 shop / item_id 各出现一次；重复、缺失、多余或乱码参数一律 400。
                        args = parse_qs(parsed.query, keep_blank_values=True, errors="strict", max_num_fields=2)
                        self._send_json(review_product_context.get_product_context(db_path, args))
                    except ValueError as exc:
                        self._send_json({"error": str(exc)}, HTTPStatus.BAD_REQUEST)
                    return
                if path == "/api/competitors":
                    try:
                        args = parse_qs(parsed.query, keep_blank_values=True, errors="strict",
                                        max_num_fields=1)
                        self._send_json(competitors.list_competitors(
                            db_path, args, service=competitor_service))
                    except competitors.CompetitorError as exc:
                        self._send_json(exc.payload(), exc.status)
                    except ValueError:
                        self._send_json(competitors.CompetitorError("invalid_request").payload(),
                                        HTTPStatus.BAD_REQUEST)
                    return
                if path == "/api/auth/sources":
                    try:
                        if "?" in self.path or parsed.query or parsed.params:
                            self._send_json({"error": "请求参数无效", "code": "invalid_request"},
                                            HTTPStatus.BAD_REQUEST)
                            return
                        self._send_json(_account_sources().list_sources(db_path))
                    except CollectionBusy as exc:
                        self._send_json({"error": str(exc), "code": "collection_busy"},
                                        HTTPStatus.CONFLICT)
                    except ValueError as exc:
                        self._send_json({"error": _safe_source_error(exc), "code": "invalid_request"},
                                        HTTPStatus.BAD_REQUEST)
                    except Exception:
                        self._send_json({"error": "店铺账号绑定服务暂不可用", "code": "source_error"},
                                        HTTPStatus.INTERNAL_SERVER_ERROR)
                    return
                if path == "/api/auth/competitor-buyer":
                    try:
                        if parsed.query:
                            raise competitors.CompetitorError("invalid_request")
                        payload = competitors.get_buyer(
                            db_path, service=competitor_service,
                            skip_disabled_browser=True,
                        )
                        self._send_json(payload)
                    except competitors.CompetitorError as exc:
                        self._send_json(exc.payload(), exc.status)
                    return
                if path == "/api/competitors/shop-icon":
                    key = (_first(qs, "key") or "").strip().lower()
                    hit = competitors.read_cached_shop_icon(db_path, key)
                    if hit is None:
                        self.send_error(HTTPStatus.NOT_FOUND, "Shop icon not found")
                        return
                    img_bytes, content_type = hit
                    self.send_response(HTTPStatus.OK)
                    self.send_header("Content-Type", content_type)
                    self.send_header("Content-Length", str(len(img_bytes)))
                    self.send_header("Cache-Control", "private, max-age=86400")
                    self.send_header("X-Content-Type-Options", "nosniff")
                    self.end_headers()
                    self.wfile.write(img_bytes)
                    return
                if path in ("/api/reviews", "/api/reviews/config"):
                    try:
                        # 评价列表 GET 的 7 个允许参数：shop / item_id / filter / handled / limit / cursor / hide_default。
                        review_args = parse_qs(parsed.query, keep_blank_values=True, errors="strict",
                                               max_num_fields=7 if path == "/api/reviews" else 6)
                        if path == "/api/reviews/config":
                            fields = reviews.query_fields(review_args, {"shop"})
                            self._send_json(reviews.get_config(db_path, fields["shop"]))
                        else:
                            self._send_json(reviews.list_reviews(db_path, review_args))
                    except ValueError as exc:
                        self._send_json({"error": str(exc)}, HTTPStatus.BAD_REQUEST)
                    return
                if path == "/api/review_assets":
                    try:
                        self._send_json(review_assets.list_assets(db_path, {
                            "product_id": _first(qs, "product_id"),
                            "style_id": _first(qs, "style_id"),
                            "display_form_id": _first(qs, "display_form_id"),
                            "link_id": _first(qs, "link_id"),
                            "used": _first(qs, "used"),
                            "copy": _first(qs, "copy"),
                            "q": _first(qs, "q"),
                        }))
                    except ValueError as exc:
                        self._send_json({"error": str(exc)}, HTTPStatus.BAD_REQUEST)
                    return
                if path.startswith("/api/review_assets/"):
                    parts = [part for part in path.split("/") if part]
                    if len(parts) == 4 and parts[2].isdigit() and parts[3] in ("original", "thumb"):
                        try:
                            file_path, mime, download_name = review_assets.asset_file(
                                db_path, int(parts[2]), parts[3]
                            )
                        except review_assets.AssetNotFound as exc:
                            self._send_json({"error": str(exc)}, HTTPStatus.NOT_FOUND)
                            return
                        want_download = parts[3] == "original" and (
                            (_first(qs, "download") or "").lower() in ("1", "true", "yes")
                        )
                        self._send_file(
                            file_path, mime,
                            download_name if want_download else None,
                            cache="private, max-age=3600" if parts[3] == "thumb" else "no-store",
                        )
                        return
                if path == "/api/update/status":
                    rst = get_restart_status() if get_restart_status is not None else {}
                    if (_first(qs, "check") or "").lower() in ("1", "true", "yes"):
                        payload = updater.check_update(repo_root)
                    else:
                        local = updater.load_local_version(repo_root)
                        payload = {
                            "configured": bool(local.get("repo") or local.get("version_url")),
                            "has_update": False,
                            "local_version": str(local.get("version") or "0.0.0"),
                            "local_released_at": str(local.get("released_at") or ""),
                            "repo": local.get("repo") or "",
                            "branch": local.get("branch") or "main",
                        }
                    payload.update({
                        "boot_id": instance_boot_id,
                        "running_version": initial_running_version,
                        "restarting": bool(rst.get("restarting", False)),
                        "restart_pending": bool(rst.get("restart_pending", False)),
                        "restart_reason": str(rst.get("restart_reason") or ""),
                    })
                    self._send_json(payload)
                    return
                if path == "/api/system/status":
                    fresh = (_first(qs, "fresh") or "").lower() in ("1", "true", "yes")
                    status_kwargs: dict[str, Any] = {
                        "root": repo_root,
                        "data_dir": data_dir,
                        "startup_dir": startup_dir,
                    }
                    if _accepts_kwarg(sysops.get_system_status, "use_cache"):
                        status_kwargs["use_cache"] = not fresh
                    self._send_json(sysops.get_system_status(**status_kwargs))
                    return
                if path == "/api/capabilities":
                    self._send_json({"capabilities": collector.list_capabilities()})
                    return
                if path == "/api/supplements/bookmarklet":
                    try:
                        value = supplements.bookmarklet()
                    except Exception as exc:
                        self._send_json(
                            {
                                "error": supplements.safe_lookup_error(
                                    exc, "千牛查单书签暂不可用，请稍后重试",
                                ),
                                "code": "lookup_unavailable",
                            },
                            HTTPStatus.SERVICE_UNAVAILABLE,
                        )
                        return
                    self._send_json({"bookmarklet": value})
                    return
                if path == "/api/auth/config":
                    from . import account_cache
                    fresh = (_first(qs, "fresh") or "").lower() in ("1", "true", "yes")
                    snapshot = auth.get_auth_snapshot(db_path)
                    instance = (snapshot.get("last_check") or {}).get("browser_binding")
                    self._send_json({
                        "config": auth.get_auth_config(db_path),
                        "current_platform": auth.current_platform(),
                        "in_docker": auth.in_docker(),
                        "profiles": auth.get_auth_profiles(db_path),
                        "platforms_meta": auth.PLATFORMS_META,
                        **snapshot,
                        "shop_cache_label": account_cache.configured_label("shop", instance),
                        "account_checks": auth.get_account_checks(db_path),
                        "login_recovery": login_recovery.status(db_path),
                        "platform_history": auth.platform_history(db_path),
                        "extension_path": str(ALIMAMA_ROOT / "extension" / "unpacked"),
                        "builtin_browser": auth.get_builtin_browser_info(db_path),
                        "managed_browser": _call_browser_get_status(
                            browser.get_manager(),
                            db_path,
                            include_memory=True,
                            nonblocking=True,
                            max_age=2.0,
                            force_refresh=fresh,
                        ),
                    })
                    return
                if path == "/api/auth/status":
                    self._send_json({"connections": auth.get_auth_connections(db_path),
                                     "buyer": competitor_service.buyer_status(),
                                     "buyer_browser": _buyer_browser_status(db_path),
                                     "login_recovery": login_recovery.status(db_path)})
                    return
                if path == "/api/auth/avatar":
                    uid = (_first(qs, "uid") or "").strip()
                    buyer = _first(qs, "buyer")
                    if buyer:
                        current = competitor_service.buyer_status()
                        hit = (auth._read_avatar(db_path, "buyer-" + buyer)
                               if buyer == current.get("profile_key") and current.get("avatar_url") else None)
                    else:
                        hit = auth.get_cached_avatar(db_path, uid)
                    if hit is None:
                        self.send_error(HTTPStatus.NOT_FOUND, "Avatar not found")
                        return
                    img_bytes, content_type = hit
                    self.send_response(HTTPStatus.OK)
                    self.send_header("Content-Type", content_type)
                    self.send_header("Content-Length", str(len(img_bytes)))
                    self.send_header("Cache-Control", "private, no-store" if buyer else "private, max-age=86400")
                    self.send_header("X-Content-Type-Options", "nosniff")
                    self.end_headers()
                    self.wfile.write(img_bytes)
                    return
                if path == "/api/browser/status":
                    inc_mem = (_first(qs, "memory") or "").lower() in ("1", "true", "yes")
                    fresh = (_first(qs, "fresh") or "").lower() in ("1", "true", "yes")
                    try:
                        role = _query_browser_role(parsed)
                    except ValueError as exc:
                        self._send_json({"error": str(exc), "code": "invalid_request",
                                         "message": str(exc)},
                                        HTTPStatus.BAD_REQUEST)
                        return
                    self._send_json(
                        _call_browser_get_status(
                            _browser_manager(role),
                            db_path,
                            include_memory=inc_mem,
                            nonblocking=True,
                            max_age=2.0,
                            force_refresh=fresh,
                        )
                    )
                    return
                if path == "/api/notify/config":
                    self._send_json({
                        "config": notify.get_notify_config(db_path),
                        "last_result": notify.get_last_notify_result(db_path),
                        "channels_meta": notify.CHANNELS_META,
                        "scenes_meta": notify.NOTIFY_SCENES,
                        "default_scenes": notify.DEFAULT_INSTANCE_SCENES,
                    })
                    return
                if path == "/api/notify/preview":
                    scene = _first(qs, "scene", "hourly_report") or "hourly_report"
                    shop = _first(qs, "shop") or None
                    self._send_json(notify.build_scene_preview(db_path, scene, shop))
                    return
                if path == "/api/ai/config":
                    self._send_json({
                        "config": ai.get_ai_config(db_path),
                        "default_prompts": ai.get_default_prompts(),
                        "last_test": ai.get_last_ai_test(db_path),
                        "deepseek_models": list(ai.DEEPSEEK_MODELS),
                        "providers_meta": ai.AI_PROVIDERS_META,
                        "scenes_meta": ai.AI_SCENES_META,
                        "default_runtime": ai.get_effective_runtime_info(db_path, scene_id=""),
                        "title_search_runtime": ai.get_effective_runtime_info(db_path),
                        "review_sentiment_runtime": ai.get_review_sentiment_runtime(db_path),
                        "password_protected": bool(password),
                    })
                    return
                if path == "/api/title/ai_report":
                    shop_arg = _first(qs, "shop") or ""
                    iid = _first(qs, "item_id") or ""
                    s_date = _first(qs, "start") or ""
                    e_date = _first(qs, "end") or ""
                    if not shop_arg and db_path.exists():
                        with sq_ro(db_path) as conn:
                            meta_info = mq.get_meta(conn, None)
                            shop_arg = str(meta_info.get("active_shop") or "")
                    cached = ai.get_cached_title_ai_report(db_path, shop_arg, iid, s_date, e_date)
                    self._send_json({
                        "has_report": cached is not None,
                        "report": cached,
                        **ai.get_effective_runtime_info(db_path, scene_id="title_search"),
                    })
                    return
                if path == "/api/title/ai_payload":
                    shop_arg = _first(qs, "shop") or None
                    iid = _first(qs, "item_id") or ""
                    s_date = _first(qs, "start") or None
                    e_date = _first(qs, "end") or None
                    cfg = ai.get_ai_config(db_path)
                    extra_brands = str((cfg.get("prompts") or {}).get("title_search_brand_excludes") or "")
                    full = ai.build_title_ai_payload(
                        db_path,
                        iid,
                        shop=shop_arg,
                        start_date=s_date,
                        end_date=e_date,
                        extra_brand_excludes=extra_brands,
                    )
                    pub = {k: v for k, v in full.items() if k != "_meta_internal"}
                    self._send_json({"ok": True, "payload": pub})
                    return
                if path == "/api/sync/status":
                    with sq_ro(db_path) as conn:
                        runs = mq.list_sync_runs(conn, limit=15)
                    snapshot = _sync_snapshot(db_path)
                    self._send_json({**snapshot, "runs": runs})
                    return

                with sq_ro(db_path) as conn:
                    shop = _first(qs, "shop")
                    start = _first(qs, "start")
                    end = _first(qs, "end")
                    if path == "/api/meta":
                        self._send_json(mq.get_meta(conn, shop))
                    elif path == "/api/hourly":
                        all_snap = (_first(qs, "all_snapshots") or "").lower() in ("1", "true", "yes")
                        self._send_json(mq.get_hourly_live(conn, shop, _first(qs, "date"), all_snapshots=all_snap))
                    elif path == "/api/watched_daily":
                        self._send_json(mq.get_watched_daily(conn, shop, start, end))
                    elif path == "/api/watched_campaigns":
                        self._send_json(mq.get_watched_campaigns(conn, shop, start, end, _first(qs, "date")))
                    elif path == "/api/sku":
                        self._send_json(
                            mq.get_watched_sku(
                                conn,
                                shop,
                                _first(qs, "item_id"),
                                mode=_first(qs, "mode", "live") or "live",
                                start_date=start,
                                end_date=end,
                            )
                        )
                    elif path == "/api/title":
                        raw_extra = _first(qs, "extra_roots") or ""
                        extra_roots = [x.strip() for x in raw_extra.replace("，", ",").replace(" ", ",").split(",") if x.strip()]
                        self._send_json(
                            mq.get_watched_title(
                                conn,
                                shop,
                                _first(qs, "item_id"),
                                start_date=start,
                                end_date=end,
                                extra_roots=extra_roots or None,
                            )
                        )
                    elif path == "/api/title.csv":
                        iid = _first(qs, "item_id")
                        tab = _first(qs, "tab", "root_analysis") or "root_analysis"
                        raw_extra = _first(qs, "extra_roots") or ""
                        extra_roots = [x.strip() for x in raw_extra.replace("，", ",").replace(" ", ",").split(",") if x.strip()]
                        tdata = mq.get_watched_title(conn, shop, iid, start_date=start, end_date=end, extra_roots=extra_roots or None)
                        if tab in ("root_analysis", "se_keyword") and not tdata["has_search_export"]:
                            self._send_json({"error": "请先拉取生意参谋官方搜索词导出"}, HTTPStatus.CONFLICT)
                            return
                        if tab == "root_analysis":
                            ra = tdata.get("root_analysis") or {}
                            cols = [
                                {"key": "root", "label": "关键词(词根)"},
                                {"key": "in_title_cn", "label": "是否标题词"},
                                {"key": "matched_count", "label": "命中搜索词数"},
                                {"key": "uv", "label": "求和项:访客"},
                                {"key": "pay_buyers", "label": "求和项:成交"},
                                {"key": "pay_rate_pct", "label": "转化"},
                                {"key": "collect_buyers", "label": "求和项:收藏"},
                                {"key": "cart_cnt", "label": "求和项:加购"},
                            ]
                            rows_csv = [
                                {
                                    "root": r.get("root"),
                                    "in_title_cn": "是" if r.get("in_title") else "自定义",
                                    "matched_count": r.get("matched_count"),
                                    "uv": int(round(r["uv"])) if r.get("uv") is not None else 0,
                                    "pay_buyers": int(round(r["pay_buyers"])) if r.get("pay_buyers") is not None else 0,
                                    "pay_rate_pct": f"{r['pay_rate'] * 100:.2f}%" if r.get("pay_rate") is not None else "",
                                    "collect_buyers": int(round(r["collect_buyers"])) if r.get("collect_buyers") is not None else 0,
                                    "cart_cnt": int(round(r["cart_cnt"])) if r.get("cart_cnt") is not None else 0,
                                }
                                for r in (ra.get("rows") or [])
                            ]
                            tot = ra.get("totals") or {}
                            if tot:
                                rows_csv.append({
                                    "root": "总计(全量搜索词)",
                                    "in_title_cn": "",
                                    "matched_count": tot.get("search_term_count", 0),
                                    "uv": int(round(tot.get("uv") or 0)),
                                    "pay_buyers": int(round(tot.get("pay_buyers") or 0)),
                                    "pay_rate_pct": f"{tot['pay_rate'] * 100:.2f}%" if tot.get("pay_rate") is not None else "",
                                    "collect_buyers": int(round(tot.get("collect_buyers") or 0)),
                                    "cart_cnt": int(round(tot.get("cart_cnt") or 0)),
                                })
                        elif tab in ("se_keyword", "core_keyword", "prop_keyword"):
                            cols = [
                                {"key": "keyword", "label": "关键词"},
                                {"key": "is_title_cn", "label": "是否在标题"},
                                {"key": "uv", "label": "访客数"},
                                {"key": "pay_buyers", "label": "支付买家数"},
                                {"key": "pay_rate_pct", "label": "支付转化率"},
                                {"key": "collect_buyers", "label": "商品收藏人数"},
                                {"key": "cart_cnt", "label": "加购人数"},
                            ]
                            rows_csv = [
                                {
                                    "keyword": r.get("keyword"),
                                    "is_title_cn": "是" if r.get("is_title") else "否",
                                    "uv": r.get("uv"),
                                    "pay_buyers": r.get("pay_buyers"),
                                    "pay_rate_pct": f"{r['pay_rate'] * 100:.2f}%" if r.get("pay_rate") is not None else "",
                                    "collect_buyers": r.get("collect_buyers"),
                                    "cart_cnt": r.get("cart_cnt"),
                                }
                                for r in (tdata.get(tab) or [])
                            ]
                        elif tab == "words":
                            cols = [
                                {"key": "word", "label": "标题分词"},
                                {"key": "uv", "label": "引流搜索访客"},
                                {"key": "pay_rate_pct", "label": "支付转化率"},
                            ]
                            rows_csv = [
                                {
                                    "word": r.get("word"),
                                    "uv": r.get("uv"),
                                    "pay_rate_pct": f"{r['pay_rate'] * 100:.2f}%" if r.get("pay_rate") is not None else "",
                                }
                                for r in (tdata.get("words") or [])
                            ]
                        else:
                            rec = tdata.get("recommend") or {}
                            cols = [
                                {"key": "group", "label": "分类"},
                                {"key": "word", "label": "推荐词"},
                                {"key": "score", "label": "推荐分"},
                                {"key": "hot_pct", "label": "热度分位"},
                                {"key": "compete_pct", "label": "竞争度分位"},
                            ]
                            rows_csv = []
                            for rk, rlabel in (("rec_cate_words", "类目词"), ("rec_prop_words", "属性词"), ("rec_tail_words", "长尾词"), ("rec_brand_words", "品牌词")):
                                for x in rec.get(rk) or []:
                                    rows_csv.append({
                                        "group": rlabel,
                                        "word": x.get("word"),
                                        "score": round(float(x.get("score") or 0), 2),
                                        "hot_pct": f"Top {float(x.get('hot_pctile') or 0) * 100:.3f}%",
                                        "compete_pct": f"Top {float(x.get('compete_pctile') or 0) * 100:.3f}%",
                                    })
                        fname = f"title_{tdata['item_id']}_{tab}_{tdata['start_date']}_{tdata['end_date']}.csv"
                        self._send_csv(fname, cols, rows_csv)
                    elif path == "/api/watched":
                        include_candidates = True
                        raw_include = _first(qs, "include_candidates")
                        if raw_include is not None and raw_include.strip().lower() in ("0", "false", "no"):
                            include_candidates = False
                        self._send_json(
                            _call_list_watched_items(conn, shop, include_candidates=include_candidates)
                        )
                    elif path == "/api/supplements":
                        self._send_json({"items": supplements.list_orders(conn, shop)})
                    elif path == "/api/jobs":
                        hourly_enabled, hourly_source = resolve_builtin_hourly_scheduler()
                        self._send_json({
                            "jobs": mq.list_sync_jobs(conn),
                            "capabilities": collector.list_capabilities(),
                            "scheduler": {
                                "hourly_builtin_enabled": hourly_enabled,
                                "hourly_scheduler_source": hourly_source,
                                "hourly_window": "01:00–23:00 每小时整点（0 点不抓）",
                                "daily_times": ["09:05", "12:05"],
                                "daily_lookback_days": 7,
                            },
                        })
                    elif path == "/api/overview":
                        self._send_json(mq.get_overview(conn, shop, start, end))
                    elif path == "/api/products":
                        self._send_json(mq.get_products(conn, shop, start, end))
                    elif path == "/api/product_detail":
                        iid = _first(qs, "item_id")
                        if not iid:
                            self._send_json({"error": "缺少 item_id"}, HTTPStatus.BAD_REQUEST)
                            return
                        self._send_json(mq.get_product_detail(conn, iid, shop, start, end))
                    elif path == "/api/campaigns":
                        self._send_json(mq.get_campaigns(conn, shop, start, end))
                    elif path == "/api/dataset":
                        ds = _first(qs, "dataset")
                        if not ds:
                            self._send_json({"error": "缺少 dataset"}, HTTPStatus.BAD_REQUEST)
                            return
                        self._send_json(mq.get_dataset_explorer(
                            conn, ds, shop=shop, start_date=start, end_date=end,
                            scope=_first(qs, "scope"), search=_first(qs, "q"),
                            limit=_int_param(qs, "limit", 200), offset=_int_param(qs, "offset", 0),
                        ))
                    elif path == "/api/dataset.csv":
                        ds = _first(qs, "dataset")
                        if not ds:
                            self.send_error(HTTPStatus.BAD_REQUEST, "Missing dataset")
                            return
                        data = mq.get_dataset_explorer(
                            conn, ds, shop=shop, start_date=start, end_date=end,
                            scope=_first(qs, "scope"), search=_first(qs, "q"), limit=2000, offset=0,
                        )
                        self._send_csv(ds.replace("/", "_") + ".csv", data["columns"], data["rows"])
                    elif path == "/api/ab_tests":
                        self._send_json(
                            ab_test.list_ab_tests(
                                conn,
                                shop=shop,
                                item_id=_first(qs, "item_id"),
                                status=_first(qs, "status"),
                            )
                        )
                    elif path == "/api/ab_tests/report":
                        tid = _first(qs, "test_id")
                        if not tid:
                            self._send_json({"error": "缺少 test_id"}, HTTPStatus.BAD_REQUEST)
                            return
                        self._send_json(ab_test.get_ab_test_report(conn, tid, shop=shop))
                    elif path == "/api/ab_tests/curve":
                        iid = _first(qs, "item_id")
                        if not iid:
                            self._send_json({"error": "缺少 item_id"}, HTTPStatus.BAD_REQUEST)
                            return
                        self._send_json(
                            ab_test.get_item_overview_curve(
                                conn,
                                iid,
                                shop=shop,
                                granularity=_first(qs, "granularity", "live") or "live",
                                report_date=_first(qs, "date"),
                                days=_int_param(qs, "days", 14),
                                test_id=_first(qs, "test_id"),
                            )
                        )
                    elif path == "/api/health":
                        self._send_json(mq.get_data_health(conn, shop))
                    else:
                        self._send_json({"error": f"未知接口：{path}"}, HTTPStatus.NOT_FOUND)
            except FileNotFoundError as exc:
                self._send_json({"error": str(exc)}, HTTPStatus.NOT_FOUND)
            except CollectionBusy as exc:
                self._send_json({"error": str(exc), "code": "collection_busy"}, HTTPStatus.CONFLICT)
            except Exception as exc:
                self._send_json({"error": str(exc)}, HTTPStatus.INTERNAL_SERVER_ERROR)

        def do_POST(self) -> None:
            started = time.monotonic()
            try:
                self._handle_post()
            finally:
                self._log_slow_api("POST", started)

        def _handle_post(self) -> None:
            if not self._check_basic_auth():
                return
            parsed = urlparse(self.path)
            path = parsed.path
            queue_mode = self.headers.get("X-Miao-Queue") == "1"
            self._task_observation = None
            try:
                if path in ("/api/supplements/lookup", "/api/supplements/preview") \
                        and not self._lookup_access_allowed():
                    self._send_json(
                        {"error": "查单接口仅允许本机访问", "code": "lookup_local_only"},
                        HTTPStatus.FORBIDDEN,
                        close=True,
                    )
                    return
                if path.startswith("/api/tasks/"):
                    action = path.removeprefix("/api/tasks/")
                    result = queue.control(action, self._task_control_body(parsed))
                    self._send_json(result, 202 if action in {"cancel", "skip", "retry"} else 200)
                    return
                if path in ("/api/competitors/item", "/api/competitors/config",
                            "/api/competitors/fetch", "/api/competitors/rank"):
                    if not _same_origin_write(self.headers):
                        self._send_json({"error": "跨源写请求被拒绝", "code": "forbidden",
                                         "message": "跨源写请求被拒绝"}, HTTPStatus.FORBIDDEN)
                        return
                    try:
                        try:
                            length = int(self.headers.get("Content-Length") or "0")
                        except ValueError:
                            raise competitors.CompetitorError("invalid_request") from None
                        if parsed.query or not 0 < length <= 131072:
                            raise competitors.CompetitorError("invalid_request")
                        try:
                            body = self._read_json(reject_duplicate_keys=True)
                        except (ValueError, RecursionError):
                            raise competitors.CompetitorError("invalid_request") from None
                        if not isinstance(body, dict):
                            raise competitors.CompetitorError("invalid_request")
                        if path == "/api/competitors/item":
                            self._send_json(competitors.save_item(
                                db_path, body, service=competitor_service))
                        elif path == "/api/competitors/config":
                            self._send_json(competitors.save_config(
                                db_path, body, service=competitor_service))
                        elif path == "/api/competitors/rank":
                            if set(body) != {"item_id"}:
                                raise competitors.CompetitorError("invalid_request")
                            item_id = competitors._clean_rank_item_id(body["item_id"])
                            try:
                                result = competitor_service.refresh_market_rank(item_id)
                            except competitors.CompetitorError as exc:
                                if exc.code == "rank_timeout":
                                    rank = getattr(exc, "market_rank", None)
                                    message = exc.message or "生意参谋榜单排名查询超时"
                                    self._send_json({
                                        "ok": False,
                                        "code": "rank_timeout",
                                        "error": message,
                                        "message": message,
                                        "item_id": item_id,
                                        "market_rank": rank,
                                    }, exc.status)
                                    return
                                raise
                            rank = (result.get("market_rank")
                                    if isinstance(result, Mapping) else None)
                            item_view = None
                            try:
                                listing = competitor_service.list_competitors()
                                items = (listing.get("items")
                                         if isinstance(listing, Mapping) else None)
                                if isinstance(items, list):
                                    item_view = next(
                                        (entry for entry in items
                                         if isinstance(entry, Mapping)
                                         and entry.get("item_id") == item_id),
                                        None,
                                    )
                            except competitors.CompetitorError:
                                item_view = None
                            self._send_json({
                                "ok": True,
                                "item_id": item_id,
                                "market_rank": rank,
                                "item": item_view,
                            })
                        else:
                            if (set(body) - {"item_id", "rendered"} or "item_id" not in body
                                    or not isinstance(body.get("rendered", False), bool)):
                                raise competitors.CompetitorError("invalid_request")
                            item_id = body["item_id"]
                            if not isinstance(item_id, str) or not item_id:
                                raise competitors.CompetitorError("invalid_item_id")
                            result = competitors.submit_fetch(
                                queue, competitor_service, item_id, trigger="manual",
                                rendered=body.get("rendered", False))
                            self._send_json(result, HTTPStatus.ACCEPTED)
                    except competitors.CompetitorError as exc:
                        self._send_json(exc.payload(), exc.status)
                    return
                if path == "/api/auth/sources":
                    if not _same_origin_write(self.headers):
                        self._send_json({"error": "跨源写请求被拒绝", "code": "forbidden"},
                                        HTTPStatus.FORBIDDEN)
                        return
                    if "?" in self.path or parsed.query or parsed.params:
                        self._send_json({"error": "请求参数无效", "code": "invalid_request"},
                                        HTTPStatus.BAD_REQUEST)
                        return
                    if (len(self.headers.get_all("Content-Type", [])) != 1
                            or self.headers.get_content_type() != "application/json"):
                        self._send_json({"error": "请求体须为 JSON", "code": "unsupported_media_type"},
                                        HTTPStatus.UNSUPPORTED_MEDIA_TYPE)
                        return
                    lengths = self.headers.get_all("Content-Length", [])
                    if self.headers.get("Transfer-Encoding") is not None or len(lengths) != 1:
                        self._send_json({"error": "请求参数无效", "code": "invalid_request"},
                                        HTTPStatus.BAD_REQUEST)
                        return
                    raw_length = lengths[0].strip()
                    if not raw_length.isascii() or not raw_length.isdecimal():
                        self._send_json({"error": "请求参数无效", "code": "invalid_request"},
                                        HTTPStatus.BAD_REQUEST)
                        return
                    length = int(raw_length)
                    if length > 16384:
                        self._send_json({"error": "请求体超过大小限制", "code": "too_large"},
                                        HTTPStatus.REQUEST_ENTITY_TOO_LARGE)
                        return
                    if length < 1:
                        self._send_json({"error": "请求参数无效", "code": "invalid_request"},
                                        HTTPStatus.BAD_REQUEST)
                        return
                    try:
                        raw = self.rfile.read(length)
                        if len(raw) != length:
                            raise ValueError("请求参数无效")
                        parsed_body = json.loads(
                            raw.decode("utf-8"), object_pairs_hook=_reject_duplicate_json_keys
                        )
                        validated = _validate_auth_source_body(parsed_body)
                        self._send_json(_account_sources().save_source(db_path, validated))
                    except CollectionBusy as exc:
                        self._send_json({"error": str(exc), "code": "collection_busy"},
                                        HTTPStatus.CONFLICT)
                    except (ValueError, RecursionError, UnicodeDecodeError) as exc:
                        self._send_json({"error": _safe_source_error(exc, "请求参数无效"),
                                         "code": "invalid_request"},
                                        HTTPStatus.BAD_REQUEST)
                    except Exception:
                        self._send_json({"error": "店铺账号绑定服务暂不可用", "code": "source_error"},
                                        HTTPStatus.INTERNAL_SERVER_ERROR)
                    return
                if path in ("/api/auth/competitor-buyer", "/api/auth/competitor-buyer/discover",
                            "/api/auth/competitor-buyer/check", "/api/auth/competitor-buyer/id"):
                    if not _same_origin_write(self.headers):
                        self._send_json({"error": "跨源写请求被拒绝", "code": "forbidden",
                                         "message": "跨源写请求被拒绝"}, HTTPStatus.FORBIDDEN)
                        return
                    try:
                        try:
                            length = int(self.headers.get("Content-Length") or "0")
                        except ValueError:
                            raise competitors.CompetitorError("invalid_request") from None
                        if parsed.query or length < 0 or length > 131072:
                            raise competitors.CompetitorError("invalid_request")
                        if length == 0:
                            if path.endswith("/discover"):
                                body = {}
                            else:
                                raise competitors.CompetitorError("invalid_request")
                        else:
                            try:
                                body = self._read_json(reject_duplicate_keys=True)
                            except (ValueError, RecursionError):
                                raise competitors.CompetitorError("invalid_request") from None
                        if not isinstance(body, dict):
                            raise competitors.CompetitorError("invalid_request")
                        if path.endswith("/id"):
                            self._send_json(competitor_service.reveal_buyer_id(body))
                        elif path.endswith("/check"):
                            self._send_json(competitor_service.check_buyer(body))
                        elif path.endswith("/discover"):
                            if body:
                                raise competitors.CompetitorError("invalid_request")
                            self._send_json(competitors.discover_buyers(
                                db_path, service=competitor_service))
                        else:
                            self._send_json(competitors.save_buyer(
                                db_path, body, service=competitor_service))
                    except competitors.CompetitorError as exc:
                        self._send_json(exc.payload(), exc.status)
                    return
                if path in ("/api/reviews/fetch", "/api/reviews/handle", "/api/reviews/handle_all", "/api/reviews/config",
                            "/api/reviews/bind", "/api/reviews/bind/probe", "/api/reviews/reclassify",
                            "/api/reviews/exclusions", "/api/reviews/product-context"):
                    if (path in ("/api/reviews/exclusions", "/api/reviews/product-context")
                            and not _same_origin_write(self.headers)):
                        self._send_json({"error": "跨源写请求被拒绝"}, HTTPStatus.FORBIDDEN)
                        return
                    if parsed.query or not 0 < int(self.headers.get("Content-Length") or "0") <= 131072:
                        raise ValueError("无效的评价请求")
                    body = self._read_json(
                        reject_duplicate_keys=path == "/api/reviews/product-context"
                    )
                    if path == "/api/reviews/fetch":
                        fields = reviews.body_fields(body, {"shop"})
                        self._send_json(_submit_review_fetch(queue, review_service, fields["shop"], legacy=not queue_mode),
                                        HTTPStatus.ACCEPTED)
                    elif path == "/api/reviews/bind/probe":
                        fields = reviews.body_fields(body, {"shop"})
                        self._send_json(reviews.probe_binding(fields["shop"], db_path=db_path))
                    elif path == "/api/reviews/bind":
                        fields = reviews.body_fields(body, {"shop"})
                        self._send_json(reviews.bind_shop_from_bridge(db_path, fields["shop"]))
                    elif path == "/api/reviews/handle":
                        fields = reviews.body_fields(body, {"shop", "feed_id", "rate_type", "handled"})
                        self._send_json(reviews.handle(db_path, **fields))
                    elif path == "/api/reviews/handle_all":
                        self._send_json(reviews.handle_all(db_path, body))
                    elif path == "/api/reviews/reclassify":
                        self._send_json(_submit_review_ai(queue, review_service, body=body, legacy=not queue_mode),
                                        HTTPStatus.ACCEPTED if queue_mode else HTTPStatus.OK)
                    elif path == "/api/reviews/exclusions":
                        self._send_json(review_exclusions.update_exclusions(db_path, body))
                    elif path == "/api/reviews/product-context":
                        self._send_json(review_product_context.update_product_context(db_path, body))
                    elif isinstance(body, dict) and "interval_minutes" in body:
                        fields = reviews.body_fields(body, {"shop", "interval_minutes"})
                        self._send_json(reviews.set_interval(db_path, **fields))
                    else:
                        fields = reviews.body_fields(body, {"shop", "enabled"})
                        self._send_json(reviews.set_config(db_path, **fields))
                    return
                if path == "/api/review_assets/import":
                    try:
                        length = int(self.headers.get("Content-Length") or "0")
                    except ValueError:
                        raise ValueError("无效的 Content-Length") from None
                    if length <= 0:
                        raise ValueError("缺少图片内容")
                    if length > review_assets.MAX_ASSET_BYTES:
                        self._send_json({"error": "图片过大"}, HTTPStatus.REQUEST_ENTITY_TOO_LARGE)
                        return
                    qs = parse_qs(parsed.query)
                    result = review_assets.import_asset_stream(
                        db_path, self.rfile, length, _first(qs, "filename") or "",
                        product_id=_first(qs, "product_id"),
                        style_id=_first(qs, "style_id"),
                        display_form_id=_first(qs, "display_form_id"),
                        note=_first(qs, "note") or "",
                    )
                    self._send_json(result, HTTPStatus.CREATED)
                    return
                if path.startswith("/api/review_assets/") and path.endswith("/thumbnail"):
                    parts = [part for part in path.split("/") if part]
                    if len(parts) != 4 or not parts[2].isdigit():
                        self._send_json({"error": "无效的素材缩略图接口"}, HTTPStatus.NOT_FOUND)
                        return
                    try:
                        length = int(self.headers.get("Content-Length") or "0")
                    except ValueError:
                        raise ValueError("无效的 Content-Length") from None
                    if length <= 0:
                        raise ValueError("缺少缩略图内容")
                    if length > review_assets.MAX_THUMB_BYTES:
                        self._send_json({"error": "缩略图过大"}, HTTPStatus.REQUEST_ENTITY_TOO_LARGE)
                        return
                    result = review_assets.store_thumbnail_stream(
                        db_path, int(parts[2]), self.rfile, length
                    )
                    self._send_json(result)
                    return
                if path == "/api/supplements/preview":
                    try:
                        body, oversize_length = self._read_preview_json()
                    except ValueError as exc:
                        self._send_json({"error": str(exc)}, HTTPStatus.BAD_REQUEST)
                        return
                    if oversize_length is not None:
                        self._send_json(
                            {"error": "查单预览请求体不能超过 1MB", "code": "payload_too_large"},
                            HTTPStatus.REQUEST_ENTITY_TOO_LARGE,
                            close=True,
                        )
                        self._drain_preview_body(oversize_length)
                        return
                    if not isinstance(body, dict):
                        self._send_json(
                            {"error": "查单预览请求必须为 JSON 对象"},
                            HTTPStatus.BAD_REQUEST,
                        )
                        return
                    self._send_json(supplements.preview_order(body, db_path=db_path))
                    return
                body = self._read_json()
                if path == "/api/review_assets":
                    action = str(body.get("action") or "").strip()
                    self._send_json(review_assets.handle_action(db_path, action, body))
                    return
                if path == "/api/review_assets/export":
                    raw_filters = body.get("filters")
                    filters = raw_filters if isinstance(raw_filters, dict) else {}
                    raw_template = body.get("template")
                    template = raw_template if isinstance(raw_template, str) else None
                    self._send_json(review_assets.export_assets(
                        db_path, filters, str(body.get("folder") or ""), template,
                    ))
                    return
                if path == "/api/supplements/lookup":
                    if not isinstance(body, dict):
                        self._send_json({"error": "查单请求必须为 JSON 对象"}, HTTPStatus.BAD_REQUEST)
                        return
                    if "order_ids" in body:
                        self._send_json(supplements.lookup_orders(db_path, body))
                    else:
                        self._send_json(supplements.lookup_order(db_path, body))
                    return
                if path == "/api/supplements":
                    if not isinstance(body, dict):
                        self._send_json({"error": "补单请求必须为 JSON 对象"}, HTTPStatus.BAD_REQUEST)
                        return
                    action = str(body.get("action") or "").strip()
                    if action == "add":
                        target_shop = supplements.add_order(db_path, body)["shop"]
                    elif action == "add_group":
                        target_shop = supplements.add_group(db_path, body)["shop"]
                    elif action == "append_group":
                        target_shop = supplements.append_group(db_path, body)["shop"]
                    elif action == "remove":
                        target_shop = supplements.remove_order(db_path, body)
                    elif action == "set_channel":
                        target_shop = supplements.set_channel(db_path, body)["shop"]
                    else:
                        self._send_json(
                            {"error": "action 仅支持 add / add_group / append_group / remove / set_channel"},
                            HTTPStatus.BAD_REQUEST,
                        )
                        return
                    with sq_ro(db_path) as conn:
                        self._send_json({"items": supplements.list_orders(conn, target_shop)})
                    return
                if path == "/api/watched":
                    action = str(body.get("action") or "").strip()
                    shop = str(body.get("shop") or "").strip() or None
                    iid = str(body.get("item_id") or "").strip()
                    if action == "add":
                        rec = collector.watch_add(db_path, shop, iid, str(body.get("alias") or ""))
                        with sq_ro(db_path) as conn:
                            out = mq.list_watched_items(conn, rec.get("shop") or shop)
                        out["added"] = rec
                        self._send_json(out)
                    elif action == "remove":
                        collector.watch_remove(db_path, shop, iid)
                        with sq_ro(db_path) as conn:
                            self._send_json(mq.list_watched_items(conn, shop))
                    elif action == "update_alias":
                        collector.watch_update_alias(db_path, shop, iid, str(body.get("alias") or ""))
                        with sq_ro(db_path) as conn:
                            self._send_json(mq.list_watched_items(conn, shop))
                    elif action == "reorder":
                        target_shop = shop
                        if target_shop is None:
                            with sq_ro(db_path) as conn:
                                target_shop = mq.list_watched_items(conn)["shop"]
                        collector.watch_reorder(db_path, body.get("item_ids"), target_shop)
                        with sq_ro(db_path) as conn:
                            self._send_json(mq.list_watched_items(conn, target_shop))
                    else:
                        self._send_json(
                            {"error": "action 仅支持 add / remove / update_alias / reorder"},
                            HTTPStatus.BAD_REQUEST,
                        )
                elif path == "/api/ab_tests":
                    action = str(body.get("action") or "save").strip()
                    if action == "delete":
                        ab_test.delete_ab_test(db_path, str(body.get("test_id") or ""))
                        with sq_ro(db_path) as conn:
                            self._send_json(ab_test.list_ab_tests(conn, shop=body.get("shop")))
                    elif action == "verdict":
                        updated = ab_test.update_ab_test_verdict(
                            db_path,
                            str(body.get("test_id") or ""),
                            status=body.get("status"),
                            verdict=body.get("verdict"),
                            conclusion=body.get("conclusion"),
                            end_at=body.get("end_at"),
                        )
                        with sq_ro(db_path) as conn:
                            report = ab_test.get_ab_test_report(conn, updated["test_id"], shop=updated.get("shop"))
                        self._send_json({"ok": True, "test": updated, "report": report})
                    else:
                        saved = ab_test.save_ab_test(db_path, body)
                        with sq_ro(db_path) as conn:
                            listing = ab_test.list_ab_tests(conn, shop=saved.get("shop"))
                        listing["saved"] = saved
                        self._send_json(listing)
                elif path == "/api/jobs":
                    action = str(body.get("action") or "save").strip()
                    if action == "delete":
                        collector.delete_sync_job(db_path, str(body.get("job_id") or ""))
                    else:
                        collector.save_sync_job(db_path, body)
                    with sq_ro(db_path) as conn:
                        self._send_json({"jobs": mq.list_sync_jobs(conn)})
                elif path == "/api/sync/trigger":
                    job_id = str(body.get("job_id") or "watched_hourly").strip()
                    shop_arg = str(body.get("shop") or "").strip() or None
                    self._send_json(_trigger_async_sync(db_path, job_id, shop=shop_arg, queue_mode=queue_mode))
                elif path == "/api/sync/backfill_daily":
                    lookback = int(body.get("lookback_days") or 30)
                    dates_arg = body.get("dates")
                    clean_dates = [str(d).strip() for d in dates_arg if str(d).strip()] if isinstance(dates_arg, list) else None
                    shop_arg = str(body.get("shop") or "").strip() or None
                    self._send_json(_trigger_async_daily_backfill(
                        db_path, lookback_days=max(1, min(lookback, 90)), dates=clean_dates, shop=shop_arg,
                        queue_mode=queue_mode,
                    ))
                elif path == "/api/sku/fetch":
                    iid = str(body.get("item_id") or "").strip()
                    mode = str(body.get("mode") or "live").strip()
                    s_date = str(body.get("start") or "").strip() or None
                    e_date = str(body.get("end") or "").strip() or None
                    shop_arg = str(body.get("shop") or "").strip() or None
                    with self._observe_fetch("sku", shop_arg):
                        fetch_res = collector.fetch_item_sku_sales(
                            db_path, iid, mode=mode, start_date=s_date, end_date=e_date, shop=shop_arg
                        )
                        with sq_ro(db_path) as conn:
                            data = mq.get_watched_sku(
                                conn, fetch_res.get("shop") or shop_arg, iid, mode=mode, start_date=s_date, end_date=e_date
                            )
                        data["fetch"] = fetch_res
                    self._send_json(data)
                elif path == "/api/title/fetch":
                    iid = str(body.get("item_id") or "").strip()
                    s_date = str(body.get("start") or "").strip() or None
                    e_date = str(body.get("end") or "").strip() or None
                    shop_arg = str(body.get("shop") or "").strip() or None
                    with self._observe_fetch("title", shop_arg):
                        fetch_res = collector.fetch_item_title_analysis(
                            db_path, iid, start_date=s_date, end_date=e_date, shop=shop_arg
                        )
                        with sq_ro(db_path) as conn:
                            data = mq.get_watched_title(
                                conn, fetch_res.get("shop") or shop_arg, iid, start_date=s_date, end_date=e_date
                            )
                        data["fetch"] = fetch_res
                    self._send_json(data)
                elif path == "/api/title/roots":
                    iid = str(body.get("item_id") or "").strip()
                    shop_arg = str(body.get("shop") or "").strip() or None
                    reset = bool(body.get("reset"))
                    raw_roots = body.get("roots")
                    if not reset and not isinstance(raw_roots, list):
                        self._send_json({"error": "roots 必须为字符串数组"}, HTTPStatus.BAD_REQUEST)
                        return
                    saved = collector.save_title_analysis_roots(
                        db_path, shop_arg, iid, None if reset else raw_roots
                    )
                    self._send_json({
                        "ok": True,
                        "item_id": iid,
                        "has_custom_roots": saved is not None,
                        "roots": saved,
                    })
                elif path == "/api/title/search_rank/fetch":
                    iid = str(body.get("item_id") or "").strip()
                    shop_arg = str(body.get("shop") or "").strip() or None
                    cate_id_arg = str(body.get("cate_id") or "").strip() or None
                    force = bool(body.get("force", False))
                    with self._observe_fetch("rank", shop_arg) as obs:
                        res = collector.fetch_market_search_rank_for_item(
                            db_path, shop_arg, iid, cate_id=cate_id_arg, force=force
                        )
                        status = HTTPStatus.OK if res.get("ok") else HTTPStatus.BAD_REQUEST
                        if res.get("ok") is False:
                            obs.fail(res.get("error") or res.get("message") or res.get("reason"))
                    self._send_json(res, status)
                elif path == "/api/title/ai_analyze":
                    iid = str(body.get("item_id") or "").strip()
                    shop_arg = str(body.get("shop") or "").strip() or None
                    s_date = str(body.get("start_date") or "").strip() or None
                    e_date = str(body.get("end_date") or "").strip() or None
                    prov = str(body.get("provider") or "").strip() or None
                    force = bool(body.get("force", True))
                    with self._observe_fetch("title_ai", shop_arg):
                        report = ai.analyze_title_search(
                            db_path,
                            iid,
                            shop=shop_arg,
                            start_date=s_date,
                            end_date=e_date,
                            provider=prov,
                            instance_id=str(body.get("instance_id") or "").strip() or None,
                            force=force,
                        )
                    self._send_json(report)
                elif path == "/api/alerts/thresholds":
                    saved = collector.save_alert_thresholds(db_path, body.get("thresholds") or body)
                    self._send_json({"thresholds": saved})
                elif path == "/api/auth/config":
                    saved = auth.save_auth_config(db_path, body)
                    self._send_json({
                        "config": auth.get_auth_config(db_path),
                        "saved": saved,
                        "platform": str(body.get("platform") or "").strip() or auth.current_platform(),
                        "profiles": auth.get_auth_profiles(db_path),
                        "current_platform": auth.current_platform(),
                        "builtin_browser": auth.get_builtin_browser_info(db_path),
                        "connections": auth.get_auth_connections(db_path),
                    })
                elif path in ("/api/auth/check", "/api/auth/shared-login"):
                    if not _same_origin_write(self.headers):
                        self._send_json({"error": "跨源写请求被拒绝"}, HTTPStatus.FORBIDDEN)
                        return
                    if path == "/api/auth/shared-login":
                        result = login_recovery.configure(db_path, body.get("shop"), body.get("enabled"))
                    else:
                        result = auth.check_auth_status(db_path, shop=body.get("shop", ""))
                    queue.pump()
                    self._send_json(result)
                elif path == "/api/auth/account":
                    self._send_json(auth.manage_account(db_path, str(body.get("action") or ""), str(body.get("name") or "")))
                elif path == "/api/browser/config":
                    try:
                        role = _body_browser_role(body)
                    except ValueError as exc:
                        self._send_json({"error": str(exc), "code": "invalid_request",
                                         "message": str(exc)},
                                        HTTPStatus.BAD_REQUEST)
                        return
                    with collection_lock(db_path):
                        saved = _save_browser_config_for_role(db_path, body, role)
                        mgr = _browser_manager(role)
                        if saved.get("enabled") and body.get("start_now") and not saved.get("idle_release"):
                            ext = browser.inspect_profile_extension(_browser_profile_dir(db_path, role))
                            if ext.get("installed") and ext.get("enabled") and not mgr.is_running(db_path):
                                mgr.start(db_path, visible=False)
                        self._send_json({"ok": True, "config": saved, "status": mgr.get_status(db_path)})
                elif path == "/api/browser/action":
                    if not _same_origin_write(self.headers):
                        self._send_json(
                            {"ok": False, "error": "跨源写请求被拒绝", "code": "forbidden",
                             "message": "跨源写请求被拒绝"},
                            HTTPStatus.FORBIDDEN,
                        )
                        return
                    if not isinstance(body, dict):
                        self._send_json(
                            {"ok": False, "error": "请求体必须为 JSON 对象", "code": "invalid_request",
                             "message": "请求体必须为 JSON 对象"},
                            HTTPStatus.BAD_REQUEST,
                        )
                        return
                    try:
                        role = _body_browser_role(body)
                    except ValueError as exc:
                        self._send_json({"error": str(exc), "code": "invalid_request",
                                         "message": str(exc)},
                                        HTTPStatus.BAD_REQUEST)
                        return
                    action = str(body.get("action") or "").strip().lower()
                    purpose = str(body.get("purpose") or "").strip().lower()
                    if purpose:
                        if purpose != "supplement":
                            self._send_json(
                                {"ok": False, "error": "不支持的登录用途", "code": "invalid_request",
                                 "message": "不支持的登录用途"},
                                HTTPStatus.BAD_REQUEST,
                            )
                            return
                        if role != "shop" or action != "login":
                            self._send_json(
                                {"ok": False,
                                 "error": "补单登录窗仅支持 role=shop、action=login",
                                 "code": "invalid_request",
                                 "message": "补单登录窗仅支持 role=shop、action=login"},
                                HTTPStatus.BAD_REQUEST,
                            )
                            return
                        if any(key in body for key in (
                            "url", "urls", "target_url", "open_url", "page_url",
                        )):
                            self._send_json(
                                {"ok": False,
                                 "error": "补单登录窗仅打开固定千牛已卖出订单页，不接受自定义 URL",
                                 "code": "invalid_request",
                                 "message": "补单登录窗仅打开固定千牛已卖出订单页，不接受自定义 URL"},
                                HTTPStatus.BAD_REQUEST,
                            )
                            return
                    if action == "install_cft":
                        # 仅触发浏览器安装包异步下载，不占用 collection_lock，也不碰取数桥与采集。
                        mgr = _browser_manager(role)
                        runtime = _cft_runtime_module()
                        if runtime is None:
                            self._send_json(
                                {"ok": False, "error": "Chrome for Testing 安装组件不可用",
                                 "status": mgr.get_status(db_path)},
                                HTTPStatus.BAD_REQUEST,
                            )
                            return
                        try:
                            install_res = runtime.start_install_async(db_path)
                        except Exception as exc:
                            cft_state: dict[str, Any] = {}
                            try:
                                raw_state = runtime.get_install_state()
                                if isinstance(raw_state, dict):
                                    cft_state = dict(raw_state)
                            except Exception:
                                cft_state = {}
                            error = str(exc) or "Chrome for Testing 安装启动失败"
                            if not cft_state.get("error"):
                                cft_state["error"] = error
                            self._send_json(
                                {"ok": False, "error": error, "cft": cft_state,
                                 "status": mgr.get_status(db_path)},
                                HTTPStatus.BAD_REQUEST,
                            )
                            return
                        cft_payload = install_res if isinstance(install_res, dict) else {}
                        failure = _cft_install_failure_message(cft_payload)
                        if not failure:
                            try:
                                raw_state = runtime.get_install_state()
                            except Exception:
                                raw_state = None
                            if isinstance(raw_state, dict):
                                failure = _cft_install_failure_message(raw_state)
                                if failure:
                                    cft_payload = {**cft_payload, **raw_state}
                                elif not cft_payload:
                                    cft_payload = dict(raw_state)
                        if failure:
                            self._send_json(
                                {"ok": False, "error": failure, "cft": cft_payload,
                                 "status": mgr.get_status(db_path)},
                                HTTPStatus.BAD_REQUEST,
                            )
                            return
                        self._send_json({
                            "ok": True,
                            "cft": cft_payload,
                            "status": mgr.get_status(db_path),
                        })
                        return
                    idle_release_value: bool | None = None
                    if action == "hide" and role == "shop" and "idle_release" in body:
                        raw_idle_release = body.get("idle_release")
                        if not isinstance(raw_idle_release, bool):
                            self._send_json(
                                {"ok": False, "error": "idle_release 必须为布尔值",
                                 "code": "invalid_request",
                                 "message": "idle_release 必须为布尔值"},
                                HTTPStatus.BAD_REQUEST,
                            )
                            return
                        idle_release_value = raw_idle_release
                    with collection_lock(db_path):
                        mgr = _browser_manager(role)
                        if action == "setup":
                            res = mgr.open_setup_or_login(db_path, force_setup=True)
                        elif action in ("show", "login"):
                            if purpose == "supplement":
                                res = mgr.open_setup_or_login(
                                    db_path, force_setup=False, purpose="supplement"
                                )
                            else:
                                res = mgr.open_setup_or_login(db_path, force_setup=False)
                        elif action == "start_hidden":
                            res = mgr.start(db_path, visible=False)
                        elif action == "sync_from_bridge":
                            allow_switch = False
                            if role == "buyer" and "allow_switch" in body:
                                raw_allow_switch = body.get("allow_switch")
                                if not isinstance(raw_allow_switch, bool):
                                    self._send_json(
                                        {"ok": False, "error": "allow_switch 必须为布尔值",
                                         "code": "invalid_request",
                                         "message": "allow_switch 必须为布尔值"},
                                        HTTPStatus.BAD_REQUEST,
                                    )
                                    return
                                allow_switch = raw_allow_switch
                            prev_role_cfg = _browser_config_snapshot(db_path, role)
                            res = mgr.sync_from_bridge(
                                db_path,
                                source_instance=str(body.get("source_instance") or "").strip(),
                                idle_release=idle_release_value if role == "shop" else True,
                            )
                            if (role == "buyer" and res.get("ok")
                                    and bool(body.get("sync_binding", True))):
                                res = _apply_buyer_hide_binding_sync(
                                    db_path, mgr, res, competitor_service,
                                    prev_cfg=prev_role_cfg, allow_switch=allow_switch,
                                )
                        elif action == "hide":
                            enable = bool(body.get("enable"))
                            sync_binding = bool(body.get("sync_binding"))
                            allow_switch = False
                            if role == "buyer" and "allow_switch" in body:
                                raw_allow_switch = body.get("allow_switch")
                                if not isinstance(raw_allow_switch, bool):
                                    self._send_json(
                                        {"ok": False, "error": "allow_switch 必须为布尔值",
                                         "code": "invalid_request",
                                         "message": "allow_switch 必须为布尔值"},
                                        HTTPStatus.BAD_REQUEST,
                                    )
                                    return
                                allow_switch = raw_allow_switch
                            prev_role_cfg = _browser_config_snapshot(db_path, role)
                            mgr_running = _browser_manager_is_running(mgr, db_path)
                            buyer_handled = False
                            res = {}
                            if (role == "buyer" and enable and sync_binding
                                    and not mgr_running):
                                stopped_res = _enable_stopped_buyer_browser(db_path, mgr)
                                if stopped_res is not None:
                                    buyer_handled = True
                                    res = stopped_res
                                    if res.get("ok"):
                                        res = _apply_buyer_hide_binding_sync(
                                            db_path, mgr, res, competitor_service,
                                            prev_role_cfg, allow_switch=allow_switch,
                                        )
                                    else:
                                        res = _finalize_hide_failure(
                                            db_path, mgr, res, prev_role_cfg, role,
                                        )
                            if (not buyer_handled
                                    and sys.platform.startswith("linux")
                                    and not browser._has_linux_display()
                                    and not mgr_running
                                    and not (role == "buyer"
                                             and browser.virtual_display.is_available())):
                                res = mgr.sync_from_bridge(
                                    db_path,
                                    source_instance=str(body.get("source_instance") or "").strip(),
                                    idle_release=idle_release_value if role == "shop" else True,
                                )
                                if not res.get("ok"):
                                    res = _finalize_hide_failure(
                                        db_path, mgr, res, prev_role_cfg, role,
                                    )
                                elif (role == "buyer" and enable
                                        and sync_binding):
                                    res = _apply_buyer_hide_binding_sync(
                                        db_path, mgr, res, competitor_service,
                                        prev_role_cfg, allow_switch=allow_switch,
                                    )
                            elif not buyer_handled:
                                previous_idle_release: bool | None = None
                                idle_release_saved = False
                                if role == "shop" and idle_release_value is not None:
                                    try:
                                        previous_cfg = browser.get_browser_config(
                                            db_path, role="shop")
                                    except Exception:
                                        previous_cfg = {}
                                    previous_idle_release = bool(
                                        previous_cfg.get("idle_release", False)
                                    ) if isinstance(previous_cfg, dict) else False
                                    # hide() 依据 idle_release 决定切回后台还是直接休眠，
                                    # 必须先落盘再调用，失败或异常时回滚，避免留下脏配置。
                                    _save_browser_config_for_role(
                                        db_path, {"idle_release": idle_release_value}, role)
                                    idle_release_saved = True
                                try:
                                    res = mgr.hide(db_path, auto_bind=True)
                                except Exception:
                                    if idle_release_saved:
                                        try:
                                            _save_browser_config_for_role(
                                                db_path,
                                                {"idle_release": bool(previous_idle_release)},
                                                role,
                                            )
                                        except Exception:
                                            logging.getLogger(__name__).warning(
                                                "隐藏异常后回滚 idle_release 配置失败", exc_info=True)
                                    _rollback_browser_config(
                                        db_path, mgr, prev_role_cfg, role,
                                    )
                                    raise
                                if not res.get("ok") and idle_release_saved:
                                    try:
                                        _save_browser_config_for_role(
                                            db_path,
                                            {"idle_release": bool(previous_idle_release)},
                                            role,
                                        )
                                    except Exception:
                                        logging.getLogger(__name__).warning(
                                            "隐藏失败后回滚 idle_release 配置失败", exc_info=True)
                                if not res.get("ok"):
                                    res = _finalize_hide_failure(
                                        db_path, mgr, res, prev_role_cfg, role,
                                    )
                                else:
                                    if role == "buyer" and enable:
                                        res = _verify_buyer_hide_binding(db_path, mgr, res)
                                        if not res.get("ok"):
                                            res = _finalize_hide_failure(
                                                db_path, mgr, res, prev_role_cfg, role,
                                            )
                                    if res.get("ok") and enable:
                                        config_payload: dict[str, Any] = {"enabled": True}
                                        if role == "shop" and idle_release_value is not None:
                                            config_payload["idle_release"] = idle_release_value
                                        _save_browser_config_for_role(
                                            db_path, config_payload, role)
                                        res["status"] = mgr.get_status(db_path)
                                    if (role == "buyer" and enable and res.get("ok")
                                            and sync_binding):
                                        res = _apply_buyer_hide_binding_sync(
                                            db_path, mgr, res, competitor_service,
                                            prev_role_cfg, allow_switch=allow_switch,
                                        )
                        elif action == "stop":
                            res = mgr.stop(db_path, reason="manual")
                        elif action == "refresh_binding":
                            inst = mgr._maybe_persist_instance_binding(
                                db_path, _browser_profile_dir(db_path, role))
                            res = {
                                "ok": True,
                                "instance_id": inst,
                                "message": f"已识别并绑定专用浏览器实例：{inst}" if inst else "暂未在专用浏览器中检测到取数桥实例编号（请先加载插件并保持启动几秒后重试）",
                                "status": mgr.get_status(db_path),
                            }
                        else:
                            raise ValueError(f"不支持的专用浏览器操作：{action}")
                        self._send_json(res, HTTPStatus.OK if res.get("ok") else HTTPStatus.BAD_REQUEST)
                elif path == "/api/notify/config":
                    saved = notify.save_notify_config(db_path, body)
                    self._send_json({"config": saved})
                elif path == "/api/notify/test":
                    mode = str(body.get("mode") or "ping").strip()
                    channel_id = str(body.get("channel_id") or "").strip() or None
                    scene = str(body.get("scene") or "").strip() or None
                    shop = str(body.get("shop") or "").strip() or None
                    self._send_json(notify.send_test_notification(
                        db_path, mode=mode, channel_id=channel_id, scene=scene, shop=shop,
                    ))
                elif path == "/api/ai/config":
                    try:
                        saved = ai.save_ai_config(db_path, body)
                    except ai.ModelInUse as exc:
                        self._send_json({"code": "model_in_use", "error": str(exc), "conflicts": exc.conflicts},
                                        HTTPStatus.CONFLICT)
                        return
                    review_runtime = ai.get_review_sentiment_runtime(db_path)
                    self._send_json({
                        "ok": True,
                        "config": saved,
                        "last_test": ai.get_last_ai_test(db_path),
                        "title_search_runtime": ai.get_effective_runtime_info(db_path),
                        "review_sentiment_runtime": review_runtime,
                    })
                    if review_runtime["ai_ready"]:
                        try:
                            _submit_review_ai(queue, review_service)
                        except QueueError:
                            logging.getLogger(__name__).warning("评价配置已保存，待识别扫描暂未入队")
                elif path == "/api/ai/test":
                    provider = str(body.get("provider") or "").strip() or None
                    overrides = body.get("overrides") if isinstance(body.get("overrides"), dict) else None
                    instance_id = str(body.get("instance_id") or "").strip() or None
                    scene_id = body.get("scene_id")
                    if scene_id is not None and (not isinstance(scene_id, str) or scene_id not in ai.AI_SCENES_META):
                        raise ValueError("未知的 AI 业务场景")
                    res = ai.test_ai_connection(
                        db_path, provider=provider, overrides=overrides, instance_id=instance_id,
                        scene_id=scene_id, model=body.get("model"),
                    )
                    self._send_json(res, HTTPStatus.OK if res.get("ok") else HTTPStatus.BAD_REQUEST)
                elif path == "/api/ai/models":
                    provider = str(body.get("provider") or "").strip() or None
                    overrides = body.get("overrides") if isinstance(body.get("overrides"), dict) else None
                    instance_id = str(body.get("instance_id") or "").strip() or None
                    self._send_json(ai.list_provider_models(db_path, provider=provider, overrides=overrides, instance_id=instance_id))
                elif path == "/api/update/apply":
                    should_restart = bool(body.get("restart", True))
                    result = updater.apply_update(repo_root)
                    status = HTTPStatus.OK if result.get("ok") else HTTPStatus.BAD_REQUEST
                    result["boot_id"] = instance_boot_id
                    result["restarting"] = False
                    result["restart_pending"] = False
                    result["restart_reason"] = ""
                    if result.get("ok") and should_restart and on_restart is not None:
                        plan = on_restart()
                        if isinstance(plan, dict):
                            result["restarting"] = bool(plan.get("restarting", False))
                            result["restart_pending"] = bool(plan.get("restart_pending", False))
                            result["restart_reason"] = str(plan.get("restart_reason") or "")
                        else:
                            result["restarting"] = True
                    self._send_json(result, status)
                elif path == "/api/system/autostart":
                    enabled = bool(body.get("enabled", True))
                    result = sysops.set_autostart(enabled, root=repo_root, port=port, startup_dir=startup_dir)
                    self._send_json(result, HTTPStatus.OK if result.get("ok") else HTTPStatus.BAD_REQUEST)
                elif path == "/api/system/desktop_shortcut":
                    enabled = bool(body.get("enabled", True))
                    result = sysops.set_desktop_shortcut(
                        enabled, root=repo_root, data_dir=data_dir, port=port, desktop_dir=desktop_dir
                    )
                    self._send_json(result, HTTPStatus.OK if result.get("ok") else HTTPStatus.BAD_REQUEST)
                elif path == "/api/system/keep_awake":
                    mode = str(body.get("mode") or "off").strip()
                    result = sysops.set_keep_awake_mode(mode, data_dir=data_dir)
                    invalidate_sleep = getattr(sysops, "invalidate_sleep_policy_cache", None)
                    if callable(invalidate_sleep):
                        try:
                            invalidate_sleep()
                        except Exception:
                            pass
                    self._send_json(result, HTTPStatus.OK if result.get("ok") else HTTPStatus.BAD_REQUEST)
                elif path == "/api/system/shutdown":
                    if not body.get("confirm"):
                        self._send_json({"ok": False, "error": "缺少确认参数 confirm=true"}, HTTPStatus.BAD_REQUEST)
                        return
                    try:
                        browser.get_manager().stop(db_path, reason="shutdown")
                    except Exception:
                        pass
                    killed_others = sysops.cleanup_other_miao_processes()
                    self._send_json({
                        "ok": True,
                        "killed_others": killed_others,
                        "shutting_down": on_shutdown is not None,
                        "message": "喵助理正在关闭全部进程...",
                    })
                    if on_shutdown is not None:
                        on_shutdown()
                else:
                    self._send_json({"error": f"未知接口：{path}"}, HTTPStatus.NOT_FOUND)
            except QueueError as exc:
                self._send_json(queue.error_payload(exc), exc.status)
            except review_assets.AssetNotFound as exc:
                self._send_json({"error": str(exc)}, HTTPStatus.NOT_FOUND)
            except competitors.CompetitorError as exc:
                self._send_json(exc.payload(), exc.status)
            except reviews.ReviewNotFound as exc:
                self._send_json({"error": str(exc)}, HTTPStatus.NOT_FOUND)
            except reviews.BindingRequired as exc:
                # taobao_available=False：没绑定千牛、也没有可走官网的关注商品（前端据此才弹绑定）。
                self._send_json({"error": str(exc), "code": exc.code, "shop": exc.shop,
                                 "taobao_available": False}, HTTPStatus.CONFLICT)
            except reviews.BindingRefused as exc:
                self._send_json(exc.payload, HTTPStatus.CONFLICT)
            except reviews.ReclassifyRefused as exc:
                self._send_json({"code": exc.code, "error": str(exc)}, HTTPStatus.CONFLICT)
            except CollectionBusy as exc:
                self._send_json({"error": str(exc), "code": "collection_busy"}, HTTPStatus.CONFLICT)
            except supplements.SupplementDuplicate as exc:
                self._send_json(
                    {
                        "error": str(exc) or "该商品订单已登记，请勿重复登记",
                        "code": "supplement_duplicate",
                    },
                    HTTPStatus.CONFLICT,
                )
            except supplements.LookupShopMismatch as exc:
                self._send_json(
                    {
                        "error": supplements.safe_lookup_error(exc, "订单与店铺不匹配"),
                        "code": "shop_order_mismatch",
                    },
                    HTTPStatus.CONFLICT,
                )
            except supplements.LookupUnavailable as exc:
                self._send_json(
                    {"error": str(exc), "code": "lookup_unavailable"},
                    HTTPStatus.SERVICE_UNAVAILABLE,
                )
            except RuntimeError as exc:
                if path in ("/api/supplements/lookup", "/api/supplements/preview"):
                    self._send_json(
                        {
                            "error": supplements.safe_lookup_error(exc, "千牛订单查询暂不可用，请稍后重试"),
                            "code": "lookup_unavailable",
                        },
                        HTTPStatus.SERVICE_UNAVAILABLE,
                    )
                else:
                    self._send_json({"error": str(exc)}, HTTPStatus.INTERNAL_SERVER_ERROR)
            except _PayloadTooLargeError as exc:
                self._send_json(
                    {"error": str(exc), "code": "payload_too_large"},
                    HTTPStatus.REQUEST_ENTITY_TOO_LARGE,
                    close=True,
                )
                self._drain_oversize_body(exc.length)
            except ValueError as exc:
                if path in ("/api/supplements/lookup", "/api/supplements/preview"):
                    if supplements.is_order_identity_error(exc):
                        self._send_json(
                            {
                                "error": supplements.safe_lookup_error(exc, "订单与店铺身份不一致"),
                                "code": "shop_order_mismatch",
                            },
                            HTTPStatus.CONFLICT,
                        )
                    else:
                        self._send_json(
                            {"error": supplements.safe_lookup_error(exc, "查单参数无效")},
                            HTTPStatus.BAD_REQUEST,
                        )
                else:
                    self._send_json({"error": str(exc)}, HTTPStatus.BAD_REQUEST)
            except Exception as exc:
                if path in ("/api/supplements/lookup", "/api/supplements/preview"):
                    self._send_json(
                        {"error": "千牛订单查询失败，请稍后重试", "code": "lookup_unavailable"},
                        HTTPStatus.SERVICE_UNAVAILABLE,
                    )
                else:
                    self._send_json({"error": str(exc)}, HTTPStatus.INTERNAL_SERVER_ERROR)

    return MiaoHandler


def sq_ro(db_path: Path):
    return read_connection(db_path, row_factory=sqlite3.Row)


def _start_daily_auto_scheduler(
    db_path: Path,
    stop_event: threading.Event,
    enable_hourly: bool = False,
    enable_daily: bool = True,
    attempted_daily_slots: set[str] | None = None,
    attempted_hourly_slots: set[str] | None = None,
) -> None:
    """Background daemon:
    - Runs daily settled backfill at 09:05 (and retries at 12:05 if missing) when enable_daily=True.
    - When enable_hourly=True (e.g. Docker/NAS/Windows deployment without launchd), also runs
      enabled hourly jobs at :00 each hour.
    """
    daily_slots = attempted_daily_slots if attempted_daily_slots is not None else set()
    hourly_slots = attempted_hourly_slots if attempted_hourly_slots is not None else set()

    def loop() -> None:
        while not stop_event.wait(20.0):
            try:
                now = datetime.now(CN)
                slot = now.strftime("%Y-%m-%d-%H")
                if enable_hourly and 1 <= now.hour <= 23 and 0 <= now.minute <= 4 and slot not in hourly_slots:
                    hour_start = now.replace(minute=0, second=0, microsecond=0).isoformat(timespec="seconds")
                    result = _trigger_async_sync_jobs(db_path, [], trigger="schedule", hour_start=hour_start, queue_mode=True)
                    if result.get("accepted") or result.get("no_due"):
                        hourly_slots.add(slot)
                    if result.get("accepted"):
                        print(f"[{now.strftime('%H:%M:%S')}] 内置整点调度触发：{slot}:00", flush=True)
                if enable_daily:
                    due_hour = 12 if (now.hour, now.minute) >= (12, 5) else 9
                    daily_slot = f"{now.date()}-{due_hour:02d}"
                    if (now.hour, now.minute) >= (9, 5) and daily_slot not in daily_slots:
                        result = _trigger_async_daily_backfill(
                            db_path, lookback_days=7, trigger=f"schedule_{due_hour:02d}",
                            queue_mode=True, slot=daily_slot,
                        )
                        if result.get("accepted"):
                            daily_slots.add(daily_slot)
            except Exception:
                logging.getLogger(__name__).exception("内置采集调度失败")

    threading.Thread(target=loop, name="miao-daily-scheduler", daemon=True).start()


def _query_running_miao(port: int) -> dict[str, Any] | None:
    try:
        with urlopen(f"http://127.0.0.1:{port}/api/update/status", timeout=1.5) as resp:
            if resp.status == 200:
                data = json.loads(resp.read().decode("utf-8", errors="ignore"))
                return data if isinstance(data, dict) else {}
    except Exception:
        return None
    return None


def _is_miao_running(port: int) -> bool:
    info = _query_running_miao(port)
    return info is not None and not bool(info.get("restarting"))


def _resolve_restart_python(executable: str, *, keep_console: bool = False, is_windows: bool | None = None) -> str:
    """On Windows, prefer pythonw.exe for silent background restart when not in --console mode."""
    win = (os.name == "nt") if is_windows is None else is_windows
    if not win or keep_console:
        return executable
    exe_path = Path(executable)
    if exe_path.name.lower() == "python.exe":
        pyw = exe_path.with_name("pythonw.exe")
        if pyw.is_file():
            return str(pyw)
    return executable


def _configure_stdio(log_file: Path, *, keep_console: bool = False) -> Any:
    """Ensure UTF-8 stdio and redirect to server.log when running under pythonw.exe or hidden console on Windows."""
    opened_log = None
    need_log_redirect = (sys.stdout is None or sys.stderr is None)
    if os.name == "nt" and not keep_console and not need_log_redirect:
        if tray.hide_own_console_window():
            need_log_redirect = True
    if need_log_redirect:
        try:
            log_file.parent.mkdir(parents=True, exist_ok=True)
            opened_log = open(log_file, "a", encoding="utf-8", errors="replace", buffering=1)
            sys.stdout = opened_log
            sys.stderr = opened_log
            return opened_log
        except OSError:
            try:
                opened_log = open(os.devnull, "w", encoding="utf-8")
                if sys.stdout is None:
                    sys.stdout = opened_log
                if sys.stderr is None:
                    sys.stderr = opened_log
                return opened_log
            except OSError:
                return None
    for stream in (sys.stdout, sys.stderr):
        if stream is not None and hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8", errors="replace")
            except Exception:
                pass
    return None


def _spawn_restarted_server(restart_cmd: list[str], cwd: Path) -> None:
    kwargs: dict[str, Any] = {"cwd": str(cwd), "close_fds": True}
    if os.name == "nt":
        kwargs["creationflags"] = (
            getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0x00000200)
            | getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
        )
    else:
        kwargs["start_new_session"] = True
    subprocess.Popen(restart_cmd, **kwargs)


def main(argv: list[str] | None = None) -> int:
    raw_argv = list(sys.argv[1:] if argv is None else argv)
    p = argparse.ArgumentParser(description="启动喵助理本地数据看板服务。")
    p.add_argument("--db", type=Path, default=DEFAULT_DB)
    p.add_argument("--host", default=os.environ.get("MIAO_HOST") or "127.0.0.1")
    p.add_argument("--port", type=int, default=int(os.environ.get("MIAO_PORT") or "4320"))
    p.add_argument("--open", action="store_true")
    p.add_argument("--console", action="store_true", help="Windows 下保留控制台黑框用于调试")
    p.add_argument("--no-tray", action="store_true", help="禁用 Windows 右下角系统托盘图标")
    args = p.parse_args(raw_argv)
    keep_console = bool(args.console) or (os.environ.get("MIAO_CONSOLE") or "").strip().lower() in ("1", "true", "yes")
    disable_tray = bool(args.no_tray) or (os.environ.get("MIAO_NO_TRAY") or "").strip().lower() in ("1", "true", "yes")
    log_file = args.db.parent / "logs" / "server.log"
    stdio_handle = _configure_stdio(log_file, keep_console=keep_console)
    password = (os.environ.get("MIAO_PASSWORD") or "").strip()
    enable_hourly, _hourly_source = resolve_builtin_hourly_scheduler()

    boot_id = uuid.uuid4().hex[:12]
    running_version = str(updater.load_local_version(ROOT).get("version") or "0.0.0")
    restart_lock = threading.Lock()
    restart_state: dict[str, Any] = {"requested": False, "pending": False, "reason": ""}
    attempted_daily_slots: set[str] = set()
    attempted_hourly_slots: set[str] = set()
    server_holder: list[ThreadingHTTPServer] = []

    def get_restart_status() -> dict[str, Any]:
        with restart_lock:
            return {
                "restarting": bool(restart_state["requested"]),
                "restart_pending": bool(restart_state["pending"] and not restart_state["requested"]),
                "restart_reason": str(restart_state["reason"] or ""),
            }

    def trigger_immediate_restart() -> None:
        with restart_lock:
            if restart_state["requested"]:
                return
            restart_state["requested"] = True
            restart_state["pending"] = False
            restart_state["reason"] = ""

        def _shutdown() -> None:
            time.sleep(0.5)
            if server_holder:
                server_holder[0].shutdown()

        try:
            threading.Thread(target=_shutdown, daemon=True).start()
        except BaseException:
            with restart_lock:
                restart_state["requested"] = False
            get_queue(args.db).abort_restart()
            raise

    def request_restart() -> dict[str, Any]:
        safe, reason = try_begin_restart(
            args.db,
            attempted_daily_slots=attempted_daily_slots,
            attempted_hourly_slots=attempted_hourly_slots,
        )
        if safe:
            trigger_immediate_restart()
            return {"restarting": True, "restart_pending": False, "restart_reason": ""}
        with restart_lock:
            if restart_state["requested"]:
                return {"restarting": True, "restart_pending": False, "restart_reason": ""}
            restart_state["pending"] = True
            restart_state["reason"] = reason
        print(f"[{datetime.now(CN).strftime('%H:%M:%S')}] 热更新延后自动重启：{reason}", flush=True)
        return {"restarting": False, "restart_pending": True, "restart_reason": reason}

    def request_shutdown() -> None:
        def _shutdown() -> None:
            time.sleep(0.4)
            if server_holder:
                server_holder[0].shutdown()

        threading.Thread(target=_shutdown, daemon=True).start()

    display_host = "127.0.0.1" if args.host in ("0.0.0.0", "") else args.host
    url = f"http://{display_host}:{args.port}/"
    review_service = reviews.ReviewService(
        args.db, on_sync_failure=_notify_review_sync_failure, on_run_complete=_notify_review_run_complete,
    )
    competitor_service = competitors.CompetitorService(args.db)
    handler_cls = make_handler(
        args.db,
        on_restart=request_restart,
        on_shutdown=request_shutdown,
        port=args.port,
        password=password,
        boot_id=boot_id,
        running_version=running_version,
        get_restart_status=get_restart_status,
        review_service=review_service,
        competitor_service=competitor_service,
    )
    server = None
    last_bind_err: OSError | None = None
    server_cls = MiaoHTTPServer
    if ThreadingHTTPServer is not _BASE_THREADING_HTTP_SERVER:
        # Tests may swap ThreadingHTTPServer for a fake; honor that override.
        server_cls = ThreadingHTTPServer
    for attempt in range(12):
        try:
            server = server_cls((args.host, args.port), handler_cls)
            break
        except OSError as exc:
            last_bind_err = exc
            if args.host == "127.0.0.1":
                existing = _query_running_miao(args.port)
                if existing is not None and not existing.get("restarting"):
                    print(f"🐱 喵助理已在后台运行：{url}")
                    if args.open:
                        webbrowser.open(url)
                    return 0
            if attempt < 11:
                time.sleep(0.5)
    if server is None:
        assert last_bind_err is not None
        raise last_bind_err

    def _safe_restart_watcher() -> None:
        tick = 0
        while not scheduler_stop.wait(5.0):
            try:
                tick += 1
                with restart_lock:
                    if restart_state["requested"]:
                        return
                    pending = bool(restart_state["pending"])
                # Also detect external hot updates (e.g. CLI updater / git pull) every ~30s
                # and check dedicated browser idle-memory release policy
                if tick % 6 == 0:
                    try:
                        safe_idle, _ = check_restart_safety(
                            args.db,
                            attempted_daily_slots=attempted_daily_slots,
                            attempted_hourly_slots=attempted_hourly_slots,
                        )
                        rel = browser.get_manager().maybe_idle_release(args.db, is_busy=not safe_idle)
                        if rel.get("released"):
                            print(
                                f"[{datetime.now(CN).strftime('%H:%M:%S')}] 专用后台浏览器闲置已超时，已优雅关闭释放内存（下次采集自动隐身唤醒）",
                                flush=True,
                            )
                        try:
                            browser.get_buyer_manager().maybe_idle_release(
                                args.db, is_busy=not safe_idle)
                        except Exception:
                            pass
                    except Exception:
                        pass
                if not pending and tick % 6 == 0:
                    disk_ver = str(updater.load_local_version(ROOT).get("version") or "0.0.0")
                    if updater.is_newer_version(disk_ver, running_version):
                        with restart_lock:
                            restart_state["pending"] = True
                            pending = True
                        print(
                            f"[{datetime.now(CN).strftime('%H:%M:%S')}] 检测到本地代码已热更新（v{running_version} -> v{disk_ver}），等待空闲窗口自动重启",
                            flush=True,
                        )
                if not pending:
                    continue
                safe, reason = try_begin_restart(
                    args.db,
                    attempted_daily_slots=attempted_daily_slots,
                    attempted_hourly_slots=attempted_hourly_slots,
                )
                if safe:
                    print(
                        f"[{datetime.now(CN).strftime('%H:%M:%S')}] 当前无运行中任务且短期无计划任务，开始自动重启应用新版本...",
                        flush=True,
                    )
                    trigger_immediate_restart()
                    return
                with restart_lock:
                    restart_state["reason"] = reason
            except Exception:
                pass

    with ExitStack() as cleanup:
        cleanup.callback(server.server_close)
        cleanup.callback(sysops._KEEP_AWAKE_MGR.stop)
        scheduler_stop = threading.Event()
        cleanup.callback(scheduler_stop.set)
        server_holder.append(server)
        if backup.resolve_backup_enabled():
            backup_scheduler = backup.start_backup_scheduler(
                args.db,
                stop_event=scheduler_stop,
                open_ro_conn=db.open_read_connection,
                is_busy=lambda: collection_is_busy(args.db),
            )
            cleanup.callback(backup_scheduler.stop, timeout=None)
        else:
            print("[backup] result=disabled env=MIAO_ENABLE_BACKUP", flush=True)
        sysops.restore_keep_awake_on_startup(args.db.parent)
        browser.on_server_startup(args.db)
        raw_daily_env = (os.environ.get("MIAO_ENABLE_DAILY_SCHEDULER") or "").strip().lower()
        enable_daily = raw_daily_env not in ("0", "false", "no", "off")
        _start_daily_auto_scheduler(
            args.db,
            scheduler_stop,
            enable_hourly=enable_hourly,
            enable_daily=enable_daily,
            attempted_daily_slots=attempted_daily_slots,
            attempted_hourly_slots=attempted_hourly_slots,
        )
        reviews.start_review_scheduler(
            review_service, scheduler_stop,
            submit=lambda shop, slot: _submit_review_fetch(get_queue(args.db), review_service, shop, slot=slot),
        )
        competitors.start_competitor_scheduler(
            competitor_service, scheduler_stop,
            submit=lambda item_id: competitors.submit_fetch(
                get_queue(args.db), competitor_service, item_id, trigger="schedule"),
        )

        threading.Thread(target=_safe_restart_watcher, name="miao-safe-restart", daemon=True).start()

        tray_icon: tray.WindowsTrayIcon | None = None
        if os.name == "nt" and not disable_tray:
            def _quit_from_tray() -> None:
                try:
                    browser.get_manager().stop(args.db, reason="shutdown")
                except Exception:
                    pass
                try:
                    sysops.cleanup_other_miao_processes()
                except Exception:
                    pass
                request_shutdown()

            tray_icon = tray.WindowsTrayIcon(
                url=url,
                tooltip=f"喵助理 v{running_version} 运行中 · 端口 {args.port}",
                root=ROOT,
                data_dir=args.db.parent,
                log_file=log_file,
                on_open_web=lambda: webbrowser.open(url),
                on_show_browser=lambda: browser.get_manager().open_setup_or_login(args.db),
                on_hide_browser=lambda: browser.get_manager().hide(args.db, auto_bind=True),
                get_browser_state=lambda: browser.get_manager().get_status(args.db),
                on_quit=_quit_from_tray,
            )
            cleanup.callback(tray_icon.stop)
            tray_icon.start()

        print(f"🐱 喵助理已启动：http://{args.host}:{args.port}/" + (" (已启用访问密码)" if password else ""), flush=True)
        sched_flags = []
        if enable_hourly:
            sched_flags.append("内置整点采集已开启")
        else:
            sched_flags.append("内置整点采集已关闭")
        if not enable_daily:
            sched_flags.append("内置日结补抓已关闭")
        print(f"数据源：{args.db} | {'，'.join(sched_flags)}", flush=True)
        if args.open:
            webbrowser.open(url)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            print("\n喵助理服务已停止。")

    if restart_state["requested"]:
        restart_py = _resolve_restart_python(sys.executable, keep_console=keep_console)
        restart_cmd = [restart_py, "-X", "utf8", "-m", "miao.server", *[a for a in raw_argv if a != "--open"]]
        print(f"更新完成，正在重启喵助理：{' '.join(restart_cmd)}", flush=True)
        _spawn_restarted_server(restart_cmd, ROOT)
    if stdio_handle is not None:
        try:
            stdio_handle.flush()
            stdio_handle.close()
        except Exception:
            pass
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
