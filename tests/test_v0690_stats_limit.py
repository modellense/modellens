# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""v0.69.0 (plan): `endpoints stats` lists every shared value of a real-sized store (the limit of
50 per list hid two thirds of them), and the text output names what it leaves out."""
from __future__ import annotations

import json
from types import SimpleNamespace

from modellens import hostinfo, plugin_api
from test_v0420_hostinfo import env, invoke  # noqa: F401


def _store(monkeypatch, pairs: int):
    """`pairs` x 2 endpoints; each two share an address, a network, a name-server set, a holder and one mailbox."""
    eps = [SimpleNamespace(name=f"e{i:04d}{s}", region=None, local=False, base_url=f"https://{s}.h{i}.example/v1")
           for i in range(pairs) for s in "ab"]

    def view(host, known=None):
        i = int(host.split(".")[1][1:])
        return {"looked_at": "2026-12-24", "status": "ok", "countries": ["US"], "domain": {"nameservers": [f"ns{i}.example"]},
                "addresses": [{"address": f"a{i}", "class": "public", "rdap": {
                    "holder": f"H{i:04d}", "cidr": f"n{i}", "contacts": [{"role": "abuse", "email": f"abuse@h{i}.example"}]}}]}
    monkeypatch.setattr(hostinfo, "view", view)
    monkeypatch.setattr(hostinfo, "_known_endpoints", lambda: eps)


def test_every_shared_value_of_a_real_sized_store_is_listed(env, monkeypatch):  # noqa: F811
    _store(monkeypatch, 60)
    doc = json.loads(invoke(env["tmp"], "endpoints", "stats", "--json").stdout)
    assert len(doc["shared"]) == 240 and len(doc["contacts"]) == 60 and len(doc["by_holder"]) == 60
    assert doc["truncated"] == {} and plugin_api.endpoint_stats_status()["doc"] == doc


def test_the_limit_still_bounds_each_list_and_is_reported(env, monkeypatch):  # noqa: F811
    _store(monkeypatch, hostinfo.STATS_CAP + 1)
    doc = hostinfo.stats_doc()
    assert len(doc["shared"]) == len(doc["contacts"]) == len(doc["by_holder"]) == hostinfo.STATS_CAP == 500
    assert {"shared", "contacts", "by_holder"} <= set(doc["truncated"])


def test_the_text_output_names_what_it_leaves_out(env, monkeypatch):  # noqa: F811
    _store(monkeypatch, 60)
    out = invoke(env["tmp"], "endpoints", "stats").stdout
    shared, mail = out.split("shared infrastructure")[1].split("role mailboxes:")
    assert "+220 more (--json lists them)" in shared and "+40 more (--json lists them)" in mail
    _store(monkeypatch, 3)
    assert "more (--json" not in invoke(env["tmp"], "endpoints", "stats").stdout
