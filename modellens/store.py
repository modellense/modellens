# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""SQLite catalog of profiles, their history, and modification jobs."""
from __future__ import annotations

import json
import os
import re
import sqlite3
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from uuid import uuid4

from . import secrets
from .refine import settle_indicators
from .schemas import ModelProfile

SCHEMA = """
CREATE TABLE IF NOT EXISTS profiles (
  id TEXT PRIMARY KEY, kind TEXT, location TEXT, name TEXT, family TEXT,
  data TEXT NOT NULL, created_at TEXT, updated_at TEXT);
CREATE TABLE IF NOT EXISTS history (
  profile_id TEXT, ts TEXT, data TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS jobs (
  id TEXT PRIMARY KEY, profile_id TEXT, modifier TEXT, params TEXT,
  status TEXT, result TEXT, created_at TEXT, updated_at TEXT,
  progress REAL DEFAULT 0, message TEXT DEFAULT '', log TEXT DEFAULT '');
CREATE INDEX IF NOT EXISTS idx_profiles_loc ON profiles(kind, location);
CREATE TABLE IF NOT EXISTS evals (
  id TEXT PRIMARY KEY, profile_id TEXT, suite TEXT, suite_sha256 TEXT,
  settings TEXT, metrics TEXT, samples TEXT, warnings TEXT, created_at TEXT);
CREATE TABLE IF NOT EXISTS providers (
  id INTEGER PRIMARY KEY, name TEXT NOT NULL UNIQUE COLLATE NOCASE,
  kind TEXT NOT NULL CHECK (kind IN ('storefront','router','host','upstream')), created_at TEXT);
CREATE TABLE IF NOT EXISTS provider_links (
  provider_id INTEGER NOT NULL, profile_id TEXT NOT NULL, hop INTEGER NOT NULL DEFAULT 0,
  source TEXT NOT NULL CHECK (source IN ('user','endpoints','listing','route','served_by')), detail TEXT,
  created_at TEXT, UNIQUE (provider_id, profile_id, hop, source));
CREATE INDEX IF NOT EXISTS idx_provider_links_profile ON provider_links(profile_id);
CREATE TABLE IF NOT EXISTS drift_schedule (
  key TEXT PRIMARY KEY, every_s INTEGER, last_started TEXT, last_finished TEXT, last_exit INTEGER);
CREATE TABLE IF NOT EXISTS alerts (
  id INTEGER PRIMARY KEY, at TEXT, kind TEXT, command TEXT, schedule TEXT, result TEXT, exit INTEGER, severity TEXT,
  doc TEXT, delivery TEXT);
CREATE INDEX IF NOT EXISTS idx_alerts_at ON alerts(at);
"""
LABEL_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:/-]{0,99}")


def valid_label(v, what: str = "label") -> None:
    if not isinstance(v, str) or not LABEL_RE.fullmatch(v) or ".." in v:
        raise ValueError(f"invalid {what} {v!r}: letters, digits and ._:/- only, up to 100 characters, "
                         "no '..' (labels are never used as paths)")


CLEAN_BUSY_MS = 200     # v0.43.3: the start-up cleaning's busy timeout, restored afterwards


def _clean_location(loc: str | None) -> str | None:
    """scheme://host[:port]/path only: no userinfo, query or fragment (keys can hide there; v0.12.0 #19)."""
    if not loc:
        return loc
    from urllib.parse import urlsplit, urlunsplit
    u = urlsplit(loc)
    if not u.scheme or not u.netloc:
        return loc
    host = u.hostname or ""
    if ":" in host:
        host = f"[{host}]"
    try:
        port = u.port
    except ValueError:          # an invalid port is dropped, never an error (review F11)
        port = None
    netloc = host + (f":{port}" if port else "")
    return urlunsplit((u.scheme, netloc, u.path, "", ""))


_OWNER: dict[int, str] = {}


def _owner() -> str:
    """host:pid:token, fixed for the life of this process (v0.7.0 R7/R8): a restarted process with the
    same host and pid never adopts an old job, and a hostname change mid-run keeps the same owner."""
    import socket
    pid = os.getpid()
    if pid not in _OWNER:  # keyed by pid so a forked child gets its own owner
        _OWNER[pid] = f"{socket.gethostname()}:{pid}:{uuid4().hex[:8]}"
    return _OWNER[pid]


STALE_S = 180   # a job whose heartbeat is older than this is dead, whatever its host or pid (v0.7.0 R5)


def _owner_alive(owner: str | None) -> bool:
    """Fast path only: False when the owner is on this host and its pid is certainly gone; True otherwise
    (undecided: the heartbeat decides). Never probes on Windows, where signal 0 is CTRL_C_EVENT (R6)."""
    import socket
    if not owner or ":" not in owner:
        return False
    parts = owner.split(":")
    if len(parts) < 3:
        return False                 # pre-token owners (development builds): treat as dead
    host, pid = ":".join(parts[:-2]), parts[-2]
    if host != socket.gethostname() or os.name == "nt" or not pid.isdigit() or int(pid) >= 2**31:
        return True
    try:
        os.kill(int(pid), 0)
    except ProcessLookupError:
        return False
    except OSError:
        return True
    return True


def _job_alive(owner: str | None, heartbeat_at: str | None) -> bool:
    if not owner or not heartbeat_at or not _owner_alive(owner):
        return False
    try:
        age = (datetime.now(timezone.utc) - datetime.fromisoformat(heartbeat_at)).total_seconds()
    except ValueError:
        return False
    return age <= STALE_S


class StaleProfile(Exception):
    """v0.44.3 (H1, review M1): `save(p, expect_updated_at=)` found another `updated_at` stored (`gone`: no row at all;
    never re-inserted). Nothing was written; `ModelLens.correct` maps it."""

    def __init__(self, pid: str, *, gone: bool = False):
        super().__init__(pid)
        self.pid, self.gone = pid, gone


class RemovalRefused(Exception):
    """v0.22.0: a profile kept by `Store.remove_profile`: live jobs (`jobs`, ids) or children (`children`, [{id,
    field}]). The service turns it into `Conflict`."""

    def __init__(self, pid: str, *, children: list | None = None, jobs: list | None = None):
        super().__init__(pid)
        self.pid, self.children, self.jobs = pid, children or [], jobs or []


def _profile(data) -> ModelProfile:
    """v0.28.0: every profile read from the catalogue, with the registered secrets (canary
    token forms, literals) masked, so data stored before a plugin registered them never reaches output unmasked."""
    extras = secrets.registered()
    if not any(extras):
        return settle_indicators(ModelProfile.model_validate_json(data))         # v0.68.0
    return settle_indicators(ModelProfile.model_validate(secrets.scrub_tree(json.loads(data), extras)))


def _scrubbed_in_place(p: ModelProfile) -> None:
    """v0.28.0: the one choke point for writes: every string value of the profile (evidence values,
    notes, list and dict members, fields) scrubbed with the registered secrets before it is stored; the caller's
    object is updated too, so what it prints next is the stored text."""
    extras = secrets.registered()
    if not any(extras):
        return
    clean = ModelProfile.model_validate(secrets.scrub_tree(p.model_dump(mode="json"), extras))
    for name in type(p).model_fields:
        setattr(p, name, getattr(clean, name))


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _key_hosts(key: str) -> list[str]:
    """0.43.6 (E2): the host of a `location_key` (brackets dropped for IPv6) and, for an IDNA host, its Unicode form:
    the substrings a stored spelling of it must contain."""
    rest = key.split("://", 1)[1]
    host = rest.split("/", 1)[0].split("?", 1)[0]
    if host.startswith("["):
        host = host[1:host.find("]")] if "]" in host else host[1:]
    else:
        host = host.rsplit(":", 1)[0] if ":" in host else host
    out = [host]
    if "xn--" in host:
        try:
            out.append(host.encode("ascii").decode("idna"))
        except UnicodeError:
            pass
    return out


class Store:
    def __init__(self, path: str | Path = "modellens.db"):
        self.path = str(path)
        self._lock = threading.Lock()
        self._conn = sqlite3.connect(self.path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._conn.executescript(SCHEMA)
        cols = {r["name"] for r in self._conn.execute("PRAGMA table_info(jobs)")}
        for col, ddl in (("progress", "REAL DEFAULT 0"), ("message", "TEXT DEFAULT ''"), ("log", "TEXT DEFAULT ''"),
                         ("owner", "TEXT"), ("heartbeat_at", "TEXT")):
            if col not in cols:  # upgrade a v0.1 database in place
                self._conn.execute(f"ALTER TABLE jobs ADD COLUMN {col} {ddl}")
        self._conn.commit()

    def clean_credential_locations(self) -> tuple[int, bool]:
        """v0.43.3 (review M3): start-up housekeeping. Endpoint profiles whose stored location carries user
        info, a query or a fragment get it stripped (`endpoint.strip_location`: everything else as stored) in the
        `location` column, the profile's `target.location` and the history rows of those profiles only (a history row
        that does not parse is left as it is). One indexed SQL query first; nothing found = no write, no transaction.
        A locked or read-only catalogue: a short busy timeout for this step only, then (0, True) and the command goes
        on. Returns (profiles cleaned, skipped). `updated_at` and ids are unchanged. Prints nothing."""
        q = ("SELECT id, location FROM profiles WHERE kind='endpoint' AND "
             "(location LIKE '%@%' OR location LIKE '%?%' OR location LIKE '%#%')")
        try:
            rows = self._conn.execute(q).fetchall()
        except sqlite3.Error:
            return 0, True
        if not rows:
            return 0, False
        from .detectors.endpoint import strip_location
        if not any(strip_location(r["location"]) != r["location"] for r in rows):
            return 0, False

        def clean_doc(text: str) -> str | None:
            try:
                d = json.loads(text)
            except ValueError:
                return None
            t = d.get("target") if isinstance(d, dict) else None
            if not isinstance(t, dict) or not isinstance(t.get("location"), str):
                return None
            new = strip_location(t["location"])
            if new == t["location"]:
                return None
            t["location"] = new
            return json.dumps(d, ensure_ascii=False, separators=(",", ":"))

        conn, n = self._conn, 0
        with self._lock:
            try:
                old_ms = conn.execute("PRAGMA busy_timeout").fetchone()[0]
                old_sd = conn.execute("PRAGMA secure_delete").fetchone()[0]
            except sqlite3.Error:
                return 0, True
            try:
                conn.execute(f"PRAGMA busy_timeout = {CLEAN_BUSY_MS}")
                # 0.43.3: the old row content would stay readable in the file's freed space; zero it as it is freed
                conn.execute("PRAGMA secure_delete = ON")
                conn.execute("BEGIN IMMEDIATE")
                try:
                    for r in conn.execute(q).fetchall():          # re-selected inside: two commands never both clean
                        loc = strip_location(r["location"])
                        if loc == r["location"]:
                            continue
                        prow = conn.execute("SELECT data FROM profiles WHERE id=?", (r["id"],)).fetchone()
                        data = clean_doc(prow["data"]) if prow else None
                        conn.execute("UPDATE profiles SET location=?, data=coalesce(?, data) WHERE id=?",
                                     (loc, data, r["id"]))
                        for h in conn.execute("SELECT rowid, data FROM history WHERE profile_id=?",
                                              (r["id"],)).fetchall():
                            if (hd := clean_doc(h["data"])) is not None:
                                conn.execute("UPDATE history SET data=? WHERE rowid=?", (hd, h["rowid"]))
                        n += 1
                    conn.commit()
                    if n:
                        # secure_delete zeroes only what this transaction frees; copies from earlier saves
                        # (older row versions, deleted history rows) live elsewhere in the file. VACUUM rewrites the
                        # whole file from the live rows; then the WAL is emptied. A failure is reported, never fatal.
                        try:
                            conn.execute("VACUUM")
                        except sqlite3.Error:
                            self.cleaning_vacuum_failed = True
                        try:
                            conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
                        except sqlite3.Error:
                            pass
                except BaseException:
                    try:
                        conn.rollback()
                    except sqlite3.Error:
                        pass
                    raise
            except sqlite3.Error:            # locked by another writer (the GUI, a probe) or read-only: skip, warn
                return 0, True
            finally:
                for pragma in (f"PRAGMA busy_timeout = {int(old_ms)}",        # restored,
                               f"PRAGMA secure_delete = {int(old_sd)}"):       # each on its own (re-check m)
                    try:
                        conn.execute(pragma)
                    except sqlite3.Error:
                        pass
        return n, False

    def close(self) -> None:
        """Close the connection under the lock, so no other thread is inside an execute (v0.9.2 review R1)."""
        with self._lock:
            self._conn.close()

    def save(self, p: ModelProfile, *, expect_updated_at: str | None = None) -> ModelProfile:
        """v0.27.0: one BEGIN IMMEDIATE transaction: the profile row, its history row, and its
        non-user provider links rebuilt from the saved profile (user links are never touched by a save).
        v0.44.3 (H1): with `expect_updated_at`, a compare-and-swap: the stored row's `updated_at` is re-read inside the
        transaction; another value (or no row) rolls back and raises StaleProfile."""
        from .providers import links_for
        _scrubbed_in_place(p)
        data = p.model_dump_json()
        links = links_for(p)
        with self._lock:
            conn = self._conn
            conn.execute("BEGIN IMMEDIATE")
            try:
                if expect_updated_at is not None:
                    r = conn.execute("SELECT updated_at FROM profiles WHERE id=?", (p.id,)).fetchone()
                    if r is None or r["updated_at"] != expect_updated_at:
                        raise StaleProfile(p.id, gone=r is None)
                conn.execute(
                    "INSERT INTO profiles VALUES (?,?,?,?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET "
                    "name=excluded.name, family=excluded.family, data=excluded.data, updated_at=excluded.updated_at",
                    (p.id, p.target.kind, p.target.location, str(p.get("identity.name") or ""),
                     str(p.get("identity.family") or ""), data, p.created_at, p.updated_at))
                conn.execute("INSERT INTO history VALUES (?,?,?)", (p.id, _now(), data))
                self._rebuild_links(p.id, links)
                conn.commit()
            except BaseException:
                try:
                    conn.rollback()
                except sqlite3.Error:
                    pass
                raise
        return p

    # ---- providers and links (v0.27.0, Part B)
    def _provider_id(self, name: str, kind: str, create: bool = True) -> int | None:
        r = self._conn.execute("SELECT id FROM providers WHERE name=? COLLATE NOCASE", (name,)).fetchone()
        if r is not None:
            return r["id"]
        if not create:
            return None
        return self._conn.execute("INSERT INTO providers (name, kind, created_at) VALUES (?,?,?)",
                                  (name, kind, _now())).lastrowid

    def _rebuild_links(self, pid: str, links: list) -> None:
        """Inside the caller's transaction: the profile's non-user links become exactly `links`."""
        self._conn.execute("DELETE FROM provider_links WHERE profile_id=? AND source != 'user'", (pid,))
        for name, kind, hop, source, detail in links:
            prov = self._provider_id(name, kind)
            self._conn.execute("INSERT OR IGNORE INTO provider_links VALUES (?,?,?,?,?,?)",
                               (prov, pid, int(hop), source, detail, _now()))

    def link_user(self, name: str, pid: str, hop: int = 0, kind: str = "upstream") -> None:
        with self._lock, self._conn:
            if self._conn.execute("SELECT 1 FROM profiles WHERE id=?", (pid,)).fetchone() is None:
                raise KeyError(pid)
            prov = self._provider_id(name, kind)
            self._conn.execute("INSERT OR IGNORE INTO provider_links VALUES (?,?,?,?,?,?)",
                               (prov, pid, int(hop), "user", "linked by the user", _now()))

    def unlink_user(self, name: str, pid: str) -> int:
        with self._lock, self._conn:
            prov = self._provider_id(name, "upstream", create=False)
            if prov is None:
                return 0
            return self._conn.execute("DELETE FROM provider_links WHERE provider_id=? AND profile_id=? AND "
                                      "source='user'", (prov, pid)).rowcount

    def providers(self) -> tuple[list[dict], int]:
        """(providers with counts of linked existing profiles and their link sources, orphan links). Links whose
        profile is gone (left by a 0.26.x `remove`, M5) are counted, never shown."""
        rows = self._conn.execute(
            "SELECT p.id, p.name, p.kind, COUNT(DISTINCT pr.id) AS profiles, "
            "GROUP_CONCAT(DISTINCT CASE WHEN pr.id IS NOT NULL THEN l.source END) AS sources "
            "FROM providers p LEFT JOIN provider_links l ON l.provider_id = p.id "
            "LEFT JOIN profiles pr ON pr.id = l.profile_id GROUP BY p.id ORDER BY p.name COLLATE NOCASE").fetchall()
        orphans = self._conn.execute("SELECT COUNT(*) FROM provider_links l LEFT JOIN profiles pr ON "
                                     "pr.id = l.profile_id WHERE pr.id IS NULL").fetchone()[0]
        out = [{"name": r["name"], "kind": r["kind"], "profiles": r["profiles"],
                "sources": sorted(set((r["sources"] or "").split(",")) - {""})} for r in rows]
        return out, orphans

    def provider(self, name: str) -> tuple[dict | None, list[dict]]:
        """(provider row or None, its links to existing profiles), exact case-insensitive name."""
        r = self._conn.execute("SELECT id, name, kind FROM providers WHERE name=? COLLATE NOCASE", (name,)).fetchone()
        if r is None:
            return None, []
        links = self._conn.execute(
            "SELECT l.profile_id, l.hop, l.source, l.detail FROM provider_links l JOIN profiles pr ON "
            "pr.id = l.profile_id WHERE l.provider_id=? ORDER BY l.profile_id, l.hop, l.source", (r["id"],)).fetchall()
        return {"name": r["name"], "kind": r["kind"]}, [dict(x) for x in links]

    def rename_provider(self, old: str, new: str, merge: bool = False) -> None:
        """Rename by exact names; onto another existing provider only with `merge` (links moved; a link the target
        already has is dropped as a duplicate)."""
        with self._lock, self._conn:
            a = self._conn.execute("SELECT id FROM providers WHERE name=? COLLATE NOCASE", (old,)).fetchone()
            if a is None:
                raise KeyError(old)
            b = self._conn.execute("SELECT id FROM providers WHERE name=? COLLATE NOCASE", (new,)).fetchone()
            if b is not None and b["id"] != a["id"]:
                if not merge:
                    raise ValueError(f"provider {new!r} exists; use --merge to move {old!r}'s links onto it")
                self._conn.execute("UPDATE OR IGNORE provider_links SET provider_id=? WHERE provider_id=?",
                                   (b["id"], a["id"]))
                self._conn.execute("DELETE FROM provider_links WHERE provider_id=?", (a["id"],))
                self._conn.execute("DELETE FROM providers WHERE id=?", (a["id"],))
            else:
                self._conn.execute("UPDATE providers SET name=? WHERE id=?", (new, a["id"]))

    def find_by_target(self, kind: str, location: str, model_hint: str | None = None, *,
                       api_style: str | None = None) -> ModelProfile | None:
        """The stored profile of this target: the same kind and model hint, the newest `updated_at` first (v0.43.3).
        0.43.5 (R1, review M1): an endpoint matches its exact location or any spelling with the same
        `endpoint.location_key` (default port, one trailing `/`, scheme/host case), the union ordered as one list.
        0.43.6 (E2): the key scan reads only rows whose stored location contains the key's host (`LIKE`, ASCII case
        folded by SQLite; an IDNA host also in its Unicode form), and candidates are read one at a time, newest first,
        until the hint matches (no `IN (…)` list). v0.48.0 (review M1a): with `api_style`, a profile of another style
        is skipped when either style is one of the new API families (openai/anthropic profiles match as before)."""
        cand = {r["id"]: r["updated_at"] or "" for r in self._conn.execute(
            "SELECT id, updated_at FROM profiles WHERE kind=? AND location=?", (kind, location))}
        if kind == "endpoint":
            from .detectors.endpoint import location_key
            key = location_key(location)
            if key is not None:
                # review M1: a stored spelling with any non-ASCII character (fullwidth letters, an ideographic dot,
                # non-ASCII case) is compared too, whatever its host; review M2: the host is escaped for LIKE
                pats = ["%" + h.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
                        for h in _key_hosts(key)]
                where = " OR ".join(["location LIKE ? ESCAPE '\\'"] * len(pats) + ["location GLOB '*[^ -~]*'"])
                for r in self._conn.execute(f"SELECT id, location, updated_at FROM profiles WHERE kind=? AND ({where})",
                                            (kind, *pats)):
                    if r["id"] not in cand and location_key(r["location"]) == key:
                        cand[r["id"]] = r["updated_at"] or ""
        for pid in sorted(cand, key=lambda i: (cand[i], [-ord(c) for c in i]), reverse=True):
            r = self._conn.execute("SELECT data FROM profiles WHERE id=?", (pid,)).fetchone()
            if r is None:
                continue
            p = _profile(r["data"])
            if p.target.model_hint == model_hint and _same_style(p, api_style):
                return p
        return None

    def get(self, pid: str) -> ModelProfile | None:
        r = self._conn.execute("SELECT data FROM profiles WHERE id=?", (pid,)).fetchone()
        return _profile(r["data"]) if r else None

    def ids_with_prefix(self, prefix: str) -> list[dict[str, Any]]:
        """v0.19.1: (id, name) of the profiles whose id starts with `prefix`, newest first. For the CLI's and the
        shell's model-ID resolver only; `get` stays exact."""
        esc = prefix.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        rows = self._conn.execute("SELECT id, name FROM profiles WHERE id LIKE ? ESCAPE '\\' ORDER BY updated_at DESC, "
                                  "id", (esc + "%",))
        return [dict(r) for r in rows]

    def list(self, family: str | None = None) -> list[dict[str, Any]]:
        q, args = "SELECT id, kind, location, name, family, updated_at FROM profiles", []
        if family:
            q += " WHERE family=?"
            args.append(family)
        extras = secrets.registered()
        return [secrets.scrub_tree(dict(r), extras) for r in self._conn.execute(q + " ORDER BY updated_at DESC", args)]

    def history(self, pid: str) -> list[dict[str, Any]]:
        rows = self._conn.execute("SELECT ts, data FROM history WHERE profile_id=? ORDER BY ts", (pid,))
        out = []
        for r in rows:
            p = _profile(r["data"])
            out.append({"ts": r["ts"], "rounds": p.refinement_rounds, "summary": p.summary()})
        return out

    def history_profiles(self, pid: str, limit: int | None = None) -> list[tuple[str, ModelProfile]]:
        """v0.17.0: (ts, full profile) per stored run, oldest first; `limit` keeps the newest N. Rows that do not parse
        are skipped (review m9)."""
        q = "SELECT ts, data FROM history WHERE profile_id=? ORDER BY rowid DESC"   # insertion order (review F13)
        args: list = [pid]
        if limit is not None:
            q += " LIMIT ?"
            args.append(int(limit))
        out = []
        for r in self._conn.execute(q, args):
            try:
                out.append((r["ts"], _profile(r["data"])))
            except ValueError:
                continue
        return out[::-1]

    def history_rows(self, pid: str) -> list[tuple[int, str, ModelProfile | None]]:
        """v0.30.0 (`drift --prune`): (rowid, ts, profile or None when the row does not parse), in rowid order."""
        out = []
        for r in self._conn.execute("SELECT rowid, ts, data FROM history WHERE profile_id=? ORDER BY rowid", (pid,)):
            try:
                out.append((r["rowid"], r["ts"], _profile(r["data"])))
            except ValueError:
                out.append((r["rowid"], r["ts"], None))
        return out

    def delete_history_rows(self, pid: str, rowids: list[int]) -> int:
        """v0.30.0 (`drift --prune`): delete these history rows of one profile in one BEGIN IMMEDIATE transaction;
        the profile row, its evidence and every other table are untouched. Returns the number deleted."""
        with self._lock:
            conn = self._conn
            conn.execute("BEGIN IMMEDIATE")
            try:
                n = 0
                for rid in rowids:
                    n += conn.execute("DELETE FROM history WHERE profile_id=? AND rowid=?", (pid, int(rid))).rowcount
                conn.commit()
            except BaseException:
                try:
                    conn.rollback()
                except sqlite3.Error:
                    pass
                raise
        return n

    def delete(self, pid: str) -> bool:
        with self._lock, self._conn:
            n = self._conn.execute("DELETE FROM profiles WHERE id=?", (pid,)).rowcount
            self._conn.execute("DELETE FROM history WHERE profile_id=?", (pid,))
            self._conn.execute("DELETE FROM provider_links WHERE profile_id=?", (pid,))
        return n > 0

    # ---- removing a profile with what belongs to it (v0.22.0)
    @staticmethod
    def _loads(text):
        """A stored JSON column decoded; a value that does not parse is kept as its text (a backup never fails)."""
        if text is None:
            return None
        try:
            return json.loads(text)
        except (TypeError, ValueError):
            return text

    @staticmethod
    def _lineage_of(data: str) -> dict:
        """lineage.parent/base_profile/job of a stored profile; {} for a row that does not parse."""
        try:
            p = _profile(data)
        except ValueError:
            return {}
        return {k: p.get(f"lineage.{k}") for k in ("parent", "base_profile", "job")}

    def removal_children(self, pid: str, exclude=()) -> list[dict]:
        """[{id, field}]: other profiles whose lineage.parent or lineage.base_profile is `pid`, outside `exclude`.
        Candidates are pre-filtered in SQL, then confirmed with ModelProfile.get; rows that do not parse are skipped."""
        esc = pid.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        rows = self._conn.execute(
            "SELECT id, data FROM profiles WHERE id != ? AND data LIKE ? ESCAPE '\\' AND "
            "(data LIKE '%\"lineage.parent\"%' OR data LIKE '%\"lineage.base_profile\"%') "
            "ORDER BY updated_at, id", (pid, f"%{esc}%")).fetchall()
        out, skip = [], set(exclude) | {pid}
        for r in rows:
            if r["id"] in skip:
                continue
            lin = self._lineage_of(r["data"])
            for k in ("parent", "base_profile"):
                if lin.get(k) == pid:
                    out.append({"id": r["id"], "field": f"lineage.{k}"})
        return out

    def removal_live_jobs(self, pid: str, lineage_job=None, alive=None) -> list[dict]:
        """Queued/running jobs whose owner is alive (`_job_alive`, read-only), on the profile or named by its own
        lineage.job (the child still being made or gated)."""
        alive = alive or _job_alive
        q = "SELECT id, status, profile_id, owner, heartbeat_at FROM jobs WHERE status IN ('queued','running') AND " \
            "(profile_id=?" + (" OR id=?)" if lineage_job else ")") + " ORDER BY created_at, id"
        args = (pid, str(lineage_job)) if lineage_job else (pid,)
        return [{"id": r["id"], "status": r["status"], "profile_id": r["profile_id"]}
                for r in self._conn.execute(q, args).fetchall() if alive(r["owner"], r["heartbeat_at"])]

    def removal_info(self, pid: str, exclude=(), alive=None) -> dict | None:
        """Read-only: the list row, counts, children outside `exclude`, live jobs and lineage links of a profile;
        None when it does not exist."""
        r = self._conn.execute("SELECT id, kind, location, name, family, updated_at, data FROM profiles WHERE id=?",
                               (pid,)).fetchone()
        if r is None:
            return None
        lin = self._lineage_of(r["data"])
        info = {k: r[k] for k in ("id", "kind", "location", "name", "family", "updated_at")}
        for t in ("history", "evals", "jobs"):
            info[t] = self._conn.execute(f"SELECT COUNT(*) FROM {t} WHERE profile_id=?", (pid,)).fetchone()[0]
        info["children"] = self.removal_children(pid, exclude)
        info["live_jobs"] = self.removal_live_jobs(pid, lin.get("job"), alive)
        info["links"] = [v for v in (lin.get("parent"), lin.get("base_profile")) if isinstance(v, str) and v]
        return info

    def removal_record(self, pid: str) -> dict | None:
        """Read-only: everything `remove_profile` deletes for `pid`, in full (the `--json` backup); None if gone."""
        r = self._conn.execute("SELECT data FROM profiles WHERE id=?", (pid,)).fetchone()
        if r is None:
            return None
        hist = [{"ts": h["ts"], "data": self._loads(h["data"])}
                for h in self._conn.execute("SELECT ts, data FROM history WHERE profile_id=? ORDER BY rowid", (pid,))]
        evals = []
        for e in self._conn.execute("SELECT * FROM evals WHERE profile_id=? ORDER BY created_at, id", (pid,)):
            d = dict(e)
            for k in ("settings", "metrics", "samples", "warnings"):
                d[k] = self._loads(d[k])
            evals.append(d)
        jobs = []
        for j in self._conn.execute("SELECT * FROM jobs WHERE profile_id=? ORDER BY created_at, id", (pid,)):
            d = dict(j)
            for k in ("params", "result"):
                d[k] = self._loads(d[k])
            jobs.append(d)
        return {"profile": self._loads(r["data"]), "history": hist, "evals": evals, "jobs": jobs}

    def _delete_rows(self, pid: str) -> None:
        for t, col in (("profiles", "id"), ("history", "profile_id"), ("evals", "profile_id"), ("jobs", "profile_id"),
                       ("provider_links", "profile_id")):          # v0.27.0: links go, providers stay
            self._conn.execute(f"DELETE FROM {t} WHERE {col}=?", (pid,))

    def _commit(self) -> None:
        self._conn.commit()

    def remove_profile(self, pid: str, *, force: bool = False, along=(), alive=None) -> dict | None:
        """One transaction per profile (BEGIN IMMEDIATE ... COMMIT; any exception, KeyboardInterrupt included, rolls
        back explicitly): re-read the profile (None when gone), re-check live jobs (always refused) and children
        outside `along` (refused unless `force`), take the full record, delete the profile, its history, eval runs
        and jobs. Raises RemovalRefused. Never touches other tables, plugin tables or files."""
        with self._lock:
            conn = self._conn
            conn.execute("BEGIN IMMEDIATE")
            try:
                r = conn.execute("SELECT data FROM profiles WHERE id=?", (pid,)).fetchone()
                if r is None:
                    conn.rollback()
                    return None
                jobs = self.removal_live_jobs(pid, self._lineage_of(r["data"]).get("job"), alive)
                if jobs:
                    raise RemovalRefused(pid, jobs=[j["id"] for j in jobs])
                children = self.removal_children(pid, along)
                if children and not force:
                    raise RemovalRefused(pid, children=children)
                record = self.removal_record(pid)
                json.dumps(record)            # a record that cannot be serialised aborts this profile
                self._delete_rows(pid)
                self._commit()
            except BaseException:
                try:
                    conn.rollback()
                except sqlite3.Error:
                    pass
                raise
        return record

    # ---- evaluation runs and gate verdicts (v0.4.0)
    def save_eval(self, profile_id: str, run: dict, warnings: list[str]) -> dict:
        rid = uuid4().hex[:12]
        run, warnings = secrets.scrub_tree(dict(run)), secrets.scrub_tree(list(warnings))   # v0.28.0
        with self._lock, self._conn:
            self._conn.execute("INSERT INTO evals VALUES (?,?,?,?,?,?,?,?,?)",
                               (rid, profile_id, run["suite"], run["suite_sha256"], json.dumps(run["settings"]),
                                json.dumps(run["metrics"]), json.dumps(run["samples"]), json.dumps(warnings), _now()))
        return self.get_eval(rid)

    def get_eval(self, rid: str, samples: bool = True) -> dict | None:
        r = self._conn.execute("SELECT * FROM evals WHERE id=?", (rid,)).fetchone()
        if not r:
            return None
        d = dict(r)
        for k in ("settings", "metrics", "samples", "warnings"):
            d[k] = json.loads(d[k])
        if not samples:
            d.pop("samples")
        return secrets.scrub_tree(d)          # v0.28.0: rows written before a plugin registered

    def list_evals(self, profile_id: str) -> list[dict]:
        rows = self._conn.execute("SELECT id FROM evals WHERE profile_id=? ORDER BY created_at DESC", (profile_id,))
        return [self.get_eval(r["id"], samples=False) for r in rows]

    # ---- drift --every schedules and alerts (v0.53.0)
    def schedule(self, key: str) -> dict | None:
        r = self._conn.execute("SELECT * FROM drift_schedule WHERE key=?", (key,)).fetchone()
        return dict(r) if r else None

    def schedules(self) -> list[dict]:
        return [dict(r) for r in self._conn.execute("SELECT * FROM drift_schedule ORDER BY key")]

    def schedule_started(self, key: str, every_s: int, at: str) -> None:
        """A run of this schedule started (written before its first request; a refused or failed attempt counts)."""
        with self._lock, self._conn:
            self._conn.execute("INSERT INTO drift_schedule (key, every_s, last_started) VALUES (?,?,?) "
                               "ON CONFLICT(key) DO UPDATE SET every_s=excluded.every_s, "
                               "last_started=excluded.last_started", (key, int(every_s), at))

    def schedule_finished(self, key: str, at: str, exit_: int) -> None:
        with self._lock, self._conn:
            self._conn.execute("UPDATE drift_schedule SET last_finished=?, last_exit=? WHERE key=?",
                               (at, int(exit_), key))

    def add_alert(self, meta: dict, build) -> tuple[int, str]:
        """One alert row in its own transaction: insert, `build(id)` → the document's bytes (it may raise, e.g. the
        leftover check: nothing is stored), the registered secrets masked, leftover check again, update. Returns (id,
        the stored document text): what is delivered is exactly what is stored."""
        from .alerts import AlertRefused, leftover
        with self._lock:
            conn = self._conn
            conn.execute("BEGIN IMMEDIATE")
            try:
                cur = conn.execute("INSERT INTO alerts (at, kind, command, schedule, result, exit, severity, doc, "
                                   "delivery) VALUES (?,?,?,?,?,?,?,?,?)",
                                   (meta["at"], meta["kind"], meta["command"], meta.get("schedule"), meta["result"],
                                    meta.get("exit"), meta.get("severity"), "{}", "[]"))
                aid = int(cur.lastrowid)
                data = build(aid)
                text = secrets.scrub_registered(data.decode("utf-8"))
                if leftover(text.encode("utf-8")):
                    raise AlertRefused("the alert document still held a secret-shaped value after scrubbing")
                conn.execute("UPDATE alerts SET doc=? WHERE id=?", (text, aid))
                conn.commit()
            except BaseException:
                try:
                    conn.rollback()
                except sqlite3.Error:
                    pass
                raise
        return aid, text

    def update_delivery(self, aid: int, delivery: list) -> None:
        with self._lock, self._conn:
            self._conn.execute("UPDATE alerts SET delivery=? WHERE id=?",
                               (json.dumps(secrets.scrub_tree(list(delivery))), int(aid)))

    @staticmethod
    def _alert(r) -> dict:
        d = dict(r)
        d["doc"] = secrets.scrub_registered(d.get("doc") or "{}")
        try:
            d["delivery"] = secrets.scrub_tree(json.loads(d.get("delivery") or "[]"))
        except ValueError:
            d["delivery"] = []
        return d

    def alerts(self, since: str | None = None, limit: int = 50) -> list[dict]:
        if since is None:
            rows = self._conn.execute("SELECT * FROM alerts ORDER BY id DESC LIMIT ?", (int(limit),))
        else:
            rows = self._conn.execute("SELECT * FROM alerts WHERE at >= ? ORDER BY id DESC LIMIT ?",
                                      (since, int(limit)))
        return [self._alert(r) for r in rows]

    def alert(self, aid: int) -> dict | None:
        r = self._conn.execute("SELECT * FROM alerts WHERE id=?", (int(aid),)).fetchone()
        return self._alert(r) if r else None

    def alert_selection(self, *, before: str | None = None, keep: int | None = None, everything: bool = False) \
            -> list[int]:
        if everything:
            q, p = "SELECT id FROM alerts ORDER BY id", ()
        elif before is not None:
            q, p = "SELECT id FROM alerts WHERE at < ? ORDER BY id", (before,)
        else:
            q, p = "SELECT id FROM alerts WHERE id NOT IN (SELECT id FROM alerts ORDER BY id DESC LIMIT ?) ORDER BY id", \
                (int(keep),)
        return [r["id"] for r in self._conn.execute(q, p)]

    def remove_alerts(self, ids: list[int]) -> int:
        """Delete these alert rows in one transaction with `secure_delete` on for it (n3)."""
        if not ids:
            return 0
        with self._lock:
            conn = self._conn
            old = conn.execute("PRAGMA secure_delete").fetchone()[0]
            conn.execute("PRAGMA secure_delete=ON")
            try:
                with conn:
                    n = 0
                    for i in range(0, len(ids), 500):
                        part = ids[i:i + 500]
                        n += conn.execute(f"DELETE FROM alerts WHERE id IN ({','.join('?' * len(part))})",
                                          tuple(part)).rowcount
            finally:
                conn.execute(f"PRAGMA secure_delete={int(old)}")
        return n

    # ---- for plugins (v0.8.0): their own tables on this connection, under this lock
    def ensure_schema(self, ddl: str) -> None:
        """Create a plugin's tables (CREATE ... IF NOT EXISTS). The core never alters or drops them."""
        with self._lock, self._conn:
            self._conn.executescript(ddl)

    def execute(self, sql: str, params: tuple = ()) -> list:
        """Run one statement in a transaction; returns the fetched rows (sqlite3.Row)."""
        with self._lock, self._conn:
            return self._conn.execute(sql, params).fetchall()

    # ---- jobs
    def create_job(self, profile_id: str, modifier: str, params: dict, status: str, result: dict) -> dict:
        jid = uuid4().hex[:12]
        params, result = secrets.scrub_tree(params), secrets.scrub_tree(result)         # v0.28.0
        with self._lock, self._conn:
            self._conn.execute(
                "INSERT INTO jobs (id, profile_id, modifier, params, status, result, created_at, updated_at, owner, "
                "heartbeat_at) VALUES (?,?,?,?,?,?,?,?,?,?)",
                (jid, profile_id, modifier, json.dumps(params), status, json.dumps(result, default=str), _now(), _now(),
                 _owner(), _now()))
        return self.get_job(jid)

    def update_job(self, jid: str, status: str | None = None, result: dict | None = None,
                   progress: float | None = None, message: str | None = None, log_line: str | None = None) -> None:
        sets, args = ["updated_at=?"], [_now()]
        result, message, log_line = (secrets.scrub_tree(v) for v in (result, message, log_line))   # v0.28.0 (M1)
        if status is not None:
            sets.append("status=?"), args.append(status)
        if result is not None:
            sets.append("result=?"), args.append(json.dumps(result, default=str))
        if progress is not None:
            sets.append("progress=?"), args.append(round(progress, 4))
        if message is not None:
            sets.append("message=?"), args.append(message[:500])
        if log_line is not None:  # keep the last ~200 KB of log
            sets.append("log=substr(coalesce(log,'') || ?, -200000)"), args.append(log_line.rstrip() + "\n")
        with self._lock, self._conn:
            self._conn.execute(f"UPDATE jobs SET {', '.join(sets)} WHERE id=?", (*args, jid))

    def interrupt_stale_jobs(self) -> int:
        """Jobs left queued/running by a process that is gone can't resume; mark them. Jobs whose owner is
        alive (another CLI or API process on this host) or on another host are left alone (v0.7.0 R1)."""
        rows = self._conn.execute("SELECT id, owner, heartbeat_at FROM jobs "
                                  "WHERE status IN ('queued','running')").fetchall()
        dead = [r["id"] for r in rows if not _job_alive(r["owner"], r["heartbeat_at"])]
        with self._lock, self._conn:
            for jid in dead:
                self._conn.execute("UPDATE jobs SET status='interrupted', updated_at=? WHERE id=?", (_now(), jid))
        return len(dead)

    def heartbeat(self) -> None:
        """Stamp every queued/running job this process owns (v0.7.0 R5)."""
        with self._lock, self._conn:
            self._conn.execute("UPDATE jobs SET heartbeat_at=? WHERE owner=? AND status IN ('queued','running')",
                               (_now(), _owner()))

    def live_jobs(self, owner: str | None = None) -> list[dict]:
        """Queued/running jobs owned by this process (or `owner`): id, status, profile_id, modifier (v0.9.0)."""
        rows = self._conn.execute("SELECT id, status, profile_id, modifier FROM jobs WHERE owner=? AND "
                                  "status IN ('queued','running') ORDER BY created_at", (owner or _owner(),))
        return [dict(r) for r in rows.fetchall()]

    def get_job(self, jid: str, with_log: bool = False) -> dict | None:
        r = self._conn.execute("SELECT * FROM jobs WHERE id=?", (jid,)).fetchone()
        if not r:
            return None
        d = dict(r)
        d["params"], d["result"] = json.loads(d["params"]), json.loads(d["result"])
        if not with_log:
            d["log_tail"] = (d.pop("log") or "").splitlines()[-10:]
        return secrets.scrub_tree(d)          # v0.28.0






    def list_jobs(self, profile_id: str | None = None) -> list[dict]:
        q = "SELECT id FROM jobs" + (" WHERE profile_id=?" if profile_id else "") + " ORDER BY created_at DESC"
        return [self.get_job(r["id"]) for r in self._conn.execute(q, (profile_id,) if profile_id else ())]


def _same_style(p: ModelProfile, style: str | None) -> bool:
    """v0.48.0 (review M1a): a stored endpoint profile is the target's only when the styles agree, if either is one of
    the new API families (openai/anthropic profiles keep the 0.47 rule: the style is not compared)."""
    if p.target.kind != "endpoint":
        return True
    from . import families
    from .detectors.endpoint import style_for
    mine = p.target.api_style or style_for(str(p.target.location), None)
    if style is None:            # a caller that names no style never gets a family profile
        return not families.is_family(mine)
    if not (families.is_family(mine) or families.is_family(style)):
        return True
    return mine == style
