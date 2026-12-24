from __future__ import annotations

import base64
import hashlib
import json
import socket
import struct
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

from miao import autofill_recovery

_WS_MAGIC = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"


class _MockCdpServer:
    """Pure-stdlib local HTTP + RFC6455 WebSocket mock for CDP autofill tests."""

    def __init__(self, scenario: str) -> None:
        self.scenario = scenario
        self.created_tabs = 0
        self.closed_tabs: list[str] = []
        self.clicks: list[tuple[float, float]] = []
        self._stop = threading.Event()
        self._ws_sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self._ws_sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self._ws_sock.bind(("127.0.0.1", 0))
        self._ws_sock.listen(5)
        self._ws_sock.settimeout(0.2)
        self.ws_port = self._ws_sock.getsockname()[1]

        parent = self

        class _Handler(BaseHTTPRequestHandler):
            def log_message(self, fmt, *args):
                return

            def _handle_new(self):
                parent.created_tabs += 1
                tid = f"tab-{parent.created_tabs}"
                body = json.dumps({
                    "id": tid,
                    "type": "page",
                    "webSocketDebuggerUrl": f"ws://127.0.0.1:{parent.ws_port}/devtools/page/{tid}",
                }).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def _handle_close(self):
                tid = self.path.rsplit("/", 1)[-1]
                parent.closed_tabs.append(tid)
                body = b"Target is closing"
                self.send_response(200)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_PUT(self):
                if self.path.startswith("/json/new"):
                    self._handle_new()
                elif self.path.startswith("/json/close/"):
                    self._handle_close()
                else:
                    self.send_response(404)
                    self.end_headers()

            def do_GET(self):
                self.do_PUT()

        self._http = HTTPServer(("127.0.0.1", 0), _Handler)
        self.http_port = self._http.server_address[1]
        self._http_thread = threading.Thread(target=self._http.serve_forever, daemon=True)
        self._ws_thread = threading.Thread(target=self._ws_loop, daemon=True)

    def __enter__(self) -> "_MockCdpServer":
        self._http_thread.start()
        self._ws_thread.start()
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self._stop.set()
        self._http.shutdown()
        self._http.server_close()
        try:
            self._ws_sock.close()
        except Exception:
            pass
        self._http_thread.join(timeout=2)
        self._ws_thread.join(timeout=2)

    def _ws_loop(self) -> None:
        while not self._stop.is_set():
            try:
                conn, _ = self._ws_sock.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            threading.Thread(target=self._serve_ws, args=(conn,), daemon=True).start()

    @staticmethod
    def _send_text(conn: socket.socket, text: str) -> None:
        data = text.encode("utf-8")
        length = len(data)
        header = bytearray([0x81])
        if length < 126:
            header.append(length)
        elif length < 65536:
            header.append(126)
            header.extend(struct.pack("!H", length))
        else:
            header.append(127)
            header.extend(struct.pack("!Q", length))
        conn.sendall(bytes(header) + data)

    @staticmethod
    def _recv_frame(conn: socket.socket) -> tuple[int, bytes]:
        def exact(n: int) -> bytes:
            buf = bytearray()
            while len(buf) < n:
                chunk = conn.recv(n - len(buf))
                if not chunk:
                    raise ConnectionError("eof")
                buf.extend(chunk)
            return bytes(buf)

        b1, b2 = exact(2)
        opcode = b1 & 0x0F
        masked = bool(b2 & 0x80)
        length = b2 & 0x7F
        if length == 126:
            length = struct.unpack("!H", exact(2))[0]
        elif length == 127:
            length = struct.unpack("!Q", exact(8))[0]
        mask = exact(4) if masked else b""
        payload = exact(length) if length else b""
        if masked:
            payload = bytes(b ^ mask[i % 4] for i, b in enumerate(payload))
        return opcode, payload

    def _serve_ws(self, conn: socket.socket) -> None:
        conn.settimeout(5.0)
        try:
            raw = b""
            while b"\r\n\r\n" not in raw:
                chunk = conn.recv(4096)
                if not chunk:
                    return
                raw += chunk
            headers = {}
            for line in raw.decode("latin-1").split("\r\n")[1:]:
                if ":" in line:
                    k, v = line.split(":", 1)
                    headers[k.strip().lower()] = v.strip()
            key = headers["sec-websocket-key"]
            accept = base64.b64encode(hashlib.sha1((key + _WS_MAGIC).encode("ascii")).digest()).decode("ascii")
            resp = (
                "HTTP/1.1 101 Switching Protocols\r\n"
                "Upgrade: websocket\r\n"
                "Connection: Upgrade\r\n"
                f"Sec-WebSocket-Accept: {accept}\r\n\r\n"
            ).encode("ascii")
            conn.sendall(resp)

            stage = "login"
            while True:
                opcode, payload = self._recv_frame(conn)
                if opcode == 0x8:
                    break
                msg = json.loads(payload.decode("utf-8"))
                mid = msg["id"]
                method = msg["method"]
                params = msg.get("params") or {}
                if method == "Input.dispatchMouseEvent":
                    if params.get("type") == "mousePressed":
                        x, y = float(params["x"]), float(params["y"])
                        self.clicks.append((x, y))
                        if abs(x - 100) < 5:
                            stage = "focused"
                        elif abs(x - 200) < 5:
                            stage = "agreed_modal" if self.scenario == "recover" else self.scenario
                        elif abs(x - 300) < 5:
                            stage = "recovered"
                    self._send_text(conn, json.dumps({"id": mid, "result": {}}))
                elif method == "Runtime.evaluate":
                    expr = str(params.get("expression") or "")
                    val = {}
                    if "btnRect" in expr:
                        val = {
                            "url": "https://login.taobao.com/havanaone/login/login.htm",
                            "idRect": {"x": 100, "y": 100},
                            "btnRect": {"x": 200, "y": 200},
                            "idLen": 0,
                            "pwLen": 0,
                        }
                    elif "idLen" in expr and "pwLen" in expr:
                        if self.scenario == "no_password":
                            val = {"idLen": 0, "pwLen": 0}
                        else:
                            val = {"idLen": 10, "pwLen": 15}
                    elif "同意" in expr:
                        val = {"x": 300, "y": 300} if stage == "agreed_modal" else None
                    elif "hasChallengeNode" in expr:
                        if stage == "recovered":
                            val = {
                                "url": "https://myseller.taobao.com/home.htm/QnworkbenchHome/",
                                "hasChallengeNode": False,
                                "bodyText": "天猫商家中心",
                            }
                        elif stage == "challenge":
                            val = {
                                "url": "https://login.taobao.com/havanaone/login/login.htm",
                                "hasChallengeNode": True,
                                "bodyText": "请拖动滑块完成安全验证",
                            }
                        else:
                            val = {
                                "url": "https://login.taobao.com/havanaone/login/login.htm",
                                "hasChallengeNode": False,
                                "bodyText": "登录",
                            }
                    self._send_text(conn, json.dumps({"id": mid, "result": {"result": {"value": val}}}))
                else:
                    self._send_text(conn, json.dumps({"id": mid, "result": {}}))
        except Exception:
            return
        finally:
            try:
                conn.close()
            except Exception:
                pass


class TestAutofillRecovery(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.db = Path(self._tmp.name) / "miao.sqlite3"

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_recover_with_autofill_and_agreement_modal(self) -> None:
        with _MockCdpServer("recover") as srv:
            res = autofill_recovery.attempt_cdp_autofill_login(
                srv.http_port,
                db_path=self.db,
                role="shop",
                wait_form_seconds=0.05,
                wait_result_seconds=0.5,
                now=1000.0,
            )
            self.assertTrue(res["ok"])
            self.assertEqual(res["reason"], "recovered")
            self.assertIn("myseller.taobao.com", res["landed_url"])
            self.assertEqual(srv.closed_tabs, ["tab-1"])
            self.assertEqual(len(srv.clicks), 3)  # focus + submit + agree

    def test_challenge_immediately_stops_and_sets_cooldown(self) -> None:
        with _MockCdpServer("challenge") as srv:
            res = autofill_recovery.attempt_cdp_autofill_login(
                srv.http_port,
                db_path=self.db,
                role="shop",
                wait_form_seconds=0.05,
                wait_result_seconds=0.5,
                now=2000.0,
            )
            self.assertFalse(res["ok"])
            self.assertEqual(res["reason"], "challenge")
            self.assertIn("滑块", res["message"])
            self.assertEqual(srv.closed_tabs, ["tab-1"])

            # Second attempt within 30 minutes is blocked before touching CDP
            res2 = autofill_recovery.attempt_cdp_autofill_login(
                srv.http_port,
                db_path=self.db,
                role="shop",
                wait_form_seconds=0.05,
                wait_result_seconds=0.5,
                now=2100.0,
            )
            self.assertFalse(res2["ok"])
            self.assertEqual(res2["reason"], "cooldown")
            self.assertEqual(srv.created_tabs, 1)

            # Manual login resets cooldown
            autofill_recovery.reset_cooldown(self.db, "shop")
            state = autofill_recovery.get_cooldown_state(self.db, "shop", now=2100.0)
            self.assertFalse(state["in_cooldown"])

    def test_no_saved_password_does_not_click_submit(self) -> None:
        with _MockCdpServer("no_password") as srv:
            res = autofill_recovery.attempt_cdp_autofill_login(
                srv.http_port,
                db_path=self.db,
                role="shop",
                wait_form_seconds=0.05,
                wait_result_seconds=0.5,
                now=3000.0,
            )
            self.assertFalse(res["ok"])
            self.assertEqual(res["reason"], "no_saved_password")
            self.assertEqual(len(srv.clicks), 1)  # only focus click, never submit
            self.assertEqual(srv.closed_tabs, ["tab-1"])

    def test_rejects_non_loopback_ws_url(self) -> None:
        with self.assertRaises(ValueError):
            autofill_recovery._validate_local_ws_url("ws://192.168.1.20:9222/devtools/page/1")
        with self.assertRaises(ValueError):
            autofill_recovery._validate_local_ws_url("wss://127.0.0.1:9222/devtools/page/1")


if __name__ == "__main__":
    unittest.main()
