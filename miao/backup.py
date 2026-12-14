"""喵助理 SQLite 在线热备（v1.0.38 PR-B）。

目标：不停服务、不影响采集的前提下，每天北京时间 **00:20–00:55** 的空闲时段
对主库做一次在线热备，并按「最近 14 个自然日 + 最近 4 个 ISO 周」滚动清理。

设计要点
--------
- **在线热备**：只读连接源库（``mode=ro``），用标准库 ``sqlite3.Connection.backup()``
  分页复制到同目录临时文件 → ``PRAGMA quick_check`` 校验 → 刷盘 → ``os.replace`` 原子改名。
  采集进程照常读写源库，热备不会拿到半截数据。
- **窗口与空闲**：默认窗口 00:20–00:55；可注入 ``is_busy`` 回调，采集忙则窗口内继续等，
  窗口关闭仍未跑成记 ``missed``，下一个自然日窗口再试。
- **去重**：同自然日已有成功备份文件即跳过，服务重启不会重复备份。
- **互斥**：独立文件锁（``.miao-backup.lock``）防止多进程同时热备。
- **只增不删**：任何失败只清理本次临时文件，旧备份一律保留；异常全部吞掉并记结构化日志，
  绝不把异常抛给主服务。
- **命名**：``miao-YYYY-MM-DD.sqlite3``，只清理符合该规则的文件，其它文件不动。

server.py 后续接入（Wave 2，本 PR 不改 server.py）::

    from miao import backup
    backup_scheduler = backup.start_backup_scheduler(db_path, stop_event=scheduler_stop)
    ...
    backup_scheduler.stop()          # 关服务时

单次手动触发::

    backup.run_backup_once(db_path, force=True)
"""

from __future__ import annotations

import contextlib
import os
import re
import sqlite3
import threading
import time
from dataclasses import dataclass
from datetime import date, datetime, time as dtime, timedelta
from pathlib import Path
from typing import Any, Callable, Iterable, Iterator
from urllib.parse import quote

try:  # POSIX（macOS / Linux / NAS）
    import fcntl
except ImportError:  # pragma: no cover - Windows
    fcntl = None  # type: ignore[assignment]

from .config import CN, DEFAULT_DB

__all__ = [
    "BackupError",
    "BackupScheduler",
    "BACKUP_DIR_NAME",
    "ENV_ENABLE_BACKUP",
    "KEEP_DAYS",
    "KEEP_WEEKS",
    "LOCK_NAME",
    "WINDOW_START",
    "WINDOW_END",
    "apply_retention",
    "backup_lock",
    "hot_backup",
    "list_backups",
    "plan_retention",
    "resolve_backup_dir",
    "resolve_backup_enabled",
    "run_backup_once",
    "start_backup_scheduler",
]

# ---------------------------------------------------------------- 常量

ENV_ENABLE_BACKUP = "MIAO_ENABLE_BACKUP"
DISABLED_VALUES = frozenset({"0", "false", "no", "off"})

BACKUP_DIR_NAME = "backups"
FILE_PREFIX = "miao-"
FILE_SUFFIX = ".sqlite3"
_BACKUP_NAME_RE = re.compile(r"^miao-(\d{4})-(\d{2})-(\d{2})\.sqlite3$")

LOCK_NAME = ".miao-backup.lock"
TEMP_PREFIX = ".miao-backup-"
TEMP_SUFFIX = ".tmp"

WINDOW_START = dtime(0, 20)
WINDOW_END = dtime(0, 55)

KEEP_DAYS = 14
KEEP_WEEKS = 4

#: 分页复制时每批页数，越小对在线库越温和
COPY_PAGES = 256
#: 每批之间的休眠秒数，给采集写入让路
COPY_SLEEP = 0.02
#: 调度线程轮询间隔
POLL_SECONDS = 20.0


class BackupError(RuntimeError):
    """热备过程中的可预期失败（校验未通过等）。"""


# ---------------------------------------------------------------- 基础工具


def _default_logger(line: str) -> None:
    print(line, flush=True)


def _log(logger: Callable[[str], None] | None, **fields: Any) -> str:
    """输出一行结构化日志：``[backup] result=ok day=2026-12-14 ...``。"""
    parts: list[str] = []
    for key, value in fields.items():
        text = "" if value is None else str(value)
        if text == "" or any(ch in text for ch in " \t"):
            text = '"' + text.replace('"', "'") + '"'
        parts.append(f"{key}={text}")
    line = "[backup] " + " ".join(parts)
    (logger or _default_logger)(line)
    return line


def _to_cn(moment: datetime | None) -> datetime:
    """统一成北京时间（naive 输入按北京时间理解）。"""
    if moment is None:
        return datetime.now(CN)
    if moment.tzinfo is None:
        return moment.replace(tzinfo=CN)
    return moment.astimezone(CN)


def _in_window(moment: datetime, window: tuple[dtime, dtime] = (WINDOW_START, WINDOW_END)) -> bool:
    start, end = window
    return start <= moment.time() <= end


def _filename_for(day: date) -> str:
    return f"{FILE_PREFIX}{day.isoformat()}{FILE_SUFFIX}"


def _parse_backup_date(name: str) -> date | None:
    match = _BACKUP_NAME_RE.match(name)
    if not match:
        return None
    try:
        return date(int(match.group(1)), int(match.group(2)), int(match.group(3)))
    except ValueError:
        return None


# ---------------------------------------------------------------- 配置解析


def resolve_backup_enabled(environ: dict[str, str] | None = None) -> bool:
    """备份总开关：默认开启，``MIAO_ENABLE_BACKUP=0/false/no/off`` 关闭（大小写不敏感）。"""
    source = os.environ if environ is None else environ
    raw = source.get(ENV_ENABLE_BACKUP)
    if raw is None:
        return True
    return str(raw).strip().lower() not in DISABLED_VALUES


def resolve_backup_dir(db_path: str | os.PathLike[str] | None = None) -> Path:
    """默认备份目录：源库同级的 ``backups/``（即挂载的 ``data/backups/``）。"""
    source = Path(db_path) if db_path is not None else Path(DEFAULT_DB)
    return source.expanduser().parent / BACKUP_DIR_NAME


def _ensure_backup_dir(path: Path) -> Path:
    """确保备份目录存在；只在本模块新建目录时收紧到 0700，不改动已有目录的权限。"""
    existed = path.is_dir()
    path.mkdir(parents=True, exist_ok=True)
    if not existed:
        try:
            os.chmod(path, 0o700)
        except OSError:  # 只读挂载 / 非 POSIX 文件系统：不致命
            pass
    return path


# ---------------------------------------------------------------- 备份清单与保留策略


def list_backups(backup_dir: str | os.PathLike[str]) -> list[tuple[date, Path]]:
    """列出符合本模块命名规则的备份，按日期升序。"""
    directory = Path(backup_dir)
    try:
        entries = list(directory.iterdir())
    except OSError:
        return []
    found: list[tuple[date, Path]] = []
    for entry in entries:
        if not entry.is_file():
            continue
        day = _parse_backup_date(entry.name)
        if day is not None:
            found.append((day, entry))
    found.sort(key=lambda item: item[0])
    return found


def plan_retention(
    days: Iterable[date],
    today: date,
    *,
    keep_days: int = KEEP_DAYS,
    keep_weeks: int = KEEP_WEEKS,
) -> set[date]:
    """计算需要保留的备份日期集合。

    规则：最近 ``keep_days`` 个自然日（含今天）全部保留；再加上最近 ``keep_weeks``
    个 ISO 周中每周的最后一个版本。重叠的日期只会出现在集合里一次（一个日期只有一个文件）。
    日期在未来的（时钟偏差）也保留，避免误删。
    """
    dates = sorted(set(days))
    keep: set[date] = set()
    oldest_kept = today - timedelta(days=max(keep_days - 1, 0))
    for day in dates:
        if day > today:  # 时钟偏差产生的未来文件，保守保留
            keep.add(day)
        elif day >= oldest_kept:
            keep.add(day)

    if keep_weeks > 0:
        monday = today - timedelta(days=today.weekday())
        for offset in range(keep_weeks):
            week_start = monday - timedelta(days=7 * offset)
            week_end = week_start + timedelta(days=6)
            in_week = [day for day in dates if week_start <= day <= week_end]
            if in_week:
                keep.add(in_week[-1])
    return keep


def apply_retention(
    backup_dir: str | os.PathLike[str],
    *,
    today: date | None = None,
    keep_days: int = KEEP_DAYS,
    keep_weeks: int = KEEP_WEEKS,
    logger: Callable[[str], None] | None = None,
) -> list[Path]:
    """按保留策略删除过期日备，返回被删除的文件列表。只动本模块命名的文件。"""
    directory = Path(backup_dir)
    entries = list_backups(directory)
    if not entries:
        return []
    reference = today or datetime.now(CN).date()
    keep = plan_retention((day for day, _ in entries), reference, keep_days=keep_days, keep_weeks=keep_weeks)
    removed: list[Path] = []
    for day, path in entries:
        if day in keep:
            continue
        try:
            path.unlink()
            removed.append(path)
        except OSError as exc:
            _log(logger, result="retention_warn", path=path, error=f"{type(exc).__name__}: {exc}")
    if removed:
        _log(logger, result="retention", today=reference.isoformat(), removed=len(removed))
    return removed


# ---------------------------------------------------------------- 互斥锁


@contextlib.contextmanager
def backup_lock(backup_dir: str | os.PathLike[str]) -> Iterator[bool]:
    """独立备份锁，跨进程互斥。``yield`` 是否拿到锁。

    拿不到锁文件（例如目录只读）时按"无锁"继续，让后续真实写入失败去报错，
    这样错误信息对用户更有意义。
    """
    lock_path = Path(backup_dir) / LOCK_NAME
    handle: int | None = None
    acquired = False
    exclusive_path: Path | None = None
    try:
        try:
            handle = os.open(str(lock_path), os.O_CREAT | os.O_RDWR, 0o600)
        except OSError:
            yield True
            return

        if fcntl is not None:
            try:
                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
                acquired = True
            except OSError:
                acquired = False
        else:  # pragma: no cover - Windows 兜底
            os.close(handle)
            handle = None
            exclusive_path = lock_path.with_name(LOCK_NAME + ".excl")
            try:
                os.close(os.open(str(exclusive_path), os.O_CREAT | os.O_EXCL | os.O_RDWR, 0o600))
                acquired = True
            except OSError:
                acquired = False
        yield acquired
    finally:
        if handle is not None:
            try:
                if acquired and fcntl is not None:
                    fcntl.flock(handle, fcntl.LOCK_UN)
            except OSError:
                pass
            os.close(handle)
        if exclusive_path is not None:
            try:
                exclusive_path.unlink()
            except OSError:
                pass


# ---------------------------------------------------------------- 在线热备核心


def _open_readonly(db_path: Path) -> sqlite3.Connection:
    uri = "file:" + quote(db_path.as_posix(), safe="/") + "?mode=ro"
    return sqlite3.connect(uri, uri=True, timeout=10.0)


def _fsync(path: Path) -> None:
    fd = os.open(str(path), os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def hot_backup(
    db_path: str | os.PathLike[str],
    target_path: str | os.PathLike[str],
    *,
    open_ro_conn: Callable[[Path], sqlite3.Connection] | None = None,
    pages: int = COPY_PAGES,
    sleep: float = COPY_SLEEP,
) -> dict[str, Any]:
    """把 ``db_path`` 在线复制成 ``target_path`` 并做 ``quick_check`` 校验。

    只写 ``target_path``，不做重命名、不删任何文件。校验不通过抛 :class:`BackupError`。
    """
    source_path = Path(db_path)
    target = Path(target_path)
    if not source_path.exists():
        raise BackupError(f"源数据库不存在：{source_path}")

    src: sqlite3.Connection | None = None
    readonly = True
    try:
        if open_ro_conn is not None:
            src = open_ro_conn(source_path)
        else:
            try:
                src = _open_readonly(source_path)
            except sqlite3.Error:
                # 只读打开失败（个别 WAL 库在 -shm 不可写时会拒绝），退回普通连接，
                # 仍然只用 backup() 读，不写源库。
                readonly = False
                src = sqlite3.connect(str(source_path), timeout=10.0)
        dest = sqlite3.connect(str(target))
        try:
            src.backup(dest, pages=pages, sleep=sleep)
            rows = [str(row[0]) for row in dest.execute("PRAGMA quick_check").fetchall()]
        finally:
            dest.close()
    finally:
        if src is not None:
            try:
                src.close()
            except sqlite3.Error:
                pass

    if not rows or any(value.lower() != "ok" for value in rows):
        raise BackupError("quick_check 未通过：" + "; ".join(rows or ["<empty>"]))
    return {"readonly": readonly, "check": "ok", "target": str(target)}


def run_backup_once(
    db_path: str | os.PathLike[str] | None = None,
    *,
    now: datetime | None = None,
    backup_dir: str | os.PathLike[str] | None = None,
    enabled: bool | None = None,
    is_busy: Callable[[], bool] | None = None,
    open_ro_conn: Callable[[Path], sqlite3.Connection] | None = None,
    logger: Callable[[str], None] | None = None,
    force: bool = False,
    keep_days: int = KEEP_DAYS,
    keep_weeks: int = KEEP_WEEKS,
    window: tuple[dtime, dtime] = (WINDOW_START, WINDOW_END),
) -> dict[str, Any]:
    """执行一次热备，返回结构化结果字典（永不抛异常）。

    status 取值：``ok`` / ``disabled`` / ``outside_window`` / ``busy`` / ``skipped`` /
    ``locked`` / ``error``。``force=True`` 跳过窗口判断（手动触发用）。
    """
    moment = _to_cn(now)
    day = moment.date()
    result: dict[str, Any] = {"status": "error", "day": day.isoformat()}

    try:
        source = Path(db_path) if db_path is not None else Path(DEFAULT_DB)
        is_enabled = resolve_backup_enabled() if enabled is None else bool(enabled)
        if not is_enabled:
            _log(logger, result="disabled", day=day.isoformat(), env=ENV_ENABLE_BACKUP)
            result["status"] = "disabled"
            return result

        if not force and not _in_window(moment, window):
            _log(logger, result="outside_window", day=day.isoformat(), at=moment.strftime("%H:%M:%S"))
            result["status"] = "outside_window"
            return result

        if is_busy is not None:
            try:
                busy = bool(is_busy())
            except Exception:  # 回调自身出错按忙处理，宁可不备也不打断采集
                busy = True
            if busy:
                _log(logger, result="busy", day=day.isoformat(), at=moment.strftime("%H:%M:%S"))
                result["status"] = "busy"
                return result

        directory = Path(backup_dir) if backup_dir is not None else resolve_backup_dir(source)
        _ensure_backup_dir(directory)
        target = directory / _filename_for(day)
        result["backup"] = str(target)

        if target.exists():
            _log(logger, result="skipped", day=day.isoformat(), reason="already_backed_up", path=target)
            result["status"] = "skipped"
            return result

        with backup_lock(directory) as acquired:
            if not acquired:
                _log(logger, result="locked", day=day.isoformat(), path=target)
                result["status"] = "locked"
                return result

            # 拿到锁后再确认一次，避免并发进程刚好写完
            if target.exists():
                _log(logger, result="skipped", day=day.isoformat(), reason="already_backed_up", path=target)
                result["status"] = "skipped"
                return result

            temp_path = directory / f"{TEMP_PREFIX}{day.isoformat()}-{os.getpid()}{TEMP_SUFFIX}"
            started = time.monotonic()
            try:
                if temp_path.exists():
                    temp_path.unlink()
                info = hot_backup(source, temp_path, open_ro_conn=open_ro_conn)
                _fsync(temp_path)
                size_bytes = temp_path.stat().st_size
                try:
                    os.chmod(temp_path, 0o600)
                except OSError:
                    pass
                os.replace(temp_path, target)
                elapsed_ms = int((time.monotonic() - started) * 1000)
                _log(
                    logger,
                    result="ok",
                    day=day.isoformat(),
                    path=target,
                    size=size_bytes,
                    elapsed_ms=elapsed_ms,
                    readonly=str(info.get("readonly", True)).lower(),
                )
                result.update(status="ok", size_bytes=size_bytes, elapsed_ms=elapsed_ms, check=info.get("check"))
            except Exception as exc:
                elapsed_ms = int((time.monotonic() - started) * 1000)
                _cleanup_temp(temp_path, logger)
                _log(
                    logger,
                    result="error",
                    day=day.isoformat(),
                    path=target,
                    elapsed_ms=elapsed_ms,
                    error=f"{type(exc).__name__}: {exc}",
                )
                result.update(status="error", error=f"{type(exc).__name__}: {exc}", elapsed_ms=elapsed_ms)
                return result

        # 只有成功落盘后才滚动清理
        try:
            removed = apply_retention(
                directory, today=day, keep_days=keep_days, keep_weeks=keep_weeks, logger=logger
            )
            result["removed"] = [str(path) for path in removed]
        except Exception as exc:  # 清理失败不影响备份本身
            _log(logger, result="retention_warn", error=f"{type(exc).__name__}: {exc}")
            result["removed"] = []
        return result
    except Exception as exc:  # 兜底：绝不把异常抛给主服务
        _log(logger, result="error", day=day.isoformat(), error=f"{type(exc).__name__}: {exc}")
        result.update(status="error", error=f"{type(exc).__name__}: {exc}")
        return result


def _cleanup_temp(temp_path: Path, logger: Callable[[str], None] | None = None) -> None:
    try:
        if temp_path.exists():
            temp_path.unlink()
    except OSError as exc:
        _log(logger, result="cleanup_warn", path=temp_path, error=f"{type(exc).__name__}: {exc}")


# ---------------------------------------------------------------- 后台调度


@dataclass
class BackupScheduler:
    """后台热备调度句柄：``thread`` 为 daemon 线程，``stop()`` 结束它。"""

    thread: threading.Thread
    stop_event: threading.Event

    def stop(self, timeout: float | None = 5.0) -> None:
        self.stop_event.set()
        if self.thread.is_alive() and self.thread is not threading.current_thread():
            self.thread.join(timeout)

    def is_alive(self) -> bool:
        return self.thread.is_alive()


def _run_scheduler_loop(
    db_path: Path,
    stop_event: threading.Event,
    *,
    is_busy: Callable[[], bool] | None,
    open_ro_conn: Callable[[Path], sqlite3.Connection] | None,
    backup_dir: Path | None,
    logger: Callable[[str], None] | None,
    poll_seconds: float,
    now_fn: Callable[[], datetime],
    sleep_fn: Callable[[float], None],
    keep_days: int,
    keep_weeks: int,
    window: tuple[dtime, dtime],
) -> None:
    """每天在窗口内尝试一次；窗口关闭仍未成功则记 missed，等下一个自然日。"""
    state: dict[date, dict[str, bool]] = {}
    while not stop_event.is_set():
        try:
            moment = _to_cn(now_fn())
            day = moment.date()
            # 清掉过期状态，避免长期运行内存增长
            for stale in [d for d in state if (day - d).days > 1]:
                state.pop(stale, None)
            flags = state.setdefault(day, {"done": False, "seen_open": False, "missed_logged": False})

            if _in_window(moment, window):
                flags["seen_open"] = True
                if not flags["done"]:
                    outcome = run_backup_once(
                        db_path,
                        now=moment,
                        backup_dir=backup_dir,
                        is_busy=is_busy,
                        open_ro_conn=open_ro_conn,
                        logger=logger,
                        keep_days=keep_days,
                        keep_weeks=keep_weeks,
                        window=window,
                    )
                    if outcome.get("status") in {"ok", "skipped", "disabled", "locked", "error"}:
                        flags["done"] = True
            elif moment.time() > window[1] and not flags["done"] and not flags["missed_logged"]:
                _log(
                    logger,
                    result="missed",
                    day=day.isoformat(),
                    reason="busy" if flags["seen_open"] else "window_passed",
                    at=moment.strftime("%H:%M:%S"),
                )
                flags["missed_logged"] = True
        except Exception as exc:  # 调度线程不允许挂掉
            _log(logger, result="scheduler_warn", error=f"{type(exc).__name__}: {exc}")
        try:
            sleep_fn(poll_seconds)
        except Exception:  # pragma: no cover - sleep 回调异常时避免忙转
            stop_event.wait(poll_seconds)


def start_backup_scheduler(
    db_path: str | os.PathLike[str] | None = None,
    *,
    stop_event: threading.Event | None = None,
    is_busy: Callable[[], bool] | None = None,
    open_ro_conn: Callable[[Path], sqlite3.Connection] | None = None,
    backup_dir: str | os.PathLike[str] | None = None,
    logger: Callable[[str], None] | None = None,
    poll_seconds: float = POLL_SECONDS,
    now_fn: Callable[[], datetime] | None = None,
    sleep_fn: Callable[[float], None] | None = None,
    keep_days: int = KEEP_DAYS,
    keep_weeks: int = KEEP_WEEKS,
    window: tuple[dtime, dtime] = (WINDOW_START, WINDOW_END),
    daemon: bool = True,
) -> BackupScheduler:
    """启动后台热备调度线程，返回 :class:`BackupScheduler`。

    ``now_fn`` / ``sleep_fn`` 仅用于测试注入；生产用系统时间与 ``Event.wait``。
    """
    source = Path(db_path) if db_path is not None else Path(DEFAULT_DB)
    event = stop_event if stop_event is not None else threading.Event()
    resolved_dir = Path(backup_dir) if backup_dir is not None else resolve_backup_dir(source)

    def _clock() -> datetime:
        return now_fn() if now_fn is not None else datetime.now(CN)

    def _sleeper(seconds: float) -> None:
        if sleep_fn is not None:
            sleep_fn(seconds)
        else:
            event.wait(seconds)

    thread = threading.Thread(
        target=_run_scheduler_loop,
        name="miao-backup-scheduler",
        daemon=daemon,
        args=(source, event),
        kwargs={
            "is_busy": is_busy,
            "open_ro_conn": open_ro_conn,
            "backup_dir": resolved_dir,
            "logger": logger,
            "poll_seconds": poll_seconds,
            "now_fn": _clock,
            "sleep_fn": _sleeper,
            "keep_days": keep_days,
            "keep_weeks": keep_weeks,
            "window": window,
        },
    )
    thread.start()
    return BackupScheduler(thread=thread, stop_event=event)
