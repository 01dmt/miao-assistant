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

import ctypes
from ctypes import wintypes
from datetime import datetime
import json
import os
from pathlib import Path
import platform
import re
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
from .config import ALIMAMA_ROOT, CN, DATA_DIR, DEFAULT_DB, DEFAULT_EXTENSION_ID
from .schema import ensure_miao_schema

SETTINGS_KEY = "managed_browser_config"
PROFILE_DIR_NAME = "browser-profile"
STATE_FILENAME = ".miao_browser_state.json"

DEFAULT_MANAGED_BROWSER_CONFIG: dict[str, Any] = {
    "enabled": False,
    "browser": "auto",        # auto (优先 Edge，再 Chrome) | edge | chrome | custom
    "binary_path": "",
    "idle_release": False,    # 省内存模式：闲置超过 idle_minutes 后优雅关闭，下次采集前自动拉起
    "idle_minutes": 10,
    "auto_start": True,       # 喵助理启动时（enabled=True 且非省内存模式）自动隐身启动
    "bind_instance": "",      # 专用浏览器取数桥插件 instanceId（自动检测或手动指定，用于 TB_BROWSER 绑定）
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


def _platform_name() -> str:
    sys_name = platform.system().lower()
    if sys_name == "windows":
        return "windows"
    if sys_name == "darwin":
        return "macos"
    return "linux"


def get_profile_dir(db_path: Path = DEFAULT_DB) -> Path:
    data_dir = db_path.parent if db_path else DATA_DIR
    return (data_dir / PROFILE_DIR_NAME).resolve()


def _state_file(profile_dir: Path) -> Path:
    return profile_dir / STATE_FILENAME


def get_browser_config(db_path: Path = DEFAULT_DB) -> dict[str, Any]:
    cfg = dict(DEFAULT_MANAGED_BROWSER_CONFIG)
    if db_path.is_file():
        try:
            with read_connection(db_path) as conn:
                row = conn.execute(
                    "SELECT value_json FROM miao_settings WHERE key = ?",
                    (SETTINGS_KEY,),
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
    cfg["browser"] = browser if browser in ("auto", "edge", "chrome", "custom") else "auto"
    cfg["binary_path"] = str(cfg.get("binary_path") or "").strip()
    cfg["idle_release"] = bool(cfg.get("idle_release", False))
    try:
        idle_min = int(cfg.get("idle_minutes", 10))
    except (TypeError, ValueError):
        idle_min = 10
    cfg["idle_minutes"] = max(3, min(120, idle_min))
    cfg["auto_start"] = bool(cfg.get("auto_start", True))
    cfg["bind_instance"] = str(cfg.get("bind_instance") or "").strip().lower()
    return cfg


@session_operation
def save_browser_config(db_path: Path, payload: dict[str, Any]) -> dict[str, Any]:
    cur = get_browser_config(db_path)
    merged = dict(cur)
    if "enabled" in payload:
        merged["enabled"] = bool(payload["enabled"])
    if "browser" in payload:
        b = str(payload["browser"] or "auto").strip().lower()
        if b not in ("auto", "edge", "chrome", "custom"):
            raise ValueError("浏览器类型仅支持 auto / edge / chrome / custom")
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
        merged["bind_instance"] = raw_inst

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
                (SETTINGS_KEY, json.dumps({**merged, "platform": _platform_name()}, ensure_ascii=False), now),
            )
    return merged


def detect_installed_browsers(
    *,
    is_windows: bool | None = None,
    env: dict[str, str] | None = None,
) -> list[dict[str, str]]:
    """Detect installed Chromium browsers (Edge / Chrome) on the current machine."""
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
    return found


def resolve_browser_binary(
    cfg: dict[str, Any],
    *,
    detected: list[dict[str, str]] | None = None,
) -> tuple[str, str]:
    """Return (browser_id, executable_path) or ('', '') if unavailable."""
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

    browsers = detect_installed_browsers() if detected is None else detected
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
    if browsers:
        return browsers[0]["id"], browsers[0]["path"]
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


def detect_profile_instance_id(profile_dir: Path, extension_ids: tuple[str, ...] = _KNOWN_EXT_IDS) -> str:
    """Read the extension's chrome.storage.local `instanceId` from the dedicated profile (read-only)."""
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


def prepare_dedicated_profile(profile_dir: Path, *, is_running: bool = False) -> None:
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
        session_cfg["restore_on_startup"] = 1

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

    try:
        pref_path.write_text(json.dumps(prefs, ensure_ascii=False), encoding="utf-8")
    except OSError:
        pass


def build_launch_args(
    binary_path: str,
    profile_dir: Path,
    *,
    browser_id: str = "edge",
    visible: bool = False,
    urls: list[str] | None = None,
    debug_port: int | None = None,
) -> list[str]:
    """Build Chrome/Edge command-line arguments for the dedicated profile."""
    args = [
        str(binary_path),
        f"--user-data-dir={profile_dir}",
        "--no-first-run",
        "--no-default-browser-check",
        "--disable-background-timer-throttling",
        "--disable-backgrounding-occluded-windows",
        "--disable-renderer-backgrounding",
        "--disable-features=CalculateNativeWinOcclusion",
        "--restore-last-session",
        "--window-size=1120,760",
    ]
    if debug_port and int(debug_port) > 0:
        args.append(f"--remote-debugging-port={int(debug_port)}")
        args.append("--remote-debugging-address=127.0.0.1")
    if not visible:
        args.append(f"--window-position={CLOAK_POS},{CLOAK_POS}")
    if browser_id == "edge":
        args.append("--no-service-autorun")
    if urls:
        args.extend(urls)
    elif not visible and not (profile_dir / "Default" / "Sessions").is_dir():
        args.append("about:blank")
    return args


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


def _win_find_profile_pids(profile_dir: Path) -> list[int]:
    """Return main browser process PIDs (without --type=) running with this --user-data-dir on Windows."""
    if os.name != "nt":
        return []
    needle = str(profile_dir).lower()
    # Escape single quotes for PowerShell
    ps_needle = needle.replace("'", "''")
    ps_script = (
        f"$n = '{ps_needle}'; "
        "Get-CimInstance Win32_Process | Where-Object { "
        "$_.CommandLine -and $_.CommandLine.ToLower().Contains($n) -and "
        "(-not $_.CommandLine.ToLower().Contains('--type=')) "
        "} | Select-Object -ExpandProperty ProcessId"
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
            if s.isdigit():
                pids.append(int(s))
        return pids
    except Exception:
        return []


def _posix_find_profile_pids(profile_dir: Path) -> list[int]:
    if os.name == "nt":
        return []
    needle = f"--user-data-dir={profile_dir}"
    try:
        proc = subprocess.run(["ps", "-axo", "pid=,command="], capture_output=True, text=True, timeout=5)
        pids: list[int] = []
        for line in (proc.stdout or "").splitlines():
            s = line.strip()
            if not s or needle not in s or "--type=" in s:
                continue
            parts = s.split(None, 1)
            if parts and parts[0].isdigit():
                pids.append(int(parts[0]))
        return pids
    except Exception:
        return []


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
        return True
    except OSError:
        return False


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

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._proc: subprocess.Popen | None = None
        self._tracked_pid: int | None = None
        self._tracked_profile: Path | None = None
        self._debug_port: int | None = None
        self._visible: bool = False
        self._last_activity: float = 0.0
        self._last_error: str = ""
        self._started_at: str = ""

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

    def _resolve_debug_port(self, profile_dir: Path) -> int | None:
        if self._debug_port and self._tracked_profile == profile_dir:
            return self._debug_port
        port = _read_devtools_active_port(profile_dir)
        if port:
            self._debug_port = port
            return port
        data = self._load_persisted_state(profile_dir)
        try:
            saved_port = int(data.get("debug_port") or 0)
            if 1024 <= saved_port <= 65535:
                self._debug_port = saved_port
                return saved_port
        except (ValueError, TypeError):
            pass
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
            else:
                port_val = debug_port if debug_port is not None else self._debug_port
                sf.write_text(
                    json.dumps(
                        {
                            "pid": pid,
                            "visible": visible,
                            "debug_port": port_val or 0,
                            "updated_at": datetime.now(CN).isoformat(timespec="seconds"),
                        },
                        ensure_ascii=False,
                    ),
                    encoding="utf-8",
                )
        except OSError:
            pass

    def _active_pids(self, profile_dir: Path) -> list[int]:
        pids: list[int] = []
        if self._proc is not None and self._tracked_profile == profile_dir:
            if self._proc.poll() is None and self._proc.pid:
                pids.append(int(self._proc.pid))
            else:
                self._proc = None
        if self._tracked_pid and self._tracked_profile == profile_dir and self._tracked_pid not in pids:
            if _is_pid_alive(self._tracked_pid):
                pids.append(self._tracked_pid)
            else:
                self._tracked_pid = None
        if not pids:
            saved_pid = self._load_persisted_pid(profile_dir)
            if saved_pid and _is_pid_alive(saved_pid):
                # Confirm it still matches this profile via process scan when possible
                scanned = _win_find_profile_pids(profile_dir) if os.name == "nt" else _posix_find_profile_pids(profile_dir)
                if scanned:
                    pids.extend(scanned)
                else:
                    pids.append(saved_pid)
            else:
                scanned = _win_find_profile_pids(profile_dir) if os.name == "nt" else _posix_find_profile_pids(profile_dir)
                pids.extend(scanned)
        if pids:
            self._tracked_pid = pids[0]
            self._tracked_profile = profile_dir
        return list(dict.fromkeys(pids))

    def mark_activity(self) -> None:
        with self._lock:
            self._last_activity = time.monotonic()

    def is_running(self, db_path: Path = DEFAULT_DB) -> bool:
        with self._lock:
            return bool(self._active_pids(get_profile_dir(db_path)))

    def _spawn_process(self, cmd: list[str], *, visible: bool) -> subprocess.Popen:
        kwargs: dict[str, Any] = {
            "stdout": subprocess.DEVNULL,
            "stderr": subprocess.DEVNULL,
            "close_fds": True,
        }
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
    ) -> dict[str, Any]:
        with self._lock:
            cfg = get_browser_config(db_path)
            profile_dir = get_profile_dir(db_path)
            bid, binary = resolve_browser_binary(cfg)
            if not binary:
                self._last_error = "未检测到 Microsoft Edge 或 Google Chrome，请在设置中指定浏览器路径。"
                return {"ok": False, "error": self._last_error, "status": self.get_status(db_path)}

            existing = self._active_pids(profile_dir)
            if existing:
                if visible:
                    if urls:
                        try:
                            self._spawn_process([binary, f"--user-data-dir={profile_dir}", *urls], visible=True)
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

            prepare_dedicated_profile(profile_dir, is_running=False)
            debug_port = _pick_free_local_port() or None
            cmd = build_launch_args(
                binary, profile_dir, browser_id=bid, visible=visible, urls=urls, debug_port=debug_port
            )
            try:
                proc = self._spawn_process(cmd, visible=visible)
            except OSError as exc:
                self._last_error = f"无法启动专用浏览器：{exc}"
                return {"ok": False, "error": self._last_error, "status": self.get_status(db_path)}

            self._proc = proc
            self._tracked_pid = int(proc.pid)
            self._tracked_profile = profile_dir
            self._debug_port = debug_port
            self._started_at = datetime.now(CN).isoformat(timespec="seconds")
            self._last_activity = time.monotonic()
            self._last_error = ""
            self._visible = visible
            self._save_persisted_state(profile_dir, int(proc.pid), visible, debug_port=debug_port)

            if not visible and os.name == "nt":
                self._hide_until_ready(profile_dir, {int(proc.pid)}, timeout=8.0)

            return {
                "ok": True,
                "already_running": False,
                "pid": int(proc.pid),
                "message": "已打开专用浏览器窗口（请完成插件加载或登录）" if visible else "专用浏览器已在后台隐身启动",
                "status": self.get_status(db_path),
            }

    @session_operation(method=True)
    def open_setup_or_login(self, db_path: Path = DEFAULT_DB, *, force_setup: bool = False) -> dict[str, Any]:
        """Show the dedicated browser window for first-time extension setup or Taobao/SYCM QR login."""
        cfg = get_browser_config(db_path)
        profile_dir = get_profile_dir(db_path)
        bid, _ = resolve_browser_binary(cfg)
        ext = inspect_profile_extension(profile_dir)
        urls: list[str] = []
        if force_setup or not ext.get("installed") or not ext.get("enabled"):
            urls.append(_extensions_page_url(bid or "edge"))
        urls.extend(["https://one.alimama.com/index.html", "https://sycm.taobao.com/"])
        return self.start(db_path, visible=True, urls=urls)

    @session_operation(method=True)
    def hide(self, db_path: Path = DEFAULT_DB, *, auto_bind: bool = True, cleanup_tabs: bool = True) -> dict[str, Any]:
        with self._lock:
            profile_dir = get_profile_dir(db_path)
            pids = self._active_pids(profile_dir)
            if not pids:
                return {"ok": False, "error": "专用浏览器当前未运行", "status": self.get_status(db_path)}
            affected = _win_set_windows_visible(set(pids), False) if os.name == "nt" else 0
            closed_tabs = 0
            if cleanup_tabs:
                debug_port = self._resolve_debug_port(profile_dir)
                if debug_port:
                    clean_res = cleanup_heavy_tabs(debug_port)
                    closed_tabs = int(clean_res.get("closed") or 0)
                    if os.name == "nt":
                        _win_set_windows_visible(set(pids), False)
            self._visible = False
            self._last_activity = time.monotonic()
            self._save_persisted_state(profile_dir, pids[0], False)
            if auto_bind:
                self._maybe_persist_instance_binding(db_path, profile_dir)
            if os.name == "nt":
                msg = (f"已隐藏专用浏览器到后台并清理 {closed_tabs} 个辅助标签，已保留你的业务网页"
                       if closed_tabs else "已隐藏专用浏览器到后台，你的业务网页保持打开")
            else:
                msg = "已标记为后台模式，你的业务网页保持打开（请手动最小化浏览器窗口）"
            return {
                "ok": True,
                "affected_windows": affected,
                "closed_tabs": closed_tabs,
                "message": msg,
                "status": self.get_status(db_path),
            }

    @session_operation(method=True)
    def stop(self, db_path: Path = DEFAULT_DB, *, reason: str = "manual") -> dict[str, Any]:
        with self._lock:
            profile_dir = get_profile_dir(db_path)
            pids = self._active_pids(profile_dir)
            if not pids:
                self._proc = None
                self._tracked_pid = None
                self._visible = False
                self._save_persisted_state(profile_dir, None, False)
                return {"ok": True, "already_stopped": True, "message": "专用浏览器未在运行", "status": self.get_status(db_path)}

            # Graceful shutdown first so Chromium flushes session cookies (restore_on_startup=1)
            if os.name == "nt":
                _win_graceful_close(set(pids))
            else:
                for pid in pids:
                    try:
                        os.kill(pid, signal.SIGTERM)
                    except OSError:
                        pass

            deadline = time.monotonic() + 8.0
            while time.monotonic() < deadline:
                if not any(_is_pid_alive(pid) for pid in pids):
                    break
                time.sleep(0.25)

            # Force terminate any straggler
            still_alive = [pid for pid in pids if _is_pid_alive(pid)]
            if still_alive:
                if self._proc is not None and self._proc.poll() is None:
                    try:
                        self._proc.terminate()
                        self._proc.wait(timeout=3)
                    except Exception:
                        try:
                            self._proc.kill()
                        except Exception:
                            pass
                else:
                    for pid in still_alive:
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

            self._proc = None
            self._tracked_pid = None
            self._debug_port = None
            self._visible = False
            self._save_persisted_state(profile_dir, None, False)
            label = "闲置超时自动释放内存" if reason == "idle_release" else "已优雅关闭专用浏览器"
            return {"ok": True, "message": label, "status": self.get_status(db_path)}

    @session_operation(method=True)
    def _maybe_persist_instance_binding(self, db_path: Path, profile_dir: Path) -> str:
        inst = detect_profile_instance_id(profile_dir)
        if not inst:
            return ""
        cfg = get_browser_config(db_path)
        if cfg.get("bind_instance") != inst:
            save_browser_config(db_path, {"bind_instance": inst})
        return inst

    @session_operation(method=True)
    def ensure_ready_for_collection(self, db_path: Path = DEFAULT_DB) -> dict[str, Any]:
        """Auto-wake the dedicated hidden browser before running tb collection commands (if enabled)."""
        cfg = get_browser_config(db_path)
        if not cfg.get("enabled"):
            return {"managed": False, "ready": True}

        with self._lock:
            profile_dir = get_profile_dir(db_path)
            self._last_activity = time.monotonic()
            pids = self._active_pids(profile_dir)
            if pids:
                if not self._visible and os.name == "nt":
                    _win_set_windows_visible(set(pids), False)
                self._maybe_persist_instance_binding(db_path, profile_dir)
                return {"managed": True, "ready": True, "woke_up": False, "pid": pids[0]}

            ext = inspect_profile_extension(profile_dir)
            if not ext.get("installed") or not ext.get("enabled"):
                return {
                    "managed": True,
                    "ready": False,
                    "error": "专用后台浏览器尚未加载取数桥插件，请先在「账号与连接 → 专用后台浏览器」点击「打开登录/配置窗」加载一次插件。",
                }

            res = self.start(db_path, visible=False)
            if not res.get("ok"):
                return {"managed": True, "ready": False, "error": res.get("error") or "专用浏览器启动失败"}

            # Give the extension service worker a brief moment to boot and connect to the bridge port
            time.sleep(3.5)
            self._maybe_persist_instance_binding(db_path, profile_dir)
            return {"managed": True, "ready": True, "woke_up": True, "pid": res.get("pid")}

    @session_operation(method=True)
    def maybe_idle_release(
        self,
        db_path: Path = DEFAULT_DB,
        *,
        is_busy: bool = False,
        now_mono: float | None = None,
    ) -> dict[str, Any]:
        """Release dedicated browser memory when idle_release=True and idle threshold is exceeded."""
        cfg = get_browser_config(db_path)
        if not cfg.get("enabled") or not cfg.get("idle_release"):
            return {"released": False, "reason": "disabled"}
        if is_busy:
            self.mark_activity()
            return {"released": False, "reason": "busy"}

        with self._lock:
            profile_dir = get_profile_dir(db_path)
            pids = self._active_pids(profile_dir)
            if not pids:
                return {"released": False, "reason": "not_running"}
            # Never auto-close while the user has the login/setup window visibly open
            visible = self._visible or (os.name == "nt" and _win_any_window_visible(set(pids)))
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
        cfg = get_browser_config(db_path)
        if not cfg.get("enabled"):
            return ""
        if cfg.get("bind_instance"):
            return str(cfg["bind_instance"])
        profile_dir = get_profile_dir(db_path)
        return detect_profile_instance_id(profile_dir)

    def session_generation(self, db_path: Path) -> tuple:
        """Current managed-browser process and DevTools endpoint, without rebinding."""
        with self._lock:
            profile_dir = get_profile_dir(db_path)
            return tuple(sorted(self._active_pids(profile_dir))), _read_devtools_active_port(profile_dir)

    def get_status(self, db_path: Path = DEFAULT_DB, *, include_memory: bool = False) -> dict[str, Any]:
        with self._lock:
            cfg = get_browser_config(db_path)
            profile_dir = get_profile_dir(db_path)
            detected = detect_installed_browsers()
            bid, binary = resolve_browser_binary(cfg, detected=detected)
            ext = inspect_profile_extension(profile_dir)
            detected_inst = detect_profile_instance_id(profile_dir)
            pids = self._active_pids(profile_dir)
            running = bool(pids)
            if running and os.name == "nt":
                self._visible = _win_any_window_visible(set(pids))
            elif not running:
                self._visible = False
            idle_sec = int(max(0.0, time.monotonic() - self._last_activity)) if (running and self._last_activity > 0) else None
            mem_mb = _win_profile_memory_mb(profile_dir) if (include_memory and running and os.name == "nt") else None
            return {
                "platform": _platform_name(),
                "supported": os.name == "nt",
                "config": cfg,
                "detected_browsers": detected,
                "resolved_browser": bid,
                "resolved_binary": binary,
                "profile_dir": str(profile_dir),
                "extension_path": str(ALIMAMA_ROOT / "extension" / "unpacked"),
                "extension_installed": bool(ext.get("installed")),
                "extension_enabled": bool(ext.get("enabled")),
                "extension_version": str(ext.get("version") or ""),
                "detected_instance_id": detected_inst,
                "effective_binding": cfg.get("bind_instance") or detected_inst,
                "running": running,
                "visible": bool(self._visible) if running else False,
                "pid": pids[0] if pids else None,
                "memory_mb": mem_mb,
                "idle_seconds": idle_sec,
                "started_at": self._started_at if running else "",
                "last_error": self._last_error,
            }


_MANAGER = ManagedBrowserManager()


def get_manager() -> ManagedBrowserManager:
    return _MANAGER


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
