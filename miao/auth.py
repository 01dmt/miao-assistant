"""喵助理账号与 Cookies / 取数桥连接检测与快捷配置（不存储、不回显任何 Cookie/Token 原文）。"""
from __future__ import annotations

from datetime import datetime
import json
import os
from pathlib import Path
import re
import sqlite3
import subprocess
from typing import Any

from .config import ALIMAMA_ROOT, CN, DEFAULT_DB, DEFAULT_EXTENSION_ID, SYCM_ROOT
from .schema import ensure_miao_schema

DEFAULT_AUTH_CONFIG: dict[str, str] = {
    "mode": "extension",          # extension | cookies | auto
    "extension_id": DEFAULT_EXTENSION_ID,
    "account": "",
    "shop": "",
    "browser_url": "",            # NAS/Docker 内置浏览器地址（留空则 Docker 下自动用 https://<当前主机>:4321/）
}

_SENSITIVE_RE = re.compile(r"(cookie|token|csrf|_tb_token_)\s*[:=]\s*[^\s,;\"']{6,}", re.I)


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
    now = datetime.now(CN).isoformat(timespec="seconds")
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
    return env


def _run_tb(platform: str, args: list[str], env: dict[str, str], timeout: int = 45) -> tuple[int, str]:
    launcher = _tb_launcher(platform)
    if not launcher.is_file():
        return 127, f"未找到命令行入口：{launcher}"
    base = SYCM_ROOT if platform == "sycm" else ALIMAMA_ROOT
    try:
        proc = subprocess.run(
            [str(launcher), *args],
            cwd=str(base),
            env=env,
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
        out = _sanitize((proc.stdout or "") + ("\n" + proc.stderr if proc.stderr else "")).strip()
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
    cfg = get_auth_config(db_path)
    env = build_tb_env(db_path)

    # 1. Account list (only meaningful in extension/auto mode)
    current_account = ""
    saved_accounts: list[dict[str, str]] = []
    acc_rc, acc_out = _run_tb("alimama", ["account", "list"], env, timeout=25)
    if acc_rc == 0:
        current_account, saved_accounts = _parse_account_list(acc_out)

    # 2. Alimama doctor
    ali_rc, ali_out = _run_tb("alimama", ["alimama", "doctor"], env, timeout=45)
    ali_ok = ali_rc == 0 and ("checkAccess 通过" in ali_out or "登录态有效" in ali_out)
    ali_summary = "万相台登录态有效" if ali_ok else "万相台未登录或取数桥未连通"

    # 3. SYCM doctor
    sycm_rc, sycm_out = _run_tb("sycm", ["sycm", "doctor"], env, timeout=45)
    sycm_ok = sycm_rc == 0 and ("probe = ok" in sycm_out or "_tb_token_" in sycm_out)
    sycm_summary = "生意参谋登录态有效" if sycm_ok else "生意参谋未登录或取数桥未连通"

    checked_at = datetime.now(CN).isoformat(timespec="seconds")
    result = {
        "checked_at": checked_at,
        "config": cfg,
        "ready": ali_ok and sycm_ok,
        "current_account": current_account,
        "saved_accounts": saved_accounts,
        "extension_path": str(ALIMAMA_ROOT / "extension" / "unpacked"),
        "alimama": {"ok": ali_ok, "code": ali_rc, "summary": ali_summary, "detail": ali_out[-1200:]},
        "sycm": {"ok": sycm_ok, "code": sycm_rc, "summary": sycm_summary, "detail": sycm_out[-1200:]},
    }

    with sqlite3.connect(db_path) as conn:
        ensure_miao_schema(conn)
        with conn:
            conn.execute(
                """
                INSERT INTO miao_settings(key, value_json, updated_at) VALUES('auth_last_check', ?, ?)
                ON CONFLICT(key) DO UPDATE SET value_json=excluded.value_json, updated_at=excluded.updated_at
                """,
                (json.dumps(result, ensure_ascii=False), checked_at),
            )
    return result


def manage_account(db_path: Path, action: str, name: str = "") -> dict[str, Any]:
    if action not in ("save", "use", "check", "list"):
        raise ValueError("action 仅支持 save / use / check / list")
    if action in ("save", "use") and not name.strip():
        raise ValueError(f"执行 {action} 需要提供账号名称")
    env = build_tb_env(db_path)
    argv = ["account", action] + ([name.strip()] if name.strip() else [])
    rc, out = _run_tb("alimama", argv, env, timeout=45)
    return {"ok": rc == 0, "code": rc, "output": out}
