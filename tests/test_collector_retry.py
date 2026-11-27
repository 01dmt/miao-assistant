from __future__ import annotations

from pathlib import Path
import subprocess
import sys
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


if __name__ == "__main__":
    unittest.main()
