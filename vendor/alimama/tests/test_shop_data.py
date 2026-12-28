import copy
import json
import sqlite3
import unittest

from scripts.shop_data import RANK_OPTIONS, save


def sample():
    return {"updateTime": "2026-11-25 15:54:50", "data": {"recordCount": 2, "data": [
        {"item": {"itemId": str(i), "title": "样品"}, "sellerId": {"value": "100"},
         "itmUv": {"value": i}, "payAmt": {"value": 0 if i == 1 else None},
         "payRate": {"value": .031, "cycleCrc": -.08}, "token": "not-stored"}
        for i in (1, 2)
    ]}}


class ImportTest(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)

    def test_repeat_and_missing(self):
        for _ in range(2):
            save(self.db, sample(), "测试店铺")
        rows = self.db.execute("SELECT item_id, payAmt, payRate, covers_returned_rank FROM live_item_snapshot ORDER BY position").fetchall()
        self.assertEqual(rows, [("1", 0, .031, 1), ("2", None, .031, 1)])
        self.assertEqual(self.db.execute("SELECT comparison_raw FROM live_item_metric WHERE metric_code='payRate' LIMIT 1").fetchone()[0], -.08)
        self.assertNotIn("not-stored", "\n".join(self.db.iterdump()))

    def test_partial_and_full_snapshot(self):
        full = sample()
        partial = copy.deepcopy(full)
        partial["data"]["data"].pop()
        for response, expected in ((partial, (1, 0)), (full, (2, 1)), (partial, (2, 1))):
            save(self.db, response, "测试店铺")
            self.assertEqual(self.db.execute("SELECT row_count, covers_returned_rank FROM live_item_snapshot LIMIT 1").fetchone(), expected)

    @staticmethod
    def verified_rank():
        full = sample()
        full["options"] = {code: code for code in RANK_OPTIONS}
        full["display"] = {"observed_at": "2026-11-25T08:00:00Z", "display_time": "统计时间 2026-11-25 15:54:50",
                           "rows": [{"id": str(i)} for i in (1, 2)]}
        return full

    def test_operating_evidence_ignores_price_fields(self):
        full = self.verified_rank()
        for row in full["data"]["data"]:
            row.update(liveStarLevel={"value": 4}, itmDstPrice={"value": 99}, payPct={"value": 50})
        for response in (full, full, sample()):
            save(self.db, response, "测试店铺")
        observed, display, options = self.db.execute(
            "SELECT price_observed_at, display_time, options_json FROM live_item_rank_evidence"
        ).fetchone()
        self.assertEqual(observed, "2026-11-25T16:00:00+08:00")
        self.assertEqual(display, full["display"]["display_time"])
        self.assertEqual(json.loads(options), full["options"])
        self.assertEqual(len(json.loads(options)), 11)
        self.assertEqual(self.db.execute("SELECT count(*) FROM live_item_price_display").fetchone(), (0,))
        self.assertEqual(self.db.execute("SELECT count(*) FROM live_item_metric WHERE metric_code IN ('liveStarLevel','itmDstPrice')").fetchone(), (0,))
        self.assertEqual(self.db.execute("SELECT count(*) FROM live_item_metric WHERE metric_code='payPct'").fetchone(), (2,))
        broken = copy.deepcopy(full)
        broken["display"]["rows"][0]["id"] = "333"
        with self.assertRaises(ValueError):
            save(self.db, broken, "测试店铺")

    def test_same_timestamp_keeps_preexisting_price_evidence(self):
        save(self.db, sample(), "测试店铺")
        at = "2026-11-25T15:54:50+08:00"
        legacy_options = json.dumps({**self.verified_rank()["options"], "liveStarLevel": "价格力星级", "itmDstPrice": "普惠券后价"})
        with self.db:
            self.db.execute("INSERT INTO live_item_rank_evidence VALUES (?,?,?,?,?)", ("100", at, at, "旧页面时间", legacy_options))
            self.db.execute("INSERT INTO live_item_price_display VALUES (?,?,?,?,?)", ("100", at, "1", "-", "-"))
        save(self.db, self.verified_rank(), "测试店铺")
        self.assertEqual(self.db.execute("SELECT price_star_display FROM live_item_price_display").fetchall(), [("-",)])
        self.assertEqual(self.db.execute("SELECT options_json FROM live_item_rank_evidence").fetchall(), [(legacy_options,)])
        self.assertEqual(self.db.execute("PRAGMA foreign_key_check").fetchall(), [])

    def test_rank_pagination_keeps_page_source_times_and_rejects_mixed_batches(self):
        full = self.verified_rank()
        display = full["display"]
        display["pages"] = [
            {"source_time": stamp, "display_time": stamp, "observed_at": display["observed_at"],
             "rows": [display["rows"][i]]}
            for i, stamp in enumerate(("2026-11-25 15:54:50", "2026-11-25 15:54:53"))
        ]
        save(self.db, full, "测试店铺")
        page_rows = self.db.execute("SELECT page_number, source_at, row_count FROM live_item_rank_pages ORDER BY page_number").fetchall()
        self.assertEqual(page_rows, [(1, "2026-11-25T15:54:50+08:00", 1), (2, "2026-11-25T15:54:53+08:00", 1)])
        for field, value in (("source_time", "2026-11-25 15:55:51"), ("rows", [{"id": "1"}])):
            broken = copy.deepcopy(full)
            broken["display"]["pages"][1][field] = value
            with self.assertRaises(ValueError):
                save(self.db, broken, "测试店铺")
        self.assertEqual(self.db.execute("PRAGMA foreign_key_check").fetchall(), [])

    def test_reject_error_and_duplicate_ids(self):
        with self.assertRaises(ValueError):
            save(self.db, {"code": 1002}, "测试店铺")
        response = sample()
        response["data"]["data"][1] = response["data"]["data"][0]
        with self.assertRaises(ValueError):
            save(self.db, response, "测试店铺")


if __name__ == "__main__":
    unittest.main()
