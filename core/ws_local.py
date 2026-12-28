"""Pure Python stdlib RFC 6455 WebSocket server & client strictly bound to localhost.

Zero third-party dependencies, 100% MIT clean-room:
  - Supports text/binary frames up to 64-bit extended lengths & fragmented continuation frames.
  - Supports Ping (0x9), Pong (0xA), and Close (0x8) control frames.
  - Enforces strict localhost-only hosts (`127.0.0.1`, `localhost`, `::1`).
"""

from __future__ import annotations

import base64
import contextlib
import hashlib
import json
import secrets
import socket
import struct
import threading
import time
from typing import Any, Callable, Optional
from urllib.parse import urlparse

WS_MAGIC_GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"

OP_CONTINUATION = 0x0
OP_TEXT = 0x1
OP_BINARY = 0x2
OP_CLOSE = 0x8
OP_PING = 0x9
OP_PONG = 0xA

DEFAULT_MAX_PAYLOAD_BYTES = 8 * 1024 * 1024
LOCALHOST_NAMES = frozenset({"127.0.0.1", "localhost", "::1"})


def assert_localhost_host(host: str) -> str:
    """Reject any non-localhost host to preserve VieForge's local-only security boundary."""
    clean = (host or "").strip().lower().strip("[]")
    if clean not in LOCALHOST_NAMES:
        raise ValueError(f"WebSocket endpoint must bind/connect strictly to localhost, got {host!r}.")
    return clean


def is_allowed_localhost_host_header(host_header: str) -> bool:
    """Validate an HTTP `Host` header against loopback targets to prevent DNS rebinding."""
    clean = (host_header or "").strip().lower()
    if not clean:
        return False
    if any(ch in clean for ch in (" ", "\t", "/", "\\", "@", ",")):
        return False
    if clean.startswith("["):
        if "]" not in clean:
            return False
        host_part, rest = clean[1:].split("]", 1)
        if rest == "":
            port_part = ""
        elif rest.startswith(":"):
            port_part = rest[1:]
            if not port_part:
                return False
        else:
            return False
    elif clean.count(":") == 1:
        host_part, port_part = clean.split(":", 1)
        if not port_part:
            return False
    else:
        host_part, port_part = clean, ""
    if host_part not in LOCALHOST_NAMES:
        return False
    if port_part:
        if not port_part.isdigit():
            return False
        port_num = int(port_part)
        if not (1 <= port_num <= 65535):
            return False
    return True


def compute_accept_key(sec_websocket_key: str) -> str:
    """Compute RFC 6455 Section 4.2.2 Sec-WebSocket-Accept header value."""
    raw = (sec_websocket_key.strip() + WS_MAGIC_GUID).encode("ascii")
    # RFC 6455 mandates SHA-1 strictly as a protocol handshake token (not cryptographic secrecy).
    digest = hashlib.sha1(raw, usedforsecurity=False).digest()
    return base64.b64encode(digest).decode("ascii")


def build_server_upgrade_response(sec_websocket_key: str) -> bytes:
    """Build raw HTTP/1.1 101 Switching Protocols response bytes."""
    accept = compute_accept_key(sec_websocket_key)
    return (
        "HTTP/1.1 101 Switching Protocols\r\n"
        "Upgrade: websocket\r\n"
        "Connection: Upgrade\r\n"
        f"Sec-WebSocket-Accept: {accept}\r\n"
        "\r\n"
    ).encode("ascii")


def _apply_mask(data: bytes, mask_key: bytes) -> bytes:
    if not data:
        return b""
    out = bytearray(data)
    m0, m1, m2, m3 = mask_key[0], mask_key[1], mask_key[2], mask_key[3]
    for idx in range(len(out)):
        mod = idx & 3
        if mod == 0:
            out[idx] ^= m0
        elif mod == 1:
            out[idx] ^= m1
        elif mod == 2:
            out[idx] ^= m2
        else:
            out[idx] ^= m3
    return bytes(out)


def encode_frame(
    payload: bytes,
    *,
    opcode: int = OP_TEXT,
    masked: bool = False,
    fin: bool = True,
) -> bytes:
    """Encode a single RFC 6455 WebSocket frame."""
    first = (0x80 if fin else 0x00) | (opcode & 0x0F)
    length = len(payload)
    mask_bit = 0x80 if masked else 0x00

    header = bytearray([first])
    if length < 126:
        header.append(mask_bit | length)
    elif length <= 0xFFFF:
        header.append(mask_bit | 126)
        header.extend(struct.pack("!H", length))
    else:
        header.append(mask_bit | 127)
        header.extend(struct.pack("!Q", length))

    if masked:
        mask_key = secrets.token_bytes(4)
        header.extend(mask_key)
        header.extend(_apply_mask(payload, mask_key))
    else:
        header.extend(payload)
    return bytes(header)


class _BufferedSocketReader:
    """Exact-byte reader over a socket that preserves bytes read past HTTP headers."""

    def __init__(self, sock: socket.socket, initial: bytes = b"") -> None:
        self._sock = sock
        self._buf = bytearray(initial)

    def _fill_to(self, n: int, *, deadline: float | None = None) -> None:
        while len(self._buf) < n:
            if deadline is not None:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise TimeoutError("Timed out waiting for WebSocket frame.")
                self._sock.settimeout(max(0.001, min(remaining, 0.25)))
            try:
                chunk = self._sock.recv(max(4096, n - len(self._buf)))
            except TimeoutError:
                if deadline is not None and time.monotonic() < deadline:
                    continue
                raise
            if not chunk:
                raise EOFError("WebSocket connection closed while reading frame.")
            self._buf.extend(chunk)
            if deadline is not None and len(self._buf) < n and time.monotonic() >= deadline:
                raise TimeoutError("Timed out waiting for WebSocket frame.")

    def read_exact(self, n: int, *, deadline: float | None = None) -> bytes:
        self._fill_to(n, deadline=deadline)
        out = bytes(self._buf[:n])
        del self._buf[:n]
        return out

    def slice_at(self, offset: int, n: int, *, deadline: float | None = None) -> bytes:
        self._fill_to(offset + n, deadline=deadline)
        return bytes(self._buf[offset : offset + n])

    def consume(self, n: int) -> None:
        del self._buf[:n]


def read_frame(
    reader: _BufferedSocketReader,
    *,
    max_payload_bytes: int = DEFAULT_MAX_PAYLOAD_BYTES,
    deadline: float | None = None,
) -> tuple[int, bytes, bool]:
    """Read one RFC 6455 frame atomically without consuming bytes on timeout."""
    hdr = reader.slice_at(0, 2, deadline=deadline)
    offset = 2
    b1, b2 = hdr[0], hdr[1]
    fin = bool(b1 & 0x80)
    opcode = b1 & 0x0F
    masked = bool(b2 & 0x80)
    length = b2 & 0x7F

    if length == 126:
        (length,) = struct.unpack("!H", reader.slice_at(offset, 2, deadline=deadline))
        offset += 2
    elif length == 127:
        (length,) = struct.unpack("!Q", reader.slice_at(offset, 8, deadline=deadline))
        offset += 8

    if length > max_payload_bytes:
        raise ValueError(f"WebSocket payload {length} exceeds max {max_payload_bytes} bytes.")

    mask_key = b""
    if masked:
        mask_key = reader.slice_at(offset, 4, deadline=deadline)
        offset += 4
    payload = reader.slice_at(offset, length, deadline=deadline) if length > 0 else b""
    offset += length
    reader.consume(offset)
    if masked:
        payload = _apply_mask(payload, mask_key)
    return opcode, payload, fin


class LocalWebSocketConnection:
    """Thread-safe RFC 6455 connection wrapper over a localhost TCP socket."""

    def __init__(
        self,
        sock: socket.socket,
        *,
        is_client: bool,
        initial_buffer: bytes = b"",
        max_payload_bytes: int = DEFAULT_MAX_PAYLOAD_BYTES,
    ) -> None:
        self.sock = sock
        self.is_client = is_client
        self.max_payload_bytes = max_payload_bytes
        self._reader = _BufferedSocketReader(sock, initial=initial_buffer)
        self._send_lock = threading.Lock()
        self._closed = False
        self.last_pong_at: float = time.time()
        self.last_rx_at: float = time.time()
        self.ping_count: int = 0
        self.pong_count: int = 0

    @property
    def closed(self) -> bool:
        return self._closed

    def _send_raw(self, payload: bytes, *, opcode: int) -> None:
        frame = encode_frame(payload, opcode=opcode, masked=self.is_client, fin=True)
        with self._send_lock:
            if self._closed:
                raise ConnectionError("WebSocket connection is closed.")
            self.sock.sendall(frame)

    def send_text(self, text: str) -> None:
        self._send_raw(text.encode("utf-8"), opcode=OP_TEXT)

    def send_json(self, obj: Any) -> None:
        self.send_text(json.dumps(obj, ensure_ascii=False))

    def send_ping(self, payload: bytes = b"tf-ping") -> None:
        self.ping_count += 1
        self._send_raw(payload[:125], opcode=OP_PING)

    def send_pong(self, payload: bytes = b"") -> None:
        self._send_raw(payload[:125], opcode=OP_PONG)

    def close(self, code: int = 1000, reason: str = "") -> None:
        if self._closed:
            return
        try:
            body = struct.pack("!H", code) + reason.encode("utf-8")[:120]
            frame = encode_frame(body, opcode=OP_CLOSE, masked=self.is_client, fin=True)
            with self._send_lock:
                if not self._closed:
                    self._closed = True
                    with contextlib.suppress(OSError):
                        self.sock.sendall(frame)
        finally:
            self._closed = True
            with contextlib.suppress(OSError):
                self.sock.shutdown(socket.SHUT_RDWR)
            with contextlib.suppress(OSError):
                self.sock.close()

    def recv_message(
        self,
        timeout: Optional[float] = None,
        *,
        deadline: Optional[float] = None,
    ) -> Optional[str]:
        """Receive next complete UTF-8 text message; auto-replies to Ping frames.

        Returns `None` on clean Close or EOF; raises `TimeoutError` on socket timeout or deadline.
        """
        eff_deadline = deadline
        if timeout is not None:
            t_deadline = time.monotonic() + max(0.0, timeout)
            eff_deadline = t_deadline if eff_deadline is None else min(eff_deadline, t_deadline)
            self.sock.settimeout(timeout)
        fragments: list[bytes] = []
        in_fragment = False

        while True:
            if eff_deadline is not None and time.monotonic() >= eff_deadline:
                raise TimeoutError("Timed out waiting for WebSocket frame.")
            try:
                opcode, payload, fin = read_frame(
                    self._reader,
                    max_payload_bytes=self.max_payload_bytes,
                    deadline=eff_deadline,
                )
            except TimeoutError as exc:
                raise TimeoutError("Timed out waiting for WebSocket frame.") from exc
            except (EOFError, OSError):
                self._closed = True
                return None

            self.last_rx_at = time.time()

            if opcode == OP_PING:
                try:
                    self.send_pong(payload)
                except OSError:
                    self._closed = True
                    return None
                continue

            if opcode == OP_PONG:
                self.pong_count += 1
                self.last_pong_at = time.time()
                continue

            if opcode == OP_CLOSE:
                self.close()
                return None

            if opcode in (OP_TEXT, OP_BINARY):
                fragments = [payload]
                in_fragment = not fin
                if fin:
                    return payload.decode("utf-8", errors="replace")
                continue

            if opcode == OP_CONTINUATION and in_fragment:
                fragments.append(payload)
                if fin:
                    return b"".join(fragments).decode("utf-8", errors="replace")
                continue

    def recv_json(self, timeout: Optional[float] = None) -> Optional[dict[str, Any]]:
        text = self.recv_message(timeout=timeout)
        if text is None:
            return None
        parsed = json.loads(text)
        return parsed if isinstance(parsed, dict) else {"value": parsed}

    def __enter__(self) -> LocalWebSocketConnection:
        return self

    def __exit__(self, *_exc: object) -> None:
        self.close()


class LocalWebSocketClient:
    """Pure stdlib RFC 6455 WebSocket client restricted strictly to localhost (`ws://127.0.0.1`)."""

    @staticmethod
    def connect(
        url: str,
        *,
        headers: Optional[dict[str, str]] = None,
        timeout: float = 10.0,
    ) -> LocalWebSocketConnection:
        parsed = urlparse(url)
        if parsed.scheme.lower() != "ws":
            raise ValueError(f"Only local ws:// URLs are supported, got {url!r}.")
        host = assert_localhost_host(parsed.hostname or "")
        port = parsed.port or 80
        path = parsed.path or "/"
        if parsed.query:
            path = f"{path}?{parsed.query}"

        sock = socket.create_connection((host, port), timeout=timeout)
        sock.settimeout(timeout)

        sec_key = base64.b64encode(secrets.token_bytes(16)).decode("ascii")
        expected_accept = compute_accept_key(sec_key)

        req_lines = [
            f"GET {path} HTTP/1.1",
            f"Host: {host}:{port}",
            "Upgrade: websocket",
            "Connection: Upgrade",
            f"Sec-WebSocket-Key: {sec_key}",
            "Sec-WebSocket-Version: 13",
        ]
        if headers:
            for k, v in headers.items():
                req_lines.append(f"{k}: {v}")
        req_lines.append("")
        req_lines.append("")
        sock.sendall("\r\n".join(req_lines).encode("utf-8"))

        raw = bytearray()
        marker = b"\r\n\r\n"
        while marker not in raw:
            chunk = sock.recv(4096)
            if not chunk:
                sock.close()
                raise ConnectionError("Server closed connection during WebSocket handshake.")
            raw.extend(chunk)
            if len(raw) > 65_536:
                sock.close()
                raise ValueError("WebSocket handshake response headers too large.")

        sep_idx = raw.index(marker)
        head_text = raw[:sep_idx].decode("iso-8859-1", errors="replace")
        leftover = bytes(raw[sep_idx + len(marker) :])
        lines = head_text.split("\r\n")
        if not lines or "101" not in lines[0]:
            sock.close()
            raise ConnectionError(f"WebSocket upgrade rejected: {lines[0] if lines else 'empty'}")

        resp_headers: dict[str, str] = {}
        for line in lines[1:]:
            if ":" in line:
                k, v = line.split(":", 1)
                resp_headers[k.strip().lower()] = v.strip()

        got_accept = resp_headers.get("sec-websocket-accept", "")
        if not secrets.compare_digest(got_accept, expected_accept):
            sock.close()
            raise ConnectionError("Invalid Sec-WebSocket-Accept header in handshake response.")

        return LocalWebSocketConnection(sock, is_client=True, initial_buffer=leftover)


def read_http_upgrade_request(sock: socket.socket) -> tuple[str, dict[str, str], bytes]:
    """Read an HTTP/1.1 request head from a raw TCP socket for standalone WS servers."""
    raw = bytearray()
    marker = b"\r\n\r\n"
    while marker not in raw:
        chunk = sock.recv(4096)
        if not chunk:
            raise EOFError("Client disconnected before completing HTTP upgrade request.")
        raw.extend(chunk)
        if len(raw) > 65_536:
            raise ValueError("HTTP upgrade request headers too large.")
    sep_idx = raw.index(marker)
    head_text = raw[:sep_idx].decode("iso-8859-1", errors="replace")
    leftover = bytes(raw[sep_idx + len(marker) :])
    lines = head_text.split("\r\n")
    req_line = lines[0] if lines else ""
    parts = req_line.split(" ")
    path = parts[1] if len(parts) >= 2 else "/"
    headers: dict[str, str] = {}
    host_header_count = 0
    for line in lines[1:]:
        if ":" in line:
            k, v = line.split(":", 1)
            key = k.strip().lower()
            if key == "host":
                host_header_count += 1
                if host_header_count >= 2:
                    headers["__duplicate_host__"] = "1"
                    headers["host"] = ""
                    continue
            headers[key] = v.strip()
    return path, headers, leftover


class LocalWebSocketServer:
    """Minimal localhost-only RFC 6455 WebSocket server for tests and local bridges."""

    def __init__(
        self,
        handler: Callable[[LocalWebSocketConnection, str, dict[str, str]], None],
        *,
        host: str = "127.0.0.1",
        port: int = 0,
    ) -> None:
        self.host = assert_localhost_host(host)
        self._handler = handler
        self._sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self._sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self._sock.bind((self.host, port))
        self._sock.listen(16)
        self._sock.settimeout(0.05)
        self.port: int = int(self._sock.getsockname()[1])
        self._stop_event = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._conns: list[LocalWebSocketConnection] = []
        self._conns_lock = threading.Lock()

    @property
    def ws_url(self) -> str:
        return f"ws://{self.host}:{self.port}"

    def start_background(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._thread = threading.Thread(target=self._accept_loop, daemon=True)
        self._thread.start()

    def _accept_loop(self) -> None:
        while not self._stop_event.is_set():
            try:
                client_sock, _addr = self._sock.accept()
            except TimeoutError:
                continue
            except OSError:
                break
            t = threading.Thread(target=self._serve_client, args=(client_sock,), daemon=True)
            t.start()

    def _serve_client(self, client_sock: socket.socket) -> None:
        conn: Optional[LocalWebSocketConnection] = None
        try:
            client_sock.settimeout(5.0)
            path, headers, leftover = read_http_upgrade_request(client_sock)
            if headers.get("__duplicate_host__"):
                client_sock.sendall(b"HTTP/1.1 400 Bad Request\r\nContent-Length: 0\r\n\r\n")
                client_sock.close()
                return
            if not is_allowed_localhost_host_header(headers.get("host", "")):
                client_sock.sendall(b"HTTP/1.1 403 Forbidden\r\nContent-Length: 0\r\n\r\n")
                client_sock.close()
                return
            ws_key = headers.get("sec-websocket-key", "")
            if headers.get("upgrade", "").lower() != "websocket" or not ws_key:
                client_sock.sendall(b"HTTP/1.1 400 Bad Request\r\nContent-Length: 0\r\n\r\n")
                client_sock.close()
                return
            client_sock.sendall(build_server_upgrade_response(ws_key))
            conn = LocalWebSocketConnection(client_sock, is_client=False, initial_buffer=leftover)
            with self._conns_lock:
                self._conns.append(conn)
            self._handler(conn, path, headers)
        except (OSError, EOFError, ValueError):
            pass
        finally:
            if conn is not None:
                conn.close()
                with self._conns_lock:
                    if conn in self._conns:
                        self._conns.remove(conn)
            else:
                with contextlib.suppress(OSError):
                    client_sock.close()

    def stop(self) -> None:
        self._stop_event.set()
        with contextlib.suppress(OSError):
            self._sock.close()
        with self._conns_lock:
            conns = list(self._conns)
        for c in conns:
            c.close()
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=2.0)
