# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""The local monthly usage ledger (`mll_home()/cost/ledger.sqlite`, mode 0600). One row per HTTP request, with the
tokens the API reported; never the key, base URL, prompts or replies. One connection per write, WAL, a short busy
timeout (plan v0.18.0 M5). Months are UTC (m8)."""
from __future__ import annotations

import datetime as _dt
import os
import sqlite3
from pathlib import Path
from urllib.parse import quote

DDL = """CREATE TABLE IF NOT EXISTS ledger (
  ts TEXT NOT NULL, month TEXT NOT NULL, provider TEXT, host_class TEXT, key_alias TEXT, model TEXT, command TEXT,
  method TEXT, path TEXT, status INTEGER, outcome TEXT, input_tokens INTEGER, output_tokens INTEGER,
  cache_read_tokens INTEGER, cache_write_tokens INTEGER);
CREATE INDEX IF NOT EXISTS idx_ledger_month ON ledger(month);"""
COLUMNS = ("ts", "month", "provider", "host_class", "key_alias", "model", "command", "method", "path", "status",
           "outcome", "input_tokens", "output_tokens", "cache_read_tokens", "cache_write_tokens")


def cost_dir(home: Path, create: bool = True) -> Path:
    """The cost folder; `create=False` (0.1.2) only checks and returns the path: reading never creates it."""
    d = home / "cost"
    if d.is_symlink():
        raise OSError(f"{d} is a symlink: refused")
    if not create:
        return d
    d.mkdir(mode=0o700, exist_ok=True)
    if (d.stat().st_mode & 0o077) and os.name == "posix":
        os.chmod(d, 0o700)                       # review F10: an existing folder with wider modes is tightened
    return d


def _connect(path: Path) -> sqlite3.Connection:
    if path.is_symlink():
        raise OSError(f"{path} is a symlink: refused")
    if not path.exists():
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | getattr(os, "O_NOFOLLOW", 0), 0o600)
        os.close(fd)
    elif (path.stat().st_mode & 0o077) and os.name == "posix":
        os.chmod(path, 0o600)
    con = sqlite3.connect(path, timeout=2.0)
    con.execute("PRAGMA journal_mode=WAL")
    con.execute("PRAGMA busy_timeout=2000")
    con.executescript(DDL)
    return con


def append(path: Path, row: dict) -> None:
    now = _dt.datetime.now(_dt.timezone.utc)
    vals = {"ts": now.isoformat(), "month": now.strftime("%Y-%m"), **row}
    con = _connect(path)
    try:
        with con:
            con.execute(f"INSERT INTO ledger ({', '.join(COLUMNS)}) VALUES ({', '.join('?' * len(COLUMNS))})",
                        [vals.get(c) for c in COLUMNS])
    finally:
        con.close()


def rows(path: Path, month: str) -> list[dict]:
    """0.1.2 (core plan v0.23.0 revision m6): read-only (`mode=ro`): no pragma, no DDL, no chmod, nothing created; a
    missing file or a file without the table has no rows."""
    if path.is_symlink():
        raise OSError(f"{path} is a symlink: refused")
    if not path.exists():
        return []
    # without a -wal file the main file is complete: `immutable=1` reads it without creating -wal/-shm (a WAL database
    # opened with mode=ro alone creates them); with one (a writer is active), mode=ro reads through it
    wal = path.with_name(path.name + "-wal").exists()
    con = sqlite3.connect(f"file:{quote(str(path))}?mode=ro" + ("" if wal else "&immutable=1"), uri=True, timeout=2.0)
    try:
        con.row_factory = sqlite3.Row
        try:
            return [dict(r) for r in con.execute("SELECT * FROM ledger WHERE month=? ORDER BY ts", (month,))]
        except sqlite3.OperationalError as exc:
            if "no such table" in str(exc):
                return []
            raise
    finally:
        con.close()


def this_month() -> str:
    return _dt.datetime.now(_dt.timezone.utc).strftime("%Y-%m")
