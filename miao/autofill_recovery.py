"""Tier-2 session recovery via Chromium's own saved-password autofill over local CDP.

Safety guardrails (strictly enforced):
1. Never reads, opens, or decrypts Login Data or any saved password store.
2. Strictly loopback-only CDP connections (127.0.0.1 / localhost).
3. Persisted 30-minute cooldown per (db_path, role) so retries cannot loop.
4. Immediate hard stop on any slider, CAPTCHA, SMS, QR, or risk challenge.
"""
from __future__ import annotations

import base64
import hashlib
import json
import logging
import os
import secrets
import socket
import struct
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

_LOGGER = logging.getLogger(__name__)

COOLDOWN_SECONDS = 1800
LOGIN_URL = "https://login.taobao.com/member/login.jhtml"
LOGIN_HOSTS = (
    "login.taobao.com",
    "havanalogin.taobao.com",
    "loginmyseller.taobao.com",
    "passport.taobao.com",
)
SUCCESS_HOSTS = (
    "myseller.taobao.com",
    "sycm.taobao.com",
    "one.alimama.com",
    "www.taobao.com",
    "www.tmall.com",
)
_CHALLENGE_KEYWORDS = (
    "请拖动滑块",
    "拖动下方滑块",
    "安全验证",
    "短信验证码",
    "手机扫码确认",
    "身份验证",
    "亲，小二正忙",
)
_WS_MAGIC = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"


def _normalize_role(role: str) -> str:
    value = str(role or "shop").strip().lower()
    if value not in ("shop", "buyer"):
        raise ValueError(f"不支持的浏览器角色：{role}")
    return value


def cooldown_file(db_path: Path | str, role: str = "shop") -> Path:
    role = _normalize_role(role)
    db = Path(db_path).expanduser().resolve()
    return db.with_name(f"{db.name}.{role}.autofill_recovery.json")


def get_cooldown_state(
    db_path: Path | str,
    role: str = "shop",
    *,
    cooldown_seconds: int = COOLDOWN_SECONDS,
    now: float | None = None,
) -> dict[str, Any]:
    path = cooldown_file(db_path, role)
    current = time.time() if now is None else float(now)
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raw = {}
    if not isinstance(raw, dict):
        raw = {}
    try:
        last_attempt = float(raw.get("last_attempt_at") or 0.0)
    except (TypeError, ValueError):
        last_attempt = 0.0
    last_reason = str(raw.get("last_reason") or "").strip()
    elapsed = current - last_attempt if last_attempt > 0 else float(cooldown_seconds) + 1.0
    in_cooldown = last_attempt > 0 and elapsed < max(int(cooldown_seconds), 0)
    remaining = max(0, int(cooldown_seconds - elapsed)) if in_cooldown else 0
    return {
        "in_cooldown": in_cooldown,
        "remaining_seconds": remaining,
        "last_reason": last_reason,
        "last_attempt_at": last_attempt,
    }


def reset_cooldown(db_path: Path | str, role: str = "shop") -> None:
    path = cooldown_file(db_path, role)
    try:
        path.unlink(missing_ok=True)
    except OSError:
        _LOGGER.warning("清理自动恢复冷却文件失败：%s", path, exc_info=True)


def _record_attempt(
    db_path: Path | str,
    role: str,
    reason: str,
    *,
    now: float | None = None,
) -> None:
    path = cooldown_file(db_path, role)
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "last_attempt_at": time.time() if now is None else float(now),
        "last_reason": str(reason or "").strip(),
    }
    fd, tmp_name = tempfile.mkstemp(prefix=".autofill-cooldown-", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(payload, fh, ensure_ascii=False)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp_name, path)
    finally:
        if os.path.exists(tmp_name):
            try:
                os.unlink(tmp_name)
            except OSError:
                pass


def _host_matches(url: str, hosts: tuple[str, ...]) -> bool:
    try:
        host = (urllib.parse.urlparse(str(url or "")).hostname or "").strip().lower()
    except Exception:
        return False
    if not host:
        return False
    return any(host == h or host.endswith("." + h) for h in hosts)


def _validate_local_ws_url(ws_url: str) -> tuple[str, int, str]:
    parsed = urllib.parse.urlparse(str(ws_url or "").strip())
    if parsed.scheme != "ws":
        raise ValueError(f"仅支持本地 ws:// CDP 连接：{ws_url}")
    host = (parsed.hostname or "").strip().lower()
    if host not in ("127.0.0.1", "localhost"):
        raise ValueError(f"拒绝连接非回环 CDP 地址：{host or ws_url}")
    port = parsed.port
    if not port or port <= 0 or port > 65535:
        raise ValueError(f"无效的 CDP 端口：{ws_url}")
    target_path = parsed.path or "/"
    if parsed.query:
        target_path = f"{target_path}?{parsed.query}"
    return host, int(port), target_path


class _LocalCdpClient:
    """Minimal stdlib RFC6455 WebSocket client restricted to loopback CDP."""

    def __init__(self, ws_url: str, *, timeout: float = 10.0) -> None:
        self.host, self.port, self.path = _validate_local_ws_url(ws_url)
        self.timeout = float(timeout)
        self._sock: socket.socket | None = None
        self._buf = bytearray()
        self._next_id = 1

    def connect(self) -> None:
        # Always dial 127.0.0.1 directly even when ws_url says "localhost" to avoid DNS rebinding.
        sock = socket.create_connection(("127.0.0.1", self.port), timeout=self.timeout)
        sock.settimeout(self.timeout)
        key = base64.b64encode(secrets.token_bytes(16)).decode("ascii")
        expected_accept = base64.b64encode(
            hashlib.sha1((key + _WS_MAGIC).encode("ascii")).digest()
        ).decode("ascii")
        req = (
            f"GET {self.path} HTTP/1.1\r\n"
            f"Host: {self.host}:{self.port}\r\n"
            "Upgrade: websocket\r\n"
            "Connection: Upgrade\r\n"
            f"Sec-WebSocket-Key: {key}\r\n"
            "Sec-WebSocket-Version: 13\r\n\r\n"
        ).encode("ascii")
        sock.sendall(req)
        header_buf = bytearray()
        while b"\r\n\r\n" not in header_buf:
            chunk = sock.recv(4096)
            if not chunk:
                sock.close()
                raise ConnectionError("CDP WebSocket 握手被提前关闭")
            header_buf.extend(chunk)
            if len(header_buf) > 65536:
                sock.close()
                raise ConnectionError("CDP WebSocket 握手响应头过长")
        sep = header_buf.index(b"\r\n\r\n")
        head_text = header_buf[:sep].decode("latin-1", errors="replace")
        rest = header_buf[sep + 4 :]
        lines = head_text.split("\r\n")
        if not lines or "101" not in lines[0]:
            sock.close()
            raise ConnectionError(f"CDP WebSocket 握手失败：{lines[0] if lines else ''}")
        headers: dict[str, str] = {}
        for line in lines[1:]:
            if ":" in line:
                k, v = line.split(":", 1)
                headers[k.strip().lower()] = v.strip()
        if headers.get("sec-websocket-accept") != expected_accept:
            sock.close()
            raise ConnectionError("CDP WebSocket 握手 Accept 校验失败")
        self._sock = sock
        self._buf = bytearray(rest)

    def close(self) -> None:
        sock = self._sock
        self._sock = None
        if sock is not None:
            try:
                self._send_frame(0x8, b"", sock_override=sock)
            except Exception:
                pass
            try:
                sock.close()
            except Exception:
                pass

    def __enter__(self) -> "_LocalCdpClient":
        self.connect()
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self.close()

    def _recv_exact(self, n: int) -> bytes:
        assert self._sock is not None
        while len(self._buf) < n:
            chunk = self._sock.recv(max(4096, n - len(self._buf)))
            if not chunk:
                raise ConnectionError("CDP WebSocket 连接已断开")
            self._buf.extend(chunk)
        out = bytes(self._buf[:n])
        del self._buf[:n]
        return out

    def _send_frame(self, opcode: int, payload: bytes, *, sock_override: socket.socket | None = None) -> None:
        sock = sock_override or self._sock
        if sock is None:
            raise ConnectionError("CDP WebSocket 未连接")
        mask = secrets.token_bytes(4)
        length = len(payload)
        header = bytearray([0x80 | (opcode & 0x0F)])
        if length < 126:
            header.append(0x80 | length)
        elif length < 65536:
            header.append(0x80 | 126)
            header.extend(struct.pack("!H", length))
        else:
            header.append(0x80 | 127)
            header.extend(struct.pack("!Q", length))
        header.extend(mask)
        masked = bytes(b ^ mask[i % 4] for i, b in enumerate(payload))
        sock.sendall(bytes(header) + masked)

    def _recv_message(self) -> str:
        fragments = bytearray()
        while True:
            b1, b2 = self._recv_exact(2)
            fin = bool(b1 & 0x80)
            opcode = b1 & 0x0F
            masked = bool(b2 & 0x80)
            length = b2 & 0x7F
            if length == 126:
                length = struct.unpack("!H", self._recv_exact(2))[0]
            elif length == 127:
                length = struct.unpack("!Q", self._recv_exact(8))[0]
            mask = self._recv_exact(4) if masked else b""
            payload = self._recv_exact(length) if length else b""
            if masked:
                payload = bytes(b ^ mask[i % 4] for i, b in enumerate(payload))
            if opcode == 0x9:  # ping -> pong
                self._send_frame(0xA, payload)
                continue
            if opcode == 0xA:  # pong
                continue
            if opcode == 0x8:  # close
                raise ConnectionError("CDP WebSocket 收到关闭帧")
            fragments.extend(payload)
            if fin:
                return fragments.decode("utf-8", errors="replace")

    def send(self, method: str, params: dict[str, Any] | None = None, *, timeout: float = 10.0) -> dict[str, Any]:
        if self._sock is None:
            raise ConnectionError("CDP WebSocket 未连接")
        self._sock.settimeout(timeout)
        msg_id = self._next_id
        self._next_id += 1
        req = {"id": msg_id, "method": method, "params": params or {}}
        self._send_frame(0x1, json.dumps(req, ensure_ascii=False).encode("utf-8"))
        deadline = time.monotonic() + timeout
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError(f"CDP 请求超时：{method}")
            self._sock.settimeout(remaining)
            raw = self._recv_message()
            data = json.loads(raw)
            if data.get("id") != msg_id:
                continue
            if "error" in data and data["error"]:
                err = data["error"]
                msg = err.get("message") if isinstance(err, dict) else str(err)
                raise RuntimeError(f"CDP 错误({method})：{msg}")
            result = data.get("result")
            return result if isinstance(result, dict) else {}

    def evaluate(self, expression: str, *, timeout: float = 10.0) -> Any:
        res = self.send(
            "Runtime.evaluate",
            {"expression": expression, "returnByValue": True, "awaitPromise": True},
            timeout=timeout,
        )
        remote = res.get("result")
        if isinstance(remote, dict):
            return remote.get("value")
        return None

    def click_at(self, x: float, y: float) -> None:
        fx, fy = float(x), float(y)
        self.send("Input.dispatchMouseEvent", {"type": "mouseMoved", "x": fx, "y": fy})
        self.send(
            "Input.dispatchMouseEvent",
            {"type": "mousePressed", "x": fx, "y": fy, "button": "left", "clickCount": 1},
        )
        self.send(
            "Input.dispatchMouseEvent",
            {"type": "mouseReleased", "x": fx, "y": fy, "button": "left", "clickCount": 1},
        )


class _NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


_LOCAL_HTTP_OPENER = urllib.request.build_opener(
    urllib.request.ProxyHandler({}),
    _NoRedirectHandler(),
)


def _open_cdp_tab(debug_port: int, url: str, *, timeout: float = 6.0) -> tuple[str, str]:
    encoded = urllib.parse.quote(url, safe="")
    endpoint = f"http://127.0.0.1:{int(debug_port)}/json/new?{encoded}"
    last_err: Exception | None = None
    for method in ("PUT", "GET"):
        req = urllib.request.Request(endpoint, method=method)
        try:
            with _LOCAL_HTTP_OPENER.open(req, timeout=timeout) as resp:
                data = json.loads(resp.read().decode("utf-8"))
            if isinstance(data, dict) and data.get("webSocketDebuggerUrl"):
                return str(data.get("id") or ""), str(data["webSocketDebuggerUrl"])
        except urllib.error.HTTPError as exc:
            last_err = exc
            if exc.code == 405 and method == "PUT":
                continue
            raise
        except Exception as exc:
            last_err = exc
            if method == "PUT":
                continue
            raise
    raise RuntimeError(f"无法创建临时 CDP 登录页：{last_err}")


def _close_cdp_tab(debug_port: int, target_id: str) -> None:
    if not target_id:
        return
    url = f"http://127.0.0.1:{int(debug_port)}/json/close/{urllib.parse.quote(target_id, safe='')}"
    for method in ("PUT", "GET"):
        try:
            req = urllib.request.Request(url, method=method)
            with _LOCAL_HTTP_OPENER.open(req, timeout=3.0):
                return
        except Exception:
            continue


_INSPECT_FORM_JS = """(() => {
  const idEl = document.querySelector('#fm-login-id, input[name="fm-login-id"]');
  const pwEl = document.querySelector('#fm-login-password, input[name="fm-login-password"]');
  const btn = document.querySelector('button.password-login, button[type="submit"], .fm-submit');
  const rId = idEl ? idEl.getBoundingClientRect() : null;
  const rBtn = btn ? btn.getBoundingClientRect() : null;
  return {
    url: location.href,
    idRect: rId && rId.width > 0 && rId.height > 0 ? { x: rId.x + rId.width / 2, y: rId.y + rId.height / 2 } : null,
    btnRect: rBtn && rBtn.width > 0 && rBtn.height > 0 ? { x: rBtn.x + rBtn.width / 2, y: rBtn.y + rBtn.height / 2 } : null,
    idLen: idEl ? (idEl.value || '').length : 0,
    pwLen: pwEl ? (pwEl.value || '').length : 0,
  };
})()"""

_CHECK_VALUES_JS = """(() => {
  const idEl = document.querySelector('#fm-login-id, input[name="fm-login-id"]');
  const pwEl = document.querySelector('#fm-login-password, input[name="fm-login-password"]');
  return {
    idLen: idEl ? (idEl.value || '').length : 0,
    pwLen: pwEl ? (pwEl.value || '').length : 0,
  };
})()"""

_FIND_AGREE_JS = """(() => {
  const btns = [...document.querySelectorAll('button')];
  const agree = btns.find((b) => (b.innerText || '').trim() === '同意');
  if (!agree) return null;
  const r = agree.getBoundingClientRect();
  if (r.width <= 0 || r.height <= 0) return null;
  return { x: r.x + r.width / 2, y: r.y + r.height / 2 };
})()"""

_INSPECT_RESULT_JS = """(() => {
  const challengeNode = document.querySelector(
    '#nc_1_n1z, .nc_iconfont, .baxia-dialog, iframe[src*="punish"], iframe[src*="baxia"], iframe[src*="iv/"], iframe[src*="validate"]'
  );
  const bodyText = (document.body?.innerText || '').replace(/\\s+/g, ' ').slice(0, 400);
  return {
    url: location.href,
    hasChallengeNode: !!challengeNode,
    bodyText,
  };
})()"""


def attempt_cdp_autofill_login(
    debug_port: int,
    *,
    db_path: Path | str,
    role: str = "shop",
    login_url: str = LOGIN_URL,
    wait_form_seconds: float = 2.5,
    wait_result_seconds: float = 7.0,
    cooldown_seconds: int = COOLDOWN_SECONDS,
    now: float | None = None,
) -> dict[str, Any]:
    """Attempt one bounded Tier-2 recovery using Chromium's saved-password autofill."""
    role = _normalize_role(role)
    if not isinstance(debug_port, int) or isinstance(debug_port, bool) or debug_port <= 0 or debug_port > 65535:
        return {"ok": False, "reason": "invalid_port", "message": "缺少有效的本地浏览器调试端口"}

    cd = get_cooldown_state(db_path, role, cooldown_seconds=cooldown_seconds, now=now)
    if cd["in_cooldown"]:
        return {
            "ok": False,
            "reason": "cooldown",
            "remaining_seconds": cd["remaining_seconds"],
            "last_reason": cd["last_reason"],
            "message": "自动恢复冷却中，请稍后或手动打开登录窗",
        }

    target_id = ""
    try:
        target_id, ws_url = _open_cdp_tab(debug_port, login_url)
        with _LocalCdpClient(ws_url, timeout=10.0) as cdp:
            cdp.send("Runtime.enable")
            cdp.send("Page.enable")
            if wait_form_seconds > 0:
                time.sleep(wait_form_seconds)

            form = cdp.evaluate(_INSPECT_FORM_JS) or {}
            cur_url = str(form.get("url") or "")
            if cur_url and not _host_matches(cur_url, LOGIN_HOSTS) and _host_matches(cur_url, SUCCESS_HOSTS):
                return {"ok": True, "reason": "already_logged_in", "landed_url": cur_url}

            # Check for any challenge BEFORE clicking submit or agreement.
            pre_res = cdp.evaluate(_INSPECT_RESULT_JS) or {}
            pre_text = str(pre_res.get("bodyText") or "")
            if bool(pre_res.get("hasChallengeNode")) or any(kw in pre_text for kw in _CHALLENGE_KEYWORDS):
                _record_attempt(db_path, role, "challenge", now=now)
                return {
                    "ok": False,
                    "reason": "challenge",
                    "message": "检测到滑块或安全验证，已停止自动尝试，请打开登录窗手动完成验证",
                }

            id_rect = form.get("idRect")
            btn_rect = form.get("btnRect")
            if not isinstance(id_rect, dict) or not isinstance(btn_rect, dict):
                _record_attempt(db_path, role, "form_missing", now=now)
                return {
                    "ok": False,
                    "reason": "form_missing",
                    "message": "未找到登录表单，请打开登录窗手动登录",
                }

            # Record attempt BEFORE clicking so even mid-flight errors enforce 30-min cooldown.
            _record_attempt(db_path, role, "attempting", now=now)

            cdp.click_at(id_rect["x"], id_rect["y"])
            time.sleep(min(0.6, max(0.05, wait_form_seconds / 4.0)))
            vals = cdp.evaluate(_CHECK_VALUES_JS) or {}
            if int(vals.get("idLen") or 0) <= 0 or int(vals.get("pwLen") or 0) <= 0:
                _record_attempt(db_path, role, "no_saved_password", now=now)
                return {
                    "ok": False,
                    "reason": "no_saved_password",
                    "message": "未检测到浏览器已保存的账号密码，请打开登录窗手动登录",
                }

            cdp.click_at(btn_rect["x"], btn_rect["y"])
            time.sleep(min(1.5, max(0.1, wait_result_seconds / 4.0)))
            mid_res = cdp.evaluate(_INSPECT_RESULT_JS) or {}
            mid_text = str(mid_res.get("bodyText") or "")
            if bool(mid_res.get("hasChallengeNode")) or any(kw in mid_text for kw in _CHALLENGE_KEYWORDS):
                _record_attempt(db_path, role, "challenge", now=now)
                return {
                    "ok": False,
                    "reason": "challenge",
                    "message": "检测到滑块或安全验证，已停止自动尝试，请打开登录窗手动完成验证",
                }
            agree_rect = cdp.evaluate(_FIND_AGREE_JS)
            if isinstance(agree_rect, dict) and "x" in agree_rect and "y" in agree_rect:
                cdp.click_at(agree_rect["x"], agree_rect["y"])

            deadline = time.monotonic() + max(0.2, float(wait_result_seconds))
            poll_interval = min(0.5, max(0.05, float(wait_result_seconds) / 10.0))
            while True:
                res = cdp.evaluate(_INSPECT_RESULT_JS) or {}
                res_url = str(res.get("url") or "")
                body_text = str(res.get("bodyText") or "")
                has_challenge = bool(res.get("hasChallengeNode")) or any(
                    kw in body_text for kw in _CHALLENGE_KEYWORDS
                )
                if has_challenge:
                    _record_attempt(db_path, role, "challenge", now=now)
                    return {
                        "ok": False,
                        "reason": "challenge",
                        "message": "检测到滑块或安全验证，已停止自动尝试，请打开登录窗手动完成验证",
                    }
                if res_url and not _host_matches(res_url, LOGIN_HOSTS) and _host_matches(res_url, SUCCESS_HOSTS):
                    _record_attempt(db_path, role, "recovered", now=now)
                    return {
                        "ok": True,
                        "reason": "recovered",
                        "landed_url": res_url,
                    }
                if time.monotonic() >= deadline:
                    break
                time.sleep(poll_interval)

            _record_attempt(db_path, role, "unconfirmed", now=now)
            return {
                "ok": False,
                "reason": "unconfirmed",
                "message": "自动恢复未确认成功，请打开登录窗手动登录",
            }
    except Exception as exc:
        _LOGGER.warning("二级自动填充恢复异常：%s", exc)
        return {
            "ok": False,
            "reason": "error",
            "message": f"自动恢复调用失败：{exc}",
        }
    finally:
        _close_cdp_tab(debug_port, target_id)
