#!/usr/bin/env python3
"""Scripted, zero-agent local data sync CLI for alimama + sycm -> SQLite warehouse.

Uses only Python's standard library and directly invokes the local tb/sycm CLI scripts
(no MCP client or Agent required). Strictly read-only against merchant platforms.

Examples:
  python3 scripts/sync_shop_data.py status
  python3 scripts/sync_shop_data.py doctor
  python3 scripts/sync_shop_data.py live --shop 索利诺旗舰店
  python3 scripts/sync_shop_data.py history --shop 索利诺旗舰店 --days 7
  python3 scripts/sync_shop_data.py all --shop 索利诺旗舰店
"""
from __future__ import annotations

import argparse
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
import json
import os
from pathlib import Path
import re
import shutil
import sqlite3
import subprocess
import sys
from tempfile import TemporaryDirectory
import time

if __package__:
    from .shop_data import DEFAULT_DB, parse_snapshot, save as save_live_rank
    from .shop_warehouse import (
        AD_METRICS,
        LABELS,
        SYCM_METRICS,
        WAREHOUSE,
        from_keys,
        get_ad,
        row as wh_row,
        save_batch,
        time_at,
        whole,
    )
else:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from shop_data import DEFAULT_DB, parse_snapshot, save as save_live_rank
    from shop_warehouse import (
        AD_METRICS,
        LABELS,
        SYCM_METRICS,
        WAREHOUSE,
        from_keys,
        get_ad,
        row as wh_row,
        save_batch,
        time_at,
        whole,
    )

ROOT = Path(__file__).resolve().parent.parent
CN = timezone(timedelta(hours=8))
DEFAULT_EXTENSION_ID = "gifdenhgccikkfbodclkdbohicghfhco"
DEFAULT_SYCM_ROOT = ROOT.parent / "sycm-cli"
STOP_RE = re.compile(
    r"滑块|验证码|操作过于频繁|请重新登录|异常请求|风控|captcha|risk control|not logged in|登录失效|未登录",
    re.I,
)
LIVE_AD_SCENES = {"promow": "wholesite", "promok": "keyword", "promoc": "crowd"}


def _platform_message(payload: dict) -> str:
    info = payload.get("info") or {}
    return " ".join(str(x) for x in (payload.get("message"), payload.get("msg"), info.get("message")) if x)


def _infer_shop(db_path: Path, explicit: str | None) -> str:
    if explicit:
        return explicit
    if db_path.is_file():
        with sqlite3.connect(f"file:{db_path}?mode=ro", uri=True) as conn:
            r = conn.execute("SELECT shop FROM warehouse_batch LIMIT 1").fetchone()
            if r:
                return r[0]
            r = conn.execute("SELECT shop_name FROM live_item_batch LIMIT 1").fetchone()
            if r:
                return r[0]
    raise SystemExit("请通过 --shop 指定店铺名称（本地库尚未记录默认店铺）。")


def _tb_env(extension_id: str, mode: str) -> dict[str, str]:
    env = dict(os.environ, PYTHONUTF8="1", PYTHONIOENCODING="utf-8")
    if mode == "extension":
        env["SYCM_MODE"] = "extension"
        env["ALIMAMA_MODE"] = "extension"
        if extension_id:
            env["SYCM_ONLY_EXTENSION_IDS"] = extension_id
            env["ALIMAMA_ONLY_EXTENSION_IDS"] = extension_id
    return env


def _tb_launcher(platform: str, sycm_root: Path) -> Path:
    base = sycm_root if platform == "sycm" else ROOT
    script = base / "scripts" / ("tb.cmd" if os.name == "nt" else "tb.sh")
    if not script.is_file():
        raise FileNotFoundError(f"未找到 {platform} 命令行入口：{script}")
    return script


def _run_tb_export(
    platform: str,
    sycm_root: Path,
    command: str,
    args: list[str],
    dest: Path,
    *,
    extension_id: str,
    mode: str,
    timeout: int,
    dry_run: bool,
) -> bool:
    launcher = _tb_launcher(platform, sycm_root)
    temp = dest.with_suffix(".incoming.json")
    argv = [str(launcher), platform, command, *args, "--out", str(temp)]
    if dry_run:
        print(f"[DRY-RUN] {' '.join(argv)}")
        return True
    temp.unlink(missing_ok=True)
    try:
        proc = subprocess.run(
            argv,
            cwd=str(sycm_root if platform == "sycm" else ROOT),
            env=_tb_env(extension_id, mode),
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
        combined = f"{proc.stdout}\n{proc.stderr}"
        if STOP_RE.search(combined):
            print(f"[{platform}] {dest.stem}：命中登录/风控提示，已立即停止。", flush=True)
            return False
        if proc.returncode != 0 or not temp.is_file():
            err_tail = (proc.stderr or proc.stdout).strip().splitlines()[-3:]
            print(f"[{platform}] {dest.stem}：采集失败 (code={proc.returncode}) {' | '.join(err_tail)}", flush=True)
            return False
        try:
            payload = json.loads(temp.read_text(encoding="utf-8"))
        except (ValueError, OSError):
            print(f"[{platform}] {dest.stem}：输出 JSON 不可读，已停止。", flush=True)
            return False
        if isinstance(payload, dict) and STOP_RE.search(_platform_message(payload)):
            print(f"[{platform}] {dest.stem}：平台返回登录/风控提示，已停止。", flush=True)
            return False
        temp.replace(dest)
        print(f"[{platform}] {dest.stem}：已暂存", flush=True)
        return True
    except subprocess.TimeoutExpired:
        print(f"[{platform}] {dest.stem}：超时 ({timeout}s)，已停止。", flush=True)
        return False
    finally:
        temp.unlink(missing_ok=True)


def history_specs(platform: str, start: date, end: date, today: date, snapshots: bool) -> list[tuple[str, str, list[str]]]:
    specs: list[tuple[str, str, list[str]]] = []
    a, b = start.isoformat(), end.isoformat()
    if platform == "sycm":
        specs.append(("shopdaily", "home-table", ["--date", a, "--end-date", b]))
    else:
        specs.append(("adscene30", "scene-daily", ["--date", a, "--end-date", b, "--all-fields"]))
    for offset in range((end - start).days + 1):
        d = (end - timedelta(days=offset)).isoformat()
        if platform == "sycm":
            for prefix, cmd in [
                ("items", "item-list"),
                ("categories", "cate-list"),
                ("sales", "sale-shop-list"),
                ("refund", "refund-item-list"),
            ]:
                specs.append((f"{prefix}-{d}", cmd, ["--date", d, "--limit", "50"]))
        else:
            specs.append((f"plans-{d}", "report-campaign", ["--date", d, "--limit", "100", "--all-fields"]))
            specs.append((f"aditems-{d}", "report-item", ["--date", d, "--limit", "100", "--all-fields", "--offset", "0"]))
            specs.append((f"charges-{d}", "charge-summary", ["--date", d]))
    if snapshots:
        suffix = today.strftime("%Y%m%d")
        d = today.isoformat()
        if platform == "sycm":
            specs.append((f"macro{suffix}", "macro-monitor", []))
        else:
            for tag, cmd in [
                ("promow", "promo-wholesite"),
                ("promok", "promo-keyword"),
                ("promoc", "promo-crowd"),
                (f"units{suffix}", "promo-units"),
            ]:
                extra = [] if cmd == "promo-units" else ["--limit", "100"]
                specs.append((tag, cmd, ["--status", "start", "pause", "end", *extra]))
            for tag, dim in [("adlive", "date"), ("adliveplan", "campaign")]:
                specs.append((f"{tag}{suffix}", "report-realtime", ["--date", d, "--dim", dim, "--limit", "100", "--all-fields"]))
    return specs


def _verified_live_ad_batches(stage: Path, shop: str, day: str) -> list[tuple]:
    batches = []
    for name in (*LIVE_AD_SCENES, "adliveplan"):
        path = stage / f"{name}.json"
        stamp = time_at(path)
        data = get_ad(json.loads(path.read_text(encoding="utf-8")))
        count, entries = whole(data["count"]), data["list"]
        if stamp[:10] != day or not isinstance(entries, list) or len(entries) != count:
            raise ValueError(f"万相台 {name} 日期不一致或未取得全量计划列表 ({len(entries)}/{count})")
        live = name == "adliveplan"
        if live and entries:
            totals = data.get("totalData")
            if not isinstance(totals, list) or len(totals) != 1:
                raise ValueError("万相台计划实时报表缺少对账合计")
            for key, scale in [("charge", "0.01"), ("adPv", "1"), ("click", "1")]:
                actual = sum((Decimal(str(r[key])) for r in entries), Decimal(0))
                if actual.quantize(Decimal(scale)) != Decimal(str(totals[0][key])).quantize(Decimal(scale)):
                    raise ValueError(f"万相台实时计划合计未对平：{key}")
        rows = []
        for r in entries:
            key = str(r["campaignId"])
            if not key.isascii() or not key.isdigit():
                raise ValueError(f"计划 ID 无效：{key}")
            attrs = from_keys(
                r,
                "sceneId", "bizCode", "originalSceneId", "originalSceneName", "scene1Name",
                "displayStatus", "onlineStatus", "gmtModified", "dayBudget", "totalBudget",
                "launchPeriodDisplayTime",
            )
            if not live and "displayStatus" not in attrs:
                raise ValueError("计划管理列表缺少 displayStatus")
            rows.append(wh_row(key, r["campaignName"], attrs, r if live else None, AD_METRICS))
        dataset = "alimama.live_campaigns" if live else "alimama.campaign_status"
        scope = stamp if live else f"{LIVE_AD_SCENES[name]}/{stamp}"
        batches.append(((shop, dataset, day, scope), stamp, rows, count))
    return batches


def cmd_status(args: argparse.Namespace) -> int:
    db = args.db
    if not db.is_file():
        print(f"本地数据库尚不存在：{db}")
        return 1
    with sqlite3.connect(f"file:{db}?mode=ro", uri=True) as conn:
        conn.row_factory = sqlite3.Row
        rows = conn.execute(
            """
            SELECT dataset, first_date, last_date, row_count, counted_batches, reported_batches, gap_batches
            FROM warehouse_coverage
            ORDER BY dataset
            """
        ).fetchall()
    print(f"数据库：{db}\n")
    print(f"{'数据集':<26} {'起始日':<12} {'最新日':<12} {'行数':>7} {'缺口':>5}")
    print("-" * 68)
    for r in rows:
        print(
            f"{r['dataset']:<26} {(r['first_date'] or '-'):<12} {(r['last_date'] or '-'):<12} "
            f"{r['row_count']:>7} {r['gap_batches']:>5}"
        )
    return 0


def cmd_doctor(args: argparse.Namespace) -> int:
    rc = 0
    platforms = ("alimama", "sycm") if args.platform == "both" else (args.platform,)
    for p in platforms:
        try:
            launcher = _tb_launcher(p, args.sycm_root)
        except FileNotFoundError as exc:
            print(f"[{p}] {exc}")
            rc = 1
            continue
        print(f"=== 检查 {p} ===")
        proc = subprocess.run(
            [str(launcher), p, "doctor"],
            cwd=str(args.sycm_root if p == "sycm" else ROOT),
            env=_tb_env(args.extension_id, args.mode),
            check=False,
        )
        if proc.returncode != 0:
            rc = proc.returncode
    return rc


def _resolve_history_range(db: Path, shop: str, start: date | None, end: date | None, days: int | None) -> tuple[date, date]:
    yesterday = datetime.now(CN).date() - timedelta(days=1)
    if start or end:
        e = end or yesterday
        s = start or (e - timedelta(days=(days or 1) - 1))
        return s, e
    if days:
        return yesterday - timedelta(days=days - 1), yesterday
    # Auto incremental: look up max(report_date) in sycm.daily_shop / alimama.daily_charge
    if db.is_file():
        with sqlite3.connect(f"file:{db}?mode=ro", uri=True) as conn:
            r = conn.execute(
                """
                SELECT MIN(last_d) FROM (
                  SELECT MAX(report_date) AS last_d FROM warehouse_batch
                  WHERE shop = ? AND dataset IN ('sycm.daily_shop', 'alimama.daily_charge') AND row_count > 0
                  GROUP BY dataset
                )
                """,
                (shop,),
            ).fetchone()
            if r and r[0]:
                next_day = date.fromisoformat(r[0]) + timedelta(days=1)
                if next_day <= yesterday:
                    return next_day, yesterday
                return yesterday, yesterday
    return yesterday, yesterday


def cmd_history(args: argparse.Namespace) -> int:
    shop = _infer_shop(args.db, args.shop)
    today = datetime.now(CN).date()
    start, end = _resolve_history_range(args.db, shop, args.start, args.end, args.days)
    if end >= today or start > end or (end - start).days >= 30:
        raise SystemExit(f"历史日期范围不合法：{start} ~ {end}（仅支持截止昨天且单批不超过 30 天）")

    print(f"准备同步历史数据：店铺={shop}，区间={start} ~ {end}，平台={args.platform}，附带快照={args.snapshots}")
    os.umask(0o077)
    platforms = ("sycm", "alimama") if args.platform == "both" else (args.platform,)

    def _run_in_stage(stage: Path) -> int:
        for p in platforms:
            specs = history_specs(p, start, end, today, args.snapshots)
            for name, cmd, cmd_args in specs:
                ok = _run_tb_export(
                    p, args.sycm_root, cmd, cmd_args, stage / f"{name}.json",
                    extension_id=args.extension_id, mode=args.mode, timeout=args.timeout, dry_run=args.dry_run,
                )
                if not ok:
                    print(f"历史采集在 [{p}] {name} 中断；请检查浏览器登录状态后重试。")
                    return 2
                if not args.dry_run:
                    time.sleep(args.delay)
        if args.dry_run:
            print(f"[DRY-RUN] python3 scripts/shop_warehouse.py {stage} --shop {shop} --db {args.db} --start {start} --end {end}")
            return 0
        imp = subprocess.run(
            [
                sys.executable, str(ROOT / "scripts" / "shop_warehouse.py"),
                str(stage), "--shop", shop, "--db", str(args.db),
                "--start", start.isoformat(), "--end", end.isoformat(),
            ],
            check=False,
        )
        return imp.returncode

    if args.stage:
        args.stage.mkdir(parents=True, exist_ok=True, mode=0o700)
        return _run_in_stage(args.stage)
    with TemporaryDirectory(prefix="shop-sync-hist-") as tmp:
        return _run_in_stage(Path(tmp).resolve())


def _live_flow_item_ids(db_path: Path, shop: str, explicit_items: str | None) -> list[tuple[str, str]]:
    """Return list of (item_id, title) for live single-link traffic source sync."""
    if explicit_items:
        ids = [x.strip() for x in explicit_items.split(",") if x.strip()]
        titles: dict[str, str] = {}
        if db_path.is_file():
            with sqlite3.connect(f"file:{db_path}?mode=ro", uri=True) as conn:
                for r in conn.execute("SELECT item_id, title FROM latest_qn_catalog WHERE shop = ?", (shop,)):
                    titles[r[0]] = r[1]
        return [(iid, titles.get(iid, iid)) for iid in ids]
    if not db_path.is_file():
        return []
    with sqlite3.connect(f"file:{db_path}?mode=ro", uri=True) as conn:
        rows = conn.execute(
            """
            SELECT item_id, title FROM latest_qn_catalog
            WHERE shop = ? AND state = '出售中'
            ORDER BY COALESCE(CAST(sales_30d AS INTEGER), 0) DESC, item_id
            """,
            (shop,),
        ).fetchall()
        return [(r[0], r[1] or r[0]) for r in rows]


def _parse_live_flow_rows(item_id: str, item_title: str, payload: dict) -> tuple[str | None, list[tuple]]:
    """Flatten /flow/v6/live/item/source/v3.json tree into warehouse rows."""
    if payload.get("code") != 0:
        raise ValueError(f"单品流量来源接口返回错误：{payload.get('message') or payload.get('code')}")
    data_obj = payload.get("data")
    update_time = data_obj.get("updateTime") if isinstance(data_obj, dict) else None
    nodes = data_obj if isinstance(data_obj, list) else (data_obj.get("data") if isinstance(data_obj, dict) else [])

    def _val(obj, key):
        v = obj.get(key)
        return v.get("value") if isinstance(v, dict) else v

    out_rows: list[tuple] = []

    def walk(children: list, path_parts: list[str]) -> None:
        for n in children or []:
            page_id = str(_val(n, "pageId") or "").strip()
            page_name = str(_val(n, "pageName") or page_id).strip()
            if not page_id:
                continue
            cur_path = [*path_parts, page_name]
            level = _val(n, "pageLevel")
            p_page_id = str(_val(n, "pPageId") or "")
            uv_obj = n.get("uv") if isinstance(n.get("uv"), dict) else {}
            metrics_src = {
                "uv": _val(n, "uv"),
                "uvRatio": uv_obj.get("ratio"),
                "payByrCnt": _val(n, "payByrCnt"),
                "payAmt": _val(n, "payAmt"),
                "payRate": _val(n, "payRate"),
                "orderByrCnt": _val(n, "orderByrCnt"),
                "orderAmt": _val(n, "orderAmt"),
                "crtRate": _val(n, "crtRate"),
            }
            attrs = {
                "item_id": item_id,
                "item_title": item_title,
                "pageId": page_id,
                "pPageId": p_page_id,
                "pageLevel": level,
                "pageName": page_name,
                "path": " > ".join(cur_path),
                "device": "mobile",
                "updateTime": update_time or "",
            }
            entity_id = f"{item_id}:{page_id}"
            out_rows.append(wh_row(entity_id, f"{item_title} | {page_name}", attrs, metrics_src, SYCM_METRICS))
            walk(n.get("children") or [], cur_path)

    walk(nodes, [])
    return update_time, out_rows


def _run_sycm_live_flow(
    sycm_root: Path,
    item_id: str,
    day: str,
    dest: Path,
    *,
    extension_id: str,
    mode: str,
    timeout: int,
    dry_run: bool,
) -> bool:
    launcher = _tb_launcher("sycm", sycm_root)
    argv = [
        str(launcher), "sycm", "api", "/flow/v6/live/item/source/v3.json",
        "--param", f"itemId={item_id}",
        "--param", "device=2",
        "--param", "dateType=today",
        "--param", f"dateRange={day}|{day}",
        "--param", "page=1",
        "--param", "pageSize=50",
        "--param", "order=desc",
        "--param", "orderBy=uv",
        "--param", "indexCode=uv,orderByrCnt,orderAmt,crtRate,payByrCnt,payAmt,payRate",
    ]
    if dry_run:
        print(f"[DRY-RUN] {' '.join(argv)}")
        return True
    try:
        proc = subprocess.run(
            argv,
            cwd=str(sycm_root),
            env=_tb_env(extension_id, mode),
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
        combined = f"{proc.stdout}\n{proc.stderr}"
        if STOP_RE.search(combined):
            print(f"[sycm-flow] {item_id}：命中登录/风控提示，已停止。", flush=True)
            return False
        if proc.returncode != 0 or not proc.stdout.strip():
            print(f"[sycm-flow] {item_id}：采集失败 (code={proc.returncode})", flush=True)
            return False
        # stdout may contain leading status lines before JSON '{'
        raw_out = proc.stdout
        brace = raw_out.find("{")
        if brace < 0:
            print(f"[sycm-flow] {item_id}：未返回 JSON", flush=True)
            return False
        payload = json.loads(raw_out[brace:])
        if isinstance(payload, dict) and STOP_RE.search(_platform_message(payload)):
            print(f"[sycm-flow] {item_id}：平台返回登录/风控提示，已停止。", flush=True)
            return False
        if payload.get("code") != 0:
            print(f"[sycm-flow] {item_id}：接口返回 code={payload.get('code')} {payload.get('message', '')}", flush=True)
            return False
        dest.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        print(f"[sycm-flow] {item_id}：已暂存", flush=True)
        return True
    except (subprocess.TimeoutExpired, ValueError, OSError) as exc:
        print(f"[sycm-flow] {item_id}：异常 {exc}", flush=True)
        return False


def cmd_live(args: argparse.Namespace) -> int:
    shop = _infer_shop(args.db, args.shop)
    day = datetime.now(CN).date().isoformat()
    print(f"准备采集盘中实时数据：店铺={shop}，日期={day}，平台={args.platform}")
    os.umask(0o077)

    with TemporaryDirectory(prefix="shop-sync-live-") as tmp:
        stage = Path(tmp).resolve()
        did_sycm = False
        did_sycm_flow = False
        did_alimama = False
        had_error = False
        flow_targets: list[tuple[str, str]] = []
        flow_files: list[tuple[str, str, Path]] = []

        if args.platform in ("both", "sycm"):
            browser = shutil.which("ego-browser") or str(Path.home() / ".local/bin/ego-browser")
            if args.dry_run:
                print(f"[DRY-RUN] {browser} nodejs <scripts/collect_sycm_live.js -> {stage / 'rank-live.json'}>")
                did_sycm = True
            else:
                js = f"const SHOP={json.dumps(shop)}, OUT={json.dumps(str(stage / 'rank-live.json'))};\n"
                js += (ROOT / "scripts/collect_sycm_live.js").read_text(encoding="utf-8")
                attempts = 1 + max(0, getattr(args, "sycm_retries", 1))
                for attempt in range(1, attempts + 1):
                    (stage / "rank-live.json").unlink(missing_ok=True)
                    res = subprocess.run([browser, "nodejs"], input=js, capture_output=True, text=True, timeout=180, check=False)
                    if res.returncode == 0 and (stage / "rank-live.json").is_file():
                        did_sycm = True
                        break
                    msg = (res.stderr or res.stdout).strip()[:300]
                    if attempt < attempts:
                        print(f"[sycm] 第 {attempt}/{attempts} 次实时商品榜采集失败（{msg}），12 秒后重试...", flush=True)
                        time.sleep(12)
                    else:
                        print(f"[sycm] 实时商品榜采集失败：{msg}", flush=True)
                        had_error = True

            # Single-link live traffic source tree (direct API via extension)
            if not getattr(args, "no_flow", False):
                flow_targets = _live_flow_item_ids(args.db, shop, getattr(args, "items", None))
                for iid, title in flow_targets:
                    dest = stage / f"flow-{iid}.json"
                    ok = _run_sycm_live_flow(
                        args.sycm_root, iid, day, dest,
                        extension_id=args.extension_id, mode=args.mode, timeout=args.timeout, dry_run=args.dry_run,
                    )
                    if ok:
                        flow_files.append((iid, title, dest))
                        did_sycm_flow = True
                    else:
                        had_error = True
                    if not args.dry_run:
                        time.sleep(args.delay)

        if args.platform in ("both", "alimama"):
            ad_specs = [
                *((k, f"promo-{sc}", ["--status", "start", "pause", "end", "--limit", "100"]) for k, sc in LIVE_AD_SCENES.items()),
                ("adliveplan", "report-realtime", ["--date", day, "--dim", "campaign", "--limit", "100", "--all-fields"]),
            ]
            ad_ok = True
            for name, cmd, cmd_args in ad_specs:
                ok = _run_tb_export(
                    "alimama", args.sycm_root, cmd, cmd_args, stage / f"{name}.json",
                    extension_id=args.extension_id, mode=args.mode, timeout=args.timeout, dry_run=args.dry_run,
                )
                if not ok:
                    ad_ok = False
                    had_error = True
                    break
                if not args.dry_run:
                    time.sleep(args.delay)
            if ad_ok:
                did_alimama = True

        if args.dry_run:
            print(f"[DRY-RUN] 写入本地库：{args.db}")
            return 0

        if not did_sycm and not did_sycm_flow and not did_alimama:
            return 2

        args.db.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        args.db.touch(mode=0o600, exist_ok=True)
        with sqlite3.connect(args.db) as db:
            db.executescript(WAREHOUSE)
            with db:
                db.executemany("INSERT OR IGNORE INTO dataset_catalog VALUES(?,?,?,?)", LABELS)
            if did_sycm:
                rank = json.loads((stage / "rank-live.json").read_text(encoding="utf-8"))
                _, _, rank_day, count, items, _ = parse_snapshot(rank)
                if day != rank_day or count != len(items) or "options" not in rank:
                    print("[sycm] 商品实时榜与采集日期或覆盖约定不符，跳过写入。", flush=True)
                    had_error = True
                else:
                    receipt = save_live_rank(db, rank, shop)
                    print(receipt, flush=True)
            if did_sycm_flow and flow_files:
                flow_stamp = datetime.now(CN).isoformat(timespec="seconds")
                all_flow_rows: list[tuple] = []
                for iid, title, fpath in flow_files:
                    payload = json.loads(fpath.read_text(encoding="utf-8"))
                    _, parsed = _parse_live_flow_rows(iid, title, payload)
                    all_flow_rows.extend(parsed)
                if all_flow_rows:
                    save_batch(
                        db,
                        (shop, "sycm.live_item_flow", day, flow_stamp),
                        flow_stamp,
                        all_flow_rows,
                        len(all_flow_rows),
                        note=f"单品无线端实时流量来源树（{len(flow_files)}/{len(flow_targets)} 款商品）",
                    )
                    print(f"sycm.live_item_flow {flow_stamp}：{len(all_flow_rows)} 条（{len(flow_files)} 款商品）", flush=True)
            if did_alimama:
                batches = _verified_live_ad_batches(stage, shop, day)
                for key, at, rows, n in batches:
                    save_batch(db, key, at, rows, n, note="脚本化盘中实时批次；状态与实绩各自记录采集时点")
                    print(f"{key[1]} {key[3]}：{len(rows)}/{n} 条", flush=True)
    return 2 if had_error else 0


def _run_sycm_live_overview(
    sycm_root: Path,
    item_id: str,
    day: str,
    dest: Path,
    *,
    extension_id: str,
    mode: str,
    timeout: int,
    dry_run: bool,
) -> bool:
    launcher = _tb_launcher("sycm", sycm_root)
    argv = [
        str(launcher), "sycm", "api", "/cc/live/item/sale/overview.json",
        "--param", f"itemId={item_id}",
        "--param", "device=0",
        "--param", "dateType=today",
        "--param", f"dateRange={day}|{day}",
    ]
    if dry_run:
        print(f"[DRY-RUN] {' '.join(argv)}")
        return True
    try:
        proc = subprocess.run(
            argv,
            cwd=str(sycm_root),
            env=_tb_env(extension_id, mode),
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
        combined = f"{proc.stdout}\n{proc.stderr}"
        if STOP_RE.search(combined):
            print(f"[sycm-overview] {item_id}：命中登录/风控提示，已停止。", flush=True)
            return False
        if proc.returncode != 0 or not proc.stdout.strip():
            print(f"[sycm-overview] {item_id}：采集失败 (code={proc.returncode})", flush=True)
            return False
        brace = proc.stdout.find("{")
        if brace < 0:
            print(f"[sycm-overview] {item_id}：未返回 JSON", flush=True)
            return False
        payload = json.loads(proc.stdout[brace:])
        if isinstance(payload, dict) and STOP_RE.search(_platform_message(payload)):
            print(f"[sycm-overview] {item_id}：平台返回登录/风控提示，已停止。", flush=True)
            return False
        if payload.get("code") != 0:
            print(f"[sycm-overview] {item_id}：接口返回 code={payload.get('code')} {payload.get('message', '')}", flush=True)
            return False
        dest.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        print(f"[sycm-overview] {item_id}：已暂存", flush=True)
        return True
    except (subprocess.TimeoutExpired, ValueError, OSError) as exc:
        print(f"[sycm-overview] {item_id}：异常 {exc}", flush=True)
        return False


def _parse_live_overview_row(item_id: str, item_title: str, payload: dict) -> tuple[str | None, tuple]:
    data_obj = payload.get("data") or {}
    update_time = data_obj.get("updateTime")
    metrics_dict = data_obj.get("data") or {}
    attrs = {"item_id": item_id, "updateTime": update_time or ""}
    return update_time, wh_row(item_id, item_title, attrs, metrics_dict, SYCM_METRICS)


def _watched_item_targets(db_path: Path, shop: str) -> list[tuple[str, str]]:
    if not db_path.is_file():
        return []
    with sqlite3.connect(f"file:{db_path}?mode=ro", uri=True) as conn:
        try:
            rows = conn.execute(
                """
                SELECT w.item_id, COALESCE(NULLIF(w.alias, ''), NULLIF(w.title, ''), c.title, w.item_id) AS label
                FROM watched_items w
                LEFT JOIN latest_qn_catalog c ON c.shop = w.shop AND c.item_id = w.item_id
                WHERE w.shop = ? AND w.enabled = 1
                ORDER BY w.added_at ASC, w.item_id ASC
                """,
                (shop,),
            ).fetchall()
            return [(str(r[0]), str(r[1])) for r in rows]
        except sqlite3.OperationalError:
            return []


def watch_add(db_path: Path, shop: str, item_id: str, alias: str = "") -> dict[str, str]:
    iid = item_id.strip()
    if not iid.isascii() or not iid.isdigit():
        raise ValueError(f"商品 ID 格式无效：{item_id}")
    db_path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    db_path.touch(mode=0o600, exist_ok=True)
    now = datetime.now(CN).isoformat(timespec="seconds")
    with sqlite3.connect(db_path) as db:
        db.executescript(WAREHOUSE)
        row = db.execute(
            "SELECT title FROM latest_qn_catalog WHERE shop = ? AND item_id = ?",
            (shop, iid),
        ).fetchone()
        title = row[0] if row and row[0] else ""
        with db:
            db.execute(
                """
                INSERT INTO watched_items(shop, item_id, alias, title, enabled, added_at)
                VALUES(?, ?, ?, ?, 1, ?)
                ON CONFLICT(shop, item_id) DO UPDATE SET
                  alias = CASE WHEN excluded.alias != '' THEN excluded.alias ELSE watched_items.alias END,
                  title = CASE WHEN excluded.title != '' THEN excluded.title ELSE watched_items.title END,
                  enabled = 1
                """,
                (shop, iid, alias.strip(), title, now),
            )
    return {"shop": shop, "item_id": iid, "alias": alias.strip(), "title": title or iid, "added_at": now}


def watch_remove(db_path: Path, shop: str, item_id: str) -> bool:
    if not db_path.is_file():
        return False
    with sqlite3.connect(db_path) as db:
        db.executescript(WAREHOUSE)
        with db:
            cur = db.execute("DELETE FROM watched_items WHERE shop = ? AND item_id = ?", (shop, item_id.strip()))
            return cur.rowcount > 0


def cmd_watch(args: argparse.Namespace) -> int:
    shop = _infer_shop(args.db, args.shop)
    if args.watch_action == "list":
        targets = _watched_item_targets(args.db, shop)
        if not targets:
            print(f"店铺 {shop} 当前暂无关注商品。用 ./scripts/sync.sh watch add <商品ID> 添加。")
            return 0
        print(f"店铺 {shop} 关注商品（共 {len(targets)} 款）：")
        for iid, label in targets:
            print(f"  {iid}  {label}")
        return 0
    if args.watch_action == "add":
        rec = watch_add(args.db, shop, args.item_id, args.alias or "")
        print(f"已添加关注商品：{rec['item_id']} ({rec['alias'] or rec['title']})")
        return 0
    if args.watch_action == "remove":
        ok = watch_remove(args.db, shop, args.item_id)
        print(f"{'已移除' if ok else '未找到'}关注商品：{args.item_id}")
        return 0
    return 1


def cmd_link(args: argparse.Namespace) -> int:
    """Minimal 3-API real-time sync for watched product(s): overview + flow + live campaigns."""
    shop = _infer_shop(args.db, args.shop)
    day = datetime.now(CN).date().isoformat()
    if args.items:
        targets = _live_flow_item_ids(args.db, shop, args.items)
    else:
        targets = _watched_item_targets(args.db, shop)
    if not targets:
        raise SystemExit("当前没有关注商品。请先运行 ./scripts/sync.sh watch add <商品ID> 或通过 --items 指定。")
    print(f"关注商品实时采集：店铺={shop}，日期={day}，链接={[t[0] for t in targets]}", flush=True)
    os.umask(0o077)

    with TemporaryDirectory(prefix="shop-sync-link-") as tmp:
        stage = Path(tmp).resolve()
        overview_files: list[tuple[str, str, Path]] = []
        flow_files: list[tuple[str, str, Path]] = []
        did_ad = False
        had_error = False

        # 1. SYCM single-item live overview (direct API)
        for iid, title in targets:
            dest = stage / f"overview-{iid}.json"
            if _run_sycm_live_overview(
                args.sycm_root, iid, day, dest,
                extension_id=args.extension_id, mode=args.mode, timeout=args.timeout, dry_run=args.dry_run,
            ):
                overview_files.append((iid, title, dest))
            else:
                had_error = True
            if not args.dry_run:
                time.sleep(args.delay)

        # 2. SYCM single-item live flow source tree (direct API)
        for iid, title in targets:
            dest = stage / f"flow-{iid}.json"
            if _run_sycm_live_flow(
                args.sycm_root, iid, day, dest,
                extension_id=args.extension_id, mode=args.mode, timeout=args.timeout, dry_run=args.dry_run,
            ):
                flow_files.append((iid, title, dest))
            else:
                had_error = True
            if not args.dry_run:
                time.sleep(args.delay)

        # 3. Alimama live campaigns (1 API call for the whole account)
        if _run_tb_export(
            "alimama", args.sycm_root, "report-realtime",
            ["--date", day, "--dim", "campaign", "--limit", "100", "--all-fields"],
            stage / "adliveplan.json",
            extension_id=args.extension_id, mode=args.mode, timeout=args.timeout, dry_run=args.dry_run,
        ):
            did_ad = True
        else:
            had_error = True

        if args.dry_run:
            print(f"[DRY-RUN] 写入本地库：{args.db}")
            return 0

        if not overview_files and not flow_files and not did_ad:
            return 2

        args.db.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        args.db.touch(mode=0o600, exist_ok=True)
        with sqlite3.connect(args.db) as db:
            db.executescript(WAREHOUSE)
            with db:
                db.executemany("INSERT OR IGNORE INTO dataset_catalog VALUES(?,?,?,?)", LABELS)
            stamp = datetime.now(CN).isoformat(timespec="seconds")
            if overview_files:
                ov_rows = []
                for iid, title, path in overview_files:
                    _, r = _parse_live_overview_row(iid, title, json.loads(path.read_text(encoding="utf-8")))
                    ov_rows.append(r)
                save_batch(
                    db, (shop, "sycm.live_item_overview", day, stamp), stamp, ov_rows, len(ov_rows),
                    note=f"极简单品实时总览（{len(ov_rows)} 款商品）",
                )
                print(f"sycm.live_item_overview {stamp}：{len(ov_rows)} 条", flush=True)
            if flow_files:
                fl_rows = []
                for iid, title, path in flow_files:
                    _, parsed = _parse_live_flow_rows(iid, title, json.loads(path.read_text(encoding="utf-8")))
                    fl_rows.extend(parsed)
                if fl_rows:
                    save_batch(
                        db, (shop, "sycm.live_item_flow", day, stamp), stamp, fl_rows, len(fl_rows),
                        note=f"极简单品实时流量来源树（{len(flow_files)} 款商品）",
                    )
                    print(f"sycm.live_item_flow {stamp}：{len(fl_rows)} 条（{len(flow_files)} 款商品）", flush=True)
            if did_ad:
                path = stage / "adliveplan.json"
                ad_stamp = time_at(path)
                data = get_ad(json.loads(path.read_text(encoding="utf-8")))
                count, entries = whole(data["count"]), data["list"]
                if ad_stamp[:10] == day and isinstance(entries, list) and len(entries) == count:
                    rows = []
                    for r in entries:
                        key = str(r["campaignId"])
                        attrs = from_keys(
                            r, "sceneId", "bizCode", "originalSceneId", "originalSceneName", "scene1Name",
                            "displayStatus", "onlineStatus", "gmtModified", "dayBudget", "totalBudget",
                        )
                        rows.append(wh_row(key, r["campaignName"], attrs, r, AD_METRICS))
                    save_batch(
                        db, (shop, "alimama.live_campaigns", day, ad_stamp), ad_stamp, rows, count,
                        note="极简单链接模式附带计划实时表现",
                    )
                    print(f"alimama.live_campaigns {ad_stamp}：{len(rows)}/{count} 条", flush=True)
                else:
                    print("[alimama] 实时计划列表校验未通过，跳过写入。", flush=True)
                    had_error = True
    return 2 if had_error else 0


def cmd_all(args: argparse.Namespace) -> int:
    shop = _infer_shop(args.db, args.shop)
    yesterday = datetime.now(CN).date() - timedelta(days=1)
    need_history = True
    if not args.start and not args.end and not args.days and args.db.is_file():
        with sqlite3.connect(f"file:{args.db}?mode=ro", uri=True) as conn:
            r = conn.execute(
                """
                SELECT MIN(last_d) FROM (
                  SELECT MAX(report_date) AS last_d FROM warehouse_batch
                  WHERE shop = ? AND dataset IN ('sycm.daily_shop', 'alimama.daily_charge') AND row_count > 0
                  GROUP BY dataset
                )
                """,
                (shop,),
            ).fetchone()
            if r and r[0] and date.fromisoformat(r[0]) >= yesterday:
                need_history = False
                print(f"历史数据已覆盖至昨天 ({r[0]})，跳过历史补采。")
    if need_history:
        rc = cmd_history(args)
        if rc != 0:
            return rc
    return cmd_live(args)


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="脚本化采集万相台/生意参谋数据并入库到本地 SQLite。")
    p.add_argument("--db", type=Path, default=DEFAULT_DB, help=f"SQLite 数据库路径（默认 {DEFAULT_DB}）")
    p.add_argument("--shop", help="店铺名称（默认自动读取库中已有店铺）")
    p.add_argument("--sycm-root", type=Path, default=DEFAULT_SYCM_ROOT, help="相邻 sycm-cli 目录路径")
    p.add_argument("--extension-id", default=DEFAULT_EXTENSION_ID, help="取数桥扩展 ID")
    p.add_argument("--mode", choices=("auto", "extension"), default="extension", help="取数通道模式（默认 extension）")
    p.add_argument("--timeout", type=int, default=90, help="单条平台请求超时秒数")
    p.add_argument("--delay", type=float, default=1.2, help="请求间隔秒数")

    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("status", help="查看本地数据库覆盖状态（不访问平台）")

    p_doc = sub.add_parser("doctor", help="检查平台登录与取数桥状态")
    p_doc.add_argument("--platform", choices=("both", "alimama", "sycm"), default="both")

    for name, help_text in [("history", "同步历史日结报表并入库"), ("all", "增量补齐历史 + 采集最新盘中实时")]:
        sp = sub.add_parser(name, help=help_text)
        sp.add_argument("--platform", choices=("both", "alimama", "sycm"), default="both")
        sp.add_argument("--start", type=date.fromisoformat, help="起始日期 YYYY-MM-DD")
        sp.add_argument("--end", type=date.fromisoformat, help="结束日期 YYYY-MM-DD（最晚为昨天）")
        sp.add_argument("--days", type=int, help="回补最近 N 天（截止昨天）")
        sp.add_argument("--snapshots", action="store_true", help="历史同步时附带拉取今日快照")
        sp.add_argument("--stage", type=Path, help="指定暂存目录（便于断点排查）")
        sp.add_argument("--dry-run", action="store_true", help="仅打印计划执行的采集命令，不发请求")

    p_live = sub.add_parser("live", help="采集并入库今日盘中实时数据（商品榜 + 单品实时流量来源 + 计划实时/状态）")
    p_live.add_argument("--platform", choices=("both", "alimama", "sycm"), default="both")
    p_live.add_argument("--items", help="指定采集实时流量来源的商品 ID（逗号分隔；默认全部在售商品）")
    p_live.add_argument("--no-flow", action="store_true", help="跳过单品实时流量来源采集")
    p_live.add_argument("--dry-run", action="store_true", help="仅打印计划执行的采集命令，不发请求")

    p_link = sub.add_parser("link", help="关注商品实时采集（仅 3 个纯 API：单品实时总览 + 单品流量来源 + 计划实时；默认采集全部关注商品）")
    p_link.add_argument("--items", help="临时指定商品 ID（逗号分隔；不传则自动读取全部关注商品）")
    p_link.add_argument("--dry-run", action="store_true", help="仅打印计划执行的采集命令，不发请求")

    p_watch = sub.add_parser("watch", help="管理关注商品列表（list / add / remove）")
    wsub = p_watch.add_subparsers(dest="watch_action", required=True)
    wsub.add_parser("list", help="列出当前关注商品")
    wa = wsub.add_parser("add", help="添加关注商品")
    wa.add_argument("item_id", help="商品 ID")
    wa.add_argument("--alias", default="", help="自定义备注名（如 188主推）")
    wr = wsub.add_parser("remove", help="移除关注商品")
    wr.add_argument("item_id", help="商品 ID")
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    handlers = {
        "status": cmd_status,
        "doctor": cmd_doctor,
        "history": cmd_history,
        "live": cmd_live,
        "link": cmd_link,
        "watch": cmd_watch,
        "all": cmd_all,
    }
    return handlers[args.cmd](args)


if __name__ == "__main__":
    raise SystemExit(main())
