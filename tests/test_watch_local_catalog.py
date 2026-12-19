"""本地可信主档离线关注：同店精确匹配、跨店隔离与租户边界。"""
import http.client
import json
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import threading
import unittest
from unittest.mock import patch

from miao import auth, collector, db, schema, server

SHOP = "测试店"
OTHER_SHOP = "其他店"
ITEM = "300000000001"
OTHER_ITEM = "300000000002"
DAY = "2026-11-26"
SNAPSHOT = f"{DAY}T15:00:00+08:00"


class WatchLocalCatalogTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.db_path = Path(tmp.name) / "miao.sqlite3"
        with db.write_connection(self.db_path) as conn:
            schema.ensure_miao_schema(conn)

    def seed_catalog(self, shop, items, *, status="matched_count", scope=SNAPSHOT):
        with db.write_connection(self.db_path) as conn:
            conn.execute(
                "INSERT OR REPLACE INTO warehouse_batch"
                "(shop, dataset, report_date, observed_at, scope, row_count, source_count, status, note)"
                " VALUES (?, 'qn.item_catalog', ?, ?, ?, ?, ?, ?, '')",
                (shop, DAY, scope, scope, len(items), len(items), status),
            )
            conn.executemany(
                "INSERT OR REPLACE INTO warehouse_row"
                "(shop, dataset, report_date, scope, entity_id, title, attrs)"
                " VALUES (?, 'qn.item_catalog', ?, ?, ?, ?, ?)",
                (
                    (shop, DAY, scope, iid, title, '{"state":"出售中"}')
                    for iid, title in items.items()
                ),
            )

    def watched_rows(self, shop=SHOP):
        with db.read_connection(self.db_path, row_factory=sqlite3.Row) as conn:
            return [
                dict(row) for row in conn.execute(
                    "SELECT shop, item_id, alias, title, pict_url, enabled"
                    " FROM watched_items WHERE shop = ? ORDER BY item_id",
                    (shop,),
                )
            ]

    def test_explicit_shop_uses_same_shop_local_catalog_without_bridge(self):
        self.seed_catalog(SHOP, {ITEM: "本地主档商品"})
        with patch.object(collector, "_verify_item_via_sycm",
                          side_effect=AssertionError("不应调用在线商品校验")) as verify, \
                patch.object(auth, "_live_list", side_effect=AssertionError("不应访问浏览器账号")):
            rec = collector.watch_add(self.db_path, SHOP, ITEM, " 本地备注 ")

        verify.assert_not_called()
        self.assertEqual(rec["shop"], SHOP)
        self.assertEqual(rec["item_id"], ITEM)
        self.assertEqual(rec["title"], "本地主档商品")
        self.assertEqual(rec["alias"], "本地备注")
        self.assertEqual(rec["pict_url"], "")
        self.assertEqual(rec["verified_by"], "local_catalog")
        self.assertEqual(self.watched_rows(), [{
            "shop": SHOP,
            "item_id": ITEM,
            "alias": "本地备注",
            "title": "本地主档商品",
            "pict_url": "",
            "enabled": 1,
        }])

    def test_same_item_uses_only_the_explicit_shop_catalog_title(self):
        self.seed_catalog(SHOP, {ITEM: "本店标题"})
        self.seed_catalog(OTHER_SHOP, {ITEM: "其他店标题", OTHER_ITEM: "其他店另一商品"})
        auth.save_auth_config(self.db_path, {"mode": "extension", "shop": SHOP, "shop_uid": "12345"})
        with patch.object(collector, "_verify_item_via_sycm",
                          side_effect=AssertionError("同店命中不应调用在线校验")) as verify:
            rec = collector.watch_add(self.db_path, SHOP, ITEM)
        verify.assert_not_called()
        self.assertEqual(rec["title"], "本店标题")
        self.assertEqual(self.watched_rows()[0]["title"], "本店标题")

    def test_other_shop_catalog_row_does_not_authorize_offline_add(self):
        self.seed_catalog(OTHER_SHOP, {ITEM: "其他店商品"})
        auth.save_auth_config(self.db_path, {"mode": "extension", "shop": SHOP, "shop_uid": "12345"})
        with patch.object(collector, "_verify_item_via_sycm", return_value=None) as verify:
            with self.assertRaisesRegex(ValueError, "未在当前生意参谋登录店铺找到商品"):
                collector.watch_add(self.db_path, SHOP, ITEM)
        verify.assert_called_once_with(self.db_path.resolve(), ITEM)
        self.assertEqual(self.watched_rows(), [])

        with patch.object(collector, "_verify_item_via_sycm", return_value={
            "item_id": ITEM, "title": "在线核验标题", "pict_url": "https://img.example/item.jpg",
            "price": 1, "stock": 1,
        }) as verify:
            rec = collector.watch_add(self.db_path, SHOP, ITEM)
        verify.assert_called_once_with(self.db_path.resolve(), ITEM)
        self.assertEqual(rec["title"], "在线核验标题")
        self.assertEqual(rec["pict_url"], "https://img.example/item.jpg")
        self.assertEqual(rec["verified_by"], "sycm_live_api")

    def test_tenant_binding_is_not_bypassed_by_local_catalog(self):
        self.seed_catalog(SHOP, {ITEM: "本店标题"})
        self.seed_catalog(OTHER_SHOP, {ITEM: "其他店标题"})
        auth.save_auth_config(
            self.db_path, {"mode": "extension", "shop": OTHER_SHOP, "shop_uid": "12345"},
        )
        with patch.object(collector, "_verify_item_via_sycm",
                          side_effect=AssertionError("租户不符时不应在线校验")) as verify:
            with self.assertRaisesRegex(collector.CollectionError, "请求店铺与已绑定账号不符"):
                collector.watch_add(self.db_path, SHOP, ITEM)
        verify.assert_not_called()
        self.assertEqual(self.watched_rows(), [])

        # 未绑定账号且本地存在多店时，仍保留原有店铺边界，不能凭本地主档绕过。
        auth.save_auth_config(self.db_path, {"mode": "extension", "shop": "", "shop_uid": ""})
        with patch.object(collector, "_verify_item_via_sycm",
                          side_effect=AssertionError("多店未绑定不应进入在线校验")) as verify:
            with self.assertRaisesRegex(collector.CollectionError, "请先配置当前账号绑定的 shop 和 shop_uid"):
                collector.watch_add(self.db_path, SHOP, ITEM)
        verify.assert_not_called()
        self.assertEqual(self.watched_rows(), [])

    def test_missing_or_untrusted_catalog_falls_back_to_online_verification(self):
        self.seed_catalog(SHOP, {ITEM: "旧标题"}, status="error")
        with patch.object(collector, "_verify_item_via_sycm", return_value={
            "item_id": ITEM, "title": "在线标题", "pict_url": "https://img.example/item.jpg",
            "price": 1, "stock": 1,
        }) as verify:
            rec = collector.watch_add(self.db_path, SHOP, ITEM)
        verify.assert_called_once_with(self.db_path.resolve(), ITEM)
        self.assertEqual(rec["title"], "在线标题")
        self.assertEqual(rec["verified_by"], "sycm_live_api")

    def test_verify_live_false_behavior_is_unchanged(self):
        self.seed_catalog(SHOP, {ITEM: "本地主档商品"})
        with patch.object(collector, "_verify_item_via_sycm",
                          side_effect=AssertionError("verify_live=False 不应调用在线校验")) as verify:
            rec = collector.watch_add(self.db_path, SHOP, ITEM, verify_live=False)
        verify.assert_not_called()
        self.assertEqual(rec["title"], "本地主档商品")
        self.assertEqual(rec["verified_by"], "local_catalog")

        with patch.object(collector, "_verify_item_via_sycm",
                          side_effect=AssertionError("未知商品不应调用在线校验")):
            with self.assertRaisesRegex(ValueError, "本地商品主档中未找到商品 ID"):
                collector.watch_add(self.db_path, SHOP, "999999999999", verify_live=False)

    def test_shop_not_explicitly_passed_keeps_existing_online_path(self):
        self.seed_catalog(SHOP, {ITEM: "本地主档商品"})
        with patch.object(collector, "_verify_item_via_sycm", return_value=None) as verify:
            rec = collector.watch_add(self.db_path, None, ITEM)
        verify.assert_called_once_with(self.db_path.resolve(), ITEM)
        self.assertEqual(rec["shop"], SHOP)
        self.assertEqual(rec["title"], "本地主档商品")
        self.assertEqual(rec["verified_by"], "local_catalog")

    def test_http_watched_add_works_offline_for_local_catalog_item(self):
        self.seed_catalog(SHOP, {ITEM: "本地主档商品"})
        srv = server.ThreadingHTTPServer(("127.0.0.1", 0), server.make_handler(self.db_path))
        self.addCleanup(srv.server_close)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.addCleanup(srv.shutdown)
        client = http.client.HTTPConnection(*srv.server_address, timeout=5)
        self.addCleanup(client.close)

        with patch.object(collector, "_verify_item_via_sycm",
                          side_effect=AssertionError("HTTP 离线关注不应调用在线校验")) as verify:
            client.request(
                "POST",
                "/api/watched",
                json.dumps({"action": "add", "shop": SHOP, "item_id": ITEM, "alias": "网页备注"}),
                {"Content-Type": "application/json"},
            )
            response = client.getresponse()
            data = json.loads(response.read())

        self.assertEqual(response.status, 200)
        verify.assert_not_called()
        self.assertEqual(data["added"]["shop"], SHOP)
        self.assertEqual(data["added"]["title"], "本地主档商品")
        self.assertEqual(data["added"]["verified_by"], "local_catalog")
        self.assertEqual([item["item_id"] for item in data["items"]], [ITEM])
        self.assertEqual(data["items"][0]["title"], "本地主档商品")


if __name__ == "__main__":
    unittest.main()
