"""Restore a locally opted-in, already bound account on an empty bridge only."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

from . import review_bridge
from .reviews import ReviewFailure, _valid_key
from .task_control import check_cancel

CONFIG = Path.home() / ".miao-assistant" / "account-cache.json"


def _label(role, instance):
    try:
        config = json.loads(CONFIG.read_text(encoding="utf-8"))
    except (ValueError, OSError):
        return None
    row = config.get(role) if isinstance(config, dict) else None
    if not isinstance(row, dict) or row.get("instance") != instance:
        return None
    name = row.get("name")
    return name if _valid_key(name) else None


def configured_label(role, instance):
    """A local restore preference, never proof of a live or unexpired session."""
    return (_label(role, instance) or "") if instance else ""


def restore(bridge, role, instance, expected, *, journal=None):
    """Caller holds the bridge lease. Re-probe identity before any platform read."""
    label = _label(role, instance)
    if not label or role not in ("shop", "buyer") or not _valid_key(expected):
        return False
    if bridge.instance_id != instance or bridge.probe:
        return False
    check_cancel()
    if journal is None:
        journal = bridge.submit({"journal": True}, timeout=38)
    if not isinstance(journal, dict) or journal.get("error") or journal.get("instance") != instance:
        return False
    version = journal.get("version")
    if not isinstance(version, str) or not review_bridge._supported(version, (0, 10, 3)):
        return False
    current, saved = journal.get("current"), journal.get("accounts")
    if not isinstance(current, dict) or not isinstance(saved, dict):
        return False
    live, entries = current.get("taobao"), saved.get("taobao")
    if (not isinstance(live, dict) or live.get("loggedIn") is not False or live.get("uid") != ""
            or live.get("nick") or not isinstance(entries, list)):
        return False
    targets = [a for a in entries if isinstance(a, dict) and a.get("name") == label]
    if len(targets) != 1:
        return False
    target = targets[0]
    uid = target.get("uid")
    if (not _valid_key(uid) or target.get("expired") is not False or target.get("active")
            or target.get("scope") != "taobao"):
        return False
    identity = uid if role == "shop" else hashlib.sha256(uid.encode()).hexdigest()
    if identity != expected:
        return False
    check_cancel()
    reply = bridge.submit({"account": {"op": "use", "scope": "taobao", "name": label}}, timeout=60)
    account = reply.get("account") if isinstance(reply, dict) else None
    if (not isinstance(account, dict) or reply.get("error") or reply.get("instance") != instance
            or account.get("name") != label or account.get("uid") != uid or account.get("failed")):
        raise ReviewFailure("identity_unverified")
    return True
