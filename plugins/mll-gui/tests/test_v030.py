# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""mll-gui 0.3.0 (plan v0.32.0 G4, acceptance 6 and 8; review M6): the catalogue's provider line, `home`, and URLs
without user info."""
from __future__ import annotations

import os

import gfix
from test_workbench_reads import save, _ev

E1, E2, F1 = "eeeeeeeeee01", "eeeeeeeeee02", "ffffffffff01"


def test_provider_line_home_and_no_user_info(lens):
    save(lens, E1, kind="endpoint", location="https://user:secret@API.example.com/v1?key=q#f",
         ev=[_ev("identity.name", "m")])
    save(lens, E2, kind="endpoint", location="https://other.test/v1", ev=[_ev("identity.name", "n")])
    save(lens, F1, ev=[_ev("identity.name", "f")])
    rec = gfix.Recorder()
    app, srv, c = gfix.serve(lens, rec)
    try:
        st, d = c.jget("/api/catalogue")
        rows = {m["model_id"]: m for m in d["models"]}
        assert "provider" not in rows[E1] and d["home"] == os.path.expanduser("~")
        v0 = d["version"]
        lens.store.link_user("<b>Acme</b>", E1)             # a link changes no profile's updated_at
        st, d = c.jget("/api/catalogue")
        rows = {m["model_id"]: m for m in d["models"]}
        assert rows[E1]["provider"] == {"name": "<b>Acme</b>", "kind": "upstream"}
        assert "provider" not in rows[E2] and "provider" not in rows[F1]
        assert d["version"] != v0                           # review M6: the page sees the change
        assert rows[E1]["location"] == "https://api.example.com:443/v1"
        text = c.get("/api/catalogue")[2].decode()
        assert "secret" not in text and "key=q" not in text
    finally:
        gfix.stop(srv)
