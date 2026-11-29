# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""v0.18.0 work-review fixes in the core: F1 (grouped plans), F6 (escaped refusals), F14 (history under the mll home),
F15 (copied commands stay guarded)."""
import pytest

from modellens import hooks, plugin_api, plugins, shell
from modellens.detectors import endpoint as ep
from modellens.testing import FakeAPI


class Rec:
    name, version, api = "rec", "1", 2

    def __init__(self, veto_at=None):
        self.plans, self.records, self.veto_at = [], [], veto_at

    def before_requests(self, plan):
        self.plans.append(plan)
        if self.veto_at == plan.part:
            raise plugin_api.Veto("total too high")

    def after_request(self, r):
        self.records.append(r)


def test_F1_request_scope_guards_every_target_before_any_request(monkeypatch):
    rec = Rec(veto_at=(2, 2))
    monkeypatch.setattr(plugins, "active", lambda: [rec])
    api = FakeAPI()
    with pytest.raises(hooks.Refused):
        with plugin_api.request_scope("compare", "http://127.0.0.1:1/v1", "openai", "cheap", None, [],
                                      more=[("https://api.example.org/v1", "openai", "dear", None, [])]):
            ep.ChatClient("http://127.0.0.1:1/v1", "cheap", "openai", None, api).chat("x", max_tokens=1)
    assert api.log == []
    assert [(p.part, p.model, p.host_class) for p in rec.plans] == [((1, 2), "cheap", "loopback"),
                                                                    ((2, 2), "dear", "public")]


def test_F6_refusal_messages_are_escaped(monkeypatch, tmp_path):
    from click.testing import CliRunner
    from modellens import cli

    class Evil(Rec):
        def before_requests(self, plan):
            raise plugin_api.Veto("bad\x1b[31m model")
    monkeypatch.setattr(plugins, "active", lambda: [Evil()])
    monkeypatch.setattr(ep, "requests_transport", FakeAPI())
    r = CliRunner().invoke(cli.main, ["--db", str(tmp_path / "d.db"), "probe", "http://127.0.0.1:1/v1", "--model", "m"])
    assert r.exit_code == 1 and "\x1b" not in r.output and "\\x1b" in r.output


def test_F14_history_lives_under_the_mll_home(monkeypatch, tmp_path):
    monkeypatch.delenv("MODELLENS_HISTORY", raising=False)
    monkeypatch.setenv("MODELLENS_HOME", str(tmp_path / "h"))
    assert shell.history_path() == tmp_path / "h" / "history"


def test_F15_marked_command_without_loader_record_gets_no_options(monkeypatch, tmp_path):
    import click
    from modellens import cli
    monkeypatch.setattr(plugins, "_INFOS", dict(plugins._INFOS))
    monkeypatch.setattr(plugins, "_BY_OBJ", dict(plugins._BY_OBJ))
    g = cli._copy_command(cli.main)
    g.commands = dict(cli.main.commands)

    @click.command("stray")
    def stray():
        pass
    stray.mll_sends_requests = True
    g.commands["stray"] = stray
    cli._isolate_marked(g)
    assert g.commands["stray"].mll_sends_requests is False
