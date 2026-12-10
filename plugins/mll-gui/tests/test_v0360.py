# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""mll-gui 0.36.0 (plan and 7): `import aimap` through
New analysis → Import scan: POST /api/import/dry-run {paths} → a one-time token bound to the files' identity and the
reported sha256 → POST /api/import/confirm {token} (`--expect-sha256`). Refusals name the field and a fixed reason, never
the path. `import aimap` leaves Commands (/api/run, /api/plan → 403). The page side is in tests/js/v0360.test.js."""
from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

import gfix

ROOT = Path(__file__).resolve().parents[1]
CHANGED = "The files changed since the dry run. Run the dry run again."

# small AIMap records (copies of the shapes in the core's tests/test_v0490_aimap.py)
OPENAI = {"id": "e2", "ip": "198.51.100.9", "port": 8000, "protocol": "openai_compat", "framework": "vLLM",
          "model": "Qwen/Qwen2.5-7B-Instruct", "auth_status": "api_key_weak",
          "tools": [{"name": "Qwen/Qwen2.5-7B-Instruct", "parameters": {"owned_by": "vllm"}}],
          "last_seen": "2026-03-02T00:00:00+00:00"}
OLLAMA = {"id": "e1", "ip": "203.0.113.7", "port": 11434, "url": "http://203.0.113.7:11434/api/tags",
          "protocol": "ollama", "framework": "Ollama", "model": "llama3:8b", "auth_status": "none",
          "tools": [{"name": "llama3:8b", "parameters": {"family": "llama"}}], "last_seen": "2026-03-01T10:00:00Z"}
GRADIO = {"id": "e5", "ip": "192.0.2.2", "port": 7860, "protocol": "gradio"}
SHA = "ab" * 32


def lines(*docs) -> str:
    return "".join(json.dumps(d) + "\n" for d in docs)


def dry_doc(sha=SHA, dry=True):
    return {"aimap_import_version": 1, "tool": "aimap", "dry_run": dry, "sha256": sha,
            "files": [{"name": "a.jsonl", "shape": "lines", "records": 2, "llm_records": 1, "sha256": "cd" * 32}],
            "records": 2, "counts": {"new": 1, "updated": 0, "unchanged": 0}, "skipped": {"not an LLM server": 1},
            "profiles": [{"status": "new", "id": None, "location": "http://198.51.100.9:8000/v1",
                          "model": "Qwen/Qwen2.5-7B-Instruct"}]}


def wait_job(c, job):
    since = 0
    for _ in range(40):                            # each turn is the job's own long-poll (wait=25), never a sleep
        st, j = c.jget(f"/api/jobs/{job}?since={since}&wait=25")
        assert st == 200
        since = j["next"]
        if j["done"]:
            return j
    raise AssertionError("the job did not end")


@pytest.fixture
def rec_served(lens):
    rec = gfix.Recorder()
    rec.job_doc = lambda job: dry_doc(dry="--dry-run" in job.args)
    app, srv, client = gfix.serve(lens, rec)
    yield app, rec, client
    gfix.stop(srv)


@pytest.fixture
def real(lens, tmp_path):
    """The job slot runs the real `mll` (this interpreter) on the test's catalogue and home."""
    from mll_gui import jobs
    env = {k: v for k, v in os.environ.items() if not k.startswith("MODELLENS_")}
    env.update({"MODELLENS_HOME": str(tmp_path / "home"), "MODELLENS_DB": os.path.abspath(str(lens.store.path)),
                "MODELLENS_PLUGINS": "none"})
    runner = jobs.Runner(env=env, cwd=str(tmp_path), capture_timeout=60)
    app, srv, c = gfix.serve(lens, runner, tree=gfix.real_tree())
    yield app, c
    gfix.stop(srv)


@pytest.fixture
def scan(tmp_path):
    d = tmp_path / "scans"
    d.mkdir()
    f = d / "a.jsonl"
    f.write_text(lines(OPENAI, GRADIO))
    return f


def dry(c, *paths):
    st, d = c.jpost("/api/import/dry-run", {"paths": [str(p) for p in paths]})
    assert st == 200, d
    return d, wait_job(c, d["job"])


# ---------------------------------------------------------------- test 6: dry run → token → confirm (real mll)
def test_dry_run_then_confirm_imports_with_the_real_cli(real, scan, tmp_path):
    app, c = real
    second = scan.parent / "b.json"
    second.write_text(json.dumps([OLLAMA]))
    started, j = dry(c, scan, second)
    assert started["cmdline"].startswith("mll import aimap --dry-run --json --")
    assert j["exit"] == 0 and isinstance(j.get("token"), str) and j["token"]
    s = j["summary"]
    assert s["counts"] == {"new": 2, "updated": 0, "unchanged": 0} and s["skipped"] == {"not an LLM server": 1}
    assert [f["name"] for f in s["files"]] == ["a.jsonl", "b.json"] and s["files"][0]["llm_records"] == 1
    assert {p["location"] for p in s["profiles"]} == {"http://198.51.100.9:8000/v1", "http://203.0.113.7:11434"}
    assert app.reads.ids() == set()                                    # the dry run wrote nothing
    assert s["dry_run"] is True                                        # browser check: the page captions it
    st, d = c.jpost("/api/import/confirm", {"token": j["token"]})
    assert st == 200, d
    assert "--expect-sha256=" in d["cmdline"] and "--dry-run" not in d["cmdline"]
    done = wait_job(c, d["job"])
    assert done["exit"] == 0 and not done.get("error"), done
    assert done["summary"]["dry_run"] is False and done["summary"]["counts"]["new"] == 2
    locs = {m["location"] for m in app.reads.models()}
    assert {"http://198.51.100.9:8000/v1", "http://203.0.113.7:11434"} <= locs
    st, d = c.jpost("/api/import/confirm", {"token": j["token"]})       # a token is used once
    assert st == 403


def test_core_exit_2_is_the_changed_sentence_with_the_real_cli(real, scan):
    """The core's own re-check (G1): the bytes change without the identity check seeing it (same size, mtime put back)."""
    app, c = real
    _, j = dry(c, scan)
    st0 = os.stat(scan)
    data = scan.read_bytes().replace(b"198.51.100.9", b"198.51.100.8")
    with open(scan, "r+b") as f:                    # same inode, same size
        f.write(data)
    os.utime(scan, ns=(st0.st_atime_ns, st0.st_mtime_ns))
    st, d = c.jpost("/api/import/confirm", {"token": j["token"]})
    assert st == 200, d
    done = wait_job(c, d["job"])
    assert done["exit"] == 2 and done["error"] == CHANGED
    assert app.reads.ids() == set()


# ---------------------------------------------------------------- test 6: changed files → 409, nothing run
def test_replaced_file_new_inode_is_409_and_nothing_runs(rec_served, scan):
    app, rec, c = rec_served
    _, j = dry(c, scan)
    assert rec.started[-1][:5] == ["import", "aimap", "--dry-run", "--json", "--"]
    n = len(rec.started)
    tmp = scan.parent / "new.jsonl"
    tmp.write_text(scan.read_text())
    os.replace(tmp, scan)                          # same bytes, a new inode
    st, d = c.jpost("/api/import/confirm", {"token": j["token"]})
    assert st == 409 and d["error"] == CHANGED and len(rec.started) == n
    st, d = c.jpost("/api/import/confirm", {"token": j["token"]})     # the token went with it
    assert st == 403 and len(rec.started) == n


def test_edited_file_is_409_and_nothing_runs(rec_served, scan):
    app, rec, c = rec_served
    _, j = dry(c, scan)
    n = len(rec.started)
    with open(scan, "a") as f:
        f.write(json.dumps(OLLAMA) + "\n")
    st, d = c.jpost("/api/import/confirm", {"token": j["token"]})
    assert st == 409 and d["error"] == CHANGED and len(rec.started) == n


def test_file_now_a_symlink_is_409(rec_served, scan):
    app, rec, c = rec_served
    _, j = dry(c, scan)
    n = len(rec.started)
    keep = scan.parent / "kept.jsonl"
    os.rename(scan, keep)
    os.symlink(keep, scan)
    st, d = c.jpost("/api/import/confirm", {"token": j["token"]})
    assert st == 409 and d["error"] == CHANGED and len(rec.started) == n
    assert str(keep) not in json.dumps(d) and str(scan) not in json.dumps(d)


def test_confirm_runs_expect_sha256_and_token_is_one_time(rec_served, scan):
    app, rec, c = rec_served
    _, j = dry(c, scan)
    assert j["summary"]["counts"]["new"] == 1 and j["summary"]["profiles"][0]["model"] == "Qwen/Qwen2.5-7B-Instruct"
    st, d = c.jpost("/api/import/confirm", {"token": j["token"]})
    assert st == 200
    assert rec.started[-1] == ["import", "aimap", "--json", f"--expect-sha256={SHA}", "--", os.path.realpath(scan)]
    wait_job(c, d["job"])
    n = len(rec.started)
    for tok in (j["token"], "nope", None, 5):
        st, d = c.jpost("/api/import/confirm", {"token": tok})
        assert st == 403
    assert len(rec.started) == n
    st, d = c.jpost("/api/import/confirm", {"token": "x", "paths": ["/etc/hosts"]})
    assert st == 400                                                    # token only


def test_core_exit_2_is_mapped(rec_served, scan):
    app, rec, c = rec_served
    _, j = dry(c, scan)
    rec.job_code = 2
    rec.job_lines = [("err", "Error: the files changed since the dry run (their sha256 differs); nothing imported")]
    st, d = c.jpost("/api/import/confirm", {"token": j["token"]})
    assert st == 200
    done = wait_job(c, d["job"])
    assert done["exit"] == 2 and done["error"] == CHANGED


def test_dry_run_without_a_digest_gives_no_token(rec_served, scan):
    app, rec, c = rec_served
    rec.job_doc = lambda job: dict(dry_doc(), sha256="not-hex")
    _, j = dry(c, scan)
    assert "token" not in j and j["error"]
    rec.job_doc = None
    rec.job_code = 1
    rec.job_lines = [("err", "Error: a.jsonl: not JSON (nothing imported)")]
    _, j = dry(c, scan)
    assert "token" not in j and "not JSON" in j["error"]


def test_busy_slot_is_409(rec_served, scan):
    app, rec, c = rec_served
    rec.hold = True
    st, d = c.jpost("/api/import/dry-run", {"paths": [str(scan)]})
    assert st == 200
    st, d = c.jpost("/api/import/dry-run", {"paths": [str(scan)]})
    assert st == 409
    rec.release()


# ---------------------------------------------------------------- test 6: refusals name the field, never the value
def test_refusals_name_the_field_and_a_fixed_reason(rec_served, tmp_path, scan):
    from modellens.plugin_api import mll_home
    app, rec, c = rec_served
    home = Path(mll_home())
    home.mkdir(parents=True, exist_ok=True)
    inhome = home / "scan.jsonl"
    inhome.write_text(lines(OPENAI))
    link = tmp_path / "link.jsonl"
    os.symlink(scan, link)
    folder = tmp_path / "afolder"
    folder.mkdir()
    big = tmp_path / "big.jsonl"
    with open(big, "wb") as f:
        f.truncate(64 * 1024 * 1024 + 1)
    gone = tmp_path / "gone.jsonl"
    cases = [(str(inhome), "inside mll's home"), (str(link), "a symbolic link"), (str(folder), "not a regular file"),
             ("scans/a.jsonl", "not absolute"), (str(big), "larger than 64 MiB"), (str(gone), "does not exist"),
             (str(scan) + "\n", "NUL, CR and LF are not allowed"), ("", "a path is needed"), (5, "a path is needed")]
    for value, reason in cases:
        st, d = c.jpost("/api/import/dry-run", {"paths": [str(scan), value]})
        assert st == 400, (value, d)
        assert d["error"] == f"paths[1]: {reason}", d
        text = json.dumps(d)
        if isinstance(value, str) and value.strip():
            assert value.strip() not in text and os.path.realpath(value.strip()) not in text
        assert str(scan) not in text
    st, d = c.jpost("/api/import/dry-run", {"paths": [str(scan), str(scan)]})
    assert st == 400 and d["error"] == "paths[1]: the same file as paths[0]"
    for bad in ([], [str(scan)] * 9, "x", None):
        st, d = c.jpost("/api/import/dry-run", {"paths": bad})
        assert st == 400 and d["error"].startswith("paths:")
    st, d = c.jpost("/api/import/dry-run", {"paths": [str(scan)], "max": 3})
    assert st == 400
    assert rec.started == []


# ---------------------------------------------------------------- test 7: import aimap left Commands
def test_import_aimap_is_refused_on_run_and_plan(gui, scan):
    from mll_gui import introspect
    assert introspect.EXCLUDED_SUB[("import", "aimap")] == "owned by New analysis → Import scan (#/new)"
    for route in ("/api/run", "/api/plan"):
        st, d = gui.jpost(route, {"path": ["import", "aimap"], "values": {"files": [str(scan)]}})
        assert st == 403, (route, d)
        assert "Import scan" in d["error"]


def test_routes_are_post_only_and_listed():
    from mll_gui import server
    assert server.IMPORT_ROUTES == {"/api/import/dry-run": "dry_run", "/api/import/confirm": "confirm"}


def test_get_on_import_routes_is_405(gui):
    for route in ("/api/import/dry-run", "/api/import/confirm"):
        st, _, _ = gui.get(route)
        assert st == 405


def test_foreign_origin_is_refused(gui, scan):
    st, _, _ = gui.post("/api/import/dry-run", {"paths": [str(scan)]}, headers={"Origin": "http://evil.example"})
    assert st == 403


# ---------------------------------------------------------------- packaging
def test_scripts_changelog_and_requirement():
    from mll_gui import server
    js = (ROOT / "mll_gui" / "static" / "newanalysis.js").read_text()
    for route in server.IMPORT_ROUTES:
        assert route in js
    for banned in ("innerHTML", "outerHTML", "insertAdjacentHTML", "setTimeout", "setInterval", "requestAnimationFrame"):
        assert banned not in js
    log = (ROOT / "CHANGELOG.md").read_text()
    sect = log.split("## [0.36.0]", 1)[1].split("\n## [", 1)[0]
    assert sum(1 for ln in sect.splitlines() if ln.startswith("- ")) <= 5
    assert "modellens>=0.59.0" in (ROOT / "pyproject.toml").read_text()
