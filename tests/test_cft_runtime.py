from __future__ import annotations

from collections import Counter
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import io
import json
import os
from pathlib import Path
import shutil
import stat
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch
import zipfile

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from miao import cft_runtime

_LAYOUT = {
    "mac-arm64": (
        "chrome-mac-arm64",
        "Google Chrome for Testing.app/Contents/MacOS/Google Chrome for Testing",
    ),
    "mac-x64": (
        "chrome-mac-x64",
        "Google Chrome for Testing.app/Contents/MacOS/Google Chrome for Testing",
    ),
    "win64": ("chrome-win64", "chrome.exe"),
    "win32": ("chrome-win32", "chrome.exe"),
    "linux64": ("chrome-linux64", "chrome"),
    "linux-arm64": ("chrome-linux-arm64", "chrome"),
}

_STATE_KEYS = {"installing", "stage", "percent", "downloaded_mb", "total_mb", "error"}
_INSTALLED_KEYS = {"installed", "version", "platform", "binary_path", "root_dir"}
_ENSURE_KEYS = {"ok", "installed", "version", "platform", "binary_path", "root_dir", "error"}


class _MockCftServer:
    """本地 mock HTTP 服务，支持路由、计数与下载闸门。"""

    def __init__(self, routes=None, gates=None):
        self.routes = dict(routes or {})
        self.gates = dict(gates or {})
        self.hits: Counter[str] = Counter()
        self._lock = threading.Lock()
        self._server = ThreadingHTTPServer(("127.0.0.1", 0), self._make_handler())
        self.port = self._server.server_address[1]
        self.base = f"http://127.0.0.1:{self.port}"
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)

    def _make_handler(self):
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, fmt, *args):
                pass

            def do_GET(self):
                path = self.path.split("?", 1)[0]
                with outer._lock:
                    outer.hits[path] += 1
                gate = outer.gates.get(path)
                if gate is not None:
                    gate.wait(timeout=10)
                route = outer.routes.get(path)
                if route is None:
                    self._send(404, b"not found")
                    return
                result = route(self, outer.base) if callable(route) else route
                if isinstance(result, tuple):
                    status, body, headers = result
                else:
                    status, body, headers = 200, result, {}
                if isinstance(body, str):
                    body = body.encode("utf-8")
                self._send(status, body, headers)

            def _send(self, status, body, headers=None):
                try:
                    self.send_response(status)
                    self.send_header("Content-Length", str(len(body)))
                    for key, value in (headers or {}).items():
                        self.send_header(key, value)
                    self.end_headers()
                    self.wfile.write(body)
                except (BrokenPipeError, ConnectionResetError):
                    pass

        return Handler

    def __enter__(self):
        self._thread.start()
        return self

    def __exit__(self, *exc):
        self._server.shutdown()
        self._server.server_close()
        self._thread.join(timeout=2)


def _binary_content(platform_name: str) -> bytes:
    return f"#!/bin/sh\necho cft {platform_name}\n".encode("utf-8")


def _symlink_base(platform_name: str) -> str:
    top, _ = _LAYOUT[platform_name]
    if platform_name.startswith("mac"):
        return f"{top}/Google Chrome for Testing.app/Contents/Frameworks/Test.framework/Versions"
    return f"{top}/lib/Test.framework/Versions"


def _symlink_rel(platform_name: str) -> str:
    return f"{_symlink_base(platform_name)}/Current"


def _zip_info(name: str, mode: int) -> zipfile.ZipInfo:
    info = zipfile.ZipInfo(name)
    info.create_system = 3  # Unix，保留 symlink 与权限位
    info.compress_type = zipfile.ZIP_DEFLATED
    info.external_attr = (mode & 0xFFFF) << 16
    return info


def _make_zip(entries: list[tuple[str, bytes, int]]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for name, content, mode in entries:
            archive.writestr(_zip_info(name, mode), content)
    return buf.getvalue()


def _cft_entries(
    platform_name: str,
    *,
    binary_content: bytes | None = None,
    binary_mode: int = 0o755,
    with_symlink: bool = False,
) -> list[tuple[str, bytes, int]]:
    top, rel = _LAYOUT[platform_name]
    content = binary_content if binary_content is not None else _binary_content(platform_name)
    entries: list[tuple[str, bytes, int]] = [
        (f"{top}/{rel}", content, stat.S_IFREG | binary_mode),
    ]
    if with_symlink:
        base = _symlink_base(platform_name)
        entries.append((f"{base}/A/Test", b"framework-data", stat.S_IFREG | 0o644))
        entries.append((f"{base}/Current", b"A", stat.S_IFLNK | 0o777))
    return entries


def _build_cft_zip(
    platform_name: str,
    *,
    binary_content: bytes | None = None,
    binary_mode: int = 0o755,
    with_symlink: bool = False,
    extra: list[tuple[str, bytes, int]] | None = None,
) -> bytes:
    entries = _cft_entries(
        platform_name,
        binary_content=binary_content,
        binary_mode=binary_mode,
        with_symlink=with_symlink,
    )
    if extra:
        entries.extend(extra)
    return _make_zip(entries)


def _metadata_route(
    version: str,
    platform_name: str,
    download_path: str,
    *,
    other_url: str | None = None,
):
    def route(handler, base):
        entries = []
        if other_url is not None:
            entries.append({"platform": "other-platform", "url": other_url})
        entries.append({"platform": platform_name, "url": f"{base}{download_path}"})
        payload = {
            "timestamp": "2026-01-01T00:00:00Z",
            "channels": {
                "Stable": {
                    "version": version,
                    "downloads": {"chrome": entries},
                }
            },
        }
        return 200, json.dumps(payload).encode("utf-8"), {"Content-Type": "application/json"}

    return route


def _metadata_route_with_url(version: str, platform_name: str, url: str):
    def route(handler, base):
        payload = {
            "channels": {
                "Stable": {
                    "version": version,
                    "downloads": {
                        "chrome": [{"platform": platform_name, "url": url}]
                    },
                }
            }
        }
        return 200, json.dumps(payload).encode("utf-8"), {"Content-Type": "application/json"}

    return route


@contextmanager
def _cft_env(*, metadata_url: str | None = None, mirror_base: str | None = None):
    keys = ("MIAO_CFT_METADATA_URL", "MIAO_CFT_MIRROR_BASE")
    saved = {key: os.environ.get(key) for key in keys}
    try:
        for key in keys:
            os.environ.pop(key, None)
        if metadata_url is not None:
            os.environ["MIAO_CFT_METADATA_URL"] = metadata_url
        if mirror_base is not None:
            os.environ["MIAO_CFT_MIRROR_BASE"] = mirror_base
        yield
    finally:
        for key, value in saved.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value


def _reset_install_state() -> None:
    with cft_runtime._STATE_LOCK:
        cft_runtime._INSTALL_STATE.clear()
        cft_runtime._INSTALL_STATE.update(
            installing=False,
            stage="",
            percent=0,
            downloaded_mb=0.0,
            total_mb=0.0,
            error="",
        )


def _wait_until(predicate, timeout: float = 10.0, interval: float = 0.01) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(interval)
    return bool(predicate())


class CftPlatformTests(unittest.TestCase):
    def test_six_platform_mappings(self):
        cases = [
            ("Darwin", "arm64", "mac-arm64"),
            ("Darwin", "x86_64", "mac-x64"),
            ("Windows", "AMD64", "win64"),
            ("Windows", "x86", "win32"),
            ("Linux", "aarch64", "linux-arm64"),
            ("Linux", "x86_64", "linux64"),
        ]
        for system, machine, expected in cases:
            with self.subTest(system=system, machine=machine):
                with patch.object(cft_runtime.platform, "system", return_value=system), \
                        patch.object(cft_runtime.platform, "machine", return_value=machine):
                    self.assertEqual(cft_runtime.current_cft_platform(), expected)

    def test_sys_platform_override_is_supported(self):
        # 仅覆盖 sys.platform 时也应能识别系统（便于不同测试/打包环境）。
        target_system = "Windows" if cft_runtime._HOST_SYSTEM != "windows" else "Linux"
        target_sys_platform = "win32" if target_system == "Windows" else "linux"
        expected = "win64" if target_system == "Windows" else "linux64"
        with patch.object(cft_runtime.sys, "platform", target_sys_platform), \
                patch.object(cft_runtime.platform, "machine", return_value="x86_64"):
            self.assertEqual(cft_runtime.current_cft_platform(), expected)

    def test_unsupported_platform_raises(self):
        with patch.object(cft_runtime.platform, "system", return_value="Plan9"), \
                patch.object(cft_runtime.platform, "machine", return_value="mips"):
            with self.assertRaises(RuntimeError):
                cft_runtime.current_cft_platform()


class _CftInstallTestBase(unittest.TestCase):
    def setUp(self):
        self._tmp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp_dir.cleanup)
        self.tmp = Path(self._tmp_dir.name).resolve()
        self.db = self.tmp / "data" / "miao.sqlite3"
        self.db.parent.mkdir(parents=True, exist_ok=True)
        self.root = cft_runtime.get_cft_root(self.db)
        _reset_install_state()

    def tearDown(self):
        _wait_until(lambda: not cft_runtime.get_install_state()["installing"], timeout=5)
        _reset_install_state()

    def _install(self, *, version: str = "131.0.6778.204", with_symlink: bool = False):
        platform_name = cft_runtime.current_cft_platform()
        zip_bytes = _build_cft_zip(platform_name, with_symlink=with_symlink)
        download_path = f"/downloads/chrome-{platform_name}.zip"
        routes = {
            "/metadata.json": _metadata_route(version, platform_name, download_path),
            download_path: zip_bytes,
        }
        with _MockCftServer(routes) as server:
            with _cft_env(metadata_url=f"{server.base}/metadata.json"):
                result = cft_runtime.ensure_cft_installed(self.db, timeout=10)
        return platform_name, result


class CftInstallTests(_CftInstallTestBase):
    def test_get_cft_root_and_initial_state(self):
        self.assertEqual(cft_runtime.get_cft_root(self.db), self.db.parent / "chrome-for-testing")
        state = cft_runtime.get_install_state()
        self.assertEqual(set(state), _STATE_KEYS)
        self.assertFalse(state["installing"])
        self.assertEqual(state["stage"], "")
        self.assertEqual(state["percent"], 0)
        self.assertEqual(state["downloaded_mb"], 0.0)
        self.assertEqual(state["total_mb"], 0.0)
        self.assertEqual(state["error"], "")
        found = cft_runtime.find_installed_cft(self.db)
        self.assertEqual(set(found), _INSTALLED_KEYS)
        self.assertFalse(found["installed"])
        self.assertEqual(found["root_dir"], str(self.root))

    def test_stream_download_extract_atomic_install_and_progress(self):
        platform_name = cft_runtime.current_cft_platform()
        version = "131.0.6778.204"
        zip_bytes = _build_cft_zip(platform_name, with_symlink=True)
        download_path = f"/downloads/chrome-{platform_name}.zip"
        routes = {
            "/metadata.json": _metadata_route(
                version,
                platform_name,
                download_path,
                other_url="http://127.0.0.1:1/wrong.zip",
            ),
            download_path: zip_bytes,
        }
        with _MockCftServer(routes) as server:
            with _cft_env(metadata_url=f"{server.base}/metadata.json"):
                events: list[dict] = []
                result = cft_runtime.ensure_cft_installed(
                    self.db, progress_cb=events.append, timeout=10
                )

                self.assertEqual(set(result), _ENSURE_KEYS)
                self.assertTrue(result["ok"], result)
                self.assertTrue(result["installed"])
                self.assertEqual(result["version"], version)
                self.assertEqual(result["platform"], platform_name)
                self.assertEqual(result["root_dir"], str(self.root))
                self.assertEqual(result["error"], "")

                binary = Path(result["binary_path"])
                self.assertTrue(binary.is_file())
                self.assertFalse(binary.is_relative_to(self.root / "current"))
                if os.name == "posix" and not platform_name.startswith("win"):
                    self.assertTrue(os.access(binary, os.X_OK))
                self.assertEqual(binary.read_bytes(), _binary_content(platform_name))

                # 不可变版本目录 + 单一原子指针 cft-meta.json
                self.assertFalse((self.root / "current").exists())
                meta_path = self.root / "cft-meta.json"
                self.assertTrue(meta_path.is_file())
                meta = json.loads(meta_path.read_text(encoding="utf-8"))
                self.assertEqual(
                    set(meta),
                    {"version", "platform", "rel_dir", "executable_rel", "installed_at"},
                )
                self.assertEqual(meta["version"], version)
                self.assertEqual(meta["platform"], platform_name)
                self.assertTrue(meta["rel_dir"].startswith("versions/"))
                self.assertEqual(meta["rel_dir"].count("/"), 1)
                self.assertIn(version, meta["rel_dir"])
                self.assertIn(platform_name, meta["rel_dir"])
                self.assertEqual(
                    Path(result["binary_path"]).resolve(),
                    (self.root / meta["rel_dir"] / meta["executable_rel"]).resolve(),
                )
                version_dir = self.root / meta["rel_dir"]
                self.assertTrue(version_dir.is_dir())
                self.assertEqual(
                    [entry.name for entry in (self.root / "versions").iterdir()],
                    [version_dir.name],
                )
                self.assertIsInstance(meta["installed_at"], str)
                self.assertTrue(meta["installed_at"])

                # 临时 zip / staging / meta 临时文件不残留
                self.assertEqual(list(self.root.glob(".tmp-*")), [])
                self.assertEqual(list(self.root.glob(".staging-*")), [])
                self.assertEqual(list(self.root.glob(".backup-*")), [])
                self.assertEqual(list(self.root.glob("cft-meta.json.tmp.*")), [])
                self.assertTrue((self.root / ".install.lock").is_file())

                # 进度回调：覆盖所有阶段且最终为 done
                self.assertTrue(events)
                for event in events:
                    self.assertEqual(set(event), _STATE_KEYS)
                    self.assertIsInstance(event["percent"], int)
                    self.assertGreaterEqual(event["percent"], 0)
                    self.assertLessEqual(event["percent"], 100)
                stages = [event["stage"] for event in events]
                self.assertIn("fetching_meta", stages)
                self.assertIn("downloading", stages)
                self.assertIn("extracting", stages)
                self.assertEqual(stages[-1], "done")
                self.assertFalse(events[-1]["installing"])
                self.assertEqual(events[-1]["percent"], 100)
                self.assertEqual(events[-1]["error"], "")
                self.assertLess(
                    stages.index("fetching_meta"),
                    stages.index("downloading"),
                )
                self.assertLess(
                    stages.index("downloading"),
                    stages.index("extracting"),
                )
                self.assertLess(stages.index("extracting"), stages.index("done"))
                self.assertTrue(
                    any(e["stage"] == "downloading" and e["downloaded_mb"] > 0 for e in events)
                )
                self.assertTrue(
                    any(e["stage"] == "downloading" and e["total_mb"] > 0 for e in events)
                )

                state = cft_runtime.get_install_state()
                self.assertEqual(set(state), _STATE_KEYS)
                self.assertFalse(state["installing"])
                self.assertEqual(state["stage"], "done")
                self.assertEqual(state["percent"], 100)
                self.assertEqual(state["error"], "")
                self.assertGreater(state["total_mb"], 0)

                found = cft_runtime.find_installed_cft(self.db)
                self.assertEqual(
                    found,
                    {
                        "installed": True,
                        "version": version,
                        "platform": platform_name,
                        "binary_path": result["binary_path"],
                        "root_dir": str(self.root),
                    },
                )
                self.assertEqual(server.hits["/metadata.json"], 1)
                self.assertEqual(server.hits[download_path], 1)

                # 已安装后再次 ensure / start_install_async 不重复下载
                second = cft_runtime.ensure_cft_installed(self.db, timeout=10)
                self.assertTrue(second["ok"] and second["installed"])
                self.assertEqual(second["binary_path"], result["binary_path"])
                async_result = cft_runtime.start_install_async(self.db)
                self.assertTrue(async_result["installed"])
                self.assertFalse(async_result["installing"])
                self.assertEqual(async_result["version"], version)
                self.assertEqual(server.hits["/metadata.json"], 1)
                self.assertEqual(server.hits[download_path], 1)

    def test_find_installed_meta_validation_and_fallback_scan(self):
        platform_name, result = self._install()
        self.assertTrue(result["ok"], result)
        binary = Path(result["binary_path"])
        meta_path = self.root / "cft-meta.json"
        self.assertTrue(meta_path.is_file())
        meta_backup = meta_path.read_text(encoding="utf-8")
        meta = json.loads(meta_backup)
        version_dir = self.root / meta["rel_dir"]
        self.assertTrue(version_dir.is_dir())

        # meta 缺失且没有 legacy current -> 不可变版本目录未被指针发布，视为未安装
        meta_path.unlink()
        self.assertFalse(cft_runtime.find_installed_cft(self.db)["installed"])

        # 旧版 current/ 布局兼容：meta 缺失时回退扫描 current
        legacy_current = self.root / "current"
        legacy_binary = legacy_current / meta["executable_rel"]
        legacy_binary.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(binary, legacy_binary)
        found = cft_runtime.find_installed_cft(self.db)
        self.assertTrue(found["installed"])
        self.assertEqual(found["binary_path"], str(legacy_binary))
        self.assertEqual(found["platform"], platform_name)
        self.assertEqual(found["version"], "")

        # meta 损坏、非法或指向不存在/越界路径 -> 回退扫描 current
        bad_metas = [
            "{not-json",
            json.dumps(
                {
                    "version": "999",
                    "platform": platform_name,
                    "binary_path": str(self.tmp / "missing-binary"),
                    "installed_at": "",
                }
            ),
            json.dumps(["not", "a", "dict"]),
            json.dumps(
                {
                    "version": "999",
                    "platform": platform_name,
                    "rel_dir": "../outside",
                    "executable_rel": meta["executable_rel"],
                    "installed_at": "",
                }
            ),
            json.dumps(
                {
                    "version": "999",
                    "platform": platform_name,
                    "rel_dir": "versions/does-not-exist",
                    "executable_rel": meta["executable_rel"],
                    "installed_at": "",
                }
            ),
        ]
        for bad in bad_metas:
            meta_path.write_text(bad, encoding="utf-8")
            found = cft_runtime.find_installed_cft(self.db)
            self.assertTrue(found["installed"], bad)
            self.assertEqual(found["binary_path"], str(legacy_binary))

        # meta 平台不匹配 -> 不信任 meta，但仍可扫描当前平台
        meta_path.write_text(
            json.dumps(
                {
                    "version": "999",
                    "platform": "other-platform",
                    "binary_path": str(binary),
                    "installed_at": "",
                }
            ),
            encoding="utf-8",
        )
        found = cft_runtime.find_installed_cft(self.db)
        self.assertTrue(found["installed"])
        self.assertEqual(found["version"], "")

        # 旧版 meta（binary_path）兼容
        meta_path.write_text(
            json.dumps(
                {
                    "version": "130.0.0.1",
                    "platform": platform_name,
                    "binary_path": str(binary),
                    "installed_at": "",
                }
            ),
            encoding="utf-8",
        )
        found = cft_runtime.find_installed_cft(self.db)
        self.assertTrue(found["installed"])
        self.assertEqual(found["version"], "130.0.0.1")
        self.assertEqual(found["binary_path"], str(binary))

        # 恢复新 meta，移除 legacy current，校验新布局
        shutil.rmtree(legacy_current)
        meta_path.write_text(meta_backup, encoding="utf-8")
        found = cft_runtime.find_installed_cft(self.db)
        self.assertTrue(found["installed"])
        self.assertEqual(found["version"], meta["version"])
        self.assertEqual(found["binary_path"], result["binary_path"])

        # meta 指向 root 外路径即使存在也拒绝
        outside = self.tmp / "outside-chrome"
        outside.write_text("#!/bin/sh\n", encoding="utf-8")
        os.chmod(outside, 0o755)
        meta_path.write_text(
            json.dumps(
                {
                    "version": "999",
                    "platform": platform_name,
                    "binary_path": str(outside),
                    "installed_at": "",
                }
            ),
            encoding="utf-8",
        )
        self.assertFalse(cft_runtime.find_installed_cft(self.db)["installed"])
        meta_path.write_text(meta_backup, encoding="utf-8")

        # POSIX 下去掉可执行位 -> 不再视为已安装
        if os.name == "posix" and not platform_name.startswith("win"):
            os.chmod(binary, 0o644)
            self.assertFalse(cft_runtime.find_installed_cft(self.db)["installed"])
            os.chmod(binary, 0o755)
            self.assertTrue(cft_runtime.find_installed_cft(self.db)["installed"])

        # 可执行文件缺失 -> 未安装
        moved = binary.with_name(binary.name + ".bak")
        binary.rename(moved)
        self.assertFalse(cft_runtime.find_installed_cft(self.db)["installed"])
        moved.rename(binary)
        self.assertTrue(cft_runtime.find_installed_cft(self.db)["installed"])

    @unittest.skipUnless(os.name == "posix", "POSIX 符号链接与权限测试")
    def test_posix_symlink_and_executable_permissions_preserved(self):
        platform_name = cft_runtime.current_cft_platform()
        if platform_name.startswith("win"):
            self.skipTest("Windows 平台无 POSIX 符号链接")
        for label, force_manual in (("system", False), ("manual", True)):
            with self.subTest(extractor=label):
                db = self.tmp / label / "miao.sqlite3"
                db.parent.mkdir(parents=True, exist_ok=True)
                zip_bytes = _build_cft_zip(platform_name, with_symlink=True)
                download_path = f"/downloads/chrome-{platform_name}.zip"
                routes = {
                    "/metadata.json": _metadata_route("131.0.0.1", platform_name, download_path),
                    download_path: zip_bytes,
                }
                with _MockCftServer(routes) as server:
                    with _cft_env(metadata_url=f"{server.base}/metadata.json"):
                        if force_manual:
                            with patch.object(cft_runtime.shutil, "which", return_value=None):
                                result = cft_runtime.ensure_cft_installed(db, timeout=10)
                        else:
                            result = cft_runtime.ensure_cft_installed(db, timeout=10)
                self.assertTrue(result["ok"], result)
                root = cft_runtime.get_cft_root(db)
                binary = Path(result["binary_path"])
                mode = stat.S_IMODE(binary.stat().st_mode)
                self.assertEqual(mode & 0o111, 0o111, oct(mode))
                self.assertTrue(os.access(binary, os.X_OK))
                meta = json.loads((root / "cft-meta.json").read_text(encoding="utf-8"))
                version_dir = root / meta["rel_dir"]
                link = version_dir / _symlink_rel(platform_name)
                self.assertTrue(link.is_symlink(), link)
                self.assertEqual(os.readlink(link), "A")
                self.assertEqual((link / "Test").read_bytes(), b"framework-data")
                self.assertTrue(
                    os.path.realpath(str(link)).startswith(
                        os.path.realpath(str(version_dir)) + os.sep
                    )
                )

    @unittest.skipUnless(os.name == "posix", "POSIX 符号链接安全测试")
    def test_malicious_symlinks_rejected_on_both_extract_paths(self):
        platform_name = cft_runtime.current_cft_platform()
        if platform_name.startswith("win"):
            self.skipTest("Windows 平台无 POSIX 符号链接")
        top, _ = _LAYOUT[platform_name]
        malicious = [
            ("absolute", f"{top}/evil-absolute", b"/etc/passwd"),
            ("relative", f"{top}/evil-relative", b"../../escape"),
            ("nested-relative", f"{top}/nested/evil-nested", b"../../../escape"),
        ]
        for label, force_manual in (("system", False), ("manual", True)):
            for kind, member_name, target in malicious:
                with self.subTest(extractor=label, kind=kind):
                    db = self.tmp / f"symlink-{label}-{kind}" / "miao.sqlite3"
                    db.parent.mkdir(parents=True, exist_ok=True)
                    root = cft_runtime.get_cft_root(db)
                    entries = _cft_entries(platform_name) + [
                        (member_name, target, stat.S_IFLNK | 0o777)
                    ]
                    zip_bytes = _make_zip(entries)
                    download_path = f"/downloads/chrome-{platform_name}.zip"
                    routes = {
                        "/metadata.json": _metadata_route(
                            "131.0.0.1", platform_name, download_path
                        ),
                        download_path: zip_bytes,
                    }
                    with _MockCftServer(routes) as server:
                        with _cft_env(metadata_url=f"{server.base}/metadata.json"):
                            if force_manual:
                                with patch.object(
                                    cft_runtime.shutil, "which", return_value=None
                                ):
                                    result = cft_runtime.ensure_cft_installed(
                                        db, timeout=10
                                    )
                            else:
                                result = cft_runtime.ensure_cft_installed(db, timeout=10)
                    self.assertFalse(result["ok"], result)
                    self.assertFalse(result["installed"])
                    self.assertIn("evil", result["error"])
                    self.assertIn("符号链接", result["error"])
                    self.assertFalse((root / "current").exists())
                    self.assertEqual(list(root.glob("versions/*")), [])
                    self.assertEqual(list(root.glob(".tmp-*")), [])
                    self.assertEqual(list(root.glob(".staging-*")), [])
                    self.assertEqual(list(root.glob("cft-meta.json.tmp.*")), [])
                    self.assertFalse((root / "cft-meta.json").exists())
                    escaped = [p for p in self.tmp.rglob("escape")]
                    self.assertEqual(escaped, [])
                    state = cft_runtime.get_install_state()
                    self.assertFalse(state["installing"])
                    self.assertEqual(state["stage"], "error")
                    self.assertIn("符号链接", state["error"])

    @unittest.skipUnless(os.name == "posix", "POSIX 符号链接安全测试")
    def test_post_extraction_scan_rejects_escaping_symlink_and_cleans_staging(self):
        staging = self.tmp / "post-scan-staging"
        internal_dir = staging / "app" / "Versions" / "159.0"
        internal_dir.mkdir(parents=True, exist_ok=True)
        (internal_dir / "Test").write_bytes(b"framework-data")
        (staging / "app" / "Versions" / "Current").symlink_to("159.0")
        cft_runtime._verify_staging_symlinks(staging)
        self.assertTrue(staging.is_dir())
        self.assertTrue((staging / "app" / "Versions" / "Current").is_symlink())

        outside = self.tmp / "outside-target"
        outside.mkdir(parents=True, exist_ok=True)
        (staging / "app" / "escape").symlink_to("../../../outside-target")
        with self.assertRaises(RuntimeError) as ctx:
            cft_runtime._verify_staging_symlinks(staging)
        self.assertIn("符号链接", str(ctx.exception))
        self.assertFalse(staging.exists())

    def test_post_extraction_scan_fails_closed_on_walk_error_and_cleans_staging(self):
        staging = self.tmp / "walk-error-staging"
        staging.mkdir(parents=True, exist_ok=True)
        (staging / "payload.bin").write_bytes(b"data")
        onerror_calls: list = []

        def failing_walk(top, topdown=True, onerror=None, followlinks=False):
            onerror_calls.append(onerror)
            if onerror is not None:
                onerror(PermissionError("模拟目录不可读"))
            return iter(())

        with patch.object(cft_runtime.os, "walk", side_effect=failing_walk):
            with self.assertRaises(RuntimeError) as ctx:
                cft_runtime._verify_staging_symlinks(staging)
        self.assertTrue(any(callable(callback) for callback in onerror_calls))
        self.assertIn("扫描解压目录符号链接失败", str(ctx.exception))
        self.assertIn("模拟目录不可读", str(ctx.exception))
        self.assertFalse(staging.exists())

    @unittest.skipUnless(os.name == "posix", "POSIX 符号链接测试")
    def test_app_framework_internal_relative_symlink_preserved(self):
        platform_name = cft_runtime.current_cft_platform()
        if platform_name.startswith("win"):
            self.skipTest("Windows 平台无 POSIX 符号链接")
        top, _ = _LAYOUT[platform_name]
        base = _symlink_base(platform_name)
        entries = _cft_entries(platform_name) + [
            (f"{base}/159.0.6778.204/Test", b"framework-data", stat.S_IFREG | 0o644),
            (f"{base}/Current", b"159.0.6778.204", stat.S_IFLNK | 0o777),
        ]
        zip_bytes = _make_zip(entries)
        for label, force_manual in (("system", False), ("manual", True)):
            with self.subTest(extractor=label):
                db = self.tmp / f"internal-link-{label}" / "miao.sqlite3"
                db.parent.mkdir(parents=True, exist_ok=True)
                root = cft_runtime.get_cft_root(db)
                download_path = f"/downloads/chrome-{platform_name}.zip"
                routes = {
                    "/metadata.json": _metadata_route(
                        "131.0.0.1", platform_name, download_path
                    ),
                    download_path: zip_bytes,
                }
                with _MockCftServer(routes) as server:
                    with _cft_env(metadata_url=f"{server.base}/metadata.json"):
                        if force_manual:
                            with patch.object(
                                cft_runtime.shutil, "which", return_value=None
                            ):
                                result = cft_runtime.ensure_cft_installed(db, timeout=10)
                        else:
                            result = cft_runtime.ensure_cft_installed(db, timeout=10)
                self.assertTrue(result["ok"], result)
                meta = json.loads(
                    (root / "cft-meta.json").read_text(encoding="utf-8")
                )
                version_dir = root / meta["rel_dir"]
                link = version_dir / _symlink_rel(platform_name)
                self.assertTrue(link.is_symlink(), link)
                self.assertEqual(os.readlink(link), "159.0.6778.204")
                self.assertEqual((link / "Test").read_bytes(), b"framework-data")
                self.assertTrue(
                    os.path.realpath(str(link)).startswith(
                        os.path.realpath(str(version_dir)) + os.sep
                    )
                )
                self.assertTrue((root / top).exists() is False)

    def test_zip_slip_paths_rejected_without_leftovers(self):
        platform_name = cft_runtime.current_cft_platform()
        malicious_names = ["../evil", "/abs-evil", "..\\evil", "C:/evil"]
        for index, bad_name in enumerate(malicious_names):
            with self.subTest(member=bad_name):
                db = self.tmp / f"slip-{index}" / "miao.sqlite3"
                db.parent.mkdir(parents=True, exist_ok=True)
                root = cft_runtime.get_cft_root(db)
                entries = _cft_entries(platform_name) + [
                    (bad_name, b"pwned", stat.S_IFREG | 0o644)
                ]
                zip_bytes = _make_zip(entries)
                download_path = f"/downloads/chrome-{platform_name}.zip"
                routes = {
                    "/metadata.json": _metadata_route("131.0.0.1", platform_name, download_path),
                    download_path: zip_bytes,
                }
                with _MockCftServer(routes) as server:
                    with _cft_env(metadata_url=f"{server.base}/metadata.json"):
                        result = cft_runtime.ensure_cft_installed(db, timeout=10)
                self.assertFalse(result["ok"])
                self.assertFalse(result["installed"])
                self.assertIn("evil", result["error"])
                self.assertFalse((root / "current").exists())
                self.assertEqual(list(root.glob(".tmp-*")), [])
                self.assertEqual(list(root.glob(".staging-*")), [])
                leaked = [p for p in self.tmp.rglob("*evil*") if p.is_file()]
                self.assertEqual(leaked, [])
                state = cft_runtime.get_install_state()
                self.assertFalse(state["installing"])
                self.assertEqual(state["stage"], "error")
                self.assertIn("evil", state["error"])

    def test_failures_cleanup_and_preserve_existing_version(self):
        platform_name, good = self._install(version="131.0.0.1")
        self.assertTrue(good["ok"], good)
        meta_path = self.root / "cft-meta.json"
        meta_backup = meta_path.read_text(encoding="utf-8")
        meta = json.loads(meta_backup)
        version_dir = self.root / meta["rel_dir"]
        sentinel = version_dir / "SENTINEL.txt"
        sentinel.write_text("keep", encoding="utf-8")
        binary = Path(good["binary_path"])
        original_bytes = binary.read_bytes()

        # 暂时让 find_installed_cft 认为未安装：移走 meta 与可执行文件
        meta_path.unlink()
        moved_binary = binary.with_name(binary.name + ".moved")
        binary.rename(moved_binary)
        self.assertFalse(cft_runtime.find_installed_cft(self.db)["installed"])

        def assert_clean_failure(result):
            self.assertFalse(result["ok"])
            self.assertFalse(result["installed"])
            self.assertTrue(result["error"])
            state = cft_runtime.get_install_state()
            self.assertFalse(state["installing"])
            self.assertEqual(state["stage"], "error")
            self.assertTrue(state["error"])
            self.assertTrue(version_dir.is_dir())
            self.assertEqual(sentinel.read_text(encoding="utf-8"), "keep")
            self.assertTrue(moved_binary.is_file())
            self.assertEqual(moved_binary.read_bytes(), original_bytes)
            self.assertEqual(
                [entry.name for entry in (self.root / "versions").iterdir()],
                [version_dir.name],
            )
            self.assertFalse(meta_path.exists())
            self.assertEqual(list(self.root.glob(".tmp-*")), [])
            self.assertEqual(list(self.root.glob(".staging-*")), [])
            self.assertEqual(list(self.root.glob(".backup-*")), [])
            self.assertEqual(list(self.root.glob(".failed-*")), [])
            self.assertEqual(list(self.root.glob("cft-meta.json.tmp.*")), [])

        # 1) 元数据请求失败
        with _MockCftServer({"/metadata.json": (500, b"boom", {})}) as server:
            with _cft_env(metadata_url=f"{server.base}/metadata.json"):
                result = cft_runtime.ensure_cft_installed(self.db, timeout=5)
        assert_clean_failure(result)
        self.assertIn("500", result["error"])

        # 2) 下载请求失败（404）
        download_path = f"/downloads/chrome-{platform_name}.zip"
        meta_route = _metadata_route("131.0.0.2", platform_name, download_path)
        with _MockCftServer({"/metadata.json": meta_route}) as server:
            with _cft_env(metadata_url=f"{server.base}/metadata.json"):
                result = cft_runtime.ensure_cft_installed(self.db, timeout=5)
        assert_clean_failure(result)
        self.assertIn("404", result["error"])

        # 3) 下载内容不是有效 zip
        routes = {"/metadata.json": meta_route, download_path: b"not a zip"}
        with _MockCftServer(routes) as server:
            with _cft_env(metadata_url=f"{server.base}/metadata.json"):
                result = cft_runtime.ensure_cft_installed(self.db, timeout=5)
        assert_clean_failure(result)

        # 4) 恢复旧安装后仍可识别
        meta_path.write_text(meta_backup, encoding="utf-8")
        moved_binary.rename(binary)
        found = cft_runtime.find_installed_cft(self.db)
        self.assertTrue(found["installed"])
        self.assertEqual(found["binary_path"], good["binary_path"])

    def test_start_install_async_concurrent_calls_download_once(self):
        platform_name = cft_runtime.current_cft_platform()
        version = "131.0.0.1"
        zip_bytes = _build_cft_zip(platform_name)
        download_path = f"/downloads/chrome-{platform_name}.zip"
        gate = threading.Event()
        routes = {
            "/metadata.json": _metadata_route(version, platform_name, download_path),
            download_path: zip_bytes,
        }
        with _MockCftServer(routes, gates={download_path: gate}) as server:
            with _cft_env(metadata_url=f"{server.base}/metadata.json"):
                results: list[dict] = []
                barrier = threading.Barrier(6)

                def call_async():
                    barrier.wait(timeout=5)
                    results.append(cft_runtime.start_install_async(self.db))

                callers = [threading.Thread(target=call_async) for _ in range(6)]
                for thread in callers:
                    thread.start()
                for thread in callers:
                    thread.join(timeout=5)
                self.assertEqual(len(results), 6)
                for result in results:
                    self.assertTrue(result["installing"])
                    self.assertFalse(result["installed"])

                self.assertTrue(
                    _wait_until(lambda: server.hits[download_path] >= 1, timeout=5),
                    "后台线程未发起下载",
                )
                self.assertEqual(server.hits[download_path], 1)
                time.sleep(0.05)
                self.assertEqual(server.hits[download_path], 1)

                gate.set()
                self.assertTrue(
                    _wait_until(
                        lambda: not cft_runtime.get_install_state()["installing"],
                        timeout=10,
                    ),
                    "后台安装未结束",
                )
                state = cft_runtime.get_install_state()
                self.assertEqual(state["stage"], "done")
                self.assertEqual(state["percent"], 100)
                self.assertEqual(state["error"], "")
                found = cft_runtime.find_installed_cft(self.db)
                self.assertTrue(found["installed"])
                self.assertEqual(found["version"], version)
                self.assertEqual(server.hits[download_path], 1)
                self.assertEqual(server.hits["/metadata.json"], 1)

                after = cft_runtime.start_install_async(self.db)
                self.assertTrue(after["installed"])
                self.assertFalse(after["installing"])
                self.assertEqual(server.hits[download_path], 1)

    def test_lock_recheck_returns_existing_without_download(self):
        platform_name = cft_runtime.current_cft_platform()
        existing = {
            "installed": True,
            "version": "131.0.0.1",
            "platform": platform_name,
            "binary_path": str(self.root / "versions" / "existing" / "chrome"),
            "root_dir": str(self.root),
        }
        calls: list[Path] = []

        def fake_find(db_path):
            calls.append(db_path)
            if len(calls) == 1:
                return {
                    "installed": False,
                    "version": "",
                    "platform": platform_name,
                    "binary_path": "",
                    "root_dir": str(self.root),
                }
            return existing

        with patch.object(cft_runtime, "find_installed_cft", side_effect=fake_find), \
                patch.object(
                    cft_runtime,
                    "_resolve_download",
                    side_effect=AssertionError("锁内复检命中后不应继续下载"),
                ):
            result = cft_runtime.ensure_cft_installed(self.db, timeout=10)
        self.assertTrue(result["ok"], result)
        self.assertTrue(result["installed"])
        self.assertEqual(result["binary_path"], existing["binary_path"])
        self.assertEqual(len(calls), 2)
        self.assertTrue((self.root / ".install.lock").is_file())

    def test_cross_process_lock_prevents_duplicate_download(self):
        platform_name = cft_runtime.current_cft_platform()
        version = "131.0.0.1"
        zip_bytes = _build_cft_zip(platform_name)
        download_path = f"/downloads/chrome-{platform_name}.zip"
        gate = threading.Event()
        routes = {
            "/metadata.json": _metadata_route(version, platform_name, download_path),
            download_path: zip_bytes,
        }
        script = (
            "import json, sys\n"
            "from pathlib import Path\n"
            "from miao import cft_runtime\n"
            "Path(sys.argv[2]).write_text('ready', encoding='utf-8')\n"
            "try:\n"
            "    result = cft_runtime.ensure_cft_installed(Path(sys.argv[1]), timeout=10)\n"
            "except BaseException as exc:\n"
            "    result = {'ok': False, 'error': repr(exc)}\n"
            "print(json.dumps(result))\n"
        )
        markers = [self.tmp / f"ready-{index}" for index in range(2)]
        with _MockCftServer(routes, gates={download_path: gate}) as server:
            env = os.environ.copy()
            env["MIAO_CFT_METADATA_URL"] = f"{server.base}/metadata.json"
            env["MIAO_CFT_MIRROR_BASE"] = ""
            env["PYTHONDONTWRITEBYTECODE"] = "1"
            existing_path = env.get("PYTHONPATH", "")
            env["PYTHONPATH"] = str(ROOT) + (
                os.pathsep + existing_path if existing_path else ""
            )
            procs = [
                subprocess.Popen(
                    [sys.executable, "-c", script, str(self.db), str(markers[index])],
                    cwd=str(ROOT),
                    env=env,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    text=True,
                )
                for index in range(2)
            ]
            results: list[dict] = []
            try:
                self.assertTrue(
                    _wait_until(
                        lambda: all(marker.is_file() for marker in markers),
                        timeout=10,
                    ),
                    "子进程未启动",
                )
                self.assertTrue(
                    _wait_until(lambda: server.hits[download_path] >= 1, timeout=10),
                    "子进程未发起下载",
                )
                # 给第二个进程足够时间进入安装流程；若文件锁失效它会并发下载。
                time.sleep(0.8)
                self.assertEqual(server.hits[download_path], 1)
                self.assertEqual(server.hits["/metadata.json"], 1)
                gate.set()
                for proc in procs:
                    out, err = proc.communicate(timeout=20)
                    self.assertEqual(proc.returncode, 0, err)
                    lines = [line for line in out.splitlines() if line.strip()]
                    self.assertTrue(lines, out)
                    results.append(json.loads(lines[-1]))
            finally:
                gate.set()
                for proc in procs:
                    if proc.poll() is None:
                        proc.kill()
                    if proc.stdout is not None and not proc.stdout.closed:
                        try:
                            proc.communicate(timeout=5)
                        except Exception:
                            pass
        self.assertEqual(len(results), 2)
        for result in results:
            self.assertTrue(result["ok"], result)
            self.assertTrue(result["installed"])
            self.assertEqual(result["version"], version)
        self.assertEqual(server.hits[download_path], 1)
        self.assertEqual(server.hits["/metadata.json"], 1)
        meta_path = self.root / "cft-meta.json"
        self.assertTrue(meta_path.is_file())
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
        self.assertEqual(meta["version"], version)
        version_dir = self.root / meta["rel_dir"]
        self.assertTrue(version_dir.is_dir())
        self.assertEqual(
            [entry.name for entry in (self.root / "versions").iterdir()],
            [version_dir.name],
        )
        self.assertEqual(list(self.root.glob(".tmp-*")), [])
        self.assertEqual(list(self.root.glob(".staging-*")), [])
        self.assertEqual(list(self.root.glob("cft-meta.json.tmp.*")), [])
        self.assertTrue((self.root / ".install.lock").is_file())

    def test_mirror_base_replaces_official_download_prefix(self):
        platform_name = cft_runtime.current_cft_platform()
        version = "131.0.6778.204"
        zip_bytes = _build_cft_zip(platform_name)
        suffix = f"/{version}/{platform_name}/chrome-{platform_name}.zip"
        official_url = "https://storage.googleapis.com/chrome-for-testing-public" + suffix
        mirror_path = "/mirror" + suffix
        routes = {
            "/metadata.json": _metadata_route_with_url(version, platform_name, official_url),
            mirror_path: zip_bytes,
        }
        with _MockCftServer(routes) as server:
            with _cft_env(
                metadata_url=f"{server.base}/metadata.json",
                mirror_base=f"{server.base}/mirror",
            ):
                result = cft_runtime.ensure_cft_installed(self.db, timeout=10)
        self.assertTrue(result["ok"], result)
        self.assertTrue(result["installed"])
        self.assertEqual(server.hits[mirror_path], 1)

    def test_default_metadata_url_constant(self):
        self.assertEqual(
            cft_runtime.DEFAULT_METADATA_URL,
            "https://googlechromelabs.github.io/chrome-for-testing/"
            "last-known-good-versions-with-downloads.json",
        )

    def test_force_reinstall_publishes_new_immutable_version_atomically(self):
        platform_name, first = self._install(version="131.0.0.1")
        self.assertTrue(first["ok"], first)
        meta_path = self.root / "cft-meta.json"
        first_meta = json.loads(meta_path.read_text(encoding="utf-8"))
        old_dir = self.root / first_meta["rel_dir"]
        old_binary = Path(first["binary_path"])
        (old_dir / "OLD_MARKER.txt").write_text("old", encoding="utf-8")

        version2 = "132.0.0.1"
        new_content = b"#!/bin/sh\necho new\n"
        zip_bytes = _build_cft_zip(platform_name, binary_content=new_content)
        download_path = f"/downloads/chrome-{platform_name}.zip"
        routes = {
            "/metadata.json": _metadata_route(version2, platform_name, download_path),
            download_path: zip_bytes,
        }
        with _MockCftServer(routes) as server:
            with _cft_env(metadata_url=f"{server.base}/metadata.json"):
                second = cft_runtime.ensure_cft_installed(
                    self.db, timeout=10, force=True
                )
                self.assertEqual(server.hits[download_path], 1)
        self.assertTrue(second["ok"], second)
        self.assertEqual(second["version"], version2)
        self.assertEqual(Path(second["binary_path"]).read_bytes(), new_content)
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
        self.assertEqual(
            set(meta),
            {"version", "platform", "rel_dir", "executable_rel", "installed_at"},
        )
        self.assertEqual(meta["version"], version2)
        new_dir = self.root / meta["rel_dir"]
        self.assertNotEqual(new_dir, old_dir)
        self.assertTrue(new_dir.is_dir())
        # 上一代版本目录被安全保留（保护并发读者），当前版本为 new_dir。
        self.assertTrue(old_dir.is_dir())
        self.assertTrue(old_binary.is_file())
        self.assertEqual(
            {entry.name for entry in (self.root / "versions").iterdir()},
            {old_dir.name, new_dir.name},
        )
        self.assertFalse((self.root / "current").exists())
        self.assertEqual(list(self.root.glob(".backup-*")), [])
        self.assertEqual(list(self.root.glob(".tmp-*")), [])
        self.assertEqual(list(self.root.glob(".staging-*")), [])
        self.assertEqual(list(self.root.glob("cft-meta.json.tmp.*")), [])

    def test_cleanup_with_windows_backslash_rel_dir_never_deletes_active_version(self):
        versions = self.root / "versions"
        active_dir = versions / "132.0.0.1-win64-active"
        previous_dir = versions / "131.0.0.1-win64-previous"
        stale_dir = versions / "130.0.0.1-win64-stale"
        for directory in (active_dir, previous_dir, stale_dir):
            directory.mkdir(parents=True, exist_ok=True)
            (directory / "marker.txt").write_text(directory.name, encoding="utf-8")

        # 模拟 Windows 上 meta.rel_dir 使用反斜杠分隔符的场景。
        cft_runtime._cleanup_unused_installs(
            self.root,
            "versions\\132.0.0.1-win64-active",
            previous_rel_dir="versions\\131.0.0.1-win64-previous",
        )

        self.assertTrue(active_dir.is_dir())
        self.assertEqual(
            (active_dir / "marker.txt").read_text(encoding="utf-8"),
            active_dir.name,
        )
        self.assertTrue(previous_dir.is_dir())
        self.assertFalse(stale_dir.exists())
        self.assertEqual(
            {entry.name for entry in versions.iterdir()},
            {active_dir.name, previous_dir.name},
        )

    def test_cleanup_without_previous_rel_dir_keeps_newest_other_version(self):
        versions = self.root / "versions"
        active_dir = versions / "132.0.0.1-mac-arm64-active"
        newest_old = versions / "131.0.0.1-mac-arm64-newer"
        older_dir = versions / "130.0.0.1-mac-arm64-older"
        for directory in (active_dir, newest_old, older_dir):
            directory.mkdir(parents=True, exist_ok=True)
        os.utime(older_dir, ns=(1_000_000_000, 1_000_000_000))
        os.utime(newest_old, ns=(2_000_000_000, 2_000_000_000))

        cft_runtime._cleanup_unused_installs(
            self.root, f"versions/{active_dir.name}"
        )

        self.assertTrue(active_dir.is_dir())
        self.assertTrue(newest_old.is_dir())
        self.assertFalse(older_dir.exists())

    def test_consecutive_upgrades_keep_current_and_previous_generation(self):
        platform_name, first = self._install(version="131.0.0.1")
        self.assertTrue(first["ok"], first)
        meta_path = self.root / "cft-meta.json"
        first_meta = json.loads(meta_path.read_text(encoding="utf-8"))
        first_dir = self.root / first_meta["rel_dir"]

        def force_install(version):
            zip_bytes = _build_cft_zip(platform_name)
            download_path = f"/downloads/chrome-{platform_name}.zip"
            routes = {
                "/metadata.json": _metadata_route(version, platform_name, download_path),
                download_path: zip_bytes,
            }
            with _MockCftServer(routes) as server:
                with _cft_env(metadata_url=f"{server.base}/metadata.json"):
                    return cft_runtime.ensure_cft_installed(
                        self.db, timeout=10, force=True
                    )

        second = force_install("132.0.0.1")
        self.assertTrue(second["ok"], second)
        second_meta = json.loads(meta_path.read_text(encoding="utf-8"))
        self.assertEqual(second_meta["version"], "132.0.0.1")
        second_dir = self.root / second_meta["rel_dir"]
        self.assertNotEqual(second_dir, first_dir)
        self.assertEqual(
            {entry.name for entry in (self.root / "versions").iterdir()},
            {first_dir.name, second_dir.name},
        )
        self.assertTrue(Path(second["binary_path"]).is_file())

        third = force_install("133.0.0.1")
        self.assertTrue(third["ok"], third)
        third_meta = json.loads(meta_path.read_text(encoding="utf-8"))
        self.assertEqual(third_meta["version"], "133.0.0.1")
        third_dir = self.root / third_meta["rel_dir"]
        self.assertNotEqual(third_dir, second_dir)
        # 当前版本与上一代（second）保留，更旧的 first 被清理。
        self.assertFalse(first_dir.exists())
        self.assertTrue(second_dir.is_dir())
        self.assertTrue(third_dir.is_dir())
        self.assertEqual(
            {entry.name for entry in (self.root / "versions").iterdir()},
            {second_dir.name, third_dir.name},
        )
        found = cft_runtime.find_installed_cft(self.db)
        self.assertTrue(found["installed"])
        self.assertEqual(found["version"], "133.0.0.1")
        self.assertEqual(found["binary_path"], third["binary_path"])
        self.assertTrue(Path(third["binary_path"]).is_file())
        self.assertEqual(list(self.root.glob(".tmp-*")), [])
        self.assertEqual(list(self.root.glob(".staging-*")), [])

    def test_upgrade_failure_preserves_old_version_and_meta(self):
        platform_name, first = self._install(version="131.0.0.1")
        self.assertTrue(first["ok"], first)
        meta_path = self.root / "cft-meta.json"
        old_meta_text = meta_path.read_text(encoding="utf-8")
        old_meta = json.loads(old_meta_text)
        old_dir = self.root / old_meta["rel_dir"]
        sentinel = old_dir / "SENTINEL.txt"
        sentinel.write_text("keep", encoding="utf-8")
        old_binary = Path(first["binary_path"])
        old_bytes = old_binary.read_bytes()

        version2 = "132.0.0.1"
        zip_bytes = _build_cft_zip(platform_name)
        download_path = f"/downloads/chrome-{platform_name}.zip"
        routes = {
            "/metadata.json": _metadata_route(version2, platform_name, download_path),
            download_path: zip_bytes,
        }

        def assert_old_intact():
            self.assertEqual(meta_path.read_text(encoding="utf-8"), old_meta_text)
            self.assertTrue(old_dir.is_dir())
            self.assertEqual(sentinel.read_text(encoding="utf-8"), "keep")
            self.assertTrue(old_binary.is_file())
            self.assertEqual(old_binary.read_bytes(), old_bytes)
            self.assertEqual(
                [entry.name for entry in (self.root / "versions").iterdir()],
                [old_dir.name],
            )
            self.assertEqual(list(self.root.glob(".tmp-*")), [])
            self.assertEqual(list(self.root.glob(".staging-*")), [])
            self.assertEqual(list(self.root.glob(".backup-*")), [])
            self.assertEqual(list(self.root.glob(".failed-*")), [])
            self.assertEqual(list(self.root.glob("cft-meta.json.tmp.*")), [])
            found = cft_runtime.find_installed_cft(self.db)
            self.assertTrue(found["installed"])
            self.assertEqual(found["version"], "131.0.0.1")
            self.assertEqual(found["binary_path"], str(old_binary))

        # 1) 升级下载失败（404）不破坏旧版本与旧指针
        missing_download = "/downloads/missing.zip"
        with _MockCftServer(
            {
                "/metadata.json": _metadata_route(
                    version2, platform_name, missing_download
                )
            }
        ) as server:
            with _cft_env(metadata_url=f"{server.base}/metadata.json"):
                result = cft_runtime.ensure_cft_installed(
                    self.db, timeout=5, force=True
                )
        self.assertFalse(result["ok"])
        self.assertIn("404", result["error"])
        assert_old_intact()

        # 2) 原子指针写入失败：新版本目录被清理，旧 meta 与旧版本完好无损
        with _MockCftServer(routes) as server:
            with _cft_env(metadata_url=f"{server.base}/metadata.json"):
                with patch.object(
                    cft_runtime, "_write_meta", side_effect=OSError("disk full")
                ):
                    result = cft_runtime.ensure_cft_installed(
                        self.db, timeout=10, force=True
                    )
        self.assertFalse(result["ok"])
        self.assertIn("disk full", result["error"])
        assert_old_intact()
        state = cft_runtime.get_install_state()
        self.assertFalse(state["installing"])
        self.assertEqual(state["stage"], "error")

    def test_write_meta_uses_fsynced_temp_file_and_atomic_replace(self):
        root = self.tmp / "meta-root"
        root.mkdir(parents=True)
        meta_path = root / "cft-meta.json"
        payload = {
            "version": "131.0.0.1",
            "platform": "mac-arm64",
            "rel_dir": "versions/131.0.0.1-mac-arm64-abc",
            "executable_rel": "chrome-mac-arm64/chrome",
            "installed_at": "2026-01-01T00:00:00+00:00",
        }
        calls: list[tuple[Path, Path]] = []
        real_replace = os.replace

        def spy_replace(src, dst):
            calls.append((Path(src), Path(dst)))
            return real_replace(src, dst)

        with patch.object(cft_runtime.os, "fsync", wraps=os.fsync) as fsync_mock, \
                patch.object(cft_runtime.os, "replace", side_effect=spy_replace):
            cft_runtime._write_meta(meta_path, payload)
        self.assertGreaterEqual(fsync_mock.call_count, 1)
        self.assertEqual(len(calls), 1)
        src, dst = calls[0]
        self.assertEqual(dst, meta_path)
        self.assertRegex(src.name, r"^cft-meta\.json\.tmp\.\d+\.[0-9a-f]+$")
        self.assertEqual(json.loads(meta_path.read_text(encoding="utf-8")), payload)
        self.assertEqual(list(root.glob("cft-meta.json.tmp.*")), [])

    def test_concurrent_ensure_downloads_once(self):
        platform_name = cft_runtime.current_cft_platform()
        version = "131.0.0.1"
        zip_bytes = _build_cft_zip(platform_name)
        download_path = f"/downloads/chrome-{platform_name}.zip"
        gate = threading.Event()
        routes = {
            "/metadata.json": _metadata_route(version, platform_name, download_path),
            download_path: zip_bytes,
        }
        results: list[dict] = []
        with _MockCftServer(routes, gates={download_path: gate}) as server:
            with _cft_env(metadata_url=f"{server.base}/metadata.json"):
                barrier = threading.Barrier(4)

                def run_sync():
                    barrier.wait(timeout=5)
                    results.append(cft_runtime.ensure_cft_installed(self.db, timeout=10))

                callers = [threading.Thread(target=run_sync) for _ in range(4)]
                for thread in callers:
                    thread.start()
                self.assertTrue(
                    _wait_until(lambda: server.hits[download_path] >= 1, timeout=5)
                )
                time.sleep(0.05)
                self.assertEqual(server.hits[download_path], 1)
                gate.set()
                for thread in callers:
                    thread.join(timeout=10)
                self.assertEqual(len(results), 4)
                self.assertTrue(all(r["ok"] and r["installed"] for r in results))
                self.assertEqual(server.hits[download_path], 1)
                self.assertEqual(server.hits["/metadata.json"], 1)


if __name__ == "__main__":
    unittest.main()
