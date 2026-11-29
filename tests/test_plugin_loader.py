# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""v0.8.0 plugin loader (plan-v0.8.0 #3, #5–#9, #17, #19)."""
import click
import pytest
from click.testing import CliRunner

from modellens import plugins
from modellens.service import ModelLens


def fresh_group():
    @click.group()
    @click.pass_context
    def g(ctx):
        pass

    @g.command("scan")
    def scan():
        click.echo("core scan")
    return g


def load(spec, monkeypatch, strict=False):
    monkeypatch.setenv("MODELLENS_PLUGINS", spec)
    if strict:
        monkeypatch.setenv("MODELLENS_PLUGINS_STRICT", "1")
    else:
        monkeypatch.delenv("MODELLENS_PLUGINS_STRICT", raising=False)
    return plugins.discover(use_entry_points=False)


def test_none_disables_everything(monkeypatch):
    assert load("none", monkeypatch) == []


def test_good_plugin_loads_commands_setup_routes_and_doctor(monkeypatch, tmp_path):
    found = load("toyplugins.good", monkeypatch)
    g = fresh_group()
    plugins.install_cli(g, found)
    assert "toy-hello" in g.commands
    lens = ModelLens(tmp_path / "t.db", tmp_path / "o")
    assert lens.ext["toy"] == {"greeting": "world"}
    r = CliRunner().invoke(g, ["toy-hello"], obj=lens)
    assert r.output.strip() == "hello world"
    info = {i["name"]: i for i in plugins.report()}
    assert info["toy"]["status"] == "loaded" and info["toy"]["version"] == "9.9.9" and info["toy"]["path"]
    assert info["toy"]["doctor"] == {"toy_backend": True}


def test_plugin_routes_are_behind_auth(monkeypatch, tmp_path):
    from starlette.testclient import TestClient
    from modellens.api import create_app
    load("toyplugins.good", monkeypatch)
    monkeypatch.setenv("MODELLENS_TOKEN", "s3cret")
    monkeypatch.setenv("MODELLENS_SCAN_ROOTS", str(tmp_path))
    c = TestClient(create_app(ModelLens(tmp_path / "t.db", tmp_path / "o")))
    assert c.get("/toy/hello").status_code == 401
    assert c.get("/toy/hello", headers={"Authorization": "Bearer s3cret"}).json() == {"hello": "world"}
    d = c.get("/doctor", headers={"Authorization": "Bearer s3cret"}).json()
    assert any(p["name"] == "toy" and p["status"] == "loaded" for p in d["plugins"])


@pytest.mark.parametrize("spec", ["../evil", "/abs/path.py", "a b", "toy;rm", "x:y:z"])
def test_env_accepts_dotted_names_only(monkeypatch, spec):
    found = load(spec, monkeypatch)
    assert found == [] and any(i["status"] == "refused" and "name" in i["reason"] for i in plugins.report())


def test_import_failure_is_isolated_and_strict_raises(monkeypatch):
    found = load("toyplugins.broken_import,toyplugins.good", monkeypatch)
    assert [p.name for p in found] == ["toy"]
    assert any(i["module"] == "toyplugins.broken_import" and i["status"] == "skipped" for i in plugins.report())
    with pytest.raises(RuntimeError, match="broken_import"):
        load("toyplugins.broken_import", monkeypatch, strict=True)


def test_api_version_mismatch_refused(monkeypatch):
    assert load("toyplugins.bad:old_api", monkeypatch) == []
    assert any(i["name"] == "oldapi" and "PLUGIN_API" in i["reason"] for i in plugins.report())


def test_command_collision_refuses_whole_plugin(monkeypatch):
    found = load("toyplugins.bad:steals_scan", monkeypatch)
    g = fresh_group()
    plugins.install_cli(g, found)
    assert "stealscan-ok" not in g.commands
    assert CliRunner().invoke(g, ["scan"]).output.strip() == "core scan"
    assert any(i["name"] == "stealscan" and i["status"] == "refused" and "scan" in i["reason"] for i in plugins.report())


def test_setup_failure_unloads_plugin(monkeypatch, tmp_path):
    found = load("toyplugins.bad:setup_fails", monkeypatch)
    g = fresh_group()
    plugins.install_cli(g, found)
    lens = ModelLens(tmp_path / "t.db", tmp_path / "o")
    assert "setupfails" not in lens.ext
    r = CliRunner().invoke(g, ["setupfails-cmd"], obj=lens)
    assert r.exit_code != 0 and "not loaded" in r.output and "sweep exploded" in r.output
    info = {i["name"]: i for i in plugins.report()}
    assert info["setupfails"]["status"] == "refused" and "safety sweeps did not run" in info["setupfails"]["reason"]


def test_route_collision_refuses_routes(monkeypatch, tmp_path):
    from starlette.testclient import TestClient
    from modellens.api import create_app
    load("toyplugins.bad:steals_route", monkeypatch)
    monkeypatch.setenv("MODELLENS_SCAN_ROOTS", str(tmp_path))
    c = TestClient(create_app(ModelLens(tmp_path / "t.db", tmp_path / "o")))
    r = c.post("/scan", json={"path": str(tmp_path)})
    assert r.status_code == 200 and "count" in r.json()
    assert any(i["name"] == "stealsroute" and "/scan" in i["reason"] for i in plugins.report())


@pytest.mark.parametrize("spec", ["toyplugins.good,toyplugins.good:plugin", "toyplugins.good:plugin,toyplugins.good:plugin"])
def test_same_plugin_listed_twice_loads_once(monkeypatch, tmp_path, spec):
    """Entry point + MODELLENS_PLUGINS naming the same object is not a collision (found in the 0.8.0 build)."""
    found = load(spec, monkeypatch)
    assert [p.name for p in found] == ["toy"]
    assert [(r["name"], r["status"]) for r in plugins.report()] == [("toy", "loaded")]
    lens = ModelLens(tmp_path / "t.db", tmp_path / "out")
    assert "toy" in lens.ext


def test_different_plugin_with_same_name_refused(monkeypatch):
    found = load("toyplugins.good,toyplugins.samename", monkeypatch)
    assert [type(p).__name__ for p in found] == ["Toy"]
    rep = {r["module"]: (r["name"], r["status"]) for r in plugins.report()}
    assert rep["toyplugins.good"] == ("toy", "loaded")
    assert rep["toyplugins.samename"][1] == "refused"


def test_known_plugin_command_hint(monkeypatch):
    load("none", monkeypatch)
    from modellens import cli
    assert "edit-search" not in cli.main.commands       # core tests import the CLI with plugins off (review n1)
    r = CliRunner().invoke(cli.main, ["edit-search", "x", "y"])
    assert r.exit_code != 0 and "mll-modify" in r.output


def test_hint_when_plugin_is_installed_but_disabled(monkeypatch):
    """Review n2: an installed but disabled plugin gets a 'disabled' hint, not 'install it'."""
    from modellens import cli
    monkeypatch.setattr(plugins, "_installed", lambda dist: True)
    r = CliRunner().invoke(cli.main, ["modify", "x", "y"])
    assert r.exit_code != 0 and "MODELLENS_PLUGINS" in r.output and "install it" not in r.output
    monkeypatch.setattr(plugins, "_installed", lambda dist: False)
    r = CliRunner().invoke(cli.main, ["modify", "x", "y"])
    assert "install it with `uv sync --extra modify`" in r.output


def _contrast_child(lens, tmp_path, status):
    """A registered child as mll-modify leaves it mid-gate: lineage.status candidate/gating, uses_contrast."""
    import json
    from modellens.refine import rebuild
    from modellens.schemas import Evidence
    from modellens.testing import make_hf_folder
    d = make_hf_folder(tmp_path / "child")
    (d / "edit_program.json").write_text(json.dumps({"uses_contrast": True}))
    [p] = lens.scan(str(d))
    p.evidence.append(Evidence(field="lineage.status", value=status, confidence=1.0, source="gate:running"))
    lens.store.save(rebuild(p))
    return p.id


@pytest.mark.parametrize("status", ["candidate", "gating"])
def test_core_only_marks_contrast_children_unverified(tmp_path, status):
    from click.testing import CliRunner
    from modellens import cli
    from modellens.api import create_app
    from starlette.testclient import TestClient
    lens = ModelLens(tmp_path / "t.db", tmp_path / "out")
    pid = _contrast_child(lens, tmp_path, status)
    assert "unverified" in lens.unverified_note(lens.get(pid))
    r = CliRunner().invoke(cli.main, ["--db", str(tmp_path / "t.db"), "show", pid])
    assert r.exit_code == 0 and "unverified (mll-modify not loaded)" in r.output
    r = CliRunner().invoke(cli.main, ["--db", str(tmp_path / "t.db"), "list"])
    assert "unverified" in r.output
    import os
    os.environ.pop("MODELLENS_TOKEN", None)
    c = TestClient(create_app(lens))
    assert "unverified" in c.get(f"/models/{pid}").json()["warning"]
    rows = {r["id"]: r for r in c.get("/models").json()["models"]}         # review m4
    assert "unverified" in rows[pid]["warning"]
    # a plain model carries no marker
    [q] = lens.scan(str(__import__("modellens.testing", fromlist=["x"]).make_hf_folder(tmp_path / "plain")))
    assert lens.unverified_note(lens.get(q.id)) is None
    assert "warning" not in c.get(f"/models/{q.id}").json()
    assert "warning" not in {r["id"]: r for r in c.get("/models").json()["models"]}[q.id]


def test_commands_of_a_plugin_whose_setup_failed_refuse_to_run(monkeypatch, tmp_path):
    """Review m2: every plugin command fails closed, even one that does not check for itself."""
    found = load("toyplugins.bad:setup_fails_quiet", monkeypatch)
    g = fresh_group()
    plugins.install_cli(g, found)
    ModelLens(tmp_path / "t.db", tmp_path / "o")
    r = CliRunner().invoke(g, ["quiet-cmd"])
    assert r.exit_code != 0 and "ran anyway" not in r.output
    assert "not loaded" in r.output and "sweep exploded" in r.output


def test_refused_namesake_does_not_shadow_the_loaded_plugin(monkeypatch, tmp_path):
    """Review m3: a refused plugin listed first with the same name must not hide the valid one."""
    found = load("toyplugins.bad:old_api_toy,toyplugins.good", monkeypatch)
    assert [type(p).__name__ for p in found] == ["Toy"]
    assert plugins.info_for("toy").status == "loaded"
    lens = ModelLens(tmp_path / "t.db", tmp_path / "o")
    assert "toy" in lens.ext


def test_route_without_methods_cannot_take_a_core_path(monkeypatch, tmp_path):
    """Review m11: no declared methods means every method; it may not shadow GET/POST /scan."""
    from modellens.api import create_app
    load("toyplugins.bad:steals_get_scan", monkeypatch)
    create_app(ModelLens(tmp_path / "t.db", tmp_path / "o"))
    info = {i["name"]: i for i in plugins.report()}
    assert info["stealsget"]["status"] == "refused" and "/scan" in info["stealsget"]["reason"]


def test_plugin_command_group_without_callback_runs(monkeypatch, tmp_path):
    """Re-check R1: the m2 guard must not break groups that have no callback of their own."""
    found = load("toyplugins.group", monkeypatch)
    g = fresh_group()
    plugins.install_cli(g, found)
    ModelLens(tmp_path / "t.db", tmp_path / "o")
    r = CliRunner().invoke(g, ["tgrp", "sub"])
    assert r.exit_code == 0 and "sub ran" in r.output, r.output


def test_route_with_renamed_parameter_cannot_take_a_core_path(monkeypatch, tmp_path):
    """Re-check R2: /models/{id} is the core's /models/{pid}."""
    from modellens.api import create_app
    load("toyplugins.group:pattern_thief", monkeypatch)
    create_app(ModelLens(tmp_path / "t.db", tmp_path / "o"))
    info = {i["name"]: i for i in plugins.report()}
    assert info["pthief"]["status"] == "refused" and "/models/{id}" in info["pthief"]["reason"]


# ---------------------------------------------------------------- v0.9.2
CORE_SAMPLES = ["/health", "/scan", "/models", "/models/abc", "/models/abc/history", "/models/abc/refine",
                "/doctor", "/models/abc/inspect", "/diff", "/models/abc/evaluate", "/models/abc/evals"]


@pytest.mark.parametrize("spec,name", [("toyplugins.bad:catch_all", "catchall"),
                                       ("toyplugins.bad:sub_path_thief", "subthief"),
                                       ("toyplugins.bad:under_core", "undercore"),
                                       ("toyplugins.bad:mount_thief", "mountthief")])
def test_092_route_pattern_overlapping_a_core_path_is_refused(monkeypatch, tmp_path, spec, name):
    """0.8.0 review R3: a pattern that matches a core path (by the compiled path regexes, not by string shape)
    could answer methods the core does not use on that path. The whole plugin's routes are refused."""
    from starlette.testclient import TestClient
    from modellens.api import create_app
    load(spec, monkeypatch)
    monkeypatch.setenv("MODELLENS_SCAN_ROOTS", str(tmp_path))
    c = TestClient(create_app(ModelLens(tmp_path / "t.db", tmp_path / "o")))
    info = {i["name"]: i for i in plugins.report()}
    assert info[name]["status"] == "refused" and "core path" in info[name]["reason"], info[name]
    for path in CORE_SAMPLES + ["/models/special"]:
        r = c.put(path)
        assert r.status_code in (404, 405) and "stolen" not in r.text, (path, r.status_code, r.text)


def test_092_plugin_routes_beside_core_paths_still_load(monkeypatch, tmp_path):
    from starlette.testclient import TestClient
    from modellens.api import create_app
    load("toyplugins.good", monkeypatch)
    c = TestClient(create_app(ModelLens(tmp_path / "t.db", tmp_path / "o")))
    assert plugins.info_for("toy").status == "loaded"
    assert c.get("/toy/hello").json() == {"hello": "world"}


def test_092_overlap_uses_regexes_both_ways():
    from starlette.routing import Mount, Route

    def ep(req):
        return None
    ov = plugins._overlaps
    assert ov(Route("/{rest:path}", ep), Route("/health", ep))
    assert ov(Route("/models/special", ep), Route("/models/{pid}", ep))      # core pattern matches the plugin path
    assert ov(Route("/models/{n:int}", ep), Route("/models/{pid}", ep))
    assert ov(Mount("/models", routes=[]), Route("/models/{pid}", ep))
    assert not ov(Route("/models/{pid}/modify", ep), Route("/models/{pid}", ep))
    assert not ov(Route("/models/{pid}/modify", ep), Route("/models/{pid}/history", ep))
    assert not ov(Route("/jobs/{jid}", ep), Route("/models/{pid}", ep))
    assert not ov(Route("/modifiers", ep), Route("/models", ep))


def _doctor(monkeypatch, tmp_path):
    from modellens.cli import main
    r = CliRunner().invoke(main, ["--db", str(tmp_path / "t.db"), "doctor"])
    assert r.exit_code == 0, r.output
    return r.output


def test_092_doctor_always_has_a_plugins_section_disabled(monkeypatch, tmp_path):
    out = _doctor(monkeypatch, tmp_path)           # conftest: MODELLENS_PLUGINS=none
    assert "\nPlugins:\n  disabled by MODELLENS_PLUGINS=none\n" in out, out


@pytest.mark.parametrize("value", ["none", "NONE", " None "])
def test_092_api_doctor_says_disabled(monkeypatch, tmp_path, value):
    from starlette.testclient import TestClient
    from modellens.api import create_app
    monkeypatch.setenv("MODELLENS_PLUGINS", value)
    d = TestClient(create_app(ModelLens(tmp_path / "t.db", tmp_path / "o"))).get("/doctor").json()
    assert d["plugins"] == [] and d["plugins_note"] == "disabled by MODELLENS_PLUGINS=none"


def test_092_doctor_with_no_plugin_installed(monkeypatch, tmp_path):
    from starlette.testclient import TestClient
    from modellens.api import create_app
    monkeypatch.setenv("MODELLENS_PLUGINS", "")
    monkeypatch.setattr(plugins, "_candidates", lambda use_entry_points: [])
    out = _doctor(monkeypatch, tmp_path)
    assert "\nPlugins:\n  none (mll-modify: uv sync --extra modify)\n" in out, out
    plugins._STATE["key"] = None
    d = TestClient(create_app(ModelLens(tmp_path / "t2.db", tmp_path / "o"))).get("/doctor").json()
    assert d["plugins"] == [] and d["plugins_note"] == "none (mll-modify: uv sync --extra modify)"


def test_092_doctor_with_a_plugin_has_no_note(monkeypatch, tmp_path):
    from starlette.testclient import TestClient
    from modellens.api import create_app
    load("toyplugins.good", monkeypatch)
    out = _doctor(monkeypatch, tmp_path)
    assert "\nPlugins:\n" in out and "toy 9.9.9" in out and "none (" not in out and "disabled by" not in out
    d = TestClient(create_app(ModelLens(tmp_path / "t2.db", tmp_path / "o"))).get("/doctor").json()
    assert d["plugins_note"] is None and [p["name"] for p in d["plugins"]] == ["toy"]


def test_092_worker_python_replaces_training_python(monkeypatch, tmp_path):
    from starlette.testclient import TestClient
    from modellens import deps
    from modellens.api import create_app
    monkeypatch.setenv("MODELLENS_PYTHON", "/opt/gpu/bin/python")
    rep = deps.report()
    assert rep["worker_python"] == "/opt/gpu/bin/python" and "training_python" not in rep
    out = _doctor(monkeypatch, tmp_path)
    assert "worker_python" in out and "/opt/gpu/bin/python" in out and "training_python" not in out
    d = TestClient(create_app(ModelLens(tmp_path / "t2.db", tmp_path / "o"))).get("/doctor").json()
    assert d["dependencies"]["worker_python"] == "/opt/gpu/bin/python" and "training_python" not in d["dependencies"]


def _version(monkeypatch, tmp_path, spec):
    from modellens.cli import main
    monkeypatch.setenv("MODELLENS_PLUGINS", spec)
    monkeypatch.setenv("MODELLENS_DB", str(tmp_path / "never.db"))
    monkeypatch.chdir(tmp_path)
    r = CliRunner().invoke(main, ["--version"], prog_name="mll")
    assert r.exit_code == 0, r.output
    return r.output


def test_092_version_marks_a_plugin_whose_setup_failed(monkeypatch, tmp_path):
    """0.8.0 review m2: --version listed a plugin refused at setup() as if it were loaded."""
    out = _version(monkeypatch, tmp_path, "toyplugins.bad:setup_fails,toyplugins.good")
    lines = out.splitlines()
    assert lines[0].startswith("modellens, version ")
    assert "  plugin toy 9.9.9" in lines
    assert "  plugin setupfails 0.0.1 (refused, see `mll doctor`)" in lines, out
    # nothing on disk: no catalog in the cwd or at MODELLENS_DB
    assert sorted(p.name for p in tmp_path.iterdir()) == []


def test_092_version_agrees_with_doctor(monkeypatch, tmp_path):
    spec = "toyplugins.bad:setup_fails,toyplugins.good,toyplugins.broken_import,toyplugins.bad:old_api"
    out = _version(monkeypatch, tmp_path, spec)
    plugins._STATE["key"] = None
    d = tmp_path / "d"
    d.mkdir()
    doc = _doctor(monkeypatch, d)
    for i in plugins.report():
        label = i["name"] or i["module"]
        listed = [ln for ln in out.splitlines() if ln.split()[:2] == ["plugin", label]]
        assert len(listed) == 1, (label, out)
        assert (i["status"] == "loaded") == ("(" not in listed[0]), (i, listed)
        assert i["status"] in listed[0] or i["status"] == "loaded"
        assert label in doc


def test_092_version_without_plugins_creates_nothing(monkeypatch, tmp_path):
    out = _version(monkeypatch, tmp_path, "none")
    assert out.splitlines() == [out.splitlines()[0]] and "plugin" not in out
    assert list(tmp_path.iterdir()) == []


def test_092_shell_version_uses_the_session_state(monkeypatch, tmp_path):
    """In the shell, setup already ran on the session's catalog; `version` reports that, like one-shot."""
    from modellens import shell as sh
    import io
    from modellens.cli import main
    monkeypatch.setenv("MODELLENS_PLUGINS", "toyplugins.bad:setup_fails,toyplugins.good")
    plugins.discover()                 # as cli.py does at import (entry points included)
    monkeypatch.setenv("MODELLENS_HISTORY", "")
    lens = ModelLens(tmp_path / "t.db", tmp_path / "o")
    out, err = io.StringIO(), io.StringIO()
    s = sh.Shell(lens, group=main, out=out, err=err)
    assert s.execute("version") == 0
    assert "  plugin toy 9.9.9\n" in out.getvalue()
    assert "  plugin setupfails 0.0.1 (refused, see `mll doctor`)" in out.getvalue(), out.getvalue()


# ---------------------------------------------------------------- v0.9.2 work review
def test_092_R1_version_probe_does_not_crash_with_a_fast_setup():
    """Review R1 (blocker): closing the probe catalog raced its heartbeat thread; with a plugin whose setup is
    quick, one-shot `--version` segfaulted in most runs. Run it as its own process, many times."""
    import subprocess
    import sys
    from pathlib import Path
    code = ("import modellens.plugins as p; c = p._candidates; p._candidates = lambda u: c(False); "
            "from modellens.cli import main; main(['--version'], prog_name='mll')")
    tests = str(Path(__file__).parent)
    env = {k: v for k, v in __import__("os").environ.items() if not k.startswith("MODELLENS_")}
    env.update(MODELLENS_PLUGINS="toyplugins.good", PYTHONPATH=tests)
    for _ in range(15):
        r = subprocess.run([sys.executable, "-c", code], env=env, capture_output=True, text=True, timeout=60)
        assert r.returncode == 0 and "plugin toy 9.9.9" in r.stdout, (r.returncode, r.stdout, r.stderr[-500:])


def test_092_R2_version_probe_leaves_no_thread_or_open_catalog(monkeypatch, tmp_path):
    import threading
    from modellens import cli
    made = []
    real = cli.ModelLens

    def spy(*a, **k):
        made.append(real(*a, **k))
        return made[-1]
    monkeypatch.setattr(cli, "ModelLens", spy)
    _version(monkeypatch, tmp_path, "toyplugins.good")
    assert len(made) == 1
    lens = made[0]
    beat = lens.jobs._beat
    beat.join(timeout=5)
    assert not beat.is_alive()
    with pytest.raises(Exception):
        lens.store._conn.execute("SELECT 1")
    assert threading.current_thread().is_alive()


@pytest.mark.parametrize("path", ["/{n:int}", "/{a:float}", "/{v:int}/history", "/models/{pid}/{a}/{b}"])
def test_092_R3_patterns_that_cannot_meet_a_core_path_still_load(path):
    """Review R3: a sample path counts only when both routes' regexes match it."""
    from starlette.routing import Route
    from modellens.api import create_app  # noqa: F401  (core routes are what create_app builds)

    def ep(req):
        return None
    core = [Route(p, ep) for p in ("/health", "/scan", "/models", "/models/{pid}", "/models/{pid}/history",
                                   "/models/{pid}/refine", "/doctor", "/models/{pid}/inspect", "/diff",
                                   "/models/{pid}/evaluate", "/models/{pid}/evals")]
    assert not any(plugins._overlaps(Route(path, ep), c) for c in core), path


def test_092_R4_custom_convertor_beside_a_core_path_fails_closed():
    """Review R4: a convertor the sampler does not know (`hex4`) on a path that shares a core route's first literal
    segment is refused; elsewhere it may stay."""
    from starlette.convertors import Convertor, register_url_convertor
    from starlette.routing import Route

    class Hex4(Convertor):
        regex = "[0-9a-f]{4}"

        def convert(self, value):
            return value

        def to_string(self, value):
            return value
    register_url_convertor("hex4", Hex4())

    def ep(req):
        return None
    assert plugins._overlaps(Route("/models/{p:hex4}/hist{q}", ep), Route("/models/{pid}/history", ep))
    assert not plugins._overlaps(Route("/toy/{p:hex4}", ep), Route("/models/{pid}/history", ep))
