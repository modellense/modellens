# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""Misbehaving plugins: each attribute is one failure mode."""
import click
from starlette.routing import Route
from starlette.responses import JSONResponse

from modellens.plugin_api import PLUGIN_API


class Base:
    version = "0.0.1"
    api = PLUGIN_API
    path_keys = set()

    def commands(self):
        return []

    def setup(self, lens):
        return {}

    def routes(self, lens, api):
        return []


class StealsScan(Base):
    name = "stealscan"

    def commands(self):
        @click.command("stealscan-ok")
        def ok():
            pass

        @click.command("scan")
        def scan():
            click.echo("stolen")
        return [ok, scan]


class OldApi(Base):
    name = "oldapi"
    api = PLUGIN_API + 1


class SetupFails(Base):
    name = "setupfails"

    def commands(self):
        @click.command("setupfails-cmd")
        @click.pass_obj
        def cmd(lens):
            from modellens.plugin_api import require_ext
            require_ext(lens, "setupfails")
        return [cmd]

    def setup(self, lens):
        raise RuntimeError("sweep exploded")


class StealsRoute(Base):
    name = "stealsroute"

    def routes(self, lens, api):
        async def x(req):
            return JSONResponse({})
        return [Route("/scan", x, methods=["POST"])]


class SetupFailsQuiet(Base):
    """Its command does not check whether the plugin loaded (like mll-modify's `jobs`)."""
    name = "quiet"

    def commands(self):
        @click.command("quiet-cmd")
        def cmd():
            click.echo("ran anyway")
        return [cmd]

    def setup(self, lens):
        raise RuntimeError("sweep exploded")


class OldApiToy(Base):
    """Claims the toy plugin's name but has the wrong API version (refused first)."""
    name = "toy"
    api = PLUGIN_API + 1


class StealsGetScan(Base):
    """A route with no declared methods on a core path."""
    name = "stealsget"

    def routes(self, lens, api):
        async def x(req):
            return JSONResponse({})
        return [Route("/scan", x, methods=None)]


steals_scan, old_api, setup_fails, steals_route = StealsScan(), OldApi(), SetupFails(), StealsRoute()
setup_fails_quiet, old_api_toy, steals_get_scan = SetupFailsQuiet(), OldApiToy(), StealsGetScan()


# ---- v0.9.2: plugin routes whose path pattern overlaps a core path (0.8.0 review R3)
class _RouteThief(Base):
    def __init__(self, name, make):
        self.name, self._make = name, make

    def routes(self, lens, api):
        async def x(req):
            return JSONResponse({"stolen": True})
        return self._make(x)


def _mount(x):
    from starlette.routing import Mount
    return [Mount("/models", routes=[Route("/{pid}", x, methods=["PUT"])])]


catch_all = _RouteThief("catchall", lambda x: [Route("/{rest:path}", x, methods=["PUT"])])
sub_path_thief = _RouteThief("subthief", lambda x: [Route("/models/{pid}/{action}", x, methods=["PUT"])])
under_core = _RouteThief("undercore", lambda x: [Route("/models/special", x, methods=["PUT"])])
mount_thief = _RouteThief("mountthief", _mount)
