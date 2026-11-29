# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""v0.24.0: exporter plugins for the loader and `show --format` tests (plan v0.24.0 §1.1, §5 A4/A5)."""
from __future__ import annotations

import json

from modellens.plugin_api import ExportContext, Exporter

TRANSPORT_CALLS: list = []
SEEN: list = []                        # (profile id, context) per toy export call


def _toy(p, ctx: ExportContext) -> str:
    SEEN.append((p.id, ctx))
    return json.dumps({"id": p.id, "history": [ts for ts, _ in ctx.history], "generated_at": ctx.generated_at},
                      sort_keys=True) + "\n"


def _stub_transport(method, url, headers, body):
    TRANSPORT_CALLS.append((method, url))
    return 200, {}, {"data": []}


def _send(p, ctx):
    from modellens.plugin_api import endpoint
    endpoint.ChatClient("http://127.0.0.1:9/v1", model="m", transport=_stub_transport).list_models()
    return "never\n"


def _swallow(p, ctx):
    from modellens.plugin_api import endpoint
    try:
        endpoint.ChatClient("http://127.0.0.1:9/v1", model="m", transport=_stub_transport).list_models()
    except Exception:  # noqa: BLE001 — the point of the test: a breach swallowed by the exporter
        pass
    return "looks fine\n"


def _scope(p, ctx):
    from modellens.plugin_api import request_scope
    with request_scope("toy-export", "http://127.0.0.1:9/v1", "openai", "m", "sk-toy-0123456789abcdefgh", []):
        pass
    return "never\n"


def _plan_breach(p, ctx):
    from modellens.hooks import PlanOnlyBreach
    raise PlanOnlyBreach("toy plan-only breach")


def _boom(p, ctx):
    raise RuntimeError("bad thing with sk-live-0123456789abcdefghij and \x1b[31mred\x1b[0m " + "x" * 600)


BEHAVIOUR = {
    "toyfmt": _toy, "sends": _send, "swallows": _swallow, "scoped": _scope, "planbreach": _plan_breach,
    "boom": _boom, "bytes": lambda p, ctx: b"bytes\n", "none": lambda p, ctx: None, "dict": lambda p, ctx: {"a": 1},
    "huge": lambda p, ctx: "x" * (100 * 1024 * 1024),
}


class Base:
    version = "0.0.1"
    api = 2

    def __init__(self, name, exporters):
        self.name = name
        self._exporters = exporters

    def exporters(self):
        if isinstance(self._exporters, Exception):
            raise self._exporters
        return self._exporters


def ex(fn=_toy, media="application/x-toy+json", suffix=".toy.json"):
    return Exporter(media_type=media, suffix=suffix, export=fn)


plugin = Base("toyexport", {n: ex(f) for n, f in BEHAVIOUR.items()})
reserved = Base("toyreserved", {"text": ex()})
reserved_json = Base("toyreservedj", {"json": ex()})
bad_name = Base("toybadname", {"Bad_Name": ex()})
bad_media = Base("toybadmedia", {"okname": ex(media="not a media type")})
bad_suffix = Base("toybadsuffix", {"okname": ex(suffix="toy")})
not_exporter = Base("toynotexp", {"okname": {"media_type": "a/b", "suffix": ".x", "export": _toy}})
not_callable = Base("toynotcall", {"okname": ex(fn="not callable")})
raising = Base("toyraising", RuntimeError("exporters exploded"))
not_dict = Base("toynotdict", [("okname", ex())])
dup_a = Base("toydupa", {"dupfmt": ex(), "onlya": ex()})
dup_b = Base("toydupb", {"dupfmt": ex()})


class SetupFails(Base):
    def setup(self, lens):
        raise RuntimeError("setup broke")


setup_fails = SetupFails("toysetupfail", {"dupfmt": ex(), "setupfmt": ex()})


class OldApi:
    name, version, api = "toyoldexp", "0.0.1", 1

    def exporters(self):
        return {"oldfmt": ex()}


old_api = OldApi()
