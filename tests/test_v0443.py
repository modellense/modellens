# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""v0.44.3 (plan, row H, and its review's): H1 `correct` is a compare-and-swap;
H2/H3 media wording; H4 a too-big chat turn keeps the queue; H5 plan-only sweep rows; H6 shell guidance lines; H7 a
softmatch never outranks a match; H8 "auth" only from an answer; H9 malformed shipped files = 503; H10 an empty
`guardrails.categories_refused` is a result. Offline."""
from __future__ import annotations

import json
import sqlite3

import pytest
from click.testing import CliRunner

from modellens import cli, media, refine
from modellens import service_probes as sp
from modellens import shell as sh
from modellens.detectors import endpoint as ep
from modellens.schemas import Evidence, Target
from modellens.service import ModelLens, NotFound
from modellens.testing import FakeAPI

M = "gpt-4o-2024-08-06"
KEY = "sk-test-v0443-0123456789abcdefghij"
URL = "http://127.0.0.1:9/v1"


@pytest.fixture
def env(tmp_path, monkeypatch):
    h = tmp_path / "home"
    h.mkdir()
    monkeypatch.setenv("MODELLENS_HOME", str(h))
    monkeypatch.delenv("MODELLENS_API_KEY", raising=False)
    monkeypatch.delenv("MODELLENS_DB", raising=False)
    monkeypatch.setenv("MODELLENS_PLUGINS", "none")
    return tmp_path


def _lens(tmp):
    return ModelLens(tmp / "db.sqlite", tmp / "out")


def invoke(tmp, args, monkeypatch=None, transport=None, input=None):
    if transport is not None:
        monkeypatch.setattr(ep, "requests_transport", transport)
    return CliRunner().invoke(cli.main, ["--db", str(tmp / "db.sqlite"), *args], input=input)


def _seed(tmp, location=URL, model=M):
    lz = _lens(tmp)
    try:
        return lz.upsert(Target(kind="endpoint", location=location, model_hint=model, api_style="openai"), []).id
    finally:
        lz.close()


def _user(p, field):
    return [e.value for e in p.evidence if e.source == "user" and e.field == field]


# ---------------------------------------------------------------- AT1 H1
def _racing(monkeypatch, other, pid, *, times, action=None):
    """The first `times` calls of `ModelLens._apply_reference` (A's read-modify-write, between its read and its save)
    let `other` write first: a correction (a new value each time) or `action`."""
    real = ModelLens._apply_reference
    state = {"n": 0, "inside": False}

    def racing(self, p, *a, **kw):
        if self is not other and not state["inside"] and state["n"] < times:
            state["n"] += 1
            state["inside"] = True
            try:
                (action or (lambda: other.correct(pid, {"identity.vendor": f"B{state['n']}"})))()
            finally:
                state["inside"] = False
        return real(self, p, *a, **kw)
    monkeypatch.setattr(ModelLens, "_apply_reference", racing)
    return state


def test_at1_correction_landing_between_read_and_save_is_kept(env, monkeypatch):
    pid = _seed(env)
    a, b = _lens(env), _lens(env)
    try:
        state = _racing(monkeypatch, b, pid, times=1)
        p, report = a.correct(pid, {"identity.name": "A-name"})
        assert state["n"] == 1 and report["corrected"] == ["identity.name"]
        got = b.get(pid)
        assert _user(got, "identity.name") == ["A-name"] and _user(got, "identity.vendor") == ["B1"]
        assert got.get("identity.name") == "A-name" and got.get("identity.vendor") == "B1"
    finally:
        a.close()
        b.close()


def test_at1_double_conflict_exits_1_and_the_loser_writes_nothing(env, monkeypatch):
    pid = _seed(env)
    b = _lens(env)
    try:
        _racing(monkeypatch, b, pid, times=2)
        r = invoke(env, ["refine", pid, "--set", "identity.name=A-name"])
        assert r.exit_code == 1, r.output
        assert "the profile changed while correcting it; try again" in r.output and "Traceback" not in r.output
        got = b.get(pid)
        assert _user(got, "identity.name") == [] and _user(got, "identity.vendor") == ["B2"]
    finally:
        b.close()


def test_at1_double_conflict_rest_409(env, monkeypatch):
    from starlette.testclient import TestClient

    from modellens import api as api_mod
    pid = _seed(env)
    a, b = _lens(env), _lens(env)
    try:
        _racing(monkeypatch, b, pid, times=2)
        r = TestClient(api_mod.create_app(a)).post(f"/models/{pid}/refine",
                                                     json={"corrections": {"identity.name": "A"}})
        assert r.status_code == 409 and "try again" in r.json()["error"] and "force" not in r.text
    finally:
        a.close()
        b.close()


def test_at1_profile_removed_meanwhile_is_not_found_never_reinserted(env, monkeypatch):
    pid = _seed(env)
    a, b = _lens(env), _lens(env)

    def remove():
        c = sqlite3.connect(env / "db.sqlite")
        c.execute("delete from profiles where id=?", (pid,))
        c.commit()
        c.close()
    try:
        _racing(monkeypatch, b, pid, times=1, action=remove)
        with pytest.raises(NotFound):
            a.correct(pid, {"identity.name": "A"})
        assert b.store.get(pid) is None
    finally:
        a.close()
        b.close()


def test_at1_store_save_compare_and_swap(env):
    from modellens.store import StaleProfile
    pid = _seed(env)
    lz = _lens(env)
    try:
        p = lz.get(pid)
        with pytest.raises(StaleProfile):
            lz.store.save(p, expect_updated_at="2000-01-01T00:00:00+00:00")
        assert lz.store.save(p, expect_updated_at=p.updated_at).id == pid      # matching value: saved
    finally:
        lz.close()


# ---------------------------------------------------------------- AT2 H2/H3
@pytest.mark.parametrize("name, msg, want", [
    ("image-in", "Image too small: it must be at least 8 pixels wide", "unknown"),
    ("audio-in", "audio too short (minimum duration 0.1 s)", "unknown"),
    ("image-in", "image input is not supported by this model", "refused"),
    ("image-in", "image format unsupported: width at least 8", "refused"),          # review m5
])
def test_at2_size_words_are_unknown(name, msg, want):
    got = media.outcome(name, 400, {"error": {"message": msg}})
    assert got["status"] == want and msg[:20] in got["reason"]


def _profile_with(p_hint, measured, user=False):
    from modellens.refine import rebuild
    from modellens.schemas import ModelProfile
    p = ModelProfile(target=Target(kind="endpoint", location="http://h.example/my v1", model_hint=p_hint,
                                   api_style="openai"))
    p.evidence = [Evidence(field=media.FIELD, value=measured, confidence=1.0 if user else 0.9,
                           source="user" if user else media.SOURCE)]
    return rebuild(p)


def test_at3_refusal_names_the_profile_and_quotes_the_location():
    from modellens import chat as cm
    p = _profile_with(None, {"image-in": {"status": "refused", "date": "2026-11-30", "reason": "HTTP 400: image"}})
    with pytest.raises(cm.ChatRefused) as exc:
        cm.check_media(p, ["input:image"])
    text = str(exc.value)
    assert "None" not in text and "--model" not in text and "MODEL_ID" not in text
    assert "'http://h.example/my v1'" in text and f"mll refine {p.id} --set" in text and "measure again" in text


def test_at3_user_set_refusal_names_unset(env, monkeypatch):
    from modellens import chat as cm
    p = _profile_with(M, {"image-in": {"status": "refused", "date": "2026-11-30"}}, user=True)
    with pytest.raises(cm.ChatRefused) as exc:
        cm.check_media(p, ["input:image"])
    text = str(exc.value)
    assert "measure again" not in text and "set by you" in text
    assert f"mll refine {p.id} --unset deployment.media_support" in text


# ---------------------------------------------------------------- AT3 H4
def test_at3_too_big_turn_keeps_the_attach_queue(env, monkeypatch):
    from test_v0390_media import Stub, png, probed
    pid = probed(env)
    monkeypatch.setattr(cli, "chat_loop_wanted", lambda: True)
    stub = Stub()
    monkeypatch.setattr(ep, "requests_transport", stub)
    f = png(env)
    r = CliRunner().invoke(cli.main, ["--db", str(env / "db.sqlite"), "chat", pid, "--no-log", "--attach-kinds",
                                      "image", "--max-input-bytes", "1024"],
                           input=f"/attach {f}\n{'x' * 2048}\n/attach\n/exit\n")
    assert r.exit_code == 0, r.output
    assert "the 1 queued file(s) are kept: /attach lists them, /reset drops them" in r.stderr
    assert r.stderr.count("queued: pic.png") == 1 and "no attachments queued" not in r.stderr
    assert not stub.log


# ---------------------------------------------------------------- AT4 H5
def _bad_port(tmp, pid):
    c = sqlite3.connect(tmp / "db.sqlite")
    d = json.loads(c.execute("select data from profiles where id=?", (pid,)).fetchone()[0])
    d["target"]["location"] = "http://127.0.0.2:99999/v1"
    c.execute("update profiles set data=?, location=? where id=?", (json.dumps(d), d["target"]["location"], pid))
    c.commit()
    c.close()


def test_at4_nothing_plannable_one_error_line_naming_a_reason(env, monkeypatch):
    monkeypatch.setenv("MODELLENS_API_KEY", KEY)
    b = _seed(env, "http://127.0.0.2:9/v1")
    _bad_port(env, b)
    api = FakeAPI(served=M)
    r = invoke(env, ["drift", "--all", "--plan-only"], monkeypatch, api)
    assert r.exit_code == 1 and api.log == []
    assert "  error:" not in r.stdout
    errs = [ln for ln in r.output.splitlines() if ln.startswith("Error:")]
    assert len(errs) == 1 and "no profile could be planned" in errs[0] and f"{b}:" in errs[0] and "port" in errs[0]


def test_at4_partly_plannable_note_on_stderr(env, monkeypatch):
    monkeypatch.setenv("MODELLENS_API_KEY", KEY)
    _seed(env, "http://127.0.0.1:9/v1", "m1")
    b = _seed(env, "http://127.0.0.1:9/v1", "m2")
    _bad_port(env, b)
    api = FakeAPI(served=M)
    r = invoke(env, ["drift", "--all", "--plan-only"], monkeypatch, api)
    assert r.exit_code == 0 and "plan only: nothing was sent" in r.output and api.log == [], r.output
    assert "error:" not in r.stdout and b not in r.stdout
    assert f"note: {b} not planned: " in r.stderr


def test_at4_real_sweep_still_prints_the_row(env, monkeypatch):
    monkeypatch.setenv("MODELLENS_API_KEY", KEY)
    _seed(env, "http://127.0.0.1:9/v1", M)
    b = _seed(env, "http://127.0.0.1:9/v1", "m2")
    _bad_port(env, b)
    r = invoke(env, ["drift", "--all"], monkeypatch, FakeAPI(served=M))
    assert any(ln.startswith(f"  {b}") and "error:" in ln for ln in r.stdout.splitlines()), r.output


# ---------------------------------------------------------------- AT5 H6/H7
def _cmd(*path):
    cmd = cli.main
    for p in path:
        cmd = cmd.commands[p]
    return cmd


def test_at5_guide_line_is_shell_quoted():
    line = sh.guide_line(["provider", "link"], ["a b"], _cmd("provider", "link"), "pid", None, 1)
    assert line.endswith("type: provider link 'a b' MODEL_ID")


def test_at5_guide_line_fills_only_a_usable_kind():
    cmd = _cmd("refdata", "map")
    assert sh.guide_line(["refdata", "map"], [], cmd, "pid", "abcdef012345", 0, kind="file") \
        .endswith("type: refdata map MODEL_ID REF_ID")
    assert sh.guide_line(["refdata", "map"], [], cmd, "pid", "abcdef012345", 0, kind="endpoint") \
        .endswith("type: refdata map abcdef012345 REF_ID")


def _ev(value, conf, source, note=None, field="deployment.service"):
    return Evidence(field=field, value=value, confidence=conf, source=source, note=note)


def test_at5_a_match_outranks_a_newer_softmatch():
    out = refine.merge([_ev("Keyless", 0.3, "keyless:nokey-x", "unverified signature"),
                        _ev("Soft", 0.5, "sigprobe:soft-y", "softmatch: narrows, does not identify")])
    assert out["deployment.service"].value == "Keyless"
    out = refine.merge([_ev("Old", 0.8, "sigprobe:a"), _ev("New", 0.8, "sigprobe:b")])
    assert out["deployment.service"].value == "New"                      # a fresh match still wins
    out = refine.merge([_ev("S1", 0.5, "sigprobe:a", "softmatch: x"), _ev("S2", 0.5, "sigprobe:b", "softmatch: y")])
    assert out["deployment.service"].value == "S2"                       # only softmatches: the latest
    out = refine.merge([_ev("Mine", 1.0, "user"), _ev("Later", 0.8, "sigprobe:b", field="deployment.service")])
    assert out["deployment.service"].value == "Mine"                     # a user item first
    out = refine.merge([_ev("G", 0.3, "sigprobe:a", field="deployment.gateway"),
                        _ev("H", 0.5, "sigprobe:b", "softmatch: z", field="deployment.gateway")])
    assert out["deployment.gateway"].value == "G"


# ---------------------------------------------------------------- AT6 H8
class Keyless:
    """GET /models without a key answers `status` (with `body`, `headers`); every request recorded."""

    def __init__(self, status, body=None, headers=None):
        self.status, self.body, self.headers, self.log = status, body, headers or {}, []

    def __call__(self, method, url, headers, body, **kw):
        self.log.append((method, url, dict(headers or {})))
        return self.status, dict(self.headers), self.body if self.body is not None else {"error": {"message": "x"}}


def _nokey(env, monkeypatch, transport):
    return invoke(env, ["probe", URL, "--model", M, "--no-key"], monkeypatch, transport)


def _auth_items(p):
    return [e for e in p.evidence if e.field == "deployment.auth"]


def test_at6_no_answer_keeps_the_stored_auth(env, monkeypatch):
    r = _nokey(env, monkeypatch, Keyless(401, {"error": {"message": "Missing bearer authentication in header"}},
                                         {"www-authenticate": "Bearer"}))
    assert r.exit_code == 0 and "auth: required (bearer)" in r.output, r.output
    lz = _lens(env)
    (row,) = lz.store.list()
    pid = row["id"]
    lz.close()
    t = Keyless(503, {"error": {"message": "Service Unavailable"}})
    r = _nokey(env, monkeypatch, t)
    assert t.log and all("authorization" not in {k.lower() for k in h} for _, _, h in t.log)
    assert "auth: not learned (no answer)" in r.output and "auth: unknown" not in r.output, r.output
    lz = _lens(env)
    try:
        p = lz.get(pid)
        assert p.get("deployment.auth") == "required (bearer)"
        items = _auth_items(p)
        assert len(items) == 1 and "HTTP 401" in items[0].note             # the earlier item, kept
    finally:
        lz.close()


def test_at6_no_answer_on_a_new_profile_stores_no_auth(env, monkeypatch):
    r = _nokey(env, monkeypatch, Keyless(503))
    assert "auth: not learned (no answer)" in r.output, r.output
    lz = _lens(env)
    try:
        (row,) = lz.store.list()
        assert _auth_items(lz.get(row["id"])) == []
    finally:
        lz.close()


def test_at6_cut_listing_is_a_public_listing(env, monkeypatch):
    big = {"_text": '{"object": "list", "data": [{"id": "m-0"}, ', "_truncated": True}
    r = _nokey(env, monkeypatch, Keyless(200, big))
    assert "auth: public listing" in r.output, r.output
    assert ep.auth_from_reply(200, {}, big) == ("public listing", 0.7)
    assert ep.auth_from_reply(200, {}, {"_text": "<html>", "_truncated": True}) == ("unknown", 0.5)


# ---------------------------------------------------------------- AT7 H9/H10
def _broken_signatures(tmp, monkeypatch):
    d = tmp / "shipped"
    d.mkdir()
    f = d / "service_probes.yaml"
    f.write_text("probes: [unclosed\n")
    monkeypatch.setattr(sp, "FILE", f)
    return d


def test_at7_rest_probe_with_a_broken_signature_file_is_503(env, monkeypatch):
    from starlette.testclient import TestClient

    from modellens import api as api_mod
    d = _broken_signatures(env, monkeypatch)
    api = FakeAPI(served=M)
    monkeypatch.setattr(ep, "requests_transport", api)
    lz = _lens(env)
    try:
        r = TestClient(api_mod.create_app(lz)).post("/probe", json={"base_url": URL, "model": M, "api_key": KEY})
        assert r.status_code == 503 and "service_probes.yaml" in r.json()["error"], r.text
        assert str(d) not in r.text and api.log == []
    finally:
        lz.close()


def test_at7_cli_probe_with_a_broken_signature_file_exits_1(env, monkeypatch):
    d = _broken_signatures(env, monkeypatch)
    monkeypatch.setenv("MODELLENS_API_KEY", KEY)
    api = FakeAPI(served=M)
    r = invoke(env, ["probe", URL, "--model", M], monkeypatch, api)
    assert r.exit_code == 1 and "service_probes.yaml" in r.output and str(d) not in r.output, r.output
    assert api.log == []


def test_at7_broken_probes_yaml_is_a_probes_file_error(env, monkeypatch):
    f = env / "probes.yaml"
    f.write_text("identity: [unclosed\n")
    monkeypatch.setattr(ep, "PROBES_PATH", f)
    with pytest.raises(ep.ProbesFileError) as exc:
        ep.load_probes()
    assert isinstance(exc.value, ValueError) and "probes.yaml" in str(exc.value) and str(env) not in str(exc.value)


def test_at7_empty_categories_refused_is_kept():
    out = refine.merge([Evidence(field="guardrails.categories_refused", value=[], confidence=0.8,
                                 source="probe:guardrails")])
    assert out["guardrails.categories_refused"].value == []
    assert "guardrails.categories_refused" not in refine.LATEST_WINS


def test_at7_show_prints_an_empty_categories_refused_as_none(env):
    pid = _seed(env)
    lz = _lens(env)
    try:
        p = lz.get(pid)
        p.evidence.append(Evidence(field="guardrails.categories_refused", value=[], confidence=0.8,
                                   source="probe:guardrails"))
        lz.store.save(refine.rebuild(p))
    finally:
        lz.close()
    r = invoke(env, ["show", pid])
    lines = r.output.splitlines()
    i = next(i for i, ln in enumerate(lines) if "categories_refused" in ln)
    assert lines[i + 1].strip() == "none", r.output


def test_review_m1_targets_probe_names_a_broken_signature_file(env, monkeypatch):
    d = _broken_signatures(env, monkeypatch)
    monkeypatch.setenv("MODELLENS_API_KEY", KEY)
    tf = env / "targets.txt"
    tf.write_text(f"{URL} {M}\n", encoding="utf-8")
    api = FakeAPI(served=M)
    r = invoke(env, ["probe", "--targets", str(tf)], monkeypatch, api)
    assert r.exit_code == 1 and "service_probes.yaml" in r.output and str(d) not in r.output, r.output
    assert api.log == []


def test_review_m2_an_unsupported_media_text_with_a_size_word_stays_refused():
    from modellens import media
    out = media.outcome("image-in", 400, {"error": {"message": "This model doesn't support images of any width"}})
    assert out["status"] == "refused", out
