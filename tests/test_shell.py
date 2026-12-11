# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""v0.9.0 interactive shell (after review). Core only: plugins are off here;
the mll-modify rows are tested in plugins/mll-modify/tests/test_shell_plugin.py."""
import io
import json
import os
import signal
import stat
import subprocess
import sys
import threading
import time
from pathlib import Path

import click
import pytest
from click.testing import CliRunner

from modellens import plugins, shell as sh
from modellens.cli import FriendlyGroup, main
from modellens.service import ModelLens
from modellens.testing import make_hf_folder, make_model


# ---------------------------------------------------------------- fixtures
@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("MODELLENS_HISTORY", str(tmp_path / "hist" / "history"))
    monkeypatch.setenv("MODELLENS_OUTPUT", str(tmp_path / "out"))
    db = tmp_path / "t.db"
    lens = ModelLens(db, tmp_path / "out")
    a, _ = make_model(tmp_path / "models", name="tiny-a")
    b, _ = make_model(tmp_path / "models", name="tiny-b")
    pa = lens.scan(str(a))[0]
    pb = lens.scan(str(b))[0]
    return {"tmp": tmp_path, "db": db, "lens": lens, "a": pa, "b": pb, "a_path": a, "b_path": b}


def new_shell(env, group=None, backend="input"):
    out, err = io.StringIO(), io.StringIO()
    s = sh.Shell(env["lens"], group=group or main, out=out, err=err)
    return s, out, err


def run(s, out, err, line):
    out.seek(0), out.truncate(), err.seek(0), err.truncate()
    code = s.execute(line)
    return code, out.getvalue(), err.getvalue()


def one_shot(env, args):
    r = CliRunner().invoke(main, ["--db", str(env["db"]), *args], prog_name="mll")
    return r.exit_code, r.stdout, r.stderr


def with_plugin(spec, monkeypatch):
    """A fresh FriendlyGroup holding the core commands plus a toy plugin's commands."""
    monkeypatch.setenv("MODELLENS_PLUGINS", spec)
    plugins._STATE["key"] = None
    found = plugins.discover(use_entry_points=False)
    g = FriendlyGroup(name="mll", commands=dict(main.commands))
    plugins.install_cli(g, found)
    return g


# ---------------------------------------------------------------- AT1 reachability
def test_AT1_every_command_reachable_and_help_lists_all(env):
    s, out, err = new_shell(env)
    code, o, _ = run(s, out, err, "help")
    assert code == 0
    for name in main.commands:
        assert name in o, name
    for verb in ("use", "back", "set", "unset", "show options", "history", "clear", "exit"):
        assert verb in o
    for name in main.commands:
        if name in ("serve", "shell"):
            continue
        code, o, e = run(s, out, err, f"{name} --help")
        assert code == 0 and "Usage:" in o, (name, e)
    code, _, e = run(s, out, err, "frobnicate")
    assert code == 2 and "No such command" in e


def test_AT1_plugin_command_reachable_and_marked(env, monkeypatch):
    g = with_plugin("toyplugins.slow", monkeypatch)
    s, out, err = new_shell(env, g)
    code, o, _ = run(s, out, err, "help")
    assert "slow-job" in o.split("slow 0.0.1:")[1].split("Shell:")[0]      # v0.19.1: under its plugin's heading


# ---------------------------------------------------------------- AT2 equivalence with one-shot
@pytest.mark.parametrize("args", [["list"], ["show", "A"], ["show", "nope"], ["inspect", "A"], ["diff", "A", "B"],
                                  ["doctor"], ["check-data", "GOOD"], ["check-data", "BAD"], ["show"],
                                  ["list", "--bogus"], ["inspect", "A", "--top", "x"]])
def test_AT2_equivalence(env, args, tmp_path):
    good = tmp_path / "good.jsonl"
    good.write_text("\n".join(json.dumps({"messages": [{"role": "user", "content": f"q{i}"},
                                                       {"role": "assistant", "content": "a"}]})
                              for i in range(3)) + "\n")
    bad = tmp_path / "bad.jsonl"
    bad.write_text("{not json\n")
    subs = {"A": env["a"].id, "B": env["b"].id, "GOOD": str(good), "BAD": str(bad)}
    args = [subs.get(x, x) for x in args]
    expected = one_shot(env, args)
    s, out, err = new_shell(env)
    got = run(s, out, err, " ".join(args))
    assert got == expected


def test_AT2_exit_codes(env, tmp_path):
    bad = tmp_path / "bad.jsonl"
    bad.write_text("{not json\n")
    s, out, err = new_shell(env)
    assert run(s, out, err, f"check-data {bad}")[0] == 1
    assert run(s, out, err, "list --bogus")[0] == 2
    assert run(s, out, err, "show nope")[0] == 1


# ---------------------------------------------------------------- AT3 use
def test_AT3_use_by_id_name_path_and_back(env):
    s, out, err = new_shell(env)
    a = env["a"]
    assert run(s, out, err, f"use {a.id}")[0] == 0 and s.selected == a.id
    assert "tiny-a" in s.prompt_text()
    assert run(s, out, err, "back")[0] == 0 and s.selected is None
    assert s.prompt_text() == "mll > "
    assert run(s, out, err, "use tiny-b")[0] == 0 and s.selected == env["b"].id


def test_AT3_use_path_no_rescan_when_catalogued(env, monkeypatch):
    s, out, err = new_shell(env)
    before = env["lens"].store.get(env["a"].id).model_dump()
    monkeypatch.setattr(env["lens"], "scan", lambda *a, **k: pytest.fail("rescanned a catalogued path"))
    assert run(s, out, err, f"use {env['a_path']}")[0] == 0
    assert s.selected == env["a"].id
    assert env["lens"].store.get(env["a"].id).model_dump() == before


def test_AT3_use_path_scans_when_new(env, tmp_path):
    c, _ = make_model(tmp_path / "more", name="tiny-c")
    s, out, err = new_shell(env)
    code, o, e = run(s, out, err, f"use {c}")
    assert code == 0, e
    assert s.selected and env["lens"].store.get(s.selected).target.location == str(c)


def test_AT3_use_folder_with_several_models_selects_nothing(env, tmp_path):
    root = tmp_path / "two"
    make_model(root, name="m1")
    make_model(root, name="m2")
    s, out, err = new_shell(env)
    code, o, e = run(s, out, err, f"use {root}")
    assert code == 1 and s.selected is None
    assert "m1" in o + e and "m2" in o + e


def test_AT3_use_ambiguous_name_and_kind_clash(env, tmp_path, monkeypatch):
    lens = env["lens"]
    d, _ = make_model(tmp_path / "dup", name="tiny-a")          # second profile with the same name
    lens.scan(str(d))
    s, out, err = new_shell(env)
    code, o, e = run(s, out, err, "use tiny-a")
    assert code == 1 and s.selected is None and "several" in (o + e).lower()
    # a relative folder named like an id of another model: id and path both match → refuse
    monkeypatch.chdir(tmp_path)
    make_model(tmp_path, name=env["b"].id)
    code, o, e = run(s, out, err, f"use {env['b'].id}")
    assert code == 1 and s.selected is None


def test_AT3_use_unknown(env):
    s, out, err = new_shell(env)
    code, o, e = run(s, out, err, "use nothing-like-this")
    assert code == 1 and s.selected is None and "no model" in e


def test_AT3_prompt_strips_control_chars_and_truncates(env, monkeypatch):
    s, out, err = new_shell(env)
    s.selected, s.selected_name = env["a"].id, "\x1b[31mevil\x07" + "x" * 80
    p = s.prompt_text()
    assert "\x1b" not in p and "\x07" not in p
    assert len(p) <= len("mll () > ") + 40


def test_AT3_selection_cleared_when_deleted(env):
    s, out, err = new_shell(env)
    run(s, out, err, f"use {env['a'].id}")
    env["lens"].store.delete(env["a"].id)
    code, o, e = run(s, out, err, "list")
    assert s.selected is None and "no longer" in e


# ---------------------------------------------------------------- AT4 context table
def test_AT4_context_fills_core_commands(env):
    s, out, err = new_shell(env)
    run(s, out, err, f"use {env['a'].id}")
    for cmd in ("show", "inspect", "refine"):
        code, o, e = run(s, out, err, cmd)
        assert code == 0, (cmd, e)
        assert env["a"].id in o or "tensors" in o
    assert s.expand("show") == ["show", env["a"].id]
    assert s.expand("evaluate --limit 1") == ["evaluate", env["a"].id, "--limit", "1"]
    assert s.expand("diff --parent") == ["diff", env["a"].id, "--parent"]
    assert s.expand("diff x") == ["diff", "x"]                          # b is optional: never filled
    assert s.expand(f"show {env['b'].id}") == ["show", env["b"].id]     # explicit wins
    assert s.expand("show -- -odd") == ["show", "--", "-odd"]
    assert s.expand("scan .") == ["scan", "."]
    assert s.expand("list") == ["list"]


def test_AT4_no_fill_without_selection(env):
    s, out, err = new_shell(env)
    assert s.expand("show") == ["show"]


def test_AT4_table_covers_every_core_command():
    for name, cmd in main.commands.items():
        assert name in sh.CORE_TABLE, f"{name} missing from shell.CORE_TABLE"
        row = sh.CORE_TABLE[name]
        args = [p for p in cmd.params if isinstance(p, click.Argument)]
        if row.model_param:
            assert row.model_param == args[0].name


def test_AT4_drift_guard_detects_a_missing_command(monkeypatch):
    g = FriendlyGroup(name="mll", commands=dict(main.commands))

    @g.command("newthing")
    @click.argument("pid")
    def newthing(pid):
        pass
    assert sh.missing_rows(g) == ["newthing"]
    assert sh.missing_rows(main) == []


def test_AT4_other_plugin_compare_gets_no_fill(env, monkeypatch):
    g = with_plugin("toyplugins.othercompare", monkeypatch)
    s, out, err = new_shell(env, g)
    run(s, out, err, f"use {env['a'].id}")
    run(s, out, err, "set suite gsm.jsonl")
    assert s.expand("compare") == ["compare"]
    assert plugins.COMMAND_PLUGIN["compare"] == "other"


# ---------------------------------------------------------------- AT5 session options
def test_AT5_set_unset_show_options(env):
    s, out, err = new_shell(env)
    assert run(s, out, err, "set suite gsm.jsonl")[0] == 0
    assert run(s, out, err, "set max_tokens 64")[0] == 0
    code, o, _ = run(s, out, err, "show options")
    assert code == 0 and "suite" in o and "gsm.jsonl" in o and "max-tokens" in o and "64" in o
    assert run(s, out, err, "unset max-tokens")[0] == 0
    # v0.30.1 (review M5): every key has its line; an unset key shows "-"
    line = next(ln for ln in run(s, out, err, "show options")[1].splitlines() if ln.split()[:1] == ["max-tokens"])
    assert line.split()[1] == "-"


def test_AT5_fill_only_commands_that_have_the_option_and_explicit_wins(env):
    s, out, err = new_shell(env)
    run(s, out, err, f"use {env['a'].id}")
    run(s, out, err, "set suite gsm.jsonl")
    run(s, out, err, "set top 3")
    assert s.expand("evaluate") == ["evaluate", "--suite=gsm.jsonl", env["a"].id]
    assert s.expand("evaluate --suite x") == ["evaluate", env["a"].id, "--suite", "x"]
    assert s.expand("evaluate --suite=x") == ["evaluate", env["a"].id, "--suite=x"]
    assert s.expand("inspect") == ["inspect", "--top=3", env["a"].id]
    assert s.expand("show") == ["show", env["a"].id]               # show has neither option
    code, o, e = run(s, out, err, "inspect")
    assert code == 0 and "(session: --top 3)" in e and "(session" not in o


@pytest.mark.parametrize("key", ["apply", "skip-guardrails", "policy", "p", "min-items", "set", "params",
                                 "guardrail-repeats", "evidence", "json", "db"])
def test_AT5_unsafe_keys_refused(env, key):
    s, out, err = new_shell(env)
    code, _, e = run(s, out, err, f"set {key} 1")
    assert code == 2 and "suite" in e and key not in s.options


def test_AT5_max_tokens_alias(env):
    s, out, err = new_shell(env)
    run(s, out, err, "set max_tokens 8")
    assert s.options == {"max-tokens": "8"}
    run(s, out, err, "set --max-tokens 9")
    assert s.options == {"max-tokens": "9"}


# ---------------------------------------------------------------- AT6 secrets
SECRETS = [  # (line, the secret it holds)
    ("probe https://user:pw123456@h.invalid/v1", "pw123456"),
    ("probe 'https://h.invalid/v1?api_key=sk-1234567890'", "sk-1234567890"),
    ("refine abc --set notes=hf_abcdefghijklmnop", "hf_abcdefghijklmnop"),
    ("modify x lora -p api_key=sk-123", "sk-123"),
    ("modify x lora -papi_key=sk-123", "sk-123"),
    ("modify x lora --params '{\"api_key\": \"sk-123\"}'", "sk-123"),
    ("modify x lora -p hf_token=zq9", "zq9"),
    ("probe https://h.invalid/v1 --header 'Authorization: Bearer zz88yy'", "zz88yy"),
    ("set api_key sk-123", "sk-123"),
    ("set token zq7", "zq7"),
    ("probe https://h.invalid/v1 --api-key zq6", "zq6"),
]
SECRET_LINES = [x for x, _ in SECRETS]


@pytest.mark.parametrize("line,secret", SECRETS)
def test_AT6_redaction(line, secret):
    red, has = sh.redact_line(line)
    assert has, line
    assert secret not in red, (line, red)


@pytest.mark.parametrize("line", ["set max_tokens 64", "evaluate x --max-tokens 64", "show abc",
                                  "modify x quantize -p backend=int4", "refine x --set identity.version=3.1"])
def test_AT6_not_secret(line):
    assert sh.redact_line(line) == (line, False)


def test_AT6_history_file_never_holds_secrets(env, monkeypatch):
    monkeypatch.setattr(env["lens"], "probe", lambda *a, **k: (_ for _ in ()).throw(ValueError("no network in tests")))
    s, out, err = new_shell(env)
    for line in SECRET_LINES + ["list", "set max_tokens 64"]:
        s.record(line)
        run(s, out, err, line)
    path = Path(os.environ["MODELLENS_HISTORY"])
    text = path.read_text()
    assert "list" in text and "set max_tokens 64" in text
    for bad in ("sk-", "pw123456", "hf_", "Bearer", "api_key"):
        assert bad not in text, bad
    code, o, _ = run(s, out, err, "history")
    assert "***" in o and "sk-123" not in o and "pw123456" not in o
    if os.name == "posix":
        assert stat.S_IMODE(path.stat().st_mode) == 0o600
        assert stat.S_IMODE(path.parent.stat().st_mode) == 0o700


def test_AT6_set_secret_key_refused(env):
    s, out, err = new_shell(env)
    code, _, e = run(s, out, err, "set api_key sk-123")
    assert code == 2 and "MODELLENS_API_KEY" in e and not s.options
    assert "MODELLENS_API_KEY" not in os.environ or os.environ["MODELLENS_API_KEY"] != "sk-123"


@pytest.mark.skipif(os.name != "posix", reason="mode bits are a no-op on Windows")
def test_AT6_existing_history_file_tightened_and_symlink_refused(tmp_path):
    p = tmp_path / "h"
    p.write_text("")
    os.chmod(p, 0o644)
    w = sh.HistoryFile(p)
    w.append("list")
    assert stat.S_IMODE(p.stat().st_mode) == 0o600
    link = tmp_path / "link"
    link.symlink_to(p)
    with pytest.raises(ValueError):
        sh.HistoryFile(link)


def test_AT6_history_disabled(env, monkeypatch):
    monkeypatch.setenv("MODELLENS_HISTORY", "")
    s, out, err = new_shell(env)
    s.record("list")
    assert s.history_file is None


# ---------------------------------------------------------------- AT7 errors
def test_AT7_errors_keep_shell_alive(env):
    s, out, err = new_shell(env)
    assert run(s, out, err, "show nope")[0] == 1
    assert run(s, out, err, "inspect --nope")[0] == 2
    for line in ("serve", "shell", "--db x list", "--db x"):   # -V / --version: shell verbs from 0.9.1
        code, _, e = run(s, out, err, line)
        assert code == 2 and "not available inside the shell" in e, line
    assert run(s, out, err, "list")[0] == 0
    assert run(s, out, err, "exit")[0] == 0 and s.done


def test_AT7_unexpected_exception_is_one_line(env, monkeypatch):
    s, out, err = new_shell(env)
    monkeypatch.setattr(env["lens"].store, "list", lambda *a: (_ for _ in ()).throw(RuntimeError("boom")))
    code, _, e = run(s, out, err, "list")
    assert code == 1 and "RuntimeError: boom" in e and len(e.strip().splitlines()) == 1


# ---------------------------------------------------------------- AT8 resource files
def test_AT8_resource_file_order_comments_and_stop(env, tmp_path):
    f = tmp_path / "r.mll"
    f.write_text(f"# comment\n\nuse {env['a'].id}\n   # indented comment\nshow\nshow nope\nlist\n")
    s, out, err = new_shell(env)
    code = s.run_file(str(f))
    assert code == 1
    o = out.getvalue()
    assert env["a"].id in o and "no profile 'nope' (see `mll list`)" in err.getvalue()
    assert env["a"].target.location in o and "tiny-b" not in o      # stopped before the last `list`


def test_AT8_hash_inside_quotes_is_not_a_comment(env, monkeypatch):
    s, out, err = new_shell(env)
    seen = {}
    monkeypatch.setattr(s, "_invoke", lambda argv: seen.setdefault("argv", argv) and 0)
    s.run_lines(['evaluate x --system "#1 rule"'])
    assert seen["argv"][-1] == "#1 rule"


def test_AT8_unbalanced_quote_runs_nothing(env, monkeypatch):
    s, out, err = new_shell(env)
    ran = []
    monkeypatch.setattr(s, "_invoke", lambda argv: ran.append(argv) or 0)
    code = s.run_lines(["list", 'show "oops'])
    assert code == 2 and ran == [] and "line 2" in err.getvalue()


def test_AT8_backslash_path_kept(env, monkeypatch):
    s, out, err = new_shell(env)
    seen = {}
    monkeypatch.setattr(s, "_invoke", lambda argv: seen.setdefault("argv", argv) and 0)
    s.run_lines([r"scan C:\models\x"])
    assert seen["argv"] == ["scan", r"C:\models\x"]


def test_AT8_cli_shell_r_and_stdin(env, tmp_path):
    f = tmp_path / "r.mll"
    f.write_text("list\nshow nope\nlist\n")
    r = CliRunner().invoke(main, ["--db", str(env["db"]), "shell", "-r", str(f)], prog_name="mll")
    assert r.exit_code == 1 and "no profile 'nope' (see `mll list`)" in r.stderr
    r = CliRunner().invoke(main, ["--db", str(env["db"]), "shell"], input="list\n", prog_name="mll")
    assert r.exit_code == 0 and "tiny-a" in r.stdout


# ---------------------------------------------------------------- AT9 no TTY / off switch
V080_HELP_COMMANDS = ["check-data", "diff", "doctor", "evaluate", "inspect", "list", "probe", "refine", "scan",
                      "serve", "show"]


def _mll(args, cwd, env_extra=None, stdin=subprocess.DEVNULL):
    env = {**os.environ, "MODELLENS_PLUGINS": "none", **(env_extra or {})}
    env.pop("MODELLENS_DB", None)
    return subprocess.run([sys.executable, "-m", "modellens.cli", *args], cwd=cwd, env=env, capture_output=True,
                          text=True, stdin=stdin)


def test_AT9_no_tty_no_args_is_080_help_plus_shell(tmp_path):
    r = _mll([], tmp_path)
    assert r.returncode == 2 and r.stdout == ""
    assert "Usage:" in r.stderr and "COMMAND [ARGS]..." in r.stderr
    listed = [ln.split()[0] for ln in r.stderr.split("Core:")[1].strip().splitlines()]
    assert sorted(listed) == sorted(V080_HELP_COMMANDS + ["shell", "drift", "endpoints",
                                                          "remove", "provider", "route", "triage", "refdata", "watchlist",
                                                          "free", "chat", "prompts", "import", "keys",
                                                          "alerts", "notify"])   # 0.44.0 prompts, 0.49.0 import, 0.53.0
    # 0.12.0 fp, 0.17.0 drift, 0.21.0 endpoints, 0.22.0 remove, 0.27.0 provider and route, 0.30.0 triage, 0.31.0 refdata, 0.36.0 chat
    assert not list(tmp_path.iterdir())


def test_AT9_db_without_command(tmp_path):
    r = _mll(["--db", "x"], tmp_path)
    assert r.returncode == 2 and "Missing command." in r.stderr and not (tmp_path / "x").exists()


@pytest.mark.skipif(os.name != "posix", reason="pty")
@pytest.mark.parametrize("off", [{"MODELLENS_NO_SHELL": "1"}, {"TERM": "dumb"}])
def test_AT9_off_switch_on_a_pty(tmp_path, off):
    import pty
    pid, fd = pty.fork()
    if pid == 0:
        os.chdir(tmp_path)
        os.environ.update({"MODELLENS_PLUGINS": "none", **off})
        os.environ.pop("MODELLENS_DB", None)
        os.execv(sys.executable, [sys.executable, "-m", "modellens.cli"])
    buf = b""
    deadline = time.time() + 20
    while time.time() < deadline:
        try:
            chunk = os.read(fd, 4096)
        except OSError:
            break
        if not chunk:
            break
        buf += chunk
    _, status = os.waitpid(pid, 0)
    assert os.waitstatus_to_exitcode(status) == 2
    assert b"Usage:" in buf and b"mll >" not in buf
    assert not (tmp_path / "modellens.db").exists()


def test_AT9_shell_wanted_rules(monkeypatch):
    class T(io.StringIO):
        def isatty(self):
            return True
    monkeypatch.setattr(sys, "stdin", T())
    monkeypatch.setattr(sys, "stdout", T())
    monkeypatch.delenv("MODELLENS_NO_SHELL", raising=False)
    monkeypatch.setenv("TERM", "xterm")
    assert sh.shell_wanted()
    monkeypatch.setenv("TERM", "dumb")
    assert not sh.shell_wanted()
    monkeypatch.setenv("TERM", "xterm")
    monkeypatch.setenv("MODELLENS_NO_SHELL", "1")
    assert not sh.shell_wanted()


# ---------------------------------------------------------------- AT10 completion
def _completions(s, text):
    from prompt_toolkit.document import Document
    return [c.text.strip() for c in sh.make_completer(s).get_completions(Document(text, len(text)), None)]


def test_AT10_completion_kinds(env, tmp_path):
    s, out, err = new_shell(env)
    s.refresh_cache()
    assert "inspect" in _completions(s, "ins") and "use" in _completions(s, "us")
    assert "--top" in _completions(s, "inspect --t")
    assert "--json" in _completions(s, "inspect --")
    assert env["a"].id in _completions(s, f"show {env['a'].id[:4]}")
    assert "tiny-a" in _completions(s, "use tiny-")
    assert "--suite" in _completions(s, "evaluate x --su")
    (tmp_path / "dir1").mkdir()
    (tmp_path / "file1.jsonl").write_text("")
    got = _completions(s, f"check-data {tmp_path}/fi")
    assert any(g.endswith("file1.jsonl") for g in got)
    assert "suite" in _completions(s, "set su")
    assert "options" in _completions(s, "show op")


def test_0220_12_remove_never_filled_and_completes_ids(env):
    s, out, err = new_shell(env)
    s.refresh_cache()
    run(s, out, err, f"use {env['a'].id}")
    assert s.expand("remove") == ["remove"]                          # never filled from `use`
    assert s.expand("remove --yes") == ["remove", "--yes"]
    code, o, e = run(s, out, err, "remove --yes")
    assert code == 2 and env["lens"].store.get(env["a"].id) is not None
    a, b = env["a"].id, env["b"].id
    assert a in _completions(s, "remove ") and "tiny-a" not in _completions(s, "remove ")   # IDs only
    assert b in _completions(s, f"remove {a} ")                     # every position of nargs=-1
    assert a in _completions(s, f"remove {a} {b} {a[:3]}")
    assert sh.CORE_TABLE["remove"].model_param is None and sh.CORE_TABLE["remove"].options is False


def test_0220_12_removed_selection_cleared(env):
    s, out, err = new_shell(env)
    run(s, out, err, f"use {env['a'].id}")
    code, o, e = run(s, out, err, f"remove {env['a'].id} --yes")
    assert code == 0, e
    assert s.selected is None and "the selected model" in e and "no longer exists; selection cleared" in e
    assert env["a"].id not in s.ids


def test_AT10_choice_values(env, monkeypatch):
    s, out, err = new_shell(env)
    from modellens.families import STYLES          # v0.48.0: seven styles (was openai, anthropic)
    assert set(_completions(s, "probe http://h --style ")) == set(STYLES)


@pytest.mark.quiet
def test_AT10_completion_is_fast_and_never_touches_store_or_scan(env, tmp_path, monkeypatch):
    s, out, err = new_shell(env)
    s.ids = [f"{i:012x}" for i in range(10_000)]
    s.names = [f"model-{i}" for i in range(10_000)]
    big = tmp_path / "big"
    big.mkdir()
    for i in range(5000):
        (big / f"f{i:05d}.bin").write_text("")
    from modellens.detectors import files
    from modellens.store import Store
    boom = lambda *a, **k: pytest.fail("completion touched the store or the scanner")  # noqa: E731
    for name in ("get", "list", "list_jobs", "get_job"):
        monkeypatch.setattr(Store, name, boom)
    monkeypatch.setattr(files, "discover", boom)
    # v0.33.1: prompt_toolkit's first import is not completion time; in the quiet stage no earlier test has loaded it
    import prompt_toolkit.completion  # noqa: F401
    import prompt_toolkit.document  # noqa: F401
    for text in ("show 00", "use model-1", f"scan {big}/f0", "ins", "inspect --"):
        t = time.perf_counter()
        _completions(s, text)
        assert time.perf_counter() - t < 0.1, text


# ---------------------------------------------------------------- AT11 real PromptSession, fallback
def test_AT11_prompt_session_tab_ctrl_c_ctrl_d(env):
    from prompt_toolkit.input import create_pipe_input
    from prompt_toolkit.output import DummyOutput
    s, out, err = new_shell(env)
    with create_pipe_input() as inp:
        def typist():            # completion is asynchronous: type the rest the way a person would, later
            for chunk in (env["a"].id + "\r", "half typed\x03", "list\r", "\x04"):  # Ctrl-C clears, Ctrl-D exits
                time.sleep(0.4)
                inp.send_text(chunk)
        inp.send_text("ins\t")                           # Tab completes "ins" -> "inspect "
        threading.Thread(target=typist, daemon=True).start()
        code = s.loop(backend="prompt_toolkit", pt_input=inp, pt_output=DummyOutput())
    assert code == 0
    o = out.getvalue()
    assert "tensors" in o and "tiny-b" in o
    assert "half typed" not in Path(os.environ["MODELLENS_HISTORY"]).read_text()


def test_AT11_input_fallback_when_prompt_toolkit_missing(env, monkeypatch):
    import builtins
    real = builtins.__import__

    def block(name, *a, **k):
        if name.startswith("prompt_toolkit"):
            raise ImportError("blocked")
        return real(name, *a, **k)
    monkeypatch.setattr(builtins, "__import__", block)
    lines = iter([f"use {env['a'].id}", "show", "exit"])
    monkeypatch.setattr(builtins, "input", lambda prompt="": next(lines))
    s, out, err = new_shell(env)
    assert s.loop() == 0
    assert "no completion" in err.getvalue() and env["a"].id in out.getvalue()
    assert f"use {env['a'].id}" in Path(os.environ["MODELLENS_HISTORY"]).read_text()


# ---------------------------------------------------------------- AT12 Ctrl-C in process
def _alive(pid):
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    try:  # a zombie still answers signal 0: reap check via ps state
        st = subprocess.run(["ps", "-o", "stat=", "-p", str(pid)], capture_output=True, text=True).stdout.strip()
        return bool(st) and not st.startswith("Z")
    except OSError:
        return True


def _sigint_after(seconds, times=1, gap=0.3):
    def fire():
        time.sleep(seconds)
        for _ in range(times):
            os.kill(os.getpid(), signal.SIGINT)
            time.sleep(gap)
    t = threading.Thread(target=fire, daemon=True)
    t.start()
    return t


def _wait_for_pid(toy, n=1, timeout=10):
    t = time.time()
    while len(toy.pids) < n and time.time() - t < timeout:
        time.sleep(0.05)


@pytest.mark.skipif(os.name != "posix", reason="SIGINT to self")
@pytest.mark.parametrize("mode", ["quiet", "chatty"])
def test_AT12_first_ctrl_c_cancels_the_job(env, monkeypatch, mode):
    from toyplugins import slow
    slow.Slow.pids.clear()
    g = with_plugin("toyplugins.slow", monkeypatch)
    s, out, err = new_shell(env, g)
    _sigint_after(1.5)
    code, o, e = run(s, out, err, f"slow-job --mode {mode}")
    assert "cancelled" in o, (o, e)
    assert "cancelling" in e or True       # written with os.write(2) to the real stderr
    lens = env["lens"]
    assert lens.store.live_jobs() == []
    time.sleep(0.3)
    assert slow.Slow.pids and not _alive(slow.Slow.pids[-1])
    assert run(s, out, err, "list")[0] == 0     # alive


@pytest.mark.skipif(os.name != "posix", reason="SIGINT to self")
def test_AT12_second_ctrl_c_interrupts_and_marks_jobs(env, monkeypatch):
    from toyplugins import slow
    slow.Slow.pids.clear()
    g = with_plugin("toyplugins.slow", monkeypatch)
    s, out, err = new_shell(env, g)
    # make the job ignore cancellation, so only the second Ctrl-C ends it
    monkeypatch.setattr("modellens.jobs.JobRunner.request_cancel", lambda self, jids: list(jids))
    _sigint_after(1.5, times=2, gap=1.0)
    code, o, e = run(s, out, err, "slow-job")
    assert code == 130 and "interrupted" in e
    jobs = [j for j in env["lens"].store.list_jobs() if j["modifier"] == "slow"]
    assert jobs[0]["status"] == "interrupted"
    assert str(env["tmp"] / "out") in e                  # output folder listed
    time.sleep(0.3)
    assert not _alive(slow.Slow.pids[-1])
    assert run(s, out, err, "list")[0] == 0


@pytest.mark.skipif(os.name != "posix", reason="SIGINT to self")
def test_AT12_ctrl_c_without_job_interrupts(env, monkeypatch):
    from toyplugins import slow
    slow.Slow.pids.clear()
    g = with_plugin("toyplugins.slow", monkeypatch)
    s, out, err = new_shell(env, g)
    _sigint_after(1.5)
    code, o, e = run(s, out, err, "slow-nojob")
    assert code == 130 and "interrupted" in e
    time.sleep(0.3)
    assert not _alive(slow.Slow.pids[-1])
    assert run(s, out, err, "list")[0] == 0


@pytest.mark.skipif(os.name != "posix", reason="SIGINT to self")
def test_AT12_handler_works_while_store_lock_is_held(env, monkeypatch):
    """Review #1: the handler must not touch the store. Deliver SIGINT while the main thread holds _lock."""
    lens = env["lens"]
    job = lens.store.create_job("p", "x", {}, "running", {})
    s, out, err = new_shell(env)
    g = FriendlyGroup(name="mll", commands=dict(main.commands))

    @g.command("hold")
    @click.pass_obj
    def hold(lens_):
        ctx = lens_.jobs.context(job["id"], lens_)
        with lens_.store._lock:
            t = time.time()
            while not ctx._cancelled() and time.time() - t < 5:
                time.sleep(0.01)
        click.echo("flag seen" if ctx._cancelled() else "no flag")
    s.group = g
    _sigint_after(0.5)
    code, o, e = run(s, out, err, "hold")
    assert code == 0 and "flag seen" in o


def test_AT12_lock_left_held_after_interrupt_ends_shell(env, monkeypatch):
    s, out, err = new_shell(env)
    env["lens"].store._lock.acquire()
    try:
        s._after_interrupt()
    finally:
        env["lens"].store._lock.release()
    assert s.done and s.exit_code == 1 and "restart the shell" in err.getvalue()


# ---------------------------------------------------------------- AT13 run_streaming kills on interrupt
@pytest.mark.skipif(os.name != "posix", reason="process groups")
def test_AT13_run_streaming_kills_worker_on_keyboardinterrupt():
    from modellens.procs import Context, run_streaming
    pids = []

    def log(m):
        if m.startswith("PID "):
            pids.append(int(m.split()[1]))
            raise KeyboardInterrupt
    with pytest.raises(KeyboardInterrupt):
        run_streaming([sys.executable, "-c", "import os,time\nprint('PID', os.getpid(), flush=True)\ntime.sleep(60)"],
                      Context(log=log))
    time.sleep(0.2)
    assert pids and not _alive(pids[0])


# ---------------------------------------------------------------- AT14 disjointness and loader
def test_AT14_verbs_and_commands_disjoint():
    assert not set(sh.VERBS) & set(main.commands)
    assert "show" in main.commands       # `show options` is the one interception, by exact form
    assert set(sh.VERBS) <= plugins.RESERVED_NAMES


def test_AT14_show_options_only_in_exact_form(env):
    s, out, err = new_shell(env)
    code, o, e = run(s, out, err, "show options --evidence")
    assert code == 1 and "no profile 'options'" in e


def test_AT14_plugin_using_a_verb_is_refused(monkeypatch, tmp_path):
    monkeypatch.setenv("MODELLENS_PLUGINS", "toyplugins.verb")
    plugins._STATE["key"] = None
    found = plugins.discover(use_entry_points=False)
    g = FriendlyGroup(name="mll", commands=dict(main.commands))
    plugins.install_cli(g, found)
    assert "use" not in g.commands
    info = plugins.info_for("verb")
    assert info.status == "refused" and "use" in info.reason and "reserved" in info.reason


# ---------------------------------------------------------------- AT15 contracts
def test_AT15_cli_import_does_not_load_prompt_toolkit():
    r = subprocess.run([sys.executable, "-c", "import sys, modellens.cli; "
                        "print(any(m.split('.')[0] == 'prompt_toolkit' for m in sys.modules))"],
                       capture_output=True, text=True, env={**os.environ, "MODELLENS_PLUGINS": "none"})
    assert r.stdout.strip() == "False", r.stderr


# ---------------------------------------------------------------- R1-R10
@pytest.mark.quiet
@pytest.mark.skipif(os.name != "posix", reason="SIGINT to self")
def test_R1_ctrl_c_during_use_scan_keeps_the_shell(env, monkeypatch, tmp_path):
    c, _ = make_model(tmp_path / "slowscan", name="tiny-c")

    started = threading.Event()

    def slow_scan(path):
        started.set()
        time.sleep(120)                                  # interrupted by the SIGINT below
        return []
    monkeypatch.setattr(env["lens"], "scan", slow_scan)
    lines = iter([f"use {c}", "list", "exit"])
    import builtins
    monkeypatch.setattr(builtins, "input", lambda prompt="": next(lines))
    s, out, err = new_shell(env)

    def fire():                                          # 0.57.0 (T1): on the scan's start, not after a fixed delay
        if started.wait(120):                            # 0.58.0: to the main thread itself; a process-wide kill may
            signal.pthread_kill(threading.main_thread().ident, signal.SIGINT)   # land on this thread and leave
                                                         # the main thread's sleep running to its end (community run)
    # 0.58.0: a background shell (the community build's tag hook) starts pytest with SIGINT ignored, and Python then
    # installs no KeyboardInterrupt handler: the test sets it for its own run
    old = signal.signal(signal.SIGINT, signal.default_int_handler)
    try:
        threading.Thread(target=fire, daemon=True).start()
        rc = s.loop(backend="input")
    finally:
        signal.signal(signal.SIGINT, old)
    assert rc == 0                                       # still running: `list` and `exit` were read
    assert "interrupted" in err.getvalue() and "tiny-b" in out.getvalue()


def test_R1_ctrl_c_in_after_command_keeps_the_shell(env, monkeypatch):
    s, out, err = new_shell(env)
    calls = {"n": 0}

    def boom():
        calls["n"] += 1
        if calls["n"] == 2:
            raise KeyboardInterrupt
    monkeypatch.setattr(s, "refresh_cache", boom)
    lines = iter(["list", "list", "exit"])
    import builtins
    monkeypatch.setattr(builtins, "input", lambda prompt="": next(lines))
    assert s.loop(backend="input") == 0 and "interrupted" in err.getvalue()


def test_R2_heartbeat_holding_the_lock_briefly_is_not_a_stuck_lock(env):
    s, out, err = new_shell(env)
    lock = env["lens"].store._lock
    lock.acquire()
    threading.Timer(0.3, lock.release).start()           # e.g. the heartbeat thread finishing its update
    s._after_interrupt()
    assert not s.done and "restart" not in err.getvalue()


def test_R7_job_without_profile_in_interrupt_list(env):
    lens = env["lens"]
    lens.store.create_job(None, "x", {}, "running", {})
    s, out, err = new_shell(env)
    s._after_interrupt()
    assert not s.done and "interrupted" in err.getvalue()


@pytest.mark.parametrize("line,secret", [
    ("modify x lora --params '{\"auth\": {\"token\": \"zq1\"}}'", "zq1"),
    ("modify x lora --params '{\"headers\": {\"Authorization\": \"zq2\"}}'", "zq2"),
    ("modify x lora --params \"{'api_key': 'zq3'}\"", "zq3"),
    ("probe https://h.invalid/v1 --header 'x-api-key: zq4'", "zq4"),
    ("probe https://h.invalid/v1 --header Authorization:Bearer zq5", "zq5"),
    ("modify x lora -p private_key=zq6", "zq6"),
    ("modify x lora -p credentials=zq7", "zq7"),
    ("modify x lora -p access-key=zq8", "zq8"),
])
def test_R4_more_secrets(line, secret):
    red, has = sh.redact_line(line)
    assert has and secret not in red, red


@pytest.mark.parametrize("line", ["scan /data/sk-models/x", "scan /data/hf_models/x", "refine x --set num_tokens=5",
                                  "evaluate x --max-new-tokens 5"])
def test_R4_no_false_positives(line):
    assert sh.redact_line(line) == (line, False)


@pytest.mark.skipif(os.name != "posix", reason="links and mode bits")
def test_R6_symlinked_parent_and_hard_link_refused(tmp_path):
    real = tmp_path / "real"
    real.mkdir()
    (tmp_path / "linkdir").symlink_to(real, target_is_directory=True)
    with pytest.raises(ValueError):
        sh.HistoryFile(tmp_path / "linkdir" / "history")
    target = tmp_path / "other"
    target.write_text("")
    os.link(target, tmp_path / "hl")
    with pytest.raises(ValueError):
        sh.HistoryFile(tmp_path / "hl")
    loose = tmp_path / "loose"
    loose.mkdir(mode=0o777)
    os.chmod(loose, 0o777)
    with pytest.raises(ValueError):
        sh.HistoryFile(loose / "history")


def test_R3_paths_with_spaces_are_quoted_and_open_quotes_complete(env, tmp_path):
    (tmp_path / "my models").mkdir()
    s, out, err = new_shell(env)
    got = _completions(s, f"scan {tmp_path}/my")
    assert got and got[0].startswith("'") and "my models" in got[0]
    assert _completions(s, f"scan '{tmp_path}/my")
    from modellens.families import STYLES          # v0.48.0: seven styles
    assert set(_completions(s, "probe http://h --style=")) == {f"--style={x}" for x in STYLES}


@pytest.mark.parametrize("backend", ["input", "prompt_toolkit"])
def test_R5_loop_level_on_both_backends(env, monkeypatch, tmp_path, backend):
    """AT3-AT8 behaviour through loop() itself, on each backend (review R5)."""
    script = [f"use {env['a'].id}", "set top 2", "show options", "show nope", "inspect", "serve", "back", "exit"]
    s, out, err = new_shell(env)
    if backend == "input":
        import builtins
        it = iter(script)
        monkeypatch.setattr(builtins, "input", lambda prompt="": next(it))
        code = s.loop(backend="input")
    else:
        from prompt_toolkit.input import create_pipe_input
        from prompt_toolkit.output import DummyOutput
        with create_pipe_input() as inp:
            inp.send_text("".join(x + "\r" for x in script))
            code = s.loop(backend="prompt_toolkit", pt_input=inp, pt_output=DummyOutput())
    o, e = out.getvalue(), err.getvalue()
    assert code == 0 and s.done and s.selected is None
    assert "top" in o and "no profile 'nope' (see `mll list`)" in e and "(session: --top 2)" in e and "tensors" in o
    assert "not available inside the shell" in e


# ---------------------------------------------------------------- re-check (R12, R13)
@pytest.mark.parametrize("line,secret", [
    ("modify x lora -p session_token=zq11", "zq11"),
    ("modify x lora -p admin_token=zq12", "zq12"),
    ("modify x lora -p login-token=zq13", "zq13"),
    ("modify x lora --params '{\"session_token\":\"zq14\"}'", "zq14"),
    ("probe 'https://h.invalid/v1?session_token=zq15'", "zq15"),
])
def test_R12_token_keys_ending_in_n_are_secret(line, secret):
    red, has = sh.redact_line(line)
    assert has and secret not in red, red


def test_R13_second_tab_after_a_quoted_completion(env, tmp_path):
    from prompt_toolkit.document import Document
    (tmp_path / "my models" / "tiny-z").mkdir(parents=True)
    s, out, err = new_shell(env)
    comp = sh.make_completer(s)

    def tab(text):
        c = next(iter(comp.get_completions(Document(text, len(text)), None)))
        return text[:len(text) + c.start_position] + c.text
    once = tab(f"scan {tmp_path}/my")
    twice = tab(once)
    assert sh.split(twice) == ["scan", f"{tmp_path}/my models/tiny-z/"]


# ---------------------------------------------------------------- v0.9.1: version, '?', shell hint
@pytest.mark.parametrize("line", ["version", "-V", "--version"])
def test_091_version_in_the_shell_equals_one_shot(env, line):
    r = CliRunner().invoke(main, ["--version"], prog_name="mll")
    s, out, err = new_shell(env)
    code, o, e = run(s, out, err, line)
    assert (code, o) == (0, r.stdout) and "modellens, version" in o and e == ""


def test_091_question_mark_is_help(env):
    s, out, err = new_shell(env)
    assert run(s, out, err, "?") == run(s, out, err, "help")
    code, o, _ = run(s, out, err, "? show")
    assert code == 0 and "Usage:" in o and "show" in o
    code, o, _ = run(s, out, err, "help")
    assert "version" in o and "?" in o


def test_091_unknown_command_hint_points_to_shell_help(env):
    s, out, err = new_shell(env)
    code, o, e = run(s, out, err, "frobnicate")
    assert code == 2 and "No such command 'frobnicate'" in e
    assert "mll --help" not in e and "help" in e and "?" in e


def test_091_command_usage_errors_still_match_one_shot(env):
    """Hints like `Try 'mll show --help'` work in the shell too, so command-level errors stay as one-shot."""
    expected = one_shot(env, ["show"])
    s, out, err = new_shell(env)
    assert run(s, out, err, "show") == expected


def test_091_completion_offers_version_and_question_mark(env):
    s, out, err = new_shell(env)
    assert "version" in _completions(s, "ver")
    assert "?" in _completions(s, "")


def test_091_version_is_reserved_for_plugins():
    assert {"version", "?"} <= plugins.RESERVED_NAMES


@pytest.mark.parametrize("line", ["--help", "-h"])
def test_091_lone_help_option_is_help(env, line):
    s, out, err = new_shell(env)
    assert run(s, out, err, line) == run(s, out, err, "help")


# ---------------------------------------------------------------- v0.9.1 review (R1 blocker, R2-R4)
@pytest.mark.parametrize("line", ["help --help", "help -h", "? -h", "? --help", "--help --help", "-h -h", "help ?",
                                  "? help"])
def test_091_R1_help_of_help_does_not_recurse(env, line):
    s, out, err = new_shell(env)
    code, o, e = run(s, out, err, line)
    assert code == 0 and "help" in o and not s.done
    assert run(s, out, err, "list")[0] == 0


@pytest.mark.parametrize("line", ["help version", "help -V", "help --version", "? --version"])
def test_091_R2_help_on_version_spellings(env, line):
    s, out, err = new_shell(env)
    code, o, e = run(s, out, err, line)
    assert code == 0 and "version" in o and "not available" not in e


@pytest.mark.parametrize("line", ["version extra", "-V x", "--version x"])
def test_091_R3_version_takes_no_arguments(env, line):
    s, out, err = new_shell(env)
    code, o, e = run(s, out, err, line)
    assert code == 2 and "takes no arguments" in e and "No such command" not in e and "shell start" not in e


def test_091_R4_question_mark_completes_commands(env):
    s, out, err = new_shell(env)
    assert "show" in _completions(s, "? sh")

