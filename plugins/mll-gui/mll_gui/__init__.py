# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""mll-gui: a local web page over the mll CLI. Built only on `modellens.plugin_api` 2.

`mll gui` serves static files and a small JSON API on 127.0.0.1 only. Every command runs as an `mll …` subprocess built
from the CLI's own command tree (`plugin_api.command_tree`); a command that sends API requests is always planned
first (`--plan-only --json`) and runs only after a confirm with a one-time token."""
from __future__ import annotations

import os

import click

__version__ = "0.34.2"
PLUGIN_API = 2

O3_WARNING = ("single-user machine only: while it runs, any local process that can reach 127.0.0.1:{port} can use this "
              "GUI and the key it was started with; while a chat session is open, a process that obtains its id can "
              "send prompts with that key until the session ends")


def gui_command():
    @click.command("gui", epilog=("\b\n"
        "Reads: the catalogue and the local stores the commands read; $MODELLENS_API_KEY (passed to the "
        "commands it runs)\n"
        "Writes: what the commands you run from the page write (each command's help says what)\n"
        "Network: listens on 127.0.0.1 only; the commands it runs send what their own help says, request "
        "commands after their plan unless Plan first is off\n"
        "Example: mll gui --open"))
    @click.option("--port", type=click.IntRange(0, 65535), default=0, show_default=True,
                  help="port on 127.0.0.1 (0 = a free one); the address is always 127.0.0.1")
    @click.option("--open", "open_browser", is_flag=True, help="open the page in the default browser")
    @click.option("--no-splash", "no_splash", is_flag=True,
                  help="skip the start-up splash screen (otherwise shown once per browser tab)")
    @click.option("--no-plan-step", "no_plan_step", is_flag=True,
                  help="start with Plan first off: Run now plans and runs in one click, and still stops at the plan on "
                       "any warning (also MODELLENS_GUI_NO_PLAN_STEP=1; the page's switch overrides it per browser)")
    @click.pass_obj
    def gui(lens, port, open_browser, no_splash, no_plan_step):
        """[mll-gui] Open a local web page (127.0.0.1 only) with a form for every mll command.

        It shows the plan of a request-sending command before anything is sent, a keyless check before a keyed
        probe, and removal with a dry run first. Single-user machines only: any local process can use it and your key while it runs."""
        from modellens.plugin_api import in_shell
        if in_shell():
            raise click.UsageError("`gui` is not available inside the shell")
        from . import server
        try:
            plan_first = not (no_plan_step or os.environ.get("MODELLENS_GUI_NO_PLAN_STEP") == "1")   # 0.26.0 (D6)
            code = server.run(lens, port, open_browser, no_splash=no_splash, plan_first=plan_first)
        except server.PortInUse as exc:
            raise click.ClickException(str(exc)) from None
        raise SystemExit(code)
    return gui


class GuiPlugin:
    name = "gui"
    version = __version__
    api = PLUGIN_API

    def commands(self):
        return [gui_command()]


plugin = GuiPlugin()
