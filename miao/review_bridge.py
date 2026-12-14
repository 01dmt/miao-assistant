"""Qianniu read-only review transport over the local Chrome extension bridge.

Each token and list result must include the bound instance and operator UID.
Tenant bindings require independent active tenant_id evidence both before and
after the request. For an explicitly dedicated single-shop UID binding, the
extension omits whoAfter when its two UID reads agree. Version 0.10.1 or newer
is required for gateway-scoped token reads and single-attempt POSTs.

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
from .reviews import (
    Identity, LOGIN_CODES, MAX_PAGES, PAGE_SIZE, PageReply, ReviewFailure, RISK_CODES, ShopBinding,
    _valid_key, _verify_identity,
)

_MIN_VERSION = (0, 10, 1)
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


def _json(value: object) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def _supported(version: str) -> bool:
    return bool(re.fullmatch(r"[0-9]{1,5}(?:\.[0-9]{1,5}){2,3}", version)
                and tuple(map(int, version.split(".")[:3])) >= _MIN_VERSION)


def _list_job(current: int, token: str, timestamp: str) -> dict:
    if type(current) is not int or not 1 <= current <= MAX_PAGES:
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
        if query.get("i") != [self.server.instance_id]:
            return self._reply(404)
        if not _supported(query.get("v", [""])[0]):
            self.server.reject_version(extension)
            return self._reply(426)
        if url.path == "/hello":
            if not self.server.handshake(extension):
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

    def __init__(self, instance_id: str, ports=_PORTS):
        self.instance_id = instance_id
        self.extension: str | None = None
        self._cv = threading.Condition()
        self._job: dict | None = None
        self._result: dict | None = None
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

    def handshake(self, extension: str) -> bool:
        with self._cv:
            if self._bad_version or self._closing or self.extension not in (None, extension):
                return False
            self.extension = extension
            return True

    def reject_version(self, extension: str) -> None:
        with self._cv:
            if self.extension in (None, extension):
                self._bad_version = True
                self._cv.notify_all()

    def submit(self, job: dict, timeout: float = _REQUEST_TIMEOUT) -> dict:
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
            return self._job

    def deliver(self, result: dict) -> bool:
        with self._cv:
            if (self._job is None or not self._claimed or self._result is not None or self._bad_version
                    or result.get("id") != self._job["id"] or result.get("instance") != self.instance_id):
                return False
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
