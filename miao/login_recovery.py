"""Shared, explicitly bound browser. Never read or submit saved passwords."""
from __future__ import annotations

from datetime import datetime
import hashlib
import json
import os
import tempfile
import logging
from pathlib import Path
import time

from . import account_cache, auth, review_bridge, review_taobao, reviews
from .collection_lock import session_operation
from .config import CN
from .db import read_connection, write_connection

_NAMES = {"alimama": "万相台", "sycm": "生意参谋", "qianniu": "千牛", "taobao": "淘宝官网"}
_REASONS = {"challenge": "出现扫码、验证码或滑块，请在浏览器完成验证",
            "manual": "浏览器未完成自动登录，请手动登录",
            "risk": "平台要求安全验证，已停止自动尝试",
            "identity": "登录账号或浏览器与绑定不符",
            "bridge": "取数桥未响应或版本过低，请检查 0.10.3 及以上版本",
            "cooldown": "短时间内重复失效，已停止自动尝试",
            "verifying": "正在等待浏览器登录并核验账号"}


class Paused(Exception):
    def __init__(self, reason):
        self.reason = reason
        super().__init__(_REASONS.get(reason, "请检查绑定账号"))


def _file(path, platform_name=None):
    system = platform_name or auth.current_platform()
    if system not in auth.SUPPORTED_PLATFORMS:
        raise ValueError("未知系统")
    db = Path(path).expanduser().resolve()
    return db.with_name(db.name + "." + system + ".login.json")


def _read(path, platform_name=None):
    try:
        return json.loads(_file(path, platform_name).read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}


def _save(path, row):
    # The caller holds the collection lease. Some hourly collectors already
    # have an open SQLite write transaction, so never contend with it here.
    dest = _file(path)
    if not row:
        dest.unlink(missing_ok=True)
        return
    row["updated_at"] = datetime.now(CN).isoformat()
    fd, tmp = tempfile.mkstemp(dir=dest.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            json.dump(row, stream)
        os.replace(tmp, dest)
    finally:
        Path(tmp).unlink(missing_ok=True)


def status(path, platform_name=None):
    row = _read(path, platform_name)
    reason = row.get("reason")
    return {"reason": reason or "", "enabled": bool(row), "shop": row.get("shop", ""), "paused": bool(reason),
            "platform": _NAMES.get(row.get("source"), ""), "message": _REASONS.get(reason, ""),
            "updated_at": row.get("updated_at")}


def _binding(path, shop):
    with read_connection(path) as c:
        binding = reviews._read_binding(c, shop)
        if not reviews._valid_binding(binding) or not binding.uid:
            raise Paused("identity")
        reviews._require_single_shop(c, shop)
    if review_taobao._configured_instance(binding.instance_id) != binding.instance_id:
        raise Paused("identity")
    return binding


def _fingerprint(binding):
    return hashlib.sha256((binding.instance_id + "/" + binding.uid).encode()).hexdigest()


def _identify(binding, *, allow_expired=False, restore_cache=False):
    with review_taobao._open_session(binding.instance_id) as session:
        reply = session._bridge.submit({"journal": True}, timeout=38)
        restored = restore_cache and account_cache.restore(
            session._bridge, "shop", binding.instance_id, binding.uid, journal=reply)
        if restored:
            reply = session._bridge.submit({"journal": True}, timeout=38)
            allow_expired = False
        facts = review_bridge._journal_facts(reply)
    if facts["instance"] != binding.instance_id or not review_bridge._supported(facts["version"] or "", (0, 10, 3)):
        raise Paused("bridge")
    if facts["uid"] and facts["uid"] != binding.uid:
        raise Paused("identity")
    if facts["logged_in"] and facts["uid"] != binding.uid:
        raise Paused("identity")
    if not allow_expired and not facts["logged_in"]:
        raise Paused("manual")
    if not facts["logged_in"]:
        return None
    return {**({"restored": True} if restored else {}),
            "browser_binding": binding.instance_id, "browser": reply.get("browser"),
            "current": {"loggedIn": True, "uid": facts["uid"], "nick": facts["nick"]},
            "accounts": (reply.get("accounts") or {}).get("taobao", [])}


def operator(binding):
    try:
        return _identify(binding, allow_expired=True)
    except (review_bridge.BridgeProbeError, reviews.ReviewFailure, OSError):
        raise reviews.ReviewFailure("bridge_unavailable") from None
    except Paused as exc:
        raise reviews.ReviewFailure("identity_unverified" if exc.reason == "identity" else "bridge_unavailable") from None


@session_operation
def configure(path, shop, enabled):
    if type(enabled) is not bool:
        raise ValueError("登录恢复开关必须是布尔值")
    if not enabled:
        _save(path, {})
        return status(path)
    if _read(path):
        raise ValueError("已开启共享登录，请先完成验证或关闭开关")
    shop = reviews._key(shop, "shop")
    if auth.get_auth_config(path)["mode"] == "cookies":
        raise ValueError("请先将连接方式设为自动或浏览器插件")
    try:
        binding = _binding(path, shop)
        _identify(binding)
    except Paused as exc:
        raise ValueError(_REASONS[exc.reason]) from None
    except (reviews.ReviewFailure, review_bridge.BridgeProbeError, OSError):
        raise ValueError("请检查千牛绑定和取数桥连接") from None
    _save(path, {"shop": shop, "binding": _fingerprint(binding)})
    return status(path)


def selected(path, shop=None):
    row = _read(path)
    if not row:
        return None
    if shop and row["shop"] != shop:
        raise Paused("identity")
    try:
        binding = _binding(path, row["shop"])
    except reviews.ReviewFailure:
        raise Paused("identity") from None
    if _fingerprint(binding) != row["binding"]:
        raise Paused("identity")
    return binding


def pin(path, env):
    binding = selected(path)
    if binding:
        if env.get("TB_BROWSER") not in (None, "", binding.instance_id):
            raise Paused("identity")
        env.update(TB_BROWSER=binding.instance_id, ALIMAMA_MODE="extension", SYCM_MODE="extension")
        env.pop("TB_ACCOUNT", None)


def _stop(path, row, platform, reason):
    if row.get("reason") not in (None, "verifying"):
        raise Paused(row["reason"])
    row.update(source=platform, reason=reason)
    _save(path, row)
    try:
        from .notify import dispatch_notification
        dispatch_notification(path, "采集已暂停 · " + _NAMES[platform],
                              _REASONS[reason] + "。完成后到「账号与连接」点击一键检测。",
                              scene="sync_failure", event="sync_failure", level="timeSensitive")
    except Exception:
        logging.getLogger(__name__).warning("登录暂停通知未送达")
    raise Paused(reason)


def _assist(binding, platform):
    with review_taobao._open_session(binding.instance_id) as session:
        reply = session._bridge.submit({"loginAssist": platform}, timeout=52)
    state = reply.get("loginState")
    if state != "landed":
        raise Paused(state if state in ("challenge", "manual", "cooldown") else "bridge")


def _recover(path, row, platform, cancel):
    if time.time() - row.get("attempt", 0) < 120:
        _stop(path, row, platform, "cooldown")
    row.update(source=platform, reason="verifying", attempt=time.time())
    _save(path, row)
    try:
        binding = selected(path, row["shop"])
        account = _identify(binding, allow_expired=True, restore_cache=True)
        if cancel:
            cancel()
        if account and account.pop("restored", False):
            return account
        _assist(binding, platform)
        if cancel:
            cancel()
        return _identify(binding)
    except Paused as exc:
        _stop(path, row, platform, exc.reason)
    except (reviews.ReviewFailure, review_bridge.BridgeProbeError, OSError):
        _stop(path, row, platform, "bridge")
    finally:
        if row.get("reason") == "verifying":
            row.pop("reason")
            _save(path, row)


def run(path, shop, platform, operation, error_type, cancel=None):
    """Keep the current collection lease. Retry just the interrupted read once."""
    row = _read(path)
    if not row:
        return operation()
    if row.get("reason"):
        raise Paused(row["reason"])
    try:
        selected(path, shop)
    except Paused as exc:
        _stop(path, row, platform, exc.reason)
    for attempt in range(2):
        if cancel:
            cancel()
        try:
            return operation()
        except error_type as exc:
            code = getattr(exc, "category", getattr(exc, "code", None))
            if code in ("risk", "identity_unverified"):
                _stop(path, row, platform, "risk" if code == "risk" else "identity")
            if code != "login":
                raise
            if attempt:
                _stop(path, row, platform, "manual")
            _recover(path, row, platform, cancel)


def before_check(path, shop):
    row = _read(path)
    if not row:
        return
    binding = selected(path, shop)
    try:
        account = _identify(binding, allow_expired=True)
        if not account:
            if row.get("reason"):
                raise Paused("manual")
            return _recover(path, row, "qianniu", None)
        return account
    except (review_bridge.BridgeProbeError, reviews.ReviewFailure, OSError):
        raise Paused("bridge") from None
    except Paused as exc:
        if exc.reason == "identity" and not row.get("reason"):
            _stop(path, row, "qianniu", "identity")
        raise


def check_completed(path, diagnostics, *, retry=True):
    """Only an explicit, successful check may clear a manual hold."""
    row = _read(path)
    if not row or row["shop"] != diagnostics["shop"]:
        return
    checks = diagnostics["platforms"]
    if not row.get("reason"):
        for source, result in checks.items():
            if result["status"] in ("risk", "identity_unverified"):
                try:
                    _stop(path, row, source, "risk" if result["status"] == "risk" else "identity")
                except Paused:
                    return
        for source, result in checks.items():
            if result["status"] == "login":
                if retry:
                    return _recover(path, row, source, None)
                _stop(path, row, source, "manual")
        return
    if row.get("reason"):
        if not checks.get(row.get("source"), {}).get("ok"):
            return
        if any(x["status"] in ("risk", "identity_unverified", "login") for x in checks.values()):
            return
        try:
            _identify(selected(path, row["shop"]))
        except (Paused, reviews.ReviewFailure, review_bridge.BridgeProbeError, OSError):
            return
        row.pop("reason")
        _save(path, row)
        with write_connection(path) as conn:
            conn.execute("BEGIN IMMEDIATE")
            reviews._set_pause(conn, row["shop"], None, None)
