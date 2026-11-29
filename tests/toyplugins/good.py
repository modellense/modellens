# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""A minimal well-behaved plugin for loader tests."""
import click
from starlette.responses import JSONResponse
from starlette.routing import Route

from modellens.plugin_api import PLUGIN_API


class Toy:
    name = "toy"
    version = "9.9.9"
    api = PLUGIN_API
    path_keys = {"toy_path"}
    setups = 0

    def commands(self):
        @click.command("toy-hello")
        @click.pass_obj
        def hello(lens):
            """Say hello from the toy plugin."""
            ext = lens.ext.get("toy")
            click.echo(f"hello {ext['greeting'] if ext else 'nobody'}")
        return [hello]

    def setup(self, lens):
        Toy.setups += 1
        return {"greeting": "world"}

    def routes(self, lens, api):
        async def hello(req):
            return JSONResponse({"hello": "world"})
        return [Route("/toy/hello", hello)]

    def doctor(self):
        return {"toy_backend": True}

    def path_exception(self, key, value, lens):
        return False


plugin = Toy()
