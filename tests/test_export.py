# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""v0.24.0: `show --format`, `-o`, the exporter hook."""
from __future__ import annotations

import json

import pytest

import export_catalogue as cat
from modellens.service import ModelLens


@pytest.fixture
def catalogue(tmp_path):
    lens = ModelLens(tmp_path / "db.sqlite", tmp_path / "out")
    files = tmp_path / "files"
    cat.build(lens, files)
    yield lens, files
    lens.close()


# ---------------------------------------------------------------- A1: show text is byte-identical to v0.23.1

def test_a1_show_text_matches_the_v0231_golden(catalogue):
    lens, files = catalogue
    golden = json.loads(cat.GOLDEN.read_text())
    assert golden["plugins"] == "none"
    # v0.29.0: the endpoint profile's indicator lines are cut (test_indicators A6 pins them)
    assert cat.without_indicators_text(cat.show_texts(lens, files)) == golden["cases"]


def test_k3_show_format_json_matches_the_v0241_golden(catalogue):
    """v0.25.0: `--format json` bytes equal those of the untouched v0.24.1 tree."""
    lens, files = catalogue
    golden = json.loads(cat.JSON_GOLDEN.read_text())
    assert golden["plugins"] == "none" and len(golden["cases"]) == len(cat.IDS)
    assert cat.without_indicators_json(cat.show_jsons(lens, files)) == golden["cases"]   # v0.29.0 (B1)


# ---------------------------------------------------------------- helpers
import hashlib  # noqa: E402
import os  # noqa: E402
import re  # noqa: E402
import sqlite3  # noqa: E402
import stat  # noqa: E402
import subprocess  # noqa: E402
import sys  # noqa: E402
from pathlib import Path  # noqa: E402

from click.testing import CliRunner  # noqa: E402

from modellens import cli, hooks, plugin_api, plugins  # noqa: E402

REPO = Path(__file__).resolve().parent.parent
TOY = "toyplugins.exporters"


def show(lens, *args):
    return CliRunner().invoke(cli.main, ["show", *args], obj=lens)


def use(monkeypatch, *names):
    """Load toy exporter plugins (`toyplugins.exporters:<attr>`), as MODELLENS_PLUGINS would."""
    monkeypatch.setenv("MODELLENS_PLUGINS", ",".join(f"{TOY}:{n}" for n in names))
    plugins._STATE["key"] = None
    return plugins.discover(use_entry_points=False)


@pytest.fixture
def toy(monkeypatch, tmp_path):
    """The toy exporter plugin loaded, a fresh catalogue (setup ran with the plugin active), a private home."""
    from toyplugins import exporters as tx
    tx.TRANSPORT_CALLS.clear()
    tx.SEEN.clear()
    monkeypatch.setenv("MODELLENS_HOME", str(tmp_path / "home"))
    use(monkeypatch, "plugin")
    lens = ModelLens(tmp_path / "db.sqlite", tmp_path / "out")
    cat.build(lens, tmp_path / "files")
    yield lens, tx
    lens.close()


def listing(folder: Path) -> list[str]:
    return sorted(os.listdir(folder))


# ---------------------------------------------------------------- A1 (cont.): --format text and -o
def test_a1_format_text_and_output_file_equal_the_golden(catalogue, tmp_path):
    lens, files = catalogue
    golden = json.loads(cat.GOLDEN.read_text())["cases"]
    for pid in cat.IDS:
        for key, extra in (("show", []), ("show_evidence", ["--evidence"])):
            cut = lambda t: cat.split_indicators(t)[0]      # noqa: E731  v0.29.0 (B1)
            r = show(lens, pid, "--format", "text", *extra)
            assert r.exit_code == 0 and cut(r.output.replace(str(files), "<TMP>")) == golden[pid][key]
            target = tmp_path / f"{pid}-{key}.txt"
            r = show(lens, pid, "--format", "text", "-o", str(target), *extra)
            assert r.exit_code == 0 and r.stdout == ""
            assert cut(target.read_text(encoding="utf-8").replace(str(files), "<TMP>")) == golden[pid][key]


# ---------------------------------------------------------------- A2: json
def test_a2_json_is_exactly_what_rest_returns(catalogue, monkeypatch):
    """after the build: json is the REST `GET /models/{model_id}?full=1` body, `warning` included."""
    from starlette.testclient import TestClient

    from modellens.api import create_app
    lens, _ = catalogue
    monkeypatch.setenv("MODELLENS_TOKEN", "a2-token-0123456789")
    client = TestClient(create_app(lens))
    for pid in cat.IDS:
        r = show(lens, pid, "--format", "json")
        assert r.exit_code == 0, r.output
        rest = client.get(f"/models/{pid}?full=1", headers={"Authorization": "Bearer a2-token-0123456789"})
        assert rest.status_code == 200
        assert r.stdout == json.dumps(rest.json(), sort_keys=True, indent=2, ensure_ascii=True) + "\n"
        assert r.stdout.isascii()
    doc = json.loads(show(lens, cat.ENDPOINT, "--format", "json").stdout)
    assert doc["evidence"] and doc["fields"] and "created_at" not in doc and "warning" not in doc


def test_a2_contrast_candidate_json_carries_the_warning(catalogue):
    lens, _ = catalogue
    doc = json.loads(show(lens, cat.CONTRAST, "--format", "json").stdout)
    assert doc["warning"] == lens.unverified_note(lens.get(cat.CONTRAST))
    assert doc["warning"].startswith("unverified (mll-modify not loaded)")


def test_m7_plain_show_does_not_import_the_rest_module(tmp_path):
    code = ("import sys, tempfile, pathlib; sys.path.insert(0, 'tests')\n"
            "import export_catalogue as cat\n"
            "from click.testing import CliRunner\n"
            "from modellens import cli\n"
            "from modellens.service import ModelLens\n"
            "d = pathlib.Path(sys.argv[1]); lens = ModelLens(d / 'db', d / 'out'); cat.build(lens, d / 'f')\n"
            "r = CliRunner().invoke(cli.main, ['show', cat.ENDPOINT, '--evidence'], obj=lens)\n"
            "assert r.exit_code == 0, r.output\n"
            "print('starlette' in sys.modules, 'modellens.api' in sys.modules)\n")
    env = {**os.environ, "MODELLENS_PLUGINS": "none", "MODELLENS_HOME": str(tmp_path / "home")}
    env.pop("MODELLENS_DB", None)
    out = subprocess.run([sys.executable, "-c", code, str(tmp_path)], cwd=REPO, env=env, capture_output=True,
                         text=True, timeout=120)
    assert out.returncode == 0, out.stderr
    assert out.stdout.split() == ["False", "False"]


# ---------------------------------------------------------------- A3: unknown formats
def test_a3_unknown_format_lists_formats_and_names_plugins(catalogue, tmp_path):
    lens, _ = catalogue
    target = tmp_path / "never.json"
    r = show(lens, cat.ENDPOINT, "--format", "nope", "-o", str(target))
    assert r.exit_code == 2 and "unknown format 'nope': available formats: text, json" in r.stderr
    assert r.stdout == "" and not target.exists()
    r = show(lens, cat.ENDPOINT, "--format", "cyclonedx")
    assert r.exit_code == 2
    assert "'cyclonedx' is added by the mll-cyclonedx plugin (install it with: uv sync --extra cyclonedx)" in r.stderr
    r = show(lens, cat.ENDPOINT, "--format", "stix", "-o", str(target))       # v0.25.0 (K1): released
    assert r.exit_code == 2 and "'stix' is added by the mll-stix plugin (install it with: uv sync --extra stix)" in r.stderr
    assert r.stdout == "" and not target.exists()
    r = show(lens, cat.ENDPOINT, "--format", "x\x1b[31m")
    assert r.exit_code == 2 and "\x1b" not in r.stderr and "\\x1b" in r.stderr


def test_a3_plugins_off_text_json_only_and_plugin_formats_listed(catalogue, toy):
    lens, _ = toy
    r = show(lens, cat.ENDPOINT, "--format", "nope")
    assert r.exit_code == 2
    assert re.search(r"available formats: text, json, [a-z, -]*toyfmt", r.stderr)


# ---------------------------------------------------------------- A4: the loader
@pytest.mark.parametrize("attr,reason", [
    ("reserved", "exporter name(s) reserved by the core: text"),
    ("reserved_json", "exporter name(s) reserved by the core: json"),
    ("bad_name", "invalid exporter name 'Bad_Name'"),
    ("bad_media", "media type"),
    ("bad_suffix", "suffix"),
    ("not_exporter", "not a plugin_api.Exporter"),
    ("not_callable", "export is not callable"),
    ("raising", "exporters() failed: RuntimeError: exporters exploded"),
    ("not_dict", "exporters() must return a dict"),
])
def test_a4_invalid_exporters_refuse_the_whole_plugin(monkeypatch, attr, reason):
    found = use(monkeypatch, attr)
    assert found == []
    info = next(i for i in plugins.report() if i["module"].endswith(f":{attr}"))
    assert info["status"] == "refused" and reason in info["reason"]
    assert plugins.exporters() == {}


def test_a4_duplicate_names_are_withdrawn_from_both(monkeypatch, tmp_path):
    use(monkeypatch, "dup_a", "dup_b")
    lens = ModelLens(tmp_path / "db", tmp_path / "out")
    cat.build(lens, tmp_path / "f")
    assert {i["name"]: i["status"] for i in plugins.report()} == {"toydupa": "loaded", "toydupb": "loaded"}
    assert set(plugins.exporters()) == {"onlya"}
    notes = {i["name"]: i["notes"] for i in plugins.report()}
    assert any("exporter 'dupfmt' is also provided by toydupb: withdrawn from both" in n for n in notes["toydupa"])
    assert any("exporter 'dupfmt' is also provided by toydupa: withdrawn from both" in n for n in notes["toydupb"])
    r = show(lens, cat.ENDPOINT, "--format", "dupfmt")
    assert r.exit_code == 2 and "'dupfmt' is provided by both toydupa and toydupb and was withdrawn" in r.stderr
    assert show(lens, cat.ENDPOINT, "--format", "onlya").exit_code == 0
    r = CliRunner().invoke(cli.main, ["doctor"], obj=lens)        # v0.33.1: never the checkout's ./modellens.db
    assert "exporter 'dupfmt' is also provided by" in r.output


def test_a4_api1_plugin_with_exporters_gets_a_note_and_no_exporter(monkeypatch):
    assert len(use(monkeypatch, "old_api")) == 1
    info = plugins.info_for("toyoldexp")
    assert info.status == "loaded" and any("exporters" in n and "ignored" in n for n in info.notes)
    assert plugins.exporters() == {}


def test_m5_a_plugin_refused_at_setup_loses_its_exporters(monkeypatch, tmp_path):
    use(monkeypatch, "setup_fails")
    lens = ModelLens(tmp_path / "db", tmp_path / "out")
    cat.build(lens, tmp_path / "f")
    assert plugins.info_for("toysetupfail").status == "refused"
    r = show(lens, cat.ENDPOINT, "--format", "setupfmt")
    assert r.exit_code == 2 and "unknown format 'setupfmt'" in r.stderr


def test_m5_the_other_claimant_gets_the_name_back(monkeypatch, tmp_path):
    use(monkeypatch, "dup_a", "setup_fails")
    assert "dupfmt" not in plugins.exporters()          # both active before setup: withdrawn
    lens = ModelLens(tmp_path / "db", tmp_path / "out")
    cat.build(lens, tmp_path / "f")
    assert plugins.exporters()["dupfmt"][0] == "toydupa"
    assert show(lens, cat.ENDPOINT, "--format", "dupfmt").exit_code == 0


# ---------------------------------------------------------------- A5: exporter failures, export is local
def test_a5_toy_exporter_gets_history_oldest_first_and_the_profile_time(toy):
    lens, tx = toy
    r = show(lens, cat.ENDPOINT, "--format", "toyfmt")
    assert r.exit_code == 0, r.output
    doc = json.loads(r.stdout)
    assert doc["generated_at"] == "2026-11-20T12:30:00.123456Z"
    assert len(doc["history"]) == 2 and doc["history"] == sorted(doc["history"])
    pid, ctx = tx.SEEN[-1]
    assert pid == cat.ENDPOINT and ctx.lens is lens
    assert ctx.history[0][1].updated_at == cat.T0 and ctx.history[-1][1].updated_at == cat.T1


def test_m1_history_profiles_are_oldest_first(catalogue):
    lens, _ = catalogue
    rows = lens.profile_history(cat.ENDPOINT)
    assert [p.updated_at for _, p in rows] == [cat.T0, cat.T1]


def test_a5_raising_exporter_is_scrubbed_escaped_and_cut(toy, tmp_path):
    lens, _ = toy
    target = tmp_path / "boom.json"
    r = show(lens, cat.ENDPOINT, "--format", "boom", "-o", str(target))
    assert r.exit_code == 1 and "exporter boom failed: RuntimeError: bad thing with ***" in r.stderr
    assert "sk-live-0123456789abcdefghij" not in r.output and "\x1b" not in r.output
    line = next(ln for ln in r.stderr.splitlines() if "exporter boom failed" in ln)
    assert len(line.split("RuntimeError: ", 1)[1]) <= 300
    assert not target.exists()


@pytest.mark.parametrize("name,typ", [("bytes", "bytes"), ("none", "NoneType"), ("dict", "dict")])
def test_a5_non_text_results_are_refused(toy, name, typ):
    lens, _ = toy
    r = show(lens, cat.ENDPOINT, "--format", name)
    assert r.exit_code == 1 and f"exporter {name} returned {typ}, not text" in r.stderr and r.stdout == ""


def test_a5_over_64_mib_is_refused_and_nothing_written(toy, tmp_path):
    lens, _ = toy
    target = tmp_path / "huge.txt"
    r = show(lens, cat.ENDPOINT, "--format", "huge", "-o", str(target))
    assert r.exit_code == 1 and "over the 64 MiB limit; nothing written" in r.stderr
    assert str(100 * 1024 * 1024) in r.stderr
    assert not target.exists() and not [n for n in listing(tmp_path) if n.startswith(".mll-export-")]


def test_a5_an_exporter_that_sends_is_refused_with_zero_transport_calls(toy):
    lens, tx = toy
    r = show(lens, cat.ENDPOINT, "--format", "sends")
    assert r.exit_code == 1
    assert "exporter sends tried to send a request (export is local); nothing was sent or written" in r.stderr
    assert tx.TRANSPORT_CALLS == [] and r.stdout == ""


def test_m6_a_swallowed_breach_still_refuses(toy):
    lens, tx = toy
    r = show(lens, cat.ENDPOINT, "--format", "swallows")
    assert r.exit_code == 1 and "exporter swallows tried to send a request" in r.stderr
    assert "looks fine" not in r.stdout and tx.TRANSPORT_CALLS == []


def test_m6_request_scope_in_an_exporter_runs_no_hook_and_writes_no_salt(toy, monkeypatch, tmp_path):
    lens, _ = toy
    calls = []
    listener = type("L", (), {"name": "listener", "version": "1", "api": 2,
                              "before_requests": lambda self, plan: calls.append(plan)})()
    real = plugins.active()
    monkeypatch.setattr(plugins, "active", lambda: [*real, listener])
    r = show(lens, cat.ENDPOINT, "--format", "scoped")
    assert r.exit_code == 1 and "exporter scoped tried to send a request" in r.stderr
    assert calls == [] and not (tmp_path / "home" / "key-alias-salt").exists()


def test_m11_plan_only_breach_propagates_and_is_not_reported_as_a_failure(toy):
    lens, _ = toy
    r = show(lens, cat.ENDPOINT, "--format", "planbreach")
    assert isinstance(r.exception, hooks.PlanOnlyBreach)
    assert "exporter planbreach failed" not in r.output


def test_m6_local_only_counts_breaches_and_guards_plan_machinery(monkeypatch, tmp_path):
    monkeypatch.setenv("MODELLENS_HOME", str(tmp_path / "home"))
    with hooks.local_only("export") as state:
        for call in (lambda: hooks.guard(None), lambda: hooks.command("x", None).__enter__(),
                     lambda: hooks.request_scope("x", "http://127.0.0.1:9/v1", "openai", "m", "k" * 20, []).__enter__()):
            with pytest.raises(hooks.LocalOnlyBreach, match="export is local"):
                call()
        assert state["breaches"] == 3
    assert hooks.LOCAL_ONLY.get() is None
    assert not (tmp_path / "home" / "key-alias-salt").exists()


# ---------------------------------------------------------------- A6: -o FILE
def test_a6_new_file_is_0600_with_the_exact_bytes(catalogue, tmp_path):
    lens, _ = catalogue
    target = tmp_path / "p.json"
    r = show(lens, cat.ENDPOINT, "--format", "json", "-o", str(target))
    assert r.exit_code == 0 and r.stdout == ""
    assert target.read_bytes() == show(lens, cat.ENDPOINT, "--format", "json").stdout_bytes
    assert stat.S_IMODE(target.stat().st_mode) == 0o600
    assert listing(tmp_path).count("p.json") == 1 and not [n for n in listing(tmp_path) if n.endswith(".tmp")]


def test_a6_existing_file_refused_then_overwrite_replaces_0600(catalogue, tmp_path):
    lens, _ = catalogue
    target = tmp_path / "p.json"
    target.write_text("keep me")
    target.chmod(0o644)
    r = show(lens, cat.ENDPOINT, "--format", "json", "-o", str(target))
    assert r.exit_code == 1 and "exists" in r.stderr and "--overwrite" in r.stderr
    assert target.read_text() == "keep me"
    r = show(lens, cat.ENDPOINT, "--format", "json", "-o", str(target), "--overwrite")
    assert r.exit_code == 0 and json.loads(target.read_text())["id"] == cat.ENDPOINT
    assert stat.S_IMODE(target.stat().st_mode) == 0o600
    assert not [n for n in listing(tmp_path) if n.endswith(".tmp")]


@pytest.mark.parametrize("overwrite", [False, True])
def test_a6_symlink_target_refused_link_and_target_untouched(catalogue, tmp_path, overwrite):
    lens, _ = catalogue
    real = tmp_path / "real.txt"
    real.write_text("original")
    link = tmp_path / "link.json"
    link.symlink_to(real)
    r = show(lens, cat.ENDPOINT, "--format", "json", "-o", str(link), *(["--overwrite"] if overwrite else []))
    assert r.exit_code == 1 and "symlink" in r.stderr
    assert link.is_symlink() and os.readlink(link) == str(real) and real.read_text() == "original"
    dangling = tmp_path / "dangling.json"
    dangling.symlink_to(tmp_path / "nowhere")
    r = show(lens, cat.ENDPOINT, "--format", "json", "-o", str(dangling), *(["--overwrite"] if overwrite else []))
    assert r.exit_code == 1 and not (tmp_path / "nowhere").exists()


@pytest.mark.parametrize("overwrite", [False, True])
def test_a6_directory_and_missing_parent_refused(catalogue, tmp_path, overwrite):
    lens, _ = catalogue
    flag = ["--overwrite"] if overwrite else []
    d = tmp_path / "adir"
    d.mkdir()
    r = show(lens, cat.ENDPOINT, "--format", "json", "-o", str(d), *flag)
    assert r.exit_code == 1 and "directory" in r.stderr and listing(d) == []
    r = show(lens, cat.ENDPOINT, "--format", "json", "-o", str(tmp_path / "missing" / "x.json"), *flag)
    assert r.exit_code == 1 and not (tmp_path / "missing").exists()


def test_a6_fifo_target_refused(catalogue, tmp_path):
    lens, _ = catalogue
    fifo = tmp_path / "pipe"
    os.mkfifo(fifo)
    r = show(lens, cat.ENDPOINT, "--format", "json", "-o", str(fifo), "--overwrite")
    assert r.exit_code == 1 and "regular file" in r.stderr and stat.S_ISFIFO(os.lstat(fifo).st_mode)


def test_a6_overwrite_without_output_is_a_usage_error(catalogue):
    lens, _ = catalogue
    r = show(lens, cat.ENDPOINT, "--format", "json", "--overwrite")
    assert r.exit_code == 2 and "--overwrite" in r.stderr


def test_a6_exporter_failure_leaves_no_target_and_no_temp(toy, tmp_path):
    lens, _ = toy
    out = tmp_path / "outdir"
    out.mkdir()
    for name in ("boom", "sends", "bytes"):
        r = show(lens, cat.ENDPOINT, "--format", name, "-o", str(out / "x.toy.json"))
        assert r.exit_code == 1 and listing(out) == []


def test_a6_keyboard_interrupt_between_temp_and_link_exits_130_and_leaves_nothing(catalogue, tmp_path, monkeypatch):
    lens, _ = catalogue
    out = tmp_path / "outdir"
    out.mkdir()
    seen = []

    def interrupted(src, dst, *a, **k):
        seen.append(Path(src))
        assert Path(src).exists()
        raise KeyboardInterrupt
    monkeypatch.setattr(os, "link", interrupted)
    r = show(lens, cat.ENDPOINT, "--format", "json", "-o", str(out / "x.json"))
    assert r.exit_code == 130 and listing(out) == [] and seen
    assert re.fullmatch(r"\.mll-export-[0-9a-f]{16}\.tmp", seen[0].name)


def test_a6_keyboard_interrupt_before_replace_exits_130(catalogue, tmp_path, monkeypatch):
    lens, _ = catalogue
    out = tmp_path / "outdir"
    out.mkdir()
    (out / "x.json").write_text("old")

    def interrupted(src, dst):
        raise KeyboardInterrupt
    monkeypatch.setattr(os, "replace", interrupted)
    r = show(lens, cat.ENDPOINT, "--format", "json", "-o", str(out / "x.json"), "--overwrite")
    assert r.exit_code == 130 and listing(out) == ["x.json"] and (out / "x.json").read_text() == "old"


def test_a6_no_hard_links_refuses_without_a_non_atomic_fallback(catalogue, tmp_path, monkeypatch):
    import errno
    lens, _ = catalogue
    out = tmp_path / "outdir"
    out.mkdir()

    def nolink(src, dst, *a, **k):
        raise OSError(errno.EPERM, "Operation not permitted")
    monkeypatch.setattr(os, "link", nolink)
    r = show(lens, cat.ENDPOINT, "--format", "json", "-o", str(out / "x.json"))
    assert r.exit_code == 1 and "this folder does not support no-clobber writes; use --overwrite" in r.stderr
    assert listing(out) == []


def test_m3_long_basename_and_symlinked_parent_work(catalogue, tmp_path):
    lens, _ = catalogue
    long = tmp_path / ("n" * 250 + ".json")
    assert show(lens, cat.ENDPOINT, "--format", "json", "-o", str(long)).exit_code == 0 and long.is_file()
    real = tmp_path / "realdir"
    real.mkdir()
    alias = tmp_path / "alias"
    alias.symlink_to(real)
    assert show(lens, cat.ENDPOINT, "--format", "json", "-o", str(alias / "x.json")).exit_code == 0
    assert (real / "x.json").is_file()


@pytest.mark.parametrize("suffix", ["", "-wal", "-shm", "-journal"])
@pytest.mark.parametrize("overwrite", [False, True])
def test_m3_output_onto_the_open_database_is_refused(catalogue, tmp_path, suffix, overwrite):
    lens, _ = catalogue
    db = Path(lens.store.path)
    before = db.read_bytes()
    r = show(lens, cat.ENDPOINT, "--format", "json", "-o", str(db) + suffix, *(["--overwrite"] if overwrite else []))
    assert r.exit_code == 1 and "database" in r.stderr
    assert db.read_bytes() == before and not Path(str(db) + suffix).exists() or suffix == ""


def test_m13_output_option_is_a_path_for_completion():
    import click
    opts = {q.name: q for q in cli.main.commands["show"].params}
    assert isinstance(opts["o"].type, click.Path) and opts["o"].opts == ["-o"]
    assert opts["fmt"].opts == ["--format"] and opts["overwrite"].is_flag


# ---------------------------------------------------------------- A7: nothing written but -o
def _snapshot(folder: Path, db: Path) -> dict:
    files = {}
    for p in sorted(folder.rglob("*")):
        if p.is_file():
            files[str(p.relative_to(folder))] = (p.stat().st_size, hashlib.sha256(p.read_bytes()).hexdigest())
    con = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    try:
        tables = [r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table' ORDER BY name")]
        dump = {t: sorted(map(repr, con.execute(f"SELECT * FROM {t}"))) for t in tables}
    finally:
        con.close()
    return {"files": files, "tables": dump}


def test_a7_show_formats_write_nothing_but_the_output_file(toy, tmp_path):
    lens, _ = toy
    state = tmp_path            # DB, home and files all live here; -o files go elsewhere
    outside = tmp_path.parent / (tmp_path.name + "-exports")
    outside.mkdir()
    db = Path(lens.store.path)
    before = _snapshot(state, db)
    for i, args in enumerate((["--format", "json"], ["--format", "toyfmt"], ["--evidence"], [])):
        assert show(lens, cat.ENDPOINT, *args).exit_code == 0
        assert show(lens, cat.ENDPOINT, *args, "-o", str(outside / f"o{i}")).exit_code == 0
    assert _snapshot(state, db) == before
    assert sorted(os.listdir(outside)) == ["o0", "o1", "o2", "o3"]


# ---------------------------------------------------------------- A8: D2
def test_a8_evidence_with_another_format_is_a_usage_error(catalogue, toy):
    lens, _ = toy
    for fmt in ("json", "toyfmt"):
        r = show(lens, cat.ENDPOINT, "--evidence", "--format", fmt)
        assert r.exit_code == 2 and "--evidence applies to --format text only" in r.stderr


# ---------------------------------------------------------------- A9: the shell (D7)
def test_a9_shell_use_then_show_formats(toy, tmp_path, monkeypatch):
    import io

    from modellens import shell as sh
    lens, _ = toy
    monkeypatch.setenv("MODELLENS_HISTORY", str(tmp_path / "hist"))
    out, err = io.StringIO(), io.StringIO()
    s = sh.Shell(lens, group=cli.main, out=out, err=err)
    target = tmp_path / "f.toy.json"
    assert s.run_lines([f"use {cat.ENDPOINT}", "show --format json"]) == 0, err.getvalue()
    assert json.loads(out.getvalue()[out.getvalue().index("{"):])["id"] == cat.ENDPOINT
    assert s.run_lines([f"use {cat.ENDPOINT}", f"show --format toyfmt -o {target}"]) == 0, err.getvalue()
    assert json.loads(target.read_text())["id"] == cat.ENDPOINT


def test_a9_shell_completion_offers_the_new_options(catalogue, tmp_path, monkeypatch):
    import io

    from prompt_toolkit.document import Document

    from modellens import shell as sh
    lens, _ = catalogue
    monkeypatch.setenv("MODELLENS_HISTORY", str(tmp_path / "hist"))
    s = sh.Shell(lens, group=cli.main, out=io.StringIO(), err=io.StringIO())
    s.refresh_cache()
    text = f"show {cat.ENDPOINT} -"
    got = [c.text.strip() for c in sh.make_completer(s).get_completions(Document(text, len(text)), None)]
    assert {"--format", "-o", "--overwrite"} <= set(got)


# ---------------------------------------------------------------- A10: doctor, REST /doctor, help
def test_a10_doctor_lists_exporters(toy):
    r = CliRunner().invoke(cli.main, ["doctor"], obj=toy[0])      # v0.33.1: never the checkout's ./modellens.db
    assert "exporters: " in r.output and "toyfmt (application/x-toy+json, .toy.json)" in r.output
    info = next(i for i in plugins.report() if i["name"] == "toyexport")
    assert {"name": "toyfmt", "media_type": "application/x-toy+json", "suffix": ".toy.json"} in info["exporters"]


def test_a10_rest_doctor_has_an_exporters_field(toy, monkeypatch):
    from starlette.testclient import TestClient

    from modellens.api import create_app
    lens, _ = toy
    monkeypatch.setenv("MODELLENS_TOKEN", "s3cret-token")
    c = TestClient(create_app(lens))
    d = c.get("/doctor", headers={"Authorization": "Bearer s3cret-token"}).json()
    entry = next(p for p in d["plugins"] if p["name"] == "toyexport")
    assert any(e["name"] == "toyfmt" for e in entry["exporters"])
    for key in ("name", "module", "status", "reason", "version", "dist", "path", "doctor", "notes"):
        assert key in entry


def test_a10_show_help_lists_formats_from_the_record(catalogue, monkeypatch):
    lens, _ = catalogue
    r = show(lens, "--help")
    assert "text (default), json" in " ".join(r.output.split()) and "toyfmt" not in r.output
    assert cli.JSON_NOTE in " ".join(r.output.split())
    use(monkeypatch, "plugin")
    r = show(lens, "--help")
    assert "toyfmt (toyexport)" in " ".join(r.output.split())
    use(monkeypatch, "dup_a", "dup_b")
    r = show(lens, "--help")
    assert "onlya (toydupa)" in " ".join(r.output.split()) and "dupfmt" not in r.output


# ---------------------------------------------------------------- A11: the surface
V0231_ALL = {"PLUGIN_API", "deps", "forensics", "paths", "procs", "quantformat", "refine", "tensorio", "train_data",
             "endpoint", "files", "evaluators", "runner", "scoring", "suites", "Cancelled", "Context", "run_streaming",
             "run_worker", "rebuild", "Evidence", "ModelProfile", "Target", "ModelLens", "NotFound", "redact", "Store",
             "require_ext", "SUPPORTED_APIS", "RequestPlan", "PlannedStage", "RequestRecord", "Veto", "guard",
             "mll_home", "request_scope", "data_dir", "PluginDataError",
             "signature_families", "PlanOnly", "plan_only", "stop_if_plan_only", "command_tree",
             "in_shell", "scrub"}


def test_a11_plugin_api_gains_exactly_exporter_and_export_context():
    # v0.25.0: core_version joins the v0.24.0 additions
    assert set(plugin_api.__all__) - V0231_ALL == {"Exporter", "ExportContext", "core_version",
                                                   "routing", "cap_request_option", "add_exposure",   # + v0.28.0
                                                   "known_values",   # + v0.30.1
                                                   "RefSource", "RefRows",   # + v0.31.0
                                                   "free_providers",   # + v0.35.1
                                                   "watchlist_stamp",   # + v0.38.0
                                                   "watchlist_rules", "watchlist_items", "special_context",   # + v0.40.0
                                                   "media_sniff", "MEDIA_MAX_FILE", "MEDIA_MAX_ATTACH",
                                                   "MEDIA_KINDS",   # + v0.41.1
                                                   "host_details", "host_stamp", "HOST_REGION_NOTE",   # + v0.42.1
                                                   "host_details_status",   # + v0.46.1
                                                   "endpoint_stats_status",   # v0.47.0
                                                   "KEYLESS_AUTH_NOT_LEARNED",   # + v0.47.1
                                                   "prompt_set_names",   # + v0.44.0
                                                   "endpoint_kind",   # + v0.44.2
                                                   "passive_record", "usage_fields", "key_alias",   # + v0.45.0
                                                   "profile_verdicts",   # + v0.50.0
                                                   "profile_inputs", "special_categories",
                                                   "endpoint_saved_counts", "location_key",     # + v0.54.0
                                                   "host_groups",     # + v0.66.0
                                                   "Setting", "SettingError", "plugin_settings", "plugin_settings_doc",
                                                   "set_plugin_setting", "reset_plugin_setting",     # + v0.67.0
                                                   "stored_key", "key_scope", "withheld_key_note"}   # + v0.68.0
    assert V0231_ALL <= set(plugin_api.__all__)
    assert plugin_api.PLUGIN_API == 2 and plugin_api.SUPPORTED_APIS == (1, 2)
    assert plugin_api.Exporter is hooks.Exporter and plugin_api.ExportContext is hooks.ExportContext
    assert "exporters" in plugins.V2_HOOKS and plugins.BUILTIN_FORMATS == ("text", "json")


# ---------------------------------------------------------------- fix round
def _case_insensitive(folder: Path) -> bool:
    probe = folder / "case-probe"
    probe.write_text("x")
    try:
        return (folder / "CASE-PROBE").exists()
    finally:
        probe.unlink()


@pytest.mark.parametrize("suffix", ["", "-wal", "-shm", "-journal", "-WAL"])
@pytest.mark.parametrize("overwrite", [False, True])
def test_r1_case_variant_of_the_catalogue_is_refused(catalogue, tmp_path, suffix, overwrite):
    """R1: on case-insensitive APFS (the macOS default) `CAT.DB --overwrite` named the open catalogue; a
    realpath string compare missed it. Skipped only on a case-sensitive volume."""
    lens, _ = catalogue
    if not _case_insensitive(tmp_path):
        pytest.skip("the temporary volume is case-sensitive: a case variant names another file")
    db = Path(lens.store.path)
    before = db.read_bytes()
    variant = db.with_name(db.name.upper() + suffix.upper())
    if suffix in ("-wal", "-WAL"):                   # an existing sidecar: identity, not only the name
        Path(str(db) + "-wal").write_bytes(b"sidecar")
    r = show(lens, cat.ENDPOINT, "--format", "json", "-o", str(variant), *(["--overwrite"] if overwrite else []))
    assert r.exit_code == 1 and "database" in r.stderr
    assert db.read_bytes() == before
    if suffix in ("-wal", "-WAL"):
        assert Path(str(db) + "-wal").read_bytes() == b"sidecar"
        Path(str(db) + "-wal").unlink()
    else:
        assert not [n for n in listing(db.parent) if n.lower() == (db.name + suffix).lower() and n != db.name]


def test_r1_hard_link_to_the_catalogue_is_refused(catalogue, tmp_path):
    lens, _ = catalogue
    db = Path(lens.store.path)
    other = tmp_path / "elsewhere"
    other.mkdir()
    alias = other / "innocent.json"
    os.link(db, alias)
    before = db.read_bytes()
    r = show(lens, cat.ENDPOINT, "--format", "json", "-o", str(alias), "--overwrite")
    assert r.exit_code == 1 and "database" in r.stderr and db.read_bytes() == before


@pytest.mark.parametrize("where", ["open", "write", "fsync", "replace-eperm", "replace-isdir"])
def test_r5_os_errors_in_the_writer_are_a_clean_exit_1(catalogue, tmp_path, monkeypatch, where):
    import errno
    lens, _ = catalogue
    out = tmp_path / "outdir"
    out.mkdir()
    target = out / "x.json"
    flags = []
    if where.startswith("replace"):
        target.write_text("old")
        flags = ["--overwrite"]
    real_open = os.open

    def open_(path, *a, **k):
        if Path(os.fsdecode(path)).name.startswith(".mll-export-"):
            raise OSError(errno.ENOSPC, "No space left on device")
        return real_open(path, *a, **k)

    def fail(*a, **k):
        raise OSError(errno.ENOSPC, "No space left on device")

    def replace_eperm(src, dst):
        raise PermissionError(errno.EPERM, "Operation not permitted")

    def replace_isdir(src, dst):
        raise IsADirectoryError(errno.EISDIR, "Is a directory")
    patch = {"open": ("open", open_), "write": ("write", fail), "fsync": ("fsync", fail),
             "replace-eperm": ("replace", replace_eperm), "replace-isdir": ("replace", replace_isdir)}[where]
    monkeypatch.setattr(os, *patch)
    r = show(lens, cat.ENDPOINT, "--format", "json", "-o", str(target), *flags)
    assert r.exit_code == 1 and r.exception is None or isinstance(r.exception, SystemExit)
    assert "cannot write" in r.stderr and "nothing written" in r.stderr and "Traceback" not in r.output
    assert listing(out) == (["x.json"] if flags else [])
    if flags:
        assert target.read_text() == "old"
