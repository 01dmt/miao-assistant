"""Read a saved product HTML locally. No JS execution, network or monitoring writes.

Example: python3 -m miao.competitor_capture page.html --item 1088705488446 --portraits 5 --skus 14
The page must still contain the product JSON. Only matching image paths can use
previously verified aspect ratios. No old prices, media or SKUs are copied.
"""
from __future__ import annotations

import argparse
from contextlib import closing
import json
import os
from pathlib import Path
import sqlite3

from . import competitor_source as source
from .config import DEFAULT_DB

_MAX_BYTES = 16 * 1024 * 1024


def _known_ratios(db: Path, item_id: str) -> dict:
    if not db.is_file():
        return {}
    ratios = {}
    with closing(sqlite3.connect(db.resolve().as_uri() + "?mode=ro", uri=True)) as conn:
        for row in conn.execute(
                "SELECT main_images_1x1_json, main_images_3x4_json FROM competitor_snapshots "
                "WHERE item_id=? ORDER BY snapshot_id DESC LIMIT 20", (item_id,)):
            for group, ratio in zip(row, ("1x1", "3x4")):
                for url in json.loads(group):
                    if isinstance(url, str) and source._media_url(url, "image") == url:
                        ratios[url] = ratio if ratios.get(url, ratio) == ratio else None
    return ratios


def inspect_saved(html, item_id, portraits, skus, *, db=DEFAULT_DB):
    if (not source._ITEM_ID_RE.fullmatch(item_id) or portraits < 1 or skus < 1
            or len(html) > _MAX_BYTES):
        raise ValueError("invalid_input")
    ratios = _known_ratios(db, item_id)
    counts = {}
    result, _, _ = source._parse_page_parts(
        html, item_id, image_probe=ratios.get, coverage=counts)
    # No CDN probes in this mode. Count lookups separately from network reads.
    counts["ratio_lookups"] = counts.pop("image_probes")
    counts["unknown_ratios"] = counts.pop("unresolved_probes")
    source._refresh_missing(result)
    if (result["missing"] or counts["portraits"] != portraits or counts["skus"] != skus):
        return {"status": "incomplete", "counts": counts, "missing": result["missing"]}, None
    return {"status": "complete", "counts": counts}, {
        "source": "saved_html", "item_id": item_id, **result}


def main(argv=None):
    parser = argparse.ArgumentParser(description="离线核对商品 HTML，仅在主图、视频、规格与价格齐全时导出")
    parser.add_argument("page", type=Path)
    parser.add_argument("--item", required=True)
    parser.add_argument("--portraits", type=int, required=True)
    parser.add_argument("--skus", type=int, required=True)
    parser.add_argument("--output", type=Path, help="可选，写入新的 JSON 文件")
    args = parser.parse_args(argv)
    try:
        with args.page.open("rb") as stream:
            raw = stream.read(_MAX_BYTES + 1)
        if len(raw) > _MAX_BYTES:
            raise ValueError("oversize")
        report, product = inspect_saved(
            raw.decode("utf-8-sig"), args.item, args.portraits, args.skus)
        if product and args.output:
            with os.fdopen(os.open(args.output, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600),
                           "w", encoding="utf-8") as stream:
                json.dump(product, stream, ensure_ascii=False, indent=2)
    except source.CompetitorSourceError as error:
        report = {"status": error.code}
    except (ValueError, OSError, sqlite3.Error):
        report = {"status": "file_or_input_error"}
    print(json.dumps(report, ensure_ascii=False))
    return 0 if report["status"] == "complete" else 1


if __name__ == "__main__":
    raise SystemExit(main())
