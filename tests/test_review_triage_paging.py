"""离线 QA：评价列表的服务端分页 / 筛选 / 计数 / 游标 / 批量通过范围。

所有样例都是合成数据：直接往临时 SQLite 里写 watched_reviews 行（不联网、不调模型），
验证的是 ``miao.reviews.list_reviews`` / ``handle_all`` / ``_review_counts`` 的口径：

* ``actionable``（待处理）在 SQL LIMIT 之前全局排「非正面 → 待复核 → 待识别」，组内最新优先，
  跨页仍是同一个顺序：老的、非正面的评价不会被更新媒体/待识别记录挤出第一屏；
* ``negative``（所有非正面）是独立分页，与别的情绪无关；
* ``media_review`` 是「有媒体且不是非正面」（正面 / 无有效文字 / 待 AI 都算待复核），
  带图非正面归非正面，不混进待复核；
* ``pending`` 是所有待识别（含带图/视频）；``all`` 是全部最新；旧 ``media`` / ``media_append`` 仍支持；
* ``hide_default`` 默认 1：只有「无媒体的平台默认模板」被隐藏（不进列表、不进计数、不算待处理），
  带图/视频的默认文案仍留在待复核；隐藏了多少单独记在 ``unhandled_default``；
  ``hide_default=0`` 才在「全部最新」里看得到它们；
* 游标绑定筛选 / 排序档位 / 商品维度 / 是否隐藏默认：换任何一项都解不出来（400）；
* ``handle_all`` 用新 filter 时只认「可见且可操作」的键，仍保护 review_version。
"""
from datetime import datetime, timedelta
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer
import json
from pathlib import Path
import tempfile
import threading
import unittest
from urllib.parse import urlencode

from miao import reviews, schema, server
from miao.config import CN
from miao.db import immediate_transaction, read_connection, write_connection

SHOP = "shop-a"
BASE = datetime(2026, 1, 1, 12, 0, 0, tzinfo=CN)


def at(seconds):
    """稳定的 sort_at：``_stamp`` 形状（带微秒），游标校验要求 ``_source_time`` 能原样还原。"""
    return reviews._stamp(BASE + timedelta(seconds=seconds))


def media_json(count=1):
    return json.dumps([{"type": "image", "thumbnail_url": f"https://example.invalid/m{i}"}
                       for i in range(count)])


class TriagePagingTests(unittest.TestCase):
    def setUp(self):
        tmp = self.enterContext(tempfile.TemporaryDirectory())
        self.path = Path(tmp) / "triage.sqlite"
        with write_connection(self.path) as conn:
            schema.ensure_miao_schema(conn)
            conn.executemany(
                "INSERT INTO watched_items(shop, item_id, enabled, added_at) VALUES (?, ?, 1, ?)",
                [(SHOP, "1001", at(-100000)), (SHOP, "1002", at(-100000)), (SHOP, "1003", at(-100000))],
            )

    # ---- helpers ---------------------------------------------------------

    def add(self, feed_id, *, seconds, sentiment="pending", media=0, is_default=0,
            item="1001", rate_type="main", handled=False, review_version=1):
        """直插一条 watched_reviews 行（alert_reason 跟 sentiment/media 保持一致）。"""
        has_media = media > 0
        if sentiment == "non_positive":
            alert_reason = "media_and_non_positive" if has_media else "non_positive"
        elif has_media:
            alert_reason = "media"
        else:
            alert_reason = None
        stamp = at(seconds)
        with write_connection(self.path) as conn, immediate_transaction(conn):
            conn.execute("""
                INSERT INTO watched_reviews(shop, feed_id, rate_type, item_id, labels_json, media_json,
                    content, first_seen_at, last_seen_at, sort_at, sentiment, alert_reason,
                    review_version, is_default, handled_at)
                VALUES (?, ?, ?, ?, '[]', ?, '合成评价', ?, ?, ?, ?, ?, ?, ?, ?)
            """, (SHOP, feed_id, rate_type, item, media_json(media) if has_media else "[]",
                  stamp, stamp, stamp, sentiment, alert_reason, review_version, is_default,
                  stamp if handled else None))

    def list(self, **args):
        """调用 list_reviews（列表值参数，跟 server.parse_qs 的形状一致）。"""
        params = {"shop": [SHOP]}
        params.update({key: [str(value)] for key, value in args.items()})
        return reviews.list_reviews(self.path, params)

    def walk(self, limit=2, **args):
        """按 next_cursor 翻完所有页，返回 (feed_id 顺序, 页数, 游标链)。"""
        ids, cursors, pages = [], [], self.list(limit=limit, **args)
        while True:
            ids.extend(item["feed_id"] for item in pages["items"])
            cursors.append(pages["next_cursor"])
            if not pages["next_cursor"]:
                return ids, len(cursors), cursors
            pages = self.list(limit=limit, cursor=pages["next_cursor"], **args)

    def keys_for(self, feed_id, *, rate_type="main", review_version=1):
        return {"feed_id": feed_id, "rate_type": rate_type, "review_version": review_version}

    def handle_all(self, view_filter, keys, **extra):
        body = {"shop": SHOP, "filter": view_filter, "keys": keys, **extra}
        return reviews.handle_all(self.path, body)

    # ---- actionable：全局三级优先，跨页稳定 --------------------------------

    def seed_mixed(self):
        """老的 3 条非正面 + 4 条更新的待复核（媒体） + 3 条更新的待识别。"""
        self.add("np-old-1", seconds=-900, sentiment="non_positive")
        self.add("np-old-2", seconds=-800, sentiment="non_positive")
        self.add("np-old-3", seconds=-700, sentiment="non_positive")
        for i, feed in enumerate(["mr-1", "mr-2", "mr-3", "mr-4"]):
            self.add(feed, seconds=-600 + i, sentiment="positive", media=1)
        for i, feed in enumerate(["pd-1", "pd-2", "pd-3"]):
            self.add(feed, seconds=-500 + i, sentiment="pending")

    def test_actionable_puts_non_positive_first_across_every_page(self):
        self.seed_mixed()
        first = self.list(limit=2)
        # 第一屏就必须有非正面（旧的也一样），绝不被更新的媒体/待识别挤出。
        self.assertEqual([item["feed_id"] for item in first["items"]], ["np-old-3", "np-old-2"])
        ids, page_count, _ = self.walk(limit=2)
        self.assertEqual(ids[:3], ["np-old-3", "np-old-2", "np-old-1"])
        # 非正面档内最新优先；待复核档内最新优先；待识别档内最新优先。
        self.assertEqual(ids[3:7], ["mr-4", "mr-3", "mr-2", "mr-1"])
        self.assertEqual(ids[7:], ["pd-3", "pd-2", "pd-1"])
        self.assertEqual(len(ids), 10)
        self.assertEqual(len(set(ids)), 10, "跨页不能重复也不能漏")
        self.assertEqual(page_count, 5)

    def test_tier_boundary_cursor_does_not_skip_or_repeat(self):
        # 第一页恰好在「待复核 → 待识别」的边界结束：下一页必须从待识别的第一条接着走。
        self.seed_mixed()
        page1 = self.list(limit=6)  # 3 非正面 + 3 待复核
        self.assertEqual([item["feed_id"] for item in page1["items"]],
                         ["np-old-3", "np-old-2", "np-old-1", "mr-4", "mr-3", "mr-2"])
        page2 = self.list(limit=6, cursor=page1["next_cursor"])
        self.assertEqual([item["feed_id"] for item in page2["items"]], ["mr-1", "pd-3", "pd-2", "pd-1"])
        self.assertIsNone(page2["next_cursor"])

    def test_actionable_order_also_holds_with_item_filter(self):
        self.add("np-a", seconds=-900, sentiment="non_positive", item="1001")
        self.add("mr-a", seconds=-100, sentiment="positive", media=1, item="1001")
        self.add("np-b", seconds=-800, sentiment="non_positive", item="1002")
        ids, _, _ = self.walk(limit=1, item_id="1002")
        self.assertEqual(ids, ["np-b"])
        ids, _, _ = self.walk(limit=1, item_id="1001")
        self.assertEqual(ids, ["np-a", "mr-a"])

    # ---- negative：独立分页，不被更新的记录挤出 -------------------------------

    def test_negative_filter_pages_independently_of_newer_media_and_pending(self):
        self.add("np-1", seconds=-3000, sentiment="non_positive")
        self.add("np-2", seconds=-2000, sentiment="non_positive")
        self.add("np-3", seconds=-1000, sentiment="non_positive")
        for i in range(15):
            self.add(f"newer-media-{i:02}", seconds=-50 + i, sentiment="positive", media=1)
        for i in range(15):
            self.add(f"newer-pending-{i:02}", seconds=100 + i, sentiment="pending")
        first = self.list(filter="negative", limit=2)
        self.assertEqual([item["feed_id"] for item in first["items"]], ["np-3", "np-2"])
        ids, _, _ = self.walk(limit=2, filter="negative")
        self.assertEqual(ids, ["np-3", "np-2", "np-1"])
        self.assertTrue(all(item["sentiment"] == "non_positive"
                            for item in self.list(filter="negative")["items"]))

    def test_negative_filter_includes_media_non_positive_but_not_media_positive(self):
        self.add("media-neg", seconds=-50, sentiment="non_positive", media=1)
        self.add("media-pos", seconds=-40, sentiment="positive", media=1)
        self.add("plain-neg", seconds=-30, sentiment="non_positive")
        self.add("media-empty-text", seconds=-20, sentiment="not_applicable", media=1)
        self.add("pending-with-media", seconds=-10, sentiment="pending", media=1)

        negative = [item["feed_id"] for item in self.list(filter="negative", limit=50)["items"]]
        self.assertEqual(negative, ["plain-neg", "media-neg"])
        review = [item["feed_id"] for item in self.list(filter="media_review", limit=50)["items"]]
        self.assertEqual(review, ["pending-with-media", "media-empty-text", "media-pos"])
        # 带图非正面归 non_positive 档，不进待复核；带图正面/无文字/待AI 才是待复核。
        actionable = [item["feed_id"] for item in self.list(filter="actionable", limit=50)["items"]]
        self.assertEqual(actionable, ["plain-neg", "media-neg",
                                      "pending-with-media", "media-empty-text", "media-pos"])
        pending = [item["feed_id"] for item in self.list(filter="pending", limit=50)["items"]]
        self.assertEqual(pending, ["pending-with-media"])
        media = [item["feed_id"] for item in self.list(filter="media", limit=50)["items"]]
        self.assertEqual(media, ["pending-with-media", "media-empty-text", "media-pos", "media-neg"])

    def test_legacy_media_and_media_append_filters_still_work(self):
        self.add("main-media", seconds=-40, sentiment="positive", media=1)
        self.add("append-no-media", seconds=-30, sentiment="pending", rate_type="append")
        self.add("plain", seconds=-20, sentiment="positive")
        media = [item["feed_id"] for item in self.list(filter="media", limit=50)["items"]]
        self.assertEqual(media, ["main-media"])
        combo = [item["feed_id"] for item in self.list(filter="media_append", limit=50)["items"]]
        self.assertEqual(combo, ["append-no-media", "main-media"])

    # ---- 隐藏 / 显示默认 ----------------------------------------------------

    def seed_defaults(self):
        # 无媒体默认模板（应被隐藏）：sentiment 仍是 empty（不是待处理）。
        self.add("default-hidden-1", seconds=-100, sentiment="empty", is_default=1)
        self.add("default-hidden-2", seconds=-90, sentiment="empty", is_default=1)
        # 带图/视频的默认文案：仍留在待复核（visible）。
        self.add("default-media", seconds=-80, sentiment="pending", media=1, is_default=1)
        # 旧版误判为非正面的默认文案，保留媒体复核。
        self.add("default-media-neg", seconds=-70, sentiment="non_positive", media=1, is_default=1)
        # 普通行作对照。
        self.add("plain-pending", seconds=-60, sentiment="pending")

    def test_hide_default_removes_no_media_defaults_from_pages_and_counts(self):
        self.seed_defaults()
        hidden = self.list(limit=50)  # 默认 hide_default=1
        ids = [item["feed_id"] for item in hidden["items"]]
        self.assertNotIn("default-hidden-1", ids)
        self.assertNotIn("default-hidden-2", ids)
        self.assertIn("default-media", ids)
        self.assertIn("default-media-neg", ids)
        by_id = {item["feed_id"]: item for item in hidden["items"]}
        self.assertTrue(by_id["default-media"]["is_default"])
        self.assertFalse(by_id["plain-pending"]["is_default"])

        counts = hidden["counts"]
        # 默认不算待处理、不算待识别：actionable 里只剩 default-media(-neg)/plain-pending。
        self.assertEqual(counts["unhandled_actionable"], 3)
        self.assertEqual(counts["unhandled_pending"], 1)
        self.assertEqual(counts["unhandled_non_positive"], 0)
        self.assertEqual(counts["unhandled_media_review"], 2)
        self.assertEqual(self.list(filter="negative", hide_default=0)["items"], [])
        self.assertEqual(by_id["default-media-neg"]["alert_reason"], "media")
        self.assertEqual(by_id["default-media"]["sentiment"], "not_applicable")
        self.assertEqual([r["feed_id"] for r in self.list(filter="pending")["items"]], ["plain-pending"])
        self.assertEqual(counts["unhandled_default"], 2)

    def test_show_default_reveals_hidden_rows_and_is_flag_controlled(self):
        self.seed_defaults()
        shown = self.list(filter="all", hide_default=0, limit=50)
        ids = [item["feed_id"] for item in shown["items"]]
        self.assertIn("default-hidden-1", ids)
        self.assertIn("default-hidden-2", ids)
        self.assertTrue(all(item["is_default"] in (True, False) for item in shown["items"]))
        all_visible = self.list(filter="all", limit=50)
        self.assertNotIn("default-hidden-1", [item["feed_id"] for item in all_visible["items"]])
        # 计数仍是可见口径（隐藏默认单列在 unhandled_default），不因开关翻转。
        self.assertEqual(shown["counts"], all_visible["counts"])
        self.assertEqual(shown["counts"]["unhandled_default"], 2)
        # 就算 filter=all 看得到默认评价，它们也不是待处理：actionable 不因此变多。
        shown_actionable = self.list(filter="actionable", hide_default=0, limit=50)
        self.assertNotIn("default-hidden-1", [item["feed_id"] for item in shown_actionable["items"]])

    def test_hide_default_rejects_values_other_than_zero_or_one(self):
        for bad in ("true", "2", "01", "", "yes"):
            with self.subTest(hide_default=bad):
                with self.assertRaises(ValueError):
                    self.list(hide_default=bad)

    # ---- 游标串用 ----------------------------------------------------------

    def test_cursor_cannot_be_reused_across_filter_item_or_hidden_mode(self):
        self.seed_mixed()
        self.add("other-item", seconds=-999, sentiment="non_positive", item="1002")
        first = self.list(limit=2)
        cursor = first["next_cursor"]
        self.assertIsNotNone(cursor)
        # 同参数可以继续翻页。
        self.assertEqual(len(self.list(limit=2, cursor=cursor)["items"]), 2)
        for args in (
            {"filter": "negative", "cursor": cursor},
            {"filter": "media_review", "cursor": cursor},
            {"filter": "all", "cursor": cursor},
            {"filter": "actionable", "cursor": cursor, "item_id": "1001"},
            {"filter": "actionable", "cursor": cursor, "handled": "all"},
            {"filter": "actionable", "cursor": cursor, "hide_default": 0},
        ):
            with self.subTest(args=args):
                with self.assertRaises(ValueError):
                    self.list(limit=2, **args)

    def test_cursor_from_item_scoped_page_is_bound_to_that_item(self):
        self.add("a-1", seconds=-30, sentiment="non_positive", item="1001")
        self.add("a-2", seconds=-20, sentiment="non_positive", item="1001")
        self.add("a-3", seconds=-10, sentiment="non_positive", item="1001")
        self.add("b-1", seconds=-5, sentiment="non_positive", item="1002")
        page = self.list(limit=1, item_id="1001")
        self.assertEqual([item["feed_id"] for item in page["items"]], ["a-3"])
        with self.assertRaises(ValueError):
            self.list(limit=1, item_id="1002", cursor=page["next_cursor"])
        nxt = self.list(limit=1, item_id="1001", cursor=page["next_cursor"])
        self.assertEqual([item["feed_id"] for item in nxt["items"]], ["a-2"])

    def test_cursor_from_latest_ordered_filter_rejects_tiered_scope_and_vice_versa(self):
        self.seed_mixed()
        neg = self.list(filter="negative", limit=1)
        self.assertEqual([item["feed_id"] for item in neg["items"]], ["np-old-3"])
        # negative 走的是「最新排序」（tier=None）；换成 actionable 的 tiered scope 不认。
        with self.assertRaises(ValueError):
            self.list(filter="actionable", cursor=neg["next_cursor"])
        # 同一 filter 的游标正常接着走。
        nxt = self.list(filter="negative", limit=1, cursor=neg["next_cursor"])
        self.assertEqual([item["feed_id"] for item in nxt["items"]], ["np-old-2"])

    def test_garbage_cursor_and_legacy_v1_cursor_are_rejected(self):
        self.seed_mixed()
        for garbage in ("@@", "abc", "bm90LWpzb24"):
            with self.subTest(cursor=garbage):
                with self.assertRaises(ValueError):
                    self.list(cursor=garbage)

    # ---- 计数 --------------------------------------------------------------

    def test_counts_and_by_item_cover_all_new_fields_with_zeroes(self):
        self.add("np", seconds=-30, sentiment="non_positive")
        self.add("mr", seconds=-20, sentiment="positive", media=1)
        self.add("pd", seconds=-10, sentiment="pending", item="1002")
        self.add("def", seconds=-5, sentiment="empty", is_default=1, item="1002")
        counts = self.list(limit=50, item_id="1001")["counts"]
        # counts 是全店口径（不随 item_id 过滤变化），by_item 才分商品。
        self.assertEqual(counts["unhandled_actionable"], 3)
        self.assertEqual(counts["unhandled_non_positive"], 1)
        self.assertEqual(counts["unhandled_pending"], 1)
        self.assertEqual(counts["unhandled_media_review"], 1)
        self.assertEqual(counts["unhandled_media"], 1)
        self.assertEqual(counts["unhandled_default"], 1)
        by_item = counts["by_item"]
        self.assertEqual(set(by_item), {"1001", "1002", "1003"})
        self.assertEqual(by_item["1001"]["unhandled_actionable"], 2)
        self.assertEqual(by_item["1001"]["unhandled_media_review"], 1)
        self.assertEqual(by_item["1002"]["unhandled_actionable"], 1)
        self.assertEqual(by_item["1002"]["unhandled_non_positive"], 0)
        self.assertEqual(by_item["1002"]["unhandled_default"], 1)
        self.assertEqual(by_item["1003"]["unhandled_actionable"], 0)
        self.assertEqual(by_item["1003"]["unhandled_default"], 0)
        self.assertEqual(counts["unhandled_negative"], counts["unhandled_non_positive"])
        self.assertEqual(counts["unhandled_negative_by_item"]["1001"], 1)

    def test_counts_are_shop_wide_and_exclude_handled_rows(self):
        self.add("np", seconds=-30, sentiment="non_positive")
        self.add("np-handled", seconds=-20, sentiment="non_positive", handled=True)
        self.add("def-handled", seconds=-10, sentiment="empty", is_default=1, handled=True)
        counts = self.list(limit=50, filter="all", handled="all")["counts"]
        self.assertEqual(counts["unhandled_non_positive"], 1)
        self.assertEqual(counts["unhandled_default"], 0)

    # ---- handle_all：新 filter + 可见且可操作 + review_version ---------------

    def test_handle_all_with_negative_only_approves_non_positive_visible_keys(self):
        self.add("np-1", seconds=-30, sentiment="non_positive")
        self.add("mr-1", seconds=-20, sentiment="positive", media=1)
        self.add("pd-1", seconds=-10, sentiment="pending")
        self.add("def-1", seconds=-5, sentiment="empty", is_default=1)
        result = self.handle_all("negative", [
            self.keys_for("np-1"), self.keys_for("mr-1"), self.keys_for("pd-1"), self.keys_for("def-1"),
        ])
        self.assertEqual((result["requested"], result["updated"]), (4, 1))
        self.assertEqual({item["feed_id"]: item["code"] for item in result["skipped"]},
                         {"mr-1": "not_actionable", "pd-1": "not_actionable",
                          "def-1": "not_actionable"})
        left = [row[0] for row in self._sql(
            "SELECT feed_id FROM watched_reviews WHERE handled_at IS NULL ORDER BY feed_id")]
        self.assertEqual(left, ["def-1", "mr-1", "pd-1"])

    def test_handle_all_with_media_review_and_pending_filters(self):
        self.add("np-1", seconds=-30, sentiment="non_positive")
        self.add("mr-1", seconds=-20, sentiment="positive", media=1)
        self.add("mr-empty", seconds=-18, sentiment="not_applicable", media=1)
        self.add("pd-1", seconds=-10, sentiment="pending")
        self.add("pd-media", seconds=-9, sentiment="pending", media=1)

        result = self.handle_all("media_review", [
            self.keys_for("np-1"), self.keys_for("mr-1"), self.keys_for("mr-empty"),
            self.keys_for("pd-1"), self.keys_for("pd-media"),
        ])
        self.assertEqual(result["updated"], 3)  # mr-1, mr-empty, pd-media（带图待AI 也算待复核）
        self.assertEqual({item["feed_id"]: item["code"] for item in result["skipped"]},
                         {"np-1": "not_actionable", "pd-1": "not_actionable"})

        self.add("mr-2", seconds=-40, sentiment="positive", media=1)
        pending_result = self.handle_all("pending", [self.keys_for("mr-2"), self.keys_for("pd-1")])
        # pd-1 上一轮没被通过（filter=media_review 不认 pending 纯文行）；filter=pending 才认它，
        # 带图的 mr-2 不在 pending 里（它 sentiment 是 positive）。
        self.assertEqual(pending_result["updated"], 1)
        self.assertEqual({item["feed_id"]: item["code"] for item in pending_result["skipped"]},
                         {"mr-2": "not_actionable"})

    def test_handle_all_with_all_filter_never_approves_hidden_default(self):
        self.add("np-1", seconds=-30, sentiment="non_positive")
        self.add("mr-1", seconds=-20, sentiment="positive", media=1)
        self.add("pd-1", seconds=-10, sentiment="pending")
        self.add("def-1", seconds=-5, sentiment="empty", is_default=1)
        self.add("def-media", seconds=-4, sentiment="pending", media=1, is_default=1)
        result = self.handle_all("all", [
            self.keys_for("np-1"), self.keys_for("mr-1"), self.keys_for("pd-1"),
            self.keys_for("def-1"), self.keys_for("def-media"),
        ])
        # 全部可操作的可见行（非正面 / 待复核 / 待识别）都通过；隐藏默认评价不算「可操作」。
        self.assertEqual(result["updated"], 4)
        self.assertEqual([item["feed_id"] for item in result["skipped"]], ["def-1"])
        self.assertEqual(result["skipped"][0]["code"], "not_actionable")
        self.assertEqual(result["counts"]["unhandled_default"], 1)

    def test_handle_all_still_protects_review_version_and_item_scope(self):
        self.add("np-1", seconds=-30, sentiment="non_positive", review_version=3)
        self.add("mr-1", seconds=-20, sentiment="positive", media=1, item="1002")
        result = self.handle_all("negative", [self.keys_for("np-1", review_version=2)],
                                 item_id="1001")
        # 版本变了：不是 not_actionable 而是 version_changed（版本保护仍优先）。
        self.assertEqual(result["updated"], 0)
        self.assertEqual({item["feed_id"]: item["code"] for item in result["skipped"]},
                         {"np-1": "version_changed"})
        result = self.handle_all("media_review", [self.keys_for("mr-1")], item_id="1001")
        self.assertEqual({item["feed_id"]: item["code"] for item in result["skipped"]},
                         {"mr-1": "out_of_scope"})
        ok = self.handle_all("negative", [self.keys_for("np-1", review_version=3)], item_id="1001")
        self.assertEqual(ok["updated"], 1)
        again = self.handle_all("negative", [self.keys_for("np-1", review_version=3)])
        self.assertEqual((again["updated"], again["already_handled"]), (0, 1))

    def test_handle_all_rejects_unknown_filter_and_keeps_strict_fields(self):
        for bad_filter in ("bogus", "", None, 3):
            with self.subTest(view_filter=bad_filter):
                with self.assertRaises(ValueError):
                    reviews.handle_all(self.path, {"shop": SHOP, "filter": bad_filter,
                                                   "keys": [self.keys_for("np-1")]})
        with self.assertRaises(ValueError):
            reviews.handle_all(self.path, {"shop": SHOP, "filter": "negative",
                                           "keys": [self.keys_for("np-1")], "hide_default": "1"})

    # ---- HTTP 入口：hide_default 也走严格校验 -----------------------------

    def http(self):
        server_obj = ThreadingHTTPServer(("127.0.0.1", 0), server.make_handler(self.path))
        thread = threading.Thread(target=server_obj.serve_forever,
                                  kwargs={"poll_interval": 0.01}, daemon=True)
        thread.start()
        self.addCleanup(server_obj.server_close)
        self.addCleanup(thread.join, 2)
        self.addCleanup(server_obj.shutdown)

        def get(query):
            conn = HTTPConnection("127.0.0.1", server_obj.server_port, timeout=3)
            try:
                conn.request("GET", "/api/reviews?" + query)
                response = conn.getresponse()
                return response.status, json.load(response)
            finally:
                conn.close()
        return get

    def test_http_list_accepts_hide_default_and_rejects_other_values(self):
        get = self.http()
        for bad in ("hide_default=true", "hide_default=2", "hide_default="):
            with self.subTest(query=bad):
                self.assertEqual(get(f"shop={SHOP}&{bad}")[0], 400)
        self.add("np-1", seconds=-30, sentiment="non_positive")
        self.add("def-1", seconds=-5, sentiment="empty", is_default=1)
        status, page = get(urlencode({"shop": SHOP, "filter": "all", "hide_default": 0, "limit": 20}))
        self.assertEqual(status, 200)
        self.assertEqual(sorted(item["feed_id"] for item in page["items"]), ["def-1", "np-1"])
        self.assertTrue(any(item["is_default"] is True for item in page["items"]))
        status, hidden = get(urlencode({"shop": SHOP, "filter": "all", "hide_default": 1, "limit": 20}))
        self.assertEqual(status, 200)
        self.assertEqual([item["feed_id"] for item in hidden["items"]], ["np-1"])
        self.assertEqual(hidden["counts"]["unhandled_default"], 1)

    def test_http_item_filter_with_hide_default_walks_two_pages(self):
        """前端真实发包形态：shop+filter+handled+hide_default+limit+item_id(+cursor) 共 7 个参数。

        server.py 的 parse_qs max_num_fields 必须容得下这 7 个（之前是 6，第二页带
        item_id+cursor 的请求会被 400「Max number of fields exceeded」挡掉）。
        """
        get = self.http()
        # 1001 上有：2 条老的 非正面、2 条更新的待复核（带图）、2 条更新的待识别、2 条无媒体默认模板（隐藏）；
        # 1002 上有 1 条更新的非正面（商品过滤要挡在外面）。
        self.add("np-1", seconds=-50, sentiment="non_positive", item="1001")
        self.add("np-2", seconds=-40, sentiment="non_positive", item="1001")
        self.add("mr-1", seconds=-30, sentiment="positive", media=1, item="1001")
        self.add("mr-2", seconds=-29, sentiment="positive", media=1, item="1001")
        self.add("pd-1", seconds=-20, sentiment="pending", item="1001")
        self.add("pd-2", seconds=-19, sentiment="pending", item="1001")
        self.add("def-1", seconds=-10, sentiment="empty", is_default=1, item="1001")
        self.add("def-2", seconds=-9, sentiment="empty", is_default=1, item="1001")
        self.add("other-np", seconds=-1, sentiment="non_positive", item="1002")

        def query(cursor=None):
            params = {"shop": SHOP, "filter": "actionable", "handled": "unhandled",
                      "hide_default": 1, "limit": 3, "item_id": "1001"}
            if cursor:
                params["cursor"] = cursor
            return urlencode(params)

        status, page1 = get(query())
        self.assertEqual(status, 200)
        self.assertEqual([item["feed_id"] for item in page1["items"]], ["np-2", "np-1", "mr-2"])
        self.assertIsNotNone(page1["next_cursor"])
        # 第 2 页：7 个字段（含 item_id 与 cursor），不能被 max_num_fields 挡掉。
        status, page2 = get(query(page1["next_cursor"]))
        self.assertEqual(status, 200)
        self.assertEqual([item["feed_id"] for item in page2["items"]], ["mr-1", "pd-2", "pd-1"])
        self.assertIsNone(page2["next_cursor"])
        # 隐藏的默认评价没混进任何一页；商品过滤也没把 1002 的其它非正面带进来。
        seen = [item["feed_id"] for item in page1["items"] + page2["items"]]
        self.assertNotIn("def-1", seen)
        self.assertNotIn("other-np", seen)
        self.assertEqual(page1["counts"]["unhandled_default"], 2)
        # 游标仍绑定商品维度：拿 1001 的游标去查 1002 要 400。
        self.assertEqual(get(query(page1["next_cursor"]).replace("item_id=1001", "item_id=1002"))[0], 400)

    def test_http_rejects_unknown_or_extra_query_fields(self):
        get = self.http()
        self.add("np-1", seconds=-30, sentiment="non_positive", item="1001")
        self.add("np-2", seconds=-20, sentiment="non_positive", item="1001")
        # 恰好 7 个允许字段（shop/filter/handled/hide_default/limit/item_id/cursor）→ 200。
        allowed7 = {"shop": SHOP, "filter": "actionable", "handled": "unhandled",
                    "hide_default": 1, "limit": 1, "item_id": "1001"}
        status, page = get(urlencode(allowed7))
        self.assertEqual(status, 200)
        self.assertIsNotNone(page["next_cursor"])
        # 带上合法 cursor，仍是 7 个字段 → 200。
        status, page2 = get(urlencode({**allowed7, "cursor": page["next_cursor"]}))
        self.assertEqual(status, 200)
        self.assertEqual([item["feed_id"] for item in page2["items"]], ["np-1"])
        # 7 个字段里混一个未知字段：query_fields 的严格白名单会 400（不是被 max_num_fields 抢先）。
        self.assertEqual(get(urlencode({**allowed7, "junk": "1"}))[0], 400)
        # 超过 7 个字段（8 个）：parse_qs 的 max_num_fields=7 直接 400。
        self.assertEqual(get(urlencode({**allowed7, "cursor": page["next_cursor"], "junk": "1"}))[0], 400)
        self.assertEqual(get(urlencode({**allowed7, "junk": "1", "junk2": "2"}))[0], 400)

    # ---- 小工具 ------------------------------------------------------------

    def _sql(self, query, params=()):
        with read_connection(self.path) as conn:
            return conn.execute(query, params).fetchall()


if __name__ == "__main__":
    unittest.main()
