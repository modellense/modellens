# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""v0.23.0: `--plan-only`  and the plugin_api
additions (`plan_only`, `stop_if_plan_only`, `command_tree`, `in_shell`, `scrub`)."""
from __future__ import annotations

import dataclasses
import hashlib
import json
import os
import sqlite3
from pathlib import Path

import click
import pytest
from click.testing import CliRunner

from modellens import cli, hooks, plugin_api, plugins
from modellens.detectors import endpoint as ep
from modellens.service import ModelLens
from modellens.testing import FakeAPI, make_model
from root_paths_off import _pre_0560_root_paths  # noqa: F401,E402  (recorded exception v0.56.0)

URL = "http://127.0.0.1:1/v1"
ANTH = "http://127.0.0.1:1"
M = "gpt-4o-2024-08-06"
KEY = "sk-plan-0123456789abcdefghij"


class Counter(FakeAPI):
    """FakeAPI that counts every transport call (and the credential headers it saw)."""

    def __init__(self, **kw):
        super().__init__(**kw)
        self.calls, self.keyed = 0, 0

    def __call__(self, method, url, headers, body):
        self.calls += 1
        if any(k.lower() in ("authorization", "x-api-key") for k in (headers or {})):
            self.keyed += 1
        if url.endswith("/models") and "anthropic-version" in {k.lower() for k in headers or {}}:
            return 200, {}, {"data": [{"id": "claude-x"}], "has_more": False}
        return super().__call__(method, url, headers, body)


class Rec:
    """A v2 plugin: records plans, returns a dict from before_requests, may veto."""
    version, api = "0.0.1", 2

    def __init__(self, name="rec", veto=None, ret=None):
        self.name, self.veto, self.ret, self.plans = name, veto, ret, []

    def before_requests(self, plan):
        self.plans.append(plan)
        if self.veto:
            raise plugin_api.Veto(self.veto)
        return self.ret


def _db_state(db: Path) -> dict:
    con = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    try:
        out = {}
        for (t,) in con.execute("SELECT name FROM sqlite_master WHERE type='table' ORDER BY name"):
            rows = sorted(json.dumps(list(r), default=str) for r in con.execute(f"SELECT * FROM {t}"))
            out[t] = (len(rows), hashlib.sha256("\n".join(rows).encode()).hexdigest())
        return out
    finally:
        con.close()


def _listing(root: Path) -> dict:
    return {str(p.relative_to(root)): (p.is_dir(), p.stat().st_size if p.is_file() else 0,
                                       p.stat().st_mtime_ns if p.is_file() else 0)
            for p in sorted(root.rglob("*"))}


class World:
    def __init__(self, tmp_path, monkeypatch):
        self.tmp = tmp_path
        self.home = tmp_path / "home"
        self.home.mkdir()
        monkeypatch.setenv("MODELLENS_HOME", str(self.home))
        monkeypatch.setenv("MODELLENS_API_KEY", KEY)
        monkeypatch.delenv("MODELLENS_KEY_ALIAS", raising=False)
        monkeypatch.setattr(cli, "_stderr_is_terminal", lambda: False, raising=False)
        self.db = tmp_path / "cat.sqlite"
        self.api = Counter()
        lz = ModelLens(self.db, tmp_path / "out")
        try:
            p, _ = lz.probe(URL, M, transport=FakeAPI(), guardrails=False)
            self.ep_id = p.id
            mdir, _ = make_model(tmp_path / "models")
            self.model_dir = mdir
            self.file_id = lz.scan(str(mdir))[0].id
        finally:
            lz.close()
        monkeypatch.setattr(ep, "requests_transport", self.api)
        (self.home / "key-alias-salt").unlink(missing_ok=True)     # the setup probe made one; plan-only must not
        self.contrib = tmp_path / "contrib"
        self.contrib.mkdir()

    def snapshot(self):
        return _db_state(self.db), _listing(self.home), _listing(self.contrib), _listing(self.tmp / "models")

    def run(self, args, group=None):
        return CliRunner().invoke(group or cli.main, ["--db", str(self.db), *args], catch_exceptions=False)


@pytest.fixture
def world(tmp_path, monkeypatch):
    return World(tmp_path, monkeypatch)


def _cases(w):
    return {
        "probe": ["probe", URL, "--model", M],
        "probe-nokey": ["probe", URL, "--no-key"],
        "probe-bearer": ["probe", ANTH, "--style", "anthropic", "--auth-header", "bearer"],
        "probe-intensity": ["probe", URL, "--intensity", "3"],
        "probe-level2": ["probe", URL, "--guardrail-level", "2"],
        "probe-name": ["probe", "moonshot-anth"],
        "probe-contribute": ["probe", URL, "--intensity", "1", "--contribute", str(w.contrib)],
        "evaluate-endpoint": ["evaluate", w.ep_id],
        "drift": ["drift", w.ep_id],
        # B1: local paths stop too, nothing run
        "evaluate-file": ["evaluate", w.file_id],
    }


CASES = ["probe", "probe-nokey", "probe-bearer", "probe-intensity", "probe-level2", "probe-name", "probe-contribute",
         "evaluate-endpoint", "drift", "evaluate-file"]
LOCAL = {"evaluate-file"}


# ---------------------------------------------------------------- 1, 2: no requests, no writes, with or without plugins

@pytest.mark.parametrize("case", CASES)
def test_1_plan_only_sends_nothing_and_writes_nothing(world, case):
    args = _cases(world)[case]
    before = world.snapshot()
    r = world.run([*args, "--plan-only"])
    assert r.exit_code == 0, r.output
    assert world.api.calls == 0
    assert world.snapshot() == before
    assert not (world.home / "key-alias-salt").exists()
    assert "plan only" in r.stdout
    if case in LOCAL:
        assert "no API requests (local model)" in r.stdout
    else:
        assert "nothing was sent" in r.stdout and "plugins: none listening" in r.stdout


@pytest.mark.parametrize("case", ["probe", "probe-level2", "evaluate-endpoint", "drift", "evaluate-file"])
def test_1_json_document_for_every_command(world, case):
    args = _cases(world)[case]
    r = world.run([*args, "--plan-only", "--json"])
    assert r.exit_code == 0, r.output
    doc = json.loads(r.stdout)
    assert set(doc) == {"plan_only", "command", "plan_version", "targets", "plugins_ran", "plugins", "refused", "needs_confirm",
                        "notes"}
    assert doc["plan_only"] is True and doc["plan_version"] == 1 and doc["refused"] is None
    assert world.api.calls == 0
    if case == "evaluate-file":
        assert doc["targets"] == [] and "no API requests (local model)" in doc["notes"]


def test_2_plugin_sees_plan_only_and_plan_has_no_url_or_key(world, monkeypatch):
    rec = Rec(ret={"estimate": 1})
    monkeypatch.setattr(plugins, "active", lambda: [rec])
    secret = f"http://user:pw@127.0.0.1:1/v1?api-key={KEY}"
    r = world.run(["probe", secret, "--model", M, "--plan-only", "--json"])
    assert r.exit_code == 2 and rec.plans == [], r.output      # v0.43.3: refused before any plan
    assert KEY not in r.output and "user:pw" not in r.output and not (world.home / "key-alias-salt").exists()
    r = world.run(["probe", URL, "--model", M, "--plan-only", "--json"])
    assert r.exit_code == 0, r.output
    (plan,) = rec.plans
    assert plan.plan_only is True and plan.confirm is None
    names = {f.name for f in dataclasses.fields(plan)}
    assert not names & {"base_url", "url", "key", "api_key", "origin", "credentials", "auth_header", "profile"}
    for f in dataclasses.fields(plan):
        v = getattr(plan, f.name)
        assert v not in (secret, URL, KEY) and KEY not in repr(v) and "user:pw" not in repr(v)
    assert plan.key_alias == "key-unsalted" and not (world.home / "key-alias-salt").exists()
    doc = json.loads(r.stdout)
    assert doc["plugins_ran"] == ["rec"] and doc["plugins"] == {"rec": {"estimate": 1}}
    assert "user" not in json.dumps(doc["targets"]) and "api-key" not in json.dumps(doc["targets"])


def test_2_key_alias_uses_an_existing_salt_in_plan_only(world, monkeypatch):
    hooks.key_alias(KEY)                       # creates the salt (an ordinary run)
    real = hooks.key_alias(KEY)
    rec = Rec()
    monkeypatch.setattr(plugins, "active", lambda: [rec])
    assert world.run(["probe", URL, "--plan-only"]).exit_code == 0
    assert rec.plans[0].key_alias == real


def test_2_non_dict_return_values_are_ignored_and_last_part_wins(world, monkeypatch):
    rec = Rec(ret="not a dict")
    monkeypatch.setattr(plugins, "active", lambda: [rec])
    doc = json.loads(world.run(["probe", URL, "--plan-only", "--json"]).stdout)
    assert doc["plugins_ran"] == ["rec"] and doc["plugins"] == {}


def test_2_text_output_lines(world, monkeypatch):
    monkeypatch.setattr(plugins, "active", lambda: [Rec("cost"), Rec("packs")])
    r = world.run(["probe", URL, "--intensity", "1", "--plan-only"])
    lines = r.stdout.splitlines()
    assert lines[0].startswith("plan: probe: ") and "requests [" in lines[0]
    assert "keyless 1 (no credentials)" in lines[0]
    assert lines[1] == "credentials: authorization: bearer → http://127.0.0.1:1/v1"
    assert "plugins: cost ran; packs ran" in lines
    assert lines[-1] == "plan only: nothing was sent"


def test_2_unbounded_stage(world):
    r = world.run(["probe", ANTH, "--style", "anthropic", "--plan-only", "--json"])
    doc = json.loads(r.stdout)
    (t,) = doc["targets"]
    models = next(s for s in t["stages"] if s["name"] == "models")
    assert models["requests_max"] is None and t["requests_max"] is None
    assert set(t) == {"part", "provider", "model", "host_class", "credentials", "stages", "requests_min",
                      "requests_max", "ladder"}                         # v0.60.0: the probe's checks
    assert set(models) == {"name", "requests_min", "requests_max", "max_output_tokens", "n", "credentials"}
    txt = world.run(["probe", ANTH, "--style", "anthropic", "--plan-only"]).stdout
    assert "unbounded" in txt.splitlines()[0]


def test_2_keyless_stage_credentials_none(world):
    doc = json.loads(world.run(["probe", URL, "--intensity", "1", "--plan-only", "--json"]).stdout)
    st = {s["name"]: s["credentials"] for s in doc["targets"][0]["stages"]}
    assert st["keyless"] == "none" and st["models"] == "key"
    doc = json.loads(world.run(["probe", URL, "--no-key", "--plan-only", "--json"]).stdout)
    assert {s["credentials"] for s in doc["targets"][0]["stages"]} == {"none"}
    assert doc["targets"][0]["credentials"] == {"sent": False, "reason": "--no-key"}


def test_2_drift_stderr_plan_line_skipped(world):
    r = CliRunner().invoke(cli.main, ["--db", str(world.db), "drift", world.ep_id, "--plan-only", "-v"])
    assert r.exit_code == 0
    assert "at least" not in r.stderr and r.stdout.startswith("plan: drift: ")


# ---------------------------------------------------------------- 3: credential origin

@pytest.mark.parametrize("args,expect", [
    (lambda w: ["probe", ANTH, "--style", "anthropic"],
     {"sent": True, "scheme": "http", "host": "127.0.0.1", "port": 1, "path_prefix": "/v1", "header": "x-api-key"}),
    (lambda w: ["probe", ANTH, "--style", "anthropic", "--auth-header", "bearer"],
     {"sent": True, "scheme": "http", "host": "127.0.0.1", "port": 1, "path_prefix": "/v1",
      "header": "authorization: bearer"}),
    (lambda w: ["probe", URL],
     {"sent": True, "scheme": "http", "host": "127.0.0.1", "port": 1, "path_prefix": "/v1",
      "header": "authorization: bearer"}),
    (lambda w: ["probe", "moonshot-anth"],        # a known name with a bearer default (cli.probe, review M1)
     {"sent": True, "scheme": "https", "host": "api.moonshot.ai", "port": 443, "path_prefix": "/anthropic/v1",
      "header": "authorization: bearer"}),
    (lambda w: ["probe", URL, "--no-key"], {"sent": False, "reason": "--no-key"}),
])
def test_3_credentials(world, args, expect):
    doc = json.loads(world.run([*args(world), "--plan-only", "--json"]).stdout)
    assert doc["targets"][0]["credentials"] == expect


@pytest.mark.parametrize("key", [None, ""])
def test_3_no_key_set(world, monkeypatch, key):
    if key is None:
        monkeypatch.delenv("MODELLENS_API_KEY")
    else:
        monkeypatch.setenv("MODELLENS_API_KEY", key)
    doc = json.loads(world.run(["probe", URL, "--plan-only", "--json"]).stdout)
    assert doc["targets"][0]["credentials"] == {"sent": False, "reason": "no key set"}
    assert "credentials: none (no key set)" in world.run(["probe", URL, "--plan-only"]).stdout


def test_3_userinfo_and_query_never_shown(world):
    r = world.run(["probe", f"https://bob:{KEY}@example.com:8443/base/?k={KEY}#frag", "--plan-only", "--json"])
    assert r.exit_code == 2 and "(user info, query, fragment)" in r.output, r.output   # v0.43.3
    assert KEY not in r.output and "bob" not in r.output and "#frag" not in r.output and world.api.calls == 0
    r = world.run(["probe", "https://example.com:8443/base/", "--plan-only", "--json"])
    doc = json.loads(r.stdout)
    assert doc["targets"][0]["credentials"] == {"sent": True, "scheme": "https", "host": "example.com", "port": 8443,
                                                "path_prefix": "/base", "header": "authorization: bearer"}


def _stored_bearer(world):
    """An Anthropic-style profile stored with `deployment.auth_header_used = bearer`."""
    from modellens.schemas import Target
    lz = ModelLens(world.db, world.tmp / "out")
    try:
        p = lz.upsert(Target(kind="endpoint", location=ANTH, model_hint="claude-x", api_style="anthropic"),
                      ep.auth_header_evidence("anthropic", "bearer"))
        return p.id
    finally:
        lz.close()


@pytest.mark.parametrize("cmd", [["drift", "{id}"], ["evaluate", "{id}"]])      # refine left (local) 2026-11-29
def test_3_stored_profile_header(world, cmd):
    pid = _stored_bearer(world)
    from modellens import keys
    keys.bind(ANTH)               # v0.60.0 (owner item 1): a loopback host gets the key once bound
    doc = json.loads(world.run([c.format(id=pid) for c in cmd] + ["--plan-only", "--json"]).stdout)
    assert doc["targets"][0]["credentials"]["header"] == "authorization: bearer"
    assert doc["targets"][0]["credentials"]["path_prefix"] == "/v1"


def test_3_credential_origin_unit():
    co = ep.credential_origin
    assert co("https://api.anthropic.com", "anthropic", "k")["path_prefix"] == "/v1"
    assert co("https://api.anthropic.com/v1/", "anthropic", "k")["path_prefix"] == "/v1"
    assert co("http://[::1]:8/x", "openai", "k")["host"] == "::1"
    assert co("https://h", "openai", "k")["port"] == 443 and co("http://h", "openai", "k")["port"] == 80
    assert co("https://h", "openai", "k", no_key=True) == {"sent": False, "reason": "--no-key"}
    assert co("https://h", "openai", "") == {"sent": False, "reason": "no key set"}
    # one rule, shared with the client (never a copy)
    for style, hdr in (("anthropic", None), ("anthropic", "bearer"), ("openai", "bearer"), ("openai", None)):
        c = ep.client_for("https://h", "m", style, "k", FakeAPI(), auth_header=hdr)
        assert c.auth_header == ep.effective_auth_header(style, hdr)
        assert c._url("/x") == ep.request_base("https://h", style) + "/x"


# ---------------------------------------------------------------- 4: refusals

def test_4_veto_document_and_order(world, monkeypatch):
    first, second = Rec("first", veto="too dear"), Rec("second")
    monkeypatch.setattr(plugins, "active", lambda: [first, second])
    r = world.run(["probe", URL, "--plan-only", "--json"])
    assert r.exit_code == 1
    doc = json.loads(r.stdout)
    assert doc["refused"] == {"plugin": "first", "reason": "too dear"}
    assert doc["plugins_ran"] == ["first"] and second.plans == []
    assert doc["targets"] and world.api.calls == 0
    t = world.run(["probe", URL, "--plan-only"])
    assert t.exit_code == 1 and "refused by plugin first: too dear" in t.output


def test_4_plugin_failure_refuses(world, monkeypatch):
    class Boom(Rec):
        def before_requests(self, plan):
            raise RuntimeError("kaboom")
    monkeypatch.setattr(plugins, "active", lambda: [Boom("boom")])
    r = world.run(["probe", URL, "--plan-only", "--json"])
    assert r.exit_code == 1 and json.loads(r.stdout)["refused"]["plugin"] == "boom"


def test_4_level3_is_usage_and_no_document(world):
    r = world.run(["probe", URL, "--guardrail-level", "3", "--plan-only", "--json"])
    assert r.exit_code == 2 and not r.stdout.strip().startswith("{")


def test_4_unknown_id_exit_1_no_document(world):
    r = world.run(["evaluate", "ffffffffffff", "--plan-only", "--json"])
    assert r.exit_code == 1 and not r.stdout.strip().startswith("{")


def test_4_command_that_does_not_stop_is_exit_1(world, monkeypatch):
    class Leaky:
        name, version, api = "leaky", "1", 2

        def commands(self):
            @click.command("leakything")
            def leakything():
                click.echo("did the work")            # a marked command that never reaches a plan
            leakything.mll_sends_requests = True
            return [leakything]
    g = _group_with(monkeypatch, [Leaky()])
    r = world.run(["leakything", "--plan-only"], group=g)
    assert r.exit_code == 1 and "did not stop at its plan" in r.output


def test_4_client_refuses_to_send_under_plan_only():
    tok = hooks.PLAN_ONLY.set(True)
    api = Counter()
    try:
        c = ep.ChatClient(URL, M, "openai", KEY, api)
        with pytest.raises(hooks.PlanOnlyBreach):
            c.chat("hi", max_tokens=1)
        with pytest.raises(hooks.PlanOnlyBreach):
            c.http_nokey("GET", "/models")
    finally:
        hooks.PLAN_ONLY.reset(tok)
    assert api.calls == 0


def test_4_guard_raises_plan_only_and_confirm_is_none(monkeypatch):
    rec = Rec()
    monkeypatch.setattr(plugins, "active", lambda: [rec])
    tok = hooks.PLAN_ONLY.set(True)
    try:
        with hooks.cli_scope({}, lambda q: True):
            plan = hooks.make_plan("x", URL, "openai", "m", None, [hooks.stage("s", 1, 1)])
        assert plan.confirm is None and plan.plan_only
        with pytest.raises(hooks.PlanOnly):
            plugin_api.guard(plan)
        with pytest.raises(hooks.PlanOnly) as ei:
            with hooks.command("local", None):
                pytest.fail("body ran")
        assert ei.value.record["targets"] == []
    finally:
        hooks.PLAN_ONLY.reset(tok)


def test_4_make_plan_without_listeners_in_plan_only():
    assert hooks.make_plan("x", URL, "openai", "m", None, []) is None
    tok = hooks.PLAN_ONLY.set(True)
    try:
        assert hooks.make_plan("x", URL, "openai", "m", None, []) is not None
    finally:
        hooks.PLAN_ONLY.reset(tok)


# ---------------------------------------------------------------- 5: --json rules

def test_5_json_needs_plan_only(world):
    for args in (["probe", URL, "--json"], ["evaluate", world.ep_id, "--json"]):
        r = world.run(args)
        assert r.exit_code == 2 and "needs --plan-only" in r.output, args
    assert world.api.calls == 0


def test_5_drift_keeps_its_own_json(world):
    cmd = cli.main.commands["drift"]
    assert sum(1 for p in cmd.params if "--json" in getattr(p, "opts", [])) == 1
    doc = json.loads(world.run(["drift", world.ep_id, "--plan-only", "--json"]).stdout)
    assert doc["command"] == "drift"


def test_m3_drift_history_with_plan_only_is_usage(world):
    r = world.run(["drift", world.ep_id, "--history", "--plan-only"])
    assert r.exit_code == 2 and "--history sends no request; drop --plan-only" in r.output


# ---------------------------------------------------------------- 6: contribute, salt

def test_6_contribute_writes_nothing(world):
    r = world.run(["probe", URL, "--intensity", "1", "--contribute", str(world.contrib), "--plan-only"])
    assert r.exit_code == 0 and list(world.contrib.iterdir()) == []
    assert not (world.home / "key-alias-salt").exists()


# ---------------------------------------------------------------- M2: start-up housekeeping still runs

def test_m2_stale_job_is_the_one_exception(world):
    lz = ModelLens(world.db, world.tmp / "out")
    try:
        j = lz.store.create_job(world.ep_id, "x", {}, "running", {})
        lz.store._conn.execute("UPDATE jobs SET owner=NULL WHERE id=?", (j["id"],))
        lz.store._conn.commit()
    finally:
        lz.close()
    before = _db_state(world.db)
    assert world.run(["probe", URL, "--plan-only"]).exit_code == 0
    after = _db_state(world.db)
    assert after["jobs"] != before["jobs"]
    assert {k: v for k, v in after.items() if k != "jobs"} == {k: v for k, v in before.items() if k != "jobs"}


def test_m2_help_says_what_still_runs(tmp_path):
    # --db: the group opens its catalogue before `--help` (without it this test left ./modellens.db behind)
    h = CliRunner().invoke(cli.main, ["--db", str(tmp_path / "t.db"), "probe", "--help"]).output
    assert "--plan-only" in h and "housekeeping" in h


# ---------------------------------------------------------------- plugin commands (request_scope, profiles=)

class Paid:
    name, version, api = "paid", "1", 2

    def __init__(self, local=False):
        self.local, self.sent = local, 0

    def commands(self):
        me = self

        @click.command("paidthing")
        @click.argument("pid", required=False)
        @click.pass_obj
        def paidthing(lens, pid):
            if me.local:
                plugin_api.stop_if_plan_only()
                me.sent += 1
                return
            prof = lens.get(pid) if pid else None
            url = prof.target.location if prof else URL
            style = prof.target.api_style if prof else "openai"
            st = [plugin_api.PlannedStage("suite", 2, 3, ("a",), 64)]
            with plugin_api.request_scope("paidthing", url, style, "m", os.environ.get("MODELLENS_API_KEY"), st,
                                          more=[(URL, "openai", "m2", None, st)], profiles=[prof, None]):
                me.sent += 1
                ep.client_for(url, "m", style, KEY, None).chat("hi", max_tokens=1)
        paidthing.mll_sends_requests = True
        return [paidthing]


def _group_with(monkeypatch, objs):
    monkeypatch.setattr(plugins, "_INFOS", dict(plugins._INFOS))
    monkeypatch.setattr(plugins, "_BY_OBJ", dict(plugins._BY_OBJ))
    monkeypatch.setattr(plugins, "COMMAND_PLUGIN", dict(plugins.COMMAND_PLUGIN))
    for o in objs:
        plugins._INFOS[o.name] = plugins.Info(name=o.name, module="x")
        plugins._BY_OBJ[id(o)] = plugins._INFOS[o.name]
    return cli.build_group(objs)


def test_plugin_command_plan_only_with_two_targets_and_stored_header(world, monkeypatch):
    pid = _stored_bearer(world)
    paid = Paid()
    g = _group_with(monkeypatch, [paid])
    before = world.snapshot()
    r = world.run(["paidthing", pid, "--plan-only", "--json"], group=g)
    assert r.exit_code == 0, r.output
    doc = json.loads(r.stdout)
    assert doc["command"] == "paidthing" and [t["part"] for t in doc["targets"]] == [[1, 2], [2, 2]]
    assert doc["targets"][0]["credentials"]["header"] == "authorization: bearer"
    assert doc["targets"][1]["credentials"] == {"sent": False, "reason": "no key set"}
    assert paid.sent == 0 and world.api.calls == 0 and world.snapshot() == before


def test_plugin_command_without_json_gets_the_plan_json(world, monkeypatch):
    g = _group_with(monkeypatch, [Paid()])
    cmd = g.commands["paidthing"]
    pj = [p for p in cmd.params if "--json" in getattr(p, "opts", [])]
    assert len(pj) == 1 and getattr(pj[0], "mll_plan_json", False)
    po = [p for p in cmd.params if "--plan-only" in getattr(p, "opts", [])]
    assert len(po) == 1


def test_b1_plugin_local_work_stops(world, monkeypatch):
    paid = Paid(local=True)
    g = _group_with(monkeypatch, [paid])
    r = world.run(["paidthing", "--plan-only"], group=g)
    assert r.exit_code == 0 and "no API requests (local model)" in r.stdout and paid.sent == 0


def test_m4_plugin_option_named_plan_only_is_refused(monkeypatch):
    class Opt:
        name, version, api = "opt", "1", 2

        def request_options(self):
            return [click.Option(["--plan-only"], is_flag=True)]
    o = Opt()
    _group_with(monkeypatch, [o])
    assert plugins._INFOS["opt"].status == "refused" and "already taken" in plugins._INFOS["opt"].reason


def test_m4_marked_command_with_its_own_plan_only_refuses_its_plugin(monkeypatch):
    class Own:
        name, version, api = "own", "1", 2

        def commands(self):
            @click.command("ownthing")
            @click.option("--plan-only", "plan_only", is_flag=True)
            def ownthing(plan_only):
                pass
            ownthing.mll_sends_requests = True

            @click.command("ownother")
            def ownother():
                pass
            return [ownthing, ownother]
    g = _group_with(monkeypatch, [Own()])
    info = plugins._INFOS["own"]
    assert info.status == "refused" and "--plan-only" in info.reason
    assert "ownthing" not in g.commands and "ownother" not in g.commands


# ---------------------------------------------------------------- REST (7)

def _client(world):
    from starlette.testclient import TestClient

    from modellens.api import create_app
    lz = ModelLens(world.db, world.tmp / "out")
    return lz, TestClient(create_app(lz))


def test_7_rest_plan_only(world, monkeypatch):
    lz, c = _client(world)
    try:
        before = world.snapshot()
        r = c.post("/probe", json={"base_url": URL, "model": M, "plan_only": True})
        assert r.status_code == 200 and r.json()["plan_only"] is True and r.json()["command"] == "probe"
        r = c.post(f"/models/{world.ep_id}/refine", json={"plan_only": True, "guardrail_rerun": True})
        assert r.status_code == 422           # owner (2026-11-29): refine only corrects; a plan_only refine is refused
        r = c.post(f"/models/{world.ep_id}/evaluate", json={"plan_only": True})
        assert r.status_code == 200 and r.json()["command"] == "evaluate"
        r = c.post(f"/models/{world.file_id}/evaluate", json={"plan_only": True})
        assert r.status_code == 200 and r.json()["targets"] == []
        assert world.api.calls == 0 and world.snapshot() == before
        assert hooks.PLAN_ONLY.get() is False
    finally:
        lz.close()


def test_7_rest_veto_keeps_409(world, monkeypatch):
    monkeypatch.setattr(plugins, "active", lambda: [Rec("first", veto="no")])
    lz, c = _client(world)
    try:
        r = c.post("/probe", json={"base_url": URL, "plan_only": True})
        assert r.status_code == 409 and r.json()["refused"] == {"plugin": "first", "reason": "no"}
        assert world.api.calls == 0
    finally:
        lz.close()


# ---------------------------------------------------------------- 9: doctor creates nothing in a fresh home

def test_9_doctor_creates_nothing_beyond_the_home(tmp_path, monkeypatch):
    home = tmp_path / "fresh"
    monkeypatch.setenv("MODELLENS_HOME", str(home))
    r = CliRunner().invoke(cli.main, ["--db", str(tmp_path / "d.sqlite"), "doctor"])
    assert r.exit_code == 0
    assert not home.exists() or list(home.iterdir()) == []


def test_9_doctor_with_every_plugin_creates_nothing(tmp_path):
    """Every installed plugin loaded (a subprocess, so this suite's plugin switch stays off)."""
    import subprocess
    import sys
    home = tmp_path / "fresh"
    home.mkdir()
    env = {k: v for k, v in os.environ.items() if k not in ("MODELLENS_PLUGINS", "MODELLENS_DB")}
    env.update(MODELLENS_HOME=str(home), MODELLENS_NO_SHELL="1")
    r = subprocess.run([sys.executable, "-c", "from modellens.cli import main; main()", "--db",
                        str(tmp_path / "d.sqlite"), "doctor"], env=env, cwd=tmp_path, capture_output=True, text=True,
                       timeout=120)
    assert r.returncode == 0, r.stderr
    assert sorted(p.name for p in home.rglob("*")) == []


# ---------------------------------------------------------------- plugin_api additions

def test_plugin_api_additions_exported():
    for n in ("plan_only", "stop_if_plan_only", "command_tree", "in_shell", "scrub", "PlanOnly"):
        assert n in plugin_api.__all__ and callable(getattr(plugin_api, n)), n
    assert plugin_api.PLUGIN_API == 2
    assert plugin_api.plan_only() is False
    tok = hooks.PLAN_ONLY.set(True)
    try:
        assert plugin_api.plan_only() is True
        with pytest.raises(hooks.PlanOnly) as ei:
            plugin_api.stop_if_plan_only()
        assert ei.value.record["targets"] == []
    finally:
        hooks.PLAN_ONLY.reset(tok)
    plugin_api.stop_if_plan_only()            # not plan-only: nothing happens
    from modellens import secrets
    assert plugin_api.scrub is secrets.scrub


def test_plugin_api_in_shell():
    assert plugin_api.in_shell() is False
    tok = cli.IN_SHELL.set(True)
    try:
        assert plugin_api.in_shell() is True
    finally:
        cli.IN_SHELL.reset(tok)


def test_plugin_api_is_click_free_at_import():
    import subprocess
    import sys
    code = ("import sys; import modellens.plugin_api as p; "
            "print('modellens.cli' in sys.modules)")
    r = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=60,
                       env={**os.environ, "MODELLENS_PLUGINS": "none"})
    assert r.stdout.strip() == "False", r.stderr


def test_command_tree_shape():
    tree = plugin_api.command_tree()
    assert tree[0]["group"] == "Core"
    cmds = {tuple(c["path"]): c for g in tree for c in g["commands"]}
    probe = cmds[("probe",)]
    assert probe["sends_requests"] is True and cmds[("list",)]["sends_requests"] is False
    params = {p["name"]: p for p in probe["params"]}
    assert params["no_key"]["kind"] == "flag" and params["no_key"]["secret"] is False       # M5
    assert params["style"]["kind"] == "choice" and params["style"]["choices"] == ["openai", "anthropic", "responses", "gemini",
                                                                                  "ollama", "tgi", "llamacpp"]  # 0.48.0
    assert params["intensity"]["kind"] == "int"
    assert params["plan_json"]["plan_json"] is True and params["plan_only"]["kind"] == "flag"
    # v0.35.0: optional (`--targets FILE` instead); mll-gui keeps it required in its form
    assert params["base_url"]["metavar"] == "URL|NAME" and params["base_url"]["required"] is False
    drift = {p["name"]: p for p in cmds[("drift",)]["params"]}
    assert drift["as_json"]["plan_json"] is False
    for c in cmds.values():
        assert set(c) >= {"path", "help", "epilog", "params", "sends_requests"}
        for p in c["params"]:
            assert set(p) >= {"name", "opts", "kind", "choices", "default", "required", "nargs", "metavar", "help",
                              "secret", "plan_json"}
    json.dumps(tree)


def test_command_tree_secret_rule(monkeypatch):
    class Sec:
        name, version, api = "sec", "1", 2

        def commands(self):
            @click.command("secthing")
            @click.option("--api-key")
            @click.option("--session-token")
            @click.option("--passphrase", "pp")
            @click.option("--no-token", is_flag=True)
            @click.option("--keyring-name")
            def secthing(api_key, session_token, pp, no_token, keyring_name):
                pass
            secthing.params[2].mll_secret = True
            return [secthing]
    g = _group_with(monkeypatch, [Sec()])
    monkeypatch.setattr(cli, "main", g)
    tree = plugin_api.command_tree()
    head = [g_ for g_ in tree if g_["group"] != "Core"]
    assert head and head[0]["group"].startswith("sec")
    params = {p["name"]: p["secret"] for p in head[0]["commands"][0]["params"]}
    assert params == {"api_key": True, "session_token": True, "pp": True, "no_token": False, "keyring_name": False}


# ---------------------------------------------------------------- fix round (F4, F5, F10, F12)

def test_f4_plugin_built_plan_credentials_unknown(monkeypatch, capsys):
    """F4: a plan the core did not build (a plugin's own RequestPlan passed to guard) says credentials unknown."""
    monkeypatch.setattr(plugins, "active", lambda: [])
    plan = hooks.RequestPlan(command="x", provider="openai", model="m", host_class="public", key_alias="a",
                             stages=(hooks.stage("s", 1, 1),), options={}, confirm=None)
    tok = hooks.PLAN_ONLY.set(True)
    try:
        with pytest.raises(hooks.PlanOnly) as ei:
            plugin_api.guard(plan)
    finally:
        hooks.PLAN_ONLY.reset(tok)
    (t,) = ei.value.record["targets"]
    assert t["credentials"]["sent"] is None and t["credentials"]["reason"] == "unknown"
    assert {s["credentials"] for s in t["stages"]} == {"unknown"}
    text = cli.plan_text(ei.value.record)
    assert "credentials: unknown (the plugin built its own plan)" in text
    assert not any("credentials: none" in ln for ln in text)


def test_f12_core_plan_lines_before_plugin_lines_and_singular(world, monkeypatch):
    class Talker(Rec):
        def before_requests(self, plan):
            click.echo("cost: talker line", err=True)
            return None
    monkeypatch.setattr(plugins, "active", lambda: [Talker("cost")])
    r = world.run(["probe", URL, "--no-key", "--plan-only", "--intensity", "0"])
    assert r.exit_code == 0, r.output
    out = r.output.splitlines()
    assert out.index("cost: talker line") > max(i for i, ln in enumerate(out) if ln.startswith(("plan:", "credentials:")))
    assert r.stdout.splitlines()[0].startswith("plan: probe: 1 request [")
    # stdout itself is unchanged in content and order
    assert r.stdout.splitlines()[-1] == "plan only: nothing was sent"
    assert "plugins: cost ran" in r.stdout.splitlines()


def test_f12_veto_prints_plan_lines_once(world, monkeypatch):
    monkeypatch.setattr(plugins, "active", lambda: [Rec("first", veto="too dear")])
    r = world.run(["probe", URL, "--plan-only"])
    assert r.exit_code == 1
    assert sum(ln.startswith("plan: probe") for ln in r.stdout.splitlines()) == 1
    assert sum(ln.startswith("credentials:") for ln in r.stdout.splitlines()) == 1


def test_f10_command_tree_keeps_secondary_opts_apart(monkeypatch):
    class Flg:
        name, version, api = "flg", "1", 2

        def commands(self):
            @click.command("flgthing")
            @click.option("-x", "--extra/--no-extra", default=False)
            def flgthing(extra):
                pass
            return [flgthing]
    g = _group_with(monkeypatch, [Flg()])
    monkeypatch.setattr(cli, "main", g)
    tree = plugin_api.command_tree()
    (c,) = [c for g_ in tree if g_["group"] != "Core" for c in g_["commands"]]
    (p,) = c["params"]
    assert p["opts"] == ["-x", "--extra"] and p["secondary_opts"] == ["--no-extra"]
