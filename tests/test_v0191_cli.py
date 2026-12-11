# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""v0.19.1: the CLI explains itself (+ revision 1): MODEL_ID naming, unique ID prefixes, help grouped
by core and plugin, the session-wide progress level, a clearer `mll doctor`."""
from __future__ import annotations

import io
import os
import stat
import sys

import click
import pytest
from click.testing import CliRunner

from modellens import cli, deps, plugins, shell as sh
from modellens.detectors import endpoint as ep
from modellens.service import ModelLens, NotFound
from modellens.testing import FakeAPI, make_model

URL = "http://127.0.0.1:1/v1"
M = "gpt-4o-2024-08-06"
IDS = ("abcd00000001", "abcd00000002", "ef0123456789")


@pytest.fixture
def cat(tmp_path, monkeypatch):
    """A catalog with three file profiles: two share the prefix `abcd`, one is alone under `ef01`."""
    monkeypatch.setenv("MODELLENS_HISTORY", "")
    monkeypatch.delenv("MODELLENS_PROGRESS_LEVEL", raising=False)
    monkeypatch.chdir(tmp_path)
    lens = ModelLens(tmp_path / "t.db", tmp_path / "out")
    for i, pid in enumerate(IDS):
        path, _ = make_model(tmp_path / "models", name=f"tiny-{i}")
        p = lens.scan(str(path))[0]
        lens.store.delete(p.id) if hasattr(lens.store, "delete") else lens.store.execute(
            "DELETE FROM profiles WHERE id=?", (p.id,))
        lens.store.save(p.model_copy(update={"id": pid}))
    yield {"lens": lens, "db": tmp_path / "t.db", "tmp": tmp_path}
    lens.close()


def mll(cat, *args, env=None):
    return CliRunner().invoke(cli.main, ["--db", str(cat["db"]), *args], prog_name="mll", env=env or {})


def shell(cat, group=None):
    return sh.Shell(cat["lens"], group=group or cli.main, out=io.StringIO(), err=io.StringIO())


# ---------------------------------------------------------------- 1: the argument is named MODEL_ID
@pytest.mark.parametrize("cmd,usage", [
    (["show"], "mll show [OPTIONS] MODEL_ID"), (["refine"], "mll refine [OPTIONS] MODEL_ID"),
    (["drift"], "mll drift [OPTIONS] [MODEL_ID]"), (["evaluate"], "mll evaluate [OPTIONS] MODEL_ID"),
    (["inspect"], "mll inspect [OPTIONS] MODEL_ID|PATH"),
    (["diff"], "mll diff [OPTIONS] MODEL_ID|PATH [MODEL_ID|PATH]")])
def test_1_usage_names_the_model_id_and_explains_it(cmd, usage, monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)       # v0.33.1: the group callback opens ./modellens.db before --help: never the checkout's
    r = CliRunner().invoke(cli.main, [*cmd, "--help"], prog_name="mll", terminal_width=200)
    assert r.exit_code == 0 and usage in r.stdout, r.stdout
    flat = " ".join(r.stdout.split())
    assert "MODEL_ID is the 12-character profile ID shown by `mll list`, `scan` or `probe`" in flat
    assert "in the shell, `use <id>` fills it" in flat and "at least 4" in flat


def test_1_no_usage_line_says_pid_and_parameter_names_are_kept():
    def walk(group, path=()):
        for name, c in group.commands.items():
            yield (*path, name), c
            if isinstance(c, click.Group):
                yield from walk(c, (*path, name))
    for path, c in walk(cli.main):
        usage = c.get_usage(click.Context(c, info_name=" ".join(path)))
        assert "PID" not in usage.replace("PACK_ID", ""), usage
    for name, row in sh.CORE_TABLE.items():
        if row.model_param:
            assert row.model_param in [p.name for p in cli.main.commands[name].params], name


def test_1_shell_question_mark_show(cat):
    s = shell(cat)
    assert s.execute("? show") == 0
    assert "Usage: mll show [OPTIONS] MODEL_ID" in s.out.getvalue() and "PID" not in s.out.getvalue()


# ---------------------------------------------------------------- 2: unique prefix
def test_2_exact_and_unique_prefix_and_too_short(cat):
    assert mll(cat, "show", IDS[2]).exit_code == 0
    r = mll(cat, "show", "ef01")
    assert r.exit_code == 0 and f"[{IDS[2]}]" in r.stdout
    assert f"[{IDS[2]}]" in mll(cat, "show", "  EF012 ").stdout          # case and surrounding whitespace
    r = mll(cat, "show", "ef0")
    assert r.exit_code == 1 and r.stderr.strip() == "Error: no profile 'ef0' (see `mll list`)"


def test_2_ambiguous_lists_at_most_five_with_names(cat):
    r = mll(cat, "show", "abcd")
    assert r.exit_code == 1
    lines = r.stderr.strip().splitlines()
    assert lines[0] == "Error: ambiguous model ID 'abcd': matches 2 profiles"
    assert sorted(ln.split()[0] for ln in lines[1:]) == list(IDS[:2]) and "tiny-" in lines[1]
    p = cat["lens"].get(IDS[0])
    for i in range(3, 9):
        cat["lens"].store.save(p.model_copy(update={"id": f"abcd0000000{i}"}))
    lines = mll(cat, "show", "abcd").stderr.strip().splitlines()
    assert "matches 8 profiles" in lines[0] and len(lines) == 6 and "Traceback" not in "".join(lines)


def test_2_no_match_is_one_line(cat):
    for arg in ("nope", "dead", "abcd0000000112", "ghij"):
        r = mll(cat, "show", arg)
        assert r.exit_code == 1 and r.stderr.strip() == f"Error: no profile '{arg}' (see `mll list`)"
    r = mll(cat, "inspect", "dead")
    assert r.exit_code == 1 and r.stderr.strip() == "Error: no profile or path 'dead' (see `mll list`)"


def test_2_short_or_non_hex_never_queries_the_catalog(cat, monkeypatch):
    def boom(*a, **k):
        raise AssertionError("the catalog was queried")
    monkeypatch.setattr(type(cat["lens"].store), "ids_with_prefix", boom)
    for arg in ("abc", "abcx", "a" * 13, "", "../x", "ab cd"):
        with pytest.raises(click.ClickException):
            cli.resolve_model_id(cat["lens"], arg)
        with pytest.raises(click.ClickException):
            cli.resolve_model_id(cat["lens"], arg, path_ok=True)


def test_2_path_wins_over_prefix(cat):
    (cat["tmp"] / "ef01").mkdir()                               # `ef01` is a folder here and a unique prefix
    assert cli.resolve_model_id(cat["lens"], "ef01", path_ok=True) == "ef01"
    assert cli.resolve_model_id(cat["lens"], "./ef01", path_ok=True) == "./ef01"
    assert cli.resolve_model_id(cat["lens"], "ef01") == IDS[2]  # an ID-only argument never takes a path
    assert cli.resolve_model_id(cat["lens"], "https://x/v1", url_ok=True) == "https://x/v1"


def test_2_empty_catalog_and_single_profile(tmp_path):
    lens = ModelLens(tmp_path / "e.db", tmp_path / "o")
    with pytest.raises(click.ClickException, match="no profile 'abcd'"):
        cli.resolve_model_id(lens, "abcd")
    path, _ = make_model(tmp_path / "m", name="one")
    p = lens.scan(str(path))[0]
    assert cli.resolve_model_id(lens, p.id[:4]) == p.id
    lens.close()


def test_2_writing_commands_take_a_prefix(cat):
    r = mll(cat, "inspect", "ef01", "--no-spectral")
    assert r.exit_code == 0 and "tensors" in r.stdout
    r = mll(cat, "refine", "ef01")
    assert r.exit_code == 0 and f"[{IDS[2]}]" in r.stdout
    r = mll(cat, "diff", "ef01", "abcd00000001")
    assert r.exit_code == 0, r.stderr
    r = mll(cat, "diff", "ef01", "abcd")                        # A unique, B ambiguous: nothing is read
    assert r.exit_code == 1 and "ambiguous model ID 'abcd'" in r.stderr
    r = mll(cat, "evaluate", "abcd")
    assert r.exit_code == 1 and "ambiguous model ID 'abcd'" in r.stderr


def test_2_drift_resolves_first_and_keeps_its_exit_codes(cat, monkeypatch):
    api = FakeAPI(served=M)
    monkeypatch.setattr(ep, "requests_transport", api)
    monkeypatch.delenv("MODELLENS_API_KEY", raising=False)
    p, _ = cat["lens"].probe(URL, M, transport=api, guardrails=False)
    cat["lens"].store.execute("DELETE FROM profiles WHERE id=?", (p.id,))
    for pid in ("1234aaaaaaaa", "1234bbbbbbbb", "5678cccccccc"):
        cat["lens"].store.save(p.model_copy(update={"id": pid}))
    sent = len(api.log)
    r = mll(cat, "drift", "1234")
    assert r.exit_code == 1 and "ambiguous model ID '1234': matches 2 profiles" in r.stderr and len(api.log) == sent
    r = mll(cat, "drift", "nope")
    assert r.exit_code == 1 and "no profile 'nope'" in r.stderr and len(api.log) == sent
    r = mll(cat, "drift", "5678", "--history")
    assert r.exit_code == 0 and "drift history of 5678cccccccc" in r.stdout and len(api.log) == sent
    r = mll(cat, "drift", "5678")
    assert r.exit_code == 0 and "drift check of 5678cccccccc" in r.stdout and len(api.log) > sent


def test_2_library_rest_and_store_stay_exact(cat, monkeypatch):
    from starlette.testclient import TestClient
    from modellens.api import create_app
    with pytest.raises(NotFound):
        cat["lens"].get("ef01")
    assert cat["lens"].store.get("ef01") is None
    monkeypatch.delenv("MODELLENS_TOKEN", raising=False)
    c = TestClient(create_app(cat["lens"]))
    assert c.get(f"/models/{IDS[2]}").status_code == 200 and c.get("/models/ef01").status_code == 404


def test_2_shell_use_prefix_stores_the_full_id(cat):
    s = shell(cat)
    assert s.execute("use ef01") == 0 and s.selected == IDS[2]
    assert s.execute("use abcd") == 1 and s.selected == IDS[2]
    assert "ambiguous model ID 'abcd': matches 2 profiles" in s.err.getvalue()
    assert s.execute("use dead") == 1 and "no model, name or path `dead`" in s.err.getvalue()
    assert s.execute("show ef0123") == 0 and f"[{IDS[2]}]" in s.out.getvalue()


# ---------------------------------------------------------------- 3: help grouped by core and plugin
def _group(spec, monkeypatch):
    monkeypatch.setenv("MODELLENS_PLUGINS", spec)
    plugins._STATE["key"] = None
    return cli.build_group(plugins.discover(use_entry_points=False))


def _headings(text):
    return [ln[:-1] for ln in text.splitlines() if ln and not ln.startswith(" ") and ln.endswith(":")
            and not ln.startswith("Usage")]


def test_3_core_only_with_plugins_off():
    r = CliRunner().invoke(cli.main, ["--help"], prog_name="mll")
    assert _headings(r.stdout) == ["Options", "Core"]
    listed = [ln.split()[0] for ln in r.stdout.split("Core:")[1].strip().splitlines()]
    assert sorted(listed) == sorted(n for n, c in cli.main.commands.items() if not c.hidden)   # v0.60.0: `key` alias


def test_3_one_group_per_loaded_plugin_with_name_and_version(monkeypatch):
    g = _group("toyplugins.good,toyplugins.slow", monkeypatch)
    out = CliRunner().invoke(g, ["--help"], prog_name="mll").stdout
    assert _headings(out) == ["Options", "Core", "toy 9.9.9", "slow 0.0.1"]
    assert "toy-hello" in out.split("toy 9.9.9:")[1].split("slow 0.0.1:")[0]
    assert "toy-hello" not in out.split("Core:")[1].split("toy 9.9.9:")[0]
    groups = cli.command_groups(g)
    assert [h for h, _ in groups] == ["Core", "toy 9.9.9", "slow 0.0.1"]
    assert sum(len(rows) for _, rows in groups) == len([c for c in g.commands.values() if not c.hidden])


def test_3_a_plugin_refused_at_setup_has_no_group(monkeypatch, tmp_path):
    g = _group("toyplugins.bad:setup_fails,toyplugins.good", monkeypatch)
    lens = ModelLens(tmp_path / "t.db", tmp_path / "o")         # setup runs: setupfails is refused
    out = CliRunner().invoke(g, ["--help"], prog_name="mll", obj=lens).stdout
    assert "setupfails" not in out and "toy 9.9.9:" in out
    assert any(i["name"] == "setupfails" and i["status"] == "refused" for i in plugins.report())
    lens.close()


def test_3_heading_without_version_and_escaped_texts(monkeypatch):
    g = _group("toyplugins.good", monkeypatch)
    info = plugins.info_for("toy")
    monkeypatch.setattr(info, "version", "")
    monkeypatch.setattr(info, "dist", "evil\x1b[31m")
    g.commands["toy-hello"].help = "[evil\x1b[31m] Say \x07 hello."
    out = CliRunner().invoke(g, ["--help"], prog_name="mll").stdout
    assert "\x1b" not in out and "\x07" not in out
    heads = _headings(out)
    assert len(heads) == 3 and heads[2].startswith("evil") and not heads[2].endswith(" ")


def test_3_listing_drops_the_plugin_prefix_under_its_heading(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)       # v0.33.1: `toy-hello --help` runs the group callback (./modellens.db)
    g = _group("toyplugins.good", monkeypatch)
    g.commands["toy-hello"].help = "[toy] Say hello from the toy plugin."
    out = CliRunner().invoke(g, ["--help"], prog_name="mll").stdout
    row = next(ln for ln in out.splitlines() if ln.strip().startswith("toy-hello"))
    assert "[toy]" not in row and "Say hello" in row
    assert "[toy] Say hello" in CliRunner().invoke(g, ["toy-hello", "--help"], prog_name="mll").stdout


def test_3_shell_help_has_the_same_groups_then_shell(cat, monkeypatch):
    s = shell(cat)
    assert s.execute("help") == 0
    assert _headings(s.out.getvalue()) == ["Core", "Shell"]
    g = _group("toyplugins.good", monkeypatch)
    s = shell(cat, g)
    assert s.execute("help") == 0
    o = s.out.getvalue()
    assert _headings(o) == ["Core", "toy 9.9.9", "Shell"]
    assert "toy-hello" in o.split("toy 9.9.9:")[1].split("Shell:")[0] and "[plugin toy]" not in o
    assert "(uses the selected model)" in o and "set progress" in o


def test_3_core_name_collision_is_still_refused(monkeypatch):
    g = _group("toyplugins.bad:steals_scan", monkeypatch)
    out = CliRunner().invoke(g, ["--help"], prog_name="mll").stdout
    assert _headings(out) == ["Options", "Core"] and "stealscan-ok" not in out


# ---------------------------------------------------------------- 4: session-wide progress level
def _probe(tmp_path, monkeypatch, args=(), env=None, tty=False):
    monkeypatch.setattr(ep, "requests_transport", FakeAPI(served=M))
    monkeypatch.setattr(cli, "_stderr_is_terminal", lambda: tty)
    monkeypatch.delenv("MODELLENS_API_KEY", raising=False)
    return CliRunner().invoke(cli.main, ["--db", str(tmp_path / "p.db"), "probe", URL, "--model", M, "--no-guardrails",
                                         *args], env=env or {})


def _level(stderr: str) -> str:
    if "  GET /models 200" in stderr:
        return "verbose"
    return "normal" if "probe: done" in stderr else "quiet"


def test_4_environment_level_and_precedence_of_flags(tmp_path, monkeypatch):
    monkeypatch.delenv("MODELLENS_PROGRESS_LEVEL", raising=False)
    assert _level(_probe(tmp_path, monkeypatch).stderr) == "quiet"                    # pipe default, as 0.19.0
    assert _probe(tmp_path, monkeypatch).stderr == ""
    assert _level(_probe(tmp_path, monkeypatch, tty=True).stderr) == "normal"
    for value in ("verbose", "normal", "quiet"):
        r = _probe(tmp_path, monkeypatch, env={"MODELLENS_PROGRESS_LEVEL": value}, tty=value == "quiet")
        assert r.exit_code == 0 and _level(r.stderr) == value
    env = {"MODELLENS_PROGRESS_LEVEL": "verbose"}
    assert _level(_probe(tmp_path, monkeypatch, ["-q"], env=env).stderr) == "quiet"
    assert _level(_probe(tmp_path, monkeypatch, ["-v"], env={"MODELLENS_PROGRESS_LEVEL": "quiet"}).stderr) == "verbose"
    assert _level(_probe(tmp_path, monkeypatch, env={"MODELLENS_PROGRESS_LEVEL": ""}).stderr) == "quiet"
    assert _probe(tmp_path, monkeypatch, ["-q", "-v"], env=env).exit_code == 2


def test_4_invalid_environment_value_refuses_before_any_request(tmp_path, monkeypatch):
    api = FakeAPI(served=M)
    monkeypatch.setattr(ep, "requests_transport", api)
    r = CliRunner().invoke(cli.main, ["--db", str(tmp_path / "p.db"), "probe", URL, "--model", M],
                           env={"MODELLENS_PROGRESS_LEVEL": "loud"})
    assert r.exit_code == 2 and "MODELLENS_PROGRESS_LEVEL" in r.stderr and api.log == []
    assert "verbose, normal, quiet" in r.stderr and "loud" in r.stderr
    r = CliRunner().invoke(cli.main, ["--db", str(tmp_path / "p.db"), "list"], env={"MODELLENS_PROGRESS_LEVEL": "loud"})
    assert r.exit_code == 0                                     # commands without progress never read it


def test_4_shell_setting(cat, monkeypatch):
    monkeypatch.setattr(ep, "requests_transport", FakeAPI(served=M))
    monkeypatch.setattr(cli, "_stderr_is_terminal", lambda: False)
    monkeypatch.delenv("MODELLENS_API_KEY", raising=False)
    line = f"probe {URL} --model {M} --no-guardrails"
    s = shell(cat)

    def run(text):
        s.err.seek(0), s.err.truncate(), s.out.seek(0), s.out.truncate()
        return s.execute(text), s.out.getvalue(), s.err.getvalue()
    assert _level(run(line)[2]) == "quiet"
    code, o, _ = run("set progress verbose")
    assert code == 0 and "progress => verbose" in o
    code, _, e = run(line)
    assert code == 0 and _level(e) == "verbose" and "(session:" not in e
    assert _level(run(line + " -q")[2]) == "quiet"              # the line wins over the setting
    code, o, _ = run("show options")
    row = next(ln for ln in o.splitlines() if ln.strip().startswith("progress"))
    assert "verbose" in row and all(c in row for c in ("probe", "drift"))
    assert "refine" not in row                                  # refine sends nothing since 2026-11-29: no progress
    assert "evaluate" not in row and "show" not in row.split("applies to:")[1]
    monkeypatch.setenv("MODELLENS_PROGRESS_LEVEL", "verbose")
    run("set progress quiet")
    assert _level(run(line)[2]) == "quiet"                      # the setting wins over the environment
    run("unset progress")
    assert _level(run(line)[2]) == "verbose"                    # back to the environment
    monkeypatch.delenv("MODELLENS_PROGRESS_LEVEL")
    assert _level(run(line)[2]) == "quiet"
    assert cli.PROGRESS_SETTING.get() is None                   # nothing leaks out of the shell's command


@pytest.mark.parametrize("line", ["set progress", "set progress loud", "set progress verbose quiet", "set progress ''"])
def test_4_shell_setting_refuses_bad_values(cat, line):
    s = shell(cat)
    assert s.execute(line) == 2 and "progress" not in s.options
    assert "verbose, normal, quiet" in s.err.getvalue()


def test_4_progress_completes_and_is_listed_in_help(cat):
    s = shell(cat)
    assert ("progress", -2) in sh.completions(s, "set pr")
    assert [x for x, _ in sh.completions(s, "set progress v")] == ["verbose"]
    assert "progress" in sh.VERB_HELP["set <key> <value>"]


# ---------------------------------------------------------------- 5: doctor
def _doctor(cat, env=None, monkeypatch=None):
    r = mll(cat, "doctor", env=env)
    assert r.exit_code == 0, r.output
    return r.stdout


def test_5_dependencies_header_versions_and_descriptions(cat, monkeypatch):
    monkeypatch.delenv("MODELLENS_PYTHON", raising=False)
    out = _doctor(cat)
    lines = out.splitlines()
    assert lines[0] == "Dependencies:" and "Plugins:" in lines
    assert lines.index("Dependencies:") < lines.index("Plugins:")
    from importlib.metadata import version
    row = next(ln for ln in lines if ln.split()[:2] == ["yes", "numpy"])
    assert version("numpy") in row
    assert set(deps.DESCRIPTIONS) == set(deps.report())
    for name, d in deps.DESCRIPTIONS.items():
        assert d["what"] and d["needed_for"], name
        assert d["what"].split(":")[0] in " ".join(out.split()), name
    row = next(ln for ln in lines if "worker_python" in ln)
    assert row.split()[0] == "yes" and sys.executable in out and "the current interpreter" in " ".join(out.split())
    assert all(len(ln) <= 80 or sys.executable in ln for ln in lines), [ln for ln in lines if len(ln) > 80]


def test_5_missing_optional_dependency_says_what_stops_and_how_to_add(cat, monkeypatch):
    real = deps.has
    monkeypatch.setattr(deps, "has", lambda *m: False if set(m) & {"torch", "transformers"} else real(*m))
    monkeypatch.delenv("MODELLENS_PYTHON", raising=False)
    out = _doctor(cat)
    flat = " ".join(out.split())
    assert any(ln.split()[:2] == ["no", "torch"] for ln in out.splitlines())
    assert "uv sync --extra train" in flat and "MODELLENS_PYTHON" in flat
    assert "pip install" not in flat and "brew" not in flat
    d = {x["name"]: x for x in deps.details()}
    assert d["torch"]["ok"] is False and d["torch"]["missing"] and d["torch"]["version"] is None
    assert d["numpy"]["ok"] is True and d["numpy"]["missing"] is None


def _fake_python(tmp_path, body, mode=0o755):
    f = tmp_path / "fakepy"
    f.write_text(f"#!/bin/sh\n{body}\n")
    f.chmod(mode)
    return str(f)


def test_5_worker_python_is_yes_only_when_it_runs(cat, tmp_path, monkeypatch):
    cases = {"/nonexistent/python": "not found", str(tmp_path): "a directory",
             _fake_python(tmp_path, "exit 0", stat.S_IRUSR | stat.S_IWUSR): "not executable"}
    for path, reason in cases.items():
        monkeypatch.setenv("MODELLENS_PYTHON", path)
        assert deps.report()["worker_python"] == path          # the REST value is unchanged
        d = {x["name"]: x for x in deps.details()}["worker_python"]
        assert d["ok"] is False and reason in d["reason"] and d["source"] == "MODELLENS_PYTHON", (path, d)
        out = _doctor(cat)
        row = next(ln for ln in out.splitlines() if "worker_python" in ln)
        assert row.split()[0] == "no" and reason in " ".join(out.split()) and "MODELLENS_PYTHON" in out
    monkeypatch.setenv("MODELLENS_PYTHON", _fake_python(tmp_path, "exit 3"))
    d = {x["name"]: x for x in deps.details()}["worker_python"]
    assert d["ok"] is False and "exit status 3" in d["reason"]
    monkeypatch.setenv("MODELLENS_PYTHON", sys.executable)
    d = {x["name"]: x for x in deps.details()}["worker_python"]
    assert d["ok"] is True and d["reason"] is None and d["source"] == "MODELLENS_PYTHON"
    monkeypatch.delenv("MODELLENS_PYTHON")
    d = {x["name"]: x for x in deps.details()}["worker_python"]
    assert d["ok"] is True and d["source"] == "the current interpreter"


def test_5_worker_python_that_hangs_times_out(tmp_path, monkeypatch):
    monkeypatch.setenv("MODELLENS_PYTHON", _fake_python(tmp_path, "exec sleep 30"))
    ok, reason, _ = deps.check_python(deps.python(), timeout=0.3)
    assert ok is False and "timed out" in reason


def test_5_worker_in_another_interpreter_reports_its_own_torch(tmp_path, monkeypatch):
    fake = _fake_python(tmp_path, """echo '{"torch": true, "transformers": false}'""")
    monkeypatch.setenv("MODELLENS_PYTHON", fake)
    real = deps.has
    monkeypatch.setattr(deps, "has", lambda *m: False if set(m) & {"torch", "transformers"} else real(*m))
    d = {x["name"]: x for x in deps.details()}
    assert d["worker_python"]["ok"] is True and d["worker_python"]["modules"] == {"torch": True, "transformers": False}
    assert "worker_python has it" in d["torch"]["missing"] and "worker_python has it" not in d["transformers"]["missing"]


def test_5_installed_but_broken_dependency_does_not_break_doctor(cat, tmp_path, monkeypatch):
    (tmp_path / "torch.py").write_text("raise RuntimeError('broken install')\n")
    monkeypatch.syspath_prepend(str(tmp_path))
    monkeypatch.delenv("MODELLENS_PYTHON", raising=False)
    d = {x["name"]: x for x in deps.details()}["torch"]
    assert d["ok"] is True and "torch" not in sys.modules     # found, never imported
    out = _doctor(cat)
    assert any(ln.split()[:2] == ["yes", "torch"] for ln in out.splitlines())


def test_5_control_characters_in_the_path_are_escaped(cat, monkeypatch):
    monkeypatch.setenv("MODELLENS_PYTHON", "/tmp/py\x1b[31mred\x07")
    out = _doctor(cat)
    assert "\x1b" not in out and "\x07" not in out and "/tmp/py" in out


def test_5_plugin_doctor_hook_that_raises_is_one_line(cat, monkeypatch):
    from toyplugins import good
    monkeypatch.setenv("MODELLENS_PLUGINS", "toyplugins.good")
    plugins._STATE["key"] = None
    monkeypatch.setattr(good.Toy, "doctor", lambda self: 1 / 0)
    out = _doctor(cat)
    assert "Dependencies:" in out and "loaded" in out and "error: division by zero" in out


def test_5_rest_doctor_keeps_its_keys_and_adds_details(cat, monkeypatch):
    from starlette.testclient import TestClient
    from modellens.api import create_app
    monkeypatch.delenv("MODELLENS_TOKEN", raising=False)
    monkeypatch.setenv("MODELLENS_PYTHON", "/opt/gpu/bin/python")
    d = TestClient(create_app(cat["lens"])).get("/doctor").json()
    assert {"version", "dependencies", "plugins", "plugins_note"} <= set(d)
    assert d["dependencies"] == {"numpy": True, "torch": deps.has("torch"), "transformers": deps.has("transformers"),
                                 "worker_python": "/opt/gpu/bin/python"}
    det = {x["name"]: x for x in d["dependency_details"]}
    assert list(det) == ["numpy", "torch", "transformers", "worker_python"]
    assert det["worker_python"]["ok"] is False and det["worker_python"]["reason"] == "not found"
    assert det["worker_python"]["path"] == "/opt/gpu/bin/python" and det["numpy"]["version"]
    for x in det.values():
        assert {"name", "ok", "version", "description", "reason", "source"} <= set(x)


# ---------------------------------------------------------------- F1-F3, F5, F6, F10
def test_F1_worker_in_another_venv_on_the_same_base_python(tmp_path, monkeypatch):
    """A venv's bin/python is a symlink to the base interpreter: it is still another environment."""
    link = tmp_path / "venv-python"
    link.symlink_to(os.path.realpath(sys.executable))
    monkeypatch.setenv("MODELLENS_PYTHON", str(link))
    real = deps.has
    monkeypatch.setattr(deps, "has", lambda *m: False if set(m) & {"torch", "transformers"} else real(*m))
    monkeypatch.setattr(deps, "check_python", lambda path, timeout=5.0: (True, None, {"torch": True,
                                                                                    "transformers": True}))
    d = {x["name"]: x for x in deps.details()}
    assert "worker_python has it" in d["torch"]["missing"] and "worker_python has it" in d["transformers"]["missing"]


def test_F2_F3_a_program_that_is_not_python_is_no(cat, tmp_path, monkeypatch):
    for body, reason in (("exit 0", "did not answer"), ("printf '\\377\\376 junk\\n'", "did not answer"),
                         ("echo '[1, 2]'", "did not answer")):
        monkeypatch.setenv("MODELLENS_PYTHON", _fake_python(tmp_path, body))
        ok, why, mods = deps.check_python(deps.python())
        assert ok is False and reason in why and mods == {}, (body, why)
        out = _doctor(cat)
        assert "Plugins:" in out and any(ln.split()[:2] == ["no", "worker_python"] for ln in out.splitlines())
    ok, why, _ = deps.check_python(sys.executable)
    assert ok is True and why is None


def test_F6_empty_modellens_python_is_explained(cat, monkeypatch):
    monkeypatch.setenv("MODELLENS_PYTHON", "")
    d = {x["name"]: x for x in deps.details()}["worker_python"]
    assert d["ok"] is False and d["reason"] == "not found" and d["source"] == "MODELLENS_PYTHON"
    flat = " ".join(_doctor(cat).split())
    assert "(empty) (from MODELLENS_PYTHON): not found" in flat


def test_F10_diff_parent_ignores_b_and_settings_never_become_options(cat, monkeypatch):
    seen = {}
    monkeypatch.setattr(ModelLens, "diff", lambda self, a, b=None, parent=False, **kw: seen.update(a=a, b=b) or 1 / 0)
    r = mll(cat, "diff", "ef01", "abcd", "--parent")           # B is not used with --parent: not resolved either
    assert seen == {"a": IDS[2], "b": "abcd"} and "ambiguous" not in r.stderr

    @click.command("needs-progress")
    @click.option("--progress", default="x")
    def needs(progress):
        click.echo(f"got {progress}")
    g = cli.FriendlyGroup(name="mll", commands={**cli.main.commands, "needs-progress": needs})
    s = shell(cat, g)
    s.options["progress"] = "verbose"
    monkeypatch.setitem(sh.CORE_TABLE, "needs-progress", sh.Row(None, "test"))
    assert s.expand_argv(["needs-progress"]) == ["needs-progress"]
