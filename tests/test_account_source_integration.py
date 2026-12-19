"""Exercise the real registry, dispatcher, collector and warehouse with fake bridges."""
from unittest.mock import patch

from miao import account_sources, auth, collector, competitors, login_recovery, server
from miao.db import read_connection
from miao.task_queue import get_queue
from tests.test_competitors import CompetitorBase, ITEM, RAW
from tests.test_task_queue import InlineThread


class AccountSourceIntegration(CompetitorBase):
    def test_two_stores_and_buyer_through_dispatch_and_storage(self):
        queue = get_queue(self.path)
        stores = {"bridge.a": ("甲店", "101", "102", "111"),
                  "bridge.b": ("乙店", "201", "202", "222")}
        reads = []

        def live(env):
            instance = env["TB_BROWSER"]
            shop, _, operator, _ = stores[instance]
            return {"browser_binding": instance,
                    "current": {"loggedIn": True, "uid": operator, "nick": shop + ":运营"}}

        def profile(env):
            shop, uid, _, _ = stores[env["TB_BROWSER"]]
            return {"runAsShopTitle": shop, "mainUserId": uid, "loginUserName": shop + ":运营"}

        def api(platform, args, env, **kwargs):
            instance = env["TB_BROWSER"]
            shop, _, _, item = stores[instance]
            self.assertEqual(platform, "sycm")
            self.assertNotIn("TB_ACCOUNT", env)
            if args[1] == "/cc/common/item/search.json":
                self.assertIn("keyword=" + item, args)
                return {"code": 0, "data": [{"itemId": item, "title": shop + "商品"}]}
            self.assertIn("itemId=" + item, args)
            reads.append((instance, item))
            return {"code": 0, "data": {"data": {"payAmt": 50}}}

        self.enterContext(patch.object(auth, "_live_list", side_effect=live))
        self.enterContext(patch.object(auth, "_fetch_personal_view", side_effect=profile))
        self.enterContext(patch.object(collector, "_run_json_cli", side_effect=api))
        self.enterContext(patch.object(collector, "interruptible_wait"))
        self.enterContext(patch("miao.task_queue.threading.Thread", InlineThread))
        self.enterContext(patch("miao.notify.notify_hourly_sync_result"))
        for instance, (shop, uid, _, item) in stores.items():
            account_sources.save_source(self.path, dict(action="bind", shop=shop, shop_uid=uid,
                                                        instance_id=instance, expected_version=0))
            collector.watch_add(self.path, shop, item)
        self.save({"url": RAW, "enabled": True, "interval_minutes": 15})
        self.configure("buyer-1")
        collector.save_sync_job(self.path, {"job_id": "check_stores", "name": "分店采集",
                                            "capabilities": ["sycm.item_overview"], "target_mode": "watched"})
        with patch.object(login_recovery, "status",
                          return_value={"paused": True, "shop": "甲店", "enabled": True, "reason": "login"}):
            for shop in ("甲店", "乙店"):
                server._trigger_async_sync(self.path, "check_stores", shop=shop, queue_mode=True)
            competitors.submit_fetch(queue, self.service, ITEM)
            self.assertEqual([t.spec.shop for t in queue.waiting], ["甲店"])
            self.assertEqual(len(self.snapshot_rows()), 1)
            self.assertEqual(reads, [("bridge.b", "222")])
        queue.pump()
        self.assertEqual(reads, [("bridge.b", "222"), ("bridge.a", "111")])
        with read_connection(self.path) as conn:
            rows = conn.execute("SELECT shop, entity_id FROM warehouse_row "
                                "WHERE dataset='sycm.live_item_overview' ORDER BY entity_id").fetchall()
        self.assertEqual(rows, [("甲店", "111"), ("乙店", "222")])
