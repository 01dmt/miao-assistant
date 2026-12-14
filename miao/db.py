"""SQLite connections and startup journal policy."""
from __future__ import annotations

from contextlib import closing, contextmanager
from pathlib import Path
import os
import sqlite3
import time
from typing import Iterator


def open_read_connection(db_path: Path | str, *, row_factory=None) -> sqlite3.Connection:
    path = Path(db_path).expanduser().resolve()
    conn = sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=2)
    conn.row_factory = row_factory
    return conn


@contextmanager
def read_connection(db_path: Path | str, *, row_factory=None) -> Iterator[sqlite3.Connection]:
    with closing(open_read_connection(db_path, row_factory=row_factory)) as conn:
        yield conn


@contextmanager
def write_connection(
    db_path: Path | str, *, background: bool = False, row_factory=None,
) -> Iterator[sqlite3.Connection]:
    target = db_path if db_path == ":memory:" else Path(db_path).expanduser().resolve()
    with closing(sqlite3.connect(target, timeout=5 if background else 2)) as conn:
        conn.row_factory = row_factory
        if conn.execute("PRAGMA journal_mode").fetchone()[0] == "wal" and not _wal_compatible(local_storage_confirmed(db_path)):
            raise RuntimeError("写入 WAL 数据库需要同宿主本地存储和包含 WAL-reset 修复的 SQLite。")
        with conn:
            yield conn


def local_storage_confirmed(db_path: Path | str) -> bool:
    attested = Path(os.environ.get("MIAO_SQLITE_LOCAL_STORAGE", "")).expanduser()
    if not attested.is_absolute() or str(attested).startswith(("\\\\", "//")):
        return False
    return attested.resolve() == Path(db_path).expanduser().resolve()


def _wal_compatible(local_storage: bool) -> bool:
    return local_storage and wal_reset_fixed(sqlite3.sqlite_version_info)


@contextmanager
def immediate_transaction(conn: sqlite3.Connection) -> Iterator[None]:
    """Retry only lock contention acquiring a transaction, before any SQL writes."""
    timeout_ms = conn.execute("PRAGMA busy_timeout").fetchone()[0]
    deadline = time.monotonic() + timeout_ms / 1000
    try:
        while True:
            remaining_ms = int(max(0, deadline - time.monotonic()) * 1000)
            conn.execute(f"PRAGMA busy_timeout={min(remaining_ms, 250)}")
            try:
                conn.execute("BEGIN IMMEDIATE")
                break
            except sqlite3.OperationalError as exc:
                code = getattr(exc, "sqlite_errorcode", None)
                busy = code & 0xff == sqlite3.SQLITE_BUSY if code is not None else str(exc) == "database is locked"
                if not busy or conn.in_transaction or time.monotonic() >= deadline:
                    raise
    finally:
        conn.execute(f"PRAGMA busy_timeout={timeout_ms}")
    with conn:
        yield


def wal_reset_fixed(version: tuple[int, ...]) -> bool:
    # For a distro backport the operator must verify the linked SQLite build and
    # pin the attestation to that exact runtime version (see PROJECT.md).
    attestation = os.environ.get("MIAO_SQLITE_WAL_RESET_BACKPORT", "")
    return (
        version >= (3, 51, 3)
        or (3, 50, 7) <= version < (3, 51)
        or (3, 44, 6) <= version < (3, 45)
        or attestation == ".".join(map(str, version))
    )


def initialize_journal(conn: sqlite3.Connection, *, local_storage: bool) -> str:
    """Verify startup journal policy with no transaction open."""
    current = conn.execute("PRAGMA journal_mode").fetchone()[0].lower()
    compatible = _wal_compatible(local_storage)
    if current == "wal" and not compatible:
        raise RuntimeError("该数据库已使用 WAL。请确认同宿主本地存储并使用包含 WAL-reset 修复的 SQLite 后启动。")
    if compatible and current != "wal":
        selected = conn.execute("PRAGMA journal_mode=WAL").fetchone()[0].lower()
        verified = conn.execute("PRAGMA journal_mode").fetchone()[0].lower()
        if selected != "wal" or verified != "wal":
            raise RuntimeError(f"SQLite 无法启用 WAL（当前模式 {verified}）")
        return verified
    return current
