"""Non-blocking collection leases keyed by canonical database path."""
from __future__ import annotations

from contextlib import contextmanager
import errno
from datetime import datetime
from functools import wraps
import os
from pathlib import Path
import threading
from typing import BinaryIO, Iterator

from .config import CN, DEFAULT_DB
from .db import immediate_transaction, read_connection, write_connection


class CollectionBusy(RuntimeError):
    def __init__(self) -> None:
        super().__init__("该数据库已有采集或会话操作正在运行，请稍候。")


def collection_lock_path(db_path: Path | str) -> Path:
    path = Path(db_path).expanduser().resolve()
    return path.with_name(path.name + ".collection.lock")


class CollectionLease:
    """A lease may be passed to a worker, which closes it after use."""

    def __init__(self, path: Path, handle: BinaryIO) -> None:
        self.path = path
        self._handle = handle
        self._scope = threading.Lock()

    def close(self) -> None:
        self._handle.close()

    @property
    def closed(self) -> bool:
        return self._handle.closed


def try_acquire_collection_lock(db_path: Path | str) -> CollectionLease | None:
    return try_acquire_file_lock(collection_lock_path(db_path))


def try_acquire_file_lock(path: Path) -> CollectionLease | None:
    """Hold a specific OS lock file until the returned lease is closed."""
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    handle = open(path, "a+b", opener=lambda name, flags: os.open(name, flags, 0o600))
    try:
        if os.name == "nt":
            import msvcrt

            handle.seek(0)
            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl

            fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BaseException as exc:
        handle.close()
        if isinstance(exc, OSError) and exc.errno in (errno.EACCES, errno.EAGAIN, errno.EDEADLK):
            return None
        raise
    return CollectionLease(path, handle)


def collection_is_busy(db_path: Path | str) -> bool:
    """Probe the kernel lock without changing collection or database state."""
    if not collection_lock_path(db_path).exists():
        return False
    lease = try_acquire_collection_lock(db_path)
    if lease is None:
        return True
    lease.close()
    return False


INTERRUPTED_RUN = "上一次采集进程在持锁期间中断，运行未完成"


def recover_interrupted_runs(db_path: Path | str, *, run_id: str | None = None) -> None:
    """Recover running rows while the caller owns the collection lease."""
    path = collection_lock_path(db_path)
    lease = getattr(_chain, "leases", {}).get(path)
    if lease is None or lease.closed:
        raise RuntimeError("Recovery requires the database collection lease")
    db_path = Path(db_path).expanduser().resolve()
    if not db_path.is_file():
        return
    with read_connection(db_path) as conn:
        if not conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='sync_runs'").fetchone():
            return
        if not conn.execute("SELECT 1 FROM sync_runs WHERE status='running' LIMIT 1").fetchone():
            return
    query = "UPDATE sync_runs SET status='error', finished_at=?, summary=?, log_text=log_text || ? WHERE status='running'"
    reason = INTERRUPTED_RUN if run_id is None else "本次采集异常退出，运行未完成"
    params = (datetime.now(CN).isoformat(timespec="seconds"), reason, "\n" + reason)
    if run_id is not None:
        query += " AND run_id=?"
        params += (run_id,)
    with write_connection(db_path, background=True) as conn, immediate_transaction(conn):
        conn.execute(query, params)


_chain = threading.local()


@contextmanager
def use_collection_lease(lease: CollectionLease) -> Iterator[None]:
    """Make an acquired lease available to nested calls on this thread."""
    if lease.closed:
        raise RuntimeError("Collection lease has been closed")
    leases = getattr(_chain, "leases", {})
    if not lease._scope.acquire(blocking=False):
        raise RuntimeError("Collection lease already active")
    try:
        _chain.leases = {**leases, lease.path: lease}
        try:
            yield
        finally:
            _chain.leases = leases
    finally:
        lease._scope.release()


@contextmanager
def collection_lock(db_path: Path | str) -> Iterator[CollectionLease]:
    path = collection_lock_path(db_path)
    active = getattr(_chain, "leases", {}).get(path)
    if active is not None and not active.closed:
        yield active
        return
    lease = try_acquire_collection_lock(db_path)
    if lease is None:
        raise CollectionBusy()
    try:
        with use_collection_lease(lease):
            recover_interrupted_runs(db_path)
            yield lease
    finally:
        lease.close()


def session_operation(func=None, *, method: bool = False):
    """Keep session mutations under the same lease as collection."""
    if func is None:
        return lambda wrapped: session_operation(wrapped, method=method)

    @wraps(func)
    def locked(*args, **kwargs):
        index = int(method)
        db_path = args[index] if len(args) > index else kwargs.get("db_path", DEFAULT_DB)
        with collection_lock(db_path):
            return func(*args, **kwargs)

    return locked
