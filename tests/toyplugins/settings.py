# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""v0.67.0: a plugin with one setting of each kind, a command that reads them, and what it saw while it was imported."""
import click

from modellens import plugin_api
from modellens.plugin_api import Setting

AT_IMPORT = plugin_api.plugin_settings("toyset")          # never starts a discovery of its own


class Toy:
    name, version, api = "toyset", "1.2.3", 2

    def settings(self):
        return [Setting("loud", "Loud greeting", "switch", False, help="says it in capitals"),
                Setting("lang", "Language", "choice", "en", choices=(("en", "English"), ("pl", "Polish"))),
                Setting("times", "How often", "number", 1, min=1, max=5),
                Setting("ratio", "Ratio", "number", 0.5, min=0, max=1),
                Setting("name", "Whom to greet", "text", "world")]

    def commands(self):
        @click.command("toy-greet")
        def greet():
            """Greet as the settings say."""
            s = plugin_api.plugin_settings("toyset")
            text = f"{'cześć' if s['lang'] == 'pl' else 'hello'} {s['name']}"
            for _ in range(s["times"]):
                click.echo(text.upper() if s["loud"] else text)
        return [greet]


plugin = Toy()
