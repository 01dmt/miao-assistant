"""Read-only competitor product detail fetch and parse (buyer side).

Only a public Taobao/Tmall product page is read through the local Chrome
extension bridge, pinned to one explicit buyer browser instance.  The parser
reads the verified ``window.__ICE_APP_CONTEXT__`` detail payload (and compatible
embedded JSON containers): item 3:4 images/videos, ``pcTrade`` official square
cover fallback, ``skuBase`` prop/SKU image mapping, and ``skuCore.sku2info``
price/subPrice fields.  Cookies, tokens, raw HTML and tracking parameters never
leave this module (or its in-memory request); every failure is a fixed safe code.

Public contract:
    normalize_item_url(raw_url) -> (item_id, canonical_url)   # ValueError on bad input
    probe_buyer(buyer_instance) -> uid          # UID stays in Python memory
    probe_buyer_identity(buyer_instance) -> {"uid": uid, "nick": nick}  # in memory only
    buyer_fingerprint(uid) -> sha256 hex        # for backend-pinned buyer identity
    fetch_competitor(canonical_url, *, buyer_instance,
                     expected_buyer_fingerprint, rendered=False, had_five_portraits=False) -> dict
    CompetitorSourceError(RuntimeError) with .code
"""
from __future__ import annotations

import ast
from contextlib import contextmanager
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
import hashlib
import html as html_lib
from html.parser import HTMLParser
import http.client
import logging
import json
import os
import re
import secrets
import ssl
import threading
import time
import unicodedata
from urllib.parse import parse_qs, urljoin, urlsplit, urlunsplit

from . import account_cache, review_bridge
from .reviews import ReviewFailure, _valid_key
from .task_control import check_cancel

LAUNCH = "https://item.taobao.com/robots.txt"
BRIDGE_MIN_VERSION = (0, 10, 3)
COMPETITOR_PAGE_MIN_VERSION = (0, 10, 4)
COMPETITOR_PAGE_SESSION_MIN_VERSION = (0, 10, 5)
COMPETITOR_PAGE_HTML_MIN_VERSION = (0, 10, 5)
COMPETITOR_DESCRIPTION_MIN_VERSION = (0, 10, 9)
COMPETITOR_MI_ID_MIN_VERSION = (0, 10, 10)
COMPETITOR_MI_ID_REFRESH_MIN_VERSION = (0, 10, 11)
COMPETITOR_SKU_SWEEP_MIN_VERSION = (0, 10, 12)
DEFAULT_COMPETITOR_MI_ID = "00007bElPdjOOaWLc88ekGF5KhhMNwNqEPo2gJpr0kLtBVo"
_MI_ID_RE = re.compile(r"^[0-9A-Za-z_-]{16,128}$")
_MI_ID_CACHE_TTL_SECONDS = 6 * 3600
_MI_ID_CACHE_LOCK = threading.Lock()
_MI_ID_CACHE: dict[str, object] = {"value": None, "updated_at": 0.0}
COMPETITOR_PAGE_MAX_REQUESTS = 32
COMPETITOR_PAGE_MAX_FOLLOWUPS = 30
COMPETITOR_PAGE_MAX_SECONDS = 120.0
COMPETITOR_PAGE_REQUEST_SECONDS = 15.0
COMPETITOR_PAGE_SWEEP_REQUEST_SECONDS = 75.0
COMPETITOR_PAGE_CLOSE_SECONDS = 1.0
COMPETITOR_PAGE_MIN_INTERVAL = 0.5
_ALLOWED_ITEM_HOSTS = frozenset({"item.taobao.com", "detail.tmall.com"})
_ITEM_ID_RE = re.compile(r"[0-9]{1,20}")
_MAX_URL_LENGTH = 4096

_FAILURE_CODES = frozenset({
    "invalid_url", "identity_unverified", "login", "risk", "permission_denied",
    "not_found", "bridge_unavailable", "bridge_upgrade_required", "fetch_failed",
    "parse_failed", "source_conflict", "timeout", "page_unavailable",
    "invalid_request", "internal_error", "sku_prices_truncated",
})

_COMPETITOR_PAGE_SECURITY_CODES = frozenset({
    "login", "risk", "permission_denied", "identity_unverified",
})
_COMPETITOR_PAGE_SOFT_CODES = frozenset({
    "not_found", "parse_failed", "timeout", "page_unavailable",
    "invalid_request", "internal_error",
})

# Verified Alibaba media domains only.  Protocol-relative URLs are normalised to
# HTTPS; plain HTTP and every other host are rejected (no unverified mirror).
_IMAGE_HOSTS = frozenset({
    "img.alicdn.com", "gw.alicdn.com", "img1.alicdn.com", "img2.alicdn.com",
    "img3.alicdn.com", "img4.alicdn.com", "gd1.alicdn.com", "gd2.alicdn.com",
    "gd3.alicdn.com", "gd4.alicdn.com", "cbu01.alicdn.com",
})
_VIDEO_HOSTS = _IMAGE_HOSTS | frozenset({
    "cloud.video.taobao.com", "video.taobao.com", "vod.alicdn.com",
    "video.alicdn.com", "play.alicdn.com",
})
_LOGIN_HOSTS = frozenset({
    "login.taobao.com", "login.tmall.com", "passport.taobao.com",
    "login.m.taobao.com", "passport.alibaba.com",
})
_LOGIN_HOST_RE = re.compile(r"(^|\.)(login\w*|passport|havanalogin)\.", re.I)
_RISK_HOST_RE = re.compile(r"(punish|captcha|verify|security|safecenter)", re.I)


class CompetitorSourceError(RuntimeError):
    """Fixed safe error code; provider text, HTML, cookies and tokens stay out."""

    def __init__(self, code: str, *, risk_stage=None):
        self.code = code if code in _FAILURE_CODES else "fetch_failed"
        self.risk_stage = risk_stage
        super().__init__(self.code)


@contextmanager
def _stage(name: str):
    """Only fixed stage names may cross the source boundary."""
    try:
        yield
    except CompetitorSourceError as exc:
        if exc.code == "risk" and not exc.risk_stage:
            exc.risk_stage = name
        raise


# ---- URL normalisation -------------------------------------------------

def normalize_item_url(raw_url: str) -> tuple[str, str]:
    """Return ``(item_id, canonical_url)`` for an official HTTPS item page.

    Only ``item.taobao.com/item.htm`` and ``detail.tmall.com/item.htm`` are
    accepted.  Tracking parameters, fragments, default ports and query order
    are discarded; ``id`` must be one ASCII 1-20 digit value.
    """
    if not isinstance(raw_url, str) or not raw_url or len(raw_url) > _MAX_URL_LENGTH:
        raise ValueError("无效的商品链接")
    if any(ord(ch) < 32 or ord(ch) == 127 or ch.isspace() or ch == "\\" for ch in raw_url):
        raise ValueError("无效的商品链接")
    try:
        parts = urlsplit(raw_url)
        scheme = parts.scheme.lower()
        host = (parts.hostname or "").lower()
        port = parts.port
    except ValueError:
        raise ValueError("无效的商品链接") from None
    if scheme != "https" or host not in _ALLOWED_ITEM_HOSTS:
        raise ValueError("无效的商品链接")
    if parts.username is not None or parts.password is not None:
        raise ValueError("无效的商品链接")
    if port not in (None, 443):
        raise ValueError("无效的商品链接")
    if parts.netloc.lower() not in {host, host + ":443"}:
        raise ValueError("无效的商品链接")
    if parts.path != "/item.htm":
        raise ValueError("无效的商品链接")
    try:
        values = parse_qs(parts.query, keep_blank_values=True).get("id", [])
    except ValueError:
        raise ValueError("无效的商品链接") from None
    if not values or len(set(values)) != 1:
        raise ValueError("无效的商品链接")
    item_id = values[0]
    if not _ITEM_ID_RE.fullmatch(item_id):
        raise ValueError("无效的商品链接")
    return item_id, f"https://{host}/item.htm?id={item_id}"


# ---- HTML payload extraction ------------------------------------------

class _ScriptParser(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=False)
        self.scripts: list[tuple[dict, str]] = []
        self._attrs: dict | None = None
        self._parts: list[str] = []

    def handle_starttag(self, tag, attrs):
        if tag.lower() == "script":
            self._attrs = {str(k).lower(): (v or "") for k, v in attrs}
            self._parts = []

    def handle_endtag(self, tag):
        if tag.lower() == "script" and self._attrs is not None:
            self.scripts.append((self._attrs, "".join(self._parts)))
            self._attrs = None
            self._parts = []

    def handle_data(self, data):
        if self._attrs is not None:
            self._parts.append(data)


_SCRIPT_RE = re.compile(r"<script\b([^>]*)>(.*?)</script\s*>", re.I | re.S)
_MARKERS = ('"skuBase"', '"skuCore"', '"sku2info"', '"propPath"')
_KNOWN_ASSIGN = re.compile(
    r"(?:window\s*\.\s*)?(?:__INIT_DATA__|__PRELOADED_STATE__|__SSR_DATA__|"
    r"__INITIAL_DATA__|__DATA__|__NEXT_DATA__|__NUXT__|__APOLLO_STATE__|"
    r"__ICE_APP_CONTEXT__|"
    r"g_page_config|g_config|pageConfig|itemDetail|detailData)\s*=\s*(?=[\[{])"
)
_SETUP_CALL = re.compile(r"\b(?:TShop\s*\.\s*)?Setup\s*\(\s*(?=[\[{])")
_GENERIC_ASSIGN = re.compile(r"(?<![=!<>])(?:=|\breturn\b|\()\s*(?=[\[{])")
_JSON_PARSE_RE = re.compile(r"JSON\s*\.\s*parse\s*\(\s*(\"(?:\\.|[^\"\\])*\"|'(?:\\.|[^'\\])*')", re.S)
_STRING_ASSIGN_RE = re.compile(
    r"(?:window\s*\.\s*)?(?:__INIT_DATA__|__PRELOADED_STATE__|__SSR_DATA__|"
    r"__INITIAL_DATA__|__DATA__|__ICE_APP_CONTEXT__)\s*=\s*"
    r"(\"(?:\\.|[^\"\\])*\"|'(?:\\.|[^'\\])*')", re.S
)


def _as_script_list(html: str) -> list[tuple[dict, str]]:
    parser = _ScriptParser()
    try:
        parser.feed(html)
        parser.close()
    except Exception:  # noqa: BLE001 - malformed HTML falls back to regex below
        parser.scripts = []
    if parser.scripts:
        return parser.scripts
    return [({}, match.group(2)) for match in _SCRIPT_RE.finditer(html)]


def _add_payload(value, out: list) -> None:
    if isinstance(value, (dict, list)):
        out.append(value)


def _scan_json_candidates(text: str, out: list, *, generic: bool) -> None:
    decoder = json.JSONDecoder()
    known: set[int] = set()
    for pattern in (_KNOWN_ASSIGN, _SETUP_CALL):
        for match in pattern.finditer(text):
            pos = match.end()
            if pos < len(text) and text[pos] in "[{":
                known.add(pos)
    generic_starts: set[int] = set()
    if generic:
        for match in _GENERIC_ASSIGN.finditer(text):
            pos = match.end()
            if pos < len(text) and text[pos] in "[{":
                generic_starts.add(pos)
    tried = 0
    for pos in sorted(known)[:200]:
        try:
            value, _ = decoder.raw_decode(text, pos)
        except (ValueError, TypeError, RecursionError):
            continue
        _add_payload(value, out)
        tried += 1
    for pos in sorted(generic_starts - known)[:max(0, 200 - tried)]:
        try:
            value, _ = decoder.raw_decode(text, pos)
        except (ValueError, TypeError, RecursionError):
            continue
        _add_payload(value, out)


def _decode_string_value(literal: str):
    try:
        value = ast.literal_eval(literal)
    except (ValueError, SyntaxError, MemoryError):
        return None
    if not isinstance(value, str):
        return None
    try:
        return json.loads(value)
    except (ValueError, TypeError, RecursionError):
        return None


def _extract_payloads(html: str) -> list:
    payloads: list = []
    for attrs, text in _as_script_list(html):
        raw = text.strip()
        if not raw:
            continue
        stype = (attrs.get("type") or "").lower()
        if raw[:1] in "[{" or "json" in stype:
            try:
                _add_payload(json.loads(raw), payloads)
            except (ValueError, TypeError, RecursionError):
                pass
        for match in _JSON_PARSE_RE.finditer(raw):
            _add_payload(_decode_string_value(match.group(1)), payloads)
        for match in _STRING_ASSIGN_RE.finditer(raw):
            _add_payload(_decode_string_value(match.group(1)), payloads)
        _scan_json_candidates(
            raw, payloads,
            generic=any(m in raw for m in _MARKERS) or "__ICE_APP_CONTEXT__" in raw,
        )
    if not payloads:
        raw = html.strip()
        if raw[:1] in "[{":
            try:
                _add_payload(json.loads(raw), payloads)
            except (ValueError, TypeError, RecursionError):
                pass
        if any(m in html for m in _MARKERS) or "__ICE_APP_CONTEXT__" in html:
            for match in _JSON_PARSE_RE.finditer(html):
                _add_payload(_decode_string_value(match.group(1)), payloads)
            _scan_json_candidates(html, payloads, generic=True)
    return payloads


def _iter_dicts(root):
    """Yield ``(depth, dict)`` for every mapping in the parsed payload tree."""
    stack = [(root, 0)]
    while stack:
        value, depth = stack.pop()
        if depth > 12:
            continue
        if isinstance(value, dict):
            yield depth, value
            children = list(value.values())
            for child in reversed(children):
                if isinstance(child, (dict, list)):
                    stack.append((child, depth + 1))
        elif isinstance(value, list):
            for child in reversed(value):
                if isinstance(child, (dict, list)):
                    stack.append((child, depth + 1))


def _container(value, kind: type):
    if isinstance(value, kind):
        return value
    if isinstance(value, str) and value.strip()[:1] in "[{":
        try:
            parsed = json.loads(value)
        except (ValueError, TypeError, RecursionError):
            return None
        return parsed if isinstance(parsed, kind) else None
    return None


def _id_text(value) -> str | None:
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, int):
        value = str(value)
    if not isinstance(value, str):
        return None
    text = value.strip()
    if not text or len(text) > 128 or not text.isprintable() or any(ch.isspace() for ch in text):
        return None
    return text


def _label_text(value, limit: int = 200) -> str | None:
    if not isinstance(value, str):
        return None
    text = "".join(ch for ch in value if ch.isprintable() or ch in " \t").strip()
    if not text:
        return None
    text = re.sub(r"\s+", " ", text)
    return text[:limit] or None


def _norm_key(key: str) -> str:
    return re.sub(r"[^a-z0-9]", "", key.lower())


_IMAGE_BLACKLIST = (
    "video", "sku", "prop", "seller", "shop", "logo", "avatar", "icon",
    "desc", "detail", "review", "rate", "comment", "recommend", "similar",
    "category", "coupon", "activity", "cert", "brand", "tag", "cover",
)
_GENERIC_IMAGE_FIELDS = frozenset({
    "images", "mainimages", "itemimages", "gallery", "galleryimages", "pics",
    "picurls", "imagelist", "mainimage", "image", "imageurl", "picurl",
    "imageurls", "piclist", "mainimagelist",
})


def _media_field_kind(key: str) -> str | None:
    """Return an explicit ratio for ratio-named fields, or ``"unknown"``.

    A generic media field (``item.images``) carries no ratio evidence by
    itself.  Its entries must be verified from their own width/height/ratio
    metadata or a bounded CDN image-header probe; never assume 3:4.
    """
    norm = _norm_key(key)
    if not norm or any(word in norm for word in _IMAGE_BLACKLIST):
        return None
    is_pic = "image" in norm or "pic" in norm
    if is_pic and ("1x1" in norm or "square" in norm or "1to1" in norm):
        return "1x1"
    if is_pic and ("3x4" in norm or "3to4" in norm):
        return "3x4"
    if norm in _GENERIC_IMAGE_FIELDS:
        return "unknown"
    if is_pic and (norm.endswith("images") or norm.endswith("imagelist")
                   or norm.endswith("piclist") or norm.endswith("pics")):
        return "unknown"
    return None


def _ratio_from_dims(width: int, height: int) -> str | None:
    if width <= 0 or height <= 0:
        return None
    if abs(width - height) <= max(1, 0.02 * max(width, height)):
        return "1x1"
    if abs(width * 4 - height * 3) <= max(2, 0.02 * max(width * 4, height * 3)):
        return "3x4"
    return None


def _positive_int(value) -> int | None:
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, int):
        return value if value > 0 else None
    if isinstance(value, float) and value.is_integer():
        return int(value) if value > 0 else None
    if isinstance(value, str) and value.strip().isdigit():
        number = int(value.strip())
        return number if number > 0 else None
    return None


def _ratio_value(value) -> str | None:
    if not isinstance(value, str):
        return None
    text = value.strip().lower().replace(" ", "")
    if text in {"1:1", "1x1", "1/1", "square", "方图"}:
        return "1x1"
    if text in {"3:4", "3x4", "3/4", "portrait", "竖图"}:
        return "3x4"
    return None


def _media_meta(entry: dict) -> dict:
    width = _positive_int(entry.get("width") or entry.get("w") or entry.get("imageWidth")
                          or entry.get("imgWidth"))
    height = _positive_int(entry.get("height") or entry.get("h") or entry.get("imageHeight")
                           or entry.get("imgHeight"))
    size = entry.get("size")
    if isinstance(size, dict):
        width = width or _positive_int(size.get("width") or size.get("w"))
        height = height or _positive_int(size.get("height") or size.get("h"))
    elif isinstance(size, str):
        match = re.fullmatch(r"\s*(\d+)\s*[xX×*]\s*(\d+)\s*", size)
        if match:
            width = width or _positive_int(match.group(1))
            height = height or _positive_int(match.group(2))
    ratio = None
    ratio_present = False
    for key in ("ratio", "aspectRatio", "imageRatio", "ratioType", "imageRatioType",
                "shape"):
        value = entry.get(key)
        if value not in (None, ""):
            ratio_present = True
            ratio = _ratio_value(value)
            if ratio:
                break
    if ratio is None:
        for key in ("type", "imageType", "displayType"):
            value = entry.get(key)
            ratio = _ratio_value(value)
            if ratio:
                ratio_present = True
                break
    if ratio is None and entry.get("isSquare") is True:
        ratio = "1x1"
    if ratio is None and entry.get("square") is True:
        ratio = "1x1"
    markers = " ".join(
        entry.get(key).lower() for key in ("type", "imageType", "source", "from", "scene", "role")
        if isinstance(entry.get(key), str)
    )
    skip = any(word in markers for word in ("sku", "desc", "detail", "review", "avatar", "logo", "cover"))
    return {
        "width": width, "height": height, "ratio": ratio,
        "ratio_present": ratio_present, "skip": skip,
    }


def _media_url(value, kind: str) -> str | None:
    if not isinstance(value, str) or not value:
        return None
    if any(ch.isspace() or not ch.isprintable() for ch in value):
        return None
    url = "https:" + value if value.startswith("//") else value
    if not url.lower().startswith("https://"):
        return None
    try:
        parts = urlsplit(url)
        host = (parts.hostname or "").lower()
        port = parts.port
    except ValueError:
        return None
    if (parts.scheme.lower() != "https" or parts.username is not None
            or parts.password is not None or port not in (None, 443)):
        return None
    allowed = _VIDEO_HOSTS if kind == "video" else _IMAGE_HOSTS
    if host not in allowed or not parts.path:
        return None
    if any(segment in (".", "..") for segment in parts.path.split("/")):
        return None
    clean = urlunsplit(("https", host, parts.path, "", ""))
    return clean if len(clean) <= _MAX_URL_LENGTH else None


_URL_KEYS = ("url", "imageUrl", "image_url", "image", "imgUrl", "img_url", "img",
             "src", "picUrl", "pic_url", "pic", "mainImage", "main_image",
             "original", "originUrl", "videoUrl", "videoURL", "playUrl",
             "mp4Url", "cloudVideoUrl", "videoSrc")


def _first_url_from_dict(entry: dict) -> str | None:
    for key in _URL_KEYS:
        value = entry.get(key)
        if isinstance(value, str) and value.strip():
            return value
    return None


def _ratio_mapping(value: dict) -> list[tuple[str, object]] | None:
    pairs: list[tuple[str, object]] = []
    other_keys = []
    for key, item in value.items():
        if not isinstance(key, str):
            other_keys.append(key)
            continue
        norm = _norm_key(key)
        if "1x1" in norm or "square" in norm or "1to1" in norm:
            ratio = "1x1"
        elif "3x4" in norm or "3to4" in norm:
            ratio = "3x4"
        else:
            ratio = _ratio_value(key)
        if ratio in {"1x1", "3x4"} and isinstance(item, (list, tuple, dict, str)):
            pairs.append((ratio, item))
        elif key in {"width", "height", "w", "h", "size", "name", "title"}:
            continue
        else:
            other_keys.append(key)
    return pairs if pairs and not other_keys else None


def _iter_media(value, hint: str | None, depth: int = 0):
    if value is None or depth > 5:
        return
    if isinstance(value, str):
        stripped = value.strip()
        if stripped[:1] in "[{":
            try:
                parsed = json.loads(stripped)
            except (ValueError, TypeError, RecursionError):
                parsed = None
            if isinstance(parsed, (list, dict)):
                yield from _iter_media(parsed, hint, depth + 1)
                return
        yield (value, None, hint)
        return
    if isinstance(value, (list, tuple)):
        for entry in value:
            yield from _iter_media(entry, hint, depth + 1)
        return
    if isinstance(value, dict):
        mapping = _ratio_mapping(value)
        if mapping is not None:
            for sub_hint, sub_value in mapping:
                yield from _iter_media(sub_value, sub_hint, depth + 1)
            return
        url = _first_url_from_dict(value)
        if url is not None:
            yield (url, _media_meta(value), hint)
            return
        for key, item in value.items():
            if not isinstance(key, str):
                continue
            kind = _media_field_kind(key)
            if kind is not None and isinstance(item, (list, tuple, dict, str)):
                yield from _iter_media(item, kind if kind != "unknown" else None, depth + 1)
        for key in ("images", "items", "list", "urls", "data", "imageList"):
            if key in value:
                yield from _iter_media(value[key], hint, depth + 1)


def _image_from_value(value, depth: int = 0) -> str | None:
    if depth > 5:
        return None
    if isinstance(value, str):
        return _media_url(value, "image")
    if isinstance(value, (list, tuple)):
        for entry in value:
            candidate = _image_from_value(entry, depth + 1)
            if candidate:
                return candidate
        return None
    if isinstance(value, dict):
        for key in ("url", "imageUrl", "image", "img", "imgUrl", "src", "picUrl", "pic"):
            candidate = _image_from_value(value.get(key), depth + 1)
            if candidate:
                return candidate
    return None


_IMAGE_PROBE_MAX_BYTES = 128 * 1024
_IMAGE_PROBE_TIMEOUT = 2.0
_IMAGE_PROBE_MAX_REDIRECTS = 2
_MAX_IMAGE_PROBES_PER_PARSE = 32


def _image_dimensions(data: bytes) -> tuple[int, int] | None:
    """Read pixel dimensions from the bounded leading bytes of PNG/GIF/JPEG/WebP."""
    if not isinstance(data, (bytes, bytearray)) or len(data) < 10:
        return None
    raw = bytes(data)
    if raw[:8] == b"\x89PNG\r\n\x1a\n":
        if len(raw) < 24 or raw[12:16] != b"IHDR":
            return None
        width = int.from_bytes(raw[16:20], "big")
        height = int.from_bytes(raw[20:24], "big")
        return (width, height) if width > 0 and height > 0 else None
    if raw[:6] in (b"GIF87a", b"GIF89a"):
        width = int.from_bytes(raw[6:8], "little")
        height = int.from_bytes(raw[8:10], "little")
        return (width, height) if width > 0 and height > 0 else None
    if raw[:2] == b"\xff\xd8":
        i = 2
        length = len(raw)
        sof = {0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7,
               0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF}
        while i + 3 < length:
            if raw[i] != 0xFF:
                i += 1
                continue
            while i < length and raw[i] == 0xFF:
                i += 1
            if i >= length:
                break
            marker = raw[i]
            i += 1
            if marker in (0xD8, 0xD9) or 0xD0 <= marker <= 0xD7:
                continue
            if i + 2 > length:
                break
            segment = int.from_bytes(raw[i:i + 2], "big")
            if segment < 2 or i + segment > length:
                break
            if marker in sof:
                if segment < 7:
                    break
                height = int.from_bytes(raw[i + 3:i + 5], "big")
                width = int.from_bytes(raw[i + 5:i + 7], "big")
                return (width, height) if width > 0 and height > 0 else None
            i += segment
        return None
    if raw[:4] == b"RIFF" and raw[8:12] == b"WEBP" and len(raw) >= 20:
        fourcc = raw[12:16]
        chunk_size = int.from_bytes(raw[16:20], "little")
        if chunk_size < 1 or len(raw) < 20 + min(chunk_size, 64):
            return None
        payload = raw[20:]
        if fourcc == b"VP8 ":
            if len(payload) < 10 or payload[3:6] != b"\x9d\x01\x2a":
                return None
            width = int.from_bytes(payload[6:8], "little") & 0x3FFF
            height = int.from_bytes(payload[8:10], "little") & 0x3FFF
            return (width, height) if width > 0 and height > 0 else None
        if fourcc == b"VP8L":
            if len(payload) < 5 or payload[0] != 0x2F:
                return None
            bits = int.from_bytes(payload[1:5], "little")
            width = (bits & 0x3FFF) + 1
            height = ((bits >> 14) & 0x3FFF) + 1
            return (width, height)
        if fourcc == b"VP8X":
            if len(payload) < 10:
                return None
            width = int.from_bytes(payload[4:7], "little") + 1
            height = int.from_bytes(payload[7:10], "little") + 1
            return (width, height)
    return None


def _fetch_image_bytes(url: str) -> bytes | None:
    """Fetch at most the leading image bytes over HTTPS from an allowed CDN.

    No cookies, credentials, or platform API calls; redirects are bounded and
    must stay on the verified image CDN allowlist.  Network errors fail closed
    (``None``) so an unverified image is never classified by assumption.
    """
    current = _media_url(url, "image")
    if current is None:
        return None
    for _ in range(_IMAGE_PROBE_MAX_REDIRECTS + 1):
        parts = urlsplit(current)
        host = parts.hostname
        if not host or host not in _IMAGE_HOSTS:
            return None
        path = parts.path or "/"
        conn = None
        try:
            context = ssl.create_default_context()
            conn = http.client.HTTPSConnection(
                host, port=parts.port or 443, timeout=_IMAGE_PROBE_TIMEOUT, context=context)
            conn.request("GET", path, headers={
                "Range": f"bytes=0-{_IMAGE_PROBE_MAX_BYTES - 1}",
                "Accept": "image/avif,image/webp,image/png,image/jpeg,image/*;q=0.8",
                "Accept-Encoding": "identity",
                "User-Agent": "MiaoCompetitorImageProbe/1.0",
                "Connection": "close",
            })
            response = conn.getresponse()
            if response.status in (301, 302, 303, 307, 308):
                location = response.getheader("Location")
                if not location:
                    return None
                next_url = urljoin(current, location)
                next_clean = _media_url(next_url, "image")
                if next_clean is None or next_clean == current:
                    return None
                current = next_clean
                continue
            if response.status not in (200, 206):
                return None
            data = response.read(_IMAGE_PROBE_MAX_BYTES)
            return data if data else None
        except (OSError, ValueError, ssl.SSLError, http.client.HTTPException):
            return None
        finally:
            if conn is not None:
                try:
                    conn.close()
                except Exception:  # noqa: BLE001 - bounded probe cleanup
                    pass
    return None


_IMAGE_RATIO_CACHE_LOCK = threading.Lock()
_IMAGE_RATIO_CACHE: dict[str, str] = {}
_IMAGE_RATIO_CACHE_MAX = 2048
_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")


def _probe_image_ratio(url: str) -> str | None:
    """Verify an image's ratio from its bounded leading bytes, or return None."""
    clean = _media_url(url, "image")
    if clean is None:
        return None
    dims = _image_dimensions(_fetch_image_bytes(clean) or b"")
    if dims is None:
        return None
    return _ratio_from_dims(dims[0], dims[1])


_REAL_IMAGE_PROBE = _probe_image_ratio


def _cached_image_ratio(url: str, image_probe, probe_cache: dict) -> str | None:
    if url in probe_cache:
        return probe_cache[url]
    # Only the real network probe shares the process-wide cache; an injected
    # probe (for example an offline test double) stays isolated per parse.
    use_global = image_probe is _REAL_IMAGE_PROBE
    if use_global:
        with _IMAGE_RATIO_CACHE_LOCK:
            cached = _IMAGE_RATIO_CACHE.get(url)
        if cached in {"1x1", "3x4"}:
            probe_cache[url] = cached
            return cached
    used = probe_cache.get("\x00probes", 0)
    if used >= _MAX_IMAGE_PROBES_PER_PARSE:
        return None
    probe_cache["\x00probes"] = used + 1
    try:
        ratio = image_probe(url)
    except Exception:  # noqa: BLE001 - unverified fail closed
        ratio = None
    probe_cache[url] = ratio
    if use_global and ratio in {"1x1", "3x4"}:
        with _IMAGE_RATIO_CACHE_LOCK:
            if len(_IMAGE_RATIO_CACHE) >= _IMAGE_RATIO_CACHE_MAX:
                for drop_key in list(_IMAGE_RATIO_CACHE)[: _IMAGE_RATIO_CACHE_MAX // 2]:
                    _IMAGE_RATIO_CACHE.pop(drop_key, None)
            _IMAGE_RATIO_CACHE[url] = ratio
    return ratio


def _extract_main_images(source: dict, *, image_probe=None,
                         probe_cache: dict | None = None) -> tuple[list[str], list[str]]:
    if not isinstance(source, dict):
        return [], []
    if image_probe is None:
        image_probe = _probe_image_ratio
    if probe_cache is None:
        probe_cache = {}
    one = []
    three = []
    seen: set[str] = set()
    for key, value in source.items():
        if not isinstance(key, str):
            continue
        kind = _media_field_kind(key)
        if kind is None:
            continue
        hint = kind if kind != "unknown" else None
        for raw_url, meta, entry_hint in _iter_media(value, hint):
            if not isinstance(raw_url, str):
                continue
            url = _media_url(raw_url, "image")
            if url is None or url in seen:
                continue
            if "~crop" in urlsplit(url).path:
                continue
            ratio = None
            if isinstance(meta, dict):
                if meta.get("skip"):
                    continue
                width, height = meta.get("width"), meta.get("height")
                if isinstance(width, int) and isinstance(height, int) and width > 0 and height > 0:
                    ratio = _ratio_from_dims(width, height)
                    if ratio is None:
                        continue
                elif meta.get("ratio"):
                    ratio = meta["ratio"]
                elif meta.get("ratio_present"):
                    # Explicit but unrecognised ratio metadata: do not guess.
                    continue
            if ratio is None:
                ratio = entry_hint
            if ratio is None:
                ratio = _cached_image_ratio(url, image_probe, probe_cache)
            if ratio not in {"1x1", "3x4"}:
                continue
            seen.add(url)
            (one if ratio == "1x1" else three).append(url)
    return one, three


def _media_item_matches(value: dict, item_id: str | None) -> bool:
    if item_id is None:
        return True
    valid, invalid = _item_id_aliases(value)
    if invalid:
        return False
    if not valid:
        return True
    return all(alias == item_id for alias in valid)


def _video_from_value(value, item_id: str | None = None, depth: int = 0) -> str | None:
    if value is None or depth > 5:
        return None
    if isinstance(value, str):
        return _media_url(value, "video")
    if isinstance(value, (list, tuple)):
        ordered = sorted(value, key=lambda item: 0 if isinstance(item, dict)
                         and (item.get("isMain") is True or item.get("main") is True) else 1)
        for entry in ordered:
            url = _video_from_value(entry, item_id, depth + 1)
            if url:
                return url
        return None
    if isinstance(value, dict):
        if not _media_item_matches(value, item_id):
            return None
        for key in ("videoUrl", "videoURL", "playUrl", "mp4Url", "cloudVideoUrl",
                    "videoSrc", "url", "src", "mainUrl", "fileUrl"):
            url = _media_url(value.get(key), "video")
            if url:
                return url
        for key in ("video", "videos", "videoInfo", "videoVO", "mainVideo", "mainVideos"):
            if key in value:
                url = _video_from_value(value[key], item_id, depth + 1)
                if url:
                    return url
    return None


def _extract_main_video(source: dict, item_id: str | None = None) -> str | None:
    if not isinstance(source, dict):
        return None
    keys = []
    for key, value in source.items():
        if not isinstance(key, str):
            continue
        norm = _norm_key(key)
        if "video" not in norm:
            continue
        if any(word in norm for word in ("sku", "prop", "detail", "desc", "review",
                                         "cover", "poster", "icon", "shop", "seller")):
            continue
        priority = 0 if norm.startswith("mainvideo") else (1 if norm in ("video", "videos") else 2)
        keys.append((priority, key, value))
    for _priority, _key, value in sorted(keys, key=lambda item: item[0]):
        url = _video_from_value(value, item_id)
        if url:
            return url
    return None


def _head_media(detail: dict | None, item_id: str | None) -> dict:
    if not isinstance(detail, dict):
        return {}
    components = detail.get("componentsVO") or detail.get("components")
    if not isinstance(components, dict):
        return {}
    head = components.get("headImageVO") or components.get("headImage")
    if not isinstance(head, dict) or not _media_item_matches(head, item_id):
        return {}
    images = head.get("images")
    return {**head, "images": [
        entry for entry in images
        if not isinstance(entry, dict) or _media_item_matches(entry, item_id)
    ] if isinstance(images, list) else None}


def _head_dimensions(head: dict) -> dict:
    """Reuse explicit dimensions only for identical CDN paths in this response."""
    dimensions = {}
    if not isinstance(head.get("images"), list):
        return dimensions
    for entry in head["images"]:
        if not isinstance(entry, dict):
            continue
        meta = _media_meta(entry)
        url = _media_url(_first_url_from_dict(entry), "image")
        if not url or meta["skip"] or not meta["width"] or not meta["height"]:
            continue
        ratio = _ratio_from_dims(meta["width"], meta["height"])
        if ((meta["ratio_present"] and meta["ratio"] != ratio)
                or (url in dimensions and dimensions[url] != ratio)):
            ratio = None
        dimensions[url] = ratio
    return {url: ratio for url, ratio in dimensions.items() if ratio}


def _fallback_square_image(detail: dict | None, *, image_probe=None,
                           probe_cache: dict | None = None) -> str | None:
    """Verified detail-page official square cover: pcTrade.pcBuyParams.photo_url."""
    if not isinstance(detail, dict):
        return None
    pc_trade = detail.get("pcTrade") or detail.get("pc_trade")
    if not isinstance(pc_trade, dict):
        return None
    params = pc_trade.get("pcBuyParams") or pc_trade.get("pc_buy_params")
    if not isinstance(params, dict):
        return None
    raw = params.get("photo_url") or params.get("photoUrl")
    if not isinstance(raw, str) or not raw.strip():
        return None
    raw = raw.strip()
    if raw.startswith("//"):
        candidate = "https:" + raw
    elif raw.startswith("https://"):
        candidate = raw
    elif raw.startswith("http://"):
        return None
    elif raw.startswith("/"):
        candidate = "https://img.alicdn.com/" + raw.lstrip("/")
    elif raw.startswith("imgextra/"):
        candidate = "https://img.alicdn.com/" + raw
    else:
        candidate = "https://img.alicdn.com/imgextra/" + raw
    url = _media_url(candidate, "image")
    if url is None or "~crop" in urlsplit(url).path:
        return None
    if image_probe is None:
        image_probe = _probe_image_ratio
    if probe_cache is None:
        probe_cache = {}
    return url if _cached_image_ratio(url, image_probe, probe_cache) == "1x1" else None


# ---- SKU / price parsing ----------------------------------------------

def _normalize_price_width(value: str) -> str:
    """Normalize full-width digits/separators without accepting foreign signs."""
    return value.translate(str.maketrans("０１２３４５６７８９．，", "0123456789.,"))


def _money_amount(value) -> Decimal | None:
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        raw = str(value)
    elif isinstance(value, str):
        raw = _canonical_price_number(value)
        if raw is None:
            return None
    else:
        return None
    if not raw:
        return None
    try:
        amount = Decimal(raw)
    except InvalidOperation:
        return None
    if not amount.is_finite() or amount <= 0:
        return None
    return amount / Decimal(100)


def _money_cents(value) -> str | None:
    amount = _money_amount(value)
    if amount is None:
        return None
    return _format_yuan(amount)


_SINGLE_PRICE_RE = re.compile(r"[0-9]+(?:\.[0-9]+)?")
_GROUPED_PRICE_RE = re.compile(r"[0-9]{1,3}(?:,[0-9]{3})+(?:\.[0-9]+)?")


def _canonical_price_number(value: str) -> str | None:
    """Validate a price/number string; only strict thousands grouping is accepted.

    Commas are never stripped unconditionally: ``29,90`` is ambiguous/invalid
    as a decimal or grouped integer and must not turn into ``2990``.
    """
    text = _normalize_price_width(value.strip())
    if _SINGLE_PRICE_RE.fullmatch(text):
        return text
    if _GROUPED_PRICE_RE.fullmatch(text):
        return text.replace(",", "")
    return None


_RANGE_EXTRA_SEPARATORS = frozenset("−~～〜∼至到")
_RANGE_WORD_RE = re.compile(r"(?<![A-Za-z])to(?![A-Za-z])", re.I)
_STARTING_PRICE_RE = re.compile(
    r"起|\b(?:start(?:ing|s|ed)?|from)\b", re.I)


def _range_has_numbers_on_both_sides(text: str, start: int, end: int) -> bool:
    left = text[:start]
    right = text[end:]
    return bool(
        re.search(r"[0-9][^0-9]{0,24}$", left)
        and re.match(r"[^0-9]{0,24}[0-9]", right)
    )


def _price_text_is_inexact(value) -> bool:
    """True when a textual price explicitly describes a starting price or range."""
    if not isinstance(value, str):
        return False
    text = unicodedata.normalize("NFKC", value.strip())
    if not text:
        return False
    if _STARTING_PRICE_RE.search(text):
        return True
    # Include every Unicode Dash Punctuation character (Pd), plus the common
    # non-Pd minus/tilde range marks and the Chinese range words 至/到.
    for index, char in enumerate(text):
        if (char in _RANGE_EXTRA_SEPARATORS
                or unicodedata.category(char) == "Pd"):
            if _range_has_numbers_on_both_sides(text, index, index + 1):
                return True
    for match in _RANGE_WORD_RE.finditer(text):
        if _range_has_numbers_on_both_sides(text, match.start(), match.end()):
            return True
    if (any(token in text for token in ("区间", "价位区间", "范围"))
            or re.search(r"\brange\b", text, re.I)):
        return True
    return False


_CNY_PREFIX_RE = re.compile(r"^(?:[¥￥]|元|RMB|CNY|人民币)\s*", re.I)
_CNY_SUFFIX_RE = re.compile(r"\s*(?:[¥￥]|元|RMB|CNY|人民币)$", re.I)


def _parse_price_amount(value) -> Decimal | None:
    if not isinstance(value, str):
        return None
    text = _normalize_price_width(value.strip())
    if not text:
        return None
    if _price_text_is_inexact(text):
        return None
    prefix = _CNY_PREFIX_RE.match(text)
    if prefix:
        text = text[prefix.end():]
    suffix = _CNY_SUFFIX_RE.search(text)
    if suffix:
        text = text[:suffix.start()]
    text = text.strip()
    number = _canonical_price_number(text)
    if number is None:
        return None
    try:
        amount = Decimal(number)
    except InvalidOperation:
        return None
    if not amount.is_finite() or amount <= 0:
        return None
    return amount


def _parse_price_text(value) -> str | None:
    amount = _parse_price_amount(value)
    if amount is None:
        return None
    return _format_yuan(amount)


def _format_yuan(amount: Decimal) -> str | None:
    try:
        yuan = amount.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    except InvalidOperation:
        return None
    if not yuan.is_finite() or yuan <= 0:
        return None
    return format(yuan, "f")


_CNY_TOKENS = frozenset({"¥", "￥", "元", "rmb", "cny", "人民币"})
_CURRENCY_NESTED_KEYS = frozenset({
    "code", "currencycode", "currency", "symbol", "currencysymbol",
    "name", "currencyname", "unit", "currencyunit", "priceunit",
    "pricecurrency", "pricecurrencycode", "id", "iso", "isocode",
    "label", "text", "title", "value",
})
_FOREIGN_CURRENCY_SYMBOL_RE = re.compile(r"[$€£₤₩₽₹฿₫₱₺₴₦₪¢]")
_FOREIGN_CURRENCY_CODE_RE = re.compile(
    r"(?<![A-Za-z])(?:USDT|USD|EURO?|JPY|GBP|HKD|TWD|CNH|AUD|CAD|SGD|"
    r"NZD|KRW|RUB|INR|THB|VND|PHP|TRY|UAH|IDR|MYR|CHF|SEK|NOK|DKK|"
    r"PLN|MXN|BRL|ZAR|AED|SAR|ILS|CZK|HUF|RON|BGN|HRK|ISK|KZT|NGN|"
    r"EGP|PKR|BDT|LKR|ARS|CLP|COP|PEN|QAR|KWD|BHD|OMR|JOD|TND|MAD|"
    r"DZD|KES|GHS|ETB|TZS|UGX|ZMW|BWP|MUR|NAD|MZN|AOA|XOF|XAF|MMK|"
    r"KHR|LAK|MNT|NPR|AFN|IQD|IRR|SYP|YER|SDG|LBP|JMD|TTD|DOP|GTQ|"
    r"HNL|NIO|CRC|PAB|BOB|PYG|VES|UYU|XCD|BBD|BSD|BZD|GYD|SRD|HTG|"
    r"CUP|BMD|KYD|FJD|PGK|WST|TOP|VUV|SBD|MOP|BND)(?![A-Za-z])",
    re.I,
)
_FOREIGN_CURRENCY_WORD_RE = re.compile(
    r"美元|美金|欧元|英镑|日元|日圆|港币|港元|新台币|台币|韩元|韩币|"
    r"卢布|卢比|泰铢|越南盾|菲律宾比索|比索|印尼盾|林吉特|澳元|加元|"
    r"新加坡元|瑞士法郎|法郎|里拉|兰特|迪拉姆|里亚尔|谢克尔|兹罗提|"
    r"克朗|福林|列伊|雷亚尔|坚戈|第纳尔|円"
)
_DESCRIPTION_FIELD_NAMES = frozenset({
    "desc", "description", "desctext", "descriptiontext", "subdesc",
    "title", "titletext", "subtitle", "subtitletext", "subtitle2",
    "label", "labeltext", "subtext",
    "note", "notetext", "tip", "tiptext", "tag", "tagtext",
    "remark", "remarktext", "message", "messagetext", "memo", "memotext",
    "text", "textvalue", "price", "saleprice",
})
_DESCRIPTION_SUFFIXES = (
    "desc", "description", "title", "subtitle", "label", "text",
    "note", "tip", "tag", "remark", "message", "memo",
)
_DESCRIPTION_TOKENS = (
    "desc", "title", "label", "text", "note", "tip", "tag", "remark",
    "subtitle", "message", "name", "memo", "range", "interval",
)


def _normalize_metadata_key(key) -> str:
    if not isinstance(key, str):
        return ""
    return re.sub(r"[^a-z0-9]", "", key.lower())


def _currency_metadata_key(key) -> bool:
    normalized = _normalize_metadata_key(key)
    if not normalized:
        return False
    if normalized in {
            "currency", "currencycode", "currencysymbol", "currencyname",
            "currencyunit", "pricecurrency", "pricecurrencycode",
            "priceunit", "unit", "unitname", "symbol", "pricesymbol",
            "unitsymbol"}:
        return True
    if normalized.startswith("currency") and not normalized.endswith("color"):
        return True
    if normalized.startswith("pricecurrency"):
        return True
    if normalized.startswith("priceunit"):
        return True
    return False


def _currency_token_allowed(value) -> bool:
    if value is None:
        return True
    if isinstance(value, str):
        text = unicodedata.normalize("NFKC", value.strip())
        if not text:
            return True
        return text.casefold() in _CNY_TOKENS
    if isinstance(value, dict):
        if not value:
            return False
        for key, item in value.items():
            normalized = _normalize_metadata_key(key)
            if (normalized not in _CURRENCY_NESTED_KEYS
                    and not _currency_metadata_key(key)):
                return False
            if not _currency_token_allowed(item):
                return False
        return True
    if isinstance(value, (list, tuple)):
        return bool(value) and all(
            _currency_token_allowed(item) for item in value)
    return False


def _currency_metadata_allowed(obj: dict) -> bool:
    if not isinstance(obj, dict):
        return True
    for key, value in obj.items():
        if _currency_metadata_key(key):
            if not _currency_token_allowed(value):
                return False
    return True


def _explicit_currency_metadata_allowed(obj) -> bool:
    return _currency_metadata_allowed(obj)


def _price_description_key(key) -> bool:
    normalized = _normalize_metadata_key(key)
    if not normalized:
        return False
    if normalized in _DESCRIPTION_FIELD_NAMES:
        return True
    if normalized == "context":
        return False
    if normalized.endswith(_DESCRIPTION_SUFFIXES):
        return True
    if normalized.startswith((
            "desc", "title", "subtitle", "label", "note", "tip",
            "tag", "remark", "message", "memo")):
        return True
    if normalized.startswith(("price", "saleprice")):
        return any(token in normalized for token in _DESCRIPTION_TOKENS)
    if ("price" in normalized
            and normalized.endswith(("label", "desc", "title", "text"))):
        return True
    return False


def _price_text_has_foreign_currency(value) -> bool:
    if not isinstance(value, str):
        return False
    text = unicodedata.normalize("NFKC", value)
    return bool(
        _FOREIGN_CURRENCY_SYMBOL_RE.search(text)
        or _FOREIGN_CURRENCY_CODE_RE.search(text)
        or _FOREIGN_CURRENCY_WORD_RE.search(text)
    )


def _price_description_value_unsafe(value) -> bool:
    if isinstance(value, str):
        return (_price_text_has_foreign_currency(value)
                or _price_text_is_inexact(value))
    if isinstance(value, dict):
        if not _currency_metadata_allowed(value):
            return True
        for key, item in value.items():
            if _currency_metadata_key(key):
                if not _currency_token_allowed(item):
                    return True
                continue
            if _price_description_value_unsafe(item):
                return True
        return False
    if isinstance(value, (list, tuple)):
        return any(
            _price_description_value_unsafe(item) for item in value)
    return False


def _price_metadata_allowed(obj, *, scope: bool = False) -> bool:
    if not isinstance(obj, dict):
        return True
    for key, value in obj.items():
        normalized = _normalize_metadata_key(key)
        if _currency_metadata_key(key):
            if not _currency_token_allowed(value):
                return False
            continue
        if normalized and not _is_range_ui_key(normalized):
            if _start_price_key(normalized):
                if _start_price_value_unsafe(value):
                    return False
                continue
            if _range_bound_key(normalized):
                strict = not (
                    scope and _range_bound_key_is_generic(normalized))
                if _range_bound_value_unsafe(value, strict=strict):
                    return False
                continue
            if _range_key(normalized):
                strict = not (scope and _range_key_is_generic(normalized))
                if _range_field_value_unsafe(value, strict=strict):
                    return False
                continue
        if _price_description_key(key):
            if (normalized in {"price", "saleprice"}
                    and isinstance(value, (dict, list, tuple))):
                continue
            if _price_description_value_unsafe(value):
                return False
    return True


def _price_money_present(value) -> bool:
    if value is None:
        return False
    if isinstance(value, str) and not value.strip():
        return False
    return True


def _zero_price_sentinel(value) -> bool:
    if isinstance(value, bool):
        return False
    if isinstance(value, (int, float)):
        return value == 0
    if isinstance(value, str):
        number = _canonical_price_number(value.strip())
        if number is None:
            return False
        try:
            return Decimal(number) == 0
        except InvalidOperation:
            return False
    return False


_RANGE_PLACEHOLDER_TOKENS = frozenset({
    "", "false", "0", "no", "n", "off", "none", "null", "nil",
    "undefined", "n/a", "na", "nan", "否", "无", "空", "暂无", "未知",
    "待定", "-", "--", "—", "–",
})
_RANGE_TRUE_TOKENS = frozenset({
    "true", "1", "yes", "y", "on", "是", "有", "真", "区间", "范围",
})
_RANGE_CONTAINER_NAMES = frozenset({
    "range", "ranges", "pricerange", "priceranges",
    "priceinterval", "priceintervals", "interval", "intervals",
    "rangevalue", "rangevalues", "rangeinfo", "rangedata", "rangeobject",
    "pricerangevalue", "pricerangevalues", "pricerangeinfo",
    "pricerangedata", "pricerangeobject",
    "rangetext", "rangedesc", "rangedescription", "rangetitle",
    "rangelabel", "rangenote", "rangetip", "rangemessage", "rangememo",
    "pricerangetext", "pricerangedesc", "pricerangedescription",
    "pricerangetitle", "pricerangelabel", "pricerangenote",
    "pricerangetip", "pricerangemessage", "pricerangememo",
    "priceintervalvalue", "priceintervaltext", "priceintervalinfo",
    "priceintervaldata", "priceintervalobject",
})
_RANGE_METADATA_SUFFIXES = frozenset({
    "text", "desc", "description", "title", "label", "note", "tip",
    "message", "memo", "value", "info", "data", "object",
})
_RANGE_BOOL_SUFFIXES = (
    "flag", "enabled", "active", "applied", "boolean", "bool",
    "status", "indicator", "on", "off",
)
_RANGE_BOUND_WORDS = (
    "min", "max", "low", "high", "lower", "upper", "from", "to",
    "start", "end", "begin", "finish", "minimum", "maximum", "first", "last",
    "bound", "limit", "floor", "ceiling",
)
_RANGE_BOUND_EXACT = frozenset({
    "min", "max", "low", "high", "lower", "upper", "from", "to",
    "start", "end", "begin", "finish", "minimum", "maximum",
    "first", "last", "value", "amount",
    "lowerbound", "upperbound", "lowbound", "highbound",
    "minbound", "maxbound", "lowerlimit", "upperlimit",
    "minlimit", "maxlimit", "pricebound", "pricelimit",
    "pricefloor", "priceceiling", "floorprice", "ceilingprice",
    "minval", "maxval", "lowervalue", "uppervalue",
    "minvalue", "maxvalue", "valuemin", "valuemax",
    "minamount", "maxamount", "amountmin", "amountmax",
    "minmoney", "maxmoney", "moneymin", "moneymax",
    "minprice", "maxprice", "pricemin", "pricemax",
    "lowprice", "highprice", "pricelow", "pricehigh",
    "lowerprice", "upperprice", "pricelower", "priceupper",
    "fromprice", "toprice", "pricefrom", "priceto",
    "startprice", "endprice", "beginprice", "finishprice",
    "pricestart", "priceend", "pricebegin", "pricefinish",
    "rangemin", "rangemax", "minrange", "maxrange",
    "rangelow", "rangehigh", "rangelower", "rangeupper",
    "rangefrom", "rangeto", "rangebegin", "rangeend",
    "rangestart", "rangefinish",
})
_RANGE_BOUND_GENERIC = frozenset({
    "min", "max", "low", "high", "lower", "upper", "from", "to",
    "start", "end", "begin", "finish", "minimum", "maximum",
    "first", "last", "value", "amount",
    "lowerbound", "upperbound", "lowbound", "highbound",
    "minbound", "maxbound", "lowerlimit", "upperlimit",
    "minlimit", "maxlimit", "minval", "maxval",
    "lowervalue", "uppervalue",
    "minvalue", "maxvalue", "valuemin", "valuemax",
    "minamount", "maxamount", "amountmin", "amountmax",
})
_START_PRICE_PREFIXES = (
    "startprice", "pricestart", "startingprice", "pricestarting",
    "beginprice", "pricebegin", "initialprice", "priceinitial",
    "firstprice", "pricefirst", "fromprice", "pricefrom",
    "startamount", "amountstart", "startvalue", "valuestart",
)
_RANGE_UI_SUFFIXES = (
    "color", "colour", "style", "css", "class", "url", "uri", "icon",
    "image", "img", "background", "bg", "width", "height", "font",
    "border", "shadow", "opacity", "animation", "transition",
)


def _is_range_ui_key(normalized: str) -> bool:
    if not normalized:
        return True
    if "color" in normalized or "colour" in normalized:
        return True
    return normalized.endswith(_RANGE_UI_SUFFIXES)


def _range_text_zero(value: str) -> bool:
    text = unicodedata.normalize("NFKC", value.strip())
    if not text:
        return True
    if _zero_price_sentinel(text):
        return True
    raw = re.sub(
        r"^(?:¥|￥|RMB|CNY|人民币)\s*", "", text, flags=re.IGNORECASE)
    raw = re.sub(
        r"\s*(?:元|RMB|CNY|人民币)$", "", raw, flags=re.IGNORECASE)
    raw = raw.strip()
    return bool(raw) and _zero_price_sentinel(raw)


def _range_placeholder(value) -> bool:
    if value is None:
        return True
    if isinstance(value, bool):
        return not value
    if isinstance(value, (int, float)):
        return value == 0
    if isinstance(value, str):
        text = unicodedata.normalize("NFKC", value.strip()).casefold()
        if text in _RANGE_PLACEHOLDER_TOKENS:
            return True
        return _range_text_zero(value)
    if isinstance(value, (dict, list, tuple)):
        return len(value) == 0
    return False


def _start_price_key(normalized: str) -> bool:
    if not normalized or _is_range_ui_key(normalized):
        return False
    return any(
        normalized.startswith(prefix) for prefix in _START_PRICE_PREFIXES)


def _range_bound_key(normalized: str) -> bool:
    if not normalized or _is_range_ui_key(normalized):
        return False
    if normalized in _RANGE_BOUND_EXACT:
        return True
    if not any(token in normalized for token in (
            "price", "range", "amount", "money", "value", "cost",
            "fee", "yuan", "rmb", "cny", "cent", "bound", "limit",
            "floor", "ceiling")):
        return False
    return any(
        normalized.startswith(word) or normalized.endswith(word)
        for word in _RANGE_BOUND_WORDS)


def _range_bound_key_is_generic(normalized: str) -> bool:
    return normalized in _RANGE_BOUND_GENERIC


def _range_key(normalized: str) -> bool:
    if not normalized or _is_range_ui_key(normalized):
        return False
    if normalized in _RANGE_CONTAINER_NAMES:
        return True
    if "range" not in normalized:
        return False
    if normalized.startswith(("is", "has", "in")):
        return True
    if normalized.endswith(_RANGE_BOOL_SUFFIXES):
        return True
    if "isrange" in normalized or "hasrange" in normalized:
        return True
    for prefix in ("pricerange", "range", "priceinterval"):
        if normalized.startswith(prefix):
            suffix = normalized[len(prefix):]
            if suffix in _RANGE_METADATA_SUFFIXES:
                return True
    return False


def _range_key_is_generic(normalized: str) -> bool:
    return normalized in {"range", "ranges", "interval", "intervals"}


def _range_nested_value_unsafe(value) -> bool:
    if _range_placeholder(value):
        return False
    if isinstance(value, bool):
        return True
    if isinstance(value, (int, float)):
        return True
    if isinstance(value, str):
        text = unicodedata.normalize("NFKC", value.strip())
        folded = text.casefold()
        if folded in _RANGE_TRUE_TOKENS:
            return True
        if (_price_text_has_foreign_currency(text)
                or _price_text_is_inexact(text)):
            return True
        return _parse_price_amount(text) is not None
    if isinstance(value, dict):
        return _range_object_unsafe(value, strict=False)
    if isinstance(value, (list, tuple)):
        return any(_range_nested_value_unsafe(item) for item in value)
    return False


def _range_bound_value_unsafe(value, *, strict: bool = True) -> bool:
    if _range_placeholder(value):
        return False
    if isinstance(value, dict):
        if strict:
            if _range_object_unsafe(value, strict=True):
                return True
            return any(
                _range_bound_value_unsafe(item, strict=True)
                for item in value.values())
        return _range_object_unsafe(value, strict=False)
    if isinstance(value, (list, tuple)):
        if strict:
            return any(
                _range_bound_value_unsafe(item, strict=True)
                for item in value)
        return any(_range_nested_value_unsafe(item) for item in value)
    if strict:
        return True
    return _range_nested_value_unsafe(value)


def _range_field_value_unsafe(value, *, strict: bool = True) -> bool:
    if _range_placeholder(value):
        return False
    if isinstance(value, dict):
        return _range_object_unsafe(value, strict=strict)
    if isinstance(value, (list, tuple)):
        if strict:
            return any(
                _range_bound_value_unsafe(item, strict=True)
                for item in value)
        return any(_range_nested_value_unsafe(item) for item in value)
    if strict:
        return True
    return _range_nested_value_unsafe(value)


def _start_price_value_unsafe(value) -> bool:
    if _range_placeholder(value):
        return False
    if isinstance(value, dict):
        if _range_object_unsafe(value, strict=True):
            return True
        return any(not _range_placeholder(item) for item in value.values())
    if isinstance(value, (list, tuple)):
        return any(not _range_placeholder(item) for item in value)
    return True


def _range_object_unsafe(value, *, strict: bool = True) -> bool:
    if isinstance(value, dict):
        if not value:
            return False
        for key, item in value.items():
            normalized = _normalize_metadata_key(key)
            if not normalized or _is_range_ui_key(normalized):
                continue
            if (normalized in {
                    "enabled", "active", "applied", "flag", "boolean",
                    "bool", "status", "indicator"}
                    or _range_key(normalized)):
                if _range_field_value_unsafe(item, strict=strict):
                    return True
                continue
            if _start_price_key(normalized):
                if _start_price_value_unsafe(item):
                    return True
                continue
            if _range_bound_key(normalized):
                if _range_bound_value_unsafe(item, strict=strict):
                    return True
                continue
            if normalized in {
                    "value", "amount", "price", "pricetext", "pricemoney",
                    "pricevalue", "amountvalue"}:
                if _range_bound_value_unsafe(item, strict=strict):
                    return True
                continue
            if _currency_metadata_key(key):
                if not _currency_token_allowed(item):
                    return True
                continue
            if _price_description_key(key):
                if _price_description_value_unsafe(item):
                    return True
                continue
            if _range_nested_value_unsafe(item):
                return True
        return False
    if isinstance(value, (list, tuple)):
        if strict:
            return any(
                _range_bound_value_unsafe(item, strict=True)
                for item in value)
        return any(_range_nested_value_unsafe(item) for item in value)
    return _range_bound_value_unsafe(value, strict=strict)


def _price_pair(obj) -> tuple[str | None, str | None]:
    if not isinstance(obj, dict):
        return None, None
    if not _price_metadata_allowed(obj):
        return None, None
    text_amount = None
    raw_text = obj.get("priceText")
    text_present = raw_text is not None and not (
        isinstance(raw_text, str) and not raw_text.strip())
    if text_present:
        if not isinstance(raw_text, str):
            return None, None
        text_amount = _parse_price_amount(raw_text)
        if text_amount is None:
            # An explicit but malformed/range textual price is not silently
            # overridden by priceMoney (e.g. "29,90" must not become 2990).
            return None, None
    label = _label_text(obj.get("priceTitle"))
    raw_money = obj.get("priceMoney")
    money_amount = None
    if _price_money_present(raw_money):
        money_amount = _money_amount(raw_money)
        if money_amount is None:
            if not _zero_price_sentinel(raw_money):
                return None, None
    if text_amount is not None and money_amount is not None:
        if text_amount != money_amount:
            return None, None
        return _format_yuan(text_amount), label
    if text_amount is not None:
        return _format_yuan(text_amount), label
    if money_amount is not None:
        return _format_yuan(money_amount), label
    return None, label


def _prop_list(value) -> list:
    container = _container(value, (list, dict))
    if isinstance(container, list):
        return container
    if isinstance(container, dict):
        out = []
        for key, entry in container.items():
            if isinstance(entry, dict):
                item = dict(entry)
                item.setdefault("pid", key)
                out.append(item)
        return out
    return []


def _value_list(value) -> list:
    container = _container(value, (list, dict))
    if isinstance(container, list):
        return container
    if isinstance(container, dict):
        out = []
        for key, entry in container.items():
            if isinstance(entry, dict):
                item = dict(entry)
                item.setdefault("vid", key)
                out.append(item)
        return out
    return []


def _sku_list(value) -> list:
    container = _container(value, (list, dict))
    if isinstance(container, list):
        return container
    if isinstance(container, dict):
        out = []
        for key, entry in container.items():
            if isinstance(entry, dict):
                item = dict(entry)
                item.setdefault("skuId", key)
                out.append(item)
        return out
    return []


def _parse_props(sku_base: dict) -> dict:
    info: dict = {}
    for prop in _prop_list(sku_base.get("props")):
        if not isinstance(prop, dict):
            continue
        pid = _id_text(prop.get("pid") or prop.get("propId") or prop.get("id"))
        prop_name = _label_text(prop.get("name") or prop.get("propName") or prop.get("title"))
        for index, value in enumerate(_value_list(prop.get("values") or prop.get("valueList")
                                                 or prop.get("vals"))):
            if not isinstance(value, dict):
                continue
            vid = _id_text(value.get("vid") or value.get("valueId") or value.get("id"))
            if pid is None or vid is None:
                continue
            name = _label_text(value.get("name") or value.get("valueName") or value.get("text"))
            image = None
            for key in ("image", "imageUrl", "img", "imgUrl", "picUrl", "pic"):
                image = _image_from_value(value.get(key))
                if image:
                    break
            info[(pid, vid)] = {
                "prop_name": prop_name, "name": name, "image": image,
                "pid": pid, "vid": vid, "index": index,
            }
    return info


def _prop_path_tokens(value) -> list[str]:
    if isinstance(value, str):
        text = value.strip()
        if not text:
            return []
        if ";" in text or "；" in text:
            return [part.strip() for part in re.split(r"[;；]", text) if part.strip()]
        if "," in text:
            return [part.strip() for part in text.split(",") if part.strip()]
        return [text]
    if isinstance(value, (list, tuple)):
        out = []
        for entry in value:
            if isinstance(entry, str) and entry.strip():
                out.append(entry.strip())
            elif isinstance(entry, dict):
                pid = _id_text(entry.get("pid") or entry.get("propId"))
                vid = _id_text(entry.get("vid") or entry.get("valueId"))
                if pid and vid:
                    out.append(f"{pid}:{vid}")
        return out
    return []


def _sku_name(tokens: list[str], props_info: dict, sku: dict, sku_id: str) -> str:
    labels = []
    for token in tokens:
        if ":" in token:
            pid, vid = token.split(":", 1)
        else:
            pid, vid = "", token
        pid, vid = pid.strip(), vid.strip()
        entry = props_info.get((pid, vid))
        if entry:
            label = entry.get("name") or entry.get("prop_name") or vid
        else:
            label = vid or token
        if label:
            labels.append(label)
    if not labels:
        explicit = _label_text(sku.get("name") or sku.get("skuName") or sku.get("title"))
        if explicit:
            labels.append(explicit)
    return " ".join(labels) if labels else sku_id


def _sku_image(tokens: list[str], props_info: dict, sku: dict) -> str | None:
    for key in ("skuImages", "sku_images", "skuImage", "skuImageUrl",
                "image", "imageUrl", "picUrl", "img"):
        image = _image_from_value(sku.get(key))
        if image:
            return image
    for token in tokens:
        if ":" in token:
            pid, vid = token.split(":", 1)
        else:
            pid, vid = "", token
        entry = props_info.get((pid.strip(), vid.strip()))
        if entry and entry.get("image"):
            return entry["image"]
    return None


def _sku_price_metadata_allowed(info: dict) -> bool:
    # In skuCore.sku2info[id], an integer limit alongside stock is a
    # purchase cap. Keep all bounds inside price/subPrice strict.
    if (re.fullmatch(r"[0-9]+", str(info.get("quantity")))
            and re.fullmatch(r"[0-9]+", str(info.get("limit")))):
        info = {k: v for k, v in info.items() if k != "limit"}
    return _price_metadata_allowed(info, scope=True)


def _parse_skus(detail: dict) -> tuple[list[dict], set[str]]:
    skus: list[dict] = []
    missing: set[str] = set()
    sku_base = _container(detail.get("skuBase"), dict) or {}
    props_info = _parse_props(sku_base)
    sku_core = _container(detail.get("skuCore"), dict) or {}
    sku2info = _container(sku_core.get("sku2info") or detail.get("sku2info"), dict) or {}
    detail_metadata_ok = (
        _currency_metadata_allowed(detail)
        and _currency_metadata_allowed(detail.get("item"))
        and _price_metadata_allowed(sku2info, scope=True)
        and _price_metadata_allowed(sku_core, scope=True))
    seen: set[str] = set()
    for raw_sku in _sku_list(sku_base.get("skus") or sku_base.get("skuList")):
        if not isinstance(raw_sku, dict):
            continue
        sku_id = _id_text(raw_sku.get("skuId") or raw_sku.get("skuIdStr") or raw_sku.get("id"))
        if sku_id is None or sku_id in seen:
            continue
        seen.add(sku_id)
        tokens = _prop_path_tokens(raw_sku.get("propPath") or raw_sku.get("prop_path")
                                   or raw_sku.get("props"))
        name = _sku_name(tokens, props_info, raw_sku, sku_id)
        image = _sku_image(tokens, props_info, raw_sku)
        price = price_label = sale_price = sale_price_label = None
        info = None
        if sku_id != "0":
            info = sku2info.get(sku_id)
            if info is None:
                info = sku2info.get(int(sku_id)) if sku_id.isdigit() else None
        if isinstance(info, dict):
            if detail_metadata_ok and _sku_price_metadata_allowed(info):
                price, price_label = _price_pair(info.get("price"))
                sale_price, sale_price_label = _price_pair(
                    info.get("subPrice") if info.get("subPrice") is not None else info.get("sub_price"))
        if image is None:
            missing.add("sku_image_url")
        if price is None:
            missing.add("sku_price")
        if sale_price is None:
            missing.add("sku_sale_price")
        skus.append({
            "sku_id": sku_id,
            "name": name,
            "image_url": image,
            "price": price,
            "price_label": price_label,
            "sale_price": sale_price,
            "sale_price_label": sale_price_label,
        })
    return skus, missing


# ---- result assembly / failure classification -------------------------

_ID_ALIASES = ("itemId", "itemIdStr", "auctionNumId")


def _item_id_aliases(node: dict) -> tuple[list[str], bool]:
    """Validate every non-empty item-ID alias with the same ID rule.

    Returns ``(valid_ids, has_invalid_alias)``. Empty/None aliases are absent;
    a non-empty value that fails ``_id_text`` makes the whole node invalid.
    """
    if not isinstance(node, dict):
        return [], False
    valid: list[str] = []
    invalid = False
    for key in _ID_ALIASES:
        if key not in node:
            continue
        value = node.get(key)
        if value is None or (isinstance(value, str) and value == ""):
            continue
        alias = _id_text(value)
        if alias is None:
            invalid = True
        else:
            valid.append(alias)
    return valid, invalid


def _item_id_in(node: dict) -> str | None:
    valid, _invalid = _item_id_aliases(node)
    return valid[0] if valid else None


def _detail_evidence(node: dict) -> int:
    """Cheap structural evidence that a node is a product detail object."""
    score = 0
    item = node.get("item")
    if isinstance(item, dict) and item:
        item_anchored = (
            _item_id_in(item) is not None
            or any(isinstance(key, str) and _media_field_kind(key) is not None
                   for key in item)
            or any(isinstance(key, str) and "video" in _norm_key(key)
                   for key in item)
        )
        if item_anchored:
            score += 4
    for key in ("skuBase", "skuCore"):
        value = node.get(key)
        if isinstance(value, dict) and value:
            score += 5
    sku2info = node.get("sku2info")
    if isinstance(sku2info, dict) and sku2info:
        score += 2
    pc_trade = node.get("pcTrade")
    if isinstance(pc_trade, dict) and pc_trade:
        score += 1
    for key in node:
        if isinstance(key, str) and _media_field_kind(key) is not None:
            score += 1
            break
    for key in node:
        if not isinstance(key, str):
            continue
        norm = _norm_key(key)
        if "video" in norm and not any(
                word in norm for word in ("sku", "prop", "detail", "desc", "review",
                                          "cover", "poster", "icon", "shop", "seller",
                                          "videoid", "dimension", "duration")):
            score += 1
            break
    # A bare title is never product evidence; a title attached to this object's
    # own target item id is a weak but anchored item-like signal.
    if _item_id_in(node) is not None and any(k in node for k in ("title", "itemTitle")):
        score += 1
    return score


def _find_detail(payloads: list, item_id: str) -> dict | None:
    """Pick one product detail object explicitly anchored to *item_id*.

    Recommendation/similar-item objects (with another item ID or no ID at all)
    are never accepted as the target, even when they carry more fields than
    the target's own title-only item object.
    """
    best = None
    best_key = None
    saw_mismatch = False
    for payload in payloads:
        for depth, node in _iter_dicts(payload):
            base = _detail_evidence(node)
            if base <= 0:
                continue
            ids, invalid = _node_item_ids(node)
            if not ids and not invalid:
                continue
            if item_id not in ids:
                saw_mismatch = True
                continue
            if invalid or any(value != item_id for value in ids):
                raise CompetitorSourceError("source_conflict")
            key = (base, -depth)
            if best_key is None or key > best_key:
                best, best_key = node, key
    if best is None and saw_mismatch:
        raise CompetitorSourceError("source_conflict")
    return best


def _node_item_ids(node: dict) -> tuple[list[str], bool]:
    """All item-ID aliases on a detail parent and its own direct item child."""
    if not isinstance(node, dict):
        return [], False
    ids: list[str] = []
    invalid = False
    parts = [node]
    item = node.get("item")
    if isinstance(item, dict) and item is not node:
        parts.append(item)
    for part in parts:
        valid, bad = _item_id_aliases(part)
        ids.extend(valid)
        invalid = invalid or bad
    return ids, invalid


def _find_item(detail: dict | None, item_id: str) -> dict | None:
    """Return only the chosen detail object's own item subtree (no global search)."""
    if not isinstance(detail, dict):
        return None
    item = detail.get("item")
    if isinstance(item, dict):
        return item
    if _item_id_in(detail) == item_id or any(
            key in detail for key in ("title", "itemTitle", "itemId", "itemIdStr",
                                      "auctionNumId", "images", "mainImages",
                                      "images1x1", "squareImages", "videos", "video")):
        return detail
    return None


def _validate_item_id(item: dict | None, detail: dict | None, item_id: str) -> None:
    ids: list[str] = []
    invalid = False
    seen: set[int] = set()
    for node in (item, detail):
        if not isinstance(node, dict):
            continue
        for part in (node, node.get("item")):
            if not isinstance(part, dict) or id(part) in seen:
                continue
            seen.add(id(part))
            valid, bad = _item_id_aliases(part)
            ids.extend(valid)
            invalid = invalid or bad
    if invalid or any(value != item_id for value in ids):
        raise CompetitorSourceError("source_conflict")
    if item_id not in ids:
        raise CompetitorSourceError("parse_failed")


_CATEGORY_ID_KEYS = ("categoryId", "catId", "cateId", "leafCatId", "leafCategory", "category_id")
_NESTED_LEAF_CATEGORY_KEYS = ("leafCategory", "leafCatId")
_CATEGORY_ID_RE = re.compile(r"[0-9]{1,20}")


def _category_id_text(value) -> str | None:
    """Return a clean ASCII positive category ID string, or ``None``."""
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, int):
        text = str(value)
    elif isinstance(value, str):
        text = value.strip()
    else:
        return None
    if not _CATEGORY_ID_RE.fullmatch(text):
        return None
    if int(text) <= 0:
        return None
    return text


def _find_nested_leaf_category_id(root, *, max_depth: int = 4) -> str | None:
    """Search known safe nested SSR containers for explicit leaf-category keys.

    Never searches generic ``categoryId`` keys so service/warranty sub-objects
    (e.g. ``services.allServices[].categoryId``) are never mistaken for the
    product's own leaf category.
    """
    if not isinstance(root, dict):
        return None
    stack: list[tuple[dict, int]] = [(root, 0)]
    seen: set[int] = {id(root)}
    while stack:
        node, depth = stack.pop()
        for key in _NESTED_LEAF_CATEGORY_KEYS:
            if key in node:
                category_id = _category_id_text(node.get(key))
                if category_id is not None:
                    return category_id
        if depth >= max_depth:
            continue
        for value in node.values():
            if isinstance(value, dict) and id(value) not in seen:
                seen.add(id(value))
                stack.append((value, depth + 1))
    return None


def _extract_category_id(item, detail) -> str | None:
    """Extract the leaf Taobao/Tmall category ID from item/detail JSON nodes."""
    nodes = []
    seen = set()
    for root in (item, detail):
        if not isinstance(root, dict) or id(root) in seen:
            continue
        seen.add(id(root))
        nodes.append(root)
        nested = root.get("item")
        if isinstance(nested, dict) and id(nested) not in seen:
            seen.add(id(nested))
            nodes.append(nested)
    for node in nodes:
        for key in _CATEGORY_ID_KEYS:
            if key not in node:
                continue
            category_id = _category_id_text(node.get(key))
            if category_id is not None:
                return category_id
    # Tmall SSR places the item leaf category inside componentsVO
    # (e.g. componentsVO.xsRedPacketParamVO.xsRedPocketParams.leafCategory).
    for root in (detail, item):
        if not isinstance(root, dict):
            continue
        components_vo = root.get("componentsVO")
        if isinstance(components_vo, dict):
            xs_vo = components_vo.get("xsRedPacketParamVO")
            if isinstance(xs_vo, dict):
                xs_params = xs_vo.get("xsRedPocketParams")
                if isinstance(xs_params, dict):
                    category_id = _category_id_text(xs_params.get("leafCategory"))
                    if category_id is not None:
                        return category_id
            category_id = _find_nested_leaf_category_id(components_vo, max_depth=3)
            if category_id is not None:
                return category_id
    return None


def _extract_shop_info(item: dict | None, detail: dict | None) -> tuple[str, str]:
    """Extract seller shop name and verified Alibaba CDN shop icon URL from SSR payload."""
    sources: list[dict] = []
    seen: set[int] = set()
    for root in (detail, item):
        if not isinstance(root, dict):
            continue
        for key in ("seller", "shop"):
            node = root.get(key)
            if isinstance(node, dict) and id(node) not in seen:
                seen.add(id(node))
                sources.append(node)
        if id(root) not in seen:
            seen.add(id(root))
            sources.append(root)
    shop_name = ""
    shop_icon = ""
    for node in sources:
        if not shop_name:
            for key in ("shopName", "shopTitle", "sellerNick", "shop_name", "shop_title"):
                candidate = _label_text(node.get(key), limit=120)
                if candidate:
                    shop_name = candidate
                    break
        if not shop_icon:
            for key in ("shopIcon", "shopLogo", "shop_icon", "shop_logo"):
                candidate = _media_url(node.get(key), "image")
                if candidate:
                    shop_icon = candidate
                    break
        if shop_name and shop_icon:
            break
    return shop_name, shop_icon


def _build_result(item: dict | None, detail: dict | None, item_id: str, *,
                  image_probe=None, coverage=None,
                  known_image_ratios: dict[str, str] | None = None) -> dict:
    _validate_item_id(item, detail, item_id)
    head = _head_media(detail, item_id)
    probe_cache = _head_dimensions(head)
    if isinstance(known_image_ratios, dict):
        for raw_u, ratio in known_image_ratios.items():
            if ratio in {"1x1", "3x4"} and isinstance(raw_u, str):
                clean_u = _media_url(raw_u, "image")
                if clean_u and clean_u not in probe_cache:
                    probe_cache[clean_u] = ratio
    title = None
    if isinstance(item, dict):
        title = _label_text(item.get("title") or item.get("itemTitle"), limit=500)
    if title is None and isinstance(detail, dict) and detail is not item:
        title = _label_text(detail.get("title") or detail.get("itemTitle"), limit=500)
    one, three = _extract_main_images(
        item if isinstance(item, dict) else detail,
        image_probe=image_probe, probe_cache=probe_cache)
    if not one and not three and isinstance(detail, dict) and detail is not item:
        one, three = _extract_main_images(
            detail, image_probe=image_probe, probe_cache=probe_cache)
    if isinstance(detail, dict) and detail is not item and (not one or not three):
        head_one, head_three = _extract_main_images(
            {"images": head.get("images")},
            image_probe=image_probe, probe_cache=probe_cache)
        if not one:
            one = head_one
        if not three:
            three = head_three
    if not one:
        square = _fallback_square_image(
            detail if isinstance(detail, dict) else None,
            image_probe=image_probe, probe_cache=probe_cache)
        if square:
            one = [square]
    video = _extract_main_video(item if isinstance(item, dict) else detail, item_id)
    if video is None and isinstance(detail, dict) and detail is not item:
        video = _extract_main_video(detail, item_id)
    if video is None and isinstance(detail, dict):
        video = _video_from_value(head.get("videos") or head.get("video"), item_id)
    skus, sku_missing = _parse_skus(detail if isinstance(detail, dict) else {})
    if coverage is not None:
        # Count the selected detail only. Never log page content, URLs or identity.
        raw = item or {}
        source = detail or {}
        core = _container(source.get("skuCore"), dict) or {}
        prices = _container(core.get("sku2info") or source.get("sku2info"), dict) or {}
        coverage.update(
            item_images=len(raw["images"]) if isinstance(raw.get("images"), list) else None,
            head_images=len(head["images"]) if isinstance(head.get("images"), list) else None,
            video_field=any(bool(node.get(key)) for node in (raw, source, head)
                            for key in ("videos", "video", "mainVideo", "videoUrl")),
            sub_prices=sum(isinstance(v, dict) and bool(v.get("subPrice"))
                           for k, v in prices.items() if k != "0"),
            image_probes=probe_cache.get("\x00probes", 0),
            unresolved_probes=sum(value is None for value in probe_cache.values()),
            portraits=len(three), squares=len(one), video=bool(video), skus=len(skus),
            prices=sum(bool(s.get("price")) for s in skus),
            sale_prices=sum(bool(s.get("sale_price")) for s in skus),
            sku_images=sum(bool(s.get("image_url")) for s in skus))
    missing = []
    if not title:
        missing.append("title")
    if not one:
        missing.append("main_images_1x1")
    if not three:
        missing.append("main_images_3x4")
    if video is None:
        missing.append("main_video_url")
    if not skus:
        missing.append("skus")
    for token in ("sku_image_url", "sku_price", "sku_sale_price"):
        if token in sku_missing:
            missing.append(token)
    shop_name, shop_icon = _extract_shop_info(item, detail)
    return {
        "title": title or "",
        "shop_name": shop_name,
        "shop_icon": shop_icon,
        "main_images_1x1": one,
        "main_images_3x4": three,
        "main_video_url": video,
        "skus": skus,
        "category_id": _extract_category_id(item, detail),
        "missing": missing,
    }


def _page_title(html: str) -> str:
    match = re.search(r"<title[^>]*>(.*?)</title\s*>", html, re.I | re.S)
    if not match:
        return ""
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", match.group(1))).strip()


_HIDDEN_STYLE_RE = re.compile(
    r"(?:display\s*:\s*none|visibility\s*:\s*hidden|"
    r"opacity\s*:\s*0(?:\.0+)?\s*(?:;|$))",
    re.I,
)
_HIDDEN_CLASSES = frozenset({"hidden", "d-none", "is-hidden", "hide"})
_VOID_HTML_TAGS = frozenset({
    "area", "base", "br", "col", "embed", "hr", "img", "input", "link",
    "meta", "param", "source", "track", "wbr",
})


def _is_hidden_element(tag: str, attrs) -> bool:
    if tag in ("script", "style", "noscript", "template"):
        return True
    attr_map = {str(key).lower(): value for key, value in attrs}
    if "hidden" in attr_map:
        return True
    aria = attr_map.get("aria-hidden")
    if aria is not None and str(aria).strip().lower() in ("true", "1", "yes"):
        return True
    if (tag == "input"
            and str(attr_map.get("type") or "").strip().lower() == "hidden"):
        return True
    style = attr_map.get("style")
    if style and _HIDDEN_STYLE_RE.search(str(style)):
        return True
    classes = set(str(attr_map.get("class") or "").lower().split())
    if classes & _HIDDEN_CLASSES:
        return True
    return False


class _VisibleMarkupFilter(HTMLParser):
    """Drop hidden subtrees (and hidden inputs) from visible markup."""

    def __init__(self):
        super().__init__(convert_charrefs=False)
        self.parts: list[str] = []
        self.stack: list[tuple[str, bool]] = []
        self.hidden_depth = 0

    def _start(self, tag, attrs, raw, self_closing):
        hidden = _is_hidden_element(tag, attrs)
        if hidden:
            self.hidden_depth += 1
        if self.hidden_depth == 0:
            self.parts.append(raw)
        if self_closing or tag in _VOID_HTML_TAGS:
            if hidden:
                self.hidden_depth -= 1
            return
        self.stack.append((tag, hidden))

    def handle_starttag(self, tag, attrs):
        raw = self.get_starttag_text() or ("<" + tag + ">")
        self._start(tag, attrs, raw, False)

    def handle_startendtag(self, tag, attrs):
        raw = self.get_starttag_text() or ("<" + tag + "/>")
        self._start(tag, attrs, raw, True)

    def handle_endtag(self, tag):
        idx = None
        for index in range(len(self.stack) - 1, -1, -1):
            if self.stack[index][0] == tag:
                idx = index
                break
        if idx is None:
            if self.hidden_depth == 0:
                self.parts.append("</" + tag + ">")
            return
        for open_tag, hidden in reversed(self.stack[idx:]):
            if hidden:
                self.hidden_depth -= 1
            elif self.hidden_depth == 0:
                self.parts.append("</" + open_tag + ">")
        del self.stack[idx:]

    def handle_data(self, data):
        if self.hidden_depth == 0:
            self.parts.append(data)

    def handle_entityref(self, name):
        if self.hidden_depth == 0:
            self.parts.append("&" + name + ";")

    def handle_charref(self, name):
        if self.hidden_depth == 0:
            self.parts.append("&#" + name + ";")

    def handle_decl(self, decl):
        if self.hidden_depth == 0:
            self.parts.append("<!" + decl + ">")

    def handle_pi(self, data):
        if self.hidden_depth == 0:
            self.parts.append("<?" + data + ">")

    def handle_comment(self, data):
        return

    def handle_unknown_decl(self, data):
        return

    def result(self) -> str:
        return "".join(self.parts)


def _visible_html(html: str) -> str:
    """Visible markup outside scripts/styles/comments and hidden elements.

    Product detail JSON lives in scripts; words such as ``punish`` or
    ``nc-container`` there are detail copy/JS strings, not a visible block.
    Elements hidden via ``hidden``, ``aria-hidden``, ``type=hidden``, inline
    ``display:none``/``visibility:hidden`` or common hidden classes are also
    excluded so a dormant challenge template cannot override real product
    evidence.
    """
    text = re.sub(
        r"<(script|style|noscript|template)\b[^>]*>.*?</\1\s*>",
        " ", html, flags=re.I | re.S)
    text = re.sub(r"<!--.*?-->", " ", text, flags=re.S)
    parser = _VisibleMarkupFilter()
    try:
        parser.feed(text)
        parser.close()
        return parser.result()
    except Exception:
        return text


def _visible_text(markup: str, *, include_title: bool = True) -> str:
    if not include_title:
        markup = re.sub(r"<head\b[^>]*>.*?</head\s*>", " ", markup, flags=re.I | re.S)
        markup = re.sub(r"<title\b[^>]*>.*?</title\s*>", " ", markup, flags=re.I | re.S)
    text = re.sub(r"<[^>]+>", " ", markup)
    text = html_lib.unescape(text)
    return re.sub(r"\s+", " ", text).strip()


_EXPLICIT_RISK_RE = re.compile(
    r"(?:nc[-_](?:container|scale|wrapper)|nc_1_(?:wrapper|n1z)|"
    r"_____tmd_____|rgv587_flag|"
    r'"action"\s*:\s*"deny"|'
    r"baxia[-_]dialog|J_MIDDLEWARE_FRAME_WIDGET|"
    r"(?:/punish(?:[?/:]|$)|punish:resource:))",
    re.I,
)


_CHALLENGE_PROMPT_RE = re.compile(
    r"(?:安全验证|滑动验证|人机验证|行为验证|验证中心|访问受限|访问被拒绝|"
    r"请完成(?:安全|人机|滑动|行为)?验证|"
    r"请(?:输入|填写)(?:图片|图形|短信|动态)?验证码"
    r"(?![^。；;.!?！？]{0,12}(?:查询|查真伪|辨真伪|验真伪|防伪|刮开|涂层))|"
    r"请进行验证|请点击(?:按钮)?(?:开始)?验证|拖动滑块|滑动滑块|验证失败|"
    r"系统检测到[^。；;]{0,30}(?:异常|风险|频繁)|"
    r"(?:请求|操作|访问)被拦截|当前访问受限|"
    r"拒绝访问|(?:访问|操作|请求)过于频繁|访问频繁|"
    r"captcha|are you a robot|verify (?:you are|that you are) (?:human|not a robot)|"
    r"unusual traffic|robot check)",
    re.I,
)


_GENERIC_CHALLENGE_EXACT_RE = re.compile(
    r"(?:请输入|请填写)?(?:图片|图形|短信|动态)?验证码",
    re.I,
)

_TAG_ATTR_SCAN_RE = re.compile(
    r"<([a-zA-Z][\w:-]*)((?:\"[^\"]*\"|'[^']*'|[^'\">])*)>", re.S)
_ATTR_ITEM_RE = re.compile(
    r"""([^\s=/>\"']+)(?:\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s"'=<>`]+)))?""",
    re.S,
)
_CAPTCHA_FIELD_ATTR_RE = re.compile(
    r"(?:captcha|验证码|checkcode|check_code|verifycode|verify_code|"
    r"verification[_-]?code|vcode)",
    re.I,
)
_CAPTCHA_TEXT_RE = re.compile(
    r"(?:验证码|captcha|图形码|校验码|verify\s*code|verification\s*code)",
    re.I,
)
_PLATFORM_CONTAINER_ATTR_RE = re.compile(
    r"(?:nc[-_](?:container|scale|wrapper)|nc_1_(?:wrapper|n1z)|"
    r"baxia|captcha|challenge|_____tmd_____|rgv587_flag|punish)",
    re.I,
)
_PLATFORM_FORM_ATTR_RE = re.compile(
    r"(?:punish|captcha|challenge|security|safecenter)", re.I)
_VERIFY_FORM_ATTR_RE = re.compile(r"(?:verify|verification|validate)", re.I)
_CHALLENGE_ACTION_RE = re.compile(
    r"(?:提交|验证|校验|确认|继续|下一步|完成|开始|登录|确定|点击)", re.I)
_PRODUCT_ACTION_RE = re.compile(
    r"(?:查询|查真伪|辨真伪|验真伪|防伪|搜索|购买|加入|结算|下单|订单|"
    r"购物车|支付|付款|收藏|分享|领券|查看|详情)",
    re.I,
)
_ANTI_COUNTERFEIT_RE = re.compile(
    r"(?:防伪|真伪|刮开|涂层|防伪码|正品|查真|辨真|验真)")
_CHALLENGE_LABEL_BEFORE_INPUT_RE = re.compile(
    r"<(?:label|span|div|p|strong|b)\b[^>]*>"
    r"[^<]{0,100}(?:验证码|captcha|图形码|校验码)[^<]{0,100}"
    r"(?:</(?:label|span|div|p|strong|b)>\s*)?$",
    re.I | re.S,
)
_VISIBLE_FORM_RE = re.compile(
    r"<form\b([^>]*)>(.*?)</form\s*>", re.I | re.S)
_VISIBLE_BUTTON_RE = re.compile(
    r"<button\b([^>]*)>(.*?)</button\s*>", re.I | re.S)


def _tag_attrs(attr_text: str) -> dict[str, str]:
    attrs: dict[str, str] = {}
    for match in _ATTR_ITEM_RE.finditer(attr_text or ""):
        name = match.group(1).lower()
        value = next((item for item in match.groups()[1:] if item is not None), "")
        attrs[name] = html_lib.unescape(value)
    return attrs


def _iter_visible_tags(markup: str):
    for match in _TAG_ATTR_SCAN_RE.finditer(markup):
        tag = match.group(1).lower()
        attrs = _tag_attrs(match.group(2))
        yield tag, attrs, match.start(), match.end()


def _is_text_input(tag: str, attrs: dict[str, str]) -> bool:
    if tag not in ("input", "textarea", "select"):
        return False
    if tag == "input":
        input_type = (attrs.get("type") or "text").strip().lower()
        if input_type in (
                "hidden", "submit", "button", "reset", "image",
                "checkbox", "radio", "file"):
            return False
    return True


def _is_captcha_input(tag: str, attrs: dict[str, str]) -> bool:
    if not _is_text_input(tag, attrs):
        return False
    strong = (attrs.get("name") or "") + " " + (attrs.get("id") or "")
    if _CAPTCHA_FIELD_ATTR_RE.search(strong):
        return True
    weak = " ".join(
        attrs.get(key) or ""
        for key in ("placeholder", "aria-label", "title"))
    return bool(_CAPTCHA_TEXT_RE.search(weak))


def _is_strong_captcha_input(tag: str, attrs: dict[str, str]) -> bool:
    if not _is_text_input(tag, attrs):
        return False
    strong = (attrs.get("name") or "") + " " + (attrs.get("id") or "")
    return bool(_CAPTCHA_FIELD_ATTR_RE.search(strong))


def _button_label(attrs: dict[str, str], inner: str = "") -> str:
    values = [
        inner,
        attrs.get("value") or "",
        attrs.get("aria-label") or "",
        attrs.get("title") or "",
        attrs.get("alt") or "",
    ]
    return _visible_text(" ".join(values), include_title=False)


def _is_challenge_button(attrs: dict[str, str], inner: str = "") -> bool:
    label = _button_label(attrs, inner)
    if not label or _PRODUCT_ACTION_RE.search(label):
        return False
    return bool(_CHALLENGE_ACTION_RE.search(label))


def _has_challenge_button(markup: str) -> bool:
    for match in _VISIBLE_BUTTON_RE.finditer(markup):
        attrs = _tag_attrs(match.group(1))
        inner = _visible_text(match.group(2), include_title=False)
        if _is_challenge_button(attrs, inner):
            return True
    for tag, attrs, _start, _end in _iter_visible_tags(markup):
        if tag != "input":
            continue
        input_type = (attrs.get("type") or "text").strip().lower()
        if input_type in ("submit", "button", "image"):
            if _is_challenge_button(attrs):
                return True
    return False


def _has_strong_captcha_input(markup: str) -> bool:
    for tag, attrs, _start, _end in _iter_visible_tags(markup):
        if _is_strong_captcha_input(tag, attrs):
            return True
    return False


def _is_platform_tag(tag: str, attrs: dict[str, str]) -> bool:
    if tag not in (
            "form", "div", "section", "iframe", "span", "p", "button", "a"):
        return False
    values = " ".join(
        attrs.get(key) or ""
        for key in ("id", "class", "name", "action", "src"))
    if _PLATFORM_CONTAINER_ATTR_RE.search(values):
        return True
    if tag == "iframe" and re.search(
            r"(?:punish|captcha)", attrs.get("src") or "", re.I):
        return True
    if "data-captcha" in attrs or "data-challenge" in attrs:
        return True
    return False


def _form_is_challenge(attrs: dict[str, str], body: str, markup: str) -> bool:
    form_meta = " ".join(
        attrs.get(key) or ""
        for key in ("action", "id", "class", "name"))
    anti_label = bool(re.search(
        r"<(?:label|span|strong|b)\b[^>]*>[^<]*"
        r"(?:防伪|真伪|刮开|涂层|正品)[^<]*"
        r"(?:验证码|captcha|图形码|校验码)[^<]*</",
        body, re.I | re.S))
    if not anti_label:
        for tag, tag_attrs, _start, _end in _iter_visible_tags(body):
            if not _is_text_input(tag, tag_attrs):
                continue
            weak = " ".join(
                tag_attrs.get(key) or ""
                for key in ("placeholder", "aria-label", "title"))
            if _ANTI_COUNTERFEIT_RE.search(weak):
                anti_label = True
                break
    anti = anti_label or bool(_ANTI_COUNTERFEIT_RE.search(form_meta))
    platform = bool(_PLATFORM_FORM_ATTR_RE.search(form_meta))
    if platform:
        return True
    if _VERIFY_FORM_ATTR_RE.search(form_meta) and not anti:
        return True
    if not platform:
        for tag, tag_attrs, _start, _end in _iter_visible_tags(body):
            if tag in ("input", "textarea", "select"):
                continue
            if _is_platform_tag(tag, tag_attrs):
                platform = True
                break

    inputs = [
        (tag, tag_attrs)
        for tag, tag_attrs, _start, _end in _iter_visible_tags(body)
        if _is_text_input(tag, tag_attrs)
    ]
    if not inputs:
        return False
    strong_input = any(
        _is_strong_captcha_input(tag, tag_attrs)
        for tag, tag_attrs in inputs
    )
    weak_input = any(
        _is_captcha_input(tag, tag_attrs)
        for tag, tag_attrs in inputs
    )
    label_captcha = bool(re.search(
        r"<(?:label|span|div|p|strong|b)\b[^>]*>[^<]*"
        r"(?:验证码|captcha)[^<]*(?:</(?:label|span|div|p|strong|b)>\s*)?"
        r"<input\b",
        body, re.I | re.S))
    if not (strong_input or weak_input or label_captcha):
        return False
    if strong_input:
        if anti and not platform:
            return False
        return True
    if not _has_challenge_button(body):
        return False
    if anti and not platform:
        return False
    return True


def _outside_form_challenge(markup: str) -> bool:
    if not markup.strip():
        return False
    for tag, attrs, start, end in _iter_visible_tags(markup):
        if not _is_text_input(tag, attrs):
            continue
        strong_input = _is_strong_captcha_input(tag, attrs)
        weak_input = _is_captcha_input(tag, attrs)
        before = markup[max(0, start - 180):start]
        label_match = _CHALLENGE_LABEL_BEFORE_INPUT_RE.search(before)
        labelled = bool(label_match)
        if not strong_input and not weak_input and not labelled:
            continue
        local_start = (
            start - len(before) + label_match.start()
            if label_match is not None else start)
        after = markup[end:end + 800]
        button_match = re.search(
            r"<button\b([^>]*)>(.*?)</button\s*>", after, re.I | re.S)
        button_found = False
        button_end = end
        if button_match:
            button_attrs = _tag_attrs(button_match.group(1))
            button_inner = _visible_text(
                button_match.group(2), include_title=False)
            button_found = _is_challenge_button(button_attrs, button_inner)
            if button_found:
                button_end = end + button_match.end()
        if not button_found:
            for submit_match in re.finditer(
                    r"<input\b([^>]*)>", after, re.I | re.S):
                submit_attrs = _tag_attrs(submit_match.group(1))
                input_type = (submit_attrs.get("type") or "").strip().lower()
                if input_type in ("submit", "button", "image") and \
                        _is_challenge_button(submit_attrs):
                    button_found = True
                    button_end = end + submit_match.end()
                    break
        if not button_found and not strong_input:
            continue
        local = markup[
            max(0, local_start):min(len(markup), button_end + 80)]
        anti_attrs = " ".join(
            attrs.get(key) or ""
            for key in ("placeholder", "aria-label", "title", "name", "id"))
        if (_ANTI_COUNTERFEIT_RE.search(
                _visible_text(local, include_title=False))
                or _ANTI_COUNTERFEIT_RE.search(anti_attrs)):
            continue
        return True
    return False


def _has_visible_challenge_ui(visible_markup: str) -> bool:
    if _EXPLICIT_RISK_RE.search(visible_markup):
        return True
    for tag, attrs, _start, _end in _iter_visible_tags(visible_markup):
        if _is_platform_tag(tag, attrs):
            return True
    for match in _VISIBLE_FORM_RE.finditer(visible_markup):
        attrs = _tag_attrs(match.group(1))
        if _form_is_challenge(attrs, match.group(2), match.group(0)):
            return True
    outside = _VISIBLE_FORM_RE.sub(" ", visible_markup)
    return _outside_form_challenge(outside)


def _has_visible_captcha_form(visible_markup: str) -> bool:
    return _has_visible_challenge_ui(visible_markup)


def _meta_refresh_failure(markup: str) -> str | None:
    for match in re.finditer(r"<meta\b([^>]*)>", markup, re.I | re.S):
        attrs = _tag_attrs(match.group(1))
        if (attrs.get("http-equiv") or "").strip().lower() != "refresh":
            continue
        content = attrs.get("content") or ""
        url_match = re.search(
            r"url\s*=\s*['\"]?([^'\"\s;>]+)", content, re.I)
        if not url_match:
            continue
        target = url_match.group(1).strip()
        if target.startswith("//"):
            target = "https:" + target
        try:
            parts = urlsplit(urljoin("https://item.taobao.com/", target))
        except ValueError:
            continue
        host = (parts.hostname or "").lower()
        path = parts.path or ""
        if re.search(r"(?:^|\.)(?:login\w*|passport|havanalogin)\.", host, re.I):
            return "login"
        if re.search(
                r"(?:captcha|punish|verify|challenge|security|safecenter|"
                r"_____tmd_____)",
                host + "/" + path, re.I):
            return "risk"
    return None


_FALLBACK_RISK_RE = re.compile(
    r"(?:安全验证|滑动验证|人机验证|验证中心|访问受限|拦截|"
    r"\bpunish\b|nc[-_]container|nc_scale|_____tmd_____|rgv587_flag)",
    re.I,
)


def _classify_failure_page(html: str, *, whole_page: bool = False) -> str | None:
    title = _page_title(html)
    visible_markup = _visible_html(html)
    visible = visible_markup.lower()
    body_text = _visible_text(visible_markup, include_title=False)
    refresh_failure = _meta_refresh_failure(visible_markup)
    if refresh_failure:
        return refresh_failure
    if re.search(r"(登录|请登录|账号登录|淘宝登录|天猫登录)", title) or (
        re.search(
            r"login\.(taobao|tmall)\.com|passport\.(taobao|alibaba)\.com",
            visible)
        and re.search(
            r"(fm-login|login-form|login\.jhtml|name=[\"']?login)", visible)
    ):
        return "login"
    # Inline formatting can split the access notice across several text nodes.
    # Match its full wording, never the short heading alone in product copy.
    compact = re.sub(r"\s+", "", body_text)
    if ("系统检测到当前访问存在异常" in compact
            or ("访问异常提示" in compact and "恢复正常访问方式后" in compact
                and "商品详情页将在一段时间后自动恢复" in compact)):
        return "risk"
    # Explicit structured challenge/risk nodes always win, including beside
    # residual product detail scripts.
    if _EXPLICIT_RISK_RE.search(visible_markup):
        return "risk"
    if _has_visible_captcha_form(visible_markup):
        return "risk"
    # Whole-page challenge prompts (title or body), but not ordinary product
    # vocabulary such as "正版防伪验证码" or "请完成实名认证后购买".
    if (_CHALLENGE_PROMPT_RE.search(title)
            or _CHALLENGE_PROMPT_RE.search(body_text)
            or _GENERIC_CHALLENGE_EXACT_RE.fullmatch(title.strip())
            or _GENERIC_CHALLENGE_EXACT_RE.fullmatch(body_text)):
        return "risk"
    if whole_page and _FALLBACK_RISK_RE.search(visible_markup):
        return "risk"
    if (re.search(r"(没有权限|无权访问|权限不足|禁止访问|access denied|forbidden)", title, re.I)
            or re.search(r"(没有权限|无权访问|权限不足|禁止访问|access denied|forbidden)", visible, re.I)):
        return "permission_denied"
    if re.search(r"(商品不存在|宝贝不存在|已下架|已删除|页面不存在|找不到商品|item not found|page not found)",
                 title, re.I):
        return "not_found"
    return None


_SOFT_DEGRADE_RE = re.compile(
    r"(?:系统检测到当前访问存在异常|恢复正常访问方式后.{0,20}自动恢复|访问异常提示)",
    re.S,
)


def _has_soft_degrade_banner(detail: dict | None) -> bool:
    """Detect Tmall/Taobao soft-degradation banner embedded in SSR JSON payloads.

    When Tmall serves a soft-degraded 200 page, it strips video, sale_price, and
    truncates gallery images from 5 to 3 while embedding the '访问异常提示' banner
    inside the SSR JSON (outside item title/SKU text).
    """
    if not isinstance(detail, dict):
        return False
    # Inspect top-level SSR sections excluding product title/skuBase copy so a
    # seller's own title text can never trigger a false positive.
    for key, val in detail.items():
        if key in ("item", "skuBase", "props", "rate"):
            continue
        try:
            blob = json.dumps(val, ensure_ascii=False)
        except Exception:
            continue
        if _SOFT_DEGRADE_RE.search(blob):
            return True
    return False


def _parse_page_parts(html: str, item_id: str, *, image_probe=None, coverage=None,
                      known_image_ratios: dict[str, str] | None = None) -> tuple[dict, dict | None, dict | None]:
    # Explicit visible login/verification/rejection markers win over any
    # residual product script payload; ordinary product copy is checked only
    # if no valid product evidence is found.
    page_failure = _classify_failure_page(html)
    if page_failure:
        raise CompetitorSourceError(page_failure)
    payloads = _extract_payloads(html)
    detail = _find_detail(payloads, item_id)
    if _has_soft_degrade_banner(detail):
        raise CompetitorSourceError("risk", risk_stage="degraded")
    item = _find_item(detail, item_id)
    has_evidence = bool(item is not None or detail is not None)
    if not has_evidence:
        code = _classify_failure_page(html, whole_page=True)
        if code:
            raise CompetitorSourceError(code)
        raise CompetitorSourceError("parse_failed")
    result = _build_result(
        item, detail, item_id, image_probe=image_probe, coverage=coverage,
        known_image_ratios=known_image_ratios,
    )
    return result, detail, item


def _parse_page(html: str, item_id: str, *, image_probe=None) -> dict:
    result, _detail, _item = _parse_page_parts(html, item_id, image_probe=image_probe)
    return result


# ---- 0.10.4 rendered-page enrichment ---------------------------------

_PAGE_VERSION_RE = re.compile(r"[0-9]{1,5}(?:\.[0-9]{1,5}){2,3}")
_PAGE_PRICE_RE = re.compile(r"[0-9]{1,9}(?:\.[0-9]{1,2})?")
_SHOP_TAOBAO_HOST_RE = re.compile(r"shop[0-9]{1,20}\.taobao\.com")
_SHOP_TMALL_HOST_RE = re.compile(
    r"(?!detail\.|login\.|www\.|list\.|s\.|uland\.|passport\.)"
    r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.tmall\.com")
_IMAGE_OPTIMIZER_SUFFIX_RE = re.compile(
    r"\.(?:jpe?g|png|gif|webp)(?:_(?:(?:sum|m|b|\d+x\d+)(?:xz|xc)?|c[xy]\d+i\d+|co0|[qQ]\d+|g|s\d+)"
    r"+(?:\.jpg)?(?:_\.webp)?|_\.webp)$", re.I)
_SHOP_CDN_HOST_RE = re.compile(
    r"(?:img\d*|gd\d*|gw\d*|cbu01)\.alicdn\.com", re.I)
_SHOP_IMAGE_PATH_RE = re.compile(r"/[A-Za-z0-9._~!$&'()*+,;=:@%/+-]+")
_PAGE_CONTROL_RE = re.compile(r"[\s\u0000-\u001f\u007f]")


def _bridge_version_parts(bridge) -> tuple[int, ...] | None:
    version = getattr(bridge, "version", None)
    if not isinstance(version, str) or not _PAGE_VERSION_RE.fullmatch(version):
        return None
    return tuple(int(part) for part in version.split(".")[:3])


def _description_url(item: dict | None, item_id: str) -> str | None:
    raw = item.get("pcADescUrl") if isinstance(item, dict) else None
    if not isinstance(raw, str) or len(raw) > 1024 or _PAGE_CONTROL_RE.search(raw):
        return None
    url = "https:" + raw if raw.startswith("//") else raw
    try:
        parts = urlsplit(url)
    except ValueError:
        return None
    if (parts.scheme != "https" or parts.netloc != "market.m.taobao.com" or parts.fragment
            or parts.path != "/app/detail-project/desc/index.html"):
        return None
    params = parse_qs(parts.query, keep_blank_values=True)
    fields = {"id": re.escape(item_id), "descVersion": r"\d{1,4}(?:\.\d{1,4})?",
              "type": r"\d{1,2}",
              "f": r"(?:desc/[a-zA-Z0-9_-]{1,128}|icoss![a-zA-Z0-9_-]{1,64}![a-zA-Z0-9_-]{1,64})",
              "sellerType": r"[A-Z]{1,2}"}
    if set(params) != fields.keys() or any(
        len(params[key]) != 1 or not re.fullmatch(pattern, params[key][0], flags=re.ASCII)
        for key, pattern in fields.items()
    ):
        return None
    return url


def _desc_url_v6_fallback(desc_url: str) -> str | None:
    """Return a ``descVersion=6.0`` variant of a verified Taobao desc URL, or ``None``."""
    if not isinstance(desc_url, str) or "descVersion=" not in desc_url:
        return None
    updated = re.sub(r"([?&])descVersion=[^&]+", r"\g<1>descVersion=6.0", desc_url, count=1)
    return updated if updated != desc_url else None


def _description_image_url(raw) -> str | None:
    url = _media_url(raw, "image")
    if url and re.fullmatch(r"/imgextra/i\d+/\d+/[A-Za-z0-9_!.-]+\.(?:jpe?g|png|gif|webp|avif)",
                            urlsplit(url).path, re.IGNORECASE):
        return url
    return None


def _download_description_images(urls, *, clock=time.monotonic,
                                 known_hashes: dict[str, str] | None = None) -> list[dict] | None:
    if not isinstance(urls, list) or not 1 <= len(urls) <= 80:
        return None
    clean_urls = [_description_image_url(url) for url in urls]
    if any(url is None for url in clean_urls):
        return None
    reusable: dict[str, str] = {}
    if isinstance(known_hashes, dict):
        for raw_u, h in known_hashes.items():
            if isinstance(h, str) and _SHA256_RE.fullmatch(h):
                cu = _description_image_url(raw_u)
                if cu:
                    reusable[cu] = h
    deadline = clock() + 30
    remaining = 64 * 1024 * 1024
    context = ssl.create_default_context()
    hashes = {}
    for url in dict.fromkeys(clean_urls):
        check_cancel()
        if url in reusable:
            hashes[url] = reusable[url]
            continue
        parts = urlsplit(url)
        timeout = min(5.0, deadline - clock())
        if timeout <= 0:
            return None
        conn = http.client.HTTPSConnection(parts.hostname, timeout=timeout, context=context)
        try:
            conn.request("GET", parts.path, headers={"Accept": "image/*", "Accept-Encoding": "identity"})
            response = conn.getresponse()
            media_type = (response.getheader("Content-Type") or "").split(";", 1)[0].strip().lower()
            if (response.status != 200 or media_type not in {"image/jpeg", "image/png", "image/gif", "image/webp", "image/avif"}
                    or response.getheader("Content-Encoding", "identity") != "identity"):
                return None
            size = 0
            digest = hashlib.sha256()
            while True:
                check_cancel()
                if clock() >= deadline:
                    return None
                chunk = response.read1(65536)
                if not chunk:
                    break
                size += len(chunk)
                remaining -= len(chunk)
                if size > 8 * 1024 * 1024 or remaining < 0:
                    return None
                digest.update(chunk)
            length = response.getheader("Content-Length")
            if not size or (length is not None and int(length) != size):
                return None
            hashes[url] = digest.hexdigest()
        except (OSError, ValueError, http.client.HTTPException):
            return None
        finally:
            conn.close()
    return [{"url": url, "sha256": hashes[url]} for url in clean_urls]


def _bridge_supports_competitor_page(bridge) -> bool:
    """True only when this bridge handshake explicitly reported >= 0.10.4."""
    parts = _bridge_version_parts(bridge)
    return parts is not None and parts >= COMPETITOR_PAGE_MIN_VERSION


def _bridge_supports_competitor_page_session(bridge) -> bool:
    """True only when this bridge handshake explicitly reported >= 0.10.5."""
    parts = _bridge_version_parts(bridge)
    return parts is not None and parts >= COMPETITOR_PAGE_SESSION_MIN_VERSION


def _bridge_supports_competitor_page_html(bridge) -> bool:
    """True only when this bridge handshake explicitly reported >= 0.10.5."""
    parts = _bridge_version_parts(bridge)
    return parts is not None and parts >= COMPETITOR_PAGE_HTML_MIN_VERSION


def _bridge_supports_competitor_page_mi_id(bridge) -> bool:
    """True only when this bridge handshake explicitly reported >= 0.10.10."""
    parts = _bridge_version_parts(bridge)
    return parts is not None and parts >= COMPETITOR_MI_ID_MIN_VERSION


def _bridge_supports_mi_id_refresh(bridge) -> bool:
    """True only when this bridge handshake explicitly reported >= 0.10.11."""
    parts = _bridge_version_parts(bridge)
    return parts is not None and parts >= COMPETITOR_MI_ID_REFRESH_MIN_VERSION


def _bridge_supports_competitor_sku_sweep(bridge) -> bool:
    """True only when this bridge handshake explicitly reported >= 0.10.12."""
    parts = _bridge_version_parts(bridge)
    return parts is not None and parts >= COMPETITOR_SKU_SWEEP_MIN_VERSION


def extract_mi_id(raw_url: str) -> str | None:
    """Return a valid ``mi_id`` query parameter from a Taobao/Tmall URL, if any."""
    if not isinstance(raw_url, str) or not raw_url or len(raw_url) > _MAX_URL_LENGTH:
        return None
    try:
        values = parse_qs(urlsplit(raw_url).query, keep_blank_values=False).get("mi_id", [])
    except ValueError:
        return None
    for val in values:
        if isinstance(val, str) and _MI_ID_RE.fullmatch(val):
            return val
    return None


def _get_cached_mi_id(now: float | None = None) -> str | None:
    ts = time.monotonic() if now is None else now
    with _MI_ID_CACHE_LOCK:
        val = _MI_ID_CACHE.get("value")
        updated = float(_MI_ID_CACHE.get("updated_at") or 0.0)
        if (isinstance(val, str) and _MI_ID_RE.fullmatch(val)
                and (ts - updated) < _MI_ID_CACHE_TTL_SECONDS):
            return val
    return None


def _set_cached_mi_id(val: str | None, now: float | None = None) -> None:
    ts = time.monotonic() if now is None else now
    with _MI_ID_CACHE_LOCK:
        if isinstance(val, str) and _MI_ID_RE.fullmatch(val):
            _MI_ID_CACHE["value"] = val
            _MI_ID_CACHE["updated_at"] = ts
        else:
            _MI_ID_CACHE["value"] = None
            _MI_ID_CACHE["updated_at"] = 0.0


def _refresh_mi_id_via_bridge(bridge, *, timeout: float = 12.0) -> str | None:
    """Fetch a fresh ``mi_id`` from ``https://www.taobao.com/`` via bridge >= 0.10.11."""
    if not _bridge_supports_mi_id_refresh(bridge):
        return None
    try:
        reply = _submit_bridge_job(
            bridge,
            {"launch": LAUNCH, "competitorPage": {"kind": "mi_id"}},
            timeout=timeout,
        )
    except Exception:
        return None
    candidate = reply.get("miId") if isinstance(reply, dict) else None
    if isinstance(candidate, str) and _MI_ID_RE.fullmatch(candidate):
        _set_cached_mi_id(candidate)
        return candidate
    return None


def _resolve_mi_id(canonical_url: str, mi_id: str | None = None, *,
                   bridge=None, force_refresh: bool = False) -> str | None:
    if isinstance(mi_id, str) and _MI_ID_RE.fullmatch(mi_id):
        return mi_id
    from_url = extract_mi_id(canonical_url)
    if from_url:
        return from_url
    env_val = os.environ.get("MIAO_COMPETITOR_MI_ID", "").strip()
    if env_val and _MI_ID_RE.fullmatch(env_val):
        return env_val
    if not force_refresh:
        cached = _get_cached_mi_id()
        if cached:
            return cached
    if bridge is not None and _bridge_supports_mi_id_refresh(bridge):
        refreshed = _refresh_mi_id_via_bridge(bridge)
        if refreshed:
            return refreshed
    return DEFAULT_COMPETITOR_MI_ID


def _new_competitor_page_session_id() -> str:
    """Return an unguessable 128-bit lowercase-hex page-session identifier."""
    return secrets.token_hex(16)


def _page_expect_uid(uid: str) -> str | None:
    if (isinstance(uid, str) and 0 < len(uid) <= 128
            and not _PAGE_CONTROL_RE.search(uid)):
        return uid
    return None


def _competitor_page_job(
        page: dict, expect_uid: str | None,
        session_id: str | None = None) -> dict:
    page_payload = dict(page)
    if session_id is not None:
        page_payload["sessionId"] = session_id
    job = {"launch": LAUNCH, "competitorPage": page_payload}
    if expect_uid:
        job["expectUid"] = expect_uid
    return job


def _competitor_page_close_job(item_id: str, session_id: str) -> dict:
    """Local-only release of one owned page session (never includes expectUid)."""
    return {
        "launch": LAUNCH,
        "competitorPage": {
            "kind": "close",
            "itemId": item_id,
            "sessionId": session_id,
        },
    }


def _competitor_page_html_job(item_id: str, sku_id: str, host: str,
                              expect_uid: str | None,
                              mi_id: str | None = None) -> dict:
    """One background product-HTML probe; never part of a rendered session."""
    page = {
        "kind": "html",
        "itemId": item_id,
        "skuId": sku_id,
        "host": host,
    }
    if mi_id:
        page["miId"] = mi_id
    return _competitor_page_job(page, expect_uid)


_HTML_PROBE_HARD_CODES = frozenset(
    _COMPETITOR_PAGE_SECURITY_CODES | {"source_conflict"})
_HTML_PROBE_SOFT_CODES = frozenset(
    _COMPETITOR_PAGE_SOFT_CODES | {"fetch_failed"})


def _html_probe_error_code(reply) -> str | None:
    """Classify an HTML probe error without exposing provider text.

    A missing or unknown ordinary failure is a soft miss for this optional
    background probe; security/identity/anchor conflicts stay hard failures.
    """
    if not isinstance(reply, dict):
        return "fetch_failed"
    values = []
    for key in ("errorCode", "error"):
        value = reply.get(key)
        if isinstance(value, str) and value.strip():
            values.append(value.strip())
    for value in values:
        if value in _HTML_PROBE_HARD_CODES:
            raise CompetitorSourceError(value)
    if values:
        code = values[0]
        if code in _HTML_PROBE_SOFT_CODES:
            return code
        return "fetch_failed"
    return None


def _accept_html_probe_reply(reply, *, buyer_instance: str,
                             preflight_uid: str, item_id: str,
                             requested_sku: str | None = None):
    """Verify one background HTML reply and strictly parse the same item.

    Returns ``(html_result, soft_failure_code)``.  Security, identity and
    same-item/same-SKU landing conflicts raise immediately; ordinary
    transport/parse failures and missing landing bindings return a soft miss
    so the verified SSR snapshot is preserved and the normal owned-page
    completion can still run.
    """
    if not isinstance(reply, dict):
        return None, "fetch_failed"
    soft = _html_probe_error_code(reply)
    uid = _verify_identity(reply, buyer_instance)
    if uid != preflight_uid:
        raise CompetitorSourceError("identity_unverified")
    _verify_platform(reply, item_id)
    sku_state = _landed_sku_state(reply, requested_sku)
    if soft is not None and sku_state is None:
        return None, soft
    try:
        text = _response_text(reply)
        # Only SKU prices are taken from the background HTML probe; media
        # remain the already-verified SSR snapshot.  Disable extra image
        # probes here so this pure-background attempt stays cheap.  Parsing
        # still runs for landing-SKU conflicts/missing bindings so a risk,
        # login or permission page is never skipped by the binding check.
        html_result, _detail, _item = _parse_page_parts(
            text, item_id, image_probe=lambda _url: None)
    except CompetitorSourceError as exc:
        if exc.code in _HTML_PROBE_HARD_CODES:
            raise
        if sku_state == "conflict":
            raise CompetitorSourceError("source_conflict") from None
        if sku_state == "missing":
            return None, "parse_failed"
        return None, (exc.code if exc.code in _HTML_PROBE_SOFT_CODES
                      else "fetch_failed")
    if sku_state == "conflict":
        raise CompetitorSourceError("source_conflict")
    if sku_state == "missing":
        return None, "parse_failed"
    if soft is not None:
        return None, soft
    return html_result, None


def _page_reply_error_code(reply) -> str | None:
    if not isinstance(reply, dict):
        raise CompetitorSourceError("fetch_failed")
    values = []
    for key in ("errorCode", "error"):
        value = reply.get(key)
        if isinstance(value, str) and value.strip():
            values.append(value.strip())
    for value in values:
        if value in _COMPETITOR_PAGE_SECURITY_CODES:
            raise CompetitorSourceError(value)
    if values:
        code = values[0]
        if code in _COMPETITOR_PAGE_SOFT_CODES:
            return code
        raise CompetitorSourceError("fetch_failed")
    return None


def _accept_page_reply(reply, *, buyer_instance: str, preflight_uid: str,
                       item_id: str | None = None):
    """Verify reply binding and classify extension errors.

    Returns ``(page, soft_failure_code)``.  Security/identity failures raise
    immediately and are never downgraded to an enrichment miss.
    """
    soft = _page_reply_error_code(reply)
    uid = _verify_identity(reply, buyer_instance)
    if uid != preflight_uid:
        raise CompetitorSourceError("identity_unverified")
    if item_id is not None:
        _verify_platform(reply, item_id)
    if soft is not None:
        return None, soft
    page = reply.get("page")
    if not isinstance(page, dict):
        return None, "parse_failed"
    return page, None


def _page_price(value) -> str | None:
    if isinstance(value, str):
        text = value.strip()
    elif isinstance(value, int) and not isinstance(value, bool):
        text = str(value)
    else:
        return None
    if not _PAGE_PRICE_RE.fullmatch(text):
        return None
    try:
        amount = Decimal(text)
    except InvalidOperation:
        return None
    if not amount.is_finite() or amount <= 0:
        return None
    return text


def _page_price_label(value, default: str) -> str:
    if isinstance(value, str):
        label = value.strip()
        if label and len(label) <= 12 and not _PAGE_CONTROL_RE.search(label):
            return label
    return default


def _same_page_price(left: str | None, right: str | None) -> bool:
    if left is None or right is None:
        return left is None and right is None
    if left == right:
        return True
    try:
        return Decimal(left) == Decimal(right)
    except InvalidOperation:
        return False


def _valid_item_page(page: dict, item_id: str, host: str,
                     requested_sku: str | None = None) -> bool:
    if not isinstance(page, dict):
        return False
    if page.get("kind") not in (None, "item"):
        return False
    if page.get("item_id") != item_id:
        return False
    if page.get("host") != host:
        return False
    sku_ids = page.get("sku_ids")
    if sku_ids is not None:
        if not isinstance(sku_ids, list):
            return False
        for sku_id in sku_ids:
            if (not isinstance(sku_id, str) or sku_id == "0"
                    or not _ITEM_ID_RE.fullmatch(sku_id)):
                return False
    if (requested_sku is not None and "sku_id" in page
            and page.get("sku_id") != requested_sku):
        return False
    return True


def _result_skus(result: dict) -> list[dict]:
    skus = result.get("skus")
    if not isinstance(skus, list):
        return []
    out = []
    for sku in skus:
        if not isinstance(sku, dict):
            continue
        sku_id = sku.get("sku_id")
        if isinstance(sku_id, str) and sku_id != "0" and _ITEM_ID_RE.fullmatch(sku_id):
            out.append(sku)
    return out


def _first_page_sku(skus: list[dict]) -> str:
    for sku in skus:
        name = sku.get("name")
        if not (isinstance(name, str) and name.strip().startswith("介绍")):
            return sku["sku_id"]
    return skus[0]["sku_id"]


def _url_known_sku(raw_url: str, known_ids: set[str]) -> str | None:
    try:
        values = parse_qs(urlsplit(raw_url).query, keep_blank_values=True).get("skuId", [])
    except ValueError:
        return None
    if len(values) != 1:
        return None
    value = values[0]
    if (isinstance(value, str) and value != "0"
            and _ITEM_ID_RE.fullmatch(value) and value in known_ids):
        return value
    return None


def _landed_sku_state(reply: dict, requested_sku: str | None) -> str | None:
    """Classify the landed URL's SKU binding for a known HTML request SKU.

    ``conflict`` covers an explicit skuId that is mismatched, duplicated or
    syntactically invalid.  ``missing`` means a valid same-item landing URL
    dropped the skuId entirely, so it cannot prove SKU-exact HTML content.
    No landed field keeps the existing fixed-request identity path.
    """
    if requested_sku is None:
        return None
    landed = reply.get("landed")
    if not landed:
        return None
    if not isinstance(landed, str):
        return "conflict"
    try:
        values = parse_qs(
            urlsplit(landed).query, keep_blank_values=True).get("skuId", [])
    except ValueError:
        return "conflict"
    if not values:
        return "missing"
    if len(values) != 1:
        return "conflict"
    value = values[0]
    if (not isinstance(value, str) or value == "0"
            or not _ITEM_ID_RE.fullmatch(value)
            or value != requested_sku):
        return "conflict"
    return None


def _parse_all_prices(page: dict, known_ids: set[str]) -> dict[str, dict]:
    entries = page.get("all_prices")
    if not isinstance(entries, list):
        return {}
    allowed_ids = set(known_ids)
    page_sku_ids = page.get("sku_ids")
    if isinstance(page_sku_ids, list):
        clean_page_ids = {
            sku_id for sku_id in page_sku_ids
            if (isinstance(sku_id, str) and sku_id != "0"
                and _ITEM_ID_RE.fullmatch(sku_id))
        }
        if clean_page_ids:
            allowed_ids &= clean_page_ids
    candidates: dict[str, dict] = {}
    conflicted: set[str] = set()
    for entry in entries[:100]:
        if not isinstance(entry, dict):
            continue
        if not _price_metadata_allowed(entry):
            continue
        sku_id = entry.get("sku_id")
        if not isinstance(sku_id, str) or sku_id == "0" or sku_id not in allowed_ids:
            continue
        if not _ITEM_ID_RE.fullmatch(sku_id):
            continue
        source = entry.get("source")
        if source is not None and source != "page_data":
            continue
        raw_price = entry.get("price")
        raw_sale = entry.get("sale_price")
        price = None
        sale = None
        if raw_price is not None:
            price = _page_price(raw_price)
            if price is None:
                continue
        if raw_sale is not None:
            sale = _page_price(raw_sale)
            if sale is None:
                continue
        if price is None and sale is None:
            continue
        candidate = {
            "price": price,
            "price_label": (_page_price_label(entry.get("price_label"), "优惠前")
                            if price is not None else None),
            "sale_price": sale,
            "sale_price_label": (_page_price_label(entry.get("sale_price_label"), "券后")
                                 if sale is not None else None),
        }
        if sku_id in conflicted:
            continue
        previous = candidates.get(sku_id)
        if previous is None:
            candidates[sku_id] = candidate
        else:
            conflict = False
            for field in ("price", "sale_price"):
                old_value = previous.get(field)
                new_value = candidate.get(field)
                if (old_value is not None and new_value is not None
                        and not _same_page_price(old_value, new_value)):
                    conflict = True
            if conflict:
                candidates.pop(sku_id, None)
                conflicted.add(sku_id)
            else:
                # Merge complementary exact fields from identical duplicates.
                for field in ("price", "sale_price"):
                    if previous.get(field) is None and candidate.get(field) is not None:
                        previous[field] = candidate[field]
                        previous[field + "_label"] = candidate.get(field + "_label")
    return candidates


def _apply_exact_price_candidate(sku: dict, candidate: dict) -> bool:
    if not isinstance(candidate, dict):
        return False
    changed = False
    for field, label_field, default_label in (
        ("price", "price_label", "优惠前"),
        ("sale_price", "sale_price_label", "券后"),
    ):
        new = candidate.get(field)
        if new is None:
            continue
        label = candidate.get(label_field) or default_label
        existing = sku.get(field)
        if existing is not None and not _same_page_price(existing, new):
            # A verified SSR price is not overwritten by a conflicting page
            # value; conflicting fields are never guessed.
            continue
        if existing != new or not sku.get(label_field):
            sku[field] = new
            sku[label_field] = label
            changed = True
        elif sku.get(label_field) != label:
            sku[label_field] = label
            changed = True
    return changed


def _refresh_missing(result: dict) -> None:
    missing = []
    if not result.get("title"):
        missing.append("title")
    if not result.get("main_images_1x1"):
        missing.append("main_images_1x1")
    if not result.get("main_images_3x4"):
        missing.append("main_images_3x4")
    if not result.get("main_video_url"):
        missing.append("main_video_url")
    skus = result.get("skus") if isinstance(result.get("skus"), list) else []
    if not skus:
        missing.append("skus")
    else:
        if any(not isinstance(sku, dict) or not sku.get("image_url") for sku in skus):
            missing.append("sku_image_url")
        if any(not isinstance(sku, dict) or sku.get("price") is None for sku in skus):
            missing.append("sku_price")
        if any(not isinstance(sku, dict) or sku.get("sale_price") is None for sku in skus):
            missing.append("sku_sale_price")
    result["missing"] = missing


_ZERO_TAB_REQUIRED_MISSING = frozenset({
    "main_images_1x1", "main_images_3x4", "main_video_url",
    "sku_image_url", "sku_price", "sku_sale_price",
})


def _snapshot_complete(result: dict) -> bool:
    """True when both exact price types and all required media are present."""
    _refresh_missing(result)
    if not _result_skus(result):
        return False
    missing = result.get("missing")
    if not isinstance(missing, list):
        return False
    return not any(token in _ZERO_TAB_REQUIRED_MISSING for token in missing)


def _merge_html_probe_prices(result: dict, html_result: dict) -> None:
    """Fill only missing SKU price fields from a verified same-item HTML parse.

    Existing SSR values (including labels and formatting) are never touched;
    unknown/missing HTML SKUs are simply ignored.
    """
    html_skus = {sku["sku_id"]: sku for sku in _result_skus(html_result)}
    if not result.get("category_id"):
        category_id = _category_id_text(html_result.get("category_id"))
        if category_id is not None:
            result["category_id"] = category_id
    if not result.get("shop_name") and isinstance(html_result.get("shop_name"), str) and html_result["shop_name"]:
        result["shop_name"] = html_result["shop_name"]
    if not result.get("shop_icon") and isinstance(html_result.get("shop_icon"), str) and html_result["shop_icon"]:
        result["shop_icon"] = html_result["shop_icon"]
    if not html_skus:
        return
    changed = False
    for sku in _result_skus(result):
        other = html_skus.get(sku["sku_id"])
        if other is None:
            continue
        for field, label_field, default_label in (
            ("price", "price_label", "优惠前"),
            ("sale_price", "sale_price_label", "券后"),
        ):
            if sku.get(field) is not None:
                continue
            new = other.get(field)
            if new is None:
                continue
            sku[field] = new
            sku[label_field] = other.get(label_field) or default_label
            changed = True
    if changed:
        _refresh_missing(result)


def _page_price_source_allowed(page: dict) -> bool:
    """Reject page-level provenance that explicitly names a non-SKU source."""
    for key, value in page.items():
        normalized = _normalize_metadata_key(key)
        if not (normalized in {
                "source", "origin", "pricesource", "priceorigin",
                "exactsource", "exactpriceorigin"}
                or (("source" in normalized or "origin" in normalized)
                    and "price" in normalized)):
            continue
        if value is None:
            continue
        if not isinstance(value, str):
            return False
        token = re.sub(r"[^a-z0-9]", "", value.lower())
        if not token:
            continue
        if any(bad in token for bad in (
                "pricevo", "componentsvo", "components", "aggregate",
                "display", "product", "guess", "fallback")):
            return False
        if any(good in token for good in (
                "dom", "sku", "page", "keyed", "allprices", "exact",
                "selected")):
            continue
        return False
    return True


def _selected_sku_price_candidate(page: dict, requested_sku: str) -> dict | None:
    if not _price_metadata_allowed(page):
        return None
    display = page.get("display")
    if display is not None and not _price_metadata_allowed(display):
        return None
    if not _page_price_source_allowed(page):
        return None
    if page.get("price_scope") != "sku":
        return None
    if page.get("selected_sku_id") != requested_sku:
        return None
    if "sku_id" in page and page.get("sku_id") != requested_sku:
        return None
    page_sku_ids = page.get("sku_ids")
    if isinstance(page_sku_ids, list):
        clean_page_ids = {
            sku_id for sku_id in page_sku_ids
            if (isinstance(sku_id, str) and sku_id != "0"
                and _ITEM_ID_RE.fullmatch(sku_id))
        }
        if clean_page_ids and requested_sku not in clean_page_ids:
            return None
    raw_price = page.get("price")
    raw_sale = page.get("sale_price")
    price = None
    sale = None
    if raw_price is not None:
        price = _page_price(raw_price)
        if price is None:
            return None
    if raw_sale is not None:
        sale = _page_price(raw_sale)
        if sale is None:
            return None
    if price is None or sale is None:
        return None
    return {
        "price": price,
        "price_label": (_page_price_label(page.get("price_label"), "优惠前")
                        if price is not None else None),
        "sale_price": sale,
        "sale_price_label": (_page_price_label(page.get("sale_price_label"), "券后")
                             if sale is not None else None),
    }


def _merge_price_candidates(primary: dict | None,
                            secondary: dict | None) -> dict | None:
    """Keep exact keyed all_prices values first; fill only missing fields."""
    if primary is None:
        return dict(secondary) if isinstance(secondary, dict) else None
    if not isinstance(secondary, dict):
        return primary
    for field in ("price", "sale_price"):
        left = primary.get(field)
        right = secondary.get(field)
        if (left is not None and right is not None
                and not _same_page_price(left, right)):
            return primary
    merged = dict(primary)
    for field in ("price", "sale_price"):
        if merged.get(field) is None and secondary.get(field) is not None:
            merged[field] = secondary[field]
            merged[field + "_label"] = secondary.get(field + "_label")
    return merged


def _strict_shop_url(raw, item_id: str) -> tuple[str, str | None] | None:
    if not isinstance(raw, str):
        return None
    text = raw.strip()
    if not text or len(text) > 512 or _PAGE_CONTROL_RE.search(text):
        return None
    if text.startswith("//"):
        text = "https:" + text
    try:
        parts = urlsplit(text)
        host = (parts.hostname or "").lower()
        port = parts.port
    except ValueError:
        return None
    if (parts.scheme.lower() != "https" or not host or parts.username is not None
            or parts.password is not None or port is not None or parts.fragment):
        return None
    numeric_id = None
    if _SHOP_TAOBAO_HOST_RE.fullmatch(host):
        numeric_id = host[4:-len(".taobao.com")]
    elif not _SHOP_TMALL_HOST_RE.fullmatch(host):
        return None
    if parts.path not in ("", "/", "/category.htm"):
        return None
    if parts.query:
        query = parse_qs(parts.query, keep_blank_values=True)
        if set(query) != {"topIds"} or query.get("topIds") != [item_id]:
            return None
    return f"https://{host}/category.htm?topIds={item_id}", numeric_id


def _extract_shop_target(detail: dict | None, item: dict | None,
                         item_id: str) -> dict | None:
    ids: list[str] = []
    urls: list[tuple[str, str | None]] = []

    def add_id(value) -> None:
        if value is None or value == "":
            return
        text = _id_text(value)
        if (text is not None and text != "0"
                and _ITEM_ID_RE.fullmatch(text) and text not in ids):
            ids.append(text)

    def add_url(value) -> None:
        parsed = _strict_shop_url(value, item_id)
        if parsed is not None and parsed not in urls:
            urls.append(parsed)

    def inspect(node) -> None:
        if not isinstance(node, dict):
            return
        add_id(node.get("shopId"))
        add_url(node.get("shopUrl"))
        seller = node.get("seller")
        if isinstance(seller, dict):
            add_id(seller.get("shopId"))
            add_url(seller.get("pcShopUrl"))
            add_url(seller.get("shopUrl"))
        components = node.get("componentsVO")
        if isinstance(components, dict):
            store = components.get("storeCardVO")
            if isinstance(store, dict):
                add_id(store.get("shopId"))
                add_url(store.get("shopUrl"))
        components_alt = node.get("components")
        if isinstance(components_alt, dict):
            store = components_alt.get("storeCardVO")
            if isinstance(store, dict):
                add_id(store.get("shopId"))
                add_url(store.get("shopUrl"))

    inspect(detail)
    if isinstance(item, dict) and item is not detail:
        inspect(item)
    if len(ids) > 1 or len(urls) > 1:
        return None
    shop_id = ids[0] if ids else None
    if urls:
        shop_url, numeric_id = urls[0]
        if shop_id is not None and numeric_id is not None and numeric_id != shop_id:
            return None
        if shop_id is not None:
            if numeric_id is not None:
                # Prefer the explicit confirmed numeric shop id.
                return {"shop_id": shop_id, "shop_url": None,
                        "numeric_id": shop_id}
            # A custom Tmall shop URL from the same item is a trusted host
            # hint; send it together with the confirmed numeric shop id so
            # the extension can verify a numeric-domain redirect to it.
            return {"shop_id": shop_id, "shop_url": shop_url,
                    "numeric_id": shop_id}
        return {"shop_id": None, "shop_url": shop_url, "numeric_id": numeric_id}
    if shop_id is not None:
        return {"shop_id": shop_id, "shop_url": None, "numeric_id": shop_id}
    return None


def _update_shop_target_from_item_page(target: dict | None, page: dict,
                                       item_id: str) -> dict | None:
    raw = page.get("shop_id")
    if raw is None or raw == "":
        return target
    if not isinstance(raw, str) or not _ITEM_ID_RE.fullmatch(raw) or raw == "0":
        return target
    if target is None:
        return {"shop_id": raw, "shop_url": None, "numeric_id": raw}
    expected = target.get("shop_id") or target.get("numeric_id")
    if expected is not None and raw != expected:
        return None
    if target.get("shop_id") is None:
        if target.get("numeric_id") is not None:
            # The item page returned a confirmed numeric shop id; prefer it
            # over a numeric shop URL.
            return {"shop_id": raw, "shop_url": None, "numeric_id": raw}
        # Keep a trusted custom shop URL from the same item alongside the
        # confirmed shop id.
        updated = dict(target)
        updated["shop_id"] = raw
        updated["numeric_id"] = raw
        return updated
    return target


def _shop_host(raw) -> str | None:
    if not isinstance(raw, str):
        return None
    if not raw or raw != raw.strip() or len(raw) > 255:
        return None
    if _PAGE_CONTROL_RE.search(raw):
        return None
    if any(char in raw for char in "/:@?#"):
        return None
    # The 0.10.4 protocol carries an already-normalized lowercase hostname.
    if not (_SHOP_TAOBAO_HOST_RE.fullmatch(raw)
            or _SHOP_TMALL_HOST_RE.fullmatch(raw)):
        return None
    return raw


def _shop_target_host(target: dict) -> str | None:
    raw = target.get("shop_url")
    if not isinstance(raw, str):
        return None
    try:
        parts = urlsplit(raw)
    except ValueError:
        return None
    if parts.scheme.lower() != "https" or not parts.hostname:
        return None
    return parts.hostname.lower()


def _valid_shop_page(page: dict, item_id: str, target: dict) -> bool:
    if not isinstance(page, dict):
        return False
    if page.get("kind") != "shop":
        return False
    if page.get("item_id") != item_id:
        return False
    if page.get("card_item_id") != item_id:
        return False
    if page.get("verified") is not True:
        return False
    if page.get("image_url_source") not in ("dom_direct", "dom_optimized_stripped"):
        return False
    page_host = page.get("host")
    if page_host is None:
        return False
    host = _shop_host(page_host)
    if host is None:
        return False
    shop_id = page.get("shop_id")
    if (not isinstance(shop_id, str) or shop_id == "0"
            or not _ITEM_ID_RE.fullmatch(shop_id)):
        return False
    expected_id = target.get("shop_id") or target.get("numeric_id")
    numeric_match = _SHOP_TAOBAO_HOST_RE.fullmatch(host)
    if numeric_match:
        host_id = host[4:-len(".taobao.com")]
        if expected_id is None or host_id != expected_id:
            return False
        if shop_id != expected_id:
            return False
    else:
        if expected_id is not None:
            # A same-shop custom Tmall alias is accepted only when the
            # extension's proven shop_id equals the target shop_id (the
            # extension accepts it via an exact trusted shopUrl host or an
            # explicit page anchor for that same shop).
            if shop_id != expected_id:
                return False
        else:
            # With no target numeric shop id, the exact custom host from the
            # same item's trusted shopUrl is the only bindable target.
            trusted_host = _shop_target_host(target)
            if trusted_host is None or host != trusted_host:
                return False
    return True


def _shop_image_url(raw) -> str | None:
    if (not isinstance(raw, str) or not raw or len(raw) > 2048
            or _PAGE_CONTROL_RE.search(raw)):
        return None
    if not raw.lower().startswith("https://"):
        return None
    try:
        parts = urlsplit(raw)
        host = (parts.hostname or "").lower()
        port = parts.port
    except ValueError:
        return None
    if (parts.scheme.lower() != "https" or parts.username is not None
            or parts.password is not None or port is not None or parts.fragment):
        return None
    if not _SHOP_CDN_HOST_RE.fullmatch(host):
        return None
    path = parts.path
    if not _SHOP_IMAGE_PATH_RE.fullmatch(path):
        return None
    if any(segment in (".", "..") for segment in path.split("/")):
        return None
    if not re.search(r"\.(?:jpe?g|png|gif|webp)$", path, re.I):
        return None
    if re.search(r"tps-2-2\.|placeholder", path, re.I):
        return None
    if _IMAGE_OPTIMIZER_SUFFIX_RE.search(path):
        return None
    if len(parts.query) > 256:
        return None
    clean = urlunsplit(("https", host, path, "", ""))
    return clean if len(clean) <= _MAX_URL_LENGTH else None


def _verified_shop_image(page: dict, image_probe=None) -> str | None:
    url = _shop_image_url(page.get("image_url"))
    if url is None:
        return None
    probe = image_probe if image_probe is not None else _probe_image_ratio
    if _cached_image_ratio(url, probe, {}) != "1x1":
        return None
    return url


def _apply_shop_square(result: dict, image_url: str) -> None:
    result["main_images_1x1"] = [image_url]
    missing = result.get("missing")
    if isinstance(missing, list):
        result["missing"] = [token for token in missing if token != "main_images_1x1"]


# ---- pinned buyer bridge fetch ----------------------------------------

@contextmanager
def _open_bridge(instance_id: str):
    try:
        lease = review_bridge.try_acquire_file_lock(review_bridge._lock_path())
    except OSError:
        raise CompetitorSourceError("bridge_unavailable") from None
    if lease is None:
        raise CompetitorSourceError("bridge_unavailable")
    bridge = None
    thread = None
    thread_started = False
    try:
        try:
            try:
                bridge = review_bridge._BridgeServer(
                    instance_id, probe=False, min_version=BRIDGE_MIN_VERSION)
            except TypeError:
                bridge = review_bridge._BridgeServer(instance_id)
        except ReviewFailure as exc:
            code = exc.code if exc.code in ("bridge_unavailable", "bridge_upgrade_required") else "bridge_unavailable"
            raise CompetitorSourceError(code) from None
        except OSError:
            raise CompetitorSourceError("bridge_unavailable") from None
        serve = getattr(bridge, "serve_forever", None)
        if callable(serve):
            thread = threading.Thread(target=serve, kwargs={"poll_interval": 0.1}, daemon=True)
            thread.start()
            thread_started = True
        yield bridge
    finally:
        if bridge is not None:
            if thread is None or thread_started:
                stop = getattr(bridge, "stop", None)
                if callable(stop):
                    try:
                        stop()
                    except Exception:  # noqa: BLE001 - teardown must not mask result
                        pass
            close = getattr(bridge, "server_close", None)
            if callable(close):
                try:
                    close()
                except Exception:  # noqa: BLE001
                    pass
        if thread is not None and thread_started:
            thread.join(timeout=2)
        lease.close()


def _status_code(value) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, str) and value.strip().isdigit():
        return int(value.strip())
    return None


def _identity_nick(value: object) -> str:
    if not isinstance(value, str):
        return ""
    text = value.strip()
    if not text or len(text) > 160 or not text.isprintable():
        return ""
    return text


def _verified_identity(reply: dict, buyer_instance: str) -> tuple[str, str]:
    if reply.get("instance") != buyer_instance:
        raise CompetitorSourceError("identity_unverified")
    who = reply.get("who")
    if not isinstance(who, dict):
        raise CompetitorSourceError("identity_unverified")
    uid = who.get("uid")
    if uid == "":
        raise CompetitorSourceError("login")
    if not _valid_key(uid):
        raise CompetitorSourceError("identity_unverified")
    if _is_subaccount_nick(who.get("nick")):
        raise CompetitorSourceError("identity_unverified")
    nick = _identity_nick(who.get("nick"))
    after = reply.get("whoAfter")
    after_nick = ""
    if after is not None:
        if not isinstance(after, dict) or after.get("uid") != uid:
            raise CompetitorSourceError("identity_unverified")
        if _is_subaccount_nick(after.get("nick")):
            raise CompetitorSourceError("identity_unverified")
        after_nick = _identity_nick(after.get("nick"))
    if nick and after_nick and nick != after_nick:
        raise CompetitorSourceError("identity_unverified")
    if not nick:
        nick = after_nick
    return uid, nick


def _verify_identity(reply: dict, buyer_instance: str) -> str:
    return _verified_identity(reply, buyer_instance)[0]


def _is_subaccount_nick(nick) -> bool:
    return isinstance(nick, str) and (":" in nick or "：" in nick)


def buyer_fingerprint(uid: str) -> str:
    """Return the SHA-256 fingerprint of a validated buyer UID (UID stays secret)."""
    if not isinstance(uid, str) or not _valid_key(uid):
        raise ValueError("无效的买家账号标识")
    return hashlib.sha256(uid.encode("utf-8")).hexdigest()


def _submit_bridge_job(bridge, job: dict, timeout: float | None = None) -> dict:
    try:
        if timeout is None:
            reply = bridge.submit(job)
        else:
            try:
                reply = bridge.submit(job, timeout=timeout)
            except TypeError:
                # Older/fake bridge implementations accept only the job.
                reply = bridge.submit(job)
    except ReviewFailure as exc:
        code = exc.code if exc.code in _FAILURE_CODES else "fetch_failed"
        raise CompetitorSourceError(code) from None
    except OSError:
        raise CompetitorSourceError("bridge_unavailable") from None
    if not isinstance(reply, dict):
        raise CompetitorSourceError("fetch_failed")
    return reply


def _probe_buyer_identity_on_bridge(bridge, buyer_instance: str) -> dict:
    """Read only the buyer UID/nick through the whitelisted ``tracknick`` cookie job.

    The cookie value is deliberately ignored; only the extension's
    ``who``/``whoAfter`` account snapshots are used, in Python memory.
    """
    reply = _submit_bridge_job(bridge, {"launch": LAUNCH, "cookie": "tracknick"})
    _verify_platform(reply, None)
    status = _status_code(reply.get("status"))
    if status == 403:
        raise CompetitorSourceError("permission_denied")
    if status == 429:
        raise CompetitorSourceError("risk")
    if status == 401:
        raise CompetitorSourceError("login")
    uid, nick = _verified_identity(reply, buyer_instance)
    if reply.get("error"):
        raise CompetitorSourceError("fetch_failed")
    return {"uid": uid, "nick": nick}


def _probe_buyer_on_bridge(bridge, buyer_instance: str) -> str:
    return _probe_buyer_identity_on_bridge(bridge, buyer_instance)["uid"]


class _BuyerIdentity(str):
    """UID string carrying the in-memory nickname for compatibility callers."""

    def __new__(cls, uid: str, nick: str = ""):
        instance = super().__new__(cls, uid)
        instance.nick = nick
        return instance


def probe_buyer_identity(buyer_instance: str) -> dict:
    """Return the pinned buyer bridge's current UID and nickname in memory only."""
    if not isinstance(buyer_instance, str) or not _valid_key(buyer_instance):
        raise CompetitorSourceError("identity_unverified")
    check_cancel()
    with _open_bridge(buyer_instance) as bridge:
        return _probe_buyer_identity_on_bridge(bridge, buyer_instance)


def probe_buyer(buyer_instance: str) -> str:
    """Return the pinned buyer bridge's current UID (never log or expose it)."""
    identity = probe_buyer_identity(buyer_instance)
    return _BuyerIdentity(identity["uid"], identity["nick"])


def _verify_platform(reply: dict, item_id: str | None) -> None:
    landed = reply.get("landed")
    if landed:
        if not isinstance(landed, str):
            raise CompetitorSourceError("risk")
        try:
            target = urlsplit(landed)
            host = (target.hostname or "").lower()
        except ValueError:
            raise CompetitorSourceError("risk") from None
        if host in _LOGIN_HOSTS or _LOGIN_HOST_RE.search(host):
            raise CompetitorSourceError("login")
        if _RISK_HOST_RE.search(host) or "_____tmd_____" in landed:
            raise CompetitorSourceError("risk")
        if item_id is None:
            # A cookie-only preflight must never land on a product/other page.
            raise CompetitorSourceError("risk")
        try:
            landed_id, _ = normalize_item_url(landed)
        except ValueError:
            raise CompetitorSourceError("risk") from None
        if landed_id != item_id:
            raise CompetitorSourceError("source_conflict")
    if reply.get("redirectedAway"):
        raise CompetitorSourceError("risk")
    status = _status_code(reply.get("status"))
    if status == 429:
        raise CompetitorSourceError("risk")
    if reply.get("notLanded") or status == 401:
        raise CompetitorSourceError("login")


def _response_text(reply: dict) -> str:
    if reply.get("error"):
        raise CompetitorSourceError("fetch_failed")
    status = _status_code(reply.get("status"))
    text = reply.get("text")
    if status == 403:
        failure = _classify_failure_page(text, whole_page=True) if isinstance(text, str) else None
        if failure == "permission_denied":
            raise CompetitorSourceError("permission_denied")
        if failure == "login":
            raise CompetitorSourceError("login")
        raise CompetitorSourceError("risk")
    if status == 429:
        raise CompetitorSourceError("risk")
    if status == 401:
        raise CompetitorSourceError("login")
    if status in (404, 410):
        raise CompetitorSourceError("not_found")
    if status != 200:
        raise CompetitorSourceError("fetch_failed")
    if not isinstance(text, str) or not text:
        raise CompetitorSourceError("fetch_failed")
    return text


def _enrich_competitor_page(
        bridge, result: dict, detail: dict | None, item: dict | None,
        item_id: str, host: str, buyer_instance: str, preflight_uid: str,
        *, image_probe=None, preferred_sku_id: str | None = None,
        rendered: bool = False, mi_id: str | None = None) -> dict:
    """Enrich the 0.10.3 media snapshot through the 0.10.4 page protocol.

    The same verified bridge/account is used.  Only a bridge whose handshake
    explicitly reported >= 0.10.4 receives ``competitorPage`` jobs; older
    bridges keep the original 0.10.3 media-only result.  On >= 0.10.5 all
    page jobs in this fetch share one random page session, which is released
    with a local-only ``close`` job in ``finally`` whenever a rendered page
    was tried.  Also on >= 0.10.5, when SSR is missing a necessary SKU price,
    one background ``kind:"html"`` probe runs first (never part of the page
    session); if it supplies both price types and the verified media are
    complete, the snapshot is returned without opening a rendered tab.
    """
    if not _bridge_supports_competitor_page(bridge):
        return result
    skus = _result_skus(result)
    known_ids = {sku["sku_id"] for sku in skus}
    shop_target = _extract_shop_target(detail, item, item_id)
    parts = _bridge_version_parts(bridge)
    desc_supported = parts is not None and parts >= COMPETITOR_DESCRIPTION_MIN_VERSION
    desc_url = _description_url(item, item_id) if desc_supported else None
    if not skus and shop_target is None and not desc_url:
        return result
    expect_uid = _page_expect_uid(preflight_uid)
    started = time.monotonic()
    deadline = started + float(COMPETITOR_PAGE_MAX_SECONDS)
    state = {"jobs": 0}
    page_session_supported = _bridge_supports_competitor_page_session(bridge)
    html_supported = _bridge_supports_competitor_page_html(bridge)
    sweep_supported = _bridge_supports_competitor_sku_sweep(bridge)
    session_id: str | None = None
    page_attempted = False
    html_attempted = False

    def get_session_id() -> str | None:
        nonlocal session_id
        if not page_session_supported:
            return None
        if session_id is None:
            session_id = _new_competitor_page_session_id()
        return session_id

    def submit_page(page: dict) -> tuple[dict | None, str | None]:
        with _stage(page["kind"] + "_page"):
            reply, soft = request_page(page)
            if soft is not None:
                return None, soft
            return _accept_page_reply(
                reply, buyer_instance=buyer_instance, preflight_uid=preflight_uid,
                item_id=None if page["kind"] == "desc" else item_id)

    def request_page(page: dict) -> tuple[dict | None, str | None]:
        nonlocal page_attempted
        check_cancel()
        session = get_session_id()
        state["jobs"] += 1
        remaining = max(0.0, deadline - time.monotonic())
        req_limit = (COMPETITOR_PAGE_SWEEP_REQUEST_SECONDS
                     if page.get("sweepSkus") else COMPETITOR_PAGE_REQUEST_SECONDS)
        timeout = min(remaining, max(0.0, float(req_limit)))
        page_attempted = True
        try:
            reply = _submit_bridge_job(
                bridge, _competitor_page_job(page, expect_uid, session),
                timeout=timeout)
        except CompetitorSourceError as exc:
            if exc.code in _COMPETITOR_PAGE_SECURITY_CODES:
                raise
            # A timeout or transport failure is an ordinary enrichment miss:
            # keep the verified SSR snapshot and its exact prices.
            return None, exc.code
        return reply, None

    def can_start_next() -> bool:
        check_cancel()
        if state["jobs"] >= int(COMPETITOR_PAGE_MAX_REQUESTS):
            return False
        now = time.monotonic()
        if now >= deadline:
            return False
        if state["jobs"] == 0:
            return True
        delay = max(0.0, float(COMPETITOR_PAGE_MIN_INTERVAL))
        if delay > 0:
            remaining = deadline - now
            if delay >= remaining:
                return False
            time.sleep(delay)
            check_cancel()
            if time.monotonic() >= deadline:
                return False
        return True

    def submit_html_probe(sku_id: str) -> tuple[dict | None, str | None]:
        nonlocal html_attempted
        check_cancel()
        state["jobs"] += 1
        remaining = max(0.0, deadline - time.monotonic())
        timeout = min(
            remaining, max(0.0, float(COMPETITOR_PAGE_REQUEST_SECONDS)))
        html_attempted = True
        try:
            reply = _submit_bridge_job(
                bridge,
                _competitor_page_html_job(item_id, sku_id, host, expect_uid, mi_id=mi_id),
                timeout=timeout)
        except CompetitorSourceError as exc:
            if exc.code in _HTML_PROBE_HARD_CODES:
                raise
            return None, (exc.code if exc.code in _HTML_PROBE_SOFT_CODES
                          else "fetch_failed")
        return reply, None

    def try_shop() -> None:
        nonlocal shop_target
        if shop_target is None:
            return
        page = {"kind": "shop", "itemId": item_id}
        if shop_target.get("shop_id"):
            page["shopId"] = shop_target["shop_id"]
        if shop_target.get("shop_url"):
            page["shopUrl"] = shop_target["shop_url"]
        if "shopId" not in page and "shopUrl" not in page:
            return
        if not can_start_next():
            return
        shop_page, soft = submit_page(page)
        if soft is not None or not _valid_shop_page(shop_page, item_id, shop_target):
            return
        image_url = _verified_shop_image(shop_page, image_probe)
        if image_url:
            _apply_shop_square(result, image_url)

    def close_page_session() -> None:
        if not (page_session_supported and page_attempted and session_id):
            return
        try:
            _submit_bridge_job(
                bridge,
                _competitor_page_close_job(item_id, session_id),
                timeout=max(0.0, float(COMPETITOR_PAGE_CLOSE_SECONDS)),
            )
        except Exception:
            # Cleanup is local and best-effort: a failure here must never
            # replace the original exception or the already-read snapshot.
            pass

    def enrich_product():
        nonlocal shop_target
        if html_supported and _snapshot_complete(result):
            # The verified SSR snapshot already has both exact price types
            # and every required media field (the detail-page square is
            # sufficient): no background probe or rendered tab is needed.
            return result
        # On >= 0.10.12, when a multi-SKU item already has 0/N priced SKUs in
        # SSR, a single sku_html probe can only yield 1/N anyway — skip that
        # redundant request and go straight to the single-tab in-page sweep.
        skip_redundant_html_probe = (
            sweep_supported
            and len(skus) > 1
            and all(sku.get("price") is None and sku.get("sale_price") is None
                    for sku in skus)
        )
        if (html_supported and skus and not skip_redundant_html_probe
                and any(sku.get("price") is None
                        or sku.get("sale_price") is None for sku in skus)):
            first_sku = (preferred_sku_id
                         if preferred_sku_id in known_ids else _first_page_sku(skus))
            if (host in _ALLOWED_ITEM_HOSTS
                    and isinstance(first_sku, str)
                    and first_sku != "0"
                    and _ITEM_ID_RE.fullmatch(first_sku)):
                if not can_start_next():
                    return result
                with _stage("sku_html"):
                    reply, soft = submit_html_probe(first_sku)
                    if soft is None:
                        html_result, soft = _accept_html_probe_reply(
                            reply, buyer_instance=buyer_instance,
                            preflight_uid=preflight_uid, item_id=item_id,
                            requested_sku=first_sku)
                if soft is None and html_result is not None:
                    _merge_html_probe_prices(result, html_result)
                if _snapshot_complete(result):
                    # The background HTML probe already supplied both exact
                    # price types and all required media are present (the
                    # detail-page square is sufficient): no rendered tab.
                    return result
                if rendered and html_attempted and not can_start_next():
                    return result
        # The ordinary path ends here on older bridges (< 0.10.12). On >= 0.10.12,
        # if any SKU still lacks both price and sale_price, run ONE in-page click
        # sweep (single tab load, no per-SKU full-page reloads) to fill all SKUs.
        need_sweep = (
            sweep_supported
            and skus
            and any(sku.get("price") is None and sku.get("sale_price") is None
                    for sku in skus)
        )
        if not rendered and not need_sweep:
            return result
        if skus:
            # The first call uses one known real SKU link to read the page's
            # structured all_prices (and, on >= 0.10.12, sweeps remaining SKUs
            # in-page by clicking SKU buttons without reloading the page).
            first_sku = (preferred_sku_id
                         if preferred_sku_id in known_ids else _first_page_sku(skus))
            attempted_skus = {first_sku}
            if state["jobs"] >= int(COMPETITOR_PAGE_MAX_REQUESTS):
                return result
            first_item_page = {
                "kind": "item", "itemId": item_id, "skuId": first_sku, "host": host,
            }
            if mi_id:
                first_item_page["miId"] = mi_id
            if sweep_supported and len(skus) > 1:
                first_item_page["sweepSkus"] = True
            first_page, soft = submit_page(first_item_page)
            if soft is None and _valid_item_page(
                    first_page, item_id, host, first_sku):
                candidates = _parse_all_prices(first_page, known_ids)
                for sku in skus:
                    candidate = candidates.get(sku["sku_id"])
                    if candidate is not None:
                        _apply_exact_price_candidate(sku, candidate)
                top_candidate = _selected_sku_price_candidate(first_page, first_sku)
                if top_candidate is not None:
                    first_target = next(
                        (sku for sku in skus if sku["sku_id"] == first_sku), None)
                    if first_target is not None:
                        candidate = _merge_price_candidates(
                            candidates.get(first_sku), top_candidate)
                        if candidate is not None:
                            _apply_exact_price_candidate(first_target, candidate)
                shop_target = _update_shop_target_from_item_page(
                    shop_target, first_page, item_id)
                in_page_desc = first_page.get("desc_images")
                if isinstance(in_page_desc, list) and in_page_desc:
                    result["_description_urls"] = in_page_desc
                _refresh_missing(result)

                if not rendered:
                    return result

                followups = 0
                for sku in skus:
                    if sku["sku_id"] in attempted_skus:
                        continue
                    if (sku.get("price") is not None
                            and sku.get("sale_price") is not None):
                        continue
                    if (sweep_supported
                            and (sku.get("price") is not None
                                 or sku.get("sale_price") is not None)):
                        # In-page click sweep already read this SKU's rendered
                        # price; if it has no separate promo price, don't reload
                        # the whole page for it.
                        continue
                    if followups >= int(COMPETITOR_PAGE_MAX_FOLLOWUPS):
                        break
                    # Keep one request slot for a known trusted shop card so
                    # finite per-SKU fallback cannot starve the independent
                    # media fallback.
                    if (shop_target is not None
                            and state["jobs"] >= max(
                                0, int(COMPETITOR_PAGE_MAX_REQUESTS) - 1)):
                        break
                    if not can_start_next():
                        break
                    followup_page = {
                        "kind": "item", "itemId": item_id,
                        "skuId": sku["sku_id"], "host": host,
                    }
                    if mi_id:
                        followup_page["miId"] = mi_id
                    page, soft = submit_page(followup_page)
                    followups += 1
                    attempted_skus.add(sku["sku_id"])
                    if soft is not None:
                        if soft == "not_found":
                            # This single SKU is not present on the rendered page;
                            # keep it missing and continue with other verified SKUs.
                            _refresh_missing(result)
                            continue
                        # Ordinary enrichment failure: stop price retries, but
                        # still attempt the independent known shop card below.
                        break
                    if not _valid_item_page(page, item_id, host, sku["sku_id"]):
                        break
                    page_candidates = _parse_all_prices(page, known_ids)
                    for other_sku in skus:
                        candidate = page_candidates.get(other_sku["sku_id"])
                        if candidate is not None:
                            _apply_exact_price_candidate(other_sku, candidate)
                    candidate = page_candidates.get(sku["sku_id"])
                    top_candidate = _selected_sku_price_candidate(page, sku["sku_id"])
                    candidate = _merge_price_candidates(candidate, top_candidate)
                    if candidate is not None:
                        _apply_exact_price_candidate(sku, candidate)
                    _refresh_missing(result)
            _refresh_missing(result)
        if not rendered:
            return result
        try_shop()
        _refresh_missing(result)
        return result

    try:
        enrich_product()
        if ((rendered or sweep_supported)
                and not result.get("_description_urls")
                and desc_url and expect_uid):
            v6_url = _desc_url_v6_fallback(desc_url)
            prefer_v6 = bool(v6_url and "f=icoss!" in desc_url)
            primary_url = v6_url if prefer_v6 else desc_url
            deadline = time.monotonic() + COMPETITOR_PAGE_REQUEST_SECONDS
            page, soft = submit_page({"kind": "desc", "itemId": item_id, "descUrl": primary_url})
            if (soft == "parse_failed" and not prefer_v6 and v6_url):
                deadline = time.monotonic() + COMPETITOR_PAGE_REQUEST_SECONDS
                page, soft = submit_page({"kind": "desc", "itemId": item_id, "descUrl": v6_url})
            if (soft is None and page.get("kind") == "desc" and page.get("item_id") == item_id
                    and isinstance(page.get("images"), list)):
                result["_description_urls"] = page["images"]
        return result
    finally:
        close_page_session()


def _sku_prices_truncated(result: dict) -> bool:
    """True when a multi-SKU product (>=3 SKUs) suddenly yields <=1 priced SKU."""
    skus = _result_skus(result)
    if len(skus) < 3:
        return False
    priced = sum(
        1 for sku in skus
        if sku.get("price") is not None or sku.get("sale_price") is not None
    )
    return priced <= 1


def fetch_competitor(canonical_url: str, *, buyer_instance: str,
                     expected_buyer_fingerprint: str, rendered: bool = False,
                     had_five_portraits: bool = False,
                     had_multi_sku_prices: bool = False,
                     mi_id: str | None = None,
                     known_detail_hashes: dict[str, str] | None = None,
                     known_image_ratios: dict[str, str] | None = None) -> dict:
    """Read and parse one product page through the explicitly pinned buyer bridge.

    By default only read the item HTML and, if prices are missing, at most
    one verified SKU HTML. Only explicit rendered mode can open page sessions.
    Before the product GET, the same bridge probes the buyer UID through the
    narrow ``tracknick`` read and compares its SHA-256 fingerprint with
    ``expected_buyer_fingerprint``.  A failed/mismatched probe exits without
    sending the product GET; the product reply's own before/after account must
    still equal that preflight UID.
    """
    try:
        item_id, canonical = normalize_item_url(canonical_url)
    except ValueError:
        raise CompetitorSourceError("invalid_url") from None
    if not isinstance(buyer_instance, str) or not _valid_key(buyer_instance):
        raise CompetitorSourceError("identity_unverified")
    if (not isinstance(expected_buyer_fingerprint, str)
            or not re.fullmatch(r"[0-9a-f]{64}", expected_buyer_fingerprint)):
        raise CompetitorSourceError("identity_unverified")
    check_cancel()
    with _open_bridge(buyer_instance) as bridge:
        with _stage("identity"):
            try:
                preflight_uid = _probe_buyer_on_bridge(bridge, buyer_instance)
            except CompetitorSourceError as exc:
                if exc.code != "login":
                    raise
                try:
                    restored = account_cache.restore(
                        bridge, "buyer", buyer_instance, expected_buyer_fingerprint)
                except ReviewFailure as failure:
                    raise CompetitorSourceError(
                        "identity_unverified" if failure.code == "identity_unverified"
                        else "bridge_unavailable") from None
                if not restored:
                    raise
                preflight_uid = _probe_buyer_on_bridge(bridge, buyer_instance)
        if buyer_fingerprint(preflight_uid) != expected_buyer_fingerprint:
            raise CompetitorSourceError("identity_unverified")
        check_cancel()
        # Always enter through the verified item.taobao.com page; the browser
        # may follow the official redirect to the same item's Tmall detail page.
        pinned_mi_id = (
            mi_id if (isinstance(mi_id, str) and _MI_ID_RE.fullmatch(mi_id)) else
            extract_mi_id(canonical_url) or (
                os.environ.get("MIAO_COMPETITOR_MI_ID", "").strip()
                if _MI_ID_RE.fullmatch(os.environ.get("MIAO_COMPETITOR_MI_ID", "").strip())
                else None
            )
        )
        effective_mi_id = (
            _resolve_mi_id(canonical_url, mi_id, bridge=bridge)
            if _bridge_supports_competitor_page_mi_id(bridge) else None
        )
        host = (urlsplit(canonical).hostname or "detail.tmall.com").lower()
        for attempt in range(2):
            entry = f"https://item.taobao.com/item.htm?id={item_id}"
            if effective_mi_id:
                entry += f"&mi_id={effective_mi_id}"
            job = {"launch": LAUNCH, "url": entry, "method": "GET"}
            try:
                with _stage("item_html"):
                    reply = _submit_bridge_job(bridge, job)
                    _verify_platform(reply, item_id)
                    uid = _verify_identity(reply, buyer_instance)
                    if uid != preflight_uid:
                        raise CompetitorSourceError("identity_unverified")
                    text = _response_text(reply)
                    coverage = {}
                    result, detail, item = _parse_page_parts(
                        text, item_id, coverage=coverage,
                        known_image_ratios=known_image_ratios,
                    )
                    if had_five_portraits and len(result["main_images_3x4"]) < 5:
                        logging.getLogger(__name__).warning("竞品首屏字段计数 %s", json.dumps(coverage))
                    # A 5 → 3 portrait response can lack an explicit challenge banner.
                    # Stop before any extra price, shop or description request.
                    if had_five_portraits and len(result["main_images_3x4"]) == 3:
                        raise CompetitorSourceError("risk", risk_stage="gallery_truncated")
                known_ids = {sku["sku_id"] for sku in _result_skus(result)}
                result = _enrich_competitor_page(
                    bridge, result, detail, item, item_id, host, buyer_instance,
                    preflight_uid,
                    preferred_sku_id=_url_known_sku(canonical_url, known_ids),
                    rendered=rendered, mi_id=effective_mi_id)
                if had_multi_sku_prices and _sku_prices_truncated(result):
                    raise CompetitorSourceError("sku_prices_truncated")
                break
            except CompetitorSourceError as exc:
                if (attempt == 0 and exc.code == "risk"
                        and pinned_mi_id is None
                        and _bridge_supports_mi_id_refresh(bridge)):
                    refreshed = _refresh_mi_id_via_bridge(bridge)
                    if refreshed and refreshed != effective_mi_id:
                        logging.getLogger(__name__).info("竞品入口凭证已自动刷新，重试一次")
                        effective_mi_id = refreshed
                        continue
                if attempt == 0 and exc.code == "sku_prices_truncated":
                    if pinned_mi_id is None and _bridge_supports_mi_id_refresh(bridge):
                        refreshed = _refresh_mi_id_via_bridge(bridge)
                        if refreshed:
                            effective_mi_id = refreshed
                    logging.getLogger(__name__).info("竞品 SKU 价格疑似未下发完整，自动重试一次")
                    continue
                raise
    urls = result.pop("_description_urls", None)
    if urls is not None:
        result["detail_images"] = (
            _download_description_images(urls, known_hashes=known_detail_hashes)
            if known_detail_hashes else _download_description_images(urls)
        )
    return result
