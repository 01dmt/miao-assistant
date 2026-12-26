"""受管店铺浏览器（role=shop）登录会话的只读访问与受控自动补登入口。

启用受管店铺浏览器后，千牛查单必须使用该店铺浏览器自己的已登录会话，不能
回退到系统 Chrome，也不能误用买家浏览器。本模块只做以下事情：

* 读取 ``role="shop"`` 的受管浏览器配置，确认是否启用受管模式；
* 只读检查现有 ``ManagedBrowserManager`` 的店铺浏览器是否已经运行（不唤醒、
  不恢复/回灌会话、不写绑定）；
* 只连接店铺浏览器自己的本机回环 DevTools 端口，按固定的订单列表/详情/快照
  目标 URL 读取会话 Cookie（不读取全量浏览器 Cookie，不跟随重定向，不落盘）；
* 只保留淘宝/天猫/阿里域名且路径为根路径的 Cookie（非根路径直接排除，避免
  HTTP jar 把窄路径 Cookie 扩展到详情/快照接口），并要求存在 ``unb`` 与
  ``cookie2``；
* 仅在明确掉登、配置已开启自动补登、当前运行实例与目标店铺显式绑定一致
  且通过并发去重/冷却门控时，调用现有 ``role="shop"`` 的
  ``attempt_autofill_relogin(db_path, save_vault=False)``；不启动采集、
  不切换账号、不改写账号绑定/受管配置/会话快照，也不做新的凭据操作；
* 所有失败都转为固定中文提示，不返回、不记录 Cookie/token 原文。

本模块不写数据库，不修改浏览器配置、绑定或快照；自动补登沿用现有
``autofill_recovery`` 的冷却记录文件。
"""
from __future__ import annotations

import http.client
import json
import re
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from . import browser as managed_browser
from .db import read_connection

# 测试/调用方可注入；为空时在调用时从 autofill_recovery 读取现有回环 CDP 客户端。
_CdpClient = None

MANAGED_LOGIN_WINDOW_PROMPT = "请打开店铺登录窗"
MANAGED_NEED_AUTH_ERROR = (
    "千牛订单查询需要重新授权，请打开店铺登录窗，在千牛卖家中心 → 已卖出宝贝确认登录或完成授权后重试"
)
MANAGED_BROWSER_NOT_READY = (
    "店铺专用浏览器未启动，请点击打开店铺登录窗完成登录或授权后重试"
)
MANAGED_SESSION_UNAVAILABLE = (
    "无法读取店铺专用浏览器的登录会话，请打开店铺登录窗后重试"
)
MANAGED_LOGIN_REQUIRED = (
    "店铺专用浏览器未登录千牛，请打开店铺登录窗登录后重试"
)
MANAGED_SESSION_READ_FAILED = (
    "读取店铺专用浏览器登录会话失败，请打开店铺登录窗后重试"
)
MANAGED_CONFIG_CHANGED = (
    "店铺专用浏览器受管配置已变化，请打开店铺登录窗后重试"
)
MANAGED_CONFIG_ERROR = (
    "无法读取店铺专用浏览器受管配置，请打开店铺登录窗确认配置后重试"
)
MANAGED_INSTANCE_UNVERIFIED = (
    "无法确认店铺专用浏览器实例归属，请打开店铺登录窗后重试"
)
MANAGED_INSTANCE_MISMATCH = (
    "店铺专用浏览器实例与店铺配置不一致，请打开店铺登录窗确认配置后重试"
)
MANAGED_COLLECTION_BUSY = (
    "当前有采集或账号会话操作正在运行，请稍后重试；如仍无法查询请打开店铺登录窗确认登录后重试"
)
RELOGIN_BINDING_MISMATCH = (
    "当前受管店铺实例与目标店铺绑定不一致或身份无法确认，已拒绝自动补登，"
    "请打开店铺登录窗确认配置后重试"
)
RELOGIN_CHALLENGE = (
    "检测到滑块或安全验证，已停止自动补登，请打开店铺登录窗手动完成验证后重试"
)
RELOGIN_COOLDOWN = "自动补登冷却中，请稍后重试或打开店铺登录窗手动登录"
RELOGIN_UNSUPPORTED = (
    "当前受管店铺浏览器自动补登不支持千牛页面（需内置 CfT 浏览器并已保存登录密码），"
    "请打开店铺登录窗手动登录后重试"
)
RELOGIN_NOT_RUNNING = (
    "店铺专用浏览器未运行或调试端口不可用，请打开店铺登录窗确认登录后重试"
)
RELOGIN_UNCONFIRMED = (
    "自动补登未确认成功（现有自动补登仅确认淘宝通用登录页，不识别千牛页面），"
    "请打开店铺登录窗手动登录后重试"
)
RELOGIN_BUSY = "自动补登正在进行，请稍后重试或打开店铺登录窗手动登录"
RELOGIN_NO_TARGET_SHOP = (
    "未指定目标店铺，已拒绝自动补登，请打开店铺登录窗确认目标店铺后重试"
)
RELOGIN_COLLECTION_BUSY = (
    "当前有采集或账号会话操作正在运行，已跳过自动补登，"
    "请稍后重试或打开店铺登录窗手动登录"
)
RELOGIN_FAILED = "自动补登未成功，请打开店铺登录窗手动登录后重试"

_DOMAIN_SUFFIXES = ("taobao.com", "tmall.com", "alibaba.com", "alimama.com")
COOKIE_SCOPE_URLS = (
    "https://trade.taobao.com/trade/itemlist/asyncSold.htm"
    "?event_submit_do_query=1&_input_charset=utf8",
    "https://trade.taobao.com/detail/orderDetailQianNiu.htm",
    "https://trade.taobao.com/trade/detail/tradeSnap.htm",
)
_MAX_CDP_JSON_BYTES = 4 * 1024 * 1024
_MIN_DEBUG_PORT = 1024
_MAX_DEBUG_PORT = 65535
_RELOGIN_LOCK = threading.Lock()
_RELOGIN_FLIGHTS: dict[tuple[str, str], dict[str, Any]] = {}
_RELOGIN_FALLBACK_COOLDOWN: dict[tuple[str, str], float] = {}
_RELOGIN_FALLBACK_COOLDOWN_SECONDS = 1800
_UNSPECIFIED_TARGET_SHOPS = frozenset({"默认店铺"})


class ManagedSessionError(RuntimeError):
    """受管店铺浏览器会话不可用；消息为固定中文提示，不含凭据。"""


def _db_path(value: object) -> Path | None:
    if value is None:
        return None
    try:
        text = str(value)
    except Exception:
        return None
    if not text or text == ":memory:":
        return None
    try:
        return Path(value).expanduser()  # type: ignore[arg-type]
    except (TypeError, ValueError, OSError):
        return None


def is_managed_shop_browser(db_path: object) -> bool:
    """Whether the shop-role managed browser is enabled for this database.

    Only reads the ``role="shop"`` configuration; the buyer browser setting is
    never consulted and can never enable this path. Unreadable or malformed
    configuration fails closed instead of silently falling back to system
    Chrome.
    """
    path = _db_path(db_path)
    if path is None:
        return False
    _read_saved_shop_config(path)
    try:
        cfg = managed_browser.get_browser_config(path, role="shop")
    except Exception:
        raise ManagedSessionError(MANAGED_CONFIG_ERROR) from None
    if not isinstance(cfg, dict):
        raise ManagedSessionError(MANAGED_CONFIG_ERROR)
    enabled = cfg.get("enabled", False)
    if not isinstance(enabled, bool):
        raise ManagedSessionError(MANAGED_CONFIG_ERROR)
    return enabled


def _shop_config(db_path: Path) -> dict[str, Any]:
    """Read the shop browser config or fail closed with a fixed prompt."""
    _read_saved_shop_config(db_path)
    try:
        cfg = managed_browser.get_browser_config(db_path, role="shop")
    except Exception:
        raise ManagedSessionError(MANAGED_CONFIG_ERROR) from None
    if not isinstance(cfg, dict):
        raise ManagedSessionError(MANAGED_CONFIG_ERROR)
    enabled = cfg.get("enabled", False)
    if not isinstance(enabled, bool):
        raise ManagedSessionError(MANAGED_CONFIG_ERROR)
    if not enabled:
        raise ManagedSessionError(MANAGED_CONFIG_CHANGED)
    return cfg


_SHOP_SETTINGS_KEY = getattr(managed_browser, "SETTINGS_KEY", "managed_browser_config")


def _validate_saved_shop_config(saved: dict[str, Any]) -> None:
    expected_types: dict[str, type] = {
        "enabled": bool,
        "browser": str,
        "binary_path": str,
        "idle_release": bool,
        "idle_minutes": int,
        "auto_start": bool,
        "bind_instance": str,
        "vault_account": str,
        "auto_relogin": bool,
        "platform": str,
    }
    for key, expected in expected_types.items():
        if key not in saved:
            continue
        value = saved[key]
        if expected is int:
            if isinstance(value, bool) or not isinstance(value, int):
                raise ManagedSessionError(MANAGED_CONFIG_ERROR)
        elif not isinstance(value, expected):
            raise ManagedSessionError(MANAGED_CONFIG_ERROR)


def _read_saved_shop_config(path: Path) -> dict[str, Any] | None:
    """Read the raw shop browser config row, rejecting malformed stored JSON.

    ``browser.get_browser_config`` intentionally falls back to defaults for
    unreadable/legacy values. For the managed shop path that would silently
    fall back to system Chrome, so malformed stored config must fail closed.
    """
    if not path.is_file():
        return None
    try:
        with read_connection(path) as conn:
            row = conn.execute(
                "SELECT value_json FROM miao_settings WHERE key = ?",
                (_SHOP_SETTINGS_KEY,),
            ).fetchone()
    except sqlite3.OperationalError as exc:
        if "no such table" in str(exc).lower():
            return None
        raise ManagedSessionError(MANAGED_CONFIG_ERROR) from None
    except sqlite3.DatabaseError:
        raise ManagedSessionError(MANAGED_CONFIG_ERROR) from None
    except Exception:
        raise ManagedSessionError(MANAGED_CONFIG_ERROR) from None
    if row is None:
        return None
    raw = row[0]
    if not isinstance(raw, str):
        raise ManagedSessionError(MANAGED_CONFIG_ERROR)
    try:
        saved = json.loads(raw)
    except Exception:
        raise ManagedSessionError(MANAGED_CONFIG_ERROR) from None
    if not isinstance(saved, dict):
        raise ManagedSessionError(MANAGED_CONFIG_ERROR)
    _validate_saved_shop_config(saved)
    try:
        platform = managed_browser._platform_name()
    except Exception:
        platform = None
    if platform is not None and saved.get("platform", "windows") != platform:
        return None
    return saved


def _normalize_instance(value: object) -> str:
    normalizer = getattr(managed_browser, "_normalize_instance_token", None)
    if callable(normalizer):
        try:
            return str(normalizer(value) or "")
        except Exception:
            return ""
    if not isinstance(value, str):
        return ""
    text = value.strip()
    if (
        not text
        or len(text) > 160
        or not text.isprintable()
        or any(ch.isspace() for ch in text)
        or text.startswith("-")
    ):
        return ""
    return text.lower()


def _validate_manager_role(manager: object) -> None:
    role = getattr(manager, "role", "shop")
    if not isinstance(role, str) or role.strip().lower() != "shop":
        raise ManagedSessionError(MANAGED_INSTANCE_MISMATCH)


def _precheck_shop_identity(db_path: Path, cfg: dict[str, Any]) -> Path:
    """Fail before reading a live session if config and profile instance disagree."""
    try:
        profile_dir = managed_browser.get_profile_dir(db_path, role="shop")
        detected = _normalize_instance(
            managed_browser.detect_profile_instance_id(profile_dir)
        )
    except Exception:
        raise ManagedSessionError(MANAGED_SESSION_UNAVAILABLE) from None
    bound = _normalize_instance(cfg.get("bind_instance"))
    if bound and detected and bound != detected:
        raise ManagedSessionError(MANAGED_INSTANCE_MISMATCH)
    return profile_dir


def _validate_shop_ownership(
    db_path: Path,
    manager: object,
    cfg: dict[str, Any],
    profile_dir: Path | None = None,
) -> Path:
    """Verify the live profile/instance belongs to this shop configuration."""
    _validate_manager_role(manager)
    if profile_dir is None:
        try:
            profile_dir = managed_browser.get_profile_dir(db_path, role="shop")
        except Exception:
            raise ManagedSessionError(MANAGED_SESSION_UNAVAILABLE) from None
    try:
        detected = _normalize_instance(
            managed_browser.detect_profile_instance_id(profile_dir)
        )
    except Exception:
        raise ManagedSessionError(MANAGED_SESSION_UNAVAILABLE) from None
    bound = _normalize_instance(cfg.get("bind_instance"))
    if bound and detected and bound != detected:
        raise ManagedSessionError(MANAGED_INSTANCE_MISMATCH)

    get_binding = getattr(manager, "get_effective_binding", None)
    if callable(get_binding):
        try:
            effective = _normalize_instance(get_binding(db_path))
        except Exception:
            raise ManagedSessionError(MANAGED_SESSION_UNAVAILABLE) from None
        if not effective:
            raise ManagedSessionError(MANAGED_INSTANCE_UNVERIFIED)
    else:
        effective = bound or detected
        if not effective:
            raise ManagedSessionError(MANAGED_INSTANCE_UNVERIFIED)

    if bound and effective != bound:
        raise ManagedSessionError(MANAGED_INSTANCE_MISMATCH)
    if detected and effective != detected:
        raise ManagedSessionError(MANAGED_INSTANCE_MISMATCH)
    return profile_dir


def _shop_manager():
    return managed_browser.get_manager(role="shop")


def _read_active_port(profile_dir: Path) -> int:
    try:
        text = (profile_dir / "DevToolsActivePort").read_text(
            encoding="utf-8", errors="replace"
        )
    except OSError:
        return 0
    lines = text.splitlines()
    if not lines:
        return 0
    value = lines[0].strip()
    if not value.isdigit():
        return 0
    port = int(value)
    return port if _MIN_DEBUG_PORT <= port <= _MAX_DEBUG_PORT else 0


def _profile_active_port(db_path: Path, profile_dir: Path | None = None) -> int:
    if profile_dir is None:
        try:
            profile_dir = managed_browser.get_profile_dir(db_path, role="shop")
        except Exception:
            return 0
    reader = getattr(managed_browser, "_read_devtools_active_port", None)
    if callable(reader):
        try:
            port = int(reader(profile_dir) or 0)
        except Exception:
            port = _read_active_port(profile_dir)
    else:
        port = _read_active_port(profile_dir)
    return port if _MIN_DEBUG_PORT <= port <= _MAX_DEBUG_PORT else 0


def _session_generation(manager: object, db_path: Path) -> tuple:
    """Return ``(pids, port, profile_hint)`` without mutating manager state."""
    get_generation = getattr(manager, "session_generation", None)
    if not callable(get_generation):
        return None, 0, None
    try:
        generation = get_generation(db_path)
    except Exception:
        return None, 0, None
    pids: tuple | None = None
    port = 0
    profile_hint: Path | None = None
    if isinstance(generation, (tuple, list)):
        if len(generation) >= 2:
            raw_pids, raw_port = generation[0], generation[1]
            if raw_pids is not None:
                try:
                    pids = tuple(raw_pids)
                except TypeError:
                    pids = None
            try:
                port = int(raw_port or 0)
            except (TypeError, ValueError):
                port = 0
            if len(generation) >= 3 and isinstance(generation[2], (str, Path)):
                try:
                    profile_hint = Path(generation[2])
                except (TypeError, ValueError, OSError):
                    profile_hint = None
        elif generation is not None:
            try:
                port = int(generation)
            except (TypeError, ValueError):
                port = 0
    elif generation is not None:
        try:
            port = int(generation)
        except (TypeError, ValueError):
            port = 0
    return pids, port, profile_hint


def _same_profile(left: Path, right: Path) -> bool:
    try:
        return left.expanduser().resolve() == right.expanduser().resolve()
    except (OSError, RuntimeError, ValueError):
        return False


def _manager_is_running_readonly(manager: object, db_path: Path) -> bool:
    is_running = getattr(manager, "is_running", None)
    if callable(is_running):
        try:
            return bool(is_running(db_path))
        except Exception:
            return False
    return False


def _has_active_pids(pids: tuple | None) -> bool:
    if not pids:
        return False
    for pid in pids:
        if isinstance(pid, bool):
            continue
        if isinstance(pid, int):
            if pid > 0:
                return True
            continue
        if str(pid).strip() not in ("", "0"):
            return True
    return False


def _active_pid_set(pids: tuple | None) -> set[int]:
    result: set[int] = set()
    for pid in pids or ():
        if isinstance(pid, bool):
            continue
        try:
            value = int(pid)
        except (TypeError, ValueError):
            continue
        if value > 0:
            result.add(value)
    return result


_INVALID_PERSISTED_STATE = object()


def _read_persisted_browser_state(
    manager: object, profile_dir: Path
) -> object:
    """Return the current state dict, None when absent, or an invalid sentinel.

    The on-disk state is authoritative: manager._load_persisted_state can be
    bypassed by a stale in-memory port cache, so read the current file first.
    """
    filename = getattr(
        managed_browser, "STATE_FILENAME", ".miao_browser_state.json"
    )
    path = profile_dir / filename
    if path.is_file():
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            return _INVALID_PERSISTED_STATE
        return data if isinstance(data, dict) else _INVALID_PERSISTED_STATE
    loader = getattr(manager, "_load_persisted_state", None)
    if callable(loader):
        try:
            data = loader(profile_dir)
        except Exception:
            return _INVALID_PERSISTED_STATE
        if isinstance(data, dict):
            return data
        if data is not None:
            return _INVALID_PERSISTED_STATE
    return None


def _state_int(value: object, *, minimum: int, maximum: int) -> int | None:
    if isinstance(value, bool) or not isinstance(value, int):
        return None
    if value < minimum or value > maximum:
        return None
    return value


def _current_state_port(
    manager: object, profile_dir: Path, pids: tuple | None
) -> int:
    """Use only a valid (pid, debug_port) pair matching the active instance."""
    state = _read_persisted_browser_state(manager, profile_dir)
    if not isinstance(state, dict):
        return 0
    state_pid = _state_int(
        state.get("pid"), minimum=1, maximum=2**31 - 1
    )
    state_port = _state_int(
        state.get("debug_port"),
        minimum=_MIN_DEBUG_PORT,
        maximum=_MAX_DEBUG_PORT,
    )
    if state_pid is None or state_port is None:
        return 0
    if pids is not None:
        active_pids = _active_pid_set(pids)
        if not active_pids or state_pid not in active_pids:
            return 0
    else:
        checker = getattr(managed_browser, "_is_pid_alive", None)
        if not callable(checker):
            return 0
        try:
            if not bool(checker(state_pid)):
                return 0
        except Exception:
            return 0
    return state_port


def _resolve_debug_port(
    db_path: Path,
    manager: object,
    profile_dir: Path | None = None,
    generation: tuple | None = None,
) -> int:
    """Return the shop browser's local DevTools port, or 0 when not running."""
    if profile_dir is None:
        try:
            profile_dir = managed_browser.get_profile_dir(db_path, role="shop")
        except Exception:
            return 0
    pids, _generation_port, profile_hint = (
        generation if generation is not None else _session_generation(manager, db_path)
    )
    if profile_hint is not None and not _same_profile(profile_hint, profile_dir):
        return 0
    if pids is not None and not _has_active_pids(pids):
        # 零活动 PID 时，DevToolsActivePort/状态文件都可能是残留，不能连接。
        return 0
    # Never trust the generation port file or manager._resolve_debug_port's
    # in-memory cache: both can be residual or stale across PID restarts.
    # Only the current persisted (pid, debug_port) pair matching the active
    # instance is acceptable evidence.
    return _current_state_port(manager, profile_dir, pids)


def _prepare_shop_browser(
    db_path: Path, manager: object, profile_dir: Path | None = None
) -> tuple:
    """Read-only readiness check; never wakes the browser or restores/writes state."""
    if profile_dir is None:
        try:
            profile_dir = managed_browser.get_profile_dir(db_path, role="shop")
        except Exception:
            raise ManagedSessionError(MANAGED_SESSION_UNAVAILABLE) from None
    generation = _session_generation(manager, db_path)
    pids, _port, profile_hint = generation
    if profile_hint is not None and not _same_profile(profile_hint, profile_dir):
        raise ManagedSessionError(MANAGED_INSTANCE_MISMATCH)
    if pids is not None:
        if not _has_active_pids(pids):
            raise ManagedSessionError(MANAGED_BROWSER_NOT_READY)
        return generation
    if _manager_is_running_readonly(manager, db_path):
        return generation
    raise ManagedSessionError(MANAGED_BROWSER_NOT_READY)


def _valid_ws_url(url: object, port: int, path_prefix: str) -> bool:
    if not isinstance(url, str) or not url:
        return False
    try:
        parsed = urlsplit(url)
    except Exception:
        return False
    if parsed.scheme != "ws":
        return False
    if parsed.username or parsed.password:
        return False
    if (parsed.hostname or "").strip().lower() not in ("127.0.0.1", "localhost"):
        return False
    try:
        parsed_port = parsed.port
    except ValueError:
        return False
    if parsed_port != port:
        return False
    if parsed.query or parsed.fragment:
        return False
    path = parsed.path or ""
    if not path.startswith(path_prefix):
        return False
    suffix = path[len(path_prefix):]
    return bool(suffix) and bool(re.fullmatch(r"[A-Za-z0-9_-]+", suffix))


def _local_cdp_json(port: int, path: str) -> Any:
    """GET one fixed loopback DevTools metadata path without proxy or redirects."""
    if not isinstance(port, int) or isinstance(port, bool):
        raise ManagedSessionError(MANAGED_SESSION_UNAVAILABLE)
    if not (_MIN_DEBUG_PORT <= port <= _MAX_DEBUG_PORT):
        raise ManagedSessionError(MANAGED_SESSION_UNAVAILABLE)
    if path != "/json/list":
        raise ManagedSessionError(MANAGED_SESSION_UNAVAILABLE)
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=3.0)
    try:
        conn.request("GET", path, headers={"Accept": "application/json"})
        response = conn.getresponse()
        if response.status != 200:
            raise ManagedSessionError(MANAGED_SESSION_UNAVAILABLE)
        raw = response.read(_MAX_CDP_JSON_BYTES + 1)
    except ManagedSessionError:
        raise
    except Exception:
        raise ManagedSessionError(MANAGED_SESSION_UNAVAILABLE) from None
    finally:
        try:
            conn.close()
        except Exception:
            pass
    if len(raw) > _MAX_CDP_JSON_BYTES:
        raise ManagedSessionError(MANAGED_SESSION_UNAVAILABLE)
    try:
        return json.loads(raw.decode("utf-8", errors="replace"))
    except Exception:
        raise ManagedSessionError(MANAGED_SESSION_UNAVAILABLE) from None


def _cdp_cookies(
    ws_url: str, method: str, params: dict[str, Any] | None = None
) -> list[dict[str, Any]]:
    if method != "Network.getCookies":
        raise ManagedSessionError(MANAGED_SESSION_UNAVAILABLE)
    if not isinstance(params, dict) or set(params) != {"urls"}:
        raise ManagedSessionError(MANAGED_SESSION_UNAVAILABLE)
    urls = params.get("urls")
    if (
        not isinstance(urls, list)
        or not urls
        or any(
            not isinstance(url, str) or not url.startswith("https://trade.taobao.com/")
            for url in urls
        )
    ):
        raise ManagedSessionError(MANAGED_SESSION_UNAVAILABLE)
    client_cls = _CdpClient
    if client_cls is None:
        try:
            from . import autofill_recovery

            client_cls = getattr(autofill_recovery, "_LocalCdpClient", None)
        except Exception:
            client_cls = None
    if client_cls is None:
        raise ManagedSessionError(MANAGED_SESSION_READ_FAILED)
    try:
        with client_cls(ws_url, timeout=5.0) as client:
            result = client.send(method, dict(params or {}), timeout=5.0)
    except Exception:
        raise ManagedSessionError(MANAGED_SESSION_READ_FAILED) from None
    if not isinstance(result, dict):
        raise ManagedSessionError(MANAGED_SESSION_READ_FAILED)
    cookies = result.get("cookies")
    if not isinstance(cookies, list):
        raise ManagedSessionError(MANAGED_SESSION_READ_FAILED)
    return [cookie for cookie in cookies if isinstance(cookie, dict)]


def _cookie_scope_urls() -> tuple[str, ...]:
    """The fixed order endpoints whose session cookies may be read."""
    try:
        from . import qianniu_orders as orders

        urls = (
            getattr(orders, "ORDER_LIST_URL", ""),
            getattr(orders, "ORDER_DETAIL_URL", ""),
            getattr(orders, "TRADE_SNAP_URL", ""),
        )
        if all(
            isinstance(url, str) and url.startswith("https://trade.taobao.com/")
            for url in urls
        ):
            return tuple(urls)
    except Exception:
        pass
    return COOKIE_SCOPE_URLS


def _fetch_cdp_cookies(port: int) -> list[dict[str, Any]]:
    """Read session cookies only for the fixed order endpoint URLs.

    Uses a page target's ``Network.getCookies`` with an explicit URL allowlist;
    never calls ``Storage.getCookies`` or ``Network.getAllCookies``.
    """
    urls = _cookie_scope_urls()
    if not urls:
        raise ManagedSessionError(MANAGED_SESSION_UNAVAILABLE)
    targets = _local_cdp_json(port, "/json/list")
    if isinstance(targets, list):
        for target in targets:
            if not isinstance(target, dict) or target.get("type") != "page":
                continue
            page_ws = target.get("webSocketDebuggerUrl")
            if not _valid_ws_url(page_ws, port, "/devtools/page/"):
                continue
            try:
                return _cdp_cookies(
                    str(page_ws), "Network.getCookies", {"urls": list(urls)}
                )
            except ManagedSessionError:
                continue
    raise ManagedSessionError(MANAGED_SESSION_UNAVAILABLE)


def _is_taobao_domain(value: object) -> bool:
    raw = str(value or "").lower()
    if not raw or any(ch.isspace() for ch in raw):
        return False
    host = raw.lstrip(".")
    if not host:
        return False
    return any(host == suffix or host.endswith("." + suffix) for suffix in _DOMAIN_SUFFIXES)


def _cookie_path_in_scope(value: object) -> bool:
    """Only root-path cookies are kept: the HTTP jar cannot preserve a narrower path."""
    return isinstance(value, str) and value == "/"


def _filter_taobao_cookies(raw_cookies: object) -> list[tuple[str, str, str]]:
    if not isinstance(raw_cookies, list):
        return []
    cookies: list[tuple[str, str, str]] = []
    seen: set[tuple[str, str, str]] = set()
    for cookie in raw_cookies:
        if not isinstance(cookie, dict):
            continue
        domain = str(cookie.get("domain") or "")
        if not _is_taobao_domain(domain):
            continue
        name = str(cookie.get("name") or "")
        if not name:
            continue
        value = str(cookie.get("value") or "")
        path = str(cookie.get("path") or "/")
        if not _cookie_path_in_scope(path):
            continue
        key = (domain or ".taobao.com", name, path)
        if key in seen:
            continue
        seen.add(key)
        cookies.append((domain or ".taobao.com", name, value))
    return cookies


def _target_shop_binding_instances(
    db_path: Path, shop: str
) -> list[str] | None:
    """Return explicit instance bindings for the target shop.

    ``[]`` means no binding evidence exists; ``None`` means binding evidence
    exists but is invalid/disabled/conflicting and must fail closed.
    """
    instances: list[str] = []
    try:
        from . import account_sources

        record = account_sources.get_shop_source(db_path, shop)
    except Exception:
        return None
    if record is not None:
        if (
            not isinstance(record, dict)
            or record.get("enabled") is not True
            or record.get("shop") != shop
        ):
            return None
        instance = _normalize_instance(record.get("instance_id"))
        if not instance:
            return None
        instances.append(instance)

    try:
        from . import auth

        platform = auth.current_platform()
    except Exception:
        platform = ""
    if platform:
        try:
            with read_connection(db_path) as conn:
                row = conn.execute(
                    "SELECT instance_id, tenant_id, uid FROM review_shop_bindings "
                    "WHERE platform = ? AND shop = ?",
                    (platform, shop),
                ).fetchone()
        except sqlite3.OperationalError as exc:
            message = str(exc).lower()
            if "no such table" in message or "no such column" in message:
                row = None
            else:
                return None
        except Exception:
            return None
        if row is not None:
            instance = _normalize_instance(row[0])
            if not instance:
                return None
            if not (str(row[1] or "").strip() or str(row[2] or "").strip()):
                return None
            instances.append(instance)
    return instances


def _instance_bound_shops(
    db_path: Path, instance_id: str
) -> list[str] | None:
    """Return every shop explicitly bound to this instance on the server side.

    ``None`` means server-side binding evidence is unreadable or malformed and
    the caller must fail closed.  A single bound shop is an unambiguous target;
    multiple bound shops mean the request shop name alone cannot prove which
    shop the shared browser instance is currently serving.
    """
    target = _normalize_instance(instance_id)
    if not target:
        return None
    shops: set[str] = set()
    try:
        from . import account_sources

        listed = account_sources.list_sources(db_path)
    except Exception:
        return None
    if not isinstance(listed, dict):
        return None
    rows = listed.get("shops")
    if rows is None:
        rows = []
    if not isinstance(rows, list):
        return None
    for record in rows:
        if not isinstance(record, dict):
            return None
        shop = record.get("shop")
        if not isinstance(shop, str) or not shop or shop.strip() != shop:
            return None
        if record.get("enabled") is not True:
            continue
        if _normalize_instance(record.get("instance_id")) == target:
            shops.add(shop)

    try:
        from . import auth

        platform = auth.current_platform()
    except Exception:
        return None
    try:
        with read_connection(db_path) as conn:
            rows = conn.execute(
                "SELECT shop, instance_id FROM review_shop_bindings "
                "WHERE platform = ?",
                (platform,),
            ).fetchall()
    except sqlite3.OperationalError as exc:
        message = str(exc).lower()
        if "no such table" in message or "no such column" in message:
            rows = []
        else:
            return None
    except Exception:
        return None
    for shop, instance in rows:
        if not isinstance(shop, str) or not shop or shop.strip() != shop:
            return None
        if _normalize_instance(instance) == target:
            shops.add(shop)
    return sorted(shops)


def _server_confirmed_shop(
    db_path: Path, manager: object, instance_id: str
) -> str:
    """Read an explicit server/browser-manager current-shop confirmation.

    Request parameters and editable local shop names are never used here.
    Managers that do not expose an explicit current-shop confirmation return
    ``""`` and shared instances are refused by the caller.
    """
    for name in ("get_current_shop", "get_current_shop_name", "current_shop"):
        try:
            value = getattr(manager, name, None)
        except Exception:
            continue
        if value is None:
            continue
        if callable(value):
            try:
                value = value(db_path)
            except TypeError:
                try:
                    value = value()
                except Exception:
                    continue
            except Exception:
                continue
        if isinstance(value, dict):
            for key in ("shop", "shop_name", "current_shop"):
                candidate = value.get(key)
                if isinstance(candidate, str) and candidate.strip():
                    value = candidate
                    break
            else:
                continue
        if isinstance(value, str) and value.strip():
            return value.strip()
    return ""


def _configured_auth_shop(db_path: Path) -> str:
    """Read the configured shop name without migrating or rewriting auth config."""
    try:
        with read_connection(db_path) as conn:
            row = conn.execute(
                "SELECT value_json FROM miao_settings WHERE key = 'auth_config'"
            ).fetchone()
    except Exception:
        return ""
    if not row or not isinstance(row[0], str):
        return ""
    try:
        data = json.loads(row[0])
    except Exception:
        return ""
    if not isinstance(data, dict):
        return ""
    profiles = data.get("profiles")
    shop: object = ""
    if isinstance(profiles, dict):
        try:
            platform = managed_browser._platform_name()
        except Exception:
            platform = ""
        entry = profiles.get(platform) if platform else None
        if isinstance(entry, dict):
            shop = entry.get("shop", "")
    else:
        shop = data.get("shop", "")
    return shop.strip() if isinstance(shop, str) else ""


def _effective_shop_binding(
    db_path: Path, manager: object, cfg: dict[str, Any], profile_dir: Path
) -> str:
    get_binding = getattr(manager, "get_effective_binding", None)
    if callable(get_binding):
        try:
            effective = _normalize_instance(get_binding(db_path))
        except Exception:
            raise ManagedSessionError(MANAGED_SESSION_UNAVAILABLE) from None
    else:
        effective = _normalize_instance(cfg.get("bind_instance"))
    if not effective:
        try:
            effective = _normalize_instance(
                managed_browser.detect_profile_instance_id(profile_dir)
            )
        except Exception:
            effective = ""
    if not effective:
        raise ManagedSessionError(MANAGED_INSTANCE_UNVERIFIED)
    return effective


def _relogin_key(db_path: Path, shop: str) -> tuple[str, str]:
    return (str(db_path.expanduser().resolve()), shop)


def _relogin_cooldown_remaining(db_path: Path, key: tuple[str, str]) -> int:
    try:
        from . import autofill_recovery

        getter = getattr(autofill_recovery, "get_cooldown_state", None)
        if callable(getter):
            state = getter(db_path, role="shop")
            if isinstance(state, dict) and state.get("in_cooldown"):
                try:
                    return max(1, int(state.get("remaining_seconds") or 0))
                except Exception:
                    return 1
    except Exception:
        pass
    until = _RELOGIN_FALLBACK_COOLDOWN.get(key)
    if until is None:
        return 0
    remaining = int(until - time.monotonic())
    if remaining <= 0:
        _RELOGIN_FALLBACK_COOLDOWN.pop(key, None)
        return 0
    return remaining


def _record_relogin_cooldown(
    db_path: Path, key: tuple[str, str], reason: str
) -> None:
    try:
        from . import autofill_recovery

        recorder = getattr(autofill_recovery, "_record_attempt", None)
        if callable(recorder):
            recorder(db_path, "shop", reason)
            _RELOGIN_FALLBACK_COOLDOWN.pop(key, None)
            return
    except Exception:
        pass
    _RELOGIN_FALLBACK_COOLDOWN[key] = (
        time.monotonic() + _RELOGIN_FALLBACK_COOLDOWN_SECONDS
    )


def _relogin_result(
    *,
    ok: bool = False,
    attempted: bool = False,
    skipped: bool = False,
    reason: str = "",
    message: str = "",
    remaining_seconds: int = 0,
) -> dict[str, Any]:
    result: dict[str, Any] = {
        "ok": bool(ok),
        "attempted": bool(attempted),
        "skipped": bool(skipped),
        "reason": reason,
        "message": message,
    }
    if remaining_seconds:
        result["remaining_seconds"] = int(remaining_seconds)
    return result


def _normalize_relogin_result(raw: object) -> dict[str, Any]:
    if isinstance(raw, dict) and raw.get("ok") is True:
        return _relogin_result(
            ok=True,
            attempted=True,
            reason="recovered",
        )
    reason = "error"
    remaining = 0
    if isinstance(raw, dict):
        raw_reason = str(raw.get("reason") or "error").strip().lower() or "error"
        safe_reasons = {
            "challenge",
            "cooldown",
            "not_cft",
            "unsupported",
            "not_running",
            "no_debug_port",
            "profile_error",
            "binding_mismatch",
            "identity_mismatch",
            "binding_disabled",
            "collection_busy",
            "in_progress",
            "unconfirmed",
            "no_saved_password",
            "form_missing",
            "agreement",
            "invalid_port",
            "disabled",
            "error",
            "unavailable",
            "config_error",
        }
        reason = raw_reason if raw_reason in safe_reasons else "error"
        try:
            remaining = max(0, int(raw.get("remaining_seconds") or 0))
        except Exception:
            remaining = 0
    if reason == "challenge":
        message = RELOGIN_CHALLENGE
    elif reason == "cooldown":
        message = RELOGIN_COOLDOWN
    elif reason in ("not_cft", "unsupported"):
        message = RELOGIN_UNSUPPORTED
    elif reason in ("not_running", "no_debug_port", "profile_error"):
        message = RELOGIN_NOT_RUNNING
    elif reason in ("binding_mismatch", "identity_mismatch", "binding_disabled"):
        message = RELOGIN_BINDING_MISMATCH
    elif reason in ("collection_busy",):
        message = RELOGIN_COLLECTION_BUSY
    elif reason in ("in_progress",):
        message = RELOGIN_BUSY
    elif reason in (
        "unconfirmed",
        "no_saved_password",
        "form_missing",
        "agreement",
        "invalid_port",
    ):
        message = RELOGIN_UNCONFIRMED
    elif reason == "disabled":
        message = RELOGIN_FAILED
    else:
        message = RELOGIN_FAILED
    return _relogin_result(
        ok=False,
        attempted=True,
        skipped=False,
        reason=reason,
        message=message,
        remaining_seconds=remaining,
    )


def _perform_managed_shop_relogin(
    db_path: Path, shop: str
) -> dict[str, Any]:
    if not shop or shop in _UNSPECIFIED_TARGET_SHOPS:
        # 共享实例必须显式指定目标店铺并核对绑定；不能用默认店铺占位符代替。
        return _relogin_result(
            skipped=True, reason="no_target_shop", message=RELOGIN_NO_TARGET_SHOP
        )
    try:
        cfg = _shop_config(db_path)
    except ManagedSessionError:
        return _relogin_result(skipped=True, reason="config")
    except Exception:
        return _relogin_result(skipped=True, reason="config")
    # 旧版店铺配置可能没有 auto_relogin 字段；main 的
    # DEFAULT_MANAGED_BROWSER_CONFIG / get_browser_config() 将缺省视为 True。
    # 这里沿用同一默认行为，并支持显式 auto_relogin=false 关闭。
    if cfg.get("auto_relogin") is not True:
        return _relogin_result(skipped=True, reason="disabled")
    bindings = _target_shop_binding_instances(db_path, shop)
    if bindings is None:
        return _relogin_result(skipped=True, reason="binding_mismatch")
    if not bindings:
        return _relogin_result(skipped=True, reason="no_binding")
    configured_shop = _configured_auth_shop(db_path)
    if configured_shop and configured_shop != shop:
        return _relogin_result(skipped=True, reason="binding_mismatch")
    try:
        manager = _shop_manager()
        _validate_manager_role(manager)
    except ManagedSessionError as exc:
        message = str(exc)
        if message in (MANAGED_INSTANCE_MISMATCH, MANAGED_INSTANCE_UNVERIFIED):
            return _relogin_result(skipped=True, reason="binding_mismatch")
        return _relogin_result(skipped=True, reason="unavailable")
    except Exception:
        return _relogin_result(skipped=True, reason="unavailable")

    try:
        profile_dir = _precheck_shop_identity(db_path, cfg)
        generation = _prepare_shop_browser(db_path, manager, profile_dir)
        profile_dir = _validate_shop_ownership(db_path, manager, cfg, profile_dir)
        effective = _effective_shop_binding(db_path, manager, cfg, profile_dir)
        port = _resolve_debug_port(
            db_path, manager, profile_dir, generation=generation
        )
    except ManagedSessionError as exc:
        message = str(exc)
        if message in (MANAGED_INSTANCE_MISMATCH, MANAGED_INSTANCE_UNVERIFIED):
            return _relogin_result(skipped=True, reason="binding_mismatch")
        if message in (MANAGED_BROWSER_NOT_READY,):
            return _relogin_result(skipped=True, reason="not_running")
        return _relogin_result(skipped=True, reason="unavailable")
    except Exception:
        return _relogin_result(skipped=True, reason="unavailable")
    if port <= 0:
        return _relogin_result(skipped=True, reason="not_running")

    if any(instance != effective for instance in bindings):
        return _relogin_result(skipped=True, reason="binding_mismatch")
    bound_shops = _instance_bound_shops(db_path, effective)
    if bound_shops is None:
        return _relogin_result(skipped=True, reason="binding_mismatch")
    if shop not in bound_shops:
        # 目标店铺的显式绑定已经过校验；并集用于发现同一实例上的其他店铺。
        bound_shops = sorted(set(bound_shops) | {shop})
    if len(bound_shops) > 1:
        # 共享实例：请求传入的店名不足以授权补登，必须由服务端明确确认
        # 当前店铺就是目标店铺；无法确认或确认不一致时一律拒绝。
        current_shop = configured_shop or _server_confirmed_shop(
            db_path, manager, effective
        )
        if not current_shop or current_shop != shop:
            return _relogin_result(skipped=True, reason="binding_mismatch")

    try:
        from . import collection_lock

        if collection_lock.collection_is_busy(db_path):
            return _relogin_result(skipped=True, reason="collection_busy")
    except Exception:
        pass

    attempt = getattr(manager, "attempt_autofill_relogin", None)
    if not callable(attempt):
        return _relogin_result(skipped=True, reason="unsupported")
    try:
        raw = attempt(db_path, save_vault=False)
    except Exception as exc:
        if exc.__class__.__name__ == "CollectionBusy":
            return _relogin_result(
                attempted=True, reason="collection_busy"
            )
        return _relogin_result(attempted=True, reason="error")
    return _normalize_relogin_result(raw)


def attempt_managed_shop_relogin(
    db_path: object, shop: object = ""
) -> dict[str, Any]:
    """Try the existing shop-role auto-relogin for one explicit shop target.

    This is strictly opt-in and read-only with respect to account bindings,
    managed browser config, and vault snapshots (``save_vault=False``). It
    never starts collection, switches accounts, wakes the browser, or touches
    credentials. Concurrent callers for the same database/shop share one
    in-flight attempt, and a cooldown blocks immediate repeated attempts.
    A shared instance without an explicit target shop is refused.
    """
    path = _db_path(db_path)
    clean_shop = shop.strip() if isinstance(shop, str) else ""
    if path is None:
        return _relogin_result(skipped=True, reason="config")
    if not clean_shop or clean_shop in _UNSPECIFIED_TARGET_SHOPS:
        return _relogin_result(
            skipped=True, reason="no_target_shop", message=RELOGIN_NO_TARGET_SHOP
        )
    key = _relogin_key(path, clean_shop)

    flight: dict[str, Any] | None = None
    leader = False
    with _RELOGIN_LOCK:
        existing = _RELOGIN_FLIGHTS.get(key)
        if existing is not None:
            flight = existing
        else:
            remaining = _relogin_cooldown_remaining(path, key)
            if remaining > 0:
                return _relogin_result(
                    skipped=True,
                    reason="cooldown",
                    message=RELOGIN_COOLDOWN,
                    remaining_seconds=remaining,
                )
            flight = {"event": threading.Event(), "result": None}
            _RELOGIN_FLIGHTS[key] = flight
            leader = True

    if not leader:
        assert flight is not None
        flight["event"].wait(timeout=30.0)
        result = flight.get("result")
        if isinstance(result, dict):
            return dict(result)
        return _relogin_result(
            skipped=True,
            reason="in_progress",
            message=RELOGIN_BUSY,
        )

    assert flight is not None
    result = _relogin_result(skipped=True, reason="error")
    try:
        result = _perform_managed_shop_relogin(path, clean_shop)
    except Exception:
        result = _relogin_result(attempted=True, reason="error")
    try:
        with _RELOGIN_LOCK:
            if result.get("attempted"):
                reason = str(result.get("reason") or "error")
                cooldown_reason = "recovered" if result.get("ok") else reason
                try:
                    _record_relogin_cooldown(path, key, cooldown_reason)
                except Exception:
                    pass
            flight["result"] = result
            _RELOGIN_FLIGHTS.pop(key, None)
    finally:
        flight["event"].set()
    return result


def load_managed_shop_cookies(db_path: object) -> list[tuple[str, str, str]]:
    """Return Taobao cookies from the managed shop browser's live session.

    Raises :class:`ManagedSessionError` with a fixed Chinese message on any
    missing login, authorization, readiness, or connection failure. Never falls
    back to system Chrome or the buyer browser.
    """
    path = _db_path(db_path)
    if path is None:
        raise ManagedSessionError(MANAGED_SESSION_UNAVAILABLE)
    cfg = _shop_config(path)
    try:
        manager = _shop_manager()
    except Exception:
        raise ManagedSessionError(MANAGED_SESSION_UNAVAILABLE) from None
    _validate_manager_role(manager)
    profile_dir = _precheck_shop_identity(path, cfg)
    generation = _prepare_shop_browser(path, manager, profile_dir)
    profile_dir = _validate_shop_ownership(path, manager, cfg, profile_dir)
    port = _resolve_debug_port(path, manager, profile_dir, generation=generation)
    if port <= 0:
        raise ManagedSessionError(MANAGED_SESSION_UNAVAILABLE)
    raw = _fetch_cdp_cookies(port)
    cookies = _filter_taobao_cookies(raw)
    names = {name for _, name, value in cookies if value}
    if not cookies or "unb" not in names or "cookie2" not in names:
        raise ManagedSessionError(MANAGED_LOGIN_REQUIRED)
    mark = getattr(manager, "mark_activity", None)
    if callable(mark):
        try:
            mark()
        except Exception:
            pass
    return cookies
