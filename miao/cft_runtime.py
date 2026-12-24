"""Chrome for Testing（CfT）按需下载、安全解压与原子安装。

安装目录位于数据库同级的 ``chrome-for-testing/``，所有店铺与买家共享，
只需下载一次：

- ``versions/<version>-<platform>-<uuid>/``：不可变的解压产物目录；
- ``cft-meta.json``：单一原子指针，记录版本、平台、版本目录、可执行文件与安装时间；
- ``.install.lock``：跨进程安装锁文件。

旧版 ``current/`` 布局仍可被识别，但新安装只写入不可变版本目录并通过
``cft-meta.json`` 原子发布。macOS 的 ``.app`` Bundle 内含大量 Framework
符号链接与可执行权限位，POSIX 下优先使用系统 ``unzip`` 解压，缺失时回退到
保留 symlink/权限的手工解压；两条路径都会严格校验符号链接并做后置扫描。
"""
from __future__ import annotations

from contextlib import contextmanager
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import platform
import re
import shutil
import stat
import subprocess
import sys
import threading
import time
from typing import Any, Callable
from urllib.request import Request, urlopen
import uuid
import zipfile

from .config import DEFAULT_DB

DEFAULT_METADATA_URL = (
    "https://googlechromelabs.github.io/chrome-for-testing/"
    "last-known-good-versions-with-downloads.json"
)
DEFAULT_TIMEOUT = 300
DOWNLOAD_CHUNK_SIZE = 256 * 1024
_CFT_DOWNLOAD_PREFIX = "https://storage.googleapis.com/chrome-for-testing-public"
_CFT_ROOT_NAME = "chrome-for-testing"
_META_FILENAME = "cft-meta.json"
_VERSIONS_DIRNAME = "versions"
_LOCK_FILENAME = ".install.lock"
_USER_AGENT = "miao-assistant-cft/1.0"
_DRIVE_RE = re.compile(r"^[A-Za-z]:")

# 平台 -> (兜底扫描 glob, 可执行文件相对顶层目录的路径, 顶层目录精确名称)
_PLATFORM_LAYOUT: dict[str, tuple[str, str, str]] = {
    "mac-arm64": (
        "chrome-mac-*",
        "Google Chrome for Testing.app/Contents/MacOS/Google Chrome for Testing",
        "chrome-mac-arm64",
    ),
    "mac-x64": (
        "chrome-mac-*",
        "Google Chrome for Testing.app/Contents/MacOS/Google Chrome for Testing",
        "chrome-mac-x64",
    ),
    "win64": ("chrome-win*", "chrome.exe", "chrome-win64"),
    "win32": ("chrome-win*", "chrome.exe", "chrome-win32"),
    "linux64": ("chrome-linux*", "chrome", "chrome-linux64"),
    "linux-arm64": ("chrome-linux*", "chrome", "chrome-linux-arm64"),
}

_HOST_SYSTEM = (platform.system() or "").strip().lower()

_INSTALL_LOCK = threading.Lock()
_STATE_LOCK = threading.Lock()


@contextmanager
def _cross_process_install_lock(root: Path):
    """在 ``cft_root`` 上获取跨进程排他文件锁（需与 ``_INSTALL_LOCK`` 配合使用）。"""
    root.mkdir(parents=True, exist_ok=True)
    lock_path = root / _LOCK_FILENAME
    fd = os.open(str(lock_path), os.O_CREAT | os.O_RDWR, 0o600)
    try:
        if os.name == "nt":
            import msvcrt

            if os.fstat(fd).st_size == 0:
                os.write(fd, b"\0")
                os.fsync(fd)
            while True:
                os.lseek(fd, 0, os.SEEK_SET)
                try:
                    msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
                    break
                except OSError:
                    time.sleep(0.05)
            try:
                yield
            finally:
                try:
                    os.lseek(fd, 0, os.SEEK_SET)
                    msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
                except OSError:
                    pass
        else:
            import fcntl

            while True:
                try:
                    fcntl.flock(fd, fcntl.LOCK_EX)
                    break
                except InterruptedError:
                    continue
            try:
                yield
            finally:
                try:
                    fcntl.flock(fd, fcntl.LOCK_UN)
                except OSError:
                    pass
    finally:
        try:
            os.close(fd)
        except OSError:
            pass


@contextmanager
def _install_lock(root: Path):
    """同进程线程锁 + 跨进程文件锁。"""
    with _INSTALL_LOCK:
        with _cross_process_install_lock(root):
            yield
_INSTALL_STATE: dict[str, Any] = {
    "installing": False,
    "stage": "",
    "percent": 0,
    "downloaded_mb": 0.0,
    "total_mb": 0.0,
    "error": "",
}
_INSTALL_THREAD: threading.Thread | None = None


def _os_from_sys_platform(value: str) -> str:
    value = (value or "").strip().lower()
    if value.startswith("darwin"):
        return "darwin"
    if value.startswith("win") or value in ("cygwin", "msys"):
        return "windows"
    if value.startswith("linux"):
        return "linux"
    return value


def _detect_os_name() -> str:
    plat_os = (platform.system() or "").strip().lower()
    sys_os = _os_from_sys_platform(sys.platform)
    # 允许测试或运行期只覆盖 platform.system / sys.platform 其中之一。
    if plat_os == _HOST_SYSTEM and sys_os and sys_os != _HOST_SYSTEM:
        return sys_os
    return plat_os or sys_os


def _detect_machine() -> str:
    machine = ""
    try:
        machine = platform.machine() or ""
    except Exception:
        machine = ""
    if not machine:
        try:
            machine = os.uname().machine  # type: ignore[attr-defined]
        except (AttributeError, OSError):
            machine = ""
    return machine.strip().lower()


def current_cft_platform() -> str:
    """把当前操作系统与 CPU 架构映射为 Chrome for Testing 的平台标识。"""
    system = _detect_os_name()
    machine = _detect_machine()
    if system in ("darwin", "macos", "mac", "macosx"):
        if machine in ("arm64", "aarch64", "arm64e"):
            return "mac-arm64"
        if machine in ("x86_64", "amd64", "x64"):
            return "mac-x64"
    elif system in ("windows", "win32", "nt", "cygwin", "msys"):
        if machine in ("amd64", "x86_64", "x64"):
            return "win64"
        if machine in ("x86", "i386", "i486", "i586", "i686", "x86_32"):
            return "win32"
    elif system in ("linux", "linux2"):
        if machine in ("aarch64", "arm64", "armv8l", "armv8b"):
            return "linux-arm64"
        if machine in ("x86_64", "amd64", "x64"):
            return "linux64"
    raise RuntimeError(f"不支持的平台: {system or '未知'}/{machine or '未知'}")


def get_cft_root(db_path: Path = DEFAULT_DB) -> Path:
    """返回与数据库同级的共享 CfT 根目录。"""
    return Path(db_path).expanduser().resolve().parent / _CFT_ROOT_NAME


def _snapshot_locked() -> dict[str, Any]:
    state = _INSTALL_STATE
    try:
        percent = int(state.get("percent", 0) or 0)
    except (TypeError, ValueError):
        percent = 0
    percent = max(0, min(100, percent))
    return {
        "installing": bool(state.get("installing", False)),
        "stage": str(state.get("stage", "") or ""),
        "percent": percent,
        "downloaded_mb": float(state.get("downloaded_mb", 0.0) or 0.0),
        "total_mb": float(state.get("total_mb", 0.0) or 0.0),
        "error": str(state.get("error", "") or ""),
    }


def _update_state(
    progress_cb: Callable[[dict[str, Any]], None] | None = None,
    **fields: Any,
) -> dict[str, Any]:
    with _STATE_LOCK:
        _INSTALL_STATE.update(fields)
        snapshot = _snapshot_locked()
    if progress_cb is not None:
        try:
            progress_cb(dict(snapshot))
        except Exception:
            # 进度回调失败不应中断安装。
            pass
    return snapshot


def get_install_state() -> dict[str, Any]:
    """返回当前（或最近一次）安装的进度快照。"""
    with _STATE_LOCK:
        return _snapshot_locked()


def _requires_exec_bit(platform_name: str) -> bool:
    return os.name == "posix" and platform_name not in ("win64", "win32")


def _is_executable_file(path: Path, platform_name: str) -> bool:
    try:
        if not path.is_file():
            return False
    except OSError:
        return False
    if _requires_exec_bit(platform_name):
        return os.access(path, os.X_OK)
    return True


def _find_binary_rel(base: Path, platform_name: str) -> Path | None:
    layout = _PLATFORM_LAYOUT.get(platform_name)
    if layout is None:
        return None
    glob_pattern, rel_exec, exact_dir = layout
    candidate = base / exact_dir / rel_exec
    if _is_executable_file(candidate, platform_name):
        return candidate.relative_to(base)
    try:
        matches = sorted(base.glob(glob_pattern))
    except OSError:
        matches = []
    for match in matches:
        try:
            if not match.is_dir() or match.name.lower() != exact_dir:
                continue
        except OSError:
            continue
        candidate = match / rel_exec
        if _is_executable_file(candidate, platform_name):
            return candidate.relative_to(base)
    return None


def _path_is_within(path: Path, root: Path) -> bool:
    """判断 ``path`` 的最终解析路径是否严格位于 ``root`` 之内。"""
    try:
        root_real = os.path.normcase(os.path.realpath(str(root)))
        path_real = os.path.normcase(os.path.realpath(str(path)))
        if not path_real or path_real == root_real:
            return False
        return os.path.commonpath([root_real, path_real]) == root_real
    except (OSError, ValueError):
        return False


def _relative_meta_parts(value: Any) -> tuple[str, ...] | None:
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        return _safe_member_parts(value.strip())
    except ValueError:
        return None


def find_installed_cft(db_path: Path = DEFAULT_DB) -> dict[str, Any]:
    """检查当前平台可用的 Chrome for Testing 是否已安装。"""
    root = get_cft_root(db_path)
    try:
        platform_name = current_cft_platform()
    except Exception:
        platform_name = ""
    result: dict[str, Any] = {
        "installed": False,
        "version": "",
        "platform": platform_name,
        "binary_path": "",
        "root_dir": str(root),
    }
    if not platform_name:
        return result

    meta: dict[str, Any] | None = None
    meta_path = root / _META_FILENAME
    try:
        loaded = json.loads(meta_path.read_text(encoding="utf-8"))
        if isinstance(loaded, dict):
            meta = loaded
    except (OSError, ValueError):
        meta = None

    if meta is not None:
        meta_platform = meta.get("platform")
        platform_ok = not (
            isinstance(meta_platform, str) and meta_platform and meta_platform != platform_name
        )
        if platform_ok:
            # 新布局：不可变版本目录 + rel_dir/executable_rel。
            rel_dir_parts = _relative_meta_parts(meta.get("rel_dir"))
            exec_parts = _relative_meta_parts(meta.get("executable_rel"))
            if rel_dir_parts and exec_parts:
                candidate = root.joinpath(*rel_dir_parts, *exec_parts)
                if _path_is_within(candidate, root) and _is_executable_file(
                    candidate, platform_name
                ):
                    result.update(
                        installed=True,
                        version=str(meta.get("version") or ""),
                        platform=platform_name,
                        binary_path=str(candidate),
                    )
                    return result
            # 旧布局兼容：binary_path（绝对路径或相对 root）。
            binary_raw = meta.get("binary_path")
            if isinstance(binary_raw, str) and binary_raw.strip():
                candidate = Path(binary_raw).expanduser()
                if not candidate.is_absolute():
                    candidate = root / candidate
                if _path_is_within(candidate, root) and _is_executable_file(
                    candidate, platform_name
                ):
                    result.update(
                        installed=True,
                        version=str(meta.get("version") or ""),
                        platform=platform_name,
                        binary_path=str(candidate),
                    )
                    return result

    current = root / "current"
    try:
        current_is_dir = current.is_dir()
    except OSError:
        current_is_dir = False
    if current_is_dir:
        rel_binary = _find_binary_rel(current, platform_name)
        if rel_binary is not None:
            candidate = current / rel_binary
            if _path_is_within(candidate, root):
                version = ""
                if meta is not None and meta.get("platform") in (platform_name, None):
                    version = str(meta.get("version") or "")
                result.update(
                    installed=True,
                    version=version,
                    platform=platform_name,
                    binary_path=str(candidate),
                )
    return result


def _apply_mirror(url: str, mirror_base: str) -> str:
    base = (mirror_base or "").strip().rstrip("/")
    if not base:
        return url
    if url.startswith(_CFT_DOWNLOAD_PREFIX):
        return base + url[len(_CFT_DOWNLOAD_PREFIX):]
    # 其他地址按前缀代理处理，便于私有镜像转发。
    return base + "/" + url.lstrip("/")


def _resolve_download(metadata_url: str, platform_name: str, timeout: float) -> tuple[str, str]:
    request = Request(
        metadata_url,
        headers={"User-Agent": _USER_AGENT, "Accept": "application/json"},
    )
    try:
        with urlopen(request, timeout=timeout) as response:
            raw = response.read()
    except Exception as exc:
        raise RuntimeError(f"获取 CfT 元数据失败: {exc}") from exc
    try:
        data = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError) as exc:
        raise RuntimeError(f"CfT 元数据解析失败: {exc}") from exc
    if not isinstance(data, dict):
        raise RuntimeError("CfT 元数据格式无效")
    channels = data.get("channels")
    stable = channels.get("Stable") if isinstance(channels, dict) else None
    if not isinstance(stable, dict):
        raise RuntimeError("CfT 元数据缺少 channels.Stable")
    version = str(stable.get("version") or "").strip()
    if not version:
        raise RuntimeError("CfT 元数据缺少 Stable 版本号")
    downloads = stable.get("downloads")
    chrome_downloads = downloads.get("chrome") if isinstance(downloads, dict) else None
    if not isinstance(chrome_downloads, list):
        raise RuntimeError("CfT 元数据缺少 Stable downloads.chrome")

    download_url = ""
    for item in chrome_downloads:
        if not isinstance(item, dict):
            continue
        if str(item.get("platform") or "") == platform_name:
            candidate = str(item.get("url") or "").strip()
            if candidate:
                download_url = candidate
                break
    if not download_url:
        raise RuntimeError(f"CfT 元数据中未找到当前平台 {platform_name} 的下载地址")

    mirror_base = (os.environ.get("MIAO_CFT_MIRROR_BASE") or "").strip()
    if mirror_base:
        download_url = _apply_mirror(download_url, mirror_base)
    return version, download_url


def _mb(num_bytes: int) -> float:
    value = max(0, num_bytes) / (1024 * 1024)
    if value <= 0:
        return 0.0
    rounded = round(value, 2)
    return rounded if rounded > 0 else round(value, 4)


def _download_file(
    url: str,
    dest: Path,
    *,
    timeout: float,
    progress_cb: Callable[[dict[str, Any]], None] | None,
) -> int:
    request = Request(url, headers={"User-Agent": _USER_AGENT, "Accept": "*/*"})
    downloaded = 0
    total = 0
    try:
        with urlopen(request, timeout=timeout) as response:
            header = response.headers.get("Content-Length") if response.headers else None
            try:
                total = max(0, int(header)) if header else 0
            except (TypeError, ValueError):
                total = 0
            total_mb = _mb(total)
            _update_state(
                progress_cb,
                installing=True,
                stage="downloading",
                percent=0,
                downloaded_mb=0.0,
                total_mb=total_mb,
                error="",
            )
            with open(dest, "wb") as handle:
                while True:
                    chunk = response.read(DOWNLOAD_CHUNK_SIZE)
                    if not chunk:
                        break
                    handle.write(chunk)
                    downloaded += len(chunk)
                    percent = int(downloaded * 100 / total) if total > 0 else 0
                    if percent > 100:
                        percent = 100
                    _update_state(
                        progress_cb,
                        installing=True,
                        stage="downloading",
                        percent=percent,
                        downloaded_mb=_mb(downloaded),
                        total_mb=total_mb,
                        error="",
                    )
    except Exception as exc:
        raise RuntimeError(f"下载 Chrome for Testing 失败: {exc}") from exc
    if downloaded <= 0:
        raise RuntimeError("下载的 Chrome for Testing 安装包为空")
    if total > 0 and downloaded < total:
        raise RuntimeError(f"下载不完整：预期 {total} 字节，实际 {downloaded} 字节")
    return downloaded


def _safe_member_parts(name: str) -> tuple[str, ...]:
    if not isinstance(name, str) or not name or "\x00" in name:
        raise ValueError("成员名为空或包含非法字符")
    normalized = name.replace("\\", "/")
    if normalized.startswith("/") or _DRIVE_RE.match(normalized):
        raise ValueError("成员路径为绝对路径")
    parts: list[str] = []
    for part in normalized.split("/"):
        if part in ("", "."):
            continue
        if part == "..":
            raise ValueError("成员路径包含 ..")
        parts.append(part)
    if not parts:
        raise ValueError("成员路径为空")
    return tuple(parts)


def _resolve_symlink_target_parts(member_name: str, link_target: str) -> tuple[str, ...]:
    """校验 zip 内符号链接目标，返回相对解压根目录的解析路径分段。"""
    if not isinstance(link_target, str) or not link_target or "\x00" in link_target:
        raise ValueError("符号链接目标为空或包含非法字符")
    normalized = link_target.replace("\\", "/")
    if normalized.startswith("/") or _DRIVE_RE.match(normalized):
        raise ValueError("符号链接目标为绝对路径")
    member_parts = _safe_member_parts(member_name)
    resolved = list(member_parts[:-1])
    for piece in normalized.split("/"):
        if piece in ("", "."):
            continue
        if piece == "..":
            if not resolved:
                raise ValueError("符号链接目标跳出解压根目录")
            resolved.pop()
            continue
        resolved.append(piece)
    return tuple(resolved)


def _validate_zip_symlinks(zip_path: Path) -> None:
    """严格校验 zip 内所有符号链接条目，任何越界目标直接抛安全异常。"""
    try:
        with zipfile.ZipFile(zip_path) as archive:
            for info in archive.infolist():
                mode = (info.external_attr >> 16) & 0xFFFF
                if not stat.S_ISLNK(mode):
                    continue
                try:
                    link_target = os.fsdecode(archive.read(info))
                    _resolve_symlink_target_parts(info.filename, link_target)
                except ValueError as exc:
                    raise RuntimeError(
                        f"拒绝不安全的符号链接（symlink）{info.filename!r}: {exc}"
                    ) from exc
    except zipfile.BadZipFile as exc:
        raise RuntimeError(f"下载的文件不是有效的 ZIP 压缩包: {exc}") from exc


def _validate_zip_members(zip_path: Path) -> None:
    try:
        with zipfile.ZipFile(zip_path) as archive:
            infos = archive.infolist()
            if not infos:
                raise RuntimeError("Chrome for Testing 安装包为空")
            for info in infos:
                try:
                    _safe_member_parts(info.filename)
                except ValueError as exc:
                    raise RuntimeError(
                        f"拒绝不安全的压缩包路径（疑似 Zip Slip）{info.filename!r}: {exc}"
                    ) from exc
                mode = (info.external_attr >> 16) & 0xFFFF
                if not stat.S_ISLNK(mode):
                    continue
                try:
                    link_target = os.fsdecode(archive.read(info))
                    _resolve_symlink_target_parts(info.filename, link_target)
                except ValueError as exc:
                    raise RuntimeError(
                        f"拒绝不安全的符号链接（symlink）{info.filename!r}: {exc}"
                    ) from exc
    except zipfile.BadZipFile as exc:
        raise RuntimeError(f"下载的文件不是有效的 ZIP 压缩包: {exc}") from exc


def _zip_symlinks_confined(zip_path: Path) -> bool:
    """兼容旧调用：返回 zip 内符号链接是否全部安全（校验失败即不安全）。"""
    try:
        _validate_zip_symlinks(zip_path)
    except (OSError, RuntimeError, ValueError, zipfile.BadZipFile):
        return False
    return True


def _zip_unix_attrs_reliable(zip_path: Path) -> bool:
    """系统 unzip 只对 create_system=Unix 的条目还原权限/符号链接。"""
    try:
        with zipfile.ZipFile(zip_path) as archive:
            for info in archive.infolist():
                mode = (info.external_attr >> 16) & 0xFFFF
                if (mode & 0o7777) and info.create_system != 3:
                    return False
    except (OSError, zipfile.BadZipFile):
        return False
    return True


def _extract_zip_with_unzip(zip_path: Path, staging: Path, timeout: float) -> bool:
    unzip = shutil.which("unzip")
    if not unzip:
        return False
    try:
        proc = subprocess.run(
            [unzip, "-q", "-o", str(zip_path), "-d", str(staging)],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=timeout,
            check=False,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        raise RuntimeError(f"解压 Chrome for Testing 失败: {exc}") from exc
    if proc.returncode != 0:
        detail = proc.stderr.decode("utf-8", "replace").strip()
        raise RuntimeError(f"unzip 解压失败（退出码 {proc.returncode}）: {detail}")
    return True


def _extract_zip_manual(zip_path: Path, staging: Path) -> None:
    staging_root = staging.resolve()
    directory_modes: list[tuple[Path, int]] = []
    with zipfile.ZipFile(zip_path) as archive:
        for info in archive.infolist():
            parts = _safe_member_parts(info.filename)
            target = staging.joinpath(*parts)
            try:
                resolved_target = target.resolve(strict=False)
            except OSError:
                resolved_target = target
            if resolved_target != staging_root and staging_root not in resolved_target.parents:
                raise RuntimeError(f"拒绝不安全的压缩包路径 {info.filename!r}")
            mode = (info.external_attr >> 16) & 0xFFFF
            if info.is_dir() or info.filename.endswith("/") or stat.S_ISDIR(mode):
                target.mkdir(parents=True, exist_ok=True)
                perms = mode & 0o777
                if perms:
                    directory_modes.append((target, perms))
                continue
            parent = target.parent
            parent.mkdir(parents=True, exist_ok=True)
            resolved_parent = parent.resolve()
            if resolved_parent != staging_root and staging_root not in resolved_parent.parents:
                raise RuntimeError(f"拒绝通过符号链接逃逸的压缩包路径 {info.filename!r}")
            if stat.S_ISLNK(mode):
                link_target = os.fsdecode(archive.read(info))
                try:
                    _resolve_symlink_target_parts(info.filename, link_target)
                except ValueError as exc:
                    raise RuntimeError(
                        f"拒绝不安全的符号链接（symlink）{info.filename!r}: {exc}"
                    ) from exc
                if target.is_symlink() or target.exists():
                    target.unlink()
                os.symlink(link_target, target)
                try:
                    resolved_link = Path(os.path.realpath(str(target)))
                except (OSError, ValueError) as exc:
                    raise RuntimeError(
                        f"无法解析符号链接 {info.filename!r}: {exc}"
                    ) from exc
                if not _path_is_within(resolved_link, staging_root):
                    raise RuntimeError(
                        f"拒绝越界的符号链接（symlink）{info.filename!r} -> {link_target!r}"
                    )
                continue
            with archive.open(info) as source, open(target, "wb") as dest:
                shutil.copyfileobj(source, dest, length=DOWNLOAD_CHUNK_SIZE)
            perms = mode & 0o777
            os.chmod(target, perms if perms else 0o644)
    # 目录权限最后按深度逆序还原，避免只读目录阻碍写入。
    for path, perms in sorted(directory_modes, key=lambda item: len(item[0].parts), reverse=True):
        try:
            os.chmod(path, perms)
        except OSError:
            pass


def _verify_staging_symlinks(staging: Path) -> None:
    """解压后置扫描：用 realpath 校验 staging 内所有符号链接均不越界。"""
    staging_root = Path(os.path.realpath(str(staging)))
    violations: list[str] = []

    def _raise_walk_error(exc: OSError) -> None:
        # fail-closed：目录扫描出错时绝不静默跳过，交给外层统一清理 staging 并报错。
        raise exc

    try:
        for dirpath, dirnames, filenames in os.walk(
            str(staging),
            topdown=True,
            followlinks=False,
            onerror=_raise_walk_error,
        ):
            for name in list(dirnames) + list(filenames):
                path = Path(dirpath) / name
                try:
                    is_link = path.is_symlink()
                except OSError as exc:
                    violations.append(f"{path}（无法检查: {exc}）")
                    continue
                if not is_link:
                    continue
                try:
                    resolved = Path(os.path.realpath(str(path)))
                except (OSError, ValueError) as exc:
                    violations.append(f"{path}（无法解析: {exc}）")
                    continue
                if not _path_is_within(resolved, staging_root):
                    violations.append(f"{path} -> {resolved}")
    except OSError as exc:
        _remove_path(staging)
        raise RuntimeError(f"扫描解压目录符号链接失败: {exc}") from exc
    if violations:
        _remove_path(staging)
        detail = "; ".join(violations[:5])
        raise RuntimeError(
            f"检测到不安全的符号链接（symlink）逃逸解压目录: {detail}"
        )


def _extract_zip(zip_path: Path, staging: Path, *, timeout: float) -> None:
    try:
        # 两条解压路径共用同一份严格校验，绝不因不安全 symlink 降级绕过。
        _validate_zip_members(zip_path)
        if os.name == "nt":
            with zipfile.ZipFile(zip_path) as archive:
                archive.extractall(staging)
        elif _zip_unix_attrs_reliable(zip_path) and _extract_zip_with_unzip(
            zip_path, staging, timeout
        ):
            pass
        else:
            _extract_zip_manual(zip_path, staging)
        _verify_staging_symlinks(staging)
    except Exception:
        _remove_path(staging)
        raise


def _remove_path(path: Path) -> None:
    try:
        if path.is_symlink() or path.is_file():
            path.unlink(missing_ok=True)
            return
        if not path.exists():
            return
        for root, dirs, files in os.walk(path):
            for name in dirs:
                child = Path(root) / name
                if not child.is_symlink():
                    try:
                        os.chmod(child, 0o700)
                    except OSError:
                        pass
            for name in files:
                child = Path(root) / name
                if not child.is_symlink():
                    try:
                        os.chmod(child, 0o600)
                    except OSError:
                        pass
        try:
            os.chmod(path, 0o700)
        except OSError:
            pass
        shutil.rmtree(path, ignore_errors=True)
    except OSError:
        pass


def _write_meta(meta_path: Path, payload: dict[str, Any]) -> None:
    meta_path.parent.mkdir(parents=True, exist_ok=True)
    temp_path = meta_path.with_name(
        f"{meta_path.name}.tmp.{os.getpid()}.{uuid.uuid4().hex}"
    )
    try:
        data = json.dumps(payload, ensure_ascii=False, indent=2).encode("utf-8")
        with open(temp_path, "wb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temp_path, meta_path)
    finally:
        try:
            if temp_path.exists():
                temp_path.unlink()
        except OSError:
            pass


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _ensure_result(
    *,
    ok: bool,
    installed: bool,
    version: str = "",
    platform_name: str = "",
    binary_path: str = "",
    root_dir: str = "",
    error: str = "",
) -> dict[str, Any]:
    return {
        "ok": bool(ok),
        "installed": bool(installed),
        "version": str(version or ""),
        "platform": str(platform_name or ""),
        "binary_path": str(binary_path or ""),
        "root_dir": str(root_dir or ""),
        "error": str(error or ""),
    }


def _async_payload(
    *,
    root: Path,
    platform_name: str,
    installed_info: dict[str, Any] | None,
    state: dict[str, Any],
    ok: bool,
    error: str = "",
) -> dict[str, Any]:
    info = installed_info or {}
    return {
        "ok": bool(ok),
        "installed": bool(info.get("installed", False)),
        "installing": bool(state.get("installing", False)),
        "stage": str(state.get("stage", "")),
        "percent": int(state.get("percent", 0)),
        "downloaded_mb": float(state.get("downloaded_mb", 0.0)),
        "total_mb": float(state.get("total_mb", 0.0)),
        "version": str(info.get("version", "")),
        "platform": str(info.get("platform", platform_name)),
        "binary_path": str(info.get("binary_path", "")),
        "root_dir": str(info.get("root_dir", str(root))),
        "error": str(error or state.get("error", "")),
    }


def _safe_version_component(version: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9._+-]", "_", version or "").strip(".")
    return cleaned or "unknown"


def _version_dir_name_from_rel_dir(rel_dir: str) -> str:
    """从 meta 的 rel_dir 中提取 versions/ 下的目录名；同时兼容 POSIX 与 Windows 分隔符。"""
    if not isinstance(rel_dir, str):
        return ""
    parts = [
        part
        for part in rel_dir.strip().replace("\\", "/").split("/")
        if part not in ("", ".")
    ]
    if len(parts) == 2 and parts[0] == _VERSIONS_DIRNAME and parts[1] not in (".", ".."):
        return parts[1]
    return ""


def _cleanup_unused_installs(
    root: Path, active_rel_dir: str, *, previous_rel_dir: str = ""
) -> None:
    """发布成功后清理过期版本目录与残留临时目录；失败不影响已发布版本。

    - 只按 versions/ 下的目录名（并辅以规范化解析路径）判断保留项，避免 Windows
      反斜杠与 POSIX 斜杠混用导致误删刚刚发布的新版本目录。
    - 保留当前活跃版本与最近一代旧版本目录，避免升级瞬间误删并发读者仍持有的可执行文件。
    """
    active_name = _version_dir_name_from_rel_dir(active_rel_dir)
    previous_name = _version_dir_name_from_rel_dir(previous_rel_dir)
    versions_dir = root / _VERSIONS_DIRNAME
    try:
        entries = list(versions_dir.iterdir())
    except Exception:
        entries = []
    keep_names: set[str] = {name for name in (active_name, previous_name) if name}
    if active_name:
        if not previous_name:
            # 没有明确的上一代 rel_dir 时，保留最近修改的一个其它版本目录作为上一代。
            newest: Path | None = None
            newest_mtime = -1
            for entry in entries:
                if entry.name == active_name:
                    continue
                try:
                    mtime = entry.stat().st_mtime_ns
                except OSError:
                    continue
                if mtime > newest_mtime:
                    newest = entry
                    newest_mtime = mtime
            if newest is not None:
                keep_names.add(newest.name)
        active_resolved: Path | None = None
        try:
            active_resolved = Path(versions_dir / active_name).resolve()
        except OSError:
            active_resolved = None
        for entry in entries:
            if entry.name in keep_names:
                continue
            # 规范化路径双重保护：即便 rel_dir 分隔符或大小写有差异，也绝不删当前版本目录。
            if active_resolved is not None:
                try:
                    if Path(entry).resolve() == active_resolved:
                        continue
                except OSError:
                    pass
            try:
                _remove_path(entry)
            except Exception:
                pass
    active_norm = active_rel_dir.strip().replace("\\", "/").strip("/")
    if active_norm != "current":
        legacy_current = root / "current"
        try:
            if legacy_current.exists() or legacy_current.is_symlink():
                _remove_path(legacy_current)
        except Exception:
            pass
    for pattern in (".staging-*", ".tmp-*", ".backup-*", ".failed-*"):
        try:
            leftovers = list(root.glob(pattern))
        except Exception:
            leftovers = []
        for path in leftovers:
            try:
                _remove_path(path)
            except Exception:
                pass


def _install_under_lock(
    db_path: Path,
    *,
    progress_cb: Callable[[dict[str, Any]], None] | None,
    timeout: float,
    force: bool = False,
) -> dict[str, Any]:
    """在持有进程内线程锁与跨进程文件锁的前提下完成一次安装。"""
    root = get_cft_root(db_path)
    try:
        platform_name = current_cft_platform()
    except Exception as exc:
        error = f"不支持的平台: {exc}"
        _update_state(
            progress_cb,
            installing=False,
            stage="error",
            percent=0,
            downloaded_mb=0.0,
            total_mb=0.0,
            error=error,
        )
        return _ensure_result(
            ok=False,
            installed=False,
            platform_name="",
            root_dir=str(root),
            error=error,
        )

    # 拿到锁后、下载前再次复检，避免其他进程/线程刚完成安装后重复下载。
    existing = find_installed_cft(db_path)
    if existing["installed"] and not force:
        _update_state(progress_cb, installing=False, stage="done", percent=100, error="")
        return _ensure_result(
            ok=True,
            installed=True,
            version=existing["version"],
            platform_name=existing["platform"],
            binary_path=existing["binary_path"],
            root_dir=existing["root_dir"],
            error="",
        )

    tmp_zip: Path | None = None
    staging: Path | None = None
    version_dir: Path | None = None
    published = False
    try:
        root.mkdir(parents=True, exist_ok=True)
        _update_state(
            progress_cb,
            installing=True,
            stage="fetching_meta",
            percent=0,
            downloaded_mb=0.0,
            total_mb=0.0,
            error="",
        )
        metadata_url = (os.environ.get("MIAO_CFT_METADATA_URL") or "").strip() or DEFAULT_METADATA_URL
        version, download_url = _resolve_download(metadata_url, platform_name, timeout)

        _update_state(
            progress_cb,
            installing=True,
            stage="downloading",
            percent=0,
            downloaded_mb=0.0,
            total_mb=0.0,
            error="",
        )
        tmp_zip = root / f".tmp-{uuid.uuid4().hex}.zip"
        _download_file(download_url, tmp_zip, timeout=timeout, progress_cb=progress_cb)

        _validate_zip_members(tmp_zip)
        _update_state(progress_cb, installing=True, stage="extracting", percent=100, error="")
        staging = root / f".staging-{uuid.uuid4().hex}"
        staging.mkdir(parents=True, exist_ok=False)
        _extract_zip(tmp_zip, staging, timeout=timeout)
        rel_binary = _find_binary_rel(staging, platform_name)
        if rel_binary is None:
            raise RuntimeError("解压后未找到当前平台可执行的 Chrome for Testing")
        if not _is_executable_file(staging / rel_binary, platform_name):
            raise RuntimeError("解压后的 Chrome for Testing 缺少可执行权限")

        # 不可变版本目录：staging 解压产物整体改名进入 versions/<version>-<platform>-<uuid>/。
        versions_dir = root / _VERSIONS_DIRNAME
        versions_dir.mkdir(parents=True, exist_ok=True)
        version_dir_name = (
            f"{_safe_version_component(version)}-{platform_name}-{uuid.uuid4().hex}"
        )
        version_dir = versions_dir / version_dir_name
        os.replace(staging, version_dir)
        staging = None
        final_binary = version_dir / rel_binary
        if not _is_executable_file(final_binary, platform_name):
            raise RuntimeError("发布前校验失败：版本目录内缺少可执行文件")
        rel_dir = f"{_VERSIONS_DIRNAME}/{version_dir_name}"
        executable_rel = rel_binary.as_posix()
        binary_path = str(final_binary)

        # 记录上一代版本目录：发布后保留它，保护仍持有旧可执行路径的并发读者。
        previous_rel_dir = ""
        try:
            previous_meta = json.loads(
                (root / _META_FILENAME).read_text(encoding="utf-8")
            )
            if isinstance(previous_meta, dict):
                previous_rel_dir = str(previous_meta.get("rel_dir") or "")
        except (OSError, ValueError):
            previous_rel_dir = ""

        # 单一原子指针发布：cft-meta.json 写入临时文件 + fsync + os.replace。
        _write_meta(
            root / _META_FILENAME,
            {
                "version": version,
                "platform": platform_name,
                "rel_dir": rel_dir,
                "executable_rel": executable_rel,
                "installed_at": _now_iso(),
            },
        )
        published = True
        try:
            _cleanup_unused_installs(
                root, rel_dir, previous_rel_dir=previous_rel_dir
            )
        except Exception:
            # 清理旧目录失败不影响已发布的新版本。
            pass
        _update_state(progress_cb, installing=False, stage="done", percent=100, error="")
        return _ensure_result(
            ok=True,
            installed=True,
            version=version,
            platform_name=platform_name,
            binary_path=binary_path,
            root_dir=str(root),
            error="",
        )
    except Exception as exc:
        error = str(exc) or exc.__class__.__name__
        # 尚未发布时只清理新版本目录，原有 cft-meta.json 与旧版本目录完全不受影响。
        if not published and version_dir is not None:
            try:
                _remove_path(version_dir)
            except Exception:
                pass
        if not published:
            try:
                (root / _VERSIONS_DIRNAME).rmdir()
            except OSError:
                pass
        _update_state(progress_cb, installing=False, stage="error", error=error)
        return _ensure_result(
            ok=False,
            installed=False,
            version="",
            platform_name=platform_name,
            binary_path="",
            root_dir=str(root),
            error=error,
        )
    finally:
        if tmp_zip is not None:
            _remove_path(tmp_zip)
        if staging is not None:
            _remove_path(staging)
        if not published and version_dir is not None:
            try:
                _remove_path(version_dir)
            except Exception:
                pass


def ensure_cft_installed(
    db_path: Path = DEFAULT_DB,
    *,
    progress_cb: Callable[[dict[str, Any]], None] | None = None,
    timeout: int = 300,
    force: bool = False,
) -> dict[str, Any]:
    """确保当前平台的 Chrome for Testing 已安装；必要时下载并原子落地。"""
    root = get_cft_root(db_path)
    if not force:
        try:
            existing = find_installed_cft(db_path)
        except Exception:
            existing = {"installed": False}
        if existing.get("installed"):
            _update_state(progress_cb, installing=False, stage="done", percent=100, error="")
            return _ensure_result(
                ok=True,
                installed=True,
                version=existing.get("version", ""),
                platform_name=existing.get("platform", ""),
                binary_path=existing.get("binary_path", ""),
                root_dir=existing.get("root_dir", str(root)),
                error="",
            )
    try:
        with _install_lock(root):
            return _install_under_lock(
                db_path,
                progress_cb=progress_cb,
                timeout=timeout,
                force=force,
            )
    except Exception as exc:
        error = str(exc) or exc.__class__.__name__
        _update_state(progress_cb, installing=False, stage="error", error=error)
        return _ensure_result(
            ok=False,
            installed=False,
            platform_name="",
            root_dir=str(root),
            error=error,
        )


def _async_install_worker(db_path: Path) -> None:
    try:
        result = ensure_cft_installed(db_path)
        with _STATE_LOCK:
            still_installing = bool(_INSTALL_STATE.get("installing"))
        if still_installing:
            # 兜底：ensure_cft_installed 被替换或未更新状态时也不要永远卡在 installing。
            installed = find_installed_cft(db_path)
            if installed.get("installed"):
                _update_state(None, installing=False, stage="done", percent=100, error="")
            else:
                error = ""
                if isinstance(result, dict):
                    error = str(result.get("error") or "")
                _update_state(
                    None,
                    installing=False,
                    stage="error",
                    error=error or "后台安装未完成",
                )
    except BaseException as exc:  # pragma: no cover - 防御线程未捕获异常
        _update_state(
            None,
            installing=False,
            stage="error",
            error=str(exc) or exc.__class__.__name__,
        )


def start_install_async(db_path: Path = DEFAULT_DB) -> dict[str, Any]:
    """启动后台 daemon 线程安装 CfT；重复调用复用同一次安装。"""
    global _INSTALL_THREAD
    root = get_cft_root(db_path)
    try:
        platform_name = current_cft_platform()
    except Exception as exc:
        error = f"不支持的平台: {exc}"
        state = _update_state(
            None,
            installing=False,
            stage="error",
            percent=0,
            downloaded_mb=0.0,
            total_mb=0.0,
            error=error,
        )
        return _async_payload(
            root=root,
            platform_name="",
            installed_info=None,
            state=state,
            ok=False,
            error=error,
        )

    try:
        installed = find_installed_cft(db_path)
    except Exception:
        installed = {"installed": False}
    if installed.get("installed"):
        state = _update_state(None, installing=False, stage="done", percent=100, error="")
        return _async_payload(
            root=root,
            platform_name=platform_name,
            installed_info=installed,
            state=state,
            ok=True,
        )

    start_thread = False
    with _STATE_LOCK:
        if _INSTALL_STATE.get("installing"):
            snapshot = _snapshot_locked()
        else:
            _INSTALL_STATE.update(
                installing=True,
                stage="fetching_meta",
                percent=0,
                downloaded_mb=0.0,
                total_mb=0.0,
                error="",
            )
            snapshot = _snapshot_locked()
            start_thread = True
    if not start_thread:
        return _async_payload(
            root=root,
            platform_name=platform_name,
            installed_info=None,
            state=snapshot,
            ok=True,
        )

    thread = threading.Thread(
        target=_async_install_worker,
        args=(db_path,),
        name="cft-install",
        daemon=True,
    )
    try:
        thread.start()
    except Exception as exc:
        error = str(exc) or exc.__class__.__name__
        state = _update_state(None, installing=False, stage="error", error=error)
        return _async_payload(
            root=root,
            platform_name=platform_name,
            installed_info=None,
            state=state,
            ok=False,
            error=error,
        )
    _INSTALL_THREAD = thread
    return _async_payload(
        root=root,
        platform_name=platform_name,
        installed_info=None,
        state=snapshot,
        ok=True,
    )
