"""Security and functional tests for miao.ai (DeepSeek official + custom OpenAI-compatible)."""
from __future__ import annotations

from http.server import BaseHTTPRequestHandler, HTTPServer
import json
import os
from pathlib import Path
import sqlite3
import stat
import tempfile
import threading
import unittest
from urllib.request import Request, urlopen

from miao import ai
from miao.server import make_handler


class TestMiaoAiSecurityAndConfig(unittest.TestCase):
    def test_encrypt_at_rest_and_never_echo_plaintext(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "miao.sqlite3"
            secret_ds = "sk-deepseek-super-secret-987654"
            secret_oc = "sk-custom-relay-secret-123456"

            saved = ai.save_ai_config(db, {
                "active_provider": "deepseek",
                "providers": {
                    "deepseek": {
                        "enabled": True,
                        "api_key": secret_ds,
                        "model": "deepseek-v4-pro",
                        "thinking_mode": "enabled",
                        "reasoning_effort": "max",
                    },
                    "openai_compat": {
                        "enabled": True,
                        "provider_name": "局域网网关",
                        "base_url": "http://10.10.10.3:8317/v1/chat/completions",
                        "api_key": secret_oc,
                        "model": "gpt-4o-mini",
                    },
                },
            })

            # Plaintext keys must NEVER appear in sanitized return
            serialized = json.dumps(saved, ensure_ascii=False)
            self.assertNotIn(secret_ds, serialized)
            self.assertNotIn(secret_oc, serialized)
            self.assertTrue(saved["providers"]["deepseek"]["has_api_key"])
            self.assertEqual(saved["providers"]["deepseek"]["api_key_masked"], "sk-••••7654")
            self.assertEqual(saved["providers"]["openai_compat"]["base_url"], "http://10.10.10.3:8317/v1")
            self.assertEqual(saved["providers"]["openai_compat"]["api_key_masked"], "sk-••••3456")

            # Key file must be 0600 on POSIX
            key_file = db.parent / ".ai_secret.key"
            self.assertTrue(key_file.is_file())
            if os.name == "posix":
                self.assertEqual(stat.S_IMODE(key_file.stat().st_mode), 0o600)

            # Plaintext keys must NEVER appear in SQLite raw JSON
            with sqlite3.connect(db) as conn:
                raw_json = conn.execute("SELECT value_json FROM miao_settings WHERE key='ai_config'").fetchone()[0]
            self.assertNotIn(secret_ds, raw_json)
            self.assertNotIn(secret_oc, raw_json)
            self.assertIn("enc:v1:", raw_json)

            # Tampered ciphertext fails HMAC verification cleanly
            raw_obj = json.loads(raw_json)
            tok = raw_obj["providers"]["deepseek"]["api_key_enc"]
            tampered = tok[:-2] + ("AA" if not tok.endswith("AA") else "BB")
            self.assertEqual(ai.decrypt_secret(db, tampered), "")

            # Saving without api_key preserves existing encrypted secret
            saved2 = ai.save_ai_config(db, {
                "providers": {"deepseek": {"model": "deepseek-flash", "thinking_mode": "disabled", "reasoning_effort": "low"}}
            })
            self.assertTrue(saved2["providers"]["deepseek"]["has_api_key"])
            self.assertEqual(saved2["providers"]["deepseek"]["api_key_masked"], "sk-••••7654")
            self.assertEqual(saved2["providers"]["deepseek"]["model"], "deepseek-flash")
            self.assertEqual(saved2["providers"]["deepseek"]["thinking_mode"], "disabled")
            self.assertEqual(saved2["providers"]["deepseek"]["reasoning_effort"], "low")

            # Explicit clear_api_key removes stored key
            saved3 = ai.save_ai_config(db, {
                "providers": {"deepseek": {"clear_api_key": True}}
            })
            self.assertFalse(saved3["providers"]["deepseek"]["has_api_key"])
            self.assertEqual(saved3["providers"]["deepseek"]["api_key_masked"], "")

    def test_url_and_secret_validation_blocks_ssrf_and_injection(self) -> None:
        # Allowed URLs
        self.assertEqual(ai.validate_base_url("https://api.openai.com/v1/"), "https://api.openai.com/v1")
        self.assertEqual(ai.validate_base_url("https://openrouter.ai/api/v1/chat/completions"), "https://openrouter.ai/api/v1")
        self.assertEqual(ai.validate_base_url("http://127.0.0.1:11434/v1"), "http://127.0.0.1:11434/v1")
        self.assertEqual(ai.validate_base_url("http://10.10.10.3:8317/v1"), "http://10.10.10.3:8317/v1")

        # Forbidden URLs
        for bad in (
            "http://api.openai.com/v1",               # cleartext public HTTP
            "http://169.254.169.254/latest/meta-data",# AWS/cloud metadata
            "https://169.254.169.254/v1",             # link-local IP
            "https://metadata.google.internal/v1",    # GCP metadata
            "https://user:pass@api.openai.com/v1",    # embedded credentials
            "file:///etc/passwd",                     # non-http scheme
            "http://0.0.0.0:8080/v1",                 # unspecified IP
        ):
            with self.assertRaises(ValueError, msg=f"Should reject {bad}"):
                ai.validate_base_url(bad)

        # Reject header-injection control chars in API key
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "miao.sqlite3"
            with self.assertRaises(ValueError):
                ai.encrypt_secret(db, "sk-abc\r\nX-Injected: 1")

            # Prevent key exfiltration when changing host via overrides without new key
            ai.save_ai_config(db, {
                "providers": {
                    "openai_compat": {
                        "enabled": True,
                        "base_url": "https://api.openai.com/v1",
                        "api_key": "sk-real-secret-12345678",
                        "model": "gpt-4o-mini",
                    }
                }
            })
            with self.assertRaises(ValueError):
                ai._resolve_provider_runtime(
                    db,
                    "openai_compat",
                    overrides={"base_url": "https://evil.example.com/v1", "model": "gpt-4o-mini"},
                )

    def test_http_endpoints_live_mock_provider_and_redirect_block(self) -> None:
        received_auth: list[str] = []

        class MockOpenAiHandler(BaseHTTPRequestHandler):
            def log_message(self, fmt, *args):
                pass

            def do_GET(self):
                if self.path == "/redirect/v1/models":
                    self.send_response(302)
                    self.send_header("Location", "https://example.com/")
                    self.end_headers()
                    return
                received_auth.append(self.headers.get("Authorization") or "")
                body = json.dumps({"data": [{"id": "mock-gpt-4o"}, {"id": "mock-claude"}]}).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_POST(self):
                received_auth.append(self.headers.get("Authorization") or "")
                length = int(self.headers.get("Content-Length") or "0")
                req_json = json.loads(self.rfile.read(length).decode("utf-8"))
                if req_json.get("model") == "fail-secret":
                    # Upstream echoes bearer token in error message -> must be redacted!
                    err = json.dumps({"error": {"message": "bad token sk-local-test-99887766"}}).encode("utf-8")
                    self.send_response(401)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(err)))
                    self.end_headers()
                    self.wfile.write(err)
                    return
                body = json.dumps({
                    "model": req_json.get("model"),
                    "choices": [{"message": {"role": "assistant", "content": "OK"}}],
                }).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

        mock_srv = HTTPServer(("127.0.0.1", 0), MockOpenAiHandler)
        mock_port = mock_srv.server_port
        threading.Thread(target=mock_srv.serve_forever, daemon=True).start()

        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "miao.sqlite3"
            miao_srv = HTTPServer(("127.0.0.1", 0), make_handler(db))
            miao_port = miao_srv.server_port
            threading.Thread(target=miao_srv.serve_forever, daemon=True).start()
            try:
                def post(path: str, payload: dict):
                    req = Request(
                        f"http://127.0.0.1:{miao_port}{path}",
                        data=json.dumps(payload).encode("utf-8"),
                        headers={"Content-Type": "application/json"},
                        method="POST",
                    )
                    with urlopen(req, timeout=5) as r:
                        return json.loads(r.read().decode("utf-8"))

                # Save custom provider pointing to local mock
                res_save = post("/api/ai/config", {
                    "active_provider": "openai_compat",
                    "providers": {
                        "openai_compat": {
                            "enabled": True,
                            "provider_name": "本地测试网关",
                            "base_url": f"http://127.0.0.1:{mock_port}/v1",
                            "api_key": "sk-local-test-99887766",
                            "model": "mock-gpt-4o",
                        }
                    },
                })
                self.assertTrue(res_save["ok"])
                self.assertNotIn("sk-local-test-99887766", json.dumps(res_save))

                # List models
                res_models = post("/api/ai/models", {"provider": "openai_compat"})
                self.assertEqual(res_models["models"], ["mock-claude", "mock-gpt-4o"])

                # Test connectivity
                res_test = post("/api/ai/test", {"provider": "openai_compat"})
                self.assertTrue(res_test["ok"])
                self.assertEqual(res_test["reply_preview"], "OK")
                self.assertIn("Bearer sk-local-test-99887766", received_auth)

                # Error redaction test (API key must be redacted from error response)
                err_res = ai.test_ai_connection(db, "openai_compat", overrides={"model": "fail-secret"})
                self.assertFalse(err_res["ok"])
                self.assertNotIn("sk-local-test-99887766", err_res["error"])
                self.assertIn("***REDACTED***", err_res["error"])

                # Redirect block test
                with self.assertRaises(RuntimeError) as ctx:
                    ai.list_provider_models(
                        db,
                        "openai_compat",
                        overrides={"base_url": f"http://127.0.0.1:{mock_port}/redirect/v1", "api_key": "sk-local-test-99887766"},
                    )
                self.assertIn("重定向", str(ctx.exception))
            finally:
                miao_srv.shutdown()
                miao_srv.server_close()
                mock_srv.shutdown()
                mock_srv.server_close()

    def test_prompts_config_and_title_ai_analysis_pipeline(self) -> None:
        from miao.collector import _save_wh_batch
        from miao.schema import ensure_miao_schema

        received_prompts: list[dict] = []

        class MockTitleAiHandler(BaseHTTPRequestHandler):
            def log_message(self, fmt, *args):
                pass

            def do_POST(self):
                length = int(self.headers.get("Content-Length") or "0")
                req_json = json.loads(self.rfile.read(length).decode("utf-8"))
                received_prompts.append(req_json)
                md = (
                    "### 1. 词根优化结论（添加 / 删除 / 尝试三维度）\n"
                    "| 维度 | 词根 | 命中特征 | 本店实测 | 市场表现 | 建议 |\n"
                    "|---|---|---|---|---|---|\n"
                    "| 添加 | 电吹风 | 市场大且缺失 | 30d 109uv | #13 2万~4万 | 进标题 |\n"
                    "| 删除 | 理发店 | 低转化 | 7d 28uv 1付 | #60 | 删除 |\n"
                    "| 尝试 | 吹头发 | 高CVR潜力 | 0uv | #32 | 测试 |\n\n"
                    "### 2. 基于三维度结论的 3 套 60 字节组合标题\n"
                    "- **候选标题**：`官方旗舰】2026新款电吹风机筒家用负离子静音不伤护发速干大风力`\n"
                    "- 删除词根：理发店、专用；添加词根：电吹风、不伤发、大风力；尝试词根：无。\n"
                    "- **候选标题**：`官方旗舰2026新款电吹风机家用负离子护发静音速干不伤发高速风筒`\n"
                    "- **候选标题**：`官方旗舰2026新款徕芬戴森第一名电吹风机家用负离子护发静音速干超大风力超长测试`\n"
                )
                body = json.dumps({
                    "model": req_json.get("model"),
                    "choices": [{"message": {"role": "assistant", "content": md}}],
                    "usage": {"prompt_tokens": 800, "completion_tokens": 300, "total_tokens": 1100},
                }, ensure_ascii=False).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

        mock_srv = HTTPServer(("127.0.0.1", 0), MockTitleAiHandler)
        mock_port = mock_srv.server_port
        threading.Thread(target=mock_srv.serve_forever, daemon=True).start()

        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "miao.sqlite3"
            # Seed watched items, daily_items title history, title_analysis & market_search_rank
            with sqlite3.connect(db) as conn:
                ensure_miao_schema(conn)
                conn.execute(
                    "INSERT INTO watched_items(shop, item_id, alias, title, enabled, added_at) VALUES(?,?,?,?,1,?)",
                    ("测试旗舰店", "9001", "188主推", "旧标题", "2026-12-01T10:00:00+08:00"),
                )
                conn.execute(
                    "INSERT INTO watched_items(shop, item_id, alias, title, enabled, added_at) VALUES(?,?,?,?,1,?)",
                    ("测试旗舰店", "9002", "138宿舍款", "2026新款电吹风机宿舍用风筒", "2026-12-01T10:00:00+08:00"),
                )
                _save_wh_batch(
                    conn, "测试旗舰店", "sycm.daily_items", "2026-12-05", "", "2026-12-06T09:00:00+08:00",
                    [("9001", "2026新款高速电吹风机家用负离子护发速干大风强力理发店专用风筒", {"cateId": "350213", "payAmt": 1880, "payByrCnt": 10, "uv": 50}, {})],
                )
                _save_wh_batch(
                    conn, "测试旗舰店", "sycm.daily_items", "2026-12-06", "", "2026-12-07T09:00:00+08:00",
                    [("9001", "官方旗舰】2026新款吹风机家用负离子静音护发速干理发店专用风筒", {"cateId": "350213", "payAmt": 1880, "payByrCnt": 10, "uv": 50}, {})],
                )
                _save_wh_batch(
                    conn, "测试旗舰店", "sycm.title_analysis", "2026-12-07", "2026-12-01_2026-12-07:9001", "2026-12-08T10:00:00+08:00",
                    [(
                        "9001",
                        "标题分析 9001",
                        {
                            "has_search_export": True,
                            "words": [
                                {"word": "官方", "uv": 1, "pay_rate": 1.0},
                                {"word": "吹风机", "uv": 80, "pay_rate": 0.2},
                                {"word": "静音", "uv": 20, "pay_rate": 0.35},
                                {"word": "理发店", "uv": 25, "pay_rate": 0.04},
                            ],
                            "se_keyword": [
                                {"keyword": "吹风机", "uv": 50, "pay_buyers": 12, "pay_rate": 0.24, "cart_cnt": 5, "collect_buyers": 1},
                                {"keyword": "静音不伤发吹风机", "uv": 5, "pay_buyers": 3, "pay_rate": 0.6, "cart_cnt": 2, "collect_buyers": 0},
                                {"keyword": "吹风机理发店专用", "uv": 15, "pay_buyers": 0, "pay_rate": 0.0, "cart_cnt": 0, "collect_buyers": 0},
                            ],
                        },
                        {},
                    )],
                )
                _save_wh_batch(
                    conn, "测试旗舰店", "sycm.market_search_rank", "2026-12-07", "350213", "2026-12-08T10:05:00+08:00",
                    [(
                        "350213",
                        "搜索排行 电吹风",
                        {
                            "cate_id": "350213",
                            "cate_name": "个人护理 > 电吹风",
                            "data_date": "2026-12-07",
                            "windows": {
                                "day": {"rows": [
                                    {"rank": 1, "keyword": "吹风机", "popularity": "4万 ~ 8万", "click_rate": 0.84, "pay_rate": "20% ~ 25%"},
                                    {"rank": 2, "keyword": "徕芬吹风机", "popularity": "2万 ~ 4万", "click_rate": 0.52, "pay_rate": "10% ~ 15%"},
                                    {"rank": 12, "keyword": "电吹风", "popularity": "2500 ~ 5000", "click_rate": 0.83, "pay_rate": "25% ~ 30%"},
                                    {"rank": 18, "keyword": "静音不伤发吹风机", "popularity": "1200 ~ 2500", "click_rate": 0.88, "pay_rate": "25% ~ 30%"},
                                    {"rank": 19, "keyword": "吹风机超大风力", "popularity": "1200 ~ 2500", "click_rate": 0.91, "pay_rate": "25% ~ 30%"},
                                ]},
                                "recent7": {"rows": [
                                    {"rank": 1, "keyword": "吹风机", "popularity": "30万 ~ 60万", "click_rate": 0.82, "pay_rate": "20% ~ 25%"},
                                    {"rank": 2, "keyword": "徕芬吹风机", "popularity": "8万 ~ 15万", "click_rate": 0.51, "pay_rate": "10% ~ 15%"},
                                    {"rank": 13, "keyword": "电吹风", "popularity": "2万 ~ 4万", "click_rate": 0.83, "pay_rate": "25% ~ 30%"},
                                    {"rank": 22, "keyword": "静音不伤发吹风机", "popularity": "1万 ~ 2万", "click_rate": 0.88, "pay_rate": "25% ~ 30%"},
                                    {"rank": 24, "keyword": "吹风机超大风力", "popularity": "1万 ~ 2万", "click_rate": 0.91, "pay_rate": "25% ~ 30%"},
                                    {"rank": 60, "keyword": "吹风机理发店专用", "popularity": "2500 ~ 5000", "click_rate": 1.01, "pay_rate": "20% ~ 25%"},
                                ]},
                                "recent30": {"rows": [
                                    {"rank": 1, "keyword": "吹风机", "popularity": "120万 ~ 250万", "click_rate": 0.83, "pay_rate": "20% ~ 25%"},
                                    {"rank": 31, "keyword": "静音不伤发吹风机", "popularity": "4万 ~ 8万", "click_rate": 0.88, "pay_rate": "25% ~ 30%"},
                                    {"rank": 24, "keyword": "吹风机超大风力", "popularity": "4万 ~ 8万", "click_rate": 0.91, "pay_rate": "25% ~ 30%"},
                                ]},
                            },
                        },
                        {},
                    )],
                )

            miao_srv = HTTPServer(("127.0.0.1", 0), make_handler(db))
            miao_port = miao_srv.server_port
            threading.Thread(target=miao_srv.serve_forever, daemon=True).start()
            try:
                def post(path: str, payload: dict):
                    req = Request(
                        f"http://127.0.0.1:{miao_port}{path}",
                        data=json.dumps(payload).encode("utf-8"),
                        headers={"Content-Type": "application/json"},
                        method="POST",
                    )
                    with urlopen(req, timeout=5) as r:
                        return json.loads(r.read().decode("utf-8"))

                def get(path: str):
                    with urlopen(f"http://127.0.0.1:{miao_port}{path}", timeout=5) as r:
                        return json.loads(r.read().decode("utf-8"))

                # Save provider + custom prompt
                custom_sys = "自定义系统提示词-仅测试校验"
                res_cfg = post("/api/ai/config", {
                    "active_provider": "openai_compat",
                    "providers": {
                        "openai_compat": {
                            "enabled": True,
                            "base_url": f"http://127.0.0.1:{mock_port}/v1",
                            "api_key": "sk-prompt-test-1234",
                            "model": "mock-deepseek",
                        }
                    },
                    "prompts": {
                        "title_search_system_prompt": custom_sys,
                        "title_search_temperature": 0.35,
                        "title_search_max_tokens": 2400,
                        "title_search_brand_excludes": "某测试品牌",
                    },
                })
                self.assertEqual(res_cfg["config"]["prompts"]["title_search_system_prompt"], custom_sys)
                self.assertEqual(res_cfg["config"]["prompts"]["title_search_temperature"], 0.35)
                self.assertEqual(res_cfg["config"]["prompts"]["title_search_max_tokens"], 2400)

                # Inspect preprocessed payload
                res_payload = get("/api/title/ai_payload?item_id=9001&start=2026-12-01&end=2026-12-07")
                self.assertTrue(res_payload["ok"])
                p = res_payload["payload"]
                self.assertEqual(p["item"]["current_title_bytes"], 60)
                self.assertTrue(p["item"]["changed_within_7d"])
                self.assertNotIn("sibling_items", p["item"])
                self.assertTrue(p["market_search_rank"]["has_data"])
                generic_kws = [x["kw"] for x in p["market_search_rank"]["generic_top35"]]
                self.assertIn("电吹风", generic_kws)
                self.assertNotIn("徕芬吹风机", generic_kws)

                # Run AI analyze
                rep = post("/api/title/ai_analyze", {
                    "item_id": "9001",
                    "start_date": "2026-12-01",
                    "end_date": "2026-12-07",
                })
                self.assertTrue(rep["ok"])
                self.assertEqual(rep["model"], "mock-deepseek")
                self.assertEqual(received_prompts[-1]["messages"][0]["content"], custom_sys)
                self.assertEqual(received_prompts[-1]["temperature"], 0.35)
                self.assertEqual(received_prompts[-1]["max_tokens"], 2400)

                # Verify post-check validation on the 3 candidate titles
                cands = rep["validated_titles"]
                self.assertEqual(len(cands), 3)
                self.assertTrue(cands[0]["ok_length"])
                self.assertEqual(cands[0]["tb_bytes"], 60)
                self.assertFalse(cands[0]["has_orphan_bracket"])
                self.assertEqual(cands[0]["added_roots"], ["电吹风", "不伤发", "大风力"])
                self.assertEqual(cands[0]["deleted_roots"], ["理发店", "专用"])
                self.assertEqual(rep["root_actions"]["add"][0]["root"], "电吹风")
                self.assertEqual(rep["root_actions"]["remove"][0]["root"], "理发店")
                self.assertEqual(rep["root_actions"]["try"][0]["root"], "吹头发")
                self.assertEqual(cands[0]["forbidden_hits"], [])
                # Single-char sharing checks: 电吹风机筒 + 不伤护发 eliminates duplicate 风(wind) & 发(hair), only 风 in 大风力 repeats once
                self.assertIn("「风」×2", cands[0]["redundant_hints"])
                self.assertNotIn("「发」×2", cands[0]["redundant_hints"])
                self.assertEqual(ai._find_redundant_char_hints("官方旗舰】2026新款电吹风机筒家用负离子静音不伤护发速干大力"), [])
                # Scattered match checks
                self.assertTrue(ai._title_covers_scattered("电吹风机筒", "吹风筒"))
                self.assertTrue(ai._title_covers_scattered("电吹风机筒", "风筒"))
                self.assertTrue(ai._title_covers_scattered("电吹风机筒", "电吹风"))
                self.assertTrue(ai._title_covers_scattered("电吹风机筒", "吹风机"))
                self.assertTrue(ai._title_covers_scattered("不伤护发", "护发"))
                self.assertTrue(ai._title_covers_scattered("不伤护发", "不伤发"))
                self.assertGreater(cands[0]["pop7_delta"], 0)
                self.assertFalse(cands[2]["ok_length"])
                self.assertIn("第一名", cands[2]["forbidden_hits"])
                self.assertTrue(len(cands[2]["brand_hits"]) >= 1)

                # Cached report retrieval
                rep_get = get("/api/title/ai_report?item_id=9001&start=2026-12-01&end=2026-12-07")
                self.assertTrue(rep_get["has_report"])
                self.assertEqual(rep_get["report"]["model"], "mock-deepseek")

                # Reset prompts back to default
                res_reset = post("/api/ai/config", {"reset_prompts": True})
                self.assertEqual(
                    res_reset["config"]["prompts"]["title_search_system_prompt"],
                    ai.DEFAULT_TITLE_SEARCH_SYSTEM_PROMPT,
                )
            finally:
                miao_srv.shutdown()
                miao_srv.server_close()
                mock_srv.shutdown()
                mock_srv.server_close()


if __name__ == "__main__":
    unittest.main()
