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

from miao import collector


class TestCollectorRetry(unittest.TestCase):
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

    def test_backfill_daily_settled_writes_both_datasets(self) -> None:
        sycm_payload = {
            "data": {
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


if __name__ == "__main__":
    unittest.main()
