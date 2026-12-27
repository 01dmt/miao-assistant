"""Compare observed fields in two captures of the same competitor product."""
from __future__ import annotations

from collections import Counter
from decimal import Decimal, InvalidOperation
import json


IMAGE_FIELDS = ("main_images_1x1", "main_images_3x4")
SKU_FIELDS = {
    "name": "sku_name", "image_url": "sku_image_url",
    "price": "sku_price", "sale_price": "sku_sale_price",
}

# ``competitor_snapshots.market_rank_json`` stores one dict per snapshot:
# {"status": "ranked" | "unranked" | "timeout" | "not_authorized" |
#  "no_category" | "unavailable" | "error",
#  "rank": int | None, "cate_id": str, "cate_name": str, "update_time": str,
#  "pay_byr_cnt": str, "uv": str, "error": str, "checked_at": str}


def _row_field(row, column):
    keys = getattr(row, "keys", None)
    if callable(keys):
        try:
            if column not in keys():
                return None
        except (TypeError, ValueError):
            pass
    try:
        return row[column]
    except (KeyError, IndexError, TypeError):
        getter = getattr(row, "get", None)
        if callable(getter):
            try:
                return getter(column)
            except (TypeError, ValueError):
                return None
        return None


def _market_rank_value(value) -> dict | None:
    if isinstance(value, dict):
        return value
    if isinstance(value, (bytes, bytearray)):
        try:
            value = value.decode("utf-8")
        except UnicodeDecodeError:
            return None
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        parsed = json.loads(value)
    except (TypeError, ValueError, RecursionError):
        return None
    return parsed if isinstance(parsed, dict) else None


def snapshot_values(row) -> dict:
    def read_list(column):
        try:
            value = json.loads(_row_field(row, column))
        except (TypeError, ValueError):
            return []
        return value if isinstance(value, list) else []

    return {
        "captured_at": row["captured_at"], "title": row["title"] or "",
        **{field: read_list(field + "_json") for field in IMAGE_FIELDS},
        "main_video_url": row["main_video_url"],
        "skus": read_list("skus_json"), "missing": read_list("missing_json"),
        "detail_images": read_list("detail_images_json") or None,
        "market_rank": _market_rank_value(_row_field(row, "market_rank_json")),
    }


def _text(value):
    return value.strip() if isinstance(value, str) else ""


def _amount(value):
    if not isinstance(value, (str, int, float)) or isinstance(value, bool):
        return None
    try:
        amount = Decimal(str(value))
    except InvalidOperation:
        return None
    return amount if amount.is_finite() and amount >= 0 else None


def _positions(values):
    # Match repeated media by occurrence, preserving their original positions.
    seen = Counter()
    positions = {}
    for index, value in enumerate(values, 1):
        seen[value] += 1
        positions[(value, seen[value])] = index
    return positions


def _sequence_events(field, before, after):
    old = _positions(before)
    new = _positions(after)
    old_common = {key: index for index, key in enumerate(key for key in old if key in new)}
    new_common = {key: index for index, key in enumerate(key for key in new if key in old)}
    for key, index in new.items():
        if key not in old:
            yield {"field": field, "kind": "added", "value": key[0], "to_position": index}
        elif old_common[key] != new_common[key] and old[key] != index:
            yield {"field": field, "kind": "moved", "value": key[0],
                   "from_position": old[key], "to_position": index}
    for key, index in old.items():
        if key not in new:
            yield {"field": field, "kind": "removed", "value": key[0], "from_position": index}


def _sku_index(snapshot):
    rows = snapshot["skus"]
    index = {}
    for sku in rows:
        sku_id = _text(sku.get("sku_id")) if isinstance(sku, dict) else ""
        if not sku_id or sku_id in index:
            return {}
        index[sku_id] = sku
    return index


def _possibly_truncated_portraits(left, right) -> bool:
    """A shorter prefix with simultaneous video and sale-price loss is ambiguous.

    Check both directions so a later full response is not a false addition.
    """
    short, long = sorted((left, right), key=lambda row: len(row["main_images_3x4"]))
    images, full = short["main_images_3x4"], long["main_images_3x4"]
    if not (0 < len(images) < len(full) and images == full[:len(images)]):
        return False
    if short["main_video_url"] or not long["main_video_url"]:
        return False
    old, new = _sku_index(long), _sku_index(short)
    return (bool(old) and old.keys() == new.keys()
            and any(_amount(sku.get("sale_price")) is not None for sku in old.values())
            and all(_amount(sku.get("sale_price")) is None for sku in new.values()))


def _comparable_rank(snapshot) -> tuple[bool, str | None, int | None]:
    """Return ``(comparable, label, rank)`` for a snapshot's market rank."""
    if not isinstance(snapshot, dict):
        return False, None, None
    market_rank = snapshot.get("market_rank")
    if not isinstance(market_rank, dict):
        return False, None, None
    status = market_rank.get("status")
    if status == "ranked":
        rank = market_rank.get("rank")
        if isinstance(rank, int) and not isinstance(rank, bool) and rank > 0:
            return True, f"#{rank}", rank
        return False, None, None
    if status == "unranked":
        return True, "-", None
    return False, None, None


def compare_snapshots(previous, current) -> dict:
    events = []
    unavailable = set()
    comparison = {"baseline_at": previous["captured_at"] if previous else None,
                  "events": events, "unavailable": []}
    if previous is None:
        return comparison

    missing = set(map(_text, previous["missing"] + current["missing"]))
    for field in ("title", "main_video_url"):
        before, after = _text(previous[field]), _text(current[field])
        if field in missing or not before or not after:
            unavailable.add(field)
        elif before != after:
            events.append({"field": field, "kind": "updated", "before": before, "after": after})

    if _possibly_truncated_portraits(previous, current):
        missing.add("main_images_3x4")
    for field in IMAGE_FIELDS:
        before, after = previous[field], current[field]
        if field in missing or not before or not after or not all(map(_text, before + after)):
            unavailable.add(field)
        else:
            events.extend(_sequence_events(field, before, after))

    old_skus, new_skus = _sku_index(previous), _sku_index(current)
    if "skus" in missing or not old_skus or not new_skus:
        unavailable.add("skus")
    else:
        for event in _sequence_events("skus", old_skus, new_skus):
            sku_id = event.pop("value")
            sku = old_skus[sku_id] if event["kind"] == "removed" else new_skus[sku_id]
            events.append({**event, "sku_id": sku_id, "sku_name": _text(sku.get("name"))})
        for sku_id, sku in new_skus.items():
            if sku_id not in old_skus:
                continue
            old = old_skus[sku_id]
            for key, field in SKU_FIELDS.items():
                before, after = old.get(key), sku.get(key)
                convert = _amount if key in ("price", "sale_price") else _text
                before_value, after_value = convert(before), convert(after)
                if before_value in (None, "") or after_value in (None, "") or (
                    key == "name" and sku_id in (before_value, after_value)
                ):
                    unavailable.add(field)
                elif before_value != after_value:
                    events.append({"field": field, "kind": "updated", "sku_id": sku_id,
                                   "sku_name": _text(sku.get("name")),
                                   "before": str(before), "after": str(after)})

    previous_rank = previous.get("market_rank") if isinstance(previous, dict) else None
    current_rank = current.get("market_rank") if isinstance(current, dict) else None
    if isinstance(previous_rank, dict) or isinstance(current_rank, dict):
        prev_cate = (_text(previous_rank.get("cate_id"))
                     if isinstance(previous_rank, dict) else "")
        curr_cate = (_text(current_rank.get("cate_id"))
                     if isinstance(current_rank, dict) else "")
        prev_ok, prev_label, prev_value = _comparable_rank(previous)
        curr_ok, curr_label, curr_value = _comparable_rank(current)
        if (prev_cate and curr_cate and prev_cate != curr_cate
                or not prev_ok or not curr_ok):
            unavailable.add("market_rank")
        elif prev_label != curr_label:
            events.append({
                "field": "market_rank",
                "kind": "updated",
                "before": prev_label,
                "after": curr_label,
                "before_rank": prev_value,
                "after_rank": curr_value,
            })

    comparison["unavailable"] = sorted(unavailable)
    return comparison


def add_description_changes(changes, previous, current):
    if not current:
        changes["detail_status"] = "unavailable"
        return
    if not previous:
        changes["detail_status"] = "baseline"
        return
    changes["detail_status"] = "compared"
    changes["detail_baseline_at"] = previous["captured_at"]
    for kind, subject, other, pos_key in (
        ("added", current, previous["detail_images"], "to_position"),
        ("removed", previous["detail_images"], current, "from_position"),
    ):
        remaining = Counter(image["sha256"] for image in other)
        for index, image in enumerate(subject, 1):
            key = image["sha256"]
            if remaining[key]:
                remaining[key] -= 1
            else:
                changes["events"].append({"field": "detail_images", "kind": kind,
                                          "value": image["url"], pos_key: index})
