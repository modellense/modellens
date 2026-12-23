# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""mll-gui 0.7.0 (review): the server
side of AT2-AT6 and the static side of AT4/AT7. The page's behaviour (AT1, AT4 history, AT5 recall, AT6 confirm, AT7
monograms) is in tests/js/v070.test.js."""
import copy
import json
import os
import re
import stat
from pathlib import Path

import pytest

import gfix
from mll_gui import argv, flows, introspect, server, shellparse

STATIC = Path(__file__).resolve().parent.parent / "mll_gui" / "static"
NEW_SCRIPTS = ("monogram.js", "history.js", "shell.js", "newanalysis.js")


@pytest.fixture
def served(lens):
    rec = gfix.Recorder()
    app, srv, client = gfix.serve(lens, rec)
    yield app, rec, client
    gfix.stop(srv)


def targets_files(rec) -> list:
    d = rec.docdir()
    return sorted(n for n in os.listdir(d) if n.startswith("targets-"))


def list_capture(a) -> bool:
    return any(x.startswith("--targets=") for x in a)


def targets_arg(args) -> str:
    return next(x for x in args if x.startswith("--targets="))[len("--targets="):]


def list_doc(n=3, *, host_class="loopback", hosts=None, sent=False):
    doc = gfix.plan_doc("probe", host_class=host_class, sent=sent, host=(hosts or ["127.0.0.1"])[0])
    t0 = doc["targets"][0]
    doc["targets"] = []
    for i in range(n):
        t = copy.deepcopy(t0)
        t["part"] = [i + 1, n]
        t["model"] = f"m{i}"
        if sent and hosts:
            t["credentials"]["host"] = hosts[i % len(hosts)]
        doc["targets"].append(t)
    return doc


TEXT3 = "http://127.0.0.1:9001/v1 m0\nhttp://127.0.0.1:9001/v1 m1\nhttp://127.0.0.1:9002/v1 m2\n"


def plan_list(c, text=TEXT3, values=None, **extra):
    return c.jpost("/api/plan", {"path": ["probe"], "values": values if values is not None else {"no_key": True},
                                 "targets_text": text, **extra})


# ---------------------------------------------------------------------------------------------- AT2 scan paths
def test_at2_scan_runs_for_an_absolute_folder(served, tmp_path):
    app, rec, c = served
    folder = tmp_path / "model"
    folder.mkdir()
    st, doc = c.jpost("/api/run", {"path": ["scan"], "values": {"path": str(folder)}})
    assert st == 200, doc
    assert rec.started == [["scan", "--", str(folder)]]


def test_at2_scan_file_too(served, tmp_path):
    app, rec, c = served
    f = tmp_path / "m.safetensors"
    f.write_bytes(b"x")
    st, _ = c.jpost("/api/run", {"path": ["scan"], "values": {"path": str(f)}})
    assert st == 200 and rec.started == [["scan", "--", str(f)]]


@pytest.mark.parametrize("kind", ["relative", "nul", "symlink", "missing", "home", "home-itself", "cr"])
def test_at2_bad_scan_paths_400_before_any_subprocess(served, tmp_path, kind):
    app, rec, c = served
    real = tmp_path / "real"
    real.mkdir()
    home = Path(os.environ["MODELLENS_HOME"])
    home.mkdir(parents=True, exist_ok=True)
    (home / "inside").mkdir(exist_ok=True)
    link = tmp_path / "link"
    link.symlink_to(real)
    value = {"relative": "model/dir", "nul": str(real) + "\x00x", "symlink": str(link),
             "missing": str(tmp_path / "nope"), "home": str(home / "inside"), "home-itself": str(home),
             "cr": str(real) + "\rx"}[kind]
    st, doc = c.jpost("/api/run", {"path": ["scan"], "values": {"path": value}})
    assert st == 400, (kind, doc)
    assert doc["error"].startswith("path:")
    assert rec.started == [] and rec.captures == []


# ---------------------------------------------------------------------------------------------- AT3 lists
def test_at3_three_lines_plan_probe_targets_file(served):
    app, rec, c = served
    rec.on_plan(list_doc(), when=list_capture)
    st, doc = plan_list(c)
    assert st == 200, doc
    cap = rec.captures[-1]
    path = targets_arg(cap)
    assert cap[:1] == ["probe"] and "--no-key" in cap and "--plan-only" in cap
    assert os.path.dirname(path) == rec.docdir()
    assert stat.S_IMODE(os.stat(path).st_mode) == 0o600
    assert Path(path).read_text() == TEXT3
    assert doc["token"] and doc["warnings"] == []
    # confirm runs exactly that argv; the file goes when the job ends
    st, run = c.jpost("/api/confirm", {"token": doc["token"]})
    assert st == 200, run
    assert rec.started[-1] == ["probe", "--no-key", f"--targets={path}"]
    assert not os.path.exists(path) and targets_files(rec) == []
    assert app.flows.targets_files == set()


def test_at3_parallel_and_host_interval_only_with_a_list(served):
    app, rec, c = served
    rec.on_plan(list_doc(), when=list_capture)
    st, doc = plan_list(c, values={"no_key": True, "parallel": "2", "host_interval": "0.5"})
    assert st == 200, doc
    assert "--parallel=2" in rec.captures[-1] and "--host-interval=0.5" in rec.captures[-1]
    st, run = c.jpost("/api/confirm", {"token": doc["token"]})
    assert st == 200, run
    for v in ({"parallel": "2"}, {"host_interval": "1"}):
        st, d = c.jpost("/api/plan", {"path": ["probe"], "values": {"base_url": "http://127.0.0.1:9/v1", **v}})
        assert st == 403, d


@pytest.mark.parametrize("values,extra", [({"no_key": True, "same_key": True}, {}),
                                          ({"no_key": True, "targets": "/etc/hosts"}, {}),
                                          ({"base_url": "http://127.0.0.1:9/v1"}, {}),
                                          ({"model": "m"}, {}),
                                          ({"contribute": "/tmp"}, {})])
def test_at3_refused_fields_with_a_list_403_and_no_file(served, values, extra):
    app, rec, c = served
    st, doc = plan_list(c, values=values, **extra)
    assert st == 403, doc
    assert rec.captures == [] and targets_files(rec) == []


def test_at3_targets_as_a_value_refused_on_every_route(served):
    app, rec, c = served
    for route, body in (("/api/plan", {"path": ["probe"], "values": {"targets": "/etc/hosts"}}),
                        ("/api/run", {"path": ["probe"], "values": {"targets": "/etc/hosts"}}),
                        ("/api/keyless", {"values": {"base_url": "http://127.0.0.1:9/v1", "targets": "/x"}})):
        st, doc = c.jpost(route, body)
        assert st == 403, (route, doc)
    st, doc = c.jpost("/api/run", {"path": ["probe"], "values": {}, "targets_text": TEXT3})
    assert st == 400                                                   # not a field of /api/run
    assert rec.captures == [] and rec.started == []


def test_at3_list_only_for_probe_and_no_keyless_check(served):
    app, rec, c = served
    st, doc = c.jpost("/api/plan", {"path": ["drift"], "values": {}, "targets_text": TEXT3})
    assert st == 403
    st, doc = plan_list(c, keyless_check=True)
    assert st == 400 and "keyless" in doc["error"]
    assert targets_files(rec) == []


def test_at3_over_60_kib_is_413(served):
    app, rec, c = served
    big = ("http://127.0.0.1:9/v1 m\n" * 4000)[:61 * 1024]
    st, doc = plan_list(c, text=big)
    assert st == 413, doc
    assert rec.captures == [] and targets_files(rec) == []


@pytest.mark.parametrize("line", ["http://user:pw@127.0.0.1:9/v1 m", "https://tok@api.example.com/v1 m"])
def test_at3_user_info_400_before_the_file(served, line):
    app, rec, c = served
    st, doc = plan_list(c, text="http://127.0.0.1:9/v1 m\n" + line + "\n")
    assert st == 400 and doc["error"].startswith("Line 2:")
    assert "pw" not in doc["error"] and "tok" not in doc["error"]
    assert rec.captures == [] and targets_files(rec) == []


def test_at3_refused_plan_deletes_the_file(served):
    app, rec, c = served
    rec.on_plan(gfix.plan_doc("probe", refused={"plugin": "cost", "reason": "cap"}), code=1, when=list_capture)
    st, doc = plan_list(c)
    assert st == 409 and doc["refused"]
    assert targets_files(rec) == [] and app.flows.targets_files == set()


def test_at3_two_host_keyed_list_shows_cores_422(served):
    app, rec, c = served
    err = ("Error: --targets: the key would go to 2 hosts (http://127.0.0.1:9001, http://127.0.0.1:9002); "
           "add --same-key-all-hosts to allow it\n")
    rec.on(lambda a: "--plan-only" in a and list_capture(a), 2, "", err)
    st, doc = plan_list(c, values={})
    assert st == 422, doc
    assert "--same-key-all-hosts" in doc["stderr"] and doc["exit"] == 2
    assert "token" not in doc and targets_files(rec) == []


def test_at3_missing_ack_deletes_the_file_and_w3_per_origin(served):
    app, rec, c = served
    doc0 = list_doc(3, host_class="public", hosts=["a.example.com", "b.example.com"], sent=True)
    rec.on_plan(doc0, when=list_capture)
    st, doc = plan_list(c, values={})
    assert st == 409, doc
    assert [w["id"] for w in doc["warnings"]] == ["W3", "W3-2"]
    assert "a.example.com" in doc["warnings"][0]["text"] and "b.example.com" in doc["warnings"][1]["text"]
    assert targets_files(rec) == []
    st, doc = plan_list(c, values={}, acks=["W3", "W3-2"])
    assert st == 200 and doc["token"]
    assert len(targets_files(rec)) == 1


def test_at3_token_drop_eviction_expiry_and_stop_delete_files(served):
    app, rec, c = served
    rec.on_plan(list_doc(), when=list_capture)
    # drop: the plan changed at confirm
    st, doc = plan_list(c)
    path = targets_arg(rec.captures[-1])
    rec.on_plan(list_doc(2), when=list_capture)
    st, r = c.jpost("/api/confirm", {"token": doc["token"]})
    assert st == 409 and not os.path.exists(path)
    # eviction: 17 plans keep 16 files
    rec.on_plan(list_doc(), when=list_capture)
    first = None
    for i in range(flows.TOKEN_KEEP + 1):
        st, doc = plan_list(c)
        assert st == 200
        first = first or targets_arg(rec.captures[-1])
    assert not os.path.exists(first) and len(targets_files(rec)) == flows.TOKEN_KEEP
    # expiry: the next issue sweeps every expired entry
    app.flows.plans.ttl = -1
    st, doc = plan_list(c)
    assert st == 200 and len(targets_files(rec)) == 1
    st, r = c.jpost("/api/confirm", {"token": doc["token"]})           # expired at peek: discarded
    assert st == 409 and targets_files(rec) == []
    # stop: the server's stop deletes whatever is left
    app.flows.plans.ttl = flows.TOKEN_TTL
    plan_list(c)
    plan_list(c)
    assert len(targets_files(rec)) == 2
    app.flows.close()
    assert targets_files(rec) == [] and app.flows.targets_files == set()


@pytest.mark.parametrize("how", ["changed", "gone"])
def test_at3_confirm_refused_when_the_file_changed_or_vanished(served, how):
    app, rec, c = served
    rec.on_plan(list_doc(), when=list_capture)
    st, doc = plan_list(c)
    path = targets_arg(rec.captures[-1])
    if how == "changed":
        Path(path).write_text(TEXT3 + "http://127.0.0.1:9003/v1 m3\n")
    else:
        os.unlink(path)
    st, r = c.jpost("/api/confirm", {"token": doc["token"]})
    assert st == 409 and "targets list changed or is gone" in r["error"]
    assert rec.started == [] and targets_files(rec) == []
    st, r = c.jpost("/api/confirm", {"token": doc["token"]})
    assert st == 409                                                   # the token went with it


def test_at3_confirm_allows_only_the_entrys_own_targets_file(served):
    app, rec, c = served
    rec.on_plan(list_doc(), when=list_capture)
    st, doc = plan_list(c)
    entry = app.flows.plans.peek(doc["token"])
    entry["built"].opts.append("--targets=/etc/hosts")                 # tampered stored argv: refused at confirm
    st, r = c.jpost("/api/confirm", {"token": doc["token"]})
    assert st == 403 and rec.started == []
    assert targets_files(rec) == []
    # an ordinary plan's entry never gets the list allowance
    assert not flows.Flows._own_list_arg({"built": None}, "--parallel=2")


def test_at3_busy_confirm_keeps_the_file_with_the_token(served):
    app, rec, c = served
    rec.on_plan(list_doc(), when=list_capture)
    st, doc = plan_list(c)
    path = targets_arg(rec.captures[-1])
    rec.hold = True
    c.jpost("/api/run", {"path": ["list"], "values": {}})
    st, r = c.jpost("/api/confirm", {"token": doc["token"]})
    assert st == 409 and os.path.exists(path)
    rec.release()
    rec.hold = False
    st, r = c.jpost("/api/confirm", {"token": doc["token"]})
    assert st == 200 and not os.path.exists(path)


# ---------------------------------------------------------------------------------------------- AT4 /api/status
def test_at4_status_slots_in_process(served):
    app, rec, c = served
    st, d = c.jget("/api/status")
    assert st == 200 and d == {"run": None, "analysis": None, "proxy": None, "plan_first": True}   # 0.20.0 M4; 0.26.0 D6
    rec.hold = True
    st, run = c.jpost("/api/run", {"path": ["list"], "values": {}})
    n_caps, n_started = len(rec.captures), len(rec.started)
    st, d = c.jget("/api/status")
    assert d["run"]["id"] == run["job"] and d["run"]["path"] == ["list"] and d["run"]["state"] == "running"
    assert set(d["run"]) == {"id", "path", "state", "started"} and d["analysis"] is None
    rec.release(0)
    st, d = c.jget("/api/status")
    assert d["run"]["state"] == "ok"
    assert (len(rec.captures), len(rec.started)) == (n_caps, n_started)        # no subprocess for the read


def test_at4_status_same_site_checks(served):
    app, rec, c = served
    st, _, _ = c.get("/api/status", {"Origin": "http://evil.example"})
    assert st == 403
    st, _, _ = c.get("/api/status", {"Sec-Fetch-Site": "cross-site"})
    assert st == 403
    st, _, _ = c.get("/api/status", {"Host": "evil.example"})
    assert st == 403


def test_at4_no_timer_loops_in_any_script():
    for p in STATIC.glob("*.js"):
        js = p.read_text()
        assert "setInterval" not in js, p.name
        assert "setTimeout" not in js, p.name          # no recursive setTimeout either: no setTimeout at all
        if p.name != "probe3d.js":                    # 0.52.0: the one recorded exception (tests/test_v0520_skins.py)
            assert "requestAnimationFrame" not in js, p.name


# ---------------------------------------------------------------------------------------------- AT5 the parser
def tree():
    return gfix.real_tree()


# (line, path, values as the Advanced form's collect() sends them)
TABLE = [
    ("probe https://api.example.com/v1 --model m --no-key", ["probe"],
     {"base_url": "https://api.example.com/v1", "model": "m", "no_key": True}),
    ("mll probe ollama --model=llama3 --intensity 3", ["probe"],
     {"base_url": "ollama", "model": "llama3", "intensity": "3"}),
    ("drift --all", ["drift"], {"all_profiles": True}),
    ("drift --all --route-pref strict-privacy --route-pref same-as-last", ["drift"],
     {"all_profiles": True, "route_pref": ["strict-privacy", "same-as-last"]}),
    ("show abcdef012345 --format json", ["show"], {"pid": "abcdef012345", "fmt": "json"}),
    ("free list --source tiers", ["free", "list"], {"source": "tiers"}),
    ("remove a b", ["remove"], {"model_ids": ["a", "b"]}),
    ("remove --family llama --force", ["remove"], {"family": "llama", "force": True}),
    ("show -- -weird", ["show"], {"pid": "-weird"}),
    ("show abcd --format=-x", ["show"], {"pid": "abcd", "fmt": "-x"}),
    ("drift --history abcdef012345 --limit 5", ["drift"], {"show_history": True, "pid": "abcdef012345", "limit": "5"}),
    ("probe 'https://h.example/v1' --model 'a b'", ["probe"], {"base_url": "https://h.example/v1", "model": "a b"}),
]


@pytest.mark.parametrize("line,path,values", TABLE)
def test_at5_lines_parse_to_advanceds_shape(line, path, values):
    t = tree()
    out = shellparse.parse(t, line, [gfix.KEY])
    assert out["path"] == path and out["values"] == values, out
    cmd = introspect.find(t, path)
    assert out["route"] == ("run" if introspect.route_of(cmd) == "plan" and introspect.history_requested(cmd, values)
                            else introspect.route_of(cmd))
    # the same argv as the Advanced form's values (the server rebuilds it)
    assert argv.build(cmd, out["values"], owned_ok=path == ["remove"]).args() == \
        argv.build(cmd, values, owned_ok=path == ["remove"]).args()


def test_at5_short_option_with_an_attached_value():
    t = copy.deepcopy(tree())
    t.append({"group": "test-plugin 9.9", "commands": [{
        "path": ["tool"], "help": None, "epilog": None, "plugin": "test", "sends_requests": False,
        "params": [gfix.param("pid", ["pid"], param="argument"), gfix.param("p", ["-p"], "multiple"),
                   gfix.param("out", ["-x", "--extra"])]}]})
    assert shellparse.parse(t, "tool abcd -pbits=4 -p k=v -xE")["values"] == \
        {"pid": "abcd", "p": ["bits=4", "k=v"], "out": "E"}


REFUSED = [("!ls", "verb"), ("use x", "verb"), ("set progress quiet", "verb"), ("exit", "verb"),
           ("probe https://x/v1 --help", "--help"), ("show abcd -h", "--help"), ("mll --db x show abcd", "--db"),
           ("drift --all --yes", "--yes"), ("drift --all --plan-only", "--plan-only"), ("show abcd -o f", "-o"),
           ("show abcd --overwrite", "--overwrite"), ("probe --targets f", "--targets"),
           ("probe x --parallel 2", "--parallel"), ("probe x --same-key-all-hosts", "--same-key-all-hosts"),
           ("probe x --no-key=1", "flag"), ("probe x --model a --model b", "twice"), ("free", "group"),
           ("probe x --bogus", "--bogus"), ("nosuchcommand", "unknown command"), ("probe 'x", "unbalanced quotes"),
           ("x" * 4097, "4096"), ("show a\rb", "CR"), ("show a\nb", "LF"), ("serve", "not run by the GUI"),
           ("gui", "not run by the GUI"), ("probe x --model", "needs a value"), ("probe x --model -y", "needs a value"),
           ("show a b", "too many"), ("show abcd -vq", "-v"), ("", "type a command")]


@pytest.mark.parametrize("line,word", REFUSED)
def test_at5_refusals(line, word):
    with pytest.raises(shellparse.ShellRefused) as e:
        shellparse.parse(tree(), line, [gfix.KEY])
    assert word in e.value.error, e.value.error
    assert not e.value.secret


def test_at5_no_x_off_form_refused():
    t = copy.deepcopy(tree())
    t.append({"group": "test-plugin 9.9", "commands": [{
        "path": ["tool"], "help": None, "epilog": None, "plugin": "test", "sends_requests": False,
        "params": [gfix.param("color", ["--color"], "flag", secondary_opts=["--no-color"])]}]})
    with pytest.raises(shellparse.ShellRefused) as e:
        shellparse.parse(t, "tool --no-color")
    assert "--no-color" in e.value.error and "off form" in e.value.error


SECRET_LINES = ["probe https://x/v1 --api-key=sk-ant-api03-0123456789abcdefghijklmnop",
                "probe https://x/v1 --bogus=sk-proj-0123456789abcdefghijkl",
                "probe https://x/v1 --route-pref api_key=hunter2hunter2",
                f"probe https://x/v1 --model {gfix.KEY}",
                f"show {gfix.KEY}"]


@pytest.mark.parametrize("line", SECRET_LINES)
def test_at5_secrets_never_in_a_reply(served, line):
    app, rec, c = served
    st, hs, raw = c.post("/api/shell/parse", {"line": line})
    doc = json.loads(raw)
    assert st == 400 and doc["secret"] is True and doc["kept"] is None
    for secret in ("sk-ant-api03", "sk-proj-0123", "hunter2", gfix.KEY, "0123456789abcdefghij"):
        assert secret not in raw.decode(), secret


def test_at5_secret_param_and_secret_option_name_flagged():
    t = copy.deepcopy(tree())
    t.append({"group": "test-plugin 9.9", "commands": [{
        "path": ["tool"], "help": None, "epilog": None, "plugin": "test", "sends_requests": False,
        "params": [gfix.param("x", ["--x"])]}]})
    with pytest.raises(shellparse.ShellRefused) as e:
        shellparse.parse(t, "tool --api-token=abc")
    assert e.value.secret and "abc" not in e.value.error and "--api-token" in e.value.error
    t2 = gfix.tree_with({"path": ["vault"], "help": None, "epilog": None, "plugin": "t", "sends_requests": False,
                         "params": [gfix.param("password", ["--password"], secret=True)]})
    with pytest.raises(shellparse.ShellRefused) as e:
        shellparse.parse(t2, "vault --password=pw")
    assert e.value.secret and "pw" not in e.value.error.replace("password", "")


def test_at5_refusal_names_the_option_cut_at_equals():
    with pytest.raises(shellparse.ShellRefused) as e:
        shellparse.parse(tree(), "probe x --unknown-thing=valuevaluevalue")
    assert "--unknown-thing" in e.value.error and "valuevalue" not in e.value.error
    with pytest.raises(shellparse.ShellRefused) as e:
        shellparse.parse(tree(), "probe x --" + "z" * 80 + "=v")
    assert ("--" + "z" * 38) in e.value.error and "z" * 39 not in e.value.error


def test_at5_kept_line_is_scrubbed_with_the_key(served):
    app, rec, c = served
    st, doc = c.jpost("/api/shell/parse", {"line": "show abcdef012345 --format json"})
    assert st == 200 and doc["kept"] == "show abcdef012345 --format json"
    assert doc == {"path": ["show"], "values": {"pid": "abcdef012345", "fmt": "json"}, "route": "run",
                   "kept": "show abcdef012345 --format json"}
    st, doc = c.jpost("/api/shell/parse", {"line": "drift --all --yes"})
    assert st == 400 and doc["secret"] is False and doc["kept"] == "drift --all --yes"


def test_at5_shell_verbs_pinned_equal_to_cores():
    from modellens import plugins, shell
    assert shellparse.SHELL_VERBS == plugins.RESERVED_NAMES
    assert set(shell.VERBS) <= shellparse.SHELL_VERBS


def test_at5_parser_is_linear_on_long_lines():
    import time
    t = tree()
    t0 = time.monotonic()
    for line in ("probe " + "x " * 2040, "probe " + "'" * 4000, "probe " + "-" * 4000, "show " + "a=" * 2040):
        try:
            shellparse.parse(t, line[:4096])
        except shellparse.ShellRefused:
            pass
    assert time.monotonic() - t0 < 2


# ---------------------------------------------------------------------------------------------- AT6 the parse route
def test_at6_parse_route_never_starts_a_subprocess(served):
    app, rec, c = served
    for line in ["probe https://x/v1 --model m", "remove a b", "scan /tmp", "drift --all", "!ls", "doctor",
                 "show abcd --format json", "list"]:
        st, doc = c.jpost("/api/shell/parse", {"line": line})
        assert st in (200, 400)
    assert rec.captures == [] and rec.started == []


def test_at6_parse_route_site_checks(served):
    app, rec, c = served
    st, _, _ = c.post("/api/shell/parse", {"line": "list"}, {"Origin": None})
    assert st == 403
    st, _, _ = c.post("/api/shell/parse", {"line": "list"}, {"Origin": "http://evil.example"})
    assert st == 403
    st, _, _ = c.post("/api/shell/parse", {"line": "list"}, {"Content-Type": "text/plain"})
    assert st == 415
    st, _, _ = c.get("/api/shell/parse")
    assert st == 405
    st, doc = c.jpost("/api/shell/parse", {"line": "list", "values": {}})
    assert st == 400 and "unexpected field" in doc["error"]
    st, doc = c.jpost("/api/shell/parse", {"line": 5})
    assert st == 400
    assert rec.captures == [] and rec.started == []


def test_at6_parsed_lines_go_through_the_normal_routes(served):
    """The parse result is posted as is: the server's checks run again (a parsed remove: values only)."""
    app, rec, c = served
    st, p = c.jpost("/api/shell/parse", {"line": "remove abcdef012345"})
    assert st == 200 and p["route"] == "remove"
    st, d = c.jpost("/api/remove/dry-run", {"values": p["values"]})
    assert st in (409, 422) and rec.captures and rec.captures[-1][0] == "remove"
    st, p = c.jpost("/api/shell/parse", {"line": "list"})
    st, d = c.jpost("/api/run", {"path": p["path"], "values": p["values"]})
    assert st == 200 and rec.started[-1] == ["list"]


# ---------------------------------------------------------------------------------------------- static (AT0, AT7)
def index():
    return (STATIC / "index.html").read_text()


def test_new_scripts_allow_listed_and_loaded_before_the_palette():
    for name in NEW_SCRIPTS:
        assert name in server.SCRIPTS, name
        assert server.SCRIPTS.index(name) < server.SCRIPTS.index("palette.js")
        assert server.FILES[f"/{name}"] == (name, "text/javascript; charset=utf-8")
        assert f'<script src="/{name}" defer></script>' in index()


def test_new_scripts_build_with_el_only():
    for name in NEW_SCRIPTS:
        js = (STATIC / name).read_text()
        for word in ("createElement", "innerHTML", "outerHTML", "insertAdjacentHTML", "document.write",
                     "sessionStorage", "cookie", "localStorage"):
            assert word not in js, (name, word)
        assert 'typeof module !== "undefined"' in js, name


def test_index_has_the_new_nav_console_tabs_and_shell_line():
    html = index()
    nav = re.search(r'<nav aria-label="views" class="views">(.*?)</nav>', html, re.S).group(1)
    # 0.23.0: New analysis is the header's primary button, outside the nav
    assert 'id="nav-new"' not in nav
    assert '<a href="#/new" id="nav-new" class="btn-primary" title="New analysis (n)" aria-label="New analysis">+<span class="wide">&nbsp;New analysis</span></a>' in html
    tabs = re.search(r'<div[^>]*role="tablist"[^>]*class="console-tabs"[^>]*>(.*?)</div>', html, re.S)
    assert tabs and 'id="ctab-console"' in tabs.group(1) and 'id="ctab-history"' in tabs.group(1)
    assert len(re.findall(r'role="tab"', tabs.group(1))) == 2
    assert re.search(r'<input[^>]*id="shell-input"[^>]*maxlength="4096"', html)
    assert 'id="history-pane"' in html


def test_m1_lone_surrogate_in_targets_text_is_400_not_500(served):
    app, rec, c = served
    body = b'{"path": ["probe"], "values": {"no_key": true}, "targets_text": "http://127.0.0.1:9/v1 m\\ud800\\n"}'
    st, _, raw = c.post("/api/plan", body)
    assert st == 400 and "UTF-8" in json.loads(raw)["error"]
    assert rec.captures == [] and targets_files(rec) == [] and app.flows.targets_files == set()


def test_m2_targets_reason_points_to_new_list():
    assert "New analysis → List" in introspect.TARGETS_REASON
    assert "not offered" not in introspect.TARGETS_REASON


def test_history_and_shell_lines_are_never_stored():
    for name in ("history.js", "shell.js"):
        js = (STATIC / name).read_text()
        assert "Storage" not in js and "indexedDB" not in js, name
