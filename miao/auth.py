"""喵助理账号与 Cookies / 取数桥连接检测与快捷配置（不存储、不回显任何 Cookie/Token 原文）。"""
from __future__ import annotations

from datetime import datetime
import json
import logging
import os
import platform
from pathlib import Path
import re
import shutil
import sqlite3
import subprocess
import sys
import threading
from typing import Any
from urllib.parse import urlsplit
from urllib.request import Request, urlopen

from .collection_lock import collection_lock, session_operation
from .db import read_connection, write_connection
from . import browser as managed_browser, platform_checks
from .config import ALIMAMA_ROOT, CN, DEFAULT_DB, DEFAULT_EXTENSION_ID, ROOT, SYCM_ROOT
from .schema import ensure_miao_schema

SUPPORTED_PLATFORMS = ("windows", "macos", "linux")
PLATFORMS_META = {
    "windows": {"name": "Windows", "icon": "windows", "modes": ("extension",), "description": "插件取数与后台专用浏览器"},
    "macos": {"name": "macOS", "icon": "apple", "modes": ("auto", "cookies", "extension"), "description": "直读 Chrome 或使用取数桥"},
    "linux": {"name": "Linux/NAS", "icon": "linux", "modes": ("extension", "auto", "cookies"), "description": "NAS 内置网页浏览器与取数桥"},
}
PLATFORM_DEFAULT_AUTH_CONFIG = {
    key: {
        "mode": meta["modes"][0], "extension_id": DEFAULT_EXTENSION_ID,
        "account": "", "shop": "", "shop_uid": "", "browser_url": "", "chrome_profile": "",
    }
    for key, meta in PLATFORMS_META.items()
}
_ACCOUNT_SESSION_LOCK = threading.RLock()
_LOGIN_URL = "https://login.taobao.com/"
_BRIDGE_ERROR = "取数桥未连接或账号操作失败，请确认浏览器已打开、取数桥已启用并更新后重试。"
_AVATAR_UID_RE = re.compile(r"^\d{1,32}$")
_AVATAR_URL_TEMPLATE = "https://wwc.alicdn.com/avatar/getAvatar.do?userId={uid}&width=160&height=160&type=sns"
_MAX_AVATAR_BYTES = 2 * 1024 * 1024
_AVATAR_MIME_BY_EXT = {
    ".jpg": "image/jpeg",
    ".png": "image/png",
    ".webp": "image/webp",
    ".gif": "image/gif",
}

_SENSITIVE_RE = re.compile(r"(cookie|token|csrf|_tb_token_)\s*[:=]\s*[^\s,;\"']{6,}", re.I)
_CMD_META_RE = re.compile(r'[\s|&<>()^,;=!"]')
_TB_IMPORT_PATH = (
    "import os, sys; "
    "base = os.getcwd(); "
    "pkgs = os.path.join(base, '.python-packages'); "
    "sys.path[:0] = [p for p in (base, pkgs) if p not in sys.path]; "
)
_TB_BOOTSTRAP = _TB_IMPORT_PATH + (
    "import runpy; "
    "sys.argv = ['tb', *sys.argv[1:]]; "
    "runpy.run_module('tb', run_name='__main__', alter_sys=True)"
)
_BRIDGE_BOOTSTRAP = _TB_IMPORT_PATH + """
import json
import time
from concurrent.futures import ThreadPoolExecutor
from tb.core import accounts, bridge, browsers, transport

op, name = sys.argv[1:]

def instance_account(server, instance):
    try:
        if bridge.version_tuple(server.version_of(instance)) >= bridge.version_tuple(bridge.min_version(accounts.ACCOUNT)):
            return server.submit({"account": {"op": "list", "scope": "taobao"}}, 8, to=instance).get("account") or {}
    except bridge.BridgeError:
        pass
    return {}

discover = op == "list" and not browsers.wanted()
if discover:
    server = bridge.BridgeServer(accounts.ACCOUNT)
    server.start()
else:
    server = accounts._connect()
try:
    if discover:
        if not transport._wait_for_extension(server, 12):
            raise bridge.BridgeError("没有连上取数桥插件")
        memory = browsers.load()
        with ThreadPoolExecutor() as pool:
            pending = {i: pool.submit(instance_account, server, i) for i in list(server.instances)}
            # Ask the first instance while the other browser extensions discover this server.
            time.sleep(browsers.GRACE if memory.get("_multi") else min(browsers.GRACE, 2.2))
            for i in list(server.instances):
                if i not in pending:
                    pending[i] = pool.submit(instance_account, server, i)
            replies = {i: future.result() for i, future in pending.items()}
        if replies:
            preferred = (memory.get("account") or {}).get("instance")
            logged = [i for i, reply in replies.items()
                      if ((reply.get("current") or {}).get("taobao") or {}).get("loggedIn")]
            server.bound = preferred if preferred in replies else next(iter(logged or replies))
            result = replies[server.bound]
        else:
            result = accounts._ask(server, op, name)
    else:
        result = accounts._ask(server, op, name)
        replies = {server.bound: result} if op == "list" and server.bound else {}
        if op == "list":
            others = [i for i in server.instances if i != server.bound]
            if others:
                with ThreadPoolExecutor() as pool:
                    replies.update(zip(others, pool.map(lambda i: instance_account(server, i), others)))
    if op == "list":
        instances = []
        for inst, reply in replies.items():
            current = (reply.get("current") or {}).get("taobao") or {}
            instances.append({"id": inst, "nick": current.get("nick") or "",
                              "uid": current.get("uid") or "", "loggedIn": bool(current.get("loggedIn"))})
        result = {"current": (result.get("current") or {}).get("taobao") or {},
                  "accounts": (result.get("scopes") or {}).get("taobao", []),
                  "browser_binding": server.bound, "instances": instances}
        if server.bound and os.environ.get("MIAO_CHECK_BROWSER") == "1":
            try:
                # account.list does not include a browser label. Query only the selected instance.
                response = server.submit({"journal": True}, 8, to=server.bound)
                if response.get("instance") == server.bound:
                    result["browser"] = response.get("browser")
            except Exception:
                pass
    elif op == "check":
        result = {"results": result}
    print(json.dumps(result, ensure_ascii=False))
finally:
    server.stop()
"""
_PLATFORMS = {"alimama": "万相台", "sycm": "生意参谋"}
_COLLECTION_AUTH_LABELS = {
    "ok": "登录态有效",
    "login": "登录失效，请重新登录",
    "bridge": "取数桥连接异常",
    "risk": "平台要求验证或限制取数",
}


def _sanitize(text: str) -> str:
    return _SENSITIVE_RE.sub(r"\1=<redacted>", text or "")


def _tb_launcher(platform: str) -> Path:
    base = SYCM_ROOT if platform == "sycm" else ALIMAMA_ROOT
    return base / "scripts" / ("tb.cmd" if os.name == "nt" else "tb.sh")


def current_platform() -> str:
    return {"windows": "windows", "darwin": "macos"}.get(platform.system().lower(), "linux")


def in_docker() -> bool:
    return Path("/.dockerenv").exists()


DEVICE_SETTINGS = ("auth_last_check", "auth_account_checks", "auth_collection_alimama",
                   "auth_collection_sycm", "review_binding_meta")


def device_key(key: str, platform_name: str | None = None) -> str:
    return f"{key}:{platform_name or current_platform()}" if key in DEVICE_SETTINGS else key


def _read_setting(conn: sqlite3.Connection, key: str, platform_name: str | None = None) -> tuple[dict[str, Any], str]:
    key = device_key(key, platform_name)
    try:
        row = conn.execute("SELECT value_json, updated_at FROM miao_settings WHERE key = ?", (key,)).fetchone()
        if row:
            data = json.loads(row[0])
            return (data if isinstance(data, dict) else {}), row[1]
    except (sqlite3.OperationalError, ValueError):
        pass
    return {}, ""


def _write_setting(conn: sqlite3.Connection, key: str, value: dict[str, Any], stamp: str,
                   platform_name: str | None = None) -> None:
    key = device_key(key, platform_name)
    conn.execute(
        """INSERT INTO miao_settings(key, value_json, updated_at) VALUES (?, ?, ?)
           ON CONFLICT(key) DO UPDATE SET value_json=excluded.value_json, updated_at=excluded.updated_at""",
        (key, json.dumps(value, ensure_ascii=False), stamp),
    )


def _get_setting(db_path: Path, key: str) -> dict[str, Any]:
    if db_path.is_file():
        with read_connection(db_path) as conn:
            return _read_setting(conn, key)[0]
    return {}


def _profile_row(saved: dict[str, Any], stamp: str) -> dict[str, Any]:
    profiles = {key: dict(defaults) for key, defaults in PLATFORM_DEFAULT_AUTH_CONFIG.items()}
    updated = {key: "" for key in profiles}
    sources = saved.get("profiles")
    if not isinstance(sources, dict):
        local = current_platform()
        sources = {local: saved}
        if local != "linux" and saved.get("browser_url"):
            sources["linux"] = {"browser_url": saved["browser_url"]}
        if saved:
            updated[local] = stamp
    elif isinstance(saved.get("updated_by_platform"), dict):
        updated.update({key: str(saved["updated_by_platform"].get(key) or "") for key in profiles})
    for key, profile in profiles.items():
        source = sources.get(key)
        if not isinstance(source, dict):
            continue
        for field in profile:
            if field in source and source[field] is not None:
                profile[field] = str(source[field]).strip()
        if profile["mode"] not in PLATFORMS_META[key]["modes"]:
            profile["mode"] = PLATFORM_DEFAULT_AUTH_CONFIG[key]["mode"]
    return {"version": 2, "profiles": profiles, "updated_by_platform": updated}


def _config_at(conn: sqlite3.Connection) -> str:
    return _profile_row(*_read_setting(conn, "auth_config"))["updated_by_platform"][current_platform()]


def local_revision(db_path: Path) -> str:
    if not db_path.is_file():
        return ""
    with read_connection(db_path) as conn:
        return _config_at(conn)


def platform_history(db_path: Path) -> dict[str, Any]:
    """Preview only saved diagnostics, never remote account controls or identifiers."""
    history = {}
    if not db_path.is_file():
        return history
    fields = ("ok", "status", "summary", "browser", "method", "checked_at")
    with read_connection(db_path) as conn:
        for system in SUPPORTED_PLATFORMS:
            last, _ = _read_setting(conn, "auth_last_check", system)
            snap = last.get("platform_checks")
            if last.get("platform", system) != system or not isinstance(snap, dict):
                continue
            rows = snap.get("platforms")
            if not isinstance(rows, dict):
                continue
            history[system] = {
                "shop": snap.get("shop"), "checked_at": snap.get("checked_at"),
                "platforms": {key: {field: row[field] for field in fields if field in row}
                              for key, row in rows.items() if isinstance(row, dict)
                              and key in ("alimama", "sycm", "qianniu", "taobao")},
            }
    return history


def get_auth_profiles(db_path: Path = DEFAULT_DB) -> dict[str, dict[str, str]]:
    if not db_path.is_file():
        return _profile_row({}, "")["profiles"]
    with read_connection(db_path) as conn:
        row, stamp = _read_setting(conn, "auth_config")
    data = _profile_row(row, stamp)
    if row and "profiles" not in row:
        # Persist the platform assignment before the database can be moved.
        with collection_lock(db_path), write_connection(db_path) as conn:
            conn.execute("BEGIN IMMEDIATE")
            row, stamp = _read_setting(conn, "auth_config")
            data = _profile_row(row, stamp)
            if row and "profiles" not in row:
                _write_setting(conn, "auth_config", data, stamp)
    return data["profiles"]


def get_auth_config(db_path: Path = DEFAULT_DB, platform_name: str | None = None) -> dict[str, str]:
    return get_auth_profiles(db_path)[platform_name or current_platform()]


@session_operation
def save_auth_config(
    db_path: Path, payload: dict[str, Any], platform_name: str | None = None,
) -> dict[str, str]:
    local = current_platform()
    target = str(platform_name or payload.get("platform") or "").strip() or local
    if target not in SUPPORTED_PLATFORMS:
        raise ValueError("系统仅支持 Windows、macOS 和 Linux/NAS")
    with write_connection(db_path) as conn:
        ensure_miao_schema(conn)
        conn.execute("BEGIN IMMEDIATE")
        row, stamp = _read_setting(conn, "auth_config")
        data = _profile_row(row, stamp)
        previous = data["profiles"][target]
        saved = {key: str(payload.get(key, value) or "").strip() for key, value in previous.items()}
        if saved["shop"] != previous["shop"] and "shop_uid" not in payload:
            saved["shop_uid"] = ""
        if saved["shop_uid"] and (not saved["shop"] or not _AVATAR_UID_RE.fullmatch(saved["shop_uid"])):
            raise ValueError("shop_uid 必须是数字，且需要同时配置 shop")
        mode = saved["mode"]
        if target == "windows" and mode in ("auto", "cookies"):
            raise ValueError("Windows 端仅支持取数桥插件模式（extension），不支持直读 Cookies")
        if mode not in PLATFORMS_META[target]["modes"]:
            raise ValueError("取数模式仅支持 extension / cookies / auto")
        if saved != previous:
            from . import login_recovery
            if login_recovery.status(db_path, target)["enabled"]:
                raise ValueError("更换连接设置前，请先关闭四平台共享登录")
            now = datetime.now(CN).isoformat()
            data["profiles"][target] = saved
            data["updated_by_platform"][target] = now
            if target == local:
                stamp = now
            last, last_at = _read_setting(conn, "auth_last_check", target)
            if last.pop("platform_checks", None) is not None:
                _write_setting(conn, "auth_last_check", last, last_at, target)
        if data != row:
            _write_setting(conn, "auth_config", data, stamp)
    return saved


def get_builtin_browser_info(db_path: Path = DEFAULT_DB) -> dict[str, Any]:
    """Return built-in browser metadata for NAS/Docker deployments."""
    profiles = get_auth_profiles(db_path)
    configured_url = (profiles[current_platform()]["browser_url"] or profiles["linux"]["browser_url"]
                      or os.environ.get("MIAO_BROWSER_URL") or "").strip()
    docker = in_docker()
    env_port = (os.environ.get("MIAO_BROWSER_PORT") or "").strip()
    scheme = (os.environ.get("MIAO_BROWSER_SCHEME") or "https").strip().rstrip(":/") or "https"
    try:
        port = int(env_port) if env_port else 4321
    except ValueError:
        port = 4321
    enabled = bool(configured_url or docker or env_port)
    return {
        "enabled": enabled,
        "url": configured_url,
        "scheme": scheme,
        "port": port,
        "in_docker": docker,
    }


def get_last_auth_check(db_path: Path = DEFAULT_DB) -> dict[str, Any] | None:
    return _public_auth_check(_get_setting(db_path, "auth_last_check"))


def _public_auth_check(last: dict[str, Any]) -> dict[str, Any] | None:
    if not last or last.get("platform", current_platform()) != current_platform():
        return None
    if "platform" not in last:
        for key in _PLATFORMS:
            if isinstance(last.get(key), dict):
                last[key].pop("detail", None)
        for account in last.get("saved_accounts", []):
            account.pop("raw", None)
    return last


def get_account_checks(db_path: Path = DEFAULT_DB) -> dict[str, Any]:
    return _get_setting(db_path, "auth_account_checks")


def _auth_evidence(db_path: Path) -> tuple[dict[str, Any], dict[str, dict[str, Any]]]:
    if not db_path.is_file():
        return {}, {}
    with read_connection(db_path) as conn:
        config_at = _config_at(conn)
        last, _ = _read_setting(conn, "auth_last_check")
        rows = {key: _read_setting(conn, f"auth_collection_{key}") for key in _PLATFORMS}
    if last.get("platform", current_platform()) != current_platform():
        last = {}
    connections = {}
    for platform in _PLATFORMS:
        collection, collection_at = rows[platform]
        if collection.get("platform", current_platform()) != current_platform():
            collection_at = ""
        manual = last.get(platform)
        manual_at = (manual or {}).get("checked_at") or last.get("checked_at", "")
        if collection_at and collection_at >= max(config_at, manual_at):
            connections[platform] = collection
        elif manual and manual_at >= config_at:
            connections[platform] = {
                "ok": manual["ok"],
                "summary": manual["summary"],
                **({"category": manual["category"]} if manual.get("category") else {}),
                "checked_at": manual_at,
                "source": "manual",
            }
    return last, connections


def get_auth_connections(db_path: Path) -> dict[str, dict[str, Any]]:
    """Return the latest account evidence for each platform in the current configuration."""
    return _auth_evidence(db_path)[1]


def _project_auth_check(last: dict[str, Any] | None, connections: dict[str, dict[str, Any]]) -> dict[str, Any] | None:
    if not connections:
        return last
    result = dict(last or {})
    cards = result.get("saved_accounts", [])
    if result.get("current_logged_in") is not False:
        current = result.get("current") or {"uid": result.get("current_uid"), "name": result.get("current_account")}
        active = next((card for card in cards if _same_account(card, current)), None)
        if active is None:
            active = next((card for card in cards if card.get("active") and
                           (not card.get("uid") or not current.get("uid"))), None)
        tested_uid = (result.get("tested_account") or {}).get("uid")
        if active is not None and (not tested_uid or tested_uid == current.get("uid")):
            projected = {**active, "active": True}
            for key, connection in connections.items():
                if connection["checked_at"] > ((active.get(key) or {}).get("checked_at") or ""):
                    projected[key] = connection
            result["saved_accounts"] = [projected if card is active else card for card in cards]
    for key, connection in connections.items():
        recorded = result.get(key) or {}
        recorded_at = recorded.get("checked_at") or (result.get("checked_at") if recorded else "") or ""
        if connection["checked_at"] > recorded_at:
            result[key] = connection
    result["checked_at"] = max([result.get("checked_at") or "", *(row["checked_at"] for row in connections.values())])
    result["ready"] = all((result.get(key) or {}).get("ok") is True for key in _PLATFORMS)
    return result


def get_auth_snapshot(db_path: Path) -> dict[str, Any]:
    """Project live evidence onto the current account without rewriting cached checks."""
    last, connections = _auth_evidence(db_path)
    return {"last_check": _project_auth_check(_public_auth_check(last), connections), "connections": connections}


def record_collection_auth(db_path: Path, platform: str, category: str, checked_at: str) -> None:
    """Record only outcomes that say something about the account or its connection."""
    if category not in _COLLECTION_AUTH_LABELS or not db_path.is_file():
        return
    value = {
        "ok": category == "ok",
        "category": category,
        "summary": _PLATFORMS[platform] + _COLLECTION_AUTH_LABELS[category],
        "checked_at": checked_at,
        "source": "collection",
        "platform": current_platform(),
    }
    try:
        with write_connection(db_path, background=True) as conn:
            conn.execute("BEGIN IMMEDIATE")
            key = f"auth_collection_{platform}"
            if checked_at >= max(_config_at(conn), _read_setting(conn, key)[1]):
                _write_setting(conn, key, value, checked_at)
    except sqlite3.OperationalError as exc:
        logging.getLogger(__name__).warning("无法保存采集连接状态：%s", exc)


def build_tb_env(db_path: Path = DEFAULT_DB) -> dict[str, str]:
    cfg = get_auth_config(db_path)
    env = dict(os.environ, PYTHONUTF8="1", PYTHONIOENCODING="utf-8")
    env["SYCM_MODE"] = cfg["mode"]
    env["ALIMAMA_MODE"] = cfg["mode"]
    if cfg["mode"] in ("extension", "auto") and cfg["extension_id"]:
        env["SYCM_ONLY_EXTENSION_IDS"] = cfg["extension_id"]
        env["ALIMAMA_ONLY_EXTENSION_IDS"] = cfg["extension_id"]
    else:
        env.pop("SYCM_ONLY_EXTENSION_IDS", None)
        env.pop("ALIMAMA_ONLY_EXTENSION_IDS", None)
    if cfg["account"]:
        env["TB_ACCOUNT"] = cfg["account"]
    else:
        env.pop("TB_ACCOUNT", None)
    for key in ("SYCM_CHROME_PROFILE", "ALIMAMA_CHROME_PROFILE"):
        if cfg["mode"] in ("cookies", "auto") and cfg["chrome_profile"]:
            env[key] = cfg["chrome_profile"]
        else:
            env.pop(key, None)
    if cfg["mode"] == "cookies":
        env.pop("TB_BROWSER", None)
    else:
        binding = managed_browser.get_manager().get_effective_binding(db_path)
        if binding:
            env["TB_BROWSER"] = binding
    from . import login_recovery
    login_recovery.pin(db_path, env)
    return env


def bridge_discovery_env(db_path: Path = DEFAULT_DB) -> dict[str, str]:
    """Environment for a read-only local bridge instance discovery.

    Never pins the managed seller browser or the four-platform shared-login
    binding: discovery must not reuse a merchant browser or switch accounts.
    """
    cfg = get_auth_config(db_path)
    env = dict(os.environ, PYTHONUTF8="1", PYTHONIOENCODING="utf-8")
    env["SYCM_MODE"] = cfg["mode"]
    env["ALIMAMA_MODE"] = cfg["mode"]
    if cfg["mode"] in ("extension", "auto") and cfg["extension_id"]:
        env["SYCM_ONLY_EXTENSION_IDS"] = cfg["extension_id"]
        env["ALIMAMA_ONLY_EXTENSION_IDS"] = cfg["extension_id"]
    else:
        env.pop("SYCM_ONLY_EXTENSION_IDS", None)
        env.pop("ALIMAMA_ONLY_EXTENSION_IDS", None)
    for key in (
        "TB_ACCOUNT", "TB_BROWSER",
        "SYCM_CHROME_PROFILE", "ALIMAMA_CHROME_PROFILE",
    ):
        env.pop(key, None)
    return env


def decode_subprocess_output(data: bytes | str | None) -> str:
    """Safely decode subprocess stdout/stderr bytes without crashing on Windows GBK/UTF-8 mismatches."""
    if data is None:
        return ""
    if isinstance(data, str):
        return data
    if not data:
        return ""
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        pass
    lines: list[str] = []
    for raw_line in data.splitlines(keepends=True):
        decoded: str | None = None
        for enc in ("utf-8", "gbk", "cp936", "mbcs"):
            try:
                decoded = raw_line.decode(enc)
                break
            except (UnicodeDecodeError, LookupError):
                continue
        lines.append(decoded if decoded is not None else raw_line.decode("utf-8", errors="replace"))
    return "".join(lines)


def _quote_cmd_arg(arg: str) -> str:
    """Quote an argument for Windows cmd.exe so pipes (|), spaces, and separators stay literal."""
    if arg and not _CMD_META_RE.search(arg):
        return arg
    out: list[str] = ['"']
    bs_count = 0
    for ch in arg:
        if ch == "\\":
            bs_count += 1
        elif ch == '"':
            out.append("\\" * (bs_count * 2 + 1))
            out.append('"')
            bs_count = 0
        else:
            if bs_count:
                out.append("\\" * bs_count)
                bs_count = 0
            out.append(ch)
    if bs_count:
        out.append("\\" * (bs_count * 2))
    out.append('"')
    return "".join(out)


def _build_cmd_exe_cmdline(launcher: Path, args: list[str], *, comspec: str | None = None) -> str:
    shell = _quote_cmd_arg(comspec or os.environ.get("COMSPEC") or "cmd.exe")
    inner = " ".join(_quote_cmd_arg(part) for part in (str(launcher), *args))
    return f'{shell} /d /s /c "{inner}"'


def _find_bundled_windows_python(base: Path) -> Path | None:
    for parent in (base.parent, ROOT.parent):
        candidate = parent / "runtime" / "python" / "python.exe"
        if candidate.is_file():
            return candidate
    return None


def build_tb_subprocess_spec(
    base: Path,
    launcher: Path,
    args: list[str],
    env: dict[str, str],
    *,
    is_windows: bool | None = None,
) -> tuple[list[str] | str, dict[str, str], dict[str, Any]]:
    """Build (cmd, env, extra_kwargs) for invoking tb safely across macOS, Linux, and Windows.

    On Windows:
    - Prefer running bundled portable python.exe directly (bypassing cmd.exe so pipe characters like
      dateRange=YYYY-MM-DD|YYYY-MM-DD are never split as shell pipes and embedded Python gets -X utf8).
    - When falling back to a .cmd/.bat launcher (e.g. uv/system Python), invoke via cmd.exe /d /s /c
      with explicit quoting around cmd metacharacters (|, &, <, >, =, ,, spaces).
    - Pass CREATE_NO_WINDOW to avoid flashing console windows during background sync.
    """
    win = (os.name == "nt") if is_windows is None else is_windows
    run_env = dict(env)
    if not win:
        return [str(launcher), *args], run_env, {}

    extra_kwargs: dict[str, Any] = {
        "creationflags": getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000),
    }
    if (base / "tb" / "__main__.py").is_file():
        bundled_py = _find_bundled_windows_python(base)
        if bundled_py is not None:
            run_env["TB_STATE_ROOT"] = str(base / ".runtime")
            run_env["PYTHON_PACKAGES"] = str(base / ".python-packages")
            py_parts = [str(base), str(base / ".python-packages")]
            if run_env.get("PYTHONPATH"):
                py_parts.append(run_env["PYTHONPATH"])
            run_env["PYTHONPATH"] = os.pathsep.join(py_parts)
            run_env["PYTHONUTF8"] = "1"
            run_env["PYTHONIOENCODING"] = "utf-8"
            run_env.setdefault("PYTHONWARNINGS", "ignore::SyntaxWarning")
            cmd = [str(bundled_py), "-X", "utf8", "-W", "ignore::SyntaxWarning", "-c", _TB_BOOTSTRAP, *args]
            return cmd, run_env, extra_kwargs

    if launcher.suffix.lower() in (".cmd", ".bat"):
        return _build_cmd_exe_cmdline(launcher, args), run_env, extra_kwargs

    return [str(launcher), *args], run_env, extra_kwargs


def _run_tb(platform: str, args: list[str], env: dict[str, str], timeout: int = 45) -> tuple[int, str]:
    launcher = _tb_launcher(platform)
    if not launcher.is_file():
        return 127, f"未找到命令行入口：{launcher}"
    base = SYCM_ROOT if platform == "sycm" else ALIMAMA_ROOT
    cmd, run_env, extra_kwargs = build_tb_subprocess_spec(base, launcher, args, env)
    try:
        proc = subprocess.run(
            cmd,
            cwd=str(base),
            env=run_env,
            capture_output=True,
            timeout=timeout,
            check=False,
            **extra_kwargs,
        )
        stdout = decode_subprocess_output(proc.stdout)
        stderr = decode_subprocess_output(proc.stderr)
        out = _sanitize(stdout + ("\n" + stderr if stderr else "")).strip()
        return proc.returncode, out
    except subprocess.TimeoutExpired:
        return 124, f"检测超时（{timeout}s），请确认浏览器和取数桥插件处于开启状态。"
    except OSError:
        return 127, "无法启动取数工具，请检查安装。"


def _run_bridge_account_op(
    op: str, name: str, env: dict[str, str], timeout: int = 45,
) -> dict[str, Any]:
    base = ALIMAMA_ROOT
    if not (base / "tb" / "core" / "accounts.py").is_file():
        return {"ok": False, "output": "未安装取数桥账号工具，请检查取数工具安装。"}
    cmd, run_env, kwargs = build_tb_subprocess_spec(base, _tb_launcher("alimama"), [op, name], env)
    if isinstance(cmd, list) and _TB_BOOTSTRAP in cmd:
        cmd[cmd.index(_TB_BOOTSTRAP)] = _BRIDGE_BOOTSTRAP
    else:
        uv = shutil.which("uv")
        if not uv and Path("/opt/homebrew/bin/uv").is_file():
            uv = "/opt/homebrew/bin/uv"
        python = [sys.executable]
        if uv:
            python = [uv, "run", "-q", "--no-project", "--with", "browser-cookie3", "python"]
        cmd = [*python, "-c", _BRIDGE_BOOTSTRAP, op, name]
    extension_ids = env.get("ALIMAMA_ONLY_EXTENSION_IDS")
    if extension_ids:
        run_env["TB_ACCOUNT_ONLY_EXTENSION_IDS"] = extension_ids
    else:
        run_env.pop("TB_ACCOUNT_ONLY_EXTENSION_IDS", None)
    run_env["PYTHONDONTWRITEBYTECODE"] = "1"
    try:
        proc = subprocess.run(cmd, cwd=base, env=run_env, capture_output=True,
                              timeout=timeout, check=False, **kwargs)
        if proc.returncode == 0:
            lines = decode_subprocess_output(proc.stdout).splitlines()
            result = json.loads(lines[-1]) if lines else None
            if isinstance(result, dict):
                return result
        elif proc.stderr:
            reason = decode_subprocess_output(proc.stderr)
            for marker, message in (
                ("先登录再保存", "当前浏览器还没有登录店铺，请完成扫码登录后再保存。"),
                ("换个名字", "这个备注名已被另一个账号使用，请换个名字。"),
                ("没有存过", "该账号已不在取数桥缓存中，请刷新列表。"),
                ("写回失败", "该账号的缓存登录已失效，请扫码重新登录。"),
                ("先别去登录新账号", "浏览器仍保留着当前登录，请重试准备扫码环境。"),
            ):
                if marker in reason:
                    return {"ok": False, "output": message}
    except subprocess.TimeoutExpired:
        return {"ok": False, "output": "等待取数桥超时，请确认浏览器和插件已开启后重试。"}
    except (OSError, ValueError):
        pass
    return {"ok": False, "output": _BRIDGE_ERROR}


def _parse_account_list(text: str) -> tuple[str, list[dict[str, Any]]]:
    current = ""
    saved = []
    for line in text.splitlines():
        line = line.strip()
        match = re.search(r"现在登录[:：]\s*(.+)$", line)
        if match:
            current = match[1].strip()
            continue
        match = re.fullmatch(r"(●\s*)?(.+?)（([^，]*?)，[^）]*）\s*((?:✅|❌|⚠️).*)?", line)
        if match:
            active, name, nick, note = match.groups()
            note = note or ""
            saved.append({
                "name": name.strip(), "nick": nick.strip(), "active": bool(active),
                "expired": "可能已过期" in note,
                "alive": True if "✅" in note else False if "❌" in note else None,
            })
    return current, saved


def _account_identity(row: dict[str, Any]) -> dict[str, str]:
    return {key: _sanitize(str(row.get(key) or "").strip()) for key in ("name", "nick", "uid")}


def _same_account(left: dict[str, Any], right: dict[str, Any]) -> bool:
    left, right = _account_identity(left), _account_identity(right)
    if left["uid"] and right["uid"]:
        return left["uid"] == right["uid"]
    if left["name"] and right["name"]:
        return left["name"] == right["name"]
    return bool(({left["name"], left["nick"]} & {right["name"], right["nick"]}) - {""})


def _account_key(row: dict[str, Any], checks: dict[str, Any]) -> str:
    ident = _account_identity(row)
    key = ident["uid"] or ident["name"] or ident["nick"]
    if key in checks:
        return key
    matches = [old for old, data in checks.items() if _same_account(ident, data)]
    return matches[0] if len(matches) == 1 else key


def _account_time(value: Any) -> str:
    if isinstance(value, (int, float)) and not isinstance(value, bool) and value > 0:
        try:
            return datetime.fromtimestamp(value / 1000, CN).isoformat(timespec="seconds")
        except (OverflowError, OSError, ValueError):
            pass
    return value if isinstance(value, str) and re.fullmatch(r"\d{4}-\d\d-\d\d[T ][\d:.+Z-]+", value) else ""


def _current_info(row: dict[str, Any]) -> dict[str, Any]:
    return {
        **_account_identity(row),
        "loggedIn": row.get("loggedIn") is True,
        "label": _sanitize(str(row.get("label") or "")),
    }


def get_avatars_dir(db_path: Path = DEFAULT_DB) -> Path:
    return db_path.parent / "avatars"


def _detect_image_ext(data: bytes) -> tuple[str, str] | None:
    if len(data) < 12:
        return None
    if data[:3] == b"\xff\xd8\xff":
        return ".jpg", "image/jpeg"
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return ".png", "image/png"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return ".webp", "image/webp"
    if data[:6] in (b"GIF87a", b"GIF89a"):
        return ".gif", "image/gif"
    return None


def get_cached_avatar(db_path: Path, uid: str) -> tuple[bytes, str] | None:
    clean_uid = str(uid or "").strip()
    if not _AVATAR_UID_RE.fullmatch(clean_uid):
        return None
    return _read_avatar(db_path, clean_uid)


def _read_avatar(db_path: Path, key: str) -> tuple[bytes, str] | None:
    if not re.fullmatch(r"[0-9]{1,32}|buyer-[0-9a-f]{32}", key):
        return None
    avatars_dir = get_avatars_dir(db_path)
    for ext, mime in _AVATAR_MIME_BY_EXT.items():
        candidate = avatars_dir / f"{key}{ext}"
        if candidate.is_file():
            try:
                with candidate.open("rb") as img:
                    raw = img.read(_MAX_AVATAR_BYTES + 1)
                if len(raw) <= _MAX_AVATAR_BYTES and _detect_image_ext(raw) == (ext, mime):
                    return raw, mime
            except OSError:
                return None
    return None


def _download_shop_avatar(db_path: Path, avatar_uid: str) -> str:
    clean_uid = str(avatar_uid or "").strip()
    if not _AVATAR_UID_RE.fullmatch(clean_uid):
        return ""
    if _cache_avatar(db_path, clean_uid, clean_uid):
        return f"/api/auth/avatar?uid={clean_uid}"
    return ""


def _cache_avatar(db_path: Path, uid: str, key: str) -> bool:
    """Cache only a validated Taobao image. Buyer keys are opaque and binding-specific."""
    if not re.fullmatch(r"[0-9]{1,32}", uid) or not (key == uid or re.fullmatch(r"buyer-[0-9a-f]{32}", key)):
        return False
    if _read_avatar(db_path, key):
        return True
    url = _AVATAR_URL_TEMPLATE.format(uid=uid)
    req = Request(url, headers={"User-Agent": "Mozilla/5.0"})
    try:
        with urlopen(req, timeout=6) as resp:
            raw = resp.read(_MAX_AVATAR_BYTES + 1)
    except Exception:
        return False
    if not raw or len(raw) > _MAX_AVATAR_BYTES:
        return False
    detected = _detect_image_ext(raw)
    if not detected:
        return False
    ext, _ = detected
    try:
        avatars_dir = get_avatars_dir(db_path)
        avatars_dir.mkdir(parents=True, exist_ok=True)
        for old_ext in _AVATAR_MIME_BY_EXT:
            if old_ext != ext:
                old_file = avatars_dir / f"{key}{old_ext}"
                if old_file.exists():
                    old_file.unlink()
        target = avatars_dir / f"{key}{ext}"
        tmp_path = avatars_dir / f".{key}{ext}.tmp"
        tmp_path.write_bytes(raw)
        tmp_path.replace(target)
        return True
    except OSError:
        return False


def _fetch_personal_view(env: dict[str, str]) -> dict[str, Any]:
    try:
        code, output = _run_tb("sycm", ["sycm", "api", "/custom/menu/getPersonalView.json"], env, timeout=45 if env.get("TB_BROWSER") else 15)
    except (Exception, StopIteration):
        return {}
    if code != 0 or not output:
        return {}
    start = output.find("{")
    end = output.rfind("}")
    if start < 0 or end <= start:
        return {}
    try:
        payload = json.loads(output[start:end + 1])
    except ValueError:
        return {}
    if not isinstance(payload, dict) or payload.get("success") is False or payload.get("code") not in (None, 0, "0", 200, "200"):
        return {}
    data = payload.get("data")
    return data if isinstance(data, dict) else {}


def _fetch_shop_profile(env: dict[str, str]) -> dict[str, str]:
    data = _fetch_personal_view(env)
    if not data:
        return {}
    main_uid = str(data.get("mainUserId") or data.get("runAsUserId") or "").strip()
    if not _AVATAR_UID_RE.fullmatch(main_uid):
        main_uid = ""
    shop_title = _sanitize(str(data.get("runAsShopTitle") or data.get("mainUserName") or "").strip())
    login_name = _sanitize(str(data.get("loginUserName") or "").strip())
    out: dict[str, str] = {}
    if main_uid:
        out["main_user_id"] = main_uid
    if shop_title:
        out["shop_title"] = shop_title
    if login_name:
        out["login_user_name"] = login_name
    return out


def _fetch_shop_identity(env: dict[str, str]) -> dict[str, str]:
    """Return raw identity fields for binding without mainUserName fallback or truncation."""
    data = _fetch_personal_view(env)
    if not data:
        return {}
    raw_uid = data.get("mainUserId")
    if raw_uid is None or raw_uid == "":
        raw_uid = data.get("runAsUserId")
    main_uid = "" if isinstance(raw_uid, bool) else str(raw_uid or "").strip()
    if not _AVATAR_UID_RE.fullmatch(main_uid):
        main_uid = ""
    raw_title = data.get("runAsShopTitle")
    raw_login = data.get("loginUserName")
    out: dict[str, str] = {}
    if main_uid:
        out["main_user_id"] = main_uid
    if isinstance(raw_title, str) and raw_title.strip():
        out["run_as_shop_title"] = raw_title.strip()
    if isinstance(raw_login, str) and raw_login.strip():
        out["login_user_name"] = raw_login.strip()
    return out


def _ensure_account_avatar(
    db_path: Path,
    account: dict[str, Any],
    checks: dict[str, Any],
    env: dict[str, str],
    *,
    profile: dict[str, str] | None = None,
) -> dict[str, str]:
    record = checks.get(_account_key(account, checks)) or {}
    existing_uid = str(record.get("avatar_uid") or "").strip()
    if (profile is None and existing_uid and record.get("main_user_id") and record.get("shop_title")
            and get_cached_avatar(db_path, existing_uid) is not None):
        return {}
    if profile is None:
        profile = _fetch_shop_profile(env)
    fallback_uid = str(account.get("uid") or "").strip()
    if not _AVATAR_UID_RE.fullmatch(fallback_uid):
        fallback_uid = ""
    main_uid = profile.get("main_user_id") or record.get("main_user_id")
    avatar_uid = main_uid or existing_uid or fallback_uid
    updates: dict[str, str] = {}
    if main_uid:
        updates["main_user_id"] = main_uid
        if existing_uid and existing_uid != main_uid:
            updates.update(avatar_uid="", avatar_url="")
    if profile.get("shop_title"):
        updates["shop_title"] = profile["shop_title"]
    if avatar_uid:
        avatar_url = _download_shop_avatar(db_path, avatar_uid)
        if avatar_url:
            updates["avatar_uid"] = avatar_uid
            updates["avatar_url"] = avatar_url
    return updates


def _enrich_accounts_with_checks(
    saved_accounts: list[dict[str, Any]],
    current_info: dict[str, Any],
    account_checks: dict[str, Any],
    last_check: dict[str, Any] | None,
) -> list[dict[str, Any]]:
    def card(row: dict[str, Any], saved: bool) -> dict[str, Any]:
        ident = _account_identity(row)
        record = account_checks.get(_account_key(row, account_checks)) or {}
        probe = record.get("probe") or {}
        active = current_info["loggedIn"] and (
            _same_account(row, current_info) or
            (bool(row.get("active")) and not (row.get("uid") and current_info["uid"])))
        checked_at = _account_time(row.get("checked_at") or row.get("checkedAt"))
        probe_at = probe.get("checked_at", "")
        if probe_at and probe_at >= checked_at:
            checked_at, alive, how = probe_at, probe.get("alive"), probe.get("how", "")
        else:
            alive, how = row.get("alive"), _sanitize(str(row.get("how") or ""))
        if (active and last_check and last_check.get("ready") and
                _same_account(last_check.get("tested_account") or {}, current_info)):
            tested_at = max((last_check.get(p) or {}).get("checked_at", "") for p in _PLATFORMS)
            if tested_at >= checked_at:
                checked_at, alive, how = tested_at, True, ""
        avatar_uid = str(record.get("avatar_uid") or row.get("avatar_uid") or "").strip()
        avatar_url = str(record.get("avatar_url") or row.get("avatar_url") or "").strip()
        main_uid = record.get("main_user_id") or row.get("main_user_id")
        shop_title = _sanitize(str(record.get("shop_title") or row.get("shop_title") or "").strip())
        return {
            **ident, "name": ident["name"] or ident["nick"] or ident["uid"],
            "active": active, "saved": saved, "expired": bool(row.get("expired")) and alive is not True,
            "alive": alive, "how": how, "checked_at": checked_at,
            "saved_at": _account_time(row.get("saved_at") or row.get("savedAt")),
            **({"shop_title": shop_title} if shop_title else {}),
            **({"main_user_id": main_uid} if main_uid else {}),
            **({"avatar_uid": avatar_uid, "avatar_url": avatar_url} if avatar_uid and avatar_url else {}),
            **{p: record.get(p) for p in _PLATFORMS},
        }

    accounts = [card(row, True) for row in saved_accounts if row.get("saved", True)]
    if current_info["loggedIn"] and not any(a["active"] for a in accounts):
        accounts.insert(0, card({**current_info, "active": True}, False))
    return accounts


def _account_state(listed: dict[str, Any], checks: dict[str, Any], last: dict[str, Any]) -> dict[str, Any]:
    current = _current_info(listed.get("current") or {})
    cards = _enrich_accounts_with_checks(listed.get("accounts") or [], current, checks, last)
    active = next((row for row in cards if row["active"]), {})
    return {
        "current": current, "current_account": active.get("name", ""),
        "current_uid": current["uid"], "current_nick": current["nick"],
        "current_logged_in": current["loggedIn"], "saved_accounts": cards,
        "current_is_saved": bool(active.get("saved")),
    }


def _update_account_record(checks: dict[str, Any], account: dict[str, Any], updates: dict[str, Any]) -> None:
    ident = _account_identity(account)
    key = _account_key(ident, checks)
    if not key:
        return
    old = checks.pop(key, {})
    ident = {field: value or old.get(field, "") for field, value in ident.items()}
    checks[ident["uid"] or ident["name"] or ident["nick"]] = {**old, **ident, **updates}


def _doctor_result(platform_name: str, env: dict[str, str]) -> dict[str, Any]:
    checked_at = datetime.now(CN).isoformat()
    code, output = _run_tb(platform_name, [platform_name, "doctor"], env, timeout=45)
    success = ("checkAccess 通过", "登录态有效") if platform_name == "alimama" else ("probe = ok",)
    ok = code == 0 and any(marker in output for marker in success)
    summary = _PLATFORMS[platform_name] + ("登录态有效" if ok else "未登录或取数桥未连通")
    # Only publish known diagnostics. Upstream exception bodies can contain credentials.
    if ok:
        detail = "checkAccess 通过" if platform_name == "alimama" else "销售店铺列表探测通过"
    elif code == 124:
        detail = "检测超时，请确认浏览器和平台页面可以访问。"
    elif code == 127:
        detail = "取数工具未安装或无法启动。"
    else:
        detail = "请在取数用的浏览器打开对应平台、完成登录后重试。"
    category = "ok"
    if not ok:
        from .collector import _failure_category
        category = _failure_category(platform_name, output, code)
    transport = ("extension" if "通过浏览器插件取数" in output else
                 "cookies" if re.search(r"读到 [0-9]+ 个 (?:alimama/)?taobao 域 cookie", output) else None)
    return {"checked_at": checked_at, "code": code, "ok": ok, "summary": summary, "detail": detail,
            "transport": transport, "category": category}


def _live_list(env: dict[str, str]) -> dict[str, Any]:
    listed = _run_bridge_account_op("list", "", env, timeout=25)
    if listed.get("current") is not None:
        return listed
    code, output = _run_tb("alimama", ["account", "list"], env, timeout=25)
    if code == 0:
        nick, accounts = _parse_account_list(output)
        return {"current": {"loggedIn": bool(nick), "nick": nick}, "accounts": accounts}
    return listed


def _prefer_chrome_cookies(mode: str, env: dict[str, str], wake: dict[str, Any]) -> bool:
    return mode == "auto" and current_platform() != "windows" and not env.get("TB_BROWSER") and not wake.get("managed")


def _cookie_env(env: dict[str, str]) -> dict[str, str]:
    cookies = dict(env, ALIMAMA_MODE="cookies", SYCM_MODE="cookies")
    cookies.pop("TB_BROWSER", None)
    return cookies


def _other_bridge_instances(listed: dict[str, Any]):
    instances = (row for row in listed.get("instances") or []
                 if row.get("id") and row["id"] != listed.get("browser_binding"))
    return sorted(instances, key=lambda row: not row.get("loggedIn"))


def _run_doctors(env: dict[str, str]) -> dict[str, dict[str, Any]]:
    return {key: _doctor_result(key, env) for key in _PLATFORMS}


def _doctor_count(doctors: dict[str, dict[str, Any]]) -> int:
    return sum(row["ok"] for row in doctors.values())


def _check_extension(env: dict[str, str], *, managed: bool = False) -> tuple:
    env = dict(env, ALIMAMA_MODE="extension", SYCM_MODE="extension")
    pinned = env.get("TB_BROWSER")
    listed = _live_list(env)
    binding = listed.get("browser_binding")
    if pinned and binding and str(binding) != pinned:
        listed = {}
    if binding and not pinned:
        env["TB_BROWSER"] = str(binding)
    doctors = _run_doctors(env)
    if pinned or managed or _doctor_count(doctors) == len(_PLATFORMS):
        return env, listed, doctors

    selected = None
    last_trial = env
    for candidate in _other_bridge_instances(listed):
        last_trial = dict(env, TB_BROWSER=str(candidate["id"]))
        trial = _run_doctors(last_trial)
        if _doctor_count(trial) > _doctor_count(doctors):
            env, doctors, selected = last_trial, trial, candidate
            if _doctor_count(doctors) == len(_PLATFORMS):
                break
    if env is not last_trial and env.get("TB_BROWSER"):
        # Explicit doctor probes update both tools' remembered binding.
        _run_doctors(env)
    if selected:
        listed = _live_list(env)
        if listed.get("browser_binding") != env["TB_BROWSER"]:
            listed = {"current": selected, "browser_binding": env["TB_BROWSER"]}
    return env, listed, doctors


@session_operation
def check_auth_status(db_path: Path = DEFAULT_DB, *, shop: str = "") -> dict[str, Any]:
    """Check reports and the selected shop's review sources under one lease."""
    if not isinstance(shop, str) or len(shop) > 256:
        raise ValueError("无效的店铺名")
    from . import login_recovery
    with _ACCOUNT_SESSION_LOCK:
        try:
            account = login_recovery.before_check(db_path, shop.strip())
            result = _check_auth_status(db_path, shop.strip(), account)
            account = login_recovery.check_completed(db_path, result["platform_checks"])
            if account:
                result = _check_auth_status(db_path, shop.strip(), account)
                login_recovery.check_completed(db_path, result["platform_checks"], retry=False)
            return result
        except login_recovery.Paused as exc:
            raise ValueError(str(exc)) from None


def _check_auth_status(db_path: Path, shop: str, account=None) -> dict[str, Any]:
    started = datetime.now(CN).isoformat()
    cfg = get_auth_config(db_path)
    mgr = managed_browser.get_manager()
    wake = {"ready": True} if cfg["mode"] == "cookies" else mgr.ensure_ready_for_collection(db_path)
    env = build_tb_env(db_path)
    env.pop("TB_ACCOUNT", None)
    env["MIAO_CHECK_BROWSER"] = "1"
    listed = {}
    cookies = cfg["mode"] == "cookies"
    from . import login_recovery
    shared = login_recovery.selected(db_path, shop)
    challenged = False
    try:
        if wake.get("ready"):
            if shared:
                listed = account
                if listed.get("browser_binding") != shared.instance_id or str(
                        (listed.get("current") or {}).get("uid") or "") != shared.uid:
                    raise login_recovery.Paused("identity")
                doctors = {}
                for key in _PLATFORMS:
                    if challenged:
                        doctors[key] = {"ok": False, "code": 1, "checked_at": started,
                                        "summary": "已跳过", "detail": "请先完成人工验证"}
                    else:
                        doctors[key] = _doctor_result(key, env)
                        challenged = doctors[key].get("category") == "risk"
            elif cookies or _prefer_chrome_cookies(cfg["mode"], env, wake):
                env = _cookie_env(env)
                doctors = _run_doctors(env)
                cookies = True
            if not shared and cfg["mode"] != "cookies" and (not cookies or _doctor_count(doctors) < len(_PLATFORMS)):
                ext_env, ext_listed, ext_doctors = _check_extension(env, managed=bool(wake.get("managed")))
                if not cookies or not _doctor_count(doctors) or _doctor_count(ext_doctors) > _doctor_count(doctors):
                    env, listed, doctors, cookies = ext_env, ext_listed, ext_doctors, False
        else:
            doctors = {
                key: {"ok": False, "code": 1, "checked_at": started, "summary": "专用后台浏览器未就绪",
                      "detail": "请打开专用浏览器并确认取数桥已启用。"}
                for key in _PLATFORMS
            }
    finally:
        if cfg["mode"] != "cookies":
            mgr.mark_activity()
    avatar_meta: dict[str, str] = {}
    if cookies and _doctor_count(doctors):
        profile = _fetch_shop_profile(env) if doctors["sycm"]["ok"] else {}
        label = profile.get("shop_title") or profile.get("login_user_name") or cfg["shop"] or "Chrome 实时登录"
        listed["current"] = {"loggedIn": True, "name": label,
                             "uid": profile.get("main_user_id", ""),
                             "nick": profile.get("login_user_name") or profile.get("shop_title", "")}
        if doctors["sycm"]["ok"]:
            avatar_meta = _ensure_account_avatar(
                db_path, listed["current"], get_account_checks(db_path), env, profile=profile,
            )
    elif not challenged and wake.get("ready") and doctors["sycm"]["ok"]:
        pre_checks = get_account_checks(db_path)
        active_hint = (listed.get("current") or {}) if (listed.get("current") or {}).get("loggedIn") else {"name": cfg["shop"] or "当前浏览器"}
        avatar_meta = _ensure_account_avatar(db_path, active_hint, pre_checks, env)
    if wake.get("ready") and not challenged and not cookies:
        from . import reviews
        from ._base_query import _default_shop
        target_shop = shop or cfg["shop"]
        if not target_shop and db_path.is_file():
            with read_connection(db_path) as conn:
                target_shop = _default_shop(conn, "")
        if target_shop:
            reviews.auto_bind_shop_if_matched(db_path, target_shop, listed=listed)
    diagnostics = platform_checks.check_platforms(
        db_path, shop or cfg["shop"], doctors, env, wake.get("ready") and not challenged, listed)
    stamp = datetime.now(CN).isoformat()
    result = {
        "platform_checks": diagnostics,
        "checked_at": stamp, "config": cfg, "platform": current_platform(),
        "ready": all(value["ok"] for value in doctors.values()),
        "extension_path": str(ALIMAMA_ROOT / "extension" / "unpacked"),
        **({"browser_binding": env["TB_BROWSER"]} if env.get("TB_BROWSER") and not cookies else {}),
        **doctors,
    }
    with write_connection(db_path) as conn:
        ensure_miao_schema(conn)
        conn.execute("BEGIN IMMEDIATE")
        checks, _ = _read_setting(conn, "auth_account_checks")
        last, last_at = _read_setting(conn, "auth_last_check")
        config_at = _config_at(conn)
        if last.get("platform", result["platform"]) != result["platform"]:
            last = {}
        identified = bool((listed.get("current") or {}).get("loggedIn"))
        if cookies or not identified:
            accounts = listed.get("accounts", last.get("saved_accounts", []))
            listed = {
                "current": listed.get("current") or {},
                "accounts": [dict(row, active=False) for row in accounts] if cfg["mode"] != "cookies" else [],
            }
        state = _account_state(listed, checks, result)
        result["tested_account"] = state["current"]
        if state["current_logged_in"] and config_at <= started:
            active = next((row for row in state["saved_accounts"] if row["active"]), state["current"])
            updates: dict[str, Any] = {**avatar_meta}
            if identified:
                updates["platform_checks"] = diagnostics
                updates.update({key: {field: row[field] for field in ("ok", "summary", "checked_at", "category")
                                      if field in row} for key, row in doctors.items()})
            if updates:
                _update_account_record(checks, active, updates)
                _write_setting(conn, "auth_account_checks", checks, stamp)
                state = _account_state(listed, checks, result)
        result.update(state)
        if config_at <= started and last_at <= started:
            _write_setting(conn, "auth_last_check", result, started)
    connections = get_auth_connections(db_path)
    return {**_project_auth_check(result, connections), "connections": connections}


def _apply_probe(checks: dict[str, Any], row: dict[str, Any], stamp: str) -> None:
    alive, how = row["alive"], row["how"]
    updates = {"probe": {"alive": alive, "how": how, "checked_at": stamp}}
    failed_names = how.split("（", 1)[0]
    # The bridge checks 千牛 and 生意参谋. It does not probe 万相台.
    if "已掉线" in how or ("生意参谋" in failed_names and (alive is True or "重新登录" in failed_names)):
        updates["sycm"] = {
            "ok": alive is True, "checked_at": stamp, "category": "ok" if alive is True else "login",
            "summary": "生意参谋正常" if alive is True else "生意参谋要重新登录",
        }
    _update_account_record(checks, row, updates)


def _safe_login_url(value: Any) -> str:
    if not isinstance(value, str):
        return _LOGIN_URL
    try:
        url = urlsplit(value)
        if url.scheme == "https" and url.netloc == "login.taobao.com" and not url.query and not url.fragment:
            return value
    except ValueError:
        pass
    return _LOGIN_URL


@session_operation
def manage_account(db_path: Path, action: str, name: str = "") -> dict[str, Any]:
    action, name = action.strip(), name.strip()
    if action not in ("save", "use", "fresh", "check", "list"):
        raise ValueError("action 仅支持 save / use / fresh / check / list")
    if action == "use" and not name:
        raise ValueError("切换账号需要提供账号名称")
    with _ACCOUNT_SESSION_LOCK:
        return _manage_account(db_path, action, name)


def _manage_account(db_path: Path, action: str, name: str) -> dict[str, Any]:
    from . import login_recovery
    if action in ("fresh", "use") and login_recovery.status(db_path)["enabled"]:
        raise ValueError("切换账号前，请先关闭四平台共享登录")
    fail = {"ok": False, "action": action, "code": 1}
    if get_auth_config(db_path)["mode"] == "cookies":
        return {**fail, "output": "仅读 Chrome 模式不支持多账号管理，请先启用自动或浏览器插件模式。"}
    mgr = managed_browser.get_manager()
    wake = mgr.ensure_ready_for_collection(db_path)
    if not wake.get("ready"):
        return {**fail, "output": "专用浏览器未就绪，请打开登录窗口并确认取数桥已启用。"}
    env = build_tb_env(db_path)
    env.pop("TB_ACCOUNT", None)
    try:
        operated = _run_bridge_account_op(action, name, env, timeout=70 if action == "check" else 45)
        if operated.get("ok") is False:
            return {**fail, "output": operated.get("output") or _BRIDGE_ERROR}
        listed = operated if action == "list" else _run_bridge_account_op("list", "", env)
        saved_avatar_meta: dict[str, str] = {}
        if action == "save":
            saved_avatar_meta = _ensure_account_avatar(db_path, _account_identity(operated), get_account_checks(db_path), env)
    finally:
        mgr.mark_activity()

    stamp = datetime.now(CN).isoformat()
    with write_connection(db_path) as conn:
        ensure_miao_schema(conn)
        conn.execute("BEGIN IMMEDIATE")
        local = current_platform()
        last, _ = _read_setting(conn, "auth_last_check")
        if last.get("platform", local) != local:
            last = {}
        elif "platform" not in last:
            for key in _PLATFORMS:
                if isinstance(last.get(key), dict):
                    last[key].pop("detail", None)
        before = last.get("current") or {"loggedIn": bool(last.get("current_account")),
                                        "nick": last.get("current_nick") or last.get("current_account"),
                                        "uid": last.get("current_uid")}
        refreshed = "current" in listed
        if not refreshed:
            current = before
            if action == "fresh":
                current = {}
            elif action in ("save", "use"):
                current = {**_account_identity(operated), "loggedIn": True}
            accounts = [dict(row, active=False) for row in last.get("saved_accounts", [])]
            if action == "save":
                accounts = [row for row in accounts if row.get("name") != operated.get("name")]
                accounts.append(_account_identity(operated))
            listed = {"current": current, "accounts": accounts}
        current = _current_info(listed["current"])
        changed = (before.get("loggedIn") != current["loggedIn"] or
                   (current["loggedIn"] and not _same_account(before, current)))
        invalidate = changed or action == "fresh" or (action == "use" and not operated.get("already"))
        if invalidate:
            last.pop("platform_checks", None)
            cfg_row, config_at = _read_setting(conn, "auth_config")
            cfg = _profile_row(cfg_row, config_at)
            cfg["updated_by_platform"][local] = stamp
            _write_setting(conn, "auth_config", cfg, stamp)

        checks, _ = _read_setting(conn, "auth_account_checks")
        results = []
        if action == "save" and saved_avatar_meta:
            _update_account_record(checks, _account_identity(operated), saved_avatar_meta)
            _write_setting(conn, "auth_account_checks", checks, stamp)
        if action == "check":
            for raw in operated.get("results", []):
                ident = _account_identity(raw)
                account = next((row for row in listed["accounts"] if row.get("name") == ident["name"]), {})
                row = {**_account_identity({**ident, "uid": ident["uid"] or account.get("uid")}),
                       "alive": raw.get("alive"), "how": _sanitize(str(raw.get("how") or "")),
                       "checked_at": stamp}
                _apply_probe(checks, row, stamp)
                results.append(row)
            if results:
                _write_setting(conn, "auth_account_checks", checks, stamp)

        state = _account_state(listed, checks, {} if invalidate else last)
        _write_setting(conn, "auth_last_check", {**last, **state, "platform": local}, stamp)

    messages = {"list": "已同步账号列表", "save": "账号已保存", "use": "已切换账号",
                "fresh": "扫码环境已准备", "check": "查活已完成"}
    output = messages[action] if refreshed else messages[action] + "，账号列表暂未同步，请稍后重试。"
    login_url = _safe_login_url(operated.get("loginUrl") or operated.get("login_url")) if action == "fresh" else ""
    return {
        "ok": True, "code": 0, "action": action, "output": output,
        "login_url": login_url, "results": results, **state, "accounts_state": state,
        **(_account_identity(operated) if action in ("save", "use") else {}),
        **({"already": bool(operated.get("already"))} if action == "use" else {}),
        **({"scope": "taobao", "loginUrl": login_url} if action == "fresh" else {}),
    }
