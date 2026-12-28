"""Offline tests for miao.competitor_source (synthetic fixtures only).

No test opens Chrome, reads real cookies/tokens, or touches the network.
"""
from __future__ import annotations

from contextlib import contextmanager, nullcontext
import copy
import hashlib
import json
import threading
import time
import unicodedata
import unittest
from unittest.mock import patch

from miao import competitor_source as cs
from miao import review_bridge
from miao.reviews import ReviewFailure
from miao.task_control import TaskCancelled

INSTANCE = "buyer-instance-01"
UID = "buyer-uid-1"
ITEM_ID = "1088705488446"
TMALL_URL = "https://detail.tmall.com/item.htm?id=" + ITEM_ID
TAOBAO_URL = "https://item.taobao.com/item.htm?id=123456"

_PROBE_RATIOS = {
    "main-1.jpg": "3x4",
    "main-2.jpg": "3x4",
    "main-3.jpg": "3x4",
    "main-4.jpg": "3x4",
    "main-5.jpg": "3x4",
    "O1CN01vRmxz0Jr4JG1chua": "1x1",
    "O1CN01A5KSUI68zRJ1chua": "1x1",
    "O1CN01tall": "3x4",
    "a-square.jpg": "1x1",
    "a-tall.jpg": "3x4",
}


def fake_probe(url):
    for needle, ratio in _PROBE_RATIOS.items():
        if needle in url:
            return ratio
    return None


def who(uid=UID, nick="b***r"):
    return {"uid": uid, "nick": nick}


def reply(**changes):
    base = {"instance": INSTANCE, "who": who(), "status": 200, "text": ""}
    base.update(changes)
    return base


def payload(**changes):
    item = {
        "itemId": ITEM_ID,
        "title": "合成暖手宝",
        "images": [
            "//img.alicdn.com/bao/uploaded/main-1.jpg?spm=a.b.c",
            "https://img.alicdn.com/bao/uploaded/main-2.jpg?track=1#frag",
        ],
        "video": {"videoUrl": "//cloud.video.taobao.com/play/u/1/p/1/e/6/t/1/v.mp4?token=x"},
    }
    props = [
        {"pid": "100", "name": "型号", "values": [
            {"vid": "101", "name": "Ultra"},
            {"vid": "102", "name": "Pro"},
        ]},
        {"pid": "200", "name": "颜色", "values": [
            {"vid": "201", "name": "象牙白",
             "image": "//img.alicdn.com/bao/uploaded/sku-white.jpg?spm=1"},
            {"vid": "202", "name": "海棠粉",
             "image": "https://img.alicdn.com/bao/uploaded/sku-pink.jpg"},
        ]},
        {"pid": "300", "name": "说明选项", "values": [
            {"vid": "301", "name": "警惕仿款",
             "image": "https://img.alicdn.com/bao/uploaded/desc-1.jpg"},
        ]},
    ]
    skus = [
        {"skuId": "9001", "propPath": "100:101;200:201"},
        {"skuId": "9002", "propPath": "100:102;200:202"},
        {"skuId": "9003", "propPath": "300:301"},
    ]
    sku2info = {
        "0": {"price": {"priceTitle": "价格", "priceMoney": 0, "priceText": "29.9-35.9"}},
        "9001": {
            "price": {"priceTitle": "价格", "priceMoney": 2990, "priceText": "29.9"},
            "subPrice": {"priceTitle": "原价", "priceMoney": 3990, "priceText": "39.9"},
        },
        "9002": {
            "price": {"priceTitle": "价格", "priceMoney": "3590", "priceText": "35.9"},
        },
    }
    data = {"item": item, "skuBase": {"props": props, "skus": skus},
            "skuCore": {"sku2info": sku2info}}
    data.update(changes)
    return data


def html_with(data, script=None):
    raw = json.dumps(data, ensure_ascii=False)
    body = script(raw) if script else "window.__INIT_DATA__ = " + raw + ";"
    return ("<!doctype html><html><head><title>商品</title></head><body>"
            "<script>" + body + "</script></body></html>")


def ice_payload():
    res = {
        "seller": {"shopId": "303289203", "sellerId": "2220594802022"},
        "item": {
            "itemId": ITEM_ID,
            "title": "ICE 合成暖手宝",
            "images": [
                "https://img.alicdn.com/imgextra/i1/2220594802022/main-1.jpg",
                "https://img.alicdn.com/imgextra/i4/2220594802022/main-2.jpg",
                "https://img.alicdn.com/imgextra/i2/2220594802022/main-3.jpg",
                "https://img.alicdn.com/imgextra/i2/2220594802022/main-4.jpg",
                "https://img.alicdn.com/imgextra/i2/2220594802022/main-5.jpg",
            ],
            "videos": [{
                "itemId": ITEM_ID,
                "videoId": "3480080426220251",
                "url": "https://cloud.video.taobao.com/play/u/2220594802022/p/2/e/6/t/1/3480080426220251.mp4?appKey=38829",
                "spatialVideoDimension": "3:4",
            }],
        },
        "skuBase": {
            "props": [{
                "pid": "-1",
                "name": "商品规格",
                "values": [
                    {"vid": "-32", "name": "磁吸二合一【Pro象牙白】",
                     "image": "https://gw.alicdn.com/bao/uploaded/i2/prop-white.png"},
                    {"vid": "-29", "name": "磁吸二合一【Ultra象牙白】",
                     "image": "https://gw.alicdn.com/bao/uploaded/i2/prop-ultra.png"},
                ],
            }],
            "skus": [
                {"skuId": "6150713285437", "propPath": "-1:-32"},
                {"skuId": "6314856403517", "propPath": "-1:-29",
                 "skuImages": ["https://gw.alicdn.com/bao/uploaded/i4/sku-ultra.png"]},
            ],
        },
        "skuCore": {"sku2info": {
            "0": {"price": {"priceTitle": "起价", "priceMoney": "16800", "priceText": "168"}},
            "6150713285437": {
                "price": {"priceTitle": "优惠前", "priceMoney": "18800", "priceText": "188"},
                "subPrice": {"priceTitle": "券后", "priceMoney": "13900", "priceText": "139"},
            },
            "6314856403517": {
                "price": {"priceTitle": "优惠前", "priceMoney": "18800", "priceText": "188"},
                "subPrice": {"priceTitle": "券后", "priceMoney": "13900", "priceText": "139"},
            },
        }},
        "pcTrade": {"pcBuyParams": {
            "photo_url": "i4/2220594802022/O1CN01vRmxz0Jr4JG1chua_!!4611686018427383142-0-item_pic.jpg",
        }},
    }
    return {"appData": None, "loaderData": {"home": {"data": {"res": res}}}}


class FakeBridge:
    def __init__(self, *replies, version=None):
        self.replies = list(replies)
        self.calls = []
        self.timeouts = []
        self.version = version

    def submit(self, job, timeout=None):
        self.calls.append(job)
        self.timeouts.append(timeout)
        if not self.replies:
            raise AssertionError("unexpected bridge submit")
        item = self.replies.pop(0)
        if isinstance(item, Exception):
            raise item
        return item


def fetch(reply_obj, *, url=TMALL_URL, instance=INSTANCE, uid=UID,
          probe_reply=None, expected_buyer_fingerprint=None):
    if probe_reply is None:
        probe_reply = {
            "instance": instance,
            "who": who(uid=uid),
            "value": "tracknick-cookie-value-must-stay-in-memory",
        }
    fake = FakeBridge(probe_reply, reply_obj)
    if expected_buyer_fingerprint is None:
        expected_buyer_fingerprint = cs.buyer_fingerprint(uid)

    @contextmanager
    def open_bridge(instance_id):
        assert instance_id == instance
        yield fake

    with patch.object(cs, "_open_bridge", open_bridge):
        return fake, cs.fetch_competitor(
            url, buyer_instance=instance,
            expected_buyer_fingerprint=expected_buyer_fingerprint)


def page_probe(uid=UID):
    return {"instance": INSTANCE, "who": who(uid=uid)}


def page_get(html, *, uid=UID):
    return reply(text=html, who=who(uid=uid))


def page_reply(page=None, **changes):
    base = {"instance": INSTANCE, "who": who()}
    if page is not None:
        base["page"] = page
    base.update(changes)
    return base


def item_page(**changes):
    page = {
        "kind": "item",
        "item_id": ITEM_ID,
        "host": "detail.tmall.com",
        "selected_sku_id": "9001",
        "price": "29.90",
        "price_label": "优惠前",
        "sale_price": "39.90",
        "sale_price_label": "券后",
        "price_scope": "sku",
        "display": {
            "price": "29.90", "price_label": "优惠前",
            "sale_price": "39.90", "sale_price_label": "券后", "range": False,
        },
        "sku_ids": ["9001", "9002", "9003"],
        "sku_count": 3,
        "all_prices": [],
        "visible_spec_prices": [],
        "shop_id": None,
    }
    page.update(changes)
    return page


def shop_page(**changes):
    page = {
        "kind": "shop",
        "item_id": ITEM_ID,
        "host": "shop303289203.taobao.com",
        "shop_id": "303289203",
        "card_item_id": ITEM_ID,
        "image_url": (
            "https://gw.alicdn.com/imgextra/"
            "O1CN01A5KSUI68zRJ1chua_!!2220594802022.jpg"),
        "image_url_source": "dom_optimized_stripped",
        "verified": True,
    }
    page.update(changes)
    return page


def complete_payload():
    data = payload()
    data["skuCore"]["sku2info"]["9002"]["subPrice"] = {
        "priceTitle": "券后", "priceMoney": "3000", "priceText": "30",
    }
    data["skuCore"]["sku2info"]["9003"] = {
        "price": {"priceTitle": "优惠前", "priceMoney": "4800", "priceText": "48"},
        "subPrice": {"priceTitle": "券后", "priceMoney": "4000", "priceText": "40"},
    }
    return data


def fixture_14_payload():
    """Compact sanitized fixture matching the extension's 14-SKU sample."""
    entries = [
        ("6321984683627", "介绍→型号一", "188", "139"),
        ("6150103964421", "介绍→型号二", "188", "139"),
        ("6314856403517", "Ultra 象牙白", "188", "139"),
        ("6314856403518", "Ultra 海棠粉", "188", "139"),
        ("6314856403519", "Ultra 雾霾蓝", "188", "139"),
        ("6150713285437", "Pro 象牙白", "168", "119"),
        ("6150713285438", "Pro 海棠粉", "168", "119"),
        ("6150713285439", "Pro 雾霾蓝", "168", "119"),
        ("6324215162872", "介绍→型号三", "188", "139"),
        ("6316224727622", "礼盒 象牙白", "208", "159"),
        ("6316224727623", "礼盒 海棠粉", "208", "159"),
        ("6316224727624", "礼盒 雾霾蓝", "208", "159"),
        ("6150103964422", "介绍→型号四", "188", "139"),
        ("6150103964423", "介绍→型号五", "188", "139"),
    ]
    props = [{"pid": "-1", "name": "商品规格", "values": []}]
    skus = []
    for index, (sku_id, name, _price, _sale) in enumerate(entries):
        vid = str(-100 - index)
        props[0]["values"].append({
            "vid": vid, "name": name,
            "image": "https://gw.alicdn.com/bao/uploaded/i2/prop-%d.png" % index,
        })
        skus.append({"skuId": sku_id, "propPath": "-1:" + vid})
    data = payload()
    data["seller"] = {"shopId": "303289203"}
    data["skuBase"] = {"props": props, "skus": skus}
    data["skuCore"] = {"sku2info": {
        "0": {
            "price": {
                "priceTitle": "优惠前", "priceMoney": "16800",
                "priceText": "168", "priceDesc": "起",
            },
            "subPrice": {
                "priceTitle": "券后", "priceMoney": "11900",
                "priceText": "119起",
            },
        },
    }}
    return data, entries


def page_bridge(pages, *, html=None, version="0.10.4", probe_uid=UID):
    if html is None:
        html = html_with(payload())
    return FakeBridge(
        page_probe(probe_uid), page_get(html, uid=probe_uid), *pages,
        version=version)


def fetch_against(fake, *, url=TMALL_URL, sleep=None, uid=UID, rendered=True):
    @contextmanager
    def open_bridge(instance_id):
        assert instance_id == INSTANCE
        yield fake

    sleeper = (lambda _seconds: None) if sleep is None else sleep
    with patch.object(cs, "_open_bridge", open_bridge), \
            patch.object(cs, "_probe_image_ratio", side_effect=fake_probe), \
            patch.object(cs.time, "sleep", side_effect=sleeper):
        return cs.fetch_competitor(
            url, buyer_instance=INSTANCE,
            expected_buyer_fingerprint=cs.buyer_fingerprint(uid), rendered=rendered)


class UrlNormalizationTests(unittest.TestCase):
    def test_canonical_urls_drop_tracking_and_fragments(self):
        self.assertEqual(
            cs.normalize_item_url(
                "https://detail.tmall.com/item.htm?spm=a.b.c&id=" + ITEM_ID
                + "&skuId=99&ali_trackid=x#detail"),
            (ITEM_ID, "https://detail.tmall.com/item.htm?id=" + ITEM_ID))
        self.assertEqual(
            cs.normalize_item_url("https://item.taobao.com/item.htm?id=123456&ns=1"),
            ("123456", "https://item.taobao.com/item.htm?id=123456"))
        self.assertEqual(
            cs.normalize_item_url("HTTPS://DETAIL.TMALL.COM/item.htm?id=42"),
            ("42", "https://detail.tmall.com/item.htm?id=42"))

    def test_bad_urls_raise_value_error(self):
        bad = [
            "", "item.taobao.com/item.htm?id=1", "http://detail.tmall.com/item.htm?id=1",
            "https://evil.example/item.htm?id=1", "https://detail.tmall.com.evil/item.htm?id=1",
            "https://detail.tmall.com/item.htm", "https://detail.tmall.com/item.htm?spm=1",
            "https://detail.tmall.com/item.htm?id=abc", "https://detail.tmall.com/item.htm?id=1&id=2",
            "https://detail.tmall.com/item.htm?id=123456789012345678901",
            "https://detail.tmall.com/other.htm?id=1",
            "https://detail.tmall.com:8443/item.htm?id=1",
            "https://user:pass@detail.tmall.com/item.htm?id=1",
            "https://detail.tmall.hk/item.htm?id=1",
            " https://detail.tmall.com/item.htm?id=1",
            "https://detail.tmall.com/item.htm?id=1\n",
            "javascript:alert(1)", 123,
        ]
        for raw in bad:
            with self.subTest(raw=raw), self.assertRaises(ValueError):
                cs.normalize_item_url(raw)


class ParsingTests(unittest.TestCase):
    def setUp(self):
        self._real_probe = cs._probe_image_ratio
        self._probe_patch = patch.object(cs, "_probe_image_ratio", side_effect=fake_probe)
        self._probe_patch.start()

    def tearDown(self):
        self._probe_patch.stop()

    def test_parses_known_fields_prices_sku_images_and_explanatory_item(self):
        result = cs._parse_page(html_with(payload()), ITEM_ID)
        self.assertEqual(result["title"], "合成暖手宝")
        self.assertEqual(result["main_images_3x4"], [
            "https://img.alicdn.com/bao/uploaded/main-1.jpg",
            "https://img.alicdn.com/bao/uploaded/main-2.jpg",
        ])
        self.assertEqual(result["main_images_1x1"], [])
        self.assertEqual(result["main_video_url"],
                         "https://cloud.video.taobao.com/play/u/1/p/1/e/6/t/1/v.mp4")
        self.assertIn("main_images_1x1", result["missing"])
        skus = result["skus"]
        self.assertEqual([s["sku_id"] for s in skus], ["9001", "9002", "9003"])
        self.assertEqual(skus[0]["name"], "Ultra 象牙白")
        self.assertEqual(skus[0]["image_url"],
                         "https://img.alicdn.com/bao/uploaded/sku-white.jpg")
        self.assertEqual(skus[0]["price"], "29.90")
        self.assertEqual(skus[0]["price_label"], "价格")
        self.assertEqual(skus[0]["sale_price"], "39.90")
        self.assertEqual(skus[0]["sale_price_label"], "原价")
        self.assertEqual(skus[1]["price"], "35.90")
        self.assertIsNone(skus[1]["sale_price"])
        # 说明选项保留页面标签、图片，但无价格保持 null，绝不转成 0。
        self.assertEqual(skus[2]["name"], "警惕仿款")
        self.assertEqual(skus[2]["image_url"],
                         "https://img.alicdn.com/bao/uploaded/desc-1.jpg")
        self.assertIsNone(skus[2]["price"])
        self.assertIsNone(skus[2]["sale_price"])
        self.assertIn("sku_price", result["missing"])
        self.assertIn("sku_sale_price", result["missing"])
        self.assertEqual(set(result), {
            "title", "shop_name", "shop_icon",
            "main_images_1x1", "main_images_3x4", "main_video_url", "skus",
            "category_id", "missing",
        })
        blob = json.dumps(result, ensure_ascii=False)
        for secret in ("spm=", "token=", "buyer-uid", "cookie", "raw"):
            self.assertNotIn(secret, blob)

    def test_media_ratio_uses_field_and_dimension_evidence_never_sku_images(self):
        data = payload()
        data.pop("skuBase")
        data.pop("skuCore")
        data["item"] = {
            "itemId": ITEM_ID,
            "title": "比例测试",
            "images": [
                {"url": "https://img.alicdn.com/a-square.jpg", "width": 800, "height": 800},
                {"url": "https://img.alicdn.com/a-tall.jpg", "width": 1440, "height": 1920},
                {"url": "https://img.alicdn.com/a-wide.jpg", "width": 1600, "height": 900},
                {"url": "https://evil.example/a.jpg", "width": 800, "height": 800},
                "http://img.alicdn.com/plain-http.jpg",
            ],
            "squareImages": ["//img.alicdn.com/from-square-field.jpg?spm=x"],
            "images3x4": ["https://img.alicdn.com/from-3x4-field.jpg"],
        }
        result = cs._parse_page(html_with(data), ITEM_ID)
        self.assertEqual(result["main_images_1x1"], [
            "https://img.alicdn.com/a-square.jpg",
            "https://img.alicdn.com/from-square-field.jpg",
        ])
        self.assertEqual(result["main_images_3x4"], [
            "https://img.alicdn.com/a-tall.jpg",
            "https://img.alicdn.com/from-3x4-field.jpg",
        ])
        self.assertNotIn("evil.example", json.dumps(result))
        self.assertNotIn("plain-http", json.dumps(result))
        self.assertNotIn("a-wide", json.dumps(result))

    def test_square_images_in_sku_props_only_fill_sku_image_url(self):
        data = payload()
        data["item"].pop("video", None)
        result = cs._parse_page(html_with(data), ITEM_ID)
        self.assertEqual(result["main_images_1x1"], [])
        self.assertIn("main_images_1x1", result["missing"])
        self.assertEqual(result["main_video_url"], None)
        self.assertIn("main_video_url", result["missing"])
        self.assertTrue(all(s["image_url"] and "img.alicdn.com" in s["image_url"]
                            for s in result["skus"]))

    def test_main_video_ignores_sku_and_detail_videos(self):
        data = payload()
        data["item"]["video"] = None
        data["item"]["videos"] = [
            {"videoUrl": "https://cloud.video.taobao.com/sku-mp4/v.mp4", "isMain": False},
            {"videoUrl": "https://cloud.video.taobao.com/main/v.mp4", "isMain": True},
        ]
        data["item"]["videoDetail"] = {"videoUrl": "https://cloud.video.taobao.com/detail.mp4"}
        data["skuBase"]["props"][0]["values"][0]["video"] = {
            "videoUrl": "https://cloud.video.taobao.com/sku-only.mp4"}
        result = cs._parse_page(html_with(data), ITEM_ID)
        self.assertEqual(result["main_video_url"],
                         "https://cloud.video.taobao.com/main/v.mp4")
        self.assertNotIn("sku-only", json.dumps(result))
        self.assertNotIn("detail.mp4", json.dumps(result))

    def test_missing_fields_are_explicit_not_fabricated(self):
        result = cs._parse_page(html_with({"item": {"itemId": ITEM_ID, "title": "只有标题"}}), ITEM_ID)
        self.assertEqual(result["main_images_1x1"], [])
        self.assertEqual(result["main_images_3x4"], [])
        self.assertIsNone(result["main_video_url"])
        self.assertEqual(result["skus"], [])
        self.assertEqual(result["missing"], [
            "main_images_1x1", "main_images_3x4", "main_video_url", "skus",
        ])

    def test_missing_price_is_null_never_zero_and_price_text_fallback(self):
        data = payload()
        data["skuCore"]["sku2info"] = {
            "0": {"price": {"priceTitle": "价格", "priceMoney": 0, "priceText": "29.9-35.9"}},
            "9001": {"price": {"priceTitle": "价格", "priceMoney": 0}} ,
            "9002": {"price": {"priceTitle": "价格", "priceMoney": None, "priceText": "¥35.9起"}},
            "9003": {"price": {"priceTitle": "价格", "priceText": "29.9-59.9"}},
        }
        result = cs._parse_page(html_with(data), ITEM_ID)
        prices = [s["price"] for s in result["skus"]]
        self.assertEqual(prices, [None, None, None])
        self.assertNotIn("0.00", json.dumps(result))
        self.assertEqual(result["missing"].count("sku_price"), 1)
        self.assertEqual(result["missing"].count("sku_sale_price"), 1)

    def test_exact_price_text_works_but_starting_price_description_is_rejected(self):
        data = payload()
        data["skuCore"]["sku2info"] = {
            "9001": {
                "price": {"priceTitle": "优惠前", "priceMoney": 0, "priceText": "¥35.90"},
                "subPrice": {"priceTitle": "券后", "priceMoney": 0, "priceText": "39.90"},
            },
            "9002": {
                "price": {"priceTitle": "起价", "priceDesc": "起",
                          "priceMoney": "3900", "priceText": "39"},
                "subPrice": {"priceTitle": "起", "priceText": "¥39.9起"},
            },
            "9003": {
                "price": {"priceTitle": "价格", "priceText": "29.9-59.9"},
                "subPrice": {"priceTitle": "券后", "priceMoney": "3990"},
            },
        }
        result = cs._parse_page(html_with(data), ITEM_ID)
        skus = {s["sku_id"]: s for s in result["skus"]}
        self.assertEqual(skus["9001"]["price"], "35.90")
        self.assertEqual(skus["9001"]["sale_price"], "39.90")
        self.assertIsNone(skus["9002"]["price"])
        self.assertIsNone(skus["9002"]["sale_price"])
        self.assertIsNone(skus["9003"]["price"])
        self.assertEqual(skus["9003"]["sale_price"], "39.90")
        # 9002 缺精确价和券后价；9003 仅缺精确价。
        self.assertIn("sku_price", result["missing"])
        self.assertIn("sku_sale_price", result["missing"])

    def test_explicit_price_range_or_ambiguous_comma_is_not_an_exact_price(self):
        data = payload()
        data["skuCore"]["sku2info"] = {
            "9001": {
                "price": {"priceTitle": "价格", "priceMoney": 2990,
                          "priceText": "29.90-39.90"},
                "subPrice": {"priceTitle": "券后", "priceMoney": 1990,
                             "priceText": "19.90~29.90"},
            },
            "9002": {
                "price": {"priceTitle": "价格", "priceMoney": 0,
                          "priceText": "29,90"},
                "subPrice": {"priceTitle": "券后", "priceMoney": 0,
                             "priceText": "19,90"},
            },
            "9003": {
                "price": {"priceTitle": "价格", "priceMoney": "129900",
                          "priceText": "1,299.00"},
                "subPrice": {"priceTitle": "券后", "priceDesc": "29.90-39.90",
                             "priceMoney": 1990},
            },
        }
        result = cs._parse_page(html_with(data), ITEM_ID)
        skus = {s["sku_id"]: s for s in result["skus"]}
        self.assertIsNone(skus["9001"]["price"])
        self.assertIsNone(skus["9001"]["sale_price"])
        self.assertIsNone(skus["9002"]["price"])
        self.assertIsNone(skus["9002"]["sale_price"])
        self.assertEqual(skus["9003"]["price"], "1299.00")
        self.assertIsNone(skus["9003"]["sale_price"])
        self.assertIn("sku_price", result["missing"])
        self.assertIn("sku_sale_price", result["missing"])

    def test_ambiguous_comma_in_money_is_rejected(self):
        data = payload()
        data["skuCore"]["sku2info"] = {
            "9001": {"price": {"priceTitle": "价格", "priceMoney": "29,90"}},
            "9002": {"price": {"priceTitle": "价格", "priceMoney": "3,590"}},
            "9003": {"price": {"priceTitle": "价格", "priceMoney": "2,990"}},
        }
        result = cs._parse_page(html_with(data), ITEM_ID)
        skus = {s["sku_id"]: s for s in result["skus"]}
        self.assertIsNone(skus["9001"]["price"])
        self.assertEqual(skus["9002"]["price"], "35.90")
        self.assertEqual(skus["9003"]["price"], "29.90")

    def test_currency_unit_suffix_and_range_separator_variants_are_rejected(self):
        descriptions = [
            "¥29.90 - ¥39.90",
            "￥29.90 - ￥39.90",
            "＄29.90 - ＄39.90",
            "29.90 元至 39.90 元",
            "29.90元-39.90元",
            "¥29.90元—¥39.90元",
            "29.90元～39.90元",
            "29.90到39.90",
            "29.90－39.90",
            "29.90 − 39.90",
            "¥29.90起",
            "29.90 元起",
        ]
        for desc in descriptions:
            with self.subTest(desc=desc):
                self.assertEqual(cs._price_pair({"priceDesc": desc, "priceMoney": 2990}),
                                 (None, None))
                self.assertIsNone(cs._parse_price_text(desc))
        # Single prices and strict thousands grouping remain accepted.
        for text, expected in (
            ("¥29.90", "29.90"),
            ("￥29.90", "29.90"),
            ("29.90 元", "29.90"),
            ("¥1,299.00", "1299.00"),
            ("1,299.00元", "1299.00"),
        ):
            with self.subTest(text=text):
                self.assertEqual(cs._parse_price_text(text), expected)
        self.assertEqual(cs._price_pair({"priceText": "￥29.90"}), ("29.90", None))
        self.assertEqual(cs._price_pair({"priceText": "29.90 元", "priceMoney": 2990}),
                         ("29.90", None))
        self.assertEqual(cs._price_pair({"priceText": "¥1,299.00", "priceMoney": 129900}),
                         ("1299.00", None))
        self.assertEqual(cs._price_pair({"priceText": "￥29.90 - ￥39.90", "priceMoney": 2990}),
                         (None, None))

    def test_price_currency_table_and_exact_text_money_comparison(self):
        accepted_text = (
            ("¥29.90", "29.90"),
            ("￥29.90", "29.90"),
            ("29.90 元", "29.90"),
            ("29.90元", "29.90"),
            ("CNY 29.90", "29.90"),
            ("CNY29.90", "29.90"),
            ("RMB 29.90", "29.90"),
            ("RMB29.90", "29.90"),
            ("人民币 29.90", "29.90"),
            ("29.90人民币", "29.90"),
            ("¥1,299.00", "1299.00"),
            ("1,299.00元", "1299.00"),
            ("￥1，299.00", "1299.00"),
            ("￥１，２９９．００", "1299.00"),
            ("¥29.90元", "29.90"),
            ("29.9", "29.90"),
        )
        for text, expected in accepted_text:
            with self.subTest(accepted_text=text):
                self.assertEqual(cs._parse_price_text(text), expected)

        rejected_text = (
            "$29.90", "＄29.90", "£29.90", "￡29.90", "€29.90",
            "HK$29.90", "US$29.90", "29.90USD", "USD29.90",
            "29.90HKD", "29.90GBP", "29.90EUR", "29.90美元",
            "29.90元/件", "29,90", "29，90", "29.90 39.90",
            "￥29.90 - ￥39.90", "￥29.90－￥39.90",
            "￥29.90起", "29.90元起", "29.90至39.90",
            "$29.90 - $39.90",
        )
        for text in rejected_text:
            with self.subTest(rejected_text=text):
                self.assertIsNone(cs._parse_price_text(text))

        accepted_pairs = (
            ({"priceText": "￥29.90", "priceMoney": "2990",
              "currencyCode": "CNY"}, ("29.90", None)),
            ({"priceText": "¥29.90", "priceMoney": 2990,
              "priceUnit": "￥"}, ("29.90", None)),
            ({"priceText": "29.90 元", "priceMoney": "2,990"},
             ("29.90", None)),
            ({"priceText": "1,299.00元", "priceMoney": "129900",
              "currency": "CNY"}, ("1299.00", None)),
            ({"priceText": "￥１，２９９．００",
              "priceMoney": "129900"}, ("1299.00", None)),
            ({"priceText": "29.90"}, ("29.90", None)),
            ({"priceMoney": "2990"}, ("29.90", None)),
            ({"priceText": "", "priceMoney": 2990}, ("29.90", None)),
            ({"priceText": "￥29.90", "priceMoney": 0},
             ("29.90", None)),
            ({"priceText": "￥29.90", "priceMoney": "0.00"},
             ("29.90", None)),
            ({"priceMoney": "2990", "currency": "CNY",
              "priceUnit": "￥"}, ("29.90", None)),
            ({"priceMoney": "2990", "currency": "RMB",
              "currencySymbol": "¥"}, ("29.90", None)),
            ({"priceText": "29.9", "priceMoney": "2990"},
             ("29.90", None)),
            ({"priceText": "￥29.900", "priceMoney": "2990"},
             ("29.90", None)),
            ({"priceText": "￥29.90元", "priceMoney": "2990",
              "currencyCode": "cny"}, ("29.90", None)),
        )
        for obj, expected in accepted_pairs:
            with self.subTest(accepted_pair=obj):
                self.assertEqual(cs._price_pair(obj), expected)

        rejected_pairs = (
            {"priceText": "$29.90", "priceMoney": "2990"},
            {"priceText": "£29.90", "priceMoney": "2990"},
            {"priceText": "€29.90", "priceMoney": "2990"},
            {"priceText": "HK$29.90", "priceMoney": "2990"},
            {"priceText": "29.90", "priceMoney": "2990",
             "currencyCode": "USD"},
            {"priceText": "29.90", "priceMoney": "2990",
             "currency": "USD"},
            {"priceText": "29.90", "priceMoney": "2990",
             "priceUnit": "USD"},
            {"priceText": "29.90", "priceMoney": "2990",
             "unit": "USD"},
            {"priceText": "29.90", "priceMoney": "2990",
             "currencySymbol": "$"},
            {"priceText": "29.90", "priceMoney": "2990",
             "currency": {"code": "USD"}},
            {"priceMoney": "2990", "currencyCode": "USD"},
            {"priceMoney": "2990", "currency": "HKD"},
            {"priceMoney": "2990", "priceUnit": "USD"},
            {"priceText": "29.90", "priceMoney": "18800"},
            {"priceText": "￥29.90", "priceMoney": "18800"},
            {"priceText": "29.90", "priceMoney": "2991"},
            {"priceText": "29.90", "priceMoney": "abc"},
            {"priceText": "29.90", "priceMoney": "29,90"},
            {"priceText": "29,90", "priceMoney": "2990"},
            {"priceText": "￥29.90 - ￥39.90", "priceMoney": "2990"},
            {"priceText": "￥29.90起", "priceMoney": "2990"},
            {"priceText": "$29.90 - $39.90", "priceMoney": "2990"},
            {"priceText": "￥29.90", "priceMoney": "2990",
             "currencyCode": "JPY"},
            {"priceText": "￥29.90", "priceMoney": "2990",
             "currency": "USD"},
            {"priceText": "USD29.90", "priceMoney": "2990"},
            {"priceText": "29.90USD", "priceMoney": "2990"},
            {"priceMoney": "0"},
        )
        for obj in rejected_pairs:
            with self.subTest(rejected_pair=obj):
                self.assertEqual(cs._price_pair(obj), (None, None))

    def test_price_description_currency_and_unicode_range_matrix(self):
        base = {"priceText": "￥29.90", "priceMoney": "2990"}
        foreign_descriptions = (
            "USD", "$", "美元", "原价 USD", "原价USD", "USD29.90",
            "29.90美元", "HK$29.90", "€29.90", "GBP",
        )
        for field in ("priceDesc", "priceTitle", "priceDescText",
                      "desc", "title", "label"):
            for value in foreign_descriptions:
                obj = dict(base, **{field: value})
                with self.subTest(field=field, value=value):
                    self.assertEqual(cs._price_pair(obj), (None, None))
        for field in ("priceDesc", "priceTitle", "priceDescText"):
            for value in (
                    "29.90\u201139.90", "29.90-39.90", "29.90—39.90",
                    "29.90−39.90", "29.90~39.90", "29.90～39.90",
                    "29.90〜39.90", "29.90∼39.90", "29.90⸺39.90",
                    "29.90至39.90", "29.90到39.90", "29.90 to 39.90",
                    "29.90 TO 39.90", "29.90起", "起价29.90",
                    "Starting from 29.90", "From 29.90",
                    "区间 29.90-39.90"):
                obj = dict(base, **{field: value})
                with self.subTest(range_field=field, value=value):
                    self.assertEqual(cs._price_pair(obj), (None, None))
        dash_chars = [
            chr(codepoint) for codepoint in range(0x110000)
            if unicodedata.category(chr(codepoint)) == "Pd"
        ]
        self.assertIn("\u2011", dash_chars)
        for char in dash_chars:
            obj = dict(base, priceDesc="29.90" + char + "39.90")
            with self.subTest(dash=hex(ord(char))):
                self.assertEqual(cs._price_pair(obj), (None, None))
        for field, value in (
                ("priceDesc", "USD"),
                ("priceDesc", "29.90\u201139.90"),
                ("priceTitle", "原价 USD"),
                ("priceDesc", "Starting from 29.90")):
            with self.subTest(money_only=(field, value)):
                self.assertEqual(
                    cs._price_pair({"priceMoney": "2990", field: value}),
                    (None, None))
        # Clean CNY descriptions remain usable alongside a valid price.
        for value in ("人民币", "CNY", "RMB", "元", "￥", "¥",
                      "29.90元", "29.90 CNY", "29.90 RMB"):
            with self.subTest(cny_desc=value):
                self.assertEqual(
                    cs._price_pair(dict(base, priceDesc=value)),
                    ("29.90", None))
        for value in ("优惠前", "原价", "价格", "券后", "活动价"):
            with self.subTest(cny_title=value):
                self.assertEqual(
                    cs._price_pair(dict(base, priceTitle=value)),
                    ("29.90", value))

    def test_price_currency_metadata_positive_and_negative_matrix(self):
        base = {"priceText": "￥29.90", "priceMoney": "2990"}
        accepted = (
            {"currencyCode": "CNY"},
            {"currencyCode": "cny"},
            {"currencyCode": "RMB"},
            {"currency": "CNY"},
            {"currency": "人民币"},
            {"currencySymbol": "￥"},
            {"currencySymbol": "¥"},
            {"currencyName": "人民币"},
            {"currencyName": "CNY"},
            {"priceUnit": "￥"},
            {"priceUnit": "元"},
            {"unit": "元"},
            {"symbol": "￥"},
            {"currencyCode": "CNY", "currencySymbol": "￥"},
            {"currencyCode": "CNY", "currencyName": "人民币",
             "currencySymbol": "¥"},
            {"currency": {"code": "CNY"}},
            {"currency": {"code": "CNY", "symbol": "￥"}},
            {"currency": {"code": "CNY", "symbol": "￥",
                          "name": "人民币"}},
            {"currency": {"currencyCode": "CNY",
                          "currencySymbol": "￥",
                          "currencyName": "人民币"}},
            {"currency": {"code": "CNY", "symbol": "￥",
                          "name": "人民币", "unit": "元", "id": "CNY"}},
            {"currency": ["CNY", "￥"]},
        )
        for meta in accepted:
            obj = dict(base)
            obj.update(meta)
            with self.subTest(accepted=meta):
                self.assertEqual(cs._price_pair(obj), ("29.90", None))
        rejected = (
            {"currencyCode": "USD"},
            {"currencyCode": "XYZ"},
            {"currencyCode": "CNH"},
            {"currency": "USD"},
            {"currency": "ABC"},
            {"currencySymbol": "$"},
            {"currencySymbol": "＄"},
            {"currencySymbol": "HK$"},
            {"currencyName": "美元"},
            {"currencyName": "unknown"},
            {"priceUnit": "USD"},
            {"priceUnit": "$"},
            {"unit": "USD"},
            {"symbol": "$"},
            {"currencyCode": "CNY", "currencySymbol": "$"},
            {"currencyCode": "CNY", "currencyName": "美元"},
            {"currency": {"code": "USD"}},
            {"currency": {"symbol": "$"}},
            {"currency": {"code": "CNY", "symbol": "$"}},
            {"currency": {"code": "CNY", "name": "美元"}},
            {"currency": {"code": "XYZ"}},
            {"currency": {"code": "CNY", "unknown": "USD"}},
            {"currency": {"code": "CNY", "symbol": "￥",
                          "extra": "USD"}},
            {"currency": {}},
            {"currency": []},
            {"currencyCode": True},
            {"currencyCode": 123},
        )
        for meta in rejected:
            obj = dict(base)
            obj.update(meta)
            with self.subTest(rejected=meta):
                self.assertEqual(cs._price_pair(obj), (None, None))

    def test_sku_and_core_metadata_descriptions_guard_prices(self):
        def parsed(mutate):
            data = payload()
            mutate(data)
            result = cs._parse_page(html_with(data), ITEM_ID)
            return {sku["sku_id"]: sku for sku in result["skus"]}

        invalid_metadata = (
            {"currencyCode": "USD"},
            {"currencySymbol": "$"},
            {"currencyName": "美元"},
            {"currency": {"code": "USD"}},
            {"priceUnit": "USD"},
            {"priceDesc": "USD"},
            {"priceTitle": "原价 USD"},
            {"priceDesc": "29.90\u201139.90"},
            {"priceDesc": "29.90 to 39.90"},
            {"priceDesc": "Starting from 29.90"},
        )
        for meta in invalid_metadata:
            with self.subTest(entry=meta):
                skus = parsed(lambda data, meta=meta: data["skuCore"][
                    "sku2info"]["9001"].update(meta))
                self.assertEqual(
                    (skus["9001"]["price"], skus["9001"]["sale_price"]),
                    (None, None))
                self.assertEqual(skus["9002"]["price"], "35.90")
        for meta in invalid_metadata:
            with self.subTest(core=meta):
                skus = parsed(lambda data, meta=meta: data["skuCore"].update(meta))
                for sku_id in ("9001", "9002", "9003"):
                    self.assertEqual(
                        (skus[sku_id]["price"], skus[sku_id]["sale_price"]),
                        (None, None))
        clean_cny = (
            {"currencyCode": "CNY"},
            {"currencySymbol": "￥"},
            {"currencyName": "人民币"},
            {"currency": {"code": "CNY", "symbol": "￥"}},
            {"priceUnit": "￥"},
            {"currencyCode": "CNY", "currencySymbol": "￥",
             "currencyName": "人民币"},
        )
        for meta in clean_cny:
            with self.subTest(entry_cny=meta):
                skus = parsed(lambda data, meta=meta: data["skuCore"][
                    "sku2info"]["9001"].update(meta))
                self.assertEqual(
                    (skus["9001"]["price"], skus["9001"]["sale_price"]),
                    ("29.90", "39.90"))
                self.assertEqual(skus["9002"]["price"], "35.90")
            with self.subTest(core_cny=meta):
                skus = parsed(lambda data, meta=meta: data["skuCore"].update(meta))
                self.assertEqual(
                    (skus["9001"]["price"], skus["9001"]["sale_price"]),
                    ("29.90", "39.90"))
                self.assertEqual(skus["9002"]["price"], "35.90")
        skus = parsed(lambda data: data["skuCore"]["sku2info"]["9001"][
            "price"].update(priceDesc="USD"))
        self.assertIsNone(skus["9001"]["price"])
        self.assertEqual(skus["9001"]["sale_price"], "39.90")
        self.assertEqual(skus["9002"]["price"], "35.90")
        skus = parsed(lambda data: data["skuCore"]["sku2info"]["9001"][
            "subPrice"].update(priceTitle="原价 USD"))
        self.assertEqual(skus["9001"]["price"], "29.90")
        self.assertIsNone(skus["9001"]["sale_price"])
        self.assertEqual(skus["9002"]["price"], "35.90")

    def test_price_range_start_and_boolean_metadata_matrix(self):
        base = {"priceText": "29.90", "priceMoney": "2990"}
        rejected = (
            {"priceRange": "29.90\u201339.90"},
            {"priceRange": "29.90-39.90"},
            {"priceRange": "29.90 to 39.90"},
            {"priceRange": "29.90\u8d77"},
            {"priceRange": "29.90"},
            {"price_range": "29.90\u201339.90"},
            {"price-range": "29.90\u201339.90"},
            {"PRICE_RANGE": "29.90\u201339.90"},
            {"priceRange": {"min": "29.90", "max": "39.90"}},
            {"priceRange": {"minPrice": "29.90", "maxPrice": "39.90"}},
            {"priceRange": {"min_price": "29.90", "max_price": "39.90"}},
            {"priceRange": {"from": "29.90", "to": "39.90"}},
            {"priceRange": {"lower": "29.90", "upper": "39.90"}},
            {"priceRange": {"start": "29.90", "end": "39.90"}},
            {"priceRange": {"min": 29.9, "max": 39.9}},
            {"range": {"min": "29.90", "max": "39.90"}},
            {"range": {"from": "29.90", "to": "39.90"}},
            {"range": {"minPrice": "29.90", "maxPrice": "39.90"}},
            {"range": {
                "lowerBound": "29.90", "upperBound": "39.90"}},
            {"range": {"min": "29.90"}},
            {"range": "29.90\u201339.90"},
            {"range": "29.90"},
            {"range": True},
            {"range": "true"},
            {"startPrice": "29.90"},
            {"start_price": "29.90"},
            {"START_PRICE": "29.90"},
            {"start-price": "29.90"},
            {"priceStart": "29.90"},
            {"startingPrice": "29.90"},
            {"starting_price": "29.90"},
            {"startPrice": 29.9},
            {"startPrice": "\uffe529.90"},
            {"isRange": True},
            {"is_range": True},
            {"IS_RANGE": True},
            {"is-range": True},
            {"hasRange": True},
            {"rangeFlag": True},
            {"range_flag": True},
            {"rangeEnabled": True},
            {"range_enabled": True},
            {"priceIsRange": True},
            {"price_is_range": True},
            {"isPriceRange": True},
            {"hasPriceRange": True},
            {"priceRangeFlag": True},
            {"isRange": "true"},
            {"isRange": "1"},
            {"isRange": 1},
            {"minPrice": "29.90"},
            {"maxPrice": "39.90"},
            {"min_price": "29.90"},
            {"priceMin": "29.90"},
            {"priceMax": "39.90"},
            {"rangeMin": "29.90"},
            {"rangeMax": "39.90"},
            {"range_min": "29.90"},
            {"range_max": "39.90"},
            {"priceRangeMin": "29.90"},
            {"priceRangeMax": "39.90"},
            {"price_range_min": "29.90"},
            {"price_range_max": "39.90"},
            {"lowPrice": "29.90"},
            {"highPrice": "39.90"},
            {"fromPrice": "29.90"},
            {"toPrice": "39.90"},
            {"priceLowerBound": "29.90"},
            {"priceUpperBound": "39.90"},
            {"priceRangeFloor": "29.90"},
            {"priceFloor": "29.90"},
            {"priceCeiling": "39.90"},
            {"minLimit": "29.90"},
            {"maxLimit": "39.90"},
            {"min": "29.90", "max": "39.90"},
        )
        for meta in rejected:
            with self.subTest(rejected=meta):
                self.assertEqual(
                    cs._price_pair({**base, **meta}), (None, None))
        accepted = (
            {"priceRange": ""},
            {"priceRange": None},
            {"priceRange": False},
            {"priceRange": "false"},
            {"priceRange": "0"},
            {"priceRange": 0},
            {"priceRange": {}},
            {"priceRange": []},
            {"priceRange": {"min": "", "max": ""}},
            {"priceRange": {"min": None, "max": None}},
            {"priceRange": {"min": 0, "max": 0}},
            {"priceRange": {"min": False, "max": False}},
            {"price_range": ""},
            {"range": False},
            {"range": "false"},
            {"range": "0"},
            {"range": 0},
            {"range": {}},
            {"range": []},
            {"range": {"min": "", "max": ""}},
            {"range": {"min": None, "max": None}},
            {"range": {"min": 0, "max": 0}},
            {"range": {"min": False, "max": False}},
            {"startPrice": ""},
            {"startPrice": None},
            {"startPrice": False},
            {"startPrice": 0},
            {"startPrice": "0"},
            {"startPrice": "0.00"},
            {"start_price": None},
            {"isRange": False},
            {"isRange": "false"},
            {"isRange": "0"},
            {"isRange": 0},
            {"is_range": False},
            {"hasRange": False},
            {"rangeFlag": False},
            {"range_flag": "false"},
            {"priceIsRange": False},
            {"minPrice": ""},
            {"maxPrice": None},
            {"minPrice": 0},
            {"rangeMin": ""},
            {"lowerBound": ""},
            {"upperBound": None},
            {"minLimit": 0},
            {"min": "", "max": ""},
        )
        for meta in accepted:
            with self.subTest(accepted=meta):
                self.assertEqual(
                    cs._price_pair({**base, **meta}), ("29.90", None))

    def test_price_range_metadata_field_and_sku_core_scope(self):
        def parsed(mutate):
            data = payload()
            mutate(data)
            result = cs._parse_page(html_with(data), ITEM_ID)
            return {sku["sku_id"]: sku for sku in result["skus"]}

        field_metadata = (
            {"priceRange": "29.90\u201339.90"},
            {"priceRange": {"min": "29.90", "max": "39.90"}},
            {"startPrice": "29.90"},
            {"isRange": True},
            {"range": {"min": "29.90", "max": "39.90"}},
            {"minPrice": "29.90"},
            {"maxPrice": "39.90"},
        )
        for meta in field_metadata:
            with self.subTest(field="price", meta=meta):
                skus = parsed(lambda data, meta=meta: data["skuCore"][
                    "sku2info"]["9001"]["price"].update(meta))
                self.assertEqual(
                    (skus["9001"]["price"], skus["9001"]["sale_price"]),
                    (None, "39.90"))
                self.assertEqual(skus["9002"]["price"], "35.90")
            with self.subTest(field="subPrice", meta=meta):
                skus = parsed(lambda data, meta=meta: data["skuCore"][
                    "sku2info"]["9001"]["subPrice"].update(meta))
                self.assertEqual(
                    (skus["9001"]["price"], skus["9001"]["sale_price"]),
                    ("29.90", None))
                self.assertEqual(skus["9002"]["price"], "35.90")

        scope_metadata = (
            {"priceRange": "29.90\u201339.90"},
            {"price_range": {"min": "29.90", "max": "39.90"}},
            {"startPrice": "29.90"},
            {"start_price": "29.90"},
            {"isRange": True},
            {"is_range": True},
            {"hasRange": True},
            {"range": {"min": "29.90", "max": "39.90"}},
            {"range": {"from": "29.90", "to": "39.90"}},
            {"range": "29.90\u201339.90"},
            {"minPrice": "29.90"},
            {"maxPrice": "39.90"},
            {"rangeMin": "29.90"},
            {"rangeMax": "39.90"},
            {"min": "29.90", "max": "39.90"},
            {"desc": "USD"},
            {"priceDesc": "", "desc": "USD"},
            {"priceDesc": "", "title": "\u539f\u4ef7 USD"},
            {"priceTitle": "", "label": "\u539f\u4ef7 USD"},
        )
        for meta in scope_metadata:
            with self.subTest(info=meta):
                skus = parsed(lambda data, meta=meta: data["skuCore"][
                    "sku2info"]["9001"].update(meta))
                self.assertEqual(
                    (skus["9001"]["price"], skus["9001"]["sale_price"]),
                    (None, None))
                self.assertEqual(skus["9002"]["price"], "35.90")
            with self.subTest(core=meta):
                skus = parsed(lambda data, meta=meta: data["skuCore"].update(meta))
                for sku_id in ("9001", "9002", "9003"):
                    self.assertEqual(
                        (skus[sku_id]["price"], skus[sku_id]["sale_price"]),
                        (None, None))

        scope_placeholders = (
            {"priceRange": ""},
            {"startPrice": ""},
            {"startPrice": None},
            {"isRange": False},
            {"range": {}},
            {"range": {"min": "", "max": ""}},
            {"minPrice": ""},
            {"min": "", "max": ""},
            {"desc": "\u4eba\u6c11\u5e01"},
        )
        for meta in scope_placeholders:
            with self.subTest(info_ok=meta):
                skus = parsed(lambda data, meta=meta: data["skuCore"][
                    "sku2info"]["9001"].update(meta))
                self.assertEqual(
                    (skus["9001"]["price"], skus["9001"]["sale_price"]),
                    ("29.90", "39.90"))
            with self.subTest(core_ok=meta):
                skus = parsed(lambda data, meta=meta: data["skuCore"].update(meta))
                self.assertEqual(
                    (skus["9001"]["price"], skus["9001"]["sale_price"]),
                    ("29.90", "39.90"))

    def test_empty_price_description_cannot_hide_alternate_metadata(self):
        base = {"priceText": "29.90", "priceMoney": "2990"}
        alternatives = (
            ("desc", "USD"),
            ("desc", {"text": "USD"}),
            ("desc", {"currency": "USD"}),
            ("title", ["\u539f\u4ef7 USD"]),
            ("description", "USD"),
            ("descText", "USD"),
            ("descAlt", "USD"),
            ("priceDescription", "USD"),
            ("priceDescText", "USD"),
            ("title", "\u539f\u4ef7 USD"),
            ("titleText", "\u539f\u4ef7 USD"),
            ("titleAlt", "\u539f\u4ef7 USD"),
            ("subtitle", "\u539f\u4ef7 USD"),
            ("priceTitle", "\u539f\u4ef7 USD"),
            ("priceTitleText", "\u539f\u4ef7 USD"),
            ("label", "\u539f\u4ef7 USD"),
            ("priceLabel", "\u539f\u4ef7 USD"),
            ("labelText", "\u539f\u4ef7 USD"),
            ("note", "USD"),
            ("tip", "USD"),
            ("tag", "USD"),
            ("remark", "USD"),
            ("message", "USD"),
            ("memo", "USD"),
            ("salePriceTitle", "\u539f\u4ef7 USD"),
            ("sale_price_label", "\u539f\u4ef7 USD"),
            ("desc", "29.90\u201339.90"),
            ("title", "29.90-39.90"),
            ("desc", "Starting from 29.90"),
            ("description", "29.90\u8d77"),
        )
        for field, value in alternatives:
            with self.subTest(field=field, value=value):
                obj = {**base, "priceDesc": "", "priceTitle": "", field: value}
                self.assertEqual(cs._price_pair(obj), (None, None))
        self.assertEqual(
            cs._price_pair({
                **base, "priceDesc": "", "desc": "",
                "title": "\u539f\u4ef7 USD",
            }),
            (None, None))
        for field, value in (
                ("desc", "\u4eba\u6c11\u5e01"),
                ("title", "\u4f18\u60e0\u524d"),
                ("label", "\u5238\u540e"),
                ("desc", {"text": "\u4eba\u6c11\u5e01"}),
                ("description", "CNY")):
            with self.subTest(clean=(field, value)):
                obj = {**base, "priceDesc": "", field: value}
                self.assertEqual(cs._price_pair(obj), ("29.90", None))

    def test_page_price_range_metadata_guards_entries_and_display(self):
        clean = item_page(
            selected_sku_id="9001", price="188", sale_price="139",
            price_scope="sku", all_prices=[], sku_ids=["9001", "9002"])
        for bad in (
                dict(clean, priceRange="29.90\u201339.90"),
                dict(clean, startPrice="29.90"),
                dict(clean, isRange=True),
                dict(clean, range={"min": "29.90", "max": "39.90"}),
                dict(clean, display={
                    "price": "188", "sale_price": "139", "range": True}),
                dict(clean, display={
                    "price": "188", "sale_price": "139",
                    "range": {"min": "29.90", "max": "39.90"}})):
            with self.subTest(bad=bad):
                self.assertIsNone(
                    cs._selected_sku_price_candidate(bad, "9001"))
        for good in (
                dict(clean, priceRange="", startPrice="", isRange=False),
                dict(clean, range={"min": "", "max": ""}),
                dict(clean, display={
                    "price": "188", "sale_price": "139", "range": False})):
            with self.subTest(good=good):
                self.assertIsNotNone(
                    cs._selected_sku_price_candidate(good, "9001"))
        page = item_page(
            selected_sku_id="9001", price="188", sale_price="139",
            price_scope="sku", sku_ids=["9001", "9002", "9003"], all_prices=[
                {"sku_id": "9001", "price": "188", "sale_price": "139",
                 "source": "page_data", "priceRange": "29.90\u201339.90"},
                {"sku_id": "9002", "price": "168", "sale_price": "119",
                 "source": "page_data", "isRange": True},
                {"sku_id": "9003", "price": "208", "sale_price": "159",
                 "source": "page_data",
                 "range": {"min": "29.90", "max": "39.90"}},
            ])
        self.assertEqual(
            cs._parse_all_prices(page, {"9001", "9002", "9003"}), {})
        page = item_page(
            selected_sku_id="9001", price="188", sale_price="139",
            price_scope="sku", sku_ids=["9001"], all_prices=[
                {"sku_id": "9001", "price": "188", "sale_price": "139",
                 "source": "page_data", "priceRange": "",
                 "startPrice": None, "isRange": False,
                 "range": {"min": "", "max": ""}},
            ])
        candidates = cs._parse_all_prices(page, {"9001"})
        self.assertIn("9001", candidates)
        self.assertEqual(
            (candidates["9001"]["price"], candidates["9001"]["sale_price"]),
            ("188", "139"))

    def test_components_price_vo_is_not_an_exact_ssr_price_fallback(self):
        data = payload()
        data["skuCore"]["sku2info"]["9001"].pop("price")
        data["skuCore"]["sku2info"]["9001"].pop("subPrice")
        data["componentsVO"] = {"priceVO": {
            "price": {"priceTitle": "优惠前", "priceText": "188",
                      "priceMoney": "18800", "priceUnit": "￥"},
            "extraPrice": {"priceTitle": "券后", "priceText": "139",
                           "priceMoney": "13900", "priceUnit": "￥"},
        }}
        result = cs._parse_page(html_with(data), ITEM_ID)
        skus = {sku["sku_id"]: sku for sku in result["skus"]}
        self.assertIsNone(skus["9001"]["price"])
        self.assertIsNone(skus["9001"]["sale_price"])
        self.assertEqual(skus["9002"]["price"], "35.90")

    def test_page_exact_price_metadata_and_source_guard(self):
        clean = item_page(
            selected_sku_id="9001", price="188", sale_price="139",
            price_scope="sku", all_prices=[], sku_ids=["9001", "9002"])
        self.assertIsNotNone(
            cs._selected_sku_price_candidate(clean, "9001"))
        self.assertIsNotNone(cs._selected_sku_price_candidate(
            dict(clean, price_source="dom"), "9001"))
        for bad in (
                dict(clean, currencyCode="USD"),
                dict(clean, priceDesc="USD"),
                dict(clean, priceTitle="原价 USD"),
                dict(clean, display={"price": "188", "sale_price": "139",
                                     "currencySymbol": "$"}),
                dict(clean, price_source="price_vo"),
                dict(clean, price_source="componentsVO")):
            with self.subTest(bad=bad):
                self.assertIsNone(
                    cs._selected_sku_price_candidate(bad, "9001"))
        page = item_page(
            selected_sku_id="9001", price="188", sale_price="139",
            price_scope="sku", sku_ids=["9001", "9002"], all_prices=[
                {"sku_id": "9001", "price": "188", "sale_price": "139",
                 "source": "page_data", "currencyCode": "USD"},
                {"sku_id": "9001", "price": "188", "sale_price": "139",
                 "source": "page_data", "priceDesc": "29.90\u201139.90"},
                {"sku_id": "9002", "price": "168", "sale_price": "119",
                 "source": "page_data"},
            ])
        candidates = cs._parse_all_prices(page, {"9001", "9002"})
        self.assertNotIn("9001", candidates)
        self.assertEqual(candidates["9002"]["price"], "168")

    def test_fourteen_sku_ssr_prices_survive_clean_cny_metadata(self):
        data, entries = fixture_14_payload()
        sku2info = data["skuCore"]["sku2info"]
        for sku_id, _name, price, sale in entries:
            sku2info[sku_id] = {
                "price": {
                    "priceTitle": "优惠前", "priceText": price,
                    "priceMoney": str(int(price) * 100),
                    "priceUnit": "￥", "currencyCode": "CNY",
                },
                "subPrice": {
                    "priceTitle": "券后", "priceText": sale,
                    "priceMoney": str(int(sale) * 100),
                    "priceUnit": "￥",
                    "currency": {"code": "CNY", "symbol": "￥"},
                },
            }
        result = cs._parse_page(html_with(data), ITEM_ID)
        skus = {sku["sku_id"]: sku for sku in result["skus"]}
        self.assertEqual(len(skus), 14)
        for sku_id, _name, price, sale in entries:
            self.assertEqual(
                (skus[sku_id]["price"], skus[sku_id]["sale_price"]),
                (price + ".00", sale + ".00"))

    def test_price_conflict_only_blanks_the_affected_field(self):
        data = payload()
        data["skuCore"]["sku2info"] = {
            "9001": {
                "price": {"priceTitle": "优惠前", "priceText": "￥29.90",
                          "priceMoney": "2990"},
                "subPrice": {"priceTitle": "券后", "priceText": "￥30.00",
                             "priceMoney": "3000"},
            },
            "9002": {
                "price": {"priceTitle": "优惠前", "priceText": "￥29.90",
                          "priceMoney": "18800"},
                "subPrice": {"priceTitle": "券后", "priceText": "￥30.00",
                             "priceMoney": "3000"},
            },
            "9003": {
                "price": {"priceTitle": "优惠前", "priceText": "￥29.90",
                          "priceMoney": "2990"},
                "subPrice": {"priceTitle": "券后", "priceText": "￥30.00",
                             "priceMoney": "4000"},
            },
        }
        result = cs._parse_page(html_with(data), ITEM_ID)
        skus = {sku["sku_id"]: sku for sku in result["skus"]}
        self.assertEqual((skus["9001"]["price"], skus["9001"]["sale_price"]),
                         ("29.90", "30.00"))
        self.assertIsNone(skus["9002"]["price"])
        self.assertEqual(skus["9002"]["sale_price"], "30.00")
        self.assertEqual(skus["9003"]["price"], "29.90")
        self.assertIsNone(skus["9003"]["sale_price"])

    def test_official_embeddings_and_payload_containers(self):
        data = payload()
        scripts = [
            "TShop.Setup(" + json.dumps(data, ensure_ascii=False) + ");",
            "window.__INIT_DATA__ = JSON.parse(" + json.dumps(
                json.dumps(data, ensure_ascii=False), ensure_ascii=False) + ");",
            "var detail = " + json.dumps(data, ensure_ascii=False) + ";",
            "window.__INIT_DATA__ = " + json.dumps({"data": data}, ensure_ascii=False) + ";",
        ]
        for script in scripts:
            with self.subTest(script=script[:24]):
                html = "<script>" + script + "</script>"
                result = cs._parse_page(html, ITEM_ID)
                self.assertEqual(result["title"], "合成暖手宝")
                self.assertEqual(result["skus"][0]["price"], "29.90")

    def test_json_script_tag_is_supported(self):
        data = payload()
        html = ('<script id="__NEXT_DATA__" type="application/json">'
                + json.dumps({"props": {"pageProps": data}}, ensure_ascii=False)
                + "</script>")
        result = cs._parse_page(html, ITEM_ID)
        self.assertEqual(result["title"], "合成暖手宝")

    def test_ice_app_context_extracts_verified_media_sku_and_price_fields(self):
        data = ice_payload()
        html = ("<script>!(function () {var a = window.__ICE_APP_CONTEXT__ || {};"
                "var b = " + json.dumps(data, ensure_ascii=False) + ";</script>")
        result = cs._parse_page(html, ITEM_ID)
        self.assertEqual(result["title"], "ICE 合成暖手宝")
        self.assertEqual(len(result["main_images_3x4"]), 5)
        self.assertEqual(result["main_images_1x1"], [
            "https://img.alicdn.com/imgextra/i4/2220594802022/"
            "O1CN01vRmxz0Jr4JG1chua_!!4611686018427383142-0-item_pic.jpg",
        ])
        self.assertEqual(result["main_video_url"],
                         "https://cloud.video.taobao.com/play/u/2220594802022/p/2/e/6/t/1/3480080426220251.mp4")
        skus = {s["sku_id"]: s for s in result["skus"]}
        self.assertEqual(skus["6150713285437"]["name"], "磁吸二合一【Pro象牙白】")
        self.assertEqual(skus["6150713285437"]["image_url"],
                         "https://gw.alicdn.com/bao/uploaded/i2/prop-white.png")
        self.assertEqual(skus["6150713285437"]["price"], "188.00")
        self.assertEqual(skus["6150713285437"]["price_label"], "优惠前")
        self.assertEqual(skus["6150713285437"]["sale_price"], "139.00")
        self.assertEqual(skus["6150713285437"]["sale_price_label"], "券后")
        # skuImages 优先于 props.values[].image；负数 pid/vid 按 propPath 精确映射。
        self.assertEqual(skus["6314856403517"]["image_url"],
                         "https://gw.alicdn.com/bao/uploaded/i4/sku-ultra.png")
        self.assertEqual(result["missing"], [])

    def test_explicit_square_library_wins_over_photo_url_fallback(self):
        data = ice_payload()
        res = data["loaderData"]["home"]["data"]["res"]
        res["item"]["images1x1"] = ["//img.alicdn.com/explicit-square.jpg?spm=x"]
        result = cs._parse_page(html_with(data), ITEM_ID)
        self.assertEqual(result["main_images_1x1"],
                         ["https://img.alicdn.com/explicit-square.jpg"])
        self.assertNotIn("O1CN01vRmxz0Jr4JG1chua", json.dumps(result))

    def test_photo_url_missing_or_bad_host_is_reported_missing(self):
        data = ice_payload()
        res = data["loaderData"]["home"]["data"]["res"]
        res["pcTrade"]["pcBuyParams"]["photo_url"] = "https://evil.example/cover.jpg"
        result = cs._parse_page(html_with(data), ITEM_ID)
        self.assertEqual(result["main_images_1x1"], [])
        self.assertIn("main_images_1x1", result["missing"])
        res.pop("pcTrade")
        result2 = cs._parse_page(html_with(data), ITEM_ID)
        self.assertEqual(result2["main_images_1x1"], [])
        self.assertIn("main_images_1x1", result2["missing"])

    def test_video_item_id_mismatch_is_not_used(self):
        data = ice_payload()
        res = data["loaderData"]["home"]["data"]["res"]
        res["item"]["videos"][0]["itemId"] = "999999"
        result = cs._parse_page(html_with(data), ITEM_ID)
        self.assertIsNone(result["main_video_url"])
        self.assertIn("main_video_url", result["missing"])
        res["item"]["videos"].append({
            "itemId": ITEM_ID,
            "url": "https://cloud.video.taobao.com/play/u/2/p/2/e/6/t/1/match.mp4",
        })
        result2 = cs._parse_page(html_with(data), ITEM_ID)
        self.assertEqual(result2["main_video_url"],
                         "https://cloud.video.taobao.com/play/u/2/p/2/e/6/t/1/match.mp4")

    def test_wrong_item_id_in_payload_is_rejected(self):
        data = payload()
        data["item"]["itemId"] = "999999"
        with self.assertRaises(cs.CompetitorSourceError) as ctx:
            cs._parse_page(html_with(data), ITEM_ID)
        self.assertEqual(ctx.exception.code, "source_conflict")

    def test_parser_does_not_stitch_item_and_sku_subtrees(self):
        item_only = {"item": {
            "itemId": ITEM_ID, "title": "跨树标题",
            "images": ["https://img.alicdn.com/bao/uploaded/main-1.jpg"],
        }}
        sku_only = {"skuBase": payload()["skuBase"], "skuCore": payload()["skuCore"]}
        html = (
            "<html><head><title>商品</title></head><body>"
            "<script>window.__INIT_DATA__ = " + json.dumps(item_only, ensure_ascii=False) + ";</script>"
            "<script>window.__INIT_DATA__ = " + json.dumps(sku_only, ensure_ascii=False) + ";</script>"
            "</body></html>"
        )
        result = cs._parse_page(html, ITEM_ID)
        self.assertEqual(result["title"], "跨树标题")
        self.assertEqual(result["skus"], [])
        self.assertFalse(result["title"] and result["skus"])

        sibling = {"a": item_only, "b": sku_only}
        result2 = cs._parse_page(html_with(sibling), ITEM_ID)
        self.assertFalse(result2["title"] and result2["skus"])

    def test_detail_candidate_must_be_explicitly_bound_to_target_item_id(self):
        target_title_only = {"item": {"title": "目标只有标题"}}
        rich_unbound_recommendation = {
            "item": {
                "title": "推荐商品标题",
                "images": ["https://img.alicdn.com/bao/uploaded/main-1.jpg"],
            },
            "skuBase": payload()["skuBase"],
            "skuCore": payload()["skuCore"],
        }
        # Target item has only a title and no ID; a richer no-ID recommendation must not win.
        mixed = {
            "item": target_title_only["item"],
            "recommendation": rich_unbound_recommendation,
        }
        with self.assertRaises(cs.CompetitorSourceError) as ctx:
            cs._parse_page(html_with(mixed), ITEM_ID)
        self.assertEqual(ctx.exception.code, "parse_failed")
        # A response containing only a no-ID recommendation is likewise rejected.
        with self.assertRaises(cs.CompetitorSourceError) as ctx:
            cs._parse_page(html_with(rich_unbound_recommendation), ITEM_ID)
        self.assertEqual(ctx.exception.code, "parse_failed")
        # A wrong-ID recommendation alone is still a source conflict.
        wrong = payload()
        wrong["item"]["itemId"] = "999999"
        with self.assertRaises(cs.CompetitorSourceError) as ctx:
            cs._parse_page(html_with(wrong), ITEM_ID)
        self.assertEqual(ctx.exception.code, "source_conflict")

    def test_bound_target_wins_over_richer_recommendation_nodes(self):
        data = payload()
        unbound = {
            "item": {
                "title": "无 ID 推荐商品",
                "images": ["https://img.alicdn.com/bao/uploaded/main-1.jpg"],
            },
            "skuBase": payload()["skuBase"],
            "skuCore": payload()["skuCore"],
        }
        wrong = payload()
        wrong["item"]["itemId"] = "999999"
        wrong["item"]["title"] = "其他 ID 推荐商品"
        data["recommendation"] = unbound
        data["similar"] = wrong
        result = cs._parse_page(html_with(data), ITEM_ID)
        self.assertEqual(result["title"], "合成暖手宝")
        self.assertEqual([s["sku_id"] for s in result["skus"]], ["9001", "9002", "9003"])
        self.assertNotIn("推荐商品", json.dumps(result, ensure_ascii=False))

    def test_all_nonempty_id_aliases_are_validated_together(self):
        # Same item object: a trusted itemId cannot mask a contradictory alias.
        data = payload()
        data["item"]["itemIdStr"] = "123456"
        with self.assertRaises(cs.CompetitorSourceError) as ctx:
            cs._parse_page(html_with(data), ITEM_ID)
        self.assertEqual(ctx.exception.code, "source_conflict")

        # Invalid non-empty aliases are rejected even when another alias matches.
        for invalid in ("bad id", True, 12.5, {"id": ITEM_ID}):
            with self.subTest(invalid=invalid):
                data = payload()
                data["item"]["itemIdStr"] = invalid
                with self.assertRaises(cs.CompetitorSourceError) as ctx:
                    cs._parse_page(html_with(data), ITEM_ID)
                self.assertEqual(ctx.exception.code, "source_conflict")

        # The detail parent participates too: direct alias conflicts/invalidity
        # cannot be hidden by the child item's valid target ID.
        for direct in ({"itemId": ITEM_ID, "itemIdStr": "123456"},
                       {"itemId": ITEM_ID, "auctionNumId": "bad id"}):
            with self.subTest(direct=direct):
                data = payload()
                data.update(direct)
                with self.assertRaises(cs.CompetitorSourceError) as ctx:
                    cs._parse_page(html_with(data), ITEM_ID)
                self.assertEqual(ctx.exception.code, "source_conflict")

        # A parent target alias plus a conflicting/invalid item alias also fails.
        for nested in ("123456", "bad id"):
            with self.subTest(nested=nested):
                data = payload()
                data["itemId"] = ITEM_ID
                data["item"]["itemIdStr"] = nested
                with self.assertRaises(cs.CompetitorSourceError) as ctx:
                    cs._parse_page(html_with(data), ITEM_ID)
                self.assertEqual(ctx.exception.code, "source_conflict")

        # Wrong-item recommendation nodes with bad/conflicting aliases are
        # ignored when a valid target candidate exists (no false positive).
        data = payload()
        bad_recommendation = payload()
        bad_recommendation["item"]["itemId"] = "999999"
        bad_recommendation["item"]["itemIdStr"] = "bad id"
        bad_recommendation["item"]["title"] = "坏推荐商品"
        data["recommendation"] = bad_recommendation
        result = cs._parse_page(html_with(data), ITEM_ID)
        self.assertEqual(result["title"], "合成暖手宝")
        self.assertEqual(len(result["skus"]), 3)

        # Consistent non-empty aliases on the same target remain valid.
        data = payload()
        data["item"]["itemIdStr"] = ITEM_ID
        data["item"]["auctionNumId"] = ITEM_ID
        result = cs._parse_page(html_with(data), ITEM_ID)
        self.assertEqual(result["title"], "合成暖手宝")
        self.assertEqual(len(result["skus"]), 3)

    def test_video_item_id_alias_conflict_is_not_used(self):
        data = ice_payload()
        res = data["loaderData"]["home"]["data"]["res"]
        res["item"]["videos"][0]["itemIdStr"] = "123456"
        result = cs._parse_page(html_with(data), ITEM_ID)
        self.assertIsNone(result["main_video_url"])
        self.assertIn("main_video_url", result["missing"])

    def test_pure_arbitrary_title_without_product_structure_is_rejected(self):
        for data in (
            {"title": "任意标题"},
            {"item": {"title": "商品详情里的任意标题"}},
        ):
            with self.subTest(data=data), self.assertRaises(cs.CompetitorSourceError) as ctx:
                cs._parse_page(html_with(data), ITEM_ID)
            self.assertEqual(ctx.exception.code, "parse_failed")

    def test_explicit_login_risk_or_rejection_page_wins_over_embedded_payload(self):
        good = html_with(payload())
        for html, code in (
            (good.replace("<title>商品</title>", "<title>请登录</title>"), "login"),
            (good.replace("<title>商品</title>", "<title>安全验证</title>"), "risk"),
            ('{"rgv587_flag":"sm","url":"https://s.taobao.com/punish"}' + good, "risk"),
            ('<html><body>rgv587_flag</body>' + good + "</html>", "risk"),
        ):
            with self.subTest(code=code), self.assertRaises(cs.CompetitorSourceError) as ctx:
                cs._parse_page(html, ITEM_ID)
            self.assertEqual(ctx.exception.code, code)

    def test_visible_risk_marker_wins_over_residual_product_script(self):
        good = html_with(payload())
        cases = [
            good.replace("</body>", '<div id="nc-container"></div></body>'),
            good.replace("</body>", '<div class="nc_scale"></div></body>'),
            good.replace("</body>", "<div>请完成安全验证</div></body>"),
            good.replace("</body>", "<div>rgv587_flag</div></body>"),
        ]
        for html in cases:
            with self.subTest(html=html[-80:]), self.assertRaises(cs.CompetitorSourceError) as ctx:
                cs._parse_page(html, ITEM_ID)
            self.assertEqual(ctx.exception.code, "risk")

    def test_ordinary_visible_product_words_do_not_trigger_global_risk(self):
        good = html_with(payload())
        for extra in (
            "<span>正版防伪验证码</span>",
            "<span>请完成实名认证后购买</span>",
            "<span>防伪验证码请刮开涂层</span>",
        ):
            with self.subTest(extra=extra):
                result = cs._parse_page(
                    good.replace("</body>", extra + "</body>"), ITEM_ID)
                self.assertEqual(result["title"], "合成暖手宝")
                self.assertEqual(len(result["skus"]), 3)
        # An ordinary product-style title is not a whole-page challenge title.
        result = cs._parse_page(
            good.replace("<title>商品</title>", "<title>正版防伪验证码</title>"),
            ITEM_ID)
        self.assertEqual(result["title"], "合成暖手宝")
        # Explicit structured markers still win even beside ordinary copy.
        for extra in ('<span>正版防伪验证码</span><div id="nc-container"></div>',
                      '<span>请完成实名认证后购买</span><div class="nc_scale"></div>'):
            with self.subTest(extra=extra), self.assertRaises(cs.CompetitorSourceError) as ctx:
                cs._parse_page(good.replace("</body>", extra + "</body>"), ITEM_ID)
            self.assertEqual(ctx.exception.code, "risk")

    def test_whole_page_challenge_prompt_is_risk(self):
        for html in (
            "<html><body>请完成安全验证</body></html>",
            "<html><body>请输入验证码</body></html>",
            "<html><body>验证码</body></html>",
        ):
            with self.subTest(html=html):
                with self.assertRaises(cs.CompetitorSourceError) as ctx:
                    cs._parse_page(html, ITEM_ID)
                self.assertEqual(ctx.exception.code, "risk")
        # A product-style title alone is not a challenge page.
        with self.assertRaises(cs.CompetitorSourceError) as ctx:
            cs._parse_page(
                "<html><head><title>正版防伪验证码</title></head><body></body></html>",
                ITEM_ID)
        self.assertEqual(ctx.exception.code, "parse_failed")

    def test_product_script_copy_is_not_treated_as_visible_block(self):
        html = html_with(payload()).replace(
            "<script>",
            "<script>var riskCopy = 'nc-container nc_scale _____tmd_____ rgv587_flag "
            "安全验证 人机验证 punish BUYER_IS_PUNISHED';",
            1,
        )
        result = cs._parse_page(html, ITEM_ID)
        self.assertEqual(result["title"], "合成暖手宝")
        self.assertEqual(len(result["skus"]), 3)

    def test_generic_images_need_verified_ratio_or_explicit_metadata(self):
        data = payload()
        data.pop("skuBase")
        data.pop("skuCore")
        data["item"] = {
            "itemId": ITEM_ID,
            "title": "比例证据测试",
            "images": ["https://img.alicdn.com/unknown-ratio.jpg"],
        }
        result = cs._parse_page(html_with(data), ITEM_ID, image_probe=lambda _url: None)
        self.assertEqual(result["main_images_3x4"], [])
        self.assertEqual(result["main_images_1x1"], [])
        self.assertIn("main_images_3x4", result["missing"])
        self.assertIn("main_images_1x1", result["missing"])

        # Explicit metadata or explicit source field name is sufficient without probe.
        data["item"]["images"] = [
            {"url": "https://img.alicdn.com/meta-tall.jpg", "width": 1440, "height": 1920},
        ]
        result2 = cs._parse_page(html_with(data), ITEM_ID, image_probe=lambda _url: None)
        self.assertEqual(result2["main_images_3x4"],
                         ["https://img.alicdn.com/meta-tall.jpg"])
        data["item"].pop("images")
        data["item"]["images3x4"] = ["https://img.alicdn.com/field-tall.jpg"]
        result3 = cs._parse_page(html_with(data), ITEM_ID, image_probe=lambda _url: None)
        self.assertEqual(result3["main_images_3x4"],
                         ["https://img.alicdn.com/field-tall.jpg"])

    def test_photo_url_requires_verified_square_ratio_and_is_not_a_crop(self):
        data = ice_payload()
        html = html_with(data)
        result = cs._parse_page(
            html, ITEM_ID,
            image_probe=lambda url: "1x1" if "item_pic.jpg" in url else "3x4")
        self.assertEqual(len(result["main_images_1x1"]), 1)
        self.assertTrue(result["main_images_1x1"][0].endswith("-0-item_pic.jpg"))
        self.assertEqual(len(result["main_images_3x4"]), 5)

        rejected = cs._parse_page(html, ITEM_ID, image_probe=lambda _url: "3x4")
        self.assertEqual(rejected["main_images_1x1"], [])
        self.assertIn("main_images_1x1", rejected["missing"])

        unverified = cs._parse_page(html, ITEM_ID, image_probe=lambda _url: None)
        self.assertEqual(unverified["main_images_1x1"], [])
        self.assertIn("main_images_1x1", unverified["missing"])

        res = data["loaderData"]["home"]["data"]["res"]
        res["pcTrade"]["pcBuyParams"]["photo_url"] = (
            "i4/2220594802022/O1CN01vRmxz0Jr4JG1chua_!!4611686018427383142-0-item_pic.jpg~crop")
        cropped = cs._parse_page(
            html_with(data), ITEM_ID,
            image_probe=lambda url: "1x1" if "item_pic" in url else "3x4")
        self.assertEqual(cropped["main_images_1x1"], [])

    def test_bounded_image_dimension_header_parser(self):
        png = (b"\x89PNG\r\n\x1a\n" + (13).to_bytes(4, "big") + b"IHDR"
               + (800).to_bytes(4, "big") + (800).to_bytes(4, "big")
               + b"\x08\x02\x00\x00\x00")
        self.assertEqual(cs._image_dimensions(png), (800, 800))
        gif = b"GIF89a" + (1440).to_bytes(2, "little") + (1920).to_bytes(2, "little") + b"\x00" * 4
        self.assertEqual(cs._image_dimensions(gif), (1440, 1920))
        jpeg = (b"\xff\xd8\xff\xc0\x00\x11\x08"
                + (1920).to_bytes(2, "big") + (1440).to_bytes(2, "big")
                + b"\x03\x01\x11\x00\x02\x11\x01\x03\x11\x01\xff\xd9")
        self.assertEqual(cs._image_dimensions(jpeg), (1440, 1920))
        vp8x_payload = b"\x00" * 4 + (799).to_bytes(3, "little") + (799).to_bytes(3, "little")
        webp = (b"RIFF" + (4 + 8 + len(vp8x_payload)).to_bytes(4, "little")
                + b"WEBP" + b"VP8X" + len(vp8x_payload).to_bytes(4, "little") + vp8x_payload)
        self.assertEqual(cs._image_dimensions(webp), (800, 800))

        real_probe = self._real_probe
        with patch.object(cs, "_fetch_image_bytes", return_value=png) as fetch_bytes:
            self.assertEqual(real_probe("https://img.alicdn.com/a.jpg"), "1x1")
            fetch_bytes.assert_called_once_with("https://img.alicdn.com/a.jpg")
        with patch.object(cs, "_fetch_image_bytes", return_value=None):
            self.assertIsNone(real_probe("https://img.alicdn.com/a.jpg"))
        with patch.object(cs, "_fetch_image_bytes", return_value=png) as fetch_bytes:
            self.assertIsNone(real_probe("https://evil.example/a.jpg"))
            fetch_bytes.assert_not_called()

    def test_failure_pages_map_to_safe_codes(self):
        cases = {
            "<html><head><title>请登录</title></head></html>": "login",
            "<html><head><title>安全验证</title></head></html>": "risk",
            "<html><body>punish</body></html>": "risk",
            "<html><head><title>没有权限</title></head></html>": "permission_denied",
            "<html><head><title>商品已下架</title></head></html>": "not_found",
            "<html><body>not a product page</body></html>": "parse_failed",
        }
        for html, code in cases.items():
            with self.subTest(code=code), self.assertRaises(cs.CompetitorSourceError) as ctx:
                cs._parse_page(html, ITEM_ID)
            self.assertEqual(ctx.exception.code, code)
            self.assertEqual(str(ctx.exception), code)

    def test_valid_page_script_may_contain_generic_punish_word(self):
        html = html_with(payload()).replace(
            "<script>", "<script>var cartError=\"BUYER_IS_PUNISHED\";", 1)
        result = cs._parse_page(html, ITEM_ID)
        self.assertEqual(result["title"], "合成暖手宝")


class FetchBridgeTests(unittest.TestCase):
    def setUp(self):
        self._probe_patch = patch.object(cs, "_probe_image_ratio", side_effect=fake_probe)
        self._probe_patch.start()

    def tearDown(self):
        self._probe_patch.stop()

    def test_fetch_sends_exact_get_to_pinned_instance_and_returns_safe_dict(self):
        fake, result = fetch(reply(text=html_with(payload())))
        self.assertEqual(fake.calls, [
            {"launch": "https://item.taobao.com/robots.txt", "cookie": "tracknick"},
            {
                "launch": "https://item.taobao.com/robots.txt",
                "url": "https://item.taobao.com/item.htm?id=" + ITEM_ID,
                "method": "GET",
            },
        ])
        self.assertNotIn("cookie", fake.calls[1])
        self.assertNotIn("body", fake.calls[1])
        self.assertEqual(result["title"], "合成暖手宝")
        self.assertNotIn(UID, json.dumps(result, ensure_ascii=False))
        self.assertNotIn("tracknick-cookie-value", json.dumps(result, ensure_ascii=False))
        self.assertNotIn("tracknick-cookie-value", json.dumps(fake.calls))

    def test_tracking_url_input_is_canonicalized_before_the_get(self):
        fake, _ = fetch(reply(text=html_with(payload())),
                        url=TAOBAO_URL.replace("123456", ITEM_ID) + "&spm=a.b.c&skuId=1")
        self.assertEqual(fake.calls[1]["url"],
                         "https://item.taobao.com/item.htm?id=" + ITEM_ID)
        self.assertNotIn("spm", json.dumps(fake.calls[1]))

    def test_identity_must_be_same_before_after_and_pinned_instance(self):
        bad_replies = [
            reply(text=html_with(payload()), instance="other-instance"),
            reply(text=html_with(payload()), whoAfter=who(uid="other-uid")),
            reply(text=html_with(payload()), who={"nick": "no-uid"}),
            reply(text=html_with(payload()), who=who(nick="主账号:子账号")),
            reply(text=html_with(payload()), whoAfter=who(uid=UID, nick="主账号：子账号")),
        ]
        for bad in bad_replies:
            with self.subTest(bad={k: bad.get(k) for k in ("instance", "who", "whoAfter")}):
                with self.assertRaises(cs.CompetitorSourceError) as ctx:
                    fetch(bad)
                self.assertEqual(ctx.exception.code, "identity_unverified")
        with self.assertRaises(cs.CompetitorSourceError) as ctx:
            fetch(reply(text=html_with(payload()), who=who(uid="")))
        self.assertEqual(ctx.exception.code, "login")
        _, ok = fetch(reply(text=html_with(payload()),
                            whoAfter=who(uid=UID)))
        self.assertEqual(ok["title"], "合成暖手宝")

    def test_platform_and_http_failures_use_fixed_codes(self):
        cases = [
            (reply(landed="https://login.taobao.com/member/login.jhtml"), "login"),
            (reply(landed="https://s.taobao.com/search?q=x"), "risk"),
            (reply(redirectedAway=True), "risk"),
            (reply(notLanded=True), "login"),
            (reply(status=401), "login"),
            (reply(status=403, text="<html><title>安全验证</title></html>"), "risk"),
            (reply(status=403, text="<html><title>无权访问</title></html>"), "permission_denied"),
            (reply(status=403, text="<html><title>请登录</title></html>"), "login"),
            (reply(status=404), "not_found"),
            (reply(status=429), "risk"),
            (reply(status=500), "fetch_failed"),
            (reply(error="boom"), "fetch_failed"),
            (reply(status=200, text="<html><title>安全验证</title></html>"), "risk"),
            (reply(status=200, text="<html><title>没有权限</title></html>"), "permission_denied"),
            (reply(status=200, text="<html><title>商品不存在</title></html>"), "not_found"),
            (reply(status=200, text="<html>garbage</html>"), "parse_failed"),
            (reply(status=200, text=""), "fetch_failed"),
        ]
        for reply_obj, code in cases:
            with self.subTest(code=code):
                with self.assertRaises(cs.CompetitorSourceError) as ctx:
                    fetch(reply_obj)
                self.assertEqual(ctx.exception.code, code)
                self.assertNotIn("boom", str(ctx.exception))

    def test_official_tmall_redirect_same_item_is_accepted(self):
        fake, result = fetch(reply(
            landed="https://detail.tmall.com/item.htm?id=" + ITEM_ID + "&spm=a.b.c",
            text=html_with(ice_payload()),
        ))
        self.assertEqual(fake.calls[1]["url"],
                         "https://item.taobao.com/item.htm?id=" + ITEM_ID)
        self.assertEqual(result["title"], "ICE 合成暖手宝")
        self.assertEqual(len(result["main_images_3x4"]), 5)
        with self.assertRaises(cs.CompetitorSourceError) as ctx:
            fetch(reply(landed="https://detail.tmall.com/item.htm?id=999999",
                        text=html_with(ice_payload())))
        self.assertEqual(ctx.exception.code, "source_conflict")

    def test_bridge_errors_and_invalid_arguments(self):
        with self.assertRaises(cs.CompetitorSourceError) as ctx:
            fetch(ReviewFailure("bridge_upgrade_required"))
        self.assertEqual(ctx.exception.code, "bridge_upgrade_required")
        with self.assertRaises(cs.CompetitorSourceError) as ctx:
            fetch(ReviewFailure("bridge_unavailable"))
        self.assertEqual(ctx.exception.code, "bridge_unavailable")
        with self.assertRaises(cs.CompetitorSourceError) as ctx:
            cs.fetch_competitor(
                "https://evil.example/item.htm?id=1", buyer_instance=INSTANCE,
                expected_buyer_fingerprint=cs.buyer_fingerprint(UID))
        self.assertEqual(ctx.exception.code, "invalid_url")
        with patch.object(cs, "_open_bridge", side_effect=AssertionError("must not open")):
            for instance in ("", "   ", None, 123):
                with self.subTest(instance=instance), self.assertRaises(cs.CompetitorSourceError) as ctx:
                    cs.fetch_competitor(
                        TMALL_URL, buyer_instance=instance,
                        expected_buyer_fingerprint=cs.buyer_fingerprint(UID))
                self.assertEqual(ctx.exception.code, "identity_unverified")
            for bad_fp in ("", "not-a-sha256", "A" * 64, None, 123):
                with self.subTest(fingerprint=bad_fp), self.assertRaises(cs.CompetitorSourceError) as ctx:
                    cs.fetch_competitor(
                        TMALL_URL, buyer_instance=INSTANCE,
                        expected_buyer_fingerprint=bad_fp)
                self.assertEqual(ctx.exception.code, "identity_unverified")

    def test_fingerprint_mismatch_exits_before_product_get(self):
        fake = FakeBridge(
            {"instance": INSTANCE, "who": who(UID),
             "value": "tracknick-cookie-value"},
            reply(text=html_with(payload())),
        )

        @contextmanager
        def open_bridge(instance_id):
            self.assertEqual(instance_id, INSTANCE)
            yield fake

        with patch.object(cs, "_open_bridge", open_bridge):
            with self.assertRaises(cs.CompetitorSourceError) as ctx:
                cs.fetch_competitor(
                    TMALL_URL, buyer_instance=INSTANCE,
                    expected_buyer_fingerprint=cs.buyer_fingerprint("other-buyer"))
        self.assertEqual(ctx.exception.code, "identity_unverified")
        self.assertEqual(fake.calls, [
            {"launch": "https://item.taobao.com/robots.txt", "cookie": "tracknick"},
        ])

    def test_probe_identity_failure_exits_before_product_get(self):
        cases = [
            ({"instance": "other-instance", "who": who()}, "identity_unverified"),
            ({"instance": INSTANCE, "who": who(uid="")}, "login"),
            ({"instance": INSTANCE, "who": who(nick="主账号:子账号")}, "identity_unverified"),
            ({"instance": INSTANCE, "who": who(),
              "whoAfter": who(uid="other-uid")}, "identity_unverified"),
            ({"instance": INSTANCE, "who": who(), "error": "boom"}, "fetch_failed"),
            ({"instance": INSTANCE, "who": who(),
              "landed": "https://login.taobao.com/member/login.jhtml"}, "login"),
            ({"instance": INSTANCE, "who": who(), "status": 429}, "risk"),
        ]
        for probe_reply, code in cases:
            with self.subTest(code=code):
                fake = FakeBridge(probe_reply, reply(text=html_with(payload())))

                @contextmanager
                def open_bridge(instance_id):
                    self.assertEqual(instance_id, INSTANCE)
                    yield fake

                with patch.object(cs, "_open_bridge", open_bridge):
                    with self.assertRaises(cs.CompetitorSourceError) as ctx:
                        cs.fetch_competitor(
                            TMALL_URL, buyer_instance=INSTANCE,
                            expected_buyer_fingerprint=cs.buyer_fingerprint(UID))
                self.assertEqual(ctx.exception.code, code)
                self.assertEqual(fake.calls, [
                    {"launch": "https://item.taobao.com/robots.txt", "cookie": "tracknick"},
                ])

    def test_product_reply_identity_must_match_preflight_uid(self):
        for bad in (
            reply(text=html_with(payload()), who=who(uid="other-uid")),
            reply(text=html_with(payload()), whoAfter=who(uid="other-uid")),
            reply(text=html_with(payload()), who=who(nick="主账号:子账号")),
        ):
            with self.subTest(bad={k: bad.get(k) for k in ("who", "whoAfter")}):
                fake = FakeBridge(
                    {"instance": INSTANCE, "who": who(UID)},
                    bad,
                )

                @contextmanager
                def open_bridge(instance_id):
                    self.assertEqual(instance_id, INSTANCE)
                    yield fake

                with patch.object(cs, "_open_bridge", open_bridge):
                    with self.assertRaises(cs.CompetitorSourceError) as ctx:
                        cs.fetch_competitor(
                            TMALL_URL, buyer_instance=INSTANCE,
                            expected_buyer_fingerprint=cs.buyer_fingerprint(UID))
                self.assertEqual(ctx.exception.code, "identity_unverified")
                # Preflight + product GET were both sent; the product reply then failed verification.
                self.assertEqual(len(fake.calls), 2)

    def test_probe_buyer_uses_tracknick_only_and_keeps_uid_in_memory(self):
        fake = FakeBridge({
            "instance": INSTANCE, "who": who(), "whoAfter": who(),
            "value": "secret-tracknick-value",
        })

        @contextmanager
        def open_bridge(instance_id):
            self.assertEqual(instance_id, INSTANCE)
            yield fake

        with patch.object(cs, "_open_bridge", open_bridge):
            uid = cs.probe_buyer(INSTANCE)
        self.assertEqual(uid, UID)
        self.assertEqual(fake.calls, [
            {"launch": "https://item.taobao.com/robots.txt", "cookie": "tracknick"},
        ])
        self.assertNotIn("secret-tracknick-value", json.dumps(fake.calls))

        with patch.object(cs, "_open_bridge", side_effect=AssertionError("must not open")):
            for instance in ("", "  ", None, 123):
                with self.subTest(instance=instance), self.assertRaises(cs.CompetitorSourceError) as ctx:
                    cs.probe_buyer(instance)
                self.assertEqual(ctx.exception.code, "identity_unverified")

    def test_probe_buyer_identity_returns_nick_in_memory_and_keeps_uid_contract(self):
        fake = FakeBridge({
            "instance": INSTANCE,
            "who": who(uid=UID, nick="商家昵称"),
            "whoAfter": who(uid=UID, nick="商家昵称"),
            "value": "secret-tracknick-value",
        })

        @contextmanager
        def open_bridge(instance_id):
            self.assertEqual(instance_id, INSTANCE)
            yield fake

        with patch.object(cs, "_open_bridge", open_bridge):
            identity = cs.probe_buyer_identity(INSTANCE)
        self.assertEqual(identity, {"uid": UID, "nick": "商家昵称"})
        self.assertEqual(fake.calls, [
            {"launch": "https://item.taobao.com/robots.txt", "cookie": "tracknick"},
        ])
        self.assertNotIn("secret-tracknick-value", json.dumps(fake.calls))

        # Old callers and injected sources still get the bare UID from probe_buyer.
        legacy = FakeBridge({
            "instance": INSTANCE, "who": who(), "whoAfter": who(),
            "value": "secret-tracknick-value",
        })

        @contextmanager
        def open_legacy(instance_id):
            self.assertEqual(instance_id, INSTANCE)
            yield legacy

        with patch.object(cs, "_open_bridge", open_legacy):
            uid = cs.probe_buyer(INSTANCE)
        self.assertEqual(uid, UID)
        self.assertEqual(getattr(uid, "nick", ""), "b***r")
        self.assertEqual(legacy.calls, [
            {"launch": "https://item.taobao.com/robots.txt", "cookie": "tracknick"},
        ])

    def test_probe_buyer_identity_nick_projection_and_conflict(self):
        cases = [
            ("same nonempty", "商家昵称", "商家昵称", "商家昵称"),
            ("first only", "前置昵称", "", "前置昵称"),
            ("after only", "", "后置昵称", "后置昵称"),
            ("both empty", "", "", ""),
        ]
        for name, before, after, expected_nick in cases:
            fake = FakeBridge({
                "instance": INSTANCE,
                "who": who(uid=UID, nick=before),
                "whoAfter": who(uid=UID, nick=after),
            })

            @contextmanager
            def open_bridge(instance_id):
                self.assertEqual(instance_id, INSTANCE)
                yield fake

            with self.subTest(name=name), patch.object(cs, "_open_bridge", open_bridge):
                self.assertEqual(
                    cs.probe_buyer_identity(INSTANCE),
                    {"uid": UID, "nick": expected_nick},
                )
            self.assertEqual(fake.calls, [
                {"launch": "https://item.taobao.com/robots.txt", "cookie": "tracknick"},
            ])

        fake = FakeBridge({
            "instance": INSTANCE,
            "who": who(uid=UID, nick="Synthetic Prior Nick"),
            "whoAfter": who(uid=UID, nick="Known Merchant Nick"),
        })

        @contextmanager
        def open_conflict(instance_id):
            self.assertEqual(instance_id, INSTANCE)
            yield fake

        with patch.object(cs, "_open_bridge", open_conflict):
            with self.assertRaises(cs.CompetitorSourceError) as ctx:
                cs.probe_buyer_identity(INSTANCE)
        self.assertEqual(ctx.exception.code, "identity_unverified")
        self.assertEqual(fake.calls, [
            {"launch": "https://item.taobao.com/robots.txt", "cookie": "tracknick"},
        ])
        text = str(ctx.exception)
        for secret in ("Synthetic Prior Nick", "Known Merchant Nick", UID):
            self.assertNotIn(secret, text)

    def test_buyer_fingerprint_is_sha256_of_uid(self):
        expected = hashlib.sha256(UID.encode("utf-8")).hexdigest()
        actual = cs.buyer_fingerprint(UID)
        self.assertEqual(actual, expected)
        self.assertEqual(len(actual), 64)
        self.assertNotIn(UID, actual)
        for bad in ("", " ", None, 123):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                cs.buyer_fingerprint(bad)

    def test_open_bridge_uses_bridge_min_version_and_releases_lock(self):
        class Lease:
            def __init__(self):
                self.closed = False

            def close(self):
                self.closed = True

        class Bridge:
            def __init__(self):
                self.stopped = False

            def stop(self):
                self.stopped = True

        lease = Lease()
        bridge = Bridge()
        captured = {}

        def make_server(instance_id, **kwargs):
            captured.update({"instance_id": instance_id, **kwargs})
            return bridge

        with patch.object(review_bridge, "try_acquire_file_lock", return_value=lease), \
                patch.object(review_bridge, "_BridgeServer", side_effect=make_server):
            with cs._open_bridge(INSTANCE) as opened:
                self.assertIs(opened, bridge)
        self.assertEqual(captured, {"instance_id": INSTANCE, "probe": False,
                                     "min_version": (0, 10, 3)})
        self.assertTrue(bridge.stopped)
        self.assertTrue(lease.closed)

        with patch.object(review_bridge, "try_acquire_file_lock", return_value=None):
            with self.assertRaises(cs.CompetitorSourceError) as ctx:
                with cs._open_bridge(INSTANCE):
                    pass
        self.assertEqual(ctx.exception.code, "bridge_unavailable")

        lease2 = Lease()
        with patch.object(review_bridge, "try_acquire_file_lock", return_value=lease2), \
                patch.object(review_bridge, "_BridgeServer",
                             side_effect=ReviewFailure("bridge_unavailable")):
            with self.assertRaises(cs.CompetitorSourceError) as ctx:
                with cs._open_bridge(INSTANCE):
                    pass
        self.assertEqual(ctx.exception.code, "bridge_unavailable")
        self.assertTrue(lease2.closed)


class BasicFetchTests(unittest.TestCase):
    def test_tmall_visible_notice_stops_even_without_prior_gallery(self):
        html = html_with(ice_payload())
        for message in ("系统检测到当前访问存在异常", "系统检<b>测到</b>当前访问存在异&nbsp;常",
                        "恢复正常访问方式后，商品详情页将在一段时间后自动恢复。"):
            with self.subTest(message=message):
                notice = "<div>访问异常提示</div><span>查看帮助</span><p>" + message + "</p>"
                blocked = html.replace("<body>", "<body>" + notice)
                fake = page_bridge([], html=blocked, version="0.10.9")
                with patch.object(cs, "_open_bridge", return_value=nullcontext(fake)), \
                        patch.object(cs, "_probe_image_ratio") as probe, \
                        self.assertRaises(cs.CompetitorSourceError) as error:
                    cs.fetch_competitor(TMALL_URL, buyer_instance=INSTANCE, rendered=True,
                                        expected_buyer_fingerprint=cs.buyer_fingerprint(UID))
                self.assertEqual(error.exception.code, "risk")
                self.assertEqual(len(fake.calls), 2)
                probe.assert_not_called()
                hidden = html.replace("<body>", "<body><aside hidden>" + notice + "</aside>")
                result = cs._parse_page(hidden, ITEM_ID, image_probe=fake_probe)
                self.assertEqual(len(result["main_images_3x4"]), 5)

    def test_five_to_three_stops_before_sku_or_rendered_fallback(self):
        data = ice_payload()
        res = data["loaderData"]["home"]["data"]["res"]
        res["item"]["images"] = res["item"]["images"][:3]
        res["item"].pop("videos")
        res["skuCore"]["sku2info"] = {}
        for rendered in (True, False):
            fake = page_bridge([], html=html_with(data), version="0.10.9")
            with patch.object(cs, "_open_bridge", return_value=nullcontext(fake)), \
                    patch.object(cs, "_probe_image_ratio", side_effect=fake_probe), \
                    self.assertRaises(cs.CompetitorSourceError) as caught:
                cs.fetch_competitor(TMALL_URL, buyer_instance=INSTANCE, rendered=rendered,
                                    expected_buyer_fingerprint=cs.buyer_fingerprint(UID),
                                    had_five_portraits=True)
            self.assertEqual((caught.exception.code, caught.exception.risk_stage),
                             ("risk", "gallery_truncated"))
            self.assertEqual(len(fake.calls), 2)

    def test_default_never_opens_tabs_even_for_incomplete_product(self):
        data = payload()
        data["item"]["pcADescUrl"] = (
            f"https://market.m.taobao.com/app/detail-project/desc/index.html?id={ITEM_ID}"
            "&descVersion=7.0&type=1&f=desc%2Ftest&sellerType=B")
        for version in ("0.10.4", "0.10.9"):
            fake = page_bridge([reply(text=html_with(data))], html=html_with(data), version=version)
            with patch.object(cs, "_open_bridge", return_value=nullcontext(fake)), \
                    patch.object(cs, "_probe_image_ratio", side_effect=fake_probe):
                result = cs.fetch_competitor(TMALL_URL, buyer_instance=INSTANCE,
                                            expected_buyer_fingerprint=cs.buyer_fingerprint(UID))
            self.assertEqual([j["competitorPage"]["kind"] for j in fake.calls[2:]],
                             [] if version == "0.10.4" else ["html"])
            self.assertIn("sku_sale_price", result["missing"])
            self.assertNotIn("detail_images", result)

    def test_optional_media_does_not_trigger_navigation(self):
        fake = page_bridge([], html=html_with(complete_payload()), version="0.10.9")
        result = fetch_against(fake, rendered=False)
        self.assertEqual(len(fake.calls), 2)
        self.assertIn("main_images_1x1", result["missing"])

    def test_risk_at_each_stage_aborts_without_further_requests(self):
        for stage, fake, count in (
            ("identity", FakeBridge(reply(status=429)), 1),
            ("item_html", FakeBridge(page_probe(), reply(status=429)), 2),
            ("degraded", FakeBridge(page_probe(), page_get(html_with(
                payload(banner={"message": "系统检测到当前访问存在异常"})))), 2),
            ("sku_html", page_bridge([reply(status=429)], version="0.10.9"), 3),
            ("item_page", page_bridge([page_reply(errorCode="risk"), page_reply()],
                                      html=html_with(complete_payload()), version="0.10.9"), 4),
        ):
            with self.subTest(stage=stage):
                with self.assertRaises(cs.CompetitorSourceError) as caught:
                    fetch_against(fake, rendered=stage == "item_page")
                self.assertEqual(caught.exception.code, "risk")
                self.assertEqual(caught.exception.risk_stage, stage)
                self.assertEqual(len(fake.calls), count)
                if stage == "item_page":
                    self.assertEqual(fake.calls[-1]["competitorPage"]["kind"], "close")


class CompetitorPageProtocolTests(unittest.TestCase):
    def test_description_uses_pinned_render_session_and_excludes_raw_endpoint(self):
        data = ice_payload()
        detail_url = (f"https://market.m.taobao.com/app/detail-project/desc/index.html?id={ITEM_ID}"
                      "&descVersion=7.0&type=1&f=desc%2Ftest&sellerType=B")
        data["loaderData"]["home"]["data"]["res"]["item"]["pcADescUrl"] = detail_url
        url = "https://img.alicdn.com/imgextra/i1/123/image.jpg"
        images = [{"url": url, "sha256": "a" * 64}]
        fake = page_bridge([page_reply({"kind": "desc", "item_id": ITEM_ID, "images": [url]}), page_reply()],
                           html=html_with(data), version=None)
        submit = fake.submit
        def after_handshake(*args, **kwargs):
            fake.version = "0.10.9"
            return submit(*args, **kwargs)
        with patch.object(fake, "submit", side_effect=after_handshake), \
                patch.object(cs, "_download_description_images", return_value=images) as download:
            result = fetch_against(fake)
        download.assert_called_once_with([url])
        self.assertEqual(result["detail_images"], images)
        desc, close = fake.calls[2:]
        self.assertEqual(desc["expectUid"], UID)
        self.assertEqual(desc["competitorPage"]["descUrl"], detail_url)
        self.assertEqual(desc["competitorPage"]["sessionId"], close["competitorPage"]["sessionId"])
        self.assertNotIn(detail_url, json.dumps(result))
        self.assertIsNone(cs._description_url({"pcADescUrl": detail_url + "&id=1234"}, ITEM_ID))
        # New Tmall icoss!<id>!<hash> format is also accepted, while junk is rejected.
        icoss_url = (f"//market.m.taobao.com/app/detail-project/desc/index.html?id={ITEM_ID}"
                     f"&descVersion=7.0&type=1&f=icoss!0{ITEM_ID}!11260778426&sellerType=B")
        self.assertEqual(
            cs._description_url({"pcADescUrl": icoss_url}, ITEM_ID),
            "https:" + icoss_url,
        )
        self.assertIsNone(
            cs._description_url(
                {"pcADescUrl": icoss_url.replace("icoss!", "../etc!")}, ITEM_ID)
        )

    def test_v01012_default_fetch_sweeps_skus_in_single_tab_and_fetches_description(self):
        data = ice_payload()
        data["loaderData"]["home"]["data"]["res"]["skuBase"]["skus"] = [
            {"skuId": "201", "propPath": "1:11"},
            {"skuId": "202", "propPath": "1:12"},
            {"skuId": "203", "propPath": "1:13"},
        ]
        data["loaderData"]["home"]["data"]["res"]["skuBase"]["props"] = [
            {"pid": "1", "name": "颜色", "values": [
                {"vid": "11", "name": "红"},
                {"vid": "12", "name": "蓝"},
                {"vid": "13", "name": "绿"},
            ]},
        ]
        data["loaderData"]["home"]["data"]["res"]["skuCore"]["sku2info"] = {
            "0": {"quantity": 100},
            "201": {"quantity": 100},
            "202": {"quantity": 100},
            "203": {"quantity": 100},
        }
        icoss_url = (f"https://market.m.taobao.com/app/detail-project/desc/index.html?id={ITEM_ID}"
                     f"&descVersion=7.0&type=1&f=icoss!0{ITEM_ID}!11260778426&sellerType=B")
        data["loaderData"]["home"]["data"]["res"]["item"]["pcADescUrl"] = icoss_url
        desc_img = "https://img.alicdn.com/imgextra/i1/123/desc.jpg"
        images = [{"url": desc_img, "sha256": "b" * 64}]
        swept_page = item_page(
            sku_ids=["201", "202", "203"],
            selected_sku_id="203",
            price="199.00",
            sale_price="129.00",
            all_prices=[
                {"sku_id": "201", "name": "红", "price": "188.00", "sale_price": "108.80", "source": "page_data"},
                {"sku_id": "202", "name": "蓝", "price": "198.00", "sale_price": None, "source": "page_data"},
                {"sku_id": "203", "name": "绿", "price": "199.00", "sale_price": "129.00", "source": "page_data"},
            ],
        )
        fake = page_bridge(
            [
                page_reply(swept_page),       # single item page with sweepSkus=True (skips redundant html probe)
                page_reply({"kind": "desc", "item_id": ITEM_ID, "images": [desc_img]}),
                page_reply(),                 # close session
            ],
            html=html_with(data),
            version="0.10.12",
        )
        with patch.object(cs, "_download_description_images", return_value=images) as download, \
                patch.object(cs, "_resolve_mi_id", return_value="00007bElPdjOOaWLc88ekGF5KhhMNwNqEPo2gJpr0kLtBVo"):
            result = fetch_against(fake, rendered=False)
        comp_calls = [j["competitorPage"] for j in fake.calls if "competitorPage" in j]
        self.assertEqual([c["kind"] for c in comp_calls], ["item", "desc", "close"])
        item_call = comp_calls[0]
        self.assertTrue(item_call.get("sweepSkus"))
        self.assertEqual(item_call["sessionId"], comp_calls[1]["sessionId"])
        # icoss! desc URLs directly use descVersion=6.0 so renderDescV6 populates images.
        self.assertIn("descVersion=6.0", comp_calls[1]["descUrl"])
        by_id = {s["sku_id"]: s for s in result["skus"]}
        self.assertEqual(by_id["201"]["sale_price"], "108.80")
        self.assertEqual(by_id["202"]["price"], "198.00")
        self.assertIsNone(by_id["202"]["sale_price"])
        self.assertEqual(by_id["203"]["sale_price"], "129.00")
        self.assertEqual(result["detail_images"], images)
        download.assert_called_once_with([desc_img])

        # When the item page itself already extracts desc_images in-page (v0.10.13),
        # no separate desc tab navigation is needed at all (1 page load total).
        swept_with_desc = {**swept_page, "desc_images": [desc_img]}
        fake2 = page_bridge(
            [
                page_reply(swept_with_desc),
                page_reply(),
            ],
            html=html_with(data),
            version="0.10.13",
        )
        with patch.object(cs, "_download_description_images", return_value=images) as download2, \
                patch.object(cs, "_resolve_mi_id", return_value="00007bElPdjOOaWLc88ekGF5KhhMNwNqEPo2gJpr0kLtBVo"):
            result2 = fetch_against(fake2, rendered=False)
        comp_calls2 = [j["competitorPage"] for j in fake2.calls if "competitorPage" in j]
        self.assertEqual([c["kind"] for c in comp_calls2], ["item", "close"])
        self.assertEqual(result2["detail_images"], images)
        download2.assert_called_once_with([desc_img])

    def test_bridge_version_gates_page_protocol_and_job_shape(self):
        html = html_with(complete_payload())
        for version in (None, "0.10.3", "0.10.4-beta", "0.10", "bogus"):
            with self.subTest(version=version):
                fake = FakeBridge(page_probe(), page_get(html), version=version)
                result = fetch_against(fake)
                self.assertEqual(len(fake.calls), 2)
                self.assertFalse(any("competitorPage" in call for call in fake.calls))
                self.assertEqual(result["title"], "合成暖手宝")

        fake = page_bridge([page_reply(item_page())], html=html, version="0.10.4")
        result = fetch_against(fake)
        self.assertEqual(len(fake.calls), 3)
        self.assertEqual(fake.calls[2], {
            "launch": "https://item.taobao.com/robots.txt",
            "competitorPage": {
                "kind": "item", "itemId": ITEM_ID,
                "skuId": "9001", "host": "detail.tmall.com",
            },
            "expectUid": UID,
        })
        self.assertEqual(set(fake.calls[2]),
                         {"launch", "competitorPage", "expectUid"})
        self.assertNotIn("sessionId", fake.calls[2]["competitorPage"])
        self.assertFalse(any(
            call.get("competitorPage", {}).get("kind") == "close"
            for call in fake.calls))
        self.assertNotIn(UID, json.dumps(result))

        fake = page_bridge(
            [page_reply(item_page()), page_reply()],
            html=html, version="0.10.5")
        result = fetch_against(fake)
        self.assertEqual(len(fake.calls), 4)
        self.assertEqual(fake.calls[2]["competitorPage"]["kind"], "item")
        session = fake.calls[2]["competitorPage"]["sessionId"]
        self.assertRegex(session, r"^[0-9a-f]{32}$")
        self.assertEqual(fake.calls[3], {
            "launch": "https://item.taobao.com/robots.txt",
            "competitorPage": {
                "kind": "close", "itemId": ITEM_ID, "sessionId": session,
            },
        })
        self.assertEqual(set(fake.calls[3]), {"launch", "competitorPage"})
        self.assertNotIn("expectUid", fake.calls[3])
        self.assertNotIn(session, json.dumps(result))

    def test_single_page_session_reuses_tab_for_14_skus_shop_and_closes(self):
        data, entries = fixture_14_payload()
        html = html_with(data)
        baseline = cs._parse_page(html, ITEM_ID, image_probe=fake_probe)
        ids = [sku["sku_id"] for sku in baseline["skus"]]
        first_sku = cs._first_page_sku(baseline["skus"])
        self.assertEqual(len(ids), 14)

        def picked(sku_id):
            return page_reply(item_page(
                selected_sku_id=sku_id, price="188", sale_price="139",
                price_scope="sku", all_prices=[], sku_ids=ids))

        replies = [page_reply(errorCode="parse_failed")]
        replies.append(picked(first_sku))
        replies.extend(picked(sku_id) for sku_id in ids
                       if sku_id != first_sku)
        replies.append(page_reply(
            shop_page(host="shop303289203.taobao.com")))
        replies.append(page_reply())
        fake = page_bridge(replies, html=html, version="0.10.5")
        result = fetch_against(fake)

        html_call = fake.calls[2]
        self.assertEqual(html_call["competitorPage"], {
            "kind": "html", "itemId": ITEM_ID,
            "skuId": first_sku, "host": "detail.tmall.com",
        })
        self.assertNotIn("sessionId", html_call["competitorPage"])
        self.assertEqual(html_call["expectUid"], UID)

        page_calls = fake.calls[3:-1]
        page_jobs = [call["competitorPage"] for call in page_calls]
        self.assertEqual(len(page_jobs), 15)
        self.assertEqual([job["kind"] for job in page_jobs],
                         ["item"] * 14 + ["shop"])
        item_jobs = [job for job in page_jobs if job["kind"] == "item"]
        self.assertEqual(
            [job["skuId"] for job in item_jobs],
            [first_sku] + [sku_id for sku_id in ids if sku_id != first_sku])
        self.assertEqual(len({job["skuId"] for job in item_jobs}), 14)
        session = page_jobs[0]["sessionId"]
        self.assertRegex(session, r"^[0-9a-f]{32}$")
        self.assertTrue(all(
            job["sessionId"] == session for job in page_jobs))
        self.assertTrue(all(
            call["expectUid"] == UID for call in page_calls))

        close_call = fake.calls[-1]
        self.assertEqual(close_call, {
            "launch": cs.LAUNCH,
            "competitorPage": {
                "kind": "close", "itemId": ITEM_ID, "sessionId": session,
            },
        })
        self.assertEqual(set(close_call), {"launch", "competitorPage"})
        self.assertNotIn("expectUid", close_call)
        self.assertEqual(fake.timeouts[-1],
                         cs.COMPETITOR_PAGE_CLOSE_SECONDS)
        self.assertNotIn(session, json.dumps(result))

        skus = {sku["sku_id"]: sku for sku in result["skus"]}
        for sku_id, _name, _price, _sale in entries:
            self.assertEqual(
                (skus[sku_id]["price"], skus[sku_id]["sale_price"]),
                ("188", "139"))
        self.assertNotIn("sku_price", result["missing"])
        self.assertNotIn("sku_sale_price", result["missing"])

    def test_session_close_runs_on_soft_failure_and_ignores_cleanup_error(self):
        data = payload()
        data["skuCore"]["sku2info"] = {
            "0": {"price": {"priceMoney": 0, "priceText": "168-208"}},
        }
        html = html_with(data)
        fake = page_bridge([
            page_reply(errorCode="parse_failed"),
            page_reply(errorCode="timeout", error="timeout"),
            RuntimeError("cleanup transport failed"),
        ], html=html, version="0.10.5")
        result = fetch_against(fake)

        self.assertEqual(result["title"], "合成暖手宝")
        self.assertIn("sku_price", result["missing"])
        self.assertEqual(len(fake.calls), 5)
        self.assertEqual(fake.calls[2]["competitorPage"]["kind"], "html")
        self.assertNotIn("sessionId", fake.calls[2]["competitorPage"])
        session = fake.calls[3]["competitorPage"]["sessionId"]
        self.assertRegex(session, r"^[0-9a-f]{32}$")
        self.assertEqual(fake.calls[4], {
            "launch": cs.LAUNCH,
            "competitorPage": {
                "kind": "close", "itemId": ITEM_ID, "sessionId": session,
            },
        })

    def test_session_close_on_risk_does_not_mask_original_error(self):
        data = payload()
        data["skuCore"]["sku2info"] = {
            "0": {"price": {"priceMoney": 0, "priceText": "168-208"}},
        }
        html = html_with(data)
        fake = page_bridge([
            page_reply(errorCode="parse_failed"),
            page_reply(errorCode="risk", error="risk"),
            RuntimeError("cleanup transport failed"),
        ], html=html, version="0.10.5")
        with self.assertRaises(cs.CompetitorSourceError) as ctx:
            fetch_against(fake)
        self.assertEqual(ctx.exception.code, "risk")
        self.assertEqual(len(fake.calls), 5)
        self.assertEqual(fake.calls[2]["competitorPage"]["kind"], "html")
        self.assertNotIn("sessionId", fake.calls[2]["competitorPage"])
        self.assertEqual(fake.calls[4]["competitorPage"]["kind"], "close")
        self.assertEqual(
            fake.calls[4]["competitorPage"]["sessionId"],
            fake.calls[3]["competitorPage"]["sessionId"])

    def test_session_close_on_cancel_but_not_before_any_page_attempt(self):
        data = payload()
        data["skuCore"]["sku2info"] = {
            "0": {"price": {"priceMoney": 0, "priceText": "168-208"}},
        }
        html = html_with(data)

        fake = page_bridge([
            page_reply(errorCode="parse_failed"),
            page_reply(item_page(
                selected_sku_id="9001", price="188", sale_price="139")),
            page_reply(),
        ], html=html, version="0.10.5")

        def cancel_after_first_page():
            if len(fake.calls) >= 4:
                raise TaskCancelled()

        with patch.object(cs, "check_cancel",
                          side_effect=cancel_after_first_page):
            with self.assertRaises(TaskCancelled):
                fetch_against(fake)
        self.assertEqual(len(fake.calls), 5)
        self.assertEqual(fake.calls[2]["competitorPage"]["kind"], "html")
        self.assertNotIn("sessionId", fake.calls[2]["competitorPage"])
        self.assertEqual(fake.calls[4]["competitorPage"]["kind"], "close")
        self.assertEqual(
            fake.calls[4]["competitorPage"]["sessionId"],
            fake.calls[3]["competitorPage"]["sessionId"])

        fake = page_bridge([], html=html, version="0.10.5")

        def cancel_before_page():
            if len(fake.calls) >= 2:
                raise TaskCancelled()

        with patch.object(cs, "check_cancel", side_effect=cancel_before_page):
            with self.assertRaises(TaskCancelled):
                fetch_against(fake)
        self.assertEqual(len(fake.calls), 2)
        self.assertFalse(any(
            call.get("competitorPage", {}).get("kind") == "close"
            for call in fake.calls))

    def test_session_id_is_fresh_hex_and_absent_from_legacy_calls_and_result(self):
        html = html_with(complete_payload())
        sessions = []
        for _ in range(2):
            fake = page_bridge([
                page_reply(item_page()), page_reply(),
            ], html=html, version="0.10.5")
            result = fetch_against(fake)
            session = fake.calls[2]["competitorPage"]["sessionId"]
            self.assertRegex(session, r"^[0-9a-f]{32}$")
            self.assertNotIn("sessionId", json.dumps(fake.calls[:2]))
            self.assertNotIn(session, json.dumps(result))
            sessions.append(session)
        self.assertNotEqual(sessions[0], sessions[1])

    def test_0_10_4_keeps_per_page_jobs_without_session_or_close(self):
        data = payload()
        data["skuCore"]["sku2info"] = {
            "0": {"price": {"priceMoney": 0, "priceText": "168-208"}},
        }
        html = html_with(data)
        replies = [
            page_reply(item_page(
                selected_sku_id="9001", price="188", sale_price="139")),
            page_reply(item_page(
                selected_sku_id="9002", price="168", sale_price="119")),
            page_reply(item_page(
                selected_sku_id="9003", price="208", sale_price="159")),
        ]
        fake = page_bridge(replies, html=html, version="0.10.4")
        result = fetch_against(fake)
        self.assertEqual(len(fake.calls), 5)
        page_jobs = [call["competitorPage"] for call in fake.calls[2:]]
        self.assertEqual([job["kind"] for job in page_jobs],
                         ["item", "item", "item"])
        self.assertTrue(all("sessionId" not in job for job in page_jobs))
        self.assertFalse(any(job["kind"] == "close" for job in page_jobs))
        self.assertNotIn("sku_price", result["missing"])

    def test_background_html_probe_fills_prices_and_returns_zero_tab(self):
        data = ice_payload()
        res = data["loaderData"]["home"]["data"]["res"]
        res["skuCore"]["sku2info"] = {
            "0": {"price": {"priceTitle": "起价", "priceMoney": "16800",
                            "priceText": "168"}},
        }
        html = html_with(data)
        probe_html = html_with(ice_payload())
        baseline = cs._parse_page(
            html_with(ice_payload()), ITEM_ID, image_probe=fake_probe)
        fake = FakeBridge(
            page_probe(), page_get(html), reply(text=probe_html),
            version="0.10.5")
        with patch.object(cs, "COMPETITOR_PAGE_MAX_SECONDS", 2.0):
            result = fetch_against(fake)

        self.assertEqual(len(fake.calls), 3)
        self.assertEqual(fake.calls[2], {
            "launch": cs.LAUNCH,
            "competitorPage": {
                "kind": "html", "itemId": ITEM_ID,
                "skuId": "6150713285437", "host": "detail.tmall.com",
            },
            "expectUid": UID,
        })
        self.assertEqual(set(fake.calls[2]),
                         {"launch", "competitorPage", "expectUid"})
        self.assertNotIn("sessionId", json.dumps(fake.calls))
        self.assertGreater(fake.timeouts[2], 0.0)
        self.assertLessEqual(fake.timeouts[2], 2.0)
        self.assertLessEqual(
            fake.timeouts[2], cs.COMPETITOR_PAGE_REQUEST_SECONDS)
        self.assertFalse(any(
            call.get("competitorPage", {}).get("kind")
            in ("item", "shop", "close")
            for call in fake.calls))

        self.assertEqual(result["missing"], [])
        for field in ("title", "main_images_1x1",
                      "main_images_3x4", "main_video_url"):
            self.assertEqual(result[field], baseline[field])
        for sku, base_sku in zip(result["skus"], baseline["skus"]):
            self.assertEqual(
                (sku["price"], sku["sale_price"]),
                (base_sku["price"], base_sku["sale_price"]))

    def test_background_html_probe_trigger_version_and_preferred_sku(self):
        # Complete SSR prices never need the optional HTML probe.
        html = html_with(complete_payload())
        fake = page_bridge(
            [page_reply(item_page())], html=html, version="0.10.5")
        fetch_against(fake)
        self.assertEqual(fake.calls[2]["competitorPage"]["kind"], "item")
        self.assertNotIn("html", [
            call.get("competitorPage", {}).get("kind")
            for call in fake.calls])

        # Original 0.10.4 never gets an HTML job even when prices are missing.
        data = payload()
        data["skuCore"]["sku2info"] = {
            "0": {"price": {"priceTitle": "起价", "priceMoney": 0,
                            "priceText": "168-208"}},
        }
        html = html_with(data)
        replies = [
            page_reply(item_page(
                selected_sku_id="9001", price="188", sale_price="139")),
            page_reply(item_page(
                selected_sku_id="9002", price="168", sale_price="119")),
            page_reply(item_page(
                selected_sku_id="9003", price="208", sale_price="159")),
        ]
        fake = page_bridge(replies, html=html, version="0.10.4")
        fetch_against(fake)
        self.assertEqual(
            [call["competitorPage"]["kind"] for call in fake.calls[2:]],
            ["item", "item", "item"])

        # A known skuId in the caller URL anchors the same SKU HTML request.
        data = ice_payload()
        res = data["loaderData"]["home"]["data"]["res"]
        res["skuCore"]["sku2info"] = {
            "0": {"price": {"priceTitle": "起价", "priceMoney": "16800",
                            "priceText": "168"}},
        }
        fake = FakeBridge(
            page_probe(), page_get(html_with(data)),
            reply(text=html_with(ice_payload())), version="0.10.5")
        result = fetch_against(
            fake, url=TMALL_URL + "&skuId=6314856403517")
        self.assertEqual(fake.calls[2]["competitorPage"]["skuId"],
                         "6314856403517")
        self.assertEqual(result["missing"], [])

    def test_complete_ssr_snapshot_zero_tab_only_on_0_10_5(self):
        html = html_with(ice_payload())
        fake = FakeBridge(
            page_probe(), page_get(html), version="0.10.5")
        result = fetch_against(fake)
        self.assertEqual(len(fake.calls), 2)
        self.assertFalse(any(
            "competitorPage" in call for call in fake.calls))
        self.assertEqual(result["missing"], [])
        self.assertEqual(result["main_images_1x1"], [
            "https://img.alicdn.com/imgextra/i4/2220594802022/"
            "O1CN01vRmxz0Jr4JG1chua_!!4611686018427383142-0-item_pic.jpg",
        ])

        fake = page_bridge([
            page_reply(item_page(
                selected_sku_id="6150713285437", price="188",
                sale_price="139",
                sku_ids=["6150713285437", "6314856403517"])),
            page_reply(shop_page()),
        ], html=html, version="0.10.4")
        fetch_against(fake)
        self.assertEqual(
            [call["competitorPage"]["kind"] for call in fake.calls[2:]],
            ["item", "shop"])

    def test_background_html_probe_soft_failure_keeps_ssr_and_tries_shop(self):
        data = ice_payload()
        res = data["loaderData"]["home"]["data"]["res"]
        res["skuCore"]["sku2info"] = {
            "0": {"price": {"priceTitle": "起价", "priceMoney": "16800",
                            "priceText": "168"}},
        }
        html = html_with(data)
        baseline = cs._parse_page(html, ITEM_ID, image_probe=fake_probe)
        probes = (
            page_reply(errorCode="parse_failed"),
            page_reply(errorCode="timeout"),
            page_reply(error="token=secret"),
            reply(status=500, text="boom"),
            reply(text=html_with({"item": {"title": "no id"}})),
        )
        for probe_reply in probes:
            with self.subTest(probe_reply=probe_reply):
                fake = FakeBridge(
                    page_probe(), page_get(html), probe_reply,
                    page_reply(errorCode="page_unavailable"),
                    page_reply(shop_page()),
                    page_reply(),
                    version="0.10.5")
                result = fetch_against(fake)

                self.assertEqual(
                    [call.get("competitorPage", {}).get("kind")
                     for call in fake.calls],
                    [None, None, "html", "item", "shop", "close"])
                self.assertEqual(fake.calls[2]["competitorPage"]["kind"], "html")
                self.assertNotIn("sessionId", fake.calls[2]["competitorPage"])
                session = fake.calls[3]["competitorPage"]["sessionId"]
                self.assertEqual(fake.calls[4]["competitorPage"]["sessionId"],
                                 session)
                self.assertEqual(fake.calls[5]["competitorPage"]["sessionId"],
                                 session)
                self.assertEqual(fake.calls[4]["competitorPage"]["shopId"],
                                 "303289203")
                self.assertNotIn("secret", json.dumps(result))
                self.assertEqual(result["title"], baseline["title"])
                self.assertEqual(result["main_images_3x4"],
                                 baseline["main_images_3x4"])
                self.assertEqual(result["main_video_url"],
                                 baseline["main_video_url"])
                self.assertEqual(result["skus"], baseline["skus"])
                self.assertIn("sku_price", result["missing"])
                self.assertEqual(result["main_images_1x1"], [
                    "https://gw.alicdn.com/imgextra/"
                    "O1CN01A5KSUI68zRJ1chua_!!2220594802022.jpg",
                ])

    def test_background_html_probe_security_errors_stop_without_page_or_close(self):
        data = ice_payload()
        res = data["loaderData"]["home"]["data"]["res"]
        res["skuCore"]["sku2info"] = {
            "0": {"price": {"priceTitle": "起价", "priceMoney": "16800",
                            "priceText": "168"}},
        }
        html = html_with(data)
        probe_html = html_with(ice_payload())
        cases = (
            (page_reply(errorCode="risk", error="risk"), "risk"),
            (page_reply(errorCode="login", error="login"), "login"),
            (page_reply(errorCode="permission_denied",
                        error="permission_denied"), "permission_denied"),
            (page_reply(errorCode="identity_unverified",
                        error="identity_unverified"), "identity_unverified"),
            (reply(text=probe_html, who=who(uid="other-uid")),
             "identity_unverified"),
            (reply(text=probe_html, instance="other-instance"),
             "identity_unverified"),
            (reply(status=403, text="<title>无权访问</title>"),
             "permission_denied"),
            (reply(status=429, text="slow"), "risk"),
            (reply(status=401, text="login"), "login"),
            (reply(text="<html><head><title>请登录</title></head></html>"),
             "login"),
            (reply(text="<html><head><title>安全验证</title></head></html>"),
             "risk"),
        )
        for probe_reply, expected in cases:
            with self.subTest(expected=expected, probe_reply=probe_reply):
                fake = FakeBridge(
                    page_probe(), page_get(html), probe_reply,
                    version="0.10.5")
                with self.assertRaises(cs.CompetitorSourceError) as ctx:
                    fetch_against(fake)
                self.assertEqual(ctx.exception.code, expected)
                self.assertEqual(len(fake.calls), 3)
                self.assertEqual(fake.calls[2]["competitorPage"]["kind"],
                                 "html")
                self.assertFalse(any(
                    call.get("competitorPage", {}).get("kind")
                    in ("item", "shop", "close")
                    for call in fake.calls))

    def test_background_html_probe_strict_anchor_and_range_checks(self):
        data = ice_payload()
        res = data["loaderData"]["home"]["data"]["res"]
        res["skuCore"]["sku2info"] = {
            "0": {"price": {"priceTitle": "起价", "priceMoney": "16800",
                            "priceText": "168"}},
        }
        html = html_with(data)
        probe_html = html_with(ice_payload())

        bad = ice_payload()
        bad["loaderData"]["home"]["data"]["res"]["item"]["itemId"] = "999999"
        for probe_reply in (
            reply(text=html_with(bad)),
            reply(text=probe_html,
                  landed="https://detail.tmall.com/item.htm?id=999999"),
        ):
            with self.subTest(probe_reply=probe_reply):
                fake = FakeBridge(
                    page_probe(), page_get(html), probe_reply,
                    version="0.10.5")
                with self.assertRaises(cs.CompetitorSourceError) as ctx:
                    fetch_against(fake)
                self.assertEqual(ctx.exception.code, "source_conflict")
                self.assertEqual(len(fake.calls), 3)
                self.assertFalse(any(
                    call.get("competitorPage", {}).get("kind")
                    in ("item", "shop", "close")
                    for call in fake.calls))

        # Range-only/unknown SKU metadata in the probe HTML must not be
        # attributed as exact prices; the verified SSR snapshot stays as-is.
        range_data = ice_payload()
        rres = range_data["loaderData"]["home"]["data"]["res"]
        rres["skuCore"]["sku2info"] = {
            "0": {"price": {"priceTitle": "起价", "priceMoney": "16800",
                            "priceText": "168"}},
            "6150713285437": {
                "price": {"priceTitle": "优惠前", "priceMoney": 0,
                          "priceText": "168-208"},
            },
            "6314856403517": {
                "price": {"priceTitle": "优惠前", "priceMoney": 0,
                          "priceText": "168-208"},
            },
        }
        fake = FakeBridge(
            page_probe(), page_get(html), reply(text=html_with(range_data)),
            page_reply(errorCode="page_unavailable"),
            page_reply(shop_page()), page_reply(),
            version="0.10.5")
        result = fetch_against(fake)
        self.assertEqual(
            [call.get("competitorPage", {}).get("kind")
             for call in fake.calls],
            [None, None, "html", "item", "shop", "close"])
        for sku in result["skus"]:
            self.assertIsNone(sku["price"])
            self.assertIsNone(sku["sale_price"])
        self.assertIn("sku_price", result["missing"])

    def test_background_html_probe_landed_sku_binding(self):
        data = ice_payload()
        res = data["loaderData"]["home"]["data"]["res"]
        res["skuCore"]["sku2info"] = {
            "0": {"price": {"priceTitle": "起价", "priceMoney": "16800",
                            "priceText": "168"}},
        }
        html = html_with(data)
        probe_html = html_with(ice_payload())
        requested = "6314856403517"
        url = TMALL_URL + "&skuId=" + requested
        landed_ok = (
            "https://detail.tmall.com/item.htm?id=" + ITEM_ID
            + "&skuId=" + requested)
        landed_taobao_ok = (
            "https://item.taobao.com/item.htm?id=" + ITEM_ID
            + "&skuId=" + requested)
        landed_wrong = (
            "https://detail.tmall.com/item.htm?id=" + ITEM_ID
            + "&skuId=6150713285437")
        landed_missing = (
            "https://detail.tmall.com/item.htm?id=" + ITEM_ID)
        landed_duplicate = (
            "https://detail.tmall.com/item.htm?id=" + ITEM_ID
            + "&skuId=" + requested + "&skuId=" + requested)
        landed_invalid = (
            "https://detail.tmall.com/item.htm?id=" + ITEM_ID
            + "&skuId=not-a-sku")

        # Same-item official-domain redirects with the requested SKU (and the
        # legacy fixed-request path without landed) remain valid.
        for probe_reply in (
                reply(text=probe_html),
                reply(text=probe_html, landed=landed_ok),
                reply(text=probe_html, landed=landed_taobao_ok)):
            with self.subTest(probe_reply=probe_reply):
                fake = FakeBridge(
                    page_probe(), page_get(html), probe_reply,
                    version="0.10.5")
                result = fetch_against(fake, url=url)
                self.assertEqual(len(fake.calls), 3)
                self.assertEqual(
                    fake.calls[2]["competitorPage"]["skuId"], requested)
                self.assertEqual(result["missing"], [])
                self.assertFalse(any(
                    call.get("competitorPage", {}).get("kind")
                    in ("item", "shop", "close")
                    for call in fake.calls))

        # A mismatched, duplicate or syntactically invalid landed skuId is a
        # hard source conflict: no prices are merged and no page/close runs.
        for landed in (landed_wrong, landed_duplicate, landed_invalid):
            with self.subTest(landed=landed):
                fake = FakeBridge(
                    page_probe(), page_get(html),
                    reply(text=probe_html, landed=landed),
                    version="0.10.5")
                with self.assertRaises(cs.CompetitorSourceError) as ctx:
                    fetch_against(fake, url=url)
                self.assertEqual(ctx.exception.code, "source_conflict")
                self.assertEqual(len(fake.calls), 3)
                self.assertFalse(any(
                    call.get("competitorPage", {}).get("kind")
                    in ("item", "shop", "close")
                    for call in fake.calls))

        # A legal same-item redirect that drops skuId cannot be used as an
        # SKU-exact HTML source; the verified SSR stays and page completion
        # still runs.
        fake = FakeBridge(
            page_probe(), page_get(html),
            reply(text=probe_html, landed=landed_missing),
            page_reply(errorCode="page_unavailable"),
            page_reply(errorCode="page_unavailable"),
            page_reply(),
            version="0.10.5")
        result = fetch_against(fake, url=url)
        self.assertEqual(
            [call.get("competitorPage", {}).get("kind")
             for call in fake.calls],
            [None, None, "html", "item", "shop", "close"])
        for sku in result["skus"]:
            self.assertIsNone(sku["price"])
            self.assertIsNone(sku["sale_price"])
        self.assertIn("sku_price", result["missing"])
        self.assertIn("sku_sale_price", result["missing"])

        # Landing-SKU validation must not hide a later risk/login/permission
        # stop in the same reply.
        for probe_reply, expected in (
                (reply(text=probe_html, landed=landed_wrong, status=429),
                 "risk"),
                (reply(text=probe_html, landed=landed_wrong,
                       redirectedAway=True), "risk"),
                (reply(text="<html><head><title>安全验证</title></head></html>",
                       landed=landed_wrong), "risk"),
                (reply(text="<html><head><title>安全验证</title></head></html>",
                       landed=landed_missing), "risk"),
                (reply(status=403, text="<html><title>无权访问</title></html>",
                       landed=landed_wrong), "permission_denied")):
            with self.subTest(expected=expected, probe_reply=probe_reply):
                fake = FakeBridge(
                    page_probe(), page_get(html), probe_reply,
                    version="0.10.5")
                with self.assertRaises(cs.CompetitorSourceError) as ctx:
                    fetch_against(fake, url=url)
                self.assertEqual(ctx.exception.code, expected)
                self.assertEqual(len(fake.calls), 3)
                self.assertFalse(any(
                    call.get("competitorPage", {}).get("kind")
                    in ("item", "shop", "close")
                    for call in fake.calls))

    def test_background_html_probe_partial_prices_reuse_owned_page(self):
        data = ice_payload()
        res = data["loaderData"]["home"]["data"]["res"]
        res["skuCore"]["sku2info"] = {
            "0": {"price": {"priceTitle": "起价", "priceMoney": "16800",
                            "priceText": "168"}},
        }
        html = html_with(data)
        partial = ice_payload()
        pres = partial["loaderData"]["home"]["data"]["res"]
        pres["skuCore"]["sku2info"] = {
            "0": {"price": {"priceTitle": "起价", "priceMoney": "16800",
                            "priceText": "168"}},
            "6150713285437": {
                "price": {"priceTitle": "优惠前", "priceMoney": "18800",
                          "priceText": "188"},
                "subPrice": {"priceTitle": "券后", "priceMoney": "13900",
                             "priceText": "139"},
            },
        }
        fake = FakeBridge(
            page_probe(), page_get(html), reply(text=html_with(partial)),
            page_reply(errorCode="page_unavailable"),
            page_reply(shop_page()), page_reply(),
            version="0.10.5")
        result = fetch_against(fake)

        self.assertEqual(
            [call.get("competitorPage", {}).get("kind")
             for call in fake.calls],
            [None, None, "html", "item", "shop", "close"])
        self.assertNotIn("sessionId", fake.calls[2]["competitorPage"])
        session = fake.calls[3]["competitorPage"]["sessionId"]
        self.assertEqual(fake.calls[4]["competitorPage"]["sessionId"], session)
        self.assertEqual(fake.calls[5]["competitorPage"]["sessionId"], session)
        skus = {sku["sku_id"]: sku for sku in result["skus"]}
        self.assertEqual(
            (skus["6150713285437"]["price"],
             skus["6150713285437"]["sale_price"]),
            ("188.00", "139.00"))
        self.assertIsNone(skus["6314856403517"]["price"])
        self.assertIsNone(skus["6314856403517"]["sale_price"])
        self.assertIn("sku_price", result["missing"])

    def test_background_html_probe_requires_complete_media_for_zero_tab(self):
        def remove_sku_images(res):
            for prop in res["skuBase"]["props"]:
                for value in prop.get("values", []):
                    value.pop("image", None)
            for sku in res["skuBase"]["skus"]:
                sku.pop("skuImages", None)

        mutations = (
            ("main_images_1x1",
             lambda res: res.pop("pcTrade", None)),
            ("main_images_3x4",
             lambda res: res["item"].__setitem__("images", [])),
            ("main_video_url",
             lambda res: res["item"].__setitem__("videos", [])),
            ("sku_image_url", remove_sku_images),
        )
        for missing_token, mutate in mutations:
            with self.subTest(missing_token=missing_token):
                ssr_data = copy.deepcopy(ice_payload())
                sres = ssr_data["loaderData"]["home"]["data"]["res"]
                mutate(sres)
                sres["skuCore"]["sku2info"] = {
                    "0": {"price": {"priceTitle": "起价",
                                    "priceMoney": "16800",
                                    "priceText": "168"}},
                }
                probe_data = copy.deepcopy(ice_payload())
                mutate(probe_data["loaderData"]["home"]["data"]["res"])
                fake = FakeBridge(
                    page_probe(), page_get(html_with(ssr_data)),
                    reply(text=html_with(probe_data)),
                    page_reply(errorCode="page_unavailable"),
                    page_reply(shop_page()), page_reply(),
                    version="0.10.5")
                result = fetch_against(fake)

                self.assertEqual(
                    [call.get("competitorPage", {}).get("kind")
                     for call in fake.calls],
                    [None, None, "html", "item", "shop", "close"])
                self.assertNotIn(
                    "sessionId", fake.calls[2]["competitorPage"])
                self.assertIn(
                    "sessionId", fake.calls[3]["competitorPage"])
                self.assertNotIn("sku_price", result["missing"])
                self.assertNotIn("sku_sale_price", result["missing"])
                if missing_token != "main_images_1x1":
                    self.assertIn(missing_token, result["missing"])
                else:
                    self.assertEqual(result["main_images_1x1"], [
                        "https://gw.alicdn.com/imgextra/"
                        "O1CN01A5KSUI68zRJ1chua_!!2220594802022.jpg",
                    ])

    def test_background_html_probe_budget_rate_limit_and_no_page_close(self):
        data = ice_payload()
        res = data["loaderData"]["home"]["data"]["res"]
        res["skuCore"]["sku2info"] = {
            "0": {"price": {"priceTitle": "起价", "priceMoney": "16800",
                            "priceText": "168"}},
        }
        html = html_with(data)

        with patch.object(cs, "COMPETITOR_PAGE_MAX_REQUESTS", 1):
            fake = FakeBridge(
                page_probe(), page_get(html),
                page_reply(errorCode="parse_failed"),
                version="0.10.5")
            result = fetch_against(fake)
        self.assertEqual(len(fake.calls), 3)
        self.assertEqual(fake.calls[2]["competitorPage"]["kind"], "html")
        self.assertFalse(any(
            call.get("competitorPage", {}).get("kind") == "close"
            for call in fake.calls))
        self.assertIn("sku_price", result["missing"])

        with patch.object(cs, "COMPETITOR_PAGE_MAX_SECONDS", 0):
            fake = FakeBridge(
                page_probe(), page_get(html), version="0.10.5")
            result = fetch_against(fake)
        self.assertEqual(len(fake.calls), 2)
        self.assertIn("sku_price", result["missing"])
        self.assertFalse(any(
            "competitorPage" in call for call in fake.calls))

        with patch.object(cs, "COMPETITOR_PAGE_MAX_SECONDS", 0.5):
            fake = FakeBridge(
                page_probe(), page_get(html),
                page_reply(errorCode="parse_failed"),
                page_reply(errorCode="page_unavailable"),
                page_reply(shop_page()), page_reply(),
                version="0.10.5")
            fetch_against(fake)
        self.assertGreater(fake.timeouts[2], 0.0)
        self.assertLessEqual(fake.timeouts[2], 0.5)
        self.assertLessEqual(
            fake.timeouts[2], cs.COMPETITOR_PAGE_REQUEST_SECONDS)

        sleeps = []

        def record_sleep(seconds):
            sleeps.append(seconds)
            self.assertGreaterEqual(len(fake.calls), 3)

        fake = FakeBridge(
            page_probe(), page_get(html),
            page_reply(errorCode="parse_failed"),
            page_reply(errorCode="page_unavailable"),
            page_reply(shop_page()), page_reply(),
            version="0.10.5")
        fetch_against(fake, sleep=record_sleep)
        self.assertEqual(
            sleeps, [cs.COMPETITOR_PAGE_MIN_INTERVAL] * 2)

    def test_background_html_probe_preserves_existing_ssr_prices(self):
        data = ice_payload()
        res = data["loaderData"]["home"]["data"]["res"]
        original = res["skuCore"]["sku2info"]["6150713285437"]
        res["skuCore"]["sku2info"] = {
            "0": {"price": {"priceTitle": "起价", "priceMoney": "16800",
                            "priceText": "168"}},
            "6150713285437": original,
        }
        probe_data = ice_payload()
        pres = probe_data["loaderData"]["home"]["data"]["res"]
        pres["skuCore"]["sku2info"]["6150713285437"] = {
            "price": {"priceTitle": "优惠前", "priceMoney": "99900",
                      "priceText": "999"},
            "subPrice": {"priceTitle": "券后", "priceMoney": "88800",
                         "priceText": "888"},
        }
        fake = FakeBridge(
            page_probe(), page_get(html_with(data)),
            reply(text=html_with(probe_data)), version="0.10.5")
        result = fetch_against(fake)

        self.assertEqual(len(fake.calls), 3)
        self.assertEqual(result["missing"], [])
        skus = {sku["sku_id"]: sku for sku in result["skus"]}
        self.assertEqual(
            (skus["6150713285437"]["price"],
             skus["6150713285437"]["sale_price"]),
            ("188.00", "139.00"))
        self.assertEqual(
            (skus["6314856403517"]["price"],
             skus["6314856403517"]["sale_price"]),
            ("188.00", "139.00"))

    def test_first_page_maps_only_known_exact_all_prices_and_filters(self):
        data = payload()
        html = html_with(data)
        all_prices = [
            {"sku_id": "9001", "price": "29.90", "price_label": "优惠前",
             "sale_price": "39.90", "sale_price_label": "券后",
             "source": "page_data"},
            {"sku_id": "9002", "price": "35.90", "price_label": "优惠前",
             "sale_price": "30.00", "sale_price_label": "券后",
             "source": "page_data"},
            {"sku_id": "9003", "price": "48.00", "price_label": "优惠前",
             "sale_price": "40.00", "sale_price_label": "券后",
             "source": "page_data"},
            {"sku_id": "0", "price": "29.90", "sale_price": "39.90",
             "source": "page_data"},
            {"sku_id": "9999", "price": "1", "sale_price": "2",
             "source": "page_data"},
        ]
        first = item_page(
            selected_sku_id="9002", price="999", sale_price="888",
            all_prices=all_prices)
        fake = page_bridge([page_reply(first)], html=html)
        result = fetch_against(fake)
        self.assertEqual(len(fake.calls), 3)
        skus = {sku["sku_id"]: sku for sku in result["skus"]}
        self.assertEqual((skus["9001"]["price"], skus["9001"]["sale_price"]),
                         ("29.90", "39.90"))
        self.assertEqual((skus["9002"]["price"], skus["9002"]["sale_price"]),
                         ("35.90", "30.00"))
        self.assertEqual((skus["9003"]["price"], skus["9003"]["sale_price"]),
                         ("48.00", "40.00"))
        self.assertEqual(skus["9003"]["sale_price_label"], "券后")
        self.assertNotIn("sku_price", result["missing"])
        self.assertNotIn("sku_sale_price", result["missing"])
        self.assertNotIn(UID, json.dumps(result))
        self.assertNotIn("expectUid", json.dumps(result))

    def test_all_prices_rejects_conflicts_ranges_display_and_unknown_ids(self):
        data = payload()
        data["skuCore"]["sku2info"] = {
            "0": {"price": {"priceMoney": 0, "priceText": "168-208"}},
        }
        html = html_with(data)
        all_prices = [
            {"sku_id": "9001", "price": "188", "sale_price": "139",
             "source": "page_data"},
            {"sku_id": "9001", "price": "199", "sale_price": "139",
             "source": "page_data"},
            {"sku_id": "9002", "price": "188起", "sale_price": "139",
             "source": "page_data"},
            {"sku_id": "9002", "price": "188", "sale_price": "139",
             "source": "display"},
            {"sku_id": "9003", "price": "208", "sale_price": "159",
             "source": "page_data"},
            {"sku_id": "0", "price": "168", "sale_price": "119",
             "source": "page_data"},
            {"sku_id": "9999", "price": "1", "sale_price": "2",
             "source": "page_data"},
        ]
        replies = [
            page_reply(item_page(
                selected_sku_id=None, price=None, sale_price=None,
                price_scope="missing", all_prices=all_prices)),
            page_reply(item_page(
                selected_sku_id="9002", price="168", sale_price="119",
                price_scope="sku", all_prices=[])),
        ]
        fake = page_bridge(replies, html=html)
        result = fetch_against(fake)
        page_jobs = [call["competitorPage"] for call in fake.calls[2:]]
        self.assertEqual(
            [(job["kind"], job.get("skuId")) for job in page_jobs],
            [("item", "9001"), ("item", "9002")],
        )
        skus = {sku["sku_id"]: sku for sku in result["skus"]}
        self.assertIsNone(skus["9001"]["price"])
        self.assertIsNone(skus["9001"]["sale_price"])
        self.assertEqual((skus["9002"]["price"], skus["9002"]["sale_price"]),
                         ("168", "119"))
        self.assertEqual((skus["9003"]["price"], skus["9003"]["sale_price"]),
                         ("208", "159"))
        self.assertIn("sku_price", result["missing"])
        self.assertIn("sku_sale_price", result["missing"])

    def test_followup_requires_selected_sku_scope_and_both_exact_fields(self):
        data = payload()
        data["skuCore"]["sku2info"] = {
            "0": {"price": {"priceMoney": 0, "priceText": "168-208"}},
        }
        html = html_with(data)
        replies = [
            page_reply(item_page(
                selected_sku_id=None, price=None, sale_price=None,
                price_scope="missing", all_prices=[])),
            page_reply(item_page(
                selected_sku_id="9001", price="188", sale_price="139",
                price_scope="sku", all_prices=[])),
            page_reply(item_page(
                selected_sku_id="9003", price="188", sale_price="139",
                price_scope="aggregate",
                display={"price": "188", "sale_price": "139", "range": True},
                all_prices=[])),
        ]
        fake = page_bridge(replies, html=html)
        result = fetch_against(fake)
        page_jobs = [call["competitorPage"] for call in fake.calls[2:]]
        self.assertEqual(
            [job.get("skuId") for job in page_jobs],
            ["9001", "9002", "9003"],
        )
        for sku in result["skus"]:
            self.assertIsNone(sku["price"])
            self.assertIsNone(sku["sale_price"])
        self.assertIn("sku_price", result["missing"])
        self.assertIn("sku_sale_price", result["missing"])

        # A top-level exact pair is ignored unless both fields are present.
        replies = [
            page_reply(item_page(
                selected_sku_id="9001", price="188", sale_price="139",
                price_scope="sku", all_prices=[])),
            page_reply(item_page(
                selected_sku_id="9002", price="188", sale_price=None,
                price_scope="sku", all_prices=[])),
            page_reply(item_page(
                selected_sku_id="9003", price=None, sale_price="139",
                price_scope="sku", all_prices=[])),
        ]
        fake = page_bridge(replies, html=html)
        result = fetch_against(fake)
        skus = {sku["sku_id"]: sku for sku in result["skus"]}
        self.assertEqual((skus["9001"]["price"], skus["9001"]["sale_price"]),
                         ("188", "139"))
        self.assertIsNone(skus["9002"]["price"])
        self.assertIsNone(skus["9003"]["price"])

    def test_security_and_identity_failures_abort_immediately(self):
        data = payload()
        data["skuCore"]["sku2info"] = {
            "0": {"price": {"priceMoney": 0, "priceText": "168-208"}},
        }
        html = html_with(data)
        for code in ("risk", "login", "permission_denied", "identity_unverified"):
            with self.subTest(code=code):
                fake = page_bridge(
                    [page_reply(errorCode=code, error=code)], html=html)
                with self.assertRaises(cs.CompetitorSourceError) as ctx:
                    fetch_against(fake)
                self.assertEqual(ctx.exception.code, code)
                self.assertEqual(len(fake.calls), 3)
                self.assertNotIn(UID, str(ctx.exception))

        fake = page_bridge(
            [page_reply(item_page(), who=who(uid="other-uid"))], html=html)
        with self.assertRaises(cs.CompetitorSourceError) as ctx:
            fetch_against(fake)
        self.assertEqual(ctx.exception.code, "identity_unverified")
        self.assertEqual(len(fake.calls), 3)

        fake = page_bridge([
            page_reply(item_page(all_prices=[])),
            page_reply(errorCode="risk", error="risk"),
        ], html=html)
        with self.assertRaises(cs.CompetitorSourceError) as ctx:
            fetch_against(fake)
        self.assertEqual(ctx.exception.code, "risk")
        self.assertEqual(len(fake.calls), 4)

        ice_html = html_with(ice_payload())
        fake = page_bridge([
            page_reply(item_page(shop_id="303289203")),
            page_reply(errorCode="login", error="login"),
        ], html=ice_html)
        with self.assertRaises(cs.CompetitorSourceError) as ctx:
            fetch_against(fake)
        self.assertEqual(ctx.exception.code, "login")
        self.assertEqual(len(fake.calls), 4)

        fake = page_bridge(
            [page_reply(errorCode="raw-secret", error="token=secret")],
            html=html)
        with self.assertRaises(cs.CompetitorSourceError) as ctx:
            fetch_against(fake)
        self.assertEqual(ctx.exception.code, "fetch_failed")
        self.assertNotIn("secret", str(ctx.exception))
        self.assertEqual(len(fake.calls), 3)

    def test_soft_page_errors_preserve_media_and_mark_missing(self):
        html = html_with(payload())
        for code in (
                "not_found", "parse_failed", "timeout", "page_unavailable",
                "invalid_request", "internal_error"):
            with self.subTest(code=code):
                fake = page_bridge(
                    [page_reply(errorCode=code, error=code)], html=html)
                result = fetch_against(fake)
                self.assertEqual(len(fake.calls), 3)
                self.assertEqual(result["title"], "合成暖手宝")
                self.assertEqual(len(result["skus"]), 3)
                self.assertIn("sku_price", result["missing"])
                self.assertIn("sku_sale_price", result["missing"])
                self.assertIn("main_images_1x1", result["missing"])

        fake = page_bridge([page_reply()], html=html)
        result = fetch_against(fake)
        self.assertEqual(len(fake.calls), 3)
        self.assertIn("sku_price", result["missing"])

        data = payload()
        data["skuCore"]["sku2info"] = {
            "0": {"price": {"priceMoney": 0, "priceText": "168-208"}},
        }
        html = html_with(data)
        replies = [
            page_reply(item_page(
                selected_sku_id=None, price=None, sale_price=None,
                price_scope="missing", all_prices=[])),
            page_reply(errorCode="not_found", error="not_found"),
            page_reply(item_page(
                selected_sku_id="9003", price="188", sale_price="139",
                price_scope="sku", all_prices=[])),
        ]
        fake = page_bridge(replies, html=html)
        result = fetch_against(fake)
        page_jobs = [call["competitorPage"]["skuId"] for call in fake.calls[2:]]
        self.assertEqual(page_jobs, ["9001", "9002", "9003"])
        skus = {sku["sku_id"]: sku for sku in result["skus"]}
        self.assertIsNone(skus["9001"]["price"])
        self.assertIsNone(skus["9002"]["price"])
        self.assertEqual((skus["9003"]["price"], skus["9003"]["sale_price"]),
                         ("188", "139"))
        self.assertIn("sku_price", result["missing"])

        data = payload()
        data["seller"] = {"shopId": "303289203"}
        html = html_with(data)
        replies = [
            page_reply(item_page(
                shop_id="303289203", selected_sku_id=None, price=None,
                sale_price=None, price_scope="missing", all_prices=[])),
            page_reply(errorCode="parse_failed", error="parse_failed"),
            page_reply(shop_page()),
        ]
        fake = page_bridge(replies, html=html)
        result = fetch_against(fake)
        self.assertEqual(len(fake.calls), 5)
        self.assertEqual(
            [call["competitorPage"]["kind"] for call in fake.calls[2:]],
            ["item", "item", "shop"],
        )
        self.assertEqual(result["main_images_1x1"], [
            "https://gw.alicdn.com/imgextra/"
            "O1CN01A5KSUI68zRJ1chua_!!2220594802022.jpg",
        ])
        self.assertIn("sku_price", result["missing"])

    def test_page_jobs_are_serial_rate_limited_bounded_and_cancellable(self):
        data = payload()
        data["skuCore"]["sku2info"] = {
            "0": {"price": {"priceMoney": 0, "priceText": "168-208"}},
        }
        html = html_with(data)
        replies = [
            page_reply(item_page(
                selected_sku_id="9001", price="188", sale_price="139")),
            page_reply(item_page(
                selected_sku_id="9002", price="168", sale_price="119")),
            page_reply(item_page(
                selected_sku_id="9003", price="188", sale_price="139")),
        ]
        fake = page_bridge(replies, html=html)
        sleeps = []

        def record_sleep(seconds):
            sleeps.append(seconds)
            self.assertGreaterEqual(len(fake.calls), 3)

        result = fetch_against(fake, sleep=record_sleep)
        self.assertEqual(len(sleeps), 2)
        self.assertTrue(all(value > 0 for value in sleeps))
        self.assertEqual(
            [call["competitorPage"]["skuId"] for call in fake.calls[2:]],
            ["9001", "9002", "9003"],
        )
        self.assertNotIn("sku_price", result["missing"])

        with patch.object(cs, "COMPETITOR_PAGE_MAX_FOLLOWUPS", 1):
            fake = page_bridge(replies[:2], html=html)
            result = fetch_against(fake)
        self.assertEqual(len(fake.calls), 4)
        skus = {sku["sku_id"]: sku for sku in result["skus"]}
        self.assertEqual(skus["9001"]["price"], "188")
        self.assertEqual(skus["9002"]["price"], "168")
        self.assertIsNone(skus["9003"]["price"])

        with patch.object(cs, "COMPETITOR_PAGE_MAX_REQUESTS", 2):
            fake = page_bridge(replies[:2], html=html)
            result = fetch_against(fake)
        self.assertEqual(len(fake.calls), 4)
        skus = {sku["sku_id"]: sku for sku in result["skus"]}
        self.assertEqual(skus["9001"]["price"], "188")
        self.assertEqual(skus["9002"]["price"], "168")
        self.assertIsNone(skus["9003"]["price"])

        with patch.object(cs, "COMPETITOR_PAGE_MAX_SECONDS", 0):
            fake = page_bridge([replies[0]], html=html)
            result = fetch_against(fake)
        self.assertEqual(len(fake.calls), 3)
        self.assertIn("sku_price", result["missing"])

        fake = page_bridge(replies, html=html)

        def cancel_after_first_page():
            if len(fake.calls) >= 3:
                raise TaskCancelled()

        with patch.object(cs, "check_cancel", side_effect=cancel_after_first_page):
            with self.assertRaises(TaskCancelled):
                fetch_against(fake)
        self.assertEqual(len(fake.calls), 3)

        fake = page_bridge(replies[:2], html=html)

        def cancel_during_sleep(_seconds):
            raise TaskCancelled()

        with self.assertRaises(TaskCancelled):
            fetch_against(fake, sleep=cancel_during_sleep)
        self.assertEqual(len(fake.calls), 3)

    def test_shop_target_verified_square_and_detail_fallback(self):
        html = html_with(ice_payload())
        baseline = cs._parse_page(html, ITEM_ID, image_probe=fake_probe)
        detail_square = baseline["main_images_1x1"]
        self.assertEqual(len(detail_square), 1)
        self.assertIn("O1CN01vRmxz0", detail_square[0])

        fake = page_bridge([
            page_reply(item_page(shop_id="303289203")),
            page_reply(shop_page()),
        ], html=html)
        result = fetch_against(fake)
        self.assertEqual(len(fake.calls), 4)
        self.assertEqual(fake.calls[2]["competitorPage"]["skuId"], "6150713285437")
        self.assertEqual(fake.calls[3], {
            "launch": "https://item.taobao.com/robots.txt",
            "competitorPage": {
                "kind": "shop", "itemId": ITEM_ID, "shopId": "303289203",
            },
            "expectUid": UID,
        })
        shop_image = (
            "https://gw.alicdn.com/imgextra/"
            "O1CN01A5KSUI68zRJ1chua_!!2220594802022.jpg")
        self.assertEqual(result["main_images_1x1"], [shop_image])
        self.assertNotIn("main_images_1x1", result["missing"])
        self.assertNotIn(UID, json.dumps(result))

        fallback_cases = [
            ("unverified", page_reply(shop_page(verified=False))),
            ("wrong_item", page_reply(shop_page(card_item_id="999"))),
            ("wrong_shop", page_reply(shop_page(shop_id="404"))),
            ("bad_cdn", page_reply(shop_page(
                image_url="https://evil.example/O1CN01A5KSUI68zRJ1chua.jpg"))),
            ("optimized_suffix", page_reply(shop_page(
                image_url=(
                    "https://gw.alicdn.com/imgextra/O1CN01A5KSUI68zRJ1chua_"
                    "!!2220594802022.jpg_460x460q50.jpg_.webp"),
                image_url_source="dom_optimized_stripped"))),
            ("bad_ratio", page_reply(shop_page(
                image_url="https://gw.alicdn.com/imgextra/O1CN01tall.jpg"))),
            ("soft_error", page_reply(errorCode="timeout", error="timeout")),
        ]
        for name, shop_reply in fallback_cases:
            with self.subTest(name=name):
                fake = page_bridge([
                    page_reply(item_page(shop_id="303289203")),
                    shop_reply,
                ], html=html)
                result = fetch_against(fake)
                self.assertEqual(len(fake.calls), 4)
                self.assertEqual(result["main_images_1x1"], detail_square)

    def test_shop_url_is_strict_and_shop_id_conflicts_skip_shop(self):
        expected_url = (
            "https://shop303289203.taobao.com/category.htm?topIds=" + ITEM_ID)
        self.assertEqual(
            cs._strict_shop_url(
                "https://shop303289203.taobao.com/category.htm?topIds=" + ITEM_ID,
                ITEM_ID),
            (expected_url, "303289203"))
        self.assertEqual(
            cs._strict_shop_url("//shop303289203.taobao.com", ITEM_ID),
            (expected_url, "303289203"))
        self.assertEqual(
            cs._strict_shop_url(
                "https://brand.tmall.com/category.htm?topIds=" + ITEM_ID,
                ITEM_ID),
            ("https://brand.tmall.com/category.htm?topIds=" + ITEM_ID, None))
        bad_urls = [
            "http://shop303289203.taobao.com/category.htm?topIds=" + ITEM_ID,
            "https://user@shop303289203.taobao.com/category.htm?topIds=" + ITEM_ID,
            "https://shop303289203.taobao.com:443/category.htm?topIds=" + ITEM_ID,
            "https://shop303289203.taobao.com/category.htm?topIds=" + ITEM_ID + "#x",
            "https://shop303289203.taobao.com/other.htm?topIds=" + ITEM_ID,
            "https://shop303289203.taobao.com/category.htm?topIds=123",
            "https://shop303289203.taobao.com/category.htm?topIds=" + ITEM_ID + "&spm=1",
            "https://shop303289203.taobao.com/category.htm?topIds=" + ITEM_ID + "&topIds=123",
            "https://detail.tmall.com/category.htm?topIds=" + ITEM_ID,
            "https://evil.example/category.htm?topIds=" + ITEM_ID,
            "",
        ]
        for raw in bad_urls:
            with self.subTest(raw=raw):
                self.assertIsNone(cs._strict_shop_url(raw, ITEM_ID))

        data = copy.deepcopy(ice_payload())
        seller = data["loaderData"]["home"]["data"]["res"]["seller"]
        seller.pop("shopId", None)
        seller["pcShopUrl"] = expected_url
        html = html_with(data)
        baseline = cs._parse_page(html, ITEM_ID, image_probe=fake_probe)
        fake = page_bridge([
            page_reply(item_page(shop_id=None)),
            page_reply(shop_page()),
        ], html=html)
        result = fetch_against(fake)
        self.assertEqual(fake.calls[3]["competitorPage"], {
            "kind": "shop", "itemId": ITEM_ID, "shopUrl": expected_url,
        })
        self.assertEqual(result["main_images_1x1"], [
            "https://gw.alicdn.com/imgextra/"
            "O1CN01A5KSUI68zRJ1chua_!!2220594802022.jpg",
        ])

        for bad in (
                "https://shop303289203.taobao.com/category.htm?topIds=123",
                "https://shop303289203.taobao.com/category.htm?topIds=" + ITEM_ID + "&spm=1",
                "http://shop303289203.taobao.com/category.htm?topIds=" + ITEM_ID):
            with self.subTest(bad_url=bad):
                data = copy.deepcopy(ice_payload())
                seller = data["loaderData"]["home"]["data"]["res"]["seller"]
                seller.pop("shopId", None)
                seller["shopUrl"] = bad
                html = html_with(data)
                baseline = cs._parse_page(html, ITEM_ID, image_probe=fake_probe)
                fake = page_bridge([page_reply(item_page(shop_id=None))], html=html)
                result = fetch_against(fake)
                self.assertEqual(len(fake.calls), 3)
                self.assertEqual(result["main_images_1x1"],
                                 baseline["main_images_1x1"])

        # A conflicting shop_id from the item page invalidates the shop target.
        html = html_with(ice_payload())
        baseline = cs._parse_page(html, ITEM_ID, image_probe=fake_probe)
        fake = page_bridge([
            page_reply(item_page(shop_id="404")),
        ], html=html)
        result = fetch_against(fake)
        self.assertEqual(len(fake.calls), 3)
        self.assertEqual(result["main_images_1x1"], baseline["main_images_1x1"])

        # Without a detail-page shop id/url, the item page's confirmed shop_id
        # supplies the shop target.
        html = html_with(complete_payload())
        fake = page_bridge([
            page_reply(item_page(shop_id="303289203")),
            page_reply(shop_page()),
        ], html=html)
        result = fetch_against(fake)
        self.assertEqual(fake.calls[3]["competitorPage"], {
            "kind": "shop", "itemId": ITEM_ID, "shopId": "303289203",
        })
        self.assertEqual(result["main_images_1x1"], [
            "https://gw.alicdn.com/imgextra/"
            "O1CN01A5KSUI68zRJ1chua_!!2220594802022.jpg",
        ])

    def test_sanitized_fourteen_sku_fixture_maps_all_intro_specs_exactly(self):
        data, entries = fixture_14_payload()
        html = html_with(data)
        expected_prices = {sku_id: (price, sale)
                           for sku_id, _name, price, sale in entries}
        all_prices = [
            {
                "sku_id": sku_id,
                "price": price, "price_label": "优惠前",
                "sale_price": sale, "sale_price_label": "券后",
                "source": "page_data",
            }
            for sku_id, _name, price, sale in entries
        ]
        first = item_page(
            selected_sku_id="6314856403517",
            price="168", price_label="优惠前",
            sale_price="119", sale_price_label="券后",
            price_scope="aggregate",
            all_prices=all_prices,
            sku_ids=[sku_id for sku_id, *_ in entries],
            sku_count=len(entries),
            shop_id="303289203",
        )
        fake = page_bridge([
            page_reply(first),
            page_reply(shop_page()),
        ], html=html)
        result = fetch_against(fake)
        self.assertEqual(len(fake.calls), 4)
        self.assertEqual(fake.calls[2]["competitorPage"]["skuId"], "6314856403517")
        self.assertEqual(fake.calls[3]["competitorPage"], {
            "kind": "shop", "itemId": ITEM_ID, "shopId": "303289203",
        })
        skus = {sku["sku_id"]: sku for sku in result["skus"]}
        self.assertEqual(set(skus), set(expected_prices))
        for sku_id, (price, sale) in expected_prices.items():
            self.assertEqual((skus[sku_id]["price"], skus[sku_id]["sale_price"]),
                             (price, sale))
            self.assertEqual(skus[sku_id]["price_label"], "优惠前")
            self.assertEqual(skus[sku_id]["sale_price_label"], "券后")
        for intro_id in (
                "6321984683627", "6150103964421", "6324215162872",
                "6150103964422", "6150103964423"):
            self.assertEqual(
                (skus[intro_id]["price"], skus[intro_id]["sale_price"]),
                ("188", "139"))
        self.assertNotIn("sku_price", result["missing"])
        self.assertNotIn("sku_sale_price", result["missing"])
        self.assertNotIn("main_images_1x1", result["missing"])
        self.assertIn("O1CN01A5KSUI68zRJ1chua", json.dumps(result))
        self.assertNotIn(UID, json.dumps(result))

    def test_page_expect_uid_filtering_keeps_invalid_uids_off_the_wire(self):
        self.assertEqual(cs._page_expect_uid("buyer-uid-1"), "buyer-uid-1")
        for bad in ("", "a" * 129, "a b", "a\nb", "a\x00b", None, 123):
            with self.subTest(bad=bad):
                self.assertIsNone(cs._page_expect_uid(bad))

    def test_anti_counterfeit_copy_and_generic_captcha_form_classification(self):
        html = html_with(payload())
        ordinary = html.replace(
            "</body>",
            "<p>刮开包装上的防伪涂层，请输入验证码查询真伪。</p></body>")
        self.assertEqual(
            len(cs._parse_page(ordinary, ITEM_ID, image_probe=fake_probe)["skus"]),
            3)
        for ui in (
                '<div id="nc-container"><button>验证</button></div>',
                '<form><label>请输入验证码<input name="code"></label>'
                '<button>提交</button></form>',
                '<form><label>验证码<input name="captcha"></label>'
                '<button>提交</button></form>',
                '<div><label>验证码</label><input name="code">'
                '<button>提交</button></div>'):
            with self.subTest(ui=ui):
                with self.assertRaises(cs.CompetitorSourceError) as ctx:
                    cs._parse_page(
                        ordinary.replace("</body>", ui + "</body>"),
                        ITEM_ID, image_probe=fake_probe)
                self.assertEqual(ctx.exception.code, "risk")

    def test_visible_challenge_ui_vs_product_forms_and_hidden_elements(self):
        html = html_with(payload())
        positives = [
            '<form><label>验证码</label><input name="code">'
            '<button>提交</button></form>',
            '<form><label>请输入验证码<input name="code"></label>'
            '<button>提交</button></form>',
            '<form><label>验证码<input name="code"></label>'
            '<button>验证</button></form>',
            '<div><label>验证码</label><input name="code">'
            '<button>提交</button></div>',
            '<div><input placeholder="请输入验证码" name="code">'
            '<button>提交</button></div>',
            '<div><input name="captcha"></div>',
            '<div id="captcha-box"><span>请完成安全验证</span></div>',
            '<form action="/punish"><button>提交</button></form>',
            '<p>刮开包装上的防伪涂层，请输入验证码查询真伪。</p>'
            '<div><label>验证码</label><input name="code">'
            '<button>提交</button></div>',
        ]
        for extra in positives:
            with self.subTest(positive=extra), \
                    self.assertRaises(cs.CompetitorSourceError) as ctx:
                cs._parse_page(
                    html.replace("</body>", extra + "</body>"),
                    ITEM_ID, image_probe=fake_probe)
            self.assertEqual(ctx.exception.code, "risk")

        for extra in (
                '<meta http-equiv="refresh" '
                'content="0;url=https://login.taobao.com/">',
        ):
            with self.subTest(extra=extra), \
                    self.assertRaises(cs.CompetitorSourceError) as ctx:
                cs._parse_page(
                    html.replace("<head>", "<head>" + extra),
                    ITEM_ID, image_probe=fake_probe)
            self.assertEqual(ctx.exception.code, "login")
        with self.assertRaises(cs.CompetitorSourceError) as ctx:
            cs._parse_page(
                html.replace(
                    "<head>",
                    '<head><meta http-equiv="refresh" content="0;url=/punish">'),
                ITEM_ID, image_probe=fake_probe)
        self.assertEqual(ctx.exception.code, "risk")
        with self.assertRaises(cs.CompetitorSourceError) as ctx:
            cs._parse_page(
                html.replace(
                    "</body>",
                    '<form action="https://login.taobao.com/member/login.jhtml">'
                    '<input name="login"></form></body>'),
                ITEM_ID, image_probe=fake_probe)
        self.assertEqual(ctx.exception.code, "login")

        negatives = [
            '<p>刮开包装上的防伪涂层，请输入验证码查询真伪。</p>',
            '<form action="/search"><input name="q" '
            'placeholder="搜索商品"><button>搜索</button></form>',
            '<form action="/order"><input name="skuId">'
            '<button>加入购物车</button></form>',
            '<form><label>防伪验证码</label><input name="code">'
            '<button>查询真伪</button></form>',
            '<form><label>防伪验证码</label><input name="code">'
            '<button>验证</button></form>',
            '<div><label>防伪验证码</label><input name="code">'
            '<button>查询真伪</button></div>',
            '<form><label>商品备注</label><input name="note">'
            '<button>提交</button></form>',
            '<div style="display:none"><form><label>验证码'
            '<input name="captcha"></label><button>提交</button></form></div>',
            '<div hidden><div id="nc-container"><button>验证</button></div></div>',
            '<input type="hidden" name="captcha" value="x">',
            '<div aria-hidden="true"><input name="captcha">'
            '<button>提交</button></div>',
            '<div class="hidden"><form><label>验证码</label>'
            '<input name="code"><button>提交</button></form></div>',
            '<div style="display:none"><form class="fm-login" '
            'action="https://login.taobao.com/member/login.jhtml">'
            '<input name="login"></form></div>',
        ]
        for extra in negatives:
            with self.subTest(negative=extra):
                result = cs._parse_page(
                    html.replace("</body>", extra + "</body>"),
                    ITEM_ID, image_probe=fake_probe)
                self.assertEqual(result["title"], "合成暖手宝")
                self.assertEqual(len(result["skus"]), 3)

    def test_followup_all_prices_keyed_values_beat_display_and_mismatch(self):
        data = payload()
        data["skuBase"]["props"][0]["values"][0]["name"] = "介绍→型号一"
        data["skuCore"]["sku2info"] = {
            "0": {"price": {"priceMoney": 0, "priceText": "168-208"}},
        }
        html = html_with(data)
        replies = [
            page_reply(item_page(
                selected_sku_id=None, price=None, sale_price=None,
                price_scope="missing", all_prices=[])),
            page_reply(item_page(
                selected_sku_id="9002", price="999", sale_price="888",
                price_scope="sku",
                display={"price": "999", "sale_price": "888", "range": True},
                all_prices=[{
                    "sku_id": "9001", "price": "188", "sale_price": "139",
                    "price_label": "优惠前", "sale_price_label": "券后",
                    "source": "page_data",
                }])),
            page_reply(item_page(
                selected_sku_id="9003", price="208", sale_price="159",
                price_scope="sku",
                display={"price": "208", "sale_price": "159", "range": False},
                all_prices=[{
                    "sku_id": "9002", "price": "168", "sale_price": "119",
                    "price_label": "优惠前", "sale_price_label": "券后",
                    "source": "page_data",
                }])),
        ]
        fake = page_bridge(replies, html=html)
        result = fetch_against(fake)
        self.assertEqual(
            [call["competitorPage"]["skuId"] for call in fake.calls[2:]],
            ["9002", "9001", "9003"],
        )
        skus = {sku["sku_id"]: sku for sku in result["skus"]}
        self.assertEqual((skus["9001"]["price"], skus["9001"]["sale_price"]),
                         ("188", "139"))
        self.assertEqual((skus["9002"]["price"], skus["9002"]["sale_price"]),
                         ("168", "119"))
        self.assertEqual((skus["9003"]["price"], skus["9003"]["sale_price"]),
                         ("208", "159"))
        self.assertNotIn("999", json.dumps(result))
        self.assertNotIn("888", json.dumps(result))
        self.assertNotIn("sku_price", result["missing"])
        self.assertNotIn("sku_sale_price", result["missing"])

    def test_all_prices_require_page_sku_ids_and_display_is_never_attributed(self):
        page = item_page(
            sku_ids=["9001", "9002"],
            all_prices=[
                {"sku_id": "9001", "price": "188", "sale_price": "139",
                 "source": "page_data"},
                {"sku_id": "9002", "price": "168", "sale_price": "119",
                 "source": "page_data"},
                {"sku_id": "9003", "price": "208", "sale_price": "159",
                 "source": "page_data"},
            ])
        candidates = cs._parse_all_prices(page, {"9001", "9002", "9003"})
        self.assertEqual(set(candidates), {"9001", "9002"})
        self.assertIsNone(cs._selected_sku_price_candidate(
            item_page(selected_sku_id="9003", price="208", sale_price="159",
                      sku_ids=["9001", "9002"]),
            "9003"))

        data = payload()
        data["skuBase"]["props"][0]["values"][0]["name"] = "介绍→型号一"
        data["skuCore"]["sku2info"] = {
            "0": {"price": {"priceMoney": 0, "priceText": "168-208"}},
        }
        html = html_with(data)
        replies = [
            page_reply(item_page(all_prices=[])),
            page_reply(item_page(
                selected_sku_id="9001", price="188", sale_price="139",
                price_scope="aggregate",
                display={"price": "188", "sale_price": "139", "range": True},
                all_prices=[])),
            page_reply(item_page(
                selected_sku_id=None, price=None, sale_price=None,
                price_scope="missing",
                display={"price": "168", "sale_price": "119", "range": False},
                all_prices=[])),
        ]
        fake = page_bridge(replies, html=html)
        result = fetch_against(fake)
        skus = {sku["sku_id"]: sku for sku in result["skus"]}
        # 9001 is an introduction-only spec: its aggregate/display 188/139 is
        # not attributed without an exact keyed all_prices value.
        self.assertIsNone(skus["9001"]["price"])
        self.assertIsNone(skus["9001"]["sale_price"])
        self.assertIsNone(skus["9002"]["price"])
        self.assertIsNone(skus["9002"]["sale_price"])
        self.assertIsNone(skus["9003"]["price"])
        self.assertIsNone(skus["9003"]["sale_price"])
        self.assertIn("sku_price", result["missing"])
        self.assertIn("sku_sale_price", result["missing"])

        # The same intro spec is filled when the followup page carries its
        # exact structured all_prices entry, even without a selected marker.
        replies = [
            page_reply(item_page(all_prices=[])),
            page_reply(item_page(
                selected_sku_id=None, price=None, sale_price=None,
                price_scope="missing",
                display={"price": "168", "sale_price": "119", "range": False},
                all_prices=[
                    {
                        "sku_id": "9001", "price": "188", "sale_price": "139",
                        "price_label": "优惠前", "sale_price_label": "券后",
                        "source": "page_data",
                    },
                    {
                        "sku_id": "9002", "price": "168", "sale_price": "119",
                        "price_label": "优惠前", "sale_price_label": "券后",
                        "source": "page_data",
                    },
                ])),
            page_reply(item_page(
                selected_sku_id="9003", price="208", sale_price="159",
                price_scope="sku", all_prices=[])),
        ]
        fake = page_bridge(replies, html=html)
        result = fetch_against(fake)
        skus = {sku["sku_id"]: sku for sku in result["skus"]}
        self.assertEqual((skus["9001"]["price"], skus["9001"]["sale_price"]),
                         ("188", "139"))
        self.assertEqual((skus["9002"]["price"], skus["9002"]["sale_price"]),
                         ("168", "119"))
        self.assertEqual((skus["9003"]["price"], skus["9003"]["sale_price"]),
                         ("208", "159"))
        self.assertNotIn("sku_price", result["missing"])
        self.assertNotIn("sku_sale_price", result["missing"])

    def test_top_level_exact_price_guard_and_all_prices_priority(self):
        data = payload()
        data["skuCore"]["sku2info"] = {
            "0": {"price": {"priceMoney": 0, "priceText": "168-208"}},
        }
        html = html_with(data)
        replies = [
            page_reply(item_page(
                selected_sku_id="9001", price="111", sale_price="99",
                price_scope="sku", all_prices=[])),
            page_reply(item_page(
                selected_sku_id="9002", price="168", sale_price="119",
                price_scope="sku", all_prices=[])),
            page_reply(item_page(
                selected_sku_id="9003", price="208", sale_price="159",
                price_scope="sku", all_prices=[])),
        ]
        fake = page_bridge(replies, html=html)
        result = fetch_against(fake)
        self.assertEqual(
            [call["competitorPage"]["skuId"] for call in fake.calls[2:]],
            ["9001", "9002", "9003"],
        )
        skus = {sku["sku_id"]: sku for sku in result["skus"]}
        self.assertEqual((skus["9001"]["price"], skus["9001"]["sale_price"]),
                         ("111", "99"))
        self.assertEqual((skus["9002"]["price"], skus["9002"]["sale_price"]),
                         ("168", "119"))
        self.assertEqual((skus["9003"]["price"], skus["9003"]["sale_price"]),
                         ("208", "159"))

        replies = [
            page_reply(item_page(
                selected_sku_id="9001", price="999", sale_price="888",
                price_scope="sku",
                all_prices=[
                    {"sku_id": "9001", "price": "188", "sale_price": "139",
                     "source": "page_data"},
                    {"sku_id": "9002", "price": "168", "sale_price": "119",
                     "source": "page_data"},
                    {"sku_id": "9003", "price": "208", "sale_price": "159",
                     "source": "page_data"},
                ])),
        ]
        fake = page_bridge(replies, html=html)
        result = fetch_against(fake)
        skus = {sku["sku_id"]: sku for sku in result["skus"]}
        self.assertEqual((skus["9001"]["price"], skus["9001"]["sale_price"]),
                         ("188", "139"))
        self.assertNotIn("999", json.dumps(result))
        self.assertNotIn("888", json.dumps(result))

    def test_real_bridge_page_timeout_respects_short_budget_and_keeps_ssr(self):
        html = html_with(ice_payload())
        baseline = cs._parse_page(html, ITEM_ID, image_probe=fake_probe)
        with review_bridge._BridgeServer(INSTANCE, ports=(0,)) as bridge:
            bridge.version = "0.10.4"
            seen = []
            page_taken = threading.Event()

            def local_peer():
                for rep in (page_probe(), page_get(html)):
                    job = bridge.take(5)
                    if not job:
                        return
                    seen.append(job)
                    if not bridge.deliver(dict(rep, id=job["id"])):
                        return
                job = bridge.take(5)
                if job:
                    seen.append(job)
                    page_taken.set()
                    # The claimed page job deliberately never replies.

            peer = threading.Thread(target=local_peer, daemon=True)
            peer.start()

            @contextmanager
            def local_open(instance):
                self.assertEqual(instance, INSTANCE)
                yield bridge

            started = time.monotonic()
            with patch.object(cs, "_open_bridge", local_open), \
                    patch.object(cs, "_probe_image_ratio", fake_probe), \
                    patch.object(cs, "COMPETITOR_PAGE_MAX_SECONDS", 0.25):
                result = cs.fetch_competitor(
                    TMALL_URL, buyer_instance=INSTANCE, rendered=True,
                    expected_buyer_fingerprint=cs.buyer_fingerprint(UID))
            elapsed = time.monotonic() - started
        self.assertTrue(page_taken.wait(1.0))
        peer.join(1.0)
        self.assertLess(elapsed, 2.0)
        self.assertEqual(len(seen), 3)
        self.assertEqual(seen[-1]["competitorPage"]["kind"], "item")
        self.assertEqual(result["title"], baseline["title"])
        self.assertEqual(result["main_images_1x1"], baseline["main_images_1x1"])
        self.assertEqual(result["main_images_3x4"], baseline["main_images_3x4"])
        self.assertEqual(result["skus"], baseline["skus"])

    def test_real_bridge_html_probe_timeout_respects_short_budget_and_keeps_ssr(self):
        data = ice_payload()
        res = data["loaderData"]["home"]["data"]["res"]
        res["skuCore"]["sku2info"] = {
            "0": {"price": {"priceTitle": "起价", "priceMoney": "16800",
                            "priceText": "168"}},
        }
        html = html_with(data)
        baseline = cs._parse_page(html, ITEM_ID, image_probe=fake_probe)
        with review_bridge._BridgeServer(INSTANCE, ports=(0,)) as bridge:
            bridge.version = "0.10.5"
            seen = []
            html_taken = threading.Event()

            def local_peer():
                for rep in (page_probe(), page_get(html)):
                    job = bridge.take(5)
                    if not job:
                        return
                    seen.append(job)
                    if not bridge.deliver(dict(rep, id=job["id"])):
                        return
                job = bridge.take(5)
                if job:
                    seen.append(job)
                    html_taken.set()
                    # The background HTML job deliberately never replies.

            peer = threading.Thread(target=local_peer, daemon=True)
            peer.start()

            @contextmanager
            def local_open(instance):
                self.assertEqual(instance, INSTANCE)
                yield bridge

            started = time.monotonic()
            with patch.object(cs, "_open_bridge", local_open), \
                    patch.object(cs, "_probe_image_ratio", fake_probe), \
                    patch.object(cs, "COMPETITOR_PAGE_MAX_SECONDS", 0.25):
                result = cs.fetch_competitor(
                    TMALL_URL, buyer_instance=INSTANCE, rendered=True,
                    expected_buyer_fingerprint=cs.buyer_fingerprint(UID))
            elapsed = time.monotonic() - started
        self.assertTrue(html_taken.wait(1.0))
        peer.join(1.0)
        self.assertLess(elapsed, 2.0)
        self.assertEqual(len(seen), 3)
        self.assertEqual(seen[-1]["competitorPage"], {
            "kind": "html", "itemId": ITEM_ID,
            "skuId": "6150713285437", "host": "detail.tmall.com",
        })
        self.assertNotIn("sessionId", seen[-1]["competitorPage"])
        self.assertFalse(any(
            call.get("competitorPage", {}).get("kind")
            in ("item", "shop", "close")
            for call in seen))
        self.assertEqual(result["title"], baseline["title"])
        self.assertEqual(result["main_images_1x1"], baseline["main_images_1x1"])
        self.assertEqual(result["main_images_3x4"], baseline["main_images_3x4"])
        self.assertEqual(result["main_video_url"], baseline["main_video_url"])
        self.assertEqual(result["skus"], baseline["skus"])

    def test_page_job_timeout_is_bounded_by_total_and_single_page_budget(self):
        html = html_with(complete_payload())
        fake = page_bridge([page_reply(item_page())], html=html)
        with patch.object(cs, "COMPETITOR_PAGE_MAX_SECONDS", 0.5):
            fetch_against(fake)
        self.assertIsNone(fake.timeouts[0])
        self.assertIsNone(fake.timeouts[1])
        self.assertIsNotNone(fake.timeouts[2])
        self.assertGreater(fake.timeouts[2], 0.0)
        self.assertLessEqual(fake.timeouts[2], 0.5)
        self.assertLessEqual(
            fake.timeouts[2], cs.COMPETITOR_PAGE_REQUEST_SECONDS)

    def test_ordinary_price_failure_still_attempts_trusted_shop_square(self):
        data = ice_payload()
        data["loaderData"]["home"]["data"]["res"].pop("skuCore", None)
        html = html_with(data)
        baseline = cs._parse_page(html, ITEM_ID, image_probe=fake_probe)
        shop_image = (
            "https://gw.alicdn.com/imgextra/"
            "O1CN01A5KSUI68zRJ1chua_!!2220594802022.jpg")
        for error in ({}, {"errorCode": "parse_failed"}):
            with self.subTest(error=error):
                fake = page_bridge([
                    page_reply(**error),
                    page_reply(shop_page(host="shop303289203.taobao.com")),
                ], html=html)
                result = fetch_against(fake)
                self.assertEqual(
                    [call["competitorPage"]["kind"]
                     for call in fake.calls[2:]],
                    ["item", "shop"],
                )
                self.assertEqual(
                    fake.calls[3]["competitorPage"]["shopId"], "303289203")
                self.assertEqual(result["main_images_1x1"], [shop_image])
                self.assertEqual(result["title"], baseline["title"])
                self.assertEqual(result["main_images_3x4"],
                                 baseline["main_images_3x4"])
                self.assertIn("sku_price", result["missing"])

        # A follow-up ordinary price failure still gets an independent shop
        # attempt under the same budget and identity constraints.
        fake = page_bridge([
            page_reply(item_page(
                selected_sku_id="6150713285437", price=None, sale_price=None,
                price_scope="missing", all_prices=[])),
            page_reply(errorCode="parse_failed"),
            page_reply(shop_page(host="shop303289203.taobao.com")),
        ], html=html)
        result = fetch_against(fake)
        self.assertEqual(
            [call["competitorPage"]["kind"] for call in fake.calls[2:]],
            ["item", "item", "shop"],
        )
        self.assertEqual(result["main_images_1x1"], [shop_image])
        self.assertEqual(result["main_images_3x4"], baseline["main_images_3x4"])

        # If the independent shop attempt also fails softly, the SSR square
        # remains intact.
        fake = page_bridge([
            page_reply(errorCode="parse_failed"),
            page_reply(errorCode="timeout"),
        ], html=html)
        result = fetch_against(fake)
        self.assertEqual(result["main_images_1x1"], baseline["main_images_1x1"])
        self.assertEqual(
            [call["competitorPage"]["kind"] for call in fake.calls[2:]],
            ["item", "shop"],
        )

    def test_permission_denied_page_error_is_security_hard_failure(self):
        data = payload()
        data["seller"] = {"shopId": "303289203"}
        html = html_with(data)
        fake = page_bridge([
            page_reply(errorCode="permission_denied",
                       error="permission_denied"),
        ], html=html)
        with self.assertRaises(cs.CompetitorSourceError) as ctx:
            fetch_against(fake)
        self.assertEqual(ctx.exception.code, "permission_denied")
        self.assertEqual(len(fake.calls), 3)

        ice_html = html_with(ice_payload())
        fake = page_bridge([
            page_reply(item_page(shop_id="303289203")),
            page_reply(errorCode="permission_denied",
                       error="permission_denied"),
        ], html=ice_html)
        with self.assertRaises(cs.CompetitorSourceError) as ctx:
            fetch_against(fake)
        self.assertEqual(ctx.exception.code, "permission_denied")
        self.assertEqual(len(fake.calls), 4)

        fake = FakeBridge(
            reply(status=403, text="<title>无权访问</title>"),
            page_get(html),
        )
        fake.version = "0.10.4"

        @contextmanager
        def open_bridge(_instance):
            yield fake

        with patch.object(cs, "_open_bridge", open_bridge):
            with self.assertRaises(cs.CompetitorSourceError) as ctx:
                cs.fetch_competitor(
                    TMALL_URL, buyer_instance=INSTANCE,
                    expected_buyer_fingerprint=cs.buyer_fingerprint(UID))
        self.assertEqual(ctx.exception.code, "permission_denied")
        self.assertEqual(len(fake.calls), 1)

    def test_first_requested_sku_is_not_requested_twice(self):
        data, entries = fixture_14_payload()
        html = html_with(data)
        baseline = cs._parse_page(html, ITEM_ID, image_probe=fake_probe)
        ids = [sku["sku_id"] for sku in baseline["skus"]]
        first_sku = cs._first_page_sku(baseline["skus"])
        self.assertEqual(len(ids), 14)

        def picked(sku_id):
            return page_reply(item_page(
                selected_sku_id=sku_id, price="188", sale_price="139",
                price_scope="sku", all_prices=[], sku_ids=ids))

        replies = [picked(first_sku)]
        replies.extend(picked(sku_id) for sku_id in ids
                       if sku_id != first_sku)
        replies.append(page_reply(shop_page(host="shop303289203.taobao.com")))
        fake = page_bridge(replies, html=html)
        result = fetch_against(fake)
        page_jobs = [call["competitorPage"] for call in fake.calls[2:]]
        item_jobs = [job for job in page_jobs if job["kind"] == "item"]
        self.assertEqual(
            [job["skuId"] for job in item_jobs],
            [first_sku] + [sku_id for sku_id in ids if sku_id != first_sku],
        )
        self.assertEqual(len(item_jobs), 14)
        self.assertEqual(len({job["skuId"] for job in item_jobs}), 14)
        self.assertEqual(page_jobs[-1]["kind"], "shop")
        skus = {sku["sku_id"]: sku for sku in result["skus"]}
        for sku_id in ids:
            self.assertEqual(
                (skus[sku_id]["price"], skus[sku_id]["sale_price"]),
                ("188", "139"),
            )
        self.assertNotIn("sku_price", result["missing"])
        self.assertNotIn("sku_sale_price", result["missing"])

    def test_shop_page_host_must_match_verified_target(self):
        html = html_with(ice_payload())
        baseline = cs._parse_page(html, ITEM_ID, image_probe=fake_probe)
        shop_image = (
            "https://gw.alicdn.com/imgextra/"
            "O1CN01A5KSUI68zRJ1chua_!!2220594802022.jpg")
        for changes in (
                {"host": "shop303289203.taobao.com",
                 "shop_id": "303289203"},
                {"host": "brand.tmall.com",
                 "shop_id": "303289203"},
        ):
            with self.subTest(accepted=changes):
                fake = page_bridge([
                    page_reply(item_page(shop_id="303289203")),
                    page_reply(shop_page(**changes)),
                ], html=html)
                result = fetch_against(fake)
                self.assertEqual(result["main_images_1x1"], [shop_image])

        rejected = (
            {"host": "shop404.taobao.com", "shop_id": "303289203"},
            {"host": "shop404.taobao.com", "shop_id": "404"},
            {"host": "brand.tmall.com", "shop_id": "404"},
            {"host": "shop303289203.taobao.com:443",
             "shop_id": "303289203"},
            {"host": "shop303289203.taobao.com/category.htm",
             "shop_id": "303289203"},
            {"host": "shop303289203.taobao.com", "shop_id": None},
            {"host": "SHOP303289203.TAOBAO.COM",
             "shop_id": "303289203"},
            {"host": None, "shop_id": "303289203"},
            {"host": "evil.example", "shop_id": "303289203"},
        )
        for changes in rejected:
            with self.subTest(rejected=changes):
                fake = page_bridge([
                    page_reply(item_page(shop_id="303289203")),
                    page_reply(shop_page(**changes)),
                ], html=html)
                result = fetch_against(fake)
                self.assertEqual(result["main_images_1x1"],
                                 baseline["main_images_1x1"])
                self.assertEqual(len(fake.calls), 4)

        custom_url = (
            "https://brand.tmall.com/category.htm?topIds=" + ITEM_ID)
        data = copy.deepcopy(ice_payload())
        seller = data["loaderData"]["home"]["data"]["res"]["seller"]
        seller["pcShopUrl"] = custom_url
        custom_html = html_with(data)
        fake = page_bridge([
            page_reply(item_page(shop_id="303289203")),
            page_reply(shop_page(
                host="brand.tmall.com", shop_id="303289203")),
        ], html=custom_html)
        result = fetch_against(fake)
        self.assertEqual(fake.calls[3]["competitorPage"], {
            "kind": "shop", "itemId": ITEM_ID,
            "shopId": "303289203", "shopUrl": custom_url,
        })
        self.assertEqual(result["main_images_1x1"], [shop_image])

        fake = page_bridge([
            page_reply(item_page(shop_id="303289203")),
            page_reply(shop_page(
                host="other.tmall.com", shop_id="303289203")),
        ], html=custom_html)
        result = fetch_against(fake)
        self.assertEqual(result["main_images_1x1"], [shop_image])

        fake = page_bridge([
            page_reply(item_page(shop_id="303289203")),
            page_reply(shop_page(
                host="other.tmall.com", shop_id="404")),
        ], html=custom_html)
        result = fetch_against(fake)
        self.assertEqual(result["main_images_1x1"],
                         baseline["main_images_1x1"])

    def test_shop_numeric_alias_and_missing_evidence_is_partial(self):
        shop_image = (
            "https://gw.alicdn.com/imgextra/"
            "O1CN01A5KSUI68zRJ1chua_!!2220594802022.jpg")
        data = copy.deepcopy(ice_payload())
        seller = data["loaderData"]["home"]["data"]["res"]["seller"]
        seller.pop("shopId", None)
        seller["pcShopUrl"] = (
            "https://shop303289203.taobao.com/category.htm?topIds="
            + ITEM_ID)
        html = html_with(data)
        baseline = cs._parse_page(html, ITEM_ID, image_probe=fake_probe)

        # A normal numeric shop target may only have the numeric URL.  A
        # same-shop Tmall custom alias is accepted when the extension's
        # verified response proves the target shop_id.
        fake = page_bridge([
            page_reply(item_page(shop_id="303289203")),
            page_reply(shop_page(
                host="kinglucky.tmall.com", shop_id="303289203")),
        ], html=html)
        result = fetch_against(fake)
        self.assertEqual(result["main_images_1x1"], [shop_image])
        self.assertEqual(len(fake.calls), 4)

        # Cross-shop custom alias or missing target evidence is partial and
        # leaves the SSR detail image untouched.
        for page in (
                shop_page(host="kinglucky.tmall.com", shop_id="404"),
                shop_page(host=None),
                shop_page(card_item_id=None),
                shop_page(kind=None),
                shop_page(shop_id=None),
        ):
            with self.subTest(partial=page):
                fake = page_bridge([
                    page_reply(item_page(shop_id="303289203")),
                    page_reply(page),
                ], html=html)
                result = fetch_against(fake)
                self.assertEqual(result["main_images_1x1"],
                                 baseline["main_images_1x1"])
                self.assertEqual(len(fake.calls), 4)

        for key in ("host", "card_item_id", "kind", "shop_id"):
            page = shop_page()
            page.pop(key)
            with self.subTest(missing=key):
                fake = page_bridge([
                    page_reply(item_page(shop_id="303289203")),
                    page_reply(page),
                ], html=html)
                result = fetch_against(fake)
                self.assertEqual(result["main_images_1x1"],
                                 baseline["main_images_1x1"])
                self.assertEqual(len(fake.calls), 4)

    def test_page_success_fields_require_binding_item_sku_and_landing(self):
        data = payload()
        data["skuCore"]["sku2info"] = {
            "0": {"price": {"priceMoney": 0, "priceText": "168-208"}},
        }
        html = html_with(data)
        for page in (
                item_page(item_id="999"),
                item_page(host="detail.tmall.com.evil"),
                item_page(kind="shop"),
                item_page(sku_id="9002"),
        ):
            with self.subTest(page=page):
                fake = page_bridge([page_reply(page)], html=html)
                result = fetch_against(fake)
                self.assertEqual(len(fake.calls), 3)
                for sku in result["skus"]:
                    self.assertIsNone(sku["price"])
                    self.assertIsNone(sku["sale_price"])

        fake = page_bridge([
            page_reply(item_page(price="188", sale_price="139"),
                       who=who(uid="other-uid")),
        ], html=html)
        with self.assertRaises(cs.CompetitorSourceError) as ctx:
            fetch_against(fake)
        self.assertEqual(ctx.exception.code, "identity_unverified")
        self.assertEqual(len(fake.calls), 3)

        fake = page_bridge([
            page_reply(item_page(price="188", sale_price="139"),
                       landed="https://detail.tmall.com/item.htm?id=999"),
        ], html=html)
        with self.assertRaises(cs.CompetitorSourceError) as ctx:
            fetch_against(fake)
        self.assertEqual(ctx.exception.code, "source_conflict")

        # A top-level price is ignored when the selected SKU differs from
        # the requested SKU or when page sku_ids exclude the requested SKU.
        for page in (
                item_page(selected_sku_id="9002", price="188",
                          sale_price="139", price_scope="sku",
                          all_prices=[]),
                item_page(selected_sku_id="9001", price="188",
                          sale_price="139", price_scope="sku",
                          sku_ids=["9002", "9003"], all_prices=[]),
        ):
            with self.subTest(price_page=page):
                fake = page_bridge([
                    page_reply(page),
                    page_reply(errorCode="parse_failed"),
                ], html=html)
                result = fetch_against(fake)
                self.assertNotIn("188", json.dumps(result))
                for sku in result["skus"]:
                    self.assertIsNone(sku["price"])
                    self.assertIsNone(sku["sale_price"])

    def test_ordinary_failure_and_conflict_do_not_overwrite_ssr_prices(self):
        data = complete_payload()
        html = html_with(data)
        baseline = cs._parse_page(html, ITEM_ID, image_probe=fake_probe)
        baseline_prices = {
            sku["sku_id"]: (sku["price"], sku["sale_price"])
            for sku in baseline["skus"]
        }
        fake = page_bridge([
            page_reply(errorCode="parse_failed"),
        ], html=html)
        result = fetch_against(fake)
        for sku in result["skus"]:
            self.assertEqual(
                (sku["price"], sku["sale_price"]),
                baseline_prices[sku["sku_id"]],
            )
        self.assertNotIn("sku_price", result["missing"])
        self.assertNotIn("sku_sale_price", result["missing"])

        fake = page_bridge([
            page_reply(item_page(
                selected_sku_id="9001", price="999", sale_price="888",
                price_scope="sku",
                all_prices=[{
                    "sku_id": "9002", "price": "99", "sale_price": "88",
                    "source": "page_data",
                }])),
        ], html=html)
        result = fetch_against(fake)
        skus = {sku["sku_id"]: sku for sku in result["skus"]}
        self.assertEqual(
            (skus["9001"]["price"], skus["9001"]["sale_price"]),
            baseline_prices["9001"],
        )
        self.assertEqual(
            (skus["9002"]["price"], skus["9002"]["sale_price"]),
            baseline_prices["9002"],
        )
        self.assertNotIn("999", json.dumps(result))
        self.assertNotIn("888", json.dumps(result))
        self.assertNotIn("99", json.dumps(result))
        self.assertNotIn("88", json.dumps(result))


class CompetitorMiIdTests(unittest.TestCase):
    def test_extract_and_resolve_mi_id(self):
        valid = "00007bElPdjOOaWLc88ekGF5KhhMNwNqEPo2gJpr0kLtBVo"
        self.assertEqual(
            cs.extract_mi_id(f"https://detail.tmall.com/item.htm?id=1099368879156&mi_id={valid}"),
            valid,
        )
        self.assertIsNone(cs.extract_mi_id("https://detail.tmall.com/item.htm?id=1099368879156"))
        self.assertIsNone(cs.extract_mi_id("https://detail.tmall.com/item.htm?id=1099368879156&mi_id=short"))
        self.assertEqual(cs._resolve_mi_id("https://detail.tmall.com/item.htm?id=1"), cs.DEFAULT_COMPETITOR_MI_ID)
        self.assertEqual(
            cs._resolve_mi_id(f"https://detail.tmall.com/item.htm?id=1&mi_id={valid}"),
            valid,
        )

    def test_version_gate_for_mi_id(self):
        class _B:
            def __init__(self, v):
                self.version = v
        self.assertFalse(cs._bridge_supports_competitor_page_mi_id(_B("0.10.9")))
        self.assertTrue(cs._bridge_supports_competitor_page_mi_id(_B("0.10.10")))
        job_with = cs._competitor_page_html_job("123", "456", "detail.tmall.com", "u1", mi_id="00007bElPdjOOaWLc88ekGF5KhhMNwNqEPo2gJpr0kLtBVo")
        self.assertEqual(job_with["competitorPage"]["miId"], "00007bElPdjOOaWLc88ekGF5KhhMNwNqEPo2gJpr0kLtBVo")
        job_without = cs._competitor_page_html_job("123", "456", "detail.tmall.com", "u1")
        self.assertNotIn("miId", job_without["competitorPage"])

    def test_mi_id_cache_and_refresh_version_gate(self):
        class _B:
            def __init__(self, v):
                self.version = v
        self.assertFalse(cs._bridge_supports_mi_id_refresh(_B("0.10.10")))
        self.assertTrue(cs._bridge_supports_mi_id_refresh(_B("0.10.11")))
        fresh = "0000QFtJpRv4E-_0RJRdUol9SY2AppOpgsEpX1qWQGL1xOs"
        cs._set_cached_mi_id(None)
        self.assertIsNone(cs._get_cached_mi_id())
        cs._set_cached_mi_id(fresh, now=100.0)
        self.assertEqual(cs._get_cached_mi_id(now=150.0), fresh)
        self.assertIsNone(cs._get_cached_mi_id(now=100.0 + cs._MI_ID_CACHE_TTL_SECONDS + 1))
        cs._set_cached_mi_id(None)

    def test_description_images_reuse_known_hashes_without_http(self):
        u1 = "https://img.alicdn.com/imgextra/i1/12345/O1CN01abc_!!12345.jpg"
        u2 = "https://img.alicdn.com/imgextra/i2/12345/O1CN01def_!!12345.png"
        h1 = "a" * 64
        h2 = "b" * 64
        called = []

        class _NoNetConn:
            def __init__(self, *args, **kwargs):
                called.append(args)
                raise AssertionError("should not open HTTP connection for known URLs")

        with unittest.mock.patch.object(cs.http.client, "HTTPSConnection", _NoNetConn):
            out = cs._download_description_images([u1, u2], known_hashes={u1: h1, u2: h2})
        self.assertEqual(called, [])
        self.assertEqual(out, [{"url": u1, "sha256": h1}, {"url": u2, "sha256": h2}])

    def test_cached_image_ratio_reuses_known_and_avoids_probe(self):
        u1 = "https://img.alicdn.com/imgextra/i1/12345/O1CN01main1_!!12345.jpg"
        probes = []

        def _fail_probe(url):
            probes.append(url)
            return "3x4"

        cache = {u1: "3x4"}
        self.assertEqual(cs._cached_image_ratio(u1, _fail_probe, cache), "3x4")
        self.assertEqual(probes, [])


if __name__ == "__main__":
    unittest.main()
