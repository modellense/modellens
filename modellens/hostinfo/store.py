# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""`$MODELLENS_HOME/hostinfo.sqlite` (v0.42.0): host details of endpoints.

A file of its own, created 0600 only by a write (never seeded), read plain `mode=ro` (0.44.2: no `immutable`, the
refdata/free read rule), never created or given a sidecar by a read. Tables: `host_lookup` (one row per host: when it
was resolved, the addresses kept with their class, the domain the RDAP domain lookup settled on), `ip_rdap` (one row
per address asked), `domain_rdap` (one row per domain name asked), `bootstrap` (the parsed service table of each bootstrap file, keyed by
its full URL, base + file name (fix round m2: a stub's copy is never used by a real run, nor the reverse), with its fetch
date). Only the allow-listed fields of are ever stored (rdap.py builds them); nothing is deleted.
"""
from __future__ import annotations

import json
import os
import sqlite3
from pathlib import Path

FILE = "hostinfo.sqlite"
SCHEMA = """
CREATE TABLE IF NOT EXISTS host_lookup(host TEXT PRIMARY KEY, looked_at TEXT, addresses TEXT, domain TEXT, status TEXT,
    note TEXT);
CREATE TABLE IF NOT EXISTS ip_rdap(address TEXT PRIMARY KEY, cidr TEXT, name TEXT, holder TEXT, country TEXT,
    country_source TEXT, registry TEXT, registered TEXT, last_changed TEXT, looked_at TEXT, result TEXT, note TEXT);
CREATE TABLE IF NOT EXISTS domain_rdap(domain TEXT PRIMARY KEY, ldh_name TEXT, registrar TEXT, created TEXT,
    expires TEXT, nameservers TEXT, status TEXT, looked_at TEXT, result TEXT, note TEXT);
CREATE TABLE IF NOT EXISTS bootstrap(url TEXT PRIMARY KEY, file TEXT, fetched_at TEXT, services TEXT);
"""
JSON_COLS = {"host_lookup": ("addresses",), "ip_rdap": ("asns", "contacts"),
             "domain_rdap": ("nameservers", "status", "contacts"), "bootstrap": ("services",)}
COLS = {
    "host_lookup": ("host", "looked_at", "addresses", "domain", "status", "note"),
    "ip_rdap": ("address", "cidr", "name", "holder", "country", "country_source", "registry", "registered",
                "last_changed", "looked_at", "result", "note", "city", "city_region", "asns", "contacts", "reader"),
    "domain_rdap": ("domain", "ldh_name", "registrar", "created", "expires", "nameservers", "status", "looked_at",
                    "result", "note", "contacts", "reader"),
    "bootstrap": ("url", "file", "fetched_at", "services"),
}
# columns added after 0.42.0's first build, per table (F1: country_source; v0.47.0: the widened allow-list)
ADDED = {"ip_rdap": ("country_source", "city", "city_region", "asns", "contacts", "reader"),
         "domain_rdap": ("contacts", "reader")}
KEYS = {"host_lookup": "host", "ip_rdap": "address", "domain_rdap": "domain", "bootstrap": "url"}


def db_path() -> Path:
    from ..paths import mll_home
    return mll_home() / FILE


def home_path() -> Path:
    """The file's path without creating the home (reads create nothing)."""
    return Path(os.environ.get("MODELLENS_HOME") or "~/.modellens").expanduser() / FILE


def connect_rw() -> sqlite3.Connection:
    path = db_path()
    if not path.exists():
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        os.close(fd)
    con = sqlite3.connect(path, isolation_level=None)
    con.row_factory = sqlite3.Row
    con.executescript(SCHEMA)
    for table, cols in ADDED.items():    # a file written before the column existed (F1; v0.47.0 H3)
        have = {r[1] for r in con.execute(f"PRAGMA table_info({table})")}    # noqa: S608 — constant names
        for col in cols:
            if col not in have:
                con.execute(f"ALTER TABLE {table} ADD COLUMN {col} {'INTEGER' if col == 'reader' else 'TEXT'}")
    return con


def _decode(table: str, r: sqlite3.Row) -> dict:
    d = dict(r)
    for k in JSON_COLS.get(table, ()):
        try:
            d[k] = json.loads(d[k]) if d.get(k) else None
        except ValueError:
            d[k] = None
    if table in ("ip_rdap", "domain_rdap"):      # v0.47.1 (backlog 191/192): rows a 0.47.0 reader stored, read by today's rules
        from . import rdap
        if isinstance(d.get("contacts"), list):
            d["contacts"] = [c for c in d["contacts"] if isinstance(c, dict) and isinstance(c.get("email"), str)
                             and rdap.role_mailbox(c["email"])] or None
        for k in ("city", "city_region"):
            if isinstance(d.get(k), str) and not rdap.place_name(d[k]):
                d[k] = None
    return d


def read() -> dict[str, dict[str, dict]]:
    """{table: {key: row}} of every table; empty without the file or its tables (read-only)."""
    from ..refdata import store as rs
    out: dict[str, dict[str, dict]] = {t: {} for t in COLS}
    path = home_path()
    if not path.is_file():
        return out
    con = rs.connect_ro(path)
    con.row_factory = sqlite3.Row
    try:
        tables = {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
        for t in COLS:
            if t in tables:
                out[t] = {r[KEYS[t]]: _decode(t, r) for r in con.execute(f"SELECT * FROM {t}")}   # noqa: S608
    finally:
        con.close()
    return out


def write(rows: dict[str, list[dict]]) -> None:
    """Upsert every row of `rows` ({table: [row]}) in one transaction."""
    if not any(rows.values()):
        return
    con = connect_rw()
    try:
        con.execute("BEGIN IMMEDIATE")
        try:
            for t, items in rows.items():
                cols = COLS[t]
                for row in items:
                    vals = [json.dumps(row.get(c), sort_keys=True, ensure_ascii=True)
                            if c in JSON_COLS.get(t, ()) and row.get(c) is not None else row.get(c) for c in cols]
                    con.execute(f"INSERT OR REPLACE INTO {t}({', '.join(cols)}) VALUES "        # noqa: S608
                                f"({', '.join('?' for _ in cols)})", vals)
            con.execute("COMMIT")
        except BaseException:
            con.execute("ROLLBACK")
            raise
    finally:
        con.close()
