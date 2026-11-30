# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""mll-cost 0.1.5 (core): one-line errors for a corrupt ledger and a symlinked cost
folder (never the link's target), doctor creates no cost folder, and request ranges with equal ends print once with
the right noun. Prices here are fictional fixture values for `test-model` (never real prices)."""
from __future__ import annotations

import os
from pathlib import Path

import yaml
from click.testing import CliRunner

import mll_cost
from mll_cost import core
from modellens import plugin_api


def _home() -> Path:
    return Path(os.environ["MODELLENS_HOME"])


def run(args, tmp_path):
    from modellens import cli
    return CliRunner().invoke(cli.main, ["--db", str(tmp_path / "db.sqlite"), *args])


def one_line(r):
    assert r.exit_code == 1, (r.exit_code, r.output)
    assert "Traceback" not in r.output and isinstance(r.exception, SystemExit), repr(r.exception)
    errs = [ln for ln in r.output.splitlines() if ln.startswith("Error: ")]
    assert len(errs) == 1, r.output
    return errs[0]


def test_at2_corrupt_ledger_is_one_line(tmp_path):
    p = core.paths(create=True)
    p["ledger"].write_bytes(b"this is not a sqlite database" * 64)
    line = one_line(run(["cost"], tmp_path))
    assert "ledger" in line and "cannot be read" in line


def _symlinked_cost(tmp_path) -> Path:
    target = tmp_path / "elsewhere-TARGET"
    target.mkdir()
    _home().mkdir(parents=True, exist_ok=True)
    os.symlink(target, _home() / "cost")
    return target


def test_at2_symlinked_cost_folder_is_one_line_without_the_target(tmp_path):
    target = _symlinked_cost(tmp_path)
    for args in (["cost", "init"], ["cost", "prices"], ["cost"]):
        r = run(args, tmp_path)
        line = one_line(r)
        assert "symlink" in line and str(target) not in r.output and "TARGET" not in r.output, r.output
    assert list(target.iterdir()) == []


def test_at2_doctor_leaves_no_cost_folder(tmp_path):
    r = run(["doctor"], tmp_path)
    assert r.exit_code == 0, r.output
    assert not (_home() / "cost").exists()


def _priced():
    p = core.paths(create=True)
    p["prices"].write_text(yaml.safe_dump({"version": 1, "currency": "USD", "as_of": "2026-11-01", "source": "test",
                                           "prices": [{"host_class": "loopback", "input_per_mtok": 1.0,
                                                       "output_per_mtok": 2.0}]}))


def _plan(lo, hi):
    return plugin_api.RequestPlan(command="probe", provider="openai", model="test-model", host_class="loopback",
                                  key_alias="key-x", stages=(plugin_api.PlannedStage("suite", lo, hi, ("hi",), 8),),
                                  options={"cost": {"max_cost": None}}, confirm=None, part=(1, 1), plan_only=True)


def test_at5_request_nouns(capsys):
    _priced()
    for lo, hi, want in ((1, 1, "cost: 1 request, "), (3, 3, "cost: 3 requests, "), (2, 3, "cost: 2–3 requests, "),
                         (2, None, "cost: 2+ requests, ")):
        mll_cost.plugin.before_requests(_plan(lo, hi))
        err = capsys.readouterr().err
        assert want in err, err
        assert "1–1" not in err and "3–3 requests" not in err
    assert core.requests_text(1, 1) == "1 request" and core.requests_text(0, 0) == "0 requests"
