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


if __name__ == "__main__":
    unittest.main()
