# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""Progress output for commands that send API requests (v0.15.0, plan v0.15.0 and its revisions).

Numpy-free and click-free. Levels: `quiet` (nothing), `normal` (plan, stage and done lines), `verbose` (also one line
per HTTP request). Lines are plain (no carriage returns, no colour) and go to the stream given (stderr). A write error
turns progress off and the run goes on (review m5). Nothing here catches exceptions from the work itself, starts a
thread or touches signals (DEVELOPMENT §3.17)."""
from __future__ import annotations

import sys
import threading
import time
from typing import Any

LEVELS = ("quiet", "normal", "verbose")
PATH_CHARS = 120


class Progress:
    def __init__(self, stream=None, level: str = "quiet"):
        if level not in LEVELS:
            raise ValueError(f"level must be one of {', '.join(LEVELS)}")
        self.stream, self.level = stream, level
        self.requests = 0                     # HTTP requests sent (GET /models and retries included)
        self.stages = 0                       # stage lines asked for (printed or not)
        self.t0 = time.perf_counter()
        self._lock = threading.Lock()         # v0.34.0: parallel sweep workers share one Progress
        self._local = threading.local()

    def set_label(self, label: str | None) -> None:
        """v0.34.0: a `[host]` prefix for this thread's lines, shown at verbose level only (plan §8)."""
        self._local.label = label

    @classmethod
    def null(cls) -> "Progress":
        return cls(level="quiet")

    def _write(self, line: str, need: str) -> None:
        if self.level == "quiet" or (need == "verbose" and self.level != "verbose"):
            return
        label = getattr(self._local, "label", None)
        if label and self.level == "verbose":
            line = f"[{label}] {line}"
        stream = self.stream if self.stream is not None else sys.stderr
        if stream is None:                    # fd 2 closed (`2>&-`): nobody to tell (review F2)
            self.level = "quiet"
            return
        try:
            with self._lock:
                stream.write(line + "\n")
                stream.flush()
        except (OSError, ValueError):         # a closed or broken stderr never ends a paid-for run
            self.level = "quiet"

    def plan(self, text: str) -> None:
        self._write(text, "normal")

    def stage(self, text: str) -> None:
        with self._lock:
            self.stages += 1
        self._write(text, "normal")

    def request(self, method: str, path: str, status: int | None, ms: float, usage: dict | None = None,
                note: str | None = None, error: str | None = None) -> None:
        with self._lock:
            self.requests += 1
        parts = [f"  {method} {path}", str(status) if isinstance(status, int) and not isinstance(status, bool)
                 else "-", f"{ms:.0f} ms"]
        for label, key in (("in", "in"), ("out", "out")):
            v = (usage or {}).get(key)
            if _count(v) is not None:
                parts.append(f"{label}={v}")
        if note:
            parts.append(f"({note})")
        if error:
            parts.append(f"raised {error}")
        self._write(" ".join(parts), "verbose")

    def elapsed(self) -> float:
        return time.perf_counter() - self.t0

    def done(self, label: str) -> None:
        self._write(f"{label}: done, {self.requests} HTTP requests in {self.elapsed():.1f} s", "normal")

    def stopped(self, label: str) -> None:
        self._write(f"{label}: stopped after {self.requests} HTTP requests", "normal")


def _count(v: Any) -> int | None:
    """A token count worth printing: a non-negative int below 10**12, not a bool (review m10)."""
    return v if isinstance(v, int) and not isinstance(v, bool) and 0 <= v < 10 ** 12 else None


def usage_of(data: Any) -> dict:
    """{in, out} token counts from an OpenAI- or Anthropic-style body, unvalidated (Progress.request validates)."""
    u = data.get("usage") if isinstance(data, dict) else None
    if not isinstance(u, dict):
        return {}
    return {"in": u.get("input_tokens", u.get("prompt_tokens")),
            "out": u.get("output_tokens", u.get("completion_tokens"))}
