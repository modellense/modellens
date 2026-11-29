# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""v0.22.0: `mll remove`, removing catalogue entries (plan v0.22.0 incl. its revisions after review).

Acceptance list 1-15 of the plan; the shell parts (12) are in tests/test_shell.py. Core only: plugins are off
(conftest), so the refusals here are the ones a catalogue without mll-modify gets."""
from __future__ import annotations

import hashlib
import json
import os
import signal
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from click.testing import CliRunner

from modellens import cli
from modellens import store as store_mod
from modellens.cli import main
from modellens.schemas import FieldResult, ModelProfile, Target
from modellens.service import Conflict, ModelLens, NotFound


# ---------------------------------------------------------------- fixtures
@pytest.fixture
def cat(tmp_path, monkeypatch):
    monkeypatch.setenv("MODELLENS_OUTPUT", str(tmp_path / "out"))
    monkeypatch.delenv("MODELLENS_DB", raising=False)
    db = tmp_path / "cat.db"
    lens = ModelLens(db, tmp_path / "out")
    yield {"tmp": tmp_path, "db": db, "lens": lens}
    lens.close()


def mk(lens, name, *, kind="endpoint", family="gpt", loc=None, pid=None, **lineage) -> ModelProfile:
    fields = {"identity.name": name, "identity.family": family}
    fields.update({f"lineage.{k}": v for k, v in lineage.items()})
    p = ModelProfile(target=Target(kind=kind, location=loc or f"http://127.0.0.1:9/{name}/v1", model_hint=name),
                     fields={k: FieldResult(value=v, confidence=1.0, sources=["user"]) for k, v in fields.items()})
    if pid:
        p.id = pid
    return lens.store.save(p)


def add_eval(lens, pid, n=1):
    for i in range(n):
        lens.store.save_eval(pid, {"suite": "s", "suite_sha256": "0" * 64, "settings": {"t": 0},
                                   "metrics": {"acc": 0.5}, "samples": [{"id": f"q{i}", "answer": "42"}]}, ["w"])


def add_job(lens, pid, status="done", *, stale=False, old_heartbeat=False):
    j = lens.store.create_job(pid, "quantize", {"bits": 8}, status, {"ok": 1})
    lens.store.update_job(j["id"], log_line="line one")
    if stale:          # an owner pid on this host that is not running
        import socket
        lens.store.execute("UPDATE jobs SET owner=? WHERE id=?", (f"{socket.gethostname()}:999999:dead0000", j["id"]))
    if old_heartbeat:
        old = (datetime.now(timezone.utc) - timedelta(seconds=store_mod.STALE_S + 60)).isoformat()
        lens.store.execute("UPDATE jobs SET heartbeat_at=? WHERE id=?", (old, j["id"]))
    return j["id"]


def rows(lens, table, pid=None):
    col = "id" if table == "profiles" else "profile_id"
    q = f"SELECT COUNT(*) AS n FROM {table}" + (f" WHERE {col}=?" if pid else "")
    return lens.store._conn.execute(q, (pid,) if pid else ()).fetchone()["n"]


def cli_run(cat, *args, input=None):
    r = CliRunner().invoke(main, ["--db", str(cat["db"]), "remove", *args], input=input, prog_name="mll")
    return r


def exists(cat, pid):
    return cat["lens"].store.get(pid) is not None


def sha(path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


# ---------------------------------------------------------------- 1. resolution
def test_1_exact_and_prefix_and_dedupe(cat):
    a = mk(cat["lens"], "a", pid="aaaa11112222")
    b = mk(cat["lens"], "b", pid="bbbb11112222")
    r = cli_run(cat, a.id, "bbbb", "bbbb1111", "--yes")
    assert r.exit_code == 0, r.output
    assert not exists(cat, a.id) and not exists(cat, b.id)
    assert r.stdout.count(f"removed {b.id}") == 1                   # full ID and prefixes count once
    assert "removed 2 profiles" in r.stdout


def test_1_ambiguous_unknown_and_mixed_remove_nothing(cat):
    mk(cat["lens"], "a", pid="cccc11112222")
    mk(cat["lens"], "b", pid="cccc33334444")
    good = mk(cat["lens"], "g", pid="dddd11112222")
    r = cli_run(cat, "cccc", "--yes")
    assert r.exit_code == 1 and "ambiguous model ID 'cccc': matches 2 profiles" in r.stderr
    assert "cccc11112222" in r.stderr and "cccc33334444" in r.stderr
    r = cli_run(cat, "ffffeeee", "--yes")
    assert r.exit_code == 1 and "no profile 'ffffeeee'" in r.stderr
    r = cli_run(cat, good.id, "cccc", "nothere", "--yes")                # every bad ID reported, nothing removed
    assert r.exit_code == 1 and "ambiguous model ID 'cccc'" in r.stderr and "no profile 'nothere'" in r.stderr
    assert "nothing removed" in r.stderr
    assert rows(cat["lens"], "profiles") == 3


def test_1_short_or_non_hex_prefix_refused(cat):
    mk(cat["lens"], "a", pid="eeee11112222")
    for v in ("eee", "EEEX", "ee%e", "eeee_"):
        r = cli_run(cat, v, "--yes")
        assert r.exit_code == 1, (v, r.output)
    assert rows(cat["lens"], "profiles") == 1


# ---------------------------------------------------------------- 2. IDs xor filters
def test_2_ids_with_filters_and_neither_are_usage_errors(cat):
    a = mk(cat["lens"], "a")
    for extra in (["--kind", "endpoint"], ["--family", "gpt"]):
        r = cli_run(cat, a.id, *extra, "--yes")
        assert r.exit_code == 2, r.output
    assert cli_run(cat, "--yes").exit_code == 2
    assert exists(cat, a.id)


@pytest.mark.parametrize("fam", [["--family", ""], ["--family", "  "], ["--family="]])
def test_2_B1_blank_family_is_a_usage_error(cat, fam):
    mk(cat["lens"], "a")
    mk(cat["lens"], "b", family="")
    before = sha(cat["db"])
    r = cli_run(cat, *fam, "--yes")
    assert r.exit_code == 2, r.output
    assert sha(cat["db"]) == before and rows(cat["lens"], "profiles") == 2


def test_2_kind_is_a_choice(cat):
    mk(cat["lens"], "a")
    assert cli_run(cat, "--kind", "", "--yes").exit_code == 2
    assert cli_run(cat, "--kind", "endpoints", "--yes").exit_code == 2
    assert rows(cat["lens"], "profiles") == 1


# ---------------------------------------------------------------- 3. filters
def test_3_family_exact_with_hint(cat):
    q = mk(cat["lens"], "q", family="qwen")
    r = cli_run(cat, "--family", "Qwen", "--yes")
    assert r.exit_code == 1 and "nothing to remove" in r.stderr
    assert "families are matched exactly; did you mean 'qwen'?" in r.stderr
    assert exists(cat, q.id)
    r = cli_run(cat, "--family", "mistral", "--yes")
    assert r.exit_code == 1 and "nothing to remove" in r.stderr and "did you mean" not in r.stderr


def test_3_kind_and_combined(cat, tmp_path):
    e1 = mk(cat["lens"], "e1", family="gpt")
    e2 = mk(cat["lens"], "e2", family="llama")
    f1 = mk(cat["lens"], "f1", kind="file", family="llama", loc=str(tmp_path / "f1"))
    r = cli_run(cat, "--family", "llama", "--kind", "endpoint", "--yes")
    assert r.exit_code == 0, r.output
    assert not exists(cat, e2.id) and exists(cat, e1.id) and exists(cat, f1.id)
    r = cli_run(cat, "--kind", "endpoint", "--yes")
    assert r.exit_code == 0 and not exists(cat, e1.id) and exists(cat, f1.id)


# ---------------------------------------------------------------- 4. summary and escaping
def test_4_summary_counts_children_and_escape(cat):
    lens = cat["lens"]
    evil = "\x1b[31mred\rname‮"
    p = mk(lens, evil, loc="http://127.0.0.1:9/\x1b[2Jv1")
    mk(lens, "child", parent=p.id)
    add_eval(lens, p.id, 2)
    add_job(lens, p.id, "done")
    lens.store.save(lens.store.get(p.id))            # a second history entry
    r = cli_run(cat, p.id, "--dry-run")
    assert r.exit_code == 1                           # the child would refuse it
    out = r.stdout
    assert "\x1b" not in out and "\r" not in out and "‮" not in out
    assert "\\x1b[31mred\\rname\\u202e" in out and "\\x1b[2Jv1" in out
    assert "history 2, eval runs 2, jobs 1" in out
    child = next(x for x in lens.store.list() if x["name"] == "child")
    assert f"children: {child['id']} (lineage.parent)" in out
    assert "not touched" in out and "plugin records" in out
    lst = CliRunner().invoke(main, ["--db", str(cat["db"]), "list"])
    assert "\x1b" not in lst.stdout and "\r" not in lst.stdout and "\\x1b[31mred" in lst.stdout


def test_4_list_output_unchanged_for_plain_text(cat):
    p = mk(cat["lens"], "plain-name", family="llama", loc="http://127.0.0.1:9/v1")
    lst = CliRunner().invoke(main, ["--db", str(cat["db"]), "list"])
    assert lst.stdout == f"{p.id}  endpoint llama      {'plain-name':<40} http://127.0.0.1:9/v1\n"


# ---------------------------------------------------------------- 5. dry run (M3: no write of its own)
def test_5_dry_run_writes_nothing(cat):
    lens = cat["lens"]
    p = mk(lens, "a")
    add_eval(lens, p.id)
    add_job(lens, p.id, "done")
    before_changes = lens.store._conn.total_changes
    lens.removal_summary([p.id])
    lens.store.removal_record(p.id)
    assert lens.store._conn.total_changes == before_changes
    before = (sha(cat["db"]), os.stat(cat["db"]).st_mtime_ns)
    r = cli_run(cat, p.id, "--dry-run")
    assert r.exit_code == 0, r.output
    assert p.id in r.stdout and "would be removed" in r.stdout          # dry run: the summary is the result
    assert (sha(cat["db"]), os.stat(cat["db"]).st_mtime_ns) == before
    assert exists(cat, p.id)


def test_5_dry_run_json(cat):
    p = mk(cat["lens"], "a")
    add_eval(cat["lens"], p.id)
    r = cli_run(cat, p.id, "--dry-run", "--json")
    assert r.exit_code == 0, r.output
    doc = json.loads(r.stdout)
    assert doc["dry_run"] is True and doc["stopped"] is None
    assert [x["profile"]["id"] for x in doc["removed"]] == [p.id]
    assert doc["removed"][0]["evals"][0]["samples"]
    assert p.id in r.stderr                                             # the summary went to stderr
    assert exists(cat, p.id)


# ---------------------------------------------------------------- 6. consent
def test_6_one_shot_without_terminal_needs_yes(cat):
    p = mk(cat["lens"], "a")
    r = cli_run(cat, p.id)
    assert r.exit_code == 1 and "remove needs --yes when there is no terminal to confirm on" in r.stderr
    assert exists(cat, p.id)
    r = cli_run(cat, p.id, "-y")
    assert r.exit_code == 0 and not exists(cat, p.id)


@pytest.mark.parametrize("answer,removed", [("n\n", False), ("\n", False), ("", False), ("y\n", True),
                                            ("yes\n", True)])
def test_6_terminal_question(cat, monkeypatch, answer, removed):
    monkeypatch.setattr(cli, "_isatty", lambda stream: True)
    monkeypatch.delenv("TERM", raising=False)
    p = mk(cat["lens"], "a")
    r = cli_run(cat, p.id, input=answer)
    assert "Remove 1 profile?" in r.stderr
    assert r.stderr.index(p.id) < r.stderr.index("Remove 1 profile?")   # M1: summary on the question's stream
    assert p.id not in r.stdout.replace(f"removed {p.id}", "")
    assert exists(cat, p.id) is not removed
    assert r.exit_code == (0 if removed else 1), r.output
    if not removed:
        assert "nothing removed" in r.stderr and "Aborted" not in r.output


def test_6_terminal_needs_stdin_and_stderr_and_term(cat, monkeypatch):
    p = mk(cat["lens"], "a")
    monkeypatch.setattr(cli, "_isatty", lambda stream: True)
    monkeypatch.setenv("TERM", "dumb")
    assert cli_run(cat, p.id, input="y\n").exit_code == 1
    monkeypatch.delenv("TERM")
    monkeypatch.setattr(cli, "_isatty", lambda stream: stream is not cli.sys.stderr)
    assert cli_run(cat, p.id, input="y\n").exit_code == 1
    assert exists(cat, p.id)


def test_6_ctrl_c_at_the_question_is_not_confirmed(cat, monkeypatch):
    monkeypatch.setattr(cli, "_isatty", lambda stream: True)
    monkeypatch.delenv("TERM", raising=False)

    def boom(*a, **k):
        raise KeyboardInterrupt
    monkeypatch.setattr(cli.click, "confirm", boom)
    p = mk(cat["lens"], "a")
    r = cli_run(cat, p.id, "--json")
    assert r.exit_code == 1 and "nothing removed" in r.stderr
    assert json.loads(r.stdout)["stopped"] == "not confirmed"
    assert exists(cat, p.id)


def test_6_shell_confirm_hook_and_shell_r(cat, tmp_path, monkeypatch):
    import io

    from modellens import shell as sh
    lens = cat["lens"]
    a, b, c, d = (mk(lens, x) for x in "abcd")
    s = sh.Shell(lens, group=main, out=io.StringIO(), err=io.StringIO())
    asked = []
    s.confirm = lambda q: asked.append(q) or False
    assert s.execute(f"remove {a.id}") == 1 and exists(cat, a.id) and asked == ["Remove 1 profile?"]
    s.confirm = lambda q: True
    assert s.execute(f"remove {a.id}") == 0 and not exists(cat, a.id)
    # `shell -r` / piped: no confirm hook -> --yes required, even with a terminal on stdin
    monkeypatch.setattr(cli, "_isatty", lambda stream: True)
    rc = tmp_path / "rm.mll"
    rc.write_text(f"remove {b.id}\n")
    r = CliRunner().invoke(main, ["--db", str(cat["db"]), "shell", "-r", str(rc)], input="y\n")
    assert r.exit_code == 1 and "remove needs --yes" in r.output and exists(cat, b.id)
    rc.write_text(f"remove {b.id} --yes\n")
    r = CliRunner().invoke(main, ["--db", str(cat["db"]), "shell", "-r", str(rc)])
    assert r.exit_code == 0, r.output
    assert not exists(cat, b.id)


# ---------------------------------------------------------------- 8. children
def test_8_parent_refused_then_forced(cat):
    lens = cat["lens"]
    assert os.environ["MODELLENS_PLUGINS"] == "none"          # the refusals need no plugin
    parent = mk(lens, "parent")
    child = mk(lens, "child", parent=parent.id)
    r = cli_run(cat, parent.id, "--yes")
    assert r.exit_code == 1 and exists(cat, parent.id)
    assert f"refused: {parent.id} is the lineage parent of {child.id} (use --force to keep the children with a " \
           "removed parent)" in r.stderr
    before = lens.store._conn.execute("SELECT data FROM profiles WHERE id=?", (child.id,)).fetchone()["data"]
    r = cli_run(cat, parent.id, "--yes", "--force")
    assert r.exit_code == 0, r.output
    assert not exists(cat, parent.id)
    assert lens.store._conn.execute("SELECT data FROM profiles WHERE id=?", (child.id,)).fetchone()["data"] == before
    show = CliRunner().invoke(main, ["--db", str(cat["db"]), "show", child.id])
    assert f"{parent.id} (removed)" in show.stdout


def test_8_base_profile_and_together(cat):
    lens = cat["lens"]
    base = mk(lens, "base")
    merged = mk(lens, "merged", base_profile=base.id)
    r = cli_run(cat, base.id, "--yes")
    assert r.exit_code == 1 and "lineage base profile of" in r.stderr
    r = cli_run(cat, base.id, merged.id, "--yes", "--json")        # both in one command, no --force
    assert r.exit_code == 0, r.output
    doc = json.loads(r.stdout)
    assert [x["profile"]["id"] for x in doc["removed"]] == [merged.id, base.id]     # children first


def test_8_order_and_cycle(cat):
    lens = cat["lens"]
    a = mk(lens, "a")
    b = mk(lens, "b", parent=a.id)
    c = mk(lens, "c", parent=b.id)
    order = [x["id"] for x in lens.removal_summary([a.id, c.id, b.id])]
    assert order == [c.id, b.id, a.id]
    x = mk(lens, "x", pid="aaaa00000001", parent="aaaa00000002")
    y = mk(lens, "y", pid="aaaa00000002", parent="aaaa00000001")
    assert [s["id"] for s in lens.removal_summary([x.id, y.id])] == [x.id, y.id]
    for pid in (x.id, y.id):
        lens.remove(pid, along=(x.id, y.id))
    assert not exists(cat, x.id) and not exists(cat, y.id)


def test_8_corrupt_rows_never_crash(cat):
    lens = cat["lens"]
    p = mk(lens, "p")
    lens.store.execute("INSERT INTO profiles (id, kind, location, name, family, data) VALUES (?,?,?,?,?,?)",
                       ("bad000000001", "file", "/x", "bad", "", '{"lineage.parent": "' + p.id + '", oops'))
    assert lens.removal_summary([p.id])[0]["children"] == []
    lens.remove(p.id)
    lens.remove("bad000000001")                     # a corrupt profile itself can be removed
    assert rows(lens, "profiles") == 0


# ---------------------------------------------------------------- 9. jobs
def test_9_live_job_refuses_even_with_force(cat):
    lens = cat["lens"]
    p = mk(lens, "p")
    jid = add_job(lens, p.id, "running")
    r = cli_run(cat, p.id, "--yes", "--force", "--json")
    assert r.exit_code == 1 and exists(cat, p.id)
    doc = json.loads(r.stdout)
    assert doc["stopped"] == "refused" and doc["refused"][0]["jobs"] == [jid]
    with pytest.raises(Conflict) as ei:
        lens.remove(p.id, force=True)
    assert ei.value.jobs == [jid]


def test_9_child_named_by_live_lineage_job(cat):
    lens = cat["lens"]
    parent = mk(lens, "parent")
    jid = add_job(lens, parent.id, "running")
    child = mk(lens, "child", parent=parent.id, job=jid)
    r = cli_run(cat, child.id, "--yes")
    assert r.exit_code == 1 and exists(cat, child.id) and jid in r.stderr


def test_9_stale_jobs_go_with_the_profile(cat):
    lens = cat["lens"]
    p = mk(lens, "p")
    stale = add_job(lens, p.id, "running", stale=True)     # interrupted by the command's own ModelLens()
    late = add_job(lens, p.id, "queued", old_heartbeat=True)  # went stale after construction: not live
    assert lens.removal_summary([p.id])[0]["live_jobs"] == []
    r = cli_run(cat, p.id, "--yes", "--json")
    assert r.exit_code == 0, r.output
    jobs = json.loads(r.stdout)["removed"][0]["jobs"]
    assert {j["id"] for j in jobs} == {stale, late}
    assert all("log" in j for j in jobs) and rows(lens, "jobs", p.id) == 0


def test_9_service_stale_after_construction(cat):
    lens = cat["lens"]
    p = mk(lens, "p")
    add_job(lens, p.id, "running", old_heartbeat=True)
    rec = lens.remove(p.id)
    assert len(rec["jobs"]) == 1


# ---------------------------------------------------------------- 10. races
def test_10_gone_between_summary_and_transaction(cat, monkeypatch):
    lens = cat["lens"]
    a, b = mk(lens, "a"), mk(lens, "b")
    orig = ModelLens.removal_summary

    def summary_then_delete(self, pids):
        out = orig(self, pids)
        lens.store.delete(a.id)
        return out
    monkeypatch.setattr(ModelLens, "removal_summary", summary_then_delete)
    r = cli_run(cat, a.id, b.id, "--yes", "--json")
    assert r.exit_code == 0, r.output
    doc = json.loads(r.stdout)
    assert doc["already_gone"] == [a.id] and [x["profile"]["id"] for x in doc["removed"]] == [b.id]
    assert f"already gone {a.id}" in r.stderr


def test_10_new_child_stops_the_run(cat, monkeypatch):
    lens = cat["lens"]
    a, b, c = mk(lens, "a", pid="1000000000aa"), mk(lens, "b", pid="1000000000bb"), mk(lens, "c", pid="1000000000cc")
    orig = ModelLens.removal_summary

    def summary_then_child(self, pids):
        out = orig(self, pids)
        mk(lens, "newchild", parent=b.id)
        return out
    monkeypatch.setattr(ModelLens, "removal_summary", summary_then_child)
    r = cli_run(cat, a.id, b.id, c.id, "--yes", "--json")
    assert r.exit_code == 1
    doc = json.loads(r.stdout)
    assert doc["stopped"] == "refused" and [x["profile"]["id"] for x in doc["removed"]] == [a.id]
    assert not exists(cat, a.id) and exists(cat, b.id) and exists(cat, c.id)    # c is not removed either


def test_10_locked_database_stops(cat, monkeypatch):
    lens = cat["lens"]
    a, b = mk(lens, "a", pid="2000000000aa"), mk(lens, "b", pid="2000000000bb")
    orig = ModelLens.remove

    def locked_second(self, pid, **kw):
        if pid == b.id:
            raise sqlite3.OperationalError("database is locked")
        return orig(self, pid, **kw)
    monkeypatch.setattr(ModelLens, "remove", locked_second)
    r = cli_run(cat, a.id, b.id, "--yes")
    assert r.exit_code == 1
    assert "database is locked (is `mll serve` writing?); removed 1 of 2" in r.stderr
    assert f"removed {a.id}" in r.stdout and exists(cat, b.id)


def test_10_interrupt_inside_transaction_rolls_back(cat, monkeypatch):
    lens = cat["lens"]
    p = mk(lens, "p")
    add_eval(lens, p.id)
    orig = store_mod.Store._delete_rows

    def delete_then_interrupt(self, pid):
        orig(self, pid)
        raise KeyboardInterrupt
    monkeypatch.setattr(store_mod.Store, "_delete_rows", delete_then_interrupt)
    with pytest.raises(KeyboardInterrupt):
        lens.remove(p.id)
    assert exists(cat, p.id) and rows(lens, "evals", p.id) == 1
    assert not lens.store._conn.in_transaction
    r = cli_run(cat, p.id, "--yes", "--json")
    assert r.exit_code == 130
    assert json.loads(r.stdout)["stopped"] == "interrupted" and exists(cat, p.id)


def test_10_failed_commit_rolls_back(cat, monkeypatch):
    lens = cat["lens"]
    p = mk(lens, "p")

    def fail(self):
        raise sqlite3.OperationalError("database is locked")
    monkeypatch.setattr(store_mod.Store, "_commit", fail)
    with pytest.raises(sqlite3.OperationalError):
        lens.remove(p.id)
    assert exists(cat, p.id) and not lens.store._conn.in_transaction
    monkeypatch.undo()
    lens.remove(p.id)
    assert not exists(cat, p.id)


def test_10_ctrl_c_after_commit_is_reported(cat, monkeypatch):
    lens = cat["lens"]
    a, b = mk(lens, "a", pid="3000000000aa"), mk(lens, "b", pid="3000000000bb")
    orig = ModelLens.remove

    def remove_then_sigint(self, pid, **kw):
        rec = orig(self, pid, **kw)
        signal.getsignal(signal.SIGINT)(signal.SIGINT, None)      # Ctrl-C lands right after the COMMIT
        return rec
    monkeypatch.setattr(ModelLens, "remove", remove_then_sigint)
    before = signal.getsignal(signal.SIGINT)
    r = cli_run(cat, a.id, b.id, "--yes", "--json")
    assert r.exit_code == 130
    doc = json.loads(r.stdout)
    assert [x["profile"]["id"] for x in doc["removed"]] == [a.id] and doc["stopped"] == "interrupted"
    assert not exists(cat, a.id) and exists(cat, b.id)
    assert signal.getsignal(signal.SIGINT) is before


# ---------------------------------------------------------------- 11. --json
def test_11_json_full_records(cat):
    lens = cat["lens"]
    p = mk(lens, "p")
    add_eval(lens, p.id)
    add_job(lens, p.id, "done")
    r = cli_run(cat, p.id, "--yes", "--json")
    assert r.exit_code == 0, r.output
    doc = json.loads(r.stdout)                       # stdout is one JSON document
    assert set(doc) == {"dry_run", "removed", "already_gone", "refused", "errors", "stopped"}
    rec = doc["removed"][0]
    assert rec["profile"]["id"] == p.id and rec["profile"]["fields"]["identity.name"]["value"] == "p"
    assert rec["history"][0]["data"]["id"] == p.id and rec["history"][0]["ts"]
    assert rec["evals"][0]["samples"] == [{"id": "q0", "answer": "42"}]
    assert rec["jobs"][0]["log"].startswith("line one")
    assert p.id in r.stderr                          # summary and removed lines on stderr


def test_11_json_on_error_paths(cat):
    r = cli_run(cat, "nothere", "--yes", "--json")
    assert r.exit_code == 1
    doc = json.loads(r.stdout)
    assert doc["removed"] == [] and doc["errors"] and "no profile 'nothere'" in doc["errors"][0]
    p = mk(cat["lens"], "p")
    r = cli_run(cat, p.id, "--json")
    assert r.exit_code == 1 and json.loads(r.stdout)["stopped"] == "no terminal"


# ---------------------------------------------------------------- service API
def test_service_remove_and_notfound(cat):
    lens = cat["lens"]
    p = mk(lens, "p")
    rec = lens.remove(p.id)
    assert rec["profile"]["id"] == p.id
    with pytest.raises(NotFound):
        lens.remove(p.id)
    assert not issubclass(Conflict, ValueError)


# ---------------------------------------------------------------- 13. REST
def test_13_rest_delete(cat, monkeypatch):
    from starlette.routing import Route
    from starlette.testclient import TestClient

    from modellens.api import create_app
    lens = cat["lens"]
    app = create_app(lens)
    route = next(r for r in app.routes if isinstance(r, Route) and "DELETE" in (r.methods or ()))
    assert route.path == "/models/{model_id}"
    c = TestClient(app)
    p = mk(lens, "p", pid="4000000000aa")
    add_eval(lens, p.id, 2)
    add_job(lens, p.id, "done")
    child = mk(lens, "child", parent=p.id)
    r = c.delete(f"/models/{p.id}")
    assert r.status_code == 409 and r.json()["children"] == [{"id": child.id, "field": "lineage.parent"}]
    assert c.delete(f"/models/{p.id}?force=yes").status_code == 409          # only true|1
    assert c.delete("/models/4000").status_code == 404                        # no prefixes in REST
    assert c.delete("/models/nothere").status_code == 404
    r = c.delete(f"/models/{p.id}?force=true")
    assert r.status_code == 200 and r.json() == {"deleted": p.id, "history": 1, "evals": 2, "jobs": 1}
    assert rows(lens, "evals", p.id) == 0 and rows(lens, "jobs", p.id) == 0
    q = mk(lens, "q")
    jid = add_job(lens, q.id, "running")
    r = c.delete(f"/models/{q.id}?force=1")
    assert r.status_code == 409 and r.json()["jobs"] == [jid] and "error" in r.json()
    orig = ModelLens.remove

    def locked(self, pid, **kw):
        raise sqlite3.OperationalError("database is locked")
    monkeypatch.setattr(ModelLens, "remove", locked)
    r = c.delete(f"/models/{child.id}")
    assert r.status_code == 503 and r.json() == {"error": "database is locked"}
    monkeypatch.setattr(ModelLens, "remove", orig)


# ---------------------------------------------------------------- 14. help
def test_14_help(cat):
    db = ["--db", str(cat["db"])]                    # the group callback opens the catalog before a subcommand's --help
    r = CliRunner().invoke(main, [*db, "--help"])
    core = r.output.split("Core:")[1].split("\n\n")[0]
    assert "  remove " in core
    r = CliRunner().invoke(main, [*db, "list", "--help"])
    text = " ".join(r.output.split("Options:")[0].split())
    assert text.endswith("Remove entries with `mll remove MODEL_ID` (see `mll remove --help`).")
    r = CliRunner().invoke(main, [*db, "remove", "--help"])
    assert "MODEL_ID" in r.output and "--dry-run" in r.output and "--force" in r.output


# ---------------------------------------------------------------- work review fixes (F2-F6, FLD wording)
@pytest.mark.parametrize("exc,code,stopped", [(KeyboardInterrupt, 130, "interrupted"), (RuntimeError("boom"), 1, "error")])
def test_F2_interrupt_or_error_before_the_loop(cat, monkeypatch, exc, code, stopped):
    p = mk(cat["lens"], "a")

    def fail(self, pids):
        raise exc
    monkeypatch.setattr(ModelLens, "removal_summary", fail)
    r = cli_run(cat, p.id, "--yes", "--json")
    assert r.exit_code == code
    doc = json.loads(r.stdout.split("\nAborted!")[0])
    assert doc["stopped"] == stopped and doc["removed"] == []
    assert "Aborted!" not in r.output and exists(cat, p.id)


def test_F3_removed_only_for_an_id_shape(cat):
    lens = cat["lens"]
    a = mk(lens, "a", parent="not-an-id")
    b = mk(lens, "b", parent="abcdef012345", base_profile="ABCDEF012345")
    out = CliRunner().invoke(main, ["--db", str(cat["db"]), "show", a.id]).stdout
    assert "not-an-id (not in the catalogue)" in out and "(removed)" not in out
    out = CliRunner().invoke(main, ["--db", str(cat["db"]), "show", b.id]).stdout
    assert "abcdef012345 (removed)" in out and "ABCDEF012345 (not in the catalogue)" in out


def test_F4_rest_hint_names_the_query_parameter(cat):
    from starlette.testclient import TestClient

    from modellens.api import create_app
    lens = cat["lens"]
    c = TestClient(create_app(lens))
    p = mk(lens, "p")
    mk(lens, "child", parent=p.id)
    msg = c.delete(f"/models/{p.id}").json()["error"]
    assert "?force=true" in msg and "--force" not in msg
    q = mk(lens, "q")
    add_job(lens, q.id, "running")
    msg = c.delete(f"/models/{q.id}?force=true").json()["error"]
    assert "--force" not in msg and "?force=true" in msg


def test_F5_usage_shows_zero_or_more_ids(cat):
    r = CliRunner().invoke(main, ["--db", str(cat["db"]), "remove", "--help"], prog_name="mll")
    assert "Usage: mll remove [OPTIONS] [MODEL_ID]..." in r.output


def test_F6_family_hint_lists_every_case_variant(cat):
    mk(cat["lens"], "a", family="qwen")
    mk(cat["lens"], "b", family="Qwen")
    r = cli_run(cat, "--family", "QWEN", "--yes")
    assert r.exit_code == 1 and "did you mean 'Qwen' or 'qwen'?" in r.stderr


def test_FLD_base_profile_wording_is_neutral(cat):
    lens = cat["lens"]
    base = mk(lens, "base")
    merged = mk(lens, "merged", base_profile=base.id)
    r = cli_run(cat, base.id, "--yes")
    assert r.exit_code == 1
    assert f"refused: {base.id} is the lineage base profile of {merged.id} (use --force to keep the profiles that " \
           "name it as lineage.parent/base_profile)" in r.stderr
    assert "removed parent" not in r.stderr


# ---------------------------------------------------------------- 7. cascade and what is never touched
def test_7_cascade_and_untouched(cat, tmp_path, monkeypatch):
    lens = cat["lens"]
    home = tmp_path / "home"
    monkeypatch.setenv("MODELLENS_HOME", str(home))
    wdir = tmp_path / "weights"
    wdir.mkdir()
    (wdir / "model.safetensors").write_bytes(b"\x00weights\x01")
    ledger = home / "cost" / "ledger.sqlite"
    ledger.parent.mkdir(parents=True)
    ledger.write_bytes(b"ledger-bytes")
    p = mk(lens, "victim", kind="file", loc=str(wdir))
    other = mk(lens, "other")
    for pid in (p.id, other.id):
        add_eval(lens, pid, 2)
        add_job(lens, pid, "done")
    lens.store.ensure_schema("CREATE TABLE IF NOT EXISTS toy_gates (child_id TEXT, parent_id TEXT);")
    lens.store.execute("INSERT INTO toy_gates VALUES (?,?)", (p.id, other.id))
    hashes = (sha(wdir / "model.safetensors"), sha(ledger))
    other_data = lens.store._conn.execute("SELECT data FROM profiles WHERE id=?", (other.id,)).fetchone()["data"]
    r = cli_run(cat, p.id, "--yes")
    assert r.exit_code == 0, r.output
    for t in ("profiles", "history", "evals", "jobs"):
        assert rows(lens, t, p.id) == 0, t
    assert rows(lens, "history", other.id) == 1 and rows(lens, "evals", other.id) == 2
    assert rows(lens, "jobs", other.id) == 1
    assert rows(lens, "toy_gates") == 1
    assert (sha(wdir / "model.safetensors"), sha(ledger)) == hashes
    assert lens.store._conn.execute("SELECT data FROM profiles WHERE id=?", (other.id,)).fetchone()["data"] == \
        other_data
    assert f"removed {p.id} file" in r.stdout
    assert "removed 1 profile (1 history entry, 2 eval runs, 1 job)" in r.stdout
