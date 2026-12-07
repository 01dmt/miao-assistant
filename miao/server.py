"""喵助理本地 Web 服务（127.0.0.1，零外部依赖）。"""
from __future__ import annotations

import argparse
import base64
import csv
from datetime import datetime
import hmac
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import io
import json
import mimetypes
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import threading
import time
from typing import Callable
from urllib.parse import parse_qs, urlparse
from urllib.request import urlopen
import webbrowser

from . import auth, collector, notify, query as mq, sysops, updater
from .config import ALIMAMA_ROOT, CN, DEFAULT_DB, ROOT
from .schema import ensure_miao_schema

WEB_DIR = ROOT / "web"

_SYNC_LOCK = threading.Lock()
_ACTIVE_SYNC: dict[str, object] = {
    "running": False,
    "job_id": None,
    "job_name": None,
    "step_done": 0,
    "step_total": 0,
    "current_step": "",
    "logs": [],
    "last_result": None,
}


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


def _trigger_async_sync(db_path: Path, job_id: str) -> dict:
    with _SYNC_LOCK:
        if _ACTIVE_SYNC["running"]:
            return {"accepted": False, "running": True, "job_id": _ACTIVE_SYNC["job_id"], "message": "已有采集任务在运行中，请稍候..."}
        _ACTIVE_SYNC.update({
            "running": True,
            "job_id": job_id,
            "job_name": job_id,
            "step_done": 0,
            "step_total": 0,
            "current_step": "正在准备采集任务...",
            "logs": [],
        })

    def on_progress(ev: dict) -> None:
        with _SYNC_LOCK:
            _ACTIVE_SYNC["job_name"] = ev.get("job_name") or job_id
            _ACTIVE_SYNC["step_done"] = ev.get("step_done", 0)
            _ACTIVE_SYNC["step_total"] = ev.get("step_total", 0)
            _ACTIVE_SYNC["current_step"] = ev.get("current_step", "")
            _ACTIVE_SYNC["logs"] = ev.get("logs", [])

    def worker() -> None:
        try:
            res = collector.run_sync_job(db_path, job_id, trigger="ui", progress_cb=on_progress)
            with _SYNC_LOCK:
                _ACTIVE_SYNC["last_result"] = res
                _ACTIVE_SYNC["logs"] = res.get("logs", [])[-30:]
        except Exception as exc:
            with _SYNC_LOCK:
                _ACTIVE_SYNC["last_result"] = {"job_id": job_id, "status": "error", "summary": str(exc)}
        finally:
            with _SYNC_LOCK:
                _ACTIVE_SYNC["running"] = False
                _ACTIVE_SYNC["job_id"] = None
                _ACTIVE_SYNC["current_step"] = ""

    threading.Thread(target=worker, daemon=True).start()
    return {"accepted": True, "running": True, "job_id": job_id, "message": "已开始采集，实时进度同步中..."}


def _trigger_async_daily_backfill(db_path: Path, lookback_days: int = 30, dates: list[str] | None = None) -> dict:
    with _SYNC_LOCK:
        if _ACTIVE_SYNC["running"]:
            return {"accepted": False, "running": True, "job_id": _ACTIVE_SYNC["job_id"], "message": "已有采集任务在运行中，请稍候..."}
        _ACTIVE_SYNC.update({
            "running": True,
            "job_id": "daily_backfill",
            "job_name": "往日日结补全",
            "step_done": 0,
            "step_total": 0,
            "current_step": "正在扫描缺失的往日日结日期...",
            "logs": [],
        })

    def on_progress(ev: dict) -> None:
        with _SYNC_LOCK:
            _ACTIVE_SYNC["job_name"] = ev.get("job_name") or "往日日结补全"
            _ACTIVE_SYNC["step_done"] = ev.get("step_done", 0)
            _ACTIVE_SYNC["step_total"] = ev.get("step_total", 0)
            _ACTIVE_SYNC["current_step"] = ev.get("current_step", "")
            _ACTIVE_SYNC["logs"] = ev.get("logs", [])

    def worker() -> None:
        try:
            res = collector.backfill_daily_settled(
                db_path,
                dates=dates,
                lookback_days=lookback_days,
                trigger="ui",
                progress_cb=on_progress,
            )
            with _SYNC_LOCK:
                _ACTIVE_SYNC["last_result"] = res
                _ACTIVE_SYNC["logs"] = res.get("logs", [])[-40:]
        except Exception as exc:
            with _SYNC_LOCK:
                _ACTIVE_SYNC["last_result"] = {"job_id": "daily_backfill", "status": "error", "summary": str(exc)}
        finally:
            with _SYNC_LOCK:
                _ACTIVE_SYNC["running"] = False
                _ACTIVE_SYNC["job_id"] = None
                _ACTIVE_SYNC["current_step"] = ""

    threading.Thread(target=worker, daemon=True).start()
    return {"accepted": True, "running": True, "job_id": "daily_backfill", "message": "已开始补全往日日结，实时进度同步中..."}


def make_handler(
    db_path: Path,
    web_dir: Path = WEB_DIR,
    repo_root: Path = ROOT,
    on_restart: Callable[[], None] | None = None,
    on_shutdown: Callable[[], None] | None = None,
    port: int = 4320,
    startup_dir: Path | None = None,
    desktop_dir: Path | None = None,
    password: str = "",
):
    data_dir = db_path.parent
    # Ensure Miao database & schema exist on fresh install
    db_path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    with sqlite3.connect(db_path) as conn:
        ensure_miao_schema(conn)

    class MiaoHandler(BaseHTTPRequestHandler):
        def log_message(self, fmt: str, *args) -> None:
            if args and str(args[1]).startswith(("4", "5")):
                super().log_message(fmt, *args)

        def _check_basic_auth(self) -> bool:
            if not password:
                return True
            header = self.headers.get("Authorization") or ""
            if header.startswith("Basic "):
                try:
                    decoded = base64.b64decode(header[6:].strip()).decode("utf-8", errors="ignore")
                    _, _, pwd = decoded.partition(":")
                    if hmac.compare_digest(pwd, password):
                        return True
                except Exception:
                    pass
            body = b"Unauthorized"
            self.send_response(HTTPStatus.UNAUTHORIZED)
            self.send_header("WWW-Authenticate", 'Basic realm="Miao Assistant"')
            self.send_header("Content-Type", "text/plain; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return False

        def _send_json(self, payload: object, status: int = HTTPStatus.OK) -> None:
            body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def _read_json(self) -> dict:
            length = int(self.headers.get("Content-Length") or "0")
            raw = self.rfile.read(min(length, 131072)).decode("utf-8") if length > 0 else "{}"
            return json.loads(raw)

        def _send_csv(self, filename: str, columns: list[dict], rows: list[dict]) -> None:
            buf = io.StringIO()
            buf.write("\ufeff")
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
            target = (web_dir / (rel_path or "index.html")).resolve()
            if not str(target).startswith(str(web_dir.resolve())) or not target.is_file():
                self.send_error(HTTPStatus.NOT_FOUND, "Not Found")
                return
            ctype, _ = mimetypes.guess_type(str(target))
            ctype = ctype or "application/octet-stream"
            if ctype.startswith("text/") or ctype in ("application/javascript", "application/json", "image/svg+xml"):
                ctype = f"{ctype}; charset=utf-8"
            body = target.read_bytes()
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", ctype)
            self.send_header("Cache-Control", "no-cache")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self) -> None:
            if not self._check_basic_auth():
                return
            parsed = urlparse(self.path)
            path = parsed.path
            qs = parse_qs(parsed.query)
            if not path.startswith("/api/"):
                self._serve_static(path.lstrip("/") or "index.html")
                return
            try:
                if path == "/api/update/status":
                    if (_first(qs, "check") or "").lower() in ("1", "true", "yes"):
                        self._send_json(updater.check_update(repo_root))
                    else:
                        local = updater.load_local_version(repo_root)
                        self._send_json({
                            "configured": bool(local.get("repo") or local.get("version_url")),
                            "has_update": False,
                            "local_version": str(local.get("version") or "0.0.0"),
                            "local_released_at": str(local.get("released_at") or ""),
                            "repo": local.get("repo") or "",
                            "branch": local.get("branch") or "main",
                        })
                    return
                if path == "/api/system/status":
                    self._send_json(sysops.get_system_status(root=repo_root, data_dir=data_dir, startup_dir=startup_dir))
                    return
                if path == "/api/capabilities":
                    self._send_json({"capabilities": collector.list_capabilities()})
                    return
                if path == "/api/auth/config":
                    self._send_json({
                        "config": auth.get_auth_config(db_path),
                        "last_check": auth.get_last_auth_check(db_path),
                        "connections": auth.get_auth_connections(db_path),
                        "extension_path": str(ALIMAMA_ROOT / "extension" / "unpacked"),
                        "builtin_browser": auth.get_builtin_browser_info(db_path),
                    })
                    return
                if path == "/api/auth/status":
                    self._send_json({"connections": auth.get_auth_connections(db_path)})
                    return
                if path == "/api/notify/config":
                    self._send_json({
                        "config": notify.get_notify_config(db_path),
                        "last_result": notify.get_last_notify_result(db_path),
                        "channels_meta": notify.CHANNELS_META,
                    })
                    return
                if path == "/api/sync/status":
                    with sq_ro(db_path) as conn:
                        runs = mq.list_sync_runs(conn, limit=15)
                    self._send_json({**_ACTIVE_SYNC, "runs": runs})
                    return

                with sq_ro(db_path) as conn:
                    shop = _first(qs, "shop")
                    start = _first(qs, "start")
                    end = _first(qs, "end")
                    if path == "/api/meta":
                        self._send_json(mq.get_meta(conn, shop))
                    elif path == "/api/hourly":
                        all_snap = (_first(qs, "all_snapshots") or "").lower() in ("1", "true", "yes")
                        self._send_json(mq.get_hourly_live(conn, shop, _first(qs, "date"), all_snapshots=all_snap))
                    elif path == "/api/watched_daily":
                        self._send_json(mq.get_watched_daily(conn, shop, start, end))
                    elif path == "/api/watched_campaigns":
                        self._send_json(mq.get_watched_campaigns(conn, shop, start, end, _first(qs, "date")))
                    elif path == "/api/sku":
                        self._send_json(
                            mq.get_watched_sku(
                                conn,
                                shop,
                                _first(qs, "item_id"),
                                mode=_first(qs, "mode", "live") or "live",
                                start_date=start,
                                end_date=end,
                            )
                        )
                    elif path == "/api/title":
                        raw_extra = _first(qs, "extra_roots") or ""
                        extra_roots = [x.strip() for x in raw_extra.replace("，", ",").replace(" ", ",").split(",") if x.strip()]
                        self._send_json(
                            mq.get_watched_title(
                                conn,
                                shop,
                                _first(qs, "item_id"),
                                start_date=start,
                                end_date=end,
                                extra_roots=extra_roots or None,
                            )
                        )
                    elif path == "/api/title.csv":
                        iid = _first(qs, "item_id")
                        tab = _first(qs, "tab", "root_analysis") or "root_analysis"
                        raw_extra = _first(qs, "extra_roots") or ""
                        extra_roots = [x.strip() for x in raw_extra.replace("，", ",").replace(" ", ",").split(",") if x.strip()]
                        tdata = mq.get_watched_title(conn, shop, iid, start_date=start, end_date=end, extra_roots=extra_roots or None)
                        if tab in ("root_analysis", "se_keyword") and not tdata["has_search_export"]:
                            self._send_json({"error": "请先拉取生意参谋官方搜索词导出"}, HTTPStatus.CONFLICT)
                            return
                        if tab == "root_analysis":
                            ra = tdata.get("root_analysis") or {}
                            cols = [
                                {"key": "root", "label": "关键词(词根)"},
                                {"key": "in_title_cn", "label": "是否标题词"},
                                {"key": "matched_count", "label": "命中搜索词数"},
                                {"key": "uv", "label": "求和项:访客"},
                                {"key": "pay_buyers", "label": "求和项:成交"},
                                {"key": "pay_rate_pct", "label": "转化"},
                                {"key": "collect_buyers", "label": "求和项:收藏"},
                                {"key": "cart_cnt", "label": "求和项:加购"},
                            ]
                            rows_csv = [
                                {
                                    "root": r.get("root"),
                                    "in_title_cn": "是" if r.get("in_title") else "自定义",
                                    "matched_count": r.get("matched_count"),
                                    "uv": int(round(r["uv"])) if r.get("uv") is not None else 0,
                                    "pay_buyers": int(round(r["pay_buyers"])) if r.get("pay_buyers") is not None else 0,
                                    "pay_rate_pct": f"{r['pay_rate'] * 100:.2f}%" if r.get("pay_rate") is not None else "",
                                    "collect_buyers": int(round(r["collect_buyers"])) if r.get("collect_buyers") is not None else 0,
                                    "cart_cnt": int(round(r["cart_cnt"])) if r.get("cart_cnt") is not None else 0,
                                }
                                for r in (ra.get("rows") or [])
                            ]
                            tot = ra.get("totals") or {}
                            if tot:
                                rows_csv.append({
                                    "root": "总计(全量搜索词)",
                                    "in_title_cn": "",
                                    "matched_count": tot.get("search_term_count", 0),
                                    "uv": int(round(tot.get("uv") or 0)),
                                    "pay_buyers": int(round(tot.get("pay_buyers") or 0)),
                                    "pay_rate_pct": f"{tot['pay_rate'] * 100:.2f}%" if tot.get("pay_rate") is not None else "",
                                    "collect_buyers": int(round(tot.get("collect_buyers") or 0)),
                                    "cart_cnt": int(round(tot.get("cart_cnt") or 0)),
                                })
                        elif tab in ("se_keyword", "core_keyword", "prop_keyword"):
                            cols = [
                                {"key": "keyword", "label": "关键词"},
                                {"key": "is_title_cn", "label": "是否在标题"},
                                {"key": "uv", "label": "访客数"},
                                {"key": "pay_buyers", "label": "支付买家数"},
                                {"key": "pay_rate_pct", "label": "支付转化率"},
                                {"key": "collect_buyers", "label": "商品收藏人数"},
                                {"key": "cart_cnt", "label": "加购人数"},
                            ]
                            rows_csv = [
                                {
                                    "keyword": r.get("keyword"),
                                    "is_title_cn": "是" if r.get("is_title") else "否",
                                    "uv": r.get("uv"),
                                    "pay_buyers": r.get("pay_buyers"),
                                    "pay_rate_pct": f"{r['pay_rate'] * 100:.2f}%" if r.get("pay_rate") is not None else "",
                                    "collect_buyers": r.get("collect_buyers"),
                                    "cart_cnt": r.get("cart_cnt"),
                                }
                                for r in (tdata.get(tab) or [])
                            ]
                        elif tab == "words":
                            cols = [
                                {"key": "word", "label": "标题分词"},
                                {"key": "uv", "label": "引流搜索访客"},
                                {"key": "pay_rate_pct", "label": "支付转化率"},
                            ]
                            rows_csv = [
                                {
                                    "word": r.get("word"),
                                    "uv": r.get("uv"),
                                    "pay_rate_pct": f"{r['pay_rate'] * 100:.2f}%" if r.get("pay_rate") is not None else "",
                                }
                                for r in (tdata.get("words") or [])
                            ]
                        else:
                            rec = tdata.get("recommend") or {}
                            cols = [
                                {"key": "group", "label": "分类"},
                                {"key": "word", "label": "推荐词"},
                                {"key": "score", "label": "推荐分"},
                                {"key": "hot_pct", "label": "热度分位"},
                                {"key": "compete_pct", "label": "竞争度分位"},
                            ]
                            rows_csv = []
                            for rk, rlabel in (("rec_cate_words", "类目词"), ("rec_prop_words", "属性词"), ("rec_tail_words", "长尾词"), ("rec_brand_words", "品牌词")):
                                for x in rec.get(rk) or []:
                                    rows_csv.append({
                                        "group": rlabel,
                                        "word": x.get("word"),
                                        "score": round(float(x.get("score") or 0), 2),
                                        "hot_pct": f"Top {float(x.get('hot_pctile') or 0) * 100:.3f}%",
                                        "compete_pct": f"Top {float(x.get('compete_pctile') or 0) * 100:.3f}%",
                                    })
                        fname = f"title_{tdata['item_id']}_{tab}_{tdata['start_date']}_{tdata['end_date']}.csv"
                        self._send_csv(fname, cols, rows_csv)
                    elif path == "/api/watched":
                        self._send_json(mq.list_watched_items(conn, shop))
                    elif path == "/api/jobs":
                        self._send_json({
                            "jobs": mq.list_sync_jobs(conn),
                            "capabilities": collector.list_capabilities(),
                            "scheduler": {
                                "hourly_builtin_enabled": (os.environ.get("MIAO_ENABLE_HOURLY_SCHEDULER") or "").strip().lower() in ("1", "true", "yes"),
                                "hourly_window": "01:00–23:00 每小时整点（0 点不抓）",
                                "daily_times": ["09:05", "12:05"],
                                "daily_lookback_days": 7,
                            },
                        })
                    elif path == "/api/overview":
                        self._send_json(mq.get_overview(conn, shop, start, end))
                    elif path == "/api/products":
                        self._send_json(mq.get_products(conn, shop, start, end))
                    elif path == "/api/product_detail":
                        iid = _first(qs, "item_id")
                        if not iid:
                            self._send_json({"error": "缺少 item_id"}, HTTPStatus.BAD_REQUEST)
                            return
                        self._send_json(mq.get_product_detail(conn, iid, shop, start, end))
                    elif path == "/api/campaigns":
                        self._send_json(mq.get_campaigns(conn, shop, start, end))
                    elif path == "/api/dataset":
                        ds = _first(qs, "dataset")
                        if not ds:
                            self._send_json({"error": "缺少 dataset"}, HTTPStatus.BAD_REQUEST)
                            return
                        self._send_json(mq.get_dataset_explorer(
                            conn, ds, shop=shop, start_date=start, end_date=end,
                            scope=_first(qs, "scope"), search=_first(qs, "q"),
                            limit=_int_param(qs, "limit", 200), offset=_int_param(qs, "offset", 0),
                        ))
                    elif path == "/api/dataset.csv":
                        ds = _first(qs, "dataset")
                        if not ds:
                            self.send_error(HTTPStatus.BAD_REQUEST, "Missing dataset")
                            return
                        data = mq.get_dataset_explorer(
                            conn, ds, shop=shop, start_date=start, end_date=end,
                            scope=_first(qs, "scope"), search=_first(qs, "q"), limit=2000, offset=0,
                        )
                        self._send_csv(ds.replace("/", "_") + ".csv", data["columns"], data["rows"])
                    elif path == "/api/health":
                        self._send_json(mq.get_data_health(conn, shop))
                    else:
                        self._send_json({"error": f"未知接口：{path}"}, HTTPStatus.NOT_FOUND)
            except FileNotFoundError as exc:
                self._send_json({"error": str(exc)}, HTTPStatus.NOT_FOUND)
            except Exception as exc:
                self._send_json({"error": str(exc)}, HTTPStatus.INTERNAL_SERVER_ERROR)

        def do_POST(self) -> None:
            if not self._check_basic_auth():
                return
            path = urlparse(self.path).path
            try:
                body = self._read_json()
                if path == "/api/watched":
                    action = str(body.get("action") or "").strip()
                    shop = str(body.get("shop") or "").strip() or None
                    iid = str(body.get("item_id") or "").strip()
                    if action == "add":
                        rec = collector.watch_add(db_path, shop, iid, str(body.get("alias") or ""))
                        with sq_ro(db_path) as conn:
                            out = mq.list_watched_items(conn, shop)
                        out["added"] = rec
                        self._send_json(out)
                    elif action == "remove":
                        collector.watch_remove(db_path, shop, iid)
                        with sq_ro(db_path) as conn:
                            self._send_json(mq.list_watched_items(conn, shop))
                    elif action == "update_alias":
                        collector.watch_update_alias(db_path, shop, iid, str(body.get("alias") or ""))
                        with sq_ro(db_path) as conn:
                            self._send_json(mq.list_watched_items(conn, shop))
                    else:
                        self._send_json({"error": "action 仅支持 add / remove / update_alias"}, HTTPStatus.BAD_REQUEST)
                elif path == "/api/jobs":
                    action = str(body.get("action") or "save").strip()
                    if action == "delete":
                        collector.delete_sync_job(db_path, str(body.get("job_id") or ""))
                    else:
                        collector.save_sync_job(db_path, body)
                    with sq_ro(db_path) as conn:
                        self._send_json({"jobs": mq.list_sync_jobs(conn)})
                elif path == "/api/sync/trigger":
                    job_id = str(body.get("job_id") or "watched_hourly").strip()
                    self._send_json(_trigger_async_sync(db_path, job_id))
                elif path == "/api/sync/backfill_daily":
                    lookback = int(body.get("lookback_days") or 30)
                    dates_arg = body.get("dates")
                    clean_dates = [str(d).strip() for d in dates_arg if str(d).strip()] if isinstance(dates_arg, list) else None
                    self._send_json(_trigger_async_daily_backfill(db_path, lookback_days=max(1, min(lookback, 90)), dates=clean_dates))
                elif path == "/api/sku/fetch":
                    iid = str(body.get("item_id") or "").strip()
                    mode = str(body.get("mode") or "live").strip()
                    s_date = str(body.get("start") or "").strip() or None
                    e_date = str(body.get("end") or "").strip() or None
                    shop_arg = str(body.get("shop") or "").strip() or None
                    fetch_res = collector.fetch_item_sku_sales(
                        db_path, iid, mode=mode, start_date=s_date, end_date=e_date, shop=shop_arg
                    )
                    with sq_ro(db_path) as conn:
                        data = mq.get_watched_sku(
                            conn, shop_arg, iid, mode=mode, start_date=s_date, end_date=e_date
                        )
                    data["fetch"] = fetch_res
                    self._send_json(data)
                elif path == "/api/title/fetch":
                    iid = str(body.get("item_id") or "").strip()
                    s_date = str(body.get("start") or "").strip() or None
                    e_date = str(body.get("end") or "").strip() or None
                    shop_arg = str(body.get("shop") or "").strip() or None
                    fetch_res = collector.fetch_item_title_analysis(
                        db_path, iid, start_date=s_date, end_date=e_date, shop=shop_arg
                    )
                    with sq_ro(db_path) as conn:
                        data = mq.get_watched_title(
                            conn, shop_arg, iid, start_date=s_date, end_date=e_date
                        )
                    data["fetch"] = fetch_res
                    self._send_json(data)
                elif path == "/api/title/roots":
                    iid = str(body.get("item_id") or "").strip()
                    shop_arg = str(body.get("shop") or "").strip() or None
                    reset = bool(body.get("reset"))
                    raw_roots = body.get("roots")
                    if not reset and not isinstance(raw_roots, list):
                        self._send_json({"error": "roots 必须为字符串数组"}, HTTPStatus.BAD_REQUEST)
                        return
                    saved = collector.save_title_analysis_roots(
                        db_path, shop_arg, iid, None if reset else raw_roots
                    )
                    self._send_json({
                        "ok": True,
                        "item_id": iid,
                        "has_custom_roots": saved is not None,
                        "roots": saved,
                    })
                elif path == "/api/alerts/thresholds":
                    saved = collector.save_alert_thresholds(db_path, body.get("thresholds") or body)
                    self._send_json({"thresholds": saved})
                elif path == "/api/auth/config":
                    saved = auth.save_auth_config(db_path, body)
                    self._send_json({"config": saved})
                elif path == "/api/auth/check":
                    self._send_json(auth.check_auth_status(db_path))
                elif path == "/api/auth/account":
                    self._send_json(auth.manage_account(db_path, str(body.get("action") or ""), str(body.get("name") or "")))
                elif path == "/api/notify/config":
                    saved = notify.save_notify_config(db_path, body)
                    self._send_json({"config": saved})
                elif path == "/api/notify/test":
                    mode = str(body.get("mode") or "ping").strip()
                    self._send_json(notify.send_test_notification(db_path, mode=mode))
                elif path == "/api/update/apply":
                    should_restart = bool(body.get("restart", True))
                    result = updater.apply_update(repo_root)
                    status = HTTPStatus.OK if result.get("ok") else HTTPStatus.BAD_REQUEST
                    result["restarting"] = bool(result.get("ok") and should_restart and on_restart is not None)
                    self._send_json(result, status)
                    if result["restarting"] and on_restart is not None:
                        on_restart()
                elif path == "/api/system/autostart":
                    enabled = bool(body.get("enabled", True))
                    result = sysops.set_autostart(enabled, root=repo_root, port=port, startup_dir=startup_dir)
                    self._send_json(result, HTTPStatus.OK if result.get("ok") else HTTPStatus.BAD_REQUEST)
                elif path == "/api/system/desktop_shortcut":
                    enabled = bool(body.get("enabled", True))
                    result = sysops.set_desktop_shortcut(
                        enabled, root=repo_root, data_dir=data_dir, port=port, desktop_dir=desktop_dir
                    )
                    self._send_json(result, HTTPStatus.OK if result.get("ok") else HTTPStatus.BAD_REQUEST)
                elif path == "/api/system/keep_awake":
                    mode = str(body.get("mode") or "off").strip()
                    result = sysops.set_keep_awake_mode(mode, data_dir=data_dir)
                    self._send_json(result, HTTPStatus.OK if result.get("ok") else HTTPStatus.BAD_REQUEST)
                elif path == "/api/system/shutdown":
                    if not body.get("confirm"):
                        self._send_json({"ok": False, "error": "缺少确认参数 confirm=true"}, HTTPStatus.BAD_REQUEST)
                        return
                    killed_others = sysops.cleanup_other_miao_processes()
                    self._send_json({
                        "ok": True,
                        "killed_others": killed_others,
                        "shutting_down": on_shutdown is not None,
                        "message": "喵助理正在关闭全部进程...",
                    })
                    if on_shutdown is not None:
                        on_shutdown()
                else:
                    self._send_json({"error": f"未知接口：{path}"}, HTTPStatus.NOT_FOUND)
            except ValueError as exc:
                self._send_json({"error": str(exc)}, HTTPStatus.BAD_REQUEST)
            except Exception as exc:
                self._send_json({"error": str(exc)}, HTTPStatus.INTERNAL_SERVER_ERROR)

    return MiaoHandler


def sq_ro(db_path: Path) -> sqlite3.Connection:
    return mq.connect_ro(db_path)


def _start_daily_auto_scheduler(db_path: Path, stop_event: threading.Event, enable_hourly: bool = False) -> None:
    """Background daemon:
    - Always runs daily settled backfill at 09:05 (and retries at 12:05 if missing).
    - When enable_hourly=True (e.g. Docker/NAS deployment without launchd), also runs
      enabled hourly jobs at :00 each hour.
    """
    attempted_daily_slots: set[str] = set()
    attempted_hourly_slots: set[str] = set()

    def loop() -> None:
        while not stop_event.wait(20.0):
            try:
                now = datetime.now(CN)
                slot = now.strftime("%Y-%m-%d-%H")
                if enable_hourly and 1 <= now.hour <= 23 and 0 <= now.minute <= 4 and slot not in attempted_hourly_slots:
                    with _SYNC_LOCK:
                        busy = bool(_ACTIVE_SYNC["running"])
                    if not busy:
                        attempted_hourly_slots.add(slot)
                        print(f"[{now.strftime('%H:%M:%S')}] 容器内置整点调度触发：{slot}:00", flush=True)
                        _trigger_async_sync(db_path, "watched_hourly")
                if now.hour in (9, 12) and 5 <= now.minute <= 20:
                    if slot in attempted_daily_slots:
                        continue
                    with _SYNC_LOCK:
                        if _ACTIVE_SYNC["running"]:
                            continue
                    missing = collector.find_missing_daily_dates(db_path, lookback_days=7)
                    attempted_daily_slots.add(slot)
                    if missing:
                        print(f"[{now.strftime('%H:%M:%S')}] 内置定时触发 {now.hour:02d}:05 日结补抓（待补 {len(missing)} 天）", flush=True)
                        _trigger_async_daily_backfill(db_path, lookback_days=7)
            except Exception:
                pass

    threading.Thread(target=loop, name="miao-daily-scheduler", daemon=True).start()


def _is_miao_running(port: int) -> bool:
    try:
        with urlopen(f"http://127.0.0.1:{port}/api/update/status", timeout=1.5) as resp:
            return resp.status == 200
    except Exception:
        return False


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8", errors="replace")
            except Exception:
                pass
    raw_argv = list(sys.argv[1:] if argv is None else argv)
    p = argparse.ArgumentParser(description="启动喵助理本地数据看板服务。")
    p.add_argument("--db", type=Path, default=DEFAULT_DB)
    p.add_argument("--host", default=os.environ.get("MIAO_HOST") or "127.0.0.1")
    p.add_argument("--port", type=int, default=int(os.environ.get("MIAO_PORT") or "4320"))
    p.add_argument("--open", action="store_true")
    args = p.parse_args(raw_argv)
    password = (os.environ.get("MIAO_PASSWORD") or "").strip()
    enable_hourly = (os.environ.get("MIAO_ENABLE_HOURLY_SCHEDULER") or "").strip().lower() in ("1", "true", "yes")

    restart_state = {"requested": False}
    server_holder: list[ThreadingHTTPServer] = []

    def request_restart() -> None:
        if restart_state["requested"]:
            return
        restart_state["requested"] = True

        def _shutdown() -> None:
            time.sleep(0.5)
            if server_holder:
                server_holder[0].shutdown()

        threading.Thread(target=_shutdown, daemon=True).start()

    def request_shutdown() -> None:
        def _shutdown() -> None:
            time.sleep(0.4)
            if server_holder:
                server_holder[0].shutdown()

        threading.Thread(target=_shutdown, daemon=True).start()

    display_host = "127.0.0.1" if args.host in ("0.0.0.0", "") else args.host
    url = f"http://{display_host}:{args.port}/"
    try:
        server = ThreadingHTTPServer(
            (args.host, args.port),
            make_handler(
                args.db,
                on_restart=request_restart,
                on_shutdown=request_shutdown,
                port=args.port,
                password=password,
            ),
        )
    except OSError:
        if args.host == "127.0.0.1" and _is_miao_running(args.port):
            print(f"🐱 喵助理已在后台运行：{url}")
            if args.open:
                webbrowser.open(url)
            return 0
        raise

    server_holder.append(server)
    sysops.restore_keep_awake_on_startup(args.db.parent)
    scheduler_stop = threading.Event()
    _start_daily_auto_scheduler(args.db, scheduler_stop, enable_hourly=enable_hourly)
    print(f"🐱 喵助理已启动：http://{args.host}:{args.port}/" + (" (已启用访问密码)" if password else ""))
    print(f"数据源：{args.db}" + (" | 内置整点采集已开启" if enable_hourly else ""))
    if args.open:
        webbrowser.open(url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n喵助理服务已停止。")
    finally:
        scheduler_stop.set()
        sysops._KEEP_AWAKE_MGR.stop()
        server.server_close()

    if restart_state["requested"]:
        restart_cmd = [sys.executable, "-X", "utf8", "-m", "miao.server", *[a for a in raw_argv if a != "--open"]]
        print(f"更新完成，正在重启喵助理：{' '.join(restart_cmd)}")
        subprocess.Popen(restart_cmd, cwd=str(ROOT))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
