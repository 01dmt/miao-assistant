"""Windows 右下角系统托盘图标（纯标准库 ctypes Win32 API，零第三方依赖）。

功能：
- 使用 web/icon.png 生成的猫猫 .ico 显示在 Windows 右下角任务栏托盘，一眼可见喵助理正在运行。
- 左键单击 / 双击图标：直接打开喵助理看板网页。
- 右键菜单：打开看板、弹出/隐藏专用后台浏览器、打开运行日志、退出喵助理（优雅关闭专用浏览器并退出服务）。
- 自动监听 TaskbarCreated（explorer.exe 重启后自动恢复托盘图标），退出或热更新重启时干净移除图标不留残影。
"""
from __future__ import annotations

import ctypes
from ctypes import wintypes
import os
from pathlib import Path
import threading
import webbrowser
from typing import Any, Callable

from .config import DATA_DIR, ROOT
from . import sysops

# Win32 constants
WM_NULL = 0x0000
WM_DESTROY = 0x0002
WM_CLOSE = 0x0010
WM_COMMAND = 0x0111
WM_LBUTTONUP = 0x0202
WM_LBUTTONDBLCLK = 0x0203
WM_RBUTTONUP = 0x0205
WM_USER = 0x0400
WM_TRAYICON = WM_USER + 20

NIM_ADD = 0x00000000
NIM_MODIFY = 0x00000001
NIM_DELETE = 0x00000002

NIF_MESSAGE = 0x00000001
NIF_ICON = 0x00000002
NIF_TIP = 0x00000004

IMAGE_ICON = 1
LR_LOADFROMFILE = 0x00000010
LR_DEFAULTSIZE = 0x00000040
IDI_APPLICATION = 32512

MF_STRING = 0x00000000
MF_SEPARATOR = 0x00000800
TPM_LEFTALIGN = 0x0000
TPM_BOTTOMALIGN = 0x0020
TPM_RIGHTBUTTON = 0x0002

SW_HIDE = 0

# Menu command IDs
CMD_OPEN_WEB = 1001
CMD_BROWSER_SHOW = 1002
CMD_BROWSER_HIDE = 1003
CMD_OPEN_LOG = 1004
CMD_QUIT = 1099

LRESULT = ctypes.c_ssize_t


class GUID(ctypes.Structure):
    _fields_ = [
        ("Data1", wintypes.DWORD),
        ("Data2", wintypes.WORD),
        ("Data3", wintypes.WORD),
        ("Data4", wintypes.BYTE * 8),
    ]


class NOTIFYICONDATAW(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.DWORD),
        ("hWnd", wintypes.HWND),
        ("uID", wintypes.UINT),
        ("uFlags", wintypes.UINT),
        ("uCallbackMessage", wintypes.UINT),
        ("hIcon", wintypes.HICON),
        ("szTip", wintypes.WCHAR * 128),
        ("dwState", wintypes.DWORD),
        ("dwStateMask", wintypes.DWORD),
        ("szInfo", wintypes.WCHAR * 256),
        ("uTimeoutOrVersion", wintypes.UINT),
        ("szInfoTitle", wintypes.WCHAR * 64),
        ("dwInfoFlags", wintypes.DWORD),
        ("guidItem", GUID),
        ("hBalloonIcon", wintypes.HICON),
    ]


class WNDCLASSEXW(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.UINT),
        ("style", wintypes.UINT),
        ("lpfnWndProc", ctypes.c_void_p),
        ("cbClsExtra", ctypes.c_int),
        ("cbWndExtra", ctypes.c_int),
        ("hInstance", wintypes.HINSTANCE),
        ("hIcon", wintypes.HICON),
        ("hCursor", wintypes.HANDLE),
        ("hbrBackground", wintypes.HBRUSH),
        ("lpszMenuName", wintypes.LPCWSTR),
        ("lpszClassName", wintypes.LPCWSTR),
        ("hIconSm", wintypes.HICON),
    ]


def ensure_tray_icon_file(root: Path = ROOT, data_dir: Path = DATA_DIR) -> Path | None:
    """Ensure data/miao.ico exists (generated from web/icon.png if needed)."""
    ico_path = data_dir / "miao.ico"
    png_path = root / "web" / "icon.png"
    try:
        if ico_path.is_file() and ico_path.stat().st_size > 64:
            if not png_path.is_file() or ico_path.stat().st_mtime >= png_path.stat().st_mtime:
                return ico_path
        if png_path.is_file():
            data_dir.mkdir(parents=True, exist_ok=True)
            ico_path.write_bytes(sysops.png_to_ico_bytes(png_path.read_bytes()))
            return ico_path
    except Exception:
        pass
    return ico_path if ico_path.is_file() else None


def hide_own_console_window() -> bool:
    """Hide the Windows console window ONLY if this Python process is the sole owner of that console.

    Never hides an interactive terminal (CMD/PowerShell) where a parent shell is sharing the console.
    """
    if os.name != "nt":
        return False
    try:
        kernel32 = ctypes.windll.kernel32
        user32 = ctypes.windll.user32
        kernel32.GetConsoleWindow.restype = wintypes.HWND
        kernel32.GetConsoleProcessList.argtypes = [ctypes.POINTER(wintypes.DWORD), wintypes.DWORD]
        kernel32.GetConsoleProcessList.restype = wintypes.DWORD
        user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
        user32.ShowWindow.restype = wintypes.BOOL

        hwnd = kernel32.GetConsoleWindow()
        if not hwnd:
            return False
        pids = (wintypes.DWORD * 4)()
        count = kernel32.GetConsoleProcessList(pids, 4)
        if count == 1:
            user32.ShowWindow(hwnd, SW_HIDE)
            return True
    except Exception:
        pass
    return False


def build_tray_menu_items(
    *,
    browser_running: bool = False,
    browser_visible: bool = False,
    browser_enabled: bool = False,
    has_log_file: bool = False,
) -> list[tuple[int, str] | None]:
    """Return ordered menu entries: (cmd_id, label) or None for separator."""
    items: list[tuple[int, str] | None] = [
        (CMD_OPEN_WEB, "打开喵助理看板"),
        None,
    ]
    if browser_running and browser_visible:
        items.append((CMD_BROWSER_HIDE, "隐藏专用浏览器到后台"))
    else:
        label = "弹出专用登录窗口" if (browser_running or browser_enabled) else "配置 / 打开专用后台浏览器"
        items.append((CMD_BROWSER_SHOW, label))
    if has_log_file:
        items.append(None)
        items.append((CMD_OPEN_LOG, "查看运行日志"))
    items.extend([None, (CMD_QUIT, "退出喵助理")])
    return items


class WindowsTrayIcon:
    """Native Windows notification-area (system tray) icon running on its own daemon Win32 message loop."""

    def __init__(
        self,
        *,
        url: str,
        tooltip: str = "喵助理运行中",
        root: Path = ROOT,
        data_dir: Path = DATA_DIR,
        log_file: Path | None = None,
        on_open_web: Callable[[], None] | None = None,
        on_show_browser: Callable[[], None] | None = None,
        on_hide_browser: Callable[[], None] | None = None,
        get_browser_state: Callable[[], dict[str, Any]] | None = None,
        on_quit: Callable[[], None] | None = None,
    ) -> None:
        self.url = url
        self.tooltip = tooltip[:127]
        self.root = root
        self.data_dir = data_dir
        self.log_file = log_file
        self._on_open_web = on_open_web or (lambda: webbrowser.open(self.url))
        self._on_show_browser = on_show_browser
        self._on_hide_browser = on_hide_browser
        self._get_browser_state = get_browser_state
        self._on_quit = on_quit

        self._lock = threading.Lock()
        self._thread: threading.Thread | None = None
        self._ready = threading.Event()
        self._hwnd: int = 0
        self._hicon: int = 0
        self._nid: NOTIFYICONDATAW | None = None
        self._wndproc_ref: Any = None
        self._taskbar_created_msg: int = 0
        self._started: bool = False
        self._stopped: bool = False

    def start(self) -> bool:
        if os.name != "nt":
            return False
        with self._lock:
            if self._started and not self._stopped:
                return True
            self._stopped = False
            self._ready.clear()
            self._thread = threading.Thread(target=self._run_loop, name="miao-win-tray", daemon=True)
            self._thread.start()
        self._ready.wait(timeout=3.0)
        return bool(self._hwnd)

    def stop(self) -> None:
        if os.name != "nt":
            return
        with self._lock:
            self._stopped = True
            hwnd = self._hwnd
            thread = self._thread
        if hwnd:
            try:
                user32 = ctypes.windll.user32
                user32.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
                user32.PostMessageW.restype = wintypes.BOOL
                user32.PostMessageW(hwnd, WM_CLOSE, 0, 0)
            except Exception:
                pass
        if thread is not None and thread.is_alive() and thread is not threading.current_thread():
            thread.join(timeout=2.5)

    def _run_action_async(self, fn: Callable[[], None] | None) -> None:
        if fn is None:
            return
        threading.Thread(target=self._safe_call, args=(fn,), daemon=True).start()

    @staticmethod
    def _safe_call(fn: Callable[[], None]) -> None:
        try:
            fn()
        except Exception:
            pass

    def _open_log_file(self) -> None:
        if self.log_file and self.log_file.is_file():
            try:
                os.startfile(str(self.log_file))  # type: ignore[attr-defined]
            except Exception:
                pass

    def _run_loop(self) -> None:
        try:
            user32 = ctypes.windll.user32
            kernel32 = ctypes.windll.kernel32
            shell32 = ctypes.windll.shell32

            # Explicit 64-bit safe ctypes signatures
            kernel32.GetModuleHandleW.argtypes = [wintypes.LPCWSTR]
            kernel32.GetModuleHandleW.restype = wintypes.HINSTANCE

            user32.RegisterWindowMessageW.argtypes = [wintypes.LPCWSTR]
            user32.RegisterWindowMessageW.restype = wintypes.UINT
            user32.RegisterClassExW.argtypes = [ctypes.POINTER(WNDCLASSEXW)]
            user32.RegisterClassExW.restype = wintypes.ATOM
            user32.UnregisterClassW.argtypes = [wintypes.LPCWSTR, wintypes.HINSTANCE]
            user32.UnregisterClassW.restype = wintypes.BOOL
            user32.CreateWindowExW.argtypes = [
                wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD,
                ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                wintypes.HWND, wintypes.HMENU, wintypes.HINSTANCE, wintypes.LPVOID,
            ]
            user32.CreateWindowExW.restype = wintypes.HWND
            user32.DefWindowProcW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
            user32.DefWindowProcW.restype = LRESULT
            user32.DestroyWindow.argtypes = [wintypes.HWND]
            user32.DestroyWindow.restype = wintypes.BOOL
            user32.PostQuitMessage.argtypes = [ctypes.c_int]
            user32.PostQuitMessage.restype = None
            user32.GetMessageW.argtypes = [ctypes.POINTER(wintypes.MSG), wintypes.HWND, wintypes.UINT, wintypes.UINT]
            user32.GetMessageW.restype = wintypes.BOOL
            user32.TranslateMessage.argtypes = [ctypes.POINTER(wintypes.MSG)]
            user32.TranslateMessage.restype = wintypes.BOOL
            user32.DispatchMessageW.argtypes = [ctypes.POINTER(wintypes.MSG)]
            user32.DispatchMessageW.restype = LRESULT
            user32.LoadImageW.argtypes = [
                wintypes.HINSTANCE, wintypes.LPCWSTR, wintypes.UINT, ctypes.c_int, ctypes.c_int, wintypes.UINT,
            ]
            user32.LoadImageW.restype = wintypes.HANDLE
            user32.LoadIconW.argtypes = [wintypes.HINSTANCE, wintypes.LPCWSTR]
            user32.LoadIconW.restype = wintypes.HICON
            user32.DestroyIcon.argtypes = [wintypes.HICON]
            user32.DestroyIcon.restype = wintypes.BOOL
            user32.CreatePopupMenu.argtypes = []
            user32.CreatePopupMenu.restype = wintypes.HMENU
            user32.AppendMenuW.argtypes = [wintypes.HMENU, wintypes.UINT, ctypes.c_size_t, wintypes.LPCWSTR]
            user32.AppendMenuW.restype = wintypes.BOOL
            user32.SetMenuDefaultItem.argtypes = [wintypes.HMENU, wintypes.UINT, wintypes.UINT]
            user32.SetMenuDefaultItem.restype = wintypes.BOOL
            user32.GetCursorPos.argtypes = [ctypes.POINTER(wintypes.POINT)]
            user32.GetCursorPos.restype = wintypes.BOOL
            user32.SetForegroundWindow.argtypes = [wintypes.HWND]
            user32.SetForegroundWindow.restype = wintypes.BOOL
            user32.TrackPopupMenu.argtypes = [
                wintypes.HMENU, wintypes.UINT, ctypes.c_int, ctypes.c_int,
                ctypes.c_int, wintypes.HWND, wintypes.LPVOID,
            ]
            user32.TrackPopupMenu.restype = wintypes.BOOL
            user32.DestroyMenu.argtypes = [wintypes.HMENU]
            user32.DestroyMenu.restype = wintypes.BOOL
            user32.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
            user32.PostMessageW.restype = wintypes.BOOL
            shell32.Shell_NotifyIconW.argtypes = [wintypes.DWORD, ctypes.POINTER(NOTIFYICONDATAW)]
            shell32.Shell_NotifyIconW.restype = wintypes.BOOL

            hinst = kernel32.GetModuleHandleW(None)
            self._taskbar_created_msg = user32.RegisterWindowMessageW("TaskbarCreated")
            class_name = f"MiaoAssistantTrayWindow_{os.getpid()}_{id(self)}"

            # Load custom cat .ico with safe fallback to default Windows app icon
            ico_path = ensure_tray_icon_file(self.root, self.data_dir)
            hicon = 0
            owns_icon = False
            if ico_path and ico_path.is_file():
                hicon = user32.LoadImageW(None, str(ico_path), IMAGE_ICON, 0, 0, LR_LOADFROMFILE | LR_DEFAULTSIZE)
                owns_icon = bool(hicon)
            if not hicon:
                hicon = user32.LoadIconW(None, ctypes.cast(IDI_APPLICATION, wintypes.LPCWSTR))
            self._hicon = hicon

            def _add_tray_icon(hwnd: int) -> None:
                nid = NOTIFYICONDATAW()
                nid.cbSize = ctypes.sizeof(NOTIFYICONDATAW)
                nid.hWnd = hwnd
                nid.uID = 1
                nid.uFlags = NIF_MESSAGE | NIF_ICON | NIF_TIP
                nid.uCallbackMessage = WM_TRAYICON
                nid.hIcon = hicon
                nid.szTip = self.tooltip[:127]
                self._nid = nid
                shell32.Shell_NotifyIconW(NIM_ADD, ctypes.byref(nid))

            def _remove_tray_icon() -> None:
                if self._nid is not None:
                    try:
                        shell32.Shell_NotifyIconW(NIM_DELETE, ctypes.byref(self._nid))
                    except Exception:
                        pass
                    self._nid = None

            def _show_context_menu(hwnd: int) -> None:
                bstate = {}
                if self._get_browser_state is not None:
                    try:
                        bstate = self._get_browser_state() or {}
                    except Exception:
                        bstate = {}
                cfg = bstate.get("config") if isinstance(bstate.get("config"), dict) else {}
                items = build_tray_menu_items(
                    browser_running=bool(bstate.get("running")),
                    browser_visible=bool(bstate.get("visible")),
                    browser_enabled=bool(cfg.get("enabled")),
                    has_log_file=bool(self.log_file and self.log_file.is_file()),
                )
                hmenu = user32.CreatePopupMenu()
                if not hmenu:
                    return
                try:
                    for entry in items:
                        if entry is None:
                            user32.AppendMenuW(hmenu, MF_SEPARATOR, 0, None)
                        else:
                            cmd_id, label = entry
                            user32.AppendMenuW(hmenu, MF_STRING, cmd_id, label)
                    user32.SetMenuDefaultItem(hmenu, CMD_OPEN_WEB, 0)
                    pt = wintypes.POINT()
                    user32.GetCursorPos(ctypes.byref(pt))
                    user32.SetForegroundWindow(hwnd)
                    user32.TrackPopupMenu(hmenu, TPM_LEFTALIGN | TPM_BOTTOMALIGN | TPM_RIGHTBUTTON, pt.x, pt.y, 0, hwnd, None)
                    user32.PostMessageW(hwnd, WM_NULL, 0, 0)
                finally:
                    user32.DestroyMenu(hmenu)

            WNDPROCTYPE = ctypes.WINFUNCTYPE(LRESULT, wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)

            def _wndproc(hwnd: int, msg: int, wparam: int, lparam: int) -> int:
                if msg == WM_TRAYICON:
                    ev = lparam & 0xFFFF
                    if ev in (WM_LBUTTONUP, WM_LBUTTONDBLCLK):
                        self._run_action_async(self._on_open_web)
                        return 0
                    if ev == WM_RBUTTONUP:
                        _show_context_menu(hwnd)
                        return 0
                elif msg == WM_COMMAND:
                    cmd_id = wparam & 0xFFFF
                    if cmd_id == CMD_OPEN_WEB:
                        self._run_action_async(self._on_open_web)
                        return 0
                    if cmd_id == CMD_BROWSER_SHOW:
                        self._run_action_async(self._on_show_browser)
                        return 0
                    if cmd_id == CMD_BROWSER_HIDE:
                        self._run_action_async(self._on_hide_browser)
                        return 0
                    if cmd_id == CMD_OPEN_LOG:
                        self._run_action_async(self._open_log_file)
                        return 0
                    if cmd_id == CMD_QUIT:
                        _remove_tray_icon()
                        self._run_action_async(self._on_quit)
                        return 0
                elif msg == self._taskbar_created_msg and self._taskbar_created_msg:
                    _add_tray_icon(hwnd)
                    return 0
                elif msg == WM_CLOSE:
                    _remove_tray_icon()
                    user32.DestroyWindow(hwnd)
                    return 0
                elif msg == WM_DESTROY:
                    _remove_tray_icon()
                    user32.PostQuitMessage(0)
                    return 0
                return user32.DefWindowProcW(hwnd, msg, wparam, lparam)

            self._wndproc_ref = WNDPROCTYPE(_wndproc)
            wc = WNDCLASSEXW()
            wc.cbSize = ctypes.sizeof(WNDCLASSEXW)
            wc.lpfnWndProc = ctypes.cast(self._wndproc_ref, ctypes.c_void_p)
            wc.hInstance = hinst
            wc.hIcon = hicon
            wc.lpszClassName = class_name
            if not user32.RegisterClassExW(ctypes.byref(wc)):
                self._ready.set()
                return

            try:
                hwnd = user32.CreateWindowExW(
                    0, class_name, "MiaoAssistantTray", 0,
                    0, 0, 0, 0, None, None, hinst, None,
                )
                if not hwnd:
                    self._ready.set()
                    return
                with self._lock:
                    self._hwnd = int(hwnd)
                    self._started = True
                _add_tray_icon(hwnd)
                self._ready.set()

                msg = wintypes.MSG()
                while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
                    user32.TranslateMessage(ctypes.byref(msg))
                    user32.DispatchMessageW(ctypes.byref(msg))
            finally:
                _remove_tray_icon()
                with self._lock:
                    self._hwnd = 0
                    self._started = False
                try:
                    user32.UnregisterClassW(class_name, hinst)
                except Exception:
                    pass
                if owns_icon and hicon:
                    try:
                        user32.DestroyIcon(hicon)
                    except Exception:
                        pass
        except Exception:
            self._ready.set()
