# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""v0.23.0 (plan §2, acceptance 8): status and body of every core `/models/<id>/…` route and the four mll-modify
`/models/<id>/…` routes, for an exact ID, an unknown ID and URL-encoded IDs, normalised (IDs, timestamps, the temporary
folder). Run as a script in a fresh process (`python rest_routes_capture.py OUT.json`): the golden
`tests/golden/rest-routes-v0.22.0.json` was written by this file run against the v0.22.0 code (a temporary worktree at
the tag); `tests/test_rest_rename.py` runs it against the current code and compares.

Works against both versions: it uses only names that exist in 0.22.0."""
from __future__ import annotations

import json
import os
import re
import sys
import tempfile
from pathlib import Path


class FakeEval:
    kind = "fake"
    describe = {"runner": "fake"}

    def generate(self, prompts, max_tokens, temperature, system):
        from modellens.evals.evaluators import Generation
        return [Generation("4", "stop") for _ in prompts]


def calls(pid_slot: str = "{id}") -> list[tuple[str, str, dict | None]]:
    return [
        ("GET", "/models/{id}", None),
        ("GET", "/models/{id}?full=1", None),
        ("GET", "/models/{id}/history", None),
        ("POST", "/models/{id}/refine", {"corrections": {"identity.version": "9"}}),
        ("GET", "/models/{id}/inspect?spectral=0", None),
        ("POST", "/models/{id}/evaluate", {"limit": 2}),
        ("GET", "/models/{id}/evals", None),
        ("GET", "/models/{id}/modifiers", None),
        ("POST", "/models/{id}/modify", {"modifier": "no-such-modifier", "params": {}, "dry_run": True}),
        ("POST", "/models/{id}/edit-search", {"candidates": []}),
        ("POST", "/models/{id}/directions", {"positive": "{tmp}/pos.txt", "negative": "{tmp}/neg.txt",
                                              "layers": [0]}),
        ("DELETE", "/models/{id}", None),
    ]


def normalise(obj, tmp: str, pid: str):
    text = json.dumps(obj, sort_keys=True)
    for t in {tmp, os.path.realpath(tmp)}:
        text = text.replace(t, "<TMP>")
    text = text.replace(pid, "<ID>")
    text = re.sub(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(\.\d+)?(\+00:00|Z)?", "<TS>", text)
    text = re.sub(r"\b[0-9a-f]{12}\b", "<HEX12>", text)
    return json.loads(text)


def capture(tmp: Path) -> dict:
    os.environ["MODELLENS_HOME"] = str(tmp / "home")
    os.environ["MODELLENS_SCAN_ROOTS"] = str(tmp)
    os.environ["MODELLENS_PLUGINS"] = "mll_modify"
    os.environ.pop("MODELLENS_TOKEN", None)
    os.environ.pop("MODELLENS_DB", None)
    from starlette.testclient import TestClient

    from modellens import plugins
    from modellens.api import create_app
    from modellens.service import ModelLens
    from modellens.testing import make_model
    plugins._STATE["key"] = None
    plugins.discover(use_entry_points=False)
    lens = ModelLens(tmp / "db.sqlite", tmp / "out")
    lens.evaluator_factory = lambda p: FakeEval()
    mdir, _ = make_model(tmp / "models")
    pid = lens.scan(str(mdir))[0].id
    c = TestClient(create_app(lens))
    ids = {"exact": pid, "unknown": "0123456789ab",
           "encoded": "".join(f"%{ord(ch):02X}" for ch in pid), "encoded-slash": "ab%2Fcd"}
    out = {}
    try:
        for method, path, body in calls():
            for kind, value in ids.items():
                url = path.replace("{id}", value)
                b = json.loads(json.dumps(body).replace("{tmp}", str(tmp))) if body is not None else None
                r = c.request(method, url, json=b) if b is not None else c.request(method, url)
                try:
                    payload = r.json()
                except ValueError:
                    payload = {"_text": r.text}
                out[f"{method} {path} [{kind}]"] = {"status": r.status_code,
                                                     "body": normalise(payload, str(tmp), pid)}
    finally:
        lens.close()
    return out


def main() -> None:
    dest = Path(sys.argv[1])
    with tempfile.TemporaryDirectory(prefix="mll-rest-capture-") as d:
        import modellens
        sys.stderr.write(f"modellens {modellens.__version__} from {modellens.__file__}\n")
        result = capture(Path(d))
    dest.write_text(json.dumps(result, indent=1, sort_keys=True) + "\n")


if __name__ == "__main__":
    main()
