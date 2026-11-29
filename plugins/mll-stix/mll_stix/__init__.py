# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""mll-stix: a STIX 2.1 JSON bundle of a stored ModelLens profile (`mll show MODEL_ID --format stix [-o FILE]`, plan
v0.25.0). Standard library only; built only on `modellens.plugin_api` 2 (the exporter hook; `core_version()` when the
core has it). The export is local: it reads the profile, its history and its lineage neighbours from the catalogue,
sends nothing and writes nothing (the core writes `-o`)."""
from __future__ import annotations

__version__ = "0.1.2"
PLUGIN_API = 2
MEDIA_TYPE = "application/stix+json"      # revision m5: the core's media-type rule has no parameters (TAXII: ;version=2.1)
SUFFIX = ".stix.json"


def export(profile, ctx) -> str:
    """The exporter: the bundle as text (canonical JSON, ASCII, newline at the end); raises when the structural check
    fails (the core then reports `exporter stix failed` and writes nothing)."""
    from .bundle import export as _export
    return _export(profile, ctx, __version__)


class StixPlugin:
    name = "stix"
    version = __version__
    api = PLUGIN_API

    def exporters(self):
        from modellens.plugin_api import Exporter
        return {"stix": Exporter(media_type=MEDIA_TYPE, suffix=SUFFIX, export=export)}

    def doctor(self):
        return {"stix": f"STIX 2.1 JSON bundle ({MEDIA_TYPE}, {SUFFIX}); standard library only"}


plugin = StixPlugin()
