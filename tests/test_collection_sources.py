"""Offline tests for explicit per-shop account source binding in miao.collector."""
from __future__ import annotations

from datetime import datetime
import hashlib
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import types
import unittest
from unittest.mock import patch

from miao import account_sources, auth, browser as managed_browser, collector, db, login_recovery, reviews
from miao.config import CN
from miao.schema import ensure_miao_schema
from miao.task_queue import CollectionBinding

_REAL_GET_SHOP_SOURCE = account_sources.get_shop_source
_REAL_SHOP_BINDING = account_sources.shop_binding


def _source(
    shop: str,
    *,
    shop_uid: str,
    operator_uid: str,
    instance_id: str,
    account_source_id: str | None = None,
    version: int = 1,
    egress_profile_id: str = "default",
    enabled: bool = True,
    verified_at: str = "2026-12-20T00:00:00+08:00",
    nickname: str = "",
) -> dict:
    return {
        "shop": shop,
        "shop_uid": shop_uid,
        "operator_uid": operator_uid,
        "instance_id": instance_id,
        "account_source_id": account_source_id or f"shop_{shop}_{version}",
        "version": version,
        "egress_profile_id": egress_profile_id,
        "enabled": enabled,
        "verified_at": verified_at,
        "nickname": nickname,
    }


def _fp(uid: str) -> str:
    return hashlib.sha256(uid.encode("utf-8")).hexdigest()


class CollectionSourcesTests(unittest.TestCase):
    def _fake_shop_binding(self, db_path, shop: str):
        rec = self.sources.get(shop)
        if rec is None:
            return None
        if rec.get("enabled") is not True:
            raise ValueError("该店铺账号绑定已停用")
        if Path(db_path).is_file():
            with db.read_connection(Path(db_path)) as conn:
                account_sources._check_buyer_conflict(
                    conn,
                    instance_id=str(rec.get("instance_id") or ""),
                    uids=(str(rec.get("shop_uid") or ""), str(rec.get("operator_uid") or "")),
                )
        return CollectionBinding(
            account_source_id=str(rec["account_source_id"]),
            role="shop",
            shop=str(rec["shop"]),
            egress_profile_id=str(rec["egress_profile_id"]),
            version=int(rec["version"]),
        )

    def setUp(self) -> None:
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.db = Path(tmp.name) / "miao.sqlite3"
        with db.write_connection(self.db) as conn:
            ensure_miao_schema(conn)
        self.sources: dict[str, dict | None] = {}
        self.enterContext(patch.object(
            account_sources, "get_shop_source",
            side_effect=lambda db_path, shop: (
                dict(self.sources[shop]) if self.sources.get(shop) is not None else None
            ),
        ))
        self.enterContext(patch.object(
            account_sources, "shop_binding",
            side_effect=self._fake_shop_binding,
        ))
        self.enterContext(patch.dict(os.environ, {"MIAO_REVIEW_TAOBAO_INSTANCE": "", "TB_BROWSER": ""}))
        self.enterContext(patch.object(
            managed_browser.get_manager(), "ensure_ready_for_collection",
            return_value={"managed": False, "ready": True},
        ))
        self.enterContext(patch.object(managed_browser, "get_browser_config", return_value={"enabled": False}))
        self.enterContext(patch.object(managed_browser, "detect_profile_instance_id", return_value=""))

    def add_watch(self, shop: str, item_id: str, title: str = "测试商品") -> None:
        with db.write_connection(self.db) as conn, conn:
            conn.execute(
                "INSERT INTO watched_items(shop, item_id, alias, title, pict_url, enabled, added_at) "
                "VALUES(?,?,?,?,?,1,'2026-12-20T00:00:00+08:00')",
                (shop, item_id, "", title, "https://img.alicdn.com/a.jpg"),
            )

    def add_catalog(self, shop: str, item_id: str, title: str = "主档商品") -> None:
        with db.write_connection(self.db) as conn:
            collector._save_wh_batch(
                conn,
                shop,
                "qn.item_catalog",
                "2026-12-20",
                "2026-12-20T00:00:00+08:00",
                "2026-12-20T00:00:00+08:00",
                [(item_id, title, {"state": "on_sale"}, {})],
                status="matched_count",
            )

    def set_buyer_config(self, instance_id: str, buyer_uid: str = "777001", generation: int = 1) -> None:
        with db.write_connection(self.db) as conn, conn:
            conn.execute(
                "INSERT INTO competitor_config(id, buyer_instance, buyer_fingerprint, config_generation) "
                "VALUES(1, ?, ?, ?) "
                "ON CONFLICT(id) DO UPDATE SET buyer_instance=excluded.buyer_instance, "
                "buyer_fingerprint=excluded.buyer_fingerprint, config_generation=excluded.config_generation",
                (instance_id, _fp(buyer_uid), generation),
            )

    def add_job(self, job_id: str = "hour", caps: list[str] | None = None, *, schedule_hourly: bool = False) -> None:
        collector.save_sync_job(self.db, {
            "job_id": job_id,
            "name": job_id,
            "capabilities": caps or ["sycm.item_overview"],
            "target_mode": "watched",
            "schedule_hourly": schedule_hourly,
        })

    def test_dual_shop_explicit_binding_overrides_global_config(self) -> None:
        self.add_watch("A", "101")
        self.add_watch("B", "202")
        self.add_job()
        auth.save_auth_config(self.db, {
            "mode": "cookies", "shop": "A", "shop_uid": "111", "account": "global_a", "chrome_profile": "Default",
        })
        self.sources["A"] = _source(
            "A", shop_uid="111", operator_uid="111001", instance_id="inst_a", account_source_id="src_a",
        )
        self.sources["B"] = _source(
            "B", shop_uid="222", operator_uid="222002", instance_id="inst_b", account_source_id="src_b",
        )

        self.assertEqual(collector.submission_shop(self.db, "B"), "B")
        with self.assertRaisesRegex(collector.CollectionError, "不符"):
            collector.submission_shop(self.db, "C")

        observed_envs: list[dict] = []

        def live_list(env: dict) -> dict:
            self.assertEqual(env["TB_BROWSER"], "inst_b")
            self.assertEqual(env["SYCM_MODE"], "extension")
            self.assertEqual(env["ALIMAMA_MODE"], "extension")
            self.assertNotIn("TB_ACCOUNT", env)
            self.assertNotIn("SYCM_CHROME_PROFILE", env)
            return {
                "browser_binding": "inst_b",
                "current": {"loggedIn": True, "uid": "222002", "nick": "B店:客服"},
            }

        def fetch_profile(env: dict) -> dict:
            self.assertEqual(env["TB_BROWSER"], "inst_b")
            return {"main_user_id": "222", "shop_title": "B店", "login_user_name": "B店:客服"}

        def upstream(platform: str, argv: list[str], env: dict, **kwargs):
            observed_envs.append(dict(env))
            return {"code": 0, "mainUserId": "222", "data": {"data": {"payAmt": 88}}}

        before_cfg = auth.get_auth_config(self.db)
        with patch.object(auth, "_live_list", side_effect=live_list), \
             patch.object(auth, "_fetch_shop_profile", side_effect=fetch_profile), \
             patch.object(collector, "_run_json_cli", side_effect=upstream), \
             patch.object(collector, "record_collection_auth") as rec_auth:
            result = collector.run_sync_job(self.db, "hour", shop="B", delay=0)

        self.assertEqual(result["status"], "ok")
        self.assertEqual(len(observed_envs), 1)
        self.assertEqual(observed_envs[0]["TB_BROWSER"], "inst_b")
        self.assertEqual(auth.get_auth_config(self.db), before_cfg)
        rec_auth.assert_not_called()
        with db.read_connection(self.db) as conn:
            self.assertEqual(
                conn.execute("SELECT shop, status, row_count FROM warehouse_batch").fetchall(),
                [("B", "matched_count", 1)],
            )

    def test_wrong_operator_main_uid_instance_or_payload_never_falls_back(self) -> None:
        self.sources["B"] = _source(
            "B", shop_uid="222", operator_uid="222001", instance_id="inst_b", account_source_id="src_b",
        )
        other = {"id": "inst_other", "loggedIn": True, "uid": "222001"}
        cases = [
            (
                "wrong_operator",
                {"browser_binding": "inst_b", "current": {"loggedIn": True, "uid": "999001"}, "instances": [other]},
                {"main_user_id": "222"},
                "操作员 UID",
            ),
            (
                "wrong_main_uid",
                {"browser_binding": "inst_b", "current": {"loggedIn": True, "uid": "222001"}},
                {"main_user_id": "999"},
                "主账号 UID",
            ),
            (
                "wrong_instance",
                {"browser_binding": "inst_other", "current": {"loggedIn": True, "uid": "222001"}, "instances": [other]},
                {"main_user_id": "222"},
                "不同的浏览器实例",
            ),
            (
                "missing_instance",
                {"current": {"loggedIn": True, "uid": "222001"}},
                {"main_user_id": "222"},
                "未确认指定浏览器实例",
            ),
            (
                "logged_out",
                {"browser_binding": "inst_b", "current": {"loggedIn": False, "uid": ""}},
                {"main_user_id": "222"},
                "未登录",
            ),
            (
                "empty_profile",
                {"browser_binding": "inst_b", "current": {"loggedIn": True, "uid": "222001"}},
                {},
                "主账号 UID",
            ),
        ]
        for label, listed, profile, pattern in cases:
            with self.subTest(label=label), \
                 patch.object(auth, "_live_list", return_value=listed) as live_mock, \
                 patch.object(auth, "_fetch_shop_profile", return_value=profile), \
                 patch.object(auth, "_other_bridge_instances", side_effect=AssertionError("must not switch instance")), \
                 patch.object(auth, "_cookie_env", side_effect=AssertionError("must not fall back to cookies")):
                session = collector._CollectionSession(self.db, shop="B")
                with self.assertRaisesRegex(collector.CollectionError, pattern):
                    session.freeze()
                live_mock.assert_called_once()

    def test_disabled_or_invalid_source_never_degrades_to_global_config(self) -> None:
        self.add_watch("A", "101")
        self.add_job()
        auth.save_auth_config(self.db, {"mode": "extension", "shop": "A", "shop_uid": "111"})
        self.sources["A"] = _source(
            "A", shop_uid="111", operator_uid="111001", instance_id="inst_a",
            account_source_id="src_a", enabled=False,
        )

        with self.assertRaisesRegex(collector.CollectionError, "已禁用"):
            collector.submission_shop(self.db, "A")
        with self.assertRaisesRegex(collector.CollectionError, "已禁用"):
            collector.submission_shop(self.db, None)
        with self.assertRaisesRegex(collector.CollectionError, "已禁用"):
            collector.run_sync_job(self.db, "hour", shop="A", delay=0)
        with self.assertRaisesRegex(collector.CollectionError, "已禁用"):
            collector.backfill_daily_settled(self.db, shop="A", dates=["2026-12-19"], delay=0)
        with self.assertRaisesRegex(collector.CollectionError, "已禁用"):
            collector.watch_add(self.db, "A", "101")
        with self.assertRaisesRegex(collector.CollectionError, "已禁用"):
            collector.fetch_item_sku_sales(self.db, "101", shop="A")
        with self.assertRaisesRegex(collector.CollectionError, "已禁用"):
            collector.fetch_item_title_analysis(self.db, "101", shop="A", start_date="2026-12-19", end_date="2026-12-19")
        with self.assertRaisesRegex(collector.CollectionError, "已禁用"):
            collector.fetch_market_search_rank_for_item(self.db, "A", "101", cate_id="5001")

        # Valid bridge.instance containing a dot must be accepted (matches account_sources._valid_instance_id)
        self.sources["A"] = _source(
            "A", shop_uid="111", operator_uid="111001", instance_id="bridge.instance", account_source_id="src_a",
        )
        self.assertEqual(collector.submission_shop(self.db, "A"), "A")

        # Invalid records including non-numeric UIDs and invalid instance IDs (matching account_sources)
        invalid_variants = [
            _source("A", shop_uid="111", operator_uid="111001", instance_id="inst_a", version=0),
            _source("A", shop_uid="111", operator_uid="111001", instance_id="inst_a", version=True),  # type: ignore[arg-type]
            _source("A", shop_uid="111", operator_uid="111001", instance_id="inst_a", egress_profile_id="proxy"),
            _source("A", shop_uid="", operator_uid="111001", instance_id="inst_a"),
            _source("A", shop_uid="abc", operator_uid="111001", instance_id="inst_a"),
            _source("A", shop_uid="111", operator_uid="op_a", instance_id="inst_a"),
            _source("A", shop_uid="111", operator_uid="111001", instance_id=""),
            _source("A", shop_uid="111", operator_uid="111001", instance_id="bad instance!"),
            _source("A", shop_uid="111", operator_uid="111001", instance_id="inst\n1"),
            _source("A", shop_uid="111", operator_uid="111001", instance_id="x" * 129),
            _source("A", shop_uid="111", operator_uid="111001", instance_id="inst_a", account_source_id="bad id!"),
            _source("OTHER", shop_uid="111", operator_uid="111001", instance_id="inst_a"),
        ]
        for bad in invalid_variants:
            with self.subTest(bad=bad):
                self.sources["A"] = bad
                with self.assertRaises(collector.CollectionError):
                    collector.submission_shop(self.db, "A")

    def test_direct_sku_title_rank_and_scheduled_block_buyer_conflict(self) -> None:
        self.add_watch("B", "202")
        self.add_job("watched_hourly", schedule_hourly=True)
        auth.save_auth_config(self.db, {"mode": "extension", "shop": "B", "shop_uid": "222"})
        self.sources["B"] = _source(
            "B", shop_uid="222", operator_uid="222001", instance_id="shared-buyer-inst", account_source_id="src_b",
        )
        # Configure competitor buyer using the same browser instance
        self.set_buyer_config("shared-buyer-inst", buyer_uid="777001")

        fake_now = datetime(2026, 12, 20, 10, 0, 0, tzinfo=CN)
        for label, call in (
            ("submission_shop", lambda: collector.submission_shop(self.db, "B")),
            ("sku", lambda: collector.fetch_item_sku_sales(self.db, "202", shop="B", mode="live")),
            ("title", lambda: collector.fetch_item_title_analysis(
                self.db, "202", shop="B", start_date="2026-12-18", end_date="2026-12-18", delay=0,
            )),
            ("rank", lambda: collector.fetch_market_search_rank_for_item(self.db, "B", "202", cate_id="5001")),
            ("watch_add", lambda: collector.watch_add(self.db, "B", "202")),
            ("daily", lambda: collector.backfill_daily_settled(self.db, shop="B", dates=["2026-12-18"], delay=0)),
            ("sync", lambda: collector.run_sync_job(self.db, "watched_hourly", shop="B", delay=0)),
        ):
            with self.subTest(label=label):
                with self.assertRaisesRegex(collector.CollectionError, "个人竞品买家"):
                    call()

        with patch.object(collector, "datetime") as mock_dt:
            mock_dt.now.return_value = fake_now
            mock_dt.fromtimestamp = datetime.fromtimestamp
            with self.assertRaisesRegex(collector.CollectionError, "个人竞品买家"):
                collector.run_scheduled_jobs(self.db)

        # Also block buyer instance conflict on unbound legacy session
        self.sources.clear()
        with patch.object(collector, "_tb_env", return_value={"TB_BROWSER": "shared-buyer-inst"}), \
             patch.object(auth, "_live_list", return_value={
                 "browser_binding": "shared-buyer-inst", "current": {"loggedIn": True, "uid": "222001"},
             }), patch.object(auth, "_fetch_shop_profile", return_value={"main_user_id": "222", "shop_title": "B"}):
            with self.assertRaisesRegex(collector.CollectionError, "个人竞品买家"):
                collector.fetch_item_sku_sales(self.db, "202", shop="B", mode="live")

    def test_real_account_sources_save_and_collector_integration(self) -> None:
        # Use real account_sources storage/safety checks without patching get_shop_source
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        real_db = Path(tmp.name) / "real.sqlite3"
        with db.write_connection(real_db) as conn:
            ensure_miao_schema(conn)
            conn.execute(
                "INSERT INTO watched_items(shop, item_id, alias, title, pict_url, enabled, added_at) "
                "VALUES('甲店', '101', '', '测试', 'https://img.alicdn.com/a.jpg', 1, '2026-12-20T00:00:00+08:00')"
            )
        collector.save_sync_job(real_db, {
            "job_id": "hour", "name": "hour", "capabilities": ["sycm.item_overview"], "target_mode": "watched",
        })
        listed_a = {"browser_binding": "bridge.instance", "current": {"loggedIn": True, "uid": "9001", "nick": "甲店:运营"}}
        identity_a = {"main_user_id": "1001", "run_as_shop_title": "甲店", "login_user_name": "甲店:运营"}
        profile_a = {"main_user_id": "1001", "shop_title": "甲店", "login_user_name": "甲店:运营"}
        with patch.object(account_sources, "get_shop_source", _REAL_GET_SHOP_SOURCE), \
             patch.object(account_sources, "shop_binding", _REAL_SHOP_BINDING), \
             patch.object(auth, "_live_list", return_value=listed_a), \
             patch.object(auth, "_fetch_shop_identity", return_value=identity_a), \
             patch.object(auth, "_fetch_shop_profile", return_value=profile_a):
            account_sources.save_source(real_db, {
                "action": "bind",
                "shop": "甲店",
                "shop_uid": "1001",
                "instance_id": "bridge.instance",
                "expected_version": 0,
            })
            with patch.object(collector, "_run_json_cli", return_value={
                "code": 0, "mainUserId": "1001", "data": {"data": {"payAmt": 12}},
            }):
                res = collector.run_sync_job(real_db, "hour", shop="甲店", delay=0)
            self.assertEqual(res["status"], "ok")

            # Inject buyer conflict after binding -> shop_binding inside collector rejects
            with db.write_connection(real_db) as conn, conn:
                conn.execute(
                    "INSERT INTO competitor_config(id, buyer_instance, buyer_fingerprint, config_generation) "
                    "VALUES(1, 'bridge.instance', ?, 1)",
                    (_fp("777001"),),
                )
            with self.assertRaisesRegex(collector.CollectionError, "个人竞品买家"):
                collector.fetch_item_sku_sales(real_db, "101", shop="甲店", mode="live")

    def test_dual_capability_switch_after_first_recheck_blocks_flow_without_identity(self) -> None:
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        real_db = Path(tmp.name) / "sol.sqlite3"
        with db.write_connection(real_db) as conn:
            ensure_miao_schema(conn)
            conn.execute(
                "INSERT INTO watched_items(shop, item_id, alias, title, pict_url, enabled, added_at) "
                "VALUES('甲店', '111', '', '甲店商品', 'https://img.alicdn.com/a.jpg', 1, '2026-12-20T00:00:00+08:00')"
            )
        collector.save_sync_job(real_db, {
            "job_id": "dual", "name": "双能力",
            "capabilities": ["sycm.item_overview", "sycm.item_flow", "sycm.item_trend"],
            "target_mode": "watched",
        })
        state = {"uid": "1001", "op": "9001", "profiles": 0, "flow_called": False, "trend_called": False}

        def live(env):
            self.assertEqual(env["TB_BROWSER"], "bridge.a")
            return {"browser_binding": "bridge.a",
                    "current": {"loggedIn": True, "uid": state["op"], "nick": "甲店:运营"}}

        def identity(env):
            return {"main_user_id": "1001", "run_as_shop_title": "甲店", "login_user_name": "甲店:运营"}

        def profile(env):
            state["profiles"] += 1
            return {"main_user_id": state["uid"], "shop_title": "甲店", "login_user_name": "甲店:运营"}

        def upstream(platform, argv, env, **kwargs):
            endpoint = argv[1]
            if "overview" in endpoint:
                # No mainUserId / runAsUserId / shopUid in payload
                return {"code": 0, "data": {"data": {"payAmt": 50}}}
            if "source" in endpoint:
                state["flow_called"] = True
                # Browser switches to another main account during flow fetch (no identity fields in response)
                state["uid"] = "2001"
                return {"code": 0, "data": {"data": [{"pageId": "1", "pageName": "搜索", "uv": {"value": 9}}]}}
            state["trend_called"] = True
            return {"code": 0, "data": {"data": {"today": {"statDate": [], "payAmt": []}}}}

        with patch.object(account_sources, "get_shop_source", _REAL_GET_SHOP_SOURCE), \
             patch.object(account_sources, "shop_binding", _REAL_SHOP_BINDING), \
             patch.object(auth, "_live_list", side_effect=live), \
             patch.object(auth, "_fetch_shop_identity", side_effect=identity), \
             patch.object(auth, "_fetch_shop_profile", side_effect=profile), \
             patch.object(collector, "_run_json_cli", side_effect=upstream):
            account_sources.save_source(real_db, {
                "action": "bind", "shop": "甲店", "shop_uid": "1001",
                "instance_id": "bridge.a", "expected_version": 0,
            })
            res = collector.run_sync_job(real_db, "dual", shop="甲店", delay=0)

        self.assertTrue(state["flow_called"])
        # Session locked after identity mismatch: trend must never hit platform
        self.assertFalse(state["trend_called"])
        # Exactly 3 profile checks: freeze (1) + post-overview (1, reused by commit) + post-flow (1, rejected)
        self.assertEqual(state["profiles"], 3)
        self.assertEqual(res["status"], "partial")
        with db.read_connection(real_db) as conn:
            batches = conn.execute(
                "SELECT dataset, shop, status, row_count FROM warehouse_batch ORDER BY dataset"
            ).fetchall()
            flow_rows = conn.execute(
                "SELECT COUNT(*) FROM warehouse_row WHERE dataset='sycm.live_item_flow'"
            ).fetchone()
            trend_rows = conn.execute(
                "SELECT COUNT(*) FROM warehouse_row WHERE dataset='sycm.live_item_trend'"
            ).fetchone()
        self.assertEqual(batches, [
            ("sycm.live_item_flow", "甲店", "error", 0),
            ("sycm.live_item_overview", "甲店", "matched_count", 1),
            ("sycm.live_item_trend", "甲店", "error", 0),
        ])
        self.assertEqual(flow_rows, (0,))
        self.assertEqual(trend_rows, (0,))

    def test_multipage_switch_mid_flight_rejects_all_rows_and_locks_session(self) -> None:
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        real_db = Path(tmp.name) / "mp.sqlite3"
        with db.write_connection(real_db) as conn:
            ensure_miao_schema(conn)
        state = {"uid": "1001", "pages": []}

        def live(env):
            return {"browser_binding": "bridge.a",
                    "current": {"loggedIn": True, "uid": "9001", "nick": "甲店:运营"}}

        def identity(env):
            return {"main_user_id": "1001", "run_as_shop_title": "甲店", "login_user_name": "甲店:运营"}

        def profile(env):
            return {"main_user_id": state["uid"], "shop_title": "甲店", "login_user_name": "甲店:运营"}

        def upstream(platform, argv, env, **kwargs):
            page = next(arg.split("=")[1] for arg in argv if arg.startswith("page="))
            state["pages"].append(page)
            if page == "2":
                # Account switches on page 2 with response lacking identity fields
                state["uid"] = "2001"
            rows = [{"searchWord": f"词{page}_{i}", "rn": i + 1} for i in range(50)]
            return {"code": 0, "data": {"data": rows, "recordCount": 150}}

        with patch.object(account_sources, "get_shop_source", _REAL_GET_SHOP_SOURCE), \
             patch.object(account_sources, "shop_binding", _REAL_SHOP_BINDING), \
             patch.object(auth, "_live_list", side_effect=live), \
             patch.object(auth, "_fetch_shop_identity", side_effect=identity), \
             patch.object(auth, "_fetch_shop_profile", side_effect=profile), \
             patch.object(collector, "_run_json_cli", side_effect=upstream):
            account_sources.save_source(real_db, {
                "action": "bind", "shop": "甲店", "shop_uid": "1001",
                "instance_id": "bridge.a", "expected_version": 0,
            })
            with self.assertRaisesRegex(collector.CollectionError, "主账号 UID"):
                collector.fetch_market_search_rank_for_item(real_db, "甲店", "111", cate_id="5001", force=True, delay=0)
        # Page 3 must never execute after page 2 switched accounts
        self.assertEqual(state["pages"], ["1", "2"])
        with db.read_connection(real_db) as conn:
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM warehouse_row").fetchone(), (0,))

    def test_explicit_source_missing_shop_binding_rejected(self) -> None:
        self.add_watch("B", "202")
        self.add_job()
        self.sources["B"] = _source(
            "B", shop_uid="222", operator_uid="222001", instance_id="inst_b", account_source_id="src_b",
        )
        with patch.object(account_sources, "shop_binding", return_value=None):
            with self.assertRaisesRegex(collector.CollectionError, "已缺失或已失效"):
                collector.submission_shop(self.db, "B")
            with self.assertRaisesRegex(collector.CollectionError, "已缺失或已失效"):
                collector.run_sync_job(self.db, "hour", shop="B", delay=0)
            with self.assertRaisesRegex(collector.CollectionError, "已缺失或已失效"):
                collector.fetch_item_sku_sales(self.db, "202", shop="B", mode="live")

        # Also verify disappearance mid-session before commit aborts write
        listed_ok = {"browser_binding": "inst_b", "current": {"loggedIn": True, "uid": "222001"}}
        profile_ok = {"main_user_id": "222", "shop_title": "B店"}
        binding_ok = self._fake_shop_binding(self.db, "B")
        active = {"ok": True}

        def dynamic_binding(db_path, shop):
            return binding_ok if active["ok"] else None

        def disappear_during_fetch(platform, argv, env, **kwargs):
            active["ok"] = False
            return {"code": 0, "mainUserId": "222", "data": {"data": {"payAmt": 10}}}

        with patch.object(account_sources, "shop_binding", side_effect=dynamic_binding), \
             patch.object(auth, "_live_list", return_value=listed_ok), \
             patch.object(auth, "_fetch_shop_profile", return_value=profile_ok), \
             patch.object(collector, "_run_json_cli", side_effect=disappear_during_fetch):
            res = collector.run_sync_job(self.db, "hour", shop="B", delay=0)
        self.assertEqual(res["status"], "error")
        with db.read_connection(self.db) as conn:
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM warehouse_row").fetchone(), (0,))

    def test_prewrite_source_version_change_and_remote_mismatch_abort_write(self) -> None:
        self.add_watch("B", "201")
        self.add_watch("B", "202")
        self.add_job()
        self.sources["B"] = _source(
            "B", shop_uid="222", operator_uid="222001", instance_id="inst_b", account_source_id="src_b", version=1,
        )
        listed_ok = {"browser_binding": "inst_b", "current": {"loggedIn": True, "uid": "222001"}}
        profile_ok = {"main_user_id": "222", "shop_title": "B店"}

        def bump_version(platform, argv, env, **kwargs):
            self.sources["B"] = _source(
                "B", shop_uid="222", operator_uid="222001", instance_id="inst_b", account_source_id="src_b", version=2,
            )
            return {"code": 0, "mainUserId": "222", "data": {"data": {"payAmt": 10}}}

        with patch.object(auth, "_live_list", return_value=listed_ok), \
             patch.object(auth, "_fetch_shop_profile", return_value=profile_ok), \
             patch.object(collector, "_run_json_cli", side_effect=bump_version) as cli_mock:
            result = collector.run_sync_job(self.db, "hour", shop="B", delay=0)
        self.assertEqual(cli_mock.call_count, 1)
        self.assertEqual(result["status"], "error")
        with db.read_connection(self.db) as conn:
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM warehouse_row").fetchone(), (0,))

        # Mid-session buyer conflict before write -> aborts cleanly
        with db.write_connection(self.db) as conn, conn:
            conn.execute("DELETE FROM warehouse_batch")
        self.sources["B"] = _source(
            "B", shop_uid="222", operator_uid="222001", instance_id="inst_b", account_source_id="src_b", version=3,
        )

        def inject_buyer_mid_flight(platform, argv, env, **kwargs):
            self.set_buyer_config("inst_b", buyer_uid="777001")
            return {"code": 0, "mainUserId": "222", "data": {"data": {"payAmt": 10}}}

        with patch.object(auth, "_live_list", return_value=listed_ok), \
             patch.object(auth, "_fetch_shop_profile", return_value=profile_ok), \
             patch.object(collector, "_run_json_cli", side_effect=inject_buyer_mid_flight):
            res_conflict = collector.run_sync_job(self.db, "hour", shop="B", delay=0)
        self.assertEqual(res_conflict["status"], "error")
        with db.read_connection(self.db) as conn:
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM warehouse_row").fetchone(), (0,))
        with db.write_connection(self.db) as conn, conn:
            conn.execute("DELETE FROM competitor_config")
            conn.execute("DELETE FROM warehouse_batch")

        # Remote profile turns empty before DB write -> explicit source fails closed
        with patch.object(auth, "_live_list", return_value=listed_ok), \
             patch.object(auth, "_fetch_shop_profile", side_effect=[profile_ok, {}, {}]), \
             patch.object(collector.time, "sleep"), \
             patch.object(collector, "_run_json_cli", return_value={"code": 0, "mainUserId": "222", "data": {"data": {"payAmt": 10}}}):
            with self.assertRaisesRegex(collector.CollectionError, "无法复核"):
                collector.run_sync_job(self.db, "hour", shop="B", delay=0)
        with db.read_connection(self.db) as conn:
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM warehouse_row").fetchone(), (0,))
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM warehouse_batch").fetchone(), (0,))

        # Remote operator UID changes before DB write -> aborts
        with patch.object(auth, "_live_list", side_effect=[
            listed_ok,
            {"browser_binding": "inst_b", "current": {"loggedIn": True, "uid": "999001"}},
        ]), patch.object(auth, "_fetch_shop_profile", return_value=profile_ok), \
             patch.object(collector, "_run_json_cli", return_value={"code": 0, "mainUserId": "222", "data": {"data": {"payAmt": 10}}}):
            with self.assertRaisesRegex(collector.CollectionError, "取数桥登录账号已变化"):
                collector.run_sync_job(self.db, "hour", shop="B", delay=0)
        with db.read_connection(self.db) as conn:
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM warehouse_row").fetchone(), (0,))

    def test_global_auth_change_does_not_abort_explicit_shop_b(self) -> None:
        self.add_watch("B", "202")
        self.add_job()
        auth.save_auth_config(self.db, {"mode": "extension", "shop": "A", "shop_uid": "111"})
        self.sources["B"] = _source(
            "B", shop_uid="222", operator_uid="222001", instance_id="inst_b", account_source_id="src_b",
        )
        listed_ok = {"browser_binding": "inst_b", "current": {"loggedIn": True, "uid": "222001"}}
        profile_ok = {"main_user_id": "222", "shop_title": "B店"}

        with patch.object(auth, "_live_list", return_value=listed_ok), \
             patch.object(auth, "_fetch_shop_profile", return_value=profile_ok), \
             patch.object(collector, "_run_json_cli", return_value={"code": 0, "mainUserId": "222", "data": {"data": {"payAmt": 42}}}):
            result = collector.run_sync_job(self.db, "hour", shop="B", delay=0)
        self.assertEqual(result["status"], "ok")

        session = collector._CollectionSession(self.db, shop="B")
        with patch.object(auth, "_live_list", return_value=listed_ok), \
             patch.object(auth, "_fetch_shop_profile", return_value=profile_ok):
            session.freeze()
            with patch.object(auth, "get_auth_config", return_value={
                "mode": "cookies", "extension_id": auth.DEFAULT_EXTENSION_ID,
                "account": "other", "shop": "C", "shop_uid": "333", "browser_url": "", "chrome_profile": "Profile 9",
            }), patch.object(auth, "local_revision", return_value="changed-revision"):
                session.verify()

    def test_shared_login_isolation_compatibility_and_conflict(self) -> None:
        reviews.bind_shop(self.db, shop="A", uid="111001", instance_id="inst_a", single_shop=True)
        journal = {
            "version": "0.10.3", "instance": "inst_a",
            "current": {"taobao": {"loggedIn": True, "uid": "111001", "nick": "A店"}},
        }
        bridge = types.SimpleNamespace(submit=lambda job, timeout: journal)

        class _Ctx:
            def __enter__(self_inner):
                return types.SimpleNamespace(_bridge=bridge)

            def __exit__(self_inner, *args):
                return False

        with patch("miao.review_taobao._open_session", return_value=_Ctx()), \
             patch("miao.notify.dispatch_notification"):
            login_recovery.configure(self.db, "A", True)
            raw = login_recovery._read(self.db)
            raw.update(source="sycm", reason="risk")
            login_recovery._save(self.db, raw)

        # Shop A matching explicit source respects shared login risk pause (before adding Shop B)
        self.sources["A"] = _source(
            "A", shop_uid="111", operator_uid="111001", instance_id="inst_a", account_source_id="src_a",
        )
        with self.assertRaises(login_recovery.Paused) as ctx:
            collector._CollectionSession(self.db, shop="A").freeze()
        self.assertEqual(ctx.exception.reason, "risk")

        # Shop A conflicting explicit source rejects without mutating shared login
        self.sources["A"] = _source(
            "A", shop_uid="111", operator_uid="999002", instance_id="inst_a", account_source_id="src_a", version=2,
        )
        with self.assertRaisesRegex(collector.CollectionError, "共享登录"):
            collector._CollectionSession(self.db, shop="A").freeze()
        self.assertEqual(login_recovery.status(self.db)["shop"], "A")
        self.assertEqual(login_recovery.status(self.db)["reason"], "risk")

        # Shop B has its own explicit source -> must NOT borrow A, NOT be blocked by A's pause, NOT mutate A
        self.add_watch("B", "202")
        self.add_job()
        self.sources["B"] = _source(
            "B", shop_uid="222", operator_uid="222001", instance_id="inst_b", account_source_id="src_b",
        )
        with patch.object(auth, "_live_list", return_value={
            "browser_binding": "inst_b", "current": {"loggedIn": True, "uid": "222001"},
        }), patch.object(auth, "_fetch_shop_profile", return_value={"main_user_id": "222"}), \
             patch.object(collector, "_run_json_cli", return_value={"code": 0, "mainUserId": "222", "data": {"data": {"payAmt": 15}}}):
            result = collector.run_sync_job(self.db, "hour", shop="B", delay=0)
        self.assertEqual(result["status"], "ok")
        self.assertEqual(login_recovery.status(self.db)["reason"], "risk")
        self.assertEqual(login_recovery.status(self.db)["shop"], "A")

    def test_watch_add_requires_own_catalog_or_explicit_sycm_evidence(self) -> None:
        self.add_catalog("A", "101", title="A店自有商品")
        self.sources["A"] = _source("A", shop_uid="111", operator_uid="111001", instance_id="inst_a")
        self.sources["B"] = _source("B", shop_uid="222", operator_uid="222001", instance_id="inst_b")
        listed_b = {"browser_binding": "inst_b", "current": {"loggedIn": True, "uid": "222001"}}
        profile_b = {"main_user_id": "222"}

        for empty_ov in (
            {"code": 0, "data": {"data": {}}},
            {"code": 0, "data": {}},
            {"code": 0},
            {"code": 0, "data": {"updateTime": "2026-12-20", "data": {}}},
            {"code": 0, "data": {"itemId": "999999", "data": {"itmUv": {"value": 10}}}},
        ):
            def fake_cli(platform, argv, env, **kwargs):
                if "/cc/common/item/search.json" in argv:
                    return {"code": 0, "data": []}
                return empty_ov

            with self.subTest(empty_ov=empty_ov), \
                 patch.object(auth, "_live_list", return_value=listed_b), \
                 patch.object(auth, "_fetch_shop_profile", return_value=profile_b), \
                 patch.object(collector, "_run_json_cli", side_effect=fake_cli):
                with self.assertRaisesRegex(ValueError, "未在当前生意参谋登录店铺找到商品"):
                    collector.watch_add(self.db, "B", "101")

        def real_ov_cli(platform, argv, env, **kwargs):
            if "/cc/common/item/search.json" in argv:
                return {"code": 0, "data": []}
            return {"code": 0, "data": {"data": {"itmUv": {"value": 3}, "payAmt": {"value": 0}}}}

        with patch.object(auth, "_live_list", return_value=listed_b), \
             patch.object(auth, "_fetch_shop_profile", return_value=profile_b), \
             patch.object(collector, "_run_json_cli", side_effect=real_ov_cli):
            res = collector.watch_add(self.db, "B", "888888")
        self.assertEqual(res["shop"], "B")
        self.assertEqual(res["verified_by"], "sycm_live_api")

        with db.write_connection(self.db) as conn, conn:
            conn.execute(
                "INSERT INTO watched_items(shop, item_id, alias, title, pict_url, enabled, added_at) "
                "VALUES('A', '101', '', 'A店自有商品', 'https://img.alicdn.com/a.jpg', 0, '2026-12-20T00:00:00+08:00')"
            )
        calls = {"n": 0}

        def disable_on_verify(db_path, shop):
            calls["n"] += 1
            if calls["n"] >= 2:
                return _source("A", shop_uid="111", operator_uid="111001", instance_id="inst_a", version=2)
            return _source("A", shop_uid="111", operator_uid="111001", instance_id="inst_a", version=1)

        with patch.object(account_sources, "get_shop_source", side_effect=disable_on_verify):
            with self.assertRaisesRegex(collector.CollectionError, "已变更或被禁用"):
                collector.watch_add(self.db, "A", "101", verify_live=True)
        with db.read_connection(self.db) as conn:
            self.assertEqual(
                conn.execute("SELECT enabled FROM watched_items WHERE shop='A' AND item_id='101'").fetchone(),
                (0,),
            )

        with db.write_connection(self.db) as conn, conn:
            conn.execute("UPDATE watched_items SET pict_url='' WHERE shop='A' AND item_id='101'")
        with patch.object(auth, "_live_list", return_value={"browser_binding": "inst_a", "current": {"loggedIn": True, "uid": "999001"}}):
            with self.assertRaisesRegex(collector.CollectionError, "操作员 UID"):
                collector.watch_add(self.db, "A", "101", verify_live=True)

    def test_daily_sku_title_rank_and_promo_units_use_explicit_source(self) -> None:
        self.add_watch("B", "202")
        self.sources["B"] = _source(
            "B", shop_uid="222", operator_uid="222001", instance_id="inst_b", account_source_id="src_b",
        )
        listed_b = {"browser_binding": "inst_b", "current": {"loggedIn": True, "uid": "222001"}}
        profile_b = {"main_user_id": "222"}

        def fake_cli(platform, argv, env, out_file=None, **kwargs):
            self.assertEqual(env["TB_BROWSER"], "inst_b")
            self.assertEqual(env["SYCM_MODE"], "extension")
            if argv[0] == "item-list":
                return {"code": 0, "data": {"recordCount": 0, "data": []}}
            if argv[0] == "report-campaign":
                return {"code": 0, "data": {"count": 0, "list": []}}
            if "/flow/v3/item/source/v3.json" in argv:
                return {"code": 0, "data": {"data": [], "recordCount": 0}}
            if argv[0] == "item-sku-list":
                return {"code": 0, "data": {"recordCount": 1, "data": [
                    {"skuId": {"value": "s1"}, "skuName": {"value": "红色"}, "payAmt": {"value": 12}},
                ]}}
            if argv[0] == "item-title":
                return {"words": [{"searchWord": "棉服", "guideSeUv": {"value": 5}}], "recommend": {}}
            if argv[0] == "item-title-export":
                return {"rows": [{"keyword": "棉服", "uv": 5}]}
            if "/cc/item/title/v2/word/list.json" in argv:
                return {"code": 0, "data": {"data": [], "recordCount": 0}}
            if "/cc/item/view/top.json" in argv:
                return {"code": 0, "data": {"data": [{"item": {"itemId": "202"}, "cateId": {"value": "5001"}}]}}
            if "/mc/common/free/getCateInfo.json" in argv:
                return {"code": 0, "data": []}
            if "/qos/common/cate.json" in argv:
                return {"code": 0, "data": []}
            if "/mc/mq/mkt/keyword/rank/pro.json" in argv:
                return {"code": 0, "data": {"data": [{"searchWord": "棉服", "rn": 1}], "recordCount": 1}}
            if "/report/query.json" in argv:
                return {"code": 0, "data": {"count": 0, "list": []}}
            raise AssertionError(f"unexpected cli call: {platform} {argv}")

        with patch.object(auth, "_live_list", return_value=listed_b), \
             patch.object(auth, "_fetch_shop_profile", return_value=profile_b), \
             patch.object(collector, "_run_json_cli", side_effect=fake_cli):
            daily = collector.backfill_daily_settled(self.db, shop="B", dates=["2026-12-18"], delay=0)
            sku = collector.fetch_item_sku_sales(self.db, "202", shop="B", mode="live")
            title = collector.fetch_item_title_analysis(
                self.db, "202", shop="B", start_date="2026-12-18", end_date="2026-12-18", delay=0,
            )
            promo = collector.backfill_historical_promo_units(
                self.db, "2026-12-18", "2026-12-18", shop="B", delay=0,
            )

        self.assertEqual(daily["status"], "ok")
        self.assertTrue(sku["ok"])
        self.assertTrue(title["ok"])
        self.assertTrue(title["market_search_rank"]["ok"])
        self.assertTrue(promo["ok"])

        self.sources["B"] = _source(
            "B", shop_uid="222", operator_uid="222001", instance_id="inst_b", account_source_id="src_b", version=2,
        )

        def disable_during_rank(platform, argv, env, **kwargs):
            self.sources["B"] = _source(
                "B", shop_uid="222", operator_uid="222001", instance_id="inst_b",
                account_source_id="src_b", version=2, enabled=False,
            )
            return {"code": 0, "data": {"data": [], "recordCount": 0}}

        with patch.object(auth, "_live_list", return_value=listed_b), \
             patch.object(auth, "_fetch_shop_profile", return_value=profile_b), \
             patch.object(collector, "_run_json_cli", side_effect=disable_during_rank):
            with self.assertRaisesRegex(collector.CollectionError, "已变更或被禁用"):
                collector.fetch_market_search_rank_for_item(self.db, "B", "202", cate_id="5001", force=True, delay=0)

    def test_scheduled_jobs_respects_explicit_and_disabled_source(self) -> None:
        self.add_watch("A", "101")
        self.add_job("watched_hourly", schedule_hourly=True)
        auth.save_auth_config(self.db, {"mode": "extension", "shop": "A", "shop_uid": "111"})
        self.sources["A"] = _source(
            "A", shop_uid="111", operator_uid="111001", instance_id="inst_a", account_source_id="src_a", enabled=True,
        )
        fake_now = datetime(2026, 12, 20, 10, 0, 0, tzinfo=CN)
        seen_browsers: list[str] = []

        def fake_cli(platform, argv, env, **kwargs):
            seen_browsers.append(env["TB_BROWSER"])
            return {"code": 0, "mainUserId": "111", "data": {"data": {"payAmt": 5}}}

        with patch.object(collector, "datetime") as mock_dt, \
             patch.object(auth, "_live_list", return_value={"browser_binding": "inst_a", "current": {"loggedIn": True, "uid": "111001"}}), \
             patch.object(auth, "_fetch_shop_profile", return_value={"main_user_id": "111"}), \
             patch.object(collector, "_run_json_cli", side_effect=fake_cli):
            mock_dt.now.return_value = fake_now
            mock_dt.fromtimestamp = datetime.fromtimestamp
            rc = collector.run_scheduled_jobs(self.db)
        self.assertEqual(rc, 0)
        self.assertEqual(seen_browsers, ["inst_a"])

        fake_next_hour = datetime(2026, 12, 20, 11, 0, 0, tzinfo=CN)
        self.sources["A"] = _source(
            "A", shop_uid="111", operator_uid="111001", instance_id="inst_a", account_source_id="src_a", enabled=False,
        )
        with patch.object(collector, "datetime") as mock_dt:
            mock_dt.now.return_value = fake_next_hour
            mock_dt.fromtimestamp = datetime.fromtimestamp
            with self.assertRaisesRegex(collector.CollectionError, "已禁用"):
                collector.run_scheduled_jobs(self.db)

    def test_unbound_legacy_compatibility_and_mid_session_bind_abort(self) -> None:
        self.add_watch("A", "101")
        self.add_job()
        self.assertEqual(collector.submission_shop(self.db, None), "A")
        self.assertEqual(collector.submission_shop(self.db, "A"), "A")

        self.add_watch("B", "202")
        with self.assertRaisesRegex(collector.CollectionError, "shop_uid"):
            collector.submission_shop(self.db, "A")

        auth.save_auth_config(self.db, {"mode": "extension", "shop": "A", "shop_uid": "111"})

        def bind_mid_flight(platform, argv, env, **kwargs):
            self.sources["A"] = _source("A", shop_uid="111", operator_uid="111001", instance_id="inst_a")
            return {"code": 0, "data": {"data": {"payAmt": 9}}}

        with patch.object(collector, "_tb_env", return_value={}), \
             patch.object(auth, "_live_list", return_value={"browser_binding": "legacy_inst", "current": {"loggedIn": True, "uid": "111"}}), \
             patch.object(auth, "_fetch_shop_profile", return_value={"main_user_id": "111", "shop_title": "A"}), \
             patch.object(collector, "_run_json_cli", side_effect=bind_mid_flight):
            result = collector.run_sync_job(self.db, "hour", shop="A", delay=0)
        self.assertEqual(result["status"], "error")
        with db.read_connection(self.db) as conn:
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM warehouse_row").fetchone(), (0,))


if __name__ == "__main__":
    unittest.main()
