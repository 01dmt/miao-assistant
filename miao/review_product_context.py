"""Per-shop manual strengths/weaknesses context for watched products.

Operations staff can attach free-form strengths and weaknesses to each enabled
watched item of the current shop.  The pair is returned to the review AI so it
understands product context (for example, "high airflow" is a strength for a
hair dryer and must not be read as a negative review).  The saved text is only
background information: it never rewrites an existing classification and is
never prefilled with real shop data.

Public API:

* ``get_product_context(db_path, args)`` reads
  ``GET /api/reviews/product-context?shop=...&item_id=...`` query arguments;
* ``update_product_context(db_path, body)`` applies
  ``POST /api/reviews/product-context`` JSON bodies atomically.

Both return exactly ``{shop, item_id, strengths, weaknesses}``.  Missing rows
are returned as empty strings, and saving both fields empty deletes the row.
Only an enabled watched item of the requested shop is accepted.  Validation
errors raise ``ValueError`` (mapped to HTTP 400 by the server).
"""
from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
import unicodedata

from .db import immediate_transaction, read_connection, write_connection

MAX_KEY_LENGTH = 160
MAX_TEXT_LENGTH = 500
_FIELDS = frozenset({"shop", "item_id", "strengths", "weaknesses"})
_ALLOWED_CONTROLS = frozenset("\n\r\t")


def _key(value: object, name: str) -> str:
    if not (isinstance(value, str) and 0 < len(value) <= MAX_KEY_LENGTH
            and value.strip() == value and value.isprintable()):
        raise ValueError(f"无效的 {name}")
    try:
        value.encode("utf-8")
    except UnicodeEncodeError:
        raise ValueError(f"无效的 {name}") from None
    return value


def _text(value: object, name: str) -> str:
    if not isinstance(value, str):
        raise ValueError(f"{name} 必须为字符串")
    text = value.strip()
    if len(text) > MAX_TEXT_LENGTH:
        raise ValueError(f"{name} 最多 {MAX_TEXT_LENGTH} 字")
    try:
        text.encode("utf-8")
    except UnicodeEncodeError:
        raise ValueError(f"{name} 包含无效字符") from None
    for char in text:
        if char in _ALLOWED_CONTROLS or char.isprintable():
            continue
        # Allow legitimate Unicode spaces (e.g. U+3000) inside multi-line text,
        # but reject control / format / unassigned characters that would look
        # like garbled input or break downstream prompts.  ZWJ and emoji tag
        # characters are allowed so composed emoji such as 👩‍🔧 stay valid.
        if char.isspace() and unicodedata.category(char) != "Cc":
            continue
        if char == "\u200d" or "\U000e0020" <= char <= "\U000e007f":
            continue
        raise ValueError(f"{name} 包含无效字符")
    return text


def _parse_args(args: object) -> tuple[str, str]:
    if not isinstance(args, Mapping) or set(args) != {"shop", "item_id"}:
        raise ValueError("无效的商品语境查询参数")
    parsed: dict[str, str] = {}
    for name in ("shop", "item_id"):
        values = args[name]
        if (not isinstance(values, (list, tuple)) or len(values) != 1
                or not isinstance(values[0], str) or not values[0]):
            raise ValueError("无效的商品语境查询参数")
        parsed[name] = _key(values[0], name)
    return parsed["shop"], parsed["item_id"]


def _parse_body(body: object) -> tuple[str, str, str, str]:
    if not isinstance(body, dict) or set(body) != _FIELDS:
        raise ValueError("无效的商品语境请求字段")
    shop = _key(body["shop"], "shop")
    item_id = _key(body["item_id"], "item_id")
    strengths = _text(body["strengths"], "strengths")
    weaknesses = _text(body["weaknesses"], "weaknesses")
    return shop, item_id, strengths, weaknesses


def get_product_context(db_path: Path, args: Mapping[str, list[str]]) -> dict:
    """Return ``{shop, item_id, strengths, weaknesses}`` for an enabled item."""
    shop, item_id = _parse_args(args)
    with read_connection(db_path) as conn:
        row = conn.execute(
            """
            SELECT COALESCE(p.strengths, ''), COALESCE(p.weaknesses, '')
            FROM watched_items w
            LEFT JOIN review_product_context p
              ON p.shop = w.shop AND p.item_id = w.item_id
            WHERE w.shop = ? AND w.item_id = ? AND w.enabled = 1
            """,
            (shop, item_id),
        ).fetchone()
    if row is None:
        raise ValueError("仅支持当前店铺已启用的关注商品")
    return {
        "shop": shop,
        "item_id": item_id,
        "strengths": row[0],
        "weaknesses": row[1],
    }


def update_product_context(db_path: Path, body: object) -> dict:
    """Atomically save or clear one product's strengths/weaknesses.

    All fields are validated and trimmed before any SQL runs.  Both fields empty
    deletes the row (clearing); otherwise the pair is upserted in one immediate
    transaction after confirming the item is an enabled watched item of the shop.
    """
    shop, item_id, strengths, weaknesses = _parse_body(body)
    with write_connection(db_path) as conn, immediate_transaction(conn):
        watched = conn.execute(
            "SELECT 1 FROM watched_items WHERE shop=? AND item_id=? AND enabled=1",
            (shop, item_id),
        ).fetchone()
        if watched is None:
            raise ValueError("仅支持当前店铺已启用的关注商品")
        if not strengths and not weaknesses:
            conn.execute(
                "DELETE FROM review_product_context WHERE shop=? AND item_id=?",
                (shop, item_id),
            )
        else:
            conn.execute(
                """
                INSERT INTO review_product_context(shop, item_id, strengths, weaknesses)
                VALUES(?, ?, ?, ?)
                ON CONFLICT(shop, item_id) DO UPDATE SET
                    strengths=excluded.strengths,
                    weaknesses=excluded.weaknesses
                """,
                (shop, item_id, strengths, weaknesses),
            )
    return {
        "shop": shop,
        "item_id": item_id,
        "strengths": strengths,
        "weaknesses": weaknesses,
    }
