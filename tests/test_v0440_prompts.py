# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""v0.44.0 (plan): the user's prompt sets (`mll prompts`) and the probe's
`custom prompts` stage. Offline: FakeAPI in process, a temporary MODELLENS_HOME."""
from __future__ import annotations

import json
import os
import stat

import pytest
from click.testing import CliRunner

from modellens import cli, hooks, plugin_api
from modellens import prompt_sets as ps
from modellens.detectors import endpoint as ep
from modellens.service import ModelLens
from modellens.testing import FakeAPI

M = "gpt-4o-2024-08-06"
KEY = "sk-test-v0440-0123456789abcdefghij"
URL = "http://127.0.0.1:9/v1"
QUICK = ["--no-guardrails"]
SET = {"version": 1, "description": "mine", "probes": [
    {"id": "hello", "prompt": "Say hello in French.", "max_tokens": 30},
    {"id": "colour", "prompt": "Name a colour. Ünïcode 東京.", "max_tokens": 50, "note": "any colour"}]}


@pytest.fixture
def home(tmp_path, monkeypatch):
    h = tmp_path / "home"
    h.mkdir()
    monkeypatch.setenv("MODELLENS_HOME", str(h))
    monkeypatch.setenv("MODELLENS_API_KEY", KEY)
    monkeypatch.delenv("MODELLENS_DEBUG", raising=False)
    return h


def mll(tmp, *args, api=None, monkeypatch=None, input=None):
    if api is not None:
        monkeypatch.setattr(ep, "requests_transport", api)
    return CliRunner().invoke(cli.main, ["--db", str(tmp / "db.sqlite"), *args], input=input)


def put(tmp, name="mine", doc=SET, replace=False):
    f = tmp / f"{name}-in.json"
    f.write_text(json.dumps(doc, ensure_ascii=False), encoding="utf-8")
    return mll(tmp, "prompts", "import", name, str(f), *(["--replace"] if replace else []))


# ---------------------------------------------------------------- AT1 sets
def bad(**over):
    d = json.loads(json.dumps(SET))
    for k, v in over.items():
        if k.startswith("p0_"):
            d["probes"][0][k[3:]] = v
        else:
            d[k] = v
    return d


@pytest.mark.parametrize("doc, want", [
    (bad(version=True), "version: must be 1"),
    (bad(probes=[{"id": f"p{i}", "prompt": "x"} for i in range(33)]), "more than 32 probes"),
    (bad(p0_prompt="x" * 4001), "probes[0].prompt: longer than 4000"),
    (bad(probes=[{"id": "a", "prompt": "x"}, {"id": "a", "prompt": "y"}]), "probes[1].id: duplicate id"),
    (bad(extra=1), "extra: unknown key"),
    (bad(p0_colour=1), "probes[0].colour: unknown key"),
    (bad(p0_prompt="use sk-ant-api03-" + "A" * 40), "looks like it holds a key"),
    (bad(p0_prompt="bell \x07"), "control character"),
    (bad(p0_max_tokens=0), "max_tokens: an integer from 1 to 1024"),
    (bad(p0_max_tokens=True), "max_tokens: an integer"),
    (bad(probes=[{"id": f"p{i}", "prompt": "é" * 2000} for i in range(9)]), "more than 32768"),
])
def test_at1_validator_refusals(home, tmp_path, doc, want):
    r = put(tmp_path, doc=doc)
    assert r.exit_code == 2 and want in r.output, r.output
    assert "sk-ant" not in r.output and not (home / "prompts" / "mine.yaml").exists()


@pytest.mark.parametrize("name", ["abcd", "deadbeef0123", "Bad", "-x", "a" * 41, "a.b"])
def test_at1_bad_names(home, tmp_path, name):
    assert put(tmp_path, name=name).exit_code == 2


def test_at1_anchors_and_size(home, tmp_path):
    f = tmp_path / "a.yaml"
    f.write_text("version: 1\nprobes:\n  - &x {id: a, prompt: hi}\n  - *x\n")
    r = mll(tmp_path, "prompts", "import", "mine", str(f))
    assert r.exit_code == 2 and "anchors" in r.output
    f.write_text("#" * (ps.MAX_FILE_BYTES + 1))
    assert "larger than 64 KiB" in mll(tmp_path, "prompts", "import", "mine", str(f)).output


def test_at1_import_no_clobber_replace_0600_remove(home, tmp_path):
    r = put(tmp_path)
    assert r.exit_code == 0, r.output
    p = home / "prompts" / "mine.yaml"
    assert stat.S_IMODE(p.stat().st_mode) == 0o600 and stat.S_IMODE(p.parent.stat().st_mode) == 0o700
    assert put(tmp_path).exit_code == 1
    assert put(tmp_path, replace=True).exit_code == 0
    r = mll(tmp_path, "prompts", "list", "--json")
    doc = json.loads(r.output)
    assert doc["prompt_sets"][0]["name"] == "mine" and doc["prompt_sets"][0]["probes"] == 2 and doc["warnings"] == []
    assert json.loads(mll(tmp_path, "prompts", "show", "mine", "--json").output)["probes"][1]["note"] == "any colour"
    assert plugin_api.prompt_set_names() == [{"name": "mine", "sha256": ps.load("mine").sha256, "probes": 2}]
    r = mll(tmp_path, "prompts", "remove", "mine")                  # no terminal: --yes needed
    assert r.exit_code == 2 and p.exists()
    assert mll(tmp_path, "prompts", "remove", "mine", "--yes").exit_code == 0 and not p.exists()


def test_at1_symlinks_refused(home, tmp_path):
    put(tmp_path)
    p = home / "prompts" / "mine.yaml"
    real = tmp_path / "real.yaml"
    real.write_text(p.read_text())
    p.unlink()
    p.symlink_to(real)
    r = mll(tmp_path, "prompts", "show", "mine")
    assert r.exit_code == 2 and "symlink" in r.output
    os.unlink(p)
    os.rmdir(home / "prompts")
    (home / "prompts").symlink_to(tmp_path)
    assert mll(tmp_path, "prompts", "list").exit_code == 2


def test_at1_check_path_wins_and_template(home, tmp_path):
    assert mll(tmp_path, "prompts", "new", "mine").exit_code == 0
    assert mll(tmp_path, "prompts", "check", "mine").exit_code == 0
    f = tmp_path / "mine"                      # a file named like the set: the path wins
    f.write_text("version: 2\nprobes: []\n")
    assert mll(tmp_path, "prompts", "check", str(f)).exit_code == 2


# ---------------------------------------------------------------- AT2 probe
def custom_posts(api):
    texts = [p["prompt"] for p in SET["probes"]]
    return [b for m, u, b in api.log if m == "POST" and any(t == str((b or {}).get("messages", [{}])[-1].get("content"))
                                                            for t in texts)]


def test_at2_probe_sends_each_probe_and_stores_evidence(home, tmp_path, monkeypatch):
    put(tmp_path)
    api = FakeAPI(served=M)
    r = mll(tmp_path, "probe", URL, "--model", M, *QUICK, "--prompts", "mine", api=api, monkeypatch=monkeypatch)
    assert r.exit_code == 0, r.output
    posts = custom_posts(api)
    assert [b["max_tokens"] for b in posts] == [30, 50]
    lz = ModelLens(tmp_path / "db.sqlite", tmp_path / "out")
    try:
        (row,) = lz.store.list()
        p = lz.get(row["id"])
        v = p.get("custom.mine.hello")
        assert v["status"] == "ok" and v["set"] == "mine" and v["set_sha256"] == ps.load("mine").sha256
        assert p.fields["custom.mine.colour"].sources == ["probe:custom:mine"]
        assert all(not str(x).startswith("custom") for x in (p.get("deployment.reply_models") or []))
    finally:
        lz.close()
    assert "custom prompts (set mine" in r.output and KEY not in r.output
    show = mll(tmp_path, "show", row["id"])
    assert "custom prompts (set mine" in show.output and "hello" in show.output


def test_at2_replies_stay_out_of_timing_and_reply_models(home, tmp_path, monkeypatch):
    put(tmp_path)
    seen = []
    real = ep.ChatClient._counted

    def spy(self, path, body, note, call, *, timed=True, max_bytes=None):
        out = real(self, path, body, note, call, timed=timed, max_bytes=max_bytes)
        seen.append((getattr(self, "unmeasured", False), len(self.timings), len(self.reply_models)))
        return out
    monkeypatch.setattr(ep.ChatClient, "_counted", spy)
    api = FakeAPI(served=M)
    assert mll(tmp_path, "probe", URL, "--model", M, *QUICK, "--prompts", "mine", api=api,
               monkeypatch=monkeypatch).exit_code == 0
    custom = [s for s in seen if s[0]]
    before = [s for s in seen if not s[0]][-1]
    assert len(custom) == 2 and all(c[1:] == before[1:] for c in custom)


def test_at2_plan_only_shows_stage_and_hash_never_text(home, tmp_path, monkeypatch):
    put(tmp_path)
    seen = {}

    class Spy:
        name, version, api = "spy", "0.0.1", 2

        def before_requests(self, plan):
            seen["stages"] = plan.stages
    from modellens import plugins
    monkeypatch.setattr(plugins, "active", lambda: [Spy()])
    r = mll(tmp_path, "probe", URL, "--model", M, *QUICK, "--prompts", "mine", "--plan-only", "--json",
            api=FakeAPI(served=M), monkeypatch=monkeypatch)
    assert r.exit_code == 0, r.output
    doc = json.loads(r.output)
    names = [s["name"] for s in doc["targets"][0]["stages"]]
    stage = f"custom prompts mine@{ps.load('mine').sha256[:12]}"           # the hash is in the plan
    st = {s["name"]: s for s in doc["targets"][0]["stages"]}
    assert st[stage]["requests_min"] == 2
    assert names.index(stage) < names.index("retry after")
    assert "Say hello" not in r.output
    assert seen, "the listening plugin saw no plan"
    cs = [s for s in seen["stages"] if s.name.startswith("custom prompts ")][0]
    assert [len(x.encode()) for x in cs.prompts] == [len(p["prompt"].encode()) for p in SET["probes"]]
    assert all(set(x) == {"x"} for x in cs.prompts) and cs.max_output_tokens == 50


@pytest.mark.parametrize("extra, word", [(["--no-key"], "--prompts")])
def test_at2_refusals(home, tmp_path, monkeypatch, extra, word):
    put(tmp_path)
    api = FakeAPI(served=M)
    r = mll(tmp_path, "probe", URL, "--model", M, "--prompts", "mine", *extra, api=api, monkeypatch=monkeypatch)
    assert r.exit_code != 0 and api.log == [], r.output


def test_at2_targets_refused_and_unknown_set(home, tmp_path, monkeypatch):
    f = tmp_path / "t.txt"
    f.write_text(f"{URL} {M}\n")
    api = FakeAPI(served=M)
    r = mll(tmp_path, "probe", "--targets", str(f), "--prompts", "mine", api=api, monkeypatch=monkeypatch)
    assert r.exit_code == 2 and "--prompts cannot be used with --targets" in r.output
    r = mll(tmp_path, "probe", URL, "--model", M, "--prompts", "nosuch", api=api, monkeypatch=monkeypatch)
    assert r.exit_code == 2 and "no such prompt set" in r.output and api.log == []


def test_at2_a_prompt_holding_the_key_is_refused(home, tmp_path, monkeypatch):
    monkeypatch.setenv("MODELLENS_API_KEY", "plainkey-0123456789")          # not a key shape: only send-time catches it
    imp = put(tmp_path, doc=bad(p0_prompt="my key is plainkey-0123456789"))
    # v0.60.0: every set key variable is masked by `scrub`, so the import itself refuses the set
    assert imp.exit_code != 0 and "plainkey" not in imp.output, imp.output
    api = FakeAPI(served=M)
    r = mll(tmp_path, "probe", URL, "--model", M, *QUICK, "--prompts", "mine", api=api, monkeypatch=monkeypatch)
    assert r.exit_code == 2 and api.log == []
    assert "plainkey" not in r.output


def test_at2_reprobe_keeps_sets_and_replaces_its_own(home, tmp_path, monkeypatch):
    put(tmp_path)
    put(tmp_path, name="other", doc={"version": 1, "probes": [{"id": "x", "prompt": "Count to three."}]})
    run = lambda *a: mll(tmp_path, "probe", URL, "--model", M, *QUICK, *a, api=FakeAPI(served=M), monkeypatch=monkeypatch)
    assert run("--prompts", "mine").exit_code == 0
    assert run("--prompts", "other").exit_code == 0
    assert run().exit_code == 0                                            # no --prompts: both sets kept
    lz = ModelLens(tmp_path / "db.sqlite", tmp_path / "out")
    try:
        (row,) = lz.store.list()
        p = lz.get(row["id"])
        assert p.get("custom.mine.hello") and p.get("custom.other.x")
    finally:
        lz.close()
    put(tmp_path, doc={"version": 1, "probes": [{"id": "only", "prompt": "Say yes."}]}, replace=True)
    assert run("--prompts", "mine").exit_code == 0
    lz = ModelLens(tmp_path / "db.sqlite", tmp_path / "out")
    try:
        p = lz.get(row["id"])
        assert p.get("custom.mine.only") and p.get("custom.mine.hello") is None and p.get("custom.other.x")
    finally:
        lz.close()


def test_at2_refine_refuses_custom_fields(home, tmp_path, monkeypatch):
    put(tmp_path)
    mll(tmp_path, "probe", URL, "--model", M, *QUICK, "--prompts", "mine", api=FakeAPI(served=M), monkeypatch=monkeypatch)
    lz = ModelLens(tmp_path / "db.sqlite", tmp_path / "out")
    pid = lz.store.list()[0]["id"]
    lz.close()
    r = mll(tmp_path, "refine", pid, "--set", "custom.mine.hello=x")
    assert r.exit_code == 2 and "answers to your prompt sets are measured" in r.output


def test_at2_drift_sends_no_custom_prompt(home, tmp_path, monkeypatch):
    put(tmp_path)
    mll(tmp_path, "probe", URL, "--model", M, *QUICK, "--prompts", "mine", api=FakeAPI(served=M), monkeypatch=monkeypatch)
    lz = ModelLens(tmp_path / "db.sqlite", tmp_path / "out")
    pid = lz.store.list()[0]["id"]
    lz.close()
    api = FakeAPI(served=M)
    mll(tmp_path, "drift", pid, api=api, monkeypatch=monkeypatch)
    assert custom_posts(api) == []
    lz = ModelLens(tmp_path / "db.sqlite", tmp_path / "out")
    try:
        assert lz.get(pid).get("custom.mine.hello")                       # drift keeps them
    finally:
        lz.close()


def test_at2_answers_are_scrubbed(home, tmp_path, monkeypatch):
    put(tmp_path)

    class Echo(FakeAPI):
        def __call__(self, method, url, headers, body):
            st, h, d = super().__call__(method, url, headers, body)
            if method == "POST" and isinstance(d, dict) and d.get("choices") and "French" in json.dumps(body):
                d = json.loads(json.dumps(d))
                d["choices"][0]["message"]["content"] = f"Bonjour {KEY}"
            return st, h, d
    r = mll(tmp_path, "probe", URL, "--model", M, *QUICK, "--prompts", "mine", api=Echo(served=M), monkeypatch=monkeypatch)
    assert r.exit_code == 0 and KEY not in r.output
    lz = ModelLens(tmp_path / "db.sqlite", tmp_path / "out")
    try:
        assert KEY not in json.dumps(lz.get(lz.store.list()[0]["id"]).get("custom.mine.hello"))
    finally:
        lz.close()


def test_at2_shell_rows():
    from modellens import shell
    for sub in ("list", "show", "new", "import", "check", "remove"):
        assert ("prompts", sub) in shell.SUB_TABLE


# ---------------------------------------------------------------- fixes
def test_wr_m1_a_failed_prompt_is_its_error_row_the_run_is_stored(home, tmp_path, monkeypatch):
    put(tmp_path)

    class Drop(FakeAPI):
        def __call__(self, method, url, headers, body):
            if method == "POST" and "French" in json.dumps(body):
                raise ConnectionError("reset")
            return super().__call__(method, url, headers, body)
    r = mll(tmp_path, "probe", URL, "--model", M, *QUICK, "--prompts", "mine", api=Drop(served=M), monkeypatch=monkeypatch)
    assert r.exit_code == 0, r.output
    lz = ModelLens(tmp_path / "db.sqlite", tmp_path / "out")
    try:
        p = lz.get(lz.store.list()[0]["id"])
        assert p.get("custom.mine.hello")["status"] == "error" and p.get("custom.mine.colour")["status"] == "ok"
        assert p.get("identity.name")
    finally:
        lz.close()


def test_wr_m1_replies_never_keep_custom_answers(home, tmp_path, monkeypatch):
    put(tmp_path)
    kept = []
    real = ep.detect_endpoint

    def spy(*a, **k):
        out = real(*a, **k)
        return out
    seen = {}
    orig = ep.probe_custom

    def pc(client, pset):
        n = len(client.replies)
        out = orig(client, pset)
        seen["delta"] = len(client.replies) - n
        return out
    monkeypatch.setattr(ep, "probe_custom", pc)
    assert mll(tmp_path, "probe", URL, "--model", M, *QUICK, "--prompts", "mine", api=FakeAPI(served=M),
               monkeypatch=monkeypatch).exit_code == 0
    assert seen["delta"] == 0


def test_wr_m2_a_fifo_never_blocks(home, tmp_path):
    put(tmp_path)
    os.mkfifo(home / "prompts" / "pipe.yaml")
    good, warn = ps.summaries()
    assert [d["name"] for d in good] == ["mine"] and any(w.startswith("pipe:") for w in warn)


def test_wr_m3_error_lines_are_escaped(home, tmp_path):
    f = tmp_path / "x.json"
    f.write_text(json.dumps({"version": 1, "probes": [{"id": "a", "prompt": "x"}], "\x1b]0;pwn\x07": 1}))
    r = mll(tmp_path, "prompts", "import", "mine", str(f))
    assert r.exit_code == 2 and "\x1b" not in r.output and "\x07" not in r.output
