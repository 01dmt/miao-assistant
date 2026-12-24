"""Local saved pages and raw-vs-parsed counts, synthetic data only."""
from contextlib import closing, redirect_stdout
import io
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from miao import competitor_capture as capture
from miao import competitor_source as cs
from test_competitor_source import ITEM_ID, html_with, ice_payload, fake_probe


class SavedCaptureTests(unittest.TestCase):
    def setUp(self):
        self.data = ice_payload()
        self.detail = self.data["loaderData"]["home"]["data"]["res"]
        self.images = self.detail["item"]["images"]
        self.square = cs._fallback_square_image(self.detail, image_probe=fake_probe)
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "test.sqlite3"
        with closing(sqlite3.connect(self.path)) as conn:
            conn.execute("CREATE TABLE competitor_snapshots (snapshot_id, item_id, "
                         "main_images_1x1_json, main_images_3x4_json)")
            conn.execute("INSERT INTO competitor_snapshots VALUES (1, ?, ?, ?)",
                         (ITEM_ID, json.dumps([self.square]), json.dumps(self.images)))
            conn.commit()

    def inspect(self):
        with patch.object(cs, "_probe_image_ratio") as network:
            report = capture.inspect_saved(html_with(self.data), ITEM_ID, 5, 2, db=self.path)
            network.assert_not_called()
            return report

    def test_only_matching_image_ratios_are_reused(self):
        report, product = self.inspect()
        self.assertEqual(report["status"], "complete")
        self.assertEqual(product["main_images_3x4"], self.images)
        self.assertEqual(report["counts"]["sale_prices"], 2)
        self.assertNotIn("appKey", json.dumps(product))
        self.images[-1] = "https://img.alicdn.com/new.jpg"
        report, product = self.inspect()
        self.assertIsNone(product)
        self.assertEqual(report["counts"]["unknown_ratios"], 1)
        self.assertEqual(report["counts"]["portraits"], 4)

    def test_three_with_no_video_or_promotions_never_exported(self):
        del self.images[3:]
        self.detail["item"].pop("videos")
        for entry in self.detail["skuCore"]["sku2info"].values():
            entry.pop("subPrice", None)
        report, product = self.inspect()
        self.assertIsNone(product)
        counts = report["counts"]
        self.assertEqual([counts[k] for k in ("item_images", "portraits", "video_field",
                         "sub_prices", "sale_prices", "unknown_ratios")], [3, 3, False, 0, 0, 0])
        self.assertNotIn("https", json.dumps(report))

    def test_two_probe_misses_are_distinguishable_from_three_image_source(self):
        coverage = {}
        cs._parse_page_parts(html_with(self.data), ITEM_ID, coverage=coverage,
                             image_probe=lambda url: None if url in self.images[-2:] else fake_probe(url))
        self.assertEqual([coverage[k] for k in ("item_images", "unresolved_probes", "portraits",
                         "video_field", "video", "sub_prices", "sale_prices")],
                         [5, 2, 3, True, True, 2, 2])

    def test_same_response_dimensions_preserve_order_and_do_not_add_missing_urls(self):
        head = [{"url": url, "width": 1440, "height": 1920} for url in reversed(self.images)]
        self.detail["componentsVO"] = {"headImageVO": {"images": head}}
        for n in (5, 3):
            del self.images[n:]
            with patch.object(cs, "_probe_image_ratio", side_effect=lambda url: "1x1"
                              if url == self.square else None) as probe:
                result = cs._parse_page(html_with(self.data), ITEM_ID)
                self.assertEqual(result["main_images_3x4"], self.images)
                probe.assert_called_once_with(self.square)

    def test_mismatched_conflicting_or_non_gallery_metadata_does_not_supply_ratios(self):
        a, b, c = self.images[:3]
        self.detail["componentsVO"] = {"headImageVO": {"images": [
            {"url": a, "itemId": "1234", "width": 1440, "height": 1920},
            {"url": b, "width": 1440, "height": 1920},
            {"url": b, "width": 800, "height": 800},
            {"url": c, "width": 1440, "height": 1920, "type": "sku"}]}}
        result = cs._parse_page(html_with(self.data), ITEM_ID,
                                image_probe=lambda url: fake_probe(url) if url not in (a,b,c) else None)
        self.assertEqual(result["main_images_3x4"], self.images[3:])

    def test_blocked_source_never_writes_or_echoes_content(self):
        self.detail["notice"] = "系统检测到当前访问存在异常 confidential"
        page = self.path.parent / "page.html"
        out = self.path.parent / "product.json"
        page.write_text(html_with(self.data))
        with redirect_stdout(io.StringIO()) as output:
            code = capture.main([str(page), "--item", ITEM_ID, "--portraits", "5",
                                 "--skus", "2", "--output", str(out)])
        self.assertEqual(code, 1)
        self.assertEqual(json.loads(output.getvalue()), {"status": "risk"})
        self.assertFalse(out.exists())
