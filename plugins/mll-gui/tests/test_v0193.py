# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""mll-gui 0.19.3 (backlog 176): `mll proxy run` (mll-proxy) is never started from the GUI."""
import pytest

from mll_gui import introspect


def proxy_tree():
    import gfix
    t = gfix.real_tree()
    have = {tuple(c["path"]) for g in t for c in g["commands"]}
    cmds = [{"path": ["proxy", "run"], "help": None, "epilog": None, "sends_requests": False,
             "params": [gfix.param("upstream", ["--upstream"], metavar="NAME|URL")]},
            {"path": ["proxy", "sessions"], "help": None, "epilog": None, "sends_requests": False,
             "params": [gfix.param("as_json", ["--json"], "flag")]}]
    t.append({"group": "mll-proxy", "commands": [c for c in cmds if tuple(c["path"]) not in have]})
    return t


def test_proxy_run_is_excluded_other_proxy_commands_are_not():
    assert introspect.excluded_reason({"path": ["proxy", "run"], "params": []})
    assert introspect.route_of({"path": ["proxy", "run"], "params": []}) is None
    assert introspect.excluded_reason({"path": ["proxy", "sessions"], "params": []}) is None
    assert introspect.excluded_reason({"path": ["proxy", "report"], "params": []}) is None


@pytest.mark.parametrize("route", ["/api/run", "/api/plan"])
def test_proxy_run_refused_over_http(lens, route):
    import gfix
    rec = gfix.Recorder()
    app, srv, c = gfix.serve(lens, rec, tree=proxy_tree())
    try:
        st, _ = c.jpost(route, {"path": ["proxy", "run"], "values": {"upstream": "openai"}})
        assert st == 403
        assert rec.started == [] and rec.captures == []
    finally:
        gfix.stop(srv)
