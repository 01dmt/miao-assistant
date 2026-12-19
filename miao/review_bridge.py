"""Qianniu read-only review transport over the local Chrome extension bridge.

Each token and list result must include the bound instance and operator UID.
Tenant bindings require independent active tenant_id evidence both before and
after the request. For an explicitly dedicated single-shop UID binding, the
extension omits whoAfter when its two UID reads agree. Version 0.10.1 or newer
is required for gateway-scoped token reads and single-attempt POSTs.

A server opened only for the buyer-side Taobao review scanner may pass
``min_version=_TAOBAO_MIN_VERSION`` (0.9.1): that bridge release whitelists the
item.taobao.com read-only rate.detaillist GET and reports who/whoAfter/instance
the same way — it just lacks Qianniu. The Qianniu minimum above is unchanged.

MIAO_REVIEW_TOKEN_LAUNCH=myseller moves only the signing-token read to the
existing myseller launch page. The list POST always uses the qn-only whitelist.
"""
from __future__ import annotations

from contextlib import contextmanager
import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import re
import threading
import time
from urllib.parse import parse_qs, urlencode, urlsplit
import uuid

from .collection_lock import try_acquire_file_lock
from . import mac_chrome
from .reviews import (
    Identity, LOGIN_CODES, PAGE_SIZE, PageReply, ReviewFailure, RISK_CODES, ShopBinding,
    _valid_key, _verify_identity,
)

_MIN_VERSION = (0, 10, 1)
MIN_VERSION_TEXT = ".".join(map(str, _MIN_VERSION))
# 官网（买家侧）专用 server 的最低版本：0.9.1 的取数桥明确放行 item.taobao.com 的
# mtop.taobao.rate.detaillist.get GET 并同样回 who/whoAfter/instance，唯独没有千牛。
# 只作用于官网专用 server，千牛的最小版本 / 绑定探测 / 校验都不变。
_TAOBAO_MIN_VERSION = (0, 9, 1)
_PORTS = range(47831, 47841)
_EXTENSION_IDS = {"gifdenhgccikkfbodclkdbohicghfhco", "ecahndljpkaakkjofejgcjnikikcemni"}
_QN = "https://qn.taobao.com/robots.txt"
_MYSELLER = "https://myseller.taobao.com/robots.txt"
_API = "mtop.rm.sellercenter.list.data.pc"
_URL = f"https://h5api.m.taobao.com/h5/{_API}/1.0/"
_APP_KEY = "12574478"
_TOKEN = "_m_h5_tk"
_TOKEN_CODES = {"FAIL_SYS_TOKEN_EMPTY", "FAIL_SYS_TOKEN_EXPIRED", "FAIL_SYS_TOKEN_EXOIRED"}
_RISK_CODES = RISK_CODES | {"FAIL_SYS_ILLEGAL_ACCESS", "FAIL_SYS_USER_VALIDATE2"}
_REQUEST_TIMEOUT = 60
_MAX_RESULT_BYTES = 8 * 1024 * 1024
# 探测要等插件自己找上门：插件空闲 10 分钟后改成 30 秒闹钟，所以至少留一个闹钟周期
_PROBE_TIMEOUT = 30.0


class BridgeProbeError(RuntimeError):
    """探测失败原因码；只带固定代码和版本号，不带原始 token / cookie / 内部细节。"""

    def __init__(self, code: str, version: str | None = None):
        self.code = code
        self.version = version
        super().__init__(code)


def _json(value: object) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def _supported(version: str, minimum: tuple = _MIN_VERSION) -> bool:
    return bool(re.fullmatch(r"[0-9]{1,5}(?:\.[0-9]{1,5}){2,3}", version)
                and tuple(map(int, version.split(".")[:3])) >= minimum)


def _list_job(current: int, token: str, timestamp: str) -> dict:
    if type(current) is not int or current != 1:
        raise ValueError("无效的评价页码")
    data = _json({"jsonBody": _json({
        "pageType": "rateWait4PC", "pagination": {"current": current, "pageSize": PAGE_SIZE},
    })})
    source = f"{token}&{timestamp}&{_APP_KEY}&{data}".encode("utf-8")
    signature = hashlib.md5(source, usedforsecurity=False).hexdigest()
    query = urlencode({"jsv": "2.7.2", "appKey": _APP_KEY, "t": timestamp, "sign": signature,
                       "api": _API, "v": "1.0", "type": "originaljson", "dataType": "json"})
    return {"launch": _QN, "url": f"{_URL}?{query}", "method": "POST", "form": True, "noRetry": True,
            "body": urlencode({"data": data})}


def _check_platform(reply: dict) -> None:
    # Redirect targets and provider error text can contain secrets. Retain only fixed codes.
    if reply.get("landed"):
        try:
            target = urlsplit(reply["landed"])
        except (ValueError, TypeError, AttributeError):
            raise ReviewFailure("risk") from None
        if target.hostname in {"login.taobao.com", "login.tmall.com", "passport.taobao.com",
                               "login.m.taobao.com"}:
            raise ReviewFailure("login")
        raise ReviewFailure("risk")
    if reply.get("redirectedAway") or reply.get("status") in (403, 429):
        raise ReviewFailure("risk")
    if reply.get("notLanded") or reply.get("status") == 401:
        raise ReviewFailure("login")


def _parse_envelope(reply: dict, *, bootstrap: bool = False) -> dict:
    try:
        payload = json.loads(reply.get("text"))
        ret = payload["ret"]
        if not isinstance(ret, list) or not ret or not all(isinstance(code, str) for code in ret):
            raise ValueError
    except (KeyError, ValueError, TypeError, RecursionError):
        raise ReviewFailure("fetch_failed") from None
    codes = {code.split("::", 1)[0] for code in ret}
    if codes & _RISK_CODES:
        raise ReviewFailure("risk")
    if codes & LOGIN_CODES or (not bootstrap and codes & _TOKEN_CODES):
        raise ReviewFailure("login")
    if reply.get("status") != 200 or reply.get("error"):
        raise ReviewFailure("fetch_failed")
    if bootstrap and codes <= _TOKEN_CODES:
        return payload
    if bootstrap or codes != {"SUCCESS"} or not isinstance(payload.get("data"), dict):
        raise ReviewFailure("fetch_failed")
    return payload


class _BridgeHandler(BaseHTTPRequestHandler):
    server: _BridgeServer

    def log_message(self, *args):
        pass

    def _extension(self) -> str | None:
        origin = self.headers.get("Origin")
        header = self.headers.get("X-Dmp-Bridge")
        if origin:
            extension = origin.removeprefix("chrome-extension://")
            if origin == f"chrome-extension://{extension}" and extension in _EXTENSION_IDS:
                if not header or header == extension:
                    return extension
            return None
        return header if header in _EXTENSION_IDS else None

    def _reply(self, status: int, payload: dict | None = None) -> None:
        data = _json(payload).encode() if payload is not None else b""
        self.send_response(status)
        if self._extension() and self.headers.get("Origin"):
            self.send_header("Access-Control-Allow-Origin", self.headers["Origin"])
            self.send_header("Access-Control-Allow-Private-Network", "true")
            if self.command == "OPTIONS":
                self.send_header("Access-Control-Allow-Methods", "GET, POST")
                self.send_header("Access-Control-Allow-Headers", "X-Dmp-Bridge, Content-Type")
        self.send_header("Content-Length", str(len(data)))
        if data:
            self.send_header("Content-Type", "application/json")
        self.end_headers()
        if data:
            self.wfile.write(data)

    def do_OPTIONS(self):
        self._reply(204 if self._extension() and self.headers.get("Origin") else 403)

    def do_GET(self):
        extension = self._extension()
        if not extension:
            return self._reply(403)
        url = urlsplit(self.path)
        if url.path not in {"/hello", "/next"}:
            return self._reply(404)
        query = parse_qs(url.query)
        announced = query.get("i", [""])[0]
        if self.server.instance_id is None:
            # 探测模式：还没绑定，不知道该认哪个实例编号，第一次 hello 报上来的就认它
            if url.path != "/hello" or not _valid_key(announced):
                return self._reply(404)
            self.server.adopt(announced)
        if announced != self.server.instance_id:
            return self._reply(404)
        version = query.get("v", [""])[0]
        if not _supported(version, self.server.min_version):
            self.server.reject_version(extension, version)
            return self._reply(426)
        if url.path == "/hello":
            if not self.server.handshake(extension, version):
                return self._reply(409)
            return self._reply(200, {"app": "qianniu-cli", "version": 1})
        if extension != self.server.extension:
            return self._reply(409)
        try:
            wait = min(20.0, max(0.0, float(query.get("wait", ["20"])[0])))
        except ValueError:
            return self._reply(400)
        job = self.server.take(wait)
        if job is None:
            return self._reply(204)
        self._reply(200, job)

    def do_POST(self):
        extension = self._extension()
        if not extension:
            return self._reply(403)
        if self.path != "/result":
            return self._reply(404)
        if extension != self.server.extension:
            return self._reply(409)
        try:
            size = int(self.headers.get("Content-Length", "0"))
            if not 0 < size <= _MAX_RESULT_BYTES:
                return self._reply(413)
            self.connection.settimeout(5)
            result = json.loads(self.rfile.read(size))
            if not isinstance(result, dict):
                raise ValueError
        except (OSError, ValueError, RecursionError):
            return self._reply(400)
        if not self.server.deliver(result):
            return self._reply(404)
        self._reply(200, {})


class _BridgeServer(ThreadingHTTPServer):
    """One target and one in-flight job. Reconnects never requeue a claimed job."""

    daemon_threads = True

    def __init__(self, instance_id: str | None, ports=_PORTS, *, probe: bool = False,
                 min_version: tuple = _MIN_VERSION):
        self.instance_id = instance_id
        self.probe = probe
        self.min_version = min_version
        self.version: str | None = None
        self.rejected_version: str | None = None
        self.extension: str | None = None
        self._cv = threading.Condition()
        self._job: dict | None = None
        self._result: dict | None = None
        self.browser = None
        self._claimed = False
        self._bad_version = False
        self._closing = False
        for port in ports:
            try:
                super().__init__(("127.0.0.1", port), _BridgeHandler)
                break
            except OSError:
                continue
        else:
            raise ReviewFailure("bridge_unavailable")

    def adopt(self, instance_id: str) -> None:
        """探测模式：认下第一个来敲门的插件实例编号（绑定后按这个编号定向取数）。"""
        with self._cv:
            if self.instance_id is None:
                self.instance_id = instance_id

    def handshake(self, extension: str, version: str | None = None) -> bool:
        with self._cv:
            if self._bad_version or self._closing or self.extension not in (None, extension):
                return False
            self.extension = extension
            self.version = version or self.version
            self._cv.notify_all()
            return True

    def reject_version(self, extension: str, version: str | None = None) -> None:
        with self._cv:
            if self.extension in (None, extension):
                self._bad_version = True
                self.rejected_version = version or self.rejected_version
                self._cv.notify_all()

    def submit(self, job: dict, timeout: float = _REQUEST_TIMEOUT) -> dict:
        if not self.probe and not self.extension and timeout > 3 and mac_chrome.enabled(self.instance_id):
            # Give an already active extension the first chance to connect.
            started = time.monotonic()
            with self._cv:
                self._cv.wait_for(lambda: self.extension or self._bad_version or self._closing, 2.3)
                missing = not (self.extension or self._bad_version or self._closing)
            if missing:
                mac_chrome.wake(self.instance_id)
            timeout = max(0, timeout - (time.monotonic() - started))
        with self._cv:
            self._job = dict(job, id=uuid.uuid4().hex, to=self.instance_id)
            self._claimed = False
            self._result = None
            self._cv.notify_all()
            try:
                self._cv.wait_for(lambda: self._result is not None or self._bad_version or self._closing, timeout)
                if self._bad_version:
                    raise ReviewFailure("bridge_upgrade_required")
                if self._result is None:
                    raise ReviewFailure("bridge_unavailable")
                return self._result
            finally:
                self._job = None
                self._result = None

    def take(self, timeout: float) -> dict | None:
        with self._cv:
            self._cv.wait_for(lambda: (self._job is not None and not self._claimed)
                              or self._bad_version or self._closing, timeout)
            if self._job is None or self._claimed or self._bad_version or self._closing:
                return None
            self._claimed = True
            # 探测模式在 submit 时还不知道实例编号：交给插件时补上，协议里始终带明确目标
            return self._job if self._job.get("to") is not None else {**self._job, "to": self.instance_id}

    def deliver(self, result: dict) -> bool:
        with self._cv:
            if (self._job is None or not self._claimed or self._result is not None or self._bad_version
                    or result.get("id") != self._job["id"] or result.get("instance") != self.instance_id):
                return False
            self.browser = result.get("browser") or self.browser
            self._result = result
            self._cv.notify_all()
            return True

    def stop(self) -> None:
        with self._cv:
            self._closing = True
            self._cv.notify_all()
        self.shutdown()


class _Transport:
    def __init__(self, bridge: _BridgeServer, binding: ShopBinding, token_launch: str):
        self._bridge = bridge
        self._binding = binding
        self._token_launch = token_launch
        self._account: Identity | None = None
        self._bootstrap_attempted = False

    def _identities(self, reply: dict) -> tuple[Identity, Identity]:
        if reply.get("instance") != self._binding.instance_id:
            raise ReviewFailure("identity_unverified")
        before = reply.get("who")
        if not isinstance(before, dict):
            raise ReviewFailure("identity_unverified")
        uid = before.get("uid")
        if uid == "" and "whoAfter" not in reply:
            raise ReviewFailure("login")
        after = reply.get("whoAfter", before if self._binding.uid is not None else None)
        if not isinstance(after, dict):
            raise ReviewFailure("identity_unverified")
        tenant = before.get("tenant_id")
        if (tenant is not None and not _valid_key(tenant)) or after.get("tenant_id") != tenant:
            raise ReviewFailure("identity_unverified")
        identity = Identity(tenant, self._binding.instance_id, uid)
        after_identity = Identity(tenant, self._binding.instance_id, after.get("uid"))
        _verify_identity(identity, self._binding, self._account)
        _verify_identity(after_identity, self._binding, identity)
        self._account = identity
        return identity, after_identity

    def _token_and_identity(self) -> tuple[str, Identity]:
        reply = self._bridge.submit({"launch": self._token_launch, "cookie": _TOKEN})
        _check_platform(reply)
        identity, _ = self._identities(reply)
        cookie = reply.get("value")
        if reply.get("error"):
            raise ReviewFailure("fetch_failed")
        if cookie == "":
            return "", identity
        if not isinstance(cookie, str) or not re.fullmatch(r"[A-Za-z0-9]+_[0-9]+", cookie):
            raise ReviewFailure("fetch_failed")
        return cookie.split("_", 1)[0], identity

    def identity(self) -> Identity:
        return self._token_and_identity()[1]

    def _request_page(self, current: int, token: str) -> PageReply:
        job = _list_job(current, token, str(time.time_ns() // 1_000_000))
        reply = self._bridge.submit(job)
        _check_platform(reply)
        before, after = self._identities(reply)
        return PageReply(_parse_envelope(reply, bootstrap=not token), before, after)

    def page(self, current: int) -> PageReply:
        token, _ = self._token_and_identity()
        if not token:
            if self._bootstrap_attempted:
                raise ReviewFailure("login")
            self._bootstrap_attempted = True
            self._request_page(current, "")
            token, _ = self._token_and_identity()
            if not token:
                raise ReviewFailure("login")
        return self._request_page(current, token)


def _lock_path() -> Path:
    # Share the existing CLI's machine lock, even if TB_STATE_ROOT differs.
    if root := os.environ.get("TB_MACHINE_ROOT"):
        return Path(root).expanduser() / "bridge.lock"
    if os.name == "nt":
        base = os.environ.get("LOCALAPPDATA") or os.environ.get("APPDATA")
        return (Path(base) if base else Path.home() / "AppData" / "Local") / "taobao-cli" / "bridge.lock"
    return Path.home() / ".taobao-cli" / "bridge.lock"


def _journal_facts(reply: dict) -> dict:
    """只从插件的 journal 回包里取需要的字段：版本、实例编号、当前淘宝账号的编号与昵称。

    这条握手不打开页面、不发任何千牛接口请求，也不回传 cookie。
    """
    current = reply.get("current")
    account = current.get("taobao") if isinstance(current, dict) else None
    if not isinstance(account, dict):
        raise BridgeProbeError("probe_failed")
    uid, nick = account.get("uid"), account.get("nick")
    version, instance = reply.get("version"), reply.get("instance")
    return {
        "version": version if isinstance(version, str) else None,
        "instance": instance if isinstance(instance, str) and _valid_key(instance) else None,
        "uid": uid if isinstance(uid, str) and _valid_key(uid) else "",
        "nick": nick if isinstance(nick, str) and _valid_key(nick) else "",
        "logged_in": bool(account.get("loggedIn")) and bool(uid),
    }


def probe_bridge(*, timeout: float = _PROBE_TIMEOUT) -> dict:
    """只读握手探测：认出本机取数桥的版本、实例编号和当前登录的卖家账号。

    成功返回 {"version", "instance", "uid", "nick", "logged_in"}；
    失败抛 BridgeProbeError（bridge_unavailable / bridge_busy / bridge_upgrade_required / probe_failed）。
    """
    try:
        lease = try_acquire_file_lock(_lock_path())
    except OSError:
        raise BridgeProbeError("bridge_unavailable") from None
    if lease is None:
        raise BridgeProbeError("bridge_busy")
    try:
        bridge: _BridgeServer | None = None
        try:
            with _BridgeServer(None, probe=True) as bridge:
                thread = threading.Thread(target=bridge.serve_forever, kwargs={"poll_interval": 0.1}, daemon=True)
                thread.start()
                try:
                    reply = bridge.submit({"journal": True}, timeout=timeout)
                finally:
                    bridge.stop()
                    thread.join()
        except ReviewFailure as exc:
            if exc.code == "bridge_upgrade_required":
                raise BridgeProbeError("bridge_upgrade_required",
                                       bridge.rejected_version if bridge else None) from None
            raise BridgeProbeError("bridge_unavailable") from None
        except OSError:
            raise BridgeProbeError("bridge_unavailable") from None
        facts = _journal_facts(reply)
        facts["version"] = facts["version"] or (bridge.version if bridge else None)
        if not facts["version"] or not _supported(facts["version"]):
            raise BridgeProbeError("bridge_upgrade_required", facts["version"])
        if not facts["instance"]:
            raise BridgeProbeError("probe_failed")
        return facts
    finally:
        lease.close()


@contextmanager
def open_transport(binding: ShopBinding):
    token_launch_name = os.environ.get("MIAO_REVIEW_TOKEN_LAUNCH", "qn")
    token_launch = {"qn": _QN, "myseller": _MYSELLER}.get(token_launch_name)
    if token_launch is None:
        raise ReviewFailure("bridge_unavailable")
    try:
        lease = try_acquire_file_lock(_lock_path())
    except OSError:
        raise ReviewFailure("bridge_unavailable") from None
    if lease is None:
        raise ReviewFailure("bridge_unavailable")
    try:
        with _BridgeServer(binding.instance_id) as bridge:
            thread = threading.Thread(target=bridge.serve_forever, kwargs={"poll_interval": 0.1}, daemon=True)
            thread.start()
            try:
                yield _Transport(bridge, binding, token_launch)
            finally:
                bridge.stop()
                thread.join()
    finally:
        lease.close()
