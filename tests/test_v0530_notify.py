# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""v0.53.0 (plan with): delivery targets from
`$MODELLENS_HOME/notify.yaml` (webhook, command), `mll notify list|test`, the plan's `notify` object, help, shell rows
(AT8-AT11). The webhook stub is a loopback HTTPS server with a self-signed certificate (the 0.52.0 pattern)."""
from __future__ import annotations

import hashlib
import json
import time
from pathlib import Path

import pytest

from modellens import cli, notify, shell

from v0530_helpers import (SWEEP, FakeTime, Hook, alert_rows, doc_of, fleet, home, hook_notify, patch_loop, run,
                           write_notify)

KEY = "sk-test-0530-endpoint-key-0000001"
HDR = "whsec-0530-header-value-000002"
SLACK = "SLACKSECRETPATH0123"


@pytest.fixture
def hook(tmp_path):
    h = Hook(tmp_path)
    yield h
    h.stop()


# ---------------------------------------------------------------- notify.yaml reader (S5, M9, m6, B1)

def test_reader_refusals_name_the_field_never_the_value(tmp_path, monkeypatch):
    secret_url = "https://hooks.example.com/services/SECRETVALUE"
    cases = {
        "version: 2\ntargets: {}\n": "version",
        f"version: 1\ntargets:\n  ops:\n    kind: webhook\n    url: http://hooks.example.com/SECRETVALUE\n": "url",
        f"version: 1\ntargets:\n  ops:\n    kind: webhook\n    url: http://localhost:9/SECRETVALUE\n": "url",
        f"version: 1\ntargets:\n  ops:\n    kind: webhook\n    url: {secret_url}?SECRETVALUE=1\n": "url",
        f"version: 1\ntargets:\n  ops:\n    kind: webhook\n    url: https://u:SECRETVALUE@h.example.com/\n": "url",
        f"version: 1\ntargets:\n  ops:\n    kind: webhook\n    url: {secret_url}\n    header: Cookie\n"
        "    header_env: X\n": "header",
        f"version: 1\ntargets:\n  ops:\n    kind: webhook\n    url: {secret_url}\n    header: Authorization\n"
        "    header_env: MODELLENS_API_KEY\n": "header_env",
        f"version: 1\ntargets:\n  ops:\n    kind: webhook\n    url: {secret_url}\n    header: Authorization\n": "header_env",
        f"version: 1\ntargets:\n  beef:\n    kind: webhook\n    url: {secret_url}\n": "beef",
        f"version: 1\ntargets:\n  ops:\n    kind: email\n": "kind",
        f"version: 1\ntargets:\n  ops:\n    kind: webhook\n    url: {secret_url}\n    extra: SECRETVALUE\n": "extra",
        "version: 1\ntargets:\n  ops: &a\n    kind: webhook\n  o2: *a\n": "anchors",
        "version: 1\ntargets:\n  ops:\n    kind: command\n    argv: [relative/prog]\n": "argv",
        "version: 1\ntargets:\n" + "".join(f"  t{i}:\n    kind: webhook\n    url: {secret_url}\n" for i in range(9)):
            "targets",
    }
    for text, field in cases.items():
        write_notify(text)
        with pytest.raises(notify.NotifyFileError) as e:
            notify.load()
        assert field in str(e.value), (text, str(e.value))
        assert "SECRETVALUE" not in str(e.value)


def test_reader_file_rules(tmp_path):
    p = write_notify("version: 1\ntargets: {}\n", mode=0o640)
    with pytest.raises(notify.NotifyFileError, match="0600"):
        notify.load()
    p.chmod(0o600)
    assert notify.load() == {}
    real = tmp_path / "real.yaml"
    real.write_text("version: 1\ntargets: {}\n")
    real.chmod(0o600)
    p.unlink()
    p.symlink_to(real)
    with pytest.raises(notify.NotifyFileError):
        notify.load()
    p.unlink()
    p.write_bytes(b"version: 1\n" + b"#" * 17000)
    p.chmod(0o600)
    with pytest.raises(notify.NotifyFileError, match="16 KiB"):
        notify.load()
    p.unlink()
    assert notify.load() == {}                              # no file: no targets


def test_reader_command_program_rules(tmp_path):
    prog = tmp_path / "prog.sh"
    prog.write_text("#!/bin/sh\n")
    prog.chmod(0o720)
    write_notify(f"version: 1\ntargets:\n  c:\n    kind: command\n    argv: [{prog}]\n")
    with pytest.raises(notify.NotifyFileError, match="argv"):
        notify.load()
    prog.chmod(0o700)
    assert notify.load()["c"].argv == [str(prog)]
    write_notify(f"version: 1\ntargets:\n  c:\n    kind: command\n    argv: [{tmp_path}]\n")
    with pytest.raises(notify.NotifyFileError, match="argv"):
        notify.load()


def test_header_env_never_a_plugin_secret_name(tmp_path):
    write_notify("version: 1\ntargets:\n  ops:\n    kind: webhook\n    url: https://h.example.com/x\n"
                 "    header: X-Api-Key\n    header_env: MODELLENS_AA_API_KEY\n")
    with pytest.raises(notify.NotifyFileError, match="header_env"):
        notify.load()


# ---------------------------------------------------------------- AT8: webhook

def test_AT8_one_post_json_header_from_env_no_key(tmp_path, monkeypatch, hook):
    fleet(tmp_path, monkeypatch, ["gpt-4o-same", "gpt-4o-major"])
    hook_notify(hook, monkeypatch, header=True)
    monkeypatch.setenv("MODELLENS_API_KEY", KEY)
    monkeypatch.setenv("OPS_TOKEN", HDR)
    db = tmp_path / "db.sqlite"
    r = run(db, [*SWEEP, "--notify", "ops"])
    assert r.exit_code == 3, r.output
    assert len(hook.requests) == 1
    req = hook.requests[0]
    assert req["headers"]["Content-Type"] == "application/json"
    assert req["headers"]["Authorization"] == HDR
    assert KEY not in json.dumps(req["headers"]) and KEY.encode() not in req["body"]
    (row,) = alert_rows(db)
    assert req["body"] == row["doc"].encode()
    assert json.loads(row["delivery"]) == [{"target": "ops", "kind": "webhook", "sent": True, "error_kind": None}]
    assert "delivered to ops" in r.output
    assert SLACK not in r.output


@pytest.mark.parametrize("status", [301, 302, 307])
def test_AT8_redirect_not_followed(tmp_path, monkeypatch, hook, status):
    fleet(tmp_path, monkeypatch, ["gpt-4o-same", "gpt-4o-major"])
    hook_notify(hook, monkeypatch)
    hook.status = status
    r = run(tmp_path / "db.sqlite", [*SWEEP, "--notify", "ops"])
    assert r.exit_code == 3                                  # a failed delivery never changes the exit by default
    assert len(hook.requests) == 1
    (row,) = alert_rows(tmp_path / "db.sqlite")
    assert json.loads(row["delivery"])[0]["error_kind"] == "redirect"
    assert "notify: ops: redirect" in r.output and SLACK not in r.output
    r = run(tmp_path / "db.sqlite", [*SWEEP, "--notify", "ops", "--notify-required", "--notify-on", "any"])
    assert r.exit_code == 1


def test_AT8_http_error_and_refused(tmp_path, monkeypatch, hook):
    fleet(tmp_path, monkeypatch, ["gpt-4o-same", "gpt-4o-major"])
    hook_notify(hook, monkeypatch)
    hook.status = 500
    run(tmp_path / "db.sqlite", [*SWEEP, "--notify", "ops"])
    assert json.loads(alert_rows(tmp_path / "db.sqlite")[0]["delivery"])[0]["error_kind"] == "http 500"
    hook.stop()
    t = notify.load()["ops"]
    assert notify.deliver(t, b"{}", key=None) == {"target": "ops", "kind": "webhook", "sent": False,
                                                  "error_kind": "refused"}


@pytest.mark.quiet
def test_AT8_timeout(tmp_path, monkeypatch, hook):
    hook_notify(hook, monkeypatch)
    hook.delay = 2.0
    monkeypatch.setattr(notify, "WEBHOOK_TIMEOUT", 0.3)
    t0 = time.monotonic()
    out = notify.deliver(notify.load()["ops"], b"{}", key=None)
    assert out["error_kind"] == "timeout" and time.monotonic() - t0 < 1.9


def test_AT8_tls_failure(tmp_path, monkeypatch, hook):
    hook_notify(hook, monkeypatch)
    monkeypatch.delenv("REQUESTS_CA_BUNDLE")
    assert notify.deliver(notify.load()["ops"], b"{}", key=None)["error_kind"] == "tls"


def test_AT8_large_document_cut_by_rows(tmp_path, monkeypatch, hook):
    from modellens import alerts
    from modellens.drift import Result, SweepRow
    rows = []
    for i in range(50):
        res = Result(pid=f"{i:012x}", code=3, changes=[{"signal": "served id", "from": "a" * 200, "to": "b" * 200,
                                                         "severity": "major"}] * 8,
                     unchanged=[], not_compared=[], listing_info={})
        rows.append(SweepRow(f"{i:012x}", "n" * 100, "drift", 3, result=res))
    d = alerts.document(7, kind="drift", at="2026-12-07T00:00:00Z", command="drift --all", schedule="6h", rows=rows,
                        hosts={}, exit_=3, error_kind=None, keys=())
    data = alerts.encode(d)
    assert len(data) <= alerts.MAX_BYTES and d["truncated"] is True and 0 < len(d["rows"]) < 50
    assert d["counts"]["changed"] == 50


@pytest.mark.parametrize("value", ["a\r\nX-Evil: 1", "tab\tvalue", KEY, "prefix-" + KEY])
def test_AT8_bad_header_values_refused(tmp_path, monkeypatch, hook, value):
    hook_notify(hook, monkeypatch, header=True)
    monkeypatch.setenv("OPS_TOKEN", value)
    out = notify.deliver(notify.load()["ops"], b"{}", key=KEY)
    assert out["error_kind"] == "header" and hook.requests == []


def test_AT8_missing_header_env_refused(tmp_path, monkeypatch, hook):
    hook_notify(hook, monkeypatch, header=True)
    monkeypatch.delenv("OPS_TOKEN", raising=False)
    assert notify.deliver(notify.load()["ops"], b"{}", key=None)["error_kind"] == "header"


def test_AT8_slack_path_never_shown(tmp_path, monkeypatch, hook):
    hook_notify(hook, monkeypatch, header=True)
    monkeypatch.setenv("OPS_TOKEN", HDR)
    db = tmp_path / "db.sqlite"
    outs = [run(db, ["notify", "list"]), run(db, ["notify", "list", "--json"]), run(db, ["notify", "test", "ops"]),
            run(db, ["notify", "test", "ops", "--plan-only"]), run(db, ["notify", "test", "ops", "--plan-only", "--json"])]
    (row,) = alert_rows(db)
    outs.append(run(db, ["alerts", "show", str(row["id"])]))
    outs.append(run(db, ["alerts", "show", str(row["id"]), "--json"]))
    outs.append(run(db, ["alerts", "list", "--json"]))
    for r in outs:
        assert r.exit_code == 0, r.output
        assert SLACK not in r.output and HDR not in r.output
    assert f"https://127.0.0.1:{hook.port}" in outs[0].output
    raw = b"".join(p.read_bytes() for p in home().rglob("*") if p.is_file() and p.name != "notify.yaml")
    assert SLACK.encode() not in raw and SLACK.encode() not in (tmp_path / "db.sqlite").read_bytes()


def test_AT8_notify_test_records_and_sends(tmp_path, monkeypatch, hook):
    hook_notify(hook, monkeypatch)
    db = tmp_path / "db.sqlite"
    r = run(db, ["notify", "test", "ops"])
    assert r.exit_code == 0, r.output
    (row,) = alert_rows(db)
    d = doc_of(row)
    assert row["kind"] == "test" and d["kind"] == "test" and d["rows"] == [] and d["command"] == "notify test"
    assert hook.requests[0]["body"] == row["doc"].encode()
    hook.status = 500
    r = run(db, ["notify", "test", "ops"])
    assert r.exit_code == 1 and "http 500" in r.output
    assert run(db, ["notify", "test", "nope"]).exit_code == 2


def test_AT8_sender_is_not_the_chat_client(monkeypatch, tmp_path, hook):
    from modellens import hooks
    seen = []
    monkeypatch.setattr(hooks, "after", lambda *a, **k: seen.append(a))
    hook_notify(hook, monkeypatch)
    notify.deliver(notify.load()["ops"], b"{}", key=None)
    assert seen == [] and len(hook.requests) == 1
    with hooks.local_only("export"):
        with pytest.raises(hooks.LocalOnlyBreach):
            notify.deliver(notify.load()["ops"], b"{}", key=None)
    tok = hooks.PLAN_ONLY.set(True)
    try:
        with pytest.raises(hooks.PlanOnlyBreach):
            notify.deliver(notify.load()["ops"], b"{}", key=None)
    finally:
        hooks.PLAN_ONLY.reset(tok)
    assert len(hook.requests) == 1


# ---------------------------------------------------------------- AT9: command target

def _script(tmp_path, body, mode=0o700):
    p = tmp_path / "t.sh"
    p.write_text("#!/bin/sh\n" + body)
    p.chmod(mode)
    return p


def test_AT9_no_shell_env_allow_list_exit_recorded(tmp_path, monkeypatch):
    monkeypatch.setenv("MODELLENS_API_KEY", KEY)
    out, envf = tmp_path / "in.bin", tmp_path / "env.txt"
    prog = _script(tmp_path, 'cat > "$1"; env > "$2"; printf %s "$3" > "$2.arg"; exit 3\n')
    write_notify(f"version: 1\ntargets:\n  c:\n    kind: command\n    argv: [{prog}, {out}, {envf}, '$(id)']\n")
    res = notify.deliver(notify.load()["c"], b'{"a":1}', key=KEY)
    assert res == {"target": "c", "kind": "command", "sent": False, "error_kind": "exit 3"}
    assert out.read_bytes() == b'{"a":1}'
    names = {ln.split("=", 1)[0] for ln in envf.read_text().splitlines() if "=" in ln}
    assert names <= {"PATH", "HOME", "LANG", "TZ", "PWD", "SHLVL", "_", "OLDPWD"}
    assert KEY not in envf.read_text() and "MODELLENS" not in envf.read_text()
    assert (tmp_path / "env.txt.arg").read_text() == "$(id)"


@pytest.mark.quiet
def test_AT9_time_limit_kills_the_group(tmp_path, monkeypatch):
    pidf = tmp_path / "pid"
    prog = _script(tmp_path, f'sleep 30 &\necho $! > {pidf}\nwait\n')
    write_notify(f"version: 1\ntargets:\n  c:\n    kind: command\n    argv: [{prog}]\n")
    monkeypatch.setattr(notify, "COMMAND_TIMEOUT", 2.0)
    t0 = time.monotonic()
    res = notify.deliver(notify.load()["c"], b"{}", key=None)
    assert res["error_kind"] == "timeout" and time.monotonic() - t0 < 8
    if not pidf.exists():                       # a loaded machine: the group was killed before the shell forked
        return
    child = int(pidf.read_text())
    import subprocess
    st = subprocess.run(["ps", "-o", "stat=", "-p", str(child)], capture_output=True, text=True, timeout=10).stdout
    assert st.strip() in ("", "Z", "Z+")


def test_AT9_program_changed_after_load_refused(tmp_path):
    prog = _script(tmp_path, "exit 0\n")
    write_notify(f"version: 1\ntargets:\n  c:\n    kind: command\n    argv: [{prog}]\n")
    t = notify.load()["c"]
    prog.chmod(0o722)
    assert notify.deliver(t, b"{}", key=None)["error_kind"] == "refused"


# ---------------------------------------------------------------- AT10: the plan

def _snapshot(*folders) -> dict:
    out = {}
    for f in folders:
        for p in sorted(Path(f).rglob("*")):
            if p.is_file():
                out[str(p)] = hashlib.sha256(p.read_bytes()).hexdigest()
    return out


def test_AT10_plan_lines_and_document(tmp_path, monkeypatch, hook):
    api, pids = fleet(tmp_path, monkeypatch, ["gpt-4o-same", "gpt-4o-major"])
    hook_notify(hook, monkeypatch, header=True)
    db = tmp_path / "db.sqlite"
    before = _snapshot(tmp_path, home())
    r = run(db, [*SWEEP, "--plan-only"])
    assert r.exit_code == 0, r.output
    assert "alerts: recorded in the catalogue at --notify-on major" in r.output
    r = run(db, [*SWEEP, "--plan-only", "--every", "15m", "--notify", "ops", "--notify-on", "change"])
    assert r.exit_code == 0, r.output
    assert "alerts: recorded in the catalogue at --notify-on change" in r.output
    assert f'notify: webhook "ops" → https://127.0.0.1:{hook.port} (host only)' in r.output
    assert "credentials: header from $OPS_TOKEN; the endpoint key never" in r.output
    assert "every: 15m; next run: due now" in r.output
    assert "plan only: nothing was sent" in r.output and SLACK not in r.output
    rj = run(db, [*SWEEP, "--plan-only", "--every", "15m", "--notify", "ops", "--json"])
    doc = json.loads(rj.output)
    n = doc["notify"]
    assert n["notify_on"] == "major" and n["alerts"] == "catalogue" and n["required"] is False
    (t,) = n["targets"]
    assert t == {"kind": "webhook", "name": "ops", "to": f"https://127.0.0.1:{hook.port}",
                 "credentials": "header from $OPS_TOKEN", "requests": "1 POST ≤ 64 KiB if an alert is recorded",
                 "fields": list(notify.FIELDS)}
    assert doc["every"] == {"interval": "15m", "next_run": "due now"}
    assert all(s["name"] != "notify" for x in doc["targets"] for s in x["stages"])     # not a request stage
    assert _snapshot(tmp_path, home()) == before                                       # no lock file, no row
    assert api.log == [] and hook.requests == []


def test_AT10_request_sequence_unchanged_by_every_and_notify(tmp_path, monkeypatch, hook):
    models = ["gpt-4o-same", "gpt-4o-major"]
    (tmp_path / "a").mkdir()
    (tmp_path / "b").mkdir()
    api_a, _ = fleet(tmp_path / "a", monkeypatch, models)
    run(tmp_path / "a" / "db.sqlite", SWEEP)
    seq_a = sorted(json.dumps([m, u, b], sort_keys=True) for m, u, b in api_a.log)
    api_b, _ = fleet(tmp_path / "b", monkeypatch, models)
    hook_notify(hook, monkeypatch)
    patch_loop(monkeypatch, FakeTime(), stop_after_waits=1)
    r = run(tmp_path / "b" / "db.sqlite", [*SWEEP, "--every", "1h", "--notify", "ops", "--no-chat-check"])   # v0.54.0
    assert r.exit_code == 130, r.output
    assert sorted(json.dumps([m, u, b], sort_keys=True) for m, u, b in api_b.log) == seq_a
    assert len(api_b.log) == len(api_a.log)
    assert len(hook.requests) == 1


def test_AT10_next_run_from_the_schedule_row(tmp_path, monkeypatch):
    from modellens import every
    from v0530_helpers import lens
    fleet(tmp_path, monkeypatch, ["gpt-4o-same"])
    lz = lens(tmp_path)
    lz.store.schedule_started("all", 3600, every.iso(time.time() - 600))
    lz.close()
    r = run(tmp_path / "db.sqlite", [*SWEEP, "--plan-only", "--every", "1h"])
    assert "every: 1h; next run: 20" in r.output and "UTC" in r.output


def test_AT10_notify_test_plan_only(tmp_path, monkeypatch, hook):
    hook_notify(hook, monkeypatch)
    db = tmp_path / "db.sqlite"
    run(db, ["alerts", "list"])                               # the catalogue exists (start-up housekeeping)
    before = _snapshot(tmp_path, home())
    r = run(db, ["notify", "test", "ops", "--plan-only"])
    assert r.exit_code == 0, r.output
    assert "plan only: nothing was sent" in r.output and "local model" not in r.output
    assert f'notify: webhook "ops" → https://127.0.0.1:{hook.port}' in r.output
    doc = json.loads(run(db, ["notify", "test", "ops", "--plan-only", "--json"]).output)
    assert doc["notify"]["targets"][0]["name"] == "ops" and doc["targets"] == []
    assert hook.requests == [] and _snapshot(tmp_path, home()) == before


def test_AT10_schedules_listing(tmp_path, monkeypatch):
    from modellens import every
    from v0530_helpers import lens
    db = tmp_path / "db.sqlite"
    lz = lens(tmp_path)
    lz.store.schedule_started("all", 3600, every.iso(1_800_000_000))
    lz.store.schedule_finished("all", every.iso(1_800_000_100), 3)
    lz.close()
    doc = json.loads(run(db, ["drift", "--schedules", "--json"]).output)
    assert doc["schedules"][0]["key"] == "all" and doc["schedules"][0]["every"] == "1h"
    assert doc["schedules"][0]["last_exit"] == 3
    r = run(db, ["drift", "--schedules"])
    assert r.exit_code == 0 and "all" in r.output and "1h" in r.output
    assert run(db, ["drift", "--schedules", "--all"]).exit_code == 2


# ---------------------------------------------------------------- AT11: help, shell, request commands

def test_AT11_rows_and_request_commands():
    assert "alerts" in shell.CORE_TABLE and "notify" in shell.CORE_TABLE
    for sub in (("alerts", "list"), ("alerts", "show"), ("alerts", "remove"), ("notify", "list"), ("notify", "test")):
        assert sub in shell.SUB_TABLE
    labels = {getattr(c, "mll_label", c.name) for c in cli.request_commands(cli.main)}
    assert "notify test" in labels
    assert "schedules" in shell.CORE_TABLE["drift"].fill_unless
    assert shell.missing_rows(cli.main) == []


def test_AT11_help_shape():
    import help_shape
    probs = [p for p in help_shape.check_owner(None) if any(w in p for w in ("alerts", "notify", "drift"))]
    assert probs == []
    drift_epi = cli.main.commands["drift"].epilog
    assert "alert" in drift_epi and "notify" in drift_epi.lower()


def test_AT11_remove_rule_text_names_alerts():
    assert "alert rows" in cli.NOT_TOUCHED


def test_work_review_m3_cut_short_delivery_is_interrupted(tmp_path):
    prog = _script(tmp_path, "cat >/dev/null; exit 1\n")
    write_notify(f"version: 1\ntargets:\n  c:\n    kind: command\n    argv: [{prog}]\n")
    t = notify.load()["c"]
    assert notify.run_command(t, b"{}", state={}) == (False, "exit 1")
    assert notify.run_command(t, b"{}", state={"signal": 15}) == (False, "interrupted")
