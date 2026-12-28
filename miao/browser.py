"""喵助理专用后台浏览器托管（独立 Profile + 正常渲染进程 + Windows SW_HIDE 隐身/显示切换）。

核心设计：
- 与用户日常浏览器完全隔离（独立 `--user-data-dir=data/browser-profile`），热更新自动保留登录态与已装插件。
- 不依赖已被 Chrome 137+ / 新版 Edge 封禁的 `--load-extension` 命令行开关，也不使用易触发风控且切窗必掉
  `cookie2` 的 `--headless=new`。
- 始终以正常浏览器进程运行：日常通过 Win32 API `ShowWindow(hwnd, SW_HIDE)` 彻底隐藏窗口（不占桌面与任务栏、
  保留真实窗口句柄避免 `Error: No current window`），需要扫码或重新登录时直接 `SW_SHOW` 拉回前台，全程
  不重启进程、会话 Cookie 零丢失。
- 支持两种运行策略：
  1. 后台常驻（默认推荐）：约 100~200MB 内存、零冷启动延迟、登录态最稳；
  2. 省内存按需模式（可选）：采集闲置 N 分钟后发送 `WM_CLOSE` 优雅退出释放内存（配合 `restore_on_startup=1`
     尽量保留会话 Cookie），下次采集前自动隐身拉起。
"""
from __future__ import annotations

import contextlib
import copy
import ctypes
from ctypes import wintypes
from datetime import datetime
import json
import logging
import os
from pathlib import Path
import platform
import re
import shlex
import shutil
import signal
import socket
import sqlite3
import subprocess
import sys
import threading
import time
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlsplit
from urllib.request import Request, urlopen

from .collection_lock import session_operation
from .db import read_connection, write_connection
from .config import ALIMAMA_ROOT, CN, DATA_DIR, DEFAULT_DB, DEFAULT_EXTENSION_ID, SYCM_ROOT
from .qianniu_page_import import QIANNIU_SOLD_PAGE
from . import virtual_display
from .schema import ensure_miao_schema

try:
    from . import cft_runtime
except ImportError:
    cft_runtime = None

try:
    from . import autofill_recovery
except ImportError:
    autofill_recovery = None

_LOGGER = logging.getLogger(__name__)

BROWSER_ROLES = ("shop", "buyer")
SETTINGS_KEY = "managed_browser_config"
BUYER_SETTINGS_KEY = "managed_buyer_browser_config"
PROFILE_DIR_NAME = "browser-profile"
BUYER_PROFILE_DIR_NAME = "browser_profile_buyer"
STATE_FILENAME = ".miao_browser_state.json"
BUYER_HOME_URL = "https://www.taobao.com/"
EXTENSION_DIR_MISSING_ERROR = (
    "缺少取数桥插件目录 extension/unpacked，无法自动加载取数桥插件；请修复安装包或手动加载取数桥插件"
)

DEFAULT_MANAGED_BROWSER_CONFIG: dict[str, Any] = {
    "enabled": False,
    "browser": "auto",        # auto (优先 Edge，再 Chrome) | edge | chrome | cft | custom
    "binary_path": "",
    "idle_release": False,    # 省内存模式：闲置超过 idle_minutes 后优雅关闭，下次采集前自动拉起
    "idle_minutes": 10,
    "auto_start": True,       # 喵助理启动时（enabled=True 且非省内存模式）自动隐身启动
    "bind_instance": "",      # 专用浏览器取数桥插件 instanceId（自动检测或手动指定，用于 TB_BROWSER 绑定）
    "vault_account": "",      # 取数桥扩展 chrome.storage.local 会话 Cookie 快照名（如 miao_shop_managed）
    "auto_relogin": True,     # 二级掉登自动恢复：一级快照回灌失效时通过 CDP 自动填充已保存账号密码重新登录
}

# Win32 constants
SW_HIDE = 0
SW_SHOW = 5
SW_SHOWMINNOACTIVE = 7
SW_RESTORE = 9
GW_OWNER = 4
GWL_EXSTYLE = -20
WS_EX_TOOLWINDOW = 0x00000080
WS_EX_APPWINDOW = 0x00040000
WS_EX_LAYERED = 0x00080000
WS_EX_NOACTIVATE = 0x08000000
LWA_ALPHA = 0x00000002
SWP_NOSIZE = 0x0001
SWP_NOMOVE = 0x0002
SWP_NOZORDER = 0x0004
SWP_NOACTIVATE = 0x0010
SWP_FRAMECHANGED = 0x0020
WM_CLOSE = 0x0010
CLOAK_POS = -32000

_SAVED_WIN_RECTS: dict[int, tuple[int, int, int, int]] = {}

_INSTANCE_ID_RE = re.compile(rb'instanceId.{0,48}?"([0-9a-f]{8})"', re.DOTALL)
_KNOWN_EXT_IDS = (DEFAULT_EXTENSION_ID, "gifdenhgccikkfbodclkdbohicghfhco")
# 会话 Cookie 快照名严格白名单：禁止空白与 `-` 开头（防 CLI 参数注入）。
_VAULT_ACCOUNT_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$")
# 传给取数桥账号命令的实例编号同样只允许安全字符，禁止空白与 `-` 开头。
_BRIDGE_INSTANCE_RE = re.compile(r"^[0-9a-z][0-9a-z_.:-]{0,159}$")


def _platform_name() -> str:
    sys_name = platform.system().lower()
    if sys_name == "windows":
        return "windows"
    if sys_name == "darwin":
        return "macos"
    return "linux"


def _normalize_role(role: str) -> str:
    normalized = str(role or "shop").strip().lower()
    if normalized not in BROWSER_ROLES:
        raise ValueError("浏览器角色仅支持 shop / buyer")
    return normalized


def _normalize_vault_account(value: object) -> str:
    """Return a safe vault snapshot slot name, or ``""`` when empty/invalid."""
    text = str(value or "").strip()
    if not text:
        return ""
    if not _VAULT_ACCOUNT_RE.fullmatch(text):
        return ""
    return text


def _validate_vault_account(value: object) -> str:
    """Validate a vault snapshot slot name for config writes; raise ValueError when invalid."""
    text = str(value or "").strip()
    if not text:
        return ""
    if not _VAULT_ACCOUNT_RE.fullmatch(text):
        raise ValueError(
            "会话 Cookie 快照名仅允许字母、数字、下划线、点和短横线，须以字母或数字开头且不超过 64 位"
        )
    return text


def _settings_key_for(role: str) -> str:
    return BUYER_SETTINGS_KEY if _normalize_role(role) == "buyer" else SETTINGS_KEY


def _default_browser_config(role: str) -> dict[str, Any]:
    role = _normalize_role(role)
    if role == "shop":
        return dict(DEFAULT_MANAGED_BROWSER_CONFIG)
    # 竞品买家专用：默认优先 Chrome（macOS/Linux），默认省内存按需唤醒，与店铺设置完全隔离
    return {
        **DEFAULT_MANAGED_BROWSER_CONFIG,
        "browser": "auto" if _platform_name() == "windows" else "chrome",
        "idle_release": True,
        "idle_minutes": 10,
    }


DEFAULT_BUYER_BROWSER_CONFIG: dict[str, Any] = _default_browser_config("buyer")


def _profile_dir_for(db_path: Path, role: str) -> Path:
    data_dir = db_path.parent if db_path else DATA_DIR
    dir_name = BUYER_PROFILE_DIR_NAME if role == "buyer" else PROFILE_DIR_NAME
    return (data_dir / dir_name).resolve()


def _validate_profile_isolation(db_path: Path = DEFAULT_DB) -> None:
    if _profile_dir_for(db_path, "shop") == _profile_dir_for(db_path, "buyer"):
        raise ValueError("买家托管浏览器与店铺浏览器 Profile 目录冲突，已拒绝使用")


def get_profile_dir(db_path: Path = DEFAULT_DB, *, role: str = "shop") -> Path:
    role = _normalize_role(role)
    _validate_profile_isolation(db_path)
    return _profile_dir_for(db_path, role)


def _state_file(profile_dir: Path) -> Path:
    return profile_dir / STATE_FILENAME


def _valid_debug_port(value: object) -> int | None:
    """Return a fixed DevTools port in the valid local range, never guessing from bad data."""
    if isinstance(value, bool) or not isinstance(value, int):
        return None
    return value if 1024 <= value <= 65535 else None


def _persisted_state_pid(data: object) -> int | None:
    if not isinstance(data, dict):
        return None
    value = data.get("pid")
    if isinstance(value, bool) or not isinstance(value, int):
        return None
    return value if value > 0 else None


def get_browser_config(db_path: Path = DEFAULT_DB, *, role: str = "shop") -> dict[str, Any]:
    role = _normalize_role(role)
    cfg = _default_browser_config(role)
    settings_key = _settings_key_for(role)
    if db_path.is_file():
        try:
            with read_connection(db_path) as conn:
                row = conn.execute(
                    "SELECT value_json FROM miao_settings WHERE key = ?",
                    (settings_key,),
                ).fetchone()
                if row:
                    saved = json.loads(row[0])
                    if isinstance(saved, dict) and saved.get("platform", "windows") == _platform_name():
                        for k in cfg:
                            if k in saved and saved[k] is not None:
                                cfg[k] = saved[k]
        except (sqlite3.OperationalError, ValueError):
            pass
    cfg["enabled"] = bool(cfg.get("enabled", False))
    browser = str(cfg.get("browser") or "auto").strip().lower()
    cfg["browser"] = browser if browser in ("auto", "edge", "chrome", "cft", "custom") else "auto"
    cfg["binary_path"] = str(cfg.get("binary_path") or "").strip()
    cfg["idle_release"] = bool(cfg.get("idle_release", False))
    try:
        idle_min = int(cfg.get("idle_minutes", 10))
    except (TypeError, ValueError):
        idle_min = 10
    cfg["idle_minutes"] = max(3, min(120, idle_min))
    cfg["auto_start"] = bool(cfg.get("auto_start", True))
    cfg["bind_instance"] = str(cfg.get("bind_instance") or "").strip().lower()
    cfg["vault_account"] = _normalize_vault_account(cfg.get("vault_account"))
    raw_auto_relogin = cfg.get("auto_relogin", True)
    cfg["auto_relogin"] = raw_auto_relogin if isinstance(raw_auto_relogin, bool) else True
    return cfg


def _normalize_instance_token(value: object) -> str:
    if not isinstance(value, str):
        return ""
    text = value.strip()
    if not text or len(text) > 160 or not text.isprintable() or any(ch.isspace() for ch in text):
        return ""
    if text.startswith("-"):
        # 禁止以短横线开头，避免被下游当作 CLI 参数解析。
        return ""
    return text.lower()


def _walk_merchant_instance_values(value: object, add) -> None:
    """Recursively collect seller browser instance ids from auth/legacy settings JSON."""
    if isinstance(value, dict):
        for key, child in value.items():
            name = str(key).lower()
            if name in {"browser_binding", "instance_id", "bind_instance"}:
                add(child)
            if isinstance(child, (dict, list)):
                _walk_merchant_instance_values(child, add)
    elif isinstance(value, list):
        for child in value:
            _walk_merchant_instance_values(child, add)


class _MerchantIdentityStoreError(RuntimeError):
    """Raised when local merchant identity bindings cannot be read safely."""


def _assert_merchant_identity_db_readable(db_path: Path = DEFAULT_DB) -> None:
    """Fail closed unless every local table used for merchant isolation is readable."""
    path = Path(db_path) if db_path else Path()
    if not path.is_file():
        # 尚未初始化数据库时不存在任何本地商家身份记录。
        return
    try:
        with read_connection(path) as conn:
            conn.execute("BEGIN")
            tables = {
                str(row[0])
                for row in conn.execute(
                    "SELECT name FROM sqlite_master WHERE type='table'"
                ).fetchall()
                if row
            }
            if "miao_settings" in tables:
                conn.execute("SELECT * FROM miao_settings").fetchall()
            if "review_shop_bindings" in tables:
                conn.execute("SELECT * FROM review_shop_bindings").fetchall()
            if "account_sources" in tables:
                conn.execute("SELECT * FROM account_sources").fetchall()
    except Exception as exc:
        raise _MerchantIdentityStoreError("无法读取商家账号身份库") from exc


def collect_merchant_instances(
    db_path: Path = DEFAULT_DB, *, strict: bool = False,
) -> set[str]:
    """Collect every locally known merchant/shop bridge instance id (never buyer-only ones).

    When ``strict`` is true, local state read failures are re-raised instead of
    being treated as "no merchant bindings", so callers can fail closed.
    """
    instances: set[str] = set()

    def add(value: object) -> None:
        inst = _normalize_instance_token(value)
        if inst:
            instances.add(inst)

    # 1) Shop dedicated Profile's bridge instance id (read-only scan)
    try:
        add(detect_profile_instance_id(_profile_dir_for(db_path, "shop")))
    except Exception:
        if strict:
            raise
    # 2) Shop managed browser config's explicit bind_instance
    try:
        add(get_browser_config(db_path, role="shop").get("bind_instance"))
    except Exception:
        if strict:
            raise
    # 3) Local SQLite merchant bindings (tables may be absent on older databases)
    try:
        if db_path and db_path.is_file():
            with read_connection(db_path) as conn:
                try:
                    for row in conn.execute("SELECT instance_id FROM review_shop_bindings").fetchall():
                        add(row[0] if row else "")
                except sqlite3.Error:
                    if strict:
                        raise
                try:
                    cols = {str(r[1]) for r in conn.execute("PRAGMA table_info(account_sources)").fetchall()}
                except sqlite3.Error:
                    if strict:
                        raise
                    cols = set()
                if "instance_id" in cols:
                    query = "SELECT instance_id FROM account_sources"
                    if "enabled" in cols:
                        query += " WHERE enabled = 1"
                    try:
                        for row in conn.execute(query).fetchall():
                            add(row[0] if row else "")
                    except sqlite3.Error:
                        if strict:
                            raise
                try:
                    rows = conn.execute("SELECT key, value_json FROM miao_settings").fetchall()
                except sqlite3.Error:
                    if strict:
                        raise
                    rows = []
                current_source_key = f"account_sources:{_platform_name()}"
                for row in rows:
                    if not row:
                        continue
                    key = row[0]
                    raw = row[1] if len(row) > 1 else None
                    if not isinstance(key, str):
                        continue
                    if key == current_source_key:
                        try:
                            data = json.loads(raw) if isinstance(raw, str) else {}
                        except (TypeError, ValueError):
                            if strict:
                                raise
                            continue
                        shops = data.get("shops") if isinstance(data, dict) else None
                        if not isinstance(shops, dict):
                            continue
                        for rec in shops.values():
                            if isinstance(rec, dict) and rec.get("enabled") is True:
                                add(rec.get("instance_id"))
                        continue
                    base = key.split(":", 1)[0]
                    if base not in {
                        "auth_config",
                        "auth_last_check",
                        "auth_account_checks",
                        "managed_browser_config",
                    }:
                        continue
                    try:
                        data = json.loads(raw) if isinstance(raw, str) else {}
                    except (TypeError, ValueError):
                        if strict:
                            raise
                        continue
                    _walk_merchant_instance_values(data, add)
    except (OSError, sqlite3.Error, ValueError):
        if strict:
            raise
    return instances


def is_buyer_instance_conflict(db_path: Path = DEFAULT_DB, instance_id: str = "") -> bool:
    """Whether ``instance_id`` is already used by any local merchant/shop binding."""
    inst = _normalize_instance_token(instance_id)
    if not inst:
        return False
    return inst in collect_merchant_instances(db_path)


def _buyer_sync_source_identity_error(db_path: Path, src_inst: str) -> dict[str, str] | None:
    """Reject an external bridge source that is logged into a known merchant account.

    This read-only probe must run before exporting any cookie from the external
    bridge into the isolated buyer Profile.  Returns ``None`` when the source
    identity is verifiably not a merchant account, otherwise a fixed-code error
    payload fragment.
    """
    inst = _normalize_instance_token(src_inst)
    if not inst:
        return {
            "code": "identity_unverified",
            "error": "无法核验来源浏览器当前登录的账号，请确认已登录个人淘宝号后重试",
        }
    try:
        _assert_merchant_identity_db_readable(db_path)
        merchant_instances = collect_merchant_instances(db_path, strict=True)
        merchant_uids: set[str] = set()
        merchant_names: set[str] = set()
        from . import competitors

        service = competitors.CompetitorService(db_path)
        instances, uids = service._known_merchant_identities(strict=True)
        for value in instances or ():
            norm = _normalize_instance_token(value)
            if norm:
                merchant_instances.add(norm)
        for value in uids or ():
            text = str(value or "").strip()
            if text:
                merchant_uids.add(text)
        names_getter = getattr(service, "_known_merchant_names", None)
        if callable(names_getter):
            for value in names_getter(strict=True) or ():
                text = str(value or "").strip()
                if text:
                    merchant_names.add(text)
    except Exception:
        _LOGGER.warning("读取商家已知账号身份失败，已拒绝导入", exc_info=True)
        return {
            "code": "internal_error",
            "error": "无法读取商家账号信息以完成隔离核验，已拒绝导入",
        }
    if inst in merchant_instances:
        return {
            "code": "buyer_identity_conflict",
            "error": "来源浏览器当前登录的是商家店铺账号，请使用独立个人买家号",
        }
    try:
        from . import competitor_source

        identity = competitor_source.probe_buyer_identity(src_inst)
    except Exception as exc:
        code = str(getattr(exc, "code", "") or "").strip()
        if code not in {
            "login", "identity_unverified", "risk", "permission_denied",
            "not_found", "bridge_unavailable", "bridge_upgrade_required",
            "fetch_failed", "parse_failed", "source_conflict",
        }:
            code = "identity_unverified"
        return {
            "code": code,
            "error": "无法核验来源浏览器当前登录的账号，请确认已登录个人淘宝号后重试",
        }
    uid = ""
    nick = ""
    if isinstance(identity, dict):
        uid = str(identity.get("uid") or "").strip()
        nick = str(identity.get("nick") or "").strip()
    elif identity is not None:
        uid = str(getattr(identity, "uid", "") or "").strip()
        nick = str(getattr(identity, "nick", "") or "").strip()
    if not uid:
        return {
            "code": "identity_unverified",
            "error": "无法核验来源浏览器当前登录的账号，请确认已登录个人淘宝号后重试",
        }
    if uid in merchant_uids or (nick and nick in merchant_names):
        return {
            "code": "buyer_identity_conflict",
            "error": "来源浏览器当前登录的是商家店铺账号，请使用独立个人买家号",
        }
    return None


_REJECTED_BUYER_COOKIE_FILES: tuple[Path, ...] = (
    Path("Default") / "Cookies",
    Path("Default") / "Cookies-journal",
    Path("Default") / "Cookies-wal",
    Path("Default") / "Cookies-shm",
    Path("Default") / "Network" / "Cookies",
    Path("Default") / "Network" / "Cookies-journal",
    Path("Default") / "Network" / "Cookies-wal",
    Path("Default") / "Network" / "Cookies-shm",
)


def _purge_rejected_buyer_cookies(profile_dir: Path) -> str:
    """Unlink Chromium cookie files written by a rejected buyer import.

    Returns an error description when any existing file could not be removed.
    """
    errors: list[str] = []
    for relative in _REJECTED_BUYER_COOKIE_FILES:
        target = Path(profile_dir) / relative
        try:
            if target.is_file() or target.is_symlink():
                target.unlink()
        except FileNotFoundError:
            continue
        except OSError as exc:
            errors.append(f"{relative.as_posix()}: {exc}")
    return "; ".join(errors)


@session_operation
def save_browser_config(db_path: Path, payload: dict[str, Any], *, role: str = "shop") -> dict[str, Any]:
    role = _normalize_role(role)
    _validate_profile_isolation(db_path)
    settings_key = _settings_key_for(role)
    cur = get_browser_config(db_path, role=role)
    merged = dict(cur)
    if "enabled" in payload:
        merged["enabled"] = bool(payload["enabled"])
    if "browser" in payload:
        b = str(payload["browser"] or "auto").strip().lower()
        if b not in ("auto", "edge", "chrome", "cft", "custom"):
            raise ValueError("浏览器类型仅支持 auto / edge / chrome / cft / custom")
        merged["browser"] = b
    if "binary_path" in payload:
        merged["binary_path"] = str(payload["binary_path"] or "").strip()
    if "idle_release" in payload:
        merged["idle_release"] = bool(payload["idle_release"])
    if "idle_minutes" in payload:
        try:
            idle_min = int(payload["idle_minutes"])
        except (TypeError, ValueError) as exc:
            raise ValueError("闲置释放时间必须为整数分钟") from exc
        merged["idle_minutes"] = max(3, min(120, idle_min))
    if "auto_start" in payload:
        merged["auto_start"] = bool(payload["auto_start"])
    if "bind_instance" in payload:
        raw_inst = str(payload["bind_instance"] or "").strip().lower()
        if raw_inst and not re.fullmatch(r"[0-9a-f]{6,16}", raw_inst):
            raise ValueError("插件实例编号应为 8 位十六进制字符（可留空自动识别）")
        if role == "buyer" and raw_inst and is_buyer_instance_conflict(db_path, raw_inst):
            raise ValueError("买家托管浏览器实例与店铺实例冲突")
        merged["bind_instance"] = raw_inst
    if "vault_account" in payload:
        merged["vault_account"] = _validate_vault_account(payload["vault_account"])
    if "auto_relogin" in payload:
        auto_relogin = payload["auto_relogin"]
        if not isinstance(auto_relogin, bool):
            raise ValueError("auto_relogin 必须为布尔值")
        merged["auto_relogin"] = auto_relogin

    now = datetime.now(CN).isoformat()
    db_path.parent.mkdir(parents=True, exist_ok=True)
    with write_connection(db_path) as conn:
        ensure_miao_schema(conn)
        with conn:
            conn.execute(
                """
                INSERT INTO miao_settings(key, value_json, updated_at) VALUES(?, ?, ?)
                ON CONFLICT(key) DO UPDATE SET value_json=excluded.value_json, updated_at=excluded.updated_at
                """,
                (settings_key, json.dumps({**merged, "platform": _platform_name()}, ensure_ascii=False), now),
            )
    for _mgr_name in ("_MANAGER", "_BUYER_MANAGER"):
        _mgr = globals().get(_mgr_name)
        if _mgr is not None:
            try:
                apply_update = getattr(_mgr, "apply_config_update", None)
                if callable(apply_update) and getattr(_mgr, "role", None) == role:
                    try:
                        _saved_cfg = get_browser_config(db_path, role=role)
                    except Exception:
                        _saved_cfg = merged
                    apply_update(db_path, _saved_cfg)
                else:
                    _mgr.invalidate_status_cache(db_path)
            except Exception:
                pass
    return merged


def _rollback_sync_browser_config(
    db_path: Path, role: str, prev: dict[str, Any],
) -> None:
    """Restore the browser config fields written by a failed ``sync_from_bridge``."""
    if not isinstance(prev, dict):
        return
    keys = ("enabled", "idle_release", "bind_instance", "vault_account")
    payload = {key: prev.get(key) for key in keys if key in prev}
    if not payload:
        return
    try:
        save_browser_config(db_path, payload, role=role)
    except Exception:
        _LOGGER.warning("回滚同步浏览器配置失败", exc_info=True)


_CFT_INFO_DEFAULTS: dict[str, Any] = {
    "installed": False,
    "version": "",
    "platform": "",
    "binary_path": "",
    "root_dir": "",
}
_CFT_INSTALL_STATE_DEFAULTS: dict[str, Any] = {
    "installing": False,
    "stage": "",
    "percent": 0,
    "downloaded_mb": 0.0,
    "total_mb": 0.0,
    "error": "",
}


def _cft_find_installed(db_path: Path = DEFAULT_DB) -> dict[str, Any]:
    """Return the CfT install info (never raises, always includes the contract keys)."""
    result = dict(_CFT_INFO_DEFAULTS)
    if cft_runtime is None:
        return result
    try:
        info = cft_runtime.find_installed_cft(db_path)
    except Exception:
        return result
    if isinstance(info, dict):
        result.update(info)
    return result


def _cft_install_state() -> dict[str, Any]:
    """Return the async CfT install progress state (never raises)."""
    result = dict(_CFT_INSTALL_STATE_DEFAULTS)
    if cft_runtime is None:
        return result
    try:
        state = cft_runtime.get_install_state()
    except Exception:
        return result
    if isinstance(state, dict):
        result.update(state)
    return result


def _installed_cft_info(
    db_path: Path = DEFAULT_DB,
    *,
    cft_info: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Return the CfT info dict only when an installed binary is available."""
    info = _cft_find_installed(db_path) if cft_info is None else cft_info
    if not isinstance(info, dict) or not info.get("installed"):
        return {}
    if not str(info.get("binary_path") or "").strip():
        return {}
    return info


def _resolve_cft_info(
    db_path: Path = DEFAULT_DB,
    detected: list[dict[str, str]] | None = None,
    *,
    cft_info: dict[str, Any] | None = None,
) -> dict[str, Any]:
    info = _installed_cft_info(db_path, cft_info=cft_info)
    if info:
        return info
    for item in detected or []:
        if isinstance(item, dict) and item.get("id") == "cft" and item.get("path"):
            return {
                **_CFT_INFO_DEFAULTS,
                "installed": True,
                "version": str(item.get("version") or ""),
                "binary_path": str(item["path"]),
            }
    return {}


def _resolve_extension_unpacked_dir() -> Path | None:
    """Locate an existing unpacked bridge extension directory for CfT auto-loading."""
    for root in (ALIMAMA_ROOT, SYCM_ROOT):
        ext_dir = Path(root) / "extension" / "unpacked"
        if ext_dir.is_dir() and (ext_dir / "manifest.json").is_file():
            return ext_dir
    return None


def _auto_extension_dir() -> Path | None:
    """Backward-compatible alias for the resolved unpacked extension directory."""
    return _resolve_extension_unpacked_dir()


_CFT_SUPPORTED_PLATFORMS = frozenset({
    "mac-arm64",
    "mac-x64",
    "win64",
    "win32",
    "linux64",
    "linux-arm64",
})


def _cft_platform_supported() -> bool | None:
    """Whether ``cft_runtime`` detects a supported CfT platform for the current host.

    Returns ``None`` when the runtime has no platform detector at all (e.g. a minimal
    test double), so callers can fall back to install detection.
    """
    if cft_runtime is None:
        return False
    detector = None
    for attr in ("current_cft_platform", "detect_cft_platform", "get_cft_platform"):
        candidate = getattr(cft_runtime, attr, None)
        if callable(candidate):
            detector = candidate
            break
    if detector is None:
        return None
    try:
        platform_id = str(detector() or "").strip().lower()
    except Exception:
        return False
    if not platform_id:
        return False
    layout = getattr(cft_runtime, "_PLATFORM_LAYOUT", None)
    if isinstance(layout, dict) and layout:
        return platform_id in {str(key).strip().lower() for key in layout}
    supported = getattr(cft_runtime, "SUPPORTED_PLATFORMS", None)
    if supported:
        try:
            return platform_id in {str(item).strip().lower() for item in supported}
        except TypeError:
            pass
    return platform_id in _CFT_SUPPORTED_PLATFORMS


def is_supported(
    role: str = "shop",
    *,
    db_path: Path = DEFAULT_DB,
    cft_info: dict[str, Any] | None = None,
) -> bool:
    """Whether the managed browser is supported for this role on the current platform.

    - Windows: always supported (Edge / Chrome / CfT).
    - Buyer on any platform: unchanged, supported as long as a usable Chromium browser resolves.
    - Shop on macOS / Linux: supported when the built-in CfT runtime is available (or CfT is installed),
      so the dedicated profile can auto-load the bridge extension without manual setup.
    """
    role = _normalize_role(role)
    if role == "buyer":
        try:
            cfg = get_browser_config(db_path, role="buyer")
            _bid, binary = resolve_browser_binary(cfg, db_path=db_path, role="buyer")
            if not binary and str(cfg.get("browser") or "").strip().lower() in ("auto", "chrome", "edge"):
                _bid, binary = resolve_browser_binary(
                    {**cfg, "browser": "auto"}, db_path=db_path, role="buyer"
                )
        except Exception:
            return False
        return bool(binary)
    if os.name == "nt":
        return True
    platform_ok = _cft_platform_supported()
    if platform_ok is not None:
        # 明确检测到当前 OS/架构不受 CfT 支持（或运行时缺失）时直接判定不支持。
        return bool(platform_ok)
    return cft_runtime is not None or bool(_installed_cft_info(db_path, cft_info=cft_info))


def detect_installed_browsers(
    db_path: Path = DEFAULT_DB,
    *,
    is_windows: bool | None = None,
    env: dict[str, str] | None = None,
    cft_info: dict[str, Any] | None = None,
) -> list[dict[str, str]]:
    """Detect installed Chromium browsers (Edge / Chrome / Chrome for Testing) on this machine."""
    win = (os.name == "nt") if is_windows is None else is_windows
    cur_env = os.environ if env is None else env
    found: list[dict[str, str]] = []
    seen_paths: set[str] = set()

    def _add(bid: str, name: str, candidate: Path | str | None) -> None:
        if not candidate:
            return
        p = Path(candidate)
        if not p.is_file():
            return
        key = str(p).lower() if win else str(p)
        if key in seen_paths:
            return
        seen_paths.add(key)
        found.append({"id": bid, "name": name, "path": str(p)})

    if win:
        pf86 = cur_env.get("PROGRAMFILES(X86)") or r"C:\Program Files (x86)"
        pf = cur_env.get("PROGRAMFILES") or r"C:\Program Files"
        local = cur_env.get("LOCALAPPDATA") or ""
        edge_candidates = [
            Path(pf86) / "Microsoft" / "Edge" / "Application" / "msedge.exe",
            Path(pf) / "Microsoft" / "Edge" / "Application" / "msedge.exe",
            Path(local) / "Microsoft" / "Edge" / "Application" / "msedge.exe" if local else None,
            shutil.which("msedge"),
        ]
        chrome_candidates = [
            Path(pf) / "Google" / "Chrome" / "Application" / "chrome.exe",
            Path(pf86) / "Google" / "Chrome" / "Application" / "chrome.exe",
            Path(local) / "Google" / "Chrome" / "Application" / "chrome.exe" if local else None,
            shutil.which("chrome"),
        ]
        for c in edge_candidates:
            _add("edge", "Microsoft Edge", c)
            if any(x["id"] == "edge" for x in found):
                break
        for c in chrome_candidates:
            _add("chrome", "Google Chrome", c)
            if any(x["id"] == "chrome" for x in found):
                break
    elif sys.platform == "darwin":
        _add("edge", "Microsoft Edge", Path("/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge"))
        _add("chrome", "Google Chrome", Path("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"))
    else:
        for name in ("microsoft-edge", "microsoft-edge-stable"):
            _add("edge", "Microsoft Edge", shutil.which(name))
            if any(x["id"] == "edge" for x in found):
                break
        for name in ("google-chrome", "google-chrome-stable", "chromium", "chromium-browser"):
            _add("chrome", "Google Chrome / Chromium", shutil.which(name))
            if any(x["id"] == "chrome" for x in found):
                break
    installed_cft = _installed_cft_info(db_path, cft_info=cft_info)
    if installed_cft:
        found.append({
            "id": "cft",
            "name": "Chrome for Testing（内置自动加载插件）",
            "path": str(installed_cft.get("binary_path") or ""),
            "version": str(installed_cft.get("version") or ""),
        })
    return found


def resolve_browser_binary(
    cfg: dict[str, Any],
    *,
    detected: list[dict[str, str]] | None = None,
    db_path: Path = DEFAULT_DB,
    role: str = "shop",
    cft_info: dict[str, Any] | None = None,
) -> tuple[str, str]:
    """Return (browser_id, executable_path) or ('', '') if unavailable."""
    role = _normalize_role(role)
    pref = str(cfg.get("browser") or "auto").strip().lower()
    custom_path = str(cfg.get("binary_path") or "").strip()
    if pref == "custom" and custom_path:
        p = Path(custom_path)
        if p.is_file():
            bid = "edge" if "edge" in p.name.lower() else ("chrome" if "chrome" in p.name.lower() else "custom")
            return bid, str(p)
        return "", ""
    if custom_path and Path(custom_path).is_file():
        p = Path(custom_path)
        bid = "edge" if "edge" in p.name.lower() else ("chrome" if "chrome" in p.name.lower() else "custom")
        return bid, str(p)

    cft_info = _resolve_cft_info(db_path, detected, cft_info=cft_info)
    if pref == "cft":
        if cft_info:
            return "cft", str(cft_info["binary_path"])
        return "", ""
    if (
        cft_info
        and not custom_path
        and pref in ("auto", "chrome")
        and (role == "buyer" or os.name != "nt")
    ):
        # 买家（任意平台）与 macOS/Linux 店铺的自动/Chrome 配置优先使用 CfT：
        # 每次启动自动 --load-extension，零手动装插件；Windows 店铺保持原有 Edge/Chrome 行为。
        return "cft", str(cft_info["binary_path"])

    browsers = detect_installed_browsers(db_path, cft_info=cft_info) if detected is None else detected
    if pref in ("edge", "chrome"):
        for item in browsers:
            if item["id"] == pref:
                return item["id"], item["path"]
        return "", ""
    # auto: prefer Edge on Windows (pre-installed on Win10/11), then Chrome
    for bid in ("edge", "chrome"):
        for item in browsers:
            if item["id"] == bid:
                return item["id"], item["path"]
    # 店铺角色保持原有默认行为：不自动选用 CfT（除非显式 browser="cft"）。
    candidates = browsers if role == "buyer" else [b for b in browsers if b.get("id") != "cft"]
    if candidates:
        return candidates[0]["id"], candidates[0]["path"]
    return "", ""


def inspect_profile_extension(profile_dir: Path, extension_ids: tuple[str, ...] = _KNOWN_EXT_IDS) -> dict[str, Any]:
    """Inspect whether the taobao-cli bridge extension is installed & enabled in the dedicated profile."""
    result: dict[str, Any] = {
        "installed": False,
        "enabled": False,
        "extension_id": "",
        "version": "",
        "path": "",
    }
    default_dir = profile_dir / "Default"
    if not default_dir.is_dir():
        return result

    ext_id_set = {x.strip().lower() for x in extension_ids if x and x.strip()}
    for pref_name in ("Secure Preferences", "Preferences"):
        pref_path = default_dir / pref_name
        if not pref_path.is_file():
            continue
        try:
            data = json.loads(pref_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        settings = ((data.get("extensions") or {}).get("settings")) if isinstance(data, dict) else None
        if not isinstance(settings, dict):
            continue
        for ext_id, entry in settings.items():
            if not isinstance(entry, dict):
                continue
            eid = str(ext_id).strip().lower()
            raw_path = str(entry.get("path") or "").strip()
            matched = eid in ext_id_set
            if not matched and raw_path:
                norm_p = raw_path.replace("\\", "/").lower()
                if norm_p.endswith("/alimama/extension/unpacked") or norm_p.endswith("/sycm-cli/extension/unpacked"):
                    matched = True
            if not matched:
                continue
            enabled = not entry.get("disable_reasons") and entry.get("state", 1) != 0
            version = ""
            if raw_path:
                folder = Path(raw_path) if Path(raw_path).is_absolute() else (default_dir / "Extensions" / raw_path)
                manifest = folder / "manifest.json"
                if manifest.is_file():
                    try:
                        version = str(json.loads(manifest.read_text(encoding="utf-8")).get("version") or "")
                    except (OSError, ValueError):
                        pass
            result.update({
                "installed": True,
                "enabled": bool(enabled),
                "extension_id": eid,
                "version": version,
                "path": raw_path,
            })
            return result
    return result


def _read_bytes_shared(fpath: Path, max_bytes: int = 8 * 1024 * 1024) -> bytes:
    """Read file bytes even when Windows Chromium/Edge holds an active LevelDB handle."""
    try:
        return fpath.read_bytes()
    except OSError:
        if os.name != "nt":
            raise
    kernel32 = ctypes.windll.kernel32
    GENERIC_READ = 0x80000000
    FILE_SHARE_ALL = 0x00000001 | 0x00000002 | 0x00000004
    OPEN_EXISTING = 3
    FILE_ATTRIBUTE_NORMAL = 0x00000080
    INVALID_HANDLE_VALUE = ctypes.c_void_p(-1).value

    kernel32.CreateFileW.restype = wintypes.HANDLE
    handle = kernel32.CreateFileW(
        str(fpath),
        GENERIC_READ,
        FILE_SHARE_ALL,
        None,
        OPEN_EXISTING,
        FILE_ATTRIBUTE_NORMAL,
        None,
    )
    if handle in (0, None, INVALID_HANDLE_VALUE):
        raise OSError(f"无法读取文件：{fpath}")
    try:
        chunks: list[bytes] = []
        total = 0
        buf = ctypes.create_string_buffer(65536)
        read_len = wintypes.DWORD(0)
        while total < max_bytes:
            ok = kernel32.ReadFile(handle, buf, len(buf), ctypes.byref(read_len), None)
            if not ok or read_len.value == 0:
                break
            chunks.append(buf.raw[: read_len.value])
            total += read_len.value
        return b"".join(chunks)
    finally:
        kernel32.CloseHandle(handle)


def detect_profile_instance_id(
    profile_dir: Path,
    extension_ids: tuple[str, ...] = _KNOWN_EXT_IDS,
    *,
    ext_info: dict[str, Any] | None = None,
) -> str:
    """Read the extension's chrome.storage.local `instanceId` from the dedicated profile (read-only)."""
    if ext_info is None:
        ext_info = inspect_profile_extension(profile_dir, extension_ids)
    candidate_ids: list[str] = []
    if ext_info.get("extension_id"):
        candidate_ids.append(ext_info["extension_id"])
    for eid in extension_ids:
        if eid and eid not in candidate_ids:
            candidate_ids.append(eid)

    base = profile_dir / "Default" / "Local Extension Settings"
    if not base.is_dir():
        return ""
    for eid in candidate_ids:
        ext_dir = base / eid
        if not ext_dir.is_dir():
            continue
        files = sorted(
            [p for p in ext_dir.iterdir() if p.is_file() and p.suffix.lower() in (".log", ".ldb")],
            key=lambda p: p.stat().st_mtime,
            reverse=True,
        )
        for fpath in files[:16]:
            try:
                raw = _read_bytes_shared(fpath)
            except OSError:
                continue
            matches = _INSTANCE_ID_RE.findall(raw)
            if matches:
                return matches[-1].decode("ascii", errors="ignore").lower()
    return ""


def prepare_dedicated_profile(
    profile_dir: Path,
    *,
    is_running: bool = False,
    restore_session: bool = True,
) -> None:
    """Create profile directory and apply safe defaults (session restore + developer mode) when browser is stopped."""
    default_dir = profile_dir / "Default"
    default_dir.mkdir(parents=True, exist_ok=True)
    first_run = profile_dir / "First Run"
    if not first_run.exists():
        try:
            first_run.write_text("", encoding="utf-8")
        except OSError:
            pass
    if is_running:
        return

    # 仅在确认无活进程时清理残留的 Chromium Singleton* 锁文件（Docker 重建容器后 hostname 变化会导致 rc=21 误锁）
    for lock_name in ("SingletonLock", "SingletonCookie", "SingletonSocket"):
        lock_path = profile_dir / lock_name
        if lock_path.exists() or lock_path.is_symlink():
            try:
                lock_path.unlink()
            except OSError:
                pass

    pref_path = default_dir / "Preferences"
    prefs: dict[str, Any] = {}
    if pref_path.is_file():
        try:
            loaded = json.loads(pref_path.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                prefs = loaded
        except (OSError, ValueError):
            return  # Don't overwrite corrupt/locked Preferences

    # 1. Keep session cookies (cookie2) across clean browser restarts
    session_cfg = prefs.setdefault("session", {})
    if isinstance(session_cfg, dict):
        # restore_session=False 时不恢复历史标签，改用 5（打开指定 URL/新标签），避免偏好层带出旧会话。
        session_cfg["restore_on_startup"] = 1 if restore_session else 5

    # 2. Pre-enable Developer Mode on extensions page so first-time unpacked load takes 1 less click
    ext_cfg = prefs.setdefault("extensions", {})
    if isinstance(ext_cfg, dict):
        ui_cfg = ext_cfg.setdefault("ui", {})
        if isinstance(ui_cfg, dict):
            ui_cfg["developer_mode"] = True

    # 3. Skip first-run welcome clutter & disable Edge startup boost spawning unmanaged instances
    browser_cfg = prefs.setdefault("browser", {})
    if isinstance(browser_cfg, dict):
        browser_cfg["has_seen_welcome_page"] = True
    prefs["startup_boost_enabled"] = False
    bg_cfg = prefs.setdefault("background_mode", {})
    if isinstance(bg_cfg, dict):
        bg_cfg["enabled"] = True

    if sys.platform.startswith("linux"):
        intl_cfg = prefs.setdefault("intl", {})
        if isinstance(intl_cfg, dict):
            cur_accept = str(intl_cfg.get("accept_languages") or "").strip().lower()
            if not cur_accept or cur_accept.startswith("en"):
                intl_cfg["accept_languages"] = "zh-CN,zh"
            cur_selected = str(intl_cfg.get("selected_languages") or "").strip().lower()
            if not cur_selected or cur_selected.startswith("en"):
                intl_cfg["selected_languages"] = "zh-CN,zh"

    try:
        pref_path.write_text(json.dumps(prefs, ensure_ascii=False), encoding="utf-8")
    except OSError:
        pass


def _is_linux_container_or_root() -> bool:
    """Return True on Linux when running as root or inside a container (needs --no-sandbox / --disable-dev-shm-usage)."""
    if not sys.platform.startswith("linux"):
        return False
    if os.environ.get("MIAO_CHROME_NO_SANDBOX", "").strip() == "1":
        return True
    try:
        if hasattr(os, "geteuid") and os.geteuid() == 0:
            return True
    except OSError:
        pass
    try:
        if Path("/.dockerenv").exists():
            return True
    except OSError:
        pass
    return False


def _has_linux_display() -> bool:
    """Return True when a GUI display is available (always True on macOS/Windows)."""
    if not sys.platform.startswith("linux"):
        return True
    return bool((os.environ.get("DISPLAY") or "").strip() or (os.environ.get("WAYLAND_DISPLAY") or "").strip())


def _has_linux_headless_egl_gpu() -> bool:
    """Return True on Linux when a DRI render node and native libEGL.so.1 are available for headless WebGL."""
    if not sys.platform.startswith("linux"):
        return False
    dri_dir = Path("/dev/dri")
    try:
        render_nodes = sorted(dri_dir.glob("renderD*")) if dri_dir.is_dir() else []
    except OSError:
        render_nodes = []
    if not any(os.access(node, os.R_OK | os.W_OK) for node in render_nodes):
        return False
    egl_candidates = (
        "/usr/lib/x86_64-linux-gnu/libEGL.so.1",
        "/usr/lib/aarch64-linux-gnu/libEGL.so.1",
        "/usr/lib64/libEGL.so.1",
        "/usr/lib/libEGL.so.1",
        "/lib/x86_64-linux-gnu/libEGL.so.1",
        "/lib/aarch64-linux-gnu/libEGL.so.1",
    )
    if any(Path(p).is_file() for p in egl_candidates):
        return True
    try:
        import ctypes.util
        return bool(ctypes.util.find_library("EGL"))
    except Exception:
        return False


def build_launch_args(
    binary_path: str,
    profile_dir: Path,
    *,
    browser_id: str = "edge",
    visible: bool = False,
    urls: list[str] | None = None,
    debug_port: int | None = None,
    role: str | None = None,
    restore_session: bool = True,
    load_extension_dir: Path | str | None = None,
) -> list[str]:
    """Build Chrome/Edge command-line arguments for the dedicated profile."""
    if role is None:
        # 未显式传入角色时按专用 Profile 目录名兜底识别买家目录；店铺目录保持既有行为。
        role = "buyer" if Path(profile_dir).name == BUYER_PROFILE_DIR_NAME else "shop"
    role = _normalize_role(role)
    # 竞品买家与 macOS / Linux 上的 CfT 店铺在后台无头模式运行：
    # 零窗口、零 Dock 弹跳、完整支持扩展与 Service Worker。
    # 非 CfT 的店铺角色保持既有行为（Windows 隐身窗口 + 非 Windows 离屏窗口），确保向后兼容。
    headless = (not visible) and os.name != "nt" and (role == "buyer" or browser_id == "cft")
    args = [
        str(binary_path),
        f"--user-data-dir={profile_dir}",
        "--no-first-run",
        "--no-default-browser-check",
        "--disable-background-timer-throttling",
        "--disable-backgrounding-occluded-windows",
        "--disable-renderer-backgrounding",
        "--disable-features=CalculateNativeWinOcclusion",
    ]
    if restore_session:
        args.append("--restore-last-session")
    args.append("--window-size=1120,760")
    if headless:
        args.append("--headless=new")
        # 显式指定虚拟屏幕分辨率大于窗口尺寸，避免默认 800x600 屏幕 < 1120x760 窗口触发风控异常几何特征。
        args.append("--screen-info={1600x960}")
        if _has_linux_headless_egl_gpu():
            args.extend([
                "--use-gl=angle",
                "--use-angle=gl-egl",
                "--ignore-gpu-blocklist",
            ])
        else:
            args.append("--disable-gpu")
    # 个人和商家账号的无头浏览器统一使用相同的反自动化参数与 User-Agent，
    # 避免 HeadlessChrome 标记及 Sec-CH-UA 信息不一致。
    if headless:
        args.append("--disable-blink-features=AutomationControlled")
        # 去掉 --headless=new 默认的 HeadlessChrome UA 标记，保持与实际内核主版本一致避免 Sec-CH-UA 冲突。
        major = "136"
        m_ver = re.search(r"(\d{2,3})\.\d+\.\d+\.\d+", str(binary_path or ""))
        if m_ver:
            major = m_ver.group(1)
        if sys.platform == "darwin":
            args.append(
                f"--user-agent=Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
                f"AppleWebKit/537.36 (KHTML, like Gecko) Chrome/{major}.0.0.0 Safari/537.36"
            )
        else:
            args.append(
                f"--user-agent=Mozilla/5.0 (X11; Linux x86_64) "
                f"AppleWebKit/537.36 (KHTML, like Gecko) Chrome/{major}.0.0.0 Safari/537.36"
            )
    if debug_port and int(debug_port) > 0:
        args.append(f"--remote-debugging-port={int(debug_port)}")
        args.append("--remote-debugging-address=127.0.0.1")
    if not visible and not headless:
        args.append(f"--window-position={CLOAK_POS},{CLOAK_POS}")
    if browser_id == "edge":
        args.append("--no-service-autorun")
    if browser_id == "cft" and sys.platform == "darwin":
        # macOS 后台 LaunchAgent 与 --headless=new 无法稳定访问交互式 Keychain，
        # 会导致 Chrome for Testing 的 Cookies 无法落盘或跨模式解密失败；
        # 统一使用 mock keychain 确保可见登录窗与后台无头模式共享同一加密密钥。
        args.append("--use-mock-keychain")
    if sys.platform.startswith("linux"):
        args.append("--lang=zh-CN")
        if browser_id == "cft":
            # Linux 无桌面 / Docker 环境通常没有 GNOME Keyring / KWallet，
            # 统一使用 basic password store 确保 Cookies 稳定加密落盘与跨模式读取。
            args.append("--password-store=basic")
        if _is_linux_container_or_root():
            args.append("--no-sandbox")
            args.append("--disable-dev-shm-usage")
    if browser_id == "cft" and load_extension_dir:
        ext_path = Path(load_extension_dir)
        if ext_path.exists():
            ext_arg = str(ext_path)
            args.append(f"--disable-extensions-except={ext_arg}")
            args.append(f"--load-extension={ext_arg}")
    if urls:
        args.extend(urls)
    elif not visible and not (profile_dir / "Default" / "Sessions").is_dir():
        args.append("about:blank")
    return args


def _discover_online_bridge_instances(db_path: Path) -> list[str]:
    """Return currently online bridge instance IDs (logged-in instances first)."""
    try:
        from . import auth
        env = auth.bridge_discovery_env(db_path)
        listed = auth._run_bridge_account_op("list", "", env, timeout=20)
    except Exception:
        return []
    if not isinstance(listed, dict):
        return []
    rows = listed.get("instances")
    if not isinstance(rows, list):
        return []
    valid: list[tuple[bool, str]] = []
    seen: set[str] = set()
    for row in rows:
        if not isinstance(row, dict):
            continue
        inst = _normalize_instance_token(row.get("id"))
        if not inst or not _BRIDGE_INSTANCE_RE.fullmatch(inst) or inst in seen:
            continue
        seen.add(inst)
        valid.append((bool(row.get("loggedIn")), inst))
    valid.sort(key=lambda pair: not pair[0])
    return [inst for _, inst in valid]


def _run_bridge_account_cmd(
    instance_id: str,
    args: list[str],
    *,
    timeout: int = 25,
) -> tuple[int, str]:
    """Run ``tb account <args>`` against a specific bridge instance (never raises)."""
    inst = _normalize_instance_token(instance_id)
    if not inst or not _BRIDGE_INSTANCE_RE.fullmatch(inst):
        return 1, "未识别到有效的取数桥实例编号"
    # 延迟导入：auth 模块顶层反向导入了 browser，避免循环导入。
    from . import auth

    env = dict(os.environ, PYTHONUTF8="1", PYTHONIOENCODING="utf-8")
    env["TB_BROWSER"] = inst
    env["TB_BRIDGE_INSTANCE"] = inst
    env["SYCM_BRIDGE_INSTANCE"] = inst
    try:
        return auth._run_tb("alimama", ["account", *[str(a) for a in args]], env, timeout=timeout)
    except Exception as exc:
        return 1, str(exc) or "执行取数桥账号命令失败"


def _pick_free_local_port() -> int:
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            s.bind(("127.0.0.1", 0))
            return int(s.getsockname()[1])
    except OSError:
        return 0


def _read_devtools_active_port(profile_dir: Path) -> int | None:
    p = profile_dir / "DevToolsActivePort"
    if not p.is_file():
        return None
    try:
        first_line = p.read_text(encoding="utf-8", errors="ignore").splitlines()[0].strip()
        port = int(first_line)
        return port if 1024 <= port <= 65535 else None
    except (OSError, IndexError, ValueError):
        return None


def _is_bridge_launch_url(url: object) -> bool:
    if not isinstance(url, str) or not url.endswith("/robots.txt"):
        return False
    try:
        parts = urlsplit(url)
        host = parts.hostname or ""
        return (parts.scheme == "https" and parts.port in (None, 443)
                and parts.username is None and parts.path == "/robots.txt"
                and not parts.query and not parts.fragment
                and any(host == domain or host.endswith("." + domain)
                        for domain in ("taobao.com", "tmall.com", "alimama.com")))
    except ValueError:
        return False


def cleanup_heavy_tabs(debug_port: int, *, timeout: float = 2.5) -> dict[str, Any]:
    """Close only bridge launch pages while keeping all other tabs open."""
    if not debug_port or int(debug_port) <= 0:
        return {"ok": False, "closed": 0, "reason": "no_debug_port"}
    base = f"http://127.0.0.1:{int(debug_port)}"

    def list_pages() -> list[dict]:
        with urlopen(Request(f"{base}/json/list", method="GET"), timeout=timeout) as resp:
            targets = json.loads(resp.read().decode("utf-8", errors="ignore"))
        if not isinstance(targets, list):
            raise ValueError("invalid_targets")
        return [tab for tab in targets if isinstance(tab, dict) and tab.get("type") == "page" and tab.get("id")]

    try:
        pages = list_pages()
    except (URLError, OSError, ValueError) as exc:
        return {"ok": False, "closed": 0, "reason": str(exc)}
    kept_blank = sum(tab.get("url") == "about:blank" for tab in pages)
    to_close = [str(tab["id"]) for tab in pages if _is_bridge_launch_url(tab.get("url"))]
    if not to_close:
        return {"ok": True, "closed": 0, "kept_blank": kept_blank}

    if len(to_close) == len(pages):
        # Open a replacement before touching the last launch-only window.
        for method in ("PUT", "GET"):
            try:
                req = Request(f"{base}/json/new?{quote('about:blank', safe='')}", method=method)
                with urlopen(req, timeout=timeout) as resp:
                    created = json.loads(resp.read().decode("utf-8", errors="ignore"))
                if isinstance(created, dict) and created.get("id"):
                    break
                return {"ok": False, "closed": 0, "reason": "failed_to_open_blank"}
            except HTTPError as exc:
                exc.close()
                if exc.code in (400, 405) and method == "PUT":
                    continue
                return {"ok": False, "closed": 0, "reason": f"new_tab_http_{exc.code}"}
            except (URLError, OSError, ValueError) as exc:
                return {"ok": False, "closed": 0, "reason": str(exc)}

    closed = 0
    for tid in to_close:
        # The user or extension can navigate or close tabs while the browser is hiding.
        try:
            pages = list_pages()
        except (URLError, OSError, ValueError) as exc:
            return {"ok": False, "closed": closed, "reason": str(exc)}
        kept_blank = sum(tab.get("url") == "about:blank" for tab in pages)
        if not any(not _is_bridge_launch_url(tab.get("url")) for tab in pages):
            break
        if not any(str(tab["id"]) == tid and _is_bridge_launch_url(tab.get("url")) for tab in pages):
            continue
        try:
            with urlopen(Request(f"{base}/json/close/{quote(tid, safe='')}", method="GET"), timeout=timeout) as resp:
                resp.read()
            closed += 1
        except (URLError, OSError):
            continue
    return {"ok": True, "closed": closed, "kept_blank": kept_blank}


def _extensions_page_url(browser_id: str) -> str:
    return "edge://extensions" if browser_id == "edge" else "chrome://extensions"


# ---- Platform-specific process & window helpers ----


_MANAGED_BROWSER_EXECUTABLE_KEYWORDS = (
    "chrome", "chromium", "msedge", "edge",
    "chrome-for-testing", "chrome for testing", "cft",
)


def _is_managed_browser_executable(executable: str) -> bool:
    """Whether an executable path/basename looks like a supported Chromium browser."""
    text = str(executable or "").strip().strip('"').strip("'")
    if not text:
        return False
    name = text.replace("\\", "/").rsplit("/", 1)[-1].lower()
    return any(keyword in name for keyword in _MANAGED_BROWSER_EXECUTABLE_KEYWORDS)


def _command_line_executable(command_line: str) -> str:
    """Extract the executable path from a process command line (paths may contain spaces)."""
    text = str(command_line or "").strip()
    if not text:
        return ""
    if text[0] in ('"', "'"):
        quote = text[0]
        end = text.find(quote, 1)
        return text[1:end] if end > 0 else text[1:]
    match = re.search(r'\s+(?:"|\')?--', text)
    if match:
        return text[:match.start()].strip()
    return text.split(None, 1)[0]


def _is_managed_browser_cmdline(command_line: str) -> bool:
    """Whether a full process command line belongs to a managed Chromium browser."""
    return _is_managed_browser_executable(_command_line_executable(command_line))


def _command_line_has_exact_profile_arg(command_line: str, profile_dir: Path) -> bool:
    """Match the complete ``--user-data-dir=<profile_dir>`` argument (never a substring/prefix).

    macOS ``ps`` output does not escape spaces inside argv values, so raw boundary matching
    (next token starts with ``--`` or end of line) is authoritative; ``shlex`` is only a fallback
    for quoted command lines.
    """
    target = str(profile_dir)
    if not command_line or not target:
        return False
    escaped = re.escape(target)
    flags = re.IGNORECASE if os.name == "nt" else 0
    target_pattern = "(?:\"" + escaped + "\"|'" + escaped + "'|" + escaped + ")"
    pattern = re.compile(
        r"(?:^|\s)--user-data-dir=" + target_pattern + r"(?=\s--|\s*$)",
        flags,
    )
    if pattern.search(command_line):
        return True
    if os.name != "nt":
        try:
            tokens = shlex.split(command_line)
        except ValueError:
            tokens = None
        if tokens is not None:
            return any(tok == f"--user-data-dir={target}" for tok in tokens)
    return False


def _pid_command_lines(pids: list[int] | set[int] | tuple[int, ...]) -> list[str]:
    """Best-effort command lines for the given PIDs (empty when unavailable)."""
    targets: set[int] = set()
    for raw in pids or []:
        try:
            pid = int(raw)
        except (TypeError, ValueError):
            continue
        if pid > 0:
            targets.add(pid)
    if not targets:
        return []
    if os.name == "nt":
        pid_filter = " OR ".join(f"ProcessId = {pid}" for pid in sorted(targets))
        ps_script = (
            f"Get-CimInstance Win32_Process -Filter \"{pid_filter}\" | "
            "ForEach-Object { $_.CommandLine }"
        )
        try:
            proc = subprocess.run(
                ["powershell.exe", "-NoProfile", "-NonInteractive", "-WindowStyle", "Hidden", "-Command", ps_script],
                capture_output=True,
                text=True,
                timeout=6,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000),
            )
            return [line.strip() for line in (proc.stdout or "").splitlines() if line.strip()]
        except Exception:
            return []
    lines: list[str] = []
    proc_root = Path("/proc")
    if proc_root.is_dir():
        for pid in sorted(targets):
            try:
                raw = (proc_root / str(pid) / "cmdline").read_bytes()
            except OSError:
                continue
            if not raw:
                continue
            parts = [part.decode("utf-8", "ignore") for part in raw.split(b"\x00") if part]
            if parts:
                lines.append(" ".join(parts))
    if lines:
        return lines
    try:
        pid_list = ",".join(str(pid) for pid in sorted(targets))
        proc = subprocess.run(
            ["ps", "-p", pid_list, "-o", "command="],
            capture_output=True,
            text=True,
            timeout=5,
        )
        return [line.strip() for line in (proc.stdout or "").splitlines() if line.strip()]
    except Exception:
        return []


def _normalize_path_for_match(value: str) -> str:
    """Normalize a filesystem path for tolerant command-line comparisons."""
    text = str(value or "").strip().strip('"').strip("'")
    if not text:
        return ""
    text = text.replace("\\", "/")
    try:
        text = os.path.normpath(text)
    except Exception:
        pass
    return text.replace("\\", "/").casefold()


def _command_line_is_cft(command_line: str, *, cft_binary: str = "") -> bool:
    """Whether the process executable is Chrome for Testing (or the installed CfT path)."""
    text = str(command_line or "").strip()
    if not text:
        return False
    lowered = text.lower()
    if "chrome for testing" in lowered or "chrome-for-testing" in lowered:
        return True
    needle = str(cft_binary or "").strip().lower()
    return bool(needle and needle in lowered)


_LOAD_EXTENSION_ARG_RE = re.compile(
    r"--load-extension(?:=|\s+)(.+?)(?=\s--|\s*$)", re.IGNORECASE
)
_DEBUG_PORT_ARG_RE = re.compile(
    r"(?:^|\s)[\"']?--remote-debugging-port(?:=|\s+)[\"']?(\d+)[\"']?(?=\s|$)",
    re.IGNORECASE,
)
_HEADLESS_ARG_RE = re.compile(r"(?:^|\s)--headless(?:=[^\s]+)?(?=\s|$)", re.IGNORECASE)


def _command_line_load_extension_values(command_line: str) -> list[str]:
    """Extract raw values passed to --load-extension switches."""
    values: list[str] = []
    for match in _LOAD_EXTENSION_ARG_RE.finditer(str(command_line or "")):
        raw = match.group(1).strip()
        if len(raw) >= 2 and raw[0] == raw[-1] and raw[0] in "\"'":
            raw = raw[1:-1].strip()
        if raw:
            values.append(raw)
    return values


def _command_line_loads_extension_dir(
    command_line: str,
    extension_dir: Path | str | None,
) -> bool:
    """Whether --load-extension points at the existing target unpacked extension directory."""
    if extension_dir is None:
        return False
    try:
        ext_path = Path(extension_dir)
        if not ext_path.is_dir():
            return False
    except OSError:
        return False
    targets: set[str] = set()
    for candidate in (str(ext_path), os.path.realpath(ext_path)):
        normalized = _normalize_path_for_match(candidate)
        if normalized:
            targets.add(normalized)
    if not targets:
        return False
    text = str(command_line or "")
    if not text:
        return False
    # Direct scan tolerates macOS ``ps`` output, which leaves spaces in argv values unquoted.
    lowered = text.replace("\\", "/").casefold()
    for target in targets:
        start = 0
        while True:
            idx = lowered.find(target, start)
            if idx < 0:
                break
            before = lowered[:idx]
            after = lowered[idx + len(target):]
            prefix_ok = any(
                before.endswith(prefix)
                for prefix in (
                    "--load-extension=",
                    "--load-extension=\"",
                    "--load-extension='",
                    "--load-extension ",
                )
            ) or bool(re.search(r"--load-extension=[^,]*,\s*[\"']?$", before))
            boundary_ok = (
                not after
                or after[0] in "\"', \t\r\n "
                or after.startswith("--")
            )
            if prefix_ok and boundary_ok:
                return True
            start = idx + 1
    # Structured extraction also handles comma-separated extension lists.
    for raw in _command_line_load_extension_values(text):
        for part in raw.split(","):
            candidate = part.strip().strip('"').strip("'")
            if candidate and _normalize_path_for_match(candidate) in targets:
                return True
    return False


def _running_process_is_headless(
    pids: list[int] | set[int] | tuple[int, ...], profile_dir: Path | None = None
) -> bool | None:
    """Inspect main-browser argv; return None when process arguments are unavailable."""
    found = False
    for line in _pid_command_lines(pids):
        text = str(line or "")
        if not text or "--type=" in text.lower() or not _is_managed_browser_cmdline(text):
            continue
        if profile_dir is not None and not _command_line_has_exact_profile_arg(text, profile_dir):
            continue
        found = True
        if _HEADLESS_ARG_RE.search(text):
            return True
    return False if found else None


def _running_process_uses_cft(
    pids: list[int] | set[int] | tuple[int, ...],
    *,
    cft_binary: str = "",
    extension_dir: Path | str | None = None,
) -> bool:
    """Whether any running PID is CfT that auto-loads the target bridge extension."""
    lines = _pid_command_lines(pids)
    if not lines:
        return False
    for line in lines:
        if _command_line_is_cft(line, cft_binary=cft_binary) and _command_line_loads_extension_dir(
            line, extension_dir
        ):
            return True
    return False


def _win_find_profile_pids(profile_dir: Path) -> list[int]:
    """Return main browser process PIDs (without --type=) running with this --user-data-dir on Windows."""
    if os.name != "nt":
        return []
    ps_script = (
        "Get-CimInstance Win32_Process | Where-Object { "
        "$_.CommandLine -and $_.CommandLine.Contains('--user-data-dir=') -and "
        "(-not $_.CommandLine.ToLower().Contains('--type=')) "
        "} | ForEach-Object { \"$($_.ProcessId)`t$($_.CommandLine)\" }"
    )
    try:
        proc = subprocess.run(
            ["powershell.exe", "-NoProfile", "-NonInteractive", "-WindowStyle", "Hidden", "-Command", ps_script],
            capture_output=True,
            text=True,
            timeout=6,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000),
        )
        pids: list[int] = []
        for line in (proc.stdout or "").splitlines():
            s = line.strip()
            if not s:
                continue
            if "\t" in s:
                pid_part, command_line = s.split("\t", 1)
                if "--type=" in command_line.lower():
                    continue
                if not _is_managed_browser_cmdline(command_line):
                    continue
                if pid_part.strip().isdigit() and _command_line_has_exact_profile_arg(command_line, profile_dir):
                    pids.append(int(pid_part.strip()))
            elif s.isdigit():
                # 兼容只输出 PID 的旧格式/测试桩（PowerShell 侧已按 --user-data-dir 预筛选）
                pids.append(int(s))
        return pids
    except Exception:
        return []


def _proc_find_profile_pids(profile_dir: Path, proc_root: str = "/proc") -> list[int] | None:
    """Linux: read ``/proc/<pid>/cmdline`` argv tokens for an exact ``--user-data-dir=`` match."""
    root = Path(proc_root)
    if not root.is_dir():
        return None
    try:
        entries = os.listdir(root)
    except OSError:
        return None
    target_arg = f"--user-data-dir={profile_dir}"
    pids: list[int] = []
    for entry in entries:
        if not str(entry).isdigit():
            continue
        try:
            raw = (root / str(entry) / "cmdline").read_bytes()
        except OSError:
            continue
        if not raw:
            continue
        args = [part.decode("utf-8", "ignore") for part in raw.split(b"\x00") if part]
        if not args:
            continue
        if not _is_managed_browser_executable(args[0]):
            continue
        if any(arg.lower().startswith("--type=") for arg in args):
            continue
        if any(arg == target_arg for arg in args):
            pids.append(int(entry))
    return pids


def _posix_find_profile_pids(profile_dir: Path) -> list[int]:
    if os.name == "nt":
        return []
    proc_pids = _proc_find_profile_pids(profile_dir)
    if proc_pids is not None:
        return proc_pids
    try:
        proc = subprocess.run(["ps", "-axo", "pid=,args="], capture_output=True, text=True, timeout=5)
        pids: list[int] = []
        for line in (proc.stdout or "").splitlines():
            s = line.strip()
            if not s:
                continue
            parts = s.split(None, 1)
            if len(parts) != 2 or not parts[0].isdigit():
                continue
            command_line = parts[1]
            if "--type=" in command_line.lower():
                continue
            if not _is_managed_browser_cmdline(command_line):
                continue
            if _command_line_has_exact_profile_arg(command_line, profile_dir):
                pids.append(int(parts[0]))
        return pids
    except Exception:
        return []


def _pid_is_zombie(pid: int) -> bool:
    if pid <= 0 or os.name == "nt":
        return False
    proc_stat = Path(f"/proc/{int(pid)}/stat")
    if proc_stat.is_file():
        try:
            text = proc_stat.read_text(encoding="utf-8", errors="ignore")
            idx = text.rfind(")")
            if idx >= 0:
                state = text[idx + 2:idx + 3]
                return state in ("Z", "X", "x")
        except OSError:
            return False
    try:
        proc = subprocess.run(
            ["ps", "-o", "stat=", "-p", str(int(pid))],
            capture_output=True,
            text=True,
            timeout=2,
        )
        stat = (proc.stdout or "").strip()
        return bool(stat) and stat[0].upper() == "Z"
    except Exception:
        return False


def _is_pid_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    if os.name == "nt":
        try:
            kernel32 = ctypes.windll.kernel32
            kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
            kernel32.OpenProcess.restype = wintypes.HANDLE
            kernel32.GetExitCodeProcess.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
            kernel32.GetExitCodeProcess.restype = wintypes.BOOL
            kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
            kernel32.CloseHandle.restype = wintypes.BOOL
            PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
            STILL_ACTIVE = 259
            handle = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, int(pid))
            if not handle:
                return False
            try:
                code = wintypes.DWORD()
                if kernel32.GetExitCodeProcess(handle, ctypes.byref(code)):
                    return code.value == STILL_ACTIVE
                return False
            finally:
                kernel32.CloseHandle(handle)
        except Exception:
            return False
    try:
        os.kill(pid, 0)
    except OSError:
        return False
    if _pid_is_zombie(pid):
        return False
    return True


def _configure_user32():
    user32 = ctypes.windll.user32
    user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
    user32.GetWindowThreadProcessId.restype = wintypes.DWORD
    user32.GetWindow.argtypes = [wintypes.HWND, wintypes.UINT]
    user32.GetWindow.restype = wintypes.HWND
    user32.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    user32.GetClassNameW.restype = ctypes.c_int
    user32.GetWindowTextLengthW.argtypes = [wintypes.HWND]
    user32.GetWindowTextLengthW.restype = ctypes.c_int
    user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
    user32.ShowWindow.restype = wintypes.BOOL
    user32.SetForegroundWindow.argtypes = [wintypes.HWND]
    user32.SetForegroundWindow.restype = wintypes.BOOL
    user32.IsWindowVisible.argtypes = [wintypes.HWND]
    user32.IsWindowVisible.restype = wintypes.BOOL
    user32.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
    user32.PostMessageW.restype = wintypes.BOOL
    user32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
    user32.GetWindowRect.restype = wintypes.BOOL
    user32.SetWindowPos.argtypes = [
        wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, wintypes.UINT
    ]
    user32.SetWindowPos.restype = wintypes.BOOL
    user32.SetLayeredWindowAttributes.argtypes = [wintypes.HWND, wintypes.COLORREF, ctypes.c_ubyte, wintypes.DWORD]
    user32.SetLayeredWindowAttributes.restype = wintypes.BOOL
    if hasattr(user32, "GetWindowLongPtrW"):
        user32.GetWindowLongPtrW.argtypes = [wintypes.HWND, ctypes.c_int]
        user32.GetWindowLongPtrW.restype = ctypes.c_ssize_t
        user32.SetWindowLongPtrW.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_ssize_t]
        user32.SetWindowLongPtrW.restype = ctypes.c_ssize_t
    else:
        user32.GetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int]
        user32.GetWindowLongW.restype = ctypes.c_long
        user32.SetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_long]
        user32.SetWindowLongW.restype = ctypes.c_long
    return user32


def _win_get_exstyle(user32: Any, hwnd: int) -> int:
    fn = getattr(user32, "GetWindowLongPtrW", None) or user32.GetWindowLongW
    return int(fn(hwnd, GWL_EXSTYLE))


def _win_set_exstyle(user32: Any, hwnd: int, style: int) -> None:
    fn = getattr(user32, "SetWindowLongPtrW", None) or user32.SetWindowLongW
    fn(hwnd, GWL_EXSTYLE, style)


def _win_is_hwnd_cloaked(user32: Any, hwnd: int) -> bool:
    try:
        ex = _win_get_exstyle(user32, hwnd)
        if ex & WS_EX_TOOLWINDOW:
            return True
        rect = wintypes.RECT()
        if user32.GetWindowRect(hwnd, ctypes.byref(rect)):
            if rect.left <= -10000 or rect.top <= -10000:
                return True
    except Exception:
        pass
    return False


def _win_enum_browser_hwnds(pids: set[int]) -> list[int]:
    """Find top-level Chromium/Edge browser window handles (Chrome_WidgetWin_1) owned by any PID in `pids`."""
    if os.name != "nt" or not pids:
        return []
    user32 = _configure_user32()
    WNDENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    found: list[int] = []

    def _cb(hwnd: int, _lparam: int) -> bool:
        pid = wintypes.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        if pid.value not in pids:
            return True
        if user32.GetWindow(hwnd, GW_OWNER):
            return True
        cls_buf = ctypes.create_unicode_buffer(128)
        user32.GetClassNameW(hwnd, cls_buf, 128)
        if cls_buf.value != "Chrome_WidgetWin_1":
            return True
        if user32.GetWindowTextLengthW(hwnd) <= 0:
            return True
        found.append(int(hwnd))
        return True

    try:
        user32.EnumWindows(WNDENUMPROC(_cb), 0)
    except Exception:
        return []
    return found


def _win_set_windows_visible(pids: set[int], visible: bool) -> int:
    """Show or stealth-hide all top-level browser windows for `pids` via Win32 APIs.

    When hiding, we triple-cloak the window (WS_EX_TOOLWINDOW + WS_EX_NOACTIVATE + WS_EX_LAYERED
    alpha=0 + off-screen position -32000,-32000 + SW_HIDE) so even if Chromium internally calls
    ShowWindow(SW_SHOWNOACTIVATE) during `chrome.tabs.create()`, the window NEVER pops up on
    screen, never enters the taskbar/Alt+Tab, and never steals focus.
    """
    if os.name != "nt" or not pids:
        return 0
    hwnds = _win_enum_browser_hwnds(pids)
    if not hwnds:
        return 0
    user32 = _configure_user32()
    count = 0
    for hwnd in hwnds:
        try:
            ex = _win_get_exstyle(user32, hwnd)
            if visible:
                new_ex = (ex & ~(WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE | WS_EX_LAYERED)) | WS_EX_APPWINDOW
                if ex & WS_EX_LAYERED:
                    user32.SetLayeredWindowAttributes(hwnd, 0, 255, LWA_ALPHA)
                _win_set_exstyle(user32, hwnd, new_ex)
                x, y, w, h = _SAVED_WIN_RECTS.pop(hwnd, (120, 80, 1120, 760))
                user32.SetWindowPos(hwnd, 0, x, y, w, h, SWP_NOZORDER | SWP_FRAMECHANGED)
                user32.ShowWindow(hwnd, SW_RESTORE)
                user32.ShowWindow(hwnd, SW_SHOW)
                user32.SetForegroundWindow(hwnd)
            else:
                rect = wintypes.RECT()
                if user32.GetWindowRect(hwnd, ctypes.byref(rect)):
                    w = rect.right - rect.left
                    h = rect.bottom - rect.top
                    if rect.left > -10000 and rect.top > -10000 and w >= 300 and h >= 200:
                        _SAVED_WIN_RECTS[hwnd] = (rect.left, rect.top, w, h)
                new_ex = (ex & ~WS_EX_APPWINDOW) | WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE | WS_EX_LAYERED
                _win_set_exstyle(user32, hwnd, new_ex)
                user32.SetLayeredWindowAttributes(hwnd, 0, 0, LWA_ALPHA)
                user32.SetWindowPos(
                    hwnd, 0, CLOAK_POS, CLOAK_POS, 1120, 760,
                    SWP_NOZORDER | SWP_NOACTIVATE | SWP_FRAMECHANGED,
                )
                user32.ShowWindow(hwnd, SW_HIDE)
            count += 1
        except Exception:
            pass
    return count


def _win_any_window_visible(pids: set[int]) -> bool:
    if os.name != "nt" or not pids:
        return False
    hwnds = _win_enum_browser_hwnds(pids)
    if not hwnds:
        return False
    user32 = _configure_user32()
    return any(bool(user32.IsWindowVisible(h)) and not _win_is_hwnd_cloaked(user32, h) for h in hwnds)


def _win_graceful_close(pids: set[int]) -> int:
    """Send WM_CLOSE to top-level Chromium windows so session cookies flush cleanly to disk."""
    if os.name != "nt" or not pids:
        return 0
    hwnds = _win_enum_browser_hwnds(pids)
    user32 = _configure_user32()
    sent = 0
    for hwnd in hwnds:
        try:
            user32.PostMessageW(hwnd, WM_CLOSE, 0, 0)
            sent += 1
        except Exception:
            pass
    return sent


def _win_profile_memory_mb(profile_dir: Path) -> float | None:
    """Estimate total working set (MB) of all processes using this dedicated profile on Windows."""
    if os.name != "nt":
        return None
    ps_needle = str(profile_dir).lower().replace("'", "''")
    ps_script = (
        f"$n = '{ps_needle}'; "
        "$m = (Get-CimInstance Win32_Process | Where-Object { "
        "$_.CommandLine -and $_.CommandLine.ToLower().Contains($n) "
        "} | Measure-Object -Property WorkingSetSize -Sum).Sum; "
        "if ($m) { [math]::Round($m / 1MB, 1) }"
    )
    try:
        proc = subprocess.run(
            ["powershell.exe", "-NoProfile", "-NonInteractive", "-WindowStyle", "Hidden", "-Command", ps_script],
            capture_output=True,
            text=True,
            timeout=5,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000),
        )
        raw = (proc.stdout or "").strip()
        return float(raw) if raw else None
    except Exception:
        return None


class ManagedBrowserManager:
    """Process & window lifecycle manager for the dedicated background browser."""

    VAULT_RESTORE_RETRY_DELAY = 1.5

    def __init__(self, role: str = "shop") -> None:
        self.role = _normalize_role(role)
        self._lock = threading.RLock()
        self._status_cache_lock = threading.Lock()
        self._status_cache: dict[tuple[str, bool], tuple[float, dict[str, Any]]] = {}
        self._last_stable_snapshot: dict[str, dict[str, Any]] = {}
        self._last_known_config: dict[str, dict[str, Any]] = {}
        self._cache_gen: int = 0
        self._refresh_inflight: set[tuple[str, bool]] = set()
        self._busy_op: str = ""
        self._proc: subprocess.Popen | None = None
        self._tracked_pid: int | None = None
        self._tracked_profile: Path | None = None
        self._debug_port: int | None = None
        self._debug_port_pid: int | None = None
        self._visible: bool = False
        self._last_activity: float = 0.0
        self._last_error: str = ""
        self._started_at: str = ""
        self._vault_restored_pid: int | None = None

    def _profile_dir(self, db_path: Path = DEFAULT_DB) -> Path:
        return get_profile_dir(db_path, role=self.role)

    def _config(self, db_path: Path = DEFAULT_DB) -> dict[str, Any]:
        return get_browser_config(db_path, role=self.role)

    def _resolve_binary(
        self,
        cfg: dict[str, Any],
        *,
        detected: list[dict[str, str]] | None = None,
        db_path: Path = DEFAULT_DB,
        cft_info: dict[str, Any] | None = None,
    ) -> tuple[str, str]:
        bid, binary = resolve_browser_binary(
            cfg, detected=detected, db_path=db_path, role=self.role, cft_info=cft_info
        )
        if (
            not binary
            and self.role == "buyer"
            and str(cfg.get("browser") or "").strip().lower() in ("auto", "chrome", "edge")
        ):
            # 买家优先使用配置的 Chrome/Edge；该浏览器未安装时回退到其它已安装 Chromium。
            bid, binary = resolve_browser_binary(
                {**cfg, "browser": "auto"},
                detected=detected,
                db_path=db_path,
                role=self.role,
                cft_info=cft_info,
            )
        return bid, binary

    def _vault_instance_id(self, db_path: Path, instance_id: str = "") -> str:
        """Resolve the bridge instance id used for vault snapshot save/restore.

        An explicit id is accepted only when it is a safe token and (when the current
        Profile already has a binding/detected instance) belongs to this Profile.
        """
        raw_explicit = str(instance_id or "").strip()
        inst = _normalize_instance_token(instance_id)
        if raw_explicit and not inst:
            return ""
        bound = ""
        try:
            bound = _normalize_instance_token(self._config(db_path).get("bind_instance"))
        except Exception:
            bound = ""
        detected = ""
        try:
            detected = _normalize_instance_token(detect_profile_instance_id(self._profile_dir(db_path)))
        except Exception:
            detected = ""
        known = {candidate for candidate in (bound, detected) if candidate}
        if inst:
            if not known or inst not in known:
                _LOGGER.warning("拒绝使用无法确认归属当前 Profile 的取数桥实例编号：%s", inst)
                return ""
            return inst
        return bound or detected

    def _running_pid(self, profile_dir: Path, res: dict[str, Any] | None = None) -> int | None:
        """Return the currently running browser PID for this profile (best effort)."""
        if isinstance(res, dict):
            try:
                pid = int(res.get("pid") or 0)
                if pid > 0:
                    return pid
            except (TypeError, ValueError):
                pass
        if self._tracked_pid and self._tracked_profile == profile_dir:
            try:
                pid = int(self._tracked_pid)
                if pid > 0:
                    return pid
            except (TypeError, ValueError):
                pass
        try:
            pids = self._active_pids(profile_dir)
        except Exception:
            pids = []
        for raw in pids or []:
            try:
                pid = int(raw)
            except (TypeError, ValueError):
                continue
            if pid > 0:
                return pid
        return None

    def _attempt_vault_restore(self, db_path: Path, *, instance_id: str = "") -> bool:
        try:
            res = self.restore_vault_snapshot(db_path, instance_id=instance_id)
            return bool(isinstance(res, dict) and res.get("ok"))
        except Exception:
            _LOGGER.warning("回灌取数桥会话 Cookie 快照失败（已忽略）", exc_info=True)
            return False

    def _restore_vault_for_pid(
        self,
        db_path: Path,
        *,
        current_pid: int | None,
        instance_id: str = "",
        retry: bool = False,
    ) -> bool:
        """Restore the vault for ``current_pid``; only mark success when ``ok=True``.

        A failed attempt leaves ``_vault_restored_pid`` unchanged so the same PID can be
        retried by later collection checks. With ``retry=True`` a failed first attempt is
        retried once after a short delay (e.g. cold-woken bridge WebSocket not yet ready).
        """
        if not current_pid:
            return False
        if self._attempt_vault_restore(db_path, instance_id=instance_id):
            self._vault_restored_pid = int(current_pid)
            return True
        if retry:
            try:
                time.sleep(max(0.0, float(self.VAULT_RESTORE_RETRY_DELAY)))
            except Exception:
                pass
            if self._attempt_vault_restore(db_path, instance_id=instance_id):
                self._vault_restored_pid = int(current_pid)
                return True
        return False

    def _confirm_restore_instance_id(
        self,
        db_path: Path,
        profile_dir: Path,
        instance_id: str = "",
        *,
        wait: bool = False,
    ) -> str:
        """Confirm the bridge instance id is recognized before restoring a vault snapshot."""
        inst = _normalize_instance_token(instance_id)
        if inst:
            # 已识别到实例时仍校验其属于当前 Profile 的绑定/识别实例。
            return self._vault_instance_id(db_path, inst)
        inst = self._vault_instance_id(db_path)
        if inst or not wait:
            return inst
        try:
            time.sleep(max(0.0, float(self.VAULT_RESTORE_RETRY_DELAY)))
        except Exception:
            pass
        try:
            inst = _normalize_instance_token(
                self._maybe_persist_instance_binding(db_path, profile_dir)
            )
        except Exception:
            inst = ""
        return inst or self._vault_instance_id(db_path)

    def _best_effort_save_vault(self, db_path: Path, *, instance_id: str | None = None) -> bool:
        """Save the session cookie snapshot without ever blocking the caller's lifecycle flow."""
        try:
            if instance_id is None:
                res = self.save_vault_snapshot(db_path)
            else:
                res = self.save_vault_snapshot(db_path, instance_id=instance_id)
            return bool(isinstance(res, dict) and res.get("ok"))
        except Exception:
            _LOGGER.warning("保存取数桥会话 Cookie 快照异常（已忽略）", exc_info=True)
            return False

    def save_vault_snapshot(
        self,
        db_path: Path,
        *,
        instance_id: str = "",
        slot_name: str = "",
    ) -> dict[str, Any]:
        """Archive the browser's session cookies (incl. persistent=0) into extension storage."""
        if self.role == "buyer":
            # 买家淘宝 Cookie 为持久化 Cookie（--use-mock-keychain 跨重启保留），
            # 无需也不应使用固定槽位覆盖，避免用户换买家号时被旧槽位顶掉。
            return {"ok": False, "skipped": True, "reason": "buyer_uses_persistent_cookies"}
        slot = str(slot_name or "").strip() or f"miao_{self.role}_managed"
        if not _VAULT_ACCOUNT_RE.fullmatch(slot):
            _LOGGER.warning("拒绝保存取数桥会话 Cookie 快照：非法的快照名 %s", slot[:80])
            return {"ok": False, "error": "会话 Cookie 快照名不合法"}
        inst = self._vault_instance_id(db_path, instance_id)
        if not inst:
            return {"ok": False, "skipped": True, "error": "未识别到有效的取数桥实例编号"}
        try:
            running = bool(self.is_running(db_path))
        except Exception:
            running = False
        if not running:
            return {"ok": False, "skipped": True, "error": "专用浏览器当前未运行"}
        try:
            rc, output = _run_bridge_account_cmd(inst, ["save", slot], timeout=20)
        except Exception as exc:
            _LOGGER.warning(
                "保存取数桥会话 Cookie 快照失败：instance=%s slot=%s error=%s",
                inst, slot, exc,
            )
            return {"ok": False, "error": str(exc) or "保存会话 Cookie 快照失败"}
        if rc != 0:
            detail = str(output or "").strip()
            _LOGGER.warning(
                "保存取数桥会话 Cookie 快照失败：instance=%s slot=%s rc=%s detail=%s",
                inst, slot, rc, detail[:300],
            )
            return {"ok": False, "rc": rc, "error": detail or f"保存会话 Cookie 快照失败（rc={rc}）"}
        try:
            save_browser_config(db_path, {"vault_account": slot}, role=self.role)
        except Exception as exc:
            _LOGGER.warning(
                "持久化取数桥会话 Cookie 快照名失败：slot=%s error=%s", slot, exc
            )
            return {"ok": False, "error": str(exc) or "保存会话 Cookie 快照配置失败"}
        return {"ok": True, "vault_account": slot}

    def restore_vault_snapshot(
        self,
        db_path: Path,
        *,
        instance_id: str = "",
    ) -> dict[str, Any]:
        """Restore the archived session cookies into a freshly woken headless browser."""
        if self.role == "buyer":
            return {"ok": False, "skipped": True, "reason": "buyer_uses_persistent_cookies"}
        try:
            cfg = self._config(db_path)
        except Exception as exc:
            _LOGGER.warning("读取会话 Cookie 快照配置失败：%s", exc)
            return {"ok": False, "error": str(exc) or "读取浏览器配置失败"}
        raw_vault = str(cfg.get("vault_account") or "").strip()
        if not raw_vault:
            return {"ok": False, "skipped": True}
        if not _VAULT_ACCOUNT_RE.fullmatch(raw_vault):
            _LOGGER.warning("拒绝回灌取数桥会话 Cookie 快照：非法的快照名 %s", raw_vault[:80])
            return {"ok": False, "error": "会话 Cookie 快照名不合法"}
        vault_account = raw_vault
        inst = self._vault_instance_id(db_path, instance_id)
        if not inst:
            _LOGGER.warning("回灌会话 Cookie 快照跳过：未识别到有效的取数桥实例编号")
            return {"ok": False, "skipped": True, "reason": "no_instance"}
        try:
            rc, output = _run_bridge_account_cmd(inst, ["use", vault_account], timeout=30)
        except Exception as exc:
            _LOGGER.warning(
                "回灌取数桥会话 Cookie 快照失败：instance=%s slot=%s error=%s",
                inst, vault_account, exc,
            )
            return {"ok": False, "error": str(exc) or "回灌会话 Cookie 快照失败"}
        detail = str(output or "").strip()
        if rc != 0:
            _LOGGER.warning(
                "回灌取数桥会话 Cookie 快照失败：instance=%s slot=%s rc=%s detail=%s",
                inst, vault_account, rc, detail[:300],
            )
            return {"ok": False, "rc": rc, "error": detail or f"回灌会话 Cookie 快照失败（rc={rc}）"}
        return {"ok": True, "restored": True, "vault_account": vault_account}

    def _autofill_debug_port(self, profile_dir: Path) -> int:
        """Return a usable local DevTools port (>0) for the running browser, or 0."""
        return self._resolve_debug_port(profile_dir) or 0

    def _reset_autofill_cooldown(self, db_path: Path = DEFAULT_DB) -> None:
        """Clear the secondary auto-login cooldown after a manual login/hide; never raises."""
        if autofill_recovery is None:
            return
        reset = getattr(autofill_recovery, "reset_cooldown", None)
        if not callable(reset):
            return
        try:
            reset(db_path, role=self.role)
        except Exception:
            _LOGGER.warning("清除二级掉登自动恢复冷却失败（已忽略）", exc_info=True)

    @session_operation(method=True)
    def attempt_autofill_relogin(
        self, db_path: Path = DEFAULT_DB, *, save_vault: bool = True,
    ) -> dict[str, Any]:
        """二级掉登自动恢复：通过 CDP 自动填充已保存账号密码重新登录。

        任何前置门控不满足时直接返回 ``skipped=True``，绝不发起 CDP 调用；任何异常
        都被吞掉并转为失败结果，绝不向调用方抛出未捕获异常。
        """
        if autofill_recovery is None:
            return {"ok": False, "skipped": True, "reason": "unavailable"}
        try:
            cfg = self._config(db_path)
        except Exception as exc:
            _LOGGER.warning("读取浏览器配置失败，跳过二级自动登录：%s", exc)
            return {"ok": False, "skipped": True, "reason": "config_error", "message": str(exc)}
        if not cfg.get("enabled") or not cfg.get("auto_relogin"):
            return {"ok": False, "skipped": True, "reason": "disabled"}
        try:
            bid, _binary = self._resolve_binary(cfg, db_path=db_path)
        except Exception:
            bid = ""
        if bid != "cft":
            return {"ok": False, "skipped": True, "reason": "not_cft"}
        try:
            running = bool(self.is_running(db_path))
        except Exception:
            running = False
        if not running:
            return {"ok": False, "skipped": True, "reason": "not_running"}
        try:
            profile_dir = self._profile_dir(db_path)
        except Exception:
            return {"ok": False, "skipped": True, "reason": "profile_error"}
        port = self._autofill_debug_port(profile_dir)
        if port <= 0:
            return {"ok": False, "skipped": True, "reason": "no_debug_port"}
        try:
            res = autofill_recovery.attempt_cdp_autofill_login(
                port, db_path=db_path, role=self.role
            )
        except Exception as exc:
            _LOGGER.warning("二级自动填充登录异常（已忽略）：%s", exc, exc_info=True)
            return {
                "ok": False,
                "reason": "error",
                "message": str(exc) or "二级自动填充登录异常",
            }
        if not isinstance(res, dict):
            res = {"ok": bool(res)}
        if not res.get("ok"):
            if str(res.get("reason") or "") == "challenge":
                self._last_error = str(
                    res.get("message")
                    or "检测到滑块或安全验证，请打开登录窗手动完成验证"
                )
            return res
        save_res: dict[str, Any] = {"ok": False}
        if save_vault:
            try:
                raw_save = self.save_vault_snapshot(db_path)
                if isinstance(raw_save, dict):
                    save_res = raw_save
            except Exception as exc:
                _LOGGER.warning(
                    "二级自动登录成功后刷新会话 Cookie 快照失败（已忽略）：%s", exc
                )
        try:
            current_pid = self._running_pid(profile_dir)
        except Exception:
            current_pid = None
        if current_pid:
            self._vault_restored_pid = int(current_pid)
        self._last_error = ""
        return {**res, "vault_saved": bool(save_res.get("ok"))}

    def _maybe_autofill_relogin_for_collection(
        self,
        db_path: Path,
        cfg: dict[str, Any],
        bid: str,
        *,
        vault_restore_failed: bool,
        recover_login: bool,
    ) -> dict[str, Any] | None:
        """Secondary auto-login trigger for ensure_ready_for_collection.

        Only fires when auto_relogin is enabled for a CfT browser and either the primary
        vault restore failed (with vault_account configured) or the caller explicitly
        asked to recover a dropped login (recover_login=True).
        """
        if not cfg.get("auto_relogin"):
            return None
        if bid != "cft":
            return None
        if not recover_login and not vault_restore_failed:
            return None
        try:
            return self.attempt_autofill_relogin(db_path)
        except Exception:
            _LOGGER.warning("触发二级掉登自动恢复失败（已忽略）", exc_info=True)
            return None

    def _current_mode_visible(self, profile_dir: Path) -> bool:
        """Whether the running process for this profile was launched as a visible window."""
        if self._tracked_profile == profile_dir and self._proc is not None:
            try:
                if self._proc.poll() is None:
                    return bool(self._visible)
            except Exception:
                pass
        state = self._load_persisted_state(profile_dir)
        if "visible" in state:
            return bool(state.get("visible"))
        return bool(self._visible)

    def _buyer_conflict_error(self) -> str:
        return (
            "买家托管浏览器实例与店铺实例冲突，已拒绝使用；"
            "请为买家浏览器单独加载取数桥插件并重新登录买家账号。"
        )

    def _buyer_conflict_error_for(self, db_path: Path, instance_id: str) -> str:
        if self.role != "buyer":
            return ""
        if is_buyer_instance_conflict(db_path, instance_id):
            return self._buyer_conflict_error()
        return ""

    def _buyer_conflict_for_candidates(
        self,
        db_path: Path,
        *,
        cfg: dict[str, Any] | None = None,
        profile_dir: Path | None = None,
        extra: tuple[object, ...] = (),
    ) -> str:
        if self.role != "buyer":
            return ""
        candidates: list[object] = list(extra)
        if cfg is not None:
            candidates.append(cfg.get("bind_instance"))
        if profile_dir is not None:
            candidates.append(detect_profile_instance_id(profile_dir))
        for candidate in candidates:
            conflict_error = self._buyer_conflict_error_for(db_path, str(candidate or ""))
            if conflict_error:
                return conflict_error
        return ""

    def _safe_status(self, db_path: Path = DEFAULT_DB) -> dict[str, Any]:
        try:
            return self.get_status(db_path)
        except Exception as exc:
            return {"role": self.role, "error": str(exc)}

    def _load_persisted_state(self, profile_dir: Path) -> dict[str, Any]:
        sf = _state_file(profile_dir)
        if not sf.is_file():
            return {}
        try:
            data = json.loads(sf.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
        except (OSError, ValueError, TypeError):
            return {}

    def _load_persisted_pid(self, profile_dir: Path) -> int | None:
        data = self._load_persisted_state(profile_dir)
        try:
            pid = int(data.get("pid") or 0)
            return pid if pid > 0 else None
        except (ValueError, TypeError):
            return None

    def _debug_port_from_process(self, profile_dir: Path, pid: int) -> int | None:
        """Recover a fixed port only from this verified shop browser's own argv."""
        if self.role != "shop":
            return None
        try:
            target_pid = int(pid)
        except (TypeError, ValueError):
            return None
        if target_pid <= 0:
            return None
        try:
            lines = _pid_command_lines([target_pid])
        except Exception:
            return None
        raw_ports: list[str] = []
        for line in lines:
            text = str(line or "")
            if not text or "--type=" in text.lower():
                continue
            if not _is_managed_browser_cmdline(text):
                continue
            if not _command_line_has_exact_profile_arg(text, profile_dir):
                continue
            raw_ports.extend(_DEBUG_PORT_ARG_RE.findall(text))
        if len(raw_ports) != 1:
            return None
        try:
            port = int(raw_ports[0])
        except (TypeError, ValueError):
            return None
        return _valid_debug_port(port)

    def _recover_debug_port(
        self, profile_dir: Path, state_pid: int | None = None
    ) -> int | None:
        if self.role != "shop":
            return None
        pids: list[int] = []
        if self._tracked_profile == profile_dir and self._tracked_pid is not None:
            pids = [self._tracked_pid]
        elif state_pid is not None:
            pids = [state_pid]
        else:
            try:
                pids = self._active_pids(profile_dir)
            except Exception:
                pids = []
        ports: set[int] = set()
        for pid in pids:
            port = self._debug_port_from_process(profile_dir, pid)
            if port is not None:
                ports.add(port)
        if len(ports) == 1:
            return next(iter(ports))
        return None

    def _owned_active_pids(
        self,
        profile_dir: Path,
        pids: list[int] | tuple[int, ...] | None = None,
    ) -> list[int]:
        if pids is None:
            try:
                raw_pids = self._active_pids(profile_dir)
            except Exception:
                raw_pids = []
        else:
            raw_pids = pids
        result: list[int] = []
        for raw in raw_pids or []:
            if isinstance(raw, bool):
                continue
            try:
                pid = int(raw)
            except (TypeError, ValueError):
                continue
            if pid > 0 and pid not in result:
                result.append(pid)
        return result

    def _forget_debug_port(self, profile_dir: Path) -> None:
        if self._tracked_profile in (None, profile_dir):
            self._debug_port = None
            self._debug_port_pid = None

    def _resolve_debug_port(
        self,
        profile_dir: Path,
        pids: list[int] | tuple[int, ...] | None = None,
    ) -> int | None:
        """Resolve a port only from evidence owned by a live managed process.

        DevToolsActivePort has no PID attribution and can outlive the process
        that wrote it, so it is never trusted here.  A cached port must be
        pinned to an active PID, and a persisted pair must match an active PID.
        """
        active_pids = self._owned_active_pids(profile_dir, pids)
        active_set = set(active_pids)
        data = self._load_persisted_state(profile_dir)
        state_pid = _persisted_state_pid(data)
        state_port = _valid_debug_port(data.get("debug_port"))

        # The live process's own launch arguments are the strongest evidence.
        probe_pids = list(active_pids)
        if not probe_pids:
            if state_pid is not None:
                probe_pids.append(state_pid)
            if (
                self._tracked_profile == profile_dir
                and self._tracked_pid is not None
                and self._tracked_pid not in probe_pids
            ):
                probe_pids.append(self._tracked_pid)
        process_ports: list[tuple[int, int]] = []
        if self.role == "shop":
            for pid in probe_pids:
                port = self._debug_port_from_process(profile_dir, pid)
                if port is not None:
                    process_ports.append((pid, port))
        unique_ports = {port for _, port in process_ports}
        if len(unique_ports) > 1:
            self._forget_debug_port(profile_dir)
            return None
        if len(unique_ports) == 1:
            pid, port = process_ports[0]
            self._debug_port = port
            self._debug_port_pid = pid
            return port

        # A persisted port is usable only when its PID is currently active.
        if state_pid is not None and state_pid in active_set:
            if state_port is not None:
                self._debug_port = state_port
                self._debug_port_pid = state_pid
                return state_port
            # Current PID state explicitly has no valid port; never revive a cache.
            self._forget_debug_port(profile_dir)
            return None

        # A cached port is usable only when explicitly pinned to an active PID
        # and the persisted state does not point at a different/old PID.
        cached = _valid_debug_port(self._debug_port)
        if (
            cached is not None
            and state_pid is None
            and self._tracked_profile == profile_dir
            and self._debug_port_pid in active_set
            and (self._tracked_pid is None or self._tracked_pid in active_set)
        ):
            return cached

        self._forget_debug_port(profile_dir)
        return None

    def _save_persisted_state(
        self,
        profile_dir: Path,
        pid: int | None,
        visible: bool,
        debug_port: int | None = None,
    ) -> None:
        sf = _state_file(profile_dir)
        try:
            profile_dir.mkdir(parents=True, exist_ok=True)
            if pid is None:
                sf.unlink(missing_ok=True)
                if self._tracked_profile in (None, profile_dir):
                    self._tracked_pid = None
                    self._debug_port = None
                    self._debug_port_pid = None
                return
            if isinstance(pid, bool):
                return
            try:
                pid_int = int(pid)
            except (TypeError, ValueError):
                return
            if pid_int <= 0:
                return
            if debug_port is not None:
                port_val = _valid_debug_port(debug_port) or 0
            else:
                previous = self._load_persisted_state(profile_dir)
                previous_pid = _persisted_state_pid(previous)
                previous_port = (
                    _valid_debug_port(previous.get("debug_port"))
                    if previous_pid == pid_int
                    else None
                )
                pinned = (
                    _valid_debug_port(self._debug_port)
                    if self._tracked_profile == profile_dir
                    and self._tracked_pid in (None, pid_int)
                    and self._debug_port_pid == pid_int
                    else None
                )
                preserved = previous_port
                if (
                    previous_port is not None
                    and pinned is not None
                    and pinned != previous_port
                ):
                    # A port resolved from this PID's own argv overrides stale state.
                    preserved = pinned
                if preserved is None and self.role == "shop":
                    preserved = self._debug_port_from_process(profile_dir, pid_int)
                if (
                    preserved is None
                    and previous_pid is None
                    and pinned is not None
                ):
                    preserved = pinned
                port_val = preserved or 0
            if self._tracked_profile in (None, profile_dir):
                self._debug_port = port_val or None
                self._debug_port_pid = pid_int if port_val else None
            sf.write_text(
                json.dumps(
                    {
                        "pid": pid_int,
                        "visible": visible,
                        "debug_port": port_val,
                        "updated_at": datetime.now(CN).isoformat(timespec="seconds"),
                    },
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )
        except (OSError, TypeError, ValueError):
            pass

    def _active_pids(self, profile_dir: Path) -> list[int]:
        pids: list[int] = []
        # 先 poll() 回收自身子进程状态，避免僵尸进程被当成仍在运行
        if self._proc is not None:
            try:
                exited = self._proc.poll() is not None
            except Exception:
                exited = True
            if exited:
                self._proc = None
                if self._tracked_profile == profile_dir:
                    self._tracked_pid = None
        if self._proc is not None and self._tracked_profile == profile_dir and self._proc.pid:
            own_pid = int(self._proc.pid)
            if _is_pid_alive(own_pid):
                pids.append(own_pid)
            else:
                self._proc = None
        # 进程扫描是唯一可信来源：必须精确匹配当前 Profile 的 --user-data-dir
        try:
            scanned = (
                _win_find_profile_pids(profile_dir)
                if os.name == "nt"
                else _posix_find_profile_pids(profile_dir)
            )
        except Exception:
            scanned = []
        scanned_pids: set[int] = set()
        for raw_pid in scanned:
            try:
                pid = int(raw_pid)
            except (TypeError, ValueError):
                continue
            scanned_pids.add(pid)
            if pid in pids:
                continue
            if _is_pid_alive(pid):
                pids.append(pid)
        # 不再盲信持久化 saved_pid：只有扫描确认属于当前 Profile 且仍存活才会被采纳
        saved_pid = self._load_persisted_pid(profile_dir)
        if saved_pid and saved_pid not in pids and saved_pid in scanned_pids and _is_pid_alive(saved_pid):
            pids.append(saved_pid)
        if pids:
            if (
                (self._debug_port_pid is not None and self._debug_port_pid != pids[0])
                or (self._tracked_pid is not None and self._tracked_pid != pids[0])
            ):
                self._debug_port = None
                self._debug_port_pid = None
            self._tracked_pid = pids[0]
            self._tracked_profile = profile_dir
        elif self._tracked_profile == profile_dir:
            self._tracked_pid = None
            self._debug_port = None
            self._debug_port_pid = None
        return list(dict.fromkeys(pids))

    def mark_activity(self) -> None:
        with self._lock:
            self._last_activity = time.monotonic()

    def is_running(self, db_path: Path = DEFAULT_DB) -> bool:
        with self._lock:
            return bool(self._active_pids(self._profile_dir(db_path)))

    def _spawn_process(
        self,
        cmd: list[str],
        *,
        visible: bool,
        extra_env: dict[str, str] | None = None,
    ) -> subprocess.Popen:
        kwargs: dict[str, Any] = {
            "stdout": subprocess.DEVNULL,
            "stderr": subprocess.DEVNULL,
            "close_fds": True,
        }
        if extra_env:
            env = dict(os.environ)
            env.update(extra_env)
            kwargs["env"] = env
        if os.name == "nt":
            kwargs["creationflags"] = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0x00000200)
            if not visible:
                si = subprocess.STARTUPINFO()
                si.dwFlags |= subprocess.STARTF_USESHOWWINDOW
                si.wShowWindow = SW_SHOWMINNOACTIVE
                kwargs["startupinfo"] = si
        else:
            kwargs["start_new_session"] = True
        return subprocess.Popen(cmd, **kwargs)

    def _hide_until_ready(self, profile_dir: Path, pids: set[int], timeout: float = 8.0) -> bool:
        """Poll until Chromium creates its top-level HWND and immediately hide it with SW_HIDE."""
        if os.name != "nt":
            return False
        deadline = time.monotonic() + timeout
        hid_once = False
        while time.monotonic() < deadline:
            cur_pids = set(pids) | set(self._active_pids(profile_dir))
            if not cur_pids:
                return False
            affected = _win_set_windows_visible(cur_pids, False)
            if affected > 0:
                hid_once = True
                break
            time.sleep(0.15)
        if hid_once:
            # Re-check briefly in case session restore flashes a second window
            time.sleep(1.0)
            cur_pids = set(pids) | set(self._active_pids(profile_dir))
            if cur_pids:
                _win_set_windows_visible(cur_pids, False)
        return hid_once

    @session_operation(method=True)
    def start(
        self,
        db_path: Path = DEFAULT_DB,
        *,
        visible: bool = False,
        urls: list[str] | None = None,
        restore_session: bool = True,
        extra_env: dict[str, str] | None = None,
    ) -> dict[str, Any]:
        with self._lock, self._track_busy("start"):
            try:
                cfg = self._config(db_path)
                profile_dir = self._profile_dir(db_path)
            except ValueError as exc:
                self._last_error = str(exc)
                return {"ok": False, "error": self._last_error, "status": self._safe_status(db_path)}
            conflict_error = self._buyer_conflict_for_candidates(db_path, cfg=cfg, profile_dir=profile_dir)
            if conflict_error:
                self._last_error = conflict_error
                return {
                    "ok": False,
                    "code": "buyer_identity_conflict",
                    "error": conflict_error,
                    "status": self._safe_status(db_path),
                }
            bid, binary = self._resolve_binary(cfg, db_path=db_path)
            if not binary:
                self._last_error = "未检测到 Microsoft Edge 或 Google Chrome，请在设置中指定浏览器路径。"
                return {"ok": False, "error": self._last_error, "status": self.get_status(db_path)}

            effective_restore_session = bool(restore_session)
            effective_urls = list(urls) if urls else None
            if self.role == "buyer":
                # 买家后台/无头启动与重启一律不恢复历史标签，只打开买家目标页，避免带出卖家页面或多余标签。
                effective_restore_session = False
                if not effective_urls:
                    effective_urls = [BUYER_HOME_URL]

            existing = self._active_pids(profile_dir)
            ext_dir = _resolve_extension_unpacked_dir() if bid == "cft" else None
            if existing and os.name != "nt" and self._current_mode_visible(profile_dir) != bool(visible):
                # 非 Windows 下可见窗口与无头后台模式不能混用：先优雅关闭旧进程，再按目标模式重启。
                stop_res = self.stop(db_path, reason="mode_switch")
                if not stop_res.get("ok"):
                    error = str(stop_res.get("error") or "专用浏览器旧进程未能退出，请稍后重试")
                    self._last_error = error
                    return {"ok": False, "error": error, "status": self.get_status(db_path)}
                existing = []
            if existing and bid == "cft" and not _running_process_uses_cft(
                existing, cft_binary=binary, extension_dir=ext_dir
            ):
                # 旧进程不是「CfT + 目标插件自动加载」：先安全停止再以 CfT 启动。
                stop_res = self.stop(db_path, reason="cft_switch")
                if not stop_res.get("ok"):
                    error = str(stop_res.get("error") or "专用浏览器旧进程未能退出，请稍后重试")
                    self._last_error = error
                    return {"ok": False, "error": error, "status": self.get_status(db_path)}
                existing = []
            if existing:
                if visible:
                    if effective_urls:
                        try:
                            self._spawn_process(
                                [binary, f"--user-data-dir={profile_dir}", *effective_urls], visible=True
                            )
                        except OSError:
                            pass
                        time.sleep(0.4)
                    _win_set_windows_visible(set(existing), True)
                    self._visible = True
                    self._save_persisted_state(profile_dir, existing[0], True)
                else:
                    _win_set_windows_visible(set(existing), False)
                    self._visible = False
                    self._save_persisted_state(profile_dir, existing[0], False)
                self._last_activity = time.monotonic()
                self._last_error = ""
                return {
                    "ok": True,
                    "already_running": True,
                    "message": "已显示专用浏览器窗口" if visible else "专用浏览器已在后台运行",
                    "status": self.get_status(db_path),
                }

            prepare_dedicated_profile(
                profile_dir, is_running=False, restore_session=effective_restore_session
            )
            # 买家无头模式不暴露 --remote-debugging-port，减少阿里 awsc/baxia 自动化指纹检测；
            # 店铺模式与可见模式继续保留本地 127.0.0.1 调试端口（供标签清理与二级自动恢复使用）。
            headless_buyer = (not visible) and self.role == "buyer" and os.name != "nt"
            debug_port = None if headless_buyer else (_pick_free_local_port() or None)
            cmd = build_launch_args(
                binary,
                profile_dir,
                browser_id=bid,
                visible=visible,
                urls=effective_urls,
                debug_port=debug_port,
                role=self.role,
                restore_session=effective_restore_session,
                load_extension_dir=ext_dir,
            )
            try:
                proc = (
                    self._spawn_process(cmd, visible=visible, extra_env=extra_env)
                    if extra_env else self._spawn_process(cmd, visible=visible)
                )
            except OSError as exc:
                self._last_error = f"无法启动专用浏览器：{exc}"
                return {"ok": False, "error": self._last_error, "status": self.get_status(db_path)}

            self._proc = proc
            self._tracked_pid = int(proc.pid)
            self._tracked_profile = profile_dir
            self._debug_port = debug_port
            self._debug_port_pid = int(proc.pid) if debug_port else None
            self._started_at = datetime.now(CN).isoformat(timespec="seconds")
            self._last_activity = time.monotonic()
            self._last_error = ""
            self._visible = visible
            # 新 PID 启动：旧进程的回灌标记不再适用。
            self._vault_restored_pid = None
            if not self._wait_process_started(proc, profile_dir):
                self._proc = None
                self._tracked_pid = None
                self._tracked_profile = None
                self._debug_port = None
                self._debug_port_pid = None
                self._started_at = ""
                self._visible = False
                self._vault_restored_pid = None
                self._save_persisted_state(profile_dir, None, False)
                error = "专用浏览器启动后异常退出"
                self._last_error = error
                return {"ok": False, "error": error, "status": self.get_status(db_path)}

            # 冷启动明确写入本次进程的端口；无端口（如买家无头）必须写 0，不能继承旧 PID 的端口。
            self._save_persisted_state(
                profile_dir, int(proc.pid), visible, debug_port=debug_port or 0
            )

            if not visible and os.name == "nt":
                self._hide_until_ready(profile_dir, {int(proc.pid)}, timeout=8.0)

            message = (
                "已打开专用浏览器窗口（请完成插件加载或登录）"
                if visible
                else "专用浏览器已在后台隐身启动"
            )
            if self.role == "buyer" and bid == "cft" and ext_dir is None:
                message = f"{message}；{EXTENSION_DIR_MISSING_ERROR}"
            return {
                "ok": True,
                "already_running": False,
                "pid": int(proc.pid),
                "message": message,
                "status": self.get_status(db_path),
            }

    @session_operation(method=True)
    def open_setup_or_login(
        self,
        db_path: Path = DEFAULT_DB,
        *,
        force_setup: bool = False,
        purpose: str = "",
    ) -> dict[str, Any]:
        """Show the dedicated browser window for first-time extension setup or Taobao/SYCM QR login.

        ``purpose="supplement"`` is a shop-only login window that opens the fixed
        Qianniu sold-orders page used by supplement order lookup without restoring
        old tabs. It never accepts a caller-supplied URL and does not change the
        normal shop/buyer login flow.
        """
        login_purpose = str(purpose or "").strip().lower()
        if login_purpose and login_purpose != "supplement":
            return {
                "ok": False,
                "error": "不支持的登录用途",
                "status": self.get_status(db_path),
            }
        if login_purpose == "supplement" and self.role != "shop":
            return {
                "ok": False,
                "error": "补单登录窗仅支持店铺浏览器",
                "status": self.get_status(db_path),
            }
        remote_vd: dict[str, Any] | None = None
        extra_env: dict[str, str] | None = None
        if sys.platform.startswith("linux") and not _has_linux_display():
            if virtual_display.is_available():
                vd = virtual_display.ensure_started()
                if not vd.get("ok"):
                    return {
                        "ok": False,
                        "error": str(vd.get("error") or "按需虚拟桌面启动失败"),
                        "status": self.get_status(db_path),
                    }
                remote_vd = vd
                extra_env = {"DISPLAY": str(vd.get("display") or ":99")}
            else:
                return {
                    "ok": False,
                    "error": (
                        "当前 Linux 环境无图形桌面（未检测到 DISPLAY/WAYLAND_DISPLAY），"
                        "无法直接弹出本地登录窗；请在带桌面环境或按需启动网页浏览器（4321 端口）完成登录后再切回无感后台"
                    ),
                    "status": self.get_status(db_path),
                }
        if login_purpose == "supplement":
            # 只打开固定千牛已卖出订单页；冷启动不恢复旧标签，也不附加扩展配置页。
            res = self.start(
                db_path,
                visible=True,
                urls=[QIANNIU_SOLD_PAGE],
                restore_session=False,
                extra_env=extra_env,
            )
            if isinstance(res, dict) and res.get("ok"):
                self._reset_autofill_cooldown(db_path)
                if remote_vd:
                    res["remote_display_port"] = remote_vd["public_port"]
                    res["remote_display_url_path"] = remote_vd["path"]
                    res["message"] = (
                        "已按需拉起远程千牛已卖出订单登录窗（支持扫码与拖滑块），"
                        "登录店铺号后回到本页重新查询"
                    )
                else:
                    res["message"] = (
                        "已打开千牛已卖出订单页，请登录店铺号并完成授权后回到本页重新查询"
                    )
            elif remote_vd:
                _maybe_stop_virtual_display()
            return res
        cfg = self._config(db_path)
        profile_dir = self._profile_dir(db_path)
        bid, _ = self._resolve_binary(cfg, db_path=db_path)
        ext_dir = _resolve_extension_unpacked_dir() if bid == "cft" else None
        auto_extension_loaded = bool(bid == "cft" and ext_dir is not None)
        ext = inspect_profile_extension(profile_dir)
        urls: list[str] = []
        if self.role == "buyer":
            if not auto_extension_loaded:
                if force_setup or not ext.get("installed") or not ext.get("enabled"):
                    urls.append(_extensions_page_url(bid or "edge"))
            # 竞品买家只登录个人淘宝账号，绝不打开商家后台（万相台 / 生意参谋）。
            urls.append(BUYER_HOME_URL)
            # 买家登录窗不恢复历史会话，避免把历史误开的卖家后台页面重新带出来。
            res = self.start(db_path, visible=True, urls=urls, restore_session=False, extra_env=extra_env)
            if isinstance(res, dict) and res.get("ok"):
                # 手动打开登录窗即视为人工介入登录：清除二级自动恢复冷却。
                self._reset_autofill_cooldown(db_path)
                if remote_vd:
                    res["remote_display_port"] = remote_vd["public_port"]
                    res["remote_display_url_path"] = remote_vd["path"]
                    res["message"] = "已按需拉起远程登录窗（支持扫码与拖滑块），登录买家号后回到本页点击「切回后台并启用无感」"
            elif remote_vd:
                _maybe_stop_virtual_display()
            if bid == "cft" and not auto_extension_loaded:
                hint = EXTENSION_DIR_MISSING_ERROR
                if isinstance(res, dict):
                    res["extension_auto_load_error"] = hint
                    base_msg = str(res.get("message") or "")
                    if hint not in base_msg:
                        res["message"] = f"{base_msg}；{hint}" if base_msg else hint
            return res
        else:
            # 店铺用内置 CfT 且 unpacked 插件目录存在时自动加载插件，无需再打开 chrome://extensions。
            if auto_extension_loaded and not force_setup:
                pass
            elif force_setup or not ext.get("installed") or not ext.get("enabled"):
                urls.append(_extensions_page_url(bid or "edge"))
            urls.extend(["https://one.alimama.com/index.html", "https://sycm.taobao.com/"])
            res = self.start(db_path, visible=True, urls=urls, extra_env=extra_env)
            if isinstance(res, dict) and res.get("ok"):
                # 手动打开登录窗即视为人工介入登录：清除二级自动恢复冷却。
                self._reset_autofill_cooldown(db_path)
                if remote_vd:
                    res["remote_display_port"] = remote_vd["public_port"]
                    res["remote_display_url_path"] = remote_vd["path"]
                    res["message"] = "已按需拉起远程登录窗（支持扫码、拖滑块与保存密码），登录店铺号后回到本页点击「切回后台并启用无感」"
            elif remote_vd:
                _maybe_stop_virtual_display()
            if bid == "cft" and not auto_extension_loaded:
                hint = EXTENSION_DIR_MISSING_ERROR
                if isinstance(res, dict):
                    res["extension_auto_load_error"] = hint
                    base_msg = str(res.get("message") or "")
                    if hint not in base_msg:
                        res["message"] = f"{base_msg}；{hint}" if base_msg else hint
            return res

    def _wait_for_instance_id(self, db_path: Path, *, timeout: float = 8.0) -> str:
        """Poll until the managed profile initializes its bridge instance ID."""
        profile_dir = self._profile_dir(db_path)
        deadline = time.monotonic() + max(1.0, float(timeout))
        while time.monotonic() < deadline:
            inst = detect_profile_instance_id(profile_dir)
            if inst:
                return inst
            time.sleep(0.4)
        return detect_profile_instance_id(profile_dir) or ""

    @session_operation(method=True)
    def sync_from_bridge(
        self,
        db_path: Path = DEFAULT_DB,
        *,
        source_instance: str = "",
        idle_release: bool | None = None,
    ) -> dict[str, Any]:
        """Sync login state from an online external bridge browser (e.g. NAS port 4321 Chrome) into built-in headless CfT."""
        with self._lock, self._track_busy("sync_from_bridge"):
            _validate_profile_isolation(db_path)
            other_role = "buyer" if self.role == "shop" else "shop"
            other_profile = _profile_dir_for(db_path, other_role)
            other_cfg = get_browser_config(db_path, role=other_role)
            excluded: set[str] = set()
            for tok in (other_cfg.get("bind_instance"), detect_profile_instance_id(other_profile)):
                norm = _normalize_instance_token(tok)
                if norm:
                    excluded.add(norm)
            if self.role == "buyer":
                try:
                    _assert_merchant_identity_db_readable(db_path)
                    excluded.update(collect_merchant_instances(db_path))
                except Exception:
                    _LOGGER.warning("读取商家账号身份库失败，已拒绝导入", exc_info=True)
                    return {
                        "ok": False,
                        "code": "internal_error",
                        "error": "无法读取商家账号信息以完成隔离核验，已拒绝导入",
                        "status": self.get_status(db_path),
                    }

            src_inst = _normalize_instance_token(source_instance)
            if src_inst:
                if not _BRIDGE_INSTANCE_RE.fullmatch(src_inst):
                    return {"ok": False, "error": "指定的来源浏览器实例编号不合法", "status": self.get_status(db_path)}
                if src_inst in excluded:
                    return {
                        "ok": False,
                        "code": "buyer_identity_conflict",
                        "error": "来源浏览器实例与另一角色冲突，请使用独立浏览器登录",
                        "status": self.get_status(db_path),
                    }
            else:
                online = _discover_online_bridge_instances(db_path)
                candidates = [i for i in online if i not in excluded]
                if not candidates:
                    return {
                        "ok": False,
                        "error": "未检测到在线的网页浏览器取数桥，请先启动并打开 4321 端口网页版 Chrome，确认已登录且启用取数桥后再试",
                        "status": self.get_status(db_path),
                    }
                src_inst = candidates[0]

            cfg = self._config(db_path)
            effective_idle = True if idle_release is None else bool(idle_release)

            def _release_sync_browser() -> str:
                """Release the just-started local browser after a bridge sync."""
                stop_res = self.stop(db_path, reason="sync_cleanup", save_vault=False)
                if isinstance(stop_res, dict) and stop_res.get("ok"):
                    return ""
                error = (
                    str(stop_res.get("error") or "")
                    if isinstance(stop_res, dict) else ""
                )
                return error or "同步后释放旧浏览器进程失败，请稍后重试"

            if self.role == "shop":
                slot = "miao_shop_managed"
                rc, output = _run_bridge_account_cmd(src_inst, ["save", slot], timeout=20)
                if rc != 0:
                    detail = str(output or "").strip()
                    return {
                        "ok": False,
                        "error": detail or f"从网页浏览器保存店铺快照失败（rc={rc}）",
                        "status": self.get_status(db_path),
                    }
                prev_cfg = get_browser_config(db_path, role="shop")
                save_browser_config(
                    db_path,
                    {"enabled": True, "idle_release": effective_idle, "vault_account": slot},
                    role="shop",
                )
                # 冷唤醒一次内置无头 CfT 以初始化本地实例并验证快照可回灌，随后按 idle_release 释放。
                start_res = self.start(db_path, visible=False, restore_session=False)
                if not start_res.get("ok"):
                    _rollback_sync_browser_config(db_path, "shop", prev_cfg)
                    return {
                        "ok": False,
                        "error": start_res.get("error") or "内置无头浏览器启动失败",
                        "status": self.get_status(db_path),
                    }
                local_inst = self._wait_for_instance_id(db_path, timeout=8.0)
                if local_inst:
                    save_browser_config(db_path, {"bind_instance": local_inst}, role="shop")
                    self.restore_vault_snapshot(db_path, instance_id=local_inst)
                if effective_idle:
                    stop_res = self.stop(db_path, reason="sync_cleanup", save_vault=False)
                    if not (isinstance(stop_res, dict) and stop_res.get("ok")):
                        stop_error = (
                            str(stop_res.get("error") or "")
                            if isinstance(stop_res, dict) else ""
                        ) or "同步后释放旧浏览器进程失败，请稍后重试"
                        _rollback_sync_browser_config(db_path, "shop", prev_cfg)
                        self._last_error = stop_error
                        return {
                            "ok": False,
                            "error": stop_error,
                            "synced_from": src_inst,
                            "vault_account": slot,
                            "instance_id": local_inst or "",
                            "status": self.get_status(db_path),
                        }
                return {
                    "ok": True,
                    "synced_from": src_inst,
                    "vault_account": slot,
                    "instance_id": local_inst or "",
                    "message": "已从网页浏览器同步店铺登录态并启用无感后台，现在可以停掉 4321 网页浏览器释放内存",
                    "status": self.get_status(db_path),
                }

            # role == "buyer": 通过临时槽位将外部网页浏览器的买家持久 Cookie 一次性落盘到隔离的 browser_profile_buyer
            # 导出 Cookie 前必须先核验来源浏览器登录账号不是已知商家账号，避免把店铺 Cookie 写进买家 Profile。
            identity_error = _buyer_sync_source_identity_error(db_path, src_inst)
            if identity_error:
                return {
                    "ok": False,
                    "code": identity_error["code"],
                    "error": identity_error["error"],
                    "status": self.get_status(db_path),
                }
            tmp_slot = "miao_buyer_sync_tmp"
            rc, output = _run_bridge_account_cmd(src_inst, ["save", tmp_slot], timeout=20)
            if rc != 0:
                detail = str(output or "").strip()
                return {
                    "ok": False,
                    "error": detail or f"从网页浏览器导出买家登录态失败（rc={rc}）",
                    "status": self.get_status(db_path),
                }
            start_res = self.start(db_path, visible=False, restore_session=False)
            if not start_res.get("ok"):
                start_failure: dict[str, Any] = {
                    "ok": False,
                    "error": start_res.get("error") or "内置无头买家浏览器启动失败",
                    "status": self.get_status(db_path),
                }
                start_code = str(start_res.get("code") or "").strip()
                if start_code:
                    start_failure["code"] = start_code
                return start_failure
            local_inst = self._wait_for_instance_id(db_path, timeout=8.0)
            if not local_inst:
                error = "内置无头买家浏览器未识别到取数桥实例编号"
                if effective_idle:
                    stop_error = _release_sync_browser()
                    if stop_error:
                        error = f"{error}；{stop_error}"
                return {
                    "ok": False,
                    "error": error,
                    "status": self.get_status(db_path),
                }
            rc_use, out_use = _run_bridge_account_cmd(local_inst, ["use", tmp_slot], timeout=20)
            # 尽力清理临时槽位，避免残留固定买家槽位
            try:
                _run_bridge_account_cmd(local_inst, ["rm", tmp_slot], timeout=10)
            except Exception:
                pass
            if rc_use != 0:
                error = str(out_use or "").strip() or f"导入买家登录态到内置浏览器失败（rc={rc_use}）"
                if effective_idle:
                    stop_error = _release_sync_browser()
                    if stop_error:
                        error = f"{error}；{stop_error}"
                return {
                    "ok": False,
                    "error": error,
                    "status": self.get_status(db_path),
                }
            time.sleep(1.0)
            # 导入后再次核验 local_inst 实际登录的账号，避免临时槽位被商家身份污染后写入启用配置。
            post_identity_error = _buyer_sync_source_identity_error(db_path, local_inst)
            if post_identity_error:
                post_code = str(post_identity_error.get("code") or "identity_unverified")
                if post_code not in {
                    "buyer_identity_conflict", "identity_unverified", "internal_error",
                }:
                    post_code = "identity_unverified"
                try:
                    _run_bridge_account_cmd(local_inst, ["rm", tmp_slot], timeout=10)
                except Exception:
                    pass
                cleanup_errors: list[str] = []
                try:
                    prev_buyer_cfg = get_browser_config(db_path, role="buyer")
                except Exception:
                    prev_buyer_cfg = {}
                prev_buyer_enabled = bool(
                    prev_buyer_cfg.get("enabled")
                    if isinstance(prev_buyer_cfg, dict) else False
                )
                try:
                    cleanup_res = self.stop(db_path, reason="sync_cleanup", save_vault=False)
                    if isinstance(cleanup_res, dict) and not cleanup_res.get("ok"):
                        cleanup_errors.append(
                            str(cleanup_res.get("error") or "") or "停止同步浏览器失败"
                        )
                except Exception as exc:
                    cleanup_errors.append(str(exc) or "停止同步浏览器失败")
                # 无论 stop() 是否成功都必须尽力清理被拒绝的 Cookie，避免商家登录态残留磁盘。
                try:
                    buyer_profile_dir = self._profile_dir(db_path)
                except Exception as exc:
                    cleanup_errors.append(str(exc) or "读取买家 Profile 目录失败")
                else:
                    cookie_error = _purge_rejected_buyer_cookies(buyer_profile_dir)
                    if cookie_error:
                        cleanup_errors.append(f"清理被拒绝的买家 Cookie 失败：{cookie_error}")
                cleanup_error = "；".join(item for item in cleanup_errors if item)
                # 原本已启用（或清理失败可能残留会话）时必须显式停用，防止后台自动拉起残留会话。
                if prev_buyer_enabled or cleanup_error:
                    try:
                        save_browser_config(db_path, {"enabled": False}, role="buyer")
                    except Exception as exc:
                        disable_error = str(exc) or "停用买家无感唤醒失败"
                        cleanup_error = (
                            f"{cleanup_error}；{disable_error}"
                            if cleanup_error else disable_error
                        )
                status = self.get_status(db_path)
                error_text = str(post_identity_error.get("error") or "").strip()
                if not error_text:
                    error_text = (
                        "导入后的浏览器登录的是商家店铺账号，已拒绝启用买家无感后台"
                        if post_code == "buyer_identity_conflict"
                        else "导入后无法核验买家登录账号身份，已拒绝启用"
                    )
                payload: dict[str, Any] = {
                    "ok": False,
                    "code": post_code,
                    "error": error_text,
                    "synced_from": src_inst,
                    "instance_id": local_inst,
                    "status": status,
                }
                if cleanup_error:
                    payload["cleanup_error"] = cleanup_error
                return payload
            prev_cfg = get_browser_config(db_path, role="buyer")
            save_browser_config(
                db_path,
                {"enabled": True, "idle_release": effective_idle, "bind_instance": local_inst},
                role="buyer",
            )
            if effective_idle:
                stop_res = self.stop(db_path, reason="sync_cleanup", save_vault=False)
                if not (isinstance(stop_res, dict) and stop_res.get("ok")):
                    stop_error = (
                        str(stop_res.get("error") or "")
                        if isinstance(stop_res, dict) else ""
                    ) or "同步后释放旧浏览器进程失败，请稍后重试"
                    _rollback_sync_browser_config(db_path, "buyer", prev_cfg)
                    self._last_error = stop_error
                    return {
                        "ok": False,
                        "error": stop_error,
                        "synced_from": src_inst,
                        "instance_id": local_inst,
                        "status": self.get_status(db_path),
                    }
            return {
                "ok": True,
                "synced_from": src_inst,
                "instance_id": local_inst,
                "message": "已从网页浏览器同步买家登录态并启用无感后台，现在可以停掉 4321 网页浏览器释放内存",
                "status": self.get_status(db_path),
            }

    @session_operation(method=True)
    def hide(
        self,
        db_path: Path = DEFAULT_DB,
        *,
        auto_bind: bool = True,
        cleanup_tabs: bool = True,
        require_binding: bool = False,
    ) -> dict[str, Any]:
        with self._lock, self._track_busy("hide"):
            try:
                profile_dir = self._profile_dir(db_path)
            except ValueError as exc:
                self._last_error = str(exc)
                return {"ok": False, "error": str(exc), "status": self._safe_status(db_path)}
            pids = self._active_pids(profile_dir)
            if not pids:
                return {"ok": False, "error": "专用浏览器当前未运行", "status": self.get_status(db_path)}
            enforce_binding = bool(require_binding) or (self.role == "buyer" and auto_bind)
            bound = ""
            if auto_bind:
                self._last_error = ""
                bound = self._maybe_persist_instance_binding(db_path, profile_dir)
                if enforce_binding and not bound:
                    detected = detect_profile_instance_id(profile_dir)
                    conflict_error = ""
                    if not detected:
                        error = (
                            "未能识别有效实例编号，请先完成取数桥插件加载与买家账号登录后再隐藏"
                            if self.role == "buyer"
                            else "未能识别有效实例编号，请先完成取数桥插件加载后再隐藏"
                        )
                    else:
                        conflict_error = self._buyer_conflict_error_for(db_path, detected)
                        error = conflict_error or self._last_error or "买家浏览器实例编号无效"
                    self._last_error = error
                    payload: dict[str, Any] = {
                        "ok": False,
                        "error": error,
                        "status": self._safe_status(db_path),
                    }
                    if conflict_error:
                        payload["code"] = "buyer_identity_conflict"
                    return payload
            elif enforce_binding:
                cfg_now = self._config(db_path)
                candidate = str(cfg_now.get("bind_instance") or "") or detect_profile_instance_id(profile_dir)
                conflict_error = self._buyer_conflict_for_candidates(db_path, extra=(candidate,))
                if conflict_error or not candidate:
                    error = conflict_error or "未能识别有效实例编号"
                    self._last_error = error
                    payload = {
                        "ok": False,
                        "error": error,
                        "status": self._safe_status(db_path),
                    }
                    if conflict_error:
                        payload["code"] = "buyer_identity_conflict"
                    return payload
            # 关闭可见窗口前先尽力把含 session Cookie 的登录态存档进扩展 storage，
            # 这样即便后续进程退出导致 persistent=0 Cookie 丢失也能冷启动回灌。
            vault_saved = False
            if auto_bind:
                try:
                    cfg_vault = self._config(db_path)
                    effective_now = ""
                    try:
                        effective_now = _normalize_instance_token(self.get_effective_binding(db_path))
                    except Exception:
                        effective_now = ""
                    inst_for_vault = (
                        _normalize_instance_token(bound)
                        or self._vault_instance_id(db_path)
                        or effective_now
                    )
                    bid_now, _binary_now = self._resolve_binary(cfg_vault, db_path=db_path)
                    if bid_now == "cft" or inst_for_vault:
                        vault_saved = self._best_effort_save_vault(
                            db_path, instance_id=inst_for_vault
                        )
                except Exception:
                    _LOGGER.warning("隐藏前保存会话 Cookie 快照失败（已忽略）", exc_info=True)
                    vault_saved = False
            if vault_saved:
                # 成功保存快照说明用户已手动完成登录：清除二级自动恢复冷却。
                self._reset_autofill_cooldown(db_path)
            if os.name != "nt" and self._current_mode_visible(profile_dir):
                # 非 Windows 可见窗口无法像 Win32 一样 SW_HIDE：先 auto_bind 再优雅关闭，
                # 之后按配置决定切回无头后台常驻，或直接进入按需唤醒休眠态。
                stopped = self.stop(db_path, reason="hide")
                if not stopped.get("ok"):
                    return {
                        "ok": False,
                        "error": stopped.get("error") or "无法关闭可见浏览器窗口",
                        "status": self.get_status(db_path),
                        "vault_saved": vault_saved,
                    }
                self._visible = False
                self._last_activity = time.monotonic()
                cfg = self._config(db_path)
                if cfg.get("enabled") and not cfg.get("idle_release"):
                    res = self.start(db_path, visible=False)
                    if res.get("ok"):
                        # 后台常驻重启后立即回灌刚保存的会话 Cookie 快照，
                        # 避免新进程因 persistent=0 Cookie 丢失而掉登录态。
                        vault_restored = False
                        try:
                            if _normalize_vault_account(cfg.get("vault_account")):
                                restore_inst = self._vault_instance_id(db_path, bound)
                                vault_restored = self._restore_vault_for_pid(
                                    db_path,
                                    current_pid=self._running_pid(profile_dir, res),
                                    instance_id=restore_inst,
                                    retry=False,
                                )
                        except Exception:
                            _LOGGER.warning(
                                "切换后台运行后回灌会话 Cookie 快照失败（已忽略）", exc_info=True
                            )
                            vault_restored = False
                        msg = (
                            "买家专用浏览器已关闭可见窗口并切回无头后台运行"
                            if self.role == "buyer"
                            else "专用浏览器已关闭可见窗口并切回后台运行"
                        )
                        return {
                            "ok": True,
                            "affected_windows": 1,
                            "closed_tabs": 0,
                            "message": msg,
                            "status": self.get_status(db_path),
                            "vault_saved": vault_saved,
                            "vault_restored": vault_restored,
                        }
                    return {
                        "ok": False,
                        "error": res.get("error") or "切换后台运行失败",
                        "affected_windows": 1,
                        "closed_tabs": 0,
                        "status": self.get_status(db_path),
                        "vault_saved": vault_saved,
                        **({"code": str(res.get("code"))} if res.get("code") else {}),
                    }
                msg = (
                    "已关闭买家可见窗口，已切入后台按需唤醒（下次采集时自动无头拉起）"
                    if self.role == "buyer"
                    else "已关闭可见窗口，已切入后台按需唤醒（下次采集时自动拉起）"
                )
                return {
                    "ok": True,
                    "affected_windows": 1,
                    "closed_tabs": 0,
                    "message": msg,
                    "status": self.get_status(db_path),
                    "vault_saved": vault_saved,
                }
            affected = _win_set_windows_visible(set(pids), False) if os.name == "nt" else 0
            closed_tabs = 0
            debug_port: int | None = None
            if cleanup_tabs:
                debug_port = self._resolve_debug_port(profile_dir, pids=pids)
                if debug_port:
                    clean_res = cleanup_heavy_tabs(debug_port)
                    closed_tabs = int(clean_res.get("closed") or 0)
                    if os.name == "nt":
                        _win_set_windows_visible(set(pids), False)
            self._visible = False
            self._last_activity = time.monotonic()
            if cleanup_tabs:
                self._save_persisted_state(
                    profile_dir, pids[0], False, debug_port=debug_port or 0
                )
            else:
                self._save_persisted_state(profile_dir, pids[0], False)
            if os.name == "nt":
                msg = (f"已隐藏专用浏览器到后台并清理 {closed_tabs} 个辅助标签，已保留你的业务网页"
                       if closed_tabs else "已隐藏专用浏览器到后台，你的业务网页保持打开")
            elif self.role == "buyer":
                msg = (f"买家专用浏览器已在后台无头运行，已清理 {closed_tabs} 个辅助标签"
                       if closed_tabs else "买家专用浏览器已在后台无头运行")
            else:
                msg = "已标记为后台模式，你的业务网页保持打开（请手动最小化浏览器窗口）"
            return {
                "ok": True,
                "affected_windows": affected,
                "closed_tabs": closed_tabs,
                "message": msg,
                "status": self.get_status(db_path),
                "vault_saved": vault_saved,
            }

    def _process_alive(self, proc: subprocess.Popen | None, profile_dir: Path) -> bool:
        if proc is not None:
            try:
                if proc.poll() is None:
                    return True
            except Exception:
                pass
        try:
            return bool(self._active_pids(profile_dir))
        except Exception:
            return False

    def _wait_process_started(
        self,
        proc: subprocess.Popen,
        profile_dir: Path,
        *,
        attempts: int = 3,
        interval: float = 0.1,
    ) -> bool:
        """Wait briefly so immediate-exit wrappers (e.g. /usr/bin/false) are detected."""
        if isinstance(proc, subprocess.Popen):
            try:
                proc.wait(timeout=max(0.05, attempts * interval))
                return False  # 子进程在启动检查窗口内已退出
            except subprocess.TimeoutExpired:
                pass
            except Exception:
                pass
            return self._process_alive(proc, profile_dir)
        for _ in range(max(1, attempts)):
            try:
                if proc.poll() is not None:
                    break
            except Exception:
                break
            time.sleep(interval)
        return self._process_alive(proc, profile_dir)

    def _wait_pids_gone(self, pids: list[int], timeout: float, interval: float = 0.25) -> bool:
        attempts = max(1, int(timeout / interval))
        for _ in range(attempts):
            if self._proc is not None:
                try:
                    if self._proc.poll() is not None:
                        self._proc = None
                except Exception:
                    pass
            if not any(_is_pid_alive(pid) for pid in pids):
                return True
            time.sleep(interval)
        return not any(_is_pid_alive(pid) for pid in pids)

    @session_operation(method=True)
    def stop(
        self,
        db_path: Path = DEFAULT_DB,
        *,
        reason: str = "manual",
        save_vault: bool = True,
    ) -> dict[str, Any]:
        with self._lock, self._track_busy("stop"):
            try:
                profile_dir = self._profile_dir(db_path)
            except ValueError as exc:
                self._last_error = str(exc)
                return {"ok": False, "error": str(exc), "status": self._safe_status(db_path)}
            pids = self._active_pids(profile_dir)
            if not pids:
                self._proc = None
                self._tracked_pid = None
                self._visible = False
                self._vault_restored_pid = None
                self._save_persisted_state(profile_dir, None, False)
                return {"ok": True, "already_stopped": True, "message": "专用浏览器未在运行", "status": self.get_status(db_path)}

            # 空闲释放关闭进程前，刷新最新服务端换发的会话 Cookie 快照（失败绝不阻塞退出）。
            if save_vault and reason in ("idle", "idle_release"):
                try:
                    cfg_stop = self._config(db_path)
                    should_save_vault = bool(str(cfg_stop.get("vault_account") or "").strip())
                    if not should_save_vault:
                        bid_stop, _binary_stop = self._resolve_binary(cfg_stop, db_path=db_path)
                        if bid_stop == "cft":
                            binding_stop = ""
                            try:
                                binding_stop = _normalize_instance_token(
                                    self.get_effective_binding(db_path)
                                )
                            except Exception:
                                binding_stop = ""
                            if not binding_stop:
                                binding_stop = self._vault_instance_id(db_path)
                            should_save_vault = bool(binding_stop)
                    if should_save_vault:
                        self._best_effort_save_vault(db_path)
                except Exception:
                    _LOGGER.warning("空闲释放前保存会话 Cookie 快照失败（已忽略）", exc_info=True)

            # Graceful shutdown first so Chromium flushes session cookies (restore_on_startup=1)
            if os.name == "nt":
                _win_graceful_close(set(pids))
            else:
                for pid in pids:
                    try:
                        os.kill(pid, signal.SIGTERM)
                    except OSError:
                        pass
            # Reap our own child process with wait(timeout=...) to avoid leaving a zombie.
            if self._proc is not None:
                try:
                    self._proc.wait(timeout=3.0)
                except Exception:
                    pass
                try:
                    if self._proc.poll() is not None:
                        self._proc = None
                except Exception:
                    pass
            self._wait_pids_gone(pids, timeout=5.0)

            # Force terminate any straggler, but re-scan first: only PIDs still verified to belong
            # to this profile may receive SIGKILL (guards against PID reuse after graceful exit).
            def _scan_profile_pids() -> set[int]:
                try:
                    raw = (
                        _win_find_profile_pids(profile_dir)
                        if os.name == "nt"
                        else _posix_find_profile_pids(profile_dir)
                    )
                except Exception:
                    raw = []
                result: set[int] = set()
                for value in raw or []:
                    try:
                        result.add(int(value))
                    except (TypeError, ValueError):
                        continue
                return result

            still_alive = [pid for pid in pids if _is_pid_alive(pid)]
            if still_alive:
                verified_now = _scan_profile_pids()
                targets = [pid for pid in pids if pid in verified_now and _is_pid_alive(pid)]
                if targets:
                    if (
                        self._proc is not None
                        and self._proc.poll() is None
                        and int(self._proc.pid) in targets
                    ):
                        try:
                            self._proc.terminate()
                            self._proc.wait(timeout=3.0)
                        except Exception:
                            pass
                        try:
                            if self._proc is not None and self._proc.poll() is not None:
                                self._proc = None
                        except Exception:
                            pass
                    # Re-scan immediately before SIGKILL as well; a PID that stopped belonging to
                    # this profile (exited and got reused) is never force-killed.
                    verified_for_kill = _scan_profile_pids()
                    kill_targets = [
                        pid for pid in pids if pid in verified_for_kill and _is_pid_alive(pid)
                    ]
                    for pid in kill_targets:
                        try:
                            if os.name == "nt":
                                subprocess.run(
                                    ["taskkill", "/PID", str(pid), "/T", "/F"],
                                    capture_output=True,
                                    timeout=5,
                                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000),
                                )
                            else:
                                os.kill(pid, signal.SIGKILL)
                        except Exception:
                            pass
                    if self._proc is not None and int(self._proc.pid) in kill_targets:
                        try:
                            self._proc.wait(timeout=1.0)
                        except Exception:
                            pass
                    self._wait_pids_gone(pids, timeout=3.0)

            try:
                if self._proc is not None and self._proc.poll() is not None:
                    self._proc = None
            except Exception:
                pass
            remaining = self._active_pids(profile_dir)
            if remaining:
                error = "专用浏览器旧进程未能退出，请稍后重试"
                self._last_error = error
                # 保留持久化状态，便于下次重试时继续识别并回收这些进程
                return {"ok": False, "error": error, "status": self.get_status(db_path)}
            self._proc = None
            self._tracked_pid = None
            self._debug_port = None
            self._debug_port_pid = None
            self._visible = False
            self._vault_restored_pid = None
            self._save_persisted_state(profile_dir, None, False)
            _maybe_stop_virtual_display()
            label = "闲置超时自动释放内存" if reason == "idle_release" else "已优雅关闭专用浏览器"
            return {"ok": True, "message": label, "status": self.get_status(db_path)}

    @session_operation(method=True)
    def _maybe_persist_instance_binding(self, db_path: Path, profile_dir: Path) -> str:
        inst = detect_profile_instance_id(profile_dir)
        if not inst:
            return ""
        conflict_error = self._buyer_conflict_error_for(db_path, inst)
        if conflict_error:
            # 隔离安全底线：买家实例编号不得与店铺专用 Profile 的实例编号相同。
            self._last_error = conflict_error
            return ""
        cfg = self._config(db_path)
        if cfg.get("bind_instance") != inst:
            save_browser_config(db_path, {"bind_instance": inst}, role=self.role)
        return inst

    @session_operation(method=True)
    def ensure_ready_for_collection(
        self, db_path: Path = DEFAULT_DB, *, recover_login: bool = False
    ) -> dict[str, Any]:
        """Auto-wake the dedicated hidden browser before running tb collection commands (if enabled)."""
        try:
            _validate_profile_isolation(db_path)
        except ValueError as exc:
            self._last_error = str(exc)
            return {"managed": True, "ready": False, "error": str(exc)}
        cfg = self._config(db_path)
        if not cfg.get("enabled"):
            return {"managed": False, "ready": True}

        with self._lock, self._track_busy("ensure_ready_for_collection"):
            try:
                profile_dir = self._profile_dir(db_path)
            except ValueError as exc:
                self._last_error = str(exc)
                return {"managed": True, "ready": False, "error": str(exc)}
            self._last_activity = time.monotonic()
            if self.role == "buyer":
                conflict_error = self._buyer_conflict_for_candidates(
                    db_path, cfg=cfg, profile_dir=profile_dir
                )
                if conflict_error:
                    self._last_error = conflict_error
                    return {
                        "managed": True,
                        "ready": False,
                        "code": "buyer_identity_conflict",
                        "error": conflict_error,
                    }
            pids = self._active_pids(profile_dir)
            if (
                pids
                and self.role == "buyer"
                and sys.platform.startswith("linux")
                and self._current_mode_visible(profile_dir)
            ):
                # 用户正在远程 noVNC 窗口扫码/过滑块：绝不关闭可见登录窗，
                # 直接提示先完成登录/验证，由用户手动点击「我已登录完成」。
                return {
                    "managed": True,
                    "ready": False,
                    "error": "买家登录窗正在打开，请先完成登录或验证后点击「我已登录完成」",
                    "woke_up": False,
                    "pid": int(pids[0]),
                }
            bid, binary = self._resolve_binary(cfg, db_path=db_path)
            ext_dir = _resolve_extension_unpacked_dir() if bid == "cft" else None
            auto_extension_loaded = bool(bid == "cft" and ext_dir is not None)
            ext = inspect_profile_extension(profile_dir)
            need_cft_switch = bool(
                pids
                and bid == "cft"
                and not _running_process_uses_cft(
                    pids, cft_binary=binary, extension_dir=ext_dir
                )
            )
            buyer_needs_headless = bool(
                pids
                and self.role == "buyer"
                and sys.platform.startswith("linux")
                and _running_process_is_headless(pids, profile_dir) is False
            )
            if pids and not need_cft_switch and not buyer_needs_headless:
                if not self._visible and os.name == "nt":
                    _win_set_windows_visible(set(pids), False)
                inst = self._maybe_persist_instance_binding(db_path, profile_dir)
                if self.role == "buyer":
                    conflict_error = self._buyer_conflict_for_candidates(
                        db_path, extra=(inst, detect_profile_instance_id(profile_dir))
                    )
                    if conflict_error:
                        self._last_error = conflict_error
                        return {
                            "managed": True,
                            "ready": False,
                            "code": "buyer_identity_conflict",
                            "error": conflict_error,
                            "woke_up": False,
                            "pid": pids[0],
                        }
                current_pid = int(pids[0])
                vault_restored = False
                vault_restore_failed = False
                vault_account_configured = bool(
                    _normalize_vault_account(cfg.get("vault_account"))
                )
                if vault_account_configured and self._vault_restored_pid != current_pid:
                    # 同一 PID 上次回灌失败（或 hide 重启后尚未回灌成功）时继续重试，
                    # 只有 restore_vault_snapshot 返回 ok=True 才记录已回灌。
                    restore_inst = self._vault_instance_id(db_path, inst)
                    if restore_inst:
                        vault_restored = self._restore_vault_for_pid(
                            db_path,
                            current_pid=current_pid,
                            instance_id=restore_inst,
                            retry=False,
                        )
                        vault_restore_failed = not vault_restored
                    else:
                        vault_restore_failed = True
                autofill_relogin = self._maybe_autofill_relogin_for_collection(
                    db_path,
                    cfg,
                    bid,
                    vault_restore_failed=vault_restore_failed,
                    recover_login=recover_login,
                )
                result: dict[str, Any] = {
                    "managed": True,
                    "ready": True,
                    "woke_up": False,
                    "pid": current_pid,
                    "vault_restored": vault_restored,
                }
                if autofill_relogin is not None:
                    result["autofill_relogin"] = autofill_relogin
                return result

            if not auto_extension_loaded and (not ext.get("installed") or not ext.get("enabled")):
                error = (
                    "买家专用后台浏览器尚未加载取数桥插件，请先打开买家浏览器登录/配置窗加载一次插件。"
                    if self.role == "buyer"
                    else "专用后台浏览器尚未加载取数桥插件，请先在「账号与连接 → 专用后台浏览器」点击「打开登录/配置窗」加载一次插件。"
                )
                if bid == "cft" and ext_dir is None:
                    error = f"{error}{EXTENSION_DIR_MISSING_ERROR}"
                return {
                    "managed": True,
                    "ready": False,
                    "error": error,
                }

            if need_cft_switch or buyer_needs_headless:
                # Linux 买家可见窗口或旧普通窗口必须切换为真实无头后台；CfT 切换沿用原逻辑。
                reason = "mode_switch" if buyer_needs_headless else "cft_switch"
                stop_res = self.stop(db_path, reason=reason)
                if not stop_res.get("ok"):
                    error = str(stop_res.get("error") or "专用浏览器旧进程未能退出，请稍后重试")
                    self._last_error = error
                    return {"managed": True, "ready": False, "error": error, "woke_up": False}

            if self.role == "buyer":
                res = self.start(
                    db_path, visible=False, urls=[BUYER_HOME_URL], restore_session=False
                )
            else:
                res = self.start(db_path, visible=False)
            if not res.get("ok"):
                failure: dict[str, Any] = {
                    "managed": True,
                    "ready": False,
                    "error": res.get("error") or "专用浏览器启动失败",
                }
                if res.get("code"):
                    failure["code"] = str(res.get("code"))
                return failure

            # Give the extension service worker a brief moment to boot and connect to the bridge port
            time.sleep(3.5)
            if not self._process_alive(self._proc, profile_dir):
                self._proc = None
                self._tracked_pid = None
                self._tracked_profile = None
                self._debug_port = None
                self._debug_port_pid = None
                self._visible = False
                self._vault_restored_pid = None
                self._save_persisted_state(profile_dir, None, False)
                error = "专用浏览器启动后异常退出"
                self._last_error = error
                return {"managed": True, "ready": False, "error": error, "woke_up": False}
            inst = self._maybe_persist_instance_binding(db_path, profile_dir)
            if self.role == "buyer":
                conflict_error = self._buyer_conflict_for_candidates(
                    db_path, extra=(inst, detect_profile_instance_id(profile_dir))
                )
                if conflict_error:
                    self._last_error = conflict_error
                    try:
                        self.stop(db_path, reason="instance_conflict")
                    except Exception:
                        pass
                    return {
                        "managed": True,
                        "ready": False,
                        "code": "buyer_identity_conflict",
                        "error": conflict_error,
                        "woke_up": False,
                    }
            vault_restored = False
            vault_restore_failed = False
            vault_account_configured = bool(
                _normalize_vault_account(cfg.get("vault_account"))
            )
            if vault_account_configured:
                # 冷唤醒后先确认实例已识别，再回灌；首次失败等待后自动重试一次。
                restore_inst = self._confirm_restore_instance_id(
                    db_path, profile_dir, inst, wait=True
                )
                if restore_inst:
                    vault_restored = self._restore_vault_for_pid(
                        db_path,
                        current_pid=self._running_pid(profile_dir, res),
                        instance_id=restore_inst,
                        retry=True,
                    )
                vault_restore_failed = not vault_restored
            autofill_relogin = self._maybe_autofill_relogin_for_collection(
                db_path,
                cfg,
                bid,
                vault_restore_failed=vault_restore_failed,
                recover_login=recover_login,
            )
            result = {
                "managed": True,
                "ready": True,
                "woke_up": True,
                "pid": res.get("pid"),
                "vault_restored": vault_restored,
            }
            if autofill_relogin is not None:
                result["autofill_relogin"] = autofill_relogin
            return result

    @session_operation(method=True)
    def maybe_idle_release(
        self,
        db_path: Path = DEFAULT_DB,
        *,
        is_busy: bool = False,
        now_mono: float | None = None,
    ) -> dict[str, Any]:
        """Release dedicated browser memory when idle_release=True and idle threshold is exceeded."""
        cfg = self._config(db_path)
        if not cfg.get("enabled") or not cfg.get("idle_release"):
            return {"released": False, "reason": "disabled"}
        if is_busy:
            self.mark_activity()
            return {"released": False, "reason": "busy"}

        with self._lock, self._track_busy("maybe_idle_release"):
            try:
                profile_dir = self._profile_dir(db_path)
            except ValueError as exc:
                return {"released": False, "reason": "profile_conflict", "error": str(exc)}
            pids = self._active_pids(profile_dir)
            if not pids:
                return {"released": False, "reason": "not_running"}
            # Never auto-close while the user has the login/setup window visibly open
            visible = self._visible or (os.name == "nt" and _win_any_window_visible(set(pids)))
            if not visible and os.name != "nt":
                visible = bool(self._load_persisted_state(profile_dir).get("visible"))
            if visible:
                self._visible = True
                return {"released": False, "reason": "window_visible"}
            cur = time.monotonic() if now_mono is None else now_mono
            if self._last_activity <= 0:
                self._last_activity = cur
                return {"released": False, "reason": "just_initialized"}
            idle_sec = cur - self._last_activity
            threshold = int(cfg.get("idle_minutes") or 10) * 60
            if idle_sec < threshold:
                return {"released": False, "reason": "below_threshold", "idle_seconds": int(idle_sec)}
            res = self.stop(db_path, reason="idle_release")
            return {"released": bool(res.get("ok")), "reason": "idle_release", "idle_seconds": int(idle_sec)}

    def get_effective_binding(self, db_path: Path = DEFAULT_DB) -> str:
        """Return the instanceId to pass as TB_BROWSER when dedicated browser mode is enabled."""
        cfg = self._config(db_path)
        if not cfg.get("enabled"):
            return ""
        try:
            profile_dir = self._profile_dir(db_path)
        except ValueError as exc:
            self._last_error = str(exc)
            return ""
        detected = detect_profile_instance_id(profile_dir)
        conflict_error = self._buyer_conflict_for_candidates(
            db_path, extra=(cfg.get("bind_instance"), detected)
        )
        if conflict_error:
            self._last_error = conflict_error
            return ""
        return str(cfg.get("bind_instance") or "") or detected

    def session_generation(self, db_path: Path) -> tuple:
        """Current managed-browser process and DevTools endpoint, without rebinding."""
        with self._lock:
            profile_dir = self._profile_dir(db_path)
            pids = self._active_pids(profile_dir)
            port: int | None = None
            if self.role == "shop":
                active = self._owned_active_pids(profile_dir, pids)
                ports = {
                    candidate
                    for candidate in (
                        self._debug_port_from_process(profile_dir, pid)
                        for pid in active
                    )
                    if candidate is not None
                }
                if len(ports) == 1:
                    port = next(iter(ports))
            return tuple(sorted(pids)), port

    @contextlib.contextmanager
    def _track_busy(self, op_name: str):
        """Mark a long lifecycle operation as running and invalidate cached status on exit."""
        prev = self._busy_op
        self._busy_op = op_name
        try:
            yield
        finally:
            self._busy_op = prev
            self.invalidate_status_cache()

    def invalidate_status_cache(self, db_path: Path | None = None) -> None:
        """Drop cached status snapshots while keeping the last stable fallback snapshot."""
        with self._status_cache_lock:
            self._cache_gen += 1
            if db_path is None:
                self._status_cache.clear()
                return
            try:
                path_key = str(Path(db_path).expanduser().resolve())
            except Exception:
                path_key = str(db_path)
            for key in [k for k in self._status_cache if k[0] == path_key]:
                self._status_cache.pop(key, None)

    def apply_config_update(
        self, db_path: Path, config: dict[str, Any] | None = None,
    ) -> None:
        """Atomically invalidate cached status and apply a saved config snapshot."""
        path_key = self._status_cache_key(db_path, False)[0]
        with self._status_cache_lock:
            self._cache_gen += 1
            for key in [k for k in self._status_cache if k[0] == path_key]:
                self._status_cache.pop(key, None)
            if not isinstance(config, dict):
                return
            self._last_known_config[path_key] = copy.deepcopy(config)
            snapshot = self._last_stable_snapshot.get(path_key)
            if snapshot is None:
                return
            snapshot["config"] = copy.deepcopy(config)
            snapshot["vault_account"] = str(config.get("vault_account") or "")
            if not snapshot.get("conflict"):
                snapshot["effective_binding"] = str(
                    config.get("bind_instance") or snapshot.get("detected_instance_id") or ""
                )

    def patch_stable_snapshot_config(self, db_path: Path, config: dict[str, Any]) -> None:
        """Backward-compatible wrapper for atomic config cache updates."""
        self.apply_config_update(db_path, config)

    @staticmethod
    def _status_cache_key(db_path: Path, include_memory: bool) -> tuple[str, bool]:
        try:
            resolved = str(Path(db_path).expanduser().resolve())
        except Exception:
            resolved = str(db_path)
        return (resolved, bool(include_memory))

    @staticmethod
    def _virtual_display_running_fast() -> bool:
        """Read virtual-display state without blocking on its lifecycle lock."""
        try:
            return bool(virtual_display.is_running(nonblocking=True))
        except TypeError:
            try:
                return bool(virtual_display.is_running())
            except Exception:
                return False
        except Exception:
            return False

    @staticmethod
    def _cft_cache_matches(snapshot: dict[str, Any], live_cft: dict[str, Any]) -> bool:
        cached_cft = snapshot.get("cft")
        if not isinstance(cached_cft, dict):
            return False
        for key in ("installing", "status", "stage", "version", "error", "installed"):
            if key in live_cft and cached_cft.get(key) != live_cft.get(key):
                return False
        return True

    def _fresh_cache_entry(
        self, cache_key: tuple[str, bool], max_age: float
    ) -> dict[str, Any] | None:
        if max_age <= 0:
            return None
        live_cft = _cft_install_state()
        now = time.monotonic()
        with self._status_cache_lock:
            entry = self._status_cache.get(cache_key)
            if entry is None or (now - entry[0]) > max_age:
                return None
            if not self._cft_cache_matches(entry[1], live_cft):
                self._status_cache.pop(cache_key, None)
                return None
            return copy.deepcopy(entry[1])

    def _stable_snapshot_copy(self, cache_key: tuple[str, bool]) -> dict[str, Any] | None:
        with self._status_cache_lock:
            snapshot = self._last_stable_snapshot.get(cache_key[0])
            if snapshot is None:
                return None
            result = copy.deepcopy(snapshot)
        live_cft = _cft_install_state()
        cft = result.get("cft")
        if isinstance(cft, dict):
            cft.update(live_cft)
        return result

    def _pending_status(
        self,
        cache_key: tuple[str, bool],
        *,
        config: dict[str, Any] | None = None,
        busy_op: str | None = None,
    ) -> dict[str, Any]:
        """Lock-free, I/O-free placeholder used while a probe is unavailable."""
        if config is None:
            with self._status_cache_lock:
                known = self._last_known_config.get(cache_key[0])
                if known is not None:
                    config = copy.deepcopy(known)
        if config is None:
            config = _default_browser_config(self.role)
        return {
            "role": self.role,
            "platform": _platform_name(),
            "has_display": _has_linux_display(),
            "virtual_display_available": False,
            "virtual_display_running": False,
            "supported": None,
            "config": config,
            "detected_browsers": [],
            "resolved_browser": "",
            "resolved_binary": "",
            "profile_dir": "",
            "extension_path": str(ALIMAMA_ROOT / "extension" / "unpacked"),
            "extension_dir": "",
            "extension_installed": None,
            "extension_enabled": None,
            "extension_auto_loaded": False,
            "extension_auto_load_error": "",
            "extension_manual_setup_required": False,
            "extension_version": "",
            "cft": {**_CFT_INFO_DEFAULTS, **_CFT_INSTALL_STATE_DEFAULTS},
            "detected_instance_id": "",
            "effective_binding": str((config or {}).get("bind_instance") or ""),
            "vault_account": str((config or {}).get("vault_account") or ""),
            "conflict": None,
            "running": False,
            "visible": False,
            "pid": None,
            "memory_mb": None,
            "idle_seconds": None,
            "started_at": "",
            "last_error": "",
            "busy": True,
            "busy_op": busy_op if busy_op is not None else (self._busy_op or "refresh"),
            "pending": True,
        }

    def _cold_pending_status(
        self, db_path: Path, cache_key: tuple[str, bool]
    ) -> dict[str, Any]:
        """Pending status for a cold non-blocking GET; never reads SQLite."""
        config: dict[str, Any] | None = None
        with self._status_cache_lock:
            known = self._last_known_config.get(cache_key[0])
            if known is not None:
                config = copy.deepcopy(known)
        if config is None:
            config = _default_browser_config(self.role)
        return self._pending_status(
            cache_key, config=config, busy_op=self._busy_op or "refresh"
        )

    def _busy_fallback_status(self, cache_key: tuple[str, bool]) -> dict[str, Any]:
        """Return a strictly lock-free/I/O-free busy snapshot immediately."""
        snapshot = self._stable_snapshot_copy(cache_key)
        if snapshot is not None:
            snapshot["busy"] = True
            snapshot["busy_op"] = self._busy_op
            return snapshot
        return self._pending_status(cache_key, busy_op=self._busy_op)

    def _publish_status(
        self,
        cache_key: tuple[str, bool],
        start_gen: int,
        snapshot: dict[str, Any],
    ) -> bool:
        now = time.monotonic()
        full = isinstance(snapshot, dict) and "config" in snapshot and "error" not in snapshot
        with self._status_cache_lock:
            if self._cache_gen != start_gen:
                return False
            self._status_cache[cache_key] = (now, copy.deepcopy(snapshot))
            if full:
                self._last_stable_snapshot[cache_key[0]] = copy.deepcopy(snapshot)
                cfg = snapshot.get("config")
                if isinstance(cfg, dict):
                    self._last_known_config[cache_key[0]] = copy.deepcopy(cfg)
            return True

    def _schedule_background_refresh(
        self, db_path: Path, cache_key: tuple[str, bool], include_memory: bool
    ) -> bool:
        with self._status_cache_lock:
            if cache_key in self._refresh_inflight:
                return False
            self._refresh_inflight.add(cache_key)
        try:
            thread = threading.Thread(
                target=self._background_refresh_worker,
                args=(db_path, include_memory, cache_key),
                name=f"miao-status-refresh-{self.role}",
                daemon=True,
            )
            thread.start()
        except Exception:
            with self._status_cache_lock:
                self._refresh_inflight.discard(cache_key)
            _LOGGER.warning("启动托管浏览器状态后台刷新失败", exc_info=True)
            return False
        return True

    def _background_refresh_worker(
        self, db_path: Path, include_memory: bool, cache_key: tuple[str, bool]
    ) -> None:
        published = False
        generation_changed = False
        try:
            with self._lock:
                prev_busy = self._busy_op
                self._busy_op = prev_busy or "refresh"
                try:
                    with self._status_cache_lock:
                        start_gen = self._cache_gen
                    snapshot = self._compute_status_locked(
                        db_path, include_memory=include_memory
                    )
                    published = self._publish_status(cache_key, start_gen, snapshot)
                    generation_changed = not published
                finally:
                    self._busy_op = prev_busy
        except Exception:
            _LOGGER.warning("后台刷新托管浏览器状态失败", exc_info=True)
        finally:
            with self._status_cache_lock:
                self._refresh_inflight.discard(cache_key)
        if generation_changed:
            # The cache was invalidated mid-probe; schedule one fresh refresh.
            self._schedule_background_refresh(db_path, cache_key, include_memory)

    def _compute_status_locked(self, db_path: Path, *, include_memory: bool) -> dict[str, Any]:
        """Compute a live status snapshot; caller must hold ``self._lock``."""
        try:
            cfg = self._config(db_path)
            profile_dir = self._profile_dir(db_path)
        except ValueError as exc:
            return {
                "role": self.role,
                "platform": _platform_name(),
                "supported": False,
                "conflict": False,
                "error": str(exc),
                "last_error": str(exc),
            }
        # 单次状态计算内复用昂贵的检测结果，避免重复探测 CfT / 读取 Profile 偏好。
        cft_state_before = _cft_install_state()
        cft_info = _cft_find_installed(db_path)
        detected = detect_installed_browsers(db_path, cft_info=cft_info)
        cft_state = _cft_install_state()
        if cft_state != cft_state_before:
            # Installation state changed while probing disk; re-read once so the
            # snapshot cannot combine pre-install disk info with terminal state.
            cft_info = _cft_find_installed(db_path)
            detected = detect_installed_browsers(db_path, cft_info=cft_info)
        bid, binary = self._resolve_binary(
            cfg, detected=detected, db_path=db_path, cft_info=cft_info
        )
        extension_dir = _resolve_extension_unpacked_dir()
        ext = inspect_profile_extension(profile_dir)
        detected_inst = detect_profile_instance_id(profile_dir, ext_info=ext)
        pids = self._active_pids(profile_dir)
        running = bool(pids)
        if running:
            # 以实际运行进程为准：必须是 CfT 且带目标 unpacked 的 --load-extension 才算自动加载。
            if extension_dir is not None and (bid == "cft" or (self.role == "buyer" and cft_info.get("installed"))):
                cft_needle = str(cft_info.get("binary_path") or "") or (binary if bid == "cft" else "")
                extension_auto_loaded = bool(
                    _running_process_uses_cft(
                        pids, cft_binary=cft_needle, extension_dir=extension_dir
                    )
                )
            else:
                extension_auto_loaded = False
        else:
            extension_auto_loaded = bool(bid == "cft" and extension_dir is not None)
        extension_auto_load_error = ""
        if bid == "cft" and extension_dir is None:
            extension_auto_load_error = EXTENSION_DIR_MISSING_ERROR
        conflict_error = self._buyer_conflict_for_candidates(
            db_path, extra=(cfg.get("bind_instance"), detected_inst)
        )
        if running and os.name == "nt":
            self._visible = _win_any_window_visible(set(pids))
        elif not running:
            self._visible = False
        idle_sec = int(max(0.0, time.monotonic() - self._last_activity)) if (running and self._last_activity > 0) else None
        mem_mb = _win_profile_memory_mb(profile_dir) if (include_memory and running and os.name == "nt") else None
        return {
            "role": self.role,
            "platform": _platform_name(),
            "has_display": _has_linux_display(),
            "virtual_display_available": bool(
                sys.platform.startswith("linux")
                and not _has_linux_display()
                and virtual_display.is_available()
            ),
            "virtual_display_running": self._virtual_display_running_fast(),
            "supported": bool(binary) if self.role == "buyer" else is_supported(self.role, db_path=db_path, cft_info=cft_info),
            "config": cfg,
            "detected_browsers": detected,
            "resolved_browser": bid,
            "resolved_binary": binary,
            "profile_dir": str(profile_dir),
            "extension_path": str(ALIMAMA_ROOT / "extension" / "unpacked"),
            "extension_dir": str(extension_dir or ""),
            "extension_installed": bool(ext.get("installed")) or extension_auto_loaded,
            "extension_enabled": bool(ext.get("enabled")) or extension_auto_loaded,
            "extension_auto_loaded": extension_auto_loaded,
            "extension_auto_load_error": extension_auto_load_error,
            "extension_manual_setup_required": bool(bid == "cft" and extension_dir is None),
            "extension_version": str(ext.get("version") or ""),
            "cft": {**cft_info, **cft_state},
            "detected_instance_id": detected_inst,
            "effective_binding": "" if conflict_error else (cfg.get("bind_instance") or detected_inst),
            "vault_account": str(cfg.get("vault_account") or ""),
            "conflict": bool(conflict_error),
            "running": running,
            "visible": bool(self._visible) if running else False,
            "pid": pids[0] if pids else None,
            "memory_mb": mem_mb,
            "idle_seconds": idle_sec,
            "started_at": self._started_at if running else "",
            "last_error": self._last_error,
        }

    def get_status(
        self,
        db_path: Path = DEFAULT_DB,
        *,
        include_memory: bool = False,
        max_age: float = 0.0,
        nonblocking: bool = False,
        force_refresh: bool = False,
    ) -> dict[str, Any]:
        cache_key = self._status_cache_key(db_path, include_memory)
        if nonblocking:
            # Request threads never run foreground process/profile probes.
            if self._busy_op:
                return self._busy_fallback_status(cache_key)
            if not self._lock.acquire(blocking=False):
                return self._busy_fallback_status(cache_key)
            try:
                if max_age > 0 and not force_refresh:
                    fresh = self._fresh_cache_entry(cache_key, max_age)
                    if fresh is not None:
                        return fresh
                if force_refresh and max_age > 0:
                    cached = self._fresh_cache_entry(cache_key, max_age)
                    if cached is not None:
                        self._schedule_background_refresh(db_path, cache_key, include_memory)
                        return cached
                stable = self._stable_snapshot_copy(cache_key)
                if stable is not None:
                    self._schedule_background_refresh(db_path, cache_key, include_memory)
                    return stable
                pending = self._cold_pending_status(db_path, cache_key)
                self._schedule_background_refresh(db_path, cache_key, include_memory)
                return pending
            finally:
                self._lock.release()
        if max_age > 0 and not force_refresh:
            if self._busy_op:
                return self._busy_fallback_status(cache_key)
            fresh = self._fresh_cache_entry(cache_key, max_age)
            if fresh is not None:
                if not self._lock.acquire(blocking=False):
                    return self._busy_fallback_status(cache_key)
                self._lock.release()
                return fresh
        self._lock.acquire()
        try:
            with self._status_cache_lock:
                start_gen = self._cache_gen
            snapshot = self._compute_status_locked(db_path, include_memory=include_memory)
            self._publish_status(cache_key, start_gen, snapshot)
            return snapshot
        finally:
            self._lock.release()


_MANAGER = ManagedBrowserManager(role="shop")
_BUYER_MANAGER = ManagedBrowserManager(role="buyer")


def _maybe_stop_virtual_display() -> None:
    """Stop on-demand virtual display when neither shop nor buyer has a visible window open."""
    if not virtual_display.is_running():
        return
    if not _MANAGER._visible and not _BUYER_MANAGER._visible:
        virtual_display.stop()


def get_manager(role: str = "shop") -> ManagedBrowserManager:
    return _BUYER_MANAGER if _normalize_role(role) == "buyer" else _MANAGER


def get_buyer_manager() -> ManagedBrowserManager:
    return _BUYER_MANAGER


def on_server_startup(db_path: Path = DEFAULT_DB) -> None:
    """Auto-start the hidden dedicated browser on Miao startup when configured for resident mode."""
    if _platform_name() != "windows":
        return
    cfg = get_browser_config(db_path)
    if not cfg.get("enabled") or not cfg.get("auto_start") or cfg.get("idle_release"):
        return
    ext = inspect_profile_extension(get_profile_dir(db_path))
    if not ext.get("installed") or not ext.get("enabled"):
        return

    def _boot() -> None:
        try:
            res = _MANAGER.start(db_path, visible=False)
            if res.get("ok"):
                print(f"[{datetime.now(CN).strftime('%H:%M:%S')}] 专用后台浏览器已隐身启动（PID={res.get('pid') or _MANAGER.get_status(db_path).get('pid')}）", flush=True)
            else:
                print(f"[{datetime.now(CN).strftime('%H:%M:%S')}] 专用后台浏览器自动启动失败：{res.get('error')}", flush=True)
        except Exception as exc:
            print(f"[{datetime.now(CN).strftime('%H:%M:%S')}] 专用后台浏览器启动异常：{exc}", flush=True)

    threading.Thread(target=_boot, name="miao-browser-autostart", daemon=True).start()
