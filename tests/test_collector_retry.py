from __future__ import annotations

from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from miao import collector, notify


class TestCollectorRetry(unittest.TestCase):
    def setUp(self):
        # Calls without db_path must never consult the user's login recovery state
        # or dispatch a real notification for a simulated login failure.
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        db_patch = patch.object(collector, "DEFAULT_DB", Path(tmp.name) / "retry.sqlite3")
        db_patch.start()
        self.addCleanup(db_patch.stop)

    def test_retries_on_transient_dns_error_and_succeeds(self) -> None:
        fail_proc = subprocess.CompletedProcess(
            args=["tb.sh"],
            returncode=2,
            stdout="",
            stderr="cause: error resolving DNS\ncause: failed to lookup address information: nodename nor servname provided",
        )
        ok_proc = subprocess.CompletedProcess(
            args=["tb.sh"],
            returncode=0,
            stdout='{"code": 0, "data": {"ok": true}}',
            stderr="",
        )
        retries: list[tuple[int, int, str]] = []

        with patch.object(collector, "_tb_launcher", return_value=Path("/bin/true")), \
             patch.object(collector, "_tb_env", return_value={}), \
             patch.object(collector.subprocess, "run", side_effect=[fail_proc, ok_proc]) as mock_run:
            res = collector._call_json_cli(
                "sycm",
                ["api", "/test"],
                max_retries=2,
                retry_delay=0.01,
                on_retry=lambda a, t, r: retries.append((a, t, r)),
            )

        self.assertEqual(res, {"code": 0, "data": {"ok": True}})
        self.assertEqual(mock_run.call_count, 2)
        self.assertEqual(len(retries), 1)
        self.assertEqual(retries[0][0], 1)

    def test_never_retries_on_risk_control_or_login(self) -> None:
        risk_proc = subprocess.CompletedProcess(
            args=["tb.sh"],
            returncode=3,
            stdout="",
            stderr="触发风控：请完成滑块验证",
        )
        with patch.object(collector, "_tb_launcher", return_value=Path("/bin/true")), \
             patch.object(collector, "_tb_env", return_value={}), \
             patch.object(collector.subprocess, "run", return_value=risk_proc) as mock_run:
            with self.assertRaises(RuntimeError) as ctx:
                collector._call_json_cli("sycm", ["api", "/test"], max_retries=2, retry_delay=0.01)

        self.assertIn("风控", str(ctx.exception))
        self.assertEqual(mock_run.call_count, 1)

    def test_collection_failure_details_from_cli(self) -> None:
        cases = [
            ("sycm", 1, "", "✗ 生意参谋业务失败 code=5810: You must login system first.\n接口：/cc/test.json\n阶段：平台返回", "login", "/cc/test.json"),
            ("alimama", 3, "", "✗ 平台返回内容里出现「请重新登录」，已立即停止，避免触发风控。\n接口：main /member/checkAccess.json\n阶段：风控检查", "login", "/member/checkAccess.json"),
            ("sycm", 1, "", "✗ 没有连上浏览器插件。\n阶段：连接插件\n建议：如未登录，请重新登录。", "bridge", "report"),
            ("sycm", 1, "", "✗ 请求失败（已重试）：Error: No current window\n接口：/flow/v3/item/source/v3.json", "bridge", "/flow/v3/item/source/v3.json"),
            ("sycm", 1, "", "✗ 服务端超时或繁忙（HTTP 504）。", "unavailable", "report"),
            ("sycm", 1, "", "✗ 网络请求失败：connection refused", "network", "report"),
            ("sycm", 0, '{"data":}', "", "response", "report"),
        ]
        with patch.object(collector, "_tb_launcher", return_value=Path("/bin/true")), \
             patch.object(collector, "_tb_env", return_value={}):
            for platform, code, stdout, stderr, category, endpoint in cases:
                with self.subTest(platform=platform, category=category):
                    proc = subprocess.CompletedProcess([], code, stdout, stderr)
                    with patch.object(collector.subprocess, "run", return_value=proc):
                        with self.assertRaises(collector.CollectionError) as ctx:
                            collector._call_json_cli(platform, ["report"], max_retries=0)
                    self.assertEqual(ctx.exception.category, category)
                    self.assertEqual(ctx.exception.endpoint, endpoint)

    def test_hourly_failure_notification_groups_by_platform(self) -> None:
        def failed_cli(platform, argv, **kwargs):
            if platform == "sycm":
                raise collector.CollectionError(
                    "sycm", "login", argv[1], "生意参谋业务失败 code=5810: You must login system first."
                )
            raise collector.CollectionError(
                "alimama", "login", "/member/checkAccess.json",
                "请重新登录 https://one.alimama.com/login?token=hidden-value",
            )

        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "miao.sqlite3"
            collector.save_sync_job(db, {
                "job_id": "test_failures",
                "name": "失败分类测试",
                "capabilities": ["sycm.item_overview", "alimama.live_campaigns"],
                "target_mode": "custom",
                "custom_items": "1,2,3,4,5",
            })
            with patch.object(collector, "_call_json_cli", side_effect=failed_cli):
                result = collector.run_sync_job(db, "test_failures", shop="测试店", delay=0)
            title, _, body, _ = notify.build_hourly_report_message(db, result)
            with sqlite3.connect(db) as conn:
                log = conn.execute("SELECT log_text FROM sync_runs WHERE run_id=?", (result["run_id"],)).fetchone()[0]

        self.assertEqual(result["status"], "error")
        self.assertIn("登录失效", title)
        self.assertIn("生意参谋 · 登录失效 · /cc/live/item/sale/overview.json（5 项失败）", body)
        self.assertIn("万相台 · 登录失效 · /member/checkAccess.json", body)
        self.assertIn("code=5810", log)
        self.assertNotIn("hidden-value", log + body)

    def test_backfill_daily_settled_writes_both_datasets(self) -> None:
        sycm_payload = {
            "data": {
                "recordCount": 1,
                "data": [
                    {
                        "item": {"itemId": "934622231301", "title": "188主推吹风机"},
                        "payAmt": {"value": 5200.5},
                        "itmUv": {"value": 310},
                        "payByrCnt": {"value": 28},
                        "seGuideUv": {"value": 90},
                    }
                ]
            }
        }
        ad_payload = {
            "data": {
                "count": 1,
                "list": [
                    {
                        "campaignId": "778899",
                        "campaignName": "关键词推广-主推",
                        "originalSceneName": "关键词推广",
                        "bizCode": "onebpSearch",
                        "charge": 320.5,
                        "click": 180,
                        "alipayDirNum": 12,
                    }
                ]
            }
        }

        def fake_call(platform, argv_tail, **kwargs):
            return sycm_payload if platform == "sycm" else ad_payload

        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "miao.sqlite3"
            progress_events = []
            with patch.object(collector, "_call_json_cli", side_effect=fake_call):
                res = collector.backfill_daily_settled(
                    db,
                    shop="测试店",
                    dates=["2026-11-26"],
                    delay=0.0,
                    progress_cb=progress_events.append,
                )

            self.assertEqual(res["status"], "ok")
            self.assertEqual(res["filled_dates"], ["2026-11-26"])
            self.assertTrue(len(progress_events) >= 2)
            with sqlite3.connect(db) as conn:
                batches = conn.execute(
                    "SELECT dataset, report_date, row_count FROM warehouse_batch ORDER BY dataset"
                ).fetchall()
            self.assertEqual(
                batches,
                [("alimama.campaigns", "2026-11-26", 1), ("sycm.daily_items", "2026-11-26", 1)],
            )

            # Verify get_watched_daily reads settled alimama.campaigns via promo_units mapping
            from miao import query as mq
            with sqlite3.connect(db) as conn:
                conn.row_factory = sqlite3.Row
                collector._save_wh_batch(
                    conn,
                    "测试店",
                    "alimama.promo_units",
                    "2026-11-26",
                    "snap",
                    "2026-11-26T10:00:00+08:00",
                    [("u1", "unit", {"campaign_id": "778899", "item_id": "934622231301"}, {})],
                )
                conn.execute(
                    "INSERT INTO watched_items(shop, item_id, alias, title, pict_url, enabled, added_at) VALUES(?,?,?,?,?,1,?)",
                    ("测试店", "934622231301", "主推", "188主推吹风机", "", "2026-11-26T10:00:00+08:00"),
                )
                daily = mq.get_watched_daily(conn, "测试店")
            rows = daily["link_daily_board"][0]["rows"]
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0]["source"], "daily")
            self.assertEqual(rows[0]["metrics"]["ztc_spend"], 320.5)
            self.assertEqual(rows[0]["metrics"]["ztc_dir_orders"], 12.0)

    def test_live_sku_pagination_collects_last_page_and_rejects_bad_coverage(self):
        def page(ids, count=11):
            return {"code": 0, "data": {"updateTime": "04:00", "data": {
                "recordCount": count, "data": [{"skuId": {"value": str(k)}} for k in ids]}}}

        for last, expected, complete in [
            (page([11]), 11, True), (page([10]), 10, False), (page([]), 10, False),
            (page([11], 12), 11, False), (page([""]), 10, False),
        ]:
            with self.subTest(last=last), patch.object(
                collector, "_call_json_cli", side_effect=[page(range(1, 11)), last]
            ) as cli:
                stamp, rows, ok = collector._fetch_live_sku_pages(Path("unused"), "101")
                self.assertEqual((stamp, len(rows), ok), ("04:00", expected, complete))
                self.assertEqual(cli.call_count, 2)
                for i, call in enumerate(cli.call_args_list, 1):
                    argv = call.args[1]
                    self.assertEqual(argv[argv.index("--page") + 1], str(i))
                    self.assertEqual(argv[argv.index("--limit") + 1], "10")

        with patch.object(collector, "_call_json_cli", return_value=page(range(1, 11), 10)) as cli:
            self.assertTrue(collector._fetch_live_sku_pages(Path("unused"), "101")[2])
            cli.assert_called_once()
        with patch.object(collector, "_call_json_cli", side_effect=[page(range(1, 11)), RuntimeError("分页失败")]):
            with self.assertRaisesRegex(RuntimeError, "分页失败"):
                collector._fetch_live_sku_pages(Path("unused"), "101")

    def test_fetch_item_sku_sales_live_and_custom_sum(self) -> None:
        from miao import query as mq

        live_payload = {
            "code": 0,
            "data": {
                "updateTime": "2026-11-30 11:00:00",
                "data": {
                    "data": [
                        {
                            "skuId": {"value": "s1"},
                            "skuName": {"value": "颜色分类:玫红色"},
                            "payAmt": {"value": 564.0},
                            "payItmCnt": {"value": 3},
                            "payByrCnt": {"value": 3},
                            "cartCnt": {"value": 4},
                            "currentStockCnt": 500,
                            "recent7PayCnt": 80,
                            "sellRate": 0.01,
                            "stockDays": 40,
                        }
                    ]
                },
            },
        }
        day_payload = {
            "code": 0,
            "data": {
                "data": [
                    {
                        "skuId": {"value": "s1"},
                        "skuName": {"value": "颜色分类:玫红色"},
                        "payAmt": {"value": 100.0},
                        "payItmCnt": {"value": 1},
                        "payByrCnt": {"value": 1},
                        "cartCnt": {"value": 2},
                    }
                ]
            },
        }

        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "miao.sqlite3"
            with patch.object(collector, "_call_json_cli", return_value=live_payload):
                res = collector.fetch_item_sku_sales(db, "934622231301", mode="live", shop="测试店")
            self.assertTrue(res["ok"])
            self.assertEqual(res["row_count"], 1)

            with sqlite3.connect(db) as conn:
                conn.row_factory = sqlite3.Row
                q = mq.get_watched_sku(conn, "测试店", "934622231301", mode="live")
            self.assertTrue(q["has_data"])
            self.assertEqual(q["totals"]["pay_amt"], 564.0)
            self.assertEqual(q["rows"][0]["recent7_pay_cnt"], 80.0)

            # A prior-day live snapshot must not be shown under today's "今日实时"
            with sqlite3.connect(db) as conn:
                conn.execute(
                    "UPDATE warehouse_batch SET report_date = '2026-11-30', observed_at = '2026-11-30T23:40:49+08:00' "
                    "WHERE dataset = 'sycm.sku_sales' AND scope = 'live:934622231301'"
                )
                conn.commit()
                conn.row_factory = sqlite3.Row
                stale = mq.get_watched_sku(conn, "测试店", "934622231301", mode="live")
            self.assertFalse(stale["has_data"])
            self.assertIsNone(stale["observed_at"])
            self.assertEqual(stale["rows"], [])
            self.assertEqual(stale["totals"]["sku_count"], 0)
            self.assertEqual(stale["totals"]["pay_amt"], 0.0)

            # Custom 3-day range sums 3 daily pulls including payByrCnt
            with patch.object(collector, "_call_json_cli", return_value=day_payload) as mock_cli:
                res2 = collector.fetch_item_sku_sales(
                    db, "934622231301", mode="range", start_date="2026-11-25", end_date="2026-11-27", shop="测试店", delay=0.0
                )
            self.assertEqual(mock_cli.call_count, 3)
            self.assertTrue(res2["ok"])
            with sqlite3.connect(db) as conn:
                conn.row_factory = sqlite3.Row
                q2 = mq.get_watched_sku(
                    conn, "测试店", "934622231301", mode="range", start_date="2026-11-25", end_date="2026-11-27"
                )
            self.assertEqual(q2["totals"]["pay_amt"], 300.0)
            self.assertEqual(q2["totals"]["pay_buyers"], 3.0)
            self.assertEqual(q2["totals"]["cart_cnt"], 6.0)

    def test_fetch_item_title_analysis_and_query(self) -> None:
        from miao import query as mq

        search_rows = [
            {"keyword": "吹风机", "uv": 256, "pay_buyers": 34, "pay_rate": 0.1328, "collect_buyers": 9, "cart_cnt": 28},
            *[{"keyword": f"其他搜索词{i}", "uv": 1} for i in range(100)],
            {"keyword": "迷你吹风机", "uv": 4, "pay_buyers": 1, "collect_buyers": 2, "cart_cnt": 3},
        ]

        def fake_cli(platform, argv_tail, **kwargs):
            if argv_tail[0] == "item-title":
                return {
                    "words": [
                        {"searchWord": "2026"},
                        {"searchWord": "专用", "guideSeUv": {"value": 45}, "payRate": {"value": 0.1778}},
                    ],
                    "recommend": {"rec_cate_words": [{"word": "吹风机", "score": 27.0, "hot_pctile": 0.004, "compete_pctile": 0.004}]},
                }
            if argv_tail[0] == "item-title-export":
                self.assertEqual(argv_tail[1:], [
                    "--item-id", "934622231301", "--date", "2026-11-23", "--end-date", "2026-11-29",
                ])
                return {"rows": search_rows}
            self.assertNotIn("kwType=se_keyword", argv_tail)
            return {
                "code": 0,
                "data": {
                    "data": [
                        {
                            "keywd": {"value": "吹风机"},
                            "isTitle": True,
                            "uv": {"value": 256},
                            "payOrderByrCnt": {"value": 34},
                            "payConveRate": {"value": 0.1328},
                            "seItemCltByrCnt": {"value": 9},
                            "seCartNum": {"value": 28},
                        }
                    ]
                },
            }

        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "miao.sqlite3"
            with patch.object(collector, "_call_json_cli", side_effect=fake_cli):
                res = collector.fetch_item_title_analysis(
                    db, "934622231301", start_date="2026-11-23", end_date="2026-11-29", shop="测试店", delay=0.0
                )
            self.assertTrue(res["ok"])
            with sqlite3.connect(db) as conn:
                conn.row_factory = sqlite3.Row
                q = mq.get_watched_title(conn, "测试店", "934622231301", start_date="2026-11-23", end_date="2026-11-29")
            self.assertTrue(q["has_data"])
            self.assertTrue(q["has_search_export"])
            self.assertEqual(len(q["words"]), 2)
            self.assertEqual(len(q["se_keyword"]), 102)
            self.assertEqual(q["se_keyword"][0]["keyword"], "吹风机")
            self.assertEqual(q["se_keyword"][0]["uv"], 256.0)
            self.assertFalse(q["se_keyword"][0]["is_title"])

            # Verify root_analysis pivot aggregation + extra_roots
            with sqlite3.connect(db) as conn:
                conn.row_factory = sqlite3.Row
                q_extra = mq.get_watched_title(
                    conn, "测试店", "934622231301", start_date="2026-11-23", end_date="2026-11-29", extra_roots=["吹风机"]
                )
            ra = q_extra["root_analysis"]
            by_root = {r["root"]: r for r in ra["rows"]}
            self.assertEqual(by_root["吹风机"]["uv"], 260.0)
            self.assertEqual(by_root["吹风机"]["pay_buyers"], 35.0)
            self.assertEqual(by_root["吹风机"]["collect_buyers"], 11.0)
            self.assertEqual(by_root["吹风机"]["cart_cnt"], 31.0)
            self.assertFalse(by_root["吹风机"]["in_title"])
            self.assertEqual(by_root["2026"]["uv"], 0.0)
            self.assertIsNone(by_root["2026"]["pay_rate"])
            self.assertEqual(ra["totals"]["uv"], 360.0)
            self.assertEqual(q["default_roots"], ["2026", "专用"])
            self.assertEqual(q["analysis_roots"], ["2026", "专用"])
            self.assertFalse(q["has_custom_roots"])
            self.assertEqual(len(q["history_records"]), 1)
            self.assertEqual(q["history_records"][0]["start_date"], "2026-11-23")
            self.assertEqual(q["history_records"][0]["end_date"], "2026-11-29")
            self.assertEqual(q["history_records"][0]["days"], 7)
            self.assertEqual(q["history_records"][0]["word_count"], 2)
            self.assertEqual(q["history_records"][0]["search_term_count"], 102)
            self.assertTrue(q["history_records"][0]["has_search_export"])

            # Per-item analysis roots: remove a title word, add custom roots, isolate from other items, clear, and reset
            saved_a = collector.save_title_analysis_roots(db, "测试店", "934622231301", ["专用", "吹风机", "吹风机", "静音"])
            self.assertEqual(saved_a, ["专用", "吹风机", "静音"])
            with sqlite3.connect(db) as conn:
                conn.row_factory = sqlite3.Row
                q_custom = mq.get_watched_title(
                    conn, "测试店", "934622231301", start_date="2026-11-23", end_date="2026-11-29"
                )
            self.assertTrue(q_custom["has_custom_roots"])
            self.assertEqual(q_custom["analysis_roots"], ["专用", "吹风机", "静音"])
            custom_by_root = {r["root"]: r for r in q_custom["root_analysis"]["rows"]}
            self.assertEqual(set(custom_by_root.keys()), {"专用", "吹风机", "静音"})
            self.assertTrue(custom_by_root["专用"]["in_title"])
            self.assertFalse(custom_by_root["吹风机"]["in_title"])
            self.assertFalse(custom_by_root["静音"]["in_title"])

            # Another item keeps its own default extracted words unaffected by item A
            def fake_cli_b(platform, argv_tail, **kwargs):
                if argv_tail[0] == "item-title":
                    return {"words": [{"searchWord": "旅行"}, {"searchWord": "便携"}], "recommend": {}}
                if argv_tail[0] == "item-title-export":
                    return {"rows": search_rows}
                return {"code": 0, "data": {"data": []}}

            with patch.object(collector, "_call_json_cli", side_effect=fake_cli_b):
                collector.fetch_item_title_analysis(
                    db, "934622231302", start_date="2026-11-23", end_date="2026-11-29", shop="测试店", delay=0.0
                )
            with sqlite3.connect(db) as conn:
                conn.row_factory = sqlite3.Row
                q_other = mq.get_watched_title(
                    conn, "测试店", "934622231302", start_date="2026-11-23", end_date="2026-11-29"
                )
            self.assertFalse(q_other["has_custom_roots"])
            self.assertEqual(q_other["analysis_roots"], ["旅行", "便携"])

            # Clear all roots for item A (empty list stays custom)
            collector.save_title_analysis_roots(db, "测试店", "934622231301", [])
            with sqlite3.connect(db) as conn:
                conn.row_factory = sqlite3.Row
                q_empty = mq.get_watched_title(
                    conn, "测试店", "934622231301", start_date="2026-11-23", end_date="2026-11-29"
                )
            self.assertTrue(q_empty["has_custom_roots"])
            self.assertEqual(q_empty["analysis_roots"], [])
            self.assertEqual(q_empty["root_analysis"]["rows"], [])
            self.assertEqual(q_empty["root_analysis"]["totals"]["uv"], 360.0)

            # Reset item A back to default extracted words
            self.assertIsNone(collector.save_title_analysis_roots(db, "测试店", "934622231301", None))
            with sqlite3.connect(db) as conn:
                conn.row_factory = sqlite3.Row
                q_reset = mq.get_watched_title(
                    conn, "测试店", "934622231301", start_date="2026-11-23", end_date="2026-11-29"
                )
            self.assertFalse(q_reset["has_custom_roots"])
            self.assertEqual(q_reset["analysis_roots"], ["2026", "专用"])

            def fail_export(platform, argv_tail, **kwargs):
                if argv_tail[0] == "item-title-export":
                    raise collector.CollectionError("sycm", "response", "item-title-export", "下载失败")
                return fake_cli(platform, argv_tail, **kwargs)

            with patch.object(collector, "_call_json_cli", side_effect=fail_export):
                with self.assertRaises(collector.CollectionError):
                    collector.fetch_item_title_analysis(
                        db, "934622231301", start_date="2026-11-23", end_date="2026-11-29", shop="测试店", delay=0.0
                    )
            with sqlite3.connect(db) as conn:
                conn.row_factory = sqlite3.Row
                saved = mq.get_watched_title(
                    conn, "测试店", "934622231301", start_date="2026-11-23", end_date="2026-11-29"
                )
                self.assertEqual(saved["se_keyword"], q["se_keyword"])
                conn.execute(
                    "UPDATE warehouse_row SET attrs=json_remove(attrs, '$.se_keyword_source') WHERE dataset='sycm.title_analysis'"
                )
                old = mq.get_watched_title(
                    conn, "测试店", "934622231301", start_date="2026-11-23", end_date="2026-11-29"
                )
                self.assertTrue(old["has_data"])
                self.assertFalse(old["has_search_export"])
                self.assertEqual(old["root_analysis"]["rows"], [])

    def test_market_search_rank_fetch_skips_same_day_and_queries(self) -> None:
        from miao import query as mq

        calls: list[tuple[str, list[str]]] = []

        def fake_cli(platform, argv_tail, **kwargs):
            calls.append((platform, list(argv_tail)))
            if len(argv_tail) >= 2 and argv_tail[1] == "/mc/common/free/getCateInfo.json":
                return {"code": 0, "data": [[50002768, 350213, "电吹风", 2, "free", "Y", 50002768, "个人护理/保健/按摩器材"]]}
            if len(argv_tail) >= 2 and argv_tail[1] == "/mc/mq/mkt/keyword/rank/pro.json":
                params = dict(p.split("=", 1) for p in argv_tail if "=" in p)
                page = int(params["page"])
                dtype = params["dateType"]
                rows = [
                    {
                        "rn": {"value": (page - 1) * 50 + i + 1},
                        "searchWord": {"value": f"{dtype}_词_{(page - 1) * 50 + i + 1}"},
                        "seIpvUvHits": {"value": "1万 ~ 2万"},
                        "clickThroughRate": {"value": 0.84},
                        "payRate": {"value": "20% ~ 25%"},
                    }
                    for i in range(50)
                ]
                return {"code": 0, "data": {"recordCount": 300, "data": rows}}
            return {"code": 0, "data": []}

        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "miao.sqlite3"
            # Seed item's cateId in sycm.daily_items
            with sqlite3.connect(db) as conn:
                collector.ensure_miao_schema(conn)
                collector._save_wh_batch(
                    conn, "测试店", "sycm.daily_items", "2026-12-07", "day", "2026-12-08T09:00:00+08:00",
                    [("934622231301", "吹风机", {"cateId": 350213, "cateLevel1Id": 50002768}, {"payAmt": 100.0})],
                )

            with patch.object(collector, "_call_json_cli", side_effect=fake_cli):
                r1 = collector.fetch_market_search_rank_for_item(db, "测试店", "934622231301", delay=0.0)
            self.assertTrue(r1["ok"])
            self.assertFalse(r1["skipped"])
            self.assertEqual(r1["cate_id"], "350213")
            self.assertEqual(r1["cate_name"], "个人护理/保健/按摩器材 > 电吹风")
            self.assertEqual(r1["counts"], {"day": 300, "recent7": 300, "recent30": 300})
            # 1 cate name lookup + 3 windows * 6 pages = 19 calls
            self.assertEqual(len(calls), 19)

            # Second fetch on the same day must skip with 0 CLI calls
            calls.clear()
            with patch.object(collector, "_call_json_cli", side_effect=fake_cli):
                r2 = collector.fetch_market_search_rank_for_item(db, "测试店", "934622231301", delay=0.0)
            self.assertTrue(r2["ok"])
            self.assertTrue(r2["skipped"])
            self.assertEqual(r2["reason"], "already_fetched_today")
            self.assertEqual(len(calls), 0)

            # Query via get_watched_title returns full market_search_rank
            with sqlite3.connect(db) as conn:
                conn.row_factory = sqlite3.Row
                qt = mq.get_watched_title(conn, "测试店", "934622231301")
            mr = qt["market_search_rank"]
            self.assertTrue(mr["has_data"])
            self.assertTrue(mr["has_today_data"])
            self.assertEqual(mr["cate_id"], "350213")
            self.assertEqual(mr["cate_name"], "个人护理/保健/按摩器材 > 电吹风")
            self.assertEqual(len(mr["windows"]["day"]["rows"]), 300)
            self.assertEqual(len(mr["windows"]["recent7"]["rows"]), 300)
            self.assertEqual(len(mr["windows"]["recent30"]["rows"]), 300)
            self.assertEqual(mr["windows"]["day"]["rows"][0]["keyword"], "day_词_1")

            # Another item in a different category must NOT inherit 350213's search rank
            with sqlite3.connect(db) as conn:
                collector._save_wh_batch(
                    conn, "测试店", "sycm.daily_items", "2026-12-07", "day", "2026-12-08T09:00:00+08:00",
                    [("1085239740403", "挂烫机", {"cateId": 50008553, "cateLevel1Id": 50012100}, {"payAmt": 50.0})],
                )
            with sqlite3.connect(db) as conn:
                conn.row_factory = sqlite3.Row
                qt_other = mq.get_watched_title(conn, "测试店", "1085239740403")
            mr_other = qt_other["market_search_rank"]
            self.assertEqual(mr_other["cate_id"], "50008553")
            self.assertFalse(mr_other["has_data"])
            self.assertFalse(mr_other["has_today_data"])

    def test_refetch_same_sku_window_replaces_cleanly(self):
        """Re-fetching the same SKU window twice must not hit UNIQUE constraint on warehouse_row."""
        from miao import query as mq

        def fake_cli(platform, argv, **kwargs):
            return {
                "code": 0,
                "data": {
                    "data": [
                        {
                            "skuId": {"value": "1001"},
                            "skuName": {"value": "颜色:红色"},
                            "payAmt": {"value": 120.5},
                            "payItmCnt": {"value": 2},
                            "payByrCnt": {"value": 2},
                            "cartCnt": {"value": 5},
                        },
                        {
                            "skuId": {"value": "1001"},
                            "skuName": {"value": "颜色:红色(更新)"},
                            "payAmt": {"value": 200.0},
                            "payItmCnt": {"value": 3},
                            "payByrCnt": {"value": 3},
                            "cartCnt": {"value": 6},
                        },
                    ]
                },
            }

        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "miao.sqlite3"
            with patch.object(collector, "_call_json_cli", side_effect=fake_cli):
                r1 = collector.fetch_item_sku_sales(
                    db, "934622231301", mode="range", start_date="2026-11-29", end_date="2026-11-29", shop="测试店"
                )
                r2 = collector.fetch_item_sku_sales(
                    db, "934622231301", mode="range", start_date="2026-11-29", end_date="2026-11-29", shop="测试店"
                )
            self.assertTrue(r1["ok"] and r2["ok"])
            with sqlite3.connect(db) as conn:
                conn.row_factory = sqlite3.Row
                q = mq.get_watched_sku(conn, "测试店", "934622231301", mode="range", start_date="2026-11-29", end_date="2026-11-29")
            self.assertEqual(len(q["rows"]), 1)
            self.assertEqual(q["rows"][0]["pay_amt"], 200.0)

    def test_daily_search_uses_flow_item_search_node(self):
        """Daily board search metrics must come from sycm.daily_item_flow '手淘搜索-商品及其他', not seGuideUv."""
        from miao import query as mq
        from miao.schema import ensure_miao_schema

        def fake_cli(platform, argv, **kwargs):
            if platform == "sycm" and argv[0] == "item-list":
                return {
                    "code": 0,
                    "data": {
                        "recordCount": 1,
                        "data": [
                            {
                                "item": {"itemId": "934622231301", "title": "测试商品"},
                                "payAmt": {"value": 1000.0},
                                "itmUv": {"value": 300},
                                "payItmCnt": {"value": 10},
                                "payByrCnt": {"value": 10},
                                "seGuideUv": {"value": 99},
                                "seGuidePayByrCnt": {"value": 9},
                            }
                        ]
                    },
                }
            if platform == "alimama":
                return {"data": {"count": 0, "list": []}}
            if platform == "sycm" and argv[0] == "api" and "/flow/v3/item/source/v3.json" in argv:
                return {
                    "code": 0,
                    "data": {
                        "data": [
                            {
                                "pageId": {"value": "23.s1150"},
                                "pageName": {"value": "手淘搜索"},
                                "uv": {"value": 24},
                                "payByrCnt": {"value": 4},
                                "children": [
                                    {
                                        "pageId": {"value": "23.s1150.3"},
                                        "pageName": {"value": "手淘搜索-商品及其他"},
                                        "uv": {"value": 16},
                                        "payByrCnt": {"value": 4},
                                    },
                                    {
                                        "pageId": {"value": "23.s1150.1"},
                                        "pageName": {"value": "手淘搜索-短视频"},
                                        "uv": {"value": 8},
                                        "payByrCnt": {"value": 0},
                                    },
                                ],
                            }
                        ]
                    },
                }
            raise AssertionError(f"Unexpected call: {platform} {argv}")

        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "miao.sqlite3"
            with sqlite3.connect(db) as conn:
                ensure_miao_schema(conn)
                conn.execute(
                    "INSERT INTO watched_items(shop, item_id, alias, title, pict_url, enabled, added_at) VALUES(?,?,?,?,?,?,?)",
                    ("测试店", "934622231301", "主推", "测试商品", "", 1, "2026-11-30T10:00:00+08:00"),
                )
            with patch.object(collector, "_call_json_cli", side_effect=fake_cli):
                res = collector.backfill_daily_settled(
                    db, shop="测试店", dates=["2026-11-30"], delay=0.0
                )
            self.assertEqual(res["status"], "ok")
            with sqlite3.connect(db) as conn:
                conn.row_factory = sqlite3.Row
                daily = mq.get_watched_daily(conn, "测试店", "2026-11-30", "2026-11-30")
            m = daily["link_daily_board"][0]["rows"][0]["metrics"]
            self.assertEqual(m["search_item_uv"], 16.0)
            self.assertEqual(m["search_item_pay_buyers"], 4.0)

    def test_hourly_live_campaigns_includes_onebp_site(self):
        """alimama.live_campaigns must merge onebpSite realtime campaigns alongside universalBP."""
        from miao.schema import ensure_miao_schema

        def fake_cli(platform, argv, **kwargs):
            if platform == "alimama" and argv[0] == "report-realtime":
                return {
                    "data": {
                        "count": 1,
                        "list": [
                            {
                                "campaignId": 1001,
                                "campaignName": "关键词推广_主推",
                                "bizCode": "onebpSearch",
                                "originalSceneName": "关键词推广",
                                "charge": 50.0,
                                "click": 40,
                            }
                        ]
                    }
                }
            if platform == "alimama" and argv[0] == "api" and "onebpSite" in argv[1]:
                return {
                    "data": {
                        "count": 1,
                        "list": [
                            {
                                "campaignId": 84962623901,
                                "campaignName": "货品全站推广_20261116_113329_109431533",
                                "bizCode": "onebpSite",
                                "originalSceneName": "货品全站推广",
                                "scene1Name": "货品全站推广",
                                "charge": 129.39,
                                "click": 103,
                                "cartInshopNum": 2,
                                "alipayDirNum": 0,
                            }
                        ]
                    }
                }
            raise AssertionError(f"Unexpected call: {platform} {argv}")

        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "miao.sqlite3"
            with sqlite3.connect(db) as conn:
                ensure_miao_schema(conn)
                conn.execute(
                    """
                    INSERT OR REPLACE INTO sync_jobs(job_id, name, description, capabilities_json, target_mode, custom_items, schedule_hourly, enabled, updated_at)
                    VALUES('test_ad_only', '仅广告实时', '', '["alimama.live_campaigns"]', 'shop', '', 0, 1, '2026-12-01T10:00:00+08:00')
                    """
                )
            with patch.object(collector, "_call_json_cli", side_effect=fake_cli):
                res = collector.run_sync_job(db, "test_ad_only", shop="测试店", delay=0.0)
            self.assertEqual(res["status"], "ok")
            with sqlite3.connect(db) as conn:
                rows = conn.execute(
                    "SELECT json_extract(attrs, '$.campaign_id'), json_extract(attrs, '$.bizCode') "
                    "FROM warehouse_row WHERE dataset='alimama.live_campaigns'"
                ).fetchall()
            by_cid = {r[0]: r[1] for r in rows}
            self.assertEqual(by_cid.get("1001"), "onebpSearch")
            self.assertEqual(by_cid.get("84962623901"), "onebpSite")

    def test_windows_subprocess_bytes_gbk_utf8_and_none_outputs(self) -> None:
        from miao import auth

        # 1. None stdout/stderr must never raise AttributeError: 'NoneType' object has no attribute 'strip'
        none_proc = subprocess.CompletedProcess(args=["tb.cmd"], returncode=1, stdout=None, stderr=None)
        with patch.object(collector, "_tb_launcher", return_value=Path("/bin/true")), \
             patch.object(collector, "_tb_env", return_value={}), \
             patch.object(collector.subprocess, "run", return_value=none_proc):
            with self.assertRaises(collector.CollectionError) as ctx:
                collector._call_json_cli("sycm", ["api", "/cc/live/item/sale/overview.json"], max_retries=0)
        self.assertEqual(ctx.exception.category, "unknown")
        self.assertIn("退出码 1", ctx.exception.detail)

        # 2. GBK (cp936) stderr from Windows cmd.exe decodes cleanly instead of failing or becoming None
        gbk_err = "'2026-12-07' 不是内部或外部命令，也不是可运行的程序或批处理文件。\r\n".encode("gbk")
        gbk_proc = subprocess.CompletedProcess(args=["tb.cmd"], returncode=1, stdout=b"", stderr=gbk_err)
        with patch.object(collector, "_tb_launcher", return_value=Path("/bin/true")), \
             patch.object(collector, "_tb_env", return_value={}), \
             patch.object(collector.subprocess, "run", return_value=gbk_proc):
            with self.assertRaises(collector.CollectionError) as ctx:
                collector._call_json_cli("sycm", ["api", "/cc/live/item/sale/overview.json"], max_retries=0)
        self.assertIn("不是内部或外部命令", ctx.exception.detail)

        # 3. UTF-8 bytes on stderr (✗ login error) and UTF-8 bytes on stdout (Chinese JSON) both decode cleanly
        utf8_err = "✗ 生意参谋业务失败 code=5810: You must login system first.\n接口：/cc/live/item/sale/overview.json\n".encode("utf-8")
        utf8_fail = subprocess.CompletedProcess(args=["tb.cmd"], returncode=1, stdout=b"", stderr=utf8_err)
        with patch.object(collector, "_tb_launcher", return_value=Path("/bin/true")), \
             patch.object(collector, "_tb_env", return_value={}), \
             patch.object(collector.subprocess, "run", return_value=utf8_fail):
            with self.assertRaises(collector.CollectionError) as ctx:
                collector._call_json_cli("sycm", ["api", "/cc/live/item/sale/overview.json"], max_retries=0)
        self.assertEqual(ctx.exception.category, "login")

        utf8_ok = subprocess.CompletedProcess(
            args=["tb.cmd"],
            returncode=0,
            stdout='{"code": 0, "data": {"title": "菲尼瑞斯点焊机"}}'.encode("utf-8"),
            stderr=b"",
        )
        with patch.object(collector, "_tb_launcher", return_value=Path("/bin/true")), \
             patch.object(collector, "_tb_env", return_value={}), \
             patch.object(collector.subprocess, "run", return_value=utf8_ok):
            payload = collector._call_json_cli("sycm", ["api", "/cc/live/item/sale/overview.json"], max_retries=0)
        self.assertEqual(payload["data"]["title"], "菲尼瑞斯点焊机")

        # 4. Mixed GBK + UTF-8 lines decode line-by-line cleanly
        mixed = "系统警告：测试\r\n".encode("gbk") + "✗ 没有连上浏览器插件。\n".encode("utf-8")
        decoded = auth.decode_subprocess_output(mixed)
        self.assertIn("系统警告：测试", decoded)
        self.assertIn("✗ 没有连上浏览器插件。", decoded)

    def test_windows_tb_subprocess_spec_avoids_cmd_pipe_splitting(self) -> None:
        from miao import auth

        args = [
            "sycm", "api", "/cc/live/item/sale/overview.json",
            "--param", "itemId=1000398236411",
            "--param", "dateRange=2026-12-07|2026-12-07",
        ]

        # 1. Portable Windows bundle: bypasses tb.cmd and runs bundled python.exe directly with -X utf8
        with tempfile.TemporaryDirectory() as tmp:
            bundle = Path(tmp)
            py_exe = bundle / "runtime" / "python" / "python.exe"
            py_exe.parent.mkdir(parents=True)
            py_exe.write_bytes(b"")
            base = bundle / "sycm-cli"
            (base / "tb").mkdir(parents=True)
            (base / "tb" / "__main__.py").write_text("", encoding="utf-8")
            launcher = base / "scripts" / "tb.cmd"

            cmd, run_env, extra = auth.build_tb_subprocess_spec(base, launcher, args, {}, is_windows=True)
            self.assertIsInstance(cmd, list)
            self.assertEqual(cmd[0], str(py_exe))
            self.assertIn("-X", cmd)
            self.assertIn("utf8", cmd)
            self.assertIn("dateRange=2026-12-07|2026-12-07", cmd)
            self.assertEqual(run_env["TB_STATE_ROOT"], str(base / ".runtime"))
            self.assertEqual(run_env["PYTHONUTF8"], "1")
            self.assertIn("creationflags", extra)

        # 2. Non-portable Windows fallback (.cmd): quotes pipe-containing args and wraps with cmd.exe /d /s /c
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp) / "my folder" / "sycm-cli"
            launcher = base / "scripts" / "tb.cmd"
            cmd, _, extra = auth.build_tb_subprocess_spec(base, launcher, args, {}, is_windows=True)
            self.assertIsInstance(cmd, str)
            self.assertIn("/d /s /c", cmd)
            self.assertIn(f'"{launcher}"', cmd)
            self.assertIn('"dateRange=2026-12-07|2026-12-07"', cmd)
            self.assertIn("creationflags", extra)

    def test_verify_item_via_sycm_handles_nested_dict_string_and_error_payloads(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "miao.sqlite3"
            # 1. Nested dict under data.data (previously iterated dict keys -> 'str' has no attribute 'get')
            nested_payload = {
                "code": 0,
                "data": {"data": [{"id": "893508827681", "title": "测试商品", "pictUrl": "//img.alicdn.com/a.jpg"}]},
            }
            with patch.object(collector, "_call_json_cli", return_value=nested_payload) as mock_cli:
                found = collector._verify_item_via_sycm(db, "893508827681")
            self.assertIsNotNone(found)
            self.assertEqual(found["title"], "测试商品")
            self.assertEqual(found["pict_url"], "https://img.alicdn.com/a.jpg")
            self.assertIn("--referer", mock_cli.call_args[0][1])

            # 2. String payload in data (e.g. error text) raises clean CollectionError instead of AttributeError
            str_payload = {"code": 0, "data": "系统繁忙，请稍后再试"}
            with patch.object(collector, "_call_json_cli", return_value=str_payload):
                with self.assertRaises(collector.CollectionError) as ctx:
                    collector._verify_item_via_sycm(db, "893508827681")
            self.assertIn("系统繁忙", str(ctx.exception))

            # 3. Non-zero platform code raises CollectionError with platform message
            err_payload = {"code": 5001, "message": "无权限访问该商品", "data": "forbidden"}
            with patch.object(collector, "_call_json_cli", return_value=err_payload):
                with self.assertRaises(collector.CollectionError) as ctx:
                    collector._verify_item_via_sycm(db, "893508827681")
            self.assertEqual(ctx.exception.category, "platform")
            self.assertIn("无权限访问该商品", str(ctx.exception))

            # 4. Arbitrary nested key (e.g. data.recordList) still resolves the item
            arb_nested = {"code": 0, "data": {"recordList": [{"itemId": "893508827681", "title": "任意键名商品"}]}}
            with patch.object(collector, "_call_json_cli", return_value=arb_nested):
                found2 = collector._verify_item_via_sycm(db, "893508827681")
            self.assertIsNotNone(found2)
            self.assertEqual(found2["title"], "任意键名商品")

            # 5. Non-empty dict with no item objects surfaces keys instead of silently returning None
            weird_dict = {"code": 0, "data": {"rgv587_flag": "sm", "url": "https://sycm.taobao.com/check"}}
            with patch.object(collector, "_call_json_cli", return_value=weird_dict):
                with self.assertRaises(collector.CollectionError) as ctx:
                    collector._verify_item_via_sycm(db, "893508827681")
            self.assertEqual(ctx.exception.category, "risk")
            self.assertIn("rgv587_flag", str(ctx.exception))

            # 5b. Baxia _____tmd_____/punish payload from CLI is classified as risk with clear Chinese guidance
            punish_json = '{"code": 0, "data": {"url": "https://sycm.taobao.com:443//cc/common/item/search.json/_____tmd_____/punish?x5secdata=abc"}}'
            punish_proc = subprocess.CompletedProcess([], 0, punish_json.encode("utf-8"), b"")
            with patch.object(collector, "_tb_launcher", return_value=Path("/bin/true")), \
                 patch.object(collector, "_tb_env", return_value={}), \
                 patch.object(collector.subprocess, "run", return_value=punish_proc):
                with self.assertRaises(collector.CollectionError) as ctx:
                    collector._call_json_cli("sycm", ["api", "/cc/common/item/search.json"], max_retries=0)
            self.assertEqual(ctx.exception.category, "risk")
            self.assertIn("滑块验证", ctx.exception.detail)

            # 6. Empty search list + bare code=0 empty overview does not confirm ownership
            def fallback_empty(platform, argv, **kwargs):
                if "/cc/common/item/search.json" in argv:
                    return {"code": 0, "data": []}
                return {"code": 0, "data": {"data": {}}}

            with patch.object(collector, "_call_json_cli", side_effect=fallback_empty):
                self.assertIsNone(collector._verify_item_via_sycm(db, "893508827681"))

            # 6b. Empty search list + explicit matching item evidence succeeds
            def fallback_matched(platform, argv, **kwargs):
                if "/cc/common/item/search.json" in argv:
                    return {"code": 0, "data": []}
                return {"code": 0, "data": {"itemId": "893508827681", "data": {"itmUv": {"value": 3}}}}

            with patch.object(collector, "_call_json_cli", side_effect=fallback_matched):
                found3 = collector._verify_item_via_sycm(db, "893508827681")
            self.assertIsNotNone(found3)
            self.assertEqual(found3["item_id"], "893508827681")

            # 6c. Empty search list + overview returning another item ID is rejected
            def fallback_other_item(platform, argv, **kwargs):
                if "/cc/common/item/search.json" in argv:
                    return {"code": 0, "data": []}
                return {"code": 0, "data": {"itemId": "999999999999", "data": {"itmUv": {"value": 3}}}}

            with patch.object(collector, "_call_json_cli", side_effect=fallback_other_item):
                self.assertIsNone(collector._verify_item_via_sycm(db, "893508827681"))

            # 7. Empty search list + overview 1100 (foreign shop item) returns None
            def fallback_foreign(platform, argv, **kwargs):
                if "/cc/common/item/search.json" in argv:
                    return {"code": 0, "data": []}
                raise collector.CollectionError("sycm", "platform", "/cc/live/item/sale/overview.json", "code=1100: 用户无权限")

            with patch.object(collector, "_call_json_cli", side_effect=fallback_foreign):
                self.assertIsNone(collector._verify_item_via_sycm(db, "893508827681"))


if __name__ == "__main__":
    unittest.main()
