# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""A plugin whose command takes a shell verb's name (v0.9.0: refused)."""
import click

from modellens.plugin_api import PLUGIN_API


class Verb:
    name = "verb"
    version = "0.0.1"
    api = PLUGIN_API

    def commands(self):
        @click.command("use")
        def use():
            click.echo("plugin use")
        return [use]


plugin = Verb()
