# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""Shared helpers for the mll-gui tests: a Recorder in place of the subprocess layer, a served App, an HTTP client that
sends the right Host/Origin by default, plan documents and seeded keyless profiles."""
from __future__ import annotations

import copy
import http.client
import json
import threading

KEY = "sk-gui-test-0123456789abcdefghij"

ENDPOINTS = [
    {"name": "anthropic", "base_url": "https://api.anthropic.com/v1", "api_style": "anthropic", "auth": "x-api-key",
     "docs": "https://docs.anthropic.com/", "region": None, "local": False, "origin": "shipped"},
    {"name": "zai-anth", "base_url": "https://api.z.ai/api/anthropic", "api_style": "anthropic", "auth": "bearer",
     "docs": "https://docs.z.ai/", "region": None, "local": False, "origin": "shipped"},
    {"name": "ollama", "base_url": "http://127.0.0.1:11434/v1", "api_style": "openai", "auth": "none",
     "docs": "https://ollama.com/", "region": None, "local": True, "origin": "shipped"},
    {"name": "stubby", "base_url": "http://127.0.0.1:9/v1", "api_style": "openai", "auth": "bearer",
     "docs": "https://example.invalid/", "region": None, "local": True, "origin": "user"},
]


def plan_doc(command="probe", *, provider="openai", model="m", host="api.example.com", port=443, path="/v1",
             host_class="public", header="authorization: bearer", sent=True, reason="--no-key", refused=None,
             stages=None, plugins=None) -> dict:
    cred = ({"sent": True, "scheme": "https", "host": host, "port": port, "path_prefix": path, "header": header}
            if sent else {"sent": False, "reason": reason})
    stages = stages or [{"name": "models", "requests_min": 1, "requests_max": 1, "max_output_tokens": 0, "n": 1,
                         "credentials": "key" if sent else "none"}]
    lo = sum(s["requests_min"] for s in stages)
    hi = None if any(s["requests_max"] is None for s in stages) else sum(s["requests_max"] for s in stages)
    return {"plan_only": True, "command": command, "plan_version": 1,
            "targets": [{"part": [1, 1], "provider": provider, "model": model, "host_class": host_class,
                         "credentials": cred, "stages": stages, "requests_min": lo, "requests_max": hi}],
            "plugins_ran": list((plugins or {}).keys()), "plugins": plugins or {}, "refused": refused, "notes": []}


def keyless_doc(**kw) -> dict:
    kw.setdefault("stages", [{"name": "keyless", "requests_min": 1, "requests_max": 1, "max_output_tokens": 0, "n": 1,
                              "credentials": "none"}])
    return plan_doc(sent=False, **kw)


class Recorder:
    """Stands in for jobs.Runner's process layer: records every argv, answers captures from rules, finishes jobs at once
    (or holds them while `hold` is set). The job slot logic is the real Runner's."""

    def __new__(cls, *a, **kw):
        from mll_gui import jobs

        class _Rec(jobs.Runner):
            def __init__(self):
                super().__init__(env={"MODELLENS_API_KEY": KEY}, key=KEY)
                self.captures: list[list[str]] = []
                self.started: list[list[str]] = []
                self.rules: list = []
                self.hold = False
                self.job_code = 0
                self.job_lines: list[tuple[str, str]] = []
                self.held: list = []
                self.on_launch = None
                self.job_doc = None             # 0.2.0: the JSON document a doc job prints (dict, text or callable)

            def on(self, pred, code=0, out="", err=""):
                """Answer captures whose args satisfy `pred` (newest rule first). out may be a dict (JSON-encoded)."""
                if not isinstance(out, str):
                    out = json.dumps(out)
                self.rules.insert(0, (pred, code, out, err))

            def on_plan(self, doc, code=0, err="", when=None):
                self.on(lambda a: "--plan-only" in a and (when is None or when(a)), code, doc, err)

            def capture(self, args):
                self.captures.append(list(args))
                for pred, code, out, err in self.rules:
                    if pred(list(args)):
                        return jobs.Captured(code, out, err)
                if list(args[:2]) == ["endpoints", "--json"]:
                    return jobs.Captured(0, json.dumps(ENDPOINTS), "")
                if list(args[:3]) == ["pack", "list", "--json"]:
                    return jobs.Captured(0, json.dumps([{"id": "mll-core"}, {"id": "lm-fingerprint-tokenizers"}]), "")
                if list(args[:1]) == ["doctor"]:
                    return jobs.Captured(0, "Dependencies:\n  yes  numpy\n", "")
                return jobs.Captured(2, "", "recorder: no rule for " + " ".join(args))

            def _launch(self, job):
                self.started.append(list(job.args))
                job.pgid = 0                    # as after Popen (the group is never signalled here)
                if self.on_launch is not None:
                    self.on_launch(job)
                for stream, text in self.job_lines:
                    job.feed(stream, text)
                if job.doc:
                    d = self.job_doc(job) if callable(self.job_doc) else self.job_doc
                    job.doc_text = d if (d is None or isinstance(d, str)) else json.dumps(d)
                if self.hold:
                    self.held.append(job)
                else:
                    job.finish(self.job_code)

            def _signal_group(self, job, sig):
                job.finish(-sig)
                return True

            def release(self, code=0):
                for job in self.held:
                    job.finish(code)
                self.held.clear()

        return _Rec()


class Client:
    def __init__(self, port: int):
        self.port = port
        self.host = f"127.0.0.1:{port}"

    def raw(self, method: str, path: str, body: bytes | None = None, headers: dict | None = None):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=30)
        try:
            c.putrequest(method, path, skip_host=True, skip_accept_encoding=True)
            hs = {"Host": self.host}
            if body is not None:
                hs["Content-Length"] = str(len(body))
            hs.update(headers or {})
            for k, v in hs.items():
                if v is not None:
                    c.putheader(k, v)
            c.endheaders(body)
            r = c.getresponse()
            data = r.read()
            return r.status, {k.lower(): v for k, v in r.getheaders()}, data
        finally:
            c.close()

    def get(self, path, headers=None):
        st, hs, data = self.raw("GET", path, None, headers)
        return st, hs, data

    def post(self, path, obj, headers=None):
        h = {"Origin": f"http://{self.host}", "Content-Type": "application/json"}
        h.update(headers or {})
        body = obj if isinstance(obj, bytes) else json.dumps(obj).encode()
        return self.raw("POST", path, body, h)

    def jget(self, path, headers=None):
        st, _, data = self.get(path, headers)
        return st, json.loads(data)

    def jpost(self, path, obj, headers=None):
        st, _, data = self.post(path, obj, headers)
        return st, json.loads(data)


def serve(lens, rec, tree=None, **kw):
    from mll_gui import server
    app = server.App(lens, runner=rec, tree=tree, **kw)
    srv = server.make_server(app, 0)
    t = threading.Thread(target=srv.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
    t.start()
    srv._gfix_thread = t
    return app, srv, Client(app.port)


def stop(srv):
    srv.shutdown()
    srv.server_close()
    srv._gfix_thread.join(10)


def real_tree():
    from modellens.plugin_api import command_tree
    return command_tree()


def tree_with(extra: dict, group: str = "test-plugin 9.9") -> list:
    t = copy.deepcopy(real_tree())
    t.append({"group": group, "commands": [extra]})
    return t


def param(name, opts, kind="text", *, param="option", metavar=None, secret=False, choices=None, nargs=1,
          plan_json=False, required=False, **extra):
    d = {"name": name, "opts": opts, "param": param, "kind": kind, "choices": choices, "default": None,
         "required": required, "nargs": nargs, "metavar": metavar, "help": None, "hidden": False, "secret": secret,
         "plan_json": plan_json}
    d.update(extra)
    return d


def seed_keyless(lens, base_url, model=None, *, auth="required (bearer)", rules=(), listed=None, style="openai",
                 listing=None):
    """A profile as `probe --no-key` stores it: deployment.auth from keyless:auth, signature matches as keyless:<rule>."""
    from modellens.plugin_api import Evidence, Target
    from modellens.refine import build_profile
    ev = [Evidence(field="deployment.auth", value=auth, confidence=0.8, source="keyless:auth"),
          Evidence(field="deployment.recon", value="keyless", confidence=0.9, source="keyless:recon")]
    for r in rules:
        ev.append(Evidence(field="deployment.service", value=f"service of {r}", confidence=0.9, source=f"keyless:{r}"))
    if listed is not None:
        ev.append(Evidence(field="deployment.available_models", value=list(listed), confidence=0.9,
                           source="keyless:GET /models"))
    for f, v in (listing or {}).items():
        ev.append(Evidence(field=f, value=v, confidence=0.6, source="listing:openrouter"))
    p = build_profile(Target(kind="endpoint", location=base_url, model_hint=model, api_style=style), ev)
    old = lens.store.find_by_target("endpoint", base_url, model)
    if old is not None:                     # as _store_partial: the same target keeps its profile
        p.id, p.created_at = old.id, old.created_at
    return lens.store.save(p)
