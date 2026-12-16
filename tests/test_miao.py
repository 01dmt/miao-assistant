import http.client
import json
from pathlib import Path
import sqlite3
import subprocess
from tempfile import TemporaryDirectory
import threading
import unittest
from unittest import mock

from miao import auth, collector, notify, query as mq, server as mserver
from miao.schema import ensure_miao_schema


class MiaoAssistantTests(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.db_path = Path(self.tmp.name) / "miao.sqlite3"
        with sqlite3.connect(self.db_path) as conn:
            ensure_miao_schema(conn)

    def test_watched_jobs_alerts_and_readonly_sql(self):
        with mq.connect_ro(self.db_path) as conn:
            hourly = mq.get_hourly_live(conn)
            self.assertIn("link_hourly_board", hourly)
            self.assertIn("alerts", hourly)
            self.assertIn("thresholds", hourly)

            jobs = mq.list_sync_jobs(conn)
            self.assertTrue(any(j["job_id"] == "watched_hourly" for j in jobs))

            sql_res = mq.execute_readonly_sql(conn, "SELECT COUNT(*) AS c FROM watched_items")
            self.assertEqual(sql_res["row_count"], 1)
            with self.assertRaises(ValueError):
                mq.execute_readonly_sql(conn, "DELETE FROM watched_items")

        # Save custom job & thresholds
        saved = collector.save_sync_job(self.db_path, {
            "job_id": "custom_test",
            "name": "测试自定义任务",
            "capabilities": ["sycm.item_overview", "alimama.live_campaigns"],
            "target_mode": "watched",
            "schedule_hourly": False,
        })
        self.assertEqual(saved["job_id"], "custom_test")
        dry = collector.run_sync_job(self.db_path, "custom_test", dry_run=True)
        self.assertEqual(dry["status"], "ok")
        self.assertTrue(collector.delete_sync_job(self.db_path, "custom_test"))

        # Unknown item_id is rejected when not in local catalog (and live verify off)
        with self.assertRaises(ValueError):
            collector.watch_add(self.db_path, None, "999999999999", verify_live=False)

        # Updating alias for an existing watched item works
        with sqlite3.connect(self.db_path) as conn:
            conn.execute(
                "INSERT INTO watched_items(shop, item_id, alias, title, enabled, added_at) VALUES('测试店', '100001', '旧备注', '测试品', 1, '2026-11-26T10:00:00+08:00')"
            )
        upd = collector.watch_update_alias(self.db_path, "测试店", "100001", "新备注A")
        self.assertEqual(upd["alias"], "新备注A")
        with mq.connect_ro(self.db_path) as conn:
            items = mq.list_watched_items(conn, "测试店")["items"]
            self.assertEqual(items[0]["alias"], "新备注A")

    def test_fresh_empty_db_http_server_bootstrap(self):
        fresh_db = Path(self.tmp.name) / "fresh_subdir" / "miao.sqlite3"
        self.assertFalse(fresh_db.exists())

        srv = mserver.ThreadingHTTPServer(("127.0.0.1", 0), mserver.make_handler(fresh_db))
        self.assertTrue(fresh_db.exists())
        port = srv.server_address[1]
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.addCleanup(srv.shutdown)
        self.addCleanup(srv.server_close)

        c = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
        self.addCleanup(c.close)

        c.request("GET", "/")
        r = c.getresponse()
        body = r.read().decode("utf-8")
        self.assertEqual(r.status, 200)
        self.assertIn("喵助理", body)

        for ep in (
            "/api/meta",
            "/api/hourly",
            "/api/watched",
            "/api/jobs",
            "/api/auth/status",
            "/api/capabilities",
            "/api/sync/status",
            "/api/auth/config",
            "/api/notify/config",
            "/api/overview",
            "/api/products",
            "/api/campaigns",
        ):
            c.request("GET", ep)
            r = c.getresponse()
            data = json.loads(r.read().decode("utf-8"))
            self.assertEqual(r.status, 200, ep)
            self.assertIsInstance(data, dict)

        # Adding a watched item on a brand-new empty DB (shop="") must be immediately visible in /api/watched
        with mock.patch.object(
            collector,
            "_verify_item_via_sycm",
            return_value={"item_id": "893508827681", "title": "测试新品", "pict_url": "", "price": 99, "stock": 10},
        ):
            c.request(
                "POST",
                "/api/watched",
                body=json.dumps({"action": "add", "shop": "", "item_id": "893508827681", "alias": "新品"}),
                headers={"Content-Type": "application/json"},
            )
            r = c.getresponse()
            add_res = json.loads(r.read().decode("utf-8"))
            self.assertEqual(r.status, 200)
            self.assertEqual(add_res["added"]["shop"], "默认店铺")
            self.assertEqual([x["item_id"] for x in add_res["items"]], ["893508827681"])

        c.request("GET", "/api/watched?shop=")
        r = c.getresponse()
        watch_list = json.loads(r.read().decode("utf-8"))
        self.assertEqual(r.status, 200)
        self.assertEqual([x["item_id"] for x in watch_list["items"]], ["893508827681"])

        c.request(
            "POST",
            "/api/auth/config",
            body=json.dumps({"mode": "auto", "extension_id": ""}),
            headers={"Content-Type": "application/json"},
        )
        r = c.getresponse()
        data = json.loads(r.read().decode("utf-8"))
        self.assertEqual(r.status, 200)
        self.assertEqual(data["config"]["mode"], "auto")

        # Save Bark notification config with full URL auto-parsing
        c.request(
            "POST",
            "/api/notify/config",
            body=json.dumps({
                "enabled": True,
                "hourly_report": {"enabled": True, "notify_on_success": True, "notify_on_failure": True, "only_scheduled": False},
                "channels": {"bark": {"enabled": True, "device_key": "https://bark.example.com/TestKey123/", "group": "喵助理"}},
            }),
            headers={"Content-Type": "application/json"},
        )
        r = c.getresponse()
        ndata = json.loads(r.read().decode("utf-8"))
        self.assertEqual(r.status, 200)
        self.assertEqual(ndata["config"]["channels"]["bark"]["server_url"], "https://bark.example.com")
        self.assertEqual(ndata["config"]["channels"]["bark"]["device_key"], "TestKey123")

    def test_collection_updates_account_status_and_recovers(self):
        def completed(code, stdout="", stderr=""):
            return subprocess.CompletedProcess([], code, stdout, stderr)

        results = [
            completed(0, '{"data": []}'),
            completed(1, stderr="✗ 生意参谋业务失败 code=5810: You must login system first."),
            completed(1, stderr="✗ 网络请求失败：connection refused"),
            completed(0, '{"code": 0, "data": []}'),
        ]
        with mock.patch.object(collector, "_tb_launcher", return_value=Path("/bin/true")), \
             mock.patch.object(collector.subprocess, "run", side_effect=results):
            collector._call_json_cli("alimama", ["report"], db_path=self.db_path)
            with self.assertRaisesRegex(collector.CollectionError, "登录失效"):
                collector._call_json_cli("sycm", ["report"], db_path=self.db_path)
            connections = auth.get_auth_connections(self.db_path)
            self.assertEqual(connections["sycm"]["category"], "login")
            self.assertEqual(connections["sycm"]["source"], "collection")
            self.assertTrue(connections["alimama"]["ok"])

            with self.assertRaisesRegex(collector.CollectionError, "网络连接异常"):
                collector._call_json_cli("sycm", ["report"], db_path=self.db_path, max_retries=0)
            self.assertEqual(auth.get_auth_connections(self.db_path), connections)

            collector._call_json_cli("sycm", ["report"], db_path=self.db_path)
            self.assertTrue(auth.get_auth_connections(self.db_path)["sycm"]["ok"])

    def test_manual_check_and_config_changes_supersede_old_collection_evidence(self):
        old = "2026-01-01T00:00:00+08:00"
        auth.record_collection_auth(self.db_path, "alimama", "login", old)
        auth.save_auth_config(self.db_path, {"mode": "cookies"})
        with mock.patch.object(auth, "_fetch_shop_profile", return_value={}), \
             mock.patch.object(auth, "_run_tb", side_effect=[(0, "checkAccess 通过"), (0, "probe = ok")]):
            auth.check_auth_status(self.db_path)
        connections = auth.get_auth_connections(self.db_path)
        self.assertEqual(connections["alimama"]["source"], "manual")
        self.assertTrue(connections["alimama"]["ok"])
        self.assertTrue(connections["sycm"]["ok"])

        auth.save_auth_config(self.db_path, {"account": "另一个账号"})
        auth.record_collection_auth(self.db_path, "alimama", "login", old)
        self.assertEqual(auth.get_auth_connections(self.db_path), {})

    def test_bark_hourly_notification_success_and_failure(self):
        notify.save_notify_config(self.db_path, {
            "enabled": True,
            "hourly_report": {
                "enabled": True,
                "notify_on_success": True,
                "notify_on_failure": True,
                "only_scheduled": False,
                "include_alerts": True,
            },
            "channels": {
                "bark": {
                    "enabled": True,
                    "server_url": "https://api.day.app",
                    "device_key": "MockKey123",
                    "group": "喵助理",
                }
            },
        })

        sent: list[dict] = []

        def fake_send_bark(bark_cfg, title, body, *, subtitle=None, level=None, timeout=10):
            sent.append({"title": title, "subtitle": subtitle, "body": body, "level": level, "key": bark_cfg["device_key"]})
            return {"channel": "bark", "ok": True, "http_status": 200, "message": "success", "error": None}

        with mock.patch.object(notify, "send_bark", side_effect=fake_send_bark):
            # 1. Failure notification includes reason + timeSensitive level
            fail_res = notify.notify_hourly_sync_result(
                self.db_path,
                {
                    "job_id": "watched_hourly",
                    "status": "error",
                    "summary": "失败(1): alimama.live_campaigns",
                    "logs": ["[16:00:01] [万相台计划实时] 失败：取数桥扩展未连接"],
                },
                trigger="schedule",
                is_hourly_job=True,
            )
            self.assertTrue(fail_res["ok"])
            self.assertIn("失败", sent[-1]["title"])
            self.assertIn("取数桥扩展未连接", sent[-1]["body"])
            self.assertEqual(sent[-1]["level"], "timeSensitive")

            # 2. Success notification sends hourly briefing
            ok_res = notify.notify_hourly_sync_result(
                self.db_path,
                {
                    "job_id": "watched_hourly",
                    "status": "ok",
                    "summary": "单品总览 2条；万相台计划 5条",
                    "logs": [],
                },
                trigger="schedule",
                is_hourly_job=True,
            )
            self.assertTrue(ok_res["ok"])
            self.assertIn("小时报", sent[-1]["title"])
            self.assertIsNone(sent[-1]["level"])

    def test_daily_and_hourly_notifications_use_paid_attribution_for_roi(self):
        metrics = {
            "pay_amt": 1000,
            "ztc_spend": 50, "ztc_gmv": 200,
            "site_spend": 150, "site_gmv": 300,
        }
        no_attribution = {"pay_amt": 800, "crowd_spend": 50, "crowd_gmv": 0}
        date = "2026-11-26"
        daily_board = [
            {"alias": "A", "watched": True, "rows": [{"date": date, "metrics": metrics}]},
            {"alias": "B", "watched": True, "rows": [{"date": date, "metrics": no_attribution}]},
        ]
        plan_totals = {"spend": 250, "attributed_gmv": 500}
        with mock.patch.object(mq, "get_watched_daily", return_value={"link_daily_board": daily_board}), \
             mock.patch.object(mq, "query_watched_daily_ad_totals", return_value=plan_totals):
            _, subtitle, body, _ = notify.build_daily_summary_message(self.db_path, date)
        self.assertIn("费比20.0% · 综合ROI 2.50", body)
        self.assertIn("综合ROI 0.00", body)
        self.assertIn("ROI 2.00", subtitle)

        hourly_board = [{
            "alias": "A", "watched": True, "rows": [{
                "hour": "15:00", "cumulative": metrics,
                "delta": {"pay_amt": 400, "pay_buyers": 3, "ztc_spend": 25, "ztc_gmv": 100},
            }],
        }]
        hourly = {"link_hourly_board": hourly_board, "alerts": [{"title": "付费费比偏高"}]}
        with mock.patch.object(mq, "get_hourly_live", return_value=hourly):
            title, subtitle, body, _ = notify.build_hourly_report_message(self.db_path)
        self.assertEqual(title, "🐱 15:00 小时报")
        self.assertEqual(subtitle, "")
        self.assertEqual(
            body,
            "「A」\n本时 ▸ 花费¥25 · ROI 4.00 · 实付3人\n"
            "今日 ▸ GMV¥1,000 · ROI 2.50 · 费比20.0%",
        )

    def test_hourly_5min_delay_filter_and_all_snapshots_mode(self):
        from miao import _base_query as bq

        ts_list = [
            "2026-11-26T15:00:12+08:00",  # on-time (12s) -> kept for 15:00
            "2026-11-26T15:03:00+08:00",  # same hour, later -> deduped in strict mode
            "2026-11-26T16:05:00+08:00",  # boundary exact 5m00s -> kept for 16:00
            "2026-11-26T17:05:01+08:00",  # 5m01s -> rejected in strict mode!
            "2026-11-26T17:32:10+08:00",  # mid-hour manual sync -> rejected in strict mode!
        ]
        strict = bq._pick_hourly_slots(ts_list, all_snapshots=False, max_delay_minutes=5)
        self.assertEqual([h for h, _ in strict], ["15:00", "16:00"])
        self.assertEqual(strict[0][1], "2026-11-26T15:00:12+08:00")

        full = bq._pick_hourly_slots(ts_list, all_snapshots=True, max_delay_minutes=5)
        self.assertEqual(len(full), 5)
        self.assertEqual([h for h, _ in full], ["15:00", "15:03", "16:05", "17:05", "17:32"])

    def test_builtin_browser_info(self):
        import os
        from unittest import mock
        from miao import auth

        # Local non-Docker environment without env/config -> disabled
        with mock.patch.dict(os.environ, {}, clear=False), mock.patch.object(auth.Path, "exists", return_value=False):
            os.environ.pop("MIAO_BROWSER_URL", None)
            os.environ.pop("MIAO_BROWSER_PORT", None)
            os.environ.pop("MIAO_BROWSER_SCHEME", None)
            info = auth.get_builtin_browser_info(self.db_path)
            self.assertFalse(info["enabled"])
            self.assertEqual(info["url"], "")
            self.assertEqual(info["port"], 4321)

        # Docker environment -> enabled with default https:4321
        with mock.patch.object(auth.Path, "exists", return_value=True):
            info = auth.get_builtin_browser_info(self.db_path)
            self.assertTrue(info["enabled"])
            self.assertTrue(info["in_docker"])
            self.assertEqual(info["scheme"], "https")
            self.assertEqual(info["port"], 4321)

        # Saved custom browser_url overrides env and enables built-in browser
        auth.save_auth_config(self.db_path, {"browser_url": "https://10.10.10.3:4321/"})
        with mock.patch.object(auth.Path, "exists", return_value=False):
            info = auth.get_builtin_browser_info(self.db_path)
            self.assertTrue(info["enabled"])
            self.assertEqual(info["url"], "https://10.10.10.3:4321/")

    def test_feishu_notify_channel(self):
        from unittest import mock
        from miao import notify

        # 1. Self-built App mode (personal direct message)
        saved_app = notify.save_notify_config(
            self.db_path,
            {
                "enabled": True,
                "channels": {
                    "feishu": {
                        "enabled": True,
                        "mode": "app",
                        "app_id": "cli_test123",
                        "app_secret": "sec_test456",
                        "receive_id": "ou_testuser789",
                        "receive_id_type": "auto",
                        "url": "http://10.10.10.3:4320/",
                    }
                },
            },
        )
        self.assertEqual(saved_app["channels"]["feishu"]["mode"], "app")
        self.assertEqual(notify._infer_feishu_receive_id_type("ou_abc"), "open_id")
        self.assertEqual(notify._infer_feishu_receive_id_type("a@b.com"), "email")
        self.assertEqual(notify._infer_feishu_receive_id_type("oc_grp"), "chat_id")

        calls = []

        class _FakeResp:
            def __init__(self, payload: bytes):
                self.status = 200
                self._payload = payload
            def __enter__(self): return self
            def __exit__(self, *a): return False
            def read(self): return self._payload

        def fake_app_urlopen(req, timeout=10):
            body = json.loads(req.data.decode("utf-8"))
            calls.append((req.full_url, body))
            if "tenant_access_token" in req.full_url:
                return _FakeResp(b'{"code": 0, "tenant_access_token": "t-fake-token", "expire": 7200}')
            return _FakeResp(b'{"code": 0, "msg": "success"}')

        with mock.patch.object(notify, "urlopen", side_effect=fake_app_urlopen):
            res_app = notify.dispatch_notification(self.db_path, "🐱 15:00 小时报", "测试正文", subtitle="副标题")
        self.assertTrue(res_app["ok"])
        self.assertEqual(len(calls), 2)
        self.assertIn("receive_id_type=open_id", calls[1][0])
        self.assertEqual(calls[1][1]["receive_id"], "ou_testuser789")
        self.assertEqual(calls[1][1]["msg_type"], "interactive")

        # 2. Group Webhook mode with signing
        notify.save_notify_config(
            self.db_path,
            {
                "enabled": True,
                "channels": {
                    "feishu": {
                        "enabled": True,
                        "mode": "webhook",
                        "webhook_url": "https://open.feishu.cn/open-apis/bot/v2/hook/test-token",
                        "secret": "test-secret",
                    }
                },
            },
        )
        self.assertEqual(len(notify._feishu_sign("1700000000", "test-secret")), 44)
        captured = {}

        def fake_wh_urlopen(req, timeout=10):
            captured["url"] = req.full_url
            captured["body"] = json.loads(req.data.decode("utf-8"))
            return _FakeResp(b'{"code": 0, "msg": "success"}')

        with mock.patch.object(notify, "urlopen", side_effect=fake_wh_urlopen):
            res = notify.dispatch_notification(self.db_path, "🐱 15:00 小时报", "测试正文", subtitle="副标题")
        self.assertTrue(res["ok"])
        self.assertEqual(res["results"][0]["channel"], "feishu")
        self.assertEqual(captured["body"]["msg_type"], "interactive")
        self.assertIn("sign", captured["body"])
        self.assertIn("timestamp", captured["body"])

    def test_dingtalk_notify_channel(self):
        from unittest import mock
        from miao import notify

        saved = notify.save_notify_config(
            self.db_path,
            {
                "enabled": True,
                "channels": {
                    "dingtalk": {
                        "enabled": True,
                        "webhook_url": "https://oapi.dingtalk.com/robot/send?access_token=tok123",
                        "secret": "SECtestsecret",
                        "keyword": "喵助理",
                        "url": "http://10.10.10.3:4320/",
                    }
                },
            },
        )
        self.assertTrue(saved["channels"]["dingtalk"]["enabled"])
        self.assertTrue(len(notify._dingtalk_sign("1700000000000", "SECtestsecret")) >= 40)

        captured = {}

        class _FakeResp:
            status = 200
            def __enter__(self): return self
            def __exit__(self, *a): return False
            def read(self): return b'{"errcode": 0, "errmsg": "ok"}'

        def fake_urlopen(req, timeout=10):
            captured["url"] = req.full_url
            captured["body"] = json.loads(req.data.decode("utf-8"))
            return _FakeResp()

        with mock.patch.object(notify, "urlopen", side_effect=fake_urlopen):
            res = notify.dispatch_notification(self.db_path, "17:00 小时报", "测试正文", subtitle="副标题")
        self.assertTrue(res["ok"])
        self.assertEqual(res["results"][0]["channel"], "dingtalk")
        self.assertIn("&timestamp=", captured["url"])
        self.assertIn("&sign=", captured["url"])
        self.assertEqual(captured["body"]["msgtype"], "actionCard")
        self.assertIn("[喵助理]", captured["body"]["actionCard"]["title"])


if __name__ == "__main__":
    unittest.main()
