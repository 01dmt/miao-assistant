#!/usr/bin/env python3
"""Local-only live SQLite dashboard server (127.0.0.1, zero external dependencies).

Usage:
  python3 scripts/shop_dashboard.py
  python3 scripts/shop_dashboard.py --port 4310 --open
"""
from __future__ import annotations

import argparse
import csv
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import io
import json
import mimetypes
from pathlib import Path
import sys
from urllib.parse import parse_qs, urlparse
import webbrowser

if __package__:
    from . import shop_query as sq
    from . import sync_shop_data as sync_mod
else:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import shop_query as sq
    import sync_shop_data as sync_mod

UI_DIR = Path(__file__).resolve().parent / "dashboard_ui"


def _first(qs: dict[str, list[str]], key: str, default: str | None = None) -> str | None:
    vals = qs.get(key)
    if not vals:
        return default
    v = vals[0].strip()
    return v if v else default


def _int_param(qs: dict[str, list[str]], key: str, default: int) -> int:
    raw = _first(qs, key)
    if raw is None:
        return default
    try:
        return int(raw)
    except ValueError:
        return default


def make_handler(db_path: Path, ui_dir: Path = UI_DIR):
    class DashboardHandler(BaseHTTPRequestHandler):
        def log_message(self, fmt: str, *args) -> None:
            # Keep terminal clean unless error
            if args and str(args[1]).startswith(("4", "5")):
                super().log_message(fmt, *args)

        def _send_json(self, payload: dict, status: int = HTTPStatus.OK) -> None:
            body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def _send_csv(self, filename: str, columns: list[dict], rows: list[dict]) -> None:
            buf = io.StringIO()
            buf.write("\ufeff")  # UTF-8 BOM for Excel
            writer = csv.writer(buf)
            writer.writerow([f"{c['label']} ({c['key']})" if c["label"] != c["key"] else c["key"] for c in columns])
            for r in rows:
                writer.writerow(["" if r.get(c["key"]) is None else r.get(c["key"]) for c in columns])
            body = buf.getvalue().encode("utf-8")
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", "text/csv; charset=utf-8")
            self.send_header("Content-Disposition", f'attachment; filename="{filename}"')
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def _serve_static(self, rel_path: str) -> None:
            target = (ui_dir / (rel_path or "index.html")).resolve()
            if not str(target).startswith(str(ui_dir.resolve())) or not target.is_file():
                self.send_error(HTTPStatus.NOT_FOUND, "Not Found")
                return
            ctype, _ = mimetypes.guess_type(str(target))
            body = target.read_bytes()
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", f"{ctype or 'application/octet-stream'}; charset=utf-8")
            self.send_header("Cache-Control", "no-cache")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self) -> None:
            parsed = urlparse(self.path)
            path = parsed.path
            qs = parse_qs(parsed.query)

            if not path.startswith("/api/"):
                rel = path.lstrip("/") or "index.html"
                self._serve_static(rel)
                return

            try:
                with sq.connect_ro(db_path) as conn:
                    shop = _first(qs, "shop")
                    start = _first(qs, "start")
                    end = _first(qs, "end")

                    if path == "/api/meta":
                        self._send_json(sq.get_meta(conn, shop))
                    elif path == "/api/overview":
                        self._send_json(sq.get_overview(conn, shop, start, end))
                    elif path == "/api/live":
                        self._send_json(sq.get_live_overview(conn, shop))
                    elif path == "/api/hourly":
                        self._send_json(sq.get_hourly_live(conn, shop, _first(qs, "date")))
                    elif path == "/api/watched":
                        self._send_json(sq.list_watched_items(conn, shop))
                    elif path == "/api/watched_campaigns":
                        self._send_json(sq.get_watched_campaigns(conn, shop, start, end))
                    elif path == "/api/products":
                        self._send_json(sq.get_products(conn, shop, start, end))
                    elif path == "/api/product_detail":
                        item_id = _first(qs, "item_id")
                        if not item_id:
                            self._send_json({"error": "缺少 item_id 参数"}, HTTPStatus.BAD_REQUEST)
                            return
                        self._send_json(sq.get_product_detail(conn, item_id, shop, start, end))
                    elif path == "/api/campaigns":
                        self._send_json(sq.get_campaigns(conn, shop, start, end))
                    elif path == "/api/dataset":
                        dataset = _first(qs, "dataset")
                        if not dataset:
                            self._send_json({"error": "缺少 dataset 参数"}, HTTPStatus.BAD_REQUEST)
                            return
                        data = sq.get_dataset_explorer(
                            conn,
                            dataset=dataset,
                            shop=shop,
                            start_date=start,
                            end_date=end,
                            scope=_first(qs, "scope"),
                            search=_first(qs, "q"),
                            limit=_int_param(qs, "limit", 200),
                            offset=_int_param(qs, "offset", 0),
                        )
                        self._send_json(data)
                    elif path == "/api/dataset.csv":
                        dataset = _first(qs, "dataset")
                        if not dataset:
                            self.send_error(HTTPStatus.BAD_REQUEST, "Missing dataset")
                            return
                        data = sq.get_dataset_explorer(
                            conn,
                            dataset=dataset,
                            shop=shop,
                            start_date=start,
                            end_date=end,
                            scope=_first(qs, "scope"),
                            search=_first(qs, "q"),
                            limit=2000,
                            offset=0,
                        )
                        safe_name = dataset.replace("/", "_") + ".csv"
                        self._send_csv(safe_name, data["columns"], data["rows"])
                    elif path == "/api/health":
                        self._send_json(sq.get_data_health(conn, shop))
                    else:
                        self._send_json({"error": f"未知接口：{path}"}, HTTPStatus.NOT_FOUND)
            except FileNotFoundError as exc:
                self._send_json({"error": str(exc)}, HTTPStatus.NOT_FOUND)
            except Exception as exc:
                self._send_json({"error": str(exc)}, HTTPStatus.INTERNAL_SERVER_ERROR)

        def do_POST(self) -> None:
            parsed = urlparse(self.path)
            if parsed.path != "/api/watched":
                self._send_json({"error": f"未知接口：{parsed.path}"}, HTTPStatus.NOT_FOUND)
                return
            try:
                length = int(self.headers.get("Content-Length") or "0")
                raw = self.rfile.read(min(length, 65536)).decode("utf-8") if length > 0 else "{}"
                body = json.loads(raw)
                action = str(body.get("action") or "").strip()
                item_id = str(body.get("item_id") or "").strip()
                alias = str(body.get("alias") or "").strip()
                shop = str(body.get("shop") or "").strip()
                if not shop:
                    with sq.connect_ro(db_path) as conn:
                        shop = sq._default_shop(conn, None)
                if action == "add":
                    rec = sync_mod.watch_add(db_path, shop, item_id, alias)
                    with sq.connect_ro(db_path) as conn:
                        payload = sq.list_watched_items(conn, shop)
                    payload["added"] = rec
                    self._send_json(payload)
                elif action == "remove":
                    removed = sync_mod.watch_remove(db_path, shop, item_id)
                    with sq.connect_ro(db_path) as conn:
                        payload = sq.list_watched_items(conn, shop)
                    payload["removed"] = removed
                    self._send_json(payload)
                else:
                    self._send_json({"error": "action 只能是 add 或 remove"}, HTTPStatus.BAD_REQUEST)
            except ValueError as exc:
                self._send_json({"error": str(exc)}, HTTPStatus.BAD_REQUEST)
            except Exception as exc:
                self._send_json({"error": str(exc)}, HTTPStatus.INTERNAL_SERVER_ERROR)

    return DashboardHandler


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="启动本地只读全量数据看板服务（仅监听 127.0.0.1）。")
    p.add_argument("--db", type=Path, default=sq.DEFAULT_DB, help=f"SQLite 路径（默认 {sq.DEFAULT_DB}）")
    p.add_argument("--port", type=int, default=4310, help="监听端口（默认 4310）")
    p.add_argument("--open", action="store_true", help="启动后自动打开默认浏览器")
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    server = ThreadingHTTPServer(("127.0.0.1", args.port), make_handler(args.db))
    url = f"http://127.0.0.1:{args.port}/"
    print(f"店铺全量数据看板已启动：{url}")
    print(f"数据源（只读）：{args.db}")
    print("按 Ctrl+C 停止服务。")
    if args.open:
        webbrowser.open(url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n看板服务已停止。")
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
