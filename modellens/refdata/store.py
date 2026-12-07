# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""`MODELLENS_HOME/refdata.sqlite` (v0.31.0): mll's own reference data, apart from the catalogue.

Created 0600 on the first `refdata update` or `refdata map`, seeded from the shipped snapshot so a first local write
never loses what the snapshot gave. Reads open it plain `mode=ro` (0.44.2: no `immutable`; a read waits up to 5 s on a
writer) and never create it or a sidecar; without the file reads use the snapshot (`MODELLENS_REFDATA_SNAPSHOT`: a path,
empty = none). One source's update runs in one transaction: a source that fails writes only its `last_try_at` and `last_note`.

Prices are history: a row is inserted only when its values differ from the newest row of that (source, ref_id,
seller, valid_from); rows are never updated or deleted. `price_current` says which rows the latest update listed.
"""
from __future__ import annotations

import json
import os
import sqlite3
from dataclasses import dataclass, field
from pathlib import Path

from .validate import KEPT_NOTES, RefRows, systematic_problem

SCHEMA = """
CREATE TABLE IF NOT EXISTS source(name TEXT PRIMARY KEY, licence TEXT, attribution TEXT, redistributable INTEGER,
    last_ok_at TEXT, last_try_at TEXT, last_note TEXT);
CREATE TABLE IF NOT EXISTS model(source TEXT, ref_id TEXT, creator TEXT, name TEXT, family TEXT, release_date TEXT,
    knowledge_cutoff TEXT, open_weights INTEGER, retrieved_at TEXT, PRIMARY KEY(source, ref_id));
CREATE TABLE IF NOT EXISTS alias(source TEXT, ref_id TEXT, alias_norm TEXT, alias TEXT, kind TEXT);
CREATE INDEX IF NOT EXISTS alias_norm ON alias(alias_norm);
CREATE TABLE IF NOT EXISTS price(id INTEGER PRIMARY KEY, source TEXT, ref_id TEXT, seller TEXT, input REAL,
    output REAL, cache_read REAL, cache_write REAL, effective TEXT, valid_from TEXT, valid_to TEXT, source_url TEXT,
    retrieved_at TEXT);
CREATE TABLE IF NOT EXISTS price_current(source TEXT, ref_id TEXT, seller TEXT, valid_from TEXT, price_id INTEGER,
    PRIMARY KEY(source, ref_id, seller, valid_from));
CREATE TABLE IF NOT EXISTS mapping(model_id TEXT PRIMARY KEY, ref_id TEXT, at TEXT);
CREATE TABLE IF NOT EXISTS update_log(id INTEGER PRIMARY KEY, at TEXT, source TEXT, added INTEGER, changed INTEGER,
    removed INTEGER, detail TEXT);
CREATE TABLE IF NOT EXISTS speed(source TEXT, ref_id TEXT, statistic TEXT, tokens_per_s REAL, ttft_s REAL, as_of TEXT,
    retrieved_at TEXT);
CREATE TABLE IF NOT EXISTS fact(source TEXT, ref_id TEXT, key TEXT, value REAL, version TEXT, retrieved_at TEXT);
CREATE TABLE IF NOT EXISTS modality(source TEXT, ref_id TEXT, side TEXT, kind TEXT);
"""
# 0.54.0: `modality` (allow-listed input/output kinds) is replaced whole per source update; a file
# from before 0.54.0 has none until its next write (reads see no modality rows until `refdata update`)
# 0.31.1: `speed` and `fact` are replaced whole per source update (no history) and display only
PRICE_FIELDS = ("input", "output", "cache_read", "cache_write", "effective", "valid_to", "source_url")
DETAIL_IDS = 50              # ref_ids kept per list in update_log.detail (counts are complete)


def db_path() -> Path:
    from ..paths import mll_home
    return mll_home() / "refdata.sqlite"


def _home_path() -> Path:
    """The file's path without creating the home (reads must create nothing)."""
    return Path(os.environ.get("MODELLENS_HOME") or "~/.modellens").expanduser() / "refdata.sqlite"


def exists() -> bool:
    return _home_path().is_file()


def snapshot_path() -> Path | None:
    v = os.environ.get("MODELLENS_REFDATA_SNAPSHOT")
    if v is None:
        return Path(__file__).resolve().parent / "snapshot.json"
    return Path(v) if v.strip() else None


@dataclass
class View:
    """Everything a read needs, in memory: from refdata.sqlite, else the snapshot, else empty (`origin`)."""
    origin: str = "none"
    sources: dict = field(default_factory=dict)       # name -> {licence, attribution, redistributable, last_ok_at, ...}
    models: dict = field(default_factory=dict)        # (source, ref_id) -> row
    aliases: list = field(default_factory=list)       # {source, ref_id, norm, alias, kind}
    prices: list = field(default_factory=list)        # current price rows
    mappings: dict = field(default_factory=dict)      # model_id -> ref_id
    speeds: list = field(default_factory=list)        # 0.31.1: {source, ref_id, statistic, tokens_per_s, ttft_s, ...}
    facts: list = field(default_factory=list)         # 0.31.1: {source, ref_id, key, value, version, retrieved_at}
    modalities: list = field(default_factory=list)    # 0.54.0: {source, ref_id, side, kind}

    def redistributable(self, source: str) -> bool:
        return bool((self.sources.get(source) or {}).get("redistributable"))


_CACHE: dict = {}


def _snapshot_view(path: Path | None) -> View:
    if path is None or not path.is_file():
        return View()
    key = ("snap", str(path), path.stat().st_mtime_ns)
    if _CACHE.get("key") == key:
        return _CACHE["view"]
    doc = json.loads(path.read_text(encoding="utf-8"))
    v = View(origin="snapshot")
    for s in doc.get("sources") or []:
        v.sources[s["name"]] = dict(s)
    for m in doc.get("models") or []:
        v.models[(m["source"], m["ref_id"])] = dict(m)
    from .validate import norm
    v.aliases = [{**a, "norm": a.get("norm") or norm(a["alias"])} for a in doc.get("aliases") or []]
    v.prices = [dict(p) for p in doc.get("prices") or []]
    v.modalities = [dict(x) for x in doc.get("modalities") or []]
    _CACHE.update(key=key, view=v)
    return v


READ_TIMEOUT = 5.0     # 0.44.2 (G2): seconds a read waits on a writer's lock


def connect_ro(path: Path) -> sqlite3.Connection:
    """0.44.2 (review M1): plain `mode=ro` (no `immutable`): refdata, free and hostinfo stores all use a
    rollback journal, so a read takes the shared lock, waits up to READ_TIMEOUT for a writer (one that has spilled pages
    included) and creates no sidecar. A crashed writer's hot journal fails the read (sqlite3.OperationalError), which
    each caller handles as it handles a damaged file."""
    return sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=READ_TIMEOUT)


def read_view() -> View:
    """The view reads use: refdata.sqlite when it exists (opened read-only), else the snapshot."""
    path = _home_path()
    if not path.is_file():
        return _snapshot_view(snapshot_path())
    st = path.stat()
    key = ("db", str(path), st.st_mtime_ns, st.st_size)
    if _CACHE.get("key") == key:
        return _CACHE["view"]
    con = connect_ro(path)
    try:
        v = _load(con)
    finally:
        con.close()
    _CACHE.update(key=key, view=v)
    return v


def _load(con: sqlite3.Connection) -> View:
    con.row_factory = sqlite3.Row
    v = View(origin="store")
    for r in con.execute("SELECT * FROM source"):
        d = dict(r)
        d["redistributable"] = bool(d["redistributable"])
        v.sources[d["name"]] = d
    for r in con.execute("SELECT * FROM model"):
        d = dict(r)
        d["open_weights"] = None if d["open_weights"] is None else bool(d["open_weights"])
        v.models[(d["source"], d["ref_id"])] = d
    v.aliases = [{"source": r["source"], "ref_id": r["ref_id"], "norm": r["alias_norm"], "alias": r["alias"],
                  "kind": r["kind"]} for r in con.execute("SELECT * FROM alias")]
    v.prices = [dict(r) for r in con.execute(
        "SELECT p.* FROM price p JOIN price_current c ON c.price_id = p.id ORDER BY p.id")]
    v.mappings = {r["model_id"]: r["ref_id"] for r in con.execute("SELECT * FROM mapping")}
    tables = {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
    if "speed" in tables:                         # 0.31.1: a 0.31.0 file has neither table until its next write
        v.speeds = [dict(r) for r in con.execute("SELECT * FROM speed ORDER BY rowid")]
    if "fact" in tables:
        v.facts = [dict(r) for r in con.execute("SELECT * FROM fact ORDER BY rowid")]
    if "modality" in tables:                      # 0.54.0: older files have none until their next write
        v.modalities = [dict(r) for r in con.execute("SELECT * FROM modality ORDER BY rowid")]
    from .match import rehome
    rehome(v)
    return v


# ---------------------------------------------------------------- writes
def connect_rw() -> sqlite3.Connection:
    """Open (creating 0600 and seeding from the snapshot on first use) for writing."""
    path = db_path()
    new = not path.exists()
    if new:
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        os.close(fd)
    con = sqlite3.connect(path, isolation_level=None)
    con.row_factory = sqlite3.Row
    con.executescript(SCHEMA)
    if new:
        seed(con, _snapshot_view(snapshot_path()))
    return con


def seed(con: sqlite3.Connection, v: View) -> None:
    if v.origin != "snapshot":
        return
    con.execute("BEGIN IMMEDIATE")
    try:
        for s in v.sources.values():
            con.execute("INSERT OR REPLACE INTO source VALUES (?,?,?,?,?,?,?)",
                        (s["name"], s.get("licence"), s.get("attribution"), 1 if s.get("redistributable") else 0,
                         s.get("last_ok_at"), s.get("last_ok_at"), "seeded from the shipped snapshot"))
        _write_rows(con, v, None)
        con.execute("COMMIT")
    except BaseException:
        con.execute("ROLLBACK")
        raise


def _write_rows(con, v: View, only: str | None) -> None:
    for (src, rid), m in v.models.items():
        if only is None or src == only:
            con.execute("INSERT OR REPLACE INTO model VALUES (?,?,?,?,?,?,?,?,?)",
                        (src, rid, m.get("creator"), m.get("name"), m.get("family"), m.get("release_date"),
                         m.get("knowledge_cutoff"), None if m.get("open_weights") is None else int(m["open_weights"]),
                         m.get("retrieved_at")))
    for a in v.aliases:
        if only is None or a["source"] == only:
            con.execute("INSERT INTO alias VALUES (?,?,?,?,?)", (a["source"], a["ref_id"], a["norm"], a["alias"],
                                                                  a["kind"]))
    for p in v.prices:
        if only is None or p["source"] == only:
            _insert_price(con, p["source"], p, p.get("retrieved_at"))
    for x in v.modalities:
        if only is None or x["source"] == only:
            con.execute("INSERT INTO modality VALUES (?,?,?,?)", (x["source"], x["ref_id"], x["side"], x["kind"]))


def _insert_price(con, source: str, p: dict, retrieved_at: str | None) -> int:
    cur = con.execute("INSERT INTO price(source, ref_id, seller, input, output, cache_read, cache_write, effective, "
                      "valid_from, valid_to, source_url, retrieved_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                      (source, p["ref_id"], p["seller"], p.get("input"), p.get("output"), p.get("cache_read"),
                       p.get("cache_write"), p.get("effective"), p.get("valid_from") or "", p.get("valid_to"),
                       p.get("source_url"), retrieved_at))
    con.execute("INSERT OR REPLACE INTO price_current VALUES (?,?,?,?,?)",
                (source, p["ref_id"], p["seller"], p.get("valid_from") or "", cur.lastrowid))
    return cur.lastrowid


def _ensure_source(con, s) -> None:
    con.execute("INSERT OR IGNORE INTO source(name) VALUES (?)", (s.name,))
    con.execute("UPDATE source SET licence = ?, attribution = ?, redistributable = ? WHERE name = ?",
                (s.licence, s.attribution, 1 if s.redistributable else 0, s.name))


def record_failure(con, s, at: str, note: str) -> None:
    """A source that failed writes nothing but its try time and note; its last good rows stay."""
    con.execute("BEGIN IMMEDIATE")
    try:
        _ensure_source(con, s)
        con.execute("UPDATE source SET last_try_at = ?, last_note = ? WHERE name = ?", (at, note[:2000], s.name))
        con.execute("COMMIT")
    except BaseException:
        con.execute("ROLLBACK")
        raise


def _current(con, source: str) -> dict[tuple, dict]:
    return {(r["ref_id"], r["seller"], r["valid_from"] or ""): dict(r) for r in con.execute(
        "SELECT p.* FROM price p JOIN price_current c ON c.price_id = p.id WHERE c.source = ?", (source,))}


def _creator_prices(con) -> dict[tuple, dict]:
    """creators.yaml's current prices, keyed for the systematic check as (ref_id, vendor, '')."""
    out = {}
    for r in con.execute("SELECT p.* FROM price p JOIN price_current c ON c.price_id = p.id WHERE c.source = "
                         "'creators'"):
        out.setdefault((r["ref_id"], r["seller"], ""), dict(r))
    return out


def update_source(con, s, rows: RefRows, at: str) -> dict:
    """Write one source's validated rows in one transaction. Raises SourceSkipped (nothing written but the
    try time and note) on a systematic change. Returns {added, changed, removed, notes}."""
    from .validate import SourceSkipped
    day = at[:10]
    con.execute("BEGIN IMMEDIATE")
    try:
        _ensure_source(con, s)
        old = _current(con, s.name)
        if s.name != "creators":
            # creators.yaml prices are keyed (ref_id, vendor, ''): only a source's creator rows meet them
            why, note = systematic_problem(rows.prices, old, _creator_prices(con))
            if why is not None:
                raise SourceSkipped(f"{s.name}: {why}")
            if note:
                rows.notes.append(note)
        before = {r["ref_id"] for r in con.execute("SELECT ref_id FROM model WHERE source = ?", (s.name,))}
        live = con.execute("SELECT 1 FROM update_log WHERE source = ? LIMIT 1", (s.name,)).fetchone() is not None
        # 0.43.7 (F1): mll's own creators.yaml is never second-guessed, and rows only seeded from the shipped snapshot
        # (no earlier live update of this source) may be replaced whole by the first live read
        if s.name != "creators" and live:
            from .validate import vanish_problem
            why = vanish_problem(len(before), len(before & {m["ref_id"] for m in rows.models}), "models",
                                 "refdata.sqlite")
            if why is not None:
                raise SourceSkipped(f"{s.name}: {why}")
        con.execute("DELETE FROM model WHERE source = ?", (s.name,))
        con.execute("DELETE FROM alias WHERE source = ?", (s.name,))
        con.execute("DELETE FROM price_current WHERE source = ?", (s.name,))
        for m in rows.models:
            con.execute("INSERT INTO model VALUES (?,?,?,?,?,?,?,?,?)",
                        (s.name, m["ref_id"], m.get("creator"), m.get("name"), m.get("family"), m.get("release_date"),
                         m.get("knowledge_cutoff"), None if m.get("open_weights") is None else int(m["open_weights"]),
                         day))
        for a in rows.aliases:
            con.execute("INSERT INTO alias VALUES (?,?,?,?,?)", (s.name, a["ref_id"], a["norm"], a["alias"], a["kind"]))
        con.execute("DELETE FROM speed WHERE source = ?", (s.name,))
        con.execute("DELETE FROM fact WHERE source = ?", (s.name,))
        for x in rows.speeds:
            con.execute("INSERT INTO speed VALUES (?,?,?,?,?,?,?)", (s.name, x["ref_id"], x["statistic"],
                                                                     x.get("tokens_per_s"), x.get("ttft_s"),
                                                                     x.get("as_of"), day))
        for x in rows.facts:
            con.execute("INSERT INTO fact VALUES (?,?,?,?,?,?)", (s.name, x["ref_id"], x["key"], x["value"],
                                                                  x.get("version"), day))
        con.execute("DELETE FROM modality WHERE source = ?", (s.name,))
        for x in rows.modalities:
            con.execute("INSERT INTO modality VALUES (?,?,?,?)", (s.name, x["ref_id"], x["side"], x["kind"]))
        changed: set[str] = set()
        for p in rows.prices:
            key = (p["ref_id"], p["seller"], p.get("valid_from") or "")
            prev = old.get(key)
            if prev is not None and all(prev.get(k) == p.get(k) for k in PRICE_FIELDS):
                con.execute("INSERT OR REPLACE INTO price_current VALUES (?,?,?,?,?)",
                            (s.name, p["ref_id"], p["seller"], key[2], prev["id"]))
                continue
            if prev is not None:
                changed.add(p["ref_id"])
            _insert_price(con, s.name, p, p.get("retrieved_at") or day)
        now_ids = {m["ref_id"] for m in rows.models}
        added, removed = sorted(now_ids - before), sorted(before - now_ids)
        changed_l = sorted(changed & before)
        notes = [str(n) for n in rows.notes]
        note = (f"{len(notes)} note(s): " + "; ".join(notes[:KEPT_NOTES])) if notes else None
        con.execute("UPDATE source SET last_ok_at = ?, last_try_at = ?, last_note = ? WHERE name = ?",
                    (at, at, note[:2000] if note else None, s.name))
        detail = {"added": added[:DETAIL_IDS], "changed": changed_l[:DETAIL_IDS], "removed": removed[:DETAIL_IDS]}
        if rows.modalities_dropped:           # 0.54.0: modality values left out (counted, never the values)
            detail["modalities_dropped"] = rows.modalities_dropped
        con.execute("INSERT INTO update_log(at, source, added, changed, removed, detail) VALUES (?,?,?,?,?,?)",
                    (at, s.name, len(added), len(changed_l), len(removed), json.dumps(detail)))
        con.execute("COMMIT")
    except BaseException:
        con.execute("ROLLBACK")
        raise
    return {"added": len(added), "changed": len(changed_l), "removed": len(removed), "notes": notes}


def set_mapping(con, model_id: str, ref_id: str | None, at: str) -> None:
    con.execute("BEGIN IMMEDIATE")
    try:
        if ref_id is None:
            con.execute("DELETE FROM mapping WHERE model_id = ?", (model_id,))
        else:
            con.execute("INSERT OR REPLACE INTO mapping VALUES (?,?,?)", (model_id, ref_id, at))
        con.execute("COMMIT")
    except BaseException:
        con.execute("ROLLBACK")
        raise


def last_updates() -> list[dict]:
    """The newest update_log row per source (for `refdata diff`); [] without the file."""
    path = _home_path()
    if not path.is_file():
        return []
    con = connect_ro(path)
    con.row_factory = sqlite3.Row
    try:
        rows = con.execute("SELECT u.* FROM update_log u WHERE u.id = (SELECT max(id) FROM update_log v WHERE "
                           "v.source = u.source) ORDER BY u.source").fetchall()
        out = []
        for r in rows:
            d = dict(r)
            d["detail"] = json.loads(d["detail"] or "{}")
            prev = {}
            for kind in ("changed",):
                for rid in d["detail"].get(kind, []):
                    hist = con.execute("SELECT seller, input, output, retrieved_at FROM price WHERE source = ? AND "
                                       "ref_id = ? ORDER BY id DESC LIMIT 4", (d["source"], rid)).fetchall()
                    prev[rid] = [dict(h) for h in hist]
            d["price_history"] = prev
            out.append(d)
        return out
    finally:
        con.close()
