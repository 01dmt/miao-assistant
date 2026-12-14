"""miao.backup 在线热备的离线单元测试（v1.0.38 PR-B）。

全部在临时目录里跑，不触碰真实 ``data/`` 库，不需要网络。
覆盖：正常热备与校验、并发写入下热备、同日去重、备份锁、保留与滚动清理、
采集忙延后与错过窗口、目标目录不可写、环境变量开关、回调注入。
"""

from __future__ import annotations

import os
import sqlite3
import stat
import sys
import threading
import unittest
from datetime import date, datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import mock
from urllib.parse import quote

from miao import backup, db, server
from miao.config import CN
from miao.schema import ensure_miao_schema

#: 窗口内的固定时刻（北京时间 2026-12-14 00:30，周一）
IN_WINDOW = datetime(2026, 12, 14, 0, 30, tzinfo=CN)
TODAY = date(2026, 12, 14)

POSIX_ONLY = unittest.skipIf(sys.platform == "win32", "POSIX 权限位在 Windows 上不适用")


def _ro_connect(path: Path) -> sqlite3.Connection:
    """测试用的只读连接回调（模拟后续 miao/db.py 的接入点）。"""
    uri = "file:" + quote(Path(path).as_posix(), safe="/") + "?mode=ro"
    return sqlite3.connect(uri, uri=True, timeout=10.0)


class BackupTestBase(unittest.TestCase):
    def setUp(self) -> None:
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.data_dir = self.root / "data"
        self.data_dir.mkdir()
        self.db_path = self.data_dir / "miao.sqlite3"
        self.backup_dir = self.data_dir / "backups"
        self.logs: list[str] = []
        self._seed_database()

    # ------------------------------------------------------------------ 夹具
    def _seed_database(self, rows: int = 3) -> None:
        with sqlite3.connect(self.db_path) as conn:
            ensure_miao_schema(conn)
            with conn:
                conn.executemany(
                    "INSERT INTO watched_items(shop, item_id, alias, title, pict_url, enabled, added_at)"
                    " VALUES ('测试店', ?, ?, ?, '', 1, '2026-12-01T00:00:00+08:00')",
                    ((f"10{i}", f"备注{i}", f"商品{i}") for i in range(rows)),
                )
                conn.execute(
                    "INSERT INTO miao_settings(key, value_json, updated_at)"
                    " VALUES ('seed', '{\"n\": 1}', '2026-12-01T00:00:00+08:00')"
                    " ON CONFLICT(key) DO UPDATE SET value_json = excluded.value_json"
                )
                conn.execute("CREATE TABLE IF NOT EXISTS events(id INTEGER PRIMARY KEY AUTOINCREMENT, payload TEXT)")

    def _logger(self, line: str) -> None:
        self.logs.append(line)

    def _run(self, **kwargs):
        params = {"now": IN_WINDOW, "backup_dir": self.backup_dir, "logger": self._logger}
        params.update(kwargs)
        return backup.run_backup_once(self.db_path, **params)

    def _backup_files(self) -> list[str]:
        if not self.backup_dir.is_dir():
            return []
        return sorted(p.name for p in self.backup_dir.iterdir() if p.is_file())

    def _temp_files(self) -> list[str]:
        return [name for name in self._backup_files() if name.startswith(backup.TEMP_PREFIX)]

    def _fabricate(self, days: list[date]) -> None:
        self.backup_dir.mkdir(parents=True, exist_ok=True)
        for day in days:
            (self.backup_dir / backup._filename_for(day)).write_bytes(b"")


class ServerBackupLifecycleTests(BackupTestBase):
    def test_partial_startup_stops_scheduler_and_closes_server(self):
        fake_server = mock.Mock()
        with (
            mock.patch.object(server, "_configure_stdio", return_value=None),
            mock.patch.object(server, "resolve_builtin_hourly_scheduler", return_value=(False, "test")),
            mock.patch.object(server, "ThreadingHTTPServer", return_value=fake_server),
            mock.patch.object(server.sysops, "_KEEP_AWAKE_MGR"),
            mock.patch.object(server.sysops, "restore_keep_awake_on_startup"),
            mock.patch.object(server.browser, "on_server_startup", side_effect=RuntimeError("startup failed")),
            mock.patch.object(server, "collection_is_busy", return_value=True) as busy,
            mock.patch.object(backup, "resolve_backup_enabled", return_value=True),
            mock.patch.object(backup, "start_backup_scheduler", wraps=backup.start_backup_scheduler) as start,
            mock.patch.object(backup.BackupScheduler, "stop", autospec=True,
                              side_effect=backup.BackupScheduler.stop) as stop,
        ):
            with self.assertRaisesRegex(RuntimeError, "startup failed"):
                server.main(["--db", str(self.db_path), "--port", "0"])
            self.assertIs(start.call_args.kwargs["open_ro_conn"], db.open_read_connection)
            self.assertTrue(start.call_args.kwargs["is_busy"]())
            busy.assert_called_with(self.db_path)
            stop.assert_called_once()
            self.assertFalse(stop.call_args.args[0].is_alive())
            fake_server.server_close.assert_called_once()


class HotBackupTests(BackupTestBase):
    def test_backup_once_creates_validated_copy(self) -> None:
        result = self._run()

        self.assertEqual(result["status"], "ok", result)
        target = self.backup_dir / "miao-2026-12-14.sqlite3"
        self.assertTrue(target.exists())
        self.assertEqual(result["backup"], str(target))
        self.assertGreater(result["size_bytes"], 0)
        self.assertEqual(result["check"], "ok")
        self.assertEqual(self._temp_files(), [])

        with sqlite3.connect(target) as copy:
            self.assertEqual(copy.execute("PRAGMA integrity_check").fetchone()[0], "ok")
            self.assertEqual(copy.execute("PRAGMA quick_check").fetchone()[0], "ok")
            for table in ("watched_items", "miao_settings", "events"):
                self.assertEqual(
                    copy.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0],
                    self._source_count(table),
                    f"{table} 行数应与源库一致",
                )

        self.assertTrue(any("result=ok" in line for line in self.logs), self.logs)

    def _source_count(self, table: str) -> int:
        with sqlite3.connect(self.db_path) as conn:
            return conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]

    @POSIX_ONLY
    def test_backup_dir_and_file_permissions(self) -> None:
        self._run()
        self.assertEqual(stat.S_IMODE(os.stat(self.backup_dir).st_mode), 0o700)
        target = self.backup_dir / "miao-2026-12-14.sqlite3"
        self.assertEqual(stat.S_IMODE(os.stat(target).st_mode), 0o600)

    def test_backup_while_source_is_written(self) -> None:
        stop = threading.Event()
        written = {"rows": 0}

        def writer() -> None:
            conn = sqlite3.connect(self.db_path, timeout=10)
            try:
                while not stop.is_set():
                    conn.execute("INSERT INTO events(payload) VALUES ('live')")
                    conn.commit()
                    written["rows"] += 1
            finally:
                conn.close()

        thread = threading.Thread(target=writer, name="test-writer", daemon=True)
        thread.start()
        try:
            result = self._run()
        finally:
            stop.set()
            thread.join(timeout=10)

        self.assertEqual(result["status"], "ok", result)
        self.assertGreater(written["rows"], 0, "写入线程应确实在写库")
        target = self.backup_dir / "miao-2026-12-14.sqlite3"
        with sqlite3.connect(target) as copy:
            self.assertEqual(copy.execute("PRAGMA integrity_check").fetchone()[0], "ok")
            copied = copy.execute("SELECT COUNT(*) FROM events").fetchone()[0]
        self.assertLessEqual(copied, self._source_count("events"))
        self.assertGreaterEqual(copied, 0)

    def test_backup_of_wal_database_with_open_writer(self) -> None:
        """生产库若在 WAL 模式，只读热备同样要成功且拿到完整数据。"""
        writer = sqlite3.connect(self.db_path, timeout=10)
        self.addCleanup(writer.close)
        writer.execute("PRAGMA journal_mode=WAL")
        writer.execute("INSERT INTO events(payload) VALUES ('wal')")
        writer.commit()

        result = self._run()

        self.assertEqual(result["status"], "ok", result)
        self.assertTrue(any("readonly=true" in line for line in self.logs), self.logs)
        with sqlite3.connect(self.backup_dir / "miao-2026-12-14.sqlite3") as copy:
            self.assertEqual(copy.execute("PRAGMA integrity_check").fetchone()[0], "ok")
            self.assertGreaterEqual(copy.execute("SELECT COUNT(*) FROM events").fetchone()[0], 1)

    def test_same_day_is_not_backed_up_twice(self) -> None:
        first = self._run()
        self.assertEqual(first["status"], "ok")
        target = self.backup_dir / "miao-2026-12-14.sqlite3"
        stamp = target.stat().st_mtime_ns

        second = self._run()

        self.assertEqual(second["status"], "skipped")
        self.assertEqual(target.stat().st_mtime_ns, stamp, "同日不应重写备份")
        self.assertEqual(len([n for n in self._backup_files() if n.endswith(".sqlite3")]), 1)

    def test_backup_lock_excludes_second_runner(self) -> None:
        self.backup_dir.mkdir(parents=True, exist_ok=True)
        with backup.backup_lock(self.backup_dir) as acquired:
            self.assertTrue(acquired)
            result = self._run()
        self.assertEqual(result["status"], "locked")
        self.assertEqual([n for n in self._backup_files() if n.endswith(".sqlite3")], [])

    def test_open_ro_conn_callback_is_used(self) -> None:
        calls: list[Path] = []

        def opener(path: Path) -> sqlite3.Connection:
            calls.append(Path(path))
            return _ro_connect(path)

        result = self._run(open_ro_conn=opener)

        self.assertEqual(result["status"], "ok", result)
        self.assertEqual(calls, [self.db_path])

    def test_window_boundaries_and_force(self) -> None:
        cases = [
            (datetime(2026, 12, 14, 0, 19, tzinfo=CN), "outside_window"),
            (datetime(2026, 12, 14, 0, 20, tzinfo=CN), "ok"),
            (datetime(2026, 12, 14, 0, 55, tzinfo=CN), "skipped"),  # 00:20 已生成同日备份
            (datetime(2026, 12, 14, 0, 56, tzinfo=CN), "outside_window"),
        ]
        for moment, expected in cases:
            with self.subTest(at=moment.strftime("%H:%M")):
                self.assertEqual(self._run(now=moment)["status"], expected)

        forced = self._run(now=datetime(2026, 12, 15, 14, 0, tzinfo=CN), force=True)
        self.assertEqual(forced["status"], "ok")
        self.assertTrue((self.backup_dir / "miao-2026-12-15.sqlite3").exists())

    def test_busy_callback_defers_backup(self) -> None:
        result = self._run(is_busy=lambda: True)
        self.assertEqual(result["status"], "busy")
        self.assertEqual([n for n in self._backup_files() if n.endswith(".sqlite3")], [])
        self.assertTrue(any("result=busy" in line for line in self.logs))

    def test_busy_callback_error_is_treated_as_busy(self) -> None:
        def boom() -> bool:
            raise RuntimeError("采集状态读取失败")

        self.assertEqual(self._run(is_busy=boom)["status"], "busy")


class FailureIsolationTests(BackupTestBase):
    def test_missing_source_keeps_old_backups_and_does_not_raise(self) -> None:
        old = self.backup_dir / "miao-2026-12-13.sqlite3"
        self._fabricate([TODAY - timedelta(days=1)])

        result = backup.run_backup_once(
            self.data_dir / "does-not-exist.sqlite3", now=IN_WINDOW, backup_dir=self.backup_dir, logger=self._logger
        )

        self.assertEqual(result["status"], "error")
        self.assertTrue(old.exists(), "失败时必须保留旧备份")
        self.assertEqual(self._temp_files(), [])
        self.assertTrue(any("result=error" in line for line in self.logs), self.logs)

    def test_check_failure_keeps_old_backups(self) -> None:
        self._fabricate([TODAY - timedelta(days=1)])
        with mock.patch.object(backup, "hot_backup", side_effect=backup.BackupError("quick_check 未通过")):
            result = self._run()

        self.assertEqual(result["status"], "error")
        self.assertIn("quick_check", result["error"])
        self.assertTrue((self.backup_dir / "miao-2026-12-13.sqlite3").exists())
        self.assertFalse((self.backup_dir / "miao-2026-12-14.sqlite3").exists())
        self.assertEqual(self._temp_files(), [])

    @POSIX_ONLY
    def test_unwritable_backup_dir_keeps_old_backup(self) -> None:
        old = self.backup_dir / "miao-2026-12-13.sqlite3"
        self._fabricate([TODAY - timedelta(days=1)])
        os.chmod(self.backup_dir, 0o500)
        self.addCleanup(os.chmod, self.backup_dir, 0o700)

        result = self._run()

        self.assertEqual(result["status"], "error", result)
        self.assertTrue(old.exists(), "目录不可写时旧备份必须保留")
        self.assertFalse((self.backup_dir / "miao-2026-12-14.sqlite3").exists())
        self.assertEqual(self._temp_files(), [])
        self.assertTrue(any("result=error" in line for line in self.logs), self.logs)


class RetentionTests(BackupTestBase):
    def test_plan_retention_pure_function(self) -> None:
        days = [TODAY - timedelta(days=i) for i in range(35)]
        keep = backup.plan_retention(days, TODAY)

        # 最近 14 个自然日全留
        self.assertEqual({d for d in days if (TODAY - d).days < 14}, keep & {d for d in days if (TODAY - d).days < 14})
        # 每个 ISO 周最后一个版本也在保留集合里
        self.assertIn(date(2026, 11, 29), keep)
        self.assertIn(date(2026, 12, 6), keep)
        self.assertNotIn(date(2026, 11, 30), keep)
        self.assertNotIn(date(2026, 11, 28), keep)
        self.assertEqual(len(keep), 15)
        # 重叠日期只算一次（一个日期一个文件，不会重复）
        self.assertEqual(len({backup._filename_for(d) for d in keep}), len(keep))

    def test_apply_retention_keeps_14_days_plus_4_iso_weeks(self) -> None:
        days = [TODAY - timedelta(days=i) for i in range(35)]  # 跨 5 个 ISO 周
        self._fabricate(days)
        (self.backup_dir / "notes.txt").write_text("keep me")
        (self.backup_dir / "other-2026-12-01.sqlite3").write_text("keep me")
        (self.backup_dir / "miao-2026-13-40.sqlite3").write_text("非法日期，别删")
        (self.backup_dir / "miao-2026-12-01.sqlite3.bak").write_text("非本模块命名")
        (self.backup_dir / "miao-2025-01-01.sqlite3").mkdir()  # 目录不是备份文件

        removed = backup.apply_retention(self.backup_dir, today=TODAY, logger=self._logger)

        self.assertEqual(len(removed), 20)
        remaining = {p.name for p in self.backup_dir.iterdir()}
        # 最近 14 天
        for day in days[:14]:
            self.assertIn(backup._filename_for(day), remaining)
        # 第 2、3 个 ISO 周的最后一天（更早的周已超出 4 周窗口）
        self.assertIn("miao-2026-12-06.sqlite3", remaining)
        self.assertIn("miao-2026-11-29.sqlite3", remaining)
        self.assertNotIn("miao-2026-11-30.sqlite3", remaining)
        self.assertNotIn("miao-2026-11-28.sqlite3", remaining)
        self.assertNotIn("miao-2026-11-10.sqlite3", remaining)
        # 无关文件一律不动
        self.assertIn("notes.txt", remaining)
        self.assertIn("other-2026-12-01.sqlite3", remaining)
        self.assertIn("miao-2026-13-40.sqlite3", remaining)
        self.assertIn("miao-2026-12-01.sqlite3.bak", remaining)
        self.assertTrue((self.backup_dir / "miao-2025-01-01.sqlite3").is_dir())
        self.assertEqual(len(backup.list_backups(self.backup_dir)), 15, "保留文件数应为 14 天 + 1 个更早的周末版本")

    def test_retention_runs_only_after_successful_backup(self) -> None:
        old_days = [TODAY - timedelta(days=i) for i in range(1, 35)]
        self._fabricate(old_days)

        result = self._run()

        self.assertEqual(result["status"], "ok", result)
        self.assertGreater(len(result["removed"]), 0)
        remaining = {p.name for p in self.backup_dir.iterdir()}
        self.assertIn("miao-2026-12-14.sqlite3", remaining)   # 本次
        self.assertIn("miao-2026-11-29.sqlite3", remaining)   # 周保留
        self.assertNotIn("miao-2026-11-15.sqlite3", remaining)

    def test_retention_not_applied_when_backup_fails(self) -> None:
        old_days = [TODAY - timedelta(days=i) for i in range(1, 35)]
        self._fabricate(old_days)
        with mock.patch.object(backup, "hot_backup", side_effect=backup.BackupError("boom")):
            result = self._run()

        self.assertEqual(result["status"], "error")
        remaining = {p.name for p in self.backup_dir.iterdir()}
        self.assertIn("miao-2026-11-15.sqlite3", remaining, "失败时不得清理旧备份")
        self.assertEqual(len([n for n in remaining if n.endswith(".sqlite3")]), 34)


class EnableSwitchTests(BackupTestBase):
    def test_resolve_backup_enabled_defaults_on(self) -> None:
        self.assertTrue(backup.resolve_backup_enabled({}))
        self.assertTrue(backup.resolve_backup_enabled({"MIAO_ENABLE_BACKUP": "1"}))
        self.assertTrue(backup.resolve_backup_enabled({"MIAO_ENABLE_BACKUP": "yes"}))

    def test_resolve_backup_enabled_disabled_values(self) -> None:
        for raw in ("0", "false", "FALSE", "No", "off", " OFF "):
            with self.subTest(raw=raw):
                self.assertFalse(backup.resolve_backup_enabled({"MIAO_ENABLE_BACKUP": raw}))

    def test_env_disabled_skips_backup(self) -> None:
        with mock.patch.dict(os.environ, {"MIAO_ENABLE_BACKUP": "0"}):
            result = self._run()
        self.assertEqual(result["status"], "disabled")
        self.assertFalse(self.backup_dir.exists(), "关闭时不应创建备份目录")
        self.assertTrue(any("result=disabled" in line for line in self.logs))

    def test_explicit_enabled_flag_wins(self) -> None:
        with mock.patch.dict(os.environ, {"MIAO_ENABLE_BACKUP": "0"}):
            result = self._run(enabled=True)
        self.assertEqual(result["status"], "ok")


class SchedulerTests(BackupTestBase):
    def _drive(self, moments: list[datetime], **kwargs):
        """用注入的时钟把调度循环同步跑完。"""
        clock = {"index": 0}
        stop_event = threading.Event()

        def now() -> datetime:
            return moments[min(clock["index"], len(moments) - 1)]

        def sleep(_seconds: float) -> None:
            clock["index"] += 1
            if clock["index"] >= len(moments):
                stop_event.set()

        scheduler = backup.start_backup_scheduler(
            self.db_path,
            stop_event=stop_event,
            backup_dir=self.backup_dir,
            logger=self._logger,
            poll_seconds=1.0,
            now_fn=now,
            sleep_fn=sleep,
            **kwargs,
        )
        scheduler.thread.join(timeout=15)
        self.assertFalse(scheduler.thread.is_alive(), "调度线程应当已经结束")
        return scheduler

    def test_scheduler_backs_up_once_inside_window(self) -> None:
        moments = [
            datetime(2026, 12, 14, 0, 19, tzinfo=CN),
            datetime(2026, 12, 14, 0, 21, tzinfo=CN),
            datetime(2026, 12, 14, 0, 22, tzinfo=CN),
            datetime(2026, 12, 14, 0, 30, tzinfo=CN),
        ]
        self._drive(moments)

        self.assertEqual([n for n in self._backup_files() if n.endswith(".sqlite3")], ["miao-2026-12-14.sqlite3"])
        self.assertEqual(len([line for line in self.logs if "result=ok" in line]), 1, self.logs)
        self.assertFalse(any("result=missed" in line for line in self.logs), self.logs)

    def test_scheduler_waits_for_idle_then_backs_up(self) -> None:
        busy = {"value": True}

        def is_busy() -> bool:
            if busy["value"]:
                busy["value"] = False  # 只忙第一次，之后空闲
                return True
            return False

        moments = [
            datetime(2026, 12, 14, 0, 25, tzinfo=CN),
            datetime(2026, 12, 14, 0, 30, tzinfo=CN),
        ]
        self._drive(moments, is_busy=is_busy)

        self.assertTrue(any("result=busy" in line for line in self.logs), self.logs)
        self.assertTrue((self.backup_dir / "miao-2026-12-14.sqlite3").exists())

    def test_scheduler_logs_missed_when_window_passes_while_busy(self) -> None:
        moments = [
            datetime(2026, 12, 14, 0, 10, tzinfo=CN),
            datetime(2026, 12, 14, 0, 30, tzinfo=CN),
            datetime(2026, 12, 14, 0, 56, tzinfo=CN),
            datetime(2026, 12, 14, 1, 10, tzinfo=CN),
        ]
        self._drive(moments, is_busy=lambda: True)

        missed = [line for line in self.logs if "result=missed" in line]
        self.assertEqual(len(missed), 1, self.logs)
        self.assertIn("reason=busy", missed[0])
        self.assertFalse((self.backup_dir / "miao-2026-12-14.sqlite3").exists())

    def test_scheduler_logs_missed_when_started_after_window(self) -> None:
        moments = [
            datetime(2026, 12, 14, 14, 0, tzinfo=CN),
            datetime(2026, 12, 14, 14, 10, tzinfo=CN),
        ]
        self._drive(moments)

        missed = [line for line in self.logs if "result=missed" in line]
        self.assertEqual(len(missed), 1, self.logs)
        self.assertIn("reason=window_passed", missed[0])

    def test_scheduler_stops_cleanly(self) -> None:
        stop_event = threading.Event()
        scheduler = backup.start_backup_scheduler(
            self.db_path,
            stop_event=stop_event,
            backup_dir=self.backup_dir,
            logger=self._logger,
            poll_seconds=0.05,
        )
        self.addCleanup(scheduler.stop)
        scheduler.stop(timeout=5)
        self.assertFalse(scheduler.thread.is_alive())


if __name__ == "__main__":
    unittest.main()
