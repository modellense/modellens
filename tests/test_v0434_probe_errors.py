# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""v0.43.4 AT1 (plan, review M1): `mll probe` never ends in a traceback.
Every failure that is not a usage error is one `Error: …` line (scrubbed with the key, escaped, cut), exit 1; the
traceback only with MODELLENS_DEBUG=1; plan-only, a plugin veto and usage errors keep their own paths. Offline."""
from __future__ import annotations

import json
import sqlite3

import pytest
from click.testing import CliRunner

from modellens import cli, plugin_api, plugins
from modellens import store as store_mod
from modellens.detectors import endpoint as ep
from modellens.service import ModelLens
from modellens.testing import FakeAPI

URL = "http://127.0.0.1:1/v1"
M = "gpt-4o-2024-08-06"
KEY = "sk-test-v0434-0123456789abcdefghij"
QUICK = ["--no-guardrails"]


@pytest.fixture
def env(tmp_path, monkeypatch):
    h = tmp_path / "home"
    h.mkdir()
    monkeypatch.setenv("MODELLENS_HOME", str(h))
    monkeypatch.setenv("MODELLENS_API_KEY", KEY)
    monkeypatch.delenv("MODELLENS_DEBUG", raising=False)
    return tmp_path


def run(tmp, monkeypatch, transport, args):
    monkeypatch.setattr(ep, "requests_transport", transport)
    return CliRunner().invoke(cli.main, ["--db", str(tmp / "db.sqlite"), *args])


def reset(*a, **k):
    raise ConnectionResetError(f"peer reset the connection \x1b[31m{KEY}")


def bad_json(*a, **k):
    json.loads("{not json " + KEY)


def one_error_line(r):
    assert r.exit_code == 1, (r.exit_code, r.output, r.exception)
    assert "Traceback" not in r.output
    assert isinstance(r.exception, SystemExit), repr(r.exception)      # click's exit, not an escaped exception
    errs = [ln for ln in r.output.splitlines() if ln.startswith("Error: ")]
    assert len(errs) == 1, r.output
    line = errs[0]
    assert KEY not in r.output and "\x1b" not in r.output
    assert len(line) <= len("Error: ") + 300
    return line


@pytest.mark.parametrize("transport, word", [(reset, "ConnectionResetError"), (bad_json, "")])
def test_at1_single_probe_transport_and_json_failures(env, monkeypatch, transport, word):
    r = run(env, monkeypatch, transport, ["probe", URL, "--model", M, *QUICK])
    line = one_error_line(r)
    assert word in line


def test_at1_no_key_probe_failures(env, monkeypatch):
    r = run(env, monkeypatch, bad_json, ["probe", URL, "--model", M, "--no-key"])
    assert "Traceback" not in r.output and r.exception is None or isinstance(r.exception, SystemExit)  # "no answer"
    r = run(env, monkeypatch, reset, ["probe", URL, "--model", M, "--no-key"])
    one_error_line(r)


def test_at1_store_error_during_probe(env, monkeypatch):
    def broken(self, p):
        raise sqlite3.OperationalError(f"disk I/O error {KEY}")
    monkeypatch.setattr(store_mod.Store, "save", broken)
    r = run(env, monkeypatch, FakeAPI(served=M), ["probe", URL, "--model", M, *QUICK])
    line = one_error_line(r)
    assert "OperationalError" in line
    r = run(env, monkeypatch, FakeAPI(served=M), ["probe", URL, "--model", M, "--no-key"])
    one_error_line(r)


def test_at1_targets_failure_is_a_row_not_a_traceback(env, monkeypatch):
    f = env / "t.txt"
    f.write_text(f"{URL} {M}\n")
    r = run(env, monkeypatch, reset, ["probe", "--targets", str(f), *QUICK])
    assert r.exit_code == 1 and "Traceback" not in r.output, r.output
    assert KEY not in r.output and "error" in r.output


def test_at1_debug_shows_the_traceback(env, monkeypatch):
    monkeypatch.setenv("MODELLENS_DEBUG", "1")
    r = run(env, monkeypatch, reset, ["probe", URL, "--model", M, *QUICK])
    assert r.exit_code == 1 and isinstance(r.exception, ConnectionResetError)


def test_at1_plan_only_still_exits_0_with_its_plan(env, monkeypatch):
    r = run(env, monkeypatch, reset, ["probe", URL, "--model", M, "--plan-only"])
    assert r.exit_code == 0, r.output
    assert "plan: probe" in r.output and "plan only: nothing was sent" in r.output


class Veto:
    name, version, api = "first", "0.0.1", 2

    def before_requests(self, plan):
        raise plugin_api.Veto("too dear")


def test_at1_plugin_veto_keeps_its_document_and_line(env, monkeypatch):
    monkeypatch.setattr(plugins, "active", lambda: [Veto()])
    r = run(env, monkeypatch, reset, ["probe", URL, "--model", M, "--plan-only", "--json"])
    assert r.exit_code == 1 and json.loads(r.stdout)["refused"] == {"plugin": "first", "reason": "too dear"}
    r = run(env, monkeypatch, reset, ["probe", URL, "--model", M, *QUICK])
    assert r.exit_code == 1 and "Error: refused by plugin first: too dear" in r.output, r.output
    assert "ConnectionResetError" not in r.output


def test_at1_usage_errors_stay_exit_2(env, monkeypatch):
    r = run(env, monkeypatch, reset, ["probe", "http://u:p@127.0.0.1:1/v1", "--model", M])
    assert r.exit_code == 2 and "Traceback" not in r.output
    r = run(env, monkeypatch, reset, ["probe", URL, "--parallel", "2"])
    assert r.exit_code == 2


def test_at1_value_error_message_is_scrubbed_and_escaped(env, monkeypatch):
    def boom(*a, **k):
        raise ValueError(f"bad \x1b[2J value {KEY}")
    monkeypatch.setattr(ModelLens, "probe", boom)
    r = run(env, monkeypatch, reset, ["probe", URL, "--model", M])
    line = one_error_line(r)
    assert line.startswith("Error: bad ") and "***" in line
