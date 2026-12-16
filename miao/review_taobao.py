"""Read-only Taobao official (buyer-side) review scan for watched items.

The Taobao product page exposes each item's public reviews through the public
H5 gateway call ``mtop.taobao.rate.detaillist.get`` (v6.0).  The local Chrome
extension bridge (``alimama/extension/unpacked/background.js``, site key
``https://item.taobao.com/robots.txt``) whitelists exactly that read-only GET
(and the item page), so no seller (Qianniu) session is needed: the signed-in
Taobao *buyer* account of one browser instance is enough.

Contract
--------
``scan_taobao(item_ids, *, instance_id=None) -> miao.reviews.Scan``

* ``item_ids``: the shop's currently enabled 关注商品 IDs (each one becomes one
  bounded read of the gateway's 最新页 — page 1, plus one optional page 2 when
  page 1 is full; this is never a shop-wide claim).  The request carries
  ``orderType="feedbackdate"``: measured live as the only value that returns
  the newest reviews first (``orderType=1``/``time``/``latest`` or omitting it
  returns a shuffled order).  So page 1 is the 最新页; a hot item's older
  history beyond it is not read, and is not a failure.  Page 2 is a
  best-effort extra: an invalid page 2 never downgrades a valid page 1.
* ``instance_id``: the bridge instance to pin to.  ``MIAO_REVIEW_TAOBAO_INSTANCE``
  (optional) names a dedicated buyer-side Chrome instance and wins over it.
  ``None`` anywhere lets the scanner admit the one instance that answers the
  bridge handshake.
* Fails with ``miao.reviews.ReviewFailure`` and a fixed code only. Provider
  error text, tokens and cookies never leave this module and are never logged.
* ``Scan.coverage`` is ``complete`` only when every requested item's page 1 was
  valid; any partial failure yields ``partial`` (never a fake empty success).
  ``anchors`` are ``(item_id, main feed_id)`` for every main review on each
  item's valid page 1 (the service layer compares all of them for same-day
  increments); ``scanned_first_page`` is true when at least one page was valid.
  Reading page 2 (when page 1 is full) only adds extra reviews; it never
  changes the anchor set.
* ``Scan.empty_items``: the item IDs whose page 1 was a *confirmed* empty page
  (zero rows and explicit evidence: ``total == 0``, ``hasNext == false`` or
  ``totalPage == 0``).  A zero-row page without that evidence (a failed or
  truncated reply) is not an empty item — it fails the item's page instead.
  Rows, totals and every pagination flag are read from all supported response
  containers (``data``, ``data.rateDetail``, ``data.result``) and
  cross-checked: a positive total / ``hasNext`` / ``totalPage``, or any
  disagreeing total / ``hasNext`` / ``totalPage`` values (across containers or
  across aliases in one container, e.g. ``totalCnt=0`` with ``total=8`` or
  ``hasNext=false`` with ``hasNextPage=true``), makes the empty claim
  unprovable (the item fails instead of being listed).  An empty item has no
  anchors, so the service needs this list to tell “已证实为空” apart from
  “未扫描/失败”.
* Dates: v6 ``feedbackDate`` (e.g. "2025年9月26日") and ``createTime`` ("9月26日")
  carry no clock time, so the Review is flagged ``date_only=True`` with a
  date-at-midnight CN stamp (no invented time of day); an exact timestamp
  (13-digit ms or ISO with a clock) is preferred where present. A row whose
  date cannot be read is dropped and invalidates its page (never a fake
  complete empty page).
* An ``appendedFeed`` in v6 has no id of its own: the append Review shares the
  parent's real feed_id (keyed by ``rate_type="append"``), never a made-up id.

Every bridge reply carries the extension's ``who``/``whoAfter`` account
snapshot: the ``uid`` must be identical before and after each request and
unchanged across the whole scan (a change fails as ``identity_unverified``).
Risk-control codes stop the scan immediately with ``risk``.
"""
from __future__ import annotations

from contextlib import contextmanager
from datetime import datetime
import hashlib
import json
import os
import re
import threading
import time
from urllib.parse import urlencode, urlsplit

from . import review_bridge
from .config import CN
from .reviews import (
    LOGIN_CODES, RISK_CODES, Review, ReviewFailure, Scan, _int, _json, _mapping, _masked_buyer, _media,
    _source_id, _source_time, _stamp, _taobao_item_id, _text, _valid_key,
)

# 发射台：淘宝商品页的 robots.txt，与扩展 SITES 的键一致（该域放行 h5api 评价接口 GET）。
LAUNCH = "https://item.taobao.com/robots.txt"
API = "mtop.taobao.rate.detaillist.get"
VERSION = "6.0"
URL = f"https://h5api.m.taobao.com/h5/{API}/{VERSION}/"
APP_KEY = "12574478"
JSV = "2.7.5"
TOKEN_COOKIE = "_m_h5_tk"
INSTANCE_ENV = "MIAO_REVIEW_TAOBAO_INSTANCE"   # 可选：指定专属淘宝（买家）浏览器实例号

PAGE_SIZE = 20
MAX_PAGES = 2            # 每个商品最多读最新 2 页（40 条）；「最新页」语义
MAX_ITEMS = 30           # 单次扫描最多商品数，超出的按 partial 报告
_MAX_REQUESTS = MAX_ITEMS * (MAX_PAGES + 1) + 6   # 请求硬上限（含令牌 / 引导）

_MAX_TEXT = 2000
_MAX_TITLE = 200
_TOKEN_CODES = {"FAIL_SYS_TOKEN_EMPTY", "FAIL_SYS_TOKEN_EXPIRED", "FAIL_SYS_TOKEN_EXOIRED"}
_RISK = RISK_CODES | {
    "FAIL_SYS_ILLEGAL_ACCESS", "FAIL_SYS_USER_VALIDATE2", "FAIL_SYS_FLOWLIMIT",
    "FAIL_SYS_TRAFFIC_LIMIT", "FAIL_SYS_RGV587", "FAIL_SYS_EXCESSIVE_ACCESS",
    "SYSTEM_BUSY", "FAIL_SYS_ACCESS_TOKEN_EMPTY",
}
_FEED_ID = re.compile(r"[0-9A-Za-z_:-]{1,64}")
_DAY_HINT = re.compile(r"[0-9]{1,3}[ ]?天")
_MAX_RESULT_BYTES = 4 * 1024 * 1024
_LOGIN_HOSTS = {"login.taobao.com", "login.tmall.com", "passport.taobao.com",
                "login.m.taobao.com", "passport.alibaba.com"}


# ---- fixed-code classification (no provider text is ever kept) ----

def _check_platform(reply: dict) -> None:
    if reply.get("landed"):
        try:
            target = urlsplit(reply["landed"])
        except (ValueError, TypeError, AttributeError):
            raise ReviewFailure("risk") from None
        if target.hostname in _LOGIN_HOSTS:
            raise ReviewFailure("login")
        raise ReviewFailure("risk")
    if reply.get("redirectedAway") or reply.get("status") in (403, 429):
        raise ReviewFailure("risk")
    if reply.get("notLanded") or reply.get("status") == 401:
        raise ReviewFailure("login")


def _ret_codes(reply: dict) -> set:
    """MTOP ``ret`` codes (bare, before ``::``) from a reply's JSON body, or an empty set.

    Read from the body regardless of the HTTP status: a 503/403 that still
    carries a risk code is a risk signal, not a plain fetch failure.
    """
    text = reply.get("text")
    if not isinstance(text, str) or len(text) > _MAX_RESULT_BYTES:
        return set()
    try:
        payload = json.loads(text)
    except (ValueError, TypeError, RecursionError):
        return set()
    ret = payload.get("ret") if isinstance(payload, dict) else None
    if not isinstance(ret, list) or not ret or not all(isinstance(code, str) for code in ret):
        return set()
    return {code.split("::", 1)[0] for code in ret}


def _classify_codes(codes: set) -> None:
    """Fixed-code classification: risk first, then login (incl. token), else nothing."""
    if codes & _RISK:
        raise ReviewFailure("risk")
    if (codes & LOGIN_CODES) or (codes & _TOKEN_CODES):
        raise ReviewFailure("login")


def _envelope(reply: dict) -> dict:
    """Parse the MTOP JSON body; map ret codes onto fixed failure codes."""
    codes = _ret_codes(reply)
    _classify_codes(codes)          # a risk code wins even on a non-200 status
    if reply.get("error") or reply.get("status") != 200:
        raise ReviewFailure("fetch_failed")
    if not codes:
        raise ReviewFailure("fetch_failed")
    try:
        payload = json.loads(reply.get("text"))
    except (ValueError, TypeError, RecursionError):
        raise ReviewFailure("fetch_failed") from None
    if codes != {"SUCCESS"} or not isinstance(payload.get("data"), dict):
        raise ReviewFailure("fetch_failed")
    return payload["data"]


# ---- request construction (pure) ----

def _sign(token: str, timestamp: str, data: str) -> str:
    source = f"{token}&{timestamp}&{APP_KEY}&{data}".encode("utf-8")
    return hashlib.md5(source, usedforsecurity=False).hexdigest()


def detail_job(item_id: str, current: int, token: str, timestamp: str) -> dict:
    """One read-only GET of one item's public reviews (no seller session).

    v6.0 body: ``auctionNumId`` + ``itemId`` (both the numeric item), ``pageNo``
    and ``pageSize``, plus ``orderType="feedbackdate"`` — the one value
    measured to give newest-first order (``orderType=1``/``time``/``latest``
    or leaving it out returns a shuffled order). No ``rateType`` filter (it
    is a 1/0/-1 rating, not a filter: passing ``rateType=0`` returns nothing)
    and no ``status`` field.
    """
    if not _taobao_item_id(item_id):
        raise ValueError("无效的商品 ID")
    if type(current) is not int or not 1 <= current <= MAX_PAGES:
        raise ValueError("无效的评价页码")
    data = _json({
        "auctionNumId": item_id, "itemId": item_id,
        "pageNo": current, "pageSize": PAGE_SIZE, "orderType": "feedbackdate",
    })
    query = urlencode({
        "jsv": JSV, "appKey": APP_KEY, "t": timestamp, "sign": _sign(token, timestamp, data),
        "api": API, "v": VERSION, "type": "originaljson", "dataType": "json", "data": data,
    })
    return {"launch": LAUNCH, "url": f"{URL}?{query}", "method": "GET", "noRetry": True}


def token_job() -> dict:
    """Read the MTOP signing token cookie through the bridge (value never leaves memory)."""
    return {"launch": LAUNCH, "cookie": TOKEN_COOKIE}


# ---- response parsing ----

def _containers(data: dict) -> tuple[dict, ...]:
    """Every supported response container, outer first: data, rateDetail, result.

    The gateway shapes we accept carry their payload either at the top level or
    under ``rateDetail`` / ``result``. Every field (rows, total, pagination
    flags) is read from *all* of them — never from one container for rows and
    another for the total — so contradicting metadata can be caught.
    """
    holders = [data]
    for key in ("rateDetail", "result"):
        holder = data.get(key)
        if isinstance(holder, dict):
            holders.append(holder)
    return tuple(holders)


def _window_rows(data: dict) -> list:
    """The review rows: ``rateList`` from any supported container.

    If more than one container carries a ``rateList`` and they disagree, the
    rows are not trusted (``fetch_failed``).
    """
    found: list | None = None
    for holder in _containers(data):
        rows = holder.get("rateList")
        if isinstance(rows, list):
            if found is not None and rows != found:
                raise ReviewFailure("fetch_failed")
            found = rows
    if found is None:
        raise ReviewFailure("fetch_failed")
    return found


_TOTAL_NAMES = ("totalCnt", "totalCount", "total", "rateCount")


def _totals(data: dict) -> tuple[int, ...]:
    """Every item-total value present, from every supported container.

    All total aliases are collected (no first-match): ``totalCnt=0`` and
    ``total=8`` in the same container is a contradiction, not a winner.
    """
    out: list[int] = []
    for holder in _containers(data):
        for name in _TOTAL_NAMES:
            value = _int(holder.get(name))
            if value is not None:
                out.append(value)
    return tuple(out)


def _page_meta_ok(data: dict, current: int) -> bool:
    """If the gateway echoes page metadata (v6: pageNo/pageSize), it must match.

    Missing metadata is fine (older shapes). A mismatched page number means we
    got another page's rows, which must not be treated as this page.
    """
    for holder in _containers(data):
        page_no = _int(holder.get("pageNo") if holder.get("pageNo") is not None
                       else holder.get("currentPage"))
        if page_no is not None and page_no != current:
            return False
        size = _int(holder.get("pageSize"))
        if size is not None and size != PAGE_SIZE:
            return False
    return True


def _flag(value: object) -> bool | None:
    """A boolean flag from a gateway field (bool, 0/1, "true"/"false") or None."""
    if type(value) is bool:
        return value
    if type(value) is int:
        return value != 0
    if isinstance(value, str) and value.strip():
        low = value.strip().lower()
        if low in ("true", "1"):
            return True
        if low in ("false", "0"):
            return False
    return None


def _has_next_values(data: dict) -> tuple[bool, ...]:
    """Every ``hasNext`` / ``hasNextPage`` flag present, from every container.

    Both aliases are collected in a container (no first-match):
    ``hasNext=false`` with ``hasNextPage=true`` contradicts itself.
    """
    out: list[bool] = []
    for holder in _containers(data):
        for name in ("hasNext", "hasNextPage"):
            flag = _flag(holder.get(name))
            if flag is not None:
                out.append(flag)
    return tuple(out)


def _has_next(data: dict) -> bool | None:
    """The agreed ``hasNext`` flag, or None when absent or contradicted."""
    flags = _has_next_values(data)
    if flags and len(set(flags)) == 1:
        return flags[0]
    return None


def _total_pages(data: dict) -> tuple[int, ...]:
    """Every ``totalPage`` value present, from every container."""
    out: list[int] = []
    for holder in _containers(data):
        value = _int(holder.get("totalPage"))
        if value is not None:
            out.append(value)
    return tuple(out)


def _claimed_empty(data: dict) -> bool:
    """The page *claims* to be empty: zero count, no next page or zero pages."""
    return (0 in _totals(data) or False in _has_next_values(data)
            or 0 in _total_pages(data))


def _contradicted(data: dict) -> bool:
    """A positive count / next page / page count, or disagreements on a field."""
    totals, flags, pages = _totals(data), _has_next_values(data), _total_pages(data)
    if any(t > 0 for t in totals) or True in flags or any(p > 0 for p in pages):
        return True
    return len(set(totals)) > 1 or len(set(flags)) > 1 or len(set(pages)) > 1


def _confirmed_empty(data: dict) -> bool:
    """An empty first page is only 空页 when the gateway proves it.

    Evidence: ``total == 0`` or ``hasNext == false`` (or ``totalPage == 0``),
    and nothing may contradict that claim — not a positive total, a positive
    ``hasNext`` or a positive ``totalPage`` in any response container
    (``data``, ``rateDetail``, ``result``), and not any total / ``hasNext`` /
    ``totalPage`` values that disagree, whether across containers or across
    aliases in one container (``totalCnt`` vs ``total``, ``hasNext`` vs
    ``hasNextPage``).  A zero-row page without such explicit evidence (a
    bare/near-empty envelope from a failed or truncated reply) is NOT an empty
    item: never let it masquerade as a verified empty page.
    """
    if _contradicted(data):
        return False
    return _claimed_empty(data)


def _entry_feed(entry: dict) -> str | None:
    for name in ("rateId", "id", "feedId"):
        value = _source_id(entry.get(name))
        if value is not None and _FEED_ID.fullmatch(value):
            return value
    return None


_DATE_CN = re.compile(r"(20[0-9]{2})\s*[-/年.]\s*(\d{1,2})\s*[-/月.]\s*(\d{1,2})\s*日?")
_DATE_MD = re.compile(r"^\s*(\d{1,2})\s*月\s*(\d{1,2})\s*日?")


def _cn_date_stamp(raw: str) -> str | None:
    """A date-only Chinese date ("2025年9月26日", "9月26日", "2025-09-26") -> ISO stamp.

    Date-only means midnight CN — we do NOT pretend a more precise time was
    given. (A "9月26日" without a year is read as this year, or last year if
    that lands in the future.)
    """
    value = raw.strip()
    if not value:
        return None
    m = _DATE_CN.search(value)
    if m:
        y, mo, d = int(m.group(1)), int(m.group(2)), int(m.group(3))
    else:
        m = _DATE_MD.match(value)
        if not m:
            return None
        y = datetime.now(CN).year
        mo, d = int(m.group(1)), int(m.group(2))
        cand = _try_date(y, mo, d)
        if cand is None:
            return None
        if cand > datetime.now(CN):
            cand = _try_date(y - 1, mo, d)
        return _stamp(cand) if cand else None
    cand = _try_date(y, mo, d)
    return _stamp(cand) if cand else None


def _try_date(y: int, mo: int, d: int):
    try:
        return datetime(y, mo, d, tzinfo=CN)
    except ValueError:
        return None


def _entry_when(entry: dict) -> tuple[str | None, bool]:
    """(normalised ISO timestamp, date_only) for the review date.

    v6.0 gives ``feedbackDate`` (e.g. "2025年9月26日") and ``createTime``
    (e.g. "9月26日") — both date-only (no clock time), so ``date_only`` is
    True. If another shape carries an exact timestamp (ms epoch or ISO with a
    clock), that one wins and ``date_only`` is False. We never invent a time
    of day and never turn a month-day into the wrong year.
    """
    exact = None
    date_only: str | None = None
    for name in ("feedbackDate", "createTime", "rateTime", "gmtCreate", "date"):
        raw = entry.get(name)
        if type(raw) is int and 10**12 <= raw < 10**13:
            exact = exact or _source_time(raw)
            continue
        if isinstance(raw, str):
            stripped = raw.strip()
            if stripped.isdigit() and 12 <= len(stripped) <= 13:
                exact = exact or _source_time(int(stripped))
                continue
            parsed = _source_time(raw)
            if parsed:
                exact = exact or parsed
                continue
            stamp = _cn_date_stamp(stripped)
            if stamp and date_only is None:
                date_only = stamp
    if exact:
        return exact, False
    if date_only:
        return date_only, True
    return None, False


def _entry_stamp(entry: dict) -> str | None:
    """One normalised ISO timestamp for the review date, or None when unreadable."""
    return _entry_when(entry)[0]


def _entry_time(entry: dict) -> float:
    """ms sort key derived from the same stamp; unknown time sorts strictly last."""
    stamp = _entry_stamp(entry)
    return _millis(stamp) if stamp else float("-inf")


def _millis(stamp: str) -> float:
    try:
        return datetime.fromisoformat(stamp).timestamp() * 1000
    except (ValueError, OverflowError):
        return float("-inf")


def _content(entry: dict) -> str | None:
    value = (_text(entry.get("feedback")) or _text(entry.get("appendedFeedback"))
             or _text(entry.get("content")) or _text(entry.get("rateContent")))
    if value is None:
        return None
    value = value.strip()[:_MAX_TEXT]
    return value or None


def _as_list(value):
    """v6 payloads sometimes carry a JSON string where a list is expected."""
    if isinstance(value, list):
        return value
    if isinstance(value, str) and value.lstrip().startswith("["):
        try:
            parsed = json.loads(value)
        except (ValueError, TypeError, RecursionError):
            return []
        return parsed if isinstance(parsed, list) else []
    return []


def _media_from(entry: dict) -> list[dict]:
    """Buyer photos (``feedPicPathList`` / ``photoList``) and video -> reviews._media shape."""
    out = []
    for key in ("feedPicPathList", "photos", "images", "photoList"):
        photos = entry.get(key)
        if isinstance(photos, str):
            photos = _as_list(photos)
        if isinstance(photos, list):
            for photo in photos:
                if isinstance(photo, str):
                    out.append({"thumbnail": photo})
                elif isinstance(photo, dict):
                    out.append({"thumbnail": photo.get("url") or photo.get("thumbnail"),
                                "mp4Url": photo.get("mp4Url") or photo.get("videoUrl")})
    video = entry.get("video")
    if isinstance(video, str):
        try:
            video = json.loads(video) if video.lstrip().startswith("{") else None
        except (ValueError, TypeError, RecursionError):
            video = None
    if isinstance(video, dict):
        out.append({"thumbnail": (video.get("coverUrl") or video.get("cover")
                                  or video.get("poster") or video.get("img")),
                    "mp4Url": video.get("cloudVideoUrl") or video.get("mp4Url") or video.get("url")})
    return _media(out)


def _days(entry: dict) -> int | None:
    """Days between the main review and its append (v6 ``intervalDay``)."""
    for name in ("intervalDay", "days", "appendDays", "createTimeInterval"):
        raw = entry.get(name)
        value = _int(raw)
        if value is None and isinstance(raw, str) and _DAY_HINT.fullmatch(raw.strip()):
            value = _int(raw.strip().rstrip("天").strip())
        if value is not None and 0 <= value <= 365:
            return value
    return None


def _buyer(entry: dict) -> str | None:
    for name in ("reduceUserNick", "userNick", "userName", "buyerName", "nick"):
        value = _masked_buyer(entry.get(name))
        if value is not None:
            return value
    return None


def _nested_append(entry: dict) -> dict | None:
    """v6 ``appendedFeed`` (may be a JSON string) or the older nested shapes."""
    for name in ("appendedFeed", "appendRate", "appendComment"):
        nested = entry.get(name)
        if isinstance(nested, str) and nested.lstrip().startswith("{"):
            try:
                nested = json.loads(nested)
            except (ValueError, TypeError, RecursionError):
                continue
        if isinstance(nested, dict) and nested:
            return nested
    return None


def _parse_row(item_id: str, entry: object) -> list[Review]:
    """One 评价 row -> main Review (+ optional nested 追评). No fabrication: a row
    without a real feed ID, or a main without a real date, yields nothing."""
    entry = _mapping(entry)
    feed_id = _entry_feed(entry)
    if feed_id is None:
        return []
    occurred, date_only = _entry_when(entry)
    if occurred is None:
        return []
    common = {
        "item_id": item_id,
        "item_title": (_text(entry.get("auctionTitle")) or _text(entry.get("itemTitle"))
                       or _text(entry.get("title")) or "")[:_MAX_TITLE] or None,
        "order_id": _source_id(entry.get("orderId")),
        "main_order_id": _source_id(entry.get("mainOrderId")),
        "buyer_masked": _buyer(entry),
        "emotion_code": None,      # 官网公开评价不提供官方情感码，留空不猜
    }
    out = [Review({
        **common, "feed_id": feed_id, "rate_type": "main", "parent_feed_id": None,
        "labels_json": "[]", "content": _content(entry),
        "media_json": _json(_media_from(entry)), "occurred_at": occurred,
        "append_days": None,
    }, date_only=date_only)]
    nested = _nested_append(entry)
    if nested is not None:
        # v6 ``appendedFeed`` carries the append text/time but often no own id;
        # the append shares the parent feed_id (the store's key is
        # (shop, feed_id, rate_type)). If it does have its own id, use it.
        append_id = _entry_feed(nested) or feed_id
        append_at, append_date_only = _entry_when(nested)
        out.append(Review({
            **common, "feed_id": append_id, "rate_type": "append", "parent_feed_id": feed_id,
            "labels_json": "[]", "content": _content(nested),
            "media_json": _json(_media_from(nested)), "occurred_at": append_at,
            "append_days": _days(nested),
        }, date_only=append_date_only))
    return out


# ---- identity ----

def _identity(reply: dict, instance_id: str, expected: str | None) -> str:
    """Require ``instance`` + non-empty, unchanged ``who``/``whoAfter`` uid for this request.

    The extension omits ``whoAfter`` when uid did not change; its presence
    means the account changed mid-request (which includes a switch to a
    different buyer), so any ``whoAfter`` that is not the same uid fails.
    """
    if reply.get("instance") != instance_id:
        raise ReviewFailure("identity_unverified")
    who = reply.get("who")
    if not isinstance(who, dict):
        raise ReviewFailure("identity_unverified")
    uid = who.get("uid")
    if uid in ("", None):
        raise ReviewFailure("login")
    if not _valid_key(uid):
        raise ReviewFailure("identity_unverified")
    after = reply.get("whoAfter")
    if after is not None:
        if not isinstance(after, dict) or after.get("uid") != uid:
            raise ReviewFailure("identity_unverified")
    if expected is not None and uid != expected:
        raise ReviewFailure("identity_unverified")
    return uid


class _Session:
    """Sequential bridge calls for one scan: token read and newest-review pages."""

    def __init__(self, bridge, instance_id: str | None):
        self._bridge = bridge
        self.instance_id = instance_id   # None → probe mode; pinned from the first reply
        self.uid: str | None = None
        self._requests = 0
        self._bootstrap_used = False

    def _budget(self) -> None:
        self._requests += 1
        if self._requests > _MAX_REQUESTS:
            raise ReviewFailure("fetch_failed")

    def _submit(self, job: dict) -> dict:
        self._budget()
        reply = self._bridge.submit(job)
        if self.instance_id is None:
            # 探码模式：第一份回包报上的实例编号就是本次扫描的唯一实例，之后整个会话都认它。
            instance = reply.get("instance")
            if not isinstance(instance, str) or not _valid_key(instance):
                raise ReviewFailure("identity_unverified")
            self.instance_id = instance
        _check_platform(reply)
        self.uid = _identity(reply, self.instance_id, self.uid)
        return reply

    def token(self) -> str:
        reply = self._submit(token_job())
        if reply.get("error"):
            raise ReviewFailure("fetch_failed")
        value = reply.get("value")
        if value == "":
            return ""
        if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9]+_[0-9]+", value):
            raise ReviewFailure("fetch_failed")
        return value.split("_", 1)[0]

    def page(self, item_id: str, current: int, token: str, timestamp: str) -> dict:
        return _envelope(self._submit(detail_job(item_id, current, token, timestamp)))

    def bootstrap(self, item_id: str, timestamp: str) -> None:
        """One token-less GET: the gateway answers TOKEN_EMPTY and primes the cookie.

        Only the token codes are expected here. A risk code (even in a body on
        a non-200 status) stops the scan at once; a real login failure too.
        """
        if self._bootstrap_used:
            raise ReviewFailure("login")
        self._bootstrap_used = True
        reply = self._submit(detail_job(item_id, 1, "", timestamp))
        codes = _ret_codes(reply)
        if codes & _RISK:
            raise ReviewFailure("risk")
        if codes & _TOKEN_CODES:
            return   # expected token code; the caller re-reads the token next
        if codes & LOGIN_CODES:
            raise ReviewFailure("login")
        if reply.get("error"):
            raise ReviewFailure("fetch_failed")
        if reply.get("status") != 200 or codes != {"SUCCESS"}:
            raise ReviewFailure("fetch_failed")


@contextmanager
def _open_session(instance_id: str | None):
    """Machine-wide bridge lease + loopback server, locked to one Chrome instance.

    With a binding, only that instance's replies are accepted. Without one
    (买家实例未绑定), the loopback server runs in probe mode: the first
    extension that says hello is adopted and every later reply must carry
    that same ``instance`` (the server rejects any other announced instance).
    """
    try:
        lease = review_bridge.try_acquire_file_lock(review_bridge._lock_path())
    except OSError:
        raise ReviewFailure("bridge_unavailable") from None
    if lease is None:
        raise ReviewFailure("bridge_unavailable")
    bridge = None
    thread = None
    try:
        try:
            # 官网专用 server：显式允许 0.9.1 的取数桥（它放行 item.taobao.com 的
            # rate.detaillist.get GET 并同样回 who/whoAfter/instance，只是没有千牛）。
            # 千牛的最小版本 / 绑定探测 / 校验都不变（_MIN_VERSION 仍是 0.10.1）。
            bridge = review_bridge._BridgeServer(
                instance_id, probe=instance_id is None,
                min_version=review_bridge._TAOBAO_MIN_VERSION)
        except OSError:
            raise ReviewFailure("bridge_unavailable") from None
        thread = threading.Thread(target=bridge.serve_forever, kwargs={"poll_interval": 0.1}, daemon=True)
        thread.start()
        yield _Session(bridge, instance_id)
    finally:
        if bridge is not None:
            try:
                bridge.stop()
                # shutdown() 只停 serve_forever；server_close() 才释放监听端口。
                bridge.server_close()
            except Exception:  # noqa: BLE001 - teardown must not mask the scan result
                pass
        if thread is not None:
            thread.join(timeout=2)
        lease.close()


# ---- scan ----

def _normalize_items(item_ids: object) -> list[str]:
    """Dedupe and keep valid item ids — the same ``reviews._taobao_item_id`` rule
    (ASCII 1–20 digits) the service layer uses, so both sides agree on targets."""
    if not isinstance(item_ids, (list, tuple)):
        raise ReviewFailure("fetch_failed")
    out: list[str] = []
    seen: set = set()
    for raw in item_ids:
        if isinstance(raw, int) and not isinstance(raw, bool):
            raw = str(raw)
        if not _taobao_item_id(raw) or raw in seen:
            continue
        seen.add(raw)
        out.append(raw)
    return out


def _valid_page(rows: list, current: int, totals: tuple[int, ...], seen: set,
                item_id: str | None = None) -> bool:
    """A page is valid when its rows and the (cross-container) totals agree.

    ``totals`` is every total value the response containers carry (``_totals``).
    Containers disagreeing on the total is contradicting metadata → not valid.
    """
    if not isinstance(rows, list) or len(rows) > PAGE_SIZE:
        return False
    if len(set(totals)) > 1:
        return False
    if current == 1 and not rows and any(total not in (None, 0) for total in totals):
        return False
    for total in totals:
        # ``total`` may be an upper bound (a cap), so a shorter page is fine;
        # but more rows than the remaining total cannot be this page's rows.
        remaining = total - (current - 1) * PAGE_SIZE
        if len(rows) > max(0, remaining):
            return False
    page_ids = set()
    for entry in rows:
        if not isinstance(entry, dict):
            return False
        feed = _entry_feed(entry)
        # seen 里存的是 (feed_id, rate_type) 元组；主评的键是 (feed, "main")
        if feed is None or (feed, "main") in seen or feed in page_ids:
            return False
        if _entry_stamp(entry) is None:
            # 一行读不出可信时间 = 丢行；宁可把这页降级为 partial，也不报 complete。
            return False
        page_ids.add(feed)
        # 行内若带商品 ID，必须就是这次请求的商品（跨商品串行 = 这页不可信）
        if item_id is not None:
            row_item = None
            for name in ("auctionNumId", "itemId", "auctionId"):
                value = entry.get(name)
                if value is not None:
                    row_item = _source_id(value)
                    if row_item is not None:
                        break
            if row_item is not None and row_item != item_id:
                return False
    return True


def _scan_one(session: _Session, item_id: str, token: str,
              now_ms: str) -> tuple[str, list[Review], list[str]]:
    """One item's 最新页 (page 1, plus optional page 2) -> (outcome, reviews,
    anchor_feed_ids).

    The gateway page requested with ``orderType=feedbackdate`` is the item's
    最新页: a valid page 1 is already ``complete`` — a hot item having more
    than one page of reviews is not a failure, it just means this read is
    bounded to the newest page(s). When page 1 is full, page 2 is a
    best-effort extra read for a few more reviews; an invalid page 2 only
    shortens the extras and never downgrades a valid page 1.

    ``anchor_feed_ids``: every main review on the valid page 1 (their real
    feed ids, in page order) — the service layer uses all of them to tell
    same-day increments apart from older-known reviews.
    ``outcome``: ``complete`` (page 1 valid), ``empty`` (page 1 valid and
    confirmed zero rows: ``total == 0`` / ``hasNext == false`` evidence —
    ``empty_items`` evidence for the service layer), ``failed`` (page 1 not
    valid, or zero rows without that evidence).
    Risk / login / identity failures propagate and stop the whole scan.
    """
    collected: list[Review] = []
    seen: set = set()
    anchors: list[str] = []
    try:
        data = session.page(item_id, 1, token, now_ms)
    except ReviewFailure as exc:
        if exc.code in _GLOBAL_CODES:
            raise
        return "failed", collected, anchors
    try:
        rows = _window_rows(data)
    except ReviewFailure:
        return "failed", collected, anchors
    if not _page_meta_ok(data, 1) or not _valid_page(rows, 1, _totals(data), seen, item_id):
        return "failed", collected, anchors
    if not rows:
        if not _confirmed_empty(data):
            # 零行但无 total=0 / hasNext=false 等证据：不可信空结果，不当空页。
            return "failed", collected, anchors
        return "empty", collected, anchors

    anchors = _take_rows(item_id, rows, collected, seen)

    if len(rows) < PAGE_SIZE:
        return "complete", collected, anchors   # 最新页已看见全部评价
    if MAX_PAGES > 1:
        try:
            extra = session.page(item_id, 2, token, now_ms)
        except ReviewFailure as exc:
            if exc.code in _GLOBAL_CODES:
                raise
            return "complete", collected, anchors
        try:
            extra_rows = _window_rows(extra)
        except ReviewFailure:
            return "complete", collected, anchors
        if _page_meta_ok(extra, 2) and _valid_page(extra_rows, 2, _totals(extra), seen, item_id):
            _take_rows(item_id, extra_rows, collected, seen)
    return "complete", collected, anchors


def _take_rows(item_id: str, rows: list, collected: list[Review], seen: set) -> list[str]:
    """Parse rows once, add new reviews; return the main review feed ids in order."""
    mains: list[str] = []
    for entry in sorted(rows, key=_entry_time, reverse=True):
        decoded = _parse_row(item_id, entry)
        if not decoded:
            continue
        for review in decoded:
            key = (review.source["feed_id"], review.source["rate_type"])
            if key in seen:
                continue
            seen.add(key)
            collected.append(review)
            if review.source["rate_type"] == "main":
                mains.append(review.source["feed_id"])
    return mains


_STOP_CODES = ("risk", "identity_unverified", "login")          # 必须原样抛出，不回退
_BRIDGE_CODES = ("bridge_unavailable", "bridge_upgrade_required")  # 桥级掉线：有已得页时按 partial 收
_GLOBAL_CODES = _STOP_CODES + _BRIDGE_CODES


def _configured_instance(instance_id: str | None) -> str | None:
    """The browser instance this scan is pinned to.

    ``MIAO_REVIEW_TAOBAO_INSTANCE`` explicitly names a dedicated buyer-side
    Chrome instance, so it wins over the caller's Qianniu bridge instance.
    Without it, the caller's ``instance_id`` is used (or ``None`` = probe mode,
    adopt the first instance that answers). An env value that is set but not a
    valid instance key fails closed (``identity_unverified``).
    """
    raw = (os.environ.get(INSTANCE_ENV) or "").strip()
    if raw:
        if not _valid_key(raw):
            raise ReviewFailure("identity_unverified")
        return raw
    return instance_id


def scan_taobao(item_ids: list[str], *, instance_id: str | None = None) -> Scan:
    """Read the official Taobao reviews of ``item_ids`` (read-only, buyer side)."""
    items = _normalize_items(item_ids)
    if not items:
        raise ReviewFailure("fetch_failed")
    capped = len(items) > MAX_ITEMS
    items = items[:MAX_ITEMS]
    instance_id = _configured_instance(instance_id)
    if instance_id is not None and not _valid_key(instance_id):
        raise ReviewFailure("identity_unverified")

    collected: list[Review] = []
    anchors: list[tuple[str, str]] = []
    empty_items: list[str] = []   # 经验证为空首页（total=0 / hasNext=false）的商品
    complete = not capped
    any_page = False

    with _open_session(instance_id) as session:
        token = session.token()
        if not token:
            session.bootstrap(items[0], str(int(time.time() * 1000)))
            token = session.token()
            if not token:
                raise ReviewFailure("login")
        try:
            for item_id in items:
                outcome, reviews, item_anchors = _scan_one(
                    session, item_id, token, str(int(time.time() * 1000)))
                if outcome == "failed":
                    complete = False
                    continue
                any_page = True
                collected.extend(reviews)
                anchors.extend((item_id, feed) for feed in item_anchors)
                if outcome == "empty":
                    empty_items.append(item_id)
                elif outcome != "complete":
                    complete = False
        except ReviewFailure as exc:
            # 桥级 / 风控 / 身份故障是全局的：不必再对其余商品各等一次 60 秒超时。
            # 已拿到的有效页仍是部分覆盖，不丢掉；一页都没有就按原码抛出。
            if exc.code not in _BRIDGE_CODES or not any_page:
                raise
            return Scan("partial", anchors, collected, any_page,
                        empty_items=tuple(empty_items))

    if not any_page:
        raise ReviewFailure("fetch_failed")
    return Scan("complete" if complete else "partial", anchors, collected, any_page,
                empty_items=tuple(empty_items))
