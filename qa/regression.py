import contextlib
import csv
from datetime import datetime, timedelta
import errno
import http.client
import json
import os
from pathlib import Path
import re
import socket
import sqlite3
import subprocess
import sys
import threading
import time
import traceback
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from miao import collector, notify, query, server
from miao.schema import ensure_miao_schema
from qa.reused import probe as source

DAY, LIVE, ITEM, SHOP = source.DAY, source.LIVE, source.ITEM, source.SHOP
CHANNELS = ("qa-daily-a", "qa-daily-b")
CASES = {
    "normal": {"repeat_mapping": True},
    "alert": {"previous": [(0, 0), (0, 0)]},
    "zero_spend": {"final": [(0, 400), (0, 100)]},
    "zero_attribution": {"final": [(100, 0), (100, 0)]},
    "missing_field": {"final": [(100, None), (100, None)]},
    "missing_one_field": {"final": [(100, 400), (100, None)]},
    "missing_ad": {"final": []},
    "missing_gmv": {"gmv": None},
    "negative": {"previous": [(130, 420), (70, 40)]},
    "negative_daily": {"final": [(-30, -20), (30, 60)]},
    "gap": {"previous": [(20, 150), (100, 100)], "hours": ("08", "10")},
    "cross_source": {"previous": [(20, 150), (100, 100)]},
    "duplicate": {"final": [(100, 400), (100, 400)], "order_id": "fixture-order-1"},
    "shared_plan": {"second_item": True},
    "rounding": {"final": [(80, 250), (0, 0)]},
    "window": {},
    "seven": {},
    "unknown_mapping": {},
}


def save(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n")


def denied(*args, **kwargs):
    raise AssertionError("Unexpected QA transport or collector invocation")


def isolation():
    with socket.socket() as probe:
        result = probe.connect_ex(("192.0.2.1", 443))
    if result != errno.EPERM:
        raise RuntimeError(f"OS sandbox egress test returned {result}, expected EPERM")
    if Path.home() != Path(os.environ["HOME"]) or not Path.home().name == "home":
        raise RuntimeError("Synthetic HOME is required")
    try:
        os.listdir(os.environ["QA_HOST_HOME"])
    except PermissionError:
        pass
    else:
        raise RuntimeError("Product-independent home isolation check failed")


@contextlib.contextmanager
def fake_integrations(fetch=denied, send=denied):
    with contextlib.ExitStack() as stack:
        stack.enter_context(patch.object(collector, "_call_json_cli", side_effect=fetch))
        stack.enter_context(patch.object(collector, "_run_json_cli", side_effect=denied))
        stack.enter_context(patch.object(notify, "send_bark", side_effect=send))
        for name in ("send_feishu", "send_dingtalk", "urlopen"):
            stack.enter_context(patch.object(notify, name, side_effect=denied))
        yield


def config(db, subscriptions):
    notify.save_notify_config(db, {
        "enabled": True, "hourly_report": {"only_scheduled": True},
        "channel_instances": [
            {"id": channel, "type": "bark", "scenes": scenes,
             "config": {"device_key": channel, "server_url": "http://127.0.0.1:1"}}
            for channel, scenes in subscriptions.items()
        ],
    })


def capture(events, clock=lambda: None, fail=lambda _: False):
    def send(cfg, title, body, **kwargs):
        channel = cfg["device_key"]
        ok = not fail(channel)
        events.append({"channel": channel, "title": title, "body": body,
                       "slot": clock(), "ok": ok, "pid": os.getpid(), **kwargs})
        return {"ok": ok, "error": None if ok else "QA synthetic channel failure"}
    return send


def daily_seed(db, mode):
    with sqlite3.connect(db) as conn:
        ensure_miao_schema(conn)
        source.watch(conn, [ITEM])
        source.batch(conn, "alimama.promo_units", DAY, "map", [
            (f"map{n}", {"campaign_id": f"plan{n}", "item_id": ITEM}, {}) for n in range(2)
        ])
        for d in range(20, 27):
            day = f"2026-11-{d}"
            if day == DAY and mode in ("fills", "partial_then_ready"):
                continue
            source.batch(conn, "sycm.daily_items", day, "rank", source.items(1000))
            source.batch(conn, "alimama.campaigns", day, "15d", source.campaigns(source.NORMAL))
            source.batch(conn, "sycm.daily_item_flow", day, f"day:{day}:{ITEM}", [], status="empty")
    config(db, {ch: ["daily_summary"] for ch in CHANNELS})


def schedule_phase(folder, mode, phase):
    db = folder / "daily.sqlite"
    now = [8, 59]
    events, fetches = [], []
    ticks = {
        "initial": [(8, 59), (9, 4), (9, 5), (9, 6), (12, 5), (12, 6)],
        "restart": [(9, 5), (9, 6), (12, 5), (12, 6)],
        "race-a": [(9, 5)], "race-b": [(9, 5)],
    }[phase]

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return cls(2026, 11, 27, *now, tzinfo=tz)

    done = threading.Event()

    class Ticks:
        def __init__(self):
            self.ticks = iter(ticks)

        def wait(self, _):
            deadline = time.monotonic() + 10
            while server._sync_snapshot(db)["running"]:
                if time.monotonic() > deadline:
                    raise TimeoutError("Asynchronous backfill did not finish")
                time.sleep(0.01)
            tick = next(self.ticks, None)
            if tick is None:
                done.set()
                return True
            now[:] = tick
            if phase.startswith("race"):
                observed = None
                with sqlite3.connect(db, timeout=0) as conn:
                    try:
                        conn.execute("BEGIN IMMEDIATE")
                    except sqlite3.OperationalError as exc:
                        observed = str(exc)
                save(folder / (phase + "-entered.json"), {"pid": os.getpid(), "immediate": observed})
            return False

    def fetch(platform, args, **kwargs):
        fetches.append({"slot": now[:], "platform": platform, "args": args})
        if args[0] == "item-list":
            return {"data": {"recordCount": 1, "data": [{"item": {"itemId": ITEM}, "payAmt": 1000}]}}
        if args[0] == "report-campaign":
            if mode == "partial_then_ready" and now[0] == 9:
                raise RuntimeError("QA report unavailable until noon")
            return {"data": {"count": len(source.NORMAL), "list": [
                {"campaignId": cid, **attrs, **metrics}
                for cid, attrs, metrics in source.campaigns(source.NORMAL)
            ]}}
        return {"code": 0, "data": {"recordCount": 0, "data": []}}

    def outcome(ch):
        if phase.startswith("race"):
            time.sleep(0.2)
        return mode == "failure" and now[0] < 12 and ch == CHANNELS[1]

    transport = capture(events, lambda: now[:], outcome)
    control = []
    with fake_integrations(fetch, transport), contextlib.ExitStack() as stack:
        for mod in (server, collector, notify):
            stack.enter_context(patch.object(mod, "datetime", Clock))
        server._start_daily_auto_scheduler(db, Ticks(), attempted_daily_slots=set())
        if not done.wait(25):
            raise RuntimeError("Scheduler thread did not complete")
    if phase == "initial":
        # The control uses separate storage so its dispatch cannot affect subsequent retries.
        control_db = folder / "control.sqlite"
        with sqlite3.connect(db) as src, sqlite3.connect(control_db) as dst:
            src.backup(dst)
        with fake_integrations(send=capture(control)):
            title, subtitle, body, level = notify.build_daily_summary_message(control_db, DAY)
            notify.dispatch_notification(control_db, title, body, subtitle=subtitle, level=level,
                                         scene="daily_summary", event="qa_positive_control")
    with sqlite3.connect(db) as conn:
        runs = conn.execute("SELECT trigger,status,summary FROM sync_runs ORDER BY started_at").fetchall()
        ledger = conn.execute("""SELECT shop,business_date,scene,event_key,instance_id,state,attempts,payload_json
                                 FROM notification_delivery ORDER BY instance_id""").fetchall()
    with patch.object(collector, "datetime", Clock):
        missing = collector.find_missing_daily_dates(db, lookback_days=1)
    save(folder / (phase + ".json"), {"pid": os.getpid(), "ticks": ticks, "deliveries": events,
                                     "fetches": fetches, "control": control, "backfill_runs": runs,
                                     "missing_afterwards": missing, "ledger": ledger})


def subprocess_phase(folder, mode, phase):
    log = (folder / (phase + ".log")).open("w")
    try:
        return subprocess.Popen([sys.executable, __file__, "--phase", str(folder), mode, phase],
                                stdout=log, stderr=subprocess.STDOUT)
    finally:
        log.close()


def run_schedulers(out, check):
    for mode, due in (("complete", [9, 5]), ("fills", [9, 5]),
                      ("partial_then_ready", [12, 5]), ("failure", [9, 5])):
        folder = out / ("schedule-" + mode)
        folder.mkdir()
        daily_seed(folder / "daily.sqlite", mode)
        for phase in ("initial", "restart"):
            if subprocess_phase(folder, mode, phase).wait(timeout=30):
                raise RuntimeError(f"{mode} {phase} failed; see phase log")
        first, restart = [json.loads((folder / (p + ".json")).read_text())
                          for p in ("initial", "restart")]
        actual = [(e["channel"], e["slot"], e["ok"]) for e in first["deliveries"]]
        expected = [(ch, due, True) for ch in CHANNELS]
        if mode == "failure":
            expected = [(CHANNELS[0], due, True), (CHANNELS[1], due, False),
                        (CHANNELS[1], [12, 5], True)]
        check("D-" + mode, actual, expected, sorted(actual) == sorted(expected)
              and all(DAY in e["title"] for e in first["deliveries"]))
        check("D-control-" + mode, [e["channel"] for e in first["control"]], list(CHANNELS),
              {e["channel"] for e in first["control"] if e["ok"]} == set(CHANNELS))
        expected_fetch = {"complete": [], "failure": [], "fills": [9, 9, 9],
                          "partial_then_ready": [9, 9, 9, 12]}[mode]
        hours = [f["slot"][0] for f in first["fetches"]]
        check("D-backfill-" + mode, {"hours": hours, "runs": first["backfill_runs"],
                                     "missing": first["missing_afterwards"], "restart_fetches": restart["fetches"]},
              {"hours": expected_fetch, "missing": [], "restart_fetches": []},
              hours == expected_fetch and not first["missing_afterwards"] and not restart["fetches"])
        # No sends on restart has meaning only after actual successful delivery.
        check("D-restart-" + mode, {"first": actual, "restart": restart["deliveries"]},
              "two prior successes; fresh process sends zero",
              {ch for ch, _, ok in actual if ok} == set(CHANNELS)
              and first["pid"] != restart["pid"] and not restart["deliveries"])
        ledger = [r[:7] for r in restart["ledger"]]
        expected_ledger = [[SHOP, DAY, "daily_summary", "daily", ch, "sent",
                            2 if mode == "failure" and ch == CHANNELS[1] else 1] for ch in CHANNELS]
        check("D-ledger-" + mode, ledger, expected_ledger, ledger == expected_ledger)
        if mode == "failure":
            payloads = [(e["title"], e.get("subtitle"), e["body"])
                        for e in first["deliveries"] if e["channel"] == CHANNELS[1]]
            check("D-failure-retry-original-payload", payloads, "two identical payloads",
                  len(payloads) == 2 and payloads[0] == payloads[1])

    folder = out / "schedule-contention"
    folder.mkdir()
    db = folder / "daily.sqlite"
    daily_seed(db, "complete")
    children = []
    try:
        with sqlite3.connect(db) as lock:
            lock.execute("BEGIN IMMEDIATE")
            children = [subprocess_phase(folder, "complete", p) for p in ("race-a", "race-b")]
            deadline = time.monotonic() + 12
            while not all((folder / (p + "-entered.json")).exists() for p in ("race-a", "race-b")):
                if time.monotonic() > deadline or any(p.poll() is not None for p in children):
                    raise RuntimeError("Both scheduler processes must enter during SQLite write lock")
                time.sleep(0.02)
            time.sleep(0.15)
            lock.rollback()
        if any(p.wait(timeout=30) for p in children):
            raise RuntimeError("Concurrent scheduler fixture failed; see per-process logs")
    finally:
        for p in children:
            if p.poll() is None:
                p.kill()
                p.wait()
    busy = [json.loads((folder / (p + "-entered.json")).read_text()) for p in ("race-a", "race-b")]
    deliveries = [e for p in ("race-a", "race-b")
                  for e in json.loads((folder / (p + ".json")).read_text())["deliveries"]]
    check("D-SQLite-lock", busy, "two PIDs encounter a real database lock",
          len({b["pid"] for b in busy}) == 2 and all(b["immediate"] == "database is locked" for b in busy))
    check("D-concurrent-delivery", deliveries, "one success per channel after write lock releases",
          sorted(e["channel"] for e in deliveries if e["ok"]) == sorted(CHANNELS) and len(deliveries) == 2)
    with sqlite3.connect(db) as conn:
        ledger = conn.execute("""SELECT instance_id,state,attempts FROM notification_delivery
                                 WHERE shop=? AND business_date=? AND scene='daily_summary' ORDER BY instance_id""",
                              (SHOP, DAY)).fetchall()
    check("D-concurrent-ledger", ledger, [(ch, "sent", 1) for ch in CHANNELS],
          ledger == [(ch, "sent", 1) for ch in CHANNELS])


def routes(db, has_alert, check):
    prefix = "N-alert" if has_alert else "N-quiet"
    config(db, {"brief": ["hourly_report"], "alert": ["hourly_alert"],
                "both": ["hourly_report", "hourly_alert"]})
    events = []
    started_at = f"{DAY}T10:00:00+08:00"
    sync_input = {"status": "ok", "shop": SHOP, "started_at": started_at}

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return cls.fromisoformat(started_at).astimezone(tz)

    with fake_integrations(send=capture(events)), patch.object(notify, "datetime", Clock):
        notify.notify_hourly_sync_result(db, sync_input, trigger="manual")
        check(prefix + "-manual", len(events), 0, not events)
        notify.notify_hourly_sync_result(db, sync_input, trigger="schedule")
        first = len(events)
        notify.notify_hourly_sync_result(db, sync_input, trigger="schedule")
    check(prefix + "-repeat", len(events) - first, 0, len(events) == first)
    for ch, expected in {"brief": ["brief"], "alert": ["alert"] if has_alert else [],
                         "both": ["brief", "alert"] if has_alert else ["brief"]}.items():
        actual = [("brief" if "小时报" in e["title"] else "alert")
                  for e in events if e["channel"] == ch]
        check(prefix + "-" + ch, actual, expected, sorted(actual) == sorted(expected))
    embedded = [e["channel"] for e in events
                if "小时报" in e["title"] and "异动" in (e["title"] + e["body"])]
    check(prefix + "-independent", embedded, [], not embedded)
    return events


@contextlib.contextmanager
def report_server(db):
    class ReadOnly(server.make_handler(db)):
        def log_message(self, fmt, *args):
            if self.path in ("/", "/app.js") or self.path.startswith(("/api/hourly?", "/api/watched_daily?")):
                print("HTTP", db.stem, fmt % args, flush=True)
            else:
                super().log_message(fmt, *args)

        def do_POST(self):
            self.send_error(405)

        def end_headers(self):
            self.send_header("Content-Security-Policy",
                             "default-src 'self'; connect-src 'self'; style-src 'self' 'unsafe-inline'; "
                             "img-src 'self' data: blob:; frame-src 'none'; form-action 'none'")
            super().end_headers()

    with server.ThreadingHTTPServer(("127.0.0.1", 0), ReadOnly) as http:
        thread = threading.Thread(target=http.serve_forever, daemon=True)
        thread.start()
        try:
            yield http.server_address[1]
        finally:
            http.shutdown()
            thread.join()


def get_report(port, route):
    client = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    try:
        client.request("GET", route)
        response = client.getresponse()
        return response.status, response.read()
    finally:
        client.close()


def refresh(db):
    with query.connect_ro(db) as conn:
        return {
            "daily": query.get_watched_daily(conn, SHOP),
            "hourly": query.get_hourly_live(conn, SHOP, DAY),
            "watched": query.list_watched_items(conn, SHOP),
            "ad_totals": query.query_watched_daily_ad_totals(conn, DAY, SHOP),
            "daily_message": notify.build_daily_summary_message(db, DAY),
            "hourly_message": notify.build_hourly_report_message(
                db, hourly=query.get_hourly_live(conn, SHOP, DAY)),
        }


def latest(result):
    daily = result["daily"]["link_daily_board"]
    hourly = result["hourly"]["link_hourly_board"]
    dr = next((r["metrics"] for b in daily if b["item_id"] == ITEM
               for r in b["rows"] if r["date"] == DAY), {})
    rows = [r for b in hourly if b["item_id"] == ITEM for r in b["rows"]]
    hr = next((r for r in reversed(rows) if not r.get("missing")), {})
    return dr, hr, rows


def add_report_variations(db, name):
    with sqlite3.connect(db) as conn:
        conn.execute("UPDATE warehouse_batch SET observed_at=scope WHERE dataset IN "
                     "('alimama.live_campaigns','sycm.live_item_overview')")
        conn.execute("UPDATE warehouse_batch SET observed_at=? WHERE dataset='alimama.promo_units'",
                     (f"{DAY}T00:00:00+08:00",))
        if name == "unknown_mapping":
            conn.execute("UPDATE warehouse_batch SET observed_at=? WHERE dataset='alimama.promo_units'",
                         (f"{DAY}T15:00:00+08:00",))
        if name in ("missing_ad", "missing_gmv"):
            dataset = "alimama.campaigns" if name == "missing_ad" else "sycm.daily_items"
            conn.execute("DELETE FROM warehouse_batch WHERE dataset=? AND row_count=0", (dataset,))
        elif name == "window":
            source.batch(conn, "alimama.campaigns", DAY, "1d", source.campaigns([(100, 100), (100, 50)]))
            source.batch(conn, "alimama.campaigns", DAY, "30d", source.campaigns([(300, 900), (300, 900)]))
        elif name == "cross_source":
            scope = f"{DAY}T09:00:00+08:00"
            conn.execute("UPDATE warehouse_batch SET scope=REPLACE(scope,'T09:', 'T08:'),"
                         "observed_at=REPLACE(observed_at,'T09:', 'T08:') "
                         "WHERE dataset='alimama.live_campaigns' AND scope=?", (scope,))
            for table in ("warehouse_row", "warehouse_metric"):
                conn.execute(f"UPDATE {table} SET scope=REPLACE(scope,'T09:', 'T08:') "
                             "WHERE dataset='alimama.live_campaigns' AND scope=?", (scope,))
        elif name == "seven":
            ids = [ITEM, *[str(int(ITEM) + n) for n in range(1, 7)]]
            source.watch(conn, ids)
            for dataset in ("sycm.daily_items", "sycm.live_item_overview"):
                scope = "rank" if dataset == "sycm.daily_items" else f"{DAY}T10:00:00+08:00"
                for table in ("warehouse_metric", "warehouse_row", "warehouse_batch"):
                    conn.execute(f"DELETE FROM {table} WHERE dataset=?", (dataset,))
                source.batch(conn, dataset, DAY, scope,
                             [(iid, {}, {"payAmt": 1000 + n * 100, "itmUv": 100, "payByrCnt": 10})
                              for n, iid in enumerate(ids)])
                if dataset == "sycm.live_item_overview":
                    conn.execute("UPDATE warehouse_batch SET observed_at=scope WHERE dataset=?", (dataset,))


def reports(out, check):
    report_out = out / "reports"
    report_out.mkdir()
    browser_cases = []
    backend = {}
    with fake_integrations(), contextlib.ExitStack() as stack:
        for name, args in CASES.items():
            db, _ = source.scenario(report_out, name, **args, live_day=DAY)
            add_report_variations(db, name)
            result = refresh(db)
            backend[name] = result
            port = stack.enter_context(report_server(db))
            browser_cases.append({"name": name, "url": f"http://127.0.0.1:{port}/"})
            status, body = get_report(port, f"/api/hourly.csv?shop=QA&date={DAY}")
            result["hourly_csv_http"] = {"status": status, "initial_body": body[:100].decode(errors="replace")}
            if status == 200 and b"\xe5" in body:
                (report_out / (name + "-hourly-http.csv")).write_bytes(body)
            if name in ("normal", "alert", "zero_spend"):
                actual_alert = bool(result["hourly"].get("alerts"))
                expected_alert = name == "alert"
                check("N-fixture-" + name, actual_alert, expected_alert, actual_alert == expected_alert)
                if name != "zero_spend":
                    result["sent"] = routes(db, expected_alert, check)
        save(report_out / "backend.json", backend)
        save(report_out / "browser-cases.json", browser_cases)
        try:
            proc = subprocess.run([os.environ["QA_NODE"], str(Path(__file__).with_name("browser.cjs")),
                                   str(report_out)], capture_output=True, text=True, timeout=100)
            (report_out / "browser.log").write_text(proc.stdout + proc.stderr)
            browser = json.loads((report_out / "browser.json").read_text())
            check("R-Chromium", browser["version"], "Google Chrome / Chromium and all cases", proc.returncode == 0
                  and len(browser["cases"]) == len(CASES) and all("error" not in v for v in browser["cases"].values()))
        except (OSError, subprocess.TimeoutExpired, json.JSONDecodeError) as exc:
            browser = {"cases": {}}
            check("R-Chromium", str(exc), "Chromium completes", False)
    assess_reports(report_out, backend, browser["cases"], check)


def assess_reports(out, backend, browser, check):
    def evidence(name):
        b = backend[name]
        day, hour, rows = latest(b)
        page = browser.get(name, {})
        record = {}
        if page.get("dailyFile"):
            with (out / page["dailyFile"]).open(encoding="utf-8-sig", newline="") as stream:
                record = next((r for r in csv.DictReader(stream) if r.get("日期") == DAY), {})
        return b, day, hour, rows, page, record

    b, day, hour, _, page, record = evidence("normal")
    check("R-same-item-day", [page.get("daily", {}).get("item"), page.get("cumulative", {}).get("item"),
                              record.get("日期"), b["hourly"]["report_date"], b["daily_message"][0]],
          [ITEM, ITEM, DAY, DAY, "日报标题含日期"],
          ITEM in page.get("daily", {}).get("item", "") and ITEM in page.get("cumulative", {}).get("item", "")
          and record.get("日期") == b["hourly"]["report_date"] == DAY and DAY in b["daily_message"][0])
    for label, name, expected in [
        ("standard", "normal", ("4.00", "1.00", "2.50")),
        ("half-up", "rounding", ("3.13", "", "3.13")),
        ("zero-attribution", "zero_attribution", ("0.00", "0.00", "0.00")),
    ]:
        b, day, hour, _, page, record = evidence(name)
        tab_rows = [page.get(mode, {}).get("headers", {}) for mode in ("daily", "cumulative", "delta")]
        roi_cells = [[cells.get(k) for k in ("直通车ROI", "人群ROI", "ROI")] for cells in tab_rows]
        csv_roi = tuple(record.get(k, "") for k in ("直通车ROI", "人群ROI", "ROI"))
        def roi_text(message):
            return "\n".join(str(p) for p in message[:3])
        msg = [roi_text(b[key]) for key in ("daily_message", "hourly_message")]
        if label == "standard":
            msg.extend(roi_text((e["title"], e.get("subtitle", ""), e["body"])) for e in b["sent"]
                       if e["channel"] == "brief")
        expected_dom = [expected[0], expected[1] or "—", expected[2] + "x"]
        for mode, fields in zip(("daily", "cumulative", "delta"), roi_cells):
            check(f"R-{label}-{mode}", fields, expected_dom, fields == expected_dom)
        check("R-" + label + "-daily-csv", csv_roi, expected, csv_roi == expected)
        check("R-" + label + "-message-total", msg, expected[2],
              all(re.search(r"ROI\s*[:：]?\s*" + re.escape(expected[2]) + r"(?!\d)", text) for text in msg))
        if label in ("standard", "half-up"):
            channels = [(ch, v) for ch, v in zip(("直(?:通车)?", "人(?:群(?:推广)?)?"), expected[:2]) if v]
            check("R-" + label + "-message-channels", msg, "日报保留渠道 ROI，紧凑小时报两行仅显示总 ROI",
                  all(re.search(ch + r"[^\n·/]{0,32}(?<![\d.])" + re.escape(v) + r"(?!\d)", msg[0])
                      for ch, v in channels)
                  and all("本时 ▸ 花费" in text and "今日 ▸ GMV" in text
                          and len(re.findall(r"(?<!\S)ROI " + re.escape(expected[2]) + r"(?!\d)", text)) == 2
                          and not re.search(r"(?:直通车|人群|全站)ROI", text) for text in msg[1:]))
    for name in ("normal", "zero_spend"):
        b, day, hour, _, page, record = evidence(name)
        views = ("daily", "cumulative", "delta")
        dom = [page.get(mode, {}).get("headers", {}).get("费比") for mode in views]
        csv_fee = record.get("费比")
        texts = ["\n".join(str(p) for p in b[k][:3]) for k in ("daily_message", "hourly_message")]
        exports = (*views, "daily-csv", "daily-message", "hourly-message")
        values = (*dom, csv_fee, *texts)
        if name == "normal":
            for export, value in zip(exports, values):
                check(f"R-fee-{name}-{export}", value, "20%", bool(re.search(r"(?<![\d.])20(?:\.0+)?%", value or "")))
        if name == "zero_spend":
            for export, value, expected in zip(exports[:4], values[:4], ("—", "—", "—", "")):
                check(f"R-fee-{name}-{export}", value, expected, value == expected)
            for export, value in zip(exports[4:], texts):
                check(f"R-fee-{name}-{export}", value, "费比—", "费比—" in value)
            rois = [page.get(mode, {}).get("headers", {}).get("ROI") for mode in views]
            check("R-zero-spend-ROI", {"csv": record.get("ROI"), "messages": texts, "page": rois},
                  "CSV blank and message ROI placeholder",
                  record.get("ROI") == "" and all(v in ("", "—", "-") for v in rois)
                  and all(re.search(r"ROI\s*[—-]", s) for s in texts))
    for name, required in (("missing_ad", ("ztc_spend", "crowd_spend")),
                           ("missing_gmv", ("pay_amt",)),
                           ("missing_field", ("ztc_gmv", "crowd_gmv")),
                           ("missing_one_field", ("crowd_gmv",))):
        b, day, hour, _, page, record = evidence(name)
        paths = [day, hour.get("cumulative", {}), hour.get("delta", {})]
        got = [{key: d.get(key) for key in required} for d in paths]
        valid_ok = name != "missing_one_field" or all(d.get("ztc_gmv") == 400 for d in paths)
        missing_csv_columns = {"pay_amt": "成交金额", "ztc_gmv": "直通车ROI", "crowd_gmv": "人群ROI",
                               "ztc_spend": "直通车花费", "crowd_spend": "人群花费"}
        cols = [missing_csv_columns[k] for k in required]
        check("R-" + name + "-API", got, "affected values null and known values retained",
              all(all(v is None for v in row.values()) for row in got) and valid_ok)
        check("R-" + name + "-CSV", {k: record.get(k) for k in cols}, "affected columns blank",
              bool(record) and all(record.get(k) == "" for k in cols)
              and (name != "missing_one_field" or record.get("直通车ROI") == "4.00"))
        dom_missing = [{key: page.get(mode, {}).get("headers", {}).get(key) for key in cols}
                       for mode in ("daily", "cumulative", "delta")]
        daily_label = "—\n字段缺失" if name in ("missing_field", "missing_one_field") else "—"
        expected_missing = [dict.fromkeys(cols, value) for value in (daily_label, "—", "—")]
        check("R-" + name + "-DOM", dom_missing, expected_missing, dom_missing == expected_missing)
        check("R-" + name + "-displays",
              {"dom": [page.get(mode, {}).get("headers", {}) for mode in ("daily", "cumulative", "delta")],
               "daily_message": b["daily_message"], "hourly_message": b["hourly_message"]},
              "inspect unknown versus zero and visible source labels", observation=True)
        if name in ("missing_ad", "missing_gmv"):
            messages = [" ".join(str(p) for p in b[key][:3]) for key in ("daily_message", "hourly_message")]
            if name == "missing_ad":
                fake_zero = r"(?:付费\s*¥?0|费\s*¥0|无付费)"
            else:
                fake_zero = r"(?:合计\s*¥?0|样本1\s*¥?0|日累\s*¥?0)"
            check("R-" + name + "-message-missing", messages, "unknown source never rendered as confirmed zero",
                  not any(re.search(fake_zero, text) for text in messages))
    for name in ("gap", "cross_source"):
        b, _, hour, rows, page, _ = evidence(name)
        delta = page.get("delta", {})
        text = " ".join(str(p) for p in b["hourly_message"][:3])
        interval = r"08:00(?::00)?\s*(?:→|至|到|[-—–~～])\s*10:00(?::00)?"
        missing = [r["hour"] for r in rows if r.get("missing")]
        ad_missing = b["hourly"].get("source_availability", {}).get("ad", {}).get("missing_hours", [])
        rank_window = "08:00 → 10:00" if name == "gap" else "09:00 → 10:00"
        check("R-" + name + "-source-window", [hour.get("rank_window"), hour.get("ad_window"), missing],
              f"08:00 → 10:00 promotion; {rank_window} item; 09:00 missing promotion",
              bool(re.search(interval, hour.get("ad_window") or "")) and hour.get("rank_window") == rank_window
              and "09:00" in ad_missing and (name != "gap" or "09:00" in missing))
        source_label = delta.get("rowSource", "")
        check("R-" + name + "-presentation", [source_label, text], "页面时间提示标出缺口区间，紧凑小时报保留花费与当日费比",
              bool(re.search(interval, source_label)) and "本时 ▸ 花费¥80 · ROI 3.13" in text
              and "今日 ▸ GMV¥1,000 · ROI 2.50 · 费比20.0%" in text)
        dv = hour.get("delta", {})
        roi_cells = page.get("delta", {}).get("headers", {})
        kpis = page.get("delta", {}).get("kpis", {})
        check("R-" + name + "-half-up", {"api": [dv.get(k) for k in ("ztc_gmv", "ztc_spend", "ztc_roi")],
                                        "cells": roi_cells, "kpis": kpis, "message": text},
              "250/80; channel and aggregate 3.13; matching message increment",
              [dv.get(k) for k in ("ztc_gmv", "ztc_spend", "ztc_roi")] == [250, 80, 3.13]
              and roi_cells.get("直通车ROI") == "3.13"
              and roi_cells.get("ROI") == "3.13x"
              and bool(re.search(r"ROI\s+3\.13\b", text)))
        if name == "cross_source":
            displayed_fee = roi_cells.get("费比")
            check("R-cross-source-fee-unknown", displayed_fee, "no incremental fee ratio across unequal windows",
                  displayed_fee in ("", "—", "-", "缺失"))
    b, day, hour, _, page, record = evidence("window")
    window = {k: day.get(k) for k in ("ztc_gmv", "crowd_gmv", "ztc_spend", "crowd_spend")}
    check("R-attribution-window", {"daily": window, "CSV": record, "message": b["daily_message"],
                                   "totals": b["ad_totals"]},
          {"ztc_gmv": 400, "crowd_gmv": 100, "ztc_spend": 100, "crowd_spend": 100},
          tuple(window.values()) == (400, 100, 100, 100) and b["ad_totals"].get("scope") == "15d"
          and record.get("ROI") == "2.50")
    normal_day, normal_hour, _ = latest(backend["normal"])
    check("R-duplicate-plan-map", [normal_day.get("ztc_gmv"), normal_hour.get("cumulative", {}).get("ztc_gmv")],
          [400, 400], [normal_day.get("ztc_gmv"), normal_hour.get("cumulative", {}).get("ztc_gmv")] == [400, 400])
    for name in ("duplicate", "shared_plan"):
        b, day, hour, _, page, record = evidence(name)
        check("R-policy-" + name, {"daily": day, "hour": hour, "csv": record,
                                   "page": {k: page.get(k, {}).get("kpis", {})
                                            for k in ("daily", "cumulative", "delta")},
                                   "message": [b["daily_message"], b["hourly_message"]]},
              "record raw results; product policy pending", observation=True)
    b, day, hour, _, page, record = evidence("shared_plan")
    totals = b["ad_totals"]
    check("R-shared-plan-totals", {"totals": totals, "selected_item": day, "message": b["daily_message"]},
          "two unique plans, shop spend 200 and attributed 500, item allocation unknown",
          (totals.get("plan_count"), totals.get("spend"), totals.get("attributed_gmv"),
           totals.get("unallocated_plan_count")) == (2, 200, 500, 2)
          and day.get("ztc_spend") is None and day.get("crowd_spend") is None)
    b, _, hour, _, page, _ = evidence("unknown_mapping")
    raw = {k: hour.get("cumulative", {}).get(k) for k in ("ztc_spend", "crowd_spend", "ztc_gmv", "crowd_gmv")}
    check("R-legacy-unknown-mapping-guard", {"hourly": raw, "message": b["hourly_message"],
                                            "cells": page.get("cumulative", {}).get("headers", {})},
          "mapping observed after data cannot make earlier item spend/attribution zero",
          all(v is None for v in raw.values()) and bool(hour))
    for name, view in (("negative", "delta"), ("negative_daily", "daily")):
        b, day, hour, _, page, record = evidence(name)
        metrics = hour.get("delta", {}) if view == "delta" else day
        sample = page.get(view, {})
        headers = sample.get("headers", {})
        message = " ".join(str(part) for part in b["hourly_message" if view == "delta" else "daily_message"][:3])
        raw = tuple(metrics.get(k) for k in ("ztc_spend", "ztc_gmv", "crowd_spend", "crowd_gmv", "ztc_roi"))
        expected_raw = (-30, -20, 30, 60, None)
        channel_label = "—\n含负值" if view == "daily" else "—"
        displayed_blank = (headers.get("ROI") == headers.get("费比") == "—"
                           and headers.get("直通车ROI") == channel_label)
        if view == "delta":
            # The hourly notification shows fee ratio in the cumulative section only.
            message_blank = "本时 ▸ 花费¥0 · ROI — · 实付0人" in message
            negative_marked = "含负值" in sample.get("text", "") and "推广含负值" in sample.get("rowSource", "")
            csv_ok = True
        else:
            message_blank = bool(re.search(r"费¥0 · 费比— · ROI — · 直通车ROI —", message)) and bool(
                re.search(r"付费¥0.*?费比— · 综合ROI — · 直通车ROI —", message)
            )
            csv_ok = (
                all(record.get(k) == "" for k in ("ROI", "直通车ROI", "费比"))
                and tuple(record.get(k) for k in ("直通车花费", "付费合计", "归因成交", "人群ROI"))
                == ("-30.00", "0.00", "40.00", "2.00")
                and "推广含负值" in record.get("数据来源", "")
            )
            # Daily source details are shown in the date cell's tooltip.
            negative_marked = "推广含负值" in sample.get("rowSource", "")
        check("R-policy-" + name, {"raw": raw, "page": headers, "source": sample.get("rowSource", ""),
                                    "message": message, "csv": record},
              "signed source data retained; invalid ROI and fee ratio shown as dashes; daily CSV blanks",
              raw == expected_raw and displayed_blank and message_blank and csv_ok and negative_marked)
    b, _, _, _, page, _ = evidence("seven")
    for kind in ("daily", "hourly"):
        message = " ".join(str(p) for p in b[kind + "_message"][:3])
        items = [f"样本{n}" for n in range(1, 8) if f"样本{n}" in message]
        full_total = ("9,100" in message or "9100" in message)
        all_items = len(items) == 7 and (full_total if kind == "daily" else True)
        boundary = bool(re.search(r"(前|仅|另外|其余|另有)\s*[0-9一二三四五六七]+\s*(?:款|个)", message))
        check(f"R-seven-{kind}", {"items": items, "message": message}, "all seven and full totals, or boundary disclosed",
              all_items or (boundary and (full_total if kind == "daily" else True)))
    for name, expected in (("normal", ("4.00", "1.00", "2.50")),
                           ("rounding", ("3.13", "", "3.13"))):
        page = browser.get(name, {})
        file = page.get("hourlyFile")
        api_csv = out / (name + "-hourly-http.csv")
        path = out / file if file else api_csv if api_csv.exists() else None
        if path:
            with path.open(encoding="utf-8-sig", newline="") as stream:
                rows = list(csv.DictReader(stream))
            latest_row = next((r for r in rows if "10:00" in " ".join(r.values())), {})
            actual = tuple(latest_row.get(k, "") for k in ("直通车ROI", "人群ROI", "ROI"))
            check("R-hourly-csv-" + name, {"roi": actual, "file": path.name}, expected, actual == expected)
        else:
            check("R-hourly-csv-" + name, {"controls": page.get("cumulative", {}).get("export", []),
                                           "file": file, "api": backend[name]["hourly_csv_http"]},
                  "export absent in baseline; compare if present", observation=True)


def pagination(out, check):
    folder = out / "pagination"
    folder.mkdir()

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            # DAY stays in the lookback, past the special retry window for an empty yesterday.
            return cls.fromisoformat(DAY).replace(hour=10, tzinfo=tz) + timedelta(days=2)

    items = [{"item": {"itemId": str(200000000000 + n)}, "payAmt": 40} for n in range(50)]
    items.append({"item": {"itemId": ITEM}, "payAmt": 1000})
    campaigns = [{"campaignId": str(n), "charge": 1, "alipayInshopAmt": 1} for n in range(100)]
    campaigns.append({"campaignId": "100", "charge": 5})
    for mode in ("truncated", "turn", "repeat", "undeclared", "empty"):
        db = folder / (mode + ".sqlite")
        with sqlite3.connect(db) as conn:
            ensure_miao_schema(conn)
            source.watch(conn, [ITEM])
        calls = []

        def fake(platform, args, **kwargs):
            command = args[0]
            page = 1
            for flag in ("--page", "--page-no", "--page-num", "--page-number"):
                if flag in args:
                    page = int(args[args.index(flag) + 1])
            for token in args:
                if re.fullmatch(r"(page|pageNo|pageNum)=\d+", token):
                    page = int(token.split("=")[1])
            offset = int(args[args.index("--offset") + 1]) if "--offset" in args else None
            if offset is not None:
                page = offset // int(args[args.index("--limit") + 1]) + 1
            calls.append({"platform": platform, "args": args, "page": page, "offset": offset})
            if len(calls) > 16:
                raise RuntimeError("QA pagination request cap exceeded")
            if page > 1 and mode == "truncated":
                raise RuntimeError("QA upstream truncated the result and cannot serve the next page")
            if command in ("item-list", "report-campaign"):
                if command == "item-list":
                    rows, key, count_key = items, "data", "recordCount"
                else:
                    rows, key, count_key = campaigns, "list", "count"
                if mode == "empty":
                    rows = []
                limit = int(args[args.index("--limit") + 1])
                start = 0 if mode == "repeat" else (page - 1) * limit
                data = {key: rows[start:start + limit]}
                if mode != "undeclared":
                    data[count_key] = len(rows)
                return {"data": data}
            return {"code": 0, "data": {"recordCount": 0, "data": []}}

        with fake_integrations(fetch=fake), patch.object(collector, "datetime", Clock):
            filled = collector.backfill_daily_settled(db, shop=SHOP, dates=[DAY], delay=0)
            missing = collector.find_missing_daily_dates(db, SHOP, lookback_days=30)
        with sqlite3.connect(db) as conn:
            batches = conn.execute("SELECT dataset,row_count,source_count,status FROM warehouse_batch ORDER BY dataset").fetchall()
            entities = conn.execute(
                "SELECT dataset,entity_id FROM warehouse_row WHERE dataset IN ('sycm.daily_items','alimama.campaigns') "
                "AND entity_id IN (?, ?)", (ITEM, "100"),
            ).fetchall()
        value = {"mode": mode, "calls": calls, "filled": filled, "batches": batches, "tail": entities,
                 "still_missing": [m for m in missing if m[0] == DAY]}
        save(folder / (mode + ".json"), value)
        tail_expected = {("sycm.daily_items", ITEM), ("alimama.campaigns", "100")}
        batch = {dataset: (rows, count, status) for dataset, rows, count, status in batches}
        pages = [c["page"] for c in calls if c["args"][0] == "item-list"]
        offsets = [c["offset"] for c in calls if c["args"][0] == "report-campaign"]
        if mode == "turn":
            ok = (set(entities) == tail_expected and DAY in filled["filled_dates"]
                  and not value["still_missing"] and pages == [1, 2, 3] and offsets == [0, 100]
                  and batch.get("sycm.daily_items") == (51, 51, "matched_count")
                  and batch.get("alimama.campaigns") == (101, 101, "matched_count")
                  and all(c["args"][c["args"].index("--window") + 1] == "15"
                          for c in calls if c["platform"] == "alimama"))
            check("P-turn", value, "51 items and 101 campaigns including both tail rows; date complete", ok)
        elif mode == "empty":
            # The separate market rank batch can still contain the watched item.
            check("P-empty", value, "explicit empty datasets complete and persisted as empty",
                  DAY in filled["filled_dates"] and not value["still_missing"]
                  and pages == [1] and offsets == [0] and not entities
                  and all(batch.get(ds) == (0, 0, "empty")
                          for ds in ("sycm.daily_items", "alimama.campaigns", "sycm.daily_item_flow")))
        else:
            status = "error" if mode == "truncated" else "partial"
            expected_pages = [1, 2, 3] if mode == "undeclared" else [1, 2]
            check("P-" + mode, value, "incomplete sources remain pending; bounded requests",
                  DAY not in filled["filled_dates"] and value["still_missing"] == [(DAY, True, True, [])]
                  and pages == expected_pages and offsets == [0, 100] and len(calls) <= 16
                  and all(batch.get(ds, (None,))[-1] == status for ds in ("sycm.daily_items", "alimama.campaigns")))


def main(out, selection):
    isolation()
    checks = []

    def check(case, actual, expected, ok=None, *, observation=False):
        status = "OBSERVE" if observation else "PASS" if ok else "FAIL"
        checks.append(dict(case=case, status=status, actual=actual, expected=expected))
        print(f"{status:7} {case}", flush=True)
        save(out / "results.json", checks)

    def section(label, exercise):
        try:
            exercise()
        except Exception:
            detail = traceback.format_exc()
            print(detail, flush=True)
            check(label + "-execution", detail, "fixture completed", False)

    tasks = {"scheduler": lambda: run_schedulers(out, check),
             "reports": lambda: reports(out, check),
             "pagination": lambda: pagination(out, check)}
    if selection != "all" and selection not in tasks:
        raise ValueError(f"Unknown section: {selection}")
    for label, exercise in tasks.items():
        if selection in ("all", label):
            section(label, exercise)
    result = {s: sum(r["status"] == s for r in checks) for s in ("PASS", "FAIL", "OBSERVE")}
    print(json.dumps(result), flush=True)
    return int(bool(result["FAIL"]))


if __name__ == "__main__":
    if sys.argv[1] == "--phase":
        isolation()
        schedule_phase(Path(sys.argv[2]), *sys.argv[3:])
    else:
        raise SystemExit(main(Path(sys.argv[1]), sys.argv[2]))
