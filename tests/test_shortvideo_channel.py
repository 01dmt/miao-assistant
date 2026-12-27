"""Tests for 内容推广 / 超级短视频 (onebpShortVideo -> video channel) end-to-end support."""

from __future__ import annotations

import json
import sqlite3
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from miao import _base_query, collector, notify, query
from miao.report_metrics import calculate_paid_metrics
from miao.schema import ensure_miao_schema


SHOP = "测试旗舰店"
DAY = "2026-12-26"
ITEM_A = "934622231301"


class ShortVideoChannelTests(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.db = Path(self.tmp.name) / "shortvideo.sqlite"
        self.conn = sqlite3.connect(self.db)
        self.conn.row_factory = sqlite3.Row
        ensure_miao_schema(self.conn)
        self.conn.execute(
            "INSERT INTO watched_items(shop, item_id, title, alias, enabled, added_at) VALUES(?, ?, ?, ?, 1, ?)",
            (SHOP, ITEM_A, "高速电吹风", "188主推", f"{DAY}T00:00:00+08:00"),
        )
        self.conn.commit()
        self.addCleanup(self.conn.close)

    def test_campaign_channel_classifies_shortvideo_as_video(self):
        self.assertEqual(_base_query._campaign_channel({"bizCode": "onebpShortVideo"}, "plan"), "video")
        self.assertEqual(_base_query._campaign_channel({"originalBizCode": "onebpShortVideo"}, "plan"), "video")
        self.assertEqual(_base_query._campaign_channel({"originalSceneName": "超级短视频"}, "plan"), "video")
        self.assertEqual(_base_query._campaign_channel({}, "超级短视频_20261209"), "video")
        self.assertEqual(query._normalize_ad_scene("超级短视频", "onebpShortVideo", ""), "超级短视频")

    def test_parse_shortvideo_adgroups_extracts_short_v_items(self):
        payload = {
            "data": {
                "count": 2,
                "list": [
                    {
                        "campaignId": 17103012731,
                        "campaignName": "超级短视频_20261209_100555",
                        "adgroupId": 17019395608,
                        "adgroupName": "告别溢价！吹风机",
                        "onlineStatus": 1,
                        "material": {
                            "shortVItems": [
                                {"id": int(ITEM_A), "title": "高速电吹风"},
                            ],
                        },
                    },
                    {
                        "campaignId": 17103012731,
                        "campaignName": "超级短视频_20261209_100555",
                        "adgroupId": 17019387683,
                        "adgroupName": "第二条视频",
                        "onlineStatus": 1,
                        "material": {
                            "shortVItems": [
                                {"id": int(ITEM_A), "title": "高速电吹风"},
                            ],
                        },
                    },
                ],
            }
        }
        live_rows = collector._parse_shortvideo_adgroups(payload)
        self.assertEqual(len(live_rows), 2)
        self.assertEqual(live_rows[0][2]["campaign_id"], "17103012731")
        self.assertEqual(live_rows[0][2]["item_id"], ITEM_A)
        self.assertEqual(live_rows[0][2]["biz"], "onebpShortVideo")

        daily_rows = collector._parse_shortvideo_adgroups(payload, day=DAY)
        self.assertEqual(len(daily_rows), 1)
        self.assertEqual(daily_rows[0][0], f"report:{DAY}:onebpShortVideo:17103012731:{ITEM_A}")

    def test_historical_backfill_resolves_shortvideo_item_mapping_and_feeds_daily_and_notify(self):
        short_video_report_row = {
            "date": DAY,
            "campaignId": 17103012731,
            "campaignName": "超级短视频_20261209_100555",
            "originalBizCode": "onebpShortVideo",
            "originalSceneName": "超级短视频",
            "promotionId": "277842058603430",
            "subPromotionTypeStr": "SHORT_VIDEO",
            "linkUrl": "https://market.m.taobao.com/app/tb-source-app/video-fullpage/pages/index?id=1339825352909284",
            "promotions": [{
                "promotionId": "1339825352909284",
                "promotionName": "短视频素材",
                "subPromotionTypeStr": "SHORT_VIDEO",
                "linkUrl": "https://market.m.taobao.com/app/tb-source-app/video-fullpage/pages/index?id=1339825352909284",
            }],
        }
        adgroup_payload = {
            "data": {
                "count": 1,
                "list": [{
                    "campaignId": 17103012731,
                    "adgroupId": 17019395608,
                    "adgroupName": "短视频单元",
                    "onlineStatus": 1,
                    "material": {"shortVItems": [{"id": int(ITEM_A), "title": "高速电吹风"}]},
                }],
            }
        }

        def fake_cli(platform, argv, **kwargs):
            if "/report/query.json" in argv:
                return {"data": {"count": 1, "list": [short_video_report_row]}}
            if "/adgroup/horizontal/findPage.json?bizCode=onebpShortVideo" in argv:
                return adgroup_payload
            raise AssertionError(f"Unexpected call: {platform} {argv}")

        with patch.object(collector, "_call_json_cli", side_effect=fake_cli):
            res = collector.backfill_historical_promo_units(self.db, DAY, DAY, shop=SHOP, delay=0)
        self.assertEqual(res["status"], "ok")
        self.assertEqual(res["row_count"], 1)

        collector._save_wh_batch(
            self.conn, SHOP, "sycm.daily_items", DAY, "rank", f"{DAY}T09:00:00+08:00",
            [(ITEM_A, "高速电吹风", {"cateId": "350213"}, {"payAmt": 2000.0, "itmUv": 500.0, "payByrCnt": 10.0})],
            status="matched_count", source_count=1,
        )
        collector._save_wh_batch(
            self.conn, SHOP, "alimama.campaigns", DAY, "15d", f"{DAY}T09:00:00+08:00",
            collector._parse_alimama_daily_campaigns({
                "data": {
                    "count": 1,
                    "list": [{
                        "campaignId": 17103012731,
                        "campaignName": "超级短视频_20261209_100555",
                        "originalBizCode": "onebpShortVideo",
                        "originalSceneName": "超级短视频",
                        "charge": 300.0,
                        "alipayInshopAmt": 600.0,
                        "click": 200,
                        "alipayDirNum": 3,
                        "cartInshopNum": 15,
                        "itemColInshopNum": 4,
                    }],
                }
            }),
            status="matched_count", source_count=1,
        )
        self.conn.commit()

        daily = query.get_watched_daily(self.conn, SHOP, DAY, DAY)
        row = daily["link_daily_board"][0]["rows"][0]
        self.assertEqual(row["ad_channel_status"]["video"], "available")
        self.assertEqual(row["metrics"]["video_spend"], 300.0)
        self.assertEqual(row["metrics"]["video_gmv"], 600.0)
        self.assertEqual(row["metrics"]["video_roi"], 2.0)
        self.assertEqual(row["metrics"]["video_dir_orders"], 3.0)

        paid = calculate_paid_metrics(row["metrics"])
        self.assertEqual(paid["spend"], 300.0)
        self.assertEqual(paid["attributed_gmv"], 600.0)
        self.assertEqual(paid["roi"], 2.0)

        _, subtitle, body, _ = notify.build_daily_summary_message(self.db, DAY, shop=SHOP)
        self.assertIn("短视频", subtitle)
        self.assertIn("视¥300", body)

    def test_hourly_live_includes_video_channel(self):
        slot = f"{DAY}T10:01:00+08:00"
        collector._save_wh_batch(
            self.conn, SHOP, "alimama.promo_units", DAY, slot, slot,
            [(
                f"onebpShortVideo:17019395608:{ITEM_A}",
                "高速电吹风",
                {"item_id": ITEM_A, "campaign_id": "17103012731", "adgroup_id": "17019395608", "biz": "onebpShortVideo"},
                {},
            )],
            status="matched_count", source_count=1,
        )
        collector._save_wh_batch(
            self.conn, SHOP, "sycm.live_item_overview", DAY, slot, slot,
            [(ITEM_A, "高速电吹风", {"item_id": ITEM_A, "observed_at": slot}, {"payAmt": 1000.0, "itmUv": 200.0, "payByrCnt": 5.0})],
            status="matched_count", source_count=1,
        )
        collector._save_wh_batch(
            self.conn, SHOP, "alimama.live_campaigns", DAY, slot, slot,
            collector._parse_alimama_daily_campaigns({
                "data": {
                    "count": 1,
                    "list": [{
                        "campaignId": 17103012731,
                        "campaignName": "超级短视频_20261209_100555",
                        "originalBizCode": "onebpShortVideo",
                        "charge": 120.0,
                        "alipayInshopAmt": 360.0,
                        "click": 100,
                        "alipayDirNum": 2,
                    }],
                }
            }),
            status="matched_count", source_count=1,
        )
        self.conn.commit()

        hourly = query.get_hourly_live(self.conn, SHOP, DAY)
        row = next(r for r in hourly["link_hourly_board"][0]["rows"] if r["hour"] == "10:00")
        self.assertTrue(row["cumulative"]["video_active"])
        self.assertEqual(row["cumulative"]["video_spend"], 120.0)
        self.assertEqual(row["cumulative"]["video_gmv"], 360.0)
        self.assertEqual(row["cumulative"]["video_roi"], 3.0)
        self.assertEqual(row["delta"]["video_spend"], 120.0)


if __name__ == "__main__":
    unittest.main()
