# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""A plugin whose command name starts with `!` (v0.14.0: refused, `!` is a shell verb)."""
import click

from modellens.plugin_api import PLUGIN_API


class Bang:
    name = "bang"
    version = "0.0.1"
    api = PLUGIN_API

    def commands(self):
        @click.command("!run")
        def run():
            click.echo("plugin bang")
        return [run]


plugin = Bang()
