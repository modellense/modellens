# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""v0.59.0: the WebSocket opening handshake of an API-route check (RFC 6455), standard library only.

`handshake(url, headers)` opens one connection (TLS for wss/https, verified like requests verifies: the CA bundle from
`REQUESTS_CA_BUNDLE`/`CURL_CA_BUNDLE`, else certifi's), sends one `GET` with `Upgrade: websocket`, `Connection: Upgrade`,
`Sec-WebSocket-Version: 13`, a fresh random `Sec-WebSocket-Key` and the caller's credential header, reads the status line
and headers only (at most `MAX_HEAD` bytes, `MAX_LINES` lines, `TIMEOUT` seconds in all) and closes the socket at once.
No frame is ever sent or read, no session is configured (no query, no body, no subprotocol asked for) and nothing is
generated. Any bytes after the header block that arrived in the same read are dropped unread. No redirect is followed
(the status is returned as it is), no proxy is used and no cookie or netrc is read.

A 101 counts as accepted only with `Upgrade: websocket` and a `Sec-WebSocket-Accept` equal to
base64(sha1(key + GUID)) (`accept_for`); the transport answers `(status, headers, {"accept": valid|invalid|missing})`.
"""
from __future__ import annotations

import base64
import hashlib
import os
import socket
import ssl
import time
from urllib.parse import urlsplit

GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"
TIMEOUT = 15.0                   # connect + send + read, in all
MAX_HEAD = 16 * 1024             # status line + headers
MAX_LINES = 64
READ = 1024
DROP_HEADERS = {"content-type", "content-length", "host", "connection", "upgrade", "sec-websocket-key",
                "sec-websocket-version", "sec-websocket-protocol", "sec-websocket-extensions", "transfer-encoding"}


class HandshakeError(Exception):
    """The handshake could not be sent or its reply could not be read (no status)."""


def new_key() -> str:
    return base64.b64encode(os.urandom(16)).decode("ascii")


def accept_for(key: str) -> str:
    """RFC 6455: base64(sha1(key + GUID)); `dGhlIHNhbXBsZSBub25jZQ==` → `s3pPLMBiTxaQ9kYGzzhZRbK+xOo=`."""
    return base64.b64encode(hashlib.sha1((key + GUID).encode("ascii")).digest()).decode("ascii")


def _clean_header(name: str, value: str) -> tuple[str, str]:
    name, value = str(name), str(value)
    for s in (name, value):
        if any(c in s for c in "\r\n\0") or not s.isascii():
            raise HandshakeError("a header holds a control or non-ASCII character")
    if not name or any(c in name for c in " :\t"):
        raise HandshakeError("a header name is not a token")
    return name, value


def request_bytes(url: str, headers: dict, key: str) -> tuple[bytes, str, int, bool]:
    """The handshake request for `url` (path only: a query, fragment or user info refuses), with `headers` minus the
    ones the handshake sets itself. Returns (bytes, host, port, tls)."""
    u = urlsplit(url)
    if u.scheme not in ("http", "https", "ws", "wss") or not u.hostname:
        raise HandshakeError("not an http(s) or ws(s) URL")
    if u.query or u.fragment or u.username is not None or u.password is not None or "@" in u.netloc:
        raise HandshakeError("a handshake URL never carries a query, fragment or user info")
    tls = u.scheme in ("https", "wss")
    port = u.port or (443 if tls else 80)
    host = u.hostname
    try:
        ascii_host = host.encode("idna").decode("ascii") if not host.isascii() else host
    except UnicodeError as exc:
        raise HandshakeError("host is not IDNA-encodable") from exc
    shown = f"[{ascii_host}]" if ":" in ascii_host else ascii_host
    host_hdr = shown if port == (443 if tls else 80) else f"{shown}:{port}"
    path = u.path or "/"
    if any(c in path for c in " \r\n\0") or not path.isascii():
        raise HandshakeError("path holds a space, control or non-ASCII character")
    lines = [f"GET {path} HTTP/1.1", f"Host: {host_hdr}", "Upgrade: websocket", "Connection: Upgrade",
             f"Sec-WebSocket-Key: {key}", "Sec-WebSocket-Version: 13"]
    for k, v in (headers or {}).items():
        if str(k).lower() in DROP_HEADERS:
            continue
        k, v = _clean_header(k, v)
        lines.append(f"{k}: {v}")
    return ("\r\n".join(lines) + "\r\n\r\n").encode("ascii"), ascii_host, port, tls


def parse_head(raw: bytes) -> tuple[int, dict]:
    """The status and lower-cased headers of a reply head (`raw` ends at the blank line). Raises HandshakeError."""
    try:
        text = raw.decode("iso-8859-1")
    except Exception as exc:  # noqa: BLE001
        raise HandshakeError("unreadable reply head") from exc
    lines = text.split("\r\n")
    status_line = lines[0]
    parts = status_line.split(" ", 2)
    if len(parts) < 2 or not parts[0].startswith("HTTP/1.") or not parts[1].isdigit() or len(parts[1]) != 3:
        raise HandshakeError("no HTTP/1.x status line")
    headers: dict[str, str] = {}
    for ln in lines[1:]:
        if not ln:
            continue
        name, sep, value = ln.partition(":")
        if not sep or not name or name != name.strip():
            raise HandshakeError("malformed header line")
        k = name.lower()
        v = value.strip()
        headers[k] = f"{headers[k]}, {v}" if k in headers else v
    return int(parts[1]), headers


def _context() -> ssl.SSLContext:
    cafile = os.environ.get("REQUESTS_CA_BUNDLE") or os.environ.get("CURL_CA_BUNDLE")
    if not cafile:
        try:
            import certifi
            cafile = certifi.where()
        except ImportError:
            cafile = None
    if cafile and os.path.isdir(cafile):       # requests takes a CA directory too (capath)
        return ssl.create_default_context(capath=cafile)
    ctx = ssl.create_default_context(cafile=cafile) if cafile and os.path.isfile(cafile) else \
        ssl.create_default_context()
    return ctx


def _read_head(sock, deadline: float) -> bytes:
    buf = b""
    while True:
        left = deadline - time.monotonic()
        if left <= 0:
            raise HandshakeError("timed out reading the reply head")
        sock.settimeout(left)
        chunk = sock.recv(READ)
        if not chunk:
            raise HandshakeError("connection closed before the reply head ended")
        buf += chunk
        end = buf.find(b"\r\n\r\n")
        if end >= 0:
            head = buf[:end]                    # anything after the blank line is dropped unread (never a frame read)
            if len(head) > MAX_HEAD:
                raise HandshakeError("reply head larger than the cap")
            if head.count(b"\r\n") + 1 > MAX_LINES:
                raise HandshakeError("too many header lines")
            return head
        if len(buf) > MAX_HEAD:
            raise HandshakeError("reply head larger than the cap")


def verdict(status: int, headers: dict, key: str) -> str | None:
    """For a 101: valid when Upgrade is websocket and Sec-WebSocket-Accept matches, invalid otherwise, missing when the
    accept header is absent; None for any other status."""
    if status != 101:
        return None
    acc = headers.get("sec-websocket-accept")
    if acc is None:
        return "missing"
    up = headers.get("upgrade", "").strip().lower()
    return "valid" if up == "websocket" and acc.strip() == accept_for(key) else "invalid"


def _left(deadline: float) -> float:
    left = deadline - time.monotonic()
    if left <= 0:
        raise HandshakeError("timed out")
    return left


def handshake(url: str, headers: dict, *, timeout: float = TIMEOUT, key: str | None = None) -> tuple[int, dict, dict]:
    """One opening handshake; the socket is closed before this returns. Raises HandshakeError/OSError on failure."""
    key = key or new_key()
    data, host, port, tls = request_bytes(url, headers, key)
    deadline = time.monotonic() + timeout
    sock = socket.create_connection((host, port), timeout=timeout)
    try:
        if tls:                             # review m2: the TLS handshake gets only what is left of the deadline
            sock.settimeout(_left(deadline))
            sock = _context().wrap_socket(sock, server_hostname=host)
        sock.settimeout(_left(deadline))
        sock.sendall(data)
        status, hdrs = parse_head(_read_head(sock, deadline))
    finally:
        try:
            sock.close()
        except OSError:
            pass
    return status, hdrs, {"accept": verdict(status, hdrs, key)}
