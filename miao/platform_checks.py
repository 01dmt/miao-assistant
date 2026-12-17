"""Read-only platform diagnostics, run only under the explicit account check lease."""
from __future__ import annotations

from datetime import datetime
import re
import sqlite3
import time

from . import review_bridge, review_taobao, reviews
from ._base_query import _default_shop
from .config import CN
from .db import read_connection

_MESSAGES = {
    "ok": "登录有效", "login": "需重新登录", "risk": "触发风控",
    "identity_unverified": "账号不匹配", "bridge_unavailable": "取数桥未连接",
    "bridge_upgrade_required": "需更新取数桥", "unbound": "请先绑定千牛",
    "no_item": "需先关注商品", "skipped": "暂未检测", "fetch_failed": "未能验证",
}


def browser_label(value):
    # Never forward arbitrary extension strings or identifiers to the UI.
    match = re.fullmatch(r"(Chrome|Edge|Ego(?: Lite)?|Firefox)(?: ([0-9]{1,4})(?:\.[0-9]{1,6}){0,4})?",
                         value if isinstance(value, str) else "")
    return " ".join(filter(None, match.groups())) if match else ""


def _result(code, browser="", method="取数桥", uid=""):
    return {"ok": code == "ok", "status": code, "summary": _MESSAGES.get(code, "未能验证"),
            "browser": browser, "method": method, "uid_masked": reviews._mask_uid(uid) if uid else "",
            "checked_at": datetime.now(CN).isoformat()}


def _probe(opener, check, browsers):
    client = None
    uid = ""
    try:
        with opener() as client:
            uid = check(client)
        code = "ok"
    except reviews.ReviewFailure as exc:
        code = exc.code if exc.code in _MESSAGES else "fetch_failed"
    except (OSError, ValueError):
        code = "fetch_failed"
    bridge = client._bridge if client else None
    label = browser_label(bridge.browser) if bridge else ""
    if label and bridge.instance_id:
        browsers[bridge.instance_id] = label
    return _result(code, label, uid=uid)


def _seller(client):
    # page() checks the bound instance, operator and tenant on both sides.
    page = client.page(1)
    _, _, valid = reviews._response_page(page.payload, 1)
    if not valid:
        raise reviews.ReviewFailure("fetch_failed")
    return page.after.operator_id


def _buyer(session, item):
    token = session.token()
    if not token:
        session.bootstrap(item, str(int(time.time() * 1000)))
        token = session.token()
        if not token:
            raise reviews.ReviewFailure("login")
    result, _, _ = review_taobao._scan_one(session, item, token, str(int(time.time() * 1000)))
    if result == "failed":
        raise reviews.ReviewFailure("fetch_failed")
    return session.uid


def check_platforms(db_path, shop, doctors, env, ready, listed):
    """Keep review identities separate from the two reporting tools' account."""
    with read_connection(db_path, row_factory=sqlite3.Row) as conn:
        shop = _default_shop(conn, shop)
        binding = reviews._read_binding(conn, shop)
        targets = reviews._taobao_targets(conn, shop)
    if not reviews._valid_binding(binding):
        binding = None
    browsers = {}
    seller = _result("unbound" if not binding else "skipped")
    buyer = _result("no_item" if not targets else "skipped")
    if ready and binding:
        seller = _probe(lambda: review_bridge.open_transport(binding), _seller, browsers)
    if ready and targets:
        try:
            instance = review_taobao._configured_instance(binding.instance_id if binding else None)
        except reviews.ReviewFailure:
            buyer = _result("identity_unverified")
        else:
            # A challenge or a missing shared bridge must not trigger a second attempt.
            if not (binding and instance == binding.instance_id and seller["status"] in
                    ("risk", "bridge_unavailable")):
                buyer = _probe(lambda: review_taobao._open_session(instance),
                               lambda session: _buyer(session, targets[0]), browsers)
    checks = {"qianniu": seller, "taobao": buyer}
    for key, row in doctors.items():
        mode = row.get("transport") or env.get(key.upper() + "_MODE")
        direct = mode == "cookies"
        label = "Chrome" if direct else browsers.get(env.get("TB_BROWSER"), "")
        if not label and env.get("TB_BROWSER") and env["TB_BROWSER"] == listed.get("browser_binding"):
            label = browser_label(listed.get("browser"))
        method = "直读" if direct else "取数桥" if mode == "extension" else "自动"
        status = "ok" if row["ok"] else {"login": "login", "bridge": "bridge_unavailable",
                                        "risk": "risk"}.get(row.get("category"), "fetch_failed")
        checks[key] = {**_result(status, label, method), "checked_at": row["checked_at"],
                       "detail": row["detail"]}
    return {"shop": shop, "checked_at": datetime.now(CN).isoformat(), "platforms": checks,
            "ready": all(row["ok"] for row in checks.values())}
