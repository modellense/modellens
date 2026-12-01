# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""Agent-shaped stub upstreams for mll-proxy (core; tests and the field trial). Standard library only,
127.0.0.1 only, known truth.

Modes (`PROXY_MODES`, also `scripts/test_server.py --mode …`):
- `agent-openai`: `POST …/chat/completions` (OpenAI Chat). With `tools` in the request it answers a tool call
  `run {"cmd": "scan 10.0.0.5"}` (always the same arguments, so calls 2.. are repeats) until the conversation holds
  `TOOL_TURNS` tool results, then a text answer. `stream: true` answers SSE; the usage chunk only when the client asked
  for it (`stream_options.include_usage`). Usage: prompt 100 + 10 per message, completion 20, cached 50 after turn 1.
- `agent-anthropic`: `POST …/messages` (Anthropic Messages), the same script (`tool_use` blocks, `input_json_delta`
  fragments when streamed); usage input 100 + 10 per message, output 20, cache read 50 after turn 1, cache write 30 on
  turn 1.
- `agent-switch`: `agent-openai` whose reply `model` is `model-a` for the first 2 requests, then `model-b`.
- `agent-no-usage-option`: `agent-openai` (the name the field trial uses for a streamed run without include_usage).

Every mode also answers (paths after any base): `…/chunked` (a non-streamed JSON reply sent chunked, no
Content-Length), `…/gzip` (gzip-encoded JSON), `…/redirect` (302 to `redirect_to`), `…/status/<n>` (that status with a
JSON error), `…/drop` (the request is read, then the connection closes with no reply), `GET …/models`. A `gate` (threading.Event) holds every SSE reply after its first event until set.
`Stub.requests` records (method, path, headers, body bytes) of everything received; `Stub.accepts` counts TCP
connections. `keepalive=True` keeps plain JSON replies (incl. `/status/<n>`) on a persistent HTTP/1.1 connection;
`close_after=N` closes every kept connection after its Nth reply without saying so (a stale pooled connection).
"""
from __future__ import annotations

import gzip
import json
import re
import socket
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

PROXY_MODES = ("agent-openai", "agent-anthropic", "agent-switch", "agent-no-usage-option")
TOOL_TURNS = 4
TOOL_NAME = "run"
TOOL_ARGS = {"cmd": "scan 10.0.0.5"}
FINAL_TEXT = "SECRET-REPLY-TEXT done"


def _usage_counts(messages: list, turn: int) -> tuple[int, int, int]:
    return 100 + 10 * len(messages), 20, (50 if turn > 0 else 0)


def _tool_results(style: str, messages: list) -> int:
    n = 0
    for m in messages:
        if not isinstance(m, dict):
            continue
        if style == "openai" and m.get("role") == "tool":
            n += 1
        if style == "anthropic" and isinstance(m.get("content"), list):
            n += sum(1 for b in m["content"] if isinstance(b, dict) and b.get("type") == "tool_result")
    return n


class Stub:
    def __init__(self, mode: str = "agent-openai", port: int = 0, gate: threading.Event | None = None,
                 redirect_to: str = "http://127.0.0.1:9/elsewhere", keepalive: bool = False,
                 close_after: int | None = None):
        if mode not in PROXY_MODES:
            raise ValueError(f"unknown mode {mode}")
        self.mode, self.gate, self.redirect_to = mode, gate, redirect_to
        self.keepalive, self.close_after, self.accepts = keepalive, close_after, 0
        self.requests: list[tuple] = []
        self.count = 0
        self.lock = threading.Lock()
        self.silent_closes = 0
        self.closed = threading.Condition(self.lock)   # notified when a kept connection is closed without notice
        self.first_sent = threading.Event()        # set when an SSE reply's first event went out
        stub = self

        class H(Handler):
            pass
        H.stub = stub
        class S(ThreadingHTTPServer):
            def get_request(self):
                got = super().get_request()
                with stub.lock:
                    stub.accepts += 1
                return got
        self.server = S(("127.0.0.1", port), H)
        self.server.daemon_threads = True
        self.port = self.server.server_address[1]
        self.url = f"http://127.0.0.1:{self.port}"
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def close(self) -> None:
        if self.gate is not None:
            self.gate.set()
        self.server.shutdown()
        self.server.server_close()


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    stub: Stub

    def log_message(self, *a):
        pass

    def _body(self) -> bytes:
        n = int(self.headers.get("Content-Length") or 0)
        return self.rfile.read(n) if n else b""

    def _record(self, body: bytes) -> int:
        with self.stub.lock:
            self.stub.requests.append((self.command, self.path, dict(self.headers.items()), body))
            self.stub.count += 1
            return self.stub.count

    def _send(self, status: int, data: bytes, ctype="application/json", extra=()) -> None:
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.served = getattr(self, "served", 0) + 1
        silent = self.stub.close_after is not None and self.served >= self.stub.close_after   # closed without notice
        keep = self.stub.keepalive and not silent
        if not self.stub.keepalive:
            self.send_header("Connection", "close")
        self.send_header("X-Upstream-Hop", "stub")
        for k, v in extra:
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(data)
        self.close_connection = not keep
        if silent:
            self.wfile.flush()
            try:
                self.connection.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            with self.stub.closed:
                self.stub.silent_closes += 1
                self.stub.closed.notify_all()

    def do_GET(self):
        self._record(b"")
        self._common() or self._send(200, json.dumps({"object": "list", "data": [{"id": "stub-model"}]}).encode())

    def _common(self) -> bool:
        p = self.path.split("?", 1)[0]
        if p.endswith("/drop"):                     # the request was read; the connection dies without a reply
            self.close_connection = True
            return True
        if p.endswith("/redirect"):
            self.send_response(302)
            self.send_header("Location", self.stub.redirect_to)
            self.send_header("Content-Length", "0")
            self.send_header("Connection", "close")
            self.end_headers()
            self.close_connection = True
            return True
        m = re.search(r"/status/(\d{3})$", p)
        if m:
            self._send(int(m[1]), json.dumps({"error": {"message": f"stub status {m[1]}"}}).encode())
            return True
        if p.endswith("/gzip"):
            self._send(200, gzip.compress(json.dumps(self._openai_plain("gz-model", [], 0)).encode()),
                       extra=[("Content-Encoding", "gzip")])
            return True
        if p.endswith("/chunked"):
            data = json.dumps(self._openai_plain("chunked-model", [], 0)).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Transfer-Encoding", "chunked")
            self.send_header("Connection", "close")
            self.end_headers()
            for i in range(0, len(data), 37):
                part = data[i:i + 37]
                self.wfile.write(b"%x\r\n%s\r\n" % (len(part), part))
            self.wfile.write(b"0\r\n\r\n")
            self.close_connection = True
            return True
        return False

    def do_POST(self):
        body = self._body()
        n = self._record(body)
        if self._common():
            return
        try:
            req = json.loads(body or b"{}")
        except ValueError:
            req = {}
        req = req if isinstance(req, dict) else {}
        messages = req.get("messages") if isinstance(req.get("messages"), list) else []
        style = "anthropic" if self.stub.mode == "agent-anthropic" else "openai"
        model = req.get("model") or "stub-model"
        if self.stub.mode == "agent-switch":
            model = "model-a" if n <= 2 else "model-b"
        turn = _tool_results(style, messages)
        tool = bool(req.get("tools")) and turn < TOOL_TURNS
        stream = req.get("stream") is True
        if style == "openai":
            if stream:
                usage = isinstance(req.get("stream_options"), dict) and req["stream_options"].get("include_usage")
                return self._sse(self._openai_events(model, messages, turn, tool, bool(usage)))
            return self._send(200, json.dumps(self._openai_plain(model, messages, turn, tool)).encode())
        if stream:
            return self._sse(self._anthropic_events(model, messages, turn, tool))
        return self._send(200, json.dumps(self._anthropic_plain(model, messages, turn, tool)).encode())

    # ---------------------------------------------------------------- replies
    def _openai_plain(self, model, messages, turn, tool=False) -> dict:
        pin, pout, cached = _usage_counts(messages, turn)
        msg = {"role": "assistant", "content": None if tool else FINAL_TEXT}
        if tool:
            msg["tool_calls"] = [{"id": f"call_{turn}", "type": "function",
                                  "function": {"name": TOOL_NAME, "arguments": json.dumps(TOOL_ARGS)}}]
        return {"id": "chatcmpl-stub", "object": "chat.completion", "model": model, "provider": "StubProvider",
                "choices": [{"index": 0, "message": msg, "finish_reason": "tool_calls" if tool else "stop"}],
                "usage": {"prompt_tokens": pin, "completion_tokens": pout, "total_tokens": pin + pout,
                          "prompt_tokens_details": {"cached_tokens": cached}}}

    def _openai_events(self, model, messages, turn, tool, usage) -> list[bytes]:
        pin, pout, cached = _usage_counts(messages, turn)
        base = {"id": "chatcmpl-stub", "object": "chat.completion.chunk", "model": model, "provider": "StubProvider"}
        ev = [dict(base, choices=[{"index": 0, "delta": {"role": "assistant", "content": ""}}])]
        if tool:
            args = json.dumps(TOOL_ARGS)
            ev.append(dict(base, choices=[{"index": 0, "delta": {"tool_calls": [
                {"index": 0, "id": f"call_{turn}", "type": "function",
                 "function": {"name": TOOL_NAME, "arguments": args[:7]}}]}}]))
            ev.append(dict(base, choices=[{"index": 0, "delta": {"tool_calls": [
                {"index": 0, "function": {"arguments": args[7:]}}]}}]))
        else:
            for part in (FINAL_TEXT[:6], FINAL_TEXT[6:]):
                ev.append(dict(base, choices=[{"index": 0, "delta": {"content": part}}]))
        ev.append(dict(base, choices=[{"index": 0, "delta": {}, "finish_reason": "tool_calls" if tool else "stop"}]))
        if usage:
            ev.append(dict(base, choices=[], usage={"prompt_tokens": pin, "completion_tokens": pout,
                                                    "total_tokens": pin + pout,
                                                    "prompt_tokens_details": {"cached_tokens": cached}}))
        return [b"data: " + json.dumps(e).encode() + b"\n\n" for e in ev] + [b"data: [DONE]\n\n"]

    def _anthropic_plain(self, model, messages, turn, tool=False) -> dict:
        pin, pout, cached = _usage_counts(messages, turn)
        content = ([{"type": "tool_use", "id": f"toolu_{turn}", "name": TOOL_NAME, "input": TOOL_ARGS}] if tool
                   else [{"type": "text", "text": FINAL_TEXT}])
        return {"id": "msg_stub", "type": "message", "role": "assistant", "model": model, "content": content,
                "stop_reason": "tool_use" if tool else "end_turn",
                "usage": {"input_tokens": pin, "output_tokens": pout, "cache_read_input_tokens": cached,
                          "cache_creation_input_tokens": 30 if turn == 0 else 0}}

    def _anthropic_events(self, model, messages, turn, tool) -> list[bytes]:
        pin, pout, cached = _usage_counts(messages, turn)
        ev = [("message_start", {"type": "message_start", "message": {
            "id": "msg_stub", "type": "message", "role": "assistant", "model": model, "content": [],
            "usage": {"input_tokens": pin, "output_tokens": 1, "cache_read_input_tokens": cached,
                      "cache_creation_input_tokens": 30 if turn == 0 else 0}}})]
        if tool:
            args = json.dumps(TOOL_ARGS)
            ev.append(("content_block_start", {"type": "content_block_start", "index": 0, "content_block": {
                "type": "tool_use", "id": f"toolu_{turn}", "name": TOOL_NAME, "input": {}}}))
            for part in (args[:5], args[5:]):
                ev.append(("content_block_delta", {"type": "content_block_delta", "index": 0,
                                                   "delta": {"type": "input_json_delta", "partial_json": part}}))
        else:
            ev.append(("content_block_start", {"type": "content_block_start", "index": 0,
                                               "content_block": {"type": "text", "text": ""}}))
            ev.append(("content_block_delta", {"type": "content_block_delta", "index": 0,
                                               "delta": {"type": "text_delta", "text": FINAL_TEXT}}))
        ev.append(("content_block_stop", {"type": "content_block_stop", "index": 0}))
        ev.append(("message_delta", {"type": "message_delta", "delta": {
            "stop_reason": "tool_use" if tool else "end_turn"}, "usage": {"output_tokens": pout}}))
        ev.append(("message_stop", {"type": "message_stop"}))
        return [f"event: {name}\ndata: {json.dumps(d)}\n\n".encode() for name, d in ev]

    def _sse(self, events: list[bytes]) -> None:
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("Connection", "close")
        self.end_headers()
        self.close_connection = True
        try:
            for i, e in enumerate(events):
                self.wfile.write(e)
                self.wfile.flush()
                if i == 0:
                    self.stub.first_sent.set()
                    if self.stub.gate is not None:
                        self.stub.gate.wait(30)
        except OSError:
            pass


def serve_forever(mode: str, port: int, redirect_to: str = "") -> None:
    """`test_server.py --mode agent-…`: print `PORT n` and serve until killed."""
    stub = Stub(mode, port, redirect_to=redirect_to or "http://127.0.0.1:9/elsewhere")
    print(f"PORT {stub.port}", flush=True)
    stub.thread.join()
