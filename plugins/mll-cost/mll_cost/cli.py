# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""`mll cost`: month-to-date usage; `mll cost init`, `mll cost prices`."""
from __future__ import annotations

import json
import os
import re
import sqlite3

import click


def commands(plugin) -> list:
    from . import core, prices

    @click.group("cost", invoke_without_command=True, epilog=("\b\n"
        "Reads: $MODELLENS_HOME/cost/ledger.sqlite, prices.yaml and config.yaml\n"
        "Writes: nothing (creates the empty cost folder when it is missing)\n"
        "Network: none\n"
        "Example: mll cost --month 2026-11"))
    @click.option("--month", default=None, help="YYYY-MM (UTC; default: this month)")
    @click.option("--json", "as_json", is_flag=True, help="print the summary as JSON")
    @click.pass_context
    def cost(ctx, month, as_json):
        """[mll-cost] Show this month's API usage by provider and key alias, priced with your table.

        The usage comes from the local ledger mll-cost keeps of every request mll sends (counts only, never
        keys, URLs, prompts or replies); prices come from your own table (`mll cost init`)."""
        if ctx.invoked_subcommand is not None:
            return
        from . import ledger
        month = month or ledger.this_month()
        if not re.fullmatch(r"\d{4}-(0[1-9]|1[0-2])", month):
            raise click.BadParameter("must be YYYY-MM", param_hint="--month")
        try:
            s = core.summary(month)
            cfg = prices.load_config(core.paths()["config"])
        except (prices.TableError, OSError) as exc:          # review F7: one line, never a traceback
            raise click.ClickException(core.esc(exc)) from None
        except sqlite3.DatabaseError as exc:                  # 0.1.5 (core): a corrupt ledger
            raise click.ClickException(f"the ledger cannot be read ({core.esc(exc)}): move cost/ledger.sqlite aside "
                                       "to start a new one") from None
        if as_json:
            click.echo(json.dumps(s, indent=2))
            return
        click.echo(f"mll-cost: {month} (UTC), prices as of {s['prices_as_of'] or 'no usable price table'}")
        if not s["groups"]:
            click.echo("  no requests recorded")
        for g in s["groups"]:
            extra = []
            if g["unpriced"]:
                extra.append(f"{g['unpriced']} unpriced")
            if g["no_usage"]:
                extra.append(f"{g['no_usage']} without usage")
            click.echo(f"  {core.esc(g['provider'])} {core.esc(g['key_alias'])} ({core.esc(g['host_class'])}): "
                       f"{g['requests']} requests, "
                       f"{g['input_tokens']} input + {g['output_tokens']} output tokens, ${g['cost_usd']:.4f}"
                       + (f" ({', '.join(extra)})" if extra else ""))
        total = sum(g["cost_usd"] for g in s["groups"])
        if cfg.monthly_budget_usd:
            click.echo(f"  budget ${cfg.monthly_budget_usd:.2f}: ${total:.4f} used ({total / cfg.monthly_budget_usd:.0%})")
            if total >= cfg.warn_at_fraction * cfg.monthly_budget_usd:
                click.secho(f"  warning: past {cfg.warn_at_fraction:.0%} of the monthly budget", fg="yellow")

    @cost.command("init", epilog=("\b\n"
        "Reads: $MODELLENS_HOME/cost/ (whether the files exist)\n"
        "Writes: $MODELLENS_HOME/cost/prices.yaml and config.yaml (0600), only when missing\n"
        "Network: none\n"
        "Example: mll cost init"))
    def init():
        """[mll-cost] Write the price-table and settings templates for you to fill in.

        Never overwrites a file; no prices are included (you add them)."""
        p = _paths()
        for path, text in ((p["prices"], prices.TEMPLATE), (p["config"], prices.CONFIG_TEMPLATE)):
            try:
                fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0), 0o600)
            except FileExistsError:
                click.echo(f"  kept {path} (exists)")
                continue
            except OSError as exc:                            # 0.1.5 (B2): one line naming the file, not a target
                raise click.ClickException(f"cannot write {core.esc(path)}: "
                                           f"{core.esc(exc.strerror or type(exc).__name__)}") from None
            with os.fdopen(fd, "w") as f:
                f.write(text)
            click.echo(f"  wrote {path}")

    @cost.command("prices", epilog=("\b\n"
        "Reads: $MODELLENS_HOME/cost/prices.yaml\n"
        "Writes: nothing (creates the empty cost folder when it is missing)\n"
        "Network: none\n"
        "Example: mll cost prices"))
    def prices_cmd():
        """[mll-cost] Show your price table: its date, source and every price row."""
        p = _paths()
        try:
            t = prices.load(p["prices"])
        except prices.TableError as exc:
            click.echo(f"  {core.esc(exc)}")
            return
        except OSError as exc:                                # 0.1.5 (B2)
            raise click.ClickException(f"cannot read {core.esc(p['prices'])}: "
                                       f"{core.esc(exc.strerror or type(exc).__name__)}") from None
        click.echo(f"  {p['prices']}: as of {t.as_of or 'undated'}, source {core.esc(t.source or 'not given')}")
        for e in t.entries:
            click.echo(f"    {e.provider or ''} {core.esc(e.model or 'host class ' + str(e.host_class))}: "
                       + ", ".join(f"{k} {v}" for k, v in e.prices.items()))

    def _paths():
        """0.1.5 (core): the cost folder for init/prices; a symlinked `cost/` (or another OSError) is
        one line naming `<home>/cost`, never the link's target."""
        try:
            return core.paths()
        except OSError as exc:
            raise click.ClickException(core.esc(exc)) from None

    return [cost]
