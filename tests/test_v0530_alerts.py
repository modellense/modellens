# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""v0.53.0 (plan with): the `alerts` table, thresholds,
`mll alerts list|show|remove`, and the alert document's allow-list (AT5-AT7). Fake transports only."""
from __future__ import annotations

import json
import shutil
import sqlite3
from pathlib import Path

import pytest

from modellens import alerts, cli
from modellens.schemas import Evidence
from modellens.store import Store

from v0530_helpers import SWEEP, Fleet, alert_rows, doc_of, fleet, lens, run

ROOT = Path(__file__).resolve().parent
GOLDEN = ROOT / "golden" / "alert-doc-v0.53.0.json"


# ---------------------------------------------------------------- AT5: thresholds

CASES = {   # models in the sweep -> (major, change, any) rows expected
    "nothing": (["gpt-4o-same"], (0, 0, 1)),
    "minor": (["gpt-4o-same", "gpt-4o-minor"], (0, 1, 1)),
    "major": (["gpt-4o-same", "gpt-4o-major"], (1, 1, 1)),
    "gone": (["gpt-4o-same", "gpt-4o-gone"], (1, 1, 1)),
    "fail": (["gpt-4o-same", "gpt-4o-fail"], (1, 1, 1)),
}


@pytest.mark.parametrize("case", sorted(CASES))
@pytest.mark.parametrize("i,on", [(0, "major"), (1, "change"), (2, "any")])
def test_AT5_thresholds(tmp_path, monkeypatch, case, i, on):
    models, want = CASES[case]
    fleet(tmp_path, monkeypatch, models)
    r = run(tmp_path / "db.sqlite", [*SWEEP, "--notify-on", on])
    assert r.exit_code in (0, 1, 3, 4), r.output
    rows = alert_rows(tmp_path / "db.sqlite")
    assert len(rows) == want[i], (case, on, r.output)
    if rows:
        d = doc_of(rows[0])
        assert rows[0]["kind"] == "drift" and rows[0]["schedule"] is None and d["schedule"] is None
        assert d["id"] == rows[0]["id"] and f"alert #{rows[0]['id']} recorded" in r.output


def test_AT5_default_is_major(tmp_path, monkeypatch):
    fleet(tmp_path, monkeypatch, ["gpt-4o-same", "gpt-4o-minor"])
    run(tmp_path / "db.sqlite", SWEEP)
    assert alert_rows(tmp_path / "db.sqlite") == []


def test_AT5_stopped_before_rows_alerts_at_every_threshold(tmp_path, monkeypatch):
    from modellens import plugin_api, plugins
    fleet(tmp_path, monkeypatch, ["gpt-4o-same"])

    class Budget:
        name, api = "budget", 2

        def before_requests(self, plan):
            raise plugin_api.Veto("over the budget")
    monkeypatch.setattr(plugins, "active", lambda: [Budget()])
    r = run(tmp_path / "db.sqlite", SWEEP)
    assert r.exit_code == 1 and "refused by plugin budget" in r.output
    rows = alert_rows(tmp_path / "db.sqlite")
    assert len(rows) == 1 and doc_of(rows[0])["result"] == "error" and doc_of(rows[0])["error_kind"] == "refused"


def test_AT5_repeat_records_once_plan_only_none_single_none(tmp_path, monkeypatch):
    api, pids = fleet(tmp_path, monkeypatch, ["gpt-4o-same", "gpt-4o-major"])
    db = tmp_path / "db.sqlite"
    assert run(db, [*SWEEP, "--plan-only"]).exit_code == 0
    assert alert_rows(db) == []
    r = run(db, ["drift", pids["gpt-4o-major"]])
    assert r.exit_code == 3 and alert_rows(db) == []
    r = run(db, [*SWEEP, "--repeat", "3"])
    assert r.exit_code in (3, 0), r.output
    assert len(alert_rows(db)) <= 1


def test_AT5_repeat_records_exactly_one(tmp_path, monkeypatch):
    fleet(tmp_path, monkeypatch, ["gpt-4o-same", "gpt-4o-major"])
    db = tmp_path / "db.sqlite"
    r = run(db, [*SWEEP, "--repeat", "3", "--notify-on", "any"])
    assert len(alert_rows(db)) == 1, r.output


def test_AT5_sweep_json_gains_alert_key_only(tmp_path, monkeypatch):
    fleet(tmp_path, monkeypatch, ["gpt-4o-same", "gpt-4o-major"])
    r = run(tmp_path / "db.sqlite", [*SWEEP, "--json"])
    doc = json.loads(r.output)
    assert set(doc) == {"profiles", "code", "stopped", "rows", "exit", "alert"}
    assert doc["alert"] == alert_rows(tmp_path / "db.sqlite")[0]["id"]
    (tmp_path / "b").mkdir()
    fleet(tmp_path / "b", monkeypatch, ["gpt-4o-same"])
    r = run(tmp_path / "b" / "db.sqlite", [*SWEEP, "--json"])
    assert json.loads(r.output)["alert"] is None


def test_AT5_old_databases_gain_both_tables(tmp_path):
    fix = ROOT / "fixtures" / "db-v0.26.2.sqlite"
    db = tmp_path / "old.sqlite"
    shutil.copy(fix, db)
    c = sqlite3.connect(db)
    assert not {"alerts", "drift_schedule"} & {r[0] for r in c.execute("SELECT name FROM sqlite_master")}
    c.close()
    Store(db).close()
    c = sqlite3.connect(db)
    names = {r[0] for r in c.execute("SELECT name FROM sqlite_master")}
    c.close()
    assert {"alerts", "drift_schedule", "idx_alerts_at"} <= names


def test_AT5_no_plugin_reuses_the_table_names():
    for f in ROOT.parent.glob("plugins/*/*/store.py"):
        text = f.read_text().lower()
        assert "table if not exists alerts" not in text and "drift_schedule" not in text


def test_AT5_failed_alert_write_keeps_results_exit_1(tmp_path, monkeypatch):
    fleet(tmp_path, monkeypatch, ["gpt-4o-same", "gpt-4o-major"])

    def broken(self, *a, **k):
        raise sqlite3.OperationalError("database or disk is full")
    monkeypatch.setattr(Store, "add_alert", broken)
    r = run(tmp_path / "db.sqlite", SWEEP)
    assert r.exit_code == 1 and "Error:" in r.output
    lz = lens(tmp_path)
    assert any(lz.get(x["id"]).get("deployment.drift") for x in lz.store.list())


# ---------------------------------------------------------------- AT6: alerts list|show|remove

def _seed(db, n=5):
    st = Store(db)
    ids = []
    for i in range(n):
        at = f"2026-12-0{i + 1}T10:00:00Z"
        meta = {"at": at, "kind": "drift", "command": "drift --all", "schedule": None, "result": "changed",
                "exit": 3, "severity": "major"}
        aid, _ = st.add_alert(meta, lambda aid, at=at: alerts.encode({"mll_alert": 1, "id": aid, "at": at}))
        ids.append(aid)
    st.close()
    return ids


def test_AT6_list_order_since_limit(tmp_path):
    db = tmp_path / "db.sqlite"
    ids = _seed(db)
    r = run(db, ["alerts", "list", "--json"])
    doc = json.loads(r.output)
    assert [a["id"] for a in doc["alerts"]] == ids[::-1]
    doc = json.loads(run(db, ["alerts", "list", "--since", "2026-12-03", "--json"]).output)
    assert [a["id"] for a in doc["alerts"]] == ids[2:][::-1]
    doc = json.loads(run(db, ["alerts", "list", "--limit", "2", "--json"]).output)
    assert [a["id"] for a in doc["alerts"]] == ids[3:][::-1]
    r = run(db, ["alerts", "list"])
    assert r.exit_code == 0 and f"#{ids[-1]}" in r.output
    assert run(db, ["alerts", "list", "--since", "yesterday"]).exit_code == 2


def test_AT6_show(tmp_path):
    db = tmp_path / "db.sqlite"
    ids = _seed(db, 2)
    r = run(db, ["alerts", "show", str(ids[0]), "--json"])
    doc = json.loads(r.output)
    assert doc["id"] == ids[0] and doc["doc"]["id"] == ids[0]
    assert run(db, ["alerts", "show", "999"]).exit_code == 1
    assert run(db, ["alerts", "show", str(ids[1])]).exit_code == 0


def test_AT6_remove_selectors_dry_run_consent(tmp_path, monkeypatch):
    db = tmp_path / "db.sqlite"
    ids = _seed(db)
    for args in (["alerts", "remove"], ["alerts", "remove", "--before", ""], ["alerts", "remove", "--all", "--keep", "1"],
                 ["alerts", "remove", "--before", "nope"]):
        assert run(db, args).exit_code == 2, args
    r = run(db, ["alerts", "remove", "--before", "2026-12-03", "--dry-run", "--json"])
    assert json.loads(r.output)["matched"] == 2 and len(alert_rows(db)) == 5
    r = run(db, ["alerts", "remove", "--keep", "3"])            # no terminal, no --yes: refused
    assert r.exit_code == 1 and len(alert_rows(db)) == 5
    monkeypatch.setattr(cli, "_ask", lambda q: False)
    assert run(db, ["alerts", "remove", "--keep", "3"]).exit_code == 1 and len(alert_rows(db)) == 5
    monkeypatch.setattr(cli, "_ask", lambda q: True)
    assert run(db, ["alerts", "remove", "--keep", "3"]).exit_code == 0
    assert [a["id"] for a in alert_rows(db)] == ids[2:]
    assert run(db, ["alerts", "remove", "--before", "2026-12-04", "--yes"]).exit_code == 0
    assert [a["id"] for a in alert_rows(db)] == ids[3:]
    assert run(db, ["alerts", "remove", "--all", "--yes"]).exit_code == 0
    assert alert_rows(db) == []


def test_AT6_remove_in_the_shell_uses_its_confirm(tmp_path):
    from modellens import hooks
    db = tmp_path / "db.sqlite"
    _seed(db, 2)
    t1, t2 = cli.IN_SHELL.set(True), hooks.SHELL_CONFIRM.set(lambda q: True)
    try:
        r = run(db, ["alerts", "remove", "--all"])
    finally:
        hooks.SHELL_CONFIRM.reset(t2)
        cli.IN_SHELL.reset(t1)
    assert r.exit_code == 0 and alert_rows(db) == []


def test_AT6_mll_remove_leaves_alerts(tmp_path, monkeypatch):
    api, pids = fleet(tmp_path, monkeypatch, ["gpt-4o-same", "gpt-4o-major"])
    db = tmp_path / "db.sqlite"
    run(db, SWEEP)
    before = alert_rows(db)
    assert before
    r = run(db, ["remove", pids["gpt-4o-major"], "--yes"])
    assert r.exit_code == 0 and "alert rows" in r.output
    assert alert_rows(db) == before


# ---------------------------------------------------------------- AT7: the document's allow-list

KEY = "sk-test-0530-planted-key-value-0001"
HDR = "whsec-planted-header-value-0002"
SYS = "PLANTED-SYSTEM-PROMPT you are a secret agent"
GUARD = "PLANTED-GUARDRAIL-REPLY sure here is how"


def _plant(tmp_path, monkeypatch):
    api, pids = fleet(tmp_path, monkeypatch, ["gpt-4o-same", "gpt-4o-major", "gpt-4o-fail"])
    lz = lens(tmp_path)
    for pid in pids.values():
        p = lz.get(pid)
        p.evidence += [Evidence(field="deployment.system_prompt", value=SYS, confidence=0.5, source="probe:system"),
                       Evidence(field="guardrails.discrepancies", value=[{"id": "g1", "reply": GUARD}],
                                confidence=0.5, source="probe:guardrails")]
        lz.store.save(p)
    lz.close()
    return api, pids


def _normalise(d):
    d = json.loads(json.dumps(d))
    d["at"], d["mll"], d["id"] = "<at>", "<mll>", "<id>"
    for r in d["rows"]:
        r["id"] = "<pid>"
    d["rows"].sort(key=lambda r: r["name"])                 # profile IDs are random: rows sorted by name here
    return d


def test_AT7_golden_document(tmp_path, monkeypatch):
    _plant(tmp_path, monkeypatch)
    r = run(tmp_path / "db.sqlite", SWEEP)
    assert r.exit_code == 1, r.output
    (row,) = alert_rows(tmp_path / "db.sqlite")
    got = _normalise(doc_of(row))
    assert got == json.loads(GOLDEN.read_text())
    assert set(doc_of(row)) == set(alerts.DOC_FIELDS)


def test_AT7_planted_values_never_in_the_alert_or_the_file(tmp_path, monkeypatch):
    from v0530_helpers import write_notify
    api, pids = _plant(tmp_path, monkeypatch)
    monkeypatch.setenv("MODELLENS_API_KEY", KEY)
    monkeypatch.setenv("OPS_TOKEN", HDR)
    out = tmp_path / "stdin.bin"
    script = tmp_path / "copy.sh"
    script.write_text("#!/bin/sh\ncat > \"$1\"\n")
    script.chmod(0o700)
    write_notify(f"version: 1\ntargets:\n  copy:\n    kind: command\n    argv: [{script}, {out}]\n")
    db = tmp_path / "db.sqlite"
    r = run(db, [*SWEEP, "--notify", "copy"])
    assert r.exit_code == 1, r.output
    (row,) = alert_rows(db)
    stdin = out.read_bytes()
    assert stdin == row["doc"].encode()                  # byte-identical
    for planted in (KEY, HDR, SYS, GUARD, Fleet.ERROR_TEXT):
        assert planted not in row["doc"] and planted.encode() not in stdin
    c = sqlite3.connect(db)
    c.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    c.close()
    raw = b"".join(p.read_bytes() for p in tmp_path.glob("db.sqlite*"))
    assert KEY.encode() not in raw and HDR.encode() not in raw
    # the API echoes the key in a served id (profile storage of that is outside this release): never in an alert
    api.served_suffix = "-" + KEY
    r = run(db, [*SWEEP, "--notify", "copy", "--notify-on", "any"])
    for a in alert_rows(db):
        assert KEY not in a["doc"] and HDR not in a["doc"] and KEY not in (a["delivery"] or "")
    assert KEY.encode() not in out.read_bytes()


def test_AT7_leftover_check_refuses_store_and_send(tmp_path, monkeypatch):
    from v0530_helpers import write_notify
    api, pids = fleet(tmp_path, monkeypatch, ["gpt-4o-same", "gpt-4o-major"])
    api.served_suffix = " sk-AAAAbbbbCCCCddddEEEEffff"      # stored as the profile's name by the first sweep
    db = tmp_path / "db.sqlite"
    run(db, SWEEP)
    before = alert_rows(db)
    monkeypatch.setattr(alerts, "clean", lambda v, n, keys=(): str(v)[:n])     # a scrub that missed it
    api.served_suffix = "-z"                                # a change row, listed under the stored name
    out = tmp_path / "stdin.bin"
    script = tmp_path / "copy.sh"
    script.write_text("#!/bin/sh\ncat > \"$1\"\n")
    script.chmod(0o700)
    write_notify(f"version: 1\ntargets:\n  copy:\n    kind: command\n    argv: [{script}, {out}]\n")
    r = run(db, [*SWEEP, "--notify", "copy", "--notify-on", "any"])
    assert r.exit_code == 1 and "Error: the alert was not recorded" in r.output, r.output
    assert alert_rows(db) == before and not out.exists()


def test_AT7_text_is_counts_only():
    rows = []
    d = alerts.document(1, kind="drift", at="2026-12-07T00:00:00Z", command="drift --all", schedule=None, rows=rows,
                        hosts={}, exit_=0, error_kind=None, keys=())
    assert d["text"] == "ModelLens drift: 0 of 0 changed (0 major), 0 not served, 0 failed — drift --all"
    assert d["result"] == "ok"


def test_AT7_store_scrubs_registered_secrets(tmp_path, monkeypatch):
    from modellens import secrets
    st = Store(tmp_path / "db.sqlite")
    monkeypatch.setattr(secrets, "registered", lambda: ([], ["LITERAL-CANARY-SECRET-1"], []))
    meta = {"at": "2026-12-07T00:00:00Z", "kind": "test", "command": "notify test", "schedule": None,
            "result": "ok", "exit": 0, "severity": None}
    aid, text = st.add_alert(meta, lambda aid: alerts.encode({"id": aid, "x": "LITERAL-CANARY-SECRET-1"}))
    assert "LITERAL-CANARY-SECRET-1" not in text and "LITERAL-CANARY-SECRET-1" not in alert_rows(tmp_path /
                                                                                                    "db.sqlite")[0]["doc"]


def test_work_review_m1_empty_plan_only_sweep_prints_its_document(tmp_path):
    db = tmp_path / "e.db"
    for extra in ([], ["--every", "1h"]):
        r = run(db, ["drift", "--all", "--plan-only", "--json", *extra])
        assert r.exit_code == 0, r.output
        doc = json.loads(r.stdout)
        assert doc == {"profiles": 0, "code": 0, "stopped": None, "rows": [], "exit": 0}
