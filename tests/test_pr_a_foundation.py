from contextlib import ExitStack, contextmanager
from datetime import datetime, timedelta
from http.server import HTTPServer
import json
from pathlib import Path
import sqlite3
import subprocess
import sys
from tempfile import TemporaryDirectory
import threading
import time
import unittest
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from miao import auth, collector, db, notify, query, schema, server
from miao.collection_lock import (
    CollectionBusy, collection_is_busy, collection_lock, collection_lock_path, try_acquire_collection_lock,
)
from miao.config import CN


class FoundationTest(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        name = "miao #当日?.sqlite" if sys.platform != "win32" else "miao.sqlite"
        self.path = Path(directory.name).resolve() / name
        with db.write_connection(self.path) as conn:
            schema.ensure_miao_schema(conn)
        stack = ExitStack()
        self.addCleanup(stack.close)
        self.hourly_notice = stack.enter_context(patch.object(notify, "notify_hourly_sync_result"))
        self.daily_notice = stack.enter_context(patch.object(notify, "notify_daily_ready"))
        self.hourly_notice.return_value = {"skipped": True}
        self.daily_notice.return_value = None

    def add_watch(self, shop, item):
        with db.write_connection(self.path) as conn:
            conn.execute(
                "INSERT INTO watched_items (shop,item_id,added_at) VALUES(?,?,?)",
                (shop, item, "2026-12-01"),
            )

    @contextmanager
    def http_endpoint(self):
        with HTTPServer(("127.0.0.1", 0), server.make_handler(self.path)) as httpd:
            thread = threading.Thread(target=httpd.serve_forever, daemon=True)
            thread.start()

            def request(path, payload=None):
                data = None if payload is None else json.dumps(payload).encode()
                req = Request(f"http://127.0.0.1:{httpd.server_port}{path}", data=data)
                try:
                    with urlopen(req, timeout=3) as response:
                        return response.status, json.load(response)
                except HTTPError as exc:
                    with exc:
                        return exc.code, json.load(exc)

            try:
                yield request
            finally:
                httpd.shutdown()
                thread.join(3)

    def test_connections_close_and_rollback(self):
        with self.assertRaisesRegex(RuntimeError, "abort"):
            with db.write_connection(self.path) as writer:
                self.assertEqual(writer.execute("PRAGMA busy_timeout").fetchone(), (2000,))
                writer.execute("INSERT INTO miao_settings VALUES ('failed', '{}', '')")
                raise RuntimeError("abort")
        with self.assertRaises(sqlite3.ProgrammingError):
            writer.execute("SELECT 1")
        with db.write_connection(self.path, background=True) as conn:
            self.assertEqual(conn.execute("PRAGMA busy_timeout").fetchone(), (5000,))
        with db.read_connection(self.path, row_factory=sqlite3.Row) as reader:
            self.assertIsNone(reader.execute("SELECT key FROM miao_settings WHERE key='failed'").fetchone())
            with self.assertRaises(sqlite3.OperationalError):
                reader.execute("DELETE FROM sync_jobs")
        with self.assertRaises(sqlite3.ProgrammingError):
            reader.execute("SELECT 1")

    def test_mcp_factory_reads_committed_wal_while_writer_is_active(self):
        # Exercise real WAL I/O with a raw fixture, independent of startup policy.
        # A single writer keeps this test away from the WAL-reset race.
        writer = sqlite3.connect(self.path)
        self.addCleanup(writer.close)
        self.assertEqual(writer.execute("PRAGMA journal_mode=WAL").fetchone(), ("wal",))
        writer.execute("PRAGMA wal_autocheckpoint=0")
        writer.execute("CREATE TABLE wal_probe (value INTEGER)")
        writer.execute("INSERT INTO wal_probe VALUES(1)")
        writer.commit()
        writer.execute("INSERT INTO wal_probe VALUES(2)")
        self.assertGreater(Path(str(self.path) + "-wal").stat().st_size, 0)
        reader = query.connect_ro(self.path)
        self.addCleanup(reader.close)
        self.assertEqual(reader.execute("SELECT value FROM wal_probe").fetchone()["value"], 1)
        self.assertEqual(reader.execute("SELECT COUNT(*) FROM wal_probe").fetchone()[0], 1)
        writer.commit()
        self.assertEqual(reader.execute("SELECT COUNT(*) FROM wal_probe").fetchone()[0], 2)

    def test_startup_journal_gate_and_existing_wal(self):
        old = (3, 51, 2)
        with patch.dict("os.environ", {"MIAO_SQLITE_WAL_RESET_BACKPORT": ""}):
            for patched in ((3, 51, 3), (3, 50, 7), (3, 44, 6)):
                self.assertTrue(db.wal_reset_fixed(patched))
            for unpatched in (old, (3, 50, 6), (3, 44, 5), (3, 49, 9)):
                self.assertFalse(db.wal_reset_fixed(unpatched))
            with db.write_connection(self.path) as conn:
                with patch.object(sqlite3, "sqlite_version_info", old):
                    self.assertEqual(db.initialize_journal(conn, local_storage=True), "delete")
                with patch.object(sqlite3, "sqlite_version_info", (3, 51, 3)):
                    self.assertEqual(db.initialize_journal(conn, local_storage=False), "delete")
                    self.assertEqual(db.initialize_journal(conn, local_storage=True), "wal")
                with patch.object(sqlite3, "sqlite_version_info", old):
                    with self.assertRaisesRegex(RuntimeError, "WAL-reset"):
                        db.initialize_journal(conn, local_storage=True)
                    self.assertEqual(conn.execute("PRAGMA journal_mode").fetchone()[0], "wal")

    def test_storage_attestation_is_scoped_to_the_database(self):
        with patch.dict("os.environ", {"MIAO_SQLITE_LOCAL_STORAGE": str(self.path)}):
            self.assertTrue(db.local_storage_confirmed(self.path))
            self.assertFalse(db.local_storage_confirmed(self.path.with_suffix(".other")))

    def test_short_transaction_waits_for_an_existing_writer(self):
        ready, release = threading.Event(), threading.Event()

        def write():
            with db.write_connection(self.path) as conn, db.immediate_transaction(conn):
                conn.execute("INSERT INTO miao_settings VALUES ('first', '{}', '')")
                ready.set()
                release.wait(3)

        thread = threading.Thread(target=write)
        thread.start()
        timer = threading.Timer(0.35, release.set)
        try:
            self.assertTrue(ready.wait(3))
            timer.start()
            with db.write_connection(self.path) as conn, db.immediate_transaction(conn):
                conn.execute("INSERT INTO miao_settings VALUES ('second', '{}', '')")
        finally:
            release.set()
            timer.cancel()
            thread.join(3)
        with db.read_connection(self.path) as conn:
            self.assertEqual(conn.execute("SELECT key FROM miao_settings ORDER BY key").fetchall(), [("first",), ("second",)])

    def test_migration_rollback_old_library_and_geoduck_order(self):
        for existing_order in (False, True):
            with self.subTest(existing_order=existing_order), TemporaryDirectory() as directory:
                path = Path(directory) / "legacy.sqlite"
                with db.write_connection(path) as conn:
                    conn.executescript(schema.BASE_WAREHOUSE_SCHEMA + schema.MIAO_SCHEMA)
                    conn.execute(
                        "INSERT INTO warehouse_batch (shop,dataset,report_date,observed_at,scope,row_count,status,note) "
                        "VALUES ('A','test','2026-01-01','','legacy',0,'empty','')"
                    )
                    if existing_order:
                        conn.execute("ALTER TABLE watched_items ADD COLUMN sort_order INTEGER NOT NULL DEFAULT 0")
                    for shop, item, added in (("A", "2", "2026-01-01"), ("A", "3", "2025-01-01"),
                                              ("A", "1", "2026-01-01"), ("B", "4", "2024-01-01")):
                        conn.execute(
                            "INSERT INTO watched_items (shop,item_id,added_at,pict_url) VALUES (?,?,?,'saved.png')",
                            (shop, item, added),
                        )
                    if existing_order:
                        conn.execute("UPDATE watched_items SET sort_order=10-item_id")
                with db.write_connection(path) as conn:
                    migrate = schema._migrate_initial

                    def broken(conn):
                        migrate(conn)
                        raise ValueError("rollback")

                    with patch.object(schema, "_migrate_initial", side_effect=broken), self.assertRaises(ValueError):
                        schema.ensure_miao_schema(conn)
                    self.assertEqual(conn.execute("PRAGMA user_version").fetchone()[0], 0)
                    self.assertNotIn("expected_count", {row[1] for row in conn.execute("PRAGMA table_info(warehouse_batch)")})
                    schema.ensure_miao_schema(conn)
                    schema.ensure_miao_schema(conn)
                    expected = [9, 8, 7, 6] if existing_order else [1, 2, 0, 0]
                    rows = conn.execute("SELECT sort_order,pict_url FROM watched_items ORDER BY shop,item_id").fetchall()
                    self.assertEqual(rows, [(position, "saved.png") for position in expected])
                    self.assertEqual(conn.execute("SELECT expected_count, failed_items_json FROM warehouse_batch").fetchone(), (None, None))
                    self.assertEqual(conn.execute("SELECT COUNT(*) FROM sync_jobs").fetchone(), (2,))

    def test_migration_adds_missing_picture_column(self):
        path = self.path.with_name("older.sqlite")
        with db.write_connection(path) as conn:
            conn.executescript(schema.MIAO_SCHEMA.replace("    pict_url TEXT NOT NULL DEFAULT '',\n", ""))
            conn.execute("INSERT INTO watched_items (shop,item_id,added_at) VALUES ('A','1','')")
        with db.write_connection(path) as conn:
            schema.ensure_miao_schema(conn)
            self.assertEqual(conn.execute("SELECT pict_url,sort_order FROM watched_items").fetchone(), ("", 0))

    def test_cross_process_lock_crash_and_orphan_recovery(self):
        marker = self.path.parent / "ready"
        child_code = """
import sys, time
from pathlib import Path
from miao.collection_lock import collection_lock
from miao.db import write_connection
path, marker = map(Path, sys.argv[2:])
with collection_lock(path):
    with write_connection(path) as conn:
        conn.execute("INSERT INTO sync_runs (run_id,job_id,trigger,started_at,status) VALUES ('orphan','test','test','','running')")
    marker.touch()
    time.sleep(30)
"""
        child = subprocess.Popen([sys.executable, "-c", child_code, "miao-pr-a-lock-child", str(self.path), str(marker)])
        try:
            deadline = time.monotonic() + 5
            while not marker.exists() and child.poll() is None and time.monotonic() < deadline:
                time.sleep(0.01)
            self.assertTrue(marker.exists())
            self.assertTrue(collection_is_busy(self.path))
            with self.assertRaises(CollectionBusy):
                with collection_lock(self.path):
                    self.fail("parent acquired child lock")
            with db.read_connection(self.path) as conn:
                self.assertEqual(conn.execute("SELECT status FROM sync_runs").fetchone(), ("running",))
        finally:
            if child.poll() is None:
                child.kill()
            child.wait(timeout=5)
        lockfile = collection_lock_path(self.path)
        self.assertTrue(lockfile.is_file())
        with collection_lock(self.path):
            self.assertIsNone(try_acquire_collection_lock(self.path))
            with db.read_connection(self.path) as conn:
                status, summary = conn.execute("SELECT status,summary FROM sync_runs").fetchone()
                self.assertEqual(status, "error")
                self.assertIn("中断", summary)
        self.assertTrue(lockfile.is_file())

    def test_http_conflicts_and_thread_start_failure_release(self):
        with self.http_endpoint() as request, collection_lock(self.path):
            for path in ("/api/sku/fetch", "/api/title/fetch", "/api/auth/check", "/api/auth/config",
                         "/api/auth/account", "/api/browser/config", "/api/browser/action", "/api/watched"):
                with self.subTest(path=path):
                    code, response = request(path, {"item_id": "123", "action": "add"})
                    self.assertEqual((code, response.get("code")), (409, "collection_busy"))
            for path in ("/api/sync/trigger", "/api/sync/backfill_daily"):
                code, response = request(path, {})
                self.assertEqual((code, response["accepted"], response["running"]), (200, False, True))
            self.assertEqual(request("/api/browser/status")[0], 200)
        with patch.object(server.threading.Thread, "start", side_effect=RuntimeError("can't start")):
            with self.assertRaisesRegex(RuntimeError, "can't start"):
                server._trigger_async_sync(self.path, "watched_hourly")
        self.assertFalse(collection_is_busy(self.path))
        self.assertFalse(server._sync_snapshot(self.path)["running"])

    def test_async_workers_reserve_their_own_database(self):
        pending = []

        class DeferredThread:
            def __init__(self, target, **kwargs):
                self.target = target

            def start(self):
                pending.append(self.target)

        second = self.path.with_name("other.sqlite")
        with patch.object(server.threading, "Thread", DeferredThread), \
             patch.object(collector, "run_sync_job", return_value={"status": "ok"}) as run:
            self.assertTrue(server._trigger_async_sync(self.path, "first")["accepted"])
            self.assertTrue(server._trigger_async_sync(second, "second")["accepted"])
            self.assertTrue(collection_is_busy(self.path))
            self.assertTrue(collection_is_busy(second))
            for worker in pending:
                worker()
            self.assertEqual([call.args[:2] for call in run.call_args_list], [(self.path, "first"), (second, "second")])
        self.assertFalse(collection_is_busy(self.path))
        self.assertFalse(collection_is_busy(second))

    def test_auto_freezes_chrome_cookies_then_falls_back_if_profile_is_missing(self):
        with patch.object(auth, "current_platform", return_value="macos"):
            auth.save_auth_config(self.path, {"mode": "auto", "shop": "店铺", "shop_uid": "20", "account": "运营"})
            profile = {"main_user_id": "20", "shop_title": "店铺", "login_user_name": "运营"}
            listed = {"browser_binding": "bridge", "current": {"loggedIn": True, "uid": "20"}}
            for cookies in (True, False):
                with self.subTest(cookies=cookies), patch.object(collector, "_tb_env", return_value={"TB_ACCOUNT": "运营"}), \
                     patch.object(auth, "_live_list", return_value=listed) as live, \
                     patch.object(auth, "_fetch_shop_profile", side_effect=[profile] if cookies else [{}, profile]) as fetch:
                    session = collector._CollectionSession(self.path, shop="店铺")
                    env = session.freeze()
                mode = "cookies" if cookies else "extension"
                self.assertEqual((env["SYCM_MODE"], env["ALIMAMA_MODE"]), (mode, mode))
                self.assertEqual(env.get("TB_BROWSER"), None if cookies else "bridge")
                self.assertNotIn("TB_ACCOUNT", env)
                self.assertEqual([call.args[0]["SYCM_MODE"] for call in fetch.call_args_list],
                                 ["cookies"] if cookies else ["cookies", "extension"])
                self.assertEqual(live.call_count, 0 if cookies else 1)
                self.assertEqual(session.profile, profile)

    def test_collection_switches_failed_plugin_before_freezing_and_respects_explicit_binding(self):
        auth.save_auth_config(self.path, {"mode": "extension", "shop": "店铺", "shop_uid": "20"})
        old = {"id": "old", "loggedIn": True, "uid": "10"}
        new = {"id": "new", "loggedIn": True, "uid": "20"}
        listings = {
            "old": {"browser_binding": "old", "current": old, "instances": [old, new]},
            "new": {"browser_binding": "new", "current": new},
        }
        for pinned in (False, True):
            with self.subTest(pinned=pinned), \
                 patch.object(collector, "_tb_env", return_value={"TB_BROWSER": "old"} if pinned else {}), \
                 patch.object(auth, "_live_list", side_effect=lambda env: listings[env.get("TB_BROWSER", "old")]), \
                 patch.object(auth, "_fetch_shop_profile",
                              side_effect=lambda env: {"main_user_id": "20"} if env["TB_BROWSER"] == "new" else {}) as fetch:
                session = collector._CollectionSession(self.path)
                if pinned:
                    with self.assertRaisesRegex(collector.CollectionError, "UID"):
                        session.freeze()
                else:
                    self.assertEqual(session.freeze()["TB_BROWSER"], "new")
                    self.assertEqual(session.bridge_identity["uid"], "20")
                    session.verify(check_remote=True)
            self.assertEqual([call.args[0]["TB_BROWSER"] for call in fetch.call_args_list],
                             ["old"] if pinned else ["old", "new", "new"])

    def test_collection_freezes_instance_and_rejects_changed_identity(self):
        self.add_watch("A", "101")
        self.add_watch("B", "202")
        collector.save_sync_job(self.path, {
            "job_id": "hour", "name": "hour", "capabilities": ["sycm.item_overview"], "target_mode": "watched",
        })
        with self.assertRaisesRegex(collector.CollectionError, "shop_uid"):
            collector.run_sync_job(self.path, "hour", shop="B", delay=0)
        auth.save_auth_config(self.path, {"mode": "extension", "shop": "B", "shop_uid": "20"})
        with self.assertRaisesRegex(collector.CollectionError, "与已绑定账号不符"):
            collector.run_sync_job(self.path, "hour", shop="A", delay=0)
        observed = []
        session_profile = {"main_user_id": "20", "shop_title": "B"}

        def upstream(platform, argv, env, **kwargs):
            observed.append((env["TB_BROWSER"], env["SYCM_MODE"], env.get("TB_ACCOUNT")))
            return {"code": 0, "mainUserId": "99", "data": {"data": {"payAmt": 2}}}

        with patch.object(collector, "_tb_env", return_value={"TB_ACCOUNT": "mutable"}), \
             patch.object(auth, "_live_list", return_value={
                 "current": {"loggedIn": True, "uid": "20"}, "browser_binding": "abc123",
             }), patch.object(auth, "_fetch_shop_profile", return_value=session_profile), \
             patch.object(collector, "_run_json_cli", side_effect=upstream):
            result = collector.run_sync_job(self.path, "hour", shop="B", delay=0)
        self.assertEqual(observed, [("abc123", "extension", None)])
        self.assertEqual(result["status"], "error")
        with db.read_connection(self.path) as conn:
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM warehouse_row").fetchone(), (0,))
            self.assertEqual(conn.execute("SELECT shop,status FROM warehouse_batch").fetchone(), ("B", "error"))

    def test_rechecks_identity_before_publishing_and_reuses_environment(self):
        self.add_watch("A", "101")
        self.add_watch("A", "102")
        auth.save_auth_config(self.path, {"mode": "extension", "shop": "A", "shop_uid": "20"})
        collector.save_sync_job(self.path, {
            "job_id": "hour", "name": "hour", "capabilities": ["sycm.item_overview"], "target_mode": "watched",
        })
        original = {"main_user_id": "20", "shop_title": "A"}
        envs = []

        def upstream(platform, argv, env, **kwargs):
            envs.append(dict(env))
            env["TB_BROWSER"] = "mutated"
            return {"code": 0, "data": {"data": {"payAmt": 2}}}

        with patch.object(collector, "_tb_env", return_value={"FROZEN_SETTING": "original"}) as build_env, \
             patch.object(auth, "_live_list", return_value={
                 "current": {"loggedIn": True, "uid": "20"}, "browser_binding": "abc123",
             }), patch.object(auth, "_fetch_shop_profile", side_effect=[original, {"main_user_id": "30"}]) as fetch_profile, \
             patch.object(collector, "_run_json_cli", side_effect=upstream):
            with self.assertRaisesRegex(collector.CollectionError, "账号或店铺已变化"):
                collector.run_sync_job(self.path, "hour", delay=0)
        build_env.assert_called_once()
        self.assertEqual(fetch_profile.call_count, 2)
        self.assertEqual(len(envs), 2)
        self.assertEqual(envs[0], envs[1])
        self.assertEqual(envs[0]["TB_BROWSER"], "abc123")
        with db.read_connection(self.path) as conn:
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM warehouse_batch").fetchone(), (0,))
            self.assertEqual(conn.execute("SELECT status FROM sync_runs").fetchone(), ("error",))

    def test_replacement_rolls_back_parent_rows_and_metrics_on_failure(self):
        key = ("A", "test.atomic_replace", "2026-12-01", "day", "2026-12-02")
        with db.write_connection(self.path) as conn:
            collector._save_wh_batch(conn, *key, [("100", "old", {}, {"count": 3})])
            conn.execute("""
                CREATE TRIGGER reject_replacement BEFORE INSERT ON warehouse_row
                WHEN NEW.title='replacement' BEGIN SELECT RAISE(ABORT, 'fixture error'); END
            """)
            with self.assertRaisesRegex(sqlite3.IntegrityError, "fixture error"):
                collector._save_wh_batch(conn, *key, [("101", "replacement", {}, {})])
        with db.read_connection(self.path) as conn:
            self.assertEqual(conn.execute("SELECT row_count FROM warehouse_batch").fetchone(), (1,))
            self.assertEqual(conn.execute("SELECT entity_id,title FROM warehouse_row").fetchone(), ("100", "old"))
            self.assertEqual(conn.execute("SELECT value FROM warehouse_metric").fetchone(), (3,))

    def test_item_batch_coverage_18_of_20_and_all_failed(self):
        for idx in range(20):
            self.add_watch("A", str(idx))
        collector.save_sync_job(self.path, {
            "job_id": "live", "name": "live", "capabilities": ["sycm.item_overview", "sycm.item_flow"],
        })

        def upstream(platform, argv, **kwargs):
            iid = next(arg.split("=")[1] for arg in argv if arg.startswith("itemId="))
            if iid in ("18", "19"):
                return {"code": 0, "data": {"unrelated": "malformed"}}
            if "overview" in argv[1]:
                return {"code": 0, "data": {"data": {"payAmt": 8}}}
            return {"code": 0, "data": [{"pageId": "1"}, {"pageId": "2"}]}

        with patch.object(collector, "_call_json_cli", side_effect=upstream):
            self.assertEqual(collector.run_sync_job(self.path, "live", delay=0)["status"], "partial")
        with patch.object(collector, "_call_json_cli", side_effect=RuntimeError("offline")):
            self.assertEqual(collector.run_sync_job(self.path, "live", delay=0)["status"], "error")
        with db.read_connection(self.path) as conn:
            rows = conn.execute(
                "SELECT dataset, status, expected_count, row_count, failed_items_json FROM warehouse_batch ORDER BY dataset, status DESC"
            ).fetchall()
        self.assertEqual([(ds, st, expected, actual, len(json.loads(failed))) for ds, st, expected, actual, failed in rows], [
            ("sycm.live_item_flow", "partial", 20, 36, 2), ("sycm.live_item_flow", "error", 20, 0, 20),
            ("sycm.live_item_overview", "partial", 20, 18, 2), ("sycm.live_item_overview", "error", 20, 0, 20),
        ])
        self.assertEqual(json.loads(rows[-2][-1]), ["18", "19"])

    def test_sku_and_flow_empty_malformed_and_multiline_coverage(self):
        for iid in ("1", "2", "3"):
            self.add_watch("A", iid)
        collector.save_sync_job(self.path, {
            "job_id": "live", "name": "live", "capabilities": ["sycm.item_flow", "sycm.item_sku_live"],
        })

        def upstream(platform, argv, **kwargs):
            if argv[0] == "item-sku-list":
                iid = argv[argv.index("--item-id") + 1]
                if iid == "1":
                    return {"code": 0, "data": {"data": {"recordCount": 2, "data": [{"skuId": "x"}, {"skuId": "y"}]}}}
                if iid == "2":
                    return {"code": 0, "data": {"recordCount": 0, "data": []}}
                return {"code": 0, "data": {"recordCount": 2, "data": [{"skuId": "z"}]}}
            iid = next(arg.split("=")[1] for arg in argv if arg.startswith("itemId="))
            if iid == "1":
                return {"code": 0, "data": {"recordCount": 2, "data": [{"pageId": "one"}]}}
            if iid == "2":
                return {"code": 0, "data": []}
            return {"code": 0, "data": [{"malformed": True}]}

        with patch.object(collector, "_call_json_cli", side_effect=upstream):
            result = collector.run_sync_job(self.path, "live", delay=0)
        self.assertEqual(result["status"], "partial")
        with db.read_connection(self.path) as conn:
            rows = conn.execute(
                "SELECT dataset,status,expected_count,row_count,failed_items_json FROM warehouse_batch ORDER BY dataset"
            ).fetchall()
            flow, sku = rows
            self.assertEqual(flow[:4], ("sycm.live_item_flow", "partial", 3, 1))
            self.assertEqual(json.loads(flow[-1]), ["1", "3"])
            self.assertEqual(sku[:4], ("sycm.live_item_sku", "partial", 3, 3))
            self.assertEqual(json.loads(sku[-1]), ["3"])
            self.assertIsNotNone(conn.execute("SELECT 1 FROM warehouse_row WHERE entity_id='empty:2'").fetchone())

    def test_scheduler_retries_busy_and_query_error_in_same_slot(self):
        class InlineThread:
            def __init__(self, target, **kwargs):
                self.target = target

            def start(self):
                self.target()

        hours = set()
        lease = try_acquire_collection_lock(self.path)
        self.addCleanup(lease.close)

        def ticks(_):
            yield False
            self.assertFalse(hours)
            lease.close()
            yield False
            self.assertFalse(hours)
            yield False
            self.assertEqual(len(hours), 1)
            yield True

        wait = ticks(None)
        stop = threading.Event()
        now = datetime(2026, 12, 1, 10, 1, tzinfo=CN)
        with patch.object(stop, "wait", side_effect=lambda _: next(wait)), \
             patch.object(server.threading, "Thread", InlineThread), \
             patch.object(server, "datetime") as clock, \
             patch.object(collector, "hourly_jobs_due", side_effect=[sqlite3.OperationalError("busy"), ["watched_hourly"]]), \
             patch.object(collector, "run_sync_job", return_value={"status": "ok"}) as run, \
             self.assertLogs("miao.server", level="ERROR"):
            clock.now.return_value = now
            server._start_daily_auto_scheduler(self.path, stop, enable_hourly=True, enable_daily=False, attempted_hourly_slots=hours)
        self.assertEqual(hours, {"2026-12-01-10"})
        run.assert_called_once()

    def test_backfill_http_uses_bound_shop_for_scan_publish_and_delivery(self):
        self.add_watch("A", "101")
        self.add_watch("B", "202")
        auth.save_auth_config(self.path, {"shop": "B", "shop_uid": "20"})
        yesterday = (datetime.now(CN).date() - timedelta(days=1)).isoformat()
        fetched = []
        done = threading.Event()
        self.daily_notice.side_effect = lambda *args, **kwargs: done.set()

        def upstream(platform, argv, **kwargs):
            if platform == "alimama":
                return {"data": {"count": 0, "list": []}}
            if argv[0] == "item-list":
                return {"data": {"recordCount": 0, "data": []}}
            fetched.append(next(arg for arg in argv if arg.startswith("itemId=")))
            return {"code": 0, "data": {"recordCount": 0, "data": []}}

        with self.http_endpoint() as request, patch.object(collector, "_call_json_cli", side_effect=upstream):
            code, response = request("/api/sync/backfill_daily", {"shop": "B", "lookback_days": 1})
            self.assertEqual((code, response["accepted"]), (200, True))
            self.assertTrue(done.wait(6))
        self.assertEqual(fetched, ["itemId=202"])
        with db.read_connection(self.path) as conn:
            self.assertEqual(conn.execute("SELECT DISTINCT shop FROM warehouse_batch").fetchall(), [("B",)])
        self.daily_notice.assert_called_once_with(self.path, shop="B", report_date=yesterday)
