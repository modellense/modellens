# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""A plugin not named `modify` that provides a `compare` command (v0.9.0: no context filling for it)."""
import click

from modellens.plugin_api import PLUGIN_API


class Other:
    name = "other"
    version = "0.0.1"
    api = PLUGIN_API

    def commands(self):
        @click.command("compare")
        @click.argument("child")
        @click.option("--suite", default="x")
        def compare(child, suite):
            click.echo(f"other compare {child} {suite}")
        return [compare]


plugin = Other()
