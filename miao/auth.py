"""喵助理账号与 Cookies / 取数桥连接检测与快捷配置（不存储、不回显任何 Cookie/Token 原文）。"""
from __future__ import annotations

from datetime import datetime
import json
import logging
import os
from pathlib import Path
import re
import sqlite3
import subprocess
from typing import Any

from . import browser as managed_browser
from .config import ALIMAMA_ROOT, CN, DEFAULT_DB, DEFAULT_EXTENSION_ID, ROOT, SYCM_ROOT
from .schema import ensure_miao_schema

DEFAULT_AUTH_CONFIG: dict[str, str] = {
    "mode": "extension",          # extension | cookies | auto
    "extension_id": DEFAULT_EXTENSION_ID,
    "account": "",
    "shop": "",
    "browser_url": "",            # NAS/Docker 内置浏览器地址（留空则 Docker 下自动用 https://<当前主机>:4321/）
}

_SENSITIVE_RE = re.compile(r"(cookie|token|csrf|_tb_token_)\s*[:=]\s*[^\s,;\"']{6,}", re.I)
_CMD_META_RE = re.compile(r'[\s|&<>()^,;=!"]')
_TB_BOOTSTRAP = (
    "import os, runpy, sys; "
    "base = os.getcwd(); "
    "pkgs = os.path.join(base, '.python-packages'); "
    "sys.path[:0] = [p for p in (base, pkgs) if p not in sys.path]; "
    "sys.argv = ['tb', *sys.argv[1:]]; "
    "runpy.run_module('tb', run_name='__main__', alter_sys=True)"
)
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


def get_auth_config(db_path: Path = DEFAULT_DB) -> dict[str, str]:
    cfg = dict(DEFAULT_AUTH_CONFIG)
    if not db_path.is_file():
        return cfg
    try:
        with sqlite3.connect(f"file:{db_path}?mode=ro", uri=True) as conn:
            row = conn.execute("SELECT value_json FROM miao_settings WHERE key = 'auth_config'").fetchone()
            if row:
                saved = json.loads(row[0])
                if isinstance(saved, dict):
                    for k in cfg:
                        if k in saved and saved[k] is not None:
                            cfg[k] = str(saved[k]).strip()
    except (sqlite3.OperationalError, ValueError):
        pass
    if cfg["mode"] not in ("extension", "cookies", "auto"):
        cfg["mode"] = "extension"
    return cfg


def save_auth_config(db_path: Path, payload: dict[str, Any]) -> dict[str, str]:
    cur = get_auth_config(db_path)
    mode = str(payload.get("mode", cur["mode"])).strip()
    if mode not in ("extension", "cookies", "auto"):
        raise ValueError("取数模式仅支持 extension / cookies / auto")
    new_cfg = {
        "mode": mode,
        "extension_id": str(payload.get("extension_id", cur["extension_id"])).strip(),
        "account": str(payload.get("account", cur["account"])).strip(),
        "shop": str(payload.get("shop", cur["shop"])).strip(),
        "browser_url": str(payload.get("browser_url", cur["browser_url"])).strip(),
    }
    if new_cfg == cur and db_path.is_file():
        return new_cfg
    now = datetime.now(CN).isoformat()
    with sqlite3.connect(db_path) as conn:
        ensure_miao_schema(conn)
        with conn:
            conn.execute(
                """
                INSERT INTO miao_settings(key, value_json, updated_at) VALUES('auth_config', ?, ?)
                ON CONFLICT(key) DO UPDATE SET value_json=excluded.value_json, updated_at=excluded.updated_at
                """,
                (json.dumps(new_cfg, ensure_ascii=False), now),
            )
    return new_cfg


def get_builtin_browser_info(db_path: Path = DEFAULT_DB) -> dict[str, Any]:
    """Return built-in browser metadata for NAS/Docker deployments."""
    cfg = get_auth_config(db_path)
    configured_url = (cfg.get("browser_url") or os.environ.get("MIAO_BROWSER_URL") or "").strip()
    in_docker = Path("/.dockerenv").exists()
    env_port = (os.environ.get("MIAO_BROWSER_PORT") or "").strip()
    scheme = (os.environ.get("MIAO_BROWSER_SCHEME") or "https").strip().rstrip(":/") or "https"
    try:
        port = int(env_port) if env_port else 4321
    except ValueError:
        port = 4321
    enabled = bool(configured_url or in_docker or env_port)
    return {
        "enabled": enabled,
        "url": configured_url,
        "scheme": scheme,
        "port": port,
        "in_docker": in_docker,
    }


def get_last_auth_check(db_path: Path = DEFAULT_DB) -> dict[str, Any] | None:
    if not db_path.is_file():
        return None
    try:
        with sqlite3.connect(f"file:{db_path}?mode=ro", uri=True) as conn:
            row = conn.execute("SELECT value_json FROM miao_settings WHERE key = 'auth_last_check'").fetchone()
            return json.loads(row[0]) if row else None
    except (sqlite3.OperationalError, ValueError):
        return None


def get_auth_connections(db_path: Path) -> dict[str, dict[str, Any]]:
    """Return the latest account evidence for each platform in the current configuration."""
    if not db_path.is_file():
        return {}
    with sqlite3.connect(f"file:{db_path}?mode=ro", uri=True) as conn:
        rows = {
            key: (value, updated) for key, value, updated in conn.execute(
                """SELECT key, value_json, updated_at FROM miao_settings
                   WHERE key IN ('auth_config', 'auth_last_check', 'auth_collection_alimama', 'auth_collection_sycm')"""
            )
        }
    config_at = rows.get("auth_config", ("", ""))[1]
    last = json.loads(rows.get("auth_last_check", ("{}", ""))[0]) or {}
    connections = {}
    for platform in _PLATFORMS:
        collection, collection_at = rows.get(f"auth_collection_{platform}", ("{}", ""))
        manual = last.get(platform)
        manual_at = (manual or {}).get("checked_at") or last.get("checked_at", "")
        if collection_at and collection_at >= max(config_at, manual_at):
            connections[platform] = json.loads(collection)
        elif manual and manual_at >= config_at:
            connections[platform] = {
                "ok": manual["ok"],
                "summary": manual["summary"],
                "checked_at": manual_at,
                "source": "manual",
            }
    return connections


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
    }
    try:
        with sqlite3.connect(db_path, timeout=1) as conn:
            conn.execute(
                """INSERT INTO miao_settings(key, value_json, updated_at)
                   SELECT ?, ?, ? WHERE NOT EXISTS (
                       SELECT 1 FROM miao_settings WHERE key = 'auth_config' AND updated_at > ?
                   )
                   ON CONFLICT(key) DO UPDATE SET value_json=excluded.value_json, updated_at=excluded.updated_at
                   WHERE excluded.updated_at >= miao_settings.updated_at""",
                (f"auth_collection_{platform}", json.dumps(value, ensure_ascii=False), checked_at, checked_at),
            )
    except sqlite3.OperationalError as exc:
        logging.getLogger(__name__).warning("无法保存采集连接状态：%s", exc)


def build_tb_env(db_path: Path = DEFAULT_DB) -> dict[str, str]:
    cfg = get_auth_config(db_path)
    env = dict(os.environ, PYTHONUTF8="1", PYTHONIOENCODING="utf-8")
    env["SYCM_MODE"] = cfg["mode"]
    env["ALIMAMA_MODE"] = cfg["mode"]
    if cfg["mode"] == "extension" and cfg["extension_id"]:
        env["SYCM_ONLY_EXTENSION_IDS"] = cfg["extension_id"]
        env["ALIMAMA_ONLY_EXTENSION_IDS"] = cfg["extension_id"]
    else:
        env.pop("SYCM_ONLY_EXTENSION_IDS", None)
        env.pop("ALIMAMA_ONLY_EXTENSION_IDS", None)
    if cfg["account"]:
        env["TB_ACCOUNT"] = cfg["account"]
    else:
        env.pop("TB_ACCOUNT", None)
    binding = managed_browser.get_manager().get_effective_binding(db_path)
    if binding:
        env["TB_BROWSER"] = binding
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


def _parse_account_list(text: str) -> tuple[str, list[dict[str, str]]]:
    current = ""
    saved: list[dict[str, str]] = []
    for line in text.splitlines():
        s = line.strip()
        m = re.search(r"现在登录[:：]\s*(.+)$", s)
        if m:
            current = m.group(1).strip()
            continue
        # Saved account lines look like: "  name  (account) ..." or "- name: ..."
        if s and not s.startswith(("【", "（", "(", "⚠️", "已连上", "…")):
            parts = s.split()
            if parts and not any(k in s for k in ("还没有存过", "运行：")):
                saved.append({"name": parts[0].lstrip("*-•"), "raw": s})
    return current, saved


def check_auth_status(db_path: Path = DEFAULT_DB) -> dict[str, Any]:
    """Run live read-only checks on browser account, alimama login, and sycm login."""
    check_started_at = datetime.now(CN).isoformat()
    cfg = get_auth_config(db_path)
    mgr = managed_browser.get_manager()
    wake = mgr.ensure_ready_for_collection(db_path)
    if not wake.get("ready"):
        err_msg = str(wake.get("error") or "专用后台浏览器未就绪")
        checked_at = datetime.now(CN).isoformat(timespec="seconds")
        return {
            "checked_at": checked_at,
            "config": cfg,
            "ready": False,
            "current_account": "",
            "saved_accounts": [],
            "extension_path": str(ALIMAMA_ROOT / "extension" / "unpacked"),
            "alimama": {"ok": False, "code": 1, "summary": "专用后台浏览器未就绪", "detail": err_msg, "checked_at": checked_at},
            "sycm": {"ok": False, "code": 1, "summary": "专用后台浏览器未就绪", "detail": err_msg, "checked_at": checked_at},
        }
    env = build_tb_env(db_path)
    try:
        # 1. Account list (only meaningful in extension/auto mode)
        current_account = ""
        saved_accounts: list[dict[str, str]] = []
        acc_rc, acc_out = _run_tb("alimama", ["account", "list"], env, timeout=25)
        if acc_rc == 0:
            current_account, saved_accounts = _parse_account_list(acc_out)

        # 2. Alimama doctor
        ali_checked_at = datetime.now(CN).isoformat()
        ali_rc, ali_out = _run_tb("alimama", ["alimama", "doctor"], env, timeout=45)
        ali_ok = ali_rc == 0 and ("checkAccess 通过" in ali_out or "登录态有效" in ali_out)
        ali_summary = "万相台登录态有效" if ali_ok else "万相台未登录或取数桥未连通"

        # 3. SYCM doctor
        sycm_checked_at = datetime.now(CN).isoformat()
        sycm_rc, sycm_out = _run_tb("sycm", ["sycm", "doctor"], env, timeout=45)
        sycm_ok = sycm_rc == 0 and "probe = ok" in sycm_out
        sycm_summary = "生意参谋登录态有效" if sycm_ok else "生意参谋未登录或取数桥未连通"
    finally:
        mgr.mark_activity()

    checked_at = datetime.now(CN).isoformat(timespec="seconds")
    result = {
        "checked_at": checked_at,
        "config": cfg,
        "ready": ali_ok and sycm_ok,
        "current_account": current_account,
        "saved_accounts": saved_accounts,
        "extension_path": str(ALIMAMA_ROOT / "extension" / "unpacked"),
        "alimama": {"ok": ali_ok, "code": ali_rc, "summary": ali_summary, "detail": ali_out[-1200:], "checked_at": ali_checked_at},
        "sycm": {"ok": sycm_ok, "code": sycm_rc, "summary": sycm_summary, "detail": sycm_out[-1200:], "checked_at": sycm_checked_at},
    }

    with sqlite3.connect(db_path) as conn:
        ensure_miao_schema(conn)
        with conn:
            conn.execute(
                """
                INSERT INTO miao_settings(key, value_json, updated_at)
                SELECT 'auth_last_check', ?, ? WHERE NOT EXISTS (
                    SELECT 1 FROM miao_settings WHERE key = 'auth_config' AND updated_at > ?
                )
                ON CONFLICT(key) DO UPDATE SET value_json=excluded.value_json, updated_at=excluded.updated_at
                WHERE excluded.updated_at >= miao_settings.updated_at
                """,
                (json.dumps(result, ensure_ascii=False), check_started_at, check_started_at),
            )
    return result


def manage_account(db_path: Path, action: str, name: str = "") -> dict[str, Any]:
    if action not in ("save", "use", "check", "list"):
        raise ValueError("action 仅支持 save / use / check / list")
    if action in ("save", "use") and not name.strip():
        raise ValueError(f"执行 {action} 需要提供账号名称")
    mgr = managed_browser.get_manager()
    wake = mgr.ensure_ready_for_collection(db_path)
    if not wake.get("ready"):
        return {"ok": False, "code": 1, "output": str(wake.get("error") or "专用后台浏览器未就绪")}
    env = build_tb_env(db_path)
    argv = ["account", action] + ([name.strip()] if name.strip() else [])
    try:
        rc, out = _run_tb("alimama", argv, env, timeout=45)
    finally:
        mgr.mark_activity()
    if action == "use" and rc == 0:
        cfg = get_auth_config(db_path)
        with sqlite3.connect(db_path) as conn:
            ensure_miao_schema(conn)
            conn.execute(
                """INSERT INTO miao_settings(key, value_json, updated_at) VALUES('auth_config', ?, ?)
                   ON CONFLICT(key) DO UPDATE SET updated_at=excluded.updated_at""",
                (json.dumps(cfg, ensure_ascii=False), datetime.now(CN).isoformat()),
            )
    return {"ok": rc == 0, "code": rc, "output": out}
