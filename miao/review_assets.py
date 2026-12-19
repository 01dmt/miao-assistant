"""评价素材库：商品 / 款式 / 展示形式、图片素材、商品链接与导出。

零外部依赖：SQLite 存元数据，原图与缩略图落本地 `data/review_assets/`。
缩略图由浏览器在上传前用 canvas 生成（跨平台、不依赖 Pillow/sips），
服务端只校验图片头并原样保存。
"""
from __future__ import annotations

import csv
from datetime import datetime
import io
import json
import os
from pathlib import Path
import re
import shutil
import sqlite3
import uuid
from typing import Any, BinaryIO

from .config import CN
from .db import read_connection, write_connection

DEFAULT_DISPLAY_FORMS = ("平铺", "模特", "场景", "其他")
DEFAULT_EXPORT_TEMPLATE = "{链接编号}_{商品简称}_{序号}"
SETTING_TEMPLATE_KEY = "review_asset_export_template"
SUPPORTED_EXTENSIONS = {".jpg", ".jpeg", ".png", ".webp", ".gif"}
MAX_ASSET_BYTES = 60 * 1024 * 1024
MAX_THUMB_BYTES = 4 * 1024 * 1024
ASSET_DIR_NAME = "review_assets"

_TEMPLATE_TOKENS = {
    "商品简称", "商品全称", "商品", "款式颜色", "展示形式",
    "序号", "两位序号", "链接编号", "日期",
}
_SEPARATOR_RUN_RE = re.compile(r"[_\-\s.]+")
_ILLEGAL_FILENAME_CHARS = '<>:"/\\|?*'
_WINDOWS_RESERVED = {
    "CON", "PRN", "AUX", "NUL",
    *(f"COM{i}" for i in range(1, 10)),
    *(f"LPT{i}" for i in range(1, 10)),
}
_MIME_BY_SUFFIX = {
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".png": "image/png",
    ".webp": "image/webp",
    ".gif": "image/gif",
}


class AssetNotFound(ValueError):
    """素材 / 分类 / 链接或磁盘文件不存在。"""


def _now() -> str:
    return datetime.now(CN).isoformat(timespec="seconds")


def _clean_text(value: Any, field: str, max_len: int, *, multiline: bool = False) -> str:
    text = "" if value is None else str(value)
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    if multiline:
        text = text.strip()
    else:
        text = re.sub(r"\s+", " ", text).strip()
    if len(text) > max_len:
        raise ValueError(f"{field}过长（最多 {max_len} 字）")
    return text


def _clean_id(value: Any, field: str) -> int | None:
    if value is None or value == "" or value == 0 or value == "0":
        return None
    if isinstance(value, bool):
        raise ValueError(f"{field}无效")
    try:
        parsed = int(value)
    except (TypeError, ValueError):
        raise ValueError(f"{field}无效") from None
    if parsed <= 0:
        raise ValueError(f"{field}无效")
    return parsed


def _required_id(value: Any, field: str) -> int:
    parsed = _clean_id(value, field)
    if parsed is None:
        raise ValueError(f"缺少{field}")
    return parsed


def _clean_id_list(values: Any, field: str) -> list[int]:
    if values is None:
        return []
    if not isinstance(values, (list, tuple, set)):
        raise ValueError(f"{field}必须是数组")
    out: set[int] = set()
    for value in values:
        parsed = _clean_id(value, field)
        if parsed is not None:
            out.add(parsed)
    return sorted(out)


def _clean_bool(value: Any) -> int:
    if isinstance(value, bool):
        return 1 if value else 0
    if isinstance(value, (int, float)):
        return 1 if value else 0
    text = str(value or "").strip().lower()
    return 1 if text in ("1", "true", "yes", "on") else 0


def _like_pattern(query: str) -> str:
    escaped = query.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{escaped}%"


def _basename(filename: str | None) -> str:
    name = str(filename or "").replace("\\", "/").split("/")[-1]
    name = "".join(ch for ch in name if ord(ch) >= 32).strip()
    if name in ("", ".", ".."):
        return ""
    return name[:200]


def _asset_root(db_path: Path | str) -> Path:
    return Path(db_path).expanduser().resolve().parent / ASSET_DIR_NAME


def _ensure_asset_dirs(db_path: Path | str) -> tuple[Path, Path]:
    root = _asset_root(db_path)
    originals = root / "originals"
    thumbs = root / "thumbs"
    for directory in (root, originals, thumbs):
        directory.mkdir(parents=True, exist_ok=True, mode=0o700)
    return originals, thumbs


def _chmod_private(path: Path) -> None:
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass


def sniff_image_type(head: bytes) -> tuple[str, str] | None:
    """Return (mime, canonical extension) from image magic bytes."""
    if head.startswith(b"\xff\xd8\xff"):
        return "image/jpeg", ".jpg"
    if head.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png", ".png"
    if len(head) >= 12 and head[:4] == b"RIFF" and head[8:12] == b"WEBP":
        return "image/webp", ".webp"
    if head[:6] in (b"GIF87a", b"GIF89a"):
        return "image/gif", ".gif"
    return None


def _read_exact(stream: BinaryIO, length: int) -> bytes:
    chunks: list[bytes] = []
    remaining = length
    while remaining > 0:
        chunk = stream.read(min(65536, remaining))
        if not chunk:
            break
        chunks.append(chunk)
        remaining -= len(chunk)
    data = b"".join(chunks)
    if len(data) != length:
        raise ValueError("上传内容不完整")
    return data


def _write_stream(stream: BinaryIO, length: int, dest: Path, head: bytes = b"") -> None:
    written = len(head)
    try:
        with dest.open("wb") as out:
            if head:
                out.write(head)
            remaining = length - written
            while remaining > 0:
                chunk = stream.read(min(65536, remaining))
                if not chunk:
                    raise ValueError("上传内容不完整")
                out.write(chunk)
                remaining -= len(chunk)
                written += len(chunk)
        if written != length:
            raise ValueError("上传内容不完整")
    except BaseException:
        try:
            dest.unlink()
        except OSError:
            pass
        raise
    _chmod_private(dest)


def get_template(db_path: Path | str) -> str:
    try:
        with read_connection(db_path) as conn:
            row = conn.execute(
                "SELECT value_json FROM miao_settings WHERE key=?", (SETTING_TEMPLATE_KEY,)
            ).fetchone()
    except sqlite3.OperationalError:
        return DEFAULT_EXPORT_TEMPLATE
    if not row:
        return DEFAULT_EXPORT_TEMPLATE
    try:
        value = json.loads(row[0])
    except (TypeError, ValueError):
        return DEFAULT_EXPORT_TEMPLATE
    if isinstance(value, str) and value.strip():
        return value.strip()
    return DEFAULT_EXPORT_TEMPLATE


def validate_template(template: str) -> str:
    text = _clean_text(template, "文件名模板", 200)
    if not text:
        raise ValueError("文件名模板不能为空")

    def check(match: re.Match) -> str:
        token = match.group(1)
        if token in _TEMPLATE_TOKENS or (token.isdigit() and token != ""):
            return ""
        raise ValueError(f"模板包含未知占位符：{{{token}}}")

    remainder = re.sub(r"\{([^{}]*)\}", check, text)
    if "{" in remainder or "}" in remainder:
        raise ValueError("模板花括号不匹配")
    return text


def set_template(db_path: Path | str, template: str) -> str:
    text = validate_template(template)
    now = _now()
    with write_connection(db_path) as conn:
        conn.execute(
            "INSERT INTO miao_settings(key, value_json, updated_at) VALUES(?, ?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value_json=excluded.value_json, updated_at=excluded.updated_at",
            (SETTING_TEMPLATE_KEY, json.dumps(text, ensure_ascii=False), now),
        )
    return text


def sanitize_filename(name: str, *, fallback: str = "素材") -> str:
    """Cross-platform safe filename stem (no extension, no path separators)."""
    text = "".join(ch for ch in str(name or "") if ord(ch) >= 32 and ord(ch) != 127)
    for ch in _ILLEGAL_FILENAME_CHARS:
        text = text.replace(ch, "_")
    text = re.sub(r"\s+", " ", text).strip().strip(".")
    if len(text) > 120:
        text = text[:120].rstrip().strip(".")
    if not text:
        text = fallback
    if text.upper() in _WINDOWS_RESERVED:
        text = f"_{text}"
    return text


def render_filename(template: str, context: dict[str, str], seq: int) -> str:
    validate_template(template)
    had_empty_token = False

    def replace(match: re.Match) -> str:
        nonlocal had_empty_token
        token = match.group(1)
        if token in ("序号", "两位序号"):
            return f"{seq:02d}"
        if token.isdigit():
            return f"{seq:0{len(token)}d}"
        value = str(context.get(token, ""))
        if not value:
            had_empty_token = True
        return value

    rendered = re.sub(r"\{([^{}]*)\}", replace, template)
    if not had_empty_token:
        return rendered
    # 空占位符（如未按链接筛选时的 {链接编号}）会留下多余分隔符：合并连续分隔符并去掉首尾分隔符。
    collapsed = _SEPARATOR_RUN_RE.sub(lambda match: match.group(0)[0], rendered)
    return collapsed.strip("_- .\t\r\n")


# ---------------------------------------------------------------------------
# Read / list
# ---------------------------------------------------------------------------

_ASSET_SELECT = """
SELECT a.*, p.name AS product_name, p.short_name AS product_short_name,
       s.name AS style_name, f.name AS display_form_name,
       CASE WHEN a.used_manual = 1
                 OR EXISTS (SELECT 1 FROM review_asset_links al WHERE al.asset_id = a.asset_id)
            THEN 1 ELSE 0 END AS is_used
FROM review_assets a
LEFT JOIN review_products p ON p.product_id = a.product_id
LEFT JOIN review_styles s ON s.style_id = a.style_id
LEFT JOIN review_display_forms f ON f.form_id = a.form_id
"""


def _normalize_filters(filters: dict[str, Any] | None) -> dict[str, Any]:
    raw = filters or {}
    used_raw = str(raw.get("used") or "").strip().lower()
    if used_raw in ("yes", "1", "true", "used"):
        used = "yes"
    elif used_raw in ("no", "0", "false", "unused"):
        used = "no"
    elif used_raw in ("", "all"):
        used = ""
    else:
        raise ValueError("used 仅支持 yes / no")
    copy_raw = str(raw.get("copy") or "").strip().lower()
    if copy_raw in ("empty", "1", "true"):
        copy = "empty"
    elif copy_raw in ("filled", "has", "nonempty", "0", "false"):
        copy = "filled"
    elif copy_raw in ("", "all"):
        copy = ""
    else:
        raise ValueError("copy 仅支持 empty / filled")
    return {
        "product_id": _clean_id(raw.get("product_id"), "商品 ID"),
        "style_id": _clean_id(raw.get("style_id"), "款式/颜色 ID"),
        "display_form_id": _clean_id(raw.get("display_form_id") or raw.get("form_id"), "展示形式 ID"),
        "link_id": _clean_id(raw.get("link_id"), "链接 ID"),
        "used": used,
        "copy": copy,
        "q": _clean_text(raw.get("q"), "搜索关键词", 200),
    }


def _asset_dict(row: sqlite3.Row, links: list[dict[str, Any]]) -> dict[str, Any]:
    asset_id = int(row["asset_id"])
    return {
        "asset_id": asset_id,
        "product_id": row["product_id"],
        "product_name": row["product_name"] or "",
        "product_short_name": row["product_short_name"] or "",
        "style_id": row["style_id"],
        "style_name": row["style_name"] or "",
        "display_form_id": row["form_id"],
        "display_form_name": row["display_form_name"] or "",
        "copy_text": row["copy_text"] or "",
        "note": row["note"] or "",
        "used_manual": bool(row["used_manual"]),
        "is_used": bool(row["is_used"]),
        "original_name": row["original_name"] or "",
        "mime_type": row["mime_type"] or "",
        "file_size": int(row["file_size"] or 0),
        "imported_at": row["imported_at"],
        "updated_at": row["updated_at"],
        "has_thumb": bool(row["thumb_file"]),
        "thumb_url": f"/api/review_assets/{asset_id}/thumb" if row["thumb_file"] else "",
        "original_url": f"/api/review_assets/{asset_id}/original",
        "links": links,
        "link_ids": [link["link_id"] for link in links],
    }


def _links_by_asset(conn: sqlite3.Connection) -> dict[int, list[dict[str, Any]]]:
    grouped: dict[int, list[dict[str, Any]]] = {}
    rows = conn.execute(
        """
        SELECT al.asset_id, l.link_id, l.code, l.platform, l.product_id, l.url
        FROM review_asset_links al
        JOIN review_links l ON l.link_id = al.link_id
        ORDER BY l.code, l.link_id
        """
    ).fetchall()
    for row in rows:
        grouped.setdefault(int(row["asset_id"]), []).append({
            "link_id": int(row["link_id"]),
            "code": row["code"],
            "platform": row["platform"] or "",
            "product_id": row["product_id"],
            "url": row["url"] or "",
        })
    return grouped


def _product_list(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    products = [dict(row) for row in conn.execute(
        "SELECT product_id, name, short_name, created_at, updated_at FROM review_products ORDER BY product_id"
    ).fetchall()]
    styles_by_product: dict[int, list[dict[str, Any]]] = {}
    for row in conn.execute(
        "SELECT style_id, product_id, name, created_at, updated_at FROM review_styles ORDER BY product_id, style_id"
    ).fetchall():
        styles_by_product.setdefault(int(row["product_id"]), []).append({
            "style_id": int(row["style_id"]),
            "product_id": int(row["product_id"]),
            "name": row["name"],
        })
    for product in products:
        product["styles"] = styles_by_product.get(int(product["product_id"]), [])
    return products


def _display_form_list(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    counts = {
        int(row[0]): int(row[1])
        for row in conn.execute("SELECT form_id, COUNT(*) FROM review_assets GROUP BY form_id").fetchall()
        if row[0] is not None
    }
    return [{
        "display_form_id": int(row["form_id"]),
        "name": row["name"],
        "sort_order": int(row["sort_order"]),
        "asset_count": counts.get(int(row["form_id"]), 0),
    } for row in conn.execute(
        "SELECT form_id, name, sort_order FROM review_display_forms ORDER BY sort_order, form_id"
    ).fetchall()]


def _link_asset_summaries(conn: sqlite3.Connection) -> dict[int, list[dict[str, Any]]]:
    grouped: dict[int, list[dict[str, Any]]] = {}
    rows = conn.execute(
        """
        SELECT al.link_id, a.asset_id, a.original_name, a.copy_text, a.thumb_file,
               a.product_id, a.form_id, p.name AS product_name, f.name AS display_form_name
        FROM review_asset_links al
        JOIN review_assets a ON a.asset_id = al.asset_id
        LEFT JOIN review_products p ON p.product_id = a.product_id
        LEFT JOIN review_display_forms f ON f.form_id = a.form_id
        ORDER BY a.asset_id
        """
    ).fetchall()
    for row in rows:
        asset_id = int(row["asset_id"])
        grouped.setdefault(int(row["link_id"]), []).append({
            "asset_id": asset_id,
            "original_name": row["original_name"] or "",
            "copy_text": row["copy_text"] or "",
            "product_id": row["product_id"],
            "product_name": row["product_name"] or "",
            "display_form_id": row["form_id"],
            "display_form_name": row["display_form_name"] or "",
            "has_thumb": bool(row["thumb_file"]),
            "thumb_url": f"/api/review_assets/{asset_id}/thumb" if row["thumb_file"] else "",
        })
    return grouped


def _link_list(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    assets_by_link = _link_asset_summaries(conn)
    links: list[dict[str, Any]] = []
    for row in conn.execute(
        """
        SELECT l.link_id, l.code, l.platform, l.product_id, l.url, l.copy_text,
               l.created_at, l.updated_at, p.name AS product_name
        FROM review_links l
        LEFT JOIN review_products p ON p.product_id = l.product_id
        ORDER BY l.link_id DESC
        """
    ).fetchall():
        link_id = int(row["link_id"])
        assets = assets_by_link.get(link_id, [])
        links.append({
            "link_id": link_id,
            "code": row["code"],
            "platform": row["platform"] or "",
            "product_id": row["product_id"],
            "product_name": row["product_name"] or "",
            "url": row["url"] or "",
            "copy_text": row["copy_text"] or "",
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
            "assets": assets,
            "asset_ids": [asset["asset_id"] for asset in assets],
            "asset_count": len(assets),
        })
    return links


def _asset_detail(conn: sqlite3.Connection, asset_id: int) -> dict[str, Any]:
    row = conn.execute(_ASSET_SELECT + " WHERE a.asset_id = ?", (asset_id,)).fetchone()
    if row is None:
        raise AssetNotFound("素材不存在")
    links = _links_by_asset(conn).get(asset_id, [])
    return _asset_dict(row, links)


def _link_detail(conn: sqlite3.Connection, link_id: int) -> dict[str, Any]:
    for link in _link_list(conn):
        if link["link_id"] == link_id:
            return link
    raise AssetNotFound("商品链接不存在")


def default_export_folder() -> str:
    try:
        home = Path.home()
    except RuntimeError:
        home = Path(".")
    return str(home / "Downloads" / "评价素材导出")


def list_assets(db_path: Path | str, filters: dict[str, Any] | None = None) -> dict[str, Any]:
    normalized = _normalize_filters(filters)
    where: list[str] = []
    params: list[Any] = []
    if normalized["product_id"] is not None:
        where.append("a.product_id = ?")
        params.append(normalized["product_id"])
    if normalized["style_id"] is not None:
        where.append("a.style_id = ?")
        params.append(normalized["style_id"])
    if normalized["display_form_id"] is not None:
        where.append("a.form_id = ?")
        params.append(normalized["display_form_id"])
    if normalized["link_id"] is not None:
        where.append("EXISTS (SELECT 1 FROM review_asset_links f_al WHERE f_al.asset_id = a.asset_id AND f_al.link_id = ?)")
        params.append(normalized["link_id"])
    used_expr = (
        "(a.used_manual = 1 OR EXISTS (SELECT 1 FROM review_asset_links u_al WHERE u_al.asset_id = a.asset_id))"
    )
    if normalized["used"] == "yes":
        where.append(used_expr)
    elif normalized["used"] == "no":
        where.append(f"NOT {used_expr}")
    if normalized["copy"] == "empty":
        where.append("TRIM(a.copy_text) = ''")
    elif normalized["copy"] == "filled":
        where.append("TRIM(a.copy_text) <> ''")
    if normalized["q"]:
        pattern = _like_pattern(normalized["q"])
        where.append(
            "(a.copy_text LIKE ? ESCAPE '\\' OR COALESCE(p.name, '') LIKE ? ESCAPE '\\' "
            "OR COALESCE(p.short_name, '') LIKE ? ESCAPE '\\' OR a.note LIKE ? ESCAPE '\\' "
            "OR a.original_name LIKE ? ESCAPE '\\')"
        )
        params.extend([pattern] * 5)
    where_sql = (" WHERE " + " AND ".join(where)) if where else ""
    with read_connection(db_path, row_factory=sqlite3.Row) as conn:
        rows = conn.execute(
            _ASSET_SELECT + where_sql + " ORDER BY a.imported_at DESC, a.asset_id DESC",
            params,
        ).fetchall()
        links_by_asset = _links_by_asset(conn)
        assets = [_asset_dict(row, links_by_asset.get(int(row["asset_id"]), [])) for row in rows]
        stats = conn.execute(
            """
            SELECT COUNT(*) AS total,
                   COALESCE(SUM(CASE WHEN used_manual = 1 OR EXISTS (
                       SELECT 1 FROM review_asset_links al WHERE al.asset_id = review_assets.asset_id
                   ) THEN 1 ELSE 0 END), 0) AS used,
                   COALESCE(SUM(CASE WHEN TRIM(copy_text) = '' THEN 1 ELSE 0 END), 0) AS copy_empty
            FROM review_assets
            """
        ).fetchone()
        products = _product_list(conn)
        display_forms = _display_form_list(conn)
        links = _link_list(conn)
        template = get_template(db_path)
    return {
        "assets": assets,
        "total": len(assets),
        "all_total": int(stats["total"] or 0),
        "used_total": int(stats["used"] or 0),
        "unused_total": int(stats["total"] or 0) - int(stats["used"] or 0),
        "copy_empty_total": int(stats["copy_empty"] or 0),
        "products": products,
        "styles": [style for product in products for style in product["styles"]],
        "display_forms": display_forms,
        "links": links,
        "template": template,
        "default_export_folder": default_export_folder(),
        "filters": normalized,
    }


# ---------------------------------------------------------------------------
# Taxonomy writes
# ---------------------------------------------------------------------------

def _verify_product(conn: sqlite3.Connection, product_id: int) -> None:
    if conn.execute("SELECT 1 FROM review_products WHERE product_id=?", (product_id,)).fetchone() is None:
        raise ValueError("商品不存在")


def _verify_style_product(conn: sqlite3.Connection, product_id: int | None, style_id: int | None) -> tuple[int | None, int | None]:
    if style_id is not None:
        row = conn.execute("SELECT product_id FROM review_styles WHERE style_id=?", (style_id,)).fetchone()
        if row is None:
            raise ValueError("款式/颜色不存在")
        style_product = int(row[0])
        if product_id is None:
            product_id = style_product
        elif product_id != style_product:
            raise ValueError("所选款式/颜色不属于该商品")
    if product_id is not None:
        _verify_product(conn, product_id)
    return product_id, style_id


def _verify_display_form(conn: sqlite3.Connection, display_form_id: int | None) -> int | None:
    if display_form_id is not None:
        if conn.execute("SELECT 1 FROM review_display_forms WHERE form_id=?", (display_form_id,)).fetchone() is None:
            raise ValueError("展示形式不存在")
    return display_form_id


def save_product(db_path: Path | str, data: dict[str, Any]) -> dict[str, Any]:
    product_id = _clean_id(data.get("product_id"), "商品 ID")
    name = _clean_text(data.get("name"), "商品名称", 120)
    if not name:
        raise ValueError("商品名称不能为空")
    short_name = _clean_text(data.get("short_name"), "商品简称", 60)
    now = _now()
    with write_connection(db_path) as conn:
        try:
            if product_id is not None:
                cur = conn.execute(
                    "UPDATE review_products SET name=?, short_name=?, updated_at=? WHERE product_id=?",
                    (name, short_name, now, product_id),
                )
                if cur.rowcount == 0:
                    raise AssetNotFound("商品不存在")
            else:
                cur = conn.execute(
                    "INSERT INTO review_products(name, short_name, created_at, updated_at) VALUES(?, ?, ?, ?)",
                    (name, short_name, now, now),
                )
                product_id = int(cur.lastrowid)
        except sqlite3.IntegrityError:
            raise ValueError("商品名称已存在") from None
        row = conn.execute(
            "SELECT product_id, name, short_name, created_at, updated_at FROM review_products WHERE product_id=?",
            (product_id,),
        ).fetchone()
    return {"product_id": int(row[0]), "name": row[1], "short_name": row[2], "created_at": row[3], "updated_at": row[4]}


def delete_product(db_path: Path | str, product_id: Any) -> dict[str, Any]:
    pid = _required_id(product_id, "商品 ID")
    now = _now()
    with write_connection(db_path) as conn:
        if conn.execute("SELECT 1 FROM review_products WHERE product_id=?", (pid,)).fetchone() is None:
            raise AssetNotFound("商品不存在")
        conn.execute(
            "UPDATE review_assets SET product_id=NULL, style_id=NULL, updated_at=? "
            "WHERE product_id=? OR style_id IN (SELECT style_id FROM review_styles WHERE product_id=?)",
            (now, pid, pid),
        )
        conn.execute("UPDATE review_links SET product_id=NULL, updated_at=? WHERE product_id=?", (now, pid))
        conn.execute("DELETE FROM review_styles WHERE product_id=?", (pid,))
        conn.execute("DELETE FROM review_products WHERE product_id=?", (pid,))
    return {"ok": True}


def save_style(db_path: Path | str, data: dict[str, Any]) -> dict[str, Any]:
    style_id = _clean_id(data.get("style_id"), "款式/颜色 ID")
    product_id = _required_id(data.get("product_id"), "商品 ID")
    name = _clean_text(data.get("name"), "款式/颜色名称", 120)
    if not name:
        raise ValueError("款式/颜色名称不能为空")
    now = _now()
    with write_connection(db_path) as conn:
        _verify_product(conn, product_id)
        try:
            if style_id is not None:
                old = conn.execute("SELECT product_id FROM review_styles WHERE style_id=?", (style_id,)).fetchone()
                if old is None:
                    raise AssetNotFound("款式/颜色不存在")
                conn.execute(
                    "UPDATE review_styles SET product_id=?, name=?, updated_at=? WHERE style_id=?",
                    (product_id, name, now, style_id),
                )
                if int(old[0]) != product_id:
                    conn.execute(
                        "UPDATE review_assets SET product_id=?, updated_at=? WHERE style_id=?",
                        (product_id, now, style_id),
                    )
            else:
                cur = conn.execute(
                    "INSERT INTO review_styles(product_id, name, created_at, updated_at) VALUES(?, ?, ?, ?)",
                    (product_id, name, now, now),
                )
                style_id = int(cur.lastrowid)
        except sqlite3.IntegrityError:
            raise ValueError("该商品下已存在同名款式/颜色") from None
        row = conn.execute(
            "SELECT style_id, product_id, name, created_at, updated_at FROM review_styles WHERE style_id=?",
            (style_id,),
        ).fetchone()
    return {
        "style_id": int(row[0]),
        "product_id": int(row[1]),
        "name": row[2],
        "created_at": row[3],
        "updated_at": row[4],
    }


def delete_style(db_path: Path | str, style_id: Any) -> dict[str, Any]:
    sid = _required_id(style_id, "款式/颜色 ID")
    now = _now()
    with write_connection(db_path) as conn:
        if conn.execute("SELECT 1 FROM review_styles WHERE style_id=?", (sid,)).fetchone() is None:
            raise AssetNotFound("款式/颜色不存在")
        conn.execute("UPDATE review_assets SET style_id=NULL, updated_at=? WHERE style_id=?", (now, sid))
        conn.execute("DELETE FROM review_styles WHERE style_id=?", (sid,))
    return {"ok": True}


def save_display_form(db_path: Path | str, data: dict[str, Any]) -> dict[str, Any]:
    form_id = _clean_id(data.get("display_form_id") or data.get("form_id"), "展示形式 ID")
    name = _clean_text(data.get("name"), "展示形式名称", 60)
    if not name:
        raise ValueError("展示形式名称不能为空")
    raw_sort = data.get("sort_order")
    sort_order: int | None = None
    if raw_sort not in (None, ""):
        try:
            sort_order = int(raw_sort)
        except (TypeError, ValueError):
            raise ValueError("排序值无效") from None
    now = _now()
    with write_connection(db_path) as conn:
        try:
            if form_id is not None:
                if conn.execute("SELECT 1 FROM review_display_forms WHERE form_id=?", (form_id,)).fetchone() is None:
                    raise AssetNotFound("展示形式不存在")
                if sort_order is None:
                    conn.execute("UPDATE review_display_forms SET name=? WHERE form_id=?", (name, form_id))
                else:
                    conn.execute(
                        "UPDATE review_display_forms SET name=?, sort_order=? WHERE form_id=?",
                        (name, sort_order, form_id),
                    )
            else:
                if sort_order is None:
                    row = conn.execute("SELECT COALESCE(MAX(sort_order), -1) + 1 FROM review_display_forms").fetchone()
                    sort_order = int(row[0])
                cur = conn.execute(
                    "INSERT INTO review_display_forms(name, sort_order, created_at) VALUES(?, ?, ?)",
                    (name, sort_order, now),
                )
                form_id = int(cur.lastrowid)
        except sqlite3.IntegrityError:
            raise ValueError("展示形式已存在") from None
        row = conn.execute(
            "SELECT form_id, name, sort_order, created_at FROM review_display_forms WHERE form_id=?", (form_id,)
        ).fetchone()
    return {
        "display_form_id": int(row[0]),
        "name": row[1],
        "sort_order": int(row[2]),
        "created_at": row[3],
    }


def delete_display_form(db_path: Path | str, display_form_id: Any) -> dict[str, Any]:
    fid = _required_id(display_form_id, "展示形式 ID")
    with write_connection(db_path) as conn:
        if conn.execute("SELECT 1 FROM review_display_forms WHERE form_id=?", (fid,)).fetchone() is None:
            raise AssetNotFound("展示形式不存在")
        used = int(conn.execute("SELECT COUNT(*) FROM review_assets WHERE form_id=?", (fid,)).fetchone()[0])
        if used > 0:
            raise ValueError(f"该展示形式仍被 {used} 张素材使用，请先调整这些素材的分类")
        conn.execute("DELETE FROM review_display_forms WHERE form_id=?", (fid,))
    return {"ok": True}


# ---------------------------------------------------------------------------
# Asset writes
# ---------------------------------------------------------------------------

def _replace_asset_links(conn: sqlite3.Connection, asset_id: int, link_ids: list[int], now: str) -> None:
    if link_ids:
        placeholders = ",".join("?" for _ in link_ids)
        found = conn.execute(
            f"SELECT COUNT(*) FROM review_links WHERE link_id IN ({placeholders})", link_ids
        ).fetchone()[0]
        if int(found) != len(link_ids):
            raise ValueError("包含不存在的商品链接")
    conn.execute("DELETE FROM review_asset_links WHERE asset_id=?", (asset_id,))
    conn.executemany(
        "INSERT INTO review_asset_links(asset_id, link_id, created_at) VALUES(?, ?, ?)",
        [(asset_id, link_id, now) for link_id in link_ids],
    )


def _replace_link_assets(conn: sqlite3.Connection, link_id: int, asset_ids: list[int], now: str) -> None:
    if asset_ids:
        placeholders = ",".join("?" for _ in asset_ids)
        found = conn.execute(
            f"SELECT COUNT(*) FROM review_assets WHERE asset_id IN ({placeholders})", asset_ids
        ).fetchone()[0]
        if int(found) != len(asset_ids):
            raise ValueError("包含不存在的素材")
    conn.execute("DELETE FROM review_asset_links WHERE link_id=?", (link_id,))
    conn.executemany(
        "INSERT INTO review_asset_links(asset_id, link_id, created_at) VALUES(?, ?, ?)",
        [(asset_id, link_id, now) for asset_id in asset_ids],
    )


def save_asset(db_path: Path | str, data: dict[str, Any]) -> dict[str, Any]:
    asset_id = _required_id(data.get("asset_id"), "素材 ID")
    now = _now()
    with write_connection(db_path, row_factory=sqlite3.Row) as conn:
        row = conn.execute("SELECT * FROM review_assets WHERE asset_id=?", (asset_id,)).fetchone()
        if row is None:
            raise AssetNotFound("素材不存在")

        def pick(key: str, default: Any) -> Any:
            return data[key] if key in data else default

        product_id = _clean_id(pick("product_id", row["product_id"]), "商品 ID")
        style_id = _clean_id(pick("style_id", row["style_id"]), "款式/颜色 ID")
        raw_form = pick("display_form_id", data["form_id"] if "form_id" in data else row["form_id"])
        display_form_id = _verify_display_form(conn, _clean_id(raw_form, "展示形式 ID"))
        product_id, style_id = _verify_style_product(conn, product_id, style_id)
        copy_text = _clean_text(pick("copy_text", row["copy_text"]), "文案", 5000, multiline=True)
        note = _clean_text(pick("note", row["note"]), "备注", 1000, multiline=True)
        used_manual = _clean_bool(pick("used_manual", row["used_manual"]))
        conn.execute(
            """
            UPDATE review_assets
            SET product_id=?, style_id=?, form_id=?, copy_text=?, note=?, used_manual=?, updated_at=?
            WHERE asset_id=?
            """,
            (product_id, style_id, display_form_id, copy_text, note, used_manual, now, asset_id),
        )
        if "link_ids" in data:
            _replace_asset_links(conn, asset_id, _clean_id_list(data.get("link_ids"), "链接 ID"), now)
        detail = _asset_detail(conn, asset_id)
    return detail


def delete_asset(db_path: Path | str, asset_id: Any) -> dict[str, Any]:
    aid = _required_id(asset_id, "素材 ID")
    with write_connection(db_path, row_factory=sqlite3.Row) as conn:
        row = conn.execute(
            "SELECT original_file, thumb_file FROM review_assets WHERE asset_id=?", (aid,)
        ).fetchone()
        if row is None:
            raise AssetNotFound("素材不存在")
        original_file = row["original_file"] or ""
        thumb_file = row["thumb_file"] or ""
        conn.execute("DELETE FROM review_asset_links WHERE asset_id=?", (aid,))
        conn.execute("DELETE FROM review_assets WHERE asset_id=?", (aid,))
    originals, thumbs = _ensure_asset_dirs(db_path)
    for directory, name in ((originals, original_file), (thumbs, thumb_file)):
        if not name:
            continue
        target = (directory / name).resolve()
        if target.parent == directory.resolve():
            try:
                target.unlink()
            except OSError:
                pass
    return {"ok": True}


def save_link(db_path: Path | str, data: dict[str, Any]) -> dict[str, Any]:
    link_id = _clean_id(data.get("link_id"), "链接 ID")
    code = _clean_text(data.get("code"), "链接编号", 120)
    if not code:
        raise ValueError("链接编号不能为空")
    platform = _clean_text(data.get("platform"), "平台", 60)
    product_id = _clean_id(data.get("product_id"), "商品 ID")
    url = _clean_text(data.get("url"), "URL", 2000)
    copy_text = _clean_text(data.get("copy_text"), "链接文案", 5000, multiline=True)
    now = _now()
    with write_connection(db_path, row_factory=sqlite3.Row) as conn:
        if product_id is not None:
            _verify_product(conn, product_id)
        try:
            if link_id is not None:
                cur = conn.execute(
                    """
                    UPDATE review_links
                    SET code=?, platform=?, product_id=?, url=?, copy_text=?, updated_at=?
                    WHERE link_id=?
                    """,
                    (code, platform, product_id, url, copy_text, now, link_id),
                )
                if cur.rowcount == 0:
                    raise AssetNotFound("商品链接不存在")
            else:
                cur = conn.execute(
                    """
                    INSERT INTO review_links(code, platform, product_id, url, copy_text, created_at, updated_at)
                    VALUES(?, ?, ?, ?, ?, ?, ?)
                    """,
                    (code, platform, product_id, url, copy_text, now, now),
                )
                link_id = int(cur.lastrowid)
        except sqlite3.IntegrityError:
            raise ValueError("链接编号已存在") from None
        if "asset_ids" in data:
            _replace_link_assets(conn, link_id, _clean_id_list(data.get("asset_ids"), "素材 ID"), now)
        detail = _link_detail(conn, link_id)
    return detail


def delete_link(db_path: Path | str, link_id: Any) -> dict[str, Any]:
    lid = _required_id(link_id, "链接 ID")
    with write_connection(db_path) as conn:
        if conn.execute("SELECT 1 FROM review_links WHERE link_id=?", (lid,)).fetchone() is None:
            raise AssetNotFound("商品链接不存在")
        conn.execute("DELETE FROM review_asset_links WHERE link_id=?", (lid,))
        conn.execute("DELETE FROM review_links WHERE link_id=?", (lid,))
    return {"ok": True}


def set_asset_links(db_path: Path | str, asset_id: Any, link_ids: Any) -> dict[str, Any]:
    aid = _required_id(asset_id, "素材 ID")
    normalized = _clean_id_list(link_ids, "链接 ID")
    now = _now()
    with write_connection(db_path, row_factory=sqlite3.Row) as conn:
        if conn.execute("SELECT 1 FROM review_assets WHERE asset_id=?", (aid,)).fetchone() is None:
            raise AssetNotFound("素材不存在")
        _replace_asset_links(conn, aid, normalized, now)
        conn.execute("UPDATE review_assets SET updated_at=? WHERE asset_id=?", (now, aid))
        return _asset_detail(conn, aid)


def set_link_assets(db_path: Path | str, link_id: Any, asset_ids: Any) -> dict[str, Any]:
    lid = _required_id(link_id, "链接 ID")
    normalized = _clean_id_list(asset_ids, "素材 ID")
    now = _now()
    with write_connection(db_path, row_factory=sqlite3.Row) as conn:
        if conn.execute("SELECT 1 FROM review_links WHERE link_id=?", (lid,)).fetchone() is None:
            raise AssetNotFound("商品链接不存在")
        _replace_link_assets(conn, lid, normalized, now)
        conn.execute("UPDATE review_links SET updated_at=? WHERE link_id=?", (now, lid))
        return _link_detail(conn, lid)


# ---------------------------------------------------------------------------
# Import / files
# ---------------------------------------------------------------------------

def _validate_import_meta(
    db_path: Path | str,
    product_id: Any,
    style_id: Any,
    display_form_id: Any,
) -> tuple[int | None, int | None, int | None]:
    pid = _clean_id(product_id, "商品 ID")
    sid = _clean_id(style_id, "款式/颜色 ID")
    fid = _clean_id(display_form_id, "展示形式 ID")
    with read_connection(db_path) as conn:
        pid, sid = _verify_style_product(conn, pid, sid)
        fid = _verify_display_form(conn, fid)
    return pid, sid, fid


def _import_asset_impl(
    db_path: Path | str,
    stream: BinaryIO,
    length: int,
    filename: str,
    *,
    product_id: Any = None,
    style_id: Any = None,
    display_form_id: Any = None,
    note: str = "",
) -> dict[str, Any]:
    if length <= 0:
        raise ValueError("图片内容为空")
    if length > MAX_ASSET_BYTES:
        raise ValueError(f"图片过大（单张上限 {MAX_ASSET_BYTES // (1024 * 1024)} MB）")
    original_name = _basename(filename)
    if not original_name:
        raise ValueError("缺少文件名")
    if Path(original_name).suffix.lower() not in SUPPORTED_EXTENSIONS:
        raise ValueError("仅支持 jpg / png / webp / gif 图片")
    head = _read_exact(stream, min(16, length))
    sniffed = sniff_image_type(head)
    if sniffed is None:
        raise ValueError("文件内容不是受支持的图片格式（jpg / png / webp / gif）")
    mime, canonical_ext = sniffed
    pid, sid, fid = _validate_import_meta(db_path, product_id, style_id, display_form_id)
    note_text = _clean_text(note, "备注", 1000, multiline=True)
    originals, _ = _ensure_asset_dirs(db_path)
    stored_name = f"{uuid.uuid4().hex}{canonical_ext}"
    dest = originals / stored_name
    _write_stream(stream, length, dest, head=head)
    now = _now()
    try:
        with write_connection(db_path, row_factory=sqlite3.Row) as conn:
            cur = conn.execute(
                """
                INSERT INTO review_assets(
                    product_id, style_id, form_id, copy_text, note, used_manual,
                    original_name, original_file, thumb_file, mime_type, file_size, imported_at, updated_at
                ) VALUES(?, ?, ?, '', ?, 0, ?, ?, '', ?, ?, ?, ?)
                """,
                (pid, sid, fid, note_text, original_name, stored_name, mime, length, now, now),
            )
            asset_id = int(cur.lastrowid)
            detail = _asset_detail(conn, asset_id)
    except BaseException:
        try:
            dest.unlink()
        except OSError:
            pass
        raise
    return {"asset": detail}


def import_asset_stream(
    db_path: Path | str,
    stream: BinaryIO,
    length: int,
    filename: str,
    *,
    product_id: Any = None,
    style_id: Any = None,
    display_form_id: Any = None,
    note: str = "",
) -> dict[str, Any]:
    return _import_asset_impl(
        db_path, stream, length, filename,
        product_id=product_id, style_id=style_id, display_form_id=display_form_id, note=note,
    )


def import_asset_bytes(
    db_path: Path | str,
    data: bytes,
    filename: str,
    *,
    product_id: Any = None,
    style_id: Any = None,
    display_form_id: Any = None,
    note: str = "",
) -> dict[str, Any]:
    return _import_asset_impl(
        db_path, io.BytesIO(data), len(data), filename,
        product_id=product_id, style_id=style_id, display_form_id=display_form_id, note=note,
    )


def _store_thumbnail_impl(
    db_path: Path | str,
    asset_id: int,
    stream: BinaryIO,
    length: int,
) -> dict[str, Any]:
    if length <= 0:
        raise ValueError("缩略图内容为空")
    if length > MAX_THUMB_BYTES:
        raise ValueError(f"缩略图过大（上限 {MAX_THUMB_BYTES // (1024 * 1024)} MB）")
    with read_connection(db_path) as conn:
        if conn.execute("SELECT 1 FROM review_assets WHERE asset_id=?", (asset_id,)).fetchone() is None:
            raise AssetNotFound("素材不存在")
    head = _read_exact(stream, min(16, length))
    sniffed = sniff_image_type(head)
    if sniffed is None:
        raise ValueError("缩略图内容不是受支持的图片格式")
    _, canonical_ext = sniffed
    _, thumbs = _ensure_asset_dirs(db_path)
    stored_name = f"{uuid.uuid4().hex}{canonical_ext}"
    dest = thumbs / stored_name
    _write_stream(stream, length, dest, head=head)
    now = _now()
    old_name = ""
    try:
        with write_connection(db_path, row_factory=sqlite3.Row) as conn:
            row = conn.execute("SELECT thumb_file FROM review_assets WHERE asset_id=?", (asset_id,)).fetchone()
            if row is None:
                raise AssetNotFound("素材不存在")
            old_name = row["thumb_file"] or ""
            conn.execute(
                "UPDATE review_assets SET thumb_file=?, updated_at=? WHERE asset_id=?",
                (stored_name, now, asset_id),
            )
            detail = _asset_detail(conn, asset_id)
    except BaseException:
        try:
            dest.unlink()
        except OSError:
            pass
        raise
    if old_name and old_name != stored_name:
        old_path = (thumbs / old_name).resolve()
        if old_path.parent == thumbs.resolve():
            try:
                old_path.unlink()
            except OSError:
                pass
    return {"ok": True, "asset": detail}


def store_thumbnail_stream(db_path: Path | str, asset_id: Any, stream: BinaryIO, length: int) -> dict[str, Any]:
    return _store_thumbnail_impl(db_path, _required_id(asset_id, "素材 ID"), stream, length)


def store_thumbnail_bytes(db_path: Path | str, asset_id: Any, data: bytes) -> dict[str, Any]:
    return _store_thumbnail_impl(db_path, _required_id(asset_id, "素材 ID"), io.BytesIO(data), len(data))


def asset_file(db_path: Path | str, asset_id: Any, kind: str) -> tuple[Path, str, str]:
    aid = _required_id(asset_id, "素材 ID")
    with read_connection(db_path, row_factory=sqlite3.Row) as conn:
        row = conn.execute(
            "SELECT original_file, thumb_file, original_name, mime_type FROM review_assets WHERE asset_id=?",
            (aid,),
        ).fetchone()
    if row is None:
        raise AssetNotFound("素材不存在")
    originals, thumbs = _ensure_asset_dirs(db_path)
    if kind == "original":
        name = row["original_file"] or ""
        directory = originals
        download_name = row["original_name"] or name
        mime = row["mime_type"] or _MIME_BY_SUFFIX.get(Path(name).suffix.lower(), "application/octet-stream")
    elif kind == "thumb":
        name = row["thumb_file"] or ""
        if not name:
            raise AssetNotFound("缩略图不存在")
        directory = thumbs
        download_name = ""
        mime = _MIME_BY_SUFFIX.get(Path(name).suffix.lower(), "application/octet-stream")
    else:
        raise ValueError("文件类型仅支持 original / thumb")
    if not name:
        raise AssetNotFound("素材文件不存在")
    target = (directory / name).resolve()
    if target.parent != directory.resolve() or not target.is_file():
        raise AssetNotFound("素材文件不存在")
    return target, mime, download_name


# ---------------------------------------------------------------------------
# Export
# ---------------------------------------------------------------------------

def export_assets(
    db_path: Path | str,
    filters: dict[str, Any] | None = None,
    folder: str = "",
    template: str | None = None,
) -> dict[str, Any]:
    folder_text = _clean_text(folder, "导出文件夹", 1024)
    if not folder_text:
        raise ValueError("请填写导出文件夹路径")
    template_text = get_template(db_path) if template in (None, "") else validate_template(template)
    template_text = validate_template(template_text)
    target = Path(folder_text).expanduser()
    if not target.is_absolute():
        target = Path.cwd() / target
    target = target.resolve()
    if target.exists() and not target.is_dir():
        raise ValueError("导出路径不是文件夹")
    listing = list_assets(db_path, filters)
    # 导出序号按导入先后（asset_id 升序）稳定生成，不受列表倒序展示影响。
    assets = sorted(listing["assets"], key=lambda item: item["asset_id"])
    target.mkdir(parents=True, exist_ok=True)

    used_names = {"文案.csv".lower(), "文案.txt".lower()}
    exported: list[dict[str, Any]] = []
    export_date = datetime.now(CN).strftime("%Y-%m-%d")
    link_context_code = ""
    link_filter_id = listing["filters"].get("link_id")
    if link_filter_id is not None:
        for link in listing["links"]:
            if int(link["link_id"]) == int(link_filter_id):
                link_context_code = link["code"]
                break
    for seq, asset in enumerate(assets, 1):
        context = {
            "商品简称": asset["product_short_name"] or asset["product_name"] or "",
            "商品全称": asset["product_name"] or "",
            "商品": asset["product_name"] or "",
            "款式颜色": asset["style_name"] or "",
            "展示形式": asset["display_form_name"] or "",
            "链接编号": link_context_code,
            "日期": export_date,
        }
        stem = render_filename(template_text, context, seq)
        stem = sanitize_filename(stem, fallback=f"素材_{seq:02d}")
        original_path, _, _ = asset_file(db_path, asset["asset_id"], "original")
        ext = original_path.suffix.lower() or ".img"
        candidate = f"{stem}{ext}"
        suffix = 2
        while candidate.lower() in used_names:
            candidate = f"{stem}_{suffix}{ext}"
            suffix += 1
        used_names.add(candidate.lower())
        dest = target / candidate
        shutil.copyfile(original_path, dest)
        _chmod_private(dest)
        exported.append({
            "asset_id": asset["asset_id"],
            "filename": candidate,
            "product_name": asset["product_name"],
            "style_name": asset["style_name"],
            "display_form_name": asset["display_form_name"],
            "link_codes": [link["code"] for link in asset["links"]],
            "copy_text": asset["copy_text"],
        })

    csv_path = target / "文案.csv"
    with csv_path.open("w", encoding="utf-8-sig", newline="") as fh:
        writer = csv.writer(fh)
        writer.writerow(["文件名", "商品", "款式/颜色", "展示形式", "使用链接", "文案"])
        for item in exported:
            writer.writerow([
                item["filename"],
                item["product_name"],
                item["style_name"],
                item["display_form_name"],
                ", ".join(item["link_codes"]),
                item["copy_text"],
            ])

    txt_path = target / "文案.txt"
    blocks = []
    for item in exported:
        blocks.append(f"【{item['filename']}】")
        blocks.append(item["copy_text"] or "")
        blocks.append("")
    txt_path.write_text("\n".join(blocks), encoding="utf-8")

    if template not in (None, "") and template_text != get_template(db_path):
        set_template(db_path, template_text)

    return {
        "ok": True,
        "folder": str(target),
        "count": len(exported),
        "files": [{"asset_id": item["asset_id"], "filename": item["filename"]} for item in exported],
        "csv": str(csv_path),
        "txt": str(txt_path),
        "template": template_text,
    }


# ---------------------------------------------------------------------------
# Action dispatcher (used by HTTP handler)
# ---------------------------------------------------------------------------

def handle_action(db_path: Path | str, action: str, body: dict[str, Any]) -> dict[str, Any]:
    if action == "save_product":
        return {"ok": True, "product": save_product(db_path, body)}
    if action == "delete_product":
        return delete_product(db_path, body.get("product_id"))
    if action == "save_style":
        return {"ok": True, "style": save_style(db_path, body)}
    if action == "delete_style":
        return delete_style(db_path, body.get("style_id"))
    if action == "save_display_form":
        return {"ok": True, "display_form": save_display_form(db_path, body)}
    if action == "delete_display_form":
        return delete_display_form(db_path, body.get("display_form_id") or body.get("form_id"))
    if action == "save_asset":
        return {"ok": True, "asset": save_asset(db_path, body)}
    if action == "delete_asset":
        return delete_asset(db_path, body.get("asset_id"))
    if action == "save_link":
        return {"ok": True, "link": save_link(db_path, body)}
    if action == "delete_link":
        return delete_link(db_path, body.get("link_id"))
    if action == "set_asset_links":
        return {"ok": True, "asset": set_asset_links(db_path, body.get("asset_id"), body.get("link_ids"))}
    if action == "set_link_assets":
        return {"ok": True, "link": set_link_assets(db_path, body.get("link_id"), body.get("asset_ids"))}
    if action == "save_template":
        return {"ok": True, "template": set_template(db_path, str(body.get("template") or ""))}
    raise ValueError(f"不支持的 action：{action}")
