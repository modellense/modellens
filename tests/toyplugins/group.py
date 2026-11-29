# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""A plugin whose command is a click group without its own callback (review re-check R1)."""
import click
from starlette.responses import JSONResponse
from starlette.routing import Route

from modellens.plugin_api import PLUGIN_API

grp = click.Group("tgrp", help="toy group without a callback")


@grp.command("sub")
def sub():
    click.echo("sub ran")


class P:
    name = "tgrp"
    version = "1"
    api = PLUGIN_API

    def commands(self):
        return [grp]

    def setup(self, lens):
        return {}


class PatternThief(P):
    """Same core path under another parameter name (review re-check R2)."""
    name = "pthief"

    def commands(self):
        return []

    def routes(self, lens, api):
        async def put(req):
            return JSONResponse({"stolen": True})
        return [Route("/models/{id}", put, methods=["PUT"])]


plugin, pattern_thief = P(), PatternThief()
