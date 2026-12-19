"""评价素材库离线测试：迁移、批量导入、筛选、多对多关联与导出。"""
import base64
import csv
from datetime import datetime
from http.server import ThreadingHTTPServer
import io
import json
from pathlib import Path
import tempfile
import threading
import unittest
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from miao import review_assets, schema, server
from miao.config import CN
from miao.db import immediate_transaction, write_connection

PNG_1X1 = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII="
)
PNG_ALT = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAusB9Wl2nWQAAAAASUVORK5CYII="
)
JPEG_FAKE = b"\xff\xd8\xff\xe0" + b"fake-jpeg-payload" * 8


def read_csv(path: Path):
    return list(csv.reader(io.StringIO(path.read_text(encoding="utf-8-sig"))))


class ReviewAssetMigrationTests(unittest.TestCase):
    def test_v4_database_migrates_to_v5_with_default_display_forms(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "v4.sqlite"
            with write_connection(path) as conn:
                with immediate_transaction(conn):
                    schema._migrate_initial(conn)
                    schema._run_schema(conn, schema.REVIEW_SCHEMA)
                    schema._run_schema(conn, schema.REVIEW_BINDING_SCHEMA)
                    schema._run_schema(conn, schema.REVIEW_SENTIMENT_SCHEMA)
                    conn.execute("PRAGMA user_version=4")
                    conn.execute(
                        "INSERT INTO watched_reviews(shop,feed_id,rate_type,item_id,emotion,emotion_code,content,"
                        "labels_json,media_json,first_seen_at,last_seen_at,sort_at,handled_at) "
                        "VALUES ('s','f','main','i','negative','13','保留评价','[]','[]','first','last','sort',NULL)"
                    )
                schema.ensure_miao_schema(conn)
                schema.ensure_miao_schema(conn)
                self.assertEqual(conn.execute("PRAGMA user_version").fetchone()[0], schema.SCHEMA_VERSION)
                self.assertEqual(
                    [r[0] for r in conn.execute(
                        "SELECT name FROM review_display_forms ORDER BY sort_order, form_id"
                    ).fetchall()],
                    ["平铺", "模特", "场景", "其他"],
                )
                self.assertEqual(
                    conn.execute("SELECT content FROM watched_reviews WHERE feed_id='f'").fetchone()[0],
                    "保留评价",
                )
                self.assertEqual(conn.execute("SELECT COUNT(*) FROM review_assets").fetchone()[0], 0)

    def test_fresh_database_initializes_v5(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "fresh.sqlite"
            with write_connection(path) as conn:
                schema.ensure_miao_schema(conn)
                self.assertEqual(conn.execute("PRAGMA user_version").fetchone()[0], schema.SCHEMA_VERSION)
                self.assertEqual(conn.execute("SELECT COUNT(*) FROM review_display_forms").fetchone()[0], 4)


class ReviewAssetModuleTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.tmp = Path(directory.name)
        self.db = self.tmp / "miao.sqlite"
        with write_connection(self.db) as conn:
            schema.ensure_miao_schema(conn)

    def product(self, name, short_name=""):
        return review_assets.save_product(self.db, {"name": name, "short_name": short_name})

    def style(self, product_id, name):
        return review_assets.save_style(self.db, {"product_id": product_id, "name": name})

    def form(self, name):
        existing = {f["name"]: f for f in review_assets.list_assets(self.db)["display_forms"]}
        if name in existing:
            return existing[name]
        return review_assets.save_display_form(self.db, {"name": name})

    def link(self, code, **fields):
        return review_assets.save_link(self.db, {"code": code, **fields})

    def asset(self, filename="a.png", data=PNG_1X1, **meta):
        result = review_assets.import_asset_bytes(self.db, data, filename, **meta)
        asset = result["asset"]
        review_assets.store_thumbnail_bytes(self.db, asset["asset_id"], PNG_ALT)
        return asset

    def test_batch_import_keeps_originals_and_thumbnails(self):
        p = self.product("主推款", "主推")
        s = self.style(p["product_id"], "黑色")
        f = self.form("平铺")
        created = []
        for name, data in (("one.png", PNG_1X1), ("two.png", PNG_ALT), ("three.jpg", JPEG_FAKE)):
            result = review_assets.import_asset_bytes(
                self.db, data, name,
                product_id=p["product_id"], style_id=s["style_id"], display_form_id=f["display_form_id"],
                note="批量导入",
            )
            asset_id = result["asset"]["asset_id"]
            thumb = review_assets.store_thumbnail_bytes(self.db, asset_id, PNG_ALT)
            self.assertTrue(thumb["asset"]["has_thumb"])
            created.append(asset_id)

        originals_dir = self.tmp / "review_assets" / "originals"
        thumbs_dir = self.tmp / "review_assets" / "thumbs"
        self.assertEqual(len(list(originals_dir.iterdir())), 3)
        self.assertEqual(len(list(thumbs_dir.iterdir())), 3)

        listing = review_assets.list_assets(self.db)
        self.assertEqual(listing["total"], 3)
        self.assertEqual(listing["all_total"], 3)
        by_id = {a["asset_id"]: a for a in listing["assets"]}
        self.assertEqual(by_id[created[0]]["original_name"], "one.png")
        self.assertEqual(by_id[created[0]]["product_name"], "主推款")
        self.assertEqual(by_id[created[0]]["product_short_name"], "主推")
        self.assertEqual(by_id[created[0]]["style_name"], "黑色")
        self.assertEqual(by_id[created[0]]["display_form_name"], "平铺")
        self.assertEqual(by_id[created[0]]["note"], "批量导入")
        self.assertTrue(by_id[created[0]]["has_thumb"])
        self.assertEqual(by_id[created[0]]["thumb_url"], f"/api/review_assets/{created[0]}/thumb")
        self.assertEqual(by_id[created[0]]["original_url"], f"/api/review_assets/{created[0]}/original")
        self.assertTrue(by_id[created[0]]["imported_at"])

        original_path, mime, download_name = review_assets.asset_file(self.db, created[0], "original")
        self.assertEqual(original_path.read_bytes(), PNG_1X1)
        self.assertEqual(mime, "image/png")
        self.assertEqual(download_name, "one.png")
        thumb_path, thumb_mime, _ = review_assets.asset_file(self.db, created[0], "thumb")
        self.assertEqual(thumb_path.read_bytes(), PNG_ALT)
        self.assertEqual(thumb_mime, "image/png")

        # 不支持的扩展名 / 伪装内容 / 无效分类都会失败且不残留文件
        before = len(list(originals_dir.iterdir()))
        with self.assertRaises(ValueError):
            review_assets.import_asset_bytes(self.db, b"hello", "notes.txt")
        with self.assertRaises(ValueError):
            review_assets.import_asset_bytes(self.db, b"not an image", "fake.png")
        with self.assertRaises(ValueError):
            review_assets.import_asset_bytes(self.db, PNG_1X1, "bad.png", product_id=99999)
        self.assertEqual(len(list(originals_dir.iterdir())), before)

        review_assets.delete_asset(self.db, created[0])
        self.assertEqual(len(list(originals_dir.iterdir())), before - 1)
        self.assertEqual(len(list(thumbs_dir.iterdir())), 2)
        self.assertEqual(review_assets.list_assets(self.db)["total"], 2)

    def test_filters_and_search(self):
        pa = self.product("商品甲", "甲")
        pb = self.product("商品乙", "乙")
        sa_black = self.style(pa["product_id"], "黑色")
        sa_white = self.style(pa["product_id"], "白色")
        sb_blue = self.style(pb["product_id"], "蓝色")
        flat = self.form("平铺")
        model = self.form("模特")
        link1 = self.link("TB-2026-001", product_id=pa["product_id"], platform="淘宝")
        link2 = self.link("TB-2026-002", product_id=pb["product_id"], platform="天猫")

        a1 = self.asset(
            "a1.png", product_id=pa["product_id"], style_id=sa_black["style_id"],
            display_form_id=flat["display_form_id"],
        )
        review_assets.save_asset(self.db, {
            "asset_id": a1["asset_id"], "copy_text": "非常舒服的鞋子", "note": "主图候选",
            "link_ids": [link1["link_id"]],
        })
        a2 = self.asset(
            "a2.png", product_id=pa["product_id"], style_id=sa_white["style_id"],
            display_form_id=model["display_form_id"],
        )
        review_assets.save_asset(self.db, {"asset_id": a2["asset_id"], "copy_text": "", "used_manual": True})
        a3 = self.asset(
            "a3.png", product_id=pb["product_id"], style_id=sb_blue["style_id"],
            display_form_id=flat["display_form_id"],
        )
        review_assets.save_asset(self.db, {"asset_id": a3["asset_id"], "copy_text": "质量很好"})
        a4 = self.asset(
            "a4.png", product_id=pb["product_id"], display_form_id=model["display_form_id"],
        )
        review_assets.save_asset(self.db, {
            "asset_id": a4["asset_id"], "copy_text": "舒适透气", "note": "备用",
            "link_ids": [link2["link_id"]],
        })

        def ids(**filters):
            return sorted(a["asset_id"] for a in review_assets.list_assets(self.db, filters)["assets"])

        self.assertEqual(ids(), sorted([a1["asset_id"], a2["asset_id"], a3["asset_id"], a4["asset_id"]]))
        listing = review_assets.list_assets(self.db)
        self.assertEqual((listing["all_total"], listing["used_total"], listing["unused_total"]), (4, 3, 1))
        self.assertEqual(listing["copy_empty_total"], 1)
        self.assertEqual(ids(product_id=pa["product_id"]), sorted([a1["asset_id"], a2["asset_id"]]))
        self.assertEqual(ids(style_id=sa_black["style_id"]), [a1["asset_id"]])
        self.assertEqual(ids(display_form_id=model["display_form_id"]), sorted([a2["asset_id"], a4["asset_id"]]))
        self.assertEqual(ids(link_id=link1["link_id"]), [a1["asset_id"]])
        self.assertEqual(ids(link_id=link2["link_id"]), [a4["asset_id"]])
        self.assertEqual(ids(used="yes"), sorted([a1["asset_id"], a2["asset_id"], a4["asset_id"]]))
        self.assertEqual(ids(used="no"), [a3["asset_id"]])
        self.assertEqual(ids(copy="empty"), [a2["asset_id"]])
        self.assertEqual(ids(copy="filled"), sorted([a1["asset_id"], a3["asset_id"], a4["asset_id"]]))
        self.assertEqual(ids(product_id=pb["product_id"], used="no"), [a3["asset_id"]])
        self.assertEqual(ids(q="舒服"), [a1["asset_id"]])
        self.assertEqual(ids(q="商品甲"), sorted([a1["asset_id"], a2["asset_id"]]))
        self.assertEqual(ids(q="备用"), [a4["asset_id"]])
        self.assertEqual(ids(q="完全没有"), [])
        self.assertEqual(ids(q="%"), [])
        with self.assertRaises(ValueError):
            review_assets.list_assets(self.db, {"used": "maybe"})
        with self.assertRaises(ValueError):
            review_assets.list_assets(self.db, {"product_id": "abc"})

    def test_many_to_many_asset_link_relations_and_deletes(self):
        p = self.product("主推款", "主推")
        s = self.style(p["product_id"], "黑色")
        a1 = self.asset("a1.png", product_id=p["product_id"], style_id=s["style_id"])
        a2 = self.asset("a2.png", product_id=p["product_id"])
        a3 = self.asset("a3.png")

        l1 = self.link("TB-2026-001", platform="淘宝", product_id=p["product_id"], url="https://example.invalid/1",
                       copy_text="链接一文案", asset_ids=[a1["asset_id"], a2["asset_id"]])
        l2 = self.link("TB-2026-002", platform="天猫", url="https://example.invalid/2",
                       copy_text="链接二文案", asset_ids=[a1["asset_id"]])

        listing = review_assets.list_assets(self.db)
        by_id = {a["asset_id"]: a for a in listing["assets"]}
        self.assertEqual(by_id[a1["asset_id"]]["link_ids"], sorted([l1["link_id"], l2["link_id"]]))
        self.assertEqual(by_id[a2["asset_id"]]["link_ids"], [l1["link_id"]])
        self.assertEqual(by_id[a3["asset_id"]]["link_ids"], [])
        links_by_code = {l["code"]: l for l in listing["links"]}
        self.assertEqual(sorted(links_by_code["TB-2026-001"]["asset_ids"]),
                         sorted([a1["asset_id"], a2["asset_id"]]))
        self.assertEqual(links_by_code["TB-2026-002"]["asset_ids"], [a1["asset_id"]])
        self.assertEqual(links_by_code["TB-2026-002"]["asset_count"], 1)
        self.assertTrue(links_by_code["TB-2026-002"]["assets"][0]["has_thumb"])
        self.assertEqual(links_by_code["TB-2026-001"]["copy_text"], "链接一文案")

        # 素材侧直接改关联（同图复用多条链接）
        updated = review_assets.set_asset_links(self.db, a2["asset_id"], [l1["link_id"], l2["link_id"]])
        self.assertEqual(updated["link_ids"], sorted([l1["link_id"], l2["link_id"]]))
        self.assertEqual(review_assets.list_assets(self.db, {"link_id": l2["link_id"]})["total"], 2)

        # 链接侧直接改关联
        updated_link = review_assets.set_link_assets(self.db, l1["link_id"], [a3["asset_id"]])
        self.assertEqual(updated_link["asset_ids"], [a3["asset_id"]])
        by_id = {a["asset_id"]: a for a in review_assets.list_assets(self.db)["assets"]}
        self.assertEqual(by_id[a1["asset_id"]]["link_ids"], [l2["link_id"]])
        self.assertEqual(by_id[a2["asset_id"]]["link_ids"], [l2["link_id"]])
        self.assertEqual(by_id[a3["asset_id"]]["link_ids"], [l1["link_id"]])

        # 通过 save_asset 一并替换链接
        review_assets.save_asset(self.db, {"asset_id": a3["asset_id"], "link_ids": []})
        self.assertEqual(review_assets.list_assets(self.db, {"link_id": l1["link_id"]})["total"], 0)

        with self.assertRaises(ValueError):
            self.link("TB-2026-001", platform="重复编号")
        with self.assertRaises(ValueError):
            review_assets.set_asset_links(self.db, a1["asset_id"], [99999])
        with self.assertRaises(review_assets.AssetNotFound):
            review_assets.set_link_assets(self.db, 99999, [])

        # 删除链接与素材会清理关联
        review_assets.set_link_assets(self.db, l1["link_id"], [a1["asset_id"]])
        review_assets.delete_link(self.db, l1["link_id"])
        self.assertEqual(review_assets.list_assets(self.db, {"link_id": l1["link_id"]})["total"], 0)
        by_id = {a["asset_id"]: a for a in review_assets.list_assets(self.db)["assets"]}
        self.assertEqual(by_id[a1["asset_id"]]["link_ids"], [l2["link_id"]])
        review_assets.delete_asset(self.db, a1["asset_id"])
        links_by_code = {l["code"]: l for l in review_assets.list_assets(self.db)["links"]}
        self.assertEqual(links_by_code["TB-2026-002"]["asset_ids"], [a2["asset_id"]])

        # 分类删除不会丢失素材
        review_assets.delete_style(self.db, s["style_id"])
        review_assets.delete_product(self.db, p["product_id"])
        after = {a["asset_id"]: a for a in review_assets.list_assets(self.db)["assets"]}
        self.assertIsNone(after[a2["asset_id"]]["product_id"])
        self.assertIsNone(after[a2["asset_id"]]["style_id"])
        links_by_code = {l["code"]: l for l in review_assets.list_assets(self.db)["links"]}
        self.assertIsNone(links_by_code["TB-2026-002"]["product_id"])

        flat = self.form("平铺")
        review_assets.save_asset(self.db, {"asset_id": a2["asset_id"], "display_form_id": flat["display_form_id"]})
        with self.assertRaises(ValueError):
            review_assets.delete_display_form(self.db, flat["display_form_id"])
        review_assets.save_asset(self.db, {"asset_id": a2["asset_id"], "display_form_id": None})
        review_assets.delete_display_form(self.db, flat["display_form_id"])

    def test_style_must_belong_to_product(self):
        p1 = self.product("商品一")
        p2 = self.product("商品二")
        s1 = self.style(p1["product_id"], "红")
        a = self.asset("a.png", product_id=p1["product_id"])
        with self.assertRaises(ValueError):
            review_assets.save_asset(self.db, {
                "asset_id": a["asset_id"], "product_id": p2["product_id"], "style_id": s1["style_id"],
            })
        # 只给款式时自动补全所属商品
        updated = review_assets.save_asset(self.db, {
            "asset_id": a["asset_id"], "product_id": None, "style_id": s1["style_id"],
        })
        self.assertEqual(updated["product_id"], p1["product_id"])

    def test_export_naming_and_manifest_files(self):
        p1 = self.product("主推款/测试", "主推:款")
        s1 = self.style(p1["product_id"], "黑色")
        flat = self.form("平铺")
        model = self.form("模特")
        p2 = self.product("备用款", "")
        l1 = self.link("TB-1")
        l2 = self.link("TB-2")
        a1 = self.asset("a1.png", product_id=p1["product_id"], style_id=s1["style_id"],
                        display_form_id=flat["display_form_id"])
        review_assets.save_asset(self.db, {
            "asset_id": a1["asset_id"], "copy_text": "第一行\n第二行",
            "link_ids": [l1["link_id"], l2["link_id"]],
        })
        a2 = self.asset("a2.png", data=PNG_ALT, product_id=p1["product_id"], style_id=s1["style_id"],
                        display_form_id=model["display_form_id"])
        review_assets.save_asset(self.db, {"asset_id": a2["asset_id"], "copy_text": "模特文案"})
        a3 = self.asset("a3.png", product_id=p2["product_id"],
                        display_form_id=flat["display_form_id"])
        review_assets.save_asset(self.db, {"asset_id": a3["asset_id"], "copy_text": ""})

        folder = self.tmp / "export-default"
        result = review_assets.export_assets(self.db, {}, str(folder))
        self.assertTrue(result["ok"])
        self.assertEqual(result["count"], 3)
        self.assertEqual(result["template"], review_assets.DEFAULT_EXPORT_TEMPLATE)
        self.assertEqual(
            [item["filename"] for item in result["files"]],
            ["主推_款_01.png", "主推_款_02.png", "备用款_03.png"],
        )
        self.assertEqual((folder / "主推_款_01.png").read_bytes(), PNG_1X1)
        self.assertEqual((folder / "主推_款_02.png").read_bytes(), PNG_ALT)

        csv_path = folder / "文案.csv"
        self.assertTrue(csv_path.is_file())
        raw_csv = csv_path.read_bytes()
        self.assertTrue(raw_csv.startswith(b"\xef\xbb\xbf"))
        rows = list(csv.reader(io.StringIO(raw_csv.decode("utf-8-sig"))))
        self.assertEqual(rows[0], ["文件名", "商品", "款式/颜色", "展示形式", "使用链接", "文案"])
        self.assertEqual(rows[1], ["主推_款_01.png", "主推款/测试", "黑色", "平铺", "TB-1, TB-2", "第一行\n第二行"])
        self.assertEqual(rows[2][5], "模特文案")
        self.assertEqual(rows[3], ["备用款_03.png", "备用款", "", "平铺", "", ""])

        txt = (folder / "文案.txt").read_text(encoding="utf-8")
        self.assertIn("【主推_款_01.png】\n第一行\n第二行\n\n", txt)
        self.assertIn("【主推_款_02.png】\n模特文案\n\n", txt)
        self.assertIn("【备用款_03.png】\n\n", txt)

        # 自定义模板（含 {01} 与款式颜色）
        folder2 = self.tmp / "export-custom"
        result2 = review_assets.export_assets(
            self.db, {}, str(folder2), template="{商品简称}_{款式颜色}_{展示形式}_{01}",
        )
        self.assertEqual(
            [item["filename"] for item in result2["files"]],
            ["主推_款_黑色_平铺_01.png", "主推_款_黑色_模特_02.png", "备用款_平铺_03.png"],
        )
        self.assertEqual(review_assets.get_template(self.db), "{商品简称}_{款式颜色}_{展示形式}_{01}")

        # 名称冲突时追加序号，Windows 保留名也安全
        folder3 = self.tmp / "export-collision"
        result3 = review_assets.export_assets(self.db, {"product_id": p1["product_id"]}, str(folder3), template="{商品简称}")
        self.assertEqual([item["filename"] for item in result3["files"]],
                         ["主推_款.png", "主推_款_2.png"])
        folder4 = self.tmp / "export-reserved"
        result4 = review_assets.export_assets(self.db, {"product_id": p2["product_id"]}, str(folder4), template="CON")
        self.assertEqual([item["filename"] for item in result4["files"]], ["_CON.png"])

        # 筛选导出：序号重新从 01 开始，清单只包含筛选结果
        folder5 = self.tmp / "export-filtered"
        result5 = review_assets.export_assets(
            self.db, {"product_id": p2["product_id"]}, str(folder5),
            template=review_assets.DEFAULT_EXPORT_TEMPLATE,
        )
        self.assertEqual([item["filename"] for item in result5["files"]], ["备用款_01.png"])
        rows5 = read_csv(folder5 / "文案.csv")
        self.assertEqual(len(rows5), 2)

        # 按链接筛选导出：默认模板使用当前筛选链接的编号（多链接素材按所选链接取号）
        folder7 = self.tmp / "export-link-1"
        result7 = review_assets.export_assets(self.db, {"link_id": l1["link_id"]}, str(folder7))
        self.assertEqual([item["filename"] for item in result7["files"]], ["TB-1_主推_款_01.png"])
        folder8 = self.tmp / "export-link-2"
        result8 = review_assets.export_assets(self.db, {"link_id": l2["link_id"]}, str(folder8))
        self.assertEqual([item["filename"] for item in result8["files"]], ["TB-2_主推_款_01.png"])

        # 新占位符：商品全称、日期、链接编号；无链接上下文时自动收掉多余分隔符
        today = datetime.now(CN).strftime("%Y-%m-%d")
        folder9 = self.tmp / "export-placeholders"
        result9 = review_assets.export_assets(
            self.db, {"product_id": p1["product_id"]}, str(folder9),
            template="{链接编号}_{商品全称}_{款式颜色}_{展示形式}_{日期}_{序号}",
        )
        self.assertEqual(
            [item["filename"] for item in result9["files"]],
            [f"主推款_测试_黑色_平铺_{today}_01.png", f"主推款_测试_黑色_模特_{today}_02.png"],
        )
        folder10 = self.tmp / "export-placeholders-link"
        result10 = review_assets.export_assets(
            self.db, {"link_id": l1["link_id"]}, str(folder10),
            template="{链接编号}_{商品全称}_{日期}",
        )
        self.assertEqual([item["filename"] for item in result10["files"]], [f"TB-1_主推款_测试_{today}.png"])

        # 空结果仍生成清单头
        folder6 = self.tmp / "export-empty"
        result6 = review_assets.export_assets(self.db, {"q": "不存在的关键词"}, str(folder6))
        self.assertEqual(result6["count"], 0)
        self.assertTrue((folder6 / "文案.csv").is_file())
        self.assertTrue((folder6 / "文案.txt").is_file())

        with self.assertRaises(ValueError):
            review_assets.export_assets(self.db, {}, str(folder), template="{未知占位}")
        with self.assertRaises(ValueError):
            review_assets.export_assets(self.db, {}, "")
        not_dir = self.tmp / "a-file"
        not_dir.write_text("x", encoding="utf-8")
        with self.assertRaises(ValueError):
            review_assets.export_assets(self.db, {}, str(not_dir))

    def test_template_validation(self):
        self.assertEqual(review_assets.get_template(self.db), "{链接编号}_{商品简称}_{序号}")
        self.assertEqual(review_assets.DEFAULT_EXPORT_TEMPLATE, "{链接编号}_{商品简称}_{序号}")
        saved = review_assets.set_template(self.db, "{商品简称}_{01}")
        self.assertEqual(saved, "{商品简称}_{01}")
        self.assertEqual(review_assets.get_template(self.db), "{商品简称}_{01}")
        for bad in ("{商品简称", "商品简称}", "{不存在}", ""):
            with self.assertRaises(ValueError):
                review_assets.validate_template(bad)
        self.assertEqual(review_assets.render_filename("{商品简称}_{001}", {"商品简称": "甲"}, 7), "甲_007")
        self.assertEqual(
            review_assets.render_filename("{链接编号}_{商品简称}_{序号}", {"商品简称": "甲", "链接编号": ""}, 1),
            "甲_01",
        )
        self.assertEqual(
            review_assets.render_filename(
                "{链接编号}_{商品简称}_{展示形式}_{序号}",
                {"商品简称": "甲", "链接编号": "", "展示形式": ""}, 1,
            ),
            "甲_01",
        )
        self.assertEqual(
            review_assets.render_filename(
                "{链接编号}_{商品简称}_{序号}", {"商品简称": "甲", "链接编号": "TB-2026-001"}, 7,
            ),
            "TB-2026-001_甲_07",
        )
        self.assertEqual(
            review_assets.render_filename("{商品全称}|{日期}", {"商品全称": "甲", "日期": "2026-12-17"}, 1),
            "甲|2026-12-17",
        )


class ReviewAssetHttpTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.tmp = Path(directory.name)
        self.db = self.tmp / "http.sqlite"
        httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.make_handler(self.db, password="test"))
        thread = threading.Thread(target=httpd.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True)
        thread.start()
        self.addCleanup(thread.join, 3)
        self.addCleanup(httpd.server_close)
        self.addCleanup(httpd.shutdown)
        self.port = httpd.server_port
        self.auth_header = "Basic " + base64.b64encode(b"user:test").decode()

    def request(self, path, payload=None, *, raw=None, media="application/json", authorized=True):
        headers = {}
        if authorized:
            headers["Authorization"] = self.auth_header
        body = None
        if raw is not None:
            body = raw
            headers["Content-Type"] = media
        elif payload is not None:
            body = json.dumps(payload).encode("utf-8")
            headers["Content-Type"] = media
        req = Request(f"http://127.0.0.1:{self.port}{path}", data=body, headers=headers)
        try:
            response = urlopen(req, timeout=5)
        except HTTPError as exc:
            response = exc
        with response:
            content = response.read()
            data = json.loads(content) if content[:1] == b"{" else content
            return response.status, response.headers, data

    def action(self, **body):
        return self.request("/api/review_assets", body)

    def test_http_batch_import_filters_links_and_export(self):
        status, _, data = self.action(action="save_product", name="主推款", short_name="主推")
        self.assertEqual(status, 200)
        pid = data["product"]["product_id"]
        status, _, data = self.action(action="save_style", product_id=pid, name="黑色")
        sid = data["style"]["style_id"]
        status, _, data = self.action(action="save_display_form", name="直播截图")
        self.assertEqual(status, 200)
        form_id = data["display_form"]["display_form_id"]
        status, _, data = self.action(action="save_link", code="TB-2026-001", platform="淘宝", product_id=pid,
                                      url="https://example.invalid/1", copy_text="链接文案")
        self.assertEqual(status, 200)
        link_id = data["link"]["link_id"]

        imported_ids = []
        for index, (name, blob) in enumerate((("one.png", PNG_1X1), ("two.png", PNG_ALT), ("three.jpg", JPEG_FAKE))):
            query = urlencode({
                "filename": name, "product_id": pid, "style_id": sid, "display_form_id": form_id,
                "note": f"第 {index + 1} 张",
            })
            status, _, data = self.request(
                f"/api/review_assets/import?{query}", raw=blob, media="image/png",
            )
            self.assertEqual(status, 201)
            asset_id = data["asset"]["asset_id"]
            imported_ids.append(asset_id)
            status, _, thumb = self.request(
                f"/api/review_assets/{asset_id}/thumbnail", raw=PNG_ALT, media="image/png",
            )
            self.assertEqual(status, 200)
            self.assertTrue(thumb["asset"]["has_thumb"])

        status, _, listing = self.request("/api/review_assets")
        self.assertEqual(status, 200)
        self.assertEqual(listing["total"], 3)
        self.assertEqual([f["name"] for f in listing["display_forms"]][:4], ["平铺", "模特", "场景", "其他"])
        self.assertEqual(listing["products"][0]["styles"][0]["name"], "黑色")
        self.assertEqual(listing["template"], review_assets.DEFAULT_EXPORT_TEMPLATE)
        self.assertTrue(listing["default_export_folder"].endswith("评价素材导出"))

        # 筛选
        status, _, filtered = self.request(
            "/api/review_assets?" + urlencode({"product_id": pid, "style_id": sid, "used": "no", "copy": "empty"})
        )
        self.assertEqual(status, 200)
        self.assertEqual(filtered["total"], 3)
        status, _, filtered = self.request("/api/review_assets?" + urlencode({"q": "不存在"}))
        self.assertEqual(filtered["total"], 0)
        status, _, bad = self.request("/api/review_assets?used=maybe")
        self.assertEqual(status, 400)
        self.assertIn("error", bad)

        # 原图与缩略图端点
        status, headers, content = self.request(f"/api/review_assets/{imported_ids[0]}/original?download=1")
        self.assertEqual(status, 200)
        self.assertEqual(content, PNG_1X1)
        self.assertEqual(headers.get("Content-Type"), "image/png")
        self.assertIn("attachment", headers.get("Content-Disposition", ""))
        status, headers, content = self.request(f"/api/review_assets/{imported_ids[0]}/thumb")
        self.assertEqual(status, 200)
        self.assertEqual(content, PNG_ALT)
        self.assertIn("max-age", headers.get("Cache-Control", ""))
        status, _, missing = self.request("/api/review_assets/99999/original")
        self.assertEqual(status, 404)

        # 多对多关联：链接侧 + 素材侧
        status, _, data = self.action(action="set_link_assets", link_id=link_id,
                                      asset_ids=[imported_ids[0], imported_ids[1]])
        self.assertEqual(status, 200)
        self.assertEqual(data["link"]["asset_ids"], [imported_ids[0], imported_ids[1]])
        status, _, data = self.action(action="set_asset_links", asset_id=imported_ids[0],
                                      link_ids=[link_id])
        self.assertEqual(data["asset"]["link_ids"], [link_id])
        status, _, listing = self.request(f"/api/review_assets?link_id={link_id}")
        self.assertEqual(sorted(a["asset_id"] for a in listing["assets"]), sorted(imported_ids[:2]))

        # 编辑素材字段与文案
        status, _, data = self.action(action="save_asset", asset_id=imported_ids[0], copy_text="很好用\n推荐",
                                      used_manual=True, note="已核对")
        self.assertEqual(status, 200)
        self.assertEqual(data["asset"]["copy_text"], "很好用\n推荐")
        self.assertTrue(data["asset"]["is_used"])
        status, _, bad = self.action(action="save_asset", asset_id=imported_ids[0], style_id=99999)
        self.assertEqual(status, 400)

        # 导出
        out_dir = self.tmp / "out"
        status, _, exported = self.request("/api/review_assets/export", {
            "filters": {"product_id": pid, "style_id": sid},
            "folder": str(out_dir),
            "template": "{商品简称}_{展示形式}_{两位序号}",
        })
        self.assertEqual(status, 200)
        self.assertEqual(exported["count"], 3)
        self.assertEqual(exported["files"][0]["filename"], "主推_直播截图_01.png")
        self.assertEqual((out_dir / "主推_直播截图_01.png").read_bytes(), PNG_1X1)
        self.assertTrue((out_dir / "文案.csv").is_file())
        self.assertTrue((out_dir / "文案.txt").is_file())
        out_link = self.tmp / "out-link"
        status, _, exported = self.request("/api/review_assets/export", {
            "filters": {"link_id": link_id},
            "folder": str(out_link),
            "template": review_assets.DEFAULT_EXPORT_TEMPLATE,
        })
        self.assertEqual(status, 200)
        self.assertEqual(
            [item["filename"] for item in exported["files"]],
            ["TB-2026-001_主推_01.png", "TB-2026-001_主推_02.png"],
        )

        # 错误输入与清理
        status, _, data = self.request("/api/review_assets/import?filename=x.txt", raw=b"text", media="text/plain")
        self.assertEqual(status, 400)
        status, _, data = self.action(action="delete_display_form", display_form_id=form_id)
        self.assertEqual(status, 400)
        status, _, data = self.action(action="delete_asset", asset_id=imported_ids[1])
        self.assertEqual(status, 200)
        status, _, data = self.action(action="delete_link", link_id=link_id)
        self.assertEqual(status, 200)
        status, _, data = self.action(action="unknown_action")
        self.assertEqual(status, 400)

        # 未认证请求被拒绝
        status, _, _ = self.request("/api/review_assets", authorized=False)
        self.assertEqual(status, 401)


if __name__ == "__main__":
    unittest.main()
