from __future__ import annotations

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import io
import json
from pathlib import Path
import sys
import tempfile
import threading
import unittest
from urllib.request import Request, urlopen
import zipfile

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from miao import server as miao_server, updater


def _make_zip_bytes(entries: dict[str, bytes], prefix: str = "miao-assistant-main/") -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for rel, content in entries.items():
            zf.writestr(f"{prefix}{rel}", content)
    return buf.getvalue()


class _MockRemoteServer:
    def __init__(self, routes: dict[str, bytes]):
        class Handler(BaseHTTPRequestHandler):
            def log_message(self_h, fmt, *args):
                pass

            def do_GET(self_h):
                path = self_h.path.split("?", 1)[0]
                if path in routes:
                    body = routes[path]
                    self_h.send_response(200)
                    self_h.send_header("Content-Length", str(len(body)))
                    self_h.end_headers()
                    self_h.wfile.write(body)
                else:
                    self_h.send_response(404)
                    self_h.end_headers()

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)

    def __enter__(self):
        self.thread.start()
        return f"http://127.0.0.1:{self.port}"

    def __exit__(self, *args):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=2)


class TestMiaoUpdater(unittest.TestCase):
    def test_version_comparison(self) -> None:
        self.assertTrue(updater.is_newer_version("1.0.1", "1.0.0"))
        self.assertTrue(updater.is_newer_version("v1.2.0", "1.1.9"))
        self.assertFalse(updater.is_newer_version("1.0.0", "1.0.0"))
        self.assertFalse(updater.is_newer_version("0.9.9", "1.0.0"))

    def test_check_and_apply_preserves_local_data(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "miao").mkdir(parents=True)
            (root / "miao" / "server.py").write_text("# v1.0.0\n", encoding="utf-8")
            (root / "web").mkdir(parents=True)
            (root / "web" / "app.js").write_text("// v1.0.0\n", encoding="utf-8")

            # Protected user data
            (root / "data" / "logs").mkdir(parents=True)
            (root / "data" / "miao.sqlite3").write_bytes(b"USER-DB-DATA")
            (root / "data" / "logs" / "hourly-sync.log").write_text("log line\n", encoding="utf-8")

            remote_version = {
                "version": "1.1.0",
                "released_at": "2026-11-28",
                "notes": "优化小时看板与告警规则",
                "repo": "01dmt/miao-assistant",
                "branch": "main",
            }
            zip_payload = _make_zip_bytes(
                {
                    "version.json": json.dumps(remote_version).encode("utf-8"),
                    "miao/server.py": b"# v1.1.0\n",
                    "web/app.js": b"// v1.1.0\n",
                    # Must be skipped even if present in archive
                    "data/miao.sqlite3": b"CORRUPTED",
                    "data/logs/hourly-sync.log": b"OVERWRITTEN",
                }
            )

            with _MockRemoteServer(
                {
                    "/version.json": json.dumps(remote_version).encode("utf-8"),
                    "/archive.zip": zip_payload,
                }
            ) as base_url:
                (root / "version.json").write_text(json.dumps({"version": "1.0.0", "repo": ""}), encoding="utf-8")
                (root / "data" / "update_config.json").write_text(
                    json.dumps({"version_url": f"{base_url}/version.json", "zip_url": f"{base_url}/archive.zip"}),
                    encoding="utf-8",
                )

                chk = updater.check_update(root)
                self.assertTrue(chk["configured"])
                self.assertTrue(chk["has_update"])
                self.assertEqual(chk["remote_version"], "1.1.0")

                res = updater.apply_update(root)
                self.assertTrue(res["ok"], res)
                self.assertEqual(res["from_version"], "1.0.0")
                self.assertEqual(res["to_version"], "1.1.0")
                self.assertEqual(res["updated_files"], 3)

                self.assertEqual((root / "miao" / "server.py").read_text(encoding="utf-8"), "# v1.1.0\n")
                self.assertEqual((root / "web" / "app.js").read_text(encoding="utf-8"), "// v1.1.0\n")
                self.assertEqual((root / "data" / "miao.sqlite3").read_bytes(), b"USER-DB-DATA")
                self.assertEqual((root / "data" / "logs" / "hourly-sync.log").read_text(encoding="utf-8"), "log line\n")

    def test_rejects_path_traversal(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "data").mkdir(parents=True)
            bad_zip = _make_zip_bytes({"../evil.txt": b"nope"}, prefix="")
            with _MockRemoteServer({"/bad.zip": bad_zip}) as base_url:
                (root / "version.json").write_text(json.dumps({"version": "1.0.0"}), encoding="utf-8")
                (root / "data" / "update_config.json").write_text(
                    json.dumps({"zip_url": f"{base_url}/bad.zip"}),
                    encoding="utf-8",
                )
                res = updater.apply_update(root)
                self.assertFalse(res["ok"])
                self.assertIn("非法路径", res["error"])

    def test_server_update_endpoints(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "miao").mkdir(parents=True)
            (root / "miao" / "server.py").write_text("# v1\n", encoding="utf-8")
            (root / "data").mkdir(parents=True)
            remote_ver = {"version": "2.0.0", "released_at": "2026-11-28", "notes": "新功能"}
            zip_payload = _make_zip_bytes(
                {
                    "version.json": json.dumps(remote_ver).encode("utf-8"),
                    "miao/server.py": b"# v2\n",
                }
            )
            restarted = {"count": 0}

            with _MockRemoteServer(
                {
                    "/version.json": json.dumps(remote_ver).encode("utf-8"),
                    "/archive.zip": zip_payload,
                }
            ) as remote_url:
                (root / "version.json").write_text(json.dumps({"version": "1.0.0"}), encoding="utf-8")
                (root / "data" / "update_config.json").write_text(
                    json.dumps({"version_url": f"{remote_url}/version.json", "zip_url": f"{remote_url}/archive.zip"}),
                    encoding="utf-8",
                )

                handler = miao_server.make_handler(
                    root / "data" / "miao.sqlite3",
                    repo_root=root,
                    on_restart=lambda: restarted.__setitem__("count", restarted["count"] + 1),
                )
                srv = ThreadingHTTPServer(("127.0.0.1", 0), handler)
                port = srv.server_address[1]
                t = threading.Thread(target=srv.serve_forever, daemon=True)
                t.start()
                try:
                    with urlopen(f"http://127.0.0.1:{port}/api/update/status?check=1") as r:
                        data = json.loads(r.read().decode("utf-8"))
                    self.assertTrue(data["has_update"])
                    self.assertEqual(data["remote_version"], "2.0.0")

                    req = Request(
                        f"http://127.0.0.1:{port}/api/update/apply",
                        data=json.dumps({"restart": True}).encode("utf-8"),
                        headers={"Content-Type": "application/json"},
                        method="POST",
                    )
                    with urlopen(req) as r:
                        apply_res = json.loads(r.read().decode("utf-8"))
                    self.assertTrue(apply_res["ok"])
                    self.assertTrue(apply_res["restarting"])
                    self.assertEqual(restarted["count"], 1)
                finally:
                    srv.shutdown()
                    srv.server_close()
                    t.join(timeout=2)

    def test_check_restart_safety_windows_and_active_tasks(self) -> None:
        from datetime import datetime
        import sqlite3
        from miao.config import CN
        from miao.schema import ensure_miao_schema

        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "miao.sqlite3"
            with sqlite3.connect(db) as conn:
                ensure_miao_schema(conn)

            # 1. Idle mid-hour (16:35) is safe
            safe, reason = miao_server.check_restart_safety(
                db, datetime(2026, 12, 7, 16, 35, 0, tzinfo=CN),
                active_sync={"running": False}, inflight_fetches=0,
            )
            self.assertTrue(safe, reason)

            # 2. Running sync job defers restart
            safe, reason = miao_server.check_restart_safety(
                db, datetime(2026, 12, 7, 16, 35, 0, tzinfo=CN),
                active_sync={"running": True, "job_name": "往日日结补全"}, inflight_fetches=0,
            )
            self.assertFalse(safe)
            self.assertIn("往日日结补全", reason)

            # 3. Inflight SKU/title fetch defers restart
            safe, reason = miao_server.check_restart_safety(
                db, datetime(2026, 12, 7, 16, 35, 0, tzinfo=CN),
                active_sync={"running": False}, inflight_fetches=1,
            )
            self.assertFalse(safe)
            self.assertIn("拉取", reason)

            # 4. Within 3 minutes of hourly scheduled job (16:58 -> 17:00) defers restart
            safe, reason = miao_server.check_restart_safety(
                db, datetime(2026, 12, 7, 16, 58, 0, tzinfo=CN),
                active_sync={"running": False}, inflight_fetches=0,
            )
            self.assertFalse(safe)
            self.assertIn("17:00", reason)

            # 5. Inside :00 trigger minute before run starts defers; 17:01 idle is safe
            safe, reason = miao_server.check_restart_safety(
                db, datetime(2026, 12, 7, 17, 0, 20, tzinfo=CN),
                active_sync={"running": False}, inflight_fetches=0,
            )
            self.assertFalse(safe)
            safe, reason = miao_server.check_restart_safety(
                db, datetime(2026, 12, 7, 17, 1, 5, tzinfo=CN),
                active_sync={"running": False}, inflight_fetches=0,
            )
            self.assertTrue(safe, reason)

            # 6. 23:58 is safe because 00:00 has no hourly job (next is 01:00)
            safe, reason = miao_server.check_restart_safety(
                db, datetime(2026, 12, 7, 23, 58, 0, tzinfo=CN),
                active_sync={"running": False}, inflight_fetches=0,
            )
            self.assertTrue(safe, reason)

            # 7. 09:03 defers when daily backfill has missing dates; safe once slot already attempted
            safe, reason = miao_server.check_restart_safety(
                db, datetime(2026, 12, 7, 9, 3, 0, tzinfo=CN),
                active_sync={"running": False}, inflight_fetches=0,
            )
            self.assertFalse(safe)
            self.assertIn("09:05", reason)

            safe, reason = miao_server.check_restart_safety(
                db, datetime(2026, 12, 7, 9, 3, 0, tzinfo=CN),
                active_sync={"running": False}, inflight_fetches=0,
                attempted_daily_slots={"2026-12-07-09"},
            )
            self.assertTrue(safe, reason)

    def test_server_update_deferred_restart_status(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "miao").mkdir(parents=True)
            (root / "miao" / "server.py").write_text("# v1\n", encoding="utf-8")
            (root / "data").mkdir(parents=True)
            remote_ver = {"version": "2.0.0", "released_at": "2026-12-07", "notes": "热更新"}
            zip_payload = _make_zip_bytes(
                {
                    "version.json": json.dumps(remote_ver).encode("utf-8"),
                    "miao/server.py": b"# v2\n",
                }
            )
            state = {"restarting": False, "restart_pending": False, "restart_reason": ""}

            def defer_restart():
                state["restart_pending"] = True
                state["restart_reason"] = "当前有采集任务正在运行（往日日结补全），完成后将自动重启"
                return dict(state)

            with _MockRemoteServer(
                {
                    "/version.json": json.dumps(remote_ver).encode("utf-8"),
                    "/archive.zip": zip_payload,
                }
            ) as remote_url:
                (root / "version.json").write_text(json.dumps({"version": "1.0.0"}), encoding="utf-8")
                (root / "data" / "update_config.json").write_text(
                    json.dumps({"version_url": f"{remote_url}/version.json", "zip_url": f"{remote_url}/archive.zip"}),
                    encoding="utf-8",
                )

                handler = miao_server.make_handler(
                    root / "data" / "miao.sqlite3",
                    repo_root=root,
                    on_restart=defer_restart,
                    boot_id="boot-abc123",
                    running_version="1.0.0",
                    get_restart_status=lambda: dict(state),
                )
                srv = ThreadingHTTPServer(("127.0.0.1", 0), handler)
                port = srv.server_address[1]
                t = threading.Thread(target=srv.serve_forever, daemon=True)
                t.start()
                try:
                    req = Request(
                        f"http://127.0.0.1:{port}/api/update/apply",
                        data=json.dumps({"restart": True}).encode("utf-8"),
                        headers={"Content-Type": "application/json"},
                        method="POST",
                    )
                    with urlopen(req) as r:
                        apply_res = json.loads(r.read().decode("utf-8"))
                    self.assertTrue(apply_res["ok"])
                    self.assertFalse(apply_res["restarting"])
                    self.assertTrue(apply_res["restart_pending"])
                    self.assertEqual(apply_res["boot_id"], "boot-abc123")
                    self.assertIn("往日日结补全", apply_res["restart_reason"])

                    with urlopen(f"http://127.0.0.1:{port}/api/update/status") as r:
                        st = json.loads(r.read().decode("utf-8"))
                    self.assertEqual(st["boot_id"], "boot-abc123")
                    self.assertEqual(st["running_version"], "1.0.0")
                    self.assertEqual(st["local_version"], "2.0.0")
                    self.assertTrue(st["restart_pending"])
                finally:
                    srv.shutdown()
                    srv.server_close()
                    t.join(timeout=2)

    def test_builtin_hourly_scheduler_defaults_on_without_launchd(self) -> None:
        self.assertEqual(
            miao_server.resolve_builtin_hourly_scheduler({}, has_external_launchd=False),
            (True, "builtin_default"),
        )
        self.assertEqual(
            miao_server.resolve_builtin_hourly_scheduler({}, has_external_launchd=True),
            (False, "launchd"),
        )
        self.assertEqual(
            miao_server.resolve_builtin_hourly_scheduler({"MIAO_ENABLE_HOURLY_SCHEDULER": "1"}, has_external_launchd=True),
            (True, "env"),
        )
        self.assertEqual(
            miao_server.resolve_builtin_hourly_scheduler({"MIAO_ENABLE_HOURLY_SCHEDULER": "0"}, has_external_launchd=False),
            (False, "env_disabled"),
        )

    def test_apply_update_syncs_sibling_components_and_runtime_packages(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            bundle = Path(tmp)
            root = bundle / "miao-assistant"
            sycm_dir = bundle / "sycm-cli"
            alimama_dir = bundle / "alimama"
            site_pkgs = bundle / "runtime" / "python" / "Lib" / "site-packages"
            (root / "miao").mkdir(parents=True)
            (root / "miao" / "server.py").write_text("# v1\n", encoding="utf-8")
            (root / "data").mkdir(parents=True)
            (sycm_dir / "tb").mkdir(parents=True)
            (sycm_dir / "tb" / "old.py").write_text("# old\n", encoding="utf-8")
            (sycm_dir / ".runtime").mkdir(parents=True)
            (sycm_dir / ".runtime" / "session.json").write_text('{"keep":true}', encoding="utf-8")
            (alimama_dir / "extension" / "unpacked").mkdir(parents=True)
            site_pkgs.mkdir(parents=True)

            comp_zip = _make_zip_bytes(
                {
                    "sycm-cli/tb/title_export.py": b"# new title export\n",
                    "sycm-cli/.runtime/session.json": b"MUST_NOT_OVERWRITE",
                    "alimama/extension/unpacked/manifest.json": b'{"version":"0.9.1"}',
                    "runtime-packages/xlrd/__init__.py": b"__version__ = '2.0.2'\n",
                },
                prefix="",
            )

            component_routes = {"/components.zip": b"invalid zip"}
            with _MockRemoteServer(component_routes) as comp_srv:
                remote_ver = {
                    "version": "1.0.36",
                    "released_at": "2026-12-08",
                    "notes": "含底层组件同步",
                    "components_rev": "2026-12-08-1",
                    "components_zip_url": f"{comp_srv}/components.zip",
                    "mirrors": [],
                }
                main_zip = _make_zip_bytes(
                    {
                        "version.json": json.dumps(remote_ver).encode("utf-8"),
                        "miao/server.py": b"# v1.0.36\n",
                    }
                )
                version_bytes = json.dumps(remote_ver).encode("utf-8")
                self.assertFalse((root / "data" / ".components_rev").exists())
                with _MockRemoteServer({"/main.zip": main_zip, "/version.json": version_bytes}) as main_srv:
                    # A manual NAS deployment can copy version.json without copying the components.
                    (root / "version.json").write_bytes(version_bytes)
                    (root / "data" / "update_config.json").write_text(
                        json.dumps({
                            "version_url": f"{main_srv}/version.json",
                            "zip_url": f"{main_srv}/main.zip",
                            "mirrors": [],
                        }),
                        encoding="utf-8",
                    )
                    self.assertTrue(updater.check_update(root)["has_update"])
                    failed = updater.apply_update(root)
                    self.assertFalse(failed["ok"], failed)
                    self.assertEqual((root / "miao" / "server.py").read_text(encoding="utf-8"), "# v1\n")
                    self.assertFalse((root / "data" / ".components_rev").exists())
                    self.assertTrue(updater.check_update(root)["has_update"])
                    component_routes["/components.zip"] = comp_zip
                    res = updater.apply_update(root)
                    self.assertFalse(updater.check_update(root)["has_update"])

            self.assertTrue(res["ok"], res)
            self.assertEqual(res["components_updated"], 3)
            self.assertEqual((sycm_dir / "tb" / "title_export.py").read_text(encoding="utf-8"), "# new title export\n")
            self.assertEqual((sycm_dir / ".runtime" / "session.json").read_text(encoding="utf-8"), '{"keep":true}')
            self.assertEqual((alimama_dir / "extension" / "unpacked" / "manifest.json").read_text(encoding="utf-8"), '{"version":"0.9.1"}')
            self.assertIn("2.0.2", (site_pkgs / "xlrd" / "__init__.py").read_text(encoding="utf-8"))
            self.assertEqual((root / "data" / ".components_rev").read_text(encoding="utf-8").strip(), "2026-12-08-1")


if __name__ == "__main__":
    unittest.main()
