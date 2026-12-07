# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""The free tables in `MODELLENS_HOME/free.sqlite` (v0.33.0,; own file since the fix round, R2).

Tables of their own (`free_source`, `free_offer`, `free_check`) in a file of their own: `free update` never opens or
creates refdata.sqlite, so `refdata status/show` are unchanged by it (and refdata keeps reading the shipped snapshot
until its own first write). The file is created 0600 only by a write (no seeding), read plain `mode=ro`
(0.44.2: no `immutable`, `refdata.store.connect_ro`), never created or given a sidecar by a read.

A source's update runs in one transaction. A good read upserts its rows (first_seen kept, last_seen/last_checked set,
`usable` kept on the same key); a current row the read did not list becomes `status: gone` (dated, `usable` cleared,
`last_seen` unchanged); a carried model (not reached: the endpoint step stopped) keeps its rows untouched. A failed
source writes only its `free_check` row and its try time and note. Nothing is ever deleted.
"""
from __future__ import annotations

import json
import os
import sqlite3
from pathlib import Path
from typing import Any

SCHEMA = """
CREATE TABLE IF NOT EXISTS free_source(name TEXT PRIMARY KEY, licence TEXT, attribution TEXT, redistributable INTEGER,
    last_ok_at TEXT, last_try_at TEXT, last_note TEXT, free_models INTEGER);
CREATE TABLE IF NOT EXISTS free_offer(source TEXT, model TEXT, provider TEXT, endpoint TEXT, basis TEXT, price_in TEXT,
    price_out TEXT, context INTEGER, limits TEXT, data_policy TEXT, pin TEXT, facts TEXT, note TEXT, status TEXT,
    first_seen TEXT, last_seen TEXT, last_checked TEXT, gone_at TEXT, usable TEXT, PRIMARY KEY(source, model, provider));
CREATE TABLE IF NOT EXISTS free_check(id INTEGER PRIMARY KEY, source TEXT, at TEXT, ok INTEGER, offers INTEGER,
    requests INTEGER, note TEXT);
"""
# v0.54.0: columns a file written before them lacks (added at the first write, never by a read):
# `nokey` = the anonymous check of the offer's (request base, model) {outcome, status, at, served, cost_zero}
ADDED = {"free_offer": ("nokey",)}
JSON_COLS = ("limits", "data_policy", "facts", "usable", "nokey")
COLS = ("source", "model", "provider", "endpoint", "basis", "price_in", "price_out", "context", "limits", "data_policy",
        "pin", "facts", "note", "status", "first_seen", "last_seen", "last_checked", "gone_at", "usable", "nokey")


def _dump(v: Any) -> str | None:
    return None if v is None else json.dumps(v, sort_keys=True, separators=(",", ":"), ensure_ascii=True)


def db_path() -> Path:
    from ..paths import mll_home
    return mll_home() / "free.sqlite"


def _home_path() -> Path:
    """The file's path without creating the home (reads must create nothing)."""
    return Path(os.environ.get("MODELLENS_HOME") or "~/.modellens").expanduser() / "free.sqlite"


def connect_rw() -> sqlite3.Connection:
    """Open for writing, creating the file 0600 on first use (no seeding: only the free tables live here)."""
    path = db_path()
    if not path.exists():
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        os.close(fd)
    con = sqlite3.connect(path, isolation_level=None)
    con.row_factory = sqlite3.Row
    con.executescript(SCHEMA)
    for table, cols in ADDED.items():       # v0.54.0: a file written before the column existed
        have = {r[1] for r in con.execute(f"PRAGMA table_info({table})")}    # noqa: S608 — constant names
        for col in cols:
            if col not in have:
                con.execute(f"ALTER TABLE {table} ADD COLUMN {col} TEXT")    # noqa: S608 — constant names
    return con


def _row(r: sqlite3.Row) -> dict:
    d = dict(r)
    for k in JSON_COLS:
        d[k] = json.loads(d[k]) if d.get(k) else None
    return d


def read() -> tuple[dict, list[dict], list[dict]]:
    """({source name: row}, every offer row, the newest free_check row per source); empty without the file or the
    tables (read-only: nothing is created)."""
    from ..refdata import store as rs
    path = _home_path()
    if not path.is_file():
        return {}, [], []
    con = rs.connect_ro(path)
    con.row_factory = sqlite3.Row
    try:
        tables = {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
        if "free_offer" not in tables:
            return {}, [], []
        srcs = {r["name"]: {**dict(r), "redistributable": bool(r["redistributable"])}
                for r in con.execute("SELECT * FROM free_source")}
        offers = [_row(r) for r in con.execute("SELECT * FROM free_offer ORDER BY source, model, provider")]
        checks = [dict(r) for r in con.execute(
            "SELECT c.* FROM free_check c WHERE c.id = (SELECT max(id) FROM free_check d WHERE d.source = c.source) "
            "ORDER BY c.source")]
        return srcs, offers, checks
    finally:
        con.close()


def _ensure(con, s) -> None:
    con.execute("INSERT OR IGNORE INTO free_source(name) VALUES (?)", (s.name,))
    con.execute("UPDATE free_source SET licence = ?, attribution = ?, redistributable = ? WHERE name = ?",
                (s.licence, s.attribution, 1 if s.redistributable else 0, s.name))


def previous(con, name: str) -> tuple[dict[str, list[dict]], int | None]:
    """({model: its current rows}, free models of the last good update) of one source."""
    con.row_factory = sqlite3.Row
    prev: dict[str, list[dict]] = {}
    for r in con.execute("SELECT * FROM free_offer WHERE source = ? AND status = 'current'", (name,)):
        prev.setdefault(r["model"], []).append(_row(r))
    row = con.execute("SELECT free_models FROM free_source WHERE name = ?", (name,)).fetchone()
    return prev, (row["free_models"] if row is not None else None)


def record_failure(con, s, at: str, note: str, requests: int) -> None:
    con.execute("BEGIN IMMEDIATE")
    try:
        _ensure(con, s)
        con.execute("UPDATE free_source SET last_try_at = ?, last_note = ? WHERE name = ?", (at, note[:2000], s.name))
        n = con.execute("SELECT count(*) FROM free_offer WHERE source = ? AND status = 'current'", (s.name,)).fetchone()
        con.execute("INSERT INTO free_check(source, at, ok, offers, requests, note) VALUES (?,?,?,?,?,?)",
                    (s.name, at, 0, n[0], requests, note[:2000]))
        con.execute("COMMIT")
    except BaseException:
        con.execute("ROLLBACK")
        raise


def update_source(con, s, read, at: str, requests: int) -> dict:
    """Write one source's read in one transaction. Returns {added, gone, offers, notes}."""
    con.row_factory = sqlite3.Row
    con.execute("BEGIN IMMEDIATE")
    try:
        _ensure(con, s)
        old = {(r["model"], r["provider"]): _row(r) for r in con.execute(
            "SELECT * FROM free_offer WHERE source = ?", (s.name,))}
        current = {k for k, r in old.items() if r["status"] == "current"}
        listed = {o["model"] for o in read.offers}       # by model id: a renamed provider is not a vanished offer
        from ..refdata.validate import SourceSkipped, vanish_problem      # 0.43.7 (F1): carried offers count as kept
        why = vanish_problem(len(current), sum(1 for k in current if k[0] in listed or k[0] in read.carried),
                             "offers", "free.sqlite")
        if why is not None:
            raise SourceSkipped(f"{s.name}: {why}")
        new_keys = set()
        added = 0
        for o in read.offers:
            key = (o["model"], o["provider"])
            if key in new_keys:
                continue
            new_keys.add(key)
            prev = old.get(key)
            if prev is None or prev["status"] != "current":
                added += 1
            usable = prev.get("usable") if prev is not None and prev["status"] == "current" else None
            nokey = prev.get("nokey") if prev is not None and prev["status"] == "current" else None
            row = {**{c: None for c in COLS}, **{k: o.get(k) for k in COLS if k in o}, "source": s.name,
                   "status": "current", "first_seen": (prev or {}).get("first_seen") or at, "last_seen": at,
                   "last_checked": at, "gone_at": None, "usable": usable, "nokey": nokey}
            con.execute(f"INSERT OR REPLACE INTO free_offer({', '.join(COLS)}) VALUES ({', '.join('?' * len(COLS))})",
                        [(_dump(row[c]) if c in JSON_COLS else row[c]) for c in COLS])
        gone = 0
        for key, prev in old.items():
            if key in new_keys or prev["status"] != "current" or key[0] in read.carried:
                continue
            gone += 1
            con.execute("UPDATE free_offer SET status = 'gone', gone_at = ?, usable = NULL, nokey = NULL WHERE source = ? AND "
                        "model = ? AND provider = ?", (at, s.name, key[0], key[1]))
        notes = [str(n) for n in read.notes]
        if read.stopped:
            notes.insert(0, f"stopped at {read.stopped}")
        note = (f"{len(notes)} note(s): " + "; ".join(notes[:10])) if notes else None
        ok = read.stopped is None
        con.execute("UPDATE free_source SET last_try_at = ?, last_note = ? WHERE name = ?",
                    (at, note[:2000] if note else None, s.name))
        if ok:
            con.execute("UPDATE free_source SET last_ok_at = ? WHERE name = ?", (at, s.name))
        if read.free_models is not None:
            con.execute("UPDATE free_source SET free_models = ? WHERE name = ?", (read.free_models, s.name))
        n = con.execute("SELECT count(*) FROM free_offer WHERE source = ? AND status = 'current'", (s.name,)).fetchone()
        con.execute("INSERT INTO free_check(source, at, ok, offers, requests, note) VALUES (?,?,?,?,?,?)",
                    (s.name, at, 1 if ok else 0, n[0], requests, note[:2000] if note else None))
        con.execute("COMMIT")
    except BaseException:
        con.execute("ROLLBACK")
        raise
    return {"added": added, "gone": gone, "offers": n[0], "notes": notes}


def set_usable(con, source: str, model: str, provider: str, usable: dict) -> None:
    con.execute("BEGIN IMMEDIATE")
    try:
        con.execute("UPDATE free_offer SET usable = ? WHERE source = ? AND model = ? AND provider = ? AND status = "
                    "'current'", (_dump(usable), source, model, provider))
        con.execute("COMMIT")
    except BaseException:
        con.execute("ROLLBACK")
        raise


def set_nokey(con, rows: list[tuple[str, str, str]], nokey: dict) -> None:
    """v0.54.0: the anonymous check's value on these current (source, model, provider) rows, in one
    transaction; never the keyed `usable`."""
    con.execute("BEGIN IMMEDIATE")
    try:
        for source, model, provider in rows:
            con.execute("UPDATE free_offer SET nokey = ? WHERE source = ? AND model = ? AND provider = ? AND status = "
                        "'current'", (_dump(nokey), source, model, provider))
        con.execute("COMMIT")
    except BaseException:
        con.execute("ROLLBACK")
        raise
