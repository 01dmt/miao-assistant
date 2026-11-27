"""喵助理系统级运维能力：Windows 开机自启、A/B/C 三种防休眠保活、安全关闭全部进程。

全部基于 Python 标准库，零外部依赖，兼容 Windows 与 macOS。
"""
from __future__ import annotations

import ctypes
import json
import os
from pathlib import Path
import platform
import re
import signal
import subprocess
import sys
import threading
from typing import Any

from .config import DATA_DIR, ROOT

SETTINGS_FILENAME = "system_settings.json"
VBS_NAME = "MiaoAssistant.vbs"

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


def parse_pmset_sleep_minutes(output: str) -> int | None:
    """Parse sleep timeout minutes from macOS `pmset -g` output."""
    if not output:
        return None
    for line in output.splitlines():
        m = re.match(r"^\s*sleep\s+(\d+)\b", line)
        if m:
            return int(m.group(1))
    return None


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


def inspect_sleep_policy() -> dict[str, Any]:
    plat = _platform_name()
    standby_min: int | None = None
    hibernate_min: int | None = None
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
            standby_min = parse_pmset_sleep_minutes(out)
        except Exception as exc:
            error = f"读取 macOS 电源策略失败：{exc}"

    will_auto_sleep: bool | None = None
    if standby_min is not None or hibernate_min is not None:
        will_auto_sleep = bool((standby_min and standby_min > 0) or (hibernate_min and hibernate_min > 0))

    return {
        "platform": plat,
        "standby_ac_minutes": standby_min,
        "hibernate_ac_minutes": hibernate_min,
        "will_auto_sleep": will_auto_sleep,
        "error": error,
    }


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


def set_keep_awake_mode(mode: str, data_dir: Path = DATA_DIR) -> dict[str, Any]:
    mode = str(mode or "off").strip().lower()
    if mode not in ("off", "process", "power_plan", "both"):
        return {"ok": False, "error": f"不支持的保活方案：{mode}"}

    plat = _platform_name()
    if mode in ("power_plan", "both") and plat != "windows":
        return {"ok": False, "error": "方案 B / C 需要修改 Windows 电源计划，当前系统请选择方案 A（进程级保活）"}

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


def restore_keep_awake_on_startup(data_dir: Path = DATA_DIR) -> None:
    """Re-activate process-level keep-awake automatically when Miao server starts."""
    settings = load_system_settings(data_dir)
    if settings.get("keep_awake_mode") in ("process", "both"):
        _KEEP_AWAKE_MGR.start()


def get_system_status(
    root: Path = ROOT,
    data_dir: Path = DATA_DIR,
    startup_dir: Path | None = None,
) -> dict[str, Any]:
    settings = load_system_settings(data_dir)
    mode = settings.get("keep_awake_mode", "off")
    policy = inspect_sleep_policy()
    proc_active = _KEEP_AWAKE_MGR.active
    autostart = get_autostart_status(root=root, startup_dir=startup_dir)

    # Evaluate effective protection
    power_safe = policy["will_auto_sleep"] is False
    effective_awake = bool(proc_active or power_safe)

    if effective_awake:
        risk_level = "safe"
        if proc_active and power_safe:
            summary = "已开启双保险保活：系统插电从不休眠，且进程级保活正在运行。"
        elif proc_active:
            s_txt = f"（系统原设置为 {policy['standby_ac_minutes']} 分钟后睡眠，当前已被进程保活拦截）" if policy["standby_ac_minutes"] else ""
            summary = f"进程级保活运行中：主机不会自动休眠，显示器可正常熄屏省电{s_txt}。"
        else:
            summary = "系统电源策略已设为插电从不休眠，后台采集不会因休眠中断。"
    elif policy["will_auto_sleep"] is True:
        risk_level = "warning"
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
        "keep_awake": {
            "mode": mode,
            "process_active": proc_active,
            "process_error": _KEEP_AWAKE_MGR.last_error,
            "saved_power_plan": settings.get("saved_power_plan"),
            "standby_ac_minutes": policy["standby_ac_minutes"],
            "hibernate_ac_minutes": policy["hibernate_ac_minutes"],
            "will_auto_sleep": policy["will_auto_sleep"],
            "effective_awake": effective_awake,
            "risk_level": risk_level,
            "summary": summary,
            "modes": plat_modes,
        },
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
