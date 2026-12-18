"""离线 QA：评价查询给「追评」附带的只读主评上下文 ``parent_review``。

被测接口（主控开发中）：``miao.reviews.list_reviews`` 返回的 ``items[]`` 里，
``rate_type == "append"`` 的追评记录会多出一个只读字段::

    parent_review = {"content": ..., "occurred_at": ..., "is_default": bool}

它从**同店、同商品、且 ``parent_feed_id`` 对应的 ``main`` 行**里取（``feed_id`` 对得上），
找不到（没有主评行 / 主评在别的店 / 别的商品）时是 ``None``。主评上下文是只读展示用：
主评是不是在另一页、是不是被隐藏（无媒体默认模板）、是不是被筛选掉、是不是已处理，
都不影响追评拿到上下文；反过来主评上下文**不占名额**（不额外多出一条 item）、
**不改变分页或计数**（counts / by_item / next_cursor 与没有这个字段时一致）。

所有样例都是合成数据：直接往临时 SQLite 里写 ``watched_reviews`` 行（不联网、不调模型）。
本文件自建样例与 helper，不 import 别的 TestCase。
"""
from datetime import datetime, timedelta
from pathlib import Path
import json
import tempfile
import unittest

from miao import reviews, schema
from miao.config import CN
from miao.db import immediate_transaction, read_connection, write_connection

SHOP = "shop-a"
OTHER_SHOP = "shop-b"
BASE = datetime(2026, 1, 1, 12, 0, 0, tzinfo=CN)


def at(seconds):
    """稳定的 sort_at / occurred_at：``_stamp`` 形状（带微秒）。"""
    return reviews._stamp(BASE + timedelta(seconds=seconds))


def media_json(count=1):
    return json.dumps([{"type": "image", "thumbnail_url": f"https://example.invalid/m{i}"}
                       for i in range(count)])


class AppendParentContextTests(unittest.TestCase):
    def setUp(self):
        tmp = self.enterContext(tempfile.TemporaryDirectory())
        self.path = Path(tmp) / "append_context.sqlite"
        with write_connection(self.path) as conn:
            schema.ensure_miao_schema(conn)
            conn.executemany(
                "INSERT INTO watched_items(shop, item_id, enabled, added_at) VALUES (?, ?, 1, ?)",
                [(SHOP, "1001", at(-100000)), (SHOP, "1002", at(-100000)),
                 (OTHER_SHOP, "1001", at(-100000))],
            )

    # ---- helpers ---------------------------------------------------------

    def add(self, feed_id, *, seconds, sentiment="pending", media=0, is_default=0,
            item="1001", rate_type="main", handled=False, review_version=1,
            parent_feed_id=None, content="合成评价", occurred_at=None, shop=SHOP):
        """直插一条 watched_reviews 行（alert_reason 跟 sentiment/media 保持一致）。"""
        has_media = media > 0
        if sentiment == "non_positive":
            alert_reason = "media_and_non_positive" if has_media else "non_positive"
        elif has_media:
            alert_reason = "media"
        else:
            alert_reason = None
        stamp = at(seconds)
        occurred = at(occurred_at) if occurred_at is not None else None
        with write_connection(self.path) as conn, immediate_transaction(conn):
            conn.execute("""
                INSERT INTO watched_reviews(shop, feed_id, rate_type, item_id, labels_json, media_json,
                    content, first_seen_at, last_seen_at, sort_at, sentiment, alert_reason,
                    review_version, is_default, handled_at, parent_feed_id, occurred_at)
                VALUES (?, ?, ?, ?, '[]', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, (shop, feed_id, rate_type, item, media_json(media) if has_media else "[]", content,
                  stamp, stamp, stamp, sentiment, alert_reason, review_version, is_default,
                  stamp if handled else None, parent_feed_id, occurred))

    def add_main(self, feed_id, *, seconds, **kwargs):
        """插一条主评（rate_type=main，parent_feed_id 恒为 None）。"""
        kwargs.setdefault("occurred_at", seconds)
        return self.add(feed_id, seconds=seconds, rate_type="main", parent_feed_id=None, **kwargs)

    def add_append(self, feed_id, *, parent_feed_id, seconds, **kwargs):
        """插一条追评（rate_type=append，parent_feed_id 指向主评 feed_id）。"""
        kwargs.setdefault("occurred_at", seconds)
        return self.add(feed_id, seconds=seconds, rate_type="append",
                        parent_feed_id=parent_feed_id, **kwargs)

    def list(self, **args):
        """调用 list_reviews（列表值参数，跟 server.parse_qs 的形状一致）。"""
        params = {"shop": [SHOP]}
        params.update({key: [str(value)] for key, value in args.items()})
        return reviews.list_reviews(self.path, params)

    def walk(self, limit=2, **args):
        """按 next_cursor 翻完所有页，返回 (feed_id 顺序, 每页 items, 页数)。"""
        pages_items, ids = [], []
        page = self.list(limit=limit, **args)
        while True:
            pages_items.append(page["items"])
            ids.extend(item["feed_id"] for item in page["items"])
            if not page["next_cursor"]:
                return ids, pages_items, len(pages_items)
            page = self.list(limit=limit, cursor=page["next_cursor"], **args)

    def by_key(self, page):
        """(feed_id, rate_type) -> item，主追同 ID 时也能分清。"""
        return {(item["feed_id"], item["rate_type"]): item for item in page["items"]}

    # ---- 基本：追评附上 parent_review，主评没有这个字段 ---------------------

    def test_append_gets_parent_review_from_matching_main(self):
        self.add_main("m1", seconds=-500, content="物流很快，包装完好")
        self.add_append("a1", parent_feed_id="m1", seconds=-10, content="追加：用了一周很好")
        page = self.list(filter="all", limit=50)
        items = self.by_key(page)
        append_item = items[("a1", "append")]
        self.assertIn("parent_review", append_item)
        self.assertEqual(append_item["parent_review"], {
            "content": "物流很快，包装完好",
            "occurred_at": at(-500),
            "is_default": False,
        })
        # 主评本身不是追评：不带主评上下文（字段缺省或为空都接受）。
        main_item = items[("m1", "main")]
        self.assertIsNone(main_item.get("parent_review"))

    def test_parent_review_is_exactly_content_occurred_at_is_default(self):
        self.add_main("m1", seconds=-400, content="主评正文", is_default=0)
        self.add_append("a1", parent_feed_id="m1", seconds=-10, content="追评正文")
        append_item = self.by_key(self.list(filter="all", limit=50))[("a1", "append")]
        self.assertEqual(set(append_item["parent_review"]), {"content", "occurred_at", "is_default"})

    def test_append_without_any_main_row_gets_null_parent_review(self):
        # parent_feed_id 指向一条不存在的主评：context 为空（None），但键仍在。
        self.add_append("a1", parent_feed_id="ghost-main", seconds=-10)
        append_item = self.by_key(self.list(filter="all", limit=50))[("a1", "append")]
        self.assertIn("parent_review", append_item)
        self.assertIsNone(append_item["parent_review"])

    def test_append_with_null_parent_feed_id_gets_null_parent_review(self):
        self.add_append("a1", parent_feed_id=None, seconds=-10)
        append_item = self.by_key(self.list(filter="all", limit=50))[("a1", "append")]
        self.assertIsNone(append_item["parent_review"])

    # ---- 主追同 ID：主评和追评 feed_id 相同（官网代用键形态）-----------------

    def test_same_feed_id_main_and_append_still_resolves_parent_review(self):
        # 主评与追评共用同一个 feed_id（主键是 shop+feed_id+rate_type），追评的
        # parent_feed_id 也等于这个 ID —— 只能靠 rate_type='main' 才选对主评行。
        self.add_main("same", seconds=-300, content="同 ID 的主评")
        self.add_append("same", parent_feed_id="same", seconds=-10, content="同 ID 的追评")
        page = self.list(filter="all", limit=50)
        items = self.by_key(page)
        self.assertEqual(len(page["items"]), 2)
        append_item = items[("same", "append")]
        self.assertEqual(append_item["parent_review"]["content"], "同 ID 的主评")
        self.assertEqual(append_item["parent_review"]["occurred_at"], at(-300))
        self.assertFalse(append_item["parent_review"]["is_default"])
        # 同 ID 的主评行本身不带 parent_review。
        self.assertIsNone(items[("same", "main")].get("parent_review"))

    def test_same_feed_id_append_does_not_use_its_own_row_as_parent(self):
        # 只有一条 append（feed_id == parent_feed_id）而没有 main：不能把追评自己当主评。
        self.add_append("loop", parent_feed_id="loop", seconds=-10, content="只有追评")
        append_item = self.by_key(self.list(filter="all", limit=50))[("loop", "append")]
        self.assertIsNone(append_item["parent_review"])

    # ---- 负面筛选：主评被筛掉也要给追评上下文 -------------------------------

    def test_negative_filter_append_still_gets_parent_review_even_if_main_filtered_out(self):
        # 主评是 positive（不在 negative 筛选里），追评是 non_positive（在）。
        self.add_main("m-pos", seconds=-500, sentiment="positive", content="主评：好评")
        self.add_append("a-neg", parent_feed_id="m-pos", seconds=-10,
                        sentiment="non_positive", content="追评：后来坏了")
        page = self.list(filter="negative", limit=50)
        self.assertEqual([(i["feed_id"], i["rate_type"]) for i in page["items"]],
                         [("a-neg", "append")])
        append_item = page["items"][0]
        self.assertEqual(append_item["parent_review"]["content"], "主评：好评")
        self.assertEqual(append_item["parent_review"]["occurred_at"], at(-500))
        self.assertFalse(append_item["parent_review"]["is_default"])

    def test_negative_filter_parent_main_itself_negative_not_duplicated(self):
        # 主评和追评都非正面：negative 列表里两条都在，追评仍只引用主评上下文。
        self.add_main("m-neg", seconds=-400, sentiment="non_positive", content="主评：差评")
        self.add_append("a-neg", parent_feed_id="m-neg", seconds=-10,
                        sentiment="non_positive", content="追评：更差")
        page = self.list(filter="negative", limit=50)
        items = self.by_key(page)
        self.assertEqual(set(items), {("m-neg", "main"), ("a-neg", "append")})
        self.assertEqual(items[("a-neg", "append")]["parent_review"]["content"], "主评：差评")
        self.assertIsNone(items[("m-neg", "main")].get("parent_review"))

    # ---- 默认主评 / 已处理主评：只读上下文照给 -------------------------------

    def test_hidden_default_main_still_supplies_parent_review_with_is_default_true(self):
        # 无媒体默认模板主评默认被隐藏（hide_default=1），但追评的上下文仍能取到它。
        self.add_main("m-def", seconds=-500, sentiment="empty", is_default=1,
                      content="该用户未填写评价内容")
        self.add_append("a1", parent_feed_id="m-def", seconds=-10, content="追评：说点真话")
        page = self.list(filter="all", limit=50)  # 默认 hide_default=1
        items = self.by_key(page)
        self.assertNotIn(("m-def", "main"), items, "隐藏的默认主评不该出现在列表里")
        append_item = items[("a1", "append")]
        self.assertEqual(append_item["parent_review"], {
            "content": "该用户未填写评价内容",
            "occurred_at": at(-500),
            "is_default": True,
        })
        # 隐藏主评仍单列在 unhandled_default；追评自己算待识别，上下文不占名额。
        self.assertEqual(len(page["items"]), 1)
        self.assertEqual(page["counts"]["unhandled_default"], 1)
        self.assertEqual(page["counts"]["unhandled_pending"], 1)
        self.assertEqual(page["counts"]["unhandled_actionable"], 1)
        self.assertEqual(page["counts"]["by_item"]["1001"]["unhandled_default"], 1)
        # hide_default=0 时主评自己被列出来了，但仍然没有 parent_review（不是追评）。
        shown = self.by_key(self.list(filter="all", hide_default=0, limit=50))
        self.assertIn(("m-def", "main"), shown)
        self.assertIsNone(shown[("m-def", "main")].get("parent_review"))
        self.assertEqual(shown[("a1", "append")]["parent_review"]["is_default"], True)

    def test_handled_main_still_supplies_parent_review(self):
        # 主评已处理（handled_at 有值，不在 unhandled 列表里），追评照样拿到上下文。
        self.add_main("m-done", seconds=-500, sentiment="positive", handled=True,
                      content="已处理的主评")
        self.add_append("a1", parent_feed_id="m-done", seconds=-10, content="追评")
        page = self.list(filter="all", limit=50)  # handled 默认 unhandled
        items = self.by_key(page)
        self.assertNotIn(("m-done", "main"), items, "已处理主评不在 unhandled 列表")
        self.assertEqual(items[("a1", "append")]["parent_review"]["content"], "已处理的主评")
        # handled=all 时主评自己出现，但没有 parent_review；追评上下文不变。
        all_items = self.by_key(self.list(filter="all", handled="all", limit=50))
        self.assertIn(("m-done", "main"), all_items)
        self.assertIsNone(all_items[("m-done", "main")].get("parent_review"))
        self.assertEqual(all_items[("a1", "append")]["parent_review"]["content"], "已处理的主评")

    def test_default_main_with_media_visible_still_supplies_parent_review(self):
        # 带图的默认主评不被隐藏（仍在待复核），追评上下文同样取到 is_default=True。
        self.add_main("m-def-media", seconds=-500, sentiment="pending", media=1, is_default=1,
                      content="该用户未填写评价内容")
        self.add_append("a1", parent_feed_id="m-def-media", seconds=-10, content="追评")
        items = self.by_key(self.list(filter="all", limit=50))
        self.assertIn(("m-def-media", "main"), items)
        self.assertTrue(items[("a1", "append")]["parent_review"]["is_default"])

    # ---- 跨页游标：主评在另一页也照样拿到上下文 ------------------------------

    def test_parent_on_another_page_still_resolves_and_paging_is_unchanged(self):
        # 老主评排在很后面（会落到第 2 页），新追评在前面第一页。
        self.add_main("m-old", seconds=-900, content="跨页主评")
        for i in range(3):
            self.add_append(f"a{i}", parent_feed_id="m-old", seconds=-50 + i, content=f"追评{i}")
        page1 = self.list(filter="all", limit=2)
        self.assertEqual([i["feed_id"] for i in page1["items"]], ["a2", "a1"])
        for item in page1["items"]:
            self.assertEqual(item["parent_review"]["content"], "跨页主评")
            self.assertEqual(item["parent_review"]["occurred_at"], at(-900))
        self.assertIsNotNone(page1["next_cursor"])
        page2 = self.list(filter="all", limit=2, cursor=page1["next_cursor"])
        self.assertEqual([i["feed_id"] for i in page2["items"]], ["a0", "m-old"])
        self.assertEqual(page2["items"][0]["parent_review"]["content"], "跨页主评")
        # 主评在第二页：不带 parent_review。
        self.assertIsNone(page2["items"][1].get("parent_review"))
        self.assertIsNone(page2["next_cursor"])

    def test_walk_with_cursor_keeps_parent_context_on_every_append(self):
        self.add_main("m-old", seconds=-900, content="跨页主评")
        self.add_append("a1", parent_feed_id="m-old", seconds=-40, content="追评1")
        self.add_append("a2", parent_feed_id="m-old", seconds=-30, content="追评2")
        self.add_append("a3", parent_feed_id="m-old", seconds=-20, content="追评3")
        ids, pages, page_count = self.walk(limit=1, filter="all")
        self.assertEqual(ids, ["a3", "a2", "a1", "m-old"])
        self.assertEqual(page_count, 4)
        for items in pages[:3]:  # 前 3 页各是一条追评
            self.assertEqual(items[0]["parent_review"]["content"], "跨页主评")
        self.assertIsNone(pages[3][0].get("parent_review"))

    # ---- 异店 / 异商品隔离：不能借到别的店 / 别的主评 -----------------------

    def test_main_in_other_shop_is_not_used_as_parent(self):
        # 同 feed_id 的 main 在别的店：本店的追评拿不到上下文。
        self.add_main("m1", seconds=-500, content="别店主评", shop=OTHER_SHOP)
        self.add_append("a1", parent_feed_id="m1", seconds=-10, content="本店追评")
        append_item = self.by_key(self.list(filter="all", limit=50))[("a1", "append")]
        self.assertIsNone(append_item["parent_review"])

    def test_main_on_other_item_is_not_used_as_parent(self):
        # 同店同 feed_id 的 main 但挂在别的商品（1002）：1001 的追评拿不到上下文。
        self.add_main("m1", seconds=-500, content="别商品主评", item="1002")
        self.add_append("a1", parent_feed_id="m1", seconds=-10, content="1001 的追评", item="1001")
        append_item = self.by_key(self.list(filter="all", limit=50))[("a1", "append")]
        self.assertIsNone(append_item["parent_review"])

    def test_correct_main_wins_when_duplicates_exist_elsewhere(self):
        # 别店也有同名 main（m1）：不能用它。本店同商品才是父主评（本店同商品同 feed_id
        # 只能有一条 main，这是主键约束；异商品用不同 feed_id 验证不会被误当父主评）。
        self.add_main("m1", seconds=-800, content="别店 m1", shop=OTHER_SHOP)
        self.add_main("m-other-item", seconds=-700, content="别商品另一主评", item="1002")
        self.add_main("m1", seconds=-600, content="本商品 m1", item="1001")
        self.add_append("a1", parent_feed_id="m1", seconds=-10, content="追评", item="1001")
        append_item = self.by_key(self.list(filter="all", limit=50))[("a1", "append")]
        self.assertEqual(append_item["parent_review"]["content"], "本商品 m1")

    # ---- 只读、不占名额、不改变分页或计数 ------------------------------------

    def test_parent_context_does_not_add_items_or_change_counts_or_cursor(self):
        # 主评 + 追评：只返回追评时（negative 筛选），item 数 / counts / cursor 都只看追评。
        self.add_main("m-pos", seconds=-500, sentiment="positive", content="主评")
        self.add_append("a-neg-1", parent_feed_id="m-pos", seconds=-30,
                        sentiment="non_positive", content="追评1")
        self.add_append("a-neg-2", parent_feed_id="m-pos", seconds=-20,
                        sentiment="non_positive", content="追评2")
        page = self.list(filter="negative", limit=1)
        # 一页只有 1 条追评，主评上下文不占名额。
        self.assertEqual(len(page["items"]), 1)
        self.assertEqual(page["items"][0]["feed_id"], "a-neg-2")
        self.assertEqual(page["items"][0]["parent_review"]["content"], "主评")
        self.assertIsNotNone(page["next_cursor"])
        # 翻到第二页仍是 1 条追评，主评不会冒出来。
        page2 = self.list(filter="negative", limit=1, cursor=page["next_cursor"])
        self.assertEqual([i["feed_id"] for i in page2["items"]], ["a-neg-1"])
        self.assertIsNone(page2["next_cursor"])
        # counts 只算可见的 non_positive（两条追评），不含主评。
        self.assertEqual(page["counts"]["unhandled_non_positive"], 2)
        self.assertEqual(page["counts"]["unhandled_actionable"], 2)
        self.assertEqual(page["counts"]["by_item"]["1001"]["unhandled_non_positive"], 2)

    def test_counts_are_identical_with_and_without_parent_context(self):
        # 同样数据，带主评与不挂 parent_feed_id 时 counts 应该一样（上下文不改变计数）。
        self.add_main("m1", seconds=-500, sentiment="non_positive", content="主评")
        self.add_append("a1", parent_feed_id="m1", seconds=-30, sentiment="non_positive",
                        content="追评")
        with_parent = self.list(filter="negative", limit=50)["counts"]
        self.add_append("a2", parent_feed_id=None, seconds=-20, sentiment="non_positive",
                        content="无父追评")
        without_parent = self.list(filter="negative", limit=50)["counts"]
        # 新增了一条追评，非正面计数 +1；by_item 也一样，且与主评上下文无关。
        self.assertEqual(with_parent["unhandled_non_positive"], 2)
        self.assertEqual(without_parent["unhandled_non_positive"], 3)
        self.assertEqual(without_parent["by_item"]["1001"]["unhandled_non_positive"], 3)

    def test_append_parent_context_is_read_only_does_not_mutate_rows(self):
        self.add_main("m1", seconds=-500, content="主评只读")
        self.add_append("a1", parent_feed_id="m1", seconds=-10, content="追评")
        before = self._sql(
            "SELECT feed_id, rate_type, handled_at, review_version, content FROM watched_reviews "
            "ORDER BY feed_id, rate_type")
        self.list(filter="all", limit=50)
        self.list(filter="actionable", limit=50)
        after = self._sql(
            "SELECT feed_id, rate_type, handled_at, review_version, content FROM watched_reviews "
            "ORDER BY feed_id, rate_type")
        self.assertEqual(before, after)
        # 主评并没有被追评的查询「顺带」处理掉。
        handled = self._sql("SELECT COUNT(*) FROM watched_reviews WHERE handled_at IS NOT NULL")
        self.assertEqual(handled[0][0], 0)

    def test_actionable_filter_append_context_and_tier_order_unchanged(self):
        # actionable 的三级优先序不因 parent_review 变化：非正面追评在前，主评按自己的情绪排。
        self.add_main("m-pos-media", seconds=-500, sentiment="positive", media=1, content="带图主评")
        self.add_append("a-neg", parent_feed_id="m-pos-media", seconds=-30,
                        sentiment="non_positive", content="非正面追评")
        page = self.list(filter="actionable", limit=50)
        ids = [(i["feed_id"], i["rate_type"]) for i in page["items"]]
        self.assertEqual(ids, [("a-neg", "append"), ("m-pos-media", "main")])
        self.assertEqual(page["items"][0]["parent_review"]["content"], "带图主评")
        self.assertIsNone(page["items"][1].get("parent_review"))

    # ---- 小工具 ------------------------------------------------------------

    def _sql(self, query, params=()):
        with read_connection(self.path) as conn:
            return conn.execute(query, params).fetchall()


if __name__ == "__main__":
    unittest.main()
