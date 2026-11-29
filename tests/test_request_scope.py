# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""v0.18.0: plugin_api.request_scope lets plugin commands open a guarded, attributed scope (owner request 2026-11-21)."""
import pytest

from modellens import hooks, plugin_api, plugins
from modellens.detectors import endpoint as ep
from modellens.testing import FakeAPI

URL = "http://127.0.0.1:1/v1"


class Rec:
    name, version, api = "rec", "1", 2

    def __init__(self, veto=None):
        self.plans, self.records, self.veto = [], [], veto

    def before_requests(self, plan):
        self.plans.append(plan)
        if self.veto:
            raise plugin_api.Veto(self.veto)

    def after_request(self, r):
        self.records.append(r)


def test_scope_plans_and_attributes(monkeypatch):
    rec = Rec()
    monkeypatch.setattr(plugins, "active", lambda: [rec])
    st = [plugin_api.PlannedStage("suite", 2, 3, ("a", "b"), 64)]
    with plugin_api.request_scope("compare", URL, "openai", "m", "sk-scope-0123456789abcdef", st):
        ep.ChatClient(URL, "m", "openai", None, FakeAPI()).chat("hi", max_tokens=1)
    (plan,) = rec.plans
    assert plan.command == "compare" and plan.host_class == "loopback" and plan.stages == tuple(st)
    assert "sk-scope" not in repr(plan) and rec.records[-1].command == "compare"


def test_scope_veto_sends_nothing(monkeypatch):
    monkeypatch.setattr(plugins, "active", lambda: [Rec(veto="no")])
    api = FakeAPI()
    with pytest.raises(hooks.Refused):
        with plugin_api.request_scope("compare", URL, "openai", "m", None, []):
            ep.ChatClient(URL, "m", "openai", None, api).chat("hi", max_tokens=1)
    assert api.log == []


def test_scope_without_listeners_is_a_plain_scope():
    with plugin_api.request_scope("compare", URL, "openai", "m", None, []):
        assert hooks.current_command() == "compare"


def test_fld_plugin_commands_marked_as_sending_requests_get_request_options(tmp_path, monkeypatch):
    """Field trial 0.18.0: `compare --max-cost` was "No such option": request options reached core commands only."""
    import click
    from modellens import cli

    class Opt:
        name, version, api = "opt", "1", 2

        def request_options(self):
            return [click.Option(["--max-cost"], type=float)]

    class Cmd:
        name, version, api = "cmdp", "1", 2

        def commands(self):
            @click.command("paidthing")
            def paidthing():
                pass
            paidthing.mll_sends_requests = True
            return [paidthing]
    from modellens import plugins as pl
    monkeypatch.setattr(pl, "_INFOS", dict(pl._INFOS))          # review F15: restore the loader's state afterwards
    monkeypatch.setattr(pl, "_BY_OBJ", dict(pl._BY_OBJ))
    monkeypatch.setattr(pl, "COMMAND_PLUGIN", dict(pl.COMMAND_PLUGIN))
    objs = [Cmd(), Opt()]
    for o in objs:                                   # registered as the loader would
        pl._INFOS[o.name] = pl.Info(name=o.name, module="x")
        pl._BY_OBJ[id(o)] = pl._INFOS[o.name]
    g = cli.build_group(objs)
    assert "--max-cost" in [o for p in g.commands["paidthing"].params for o in getattr(p, "opts", [])]
    from click.testing import CliRunner
    r = CliRunner().invoke(g, ["--db", str(tmp_path / "x.db"), "paidthing", "--max-cost", "1"])   # field trial
    assert r.exit_code == 0 and r.exception is None, (r.output, r.exception)
