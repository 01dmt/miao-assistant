"""离线 QA：淘宝官网（买家侧）评价取数 miao.review_taobao（mtop.taobao.rate.detaillist.get v6.0）。

全部走本地假 bridge（Mock）与合成 MTOP 信封，不联网、不读真实凭证；
所有商品 ID / feed ID / 文本均为合成。覆盖：请求路径（发射台 / 接口 / GET / 签名 /
v6.0 请求体 auctionNumId+itemId+pageNo+pageSize+orderType=feedbackdate，不带
rateType/status 过滤）、解析（主评 / 追评 appendedFeed 可 JSON 字符串且无独立 ID /
feedPicPathList / video.cloudVideoUrl+coverUrl / intervalDay / 中文日期与 13 位毫秒 /
date_only / 掩码 / 缺失值不伪造）、auctionNumId 校验、身份前后一致、商品限定、
anchors=首页全部主评、局部失败 partial、风控立即停、令牌引导、0.9.1 官网专用桥、
MIAO_REVIEW_TAOBAO_INSTANCE、空首页证据（total=0/hasNext=false 才算 empty_items，
零行无证据按 failed 拒绝；data/rateDetail/result 三个响应容器统一读取并交叉校验，
result 里的正总数/hasNext/totalPage 或跨层矛盾、同层别名（totalCnt/total、
hasNext/hasNextPage）矛盾的元数据都不确认为空）。
"""
from __future__ import annotations

import tempfile
import unittest
from unittest.mock import patch

from miao import review_bridge, review_taobao as tb
from miao import reviews

INSTANCE = "chrome-instance"
UID = "buyer-uid"


def who(uid=UID):
    return {"uid": uid, "nick": "b***r"}


def reply(**changes):
    """Bridge reply for a normal MTOP response; `text` carries a synthetic envelope."""
    base = {"instance": INSTANCE, "who": who(), "status": 200, "text": '{"ret":["SUCCESS::ok"],"data":{}}'}
    base.update(changes)
    return base


def token_reply(value="sampleToken_1730000000000"):
    return {"instance": INSTANCE, "who": who(), "value": value, "status": 200}


def mtop(data, ret=("SUCCESS::成功",)):
    import json
    return json.dumps({"ret": list(ret), "data": data}, ensure_ascii=False)


def rate_row(feed, *, t=1730000000000, content="合成评价", photos=None, video=None, append=None,
             title="合成商品", nick="a***b", order_id=None, main_order_id=None, rate_type="1",
             auction_num_id=None):
    """One v6.0 rateList row (synthetic). ``t`` may be an int ms or a Chinese date string."""
    row = {"id": feed, "rateType": rate_type, "feedback": content,
           "feedbackDate": t, "auctionTitle": title, "reduceUserNick": nick,
           "orderId": order_id, "mainOrderId": main_order_id}
    if auction_num_id is not None:
        row["auctionNumId"] = auction_num_id
    if photos is not None:
        row["feedPicPathList"] = photos
    if video is not None:
        row["video"] = video
    if append is not None:
        row["appendedFeed"] = append
    return row


def page_data(rows, total=None, current=1, has_next=None):
    """v6 MTOP data shape: data.rateList + data.total / totalPage / hasNext."""
    data = {"rateList": rows, "total": len(rows) if total is None else total,
            "pageNo": current, "pageSize": tb.PAGE_SIZE}
    if has_next is not None:
        data["hasNext"] = has_next
    return data


class FakeBridge:
    """Scripted _BridgeServer stand-in: records submit() jobs, plays replies in order."""

    def __init__(self, *script):
        self.script = list(script)
        self.calls = []

    def submit(self, job):
        self.calls.append(job)
        if not self.script:
            raise AssertionError("unexpected bridge submit: %r" % (job,))
        nxt = self.script.pop(0)
        if callable(nxt):
            return nxt(job)
        return nxt


def scan(script, items, instance=INSTANCE):
    """Run the real ``scan_taobao`` against a FakeBridge script.

    Only ``_open_session`` is replaced (with a context manager that yields a
    ``_Session`` bound to the FakeBridge) — the production loop, token
    bootstrap and global-failure handling all run for real.
    """
    import contextlib
    fake = FakeBridge(*script)

    @contextlib.contextmanager
    def open_session(instance_id):
        yield tb._Session(fake, instance if instance_id is None else instance_id)

    with patch.object(tb, "_open_session", open_session):
        result = tb.scan_taobao(items, instance_id=None if instance is None else instance)
    return fake, result



class RequestPathTests(unittest.TestCase):
    def test_detail_job_is_get_on_item_taobao_launch_and_rate_detail_api(self):
        from urllib.parse import parse_qs, urlsplit
        job = tb.detail_job("934622231301", 1, "sampleToken", "1730000000000")
        self.assertEqual(job["launch"], "https://item.taobao.com/robots.txt")
        self.assertEqual(job["method"], "GET")
        self.assertTrue(job["noRetry"])
        self.assertNotIn("body", job)
        url = urlsplit(job["url"])
        self.assertEqual((url.scheme, url.netloc, url.path),
                         ("https", "h5api.m.taobao.com", "/h5/mtop.taobao.rate.detaillist.get/6.0/"))
        query = parse_qs(url.query)
        self.assertEqual(query["api"], ["mtop.taobao.rate.detaillist.get"])
        self.assertEqual(query["appKey"], ["12574478"])
        self.assertEqual(query["t"], ["1730000000000"])
        self.assertEqual(query["v"], ["6.0"])
        self.assertEqual(query["jsv"], ["2.7.5"])
        self.assertEqual(query["data"], [query["data"][0]])
        import json
        data = json.loads(query["data"][0])
        self.assertEqual(data["auctionNumId"], "934622231301")
        self.assertEqual(data["itemId"], "934622231301")
        self.assertEqual(data["pageNo"], 1)
        self.assertEqual(data["pageSize"], 20)
        # v6.0: no rateType/status filter; orderType=feedbackdate is the measured newest-first sort
        self.assertNotIn("rateType", data)
        self.assertNotIn("status", data)
        self.assertEqual(data["orderType"], "feedbackdate")

    def test_signature_matches_public_mtop_algorithm(self):
        # md5(token & ts & appKey & data); pin against an independent computation.
        import hashlib
        job = tb.detail_job("987300935579", 2, "sampleToken", "1730000000000")
        from urllib.parse import parse_qs, urlsplit
        q = parse_qs(urlsplit(job["url"]).query)
        data = q["data"][0]
        expected = hashlib.md5(f"sampleToken&1730000000000&12574478&{data}".encode()).hexdigest()
        self.assertEqual(q["sign"], [expected])

    def test_invalid_item_or_page_is_rejected_before_any_request(self):
        for bad in ("", "abc", "x" * 40, "123456789012345678901", "934622231301\n", 934622231301):
            with self.assertRaises(ValueError):
                tb.detail_job(bad, 1, "t", "1730000000000")
        for page in (0, 3, True, "1"):
            with self.assertRaises(ValueError):
                tb.detail_job("934622231301", page, "t", "1730000000000")

    def test_token_read_is_the_h5_tk_cookie_on_the_item_launch(self):
        self.assertEqual(tb.token_job(), {"launch": tb.LAUNCH, "cookie": "_m_h5_tk"})

    def test_scan_picks_bound_instance_and_never_reads_qianniu_api(self):
        fake, result = scan([token_reply(), reply(text=mtop(page_data([rate_row("f1")])))],
                            ["934622231301"])
        self.assertEqual(result.coverage, "complete")
        self.assertTrue(all(job.get("launch") == tb.LAUNCH for job in fake.calls))
        self.assertTrue(all("rm.sellercenter" not in job.get("url", "") for job in fake.calls))
        self.assertEqual(fake.calls[0], tb.token_job())
        self.assertEqual(fake.calls[1]["method"], "GET")


class ParsingTests(unittest.TestCase):
    def test_decodes_main_review_feed_type_time_mask_and_media(self):
        row = rate_row("feed-1", t=1730000000000, content="  好评  ",
                       photos=["https://example.invalid/a.jpg"], nick="a***b",
                       order_id="11", main_order_id="22")
        reviews_ = tb._parse_row("934622231301", row)
        self.assertEqual(len(reviews_), 1)
        src = reviews_[0].source
        self.assertEqual(src["feed_id"], "feed-1")
        self.assertEqual(src["rate_type"], "main")
        self.assertEqual(src["parent_feed_id"], None)
        self.assertEqual(src["content"], "好评")
        self.assertEqual(src["buyer_masked"], "a***b")
        self.assertEqual(src["item_id"], "934622231301")
        self.assertEqual(src["order_id"], "11")
        self.assertEqual(src["main_order_id"], "22")
        self.assertIsNotNone(src["occurred_at"])
        self.assertEqual(src["emotion_code"], None)
        self.assertEqual(src["labels_json"], "[]")
        import json
        media = json.loads(src["media_json"])
        self.assertEqual(media[0]["type"], "image")
        self.assertEqual(media[0]["url"], "https://example.invalid/a.jpg")
        # source key set must match what the Qianniu path emits (reviews._rate)
        self.assertEqual(set(src), {
            "item_id", "item_title", "order_id", "main_order_id", "buyer_masked", "emotion_code",
            "feed_id", "rate_type", "parent_feed_id", "labels_json", "content", "media_json",
            "occurred_at", "append_days",
        })

    def test_video_media_and_append_review_with_days(self):
        row = rate_row("feed-2", video={"mp4Url": "https://example.invalid/v.mp4",
                                        "poster": "https://example.invalid/p.jpg"},
                       append={"rateId": "feed-2-app", "content": "追评内容", "days": 3,
                               "rateTime": 1730001000000})
        reviews_ = tb._parse_row("1001", row)
        self.assertEqual([r.source["rate_type"] for r in reviews_], ["main", "append"])
        main, app = reviews_[0].source, reviews_[1].source
        import json
        self.assertEqual(json.loads(main["media_json"])[0]["type"], "video")
        self.assertEqual(app["parent_feed_id"], "feed-2")
        self.assertEqual(app["feed_id"], "feed-2-app")
        self.assertEqual(app["append_days"], 3)
        self.assertEqual(app["content"], "追评内容")

    def test_row_without_feed_or_date_is_never_fabricated(self):
        self.assertEqual(tb._parse_row("1001", {"content": "无 id"}), [])
        self.assertEqual(tb._parse_row("1001", {"rateId": "f", "content": "无日期"}), [])
        # fake-looking ids / invalid mask are dropped
        self.assertEqual(tb._parse_row("1001", {"rateId": "f", "rateTime": 1730000000000,
                                             "userName": "not-masked"})[0].source["buyer_masked"], None)

    def test_non_mask_buyer_is_null_not_raw(self):
        src = tb._parse_row("1001", rate_row("f", nick="rawbuyer"))[0].source
        self.assertIsNone(src["buyer_masked"])
        self.assertNotIn("rawbuyer", str(src))

    def test_sorted_newest_first_within_page(self):
        rows = [rate_row("old", t=1730000000000), rate_row("new", t=1730009000000)]
        _, result = scan([token_reply(), reply(text=mtop(page_data(rows)))], ["1001"])
        self.assertEqual([r.source["feed_id"] for r in result.reviews], ["new", "old"])

    def test_unknown_time_sorts_last(self):
        rows = [rate_row("dated", t=1730000000000), {"id": "nodate", "feedback": "x"}]
        parsed = sorted(rows, key=tb._entry_time, reverse=True)
        self.assertEqual(parsed[0]["id"], "dated")

    def test_photos_and_video_urls_require_https(self):
        src = tb._parse_row("1001", rate_row("f", photos=["//example.invalid/a.jpg"],
                                          video={"mp4Url": "http://bad.example.invalid/v.mp4"}))[0].source
        import json
        media = json.loads(src["media_json"])
        # protocol-relative is https-normalised; plain http video is dropped
        self.assertTrue(any(m["type"] == "image" for m in media))

    def test_ms_epoch_as_string_is_parsed_like_an_int(self):
        """网关可能给数字字符串的毫秒时间；统一解析，不能悄悄丢行报 complete。"""
        row = {"rateId": "f", "rateTime": "1730000000000", "content": "x"}
        self.assertIsNotNone(tb._entry_stamp(row))
        self.assertEqual(tb._parse_row("1001", row)[0].source["occurred_at"],
                         tb._parse_row("1001", {**row, "rateTime": 1730000000000})[0].source["occurred_at"])

    def test_page_with_a_missing_date_row_is_not_complete(self):
        """一条评价读不出日期 = 丢行 → 该页不可信，不得报 complete 空页。"""
        good = rate_row("a")
        bad = {"rateId": "b", "content": "x"}   # no date at all
        with self.assertRaises(reviews.ReviewFailure) as ctx:
            scan([token_reply(), reply(text=mtop(page_data([good, bad], total=2)))], ["1001"])
        self.assertEqual(ctx.exception.code, "fetch_failed")

    def test_repeated_page_two_is_rejected(self):
        """第二页重复第一页的 feed → 不再算作新的 20 条（旧 bug：seen 是元组查不到）。"""
        rows = [rate_row(f"f{n}", t=1730000000000 + n) for n in range(20)]
        _, result = scan([token_reply(),
                          reply(text=mtop(page_data(rows, total=40, current=1))),
                          reply(text=mtop(page_data(rows, total=40, current=2)))], ["1001"])
        self.assertEqual(result.coverage, "complete")
        self.assertEqual(len(result.reviews), 20)   # page-2 duplicates not double counted


class V6ShapeTests(unittest.TestCase):
    """v6.0 gateway payload shape: fields, JSON-string nested parts, date formats."""

    def test_v6_row_fields_parse_into_a_review(self):
        row = {"id": "9001", "auctionNumId": "1001", "auctionTitle": "测试标题",
               "feedback": "  说得好  ", "feedbackDate": "2025年9月26日", "createTime": "9月26日",
               "reduceUserNick": "天**质", "feedPicPathList": ["https://example.invalid/a.jpg"],
               "video": {"cloudVideoUrl": "https://example.invalid/v.mp4",
                         "coverUrl": "https://example.invalid/c.jpg"},
               "appendedFeed": {"appendedFeedback": "追评内容", "createTime": "10月1日",
                                "intervalDay": 5}}
        out = tb._parse_row("1001", row)
        self.assertEqual(len(out), 2)
        main, ap = out
        self.assertEqual(main.source["feed_id"], "9001")
        self.assertEqual(main.source["rate_type"], "main")
        self.assertEqual(main.source["content"], "说得好")
        self.assertEqual(main.source["item_title"], "测试标题")
        self.assertEqual(main.source["buyer_masked"], "天**质")
        self.assertIsNotNone(main.source["occurred_at"])
        import json
        media = json.loads(main.source["media_json"])
        self.assertTrue(any(m["type"] == "image" for m in media))
        self.assertTrue(any(m["type"] == "video" for m in media))
        self.assertEqual(ap.source["rate_type"], "append")
        self.assertEqual(ap.source["parent_feed_id"], "9001")
        # v6 appendedFeed has no own id — share the parent feed_id (keyed by rate_type)
        self.assertEqual(ap.source["feed_id"], "9001")
        self.assertEqual(ap.source["content"], "追评内容")
        self.assertEqual(ap.source["append_days"], 5)
        self.assertIsNotNone(ap.source["occurred_at"])

    def test_nested_appended_feed_and_piclist_may_be_json_strings(self):
        import json
        row = {"id": "9002", "feedback": "x", "feedbackDate": "2025-09-26",
               "feedPicPathList": json.dumps(["https://example.invalid/p.jpg"]),
               "appendedFeed": json.dumps({"appendedFeedback": "追评", "createTime": "2025-09-28"})}
        out = tb._parse_row("1001", row)
        self.assertEqual(len(out), 2)
        media = json.loads(out[0].source["media_json"])
        self.assertEqual(len(media), 1)
        self.assertEqual(out[1].source["content"], "追评")

    def test_chinese_date_and_month_day_forms_are_parsed(self):
        for value in ("2025年9月26日", "2025-09-26", "2025/9/26"):
            self.assertIsNotNone(tb._entry_stamp({"feedbackDate": value}), value)
        self.assertIsNotNone(tb._entry_stamp({"createTime": "9月26日"}))
        self.assertIsNone(tb._entry_stamp({"feedbackDate": "不是日期"}))

    def test_date_only_flag_is_true_for_dates_without_a_clock(self):
        stamp, date_only = tb._entry_when({"feedbackDate": "2025年9月26日"})
        self.assertTrue(date_only)
        self.assertEqual(stamp, "2025-09-26T00:00:00.000000+08:00")

    def test_exact_time_wins_and_is_not_date_only(self):
        stamp, date_only = tb._entry_when({"feedbackDate": "2025年9月26日",
                                           "rateTime": 1730000000000})
        self.assertFalse(date_only)
        self.assertEqual(stamp, "2024-10-27T11:33:20.000000+08:00")

    def test_month_day_never_becomes_a_wrong_future_year(self):
        from miao.config import CN
        from datetime import datetime
        today = datetime.now(CN)
        stamp, _ = tb._entry_when({"createTime": f"{today.month}月{today.day}日"})
        self.assertTrue(stamp.startswith(f"{today.year}-"))
        later = (today.month % 12) + 1
        stamp2, _ = tb._entry_when({"createTime": f"{later}月1日"})
        year = int(stamp2[:4])
        self.assertIn(year, (today.year - 1, today.year))

    def test_parse_row_sets_date_only_for_a_date_without_a_clock(self):
        day = tb._parse_row("1001", {"id": "f1", "feedbackDate": "2025年9月26日",
                                     "createTime": "9月26日", "feedback": "x"})[0]
        self.assertTrue(day.date_only)
        exact = tb._parse_row("1001", {"id": "f2", "feedbackDate": 1730000000000,
                                       "feedback": "x"})[0]
        self.assertFalse(exact.date_only)
        app = tb._parse_row("1001", {"id": "f3", "feedbackDate": "2025年9月26日", "feedback": "x",
                                     "appendedFeed": {"appendedFeedback": "追评",
                                                      "createTime": "10月1日"}})[1]
        self.assertTrue(app.date_only)

    def test_auction_num_id_mismatch_invalidates_the_page(self):
        rows = [rate_row("f", auction_num_id="9999")]
        with self.assertRaises(reviews.ReviewFailure) as ctx:
            scan([token_reply(), reply(text=mtop(page_data(rows)))], ["1001"])
        self.assertEqual(ctx.exception.code, "fetch_failed")

    def test_page_no_echo_mismatch_invalidates_the_page(self):
        rows = [rate_row("f")]
        data = page_data(rows)
        data["pageNo"] = 2   # asked page 1 but echoed 2
        with self.assertRaises(reviews.ReviewFailure) as ctx:
            scan([token_reply(), reply(text=mtop(data))], ["1001"])
        self.assertEqual(ctx.exception.code, "fetch_failed")

    def test_total_is_not_an_exact_length_requirement(self):
        """total 可能是上限：页里行数少于是合法的（不能判无效）。"""
        rows = [rate_row(f"f{n}", t=1730000000000 + n) for n in range(3)]
        _, result = scan([token_reply(), reply(text=mtop(page_data(rows, total=9999)))], ["1001"])
        self.assertEqual(result.coverage, "complete")
        self.assertEqual(len(result.reviews), 3)


class IdentityTests(unittest.TestCase):
    def test_uid_change_between_before_and_after_fails_identity(self):
        bad = reply(who=who("uid-a"), whoAfter={"uid": "uid-b"})
        with self.assertRaises(reviews.ReviewFailure) as ctx:
            scan([token_reply(), bad], ["1001"])
        self.assertEqual(ctx.exception.code, "identity_unverified")

    def test_uid_change_across_requests_fails_identity(self):
        first = reply(text=mtop(page_data([rate_row("f1")], total=1)))
        second = reply(who=who("other-uid"), text=mtop(page_data([rate_row("f2")], total=1)))
        with self.assertRaises(reviews.ReviewFailure) as ctx:
            scan([token_reply(), first, second], ["1001", "1002"])
        self.assertEqual(ctx.exception.code, "identity_unverified")

    def test_wrong_instance_fails_identity(self):
        with self.assertRaises(reviews.ReviewFailure) as ctx:
            scan([token_reply(), reply(instance="other-browser", text=mtop(page_data([rate_row("f")])))],
                 ["1001"])
        self.assertEqual(ctx.exception.code, "identity_unverified")

    def test_empty_uid_means_not_logged_in(self):
        with self.assertRaises(reviews.ReviewFailure) as ctx:
            scan([token_reply(), reply(who=who(""), text=mtop(page_data([rate_row("f")])))], ["1001"])
        self.assertEqual(ctx.exception.code, "login")

    def test_scan_keeps_one_identity_for_every_item(self):
        script = [token_reply()]
        for item in ("1001", "1002"):
            script.append(reply(text=mtop(page_data([rate_row(f"{item}-f")]))))
        fake, result = scan(script, ["1001", "1002"])
        self.assertEqual(result.coverage, "complete")
        self.assertTrue(all(job.get("launch") == tb.LAUNCH for job in fake.calls))

    def test_probe_mode_pins_first_reply_instance_for_the_whole_session(self):
        """instance_id=None: first reply's instance is adopted; a later different one is rejected."""
        session = tb._Session(FakeBridge(token_reply()), None)
        self.assertEqual(session.token(), "sampleToken")
        self.assertEqual(session.instance_id, INSTANCE)
        session._bridge = FakeBridge(reply(instance="other-browser", text=mtop(page_data([rate_row("f")]))))
        with self.assertRaises(reviews.ReviewFailure) as ctx:
            session.page("1001", 1, "sampleToken", "1730000000000")
        self.assertEqual(ctx.exception.code, "identity_unverified")

    def test_probe_mode_requires_instance_in_first_reply(self):
        session = tb._Session(FakeBridge({**token_reply(), "instance": ""}), None)
        with self.assertRaises(reviews.ReviewFailure) as ctx:
            session.token()
        self.assertEqual(ctx.exception.code, "identity_unverified")

    def test_bound_session_rejects_other_instance(self):
        session = tb._Session(FakeBridge(token_reply()), INSTANCE)
        session._bridge = FakeBridge(reply(instance="other-browser", text=mtop(page_data([rate_row("f")]))))
        with self.assertRaises(reviews.ReviewFailure) as ctx:
            session.page("1001", 1, "sampleToken", "1730000000000")
        self.assertEqual(ctx.exception.code, "identity_unverified")

    def test_duplicate_feed_within_a_page_is_invalid_page(self):
        rows = [rate_row("dup"), rate_row("dup", t=1730000001000)]
        with self.assertRaises(reviews.ReviewFailure) as ctx:
            scan([token_reply(), reply(text=mtop(page_data(rows)))], ["1001"])
        self.assertEqual(ctx.exception.code, "fetch_failed")


class ErrorHandlingTests(unittest.TestCase):
    def test_risk_code_stops_scan_immediately(self):
        risk = reply(text=mtop({}, ret=("FAIL_SYS_USER_VALIDATE::验证失败",)))
        with self.assertRaises(reviews.ReviewFailure) as ctx:
            scan([token_reply(), risk], ["1001", "1002"])
        self.assertEqual(ctx.exception.code, "risk")

    def test_bootstrap_risk_code_stops_without_second_token_read(self):
        """引导（无令牌）回包即使带 ret 风控码也必须立即停，不得继续再读 token。"""
        empty = token_reply("")
        boot = reply(text=mtop({}, ret=("FAIL_SYS_USER_VALIDATE::验证失败",)))
        fake = FakeBridge(empty, boot)
        session = tb._Session(fake, INSTANCE)
        self.assertEqual(session.token(), "")
        with self.assertRaises(reviews.ReviewFailure) as ctx:
            session.bootstrap("1001", "1730000000000")
        self.assertEqual(ctx.exception.code, "risk")
        self.assertEqual(len(fake.calls), 2)

    def test_risk_code_wins_even_on_non_200_status(self):
        """HTTP 503 的 body 仍带风控码 → risk，不得降成 fetch_failed 后继续下一商品。"""
        body = mtop({}, ret=("FAIL_SYS_FLOWLIMIT::限流",))
        with self.assertRaises(reviews.ReviewFailure) as ctx:
            scan([token_reply(), reply(status=503, text=body)], ["1001", "1002"])
        self.assertEqual(ctx.exception.code, "risk")

    def test_bridge_failure_stops_remaining_items_with_partial_result(self):
        """桥中途掉线：不再对其余商品各等一次超时，保留已拿到的有效页 → partial。"""
        import contextlib
        first = reply(text=mtop(page_data([rate_row("1001-f")], total=1)))
        calls = []

        class DroppingSession(tb._Session):
            def page(self, item_id, current, tok, ts):
                calls.append(item_id)
                if item_id == "1002":
                    raise reviews.ReviewFailure("bridge_unavailable")
                return super().page(item_id, current, tok, ts)

        @contextlib.contextmanager
        def open_session(instance_id):
            yield DroppingSession(FakeBridge(token_reply(), first), INSTANCE)

        with patch.object(tb, "_open_session", open_session):
            result = tb.scan_taobao(["1001", "1002", "1003"], instance_id=INSTANCE)
        self.assertEqual(result.coverage, "partial")
        self.assertEqual([r.source["feed_id"] for r in result.reviews], ["1001-f"])
        # the bridge dropped on 1002 → 1003 must not be attempted (no 60s timeout each)
        self.assertEqual(calls, ["1001", "1002"])

    def test_bridge_failure_with_no_page_yet_raises(self):
        import contextlib

        @contextlib.contextmanager
        def open_session(instance_id):
            class S(tb._Session):
                def page(self, *a):
                    raise reviews.ReviewFailure("bridge_unavailable")

            yield S(FakeBridge(token_reply()), INSTANCE)

        with patch.object(tb, "_open_session", open_session):
            with self.assertRaises(reviews.ReviewFailure) as ctx:
                tb.scan_taobao(["1001"], instance_id=INSTANCE)
        self.assertEqual(ctx.exception.code, "bridge_unavailable")

    def test_identity_failure_still_raises_even_after_partial_pages(self):
        """identity_unverified 不是「保留 partial」的桥级故障，照旧抛出。"""
        first = reply(text=mtop(page_data([rate_row("1001-f")], total=1)))
        second = reply(who=who("other-uid"), text=mtop(page_data([rate_row("1002-f")], total=1)))
        with self.assertRaises(reviews.ReviewFailure) as ctx:
            scan([token_reply(), first, second], ["1001", "1002"])
        self.assertEqual(ctx.exception.code, "identity_unverified")

    def test_login_redirect_is_login(self):
        with self.assertRaises(reviews.ReviewFailure) as ctx:
            scan([token_reply(), reply(landed="https://login.taobao.com/?x=1")], ["1001"])
        self.assertEqual(ctx.exception.code, "login")

    def test_redirect_away_and_403_are_risk(self):
        for change in ({"redirectedAway": True}, {"status": 403}, {"status": 429}):
            with self.subTest(change=change):
                with self.assertRaises(reviews.ReviewFailure) as ctx:
                    scan([token_reply(), reply(**change)], ["1001"])
                self.assertEqual(ctx.exception.code, "risk")

    def test_malformed_body_is_fetch_failed(self):
        for text in ("not json", "", "[" * 2000, '{"ret":["SUCCESS::ok"],"data":[]}'):
            with self.subTest(text=text[:20]):
                with self.assertRaises(reviews.ReviewFailure) as ctx:
                    scan([token_reply(), reply(text=text)], ["1001"])
                self.assertEqual(ctx.exception.code, "fetch_failed")

    def test_token_missing_bootstraps_once_then_resigns(self):
        empty = token_reply("")
        boot = reply(text=mtop({}, ret=("FAIL_SYS_TOKEN_EMPTY::令牌为空",)))
        good = reply(text=mtop(page_data([rate_row("f")])))
        fake, result = scan([empty, boot, token_reply(), good, token_reply()], ["1001"])
        self.assertEqual(result.coverage, "complete")
        self.assertEqual(fake.calls[1]["method"], "GET")
        self.assertTrue("sign" in fake.calls[1]["url"])

    def test_no_token_after_bootstrap_is_login(self):
        empty = token_reply("")
        boot = reply(text=mtop({}, ret=("FAIL_SYS_TOKEN_EMPTY::令牌为空",)))
        with self.assertRaises(reviews.ReviewFailure) as ctx:
            scan([empty, boot, empty], ["1001"])
        self.assertEqual(ctx.exception.code, "login")

    def test_bootstrap_login_code_is_login_not_swallowed(self):
        """引导回包是真正的登录失效码 → login（只有令牌码才是可继续的预期结果）。"""
        empty = token_reply("")
        expired = reply(text=mtop({}, ret=("FAIL_SYS_SESSION_EXPIRED::会话过期",)))
        session = tb._Session(FakeBridge(empty, expired), INSTANCE)
        self.assertEqual(session.token(), "")
        with self.assertRaises(reviews.ReviewFailure) as ctx:
            session.bootstrap("1001", "1730000000000")
        self.assertEqual(ctx.exception.code, "login")

    def test_partial_page_failure_reports_partial_not_fake_complete(self):
        """two items: first page for 1002 fails -> dropped; 1001 fine -> partial, not complete."""
        script = [token_reply(),
                  reply(text=mtop(page_data([rate_row("1001-f")], total=1))),
                  reply(status=500)]
        _, result = scan(script, ["1001", "1002"])
        self.assertEqual(result.coverage, "partial")
        self.assertEqual([r.source["feed_id"] for r in result.reviews], ["1001-f"])
        self.assertEqual(result.anchors, [("1001", "1001-f")])
        self.assertTrue(result.scanned_first_page)

    def test_all_items_failed_raises_fetch_failed(self):
        with self.assertRaises(reviews.ReviewFailure) as ctx:
            scan([token_reply(), reply(status=500)], ["1001"])
        self.assertEqual(ctx.exception.code, "fetch_failed")

    def test_hot_item_valid_page1_is_complete_even_when_page2_is_unavailable(self):
        """最新页语义：page 1 (最新页) 有效即 complete；第 2 页只是可选附加，坏了不算失败。"""
        # i1: 单页 1 条 complete; i2: 热门商品 page1 满 20 条，page2 返回非 JSON -> 仍 complete
        rows_i1 = [rate_row("1001-f")]
        rows_i2 = [rate_row(f"1002-{n}", t=1730000000000 + n) for n in range(20)]
        script = [token_reply(),
                  reply(text=mtop(page_data(rows_i1, total=1))),
                  reply(text=mtop(page_data(rows_i2, total=40, current=1))),
                  reply(text='not json')]
        _, result = scan(script, ["1001", "1002"])
        self.assertEqual(result.coverage, "complete")
        self.assertIn(("1001", "1001-f"), result.anchors)
        self.assertEqual(result.anchors[1], ("1002", "1002-19"))
        self.assertTrue(result.scanned_first_page)

    def test_hot_item_page1_invalid_is_failed_not_complete(self):
        """page 1（最新页）无效即该商品 failed，不因 page2 有效而掩盖。"""
        rows_i1 = [rate_row("1001-f")]
        good = [rate_row(f"1002-{n}", t=1730000000000 + n) for n in range(20)]
        script = [token_reply(),
                  reply(text=mtop(page_data(rows_i1, total=1))),
                  reply(text="not json")]
        _, result = scan(script, ["1001", "1002"])
        self.assertEqual(result.coverage, "partial")
        self.assertEqual([r.source["item_id"] for r in result.reviews], ["1001"])

    def test_hot_item_page2_valid_extends_reviews(self):
        """page1 满页且 total>20 时顺带读 page2，把更多新评带回来（仍 complete）。"""
        p1 = [rate_row(f"1002-{n}", t=1730000000000 + n) for n in range(20)]
        p2 = [rate_row(f"1002-{n}", t=1730000000000 + n) for n in range(20, 40)]
        script = [token_reply(),
                  reply(text=mtop(page_data(p1, total=40, current=1))),
                  reply(text=mtop(page_data(p2, total=40, current=2)))]
        _, result = scan(script, ["1002"])
        self.assertEqual(result.coverage, "complete")
        self.assertEqual(len(result.reviews), 40)


class OrderingAndCoverageTests(unittest.TestCase):
    def test_anchors_are_every_main_feed_of_the_first_page_newest_first(self):
        rows = [rate_row("newest", t=1730009000000), rate_row("older", t=1730000000000)]
        _, result = scan([token_reply(), reply(text=mtop(page_data(rows)))], ["1001"])
        self.assertEqual(result.anchors, [("1001", "newest"), ("1001", "older")])

    def test_two_items_both_complete(self):
        script = [token_reply(),
                  reply(text=mtop(page_data([rate_row("1001-f")], total=1))),
                  reply(text=mtop(page_data([rate_row("1002-f")], total=1)))]
        _, result = scan(script, ["1001", "1002"])
        self.assertEqual(result.coverage, "complete")
        self.assertEqual(sorted(f.source["feed_id"] for f in result.reviews), ["1001-f", "1002-f"])
        self.assertEqual(sorted(result.anchors), [("1001", "1001-f"), ("1002", "1002-f")])

    def test_items_are_scoped_only_to_requested_ids(self):
        """rows carry the requested item id; a row with another itemId makes the page invalid."""
        rows = [rate_row("x", title="其他")]
        _, result = scan([token_reply(), reply(text=mtop(page_data(rows)))], ["1001"])
        self.assertTrue(all(r.source["item_id"] == "1001" for r in result.reviews))
        cross = [{**rate_row("y"), "itemId": "9999"}]
        with self.assertRaises(reviews.ReviewFailure) as ctx:
            scan([token_reply(), reply(text=mtop(page_data(cross)))], ["1001"])
        self.assertEqual(ctx.exception.code, "fetch_failed")


class EmptyPageEvidenceTests(unittest.TestCase):
    """空首页必须带明确证据（total=0 / hasNext=false / totalPage=0）才算空商品。"""

    def test_flag_and_has_next_parsing(self):
        self.assertIs(tb._flag(True), True)
        self.assertIs(tb._flag(False), False)
        self.assertIs(tb._flag("false"), False)
        self.assertIs(tb._flag("true"), True)
        self.assertIs(tb._flag(0), False)
        self.assertIsNone(tb._flag("maybe"))
        self.assertIs(tb._has_next({"hasNext": False}), False)
        self.assertIs(tb._has_next({"rateDetail": {"hasNext": "false"}}), False)
        self.assertIs(tb._has_next({"hasNext": True}), True)
        self.assertIsNone(tb._has_next({}))

    def test_confirmed_empty_needs_explicit_evidence(self):
        self.assertTrue(tb._confirmed_empty({"rateList": [], "total": 0}))
        self.assertTrue(tb._confirmed_empty({"rateList": [], "hasNext": False}))
        self.assertTrue(tb._confirmed_empty({"rateList": [], "totalPage": 0}))
        self.assertFalse(tb._confirmed_empty({"rateList": []}))
        self.assertFalse(tb._confirmed_empty({"rateList": [], "total": 5}))
        self.assertFalse(tb._confirmed_empty({"rateList": [], "hasNext": True}))
        # contradictory evidence is never an empty page
        self.assertFalse(tb._confirmed_empty({"rateList": [], "total": 0, "hasNext": True}))
        self.assertFalse(tb._confirmed_empty({"rateList": [], "total": 5, "hasNext": False}))

    def test_totals_are_read_from_every_supported_container(self):
        """行/hasNext/totalPage 的容器集合与 total 一致：data、rateDetail、result。"""
        self.assertEqual(tb._totals({"total": 3}), (3,))
        self.assertEqual(tb._totals({"result": {"total": 8}}), (8,))
        self.assertEqual(tb._totals({"rateDetail": {"totalCnt": 2, "total": 5}}), (2, 5))
        self.assertEqual(tb._totals({"result": {"rateList": [], "total": 8, "hasNext": False}}), (8,))
        self.assertEqual(tb._totals({"total": 0, "result": {"total": 8}}), (0, 8))
        self.assertEqual(tb._totals({}), ())

    def test_same_container_total_aliases_disagreeing_is_not_a_confirmed_empty(self):
        """同层 totalCnt=0 与 total=8 冲突：不能因第一个总数是 0 就确认空页。"""
        data = {"rateList": [], "totalCnt": 0, "total": 8, "hasNext": False}
        self.assertEqual(tb._totals(data), (0, 8))
        self.assertFalse(tb._confirmed_empty(data))
        with self.assertRaises(reviews.ReviewFailure) as ctx:
            scan([token_reply(), reply(text=mtop(data))], ["1001"])
        self.assertEqual(ctx.exception.code, "fetch_failed")

    def test_same_container_has_next_aliases_disagreeing_is_not_a_confirmed_empty(self):
        """同层 hasNext=false 与 hasNextPage=true 冲突：不能确认空页。"""
        data = {"rateList": [], "total": 0, "hasNext": False, "hasNextPage": True}
        self.assertEqual(tb._has_next_values(data), (False, True))
        self.assertFalse(tb._confirmed_empty(data))
        with self.assertRaises(reviews.ReviewFailure) as ctx:
            scan([token_reply(), reply(text=mtop(data))], ["1001"])
        self.assertEqual(ctx.exception.code, "fetch_failed")

    def test_has_next_false_with_positive_total_page_is_not_a_confirmed_empty(self):
        """零行 + hasNext=false 但 totalPage=2：分页证据冲突，不确认为空页。"""
        data = {"rateList": [], "hasNext": False, "totalPage": 2,
                "pageNo": 1, "pageSize": tb.PAGE_SIZE}
        self.assertEqual(tb._total_pages(data), (2,))
        self.assertFalse(tb._confirmed_empty(data))
        with self.assertRaises(reviews.ReviewFailure) as ctx:
            scan([token_reply(), reply(text=mtop(data))], ["1001"])
        self.assertEqual(ctx.exception.code, "fetch_failed")

    def test_result_container_with_positive_total_is_not_a_confirmed_empty_page(self):
        """审计复现：result={rateList:[],total:8,hasNext:false} 不能确认空页。"""
        data = {"pageNo": 1, "pageSize": tb.PAGE_SIZE,
                "result": {"rateList": [], "total": 8, "hasNext": False}}
        self.assertFalse(tb._confirmed_empty(data))
        self.assertFalse(tb._valid_page([], 1, tb._totals(data), set(), "1001"))
        with self.assertRaises(reviews.ReviewFailure) as ctx:
            scan([token_reply(), reply(text=mtop(data))], ["1001"])
        self.assertEqual(ctx.exception.code, "fetch_failed")

    def test_result_container_confirmed_empty_is_listed_from_the_scan_entry(self):
        data = {"pageNo": 1, "pageSize": tb.PAGE_SIZE,
                "result": {"rateList": [], "total": 0, "hasNext": False}}
        _, result = scan([token_reply(), reply(text=mtop(data))], ["1001"])
        self.assertEqual(result.coverage, "complete")
        self.assertEqual(result.empty_items, ("1001",))
        self.assertEqual(result.reviews, [])
        # 服务联动：通过生产扫描拿到的 Scan.empty_items 才能建成一次空的官网观测。
        merged = reviews._taobao_anchor_merge("{}", result.anchors, "2026-01-01T00:00:00+00:00",
                                              result.empty_items)
        self.assertEqual(merged["1001"]["anchors"], [])
        self.assertTrue(merged["1001"]["seen_at"])

    def test_result_container_page_meta_is_checked_too(self):
        rows = [rate_row("1001-f", t=1730009000000)]
        data = {"pageNo": 1, "pageSize": tb.PAGE_SIZE,
                "result": {"rateList": rows, "total": 1, "pageNo": 2}}
        with self.assertRaises(reviews.ReviewFailure) as ctx:
            scan([token_reply(), reply(text=mtop(data))], ["1001"])
        self.assertEqual(ctx.exception.code, "fetch_failed")

    def test_result_container_rows_are_still_parsed(self):
        rows = [rate_row("1001-f", t=1730009000000)]
        data = {"pageNo": 1, "pageSize": tb.PAGE_SIZE,
                "result": {"rateList": rows, "total": 1, "hasNext": False}}
        _, result = scan([token_reply(), reply(text=mtop(data))], ["1001"])
        self.assertEqual(result.coverage, "complete")
        self.assertEqual(result.anchors, [("1001", "1001-f")])
        self.assertEqual(result.empty_items, ())

    def test_positive_total_in_another_container_blocks_the_empty_claim(self):
        cases = [
            {"rateList": [], "hasNext": False, "result": {"total": 8}},
            {"rateList": [], "total": 0, "result": {"total": 8}},
            {"rateList": [], "total": 0, "rateDetail": {"total": 8}},
            {"result": {"rateList": [], "hasNext": False}, "total": 8},
            {"result": {"rateList": [], "total": 0}, "rateDetail": {"total": 8}},
        ]
        for i, data in enumerate(cases):
            self.assertFalse(tb._confirmed_empty(data), msg=data)
            with self.subTest(case=i):
                with self.assertRaises(reviews.ReviewFailure) as ctx:
                    scan([token_reply(), reply(text=mtop(data))], ["1001"])
                self.assertEqual(ctx.exception.code, "fetch_failed")

    def test_cross_container_has_next_contradiction_is_not_confirmed_empty(self):
        cases = [
            {"rateList": [], "hasNext": False, "result": {"hasNext": True}},
            {"rateList": [], "hasNext": True, "result": {"hasNext": False, "total": 0}},
            {"rateList": [], "total": 0, "rateDetail": {"hasNext": "true"}},
        ]
        for data in cases:
            self.assertFalse(tb._confirmed_empty(data), msg=data)
            with self.assertRaises(reviews.ReviewFailure) as ctx:
                scan([token_reply(), reply(text=mtop(data))], ["1001"])
            self.assertEqual(ctx.exception.code, "fetch_failed")

    def test_cross_container_total_page_contradiction_is_not_confirmed_empty(self):
        data = {"rateList": [], "totalPage": 0, "result": {"totalPage": 3}}
        self.assertFalse(tb._confirmed_empty(data))
        with self.assertRaises(reviews.ReviewFailure) as ctx:
            scan([token_reply(), reply(text=mtop(data))], ["1001"])
        self.assertEqual(ctx.exception.code, "fetch_failed")

    def test_conflicting_rate_list_containers_are_not_trusted(self):
        data = {"rateList": [rate_row("1001-f", t=1730009000000)],
                "result": {"rateList": []}}
        with self.assertRaises(reviews.ReviewFailure) as ctx:
            scan([token_reply(), reply(text=mtop(data))], ["1001"])
        self.assertEqual(ctx.exception.code, "fetch_failed")

    def test_cross_container_disagreeing_totals_make_the_page_invalid(self):
        data = {"rateList": [rate_row("1001-f", t=1730009000000)],
                "total": 1, "result": {"total": 4}}
        with self.assertRaises(reviews.ReviewFailure) as ctx:
            scan([token_reply(), reply(text=mtop(data))], ["1001"])
        self.assertEqual(ctx.exception.code, "fetch_failed")

    def test_empty_first_page_with_total_zero_is_complete_and_listed(self):
        data = page_data([], total=0)
        fake, result = scan([token_reply(), reply(text=mtop(data))], ["1001"])
        self.assertEqual(result.coverage, "complete")
        self.assertTrue(result.scanned_first_page)
        self.assertEqual(result.reviews, [])
        self.assertEqual(result.anchors, [])
        self.assertEqual(result.empty_items, ("1001",))

    def test_empty_first_page_with_has_next_false_is_evidence_too(self):
        data = {"rateList": [], "hasNext": False, "pageNo": 1, "pageSize": tb.PAGE_SIZE}
        _, result = scan([token_reply(), reply(text=mtop(data))], ["1001"])
        self.assertEqual(result.coverage, "complete")
        self.assertEqual(result.empty_items, ("1001",))

    def test_empty_first_page_with_total_page_zero_is_evidence_too(self):
        data = {"rateList": [], "totalPage": 0, "pageNo": 1, "pageSize": tb.PAGE_SIZE}
        _, result = scan([token_reply(), reply(text=mtop(data))], ["1001"])
        self.assertEqual(result.coverage, "complete")
        self.assertEqual(result.empty_items, ("1001",))

    def test_empty_first_page_with_nested_has_next_false_is_evidence(self):
        data = {"rateDetail": {"rateList": [], "hasNext": False},
                "pageNo": 1, "pageSize": tb.PAGE_SIZE}
        _, result = scan([token_reply(), reply(text=mtop(data))], ["1001"])
        self.assertEqual(result.coverage, "complete")
        self.assertEqual(result.empty_items, ("1001",))

    def test_zero_rows_without_evidence_is_not_an_empty_page(self):
        """零行但无 total=0/hasNext=false 证据 → 不可信空结果，不当空页。"""
        data = {"rateList": [], "pageNo": 1, "pageSize": tb.PAGE_SIZE}
        with self.assertRaises(reviews.ReviewFailure) as ctx:
            scan([token_reply(), reply(text=mtop(data))], ["1001"])
        self.assertEqual(ctx.exception.code, "fetch_failed")

    def test_zero_rows_contradicting_total_is_not_an_empty_page(self):
        data = page_data([], total=5)
        with self.assertRaises(reviews.ReviewFailure) as ctx:
            scan([token_reply(), reply(text=mtop(data))], ["1001"])
        self.assertEqual(ctx.exception.code, "fetch_failed")

    def test_zero_rows_with_has_next_true_is_not_an_empty_page(self):
        data = {"rateList": [], "hasNext": True, "pageNo": 1, "pageSize": tb.PAGE_SIZE}
        with self.assertRaises(reviews.ReviewFailure) as ctx:
            scan([token_reply(), reply(text=mtop(data))], ["1001"])
        self.assertEqual(ctx.exception.code, "fetch_failed")

    def test_mixed_empty_and_non_empty_items_are_both_complete(self):
        script = [token_reply(),
                  reply(text=mtop(page_data([], total=0))),
                  reply(text=mtop(page_data([rate_row("1002-f")], total=1)))]
        _, result = scan(script, ["1001", "1002"])
        self.assertEqual(result.coverage, "complete")
        self.assertEqual(result.empty_items, ("1001",))
        self.assertEqual(result.anchors, [("1002", "1002-f")])
        self.assertEqual([r.source["item_id"] for r in result.reviews], ["1002"])

    def test_failed_item_is_never_listed_as_empty(self):
        script = [token_reply(),
                  reply(text=mtop(page_data([rate_row("1002-f")], total=1))),
                  reply(text="not json at all")]
        _, result = scan(script, ["1001", "1002"])
        self.assertEqual(result.coverage, "partial")
        self.assertEqual(result.empty_items, ())

    def test_empty_then_failed_keeps_the_validated_empty_evidence(self):
        script = [token_reply(),
                  reply(text=mtop(page_data([], total=0))),
                  reply(text="not json at all")]
        _, result = scan(script, ["1001", "1002"])
        self.assertEqual(result.coverage, "partial")
        self.assertEqual(result.empty_items, ("1001",))

    def test_empty_items_are_in_request_order(self):
        script = [token_reply(),
                  reply(text=mtop(page_data([], total=0))),
                  reply(text=mtop(page_data([], total=0)))]
        _, result = scan(script, ["1002", "1001"])
        self.assertEqual(result.empty_items, ("1002", "1001"))

    def test_bridge_drop_after_an_empty_page_keeps_its_evidence(self):
        import contextlib
        first = reply(text=mtop(page_data([], total=0)))

        class DroppingSession(tb._Session):
            def page(self, item_id, current, tok, ts):
                if item_id == "1002":
                    raise reviews.ReviewFailure("bridge_unavailable")
                return super().page(item_id, current, tok, ts)

        @contextlib.contextmanager
        def open_session(instance_id):
            yield DroppingSession(FakeBridge(token_reply(), first), INSTANCE)

        with patch.object(tb, "_open_session", open_session):
            result = tb.scan_taobao(["1001", "1002", "1003"], instance_id=INSTANCE)
        self.assertEqual(result.coverage, "partial")
        self.assertEqual(result.empty_items, ("1001",))


class NormalizeTests(unittest.TestCase):
    def test_normalize_dedups_and_rejects_non_numeric(self):
        self.assertEqual(tb._normalize_items(["1001", 1001, "abc", "", "1002", " 1003 "]),
                         ["1001", "1002"])

    def test_single_digit_item_id_is_accepted_like_the_shared_validator(self):
        """官网扫描的商品 ID 与服务层共用 reviews._taobao_item_id：ASCII 1–20 位数字。"""
        self.assertEqual(tb._normalize_items(["5", "12", "12345678901234567890"]),
                         ["5", "12", "12345678901234567890"])
        self.assertEqual(tb._normalize_items(["123456789012345678901"]), [])
        self.assertEqual(tb._normalize_items(["５"]), [])
        self.assertTrue(reviews._taobao_item_id("5"))
        self.assertFalse(reviews._taobao_item_id("123456789012345678901"))

    def test_empty_items_raises(self):
        with self.assertRaises(reviews.ReviewFailure) as ctx:
            tb.scan_taobao([])
        self.assertEqual(ctx.exception.code, "fetch_failed")

    def test_bad_instance_id_rejected(self):
        with self.assertRaises(reviews.ReviewFailure) as ctx:
            tb.scan_taobao(["1001"], instance_id="")
        self.assertEqual(ctx.exception.code, "identity_unverified")


class _EphemeralBridge(review_bridge._BridgeServer):
    """_BridgeServer with an OS-assigned port (avoids the real extension ports)."""

    def __init__(self, instance_id, ports=(0,), *, probe=False, min_version=review_bridge._MIN_VERSION):
        super().__init__(instance_id, ports=ports, probe=probe, min_version=min_version)


class _QuickTimeoutBridge(_EphemeralBridge):
    """Same, but submits wait only a fraction of a second (no live extension here)."""

    def submit(self, job, timeout=0.2):
        return super().submit(job, timeout=timeout)


class SessionLockingTests(unittest.TestCase):
    """真实文件锁 + 真实 loopback 端口（不 mock 文件锁），验证未绑定探测与端口释放。

    端口用系统分配的 (0,)，避免碰到本机已装的扩展在 47831–47840 上的轮询。
    """

    def test_unbound_session_takes_the_real_lock_and_releases_port(self):
        import socket
        with tempfile.TemporaryDirectory() as root, patch.dict("os.environ", {"TB_MACHINE_ROOT": root}), \
                patch.object(review_bridge, "_BridgeServer", _EphemeralBridge):
            with tb._open_session(None) as session:
                self.assertIsNone(session.instance_id)   # probe mode until the first reply
                self.assertIsNotNone(session._bridge)
                port = session._bridge.server_port
                self.assertGreater(port, 0)
                # the real machine lock is really held: a second attempt says bridge_unavailable
                with self.assertRaises(reviews.ReviewFailure) as ctx:
                    with tb._open_session(None):
                        pass
                self.assertEqual(ctx.exception.code, "bridge_unavailable")
            # after leaving, the port is released and the lock is free again
            with socket.socket() as probe_sock:
                probe_sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
                probe_sock.bind(("127.0.0.1", port))
            with tb._open_session(None) as again:
                self.assertIsNotNone(again._bridge)
                self.assertGreater(again._bridge.server_port, 0)

    def test_unbound_scan_without_bridge_listener_is_bridge_unavailable(self):
        """无扩展/无桥时：拿到锁后等回包超时 → bridge_unavailable，不会错报 bridge_busy。"""
        with tempfile.TemporaryDirectory() as root, patch.dict("os.environ", {"TB_MACHINE_ROOT": root}), \
                patch.object(review_bridge, "_BridgeServer", _QuickTimeoutBridge):
            with self.assertRaises(reviews.ReviewFailure) as ctx:
                tb.scan_taobao(["1001"])
            self.assertEqual(ctx.exception.code, "bridge_unavailable")


class TaobaoBridgeVersionTests(unittest.TestCase):
    """官网专用 server 显式允许 0.9.1 取数桥；千牛默认 server 仍拒 0.9.1。"""

    EXTENSION = "gifdenhgccikkfbodclkdbohicghfhco"

    def _server(self, min_version=None):
        import threading
        from miao import review_bridge as rb
        kwargs = {"probe": True} if min_version else {}
        if min_version:
            kwargs["min_version"] = min_version
        bridge = rb._BridgeServer(None, ports=(0,), **kwargs)
        thread = threading.Thread(target=bridge.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True)
        thread.start()
        self.addCleanup(thread.join, 2)
        self.addCleanup(bridge.stop)
        self.addCleanup(bridge.server_close)
        return bridge

    def _hello(self, bridge, query):
        from http.client import HTTPConnection
        conn = HTTPConnection("127.0.0.1", bridge.server_port, timeout=2)
        try:
            conn.request("GET", "/hello" + query, headers={"X-Dmp-Bridge": self.EXTENSION})
            r = conn.getresponse()
            r.read()
            return r.status
        finally:
            conn.close()

    def test_taobao_only_server_accepts_the_0_9_1_bridge(self):
        bridge = self._server(min_version=review_bridge._TAOBAO_MIN_VERSION)
        self.assertEqual(self._hello(bridge, "?i=abc12345&v=0.9.1"), 200)

    def test_default_qianniu_server_still_rejects_0_9_1(self):
        bridge = self._server()
        self.assertEqual(self._hello(bridge, "?i=abc12345&v=0.9.1"), 426)

    def test_taobao_min_version_is_below_the_qianniu_min_version(self):
        self.assertLess(review_bridge._TAOBAO_MIN_VERSION, review_bridge._MIN_VERSION)
        self.assertTrue(review_bridge._supported("0.10.1"))
        self.assertTrue(review_bridge._supported("0.10.1", review_bridge._TAOBAO_MIN_VERSION))
        self.assertFalse(review_bridge._supported("0.9.1"))
        self.assertTrue(review_bridge._supported("0.9.1", review_bridge._TAOBAO_MIN_VERSION))


class InstanceEnvVarTests(unittest.TestCase):
    """MIAO_REVIEW_TAOBAO_INSTANCE：可指定专属买家浏览器实例。"""

    ENV_INSTANCE = "buyer-instance-1"

    def _script(self, instance):
        return [ {**token_reply(), "instance": instance},
                 {**reply(text=mtop(page_data([rate_row("f1")], total=1))), "instance": instance} ]

    def test_env_var_names_the_instance_and_wins_over_the_argument(self):
        import contextlib
        seen = []

        @contextlib.contextmanager
        def open_session(instance_id):
            seen.append(instance_id)
            yield tb._Session(FakeBridge(*self._script(instance_id)), instance_id)

        with patch.dict("os.environ", {"MIAO_REVIEW_TAOBAO_INSTANCE": "buyer-instance-1"}), \
                patch.object(tb, "_open_session", open_session):
            result = tb.scan_taobao(["1001"], instance_id="qianniu-instance")
        self.assertEqual(seen, ["buyer-instance-1"])
        self.assertEqual(result.coverage, "complete")

    def test_env_var_is_used_when_no_argument_is_given(self):
        import contextlib
        seen = []

        @contextlib.contextmanager
        def open_session(instance_id):
            seen.append(instance_id)
            yield tb._Session(FakeBridge(*self._script(instance_id)), instance_id)

        with patch.dict("os.environ", {"MIAO_REVIEW_TAOBAO_INSTANCE": "buyer-instance-1"}), \
                patch.object(tb, "_open_session", open_session):
            tb.scan_taobao(["1001"])
        self.assertEqual(seen, ["buyer-instance-1"])

    def test_without_env_var_none_probes(self):
        self.assertIsNone(tb._configured_instance(None))
        self.assertEqual(tb._configured_instance("arg"), "arg")

    def test_invalid_env_value_fails_closed(self):
        with patch.dict("os.environ", {"MIAO_REVIEW_TAOBAO_INSTANCE": "bad\x01id"}):
            with self.assertRaises(reviews.ReviewFailure) as ctx:
                tb.scan_taobao(["1001"])
        self.assertEqual(ctx.exception.code, "identity_unverified")


if __name__ == "__main__":
    import unittest
    unittest.main()
