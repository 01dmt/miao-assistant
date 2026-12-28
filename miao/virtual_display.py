"""On-demand lightweight virtual display (Xvfb + x11vnc + noVNC) for headless Linux / Docker.

Starts only when a user clicks "Open login window" on a headless Linux host without
DISPLAY/WAYLAND_DISPLAY, and shuts down completely to 0 processes once the login
window is hidden or closed.
"""
from __future__ import annotations

import logging
import os
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import threading
import time
from typing import Any

_LOGGER = logging.getLogger(__name__)
_LOCK = threading.RLock()
_PROCS: list[subprocess.Popen] = []
_RUNNING_CACHE = False
_DISPLAY = ":99"
_VNC_PORT = 5999
_WEB_PORT = 3000
_NOVNC_WEB_DIRS = (
    Path("/usr/share/novnc"),
    Path("/usr/share/noVNC"),
)


def _novnc_web_dir() -> Path | None:
    for d in _NOVNC_WEB_DIRS:
        if d.is_dir():
            return d
    return None


def is_available() -> bool:
    """Return True on Linux when Xvnc (or Xvfb+x11vnc), websockify, and noVNC web assets exist."""
    if not sys.platform.startswith("linux"):
        return False
    has_vnc_server = bool(shutil.which("Xvnc") or (shutil.which("Xvfb") and shutil.which("x11vnc")))
    return bool(has_vnc_server and shutil.which("websockify") and _novnc_web_dir() is not None)


def public_web_port() -> int:
    raw = str(os.environ.get("MIAO_NOVNC_PUBLIC_PORT", "4322")).strip()
    try:
        port = int(raw)
        if 1 <= port <= 65535:
            return port
    except ValueError:
        pass
    return 4322


def _port_open(host: str, port: int, timeout: float = 0.25) -> bool:
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def _probe_running_locked() -> bool:
    """Refresh and return the running state; caller must hold ``_LOCK``."""
    global _RUNNING_CACHE
    alive = [p for p in _PROCS if p.poll() is None]
    running = len(alive) >= 2 and _port_open("127.0.0.1", _WEB_PORT)
    _RUNNING_CACHE = running
    return running


def is_running(*, nonblocking: bool = False) -> bool:
    """Whether the on-demand virtual display is running.

    With ``nonblocking=True`` a concurrent ``ensure_started``/``stop`` call
    returns the last cached boolean instead of waiting for ``_LOCK``.
    """
    if nonblocking:
        if not _LOCK.acquire(blocking=False):
            return bool(_RUNNING_CACHE)
        try:
            return _probe_running_locked()
        finally:
            _LOCK.release()
    with _LOCK:
        return _probe_running_locked()


def ensure_started(
    *,
    display: str = _DISPLAY,
    width: int = 1600,
    height: int = 960,
    vnc_port: int = _VNC_PORT,
    web_port: int = _WEB_PORT,
) -> dict[str, Any]:
    """Ensure the on-demand virtual X11 display + noVNC server is running."""
    global _RUNNING_CACHE
    with _LOCK:
        if not is_available():
            return {"ok": False, "error": "当前 Linux 环境未安装 Xvfb/x11vnc/noVNC 组件"}
        if is_running():
            return {
                "ok": True,
                "display": display,
                "web_port": web_port,
                "public_port": public_web_port(),
                "path": "/vnc.html?autoconnect=true&resize=remote",
            }
        stop()
        # Clean up stale Xvfb lock file if any
        disp_num = display.lstrip(":")
        lock_file = Path(f"/tmp/.X{disp_num}-lock")
        if lock_file.exists():
            try:
                lock_file.unlink()
            except OSError:
                pass
        web_dir = _novnc_web_dir()
        env = dict(os.environ)
        env["DISPLAY"] = display
        started: list[subprocess.Popen] = []
        try:
            if shutil.which("Xvnc"):
                # TigerVNC Xvnc 原生支持 ExtendedClipboard (UTF-8 中文剪贴板)、动态分辨率 (resize=remote) 与 DRI3 硬件渲染
                xvnc_cmd = [
                    "Xvnc", display,
                    "-rfbport", str(vnc_port),
                    "-localhost", "yes",
                    "-SecurityTypes", "None",
                    "-geometry", f"{width}x{height}",
                    "-depth", "24",
                    "-AlwaysShared",
                    "-AcceptSetDesktopSize", "1",
                    "-FrameRate", "60",
                ]
                dri_dir = Path("/dev/dri")
                if dri_dir.is_dir():
                    render_nodes = sorted(dri_dir.glob("renderD*"))
                    if render_nodes:
                        xvnc_cmd.extend(["-rendernode", str(render_nodes[0])])
                xvnc = subprocess.Popen(
                    xvnc_cmd,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                )
                started.append(xvnc)
                time.sleep(0.5)
                if xvnc.poll() is not None:
                    raise RuntimeError("Xvnc 启动失败")
                if shutil.which("openbox"):
                    wm = subprocess.Popen(
                        ["openbox"],
                        env=env,
                        stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL,
                    )
                    started.append(wm)
                    time.sleep(0.2)
                vnc_proc = xvnc
            else:
                xvfb = subprocess.Popen(
                    ["Xvfb", display, "-screen", "0", f"{width}x{height}x24", "+extension", "RANDR", "-nolisten", "tcp", "-ac"],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                )
                started.append(xvfb)
                time.sleep(0.5)
                if xvfb.poll() is not None:
                    raise RuntimeError("Xvfb 启动失败")

                if shutil.which("openbox"):
                    wm = subprocess.Popen(
                        ["openbox"],
                        env=env,
                        stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL,
                    )
                    started.append(wm)
                    time.sleep(0.2)

                vnc_proc = subprocess.Popen(
                    [
                        "x11vnc", "-display", display, "-rfbport", str(vnc_port),
                        "-localhost", "-nopw", "-forever", "-shared", "-quiet",
                        "-xkb", "-ncache", "0", "-repeat",
                    ],
                    env=env,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                )
                started.append(vnc_proc)

            ws = subprocess.Popen(
                [
                    "websockify", "--web", str(web_dir),
                    f"0.0.0.0:{web_port}", f"127.0.0.1:{vnc_port}",
                ],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            started.append(ws)

            deadline = time.monotonic() + 5.0
            while time.monotonic() < deadline:
                if _port_open("127.0.0.1", web_port):
                    break
                if ws.poll() is not None or vnc_proc.poll() is not None:
                    raise RuntimeError("noVNC/VNC 服务启动失败")
                time.sleep(0.2)
            if not _port_open("127.0.0.1", web_port):
                raise RuntimeError("noVNC 端口未就绪")

            _PROCS.extend(started)
            _RUNNING_CACHE = True
            return {
                "ok": True,
                "display": display,
                "web_port": web_port,
                "public_port": public_web_port(),
                "path": "/vnc.html?autoconnect=true&resize=remote",
            }
        except Exception as exc:
            _RUNNING_CACHE = False
            _LOGGER.warning("按需虚拟桌面启动失败：%s", exc)
            for p in reversed(started):
                try:
                    p.terminate()
                    p.wait(timeout=2)
                except Exception:
                    try:
                        p.kill()
                    except Exception:
                        pass
            return {"ok": False, "error": f"按需虚拟桌面启动失败：{exc}"}


def stop() -> None:
    """Stop all on-demand virtual display processes so idle footprint returns to 0."""
    global _RUNNING_CACHE
    with _LOCK:
        procs = list(_PROCS)
        _PROCS.clear()
        _RUNNING_CACHE = False
        for p in reversed(procs):
            try:
                if p.poll() is None:
                    p.terminate()
            except Exception:
                pass
        deadline = time.monotonic() + 2.0
        for p in reversed(procs):
            try:
                rem = max(0.05, deadline - time.monotonic())
                if p.poll() is None:
                    p.wait(timeout=rem)
            except Exception:
                try:
                    p.kill()
                except Exception:
                    pass
