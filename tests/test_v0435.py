# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""v0.43.5 (plan): R1 a re-probe of another spelling of the same base updates its profile;
backlog 161 (URL masking through escapes and quotes), 162 (MODELLENS_DEBUG on every branch, "1 HTTP request"), 163
(user info and a bad port: one step). Offline."""
from __future__ import annotations

import pytest
from click.testing import CliRunner

from modellens import cli, progress
from modellens.detectors import endpoint as ep
from modellens.schemas import Target
from modellens.service import ModelLens
from modellens.shell import strip_url_params
from modellens.testing import FakeAPI

M = "gpt-4o-2024-08-06"
KEY = "sk-test-v0435-0123456789abcdefghij"
QUICK = ["--no-guardrails"]


@pytest.fixture
def env(tmp_path, monkeypatch):
    h = tmp_path / "home"
    h.mkdir()
    monkeypatch.setenv("MODELLENS_HOME", str(h))
    monkeypatch.setenv("MODELLENS_API_KEY", KEY)
    monkeypatch.delenv("MODELLENS_DEBUG", raising=False)
    return tmp_path


def run(tmp, monkeypatch, transport, args):
    monkeypatch.setattr(ep, "requests_transport", transport)
    return CliRunner().invoke(cli.main, ["--db", str(tmp / "db.sqlite"), *args])


def profiles(tmp):
    lz = ModelLens(tmp / "db.sqlite", tmp / "out")
    try:
        return {r["id"]: (r["location"], lz.store.get(r["id"]).target.model_hint, len(lz.store.history(r["id"])))
                for r in lz.store.list()}
    finally:
        lz.close()


# ---------------------------------------------------------------- R1
KEYS = [("https://h.example/api", "https://h.example/api"), ("HTTPS://H.Example:443/api/", "https://h.example/api"),
        ("http://h:80/v1", "http://h/v1"), ("http://h:8080/v1", "http://h:8080/v1"), ("https://h/API", "https://h/API"),
        ("http://[::1]:80/v1/", "http://[::1]/v1"), ("http://[::1]:9/v1", "http://[::1]:9/v1"),
        ("https://bücher.example/v1", "https://xn--bcher-kva.example/v1"), ("/models/x", None), ("NAME", None),
        ("http://[::1/v1", None)]


@pytest.mark.parametrize("url, key", KEYS)
def test_r1_location_key(url, key):
    assert ep.location_key(url) == key


def test_r1_location_key_equals_mll_gui_norm_url():
    reads = pytest.importorskip("mll_gui.reads")
    for url, _ in KEYS:
        assert ep.location_key(url) == reads.norm_url(url), url


def test_r1_another_spelling_updates_the_same_profile(env, monkeypatch):
    r = run(env, monkeypatch, FakeAPI(served=M), ["probe", "http://127.0.0.1:80/v1", "--model", M, *QUICK])
    assert r.exit_code == 0, r.output
    (pid, (loc, hint, n)), = profiles(env).items()
    for spelling in ("http://127.0.0.1/v1/", "HTTP://127.0.0.1/v1"):
        r = run(env, monkeypatch, FakeAPI(served=M), ["probe", spelling, "--model", M, *QUICK])
        assert r.exit_code == 0, r.output
    after = profiles(env)
    assert list(after) == [pid]
    assert after[pid][0] == "http://127.0.0.1:80/v1"            # the stored spelling stays (review m2)
    assert after[pid][2] > n                                     # history continues


@pytest.mark.parametrize("other", ["http://127.0.0.1:81/v1", "http://127.0.0.1/V1"])
def test_r1_another_port_or_path_case_is_another_target(env, monkeypatch, other):
    for url in ("http://127.0.0.1/v1", other):
        assert run(env, monkeypatch, FakeAPI(served=M), ["probe", url, "--model", M, *QUICK]).exit_code == 0
    assert len(profiles(env)) == 2


def test_r1_alias_with_another_hint_is_another_profile(env, monkeypatch):
    assert run(env, monkeypatch, FakeAPI(served=M), ["probe", "http://127.0.0.1/v1", "--model", M, *QUICK]).exit_code == 0
    assert run(env, monkeypatch, FakeAPI(served="gpt-4o-mini"),
               ["probe", "http://127.0.0.1:80/v1/", "--model", "gpt-4o-mini", *QUICK]).exit_code == 0
    assert sorted(h for _, h, _ in profiles(env).values()) == sorted(["gpt-4o-mini", M])


def test_r1_alias_and_exact_both_stored_the_newest_wins(env):
    lz = ModelLens(env / "db.sqlite", env / "out")
    try:
        a = lz.upsert(Target(kind="endpoint", location="http://h/v1", model_hint=M), [])
        b = lz.store.save(a.model_copy(update={"id": "bbbbbbbbbbbb", "updated_at": "2099-01-01T00:00:00+00:00",
                                               "target": a.target.model_copy(update={"location": "http://h:80/v1/"})}))
        assert lz.store.find_by_target("endpoint", "http://h/v1", M).id == b.id      # newest updated_at, not exact
        lz.store.save(lz.store.get(a.id).model_copy(update={"updated_at": "2099-01-02T00:00:00+00:00"}))  # a newest
        assert lz.store.find_by_target("endpoint", "http://h:80/v1/", M).id == a.id
        assert lz.store.find_by_target("endpoint", "http://h/v1", "other") is None
        assert lz.store.find_by_target("file", "/x/model", None) is None
    finally:
        lz.close()


def test_r1_non_url_locations_match_exactly(env):
    lz = ModelLens(env / "db.sqlite", env / "out")
    try:
        p = lz.upsert(Target(kind="endpoint", location="not-a-url", model_hint=M), [])
        assert lz.store.find_by_target("endpoint", "not-a-url", M).id == p.id
        assert lz.store.find_by_target("endpoint", "NOT-A-URL", M) is None
    finally:
        lz.close()


def test_r1_provider_links_and_stored_preference_survive_an_alias_probe(env, monkeypatch):
    assert run(env, monkeypatch, FakeAPI(served=M), ["probe", "http://127.0.0.1/v1", "--model", M, *QUICK]).exit_code == 0
    (pid, _), = profiles(env).items()
    r = CliRunner().invoke(cli.main, ["--db", str(env / "db.sqlite"), "provider", "link", "Acme", pid])
    assert r.exit_code == 0, r.output
    assert run(env, monkeypatch, FakeAPI(served=M), ["probe", "http://127.0.0.1:80/v1/", "--model", M, *QUICK]).exit_code == 0
    lz = ModelLens(env / "db.sqlite", env / "out")
    try:
        assert [r["id"] for r in lz.store.list()] == [pid]
        names = {d["name"] for d in lz.store.providers()[0]}
        assert "Acme" in names
        assert lz.store.find_by_target("endpoint", "http://127.0.0.1:80/v1/", M).id == pid   # drift/routing lookups
    finally:
        lz.close()


# ---------------------------------------------------------------- 161
@pytest.mark.parametrize("line", [
    'probe "https://h/v1?k=a\\" SECRET" --model x',
    "probe 'https://h/v1?a=it'\"'\"'s SECRET' -m x",
    "probe https://h/v1?a='q SECRET' -m x",
    'probe https://h/v1?a="q SECRET" -m x',
    "probe https://h/v1?a=b\\ SECRET -m x",
])
def test_161_masking_runs_to_the_end_of_the_shell_word(line):
    out = strip_url_params(line)
    assert "SECRET" not in out and out.endswith(" -m x" if "-m x" in line else "--model x"), out
    assert "https://h/v1?…" in out
    import shlex
    shlex.split(out)                                     # the kept line still parses (an open quote is closed)


def test_161_masking_leaves_the_rest_as_typed():
    assert strip_url_params("probe https://h/v1 -m y?z") == "probe https://h/v1 -m y?z"
    assert strip_url_params("probe https://h/v1?a#b x") == "probe https://h/v1?…#… x"
    assert strip_url_params('probe "https://h/v1" -m "a b"') == 'probe "https://h/v1" -m "a b"'


# ---------------------------------------------------------------- 162
def bad_value(*a, **k):
    raise ValueError(f"bad value {KEY}")


def test_162_debug_shows_the_traceback_on_the_value_error_branch(env, monkeypatch):
    r = run(env, monkeypatch, bad_value, ["probe", "http://127.0.0.1:1/v1", "--model", M, *QUICK])
    assert r.exit_code == 1 and isinstance(r.exception, SystemExit) and KEY not in r.output, r.output
    monkeypatch.setenv("MODELLENS_DEBUG", "1")
    r = run(env, monkeypatch, bad_value, ["probe", "http://127.0.0.1:1/v1", "--model", M, *QUICK])
    assert r.exit_code == 1 and isinstance(r.exception, ValueError)


def test_162_one_http_request_noun():
    import io
    buf = io.StringIO()
    p = progress.Progress(buf, "normal")
    p.requests = 1
    p.done("probe")
    p.stopped("probe")
    p.requests = 2
    p.done("probe")
    text = buf.getvalue()
    assert "probe: done, 1 HTTP request in" in text and "stopped after 1 HTTP request\n" in text
    assert "probe: done, 2 HTTP requests in" in text


# ---------------------------------------------------------------- 163
class _P:
    def __init__(self, loc):
        self.id = "cccccccccccc"
        self.target = Target(kind="endpoint", location=loc, model_hint=M)


def test_163_user_info_and_a_bad_port_get_one_step_advice():
    with pytest.raises(ep.StoredLocationError) as e:
        ep.check_stored_location(_P("https://u:pw@h.example:0/v1"))
    msg = str(e.value)
    assert "user info" in msg and "port" in msg and "cannot be cleaned" in msg and "pw" not in msg
    with pytest.raises(ep.StoredLocationError) as e:
        ep.check_stored_location(_P("https://u:pw@h.example/v1"))
    assert "cleans it" in str(e.value)
