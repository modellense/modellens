# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""v0.43.3 (plan, review M1-M4,; backlog 60): a URL carrying a
credential or parameters is refused wherever a user types one, every ChatClient and every plan refuses it, and stored
endpoint locations that carry one are cleaned once at start-up. Offline: FakeAPI only."""
from __future__ import annotations

import json
import os
import sqlite3
import stat
import time

import pytest
from click.testing import CliRunner

from modellens import cli, hooks
from modellens import store as store_mod
from modellens.detectors import endpoint as ep
from modellens.schemas import Target
from modellens.service import ModelLens, parse_targets
from modellens.testing import FakeAPI

M = "gpt-4o-2024-08-06"
CLEAN = "http://127.0.0.1:1/v1"
KEY = "sk-test-v0433-0123456789abcdefghij"
SECRET_PARTS = ("uSeRx", "pAsSy", "QsEcReT", "fRaGx")
DIRTY = [
    ("ftp://uSeRx:pAsSy@127.0.0.1:1/v1", "scheme, user info"),
    ("HTTPS://uSeRx:pAsSy@127.0.0.1:1/v1", "user info"),
    ("https://uSeRx:pAsSy@127.0.0.1:1/v1", "user info"),
    ("http://127.0.0.1:1/v1?api-key=QsEcReT", "query"),
    ("http://127.0.0.1:1/v1?", "query"),
    ("http://127.0.0.1:1/v1#fRaGx", "fragment"),
]


class Count(FakeAPI):
    def __init__(self, **kw):
        super().__init__(**kw)
        self.calls = 0

    def __call__(self, method, url, headers, body):
        self.calls += 1
        return super().__call__(method, url, headers, body)


@pytest.fixture
def home(tmp_path, monkeypatch):
    h = tmp_path / "home"
    h.mkdir()
    monkeypatch.setenv("MODELLENS_HOME", str(h))
    monkeypatch.setenv("MODELLENS_API_KEY", KEY)
    return h


def run(tmp_path, monkeypatch, api, args, db="db.sqlite"):
    monkeypatch.setattr(ep, "requests_transport", api)
    return CliRunner().invoke(cli.main, ["--db", str(tmp_path / db), *args])


def lens(tmp_path, db="db.sqlite"):
    return ModelLens(tmp_path / db, tmp_path / "out")


def no_secret(text: str) -> None:
    for s in (*SECRET_PARTS, KEY):
        assert s not in text, s


def seed_dirty(tmp_path, dirty: str, db="db.sqlite", history_extra: str | None = None) -> str:
    """A clean profile stored normally, then made dirty directly through SQLite (as a pre-0.43.3 catalogue holds it)."""
    lz = lens(tmp_path, db)
    try:
        p = lz.upsert(Target(kind="endpoint", location=CLEAN, model_hint=M, api_style="openai"), [])
        lz.upsert(Target(kind="endpoint", location=CLEAN, model_hint=M, api_style="openai"), [])   # a second history row
    finally:
        lz.close()
    con = sqlite3.connect(tmp_path / db)
    try:
        d = json.loads(con.execute("SELECT data FROM profiles WHERE id=?", (p.id,)).fetchone()[0])
        d["target"]["location"] = dirty
        con.execute("UPDATE profiles SET location=?, data=? WHERE id=?", (dirty, json.dumps(d), p.id))
        for rowid, data in con.execute("SELECT rowid, data FROM history WHERE profile_id=?", (p.id,)).fetchall():
            h = json.loads(data)
            h["target"]["location"] = dirty
            con.execute("UPDATE history SET data=? WHERE rowid=?", (json.dumps(h), rowid))
        if history_extra is not None:
            con.execute("INSERT INTO history VALUES (?,?,?)", (p.id, "2099-01-01", history_extra))
        con.commit()
    finally:
        con.close()
    return p.id


def raw_rows(tmp_path, db="db.sqlite"):
    con = sqlite3.connect(f"file:{tmp_path / db}?mode=ro", uri=True)
    try:
        prof = con.execute("SELECT id, location, data, updated_at FROM profiles").fetchall()
        hist = con.execute("SELECT profile_id, data FROM history ORDER BY rowid").fetchall()
        return prof, hist
    finally:
        con.close()


# ================================================================ the helper

@pytest.mark.parametrize("url, what", DIRTY + [
    ("http://uSeRx@127.0.0.1:1/v1", "user info"),
    ("http://127.0.0.1:1\\@evil/v1", "user info"),          # m3: raw `@` before the first `/`
    ("http://uSeRx:pAsSy?x@127.0.0.1/v1", "user info, query"),
    ("http://127.0.0.1\uff03x:1/v1", "unparsable"),           # m3: urlsplit's ValueError is a refusal, never raised
    # (v0.43.4 B3: a broken bracket, `http://[::1/v1`, is "bad IPv6 address" now, with its own sentence: test_v0434)
    ("http://127.0.0.1:1/v1?k=1#f", "query, fragment"),
])
def test_helper_names_the_part_and_never_the_url(url, what):
    assert ep.url_credential_problem(url) == what
    with pytest.raises(ep.CredentialURLError) as ei:
        ep.check_url(url)
    assert f"({what})" in str(ei.value) and "MODELLENS_API_KEY" in str(ei.value)
    no_secret(str(ei.value))
    assert "127.0.0.1" not in str(ei.value) and "evil" not in str(ei.value)


@pytest.mark.parametrize("ok", [CLEAN, "https://api.example.com", "http://[::1]:8080/v1", "openrouter",
                                "/local/path#1?x", "https://host/v1/@scope", "HTTP://Host:8080/V1", None, 7])
def test_helper_passes_names_paths_and_clean_urls(ok):
    assert ep.url_credential_problem(ok) is None


def test_strip_location_keeps_everything_else_byte_exact():
    assert ep.strip_location("HTTP://u:p@Host.EXAMPLE:0/V1/x?k=1#f") == "HTTP://Host.EXAMPLE:0/V1/x"
    assert ep.strip_location("http://u:p?x@host/v1") == "http://host/v1"
    assert ep.strip_location("http://host:99999/v1#f") == "http://host:99999/v1"
    assert ep.strip_location(CLEAN) == CLEAN and ep.strip_location("/a/b?c") == "/a/b?c"


# ================================================================ AT0/AT1: probe refuses, nothing sent or written

@pytest.mark.parametrize("plan_only", [False, True])
@pytest.mark.parametrize("url, what", DIRTY)
def test_at1_probe_refuses_before_anything(tmp_path, monkeypatch, home, url, what, plan_only):
    api = Count()
    r = run(tmp_path, monkeypatch, api, ["probe", url, "--model", M, *(["--plan-only", "--json"] if plan_only else [])])
    assert r.exit_code == 2, r.output
    assert "the URL carries a credential or parameters" in r.output and f"({what})" in r.output
    no_secret(r.output)
    assert api.calls == 0 and not (home / "key-alias-salt").exists()
    prof, hist = raw_rows(tmp_path)
    assert prof == [] and hist == []


def test_at1_no_key_refuses_too(tmp_path, monkeypatch, home):
    api = Count()
    r = run(tmp_path, monkeypatch, api, ["probe", "https://uSeRx:pAsSy@127.0.0.1:1/v1", "--no-key"])
    assert r.exit_code == 2 and api.calls == 0
    no_secret(r.output)


# ================================================================ AT2: --targets

def test_at2_targets_line_refused_by_number_before_any_plan(tmp_path, monkeypatch, home):
    f = tmp_path / "t.txt"
    f.write_text(f"openrouter {M}\n{CLEAN} {M}\n# c\nhttp://127.0.0.1:2/v1?api-key=QsEcReT {M}\n")
    api = Count()
    r = run(tmp_path, monkeypatch, api, ["probe", "--targets", str(f), "--plan-only"])
    assert r.exit_code == 2 and "line 4: the URL carries a credential or parameters (query)" in r.output, r.output
    assert "plan:" not in r.output and api.calls == 0
    no_secret(r.output)
    assert parse_targets(f"openrouter {M}\n{CLEAN} {M}\n".encode(), 256, 65536) == [(1, "openrouter", M),
                                                                                     (2, CLEAN, M)]


# ================================================================ AT3: endpoints, REST

@pytest.mark.parametrize("args", [
    ["endpoints", "lookup", "https://uSeRx:pAsSy@api.example.com/v1"],
    ["endpoints", "lookup", "https://api.example.com/v1?key=QsEcReT"],
    ["endpoints", "show", "https://api.example.com/v1#fRaGx"],
])
def test_at3_other_commands_refuse(tmp_path, monkeypatch, home, args):
    api = Count()
    r = run(tmp_path, monkeypatch, api, args)
    assert r.exit_code == 2 and "the URL carries a credential or parameters" in r.output, r.output
    no_secret(r.output)
    assert api.calls == 0


def test_at3_rest_probe_422_without_the_value(tmp_path, home):
    from starlette.testclient import TestClient

    from modellens.api import create_app
    lz = lens(tmp_path)
    try:
        c = TestClient(create_app(lz))
        for url, _ in DIRTY:
            for body in ({"base_url": url}, {"base_url": url, "plan_only": True}):
                r = c.post("/probe", json=body)
                assert r.status_code == 422, (url, r.text)
                assert "base_url: value_error" in r.json()["error"]
                no_secret(r.text)
        assert lz.store.list() == []
    finally:
        lz.close()


# ================================================================ AT4: start-up cleaning

def test_at4_any_command_cleans_once_ids_kept(tmp_path, monkeypatch, home):
    dirty = "https://uSeRx:pAsSy@Host.Example:8443/v1?api-key=QsEcReT#fRaGx"
    pid = seed_dirty(tmp_path, dirty)
    before, _ = raw_rows(tmp_path)
    r = run(tmp_path, monkeypatch, Count(), ["list"])
    assert r.exit_code == 0, r.output
    assert r.stderr.count("cleaned 1 stored endpoint location(s)") == 1
    no_secret(r.output)
    assert "https://Host.Example:8443/v1" in r.stdout            # m12: host case and port kept
    prof, hist = raw_rows(tmp_path)
    assert [(p[0], p[1]) for p in prof] == [(pid, "https://Host.Example:8443/v1")]
    assert prof[0][3] == before[0][3]                              # updated_at unchanged
    assert json.loads(prof[0][2])["target"]["location"] == "https://Host.Example:8443/v1"
    assert len(hist) == 2 and all(json.loads(h[1])["target"]["location"] == "https://Host.Example:8443/v1"
                                  for h in hist)
    r2 = run(tmp_path, monkeypatch, Count(), ["list"])
    assert r2.exit_code == 0 and "cleaned" not in r2.stderr
    lz = lens(tmp_path)                                            # a later clean probe finds the cleaned profile
    try:
        assert lz.store.find_by_target("endpoint", "https://Host.Example:8443/v1", M).id == pid
        assert lz.cleaned_locations == (0, False)
    finally:
        lz.close()


def test_at4_plan_only_and_json_runs_clean_too(tmp_path, monkeypatch, home):
    pid = seed_dirty(tmp_path, "http://uSeRx:pAsSy@127.0.0.1:1/v1")
    r = run(tmp_path, monkeypatch, Count(), ["drift", pid, "--plan-only", "--json"])
    assert r.exit_code == 0, r.output
    assert "cleaned 1 stored endpoint location(s)" in r.stderr
    json.loads(r.stdout)                                           # stdout stays one JSON document
    no_secret(r.output)
    assert raw_rows(tmp_path)[0][0][1] == CLEAN


def test_at4_unparsable_history_row_is_left_and_other_rows_cleaned(tmp_path, monkeypatch, home):
    pid = seed_dirty(tmp_path, "http://127.0.0.1:1/v1?api-key=QsEcReT", history_extra="{not json")
    lz = lens(tmp_path)
    try:
        assert lz.cleaned_locations == (1, False)
    finally:
        lz.close()
    _, hist = raw_rows(tmp_path)
    assert [h[1] for h in hist if h[0] == pid][-1] == "{not json"
    assert all(json.loads(h[1])["target"]["location"] == CLEAN for h in hist if h[1] != "{not json")


def test_at4_nothing_found_means_no_write(tmp_path, home, monkeypatch):
    lz = lens(tmp_path)
    try:
        lz.upsert(Target(kind="endpoint", location="https://host/v1/@scope", model_hint=M), [])
        lz.upsert(Target(kind="file", location=str(tmp_path / "a@b#c?d")), [])
    finally:
        lz.close()
    lz = lens(tmp_path)
    try:
        conn = lz.store._conn
        before = conn.total_changes
        assert lz.cleaned_locations == (0, False)
        assert lz.store.clean_credential_locations() == (0, False)
        with lz.store._lock:                # the job heartbeat thread writes on this connection under the lock
            assert conn.total_changes == before and not conn.in_transaction
    finally:
        lz.close()


# ================================================================ AT4b: locked and read-only catalogues

@pytest.mark.quiet
def test_at4b_locked_db_warns_once_and_goes_on(tmp_path, monkeypatch, home):
    pid = seed_dirty(tmp_path, "http://uSeRx:pAsSy@127.0.0.1:1/v1")
    other = sqlite3.connect(tmp_path / "db.sqlite", isolation_level=None)
    other.execute("BEGIN IMMEDIATE")
    try:
        api = Count()
        r = run(tmp_path, monkeypatch, api, ["list"])
        assert r.exit_code == 0, r.output
        assert r.stderr.count("were not cleaned (the catalogue is locked or read-only)") == 1
        no_secret(r.output)
        r = run(tmp_path, monkeypatch, api, ["drift", pid, "--plan-only"])
        assert r.exit_code == 2 and f"the stored location of profile {pid}" in r.output, r.output
        no_secret(r.output)
        assert api.calls == 0
        t0 = time.monotonic()
        lz = lens(tmp_path)
        try:
            assert time.monotonic() - t0 < 3       # the cleaning step waits 200 ms, not the 5 s default (m11)
            assert lz.cleaned_locations == (0, True)
            assert lz.store._conn.execute("PRAGMA busy_timeout").fetchone()[0] == 5000      # m11: restored
        finally:
            lz.close()
    finally:
        other.rollback()
        other.close()


def test_at4b_read_only_db_warns_and_goes_on(tmp_path, monkeypatch, home):
    seed_dirty(tmp_path, "http://127.0.0.1:1/v1#fRaGx")
    db = tmp_path / "db.sqlite"
    os.chmod(db, stat.S_IRUSR)
    try:
        r = run(tmp_path, monkeypatch, Count(), ["list"])
        assert r.exit_code == 0, r.output
        assert "were not cleaned" in r.stderr
        no_secret(r.output)
    finally:
        os.chmod(db, stat.S_IRUSR | stat.S_IWUSR)


# ================================================================ AT5: every client, every stored-location reader

@pytest.mark.parametrize("url, _", DIRTY)
def test_at5_chat_client_refuses_before_any_transport_call(url, _):
    api = Count()
    with pytest.raises(ep.CredentialURLError):
        ep.ChatClient(url, M, "openai", KEY, api)
    with pytest.raises(ep.CredentialURLError):
        ep.client_for(url, M, "openai", None, api)
    with pytest.raises(ep.CredentialURLError):
        ep.detect_keyless(url, M, transport=api)
    assert api.calls == 0


def test_at5_rdap_client_never_sends_to_a_user_info_url():
    from modellens.hostinfo import rdap
    assert not rdap.url_allowed("https://uSeRx:pAsSy@rdap.example/ip/1", False)
    with pytest.raises(ep.CredentialURLError):
        ep.ChatClient("https://uSeRx:pAsSy@rdap.example", None, rdap.PROVIDER, None, Count())


def test_at5_every_plan_refuses_a_credential_base():
    with pytest.raises(ep.CredentialURLError):
        hooks.make_plan("probe", "http://uSeRx:pAsSy@127.0.0.1:1/v1", "openai", M, None, [])


@pytest.mark.parametrize("args", [
    ["chat", "{id}", "-m", "hi", "--plan-only"],
    ["chat", "{id}", "-m", "hi", "--no-log"],
    ["drift", "{id}"],
    ["drift", "{id}", "--plan-only", "--json"],
    ["evaluate", "{id}", "--plan-only"],
    ["route", "suggest", "{id}"],
])
def test_at5_stored_dirty_profile_refused_before_any_plan_or_print(tmp_path, monkeypatch, home, args):
    pid = seed_dirty(tmp_path, "https://uSeRx:pAsSy@127.0.0.1:1/v1?api-key=QsEcReT")
    monkeypatch.setattr(store_mod.Store, "clean_credential_locations", lambda self: (0, True))   # as if locked
    api = Count()
    r = run(tmp_path, monkeypatch, api, [a.replace("{id}", pid) for a in args])
    assert r.exit_code == 2, r.output
    assert f"the stored location of profile {pid} is not usable (user info, query)" in r.output
    assert "plan:" not in r.output
    no_secret(r.output)
    assert api.calls == 0


def test_at5_sweep_makes_a_dirty_profile_an_error_row(tmp_path, monkeypatch, home):
    pid = seed_dirty(tmp_path, "https://uSeRx:pAsSy@127.0.0.1:1/v1")
    monkeypatch.setattr(store_mod.Store, "clean_credential_locations", lambda self: (0, True))
    api = Count()
    r = run(tmp_path, monkeypatch, api, ["drift", "--all"])
    assert r.exit_code == 1 and pid in r.output and "StoredLocationError" in r.output, r.output
    no_secret(r.output)
    assert api.calls == 0


# ================================================================ AT6: hostile 8 MiB strings, time-boxed

@pytest.mark.quiet
def test_at6_helper_on_8_mib_hostile_strings_is_fast():
    big = 8 * 1024 * 1024
    cases = ["http://" + "@" * big, "http://" + "a" * big + "?", "https://" + "[" * big, "http://" + "/" * big,
             "x" * big + "://" + "@?#" * 1000, "http://" + "%" * big, "http://" + "é" * (big // 2)]
    t0 = time.monotonic()
    for c in cases:
        ep.url_credential_problem(c)
        ep.strip_location(c)
    assert time.monotonic() - t0 < 2.0


def test_fld_cleaning_leaves_no_secret_bytes_in_the_file(tmp_path, monkeypatch, home):
    """0.43.3: the live rows were clean but the old content stayed readable in the file's freed space; the cleaning
    runs with secure_delete (and a WAL checkpoint), so the bytes are gone too."""
    dirty = "https://uSeRx:pAsSy@Host.Example:8443/v1?api-key=QsEcReT#fRaGx"
    pid = seed_dirty(tmp_path, dirty)
    con = sqlite3.connect(tmp_path / "db.sqlite")      # older copies elsewhere in the file (re-saves, deleted rows)
    try:
        data = con.execute("SELECT data FROM profiles WHERE id=?", (pid,)).fetchone()[0]
        for i in range(3):
            con.execute("UPDATE profiles SET data=?, name=? WHERE id=?", (data, "n%d" % i, pid))
            con.execute("INSERT INTO history(profile_id, ts, data) VALUES (?, ?, ?)", (pid, "2026-01-0%dT00:00:00" % (i + 1), data))
            con.commit()
        con.execute("DELETE FROM history WHERE ts LIKE '2026-01-0%'")
        con.commit()
    finally:
        con.close()
    r = run(tmp_path, monkeypatch, Count(), ["list"])
    assert r.exit_code == 0 and "cleaned 1" in r.stderr, r.output
    assert "older copies" not in r.stderr
    for f in tmp_path.glob("*.sqlite*"):
        raw = f.read_bytes()
        for secret in (b"pAsSy", b"uSeRx", b"QsEcReT", b"fRaGx"):
            assert secret not in raw, (f.name, secret)
