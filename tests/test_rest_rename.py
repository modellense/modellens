# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""v0.23.0: REST path parameters are named `{model_id}` everywhere; responses are unchanged."""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

HERE = Path(__file__).parent
GOLDEN = HERE / "golden" / "rest-routes-v0.22.0.json"


def test_routes_answer_as_in_v0220(tmp_path):
    pytest.importorskip("mll_modify")
    out = tmp_path / "now.json"
    env = {k: v for k, v in os.environ.items() if k not in ("MODELLENS_DB", "MODELLENS_TOKEN", "LLAMA_CPP_DIR")}
    # the golden was recorded without llama.cpp: a llama-quantize on this machine's PATH would make gguf "ready"
    env["PATH"] = os.pathsep.join(d for d in env.get("PATH", "").split(os.pathsep)
                                  if d and not (Path(d) / "llama-quantize").exists())
    r = subprocess.run([sys.executable, str(HERE / "rest_routes_capture.py"), str(out)], env=env, cwd=tmp_path,
                       capture_output=True, text=True, timeout=300)
    assert r.returncode == 0, r.stderr
    now, then = json.loads(out.read_text()), json.loads(GOLDEN.read_text())
    assert sorted(now) == sorted(then)
    # owner (2026-11-29): refine only corrects, so its answer has the correction report (and no refinement round);
    # the rest of the profile it returns is 0.22.0's (the recorded file stays pinned by test_export's a11)
    changed = {"POST /models/{id}/refine [exact]", "POST /models/{id}/refine [encoded]"}
    # v0.40.0 (review m2): the second, identical correction changes nothing, so it saves no history row
    deleted = "DELETE /models/{id} [exact]"
    assert now[deleted]["body"] == {**then[deleted]["body"], "history": then[deleted]["body"]["history"] - 1}
    # mll-modify 0.2.0: the modifiers list gains `abliterate` (it applies to this llama folder); the rest is 0.22.0's
    listed = {"GET /models/{id}/modifiers [exact]", "GET /models/{id}/modifiers [encoded]"}
    for k in listed:
        mods = now[k]["body"]["modifiers"]
        assert [m["name"] for m in mods if m["name"] == "abliterate"] == ["abliterate"]
        assert {**now[k], "body": {**now[k]["body"], "modifiers": [m for m in mods if m["name"] != "abliterate"]}} \
            == then[k]
    assert [k for k in then if k not in changed | {deleted} | listed and now[k] != then[k]] == []
    for k in changed:
        new, old = now[k]["body"], then[k]["body"]
        assert now[k].get("status", 200) == then[k].get("status", 200)
        assert new["correction"] == {"corrected": ["identity.version"], "removed": []}
        assert "refinement" not in new and new["refinement_rounds"] == 0        # a correction is not a refinement round
        assert {x: v for x, v in new.items() if x not in ("correction", "refinement_rounds")} == \
            {x: v for x, v in old.items() if x not in ("refinement", "refinement_rounds")}


def test_core_routes_are_named_model_id():
    from modellens.api import create_app
    from modellens.service import ModelLens
    import tempfile
    with tempfile.TemporaryDirectory() as d:
        lz = ModelLens(Path(d) / "db.sqlite", Path(d) / "out")
        try:
            app = create_app(lz)
            paths = [r.path for r in app.routes if r.path.startswith("/models/")]
        finally:
            lz.close()
    assert paths and all("{pid}" not in p for p in paths)
    assert {"/models/{model_id}", "/models/{model_id}/history", "/models/{model_id}/refine",
            "/models/{model_id}/inspect", "/models/{model_id}/evaluate", "/models/{model_id}/evals"} <= set(paths)


def test_mll_modify_routes_are_named_model_id():
    pytest.importorskip("mll_modify")
    from mll_modify import api as mapi
    rs = mapi.routes(object(), type("A", (), {})())
    paths = [r.path for r in rs if r.path.startswith("/models/")]
    assert len(paths) == 4 and all("{model_id}" in p for p in paths)


def test_plugin_route_named_pid_still_collides_with_core_model_id():
    from starlette.routing import Route

    from modellens import plugins

    async def h(req):
        return None
    assert plugins._overlaps(Route("/models/{pid}/x", h), Route("/models/{model_id}/x", h))
    assert plugins._overlaps(Route("/models/{pid}", h), Route("/models/{model_id}", h))
    assert not plugins._overlaps(Route("/models/{pid}/x", h), Route("/models/{model_id}/y", h))
