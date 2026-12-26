from __future__ import annotations

from datetime import datetime
import json
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from miao import collector, market_rank, notify, query
from miao.config import CN
from miao.schema import ensure_miao_schema


SHOP = "隔离榜单店"
DAY = "2026-12-20"
PREV_DAY = "2026-12-19"
NEXT_DAY = "2026-12-21"
ITEM_A = "1001"
ITEM_B = "1002"
ITEM_C = "1003"
ITEM_D = "1004"
ITEM_E = "1005"
ITEM_F = "1006"


class FixedDateTime(datetime):
    @classmethod
    def now(cls, tz=None):
        current = cls(2026, 12, 21, 9, 5, tzinfo=CN)
        return current.astimezone(tz) if tz is not None else current.replace(tzinfo=None)


def cli_params(argv):
    params = {}
    for idx, token in enumerate(argv):
        if token == "--param" and idx + 1 < len(argv):
            key, _, value = argv[idx + 1].partition("=")
            params[key] = value
    return params


def live_rank_payload(rows, *, record_count=None, update_time="2026-12-20 10:00:00"):
    return {
        "code": 0,
        "data": {
            "recordCount": len(rows) if record_count is None else record_count,
            "updateTime": update_time,
            "data": rows,
        },
    }


class MarketRankCapabilityTests(unittest.TestCase):
    def test_capability_registered_with_market_rank_dataset(self):
        cap = collector.CAPABILITIES["sycm.market_rank_live"]
        self.assertEqual(cap["platform"], "sycm")
        self.assertEqual(cap["dataset"], "sycm.live_market_rank")
        self.assertIn("市场排行", cap["name"])
        self.assertIn("Top 300", cap["boundary"])
        self.assertIn("sycm.market_rank_live", {c["id"] for c in collector.list_capabilities()})


class _MarketRankBase(unittest.TestCase):
    def setUp(self):
        self.addCleanup(patch.stopall)
        patch.object(collector, "datetime", FixedDateTime).start()
        patch.object(collector.time, "sleep").start()
        patch.object(market_rank.time, "sleep").start()
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.db = Path(directory.name) / "market_rank_reports.sqlite"
        self.conn = sqlite3.connect(self.db)
        self.conn.row_factory = sqlite3.Row
        self.addCleanup(self.conn.close)
        ensure_miao_schema(self.conn)

    def watch(self, *item_ids):
        with self.conn:
            self.conn.executemany(
                "INSERT INTO watched_items(shop,item_id,title,enabled,added_at) VALUES(?,?,?,1,?)",
                [(SHOP, iid, f"商品-{iid}", DAY) for iid in item_ids],
            )

    def save_batch(self, dataset, scope, rows, *, day=DAY, status="matched_count",
                   observed_at=None, expected_count=None):
        collector._save_wh_batch(
            self.conn, SHOP, dataset, day, scope,
            observed_at or f"{day}T09:00:00+08:00", rows,
            status=status,
            source_count=len(rows),
            expected_count=expected_count,
            note="隔离测试",
        )

    def save_item_cates(self, cates, *, day=DAY):
        self.save_batch(
            "sycm.daily_items", "rank",
            [
                (item_id, f"商品-{item_id}", {"cateId": str(cate_id)}, {"payAmt": 100.0})
                for item_id, cate_id in cates.items()
            ],
            day=day,
        )

    def rank_rows(self):
        return {
            row["entity_id"]: (dict(row), json.loads(row["attrs"] or "{}"))
            for row in self.conn.execute(
                "SELECT entity_id, title, attrs FROM warehouse_row "
                "WHERE shop = ? AND dataset = 'sycm.live_market_rank'",
                (SHOP,),
            )
        }

    def metrics_of(self, dataset, entity_id, *, day=DAY, scope=None):
        sql = ("SELECT metric, value FROM warehouse_metric "
               "WHERE shop = ? AND dataset = ? AND report_date = ? AND entity_id = ?")
        params = [SHOP, dataset, day, entity_id]
        if scope is not None:
            sql += " AND scope = ?"
            params.append(scope)
        return {r["metric"]: r["value"] for r in self.conn.execute(sql, params)}


class MarketRankLiveCollectionTests(_MarketRankBase):
    def add_job(self, caps, items):
        collector.save_sync_job(self.db, {
            "job_id": "rank_live",
            "name": "市场排行实时测试",
            "capabilities": caps,
            "target_mode": "custom",
            "custom_items": ",".join(items),
        })

    def test_live_ranked_unranked_not_authorized_no_category_and_timeout(self):
        self.save_item_cates({
            ITEM_A: 5001, ITEM_B: 5001, ITEM_D: 6001, ITEM_E: 5002, ITEM_F: 5003,
        })
        self.add_job(
            ["sycm.market_rank_live"],
            [ITEM_A, ITEM_B, ITEM_C, ITEM_D, ITEM_E, ITEM_F],
        )
        calls: list[str] = []

        def fake_cli(platform, argv, **kwargs):
            calls.append(argv[1] if argv and argv[0] == "api" else argv[0])
            if argv and argv[0] == "api":
                path = argv[1]
                params = cli_params(argv)
                if path == market_rank.CATE_INFO_PATH:
                    return {"code": 0, "data": [
                        {"cateId": "5001", "cateName": "连衣裙"},
                        {"cateId": "5002", "cateName": "衬衫"},
                        {"cateId": "5003", "cateName": "半身裙"},
                    ]}
                if path == "/cc/item/view/top.json":
                    return {"code": 0, "data": {"recordCount": 0, "data": []}}
                if path == market_rank.LIVE_RANK_PATH:
                    cate_id = params.get("cateId")
                    keyword = params.get("keyWord", "")
                    if cate_id == "5001" and keyword == SHOP:
                        return live_rank_payload([
                            {"itemId": ITEM_A, "cateRankId": 12, "isSelfItem": True,
                             "payByrCnt": "50", "uv": "1000", "shopTitle": SHOP},
                            {"itemId": ITEM_B, "cateRankId": 35, "isSelfItem": True,
                             "payByrCnt": "30", "uv": "800", "shopTitle": SHOP},
                        ])
                    if cate_id == "5002":
                        raise collector.CollectionError(
                            "sycm", "timeout", path, "命令执行超过 60 秒",
                        )
                    if cate_id == "5003":
                        return live_rank_payload([])
            raise AssertionError(f"unexpected call: {platform} {argv}")

        progress: list[dict] = []
        with patch.object(collector, "_call_json_cli", side_effect=fake_cli):
            result = collector.run_sync_job(
                self.db, "rank_live", shop=SHOP, delay=0, progress_cb=progress.append,
            )

        self.assertEqual(result["status"], "partial")
        self.assertIn("市场排行 6条", result["summary"])
        self.assertEqual(progress[-1]["step_total"], 1)
        self.assertEqual(progress[-1]["step_done"], 1)
        # 实时采集保留单品类目兜底查询，且仅无本地类目的商品触发一次
        self.assertEqual(calls.count("/cc/item/view/top.json"), 1)

        rows = self.rank_rows()
        self.assertEqual(set(rows), {ITEM_A, ITEM_B, ITEM_C, ITEM_D, ITEM_E, ITEM_F})
        self.assertEqual(rows[ITEM_A][1]["status"], "ranked")
        self.assertEqual(rows[ITEM_A][1]["cate_id"], "5001")
        self.assertEqual(rows[ITEM_A][1]["cate_name"], "连衣裙")
        self.assertEqual(rows[ITEM_A][1]["updateTime"], "2026-12-20 10:00:00")
        self.assertEqual(rows[ITEM_A][1]["pay_byr_cnt"], "50")
        self.assertEqual(rows[ITEM_A][1]["uv"], "1000")
        self.assertEqual(self.metrics_of("sycm.live_market_rank", ITEM_A, day=NEXT_DAY)["cateRankId"], 12.0)
        self.assertEqual(self.metrics_of("sycm.live_market_rank", ITEM_B, day=NEXT_DAY)["cateRankId"], 35.0)

        self.assertEqual(rows[ITEM_C][1]["status"], "no_category")
        self.assertEqual(rows[ITEM_C][1]["cate_id"], "")
        self.assertEqual(self.metrics_of("sycm.live_market_rank", ITEM_C, day=NEXT_DAY), {})
        self.assertEqual(rows[ITEM_D][1]["status"], "not_authorized")
        self.assertEqual(self.metrics_of("sycm.live_market_rank", ITEM_D, day=NEXT_DAY), {})
        self.assertEqual(rows[ITEM_E][1]["status"], "timeout")
        self.assertIn("超时", rows[ITEM_E][1]["error"])
        self.assertEqual(self.metrics_of("sycm.live_market_rank", ITEM_E, day=NEXT_DAY), {})
        self.assertEqual(rows[ITEM_F][1]["status"], "unranked")
        self.assertEqual(self.metrics_of("sycm.live_market_rank", ITEM_F, day=NEXT_DAY), {})

        batch = self.conn.execute(
            "SELECT status, row_count, expected_count, failed_items_json FROM warehouse_batch "
            "WHERE shop = ? AND dataset = 'sycm.live_market_rank'",
            (SHOP,),
        ).fetchone()
        self.assertEqual(batch["status"], "partial")
        self.assertEqual(batch["row_count"], 6)
        self.assertEqual(batch["expected_count"], 6)
        self.assertEqual(json.loads(batch["failed_items_json"]), [ITEM_E])
        failures = result["failures"]
        self.assertEqual(len(failures), 1)
        self.assertEqual(failures[0]["platform"], "sycm")
        self.assertEqual(failures[0]["category"], "timeout")
        self.assertIn("超时", failures[0]["detail"])
        self.assertTrue(any(f"[市场排行实时] {ITEM_E} 失败" in line for line in result["logs"]))

    def test_live_lookup_exception_still_stores_rows_and_reports_failures(self):
        self.save_item_cates({ITEM_A: 5001, ITEM_B: 5001})
        self.add_job(["sycm.market_rank_live"], [ITEM_A, ITEM_B])

        def fake_cli(platform, argv, **kwargs):
            if argv and argv[0] == "api" and argv[1] == market_rank.CATE_INFO_PATH:
                return {"code": 0, "data": [{"cateId": "5001", "cateName": "连衣裙"}]}
            raise AssertionError(f"unexpected call: {platform} {argv}")

        with patch.object(collector, "_call_json_cli", side_effect=fake_cli), \
             patch.object(
                 market_rank, "lookup_watched_ranks",
                 side_effect=market_rank.MarketRankTimeoutError(market_rank.TIMEOUT_ERROR),
             ):
            result = collector.run_sync_job(self.db, "rank_live", shop=SHOP, delay=0)

        self.assertEqual(result["status"], "error")
        rows = self.rank_rows()
        self.assertEqual(set(rows), {ITEM_A, ITEM_B})
        self.assertEqual({rows[iid][1]["status"] for iid in rows}, {"timeout"})
        self.assertEqual(self.metrics_of("sycm.live_market_rank", ITEM_A, day=NEXT_DAY), {})
        batch = self.conn.execute(
            "SELECT status, failed_items_json FROM warehouse_batch "
            "WHERE shop = ? AND dataset = 'sycm.live_market_rank'",
            (SHOP,),
        ).fetchone()
        self.assertEqual(batch["status"], "partial")
        self.assertEqual(sorted(json.loads(batch["failed_items_json"])), [ITEM_A, ITEM_B])
        self.assertEqual(len(result["failures"]), 2)
        self.assertTrue(all(f["category"] == "timeout" for f in result["failures"]))

    def test_live_progress_counts_shop_capability_without_targets(self):
        collector.save_sync_job(self.db, {
            "job_id": "rank_live_empty",
            "name": "空目标市场排行",
            "capabilities": ["sycm.market_rank_live"],
            "target_mode": "custom",
            "custom_items": "",
        })
        progress: list[dict] = []
        with patch.object(collector, "_call_json_cli", side_effect=AssertionError("不应发起请求")):
            result = collector.run_sync_job(
                self.db, "rank_live_empty", shop=SHOP, delay=0, progress_cb=progress.append,
            )
        self.assertEqual(result["status"], "ok")
        self.assertEqual(progress[-1]["step_total"], 1)
        self.assertEqual(progress[-1]["step_done"], 1)

    def test_live_cate_permission_error_marks_not_authorized_and_fails_run(self):
        self.save_item_cates({ITEM_A: 5001, ITEM_B: 5001})
        self.add_job(["sycm.market_rank_live"], [ITEM_A, ITEM_B])
        with patch.object(
            market_rank, "get_authorized_cates",
            side_effect=market_rank.MarketRankApiError("未授权访问市场排行", category="permission"),
        ):
            result = collector.run_sync_job(self.db, "rank_live", shop=SHOP, delay=0)
        self.assertEqual(result["status"], "error")
        rows = self.rank_rows()
        self.assertEqual({rows[iid][1]["status"] for iid in rows}, {"not_authorized"})
        self.assertEqual(self.metrics_of("sycm.live_market_rank", ITEM_A, day=NEXT_DAY), {})
        self.assertEqual(len(result["failures"]), 2)
        self.assertTrue(all(f["platform"] == "sycm" for f in result["failures"]))

    def test_live_cate_resolution_timeout_marks_item_timeout_and_records_failure(self):
        self.watch(ITEM_A)
        self.add_job(["sycm.market_rank_live"], [ITEM_A])
        calls: list[list[str]] = []

        def fake_cli(platform, argv, **kwargs):
            calls.append(argv)
            if argv and argv[0] == "api" and argv[1] == "/cc/item/view/top.json":
                raise TimeoutError("请求超时")
            raise AssertionError(f"unexpected call: {platform} {argv}")

        with patch.object(collector, "_call_json_cli", side_effect=fake_cli):
            result = collector.run_sync_job(self.db, "rank_live", shop=SHOP, delay=0)

        self.assertEqual(result["status"], "error")
        self.assertEqual(len(result["failures"]), 1)
        self.assertEqual(result["failures"][0]["platform"], "sycm")
        self.assertEqual(result["failures"][0]["category"], "timeout")
        rows = self.rank_rows()
        self.assertEqual(rows[ITEM_A][1]["status"], "timeout")
        self.assertEqual(rows[ITEM_A][1]["error"], market_rank.TIMEOUT_ERROR)
        self.assertFalse(any(
            argv and argv[0] == "api" and argv[1] == market_rank.LIVE_RANK_PATH
            for argv in calls
        ))

    def test_live_uses_cached_item_cate_before_remote_cate_api(self):
        self.watch(ITEM_A)
        with self.conn:
            self.conn.execute(
                "INSERT INTO miao_settings(key, value_json, updated_at) VALUES(?,?,?) "
                "ON CONFLICT(key) DO UPDATE SET value_json=excluded.value_json, "
                "updated_at=excluded.updated_at",
                (
                    f"item_cate:{SHOP}:{ITEM_A}",
                    json.dumps({"cate_id": "5001", "cate_name": "连衣裙"}, ensure_ascii=False),
                    DAY,
                ),
            )
        self.add_job(["sycm.market_rank_live"], [ITEM_A])
        calls: list[str] = []

        def fake_cli(platform, argv, **kwargs):
            if argv and argv[0] == "api":
                path = argv[1]
                calls.append(path)
                if path == "/cc/item/view/top.json":
                    raise AssertionError("cached category should skip remote lookup")
                if path == market_rank.CATE_INFO_PATH:
                    return {"code": 0, "data": [{"cateId": "5001", "cateName": "连衣裙"}]}
                if path == market_rank.LIVE_RANK_PATH:
                    return live_rank_payload([
                        {"itemId": ITEM_A, "cateRankId": 12, "isSelfItem": True,
                         "payByrCnt": "50", "uv": "1000", "shopTitle": SHOP},
                    ])
            raise AssertionError(f"unexpected call: {platform} {argv}")

        with patch.object(collector, "_call_json_cli", side_effect=fake_cli):
            result = collector.run_sync_job(self.db, "rank_live", shop=SHOP, delay=0)

        self.assertEqual(result["status"], "ok")
        self.assertNotIn("/cc/item/view/top.json", calls)
        rows = self.rank_rows()
        self.assertEqual(rows[ITEM_A][1]["status"], "ranked")
        self.assertEqual(rows[ITEM_A][1]["cate_id"], "5001")


class MarketRankDailyBackfillTests(_MarketRankBase):
    def daily_cli(self, *, items, rank_rows, cate_rows=None, rank_error=None, calls=None):
        def fake(platform, argv, **_):
            if calls is not None:
                calls.append(argv)
            if argv[0] == "item-list":
                return {"data": {"recordCount": len(items), "data": items}}
            if argv[0] == "report-campaign":
                return {"data": {"count": 0, "list": []}}
            if argv[0] == "api":
                path = argv[1]
                if "/flow/" in path:
                    return {"code": 0, "data": {"recordCount": 0, "data": []}}
                if path == market_rank.CATE_INFO_PATH:
                    return {"code": 0, "data": cate_rows or []}
                if path == market_rank.DAILY_RANK_PATH:
                    if rank_error is not None:
                        raise rank_error
                    return {"code": 0, "data": {
                        "recordCount": len(rank_rows), "data": rank_rows,
                    }}
            raise AssertionError(f"unexpected call: {platform} {argv}")
        return fake

    def daily_items(self, *specs):
        rows = []
        for item_id, cate_id in specs:
            row = {"item": {"itemId": item_id}, "payAmt": 1000}
            if cate_id:
                row["cateId"] = {"value": str(cate_id)}
            rows.append(row)
        return rows

    def test_daily_backfill_stores_rank_and_cycle_cqc(self):
        self.watch(ITEM_A, ITEM_B)
        fake = self.daily_cli(
            items=self.daily_items((ITEM_A, 5001), (ITEM_B, 5001)),
            cate_rows=[{"cateId": "5001", "cateName": "连衣裙"}],
            rank_rows=[
                {"itemId": ITEM_A, "cateRankId": 12, "cycleCqc": 3,
                 "isSelfItem": True, "payByrCnt": "50", "uv": "1000", "shopTitle": SHOP},
                {"itemId": ITEM_B, "cateRankId": 35, "cycleCqc": -2,
                 "isSelfItem": True, "payByrCnt": "30", "uv": "800", "shopTitle": SHOP},
            ],
        )
        with patch.object(collector, "_call_json_cli", side_effect=fake):
            result = collector.backfill_daily_settled(
                self.db, shop=SHOP, dates=[DAY], delay=0,
            )

        self.assertEqual(result["status"], "ok")
        self.assertEqual(result["filled_dates"], [DAY])
        batch = self.conn.execute(
            "SELECT status, row_count, expected_count, failed_items_json FROM warehouse_batch "
            "WHERE shop = ? AND dataset = 'sycm.daily_market_rank' AND report_date = ?",
            (SHOP, DAY),
        ).fetchone()
        self.assertEqual(batch["status"], "matched_count")
        self.assertEqual(batch["row_count"], 2)
        self.assertEqual(batch["expected_count"], 2)
        self.assertEqual(json.loads(batch["failed_items_json"]), [])

        rows = {
            r["entity_id"]: json.loads(r["attrs"])
            for r in self.conn.execute(
                "SELECT entity_id, attrs FROM warehouse_row "
                "WHERE shop = ? AND dataset = 'sycm.daily_market_rank' AND report_date = ?",
                (SHOP, DAY),
            )
        }
        self.assertEqual(set(rows), {ITEM_A, ITEM_B})
        self.assertEqual(rows[ITEM_A]["status"], "ranked")
        self.assertEqual(rows[ITEM_A]["cate_id"], "5001")
        self.assertEqual(rows[ITEM_A]["cate_name"], "连衣裙")
        self.assertNotIn("updateTime", rows[ITEM_A])
        self.assertIn("observed_at", rows[ITEM_A])
        self.assertEqual(rows[ITEM_A]["pay_byr_cnt"], "50")
        self.assertEqual(rows[ITEM_A]["uv"], "1000")
        self.assertEqual(rows[ITEM_A]["error"], "")
        self.assertEqual(self.metrics_of("sycm.daily_market_rank", ITEM_A)["cateRankId"], 12.0)
        self.assertEqual(self.metrics_of("sycm.daily_market_rank", ITEM_A)["cateRankCycleCqc"], 3.0)
        self.assertEqual(self.metrics_of("sycm.daily_market_rank", ITEM_B)["cateRankCycleCqc"], -2.0)

        board = query.get_watched_daily(self.conn, SHOP, DAY, DAY)["link_daily_board"]
        metrics = board[0]["rows"][0]["metrics"]
        self.assertEqual(metrics["market_rank"], 12)
        self.assertEqual(metrics["market_rank_status"], "ranked")
        self.assertEqual(metrics["market_rank_cqc"], 3)
        self.assertEqual(metrics["market_rank_cate_name"], "连衣裙")
        self.assertEqual(metrics["market_rank_error"], "")

    def test_daily_backfill_no_cate_marks_no_category_without_extra_api(self):
        self.watch(ITEM_C)
        calls: list[list[str]] = []
        fake = self.daily_cli(
            items=self.daily_items((ITEM_C, None)),
            rank_rows=[],
            calls=calls,
        )
        with patch.object(collector, "_call_json_cli", side_effect=fake):
            result = collector.backfill_daily_settled(
                self.db, shop=SHOP, dates=[DAY], delay=0,
            )
        self.assertEqual(result["status"], "ok")
        self.assertEqual(result["filled_dates"], [DAY])
        self.assertFalse(any("/cc/item/view/top.json" in argv for argv in calls))
        self.assertFalse(any(market_rank.CATE_INFO_PATH in argv for argv in calls))
        self.assertFalse(any(market_rank.DAILY_RANK_PATH in argv for argv in calls))
        row = self.conn.execute(
            "SELECT attrs FROM warehouse_row WHERE shop = ? AND dataset = 'sycm.daily_market_rank' "
            "AND entity_id = ? AND report_date = ?",
            (SHOP, ITEM_C, DAY),
        ).fetchone()
        attrs = json.loads(row["attrs"])
        self.assertEqual(attrs["status"], "no_category")
        self.assertEqual(attrs["cate_id"], "")
        self.assertIn("类目", attrs["error"])
        self.assertEqual(self.metrics_of("sycm.daily_market_rank", ITEM_C), {})

    def test_daily_timeout_marks_partial_and_retry_completes(self):
        self.watch(ITEM_A, ITEM_B)
        items = self.daily_items((ITEM_A, 5001), (ITEM_B, 5001))
        cates = [{"cateId": "5001", "cateName": "连衣裙"}]
        timeout = collector.CollectionError(
            "sycm", "timeout", market_rank.DAILY_RANK_PATH, "命令执行超过 60 秒",
        )
        with patch.object(collector, "_call_json_cli", side_effect=self.daily_cli(
            items=items, cate_rows=cates, rank_rows=[], rank_error=timeout,
        )):
            first = collector.backfill_daily_settled(
                self.db, shop=SHOP, dates=[DAY], delay=0,
            )

        self.assertEqual(first["status"], "partial")
        self.assertEqual(first["filled_dates"], [])
        self.assertIn(f"market_rank:{DAY}:{ITEM_A}", first["summary"])
        batch = self.conn.execute(
            "SELECT status, row_count, failed_items_json FROM warehouse_batch "
            "WHERE shop = ? AND dataset = 'sycm.daily_market_rank' AND report_date = ?",
            (SHOP, DAY),
        ).fetchone()
        self.assertEqual(batch["status"], "partial")
        self.assertEqual(batch["row_count"], 2)
        self.assertEqual(sorted(json.loads(batch["failed_items_json"])), [ITEM_A, ITEM_B])
        self.assertEqual(len(first["failures"]), 2)
        self.assertTrue(all(f["category"] == "timeout" for f in first["failures"]))
        timeout_rows = {
            r["entity_id"]: json.loads(r["attrs"])
            for r in self.conn.execute(
                "SELECT entity_id, attrs FROM warehouse_row "
                "WHERE shop = ? AND dataset = 'sycm.daily_market_rank'",
                (SHOP,),
            )
        }
        self.assertEqual({row["status"] for row in timeout_rows.values()}, {"timeout"})
        self.assertEqual(self.metrics_of("sycm.daily_market_rank", ITEM_A), {})

        # 重跑同一天：partial 批次不算完成，应重新查询并写入有效榜单
        fake_ok = self.daily_cli(
            items=items, cate_rows=cates,
            rank_rows=[
                {"itemId": ITEM_A, "cateRankId": 12, "cycleCqc": 3,
                 "isSelfItem": True, "shopTitle": SHOP},
                {"itemId": ITEM_B, "cateRankId": 35, "cycleCqc": 1,
                 "isSelfItem": True, "shopTitle": SHOP},
            ],
        )
        with patch.object(collector, "_call_json_cli", side_effect=fake_ok):
            second = collector.backfill_daily_settled(
                self.db, shop=SHOP, dates=[DAY], delay=0,
            )
        self.assertEqual(second["status"], "ok")
        self.assertEqual(second["filled_dates"], [DAY])
        batch = self.conn.execute(
            "SELECT status, row_count, failed_items_json FROM warehouse_batch "
            "WHERE shop = ? AND dataset = 'sycm.daily_market_rank' AND report_date = ?",
            (SHOP, DAY),
        ).fetchone()
        self.assertEqual(batch["status"], "matched_count")
        self.assertEqual(batch["row_count"], 2)
        self.assertEqual(json.loads(batch["failed_items_json"]), [])
        self.assertEqual(self.metrics_of("sycm.daily_market_rank", ITEM_A)["cateRankId"], 12.0)

    def test_daily_degraded_refresh_preserves_previous_valid_rows(self):
        self.watch(ITEM_A)
        self.save_batch(
            "sycm.daily_market_rank", "rank",
            [(ITEM_A, f"商品-{ITEM_A}", {
                "item_id": ITEM_A, "cate_id": "5001", "cate_name": "连衣裙",
                "status": "ranked", "observed_at": f"{DAY}T09:00:00+08:00",
                "pay_byr_cnt": "50", "uv": "1000", "error": "",
            }, {"cateRankId": 12.0, "cateRankCycleCqc": 3.0})],
            status="matched_count", expected_count=1,
        )
        timeout = collector.CollectionError(
            "sycm", "timeout", market_rank.DAILY_RANK_PATH, "命令执行超过 60 秒",
        )
        fake = self.daily_cli(
            items=self.daily_items((ITEM_A, 5001)),
            cate_rows=[{"cateId": "5001", "cateName": "连衣裙"}],
            rank_rows=[], rank_error=timeout,
        )
        with patch.object(collector, "_call_json_cli", side_effect=fake):
            result = collector.backfill_daily_settled(
                self.db, shop=SHOP, dates=[DAY], delay=0,
            )

        self.assertEqual(result["status"], "partial")
        self.assertEqual(result["filled_dates"], [])
        batch = self.conn.execute(
            "SELECT status, row_count FROM warehouse_batch "
            "WHERE shop = ? AND dataset = 'sycm.daily_market_rank' AND report_date = ?",
            (SHOP, DAY),
        ).fetchone()
        self.assertEqual((batch["status"], batch["row_count"]), ("matched_count", 1))
        self.assertEqual(self.metrics_of("sycm.daily_market_rank", ITEM_A)["cateRankId"], 12.0)

    def test_daily_settled_day_is_skipped_when_not_explicitly_requested(self):
        self.watch(ITEM_A)
        self.save_batch(
            "sycm.daily_market_rank", "rank",
            [(ITEM_A, f"商品-{ITEM_A}", {
                "item_id": ITEM_A, "cate_id": "5001", "cate_name": "连衣裙",
                "status": "ranked", "observed_at": f"{DAY}T09:00:00+08:00",
                "pay_byr_cnt": "50", "uv": "1000", "error": "",
            }, {"cateRankId": 12.0, "cateRankCycleCqc": 3.0})],
            status="matched_count", expected_count=1,
        )
        calls: list[list[str]] = []
        fake = self.daily_cli(
            items=self.daily_items((ITEM_A, 5001)),
            cate_rows=[{"cateId": "5001", "cateName": "连衣裙"}],
            rank_rows=[], calls=calls,
        )
        with patch.object(collector, "_call_json_cli", side_effect=fake):
            result = collector.backfill_daily_settled(
                self.db, shop=SHOP, lookback_days=1, delay=0,
            )
        self.assertEqual(result["status"], "ok")
        self.assertFalse(any(market_rank.DAILY_RANK_PATH in argv for argv in calls))

    def test_rank_only_failure_is_retried_without_refetching_daily_sources(self):
        self.watch(ITEM_A)
        items = self.daily_items((ITEM_A, 5001))
        cates = [{"cateId": "5001", "cateName": "连衣裙"}]
        timeout = collector.CollectionError(
            "sycm", "timeout", market_rank.DAILY_RANK_PATH, "命令执行超过 60 秒",
        )
        with patch.object(collector, "_call_json_cli", side_effect=self.daily_cli(
            items=items, cate_rows=cates, rank_rows=[], rank_error=timeout,
        )):
            first = collector.backfill_daily_settled(
                self.db, shop=SHOP, dates=[DAY], delay=0,
            )
        self.assertEqual(first["status"], "partial")
        self.assertEqual(first["filled_dates"], [])

        calls: list[list[str]] = []
        with patch.object(collector, "_call_json_cli", side_effect=self.daily_cli(
            items=items, cate_rows=cates,
            rank_rows=[{
                "itemId": ITEM_A, "cateRankId": 12, "cycleCqc": 3,
                "isSelfItem": True, "shopTitle": SHOP,
            }],
            calls=calls,
        )):
            second = collector.backfill_daily_settled(
                self.db, shop=SHOP, lookback_days=1, delay=0,
            )

        self.assertEqual(second["status"], "ok")
        self.assertEqual(second["filled_dates"], [DAY])
        self.assertFalse(any(argv and argv[0] == "item-list" for argv in calls))
        self.assertFalse(any(argv and argv[0] == "report-campaign" for argv in calls))
        self.assertFalse(any(
            argv and argv[0] == "api" and "/flow/" in argv[1] for argv in calls
        ))
        self.assertTrue(any(
            argv and argv[0] == "api" and argv[1] == market_rank.DAILY_RANK_PATH
            for argv in calls
        ))
        row = self.conn.execute(
            "SELECT attrs FROM warehouse_row WHERE shop = ? "
            "AND dataset = 'sycm.daily_market_rank' AND entity_id = ? AND report_date = ?",
            (SHOP, ITEM_A, DAY),
        ).fetchone()
        attrs = json.loads(row["attrs"])
        self.assertEqual(attrs["status"], "ranked")
        self.assertEqual(self.metrics_of("sycm.daily_market_rank", ITEM_A)["cateRankId"], 12.0)

    def test_daily_no_category_row_is_retried_after_local_category_appears(self):
        self.watch(ITEM_A)
        with patch.object(collector, "_call_json_cli", side_effect=self.daily_cli(
            items=self.daily_items((ITEM_A, None)),
            cate_rows=[],
            rank_rows=[],
        )):
            first = collector.backfill_daily_settled(
                self.db, shop=SHOP, dates=[DAY], delay=0,
            )
        self.assertEqual(first["status"], "ok")
        self.assertEqual(first["filled_dates"], [DAY])
        row = self.conn.execute(
            "SELECT attrs FROM warehouse_row WHERE shop = ? "
            "AND dataset = 'sycm.daily_market_rank' AND entity_id = ? AND report_date = ?",
            (SHOP, ITEM_A, DAY),
        ).fetchone()
        self.assertEqual(json.loads(row["attrs"])["status"], "no_category")

        # Category becomes available locally after the failed no_category pass.
        self.save_item_cates({ITEM_A: 5001}, day=DAY)
        calls: list[list[str]] = []
        with patch.object(collector, "_call_json_cli", side_effect=self.daily_cli(
            items=self.daily_items((ITEM_A, 5001)),
            cate_rows=[{"cateId": "5001", "cateName": "连衣裙"}],
            rank_rows=[{
                "itemId": ITEM_A, "cateRankId": 12, "cycleCqc": 3,
                "isSelfItem": True, "shopTitle": SHOP,
            }],
            calls=calls,
        )):
            second = collector.backfill_daily_settled(
                self.db, shop=SHOP, lookback_days=1, delay=0,
            )

        self.assertEqual(second["status"], "ok")
        self.assertEqual(second["filled_dates"], [DAY])
        self.assertFalse(any(argv and argv[0] == "item-list" for argv in calls))
        self.assertFalse(any(argv and argv[0] == "report-campaign" for argv in calls))
        self.assertFalse(any(
            argv and argv[0] == "api" and "/flow/" in argv[1] for argv in calls
        ))
        self.assertTrue(any(
            argv and argv[0] == "api" and argv[1] == market_rank.DAILY_RANK_PATH
            for argv in calls
        ))
        row = self.conn.execute(
            "SELECT attrs FROM warehouse_row WHERE shop = ? "
            "AND dataset = 'sycm.daily_market_rank' AND entity_id = ? AND report_date = ?",
            (SHOP, ITEM_A, DAY),
        ).fetchone()
        attrs = json.loads(row["attrs"])
        self.assertEqual(attrs["status"], "ranked")
        self.assertEqual(self.metrics_of("sycm.daily_market_rank", ITEM_A)["cateRankId"], 12.0)


class MarketRankReportQueryTests(_MarketRankBase):
    def test_hourly_live_board_exposes_market_rank_fields_and_delta(self):
        self.watch(ITEM_A, ITEM_B)
        hours = ["2026-12-20T09:00:00+08:00", "2026-12-20T10:00:00+08:00",
                 "2026-12-20T11:00:00+08:00", "2026-12-20T12:00:00+08:00"]
        for idx, scope in enumerate(hours):
            self.save_batch(
                "sycm.live_item_overview", scope,
                [(ITEM_A, f"商品-{ITEM_A}", {"observed_at": scope},
                  {"payAmt": 100.0 * (idx + 1), "payByrCnt": idx + 1, "itmUv": 10.0 * (idx + 1)})],
                observed_at=scope,
            )
        ranks = [35, 31, None, 28]
        statuses = ["ranked", "ranked", "unranked", "ranked"]
        for idx, scope in enumerate(hours):
            status = statuses[idx]
            attrs = {
                "item_id": ITEM_A, "cate_id": "5001", "cate_name": "连衣裙",
                "status": status, "updateTime": f"2026-12-20 {9 + idx:02d}:00:00",
                "observed_at": scope, "pay_byr_cnt": "50", "uv": "1000", "error": "",
            }
            metrics = {"cateRankId": float(ranks[idx])} if ranks[idx] is not None else {}
            self.save_batch(
                "sycm.live_market_rank", scope,
                [(ITEM_A, f"商品-{ITEM_A}", attrs, metrics)],
                observed_at=scope,
            )

        data = query.get_hourly_live(self.conn, SHOP, DAY)
        board = {b["item_id"]: b for b in data["link_hourly_board"]}
        rows_a = {row["hour"]: row for row in board[ITEM_A]["rows"]}
        self.assertEqual(rows_a["09:00"]["market_rank"], 35)
        self.assertEqual(rows_a["09:00"]["market_rank_status"], "ranked")
        self.assertIsNone(rows_a["09:00"]["market_rank_delta"])
        self.assertEqual(rows_a["09:00"]["market_rank_cate_name"], "连衣裙")
        self.assertEqual(rows_a["09:00"]["market_rank_update_time"], "2026-12-20 09:00:00")
        self.assertEqual(rows_a["09:00"]["market_rank_error"], "")

        self.assertEqual(rows_a["10:00"]["market_rank"], 31)
        self.assertEqual(rows_a["10:00"]["market_rank_delta"], 4)

        self.assertIsNone(rows_a["11:00"]["market_rank"])
        self.assertEqual(rows_a["11:00"]["market_rank_status"], "unranked")
        self.assertIsNone(rows_a["11:00"]["market_rank_delta"])

        self.assertEqual(rows_a["12:00"]["market_rank"], 28)
        self.assertIsNone(rows_a["12:00"]["market_rank_delta"])

        # 未采集市场排行的关注商品返回稳定的缺失默认值
        rows_b = board[ITEM_B]["rows"]
        self.assertTrue(rows_b)
        for row in rows_b:
            self.assertIsNone(row["market_rank"])
            self.assertEqual(row["market_rank_status"], "missing")
            self.assertIsNone(row["market_rank_delta"])
            self.assertEqual(row["market_rank_cate_name"], "")
            self.assertEqual(row["market_rank_update_time"], "")
            self.assertEqual(row["market_rank_error"], "")

    def test_daily_board_exposes_market_rank_and_cqc_fallback(self):
        self.watch(ITEM_A)
        for day, rank in ((PREV_DAY, 15), (DAY, 12)):
            self.save_item_cates({ITEM_A: 5001}, day=day)
            self.save_batch(
                "sycm.daily_market_rank", "rank",
                [(ITEM_A, f"商品-{ITEM_A}", {
                    "item_id": ITEM_A, "cate_id": "5001", "cate_name": "连衣裙",
                    "status": "ranked", "observed_at": f"{day}T09:00:00+08:00",
                    "pay_byr_cnt": "50", "uv": "1000", "error": "",
                }, {"cateRankId": float(rank)})],
                day=day, status="matched_count", expected_count=1,
            )

        board = query.get_watched_daily(self.conn, SHOP, PREV_DAY, DAY)["link_daily_board"]
        rows = {r["date"]: r for r in board[0]["rows"]}
        self.assertEqual(rows[PREV_DAY]["metrics"]["market_rank"], 15)
        self.assertIsNone(rows[PREV_DAY]["metrics"]["market_rank_cqc"])
        self.assertEqual(rows[DAY]["metrics"]["market_rank"], 12)
        self.assertEqual(rows[DAY]["metrics"]["market_rank_cqc"], 3)
        self.assertEqual(rows[DAY]["metrics"]["market_rank_status"], "ranked")

    def test_daily_board_missing_market_rank_defaults(self):
        self.watch(ITEM_A)
        self.save_item_cates({ITEM_A: 5001}, day=DAY)
        board = query.get_watched_daily(self.conn, SHOP, DAY, DAY)["link_daily_board"]
        metrics = board[0]["rows"][0]["metrics"]
        self.assertIsNone(metrics["market_rank"])
        self.assertEqual(metrics["market_rank_status"], "missing")
        self.assertIsNone(metrics["market_rank_cqc"])
        self.assertEqual(metrics["market_rank_cate_name"], "")
        self.assertEqual(metrics["market_rank_error"], "")

    def test_hourly_board_does_not_fallback_market_rank_by_hour_label(self):
        self.watch(ITEM_A)
        legacy_scope = f"{DAY}T09:01:00+08:00"
        overview_scope = f"{DAY}T09:03:00+08:00"
        with self.conn:
            self.conn.execute(
                "INSERT INTO live_item_batch VALUES (?, ?, ?, ?, ?, ?, ?)",
                ("shop-id", SHOP, legacy_scope, legacy_scope, DAY, 1, 1),
            )
            self.conn.execute(
                "INSERT INTO live_item VALUES (?, ?, ?, ?, ?)",
                ("shop-id", legacy_scope, ITEM_A, f"商品-{ITEM_A}", 1),
            )
            self.conn.execute(
                "INSERT INTO live_item_metric VALUES (?, ?, ?, ?, ?, ?)",
                ("shop-id", legacy_scope, ITEM_A, "payAmt", 100.0, None),
            )
        self.save_batch(
            "sycm.live_item_overview", overview_scope,
            [(ITEM_A, f"商品-{ITEM_A}", {"observed_at": overview_scope},
              {"payAmt": 100.0, "payByrCnt": 1, "itmUv": 10.0})],
            observed_at=overview_scope,
        )
        self.save_batch(
            "sycm.live_market_rank", legacy_scope,
            [(ITEM_A, f"商品-{ITEM_A}", {
                "item_id": ITEM_A, "cate_id": "5001", "cate_name": "连衣裙",
                "status": "ranked", "updateTime": "2026-12-20 09:01:00",
                "observed_at": legacy_scope, "pay_byr_cnt": "50", "uv": "1000", "error": "",
            }, {"cateRankId": 12.0})],
            observed_at=legacy_scope,
        )

        data = query.get_hourly_live(self.conn, SHOP, DAY)
        board = {b["item_id"]: b for b in data["link_hourly_board"]}
        rows_a = {row["hour"]: row for row in board[ITEM_A]["rows"]}
        self.assertEqual(
            rows_a["09:00"]["source_observations"]["rank"]["logical_slot"],
            overview_scope,
        )
        self.assertIsNone(rows_a["09:00"]["market_rank"])
        self.assertEqual(rows_a["09:00"]["market_rank_status"], "missing")

    def test_daily_board_single_day_cqc_uses_preceding_settled_rank_batch(self):
        self.watch(ITEM_A)
        for day, rank in ((PREV_DAY, 15), (DAY, 12)):
            self.save_item_cates({ITEM_A: 5001}, day=day)
            self.save_batch(
                "sycm.daily_market_rank", "rank",
                [(ITEM_A, f"商品-{ITEM_A}", {
                    "item_id": ITEM_A, "cate_id": "5001", "cate_name": "连衣裙",
                    "status": "ranked", "observed_at": f"{day}T09:00:00+08:00",
                    "pay_byr_cnt": "50", "uv": "1000", "error": "",
                }, {"cateRankId": float(rank)})],
                day=day, status="matched_count", expected_count=1,
            )

        single = query.get_watched_daily(self.conn, SHOP, DAY, DAY)["link_daily_board"]
        wide = query.get_watched_daily(self.conn, SHOP, PREV_DAY, DAY)["link_daily_board"]
        single_metrics = single[0]["rows"][0]["metrics"]
        wide_day = {r["date"]: r for r in wide[0]["rows"]}[DAY]["metrics"]
        self.assertEqual(single_metrics["market_rank_cqc"], 3)
        self.assertEqual(wide_day["market_rank_cqc"], 3)

    def test_daily_board_cqc_fallback_requires_same_category(self):
        self.watch(ITEM_A)
        for day, cate, rank in ((PREV_DAY, 5001, 15), (DAY, 5002, 12)):
            self.save_item_cates({ITEM_A: cate}, day=day)
            self.save_batch(
                "sycm.daily_market_rank", "rank",
                [(ITEM_A, f"商品-{ITEM_A}", {
                    "item_id": ITEM_A, "cate_id": str(cate),
                    "cate_name": "连衣裙" if cate == 5001 else "衬衫",
                    "status": "ranked", "observed_at": f"{day}T09:00:00+08:00",
                    "pay_byr_cnt": "50", "uv": "1000", "error": "",
                }, {"cateRankId": float(rank)})],
                day=day, status="matched_count", expected_count=1,
            )

        single = query.get_watched_daily(self.conn, SHOP, DAY, DAY)["link_daily_board"]
        wide = query.get_watched_daily(self.conn, SHOP, PREV_DAY, DAY)["link_daily_board"]
        self.assertIsNone(single[0]["rows"][0]["metrics"]["market_rank_cqc"])
        wide_day = {r["date"]: r for r in wide[0]["rows"]}[DAY]["metrics"]
        self.assertIsNone(wide_day["market_rank_cqc"])

    def test_daily_board_cqc_fallback_never_jumps_across_missing_day(self):
        self.watch(ITEM_A)
        day1 = "2026-12-18"
        day3 = DAY
        for day, rank in ((day1, 15), (day3, 12)):
            self.save_item_cates({ITEM_A: 5001}, day=day)
            self.save_batch(
                "sycm.daily_market_rank", "rank",
                [(ITEM_A, f"商品-{ITEM_A}", {
                    "item_id": ITEM_A, "cate_id": "5001", "cate_name": "连衣裙",
                    "status": "ranked", "observed_at": f"{day}T09:00:00+08:00",
                    "pay_byr_cnt": "50", "uv": "1000", "error": "",
                }, {"cateRankId": float(rank)})],
                day=day, status="matched_count", expected_count=1,
            )

        single = query.get_watched_daily(self.conn, SHOP, day3, day3)["link_daily_board"]
        wide = query.get_watched_daily(self.conn, SHOP, day1, day3)["link_daily_board"]
        single_metrics = single[0]["rows"][0]["metrics"]
        wide_day = {r["date"]: r for r in wide[0]["rows"]}[day3]["metrics"]
        self.assertIsNone(single_metrics["market_rank_cqc"])
        self.assertIsNone(wide_day["market_rank_cqc"])

    def test_daily_board_cqc_fallback_requires_both_cate_ids(self):
        self.watch(ITEM_A)
        for day, rank in ((PREV_DAY, 15), (DAY, 12)):
            self.save_item_cates({ITEM_A: 5001}, day=day)
            self.save_batch(
                "sycm.daily_market_rank", "rank",
                [(ITEM_A, f"商品-{ITEM_A}", {
                    "item_id": ITEM_A, "cate_id": "5001", "cate_name": "连衣裙",
                    "status": "ranked", "observed_at": f"{day}T09:00:00+08:00",
                    "pay_byr_cnt": "50", "uv": "1000", "error": "",
                }, {"cateRankId": float(rank)})],
                day=day, status="matched_count", expected_count=1,
            )

        def cqc_for(day, prev_cate, curr_cate):
            for target_day, cate in ((PREV_DAY, prev_cate), (DAY, curr_cate)):
                attrs = {
                    "item_id": ITEM_A, "cate_id": cate,
                    "cate_name": "连衣裙" if cate else "",
                    "status": "ranked", "observed_at": f"{target_day}T09:00:00+08:00",
                    "pay_byr_cnt": "50", "uv": "1000", "error": "",
                }
                with self.conn:
                    self.conn.execute(
                        "UPDATE warehouse_row SET attrs = ? WHERE shop = ? "
                        "AND dataset = 'sycm.daily_market_rank' AND scope = 'rank' "
                        "AND report_date = ? AND entity_id = ?",
                        (json.dumps(attrs, ensure_ascii=False), SHOP, target_day, ITEM_A),
                    )
            single = query.get_watched_daily(self.conn, SHOP, day, day)["link_daily_board"]
            wide = query.get_watched_daily(self.conn, SHOP, PREV_DAY, day)["link_daily_board"]
            wide_day = {r["date"]: r for r in wide[0]["rows"]}[day]["metrics"]
            return (
                single[0]["rows"][0]["metrics"]["market_rank_cqc"],
                wide_day["market_rank_cqc"],
            )

        self.assertEqual(cqc_for(DAY, "5001", ""), (None, None))
        self.assertEqual(cqc_for(DAY, "", "5001"), (None, None))

    def test_daily_board_internal_calendar_predecessor_rank_is_visible(self):
        self.watch(ITEM_A)
        day1 = "2026-12-18"
        for day in (day1, DAY):
            self.save_item_cates({ITEM_A: 5001}, day=day)
        for day, rank in ((PREV_DAY, 15), (DAY, 12)):
            self.save_batch(
                "sycm.daily_market_rank", "rank",
                [(ITEM_A, f"商品-{ITEM_A}", {
                    "item_id": ITEM_A, "cate_id": "5001", "cate_name": "连衣裙",
                    "status": "ranked", "observed_at": f"{day}T09:00:00+08:00",
                    "pay_byr_cnt": "50", "uv": "1000", "error": "",
                }, {"cateRankId": float(rank)})],
                day=day, status="matched_count", expected_count=1,
            )

        single = query.get_watched_daily(self.conn, SHOP, DAY, DAY)["link_daily_board"]
        wide = query.get_watched_daily(self.conn, SHOP, day1, DAY)["link_daily_board"]
        single_metrics = single[0]["rows"][0]["metrics"]
        wide_rows = {r["date"]: r["metrics"] for r in wide[0]["rows"]}
        self.assertEqual(single_metrics["market_rank_cqc"], 3)
        self.assertEqual(wide_rows[DAY]["market_rank_cqc"], 3)
        self.assertEqual(sorted(wide_rows), [day1, DAY])


class MarketRankNotifyTests(_MarketRankBase):
    def test_frank_variants(self):
        self.assertEqual(notify._frank(12, "ranked"), "榜#12")
        self.assertEqual(notify._frank(31, "ranked", 4), "榜#31↑4")
        self.assertEqual(notify._frank(12, "ranked", -3), "榜#12↓3")
        self.assertEqual(notify._frank(12, "ranked", 0), "榜#12")
        self.assertEqual(notify._frank(12, "ranked", True), "榜#12")
        self.assertEqual(notify._frank(None, "unranked"), "榜-")
        self.assertEqual(notify._frank(None, "timeout"), "榜超时")
        self.assertEqual(notify._frank(None, "missing"), "")
        self.assertEqual(notify._frank(None, "no_category"), "")
        self.assertEqual(notify._frank(None, "not_authorized"), "")
        self.assertEqual(notify._frank(12, "missing"), "")
        self.assertEqual(notify._frank(None, ""), "")

    def test_hourly_report_appends_rank_suffix_and_keeps_legacy_body(self):
        base_row = {
            "hour": "10:00", "missing": False,
            "delta": {"pay_buyers": 5},
            "cumulative": {"pay_amt": 1000},
        }
        hourly = {"link_hourly_board": [{
            "watched": True, "item_id": ITEM_A, "title": "商品-1001", "alias": "",
            "rows": [{**base_row, "market_rank": 31, "market_rank_status": "ranked",
                      "market_rank_delta": 4}],
        }]}
        _, _, body, _ = notify.build_hourly_report_message(self.db, hourly=hourly)
        self.assertIn(
            "今日 ▸ GMV¥1,000 · ROI — · 费比— · 榜#31↑4",
            body,
        )

        hourly["link_hourly_board"][0]["rows"] = [{**base_row, "market_rank_status": "missing"}]
        _, _, body, _ = notify.build_hourly_report_message(self.db, hourly=hourly)
        self.assertTrue(body.endswith(
            "今日 ▸ GMV¥1,000 · ROI — · 费比—",
        ))

        hourly["link_hourly_board"][0]["rows"] = [{
            **base_row, "market_rank": None, "market_rank_status": "timeout",
        }]
        _, _, body, _ = notify.build_hourly_report_message(self.db, hourly=hourly)
        self.assertIn("今日 ▸ GMV¥1,000 · ROI — · 费比— · 榜超时", body)

    def test_daily_summary_appends_rank_suffix(self):
        self.watch(ITEM_A)
        self.save_item_cates({ITEM_A: 5001}, day=DAY)
        self.save_batch(
            "sycm.daily_market_rank", "rank",
            [(ITEM_A, f"商品-{ITEM_A}", {
                "item_id": ITEM_A, "cate_id": "5001", "cate_name": "连衣裙",
                "status": "ranked", "observed_at": f"{DAY}T09:00:00+08:00",
                "pay_byr_cnt": "50", "uv": "1000", "error": "",
            }, {"cateRankId": 12.0, "cateRankCycleCqc": 3.0})],
            status="matched_count", expected_count=1,
        )
        title, _, body, _ = notify._daily_summary(self.conn, SHOP, DAY)
        self.assertIn("日报总结", title)
        self.assertIn("榜#12↑3", body)

        self.conn.execute(
            "UPDATE warehouse_row SET attrs = ? WHERE dataset = 'sycm.daily_market_rank' AND entity_id = ?",
            (json.dumps({
                "item_id": ITEM_A, "cate_id": "5001", "cate_name": "连衣裙",
                "status": "timeout", "observed_at": f"{DAY}T09:00:00+08:00",
                "pay_byr_cnt": "", "uv": "", "error": "生意参谋榜单排名查询超时",
            }, ensure_ascii=False), ITEM_A),
        )
        self.conn.execute(
            "DELETE FROM warehouse_metric WHERE dataset = 'sycm.daily_market_rank'",
        )
        self.conn.commit()
        _, _, body, _ = notify._daily_summary(self.conn, SHOP, DAY)
        self.assertIn("榜超时", body)


if __name__ == "__main__":
    unittest.main()
