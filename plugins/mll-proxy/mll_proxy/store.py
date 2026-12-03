# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""The proxy's store (core): `data_dir("proxy")/proxy.sqlite` (0600, WAL) and the
HMAC salt `data_dir("proxy")/salt` (32 random bytes, 0600, O_EXCL). Hashes and counts only: no prompt, reply,
argument, result or query text, no key (a session keeps the key alias of its first keyed request).

One connection shared by the handler threads under one lock; every write is one short transaction."""
from __future__ import annotations

import datetime as _dt
import hashlib
import hmac
import os
import sqlite3
import threading
from pathlib import Path
from urllib.parse import quote

from modellens.plugin_api import data_dir

DDL = """
CREATE TABLE IF NOT EXISTS proxy_session (
  id TEXT PRIMARY KEY, upstream TEXT, style TEXT, host_class TEXT, started_at TEXT, ended_at TEXT, key_alias TEXT,
  bad_session_headers INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS proxy_request (
  id INTEGER PRIMARY KEY AUTOINCREMENT, session TEXT NOT NULL, ts TEXT NOT NULL, ms REAL, first_byte_ms REAL,
  method TEXT, status INTEGER, outcome TEXT NOT NULL, reason TEXT, path TEXT, stream INTEGER, include_usage INTEGER,
  model TEXT, reply_model TEXT, reply_provider TEXT, input_tokens INTEGER, output_tokens INTEGER,
  cache_read_tokens INTEGER, cache_write_tokens INTEGER, usage_reported INTEGER, chain TEXT, tool_calls INTEGER,
  notes TEXT);
CREATE INDEX IF NOT EXISTS idx_proxy_request_session ON proxy_request(session);
CREATE TABLE IF NOT EXISTS proxy_tool_call (
  request_id INTEGER NOT NULL, session TEXT NOT NULL, name TEXT, args_hash TEXT, repeat INTEGER);
CREATE INDEX IF NOT EXISTS idx_proxy_tool_session ON proxy_tool_call(session);
"""
REQUEST_COLUMNS = ("session", "ts", "ms", "first_byte_ms", "method", "status", "outcome", "reason", "path", "stream",
                   "include_usage", "model", "reply_model", "reply_provider", "input_tokens", "output_tokens",
                   "cache_read_tokens", "cache_write_tokens", "usage_reported", "chain", "tool_calls", "notes")


def now() -> str:
    return _dt.datetime.now(_dt.timezone.utc).isoformat(timespec="milliseconds")


def folder(create: bool = True) -> Path:
    return data_dir("proxy", create=create)


def _salt(d: Path) -> bytes:
    p = d / "salt"
    if p.is_symlink():
        raise OSError(f"{p} is a symlink: refused")
    try:
        fd = os.open(p, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0), 0o600)
    except FileExistsError:
        data = p.read_bytes()
        if len(data) != 32:
            raise OSError(f"{p} is not a 32-byte salt: move it aside") from None
        return data
    data = os.urandom(32)
    with os.fdopen(fd, "wb") as f:
        f.write(data)
    return data


class Store:
    def __init__(self, d: Path | None = None):
        d = d or folder(create=True)
        self.dir = d
        self.path = d / "proxy.sqlite"
        if self.path.is_symlink():
            raise OSError(f"{self.path} is a symlink: refused")
        if not self.path.exists():
            os.close(os.open(self.path, os.O_WRONLY | os.O_CREAT | getattr(os, "O_NOFOLLOW", 0), 0o600))
        elif self.path.stat().st_mode & 0o077:
            os.chmod(self.path, 0o600)
        self.salt = _salt(d)
        self.lock = threading.Lock()
        self.con = sqlite3.connect(self.path, timeout=5.0, check_same_thread=False)
        self.con.execute("PRAGMA journal_mode=WAL")
        self.con.execute("PRAGMA busy_timeout=5000")
        self.con.executescript(DDL)
        self.seen: dict[str, set] = {}            # session -> {(name, args hash)} for `repeat`

    def close(self) -> None:
        with self.lock:
            self.con.close()

    def mac(self, text: str) -> str:
        return hmac.new(self.salt, text.encode("utf-8", "surrogatepass"), hashlib.sha256).hexdigest()

    # ---------------------------------------------------------------- writes
    def session(self, sid: str, upstream: str, style: str, host_class: str) -> None:
        with self.lock, self.con:
            self.con.execute("INSERT OR IGNORE INTO proxy_session (id, upstream, style, host_class, started_at) "
                             "VALUES (?,?,?,?,?)", (sid, upstream, style, host_class, now()))
            # 0.1.1 (backlog 177): a session a later run writes to again is open again until that run ends
            self.con.execute("UPDATE proxy_session SET ended_at=NULL WHERE id=?", (sid,))

    def end(self, sid: str) -> None:
        with self.lock, self.con:
            self.con.execute("UPDATE proxy_session SET ended_at=? WHERE id=?", (now(), sid))

    def bad_session_header(self, sid: str) -> None:
        with self.lock, self.con:
            self.con.execute("UPDATE proxy_session SET bad_session_headers = bad_session_headers + 1 WHERE id=?", (sid,))

    def key_alias(self, sid: str, alias: str) -> None:
        with self.lock, self.con:
            self.con.execute("UPDATE proxy_session SET key_alias=? WHERE id=? AND key_alias IS NULL", (alias, sid))

    def request(self, row: dict, calls: list[dict] = ()) -> int | None:
        """One request row and its tool calls (name, args text hashed here, never stored). 0.1.5 (backlog 180): written
        only while its session row exists, so a `proxy remove` that ran meanwhile leaves no orphan row (None then)."""
        vals = {"ts": now(), **row}
        with self.lock, self.con:
            cur = self.con.execute(
                f"INSERT INTO proxy_request ({', '.join(REQUEST_COLUMNS)}) SELECT {', '.join('?' * len(REQUEST_COLUMNS))} "
                "WHERE EXISTS (SELECT 1 FROM proxy_session WHERE id=?)",
                [vals.get(c) for c in REQUEST_COLUMNS] + [row["session"]])
            if cur.rowcount != 1:
                self.seen.pop(row["session"], None)
                return None
            rid = cur.lastrowid
            seen = self._seen(row["session"])
            for c in calls:
                h = self.mac(c["name"] + "\x00" + c["args"])
                key = (c["name"], h)
                rep = key in seen
                seen.add(key)
                self.con.execute("INSERT INTO proxy_tool_call (request_id, session, name, args_hash, repeat) "
                                 "VALUES (?,?,?,?,?)", (rid, row["session"], c["name"], h, int(rep)))
        return rid

    def _seen(self, sid: str) -> set:
        if sid not in self.seen:
            self.seen[sid] = {(n, h) for n, h in self.con.execute(
                "SELECT name, args_hash FROM proxy_tool_call WHERE session=?", (sid,))}
        return self.seen[sid]


# ---------------------------------------------------------------- reads (report; nothing created)

def open_ro() -> sqlite3.Connection | None:
    d = folder(create=False)
    p = d / "proxy.sqlite"
    if p.is_symlink():
        raise OSError(f"{p} is a symlink: refused")
    if not p.exists():
        return None
    # plain mode=ro with a busy timeout, never immutable=1 (a listener may write meanwhile)
    con = sqlite3.connect(f"file:{quote(str(p))}?mode=ro", uri=True, timeout=5.0)
    con.row_factory = sqlite3.Row
    return con


def sessions(con) -> list[dict]:
    return [dict(r) for r in con.execute(
        "SELECT s.*, (SELECT COUNT(*) FROM proxy_request r WHERE r.session = s.id) AS requests "
        "FROM proxy_session s ORDER BY s.started_at")]


def session_row(con, sid: str) -> dict | None:
    r = con.execute("SELECT * FROM proxy_session WHERE id=?", (sid,)).fetchone()
    return dict(r) if r else None


def requests(con, sid: str) -> list[dict]:
    return [dict(r) for r in con.execute("SELECT * FROM proxy_request WHERE session=? ORDER BY id", (sid,))]


def tool_calls(con, sid: str) -> list[dict]:
    return [dict(r) for r in con.execute("SELECT * FROM proxy_tool_call WHERE session=? ORDER BY rowid", (sid,))]


# ---------------------------------------------------------------- removal (0.1.2: `mll proxy remove`)

def open_rw() -> sqlite3.Connection | None:
    """The existing store for a removal, or None (nothing is created)."""
    d = folder(create=False)
    p = d / "proxy.sqlite"
    if p.is_symlink():
        raise OSError(f"{p} is a symlink: refused")
    if not p.exists():
        return None
    con = sqlite3.connect(f"file:{quote(str(p))}?mode=rw", uri=True, timeout=5.0, isolation_level=None)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA busy_timeout=5000")
    return con


def removal_info(con, sid: str) -> dict | None:
    s = session_row(con, sid)
    if s is None:
        return None
    n_req = con.execute("SELECT COUNT(*) FROM proxy_request WHERE session=?", (sid,)).fetchone()[0]
    n_calls = con.execute("SELECT COUNT(*) FROM proxy_tool_call WHERE session=?", (sid,)).fetchone()[0]
    return {"id": sid, "requests": n_req, "tool_calls": n_calls, "started_at": s["started_at"],
            "ended_at": s["ended_at"], "upstream": s["upstream"]}


def remove(con, sids: list[str], force: bool = False) -> list[str]:
    """Delete these sessions and their rows in one transaction (freed pages zeroed), then compact the file and its WAL
    so no removed hash stays on disk. Returns the ids removed: still there and, without `force`, still ended (a run that
reopened a session meanwhile keeps it)."""
    con.execute("PRAGMA secure_delete=ON")
    con.execute("BEGIN IMMEDIATE")
    try:
        rows = {sid: session_row(con, sid) for sid in sids}
        gone = [sid for sid, r in rows.items() if r is not None and (force or r["ended_at"])]
        for sid in gone:
            con.execute("DELETE FROM proxy_tool_call WHERE session=?", (sid,))
            con.execute("DELETE FROM proxy_request WHERE session=?", (sid,))
            con.execute("DELETE FROM proxy_session WHERE id=?", (sid,))
        con.execute("COMMIT")
    except BaseException:
        con.execute("ROLLBACK")
        raise
    return gone


def compact(con) -> bool:
    """VACUUM and truncate the WAL after a removal; False when another connection held it (the rows are gone either
    way; freed pages were zeroed by secure_delete)."""
    try:
        con.execute("VACUUM")
        busy = con.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()[0]
        return not busy
    except sqlite3.OperationalError:
        return False
