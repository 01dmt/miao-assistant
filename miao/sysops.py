"""喵助理系统级运维能力：Windows 开机自启、A/B/C 三种防休眠保活、安全关闭全部进程。

全部基于 Python 标准库，零外部依赖，兼容 Windows 与 macOS。
"""
from __future__ import annotations

import copy
import ctypes
import json
import os
from pathlib import Path
import platform
import re
import shutil
import signal
import stat
import struct
import subprocess
import sys
import tempfile
import threading
import time
from typing import Any

from .config import DATA_DIR, ROOT

SETTINGS_FILENAME = "system_settings.json"
VBS_NAME = "MiaoAssistant.vbs"
SLEEP_POLICY_CACHE_TTL = 10.0

_SLEEP_POLICY_CACHE_LOCK = threading.Lock()
_SLEEP_POLICY_COND = threading.Condition(_SLEEP_POLICY_CACHE_LOCK)
_sleep_policy_cache: tuple[float, dict[str, Any]] | None = None
_SLEEP_POLICY_GEN = 0
_sleep_policy_inflight = False


def invalidate_sleep_policy_cache() -> None:
    """Clear the cached sleep policy snapshot so the next probe reads live settings."""
    global _sleep_policy_cache, _SLEEP_POLICY_GEN
    with _SLEEP_POLICY_COND:
        _SLEEP_POLICY_GEN += 1
        _sleep_policy_cache = None


# Windows SetThreadExecutionState flags
ES_CONTINUOUS = 0x80000000
ES_SYSTEM_REQUIRED = 0x00000001

KEEP_AWAKE_MODES: list[dict[str, Any]] = [
    {
        "id": "process",
        "code": "A",
        "name": "方案 A · 进程级保活（推荐）",
        "badge": "免权限 · 不改系统设置",
        "summary": "通过 Windows 内置 API（SetThreadExecutionState）在喵助理运行期间阻止主机进入休眠，允许显示器正常熄屏省电。",
        "pros": "无需管理员权限；关闭保活或退出喵助理后立即恢复原电源策略；配合开机自启重启后自动生效。",
        "warning": "笔记本合上盖子时无法阻止系统「合盖睡眠」，建议保持开盖或使用方案 B / C。",
        "windows_only": False,
    },
    {
        "id": "power_plan",
        "code": "B",
        "name": "方案 B · 修改系统电源计划（仅插电不休眠）",
        "badge": "系统级 · 插电生效",
        "summary": "调用 Windows powercfg 将「接通电源时」的自动睡眠与休眠设为从不（0 分钟），不动电池模式防止耗干电量。",
        "pros": "系统级生效，哪怕喵助理暂时未运行，插电状态下电脑也不会自动休眠；关闭保活时自动恢复原超时设置。",
        "warning": "会修改当前 Windows 电源计划的插电休眠时间；部分受企业组策略管控的电脑可能会被系统拦截。",
        "windows_only": True,
    },
    {
        "id": "both",
        "code": "C",
        "name": "方案 C · 双保险（方案 A + 方案 B）",
        "badge": "最稳妥 · 双重兜底",
        "summary": "同时启用进程级保活与系统插电不休眠，兼顾无感保活与系统级兜底，适合 24 小时挂机定时采集。",
        "pros": "双重防护避免漏采；关闭保活时会同时撤销进程保活并恢复原来的电源超时设置。",
        "warning": "会修改插电电源设置；笔记本合盖仍建议在控制面板将「接通电源时关闭盖子」设为「不采取任何操作」。",
        "windows_only": True,
    },
]

MACOS_KEEP_AWAKE_MODES: list[dict[str, Any]] = [
    {
        "id": "process",
        "code": "A",
        "name": "macOS 进程级保活（caffeinate）",
        "badge": "免权限 · 不改系统设置",
        "summary": "使用 macOS 原生 caffeinate -i 命令在喵助理运行期间阻止系统进入空闲休眠，允许屏幕正常熄屏省电。",
        "pros": "无需管理员权限，不修改系统偏好设置；关闭保活或退出喵助理后自动结束。",
        "warning": "MacBook 合上盖子时系统仍会进入休眠；如需持续定时采集，建议保持开盖并接通电源。",
        "windows_only": False,
    },
]


def _platform_name() -> str:
    sys_name = platform.system().lower()
    if sys_name == "windows":
        return "windows"
    if sys_name == "darwin":
        return "macos"
    return "linux"


def _settings_path(data_dir: Path = DATA_DIR) -> Path:
    return data_dir / SETTINGS_FILENAME


def load_system_settings(data_dir: Path = DATA_DIR) -> dict[str, Any]:
    path = _settings_path(data_dir)
    data: dict[str, Any] = {
        "keep_awake_mode": "off",
        "saved_power_plan": None,
    }
    if path.is_file():
        try:
            loaded = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                data.update(loaded)
        except Exception:
            pass
    if data.get("keep_awake_mode") not in ("off", "process", "power_plan", "both"):
        data["keep_awake_mode"] = "off"
    return data


def save_system_settings(settings: dict[str, Any], data_dir: Path = DATA_DIR) -> dict[str, Any]:
    data_dir.mkdir(parents=True, exist_ok=True)
    path = _settings_path(data_dir)
    path.write_text(json.dumps(settings, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    if os.name != "nt":
        try:
            os.chmod(path, 0o600)
        except OSError:
            pass
    return settings


# ---------------------------------------------------------------------------
# Dedicated process-level keep-awake worker (fixes Windows per-thread ES state)
# ---------------------------------------------------------------------------

class _ProcessKeepAwakeManager:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None
        self._caffeinate_proc: subprocess.Popen | None = None
        self._active = False
        self._last_error: str | None = None

    @property
    def active(self) -> bool:
        with self._lock:
            if self._caffeinate_proc is not None and self._caffeinate_proc.poll() is not None:
                self._active = False
                self._caffeinate_proc = None
            return self._active

    @property
    def last_error(self) -> str | None:
        with self._lock:
            return self._last_error

    def start(self) -> tuple[bool, str | None]:
        with self._lock:
            if self._active:
                return True, None
            self._last_error = None
            plat = _platform_name()
            if plat == "windows":
                self._stop_event.clear()

                def _win_loop() -> None:
                    try:
                        kernel32 = ctypes.windll.kernel32  # type: ignore[attr-defined]
                        kernel32.SetThreadExecutionState(ES_CONTINUOUS | ES_SYSTEM_REQUIRED)
                        while not self._stop_event.wait(30.0):
                            kernel32.SetThreadExecutionState(ES_CONTINUOUS | ES_SYSTEM_REQUIRED)
                        kernel32.SetThreadExecutionState(ES_CONTINUOUS)
                    except Exception as exc:
                        with self._lock:
                            self._last_error = str(exc)
                            self._active = False

                self._thread = threading.Thread(target=_win_loop, name="miao-keep-awake", daemon=True)
                self._thread.start()
                self._active = True
                return True, None

            if plat == "macos":
                try:
                    self._caffeinate_proc = subprocess.Popen(
                        ["caffeinate", "-i", "-w", str(os.getpid())],
                        stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL,
                    )
                    self._active = True
                    return True, None
                except Exception as exc:
                    self._last_error = str(exc)
                    return False, str(exc)

            self._last_error = "当前操作系统暂不支持进程级保活"
            return False, self._last_error

    def stop(self) -> None:
        with self._lock:
            self._active = False
            self._last_error = None
            self._stop_event.set()
            if self._caffeinate_proc is not None:
                try:
                    self._caffeinate_proc.terminate()
                    self._caffeinate_proc.wait(timeout=2)
                except Exception:
                    try:
                        self._caffeinate_proc.kill()
                    except Exception:
                        pass
                self._caffeinate_proc = None
            t = self._thread
            self._thread = None
        if t is not None and t.is_alive():
            t.join(timeout=1.5)


_KEEP_AWAKE_MGR = _ProcessKeepAwakeManager()


# ---------------------------------------------------------------------------
# Windows Startup (Autostart)
# ---------------------------------------------------------------------------

def _windows_startup_dir(override: Path | None = None) -> Path | None:
    if override is not None:
        return override
    appdata = os.environ.get("APPDATA", "").strip()
    if not appdata:
        return None
    return Path(appdata) / "Microsoft" / "Windows" / "Start Menu" / "Programs" / "Startup"


def get_autostart_status(
    root: Path = ROOT,
    startup_dir: Path | None = None,
) -> dict[str, Any]:
    plat = _platform_name()
    is_win_or_override = plat == "windows" or startup_dir is not None
    if not is_win_or_override:
        return {
            "supported": False,
            "platform": plat,
            "enabled": False,
            "path": None,
            "matches_current_dir": False,
            "note": "当前为非 Windows 系统；Mac 可使用 `./scripts/miao.sh schedule install` 配置定时采集。",
        }

    sdir = _windows_startup_dir(startup_dir)
    if sdir is None:
        return {
            "supported": False,
            "platform": "windows",
            "enabled": False,
            "path": None,
            "matches_current_dir": False,
            "note": "未找到 Windows 启动目录（APPDATA 环境变量缺失）。",
        }

    vbs = sdir / VBS_NAME
    exists = vbs.is_file()
    matches = False
    if exists:
        try:
            content = vbs.read_text(encoding="utf-8", errors="ignore")
            matches = str(root).lower() in content.lower()
        except OSError:
            matches = False

    note = (
        "已开启开机无感自启：电脑重启登录后会在后台静默启动喵助理（无黑框）。"
        if exists and matches
        else ("已检测到旧目录的开机自启脚本，建议点击「重新写入开机自启」更新到当前目录。" if exists else "尚未开启开机自启：电脑重启后需要手动双击 scripts\\miao.cmd 启动。")
    )
    return {
        "supported": True,
        "platform": "windows",
        "enabled": exists,
        "path": str(vbs),
        "matches_current_dir": matches,
        "note": note,
    }


def set_autostart(
    enabled: bool,
    root: Path = ROOT,
    port: int = 4320,
    startup_dir: Path | None = None,
) -> dict[str, Any]:
    plat = _platform_name()
    if plat != "windows" and startup_dir is None:
        return {
            "ok": False,
            "error": "一键开机自启目前面向 Windows 系统（当前系统为 " + plat + "）",
            "autostart": get_autostart_status(root, startup_dir),
        }

    sdir = _windows_startup_dir(startup_dir)
    if sdir is None:
        return {"ok": False, "error": "无法定位 Windows 启动目录（APPDATA 未设置）"}

    vbs = sdir / VBS_NAME
    try:
        if enabled:
            sdir.mkdir(parents=True, exist_ok=True)
            root_str = str(root).replace('"', '""')
            vbs_content = (
                'Set WshShell = CreateObject("WScript.Shell")\r\n'
                f'WshShell.CurrentDirectory = "{root_str}"\r\n'
                f'WshShell.Run "cmd.exe /c """"{root_str}\\scripts\\miao.cmd"" --port {int(port)}""", 0, False\r\n'
            )
            vbs.write_text(vbs_content, encoding="utf-8")
            msg = "已开启 Windows 开机自启（下次重启电脑将自动在后台静默启动喵助理）"
        else:
            if vbs.is_file():
                vbs.unlink()
            msg = "已关闭 Windows 开机自启"
    except Exception as exc:
        return {"ok": False, "error": f"操作开机自启失败：{exc}", "autostart": get_autostart_status(root, startup_dir)}

    return {"ok": True, "message": msg, "autostart": get_autostart_status(root, startup_dir)}


# ---------------------------------------------------------------------------
# System Sleep Detection (powercfg on Windows, pmset on macOS)
# ---------------------------------------------------------------------------

def parse_powercfg_ac_seconds(output: str) -> int | None:
    """Parse AC timeout seconds from `powercfg /query` output (works in CN & EN Windows)."""
    if not output:
        return None
    # Match lines like:
    #   Current AC Power Setting Index: 0x00000708
    #   当前交流电源设置索引: 0x00000708
    for line in output.splitlines():
        if ("AC" in line.upper() or "交流" in line) and "0x" in line.lower():
            m = re.search(r"0x([0-9a-fA-F]+)", line)
            if m:
                return int(m.group(1), 16)
    return None


def parse_pmset_details(output: str) -> dict[str, Any]:
    """Parse sleep, displaysleep, and active sleep blockers from macOS `pmset -g` output."""
    sleep_min: int | None = None
    display_sleep_min: int | None = None
    prevented_by: list[str] = []
    if not output:
        return {
            "sleep_minutes": None,
            "display_sleep_minutes": None,
            "sleep_prevented_by": [],
        }
    for line in output.splitlines():
        m_sleep = re.match(r"^\s*sleep\s+(\d+)\b(.*)$", line)
        if m_sleep:
            sleep_min = int(m_sleep.group(1))
            rest = m_sleep.group(2) or ""
            m_prev = re.search(r"sleep prevented by\s+([^)]+)", rest, re.IGNORECASE)
            if m_prev:
                seen: set[str] = set()
                for item in m_prev.group(1).split(","):
                    name = item.strip()
                    if name and name not in seen:
                        seen.add(name)
                        prevented_by.append(name)
            continue
        m_disp = re.match(r"^\s*displaysleep\s+(\d+)\b", line)
        if m_disp:
            display_sleep_min = int(m_disp.group(1))
    return {
        "sleep_minutes": sleep_min,
        "display_sleep_minutes": display_sleep_min,
        "sleep_prevented_by": prevented_by,
    }


def parse_pmset_sleep_minutes(output: str) -> int | None:
    """Parse sleep timeout minutes from macOS `pmset -g` output."""
    return parse_pmset_details(output)["sleep_minutes"]


def _run_cmd_text(cmd: list[str], timeout: float = 5.0) -> str:
    kwargs: dict[str, Any] = {
        "capture_output": True,
        "timeout": timeout,
    }
    if os.name == "nt":
        # Hide flash console window on Windows
        kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
    res = subprocess.run(cmd, **kwargs)
    raw = res.stdout or b""
    for enc in ("utf-8", "gbk", "mbcs", "latin-1"):
        try:
            return raw.decode(enc)
        except Exception:
            continue
    return raw.decode("utf-8", errors="ignore")


def _inspect_sleep_policy_uncached() -> dict[str, Any]:
    plat = _platform_name()
    standby_min: int | None = None
    hibernate_min: int | None = None
    display_sleep_min: int | None = None
    sleep_prevented_by: list[str] = []
    error: str | None = None

    if plat == "windows":
        try:
            out_standby = _run_cmd_text(["powercfg", "/query", "SCHEME_CURRENT", "SUB_SLEEP", "STANDBYIDLE"])
            sec = parse_powercfg_ac_seconds(out_standby)
            if sec is not None:
                standby_min = round(sec / 60) if sec > 0 else 0
            out_hib = _run_cmd_text(["powercfg", "/query", "SCHEME_CURRENT", "SUB_SLEEP", "HIBERNATEIDLE"])
            hsec = parse_powercfg_ac_seconds(out_hib)
            if hsec is not None:
                hibernate_min = round(hsec / 60) if hsec > 0 else 0
        except Exception as exc:
            error = f"读取 Windows 电源策略失败：{exc}"
    elif plat == "macos":
        try:
            out = _run_cmd_text(["pmset", "-g"])
            details = parse_pmset_details(out)
            standby_min = details["sleep_minutes"]
            display_sleep_min = details["display_sleep_minutes"]
            sleep_prevented_by = details["sleep_prevented_by"]
        except Exception as exc:
            error = f"读取 macOS 电源策略失败：{exc}"

    will_auto_sleep: bool | None = None
    if standby_min is not None or hibernate_min is not None:
        will_auto_sleep = bool((standby_min and standby_min > 0) or (hibernate_min and hibernate_min > 0))

    return {
        "platform": plat,
        "standby_ac_minutes": standby_min,
        "hibernate_ac_minutes": hibernate_min,
        "display_sleep_minutes": display_sleep_min,
        "sleep_prevented_by": sleep_prevented_by,
        "will_auto_sleep": will_auto_sleep,
        "error": error,
    }


def inspect_sleep_policy(*, max_age: float = 0.0) -> dict[str, Any]:
    """Read the host sleep policy, optionally served from a short-TTL cache.

    ``max_age=0`` (the default) always probes live so callers that need exact
    values keep the previous behavior.
    """
    global _sleep_policy_cache, _sleep_policy_inflight
    if max_age <= 0:
        return _inspect_sleep_policy_uncached()
    while True:
        with _SLEEP_POLICY_COND:
            entry = _sleep_policy_cache
            if entry is not None and (time.monotonic() - entry[0]) <= max_age:
                return copy.deepcopy(entry[1])
            if _sleep_policy_inflight:
                _SLEEP_POLICY_COND.wait()
                continue
            _sleep_policy_inflight = True
            start_gen = _SLEEP_POLICY_GEN
            break
    result: dict[str, Any] | None = None
    error: BaseException | None = None
    try:
        result = _inspect_sleep_policy_uncached()
    except BaseException as exc:  # noqa: BLE001 - re-raised below after releasing waiters
        error = exc
    with _SLEEP_POLICY_COND:
        if error is None and result is not None and _SLEEP_POLICY_GEN == start_gen:
            _sleep_policy_cache = (time.monotonic(), copy.deepcopy(result))
        _sleep_policy_inflight = False
        _SLEEP_POLICY_COND.notify_all()
    if error is not None:
        raise error
    assert result is not None
    return result


def _apply_windows_power_plan(standby_min: int, hibernate_min: int) -> tuple[bool, str | None]:
    try:
        kwargs: dict[str, Any] = {"capture_output": True, "timeout": 8.0, "check": True}
        if os.name == "nt":
            kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
        subprocess.run(["powercfg", "/change", "standby-timeout-ac", str(max(0, int(standby_min)))], **kwargs)
        subprocess.run(["powercfg", "/change", "hibernate-timeout-ac", str(max(0, int(hibernate_min)))], **kwargs)
        return True, None
    except Exception as exc:
        return False, f"修改 Windows 电源计划失败：{exc}"
    finally:
        invalidate_sleep_policy_cache()


def set_keep_awake_mode(mode: str, data_dir: Path = DATA_DIR) -> dict[str, Any]:
    mode = str(mode or "off").strip().lower()
    if mode not in ("off", "process", "power_plan", "both"):
        return {"ok": False, "error": f"不支持的保活方案：{mode}"}

    plat = _platform_name()
    if mode in ("power_plan", "both") and plat != "windows":
        return {"ok": False, "error": "方案 B / C 需要修改 Windows 电源计划，当前系统请选择方案 A（进程级保活）"}

    try:
        settings = load_system_settings(data_dir)
        prev_mode = settings.get("keep_awake_mode", "off")
        saved_plan = settings.get("saved_power_plan")
        warnings: list[str] = []

        # 1. Handle process-level keep-awake (A or C)
        if mode in ("process", "both"):
            ok, err = _KEEP_AWAKE_MGR.start()
            if not ok:
                return {"ok": False, "error": f"启动进程级保活失败：{err}"}
        else:
            _KEEP_AWAKE_MGR.stop()

        # 2. Handle Windows power-plan keep-awake (B or C)
        if mode in ("power_plan", "both"):
            if saved_plan is None:
                policy = inspect_sleep_policy()
                saved_plan = {
                    "standby_ac_minutes": policy["standby_ac_minutes"] if policy["standby_ac_minutes"] is not None else 30,
                    "hibernate_ac_minutes": policy["hibernate_ac_minutes"] if policy["hibernate_ac_minutes"] is not None else 0,
                }
            ok, err = _apply_windows_power_plan(0, 0)
            if not ok:
                if mode == "both":
                    # Keep process-level running? Better rollback to previous cleanly
                    if prev_mode not in ("process", "both"):
                        _KEEP_AWAKE_MGR.stop()
                return {"ok": False, "error": err}
        else:
            # Leaving B/C -> restore saved Windows power plan if we modified it
            if saved_plan is not None and plat == "windows":
                ok, err = _apply_windows_power_plan(
                    int(saved_plan.get("standby_ac_minutes", 30)),
                    int(saved_plan.get("hibernate_ac_minutes", 0)),
                )
                if not ok and err:
                    warnings.append(f"恢复原系统电源计划时出现提示：{err}")
                saved_plan = None

        settings["keep_awake_mode"] = mode
        settings["saved_power_plan"] = saved_plan
        save_system_settings(settings, data_dir)
        invalidate_sleep_policy_cache()

        mode_labels = {
            "off": "已关闭系统保活并恢复原设置",
            "process": "已启用【方案 A · 进程级保活】（允许熄屏省电，不改系统电源计划）",
            "power_plan": "已启用【方案 B · 插电不休眠】（已记录原电源设置，关闭时可自动恢复）",
            "both": "已启用【方案 C · 双保险保活】（进程级保活 + 插电不休眠同时生效）",
        }
        return {
            "ok": True,
            "message": mode_labels[mode],
            "warnings": warnings,
            "status": get_system_status(data_dir=data_dir),
        }
    finally:
        invalidate_sleep_policy_cache()


def restore_keep_awake_on_startup(data_dir: Path = DATA_DIR) -> None:
    """Re-activate process-level keep-awake automatically when Miao server starts."""
    settings = load_system_settings(data_dir)
    if settings.get("keep_awake_mode") in ("process", "both"):
        _KEEP_AWAKE_MGR.start()


def _inspect_sleep_policy_with_cache(max_age: float) -> dict[str, Any]:
    """Call ``inspect_sleep_policy`` with a TTL while tolerating patched signatures."""
    try:
        return inspect_sleep_policy(max_age=max_age)
    except TypeError:
        return inspect_sleep_policy()


def get_system_status(
    root: Path = ROOT,
    data_dir: Path = DATA_DIR,
    startup_dir: Path | None = None,
    *,
    use_cache: bool = False,
) -> dict[str, Any]:
    settings = load_system_settings(data_dir)
    mode = settings.get("keep_awake_mode", "off")
    policy = (
        _inspect_sleep_policy_with_cache(SLEEP_POLICY_CACHE_TTL)
        if use_cache
        else inspect_sleep_policy()
    )
    proc_active = _KEEP_AWAKE_MGR.active
    autostart = get_autostart_status(root=root, startup_dir=startup_dir)

    # Evaluate effective protection
    power_safe = policy["will_auto_sleep"] is False
    effective_awake = bool(proc_active or power_safe)

    display_min = policy.get("display_sleep_minutes")
    prevented_by = list(policy.get("sleep_prevented_by") or [])

    if effective_awake:
        risk_level = "safe"
        if proc_active and power_safe:
            summary = "已开启双保险保活：系统插电从不休眠，且进程级保活正在运行。"
        elif proc_active:
            if policy["platform"] == "macos" and display_min and policy["standby_ac_minutes"]:
                s_txt = f"（系统原设置为 {display_min} 分钟后熄屏、熄屏 {policy['standby_ac_minutes']} 分钟后睡眠，当前已被进程保活拦截）"
            elif policy["standby_ac_minutes"]:
                s_txt = f"（系统原设置为 {policy['standby_ac_minutes']} 分钟后睡眠，当前已被进程保活拦截）"
            else:
                s_txt = ""
            summary = f"进程级保活运行中：主机不会自动休眠，显示器可正常熄屏省电{s_txt}。"
        else:
            summary = "系统电源策略已设为插电从不休眠，后台采集不会因休眠中断。"
    elif policy["will_auto_sleep"] is True:
        risk_level = "warning"
        if policy["platform"] == "macos":
            sleep_m = policy["standby_ac_minutes"]
            if display_min and display_min > 0 and sleep_m:
                base = f"系统设为 {display_min} 分钟后熄屏，熄屏 {sleep_m} 分钟后自动睡眠（合计约 {display_min + sleep_m} 分钟）"
            elif display_min == 0 and sleep_m:
                base = f"系统显示器设为从不熄屏，系统睡眠阈值为 {sleep_m} 分钟"
            else:
                base = f"当前系统空闲 {sleep_m} 分钟后自动睡眠"
            ext_hint = f"；当前有其他进程临时阻止睡眠（{', '.join(prevented_by[:4])}），退出后仍可能休眠" if prevented_by else ""
            summary = f"存在断采风险：{base}{ext_hint}，如需持续定时采集建议启用下方保活方案。"
        else:
            parts = []
            if policy["standby_ac_minutes"]:
                parts.append(f"接通电源 {policy['standby_ac_minutes']} 分钟后自动睡眠")
            if policy["hibernate_ac_minutes"]:
                parts.append(f"{policy['hibernate_ac_minutes']} 分钟后自动休眠")
            summary = f"存在断采风险：当前系统{'、'.join(parts)}，建议启用下方保活方案。"
    else:
        risk_level = "unknown"
        summary = policy["error"] or "未能读取系统电源超时设置，建议直接开启【方案 A · 进程级保活】。"

    plat_modes = KEEP_AWAKE_MODES if policy["platform"] == "windows" else (MACOS_KEEP_AWAKE_MODES if policy["platform"] == "macos" else [])

    return {
        "platform": policy["platform"],
        "pid": os.getpid(),
        "root": str(root),
        "autostart": autostart,
        "desktop_shortcut": get_desktop_shortcut_status(root=root),
        "keep_awake": {
            "mode": mode,
            "process_active": proc_active,
            "process_error": _KEEP_AWAKE_MGR.last_error,
            "saved_power_plan": settings.get("saved_power_plan"),
            "standby_ac_minutes": policy["standby_ac_minutes"],
            "hibernate_ac_minutes": policy["hibernate_ac_minutes"],
            "display_sleep_minutes": display_min,
            "sleep_prevented_by": prevented_by,
            "will_auto_sleep": policy["will_auto_sleep"],
            "effective_awake": effective_awake,
            "risk_level": risk_level,
            "summary": summary,
            "modes": plat_modes,
        },
    }


# ---------------------------------------------------------------------------
# Desktop Shortcut (Windows .lnk with .ico, macOS .app with .icns)
# ---------------------------------------------------------------------------

def png_to_ico_bytes(png_bytes: bytes) -> bytes:
    """Wrap raw PNG bytes into a valid Windows ICO container (Vista+ supports PNG-in-ICO)."""
    if len(png_bytes) < 24 or png_bytes[:8] != b"\x89PNG\r\n\x1a\n":
        raise ValueError("图标文件不是有效的 PNG 格式")
    w, h = struct.unpack(">II", png_bytes[16:24])
    bw = 0 if w >= 256 else w
    bh = 0 if h >= 256 else h
    header = struct.pack("<HHH", 0, 1, 1)  # reserved=0, type=1(ICO), count=1
    entry = struct.pack("<BBBBHHII", bw, bh, 0, 0, 1, 32, len(png_bytes), 6 + 16)
    return header + entry + png_bytes


def _default_desktop_dir(override: Path | None = None) -> Path | None:
    if override is not None:
        return override
    if _platform_name() == "windows":
        try:
            out = _run_cmd_text(
                ["powershell", "-NoProfile", "-Command", "[Environment]::GetFolderPath('Desktop')"],
                timeout=4.0,
            ).strip()
            if out:
                return Path(out)
        except Exception:
            pass
    cand = Path.home() / "Desktop"
    return cand if cand.exists() else Path.home() / "Desktop"


def get_desktop_shortcut_status(
    root: Path = ROOT,
    desktop_dir: Path | None = None,
) -> dict[str, Any]:
    plat = _platform_name()
    ddir = _default_desktop_dir(desktop_dir)
    if ddir is None:
        return {"supported": False, "platform": plat, "exists": False, "path": None, "note": "无法定位桌面目录"}

    if plat == "windows":
        target = ddir / "喵助理.lnk"
        exists = target.is_file()
        return {
            "supported": True,
            "platform": plat,
            "exists": exists,
            "path": str(target),
            "note": "已在桌面生成「喵助理」快捷方式：双击无黑框启动并自动打开网页；若已在后台运行则直接打开网页。" if exists else "尚未在桌面生成快捷图标。",
        }
    if plat == "macos":
        target = ddir / "喵助理.app"
        exists = target.is_dir()
        return {
            "supported": True,
            "platform": plat,
            "exists": exists,
            "path": str(target),
            "note": "已在桌面生成「喵助理.app」应用图标：双击自动拉起服务并打开网页；若已在运行则直接打开网页。" if exists else "尚未在桌面生成快捷图标。",
        }
    return {"supported": False, "platform": plat, "exists": False, "path": None, "note": "当前操作系统暂不支持自动生成桌面图标"}


def _build_macos_icns(png_path: Path, icns_dest: Path) -> bool:
    """Convert PNG to macOS .icns using built-in sips + iconutil."""
    if not png_path.is_file():
        return False
    try:
        with tempfile.TemporaryDirectory(prefix="miao-icon-") as tmp:
            iconset = Path(tmp) / "AppIcon.iconset"
            iconset.mkdir()
            for sz in (16, 32, 64, 128, 256, 512):
                subprocess.run(
                    ["sips", "-z", str(sz), str(sz), str(png_path), "--out", str(iconset / f"icon_{sz}x{sz}.png")],
                    capture_output=True,
                    check=True,
                    timeout=5.0,
                )
                sz2 = sz * 2
                subprocess.run(
                    ["sips", "-z", str(sz2), str(sz2), str(png_path), "--out", str(iconset / f"icon_{sz}x{sz}@2x.png")],
                    capture_output=True,
                    check=True,
                    timeout=5.0,
                )
            subprocess.run(
                ["iconutil", "-c", "icns", str(iconset), "-o", str(icns_dest)],
                capture_output=True,
                check=True,
                timeout=5.0,
            )
            return icns_dest.is_file()
    except Exception:
        return False


def set_desktop_shortcut(
    enabled: bool,
    root: Path = ROOT,
    data_dir: Path = DATA_DIR,
    port: int = 4320,
    desktop_dir: Path | None = None,
) -> dict[str, Any]:
    plat = _platform_name()
    ddir = _default_desktop_dir(desktop_dir)
    if ddir is None or plat not in ("windows", "macos"):
        return {
            "ok": False,
            "error": "当前操作系统暂不支持自动生成桌面图标",
            "desktop_shortcut": get_desktop_shortcut_status(root, desktop_dir),
        }

    icon_png = root / "web" / "icon.png"
    try:
        if plat == "windows":
            lnk_path = ddir / "喵助理.lnk"
            if not enabled:
                if lnk_path.is_file():
                    lnk_path.unlink()
                return {
                    "ok": True,
                    "message": "已移除桌面「喵助理」快捷图标",
                    "desktop_shortcut": get_desktop_shortcut_status(root, desktop_dir),
                }

            ddir.mkdir(parents=True, exist_ok=True)
            data_dir.mkdir(parents=True, exist_ok=True)

            # 1. Generate Windows .ico from web/icon.png
            ico_path = data_dir / "miao.ico"
            if icon_png.is_file():
                ico_path.write_bytes(png_to_ico_bytes(icon_png.read_bytes()))

            # 2. Create silent VBS launcher that runs `scripts\miao.cmd --port <port> --open`
            vbs_path = data_dir / "launch_miao.vbs"
            root_str = str(root).replace('"', '""')
            vbs_path.write_text(
                'Set WshShell = CreateObject("WScript.Shell")\r\n'
                f'WshShell.CurrentDirectory = "{root_str}"\r\n'
                f'WshShell.Run "cmd.exe /c """"{root_str}\\scripts\\miao.cmd"" --port {int(port)} --open""", 0, False\r\n',
                encoding="utf-8",
            )

            # 3. Create Desktop .lnk via PowerShell WScript.Shell
            ps_cmd = (
                "$ws = New-Object -ComObject WScript.Shell; "
                f"$sc = $ws.CreateShortcut('{str(lnk_path).replace(chr(39), chr(39)*2)}'); "
                "$sc.TargetPath = 'wscript.exe'; "
                f"$sc.Arguments = '//B \"{str(vbs_path)}\"'; "
                f"$sc.WorkingDirectory = '{str(root).replace(chr(39), chr(39)*2)}'; "
                "$sc.Description = '喵助理 · 店铺实时经营看板'; "
                + (f"$sc.IconLocation = '{str(ico_path).replace(chr(39), chr(39)*2)},0'; " if ico_path.is_file() else "")
                + "$sc.Save()"
            )
            kwargs: dict[str, Any] = {"capture_output": True, "timeout": 10.0, "check": True}
            if os.name == "nt":
                kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
            subprocess.run(["powershell", "-NoProfile", "-Command", ps_cmd], **kwargs)
            return {
                "ok": True,
                "message": "已在桌面生成「喵助理」快捷图标（双击自动启动并打开网页，已启动则直接打开网页）",
                "desktop_shortcut": get_desktop_shortcut_status(root, desktop_dir),
            }

        # macOS: generate Desktop/喵助理.app bundle
        app_path = ddir / "喵助理.app"
        if not enabled:
            if app_path.exists():
                shutil.rmtree(app_path)
            return {
                "ok": True,
                "message": "已移除桌面「喵助理.app」图标",
                "desktop_shortcut": get_desktop_shortcut_status(root, desktop_dir),
            }

        ddir.mkdir(parents=True, exist_ok=True)
        if app_path.exists():
            shutil.rmtree(app_path)
        macos_dir = app_path / "Contents" / "MacOS"
        res_dir = app_path / "Contents" / "Resources"
        macos_dir.mkdir(parents=True)
        res_dir.mkdir(parents=True)

        has_icns = _build_macos_icns(icon_png, res_dir / "AppIcon.icns")
        icon_xml = "  <key>CFBundleIconFile</key>\n  <string>AppIcon</string>\n" if has_icns else ""
        (app_path / "Contents" / "Info.plist").write_text(
            '<?xml version="1.0" encoding="UTF-8"?>\n'
            '<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">\n'
            '<plist version="1.0">\n<dict>\n'
            "  <key>CFBundleName</key>\n  <string>喵助理</string>\n"
            "  <key>CFBundleDisplayName</key>\n  <string>喵助理</string>\n"
            "  <key>CFBundleIdentifier</key>\n  <string>com.miao.assistant.launcher</string>\n"
            "  <key>CFBundleExecutable</key>\n  <string>launch</string>\n"
            "  <key>CFBundlePackageType</key>\n  <string>APPL</string>\n"
            "  <key>LSUIElement</key>\n  <true/>\n"
            f"{icon_xml}"
            "</dict>\n</plist>\n",
            encoding="utf-8",
        )

        root_quoted = str(root).replace("'", "'\\''")
        launch_script = macos_dir / "launch"
        launch_script.write_text(
            "#!/usr/bin/env bash\n"
            f'URL="http://127.0.0.1:{int(port)}/"\n'
            f'if curl -fsS --max-time 1 "http://127.0.0.1:{int(port)}/api/update/status" >/dev/null 2>&1; then\n'
            '  open "$URL"\n'
            "  exit 0\n"
            "fi\n"
            f"cd '{root_quoted}' || exit 1\n"
            f"nohup /usr/bin/python3 -m miao.server --port {int(port)} >/tmp/miao-server.log 2>&1 </dev/null &\n"
            "for i in 1 2 3 4 5 6 7 8 9 10 11 12; do\n"
            f'  if curl -fsS --max-time 1 "http://127.0.0.1:{int(port)}/api/update/status" >/dev/null 2>&1; then\n'
            "    break\n"
            "  fi\n"
            "  sleep 0.25\n"
            "done\n"
            'open "$URL"\n',
            encoding="utf-8",
        )
        launch_script.chmod(launch_script.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)

        return {
            "ok": True,
            "message": "已在桌面生成「喵助理.app」图标（双击自动启动并打开网页，已启动则直接打开网页）",
            "desktop_shortcut": get_desktop_shortcut_status(root, desktop_dir),
        }
    except Exception as exc:
        return {
            "ok": False,
            "error": f"操作桌面图标失败：{exc}",
            "desktop_shortcut": get_desktop_shortcut_status(root, desktop_dir),
        }


# ---------------------------------------------------------------------------
# Shutdown all Miao processes cleanly
# ---------------------------------------------------------------------------

def cleanup_other_miao_processes() -> int:
    """Stop process keep-awake and terminate any other Miao Assistant processes (excluding self)."""
    _KEEP_AWAKE_MGR.stop()
    my_pid = os.getpid()
    killed = 0
    plat = _platform_name()

    if plat == "windows":
        try:
            ps_script = (
                f"$me = {my_pid}; "
                "$procs = Get-CimInstance Win32_Process | Where-Object { "
                "$_.ProcessId -ne $me -and $_.CommandLine -and ("
                "$_.CommandLine -like '*miao.server*' -or "
                "$_.CommandLine -like '*miao.collector*' -or "
                "$_.CommandLine -like '*miao.mcp_server*'"
                ") }; "
                "$c = 0; "
                "foreach ($p in $procs) { "
                "  try { Stop-Process -Id $p.ProcessId -Force -ErrorAction Stop; $c++ } catch {} "
                "}; "
                "Write-Output $c"
            )
            out = _run_cmd_text(["powershell", "-NoProfile", "-Command", ps_script], timeout=6.0).strip()
            if out.isdigit():
                killed = int(out)
        except Exception:
            pass
    else:
        try:
            out = _run_cmd_text(["ps", "-eo", "pid=,command="], timeout=4.0)
            for line in out.splitlines():
                line = line.strip()
                if not line:
                    continue
                parts = line.split(None, 1)
                if len(parts) < 2 or not parts[0].isdigit():
                    continue
                pid = int(parts[0])
                cmd = parts[1]
                if pid == my_pid:
                    continue
                if any(tok in cmd for tok in ("miao.server", "miao.collector", "miao.mcp_server")):
                    try:
                        os.kill(pid, signal.SIGTERM)
                        killed += 1
                    except OSError:
                        pass
        except Exception:
            pass

    return killed
