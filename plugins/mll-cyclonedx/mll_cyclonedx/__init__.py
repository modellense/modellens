# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""mll-cyclonedx: a CycloneDX 1.7 JSON BOM of a stored ModelLens profile (`mll show MODEL_ID --format cyclonedx
[-o FILE]`, plan v0.24.0). Standard library only; built only on `modellens.plugin_api` 2 (the exporter hook). The
export is local: it reads the profile, its history and its lineage neighbours from the catalogue, sends nothing and
writes nothing (the core writes `-o`)."""
from __future__ import annotations

__version__ = "0.1.3"
PLUGIN_API = 2
MEDIA_TYPE = "application/vnd.cyclonedx+json"
SUFFIX = ".cdx.json"


def export(profile, ctx) -> str:
    """The exporter: the BOM as text (canonical JSON, ASCII, newline at the end); raises when the structural check
    fails (the core then reports `exporter cyclonedx failed` and writes nothing)."""
    from .bom import export as _export
    return _export(profile, ctx, __version__)


class CycloneDXPlugin:
    name = "cyclonedx"
    version = __version__
    api = PLUGIN_API

    def exporters(self):
        from modellens.plugin_api import Exporter
        return {"cyclonedx": Exporter(media_type=MEDIA_TYPE, suffix=SUFFIX, export=export)}

    def doctor(self):
        return {"cyclonedx": f"CycloneDX 1.7 JSON ({MEDIA_TYPE}, {SUFFIX}); standard library only"}


plugin = CycloneDXPlugin()
