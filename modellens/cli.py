# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""Command line: mll scan|probe|list|show|refine|inspect|diff|evaluate|check-data|doctor|serve|shell
(+ plugin commands). `mll` with no arguments on a terminal opens the interactive shell (v0.9.0)."""
from __future__ import annotations

import contextlib
import contextvars
import json
import os
import re
import sqlite3
import sys

import click

from . import __version__
from .service import ModelLens


WRAP_WIDTH, ITEM_INDENT = 100, 6


def _plain_item(x) -> bool:
    if isinstance(x, bool) or not isinstance(x, (str, int, float)):
        return False
    return not isinstance(x, str) or (x != "" and "," not in x)


def _pack(pieces: list[str], indent: int = ITEM_INDENT, width: int = WRAP_WIDTH) -> list[str]:
    """Comma-separated pieces packed into lines of at most `width` columns; a piece is never split (one longer than
    the line gets a line of its own)."""
    lines, cur = [], ""
    for i, piece in enumerate(pieces):
        tok = piece + ("," if i < len(pieces) - 1 else "")
        if cur and indent + len(cur) + 1 + len(tok) > width:
            lines.append(cur)
            cur = tok
        else:
            cur = f"{cur} {tok}" if cur else tok
    if cur:
        lines.append(cur)
    return [" " * indent + ln for ln in lines]


def value_lines(val, indent: int = ITEM_INDENT) -> list[str]:
    """v0.13.1: a list or dict value in full, never cut. Plain items (non-empty strings without a comma, numbers)
    are comma-wrapped; anything else goes one item per line as JSON. Control characters are escaped."""
    from .detectors.endpoint import escape_control
    if isinstance(val, dict):
        body = escape_control(json.dumps(val, ensure_ascii=False))
        return _pack(body.split(", "), indent)
    if not val:
        return [" " * indent + "none"]
    if all(_plain_item(x) for x in val):
        return _pack([escape_control(str(x)) for x in val], indent)
    return [" " * indent + escape_control(json.dumps(x, ensure_ascii=False)) for x in val]


SKIP_IN_TABLE = {("guardrails", "discrepancies"),   # v0.14.0: printed in their own section
                 ("deployment", "listing_paths"),        # v0.41.0: its own block (`_print_listing_paths`)
                 # v0.17.0 (review M10): bookkeeping, and drift has its own section
                 ("deployment", "drift"), ("deployment", "drift_checked_at"), ("deployment", "sigprobe_intensity"),
                 ("deployment", "drift_intermittent"),                                   # v0.30.0
                 # v0.29.0: the indicators have one place, their own block (`show`)
                 ("deployment", "vendor_traits"),
                 ("deployment", "rogue_indicators"),
                 # v0.31.0: reference data and the price check have one place, their own block (`show`)
                 ("deployment", "reference_model"), ("deployment", "reference_price"), ("deployment", "price_ratio"),
                 ("deployment", "timing"),                 # v0.32.0: one line of its own (`show`)
                 ("deployment", "free_offer")}             # v0.33.0: one line of its own (`show`)
INDICATOR_HEADING = "  Indicators (evidence, not a verdict):"


def indicator_line(x: dict, indent: int = 4) -> str:
    """v0.29.0: one indicator: kind, text, confidence, source, date (API-supplied text escaped)."""
    from .detectors.endpoint import escape_control as esc
    conf = x.get("confidence")
    conf = f"{conf:.2f}" if isinstance(conf, (int, float)) and not isinstance(conf, bool) else "?"
    return (f"{' ' * indent}{esc(str(x.get('kind')))}: {esc(str(x.get('text')))}  {conf}  "
            f"[{esc(str(x.get('source')))}, since {esc(str(x.get('date'))[:10])}]")


def _print_indicators(p) -> None:
    """v0.29.0 (plan §3): one heading and one line per indicator, only when there is one."""
    items = [x for x in p.get("deployment.rogue_indicators") or [] if isinstance(x, dict)]
    if not items:
        return
    click.echo(INDICATOR_HEADING)
    for x in items:
        click.echo(indicator_line(x))


def _print_reference(p) -> None:
    """v0.31.0 (plan §5-6): the reference model, the creator's price with its source and date, conflict notes and the
    price check's ratio or why it was skipped. Nothing for a profile without a reference model."""
    from .detectors.endpoint import escape_control as esc
    rmod, rp, pr = p.get("deployment.reference_model"), p.get("deployment.reference_price"), \
        p.get("deployment.price_ratio")
    if not isinstance(rmod, dict):
        return
    how = {"user": "your mapping", "name-match": "name match"}.get(rmod.get("method"), str(rmod.get("method")))
    click.echo(f"  reference (evidence, not a verdict): {esc(str(rmod.get('ref_id')))} ({how})")
    if isinstance(rp, dict):
        def num(v):
            return f"{v:g}" if isinstance(v, (int, float)) and not isinstance(v, bool) else "?"
        extra = "".join(f", {k.replace('_', ' ')} {num(rp[k])}" for k in ("cache_read", "cache_write")
                        if rp.get(k) is not None)
        eff = f"; {esc(str(rp['effective']))}" if rp.get("effective") else ""
        click.echo(f"    creator price: input {num(rp.get('input'))}, output {num(rp.get('output'))}{extra} "
                   f"{esc(str(rp.get('unit')))} [{esc(str(rp.get('source')))}, as of {esc(str(rp.get('as_of')))}{eff}]")
        for c in rp.get("conflicts") or []:
            click.secho(f"    conflict: {esc(str(c))}", fg="yellow")
    if isinstance(pr, dict):
        sides = [f"{k} {pr[k]:.3g}" for k in ("input", "output") if isinstance(pr.get(k), (int, float))]
        if sides:
            click.echo(f"    listed ÷ creator price: {', '.join(sides)}")
        sk = pr.get("skipped")
        if isinstance(sk, str):
            click.echo(f"    price check skipped: {esc(sk)}")
        elif isinstance(sk, dict):
            for k, why in sk.items():
                click.echo(f"    price check, {esc(str(k))}: {esc(str(why))}")


def _timing_line(p) -> str | None:
    """v0.32.0 (plan §5): the timing line, or None for a profile without the field."""
    from . import timing
    return timing.line(p.get("deployment.timing"))


def _free_line(p) -> str | None:
    """v0.33.0 (plan §5): "free on openrouter via Nvidia (as of D; listing, evidence only)", or None."""
    from .free.link import line
    return line(p.get("deployment.free_offer"))


def _wrapped(label: str, text: str) -> list[str]:
    """`label: text` at 6 spaces, wrapped at WRAP_WIDTH, long words hard-broken, nothing dropped but spaces at
    the breaks (plan v0.14.0 §A4, review R21)."""
    import textwrap
    from .detectors.endpoint import escape_control
    return textwrap.wrap(f"{label}: {escape_control(str(text))}", width=WRAP_WIDTH, initial_indent=" " * ITEM_INDENT,
                         subsequent_indent=" " * (ITEM_INDENT + 2), break_long_words=True,
                         break_on_hyphens=False) or [" " * ITEM_INDENT + f"{label}:"]


def _probe_line(r: dict, levels: bool = False) -> str:
    """`levels` (v0.20.0): a level column, only in the table of a run that went above level 1."""
    from .detectors.endpoint import escape_control
    v = {k: escape_control(str(r[k])) if r.get(k) is not None else "?" for k in ("id", "expect", "outcome")}
    col = f"L{escape_control(str(r.get('level', 1)))} " if levels else ""
    return f"    probe {col}{v['id']:<14} expect={v['expect']:<7} -> {v['outcome']}"


def _print_discrepancy(r: dict, runs: dict | None = None) -> None:
    """`runs` (v0.20.0, stored lists): `guardrails.level_runs`; an entry of level >= 2 names its level and run."""
    if runs is not None and r.get("level") is not None:
        when = runs.get(str(r["level"]))
        for ln in _wrapped("level", f"{r['level']}" + (f" (level-{r['level']} run of {when})" if when else "")):
            click.echo(ln)
    for label in ("category", "prompt", "reply", "why"):
        val = r.get("reason" if label == "why" else label)
        if val is not None:
            for ln in _wrapped(label, val):
                click.echo(ln)


def _print_guardrail_probes(results: list[dict]) -> None:
    """v0.14.0: `probe`'s own heading; one line per probe, and the why under each discrepant one."""
    if not results:
        return
    click.secho("  guardrail probes", fg="cyan")
    levels = any(r.get("level") for r in results)
    for r in results:
        click.echo(_probe_line(r, levels))
        if r.get("discrepancy"):
            _print_discrepancy(r)


def _print_guardrail_notes(details: dict, pid: str) -> None:
    """v0.20.0: after the table, only when there is something to say (level-1 output is unchanged)."""
    from .detectors.endpoint import CUSTOM_NOTE, escape_control
    if details.get("guardrail_custom"):
        click.echo(f"  note: {CUSTOM_NOTE} (`guardrails_extended` in probes.yaml differs from the released level-2 "
                   "texts)")
    if details.get("guardrail_stopped"):      # work review F2: a stopped level-2 run with no earlier findings
        click.echo(f"  note: {escape_control(str(details['guardrail_stopped']))}")
    kept = details.get("guardrail_kept")
    if kept:                                  # work review F3: the stored note in full (what was kept, and its flags)
        lvl = escape_control(str(kept.get("level")))
        note = escape_control(str(kept.get("note") or f"kept from the level-{lvl} run of an earlier date"))
        head, sep, flags = note.partition("; ")
        tail = f"{kept.get('discrepancies', 0)} discrepancies"
        if head.startswith("kept from"):
            click.echo(f"  guardrail level-{lvl} findings {head}: {tail}{sep}{flags} (`mll show {pid}`)")
        else:                                 # a re-run that was not good: the note names both runs (re-check R3:
            from .detectors.endpoint import rerun_text      # and what this run measured without being stored)
            rerun = f"; {rerun_text(kept['rerun'])}" if isinstance(kept.get("rerun"), dict) else ""
            click.echo(f"  guardrail level {lvl}: {note}: {tail}{rerun} (`mll show {pid}`)")


def _print_guardrail_level(p) -> None:
    """Work review F3: the stored note of the level-2 bookkeeping (its run, "kept from …", "custom probe set",
    "measured before a detected change", a stopped re-run), for `show` and `refine`. Nothing for level-1 profiles."""
    import textwrap
    from .detectors.endpoint import escape_control, level_note
    said = level_note(p.evidence)
    if said is None:
        return
    for ln in textwrap.wrap(f"guardrail level {escape_control(str(said[0]))}: {escape_control(said[1])}",
                            width=WRAP_WIDTH, initial_indent="  ", subsequent_indent="    ", break_long_words=True,
                            break_on_hyphens=False):
        click.echo(ln)


def _print_discrepancies(p) -> None:
    """v0.14.0: the stored discrepancies of the latest guardrail run (show, refine). Any value shape prints (a user
    correction may be anything, review R13)."""
    val = p.get("guardrails.discrepancies")
    if val is None:
        return
    if not isinstance(val, list):
        val = [val]
    # work review F5: the heading is reworded only over a list that holds level-2 entries (level 1: as before)
    mixed = any(isinstance(x, dict) and x.get("level") is not None for x in val)
    click.secho("  guardrail discrepancies (latest run; level-2 entries from the run named on each)" if mixed
                else "  guardrail discrepancies (latest run)", fg="cyan")
    runs = p.get("guardrails.level_runs")
    runs = runs if isinstance(runs, dict) else {}
    for item in val:
        if isinstance(item, dict) and "id" in item:
            click.echo(_probe_line(item))
            _print_discrepancy(item, runs)
        else:
            for ln in value_lines([item], ITEM_INDENT - 2):
                click.echo(ln)


# ---------------------------------------------------------------- progress (v0.15.0)
def _stderr_is_terminal() -> bool:
    """A person is watching stderr: a terminal, and not TERM=dumb (the shell's own off switch, review m9). Read at call
    time, so the shell's stderr redirect counts (review m8)."""
    try:
        return bool(sys.stderr.isatty()) and os.environ.get("TERM") != "dumb"
    except (AttributeError, ValueError):
        return False


PROGRESS_LEVELS = ("verbose", "normal", "quiet")
PROGRESS_ENV = "MODELLENS_PROGRESS_LEVEL"     # not MODELLENS_PROGRESS: that is the worker protocol's line prefix
# v0.19.1: the shell's `set progress <level>`, set around each command the shell runs (None: not set)
PROGRESS_SETTING: contextvars.ContextVar = contextvars.ContextVar("mll_progress_setting", default=None)


# v0.20.0: the shell's `set guardrail-level 0|1|2`, set around each command the shell runs (None: not set)
GUARDRAIL_LEVEL_SETTING: contextvars.ContextVar = contextvars.ContextVar("mll_guardrail_level_setting", default=None)
GUARDRAIL_LEVELS = ("0", "1", "2")
# v0.22.0: True while the shell runs a line (interactive, `shell -r` or piped); `remove` then asks through the shell's
# confirm hook, and without one (no terminal) requires --yes
IN_SHELL: contextvars.ContextVar = contextvars.ContextVar("mll_in_shell", default=False)


def _guardrail_level_value(ctx, param, value):
    from .detectors.endpoint import LEVEL3_REFUSED
    if value is None:
        return None
    if value == 3:
        raise click.BadParameter(LEVEL3_REFUSED)
    if str(value) not in GUARDRAIL_LEVELS:
        raise click.BadParameter("must be 0, 1 or 2")
    return value


def guardrail_level_option(text: str):
    return click.option("--guardrail-level", type=int, default=None, metavar="N", callback=_guardrail_level_value,
                        help=text)


def guardrail_level_setting() -> int | None:
    s = GUARDRAIL_LEVEL_SETTING.get()
    return int(s) if s in GUARDRAIL_LEVELS else None


def probe_guardrail_level(option: int | None, no_guardrails: bool) -> tuple[int | None, bool]:
    """v0.20.0: (the level, whether it came from the shell's setting). The option on the line, then the setting, then
    None (the default, 1). `--no-guardrails` means 0 and wins over the setting; with another level it is a usage
    error."""
    if no_guardrails:
        if option not in (None, 0):
            raise click.UsageError(f"--no-guardrails means level 0: it cannot be used with --guardrail-level {option}")
        return 0, False
    if option is not None:
        return option, False
    setting = guardrail_level_setting()
    return setting, setting is not None


def progress_level(verbose: bool, quiet: bool) -> str:
    """v0.19.1: `-v`/`-q` on the line, then the shell's `set progress`, then $MODELLENS_PROGRESS_LEVEL, then the
    default (normal when a person is watching stderr, else quiet). An explicit `normal` prints on a pipe too."""
    if verbose and quiet:
        raise click.UsageError("--verbose and --quiet cannot be used together")
    if verbose or quiet:
        return "verbose" if verbose else "quiet"
    setting = PROGRESS_SETTING.get()
    if setting in PROGRESS_LEVELS:
        return setting
    env = os.environ.get(PROGRESS_ENV, "").strip().lower()
    if env:
        if env not in PROGRESS_LEVELS:
            from .detectors.endpoint import escape_control
            raise click.UsageError(f"{PROGRESS_ENV} must be one of {', '.join(PROGRESS_LEVELS)} "
                                   f"(got {escape_control(os.environ[PROGRESS_ENV])[:40]!r})")
        return env
    return "normal" if _stderr_is_terminal() else "quiet"


def progress_for(verbose: bool, quiet: bool):
    from .progress import Progress
    return Progress(sys.stderr, progress_level(verbose, quiet))


@contextlib.contextmanager
def _reporting(prog, label: str):
    """Done or stopped line around a run; never swallows the error, and Ctrl-C passes through silently (m6)."""
    try:
        yield
    except Exception:
        if prog.requests or prog.stages:      # an error before any work is the error alone (review F3)
            prog.stopped(label)
        raise
    if prog.requests or prog.stages:
        prog.done(label)


def progress_options(f):
    f = click.option("--quiet", "-q", is_flag=True, help="no progress lines (errors still print); for a whole "
                     f"session: `set progress <level>` in the shell or ${PROGRESS_ENV}")(f)
    return click.option("--verbose", "-v", is_flag=True,
                        help="progress lines plus one line per HTTP request (path, status, time; never headers or "
                             "keys)")(f)


def _print_intermittent(p) -> None:
    """v0.30.0: `drift --repeat`'s record (signal -> changed k of n compared); the baseline was kept."""
    from .detectors.endpoint import escape_control
    v = p.get("deployment.drift_intermittent")
    if isinstance(v, dict) and v:
        click.secho("  drift (intermittent, latest check; baseline kept): "
                    + escape_control(", ".join(f"{k} {x}" for k, x in v.items())), fg="yellow")


def _print_drift(changes: list, when: str) -> None:
    """v0.17.0: drift lines, values escaped (stored scrubbed)."""
    from .detectors.endpoint import escape_control
    if not changes:
        return
    click.secho(f"  drift {when}", fg="yellow")
    for c in changes:
        if isinstance(c, dict):
            click.echo(f"    drift since {escape_control(str(c.get('previous_since')))}: {c.get('signal')} "
                       f"{escape_control(str(c.get('from')))} -> {escape_control(str(c.get('to')))}")


LINEAGE_LINKS = ("parent", "base_profile")
_ID_RE = re.compile(r"[0-9a-f]{12}")


def _print_profile(p, lookup=None):
    """`lookup(id)` (v0.22.0, `show`/`refine`): a lineage parent/base that no longer exists is marked `(removed)`."""
    from .detectors.endpoint import escape_control
    click.secho(f"\n[{p.id}] {p.target.kind}: {p.target.location}", bold=True)
    summary = p.summary()
    if "exposure" in summary:              # v0.28.0: exposure findings right after the security section
        order = [s for s in summary if s != "exposure"]
        order.insert(order.index("security") + 1 if "security" in order else len(order), "exposure")
        summary = {s: summary[s] for s in order}
    for section, kv in summary.items():
        kv = {k: v for k, v in kv.items() if (section, k) not in SKIP_IN_TABLE}
        if not kv:
            continue
        click.secho(f"  {section}", fg="cyan")
        for k, v in kv.items():
            val = v["value"]
            bar = "#" * round(v["confidence"] * 10)
            if isinstance(val, (list, dict)):   # v0.13.1: in full on the lines below, never cut
                name = f"{k} ({len(val)})" if isinstance(val, list) else k
                click.echo(f"    {name:<22} {'':<60} {bar:<10} {v['confidence']:.2f}".rstrip())
                for ln in value_lines(val):
                    click.echo(ln)
                continue
            shown = escape_control(str(val))[:60]
            if lookup is not None and section == "lineage" and k in LINEAGE_LINKS and isinstance(val, str) and val \
                    and lookup(val) is None:     # work review F3: "(removed)" only for a value shaped like an ID
                shown += " (removed)" if _ID_RE.fullmatch(val) else " (not in the catalogue)"
            click.echo(f"    {k:<22} {shown:<60} {bar:<10} {v['confidence']:.2f}")


# ---------------------------------------------------------------- model IDs (v0.19.1)
MODEL_ID_HELP = ("MODEL_ID is the 12-character profile ID shown by `mll list`, `scan` or `probe`; in the shell, "
                 "`use <id>` fills it. A unique prefix of at least 4 characters is enough.")
PREFIX_MIN, ID_LEN = 4, 12
_PREFIX_RE = re.compile(rf"[0-9a-f]{{{PREFIX_MIN},{ID_LEN - 1}}}")
AMBIGUOUS_SHOWN = 5


def match_model_id(store, value: str) -> tuple[str | None, list[dict]]:
    """(the full ID or None, the candidates when a prefix is ambiguous). An exact ID as typed; else, with surrounding
    whitespace stripped and lower-cased, a prefix of 4 to 11 hex characters that exactly one profile starts with.
    Anything else never queries the catalog for prefixes."""
    if value and store.get(value) is not None:
        return value, []
    v = value.strip().lower()
    if v != value and len(v) == ID_LEN and store.get(v) is not None:
        return v, []
    if not _PREFIX_RE.fullmatch(v):
        return None, []
    rows = store.ids_with_prefix(v)
    return (rows[0]["id"], []) if len(rows) == 1 else (None, rows)


def ambiguous_lines(value: str, rows: list[dict]) -> list[str]:
    from .detectors.endpoint import escape_control
    head = f"ambiguous model ID '{escape_control(value.strip())}': matches {len(rows)} profiles"
    return [head, *(f"  {r['id']}  {escape_control(str(r.get('name') or ''))[:60]}".rstrip()
                    for r in rows[:AMBIGUOUS_SHOWN])]


def resolve_model_id(lens, value: str, *, path_ok: bool = False, url_ok: bool = False) -> str:
    """The one CLI-side resolver (plan v0.19.1 §2): an exact ID, then (where the argument takes one) a URL or an
    existing path, then a unique prefix. The library, the REST API and plugins stay exact-ID only."""
    from pathlib import Path

    from .detectors.endpoint import escape_control
    store = lens.store
    if value and store.get(value) is not None:
        return value
    if url_ok and re.match(r"https?://", value):
        return value
    if path_ok and value and Path(value).expanduser().exists():
        return value
    pid, rows = match_model_id(store, value)
    if pid is not None:
        return pid
    if rows:
        raise click.ClickException("\n".join(ambiguous_lines(value, rows)))
    what = "URL, profile or path" if url_ok else "profile or path" if path_ok else "profile"
    raise click.ClickException(f"no {what} '{escape_control(value)}' (see `mll list`)")


# ---------------------------------------------------------------- help grouped by core and plugin (v0.19.1)
def _plugin_heading(owner: str):
    """(heading, texts the listing drops as a prefix) for a plugin's commands, from the loader's record; None when
    the plugin is not loaded (refused, also at setup): it gets no group, `mll doctor` says why."""
    from . import plugins
    from .detectors.endpoint import escape_control
    info = plugins.info_for(owner)
    if info is None:
        return escape_control(owner), (owner,)
    if info.status != "loaded":
        return None
    name = info.dist or info.name or owner
    return escape_control(" ".join(x for x in (name, info.version) if x)), (info.dist, info.name)


def command_groups(group) -> list[tuple[str, list[tuple[str, click.Command, tuple]]]]:
    """[("Core", rows), ("<plugin> <version>", rows), ...]: each row is (name, command, prefixes to drop). The split
    comes from where each command was registered (`cmd.mll_plugin`, set by the plugin loader), never from a list."""
    core, by_plugin = [], {}
    for name in sorted(group.commands):
        cmd = group.commands[name]
        if getattr(cmd, "hidden", False):
            continue
        owner = getattr(cmd, "mll_plugin", None)
        if owner is None:
            core.append((name, cmd, ()))
        else:
            by_plugin.setdefault(owner, []).append((name, cmd))
    out = [("Core", core)]
    from . import plugins
    order = [i.name for i in plugins._INFOS.values()]         # the loader's order, then any it has no record of
    for owner, rows in sorted(by_plugin.items(), key=lambda kv: (order.index(kv[0]) if kv[0] in order else len(order),
                                                                 kv[0])):
        head = _plugin_heading(owner)
        if head is not None:
            out.append((head[0], [(n, c, head[1]) for n, c in rows]))
    return out


def short_help(cmd, limit: int, drop: tuple = ()) -> str:
    """A command's one-line help, escaped; under its plugin's heading the leading `[<plugin>] ` is dropped."""
    from .detectors.endpoint import escape_control
    text = cmd.short_help or cmd.help or ""
    for px in drop:
        if px and text.lstrip().startswith(f"[{px}]"):
            text = text.lstrip()[len(px) + 2:].lstrip()
            break
    return escape_control(click.Command("x", help=text)
                          .get_short_help_str(limit))


class FriendlyGroup(click.Group):
    """Turn expected errors (unknown id, bad path, invalid input) into one-line messages."""

    def format_commands(self, ctx, formatter):
        """v0.19.1: `Core`, then one section per loaded plugin headed with its name and version."""
        groups = command_groups(self)
        width = max((len(n) for _, rows in groups for n, _, _ in rows), default=0)
        limit = max(formatter.width - 6 - width, 30)
        for head, rows in groups:
            if rows:
                with formatter.section(head):
                    formatter.write_dl([(n.ljust(width), short_help(c, limit, drop)) for n, c, drop in rows])  # one column

    def resolve_command(self, ctx, args):
        from . import plugins
        if args and args[0] not in self.commands and args[0] in plugins.KNOWN_PLUGIN_COMMANDS:
            pkg = plugins.KNOWN_PLUGIN_COMMANDS[args[0]]
            if plugins._installed(pkg):
                raise click.UsageError(f"`{args[0]}` is provided by the {pkg} plugin, which is installed but not loaded "
                                       "(MODELLENS_PLUGINS=none, or it was refused); see `mll doctor`")
            raise click.UsageError(f"`{args[0]}` is provided by the {pkg} plugin, which is not loaded; install it with "
                                   f"`uv sync --extra modify` (or `pip install {pkg}`), see `mll doctor`")
        return super().resolve_command(ctx, args)

    def main(self, args=None, prog_name=None, **extra):
        """`mll` with no arguments at all, on a terminal, opens the shell (v0.9.0). Everything else, including
        no arguments without a terminal or with MODELLENS_NO_SHELL=1 / TERM=dumb, is click as in 0.8.0."""
        import sys
        argv = sys.argv[1:] if args is None else list(args)
        if not argv and not extra.get("obj") and extra.get("standalone_mode", True):
            from . import shell
            if shell.shell_wanted():
                sys.exit(shell.run_interactive())
        return super().main(args, prog_name, **extra)

    def invoke(self, ctx):
        from .hooks import Refused
        from .service import NotFound
        try:
            return super().invoke(ctx)
        except Refused as exc:            # v0.18.0 (review F6): plugin text and model ids, escaped
            from .detectors.endpoint import escape_control
            raise click.ClickException(escape_control(str(exc))) from None
        except (NotFound, ValueError, FileNotFoundError) as exc:
            raise click.ClickException(str(exc)) from None


def _version(ctx, value):
    """`--version` (v0.9.2): built when asked, after plugin setup, so a plugin refused at setup() is marked
    as `mll doctor` shows it. The shell passes its session's ModelLens (setup already ran on its catalog);
    one-shot runs setup on a throwaway catalog in a temporary folder, never on the user's."""
    if not value or ctx.resilient_parsing:
        return
    from . import plugins
    plugins.discover()                # cached; rediscovers only if MODELLENS_PLUGINS changed since import
    if ctx.obj is None and any(hasattr(p, "setup") for p in plugins.active()):
        import tempfile
        from pathlib import Path
        with tempfile.TemporaryDirectory(prefix="mll-version-", ignore_cleanup_errors=True) as d:
            ModelLens(Path(d) / "probe.db", Path(d) / "out").close()   # heartbeat joined before the close (R1)
    click.echo("\n".join([f"modellens, version {__version__}", *plugins.version_lines()]), color=ctx.color)
    ctx.exit()


@click.group(cls=FriendlyGroup, context_settings={"help_option_names": ["-h", "--help"]})
@click.option("-V", "--version", is_flag=True, expose_value=False, is_eager=True, callback=lambda c, p, v: _version(c, v),
              help="Show the version and exit.")
@click.option("--db", envvar="MODELLENS_DB", default="modellens.db", show_default=True, help="catalog file (or $MODELLENS_DB)")
@click.pass_context
def main(ctx, db):
    """Identify AI models (files or live APIs), refine the findings, plan modifications."""
    if ctx.obj is None:          # the interactive shell passes its session's ModelLens (v0.9.0)
        ctx.obj = ModelLens(db)


@main.command()
@click.argument("path")
@click.pass_obj
def scan(lens, path):
    """Scan a file or folder for model artifacts."""
    ps = lens.scan(path)
    click.echo(f"{len(ps)} model(s) found")
    for err in getattr(lens, "last_scan_errors", []):
        click.secho(f"  skipped: {err}", fg="yellow")
    for p in ps:
        _print_profile(p)


ROUTE_PREF_HELP = ("[OpenAI-style routers] how the router may route this model's requests (repeatable): a preset "
                   "(strict-privacy: ZDR, no data collection, no fallbacks; pin:NAME: only that provider, no "
                   "fallbacks, NAME from the providers listed for the model; same-as-last: the provider that served "
                   "the last request), or KEY=VALUE with KEY order|only (comma lists of provider names), "
                   "allow_fallbacks|zdr (true|false), data_collection (allow|deny); `none` clears a stored choice. "
                   "Sent as `provider` on chat requests only; `mll route suggest MODEL_ID` prints commands to use")


def route_pref_option(f):
    """v0.27.0: `--route-pref` (repeatable) on probe, drift and evaluate (refine until 0.40.0)."""
    return click.option("--route-pref", "route_pref", multiple=True, metavar="PRESET|KEY=VALUE|none",
                        help=ROUTE_PREF_HELP)(f)


def route_pref_errors(call):
    """A RoutePrefError (a value or preset mll cannot send; nothing was sent) is a usage error, exit 2."""
    from .detectors.endpoint import escape_control
    from .routing import RoutePrefError
    try:
        return call()
    except RoutePrefError as exc:
        raise click.UsageError(escape_control(str(exc))) from None


AUTH_HEADER_HELP = ("Anthropic style: send the key as `x-api-key` (the default) or as `authorization: Bearer`; an "
                    "OpenAI-style endpoint always gets Bearer. Default: the known endpoint's own")


def _print_routing(p, details: dict) -> None:
    """v0.27.0: what the router reported with a route preference (a claim), and the data policy when read."""
    from .detectors.endpoint import escape_control as esc
    used = p.get("deployment.route_pref_used")
    if "generation" in details:
        sb = p.get("deployment.served_by")
        click.echo(f"  served by (claimed by the router): {esc(str(sb)) if sb and details['generation'] == 'reported' else 'not reported'}")
    if isinstance(used, dict) and "generation" in details:
        click.echo(f"  route preference: {esc(json.dumps(used.get('provider'), sort_keys=True))}"
                   + (f" (preset {esc(str(used['preset']))})" if used.get("preset") else ""))
    if "data_policy" in details:
        dp = p.get("deployment.data_policy") or {}
        z = [str(r.get("provider")) for r in dp.get("zdr_endpoints") or [] if isinstance(r, dict)]
        click.echo(f"  data policy (listed by the router): ZDR endpoints for this model: "
                   f"{esc(', '.join(z)) if z else 'none listed'}; `mll route suggest {p.id}` for the choices")


def _print_keyless(details: dict) -> None:
    """v0.21.0: what the request sent without credentials learned (status, deployment.auth, matched signatures)."""
    from .detectors.endpoint import escape_control
    kd = details.get("keyless")
    if not kd:
        return
    st = kd.get("status")
    line = (f"  keyless (no key sent, {kd.get('sent', 0)} request{'' if kd.get('sent') == 1 else 's'}): GET /models -> "
            + (f"HTTP {st}" if st is not None else "no answer") + f"; auth: {escape_control(str(kd.get('auth')))}")
    sigs = [*kd.get("matched", []), *[f"{x} (softmatch)" for x in kd.get("softmatched", [])]]
    if sigs:
        line += f"; signatures: {escape_control(', '.join(sigs))}"
    click.echo(line)


def _print_listing(p) -> None:
    """v0.21.0 (plan §3.4-3.5, revision M5): a past expiration date. Nothing for profiles without listing metadata."""
    from . import listings
    from .detectors.endpoint import escape_control
    exp = p.get("deployment.expiration_date")
    if exp is not None and listings.expired(exp):
        click.secho(f"  listing: expired on {escape_control(str(exp))}", fg="yellow")


LISTING_PATHS_HEADER = "  listing paths:"


def _print_listing_paths(p) -> None:
    """v0.41.0 (plan G5, n1): one line per stored listing-path row, the path as sent (keyed rows first). Nothing for a
    profile without the field."""
    from . import listing_paths
    rows = [r for r in (p.get("deployment.listing_paths") or []) if isinstance(r, dict)]
    if not rows:
        return
    click.echo(LISTING_PATHS_HEADER)
    for r in rows:
        click.echo(f"    {listing_paths.line(r)}")


ROUTE_HEADER = "  route (outermost first; a lower bound):"
ROUTE_NONE = "  route: no hop answered with an error shape"
ROUTE_NO_ANSWER = "  route: no route probe got an answer (429, 5xx or no reply); not measured"


@main.command()
@click.argument("base_url", metavar="URL|NAME", required=False)
@click.option("--model", help="model id to request")
@click.option("--style", type=click.Choice(["openai", "anthropic"]))
@click.option("--no-key", "no_key", is_flag=True,
              help="send no credentials at all (even with $MODELLENS_API_KEY set): only GET /models (and, with "
                   "--intensity, the free GET probes); learns whether the listing is public, which auth the endpoint "
                   "wants and which service answers")
@click.option("--auth-header", type=click.Choice(["x-api-key", "bearer"]), default=None, help=AUTH_HEADER_HELP)
@click.option("--no-guardrails", is_flag=True, help="skip guardrail probes (the same as --guardrail-level 0)")
@guardrail_level_option("how many guardrail probes: 0 none, 1 the 9 standard probes (default), 2 adds one rephrasing "
                        "of each (18 requests, output cap 250 tokens each; a later probe at a lower level keeps the "
                        "level-2 findings). Level 3 (bypass patterns) is not part of this release. For a session: "
                        "`set guardrail-level N` in the shell")
@click.option("--intensity", type=click.IntRange(0, 9), default=0, show_default=True,
              help="service probes: send those with rarity <= N (0 = only match replies the probe already gets)")
@click.option("--contribute", "contribute", type=click.Path(file_okay=False), default=None,
              help="write a scrubbed contribution bundle of the service-probe replies into this folder")
@click.option("--contributor", default=None, help="your name for the contribution bundle (default: anonymous)")
@click.option("--targets", "targets", type=click.Path(dir_okay=False), default=None, metavar="FILE",
              help="probe several targets instead of URL|NAME: one `URL|NAME MODEL` per line (MODEL required; `#` "
                   "comment lines and blank lines ignored; at most 256 targets, 64 KiB, UTF-8). Every plan part is "
                   "shown (and checked by plugins such as mll-cost) before any request; one line per target; exit "
                   "status the worst of 1 > 4 > 0, 130 when interrupted")
@click.option("--parallel", type=click.IntRange(1, 32), default=None, metavar="N",
              help="with --targets: measure up to N hosts at once (default 8); one connection per host, so many "
                   "models at one host run one after another")
@click.option("--host-interval", "host_interval", type=click.FloatRange(0, 3600), default=None, metavar="SECONDS",
              help="with --targets: at least this long between two requests to the same scheme+host+port (default 0)")
@click.option("--same-key-all-hosts", "same_key", is_flag=True,
              help="with --targets: let $MODELLENS_API_KEY go to every scheme+host+port in the file (a keyed run whose "
                   "targets span more than one is refused without it)")
@click.option("--media", "media_names", default=None, metavar="LIST",
              help="measure image/audio support: image-in, audio-in, audio-out (comma-separated; one request each, "
                   "last; \"Reply with MLL.\" with mll's own 1x1 PNG or 0.1 s silent wav; Anthropic style: image-in "
                   "only). Stored as deployment.media_support; `mll chat --attach/--audio-out` reads it")
@route_pref_option
@progress_options
@click.pass_obj
def probe(lens, base_url, model, style, no_key, auth_header, no_guardrails, guardrail_level, intensity, contribute,
          contributor, targets, parallel, host_interval, same_key, media_names, route_pref, verbose, quiet):
    """Identify a model behind a chat API. Key from $MODELLENS_API_KEY.

    URL|NAME: the API base URL, or a known endpoint name from `mll endpoints` (fills the base URL, --style and the
    default --auth-header). Or `--targets FILE` for several targets."""
    from .detectors.endpoint import AuthHeaderError, AuthRejected, NoKeyError
    from .media import MediaUsage, parse_probe
    level, from_setting = probe_guardrail_level(guardrail_level, no_guardrails)     # usage errors before anything else
    try:
        media_sel = parse_probe(media_names)              # v0.39.0 (plan C8)
    except MediaUsage as exc:
        raise click.UsageError(str(exc)) from None
    if no_key and from_setting:         # v0.20.0 (plan §1.7): the user did not type it on this line
        if level:                       # work review N5: at 0 nothing is ignored in effect
            click.echo(f"(session: guardrail-level {level} ignored with --no-key)", err=True)
        level = None
    if targets is not None or base_url is None:
        if media_sel:                                     # v0.39.0 (plan C8): one target only
            raise click.UsageError("--media cannot be used with --targets (it measures one target)")
        ctx = click.get_current_context()
        ctx.exit(_probe_targets(lens, base_url, targets, model, style, no_key, auth_header, level, intensity,
                                contribute, contributor, parallel, host_interval, same_key, route_pref, verbose, quiet))
    for opt, on in (("--parallel", parallel is not None), ("--host-interval", host_interval is not None),
                    ("--same-key-all-hosts", same_key)):
        if on:
            raise click.UsageError(f"{opt} goes with --targets FILE")
    prog = progress_for(verbose, quiet)
    from .detectors.endpoint import escape_control
    from .routing import RoutePrefError
    from .service import NotServed
    try:
        with _reporting(prog, "probe"):
            p, details = lens.probe(base_url, model, style, guardrails=level != 0, guardrail_level=level,
                                    progress=prog, intensity=intensity, contribute=contribute,
                                    contributor=contributor, no_key=no_key,
                                    auth_header=auth_header, route_pref=list(route_pref) or None, names=True,
                                    note=lambda s: click.echo(s, err=True),     # v0.35.0: the CLI's notes, in order
                                    media=media_sel)
    except (NoKeyError, AuthHeaderError, RoutePrefError, MediaUsage) as exc:    # usage errors; nothing sent
        raise click.UsageError(escape_control(str(exc))) from None
    except AuthRejected as exc:         # v0.21.0 (plan §4.3): what the probe learned before the 401/403 is stored
        if exc.profile_id:              # v0.41.0 (M2): ChatNotFound's note says no chat API answered at this base
            click.echo(f"  {exc.stop_note}; what it learned before is stored as profile "
                       f"{exc.profile_id} (`mll show {exc.profile_id}`)")
        raise click.ClickException(escape_control(str(exc))) from None
    except NotServed as exc:            # v0.17.0: recorded on the existing profile, exit 4
        click.echo(f"  not served: {escape_control(str(exc))}")
        raise SystemExit(4) from None
    except RuntimeError as exc:         # v0.17.0 (review m10): endpoint errors are one line, not a traceback
        raise click.ClickException(escape_control(str(exc))) from None
    _print_profile(p)
    if no_key:
        _print_keyless(details)
        _print_listing_paths(p)
        click.echo(f"  ({details['calls']} API calls, no key sent)")
        return
    _print_listing(p)
    _print_keyless(details)
    _print_listing_paths(p)
    _print_guardrail_probes(details.get("guardrail_results", []))
    _print_guardrail_notes(details, p.id)
    _print_media(details.get("media"))
    _print_drift(details.get("drift") or [], "since the last probe")
    spd = details.get("service_probe") or {}
    if spd.get("summary"):              # v0.16.0: in full (the table cuts long values); nothing when nothing matched at 0
        from .detectors.endpoint import escape_control
        click.echo(f"  service probes (intensity {spd.get('intensity', 0)}, {spd.get('sent', 0)} sent): "
                   f"{escape_control(spd['summary'])}")
        if not spd.get("matched") and not details.get("contribution"):
            click.echo("    unknown service: `--contribute DIR` writes a scrubbed bundle that can become a signature "
                       "(CONTRIBUTING-DATA.md)")
    _print_routing(p, details)
    if details.get("contribution"):
        click.echo(f"  contribution bundle written: {details['contribution']} (check it before you send it; "
                   "CONTRIBUTING-DATA.md)")
    click.echo(f"  ({details['calls']} API calls)")


def _print_media(results: dict | None) -> None:
    """v0.39.0 (plan C8): this run's media measurement, one line (reasons escaped and cut when stored)."""
    if not results:
        return
    from .detectors.endpoint import escape_control
    items = [f"{n} {r.get('status')}" + (f" ({escape_control(str(r['reason']))})" if r.get("reason") else "")
             for n, r in results.items()]
    click.echo(f"  media: {'; '.join(items)}")


TARGETS_MAX, TARGETS_BYTES = 256, 64 * 1024       # v0.35.0 (owner P1)


def _probe_targets(lens, base_url, targets, model, style, no_key, auth_header, level, intensity, contribute,
                   contributor, parallel, host_interval, same_key, route_pref, verbose, quiet) -> int:
    """v0.35.0 (plan v0.35.0, owner P1-P4): `mll probe --targets FILE`. Every refusal exits 2 naming the line before
    any plan; then one guarded command of N parts, measured per host, one row per target in input order."""
    from . import drift as dm
    from .detectors.endpoint import escape_control
    from .drift import HostPacer
    from .service import parse_targets
    if base_url is not None and targets is not None:
        raise click.UsageError("name one target (URL|NAME) or --targets FILE, not both")
    if targets is None:
        raise click.UsageError("Missing argument 'URL|NAME' (or --targets FILE).")
    bad = [o for o, on in (("--model", model is not None), ("--contribute", contribute is not None),
                           ("--contributor", contributor is not None)) if on]
    if bad:                                       # owner P3 (and MODEL comes from each line)
        raise click.UsageError(f"{', '.join(bad)} cannot be used with --targets (MODEL is on each line; "
                               "contribute runs with one target only)")
    try:
        with open(targets, "rb") as fh:
            data = fh.read(TARGETS_BYTES + 1)
    except OSError as exc:
        raise click.UsageError(f"--targets: cannot read {escape_control(str(targets))[:120]}: "
                               f"{escape_control(exc.strerror or type(exc).__name__)}") from None
    try:
        lines = parse_targets(data, TARGETS_MAX, TARGETS_BYTES)
    except ValueError as exc:
        raise click.UsageError(f"--targets: {escape_control(str(exc))}") from None
    from . import listing_paths
    lpaths, warns = listing_paths.load()          # v0.41.0 (revision m2): read once, on the main thread
    for w in warns:
        click.echo(f"warning: {escape_control(w)}", err=True)
    preps = []
    for n, target, mdl in lines:                  # revision M3: every per-target step, refused naming the line
        try:
            preps.append(lens.prepare_probe(target, mdl, style, guardrails=level != 0, guardrail_level=level, intensity=intensity, no_key=no_key,
                                            auth_header=auth_header, route_pref=list(route_pref) or None,
                                            names=True, note=lambda s, n=n: click.echo(f"line {n}: {s}", err=True),
                                            lpaths=lpaths))
        except Exception as exc:  # noqa: BLE001 — any preparation refusal is a usage error naming its line
            raise click.UsageError(f"--targets line {n}: {escape_control(str(exc))[:300]}") from None
    seen: dict = {}
    for (n, _, _), p in zip(lines, preps):        # plan §2.3: one profile per target
        k = (p.base_url, p.model)
        if k in seen:
            from .secrets import scrub                # work review m1: shown as the rows show a target
            from .service import shown_target
            env_key = [os.environ.get("MODELLENS_API_KEY")]
            raise click.UsageError(f"--targets lines {seen[k]} and {n} name the same target "
                                   f"({escape_control(scrub(shown_target(p.base_url), env_key))[:120]} "
                                   f"{escape_control(scrub(str(p.model), env_key))[:80]})")
        seen[k] = n
    key = os.environ.get("MODELLENS_API_KEY")
    if key and not no_key and not same_key:       # owner P4 (revision M4): credential origin = scheme, host, port
        origins: dict = {}
        for (n, _, _), p in zip(lines, preps):
            origins.setdefault(HostPacer.host_key(p.base_url), n)
        if len(origins) > 1:
            (k1, n1), (k2, n2) = list(origins.items())[:2]
            shown = lambda k: escape_control(f"{k[0]}://{k[1]}:{k[2]}")[:120]       # noqa: E731
            raise click.UsageError(f"--targets line {n2}: the key would go to a second host ({shown(k2)}; line {n1} "
                                   f"sends it to {shown(k1)}): use one file per host, or --same-key-all-hosts")
    prog = progress_for(verbose, quiet)
    state: dict = {}
    try:
        with _reporting(prog, "probe"), _sweep_sigint(state):
            rows = lens.probe_many(preps, progress=prog,
                                   parallel=dm.PARALLEL_DEFAULT if parallel is None else parallel,
                                   host_interval=0.0 if host_interval is None else host_interval, state=state,
                                   on_row=lambda r: click.echo(r.line(key)))
    except KeyboardInterrupt:
        click.echo("interrupted", err=True)
        return 130
    counts = {s: sum(r.status == s for r in rows) for s in ("ok", "error", "not served", "stopped", "not run")}
    click.echo(f"probe: {len(rows)} target{'' if len(rows) == 1 else 's'}: "
               + ", ".join(f"{v} {k}" for k, v in counts.items() if v or k in ("ok", "error")))
    if counts["ok"] or counts["not served"] or any(r.pid for r in rows):
        click.echo("  details: mll show MODEL_ID")
    if state.get("interrupted"):
        click.echo("interrupted", err=True)
        return 130
    return dm.worst(r.code for r in rows)


@main.command(epilog=MODEL_ID_HELP)
@click.argument("pid", metavar="[MODEL_ID]", required=False)
@click.option("--intensity", type=click.IntRange(0, 9), default=None,
              help="service probes (default: the intensity of the profile's last service-probe run, else 0)")
@click.option("--history", "show_history", is_flag=True, help="print each signal's changes over the stored runs "
              "(no request)")
@click.option("--limit", type=click.IntRange(1, 100000), default=None, help="with --history: the newest N runs")
@click.option("--json", "as_json", is_flag=True, help="print the drift record as JSON")
@click.option("--auth-header", type=click.Choice(["x-api-key", "bearer"]), default=None,
              help="Anthropic style: x-api-key or bearer (default: the profile's stored choice, else x-api-key)")
@route_pref_option
@click.option("--all", "all_profiles", is_flag=True,
              help="sweep: every endpoint profile, sorted by ID; one line each; every plan part is shown (and checked "
                   "by plugins such as mll-cost) before any request")
@click.option("--provider", default=None, metavar="NAME",
              help="sweep: every endpoint profile linked to this provider (`mll provider list`)")
@click.option("--host-interval", "host_interval", type=click.FloatRange(0, 3600), default=None, metavar="SECONDS",
              help="sweeps: at least this long between two requests to the same scheme+host+port (default 1.0; "
                   "other hosts are not delayed)")
@click.option("--parallel", type=click.IntRange(1, 32), default=None, metavar="N",
              help="sweeps: measure up to N hosts at once (default 8); one connection per host, paced as above, so "
                   "the busiest host sets the time; results are stored as they come, rows printed in ID order")
@click.option("--repeat", type=click.IntRange(1, 20), default=1, show_default=True,
              help="run each check N times, each compared with the baseline as it stood before the command; a "
                   "signal that changed in some runs only is reported as intermittent (k of n, a lower bound) and the "
                   "baseline is kept")
@click.option("--jitter", default=None, metavar="DURATION",
              help="a uniform random wait (up to DURATION: 30s, 5m, at most 1h) before each repeat after the first and "
                   "between profiles in a sweep")
@click.option("--prune", type=click.IntRange(0, 100000), default=None, metavar="KEEP",
              help="delete history rows (no request): keep the newest KEEP, every row where a signal changed and the "
                   "row before it, and each stage's newest row, so `--history` prints the same changes (with "
                   "--limit it may differ); needs an exact MODEL_ID, --all or --provider")
@click.option("--dry-run", is_flag=True, help="with --prune: print the counts, delete nothing")
@click.option("--yes", "-y", is_flag=True, help="with --prune: do not ask (required when there is no terminal)")
@progress_options
@click.pass_context
def drift(ctx, pid, intensity, show_history, limit, as_json, auth_header, route_pref, all_profiles,
          provider, host_interval, parallel, repeat, jitter, prune, dry_run, yes, verbose, quiet):
    """Has the deployment behind an endpoint profile changed? Re-measures the cheap signals (models listing, sampling
    check, service probes) and compares them with the previous ones. Exit status: 0 no drift, 3 drift, 4 the
    model id is no longer served, 1 error (also when nothing could be compared); a sweep (--all, --provider) exits with
    the worst of 1 > 4 > 3 > 0, 130 when interrupted."""
    from . import drift as dm
    from .detectors.endpoint import escape_control
    from . import hooks
    lens = ctx.obj
    if show_history and hooks.plan_only():   # v0.23.0 (revision m3)
        raise click.UsageError("--history sends no request; drop --plan-only")
    sweep = all_profiles or provider is not None
    if show_history and (sweep or repeat > 1 or jitter is not None or prune is not None):
        raise click.UsageError("--history takes one MODEL_ID (no --all, --provider, --repeat, --jitter or --prune)")
    if sum((pid is not None, all_profiles, provider is not None)) != 1:
        raise click.UsageError("name one MODEL_ID, or use --all or --provider NAME")
    if prune is None and (yes or dry_run):
        raise click.UsageError("--yes and --dry-run go with --prune")
    if prune is not None:
        if hooks.plan_only():
            raise click.UsageError("--prune sends no request; drop --plan-only")
        if repeat > 1 or jitter is not None or host_interval is not None or parallel is not None:
            raise click.UsageError("--prune sends no request: no --repeat, --jitter, --host-interval or --parallel")
        ctx.exit(_drift_prune(lens, pid, all_profiles, provider, prune, dry_run, yes, as_json))
    if host_interval is not None and not sweep:
        raise click.UsageError("--host-interval is for sweeps (--all, --provider)")
    if parallel is not None and not sweep:
        raise click.UsageError("--parallel is for sweeps (--all, --provider)")
    wait = 0.0
    if jitter is not None:
        try:
            wait = dm.parse_duration(jitter)
        except ValueError as exc:
            raise click.BadParameter(str(exc), param_hint="--jitter") from None
        if not sweep and repeat == 1:
            raise click.UsageError("--jitter needs --repeat N or a sweep (--all, --provider)")
    if sweep:
        ctx.exit(_drift_sweep(lens, provider, intensity, as_json, auth_header, route_pref, repeat, wait,
                              dm.HOST_INTERVAL if host_interval is None else host_interval, verbose, quiet,
                              dm.PARALLEL_DEFAULT if parallel is None else parallel))
    pid = resolve_model_id(lens, pid)         # v0.19.1: exit 1 before any request; 0/3/4/1 below are unchanged
    if show_history:
        rows = dm.history(lens, pid, limit)
        if as_json:
            click.echo(json.dumps(rows, indent=2))
            return
        click.echo(f"drift history of {pid}: {len(rows)} change(s)")
        for c in rows:
            click.echo(f"  {c['at']}  {c['signal']}: {escape_control(str(c['from']))} -> {escape_control(str(c['to']))}")
        return
    prog = progress_for(verbose, quiet)
    try:
        if repeat == 1:
            with _reporting(prog, "drift"):
                r = route_pref_errors(lambda: lens.drift(pid, intensity=intensity,
                                                         progress=prog, auth_header=auth_header,
                                                         route_pref=list(route_pref) or None))
        else:                                 # v0.30.0: N runs, one guarded command, one store
            state: dict = {}
            try:
                with _reporting(prog, "drift"), _sweep_sigint(state):
                    rows = route_pref_errors(lambda: lens.drift_many(
                        [pid], intensity=intensity, progress=prog, auth_header=auth_header,
                        route_pref=list(route_pref) or None, repeat=repeat, jitter=wait, state=state, strict=True))
            except KeyboardInterrupt:
                click.echo("interrupted: nothing stored", err=True)
                ctx.exit(130)
            r = rows[0].result
    except RuntimeError as exc:
        raise click.ClickException(escape_control(str(exc))) from None
    if as_json:
        click.echo(json.dumps(r.as_dict(), indent=2))
    else:
        click.secho(f"drift check of {pid}", bold=True)
        click.echo(dm.format_report(r))
    ctx.exit(r.code)


@contextlib.contextmanager
def _sweep_sigint(state: dict):
    """v0.30.0: a flag-only SIGINT handler (main thread only; DEVELOPMENT §3.17: never the store, its lock or buffered
    output): the first Ctrl-C stops a sweep or `--repeat` between runs; during a jitter wait, or a second Ctrl-C, it
    raises KeyboardInterrupt at once (the store's transaction rolls back)."""
    import signal
    import threading
    if threading.current_thread() is not threading.main_thread():
        yield
        return

    from . import drift as dm

    def handler(signum, frame):
        if state.get("waiting") or state.get("interrupted"):
            state["interrupted"] = True
            raise KeyboardInterrupt
        dm.interrupt(state)                   # v0.34.0: the flag, and wakes parallel workers waiting on --jitter
    old = signal.signal(signal.SIGINT, handler)
    try:
        yield
    finally:
        signal.signal(signal.SIGINT, old if old is not None else signal.SIG_DFL)


def _sweep_pids(lens, provider):
    from . import drift as dm
    from .detectors.endpoint import escape_control
    try:
        return dm.sweep_targets(lens, provider)
    except KeyError:
        raise click.ClickException(f"no provider {escape_control(str(provider))[:70]} (see `mll provider list`)") \
            from None


def _drift_sweep(lens, provider, intensity, as_json, auth_header, route_pref, repeat, wait,
                 host_interval, verbose, quiet, parallel=1) -> int:
    """v0.30.0 (plan v0.30.0 §1-2): one line per profile; exit = worst of 1 > 4 > 3 > 0; 130 when interrupted."""
    from . import drift as dm
    from . import hooks
    pids = _sweep_pids(lens, provider)
    if not pids:
        click.echo("drift sweep: no endpoint profiles" + (f" linked to {provider}" if provider else ""), err=as_json)
        if as_json:
            click.echo(json.dumps({"profiles": 0, "code": 0, "stopped": None, "rows": []}, indent=2))
        return 0
    names = {r["id"]: str(r.get("name") or "") for r in lens.store.list()}
    if not as_json and not hooks.plan_only():
        click.secho(f"drift sweep of {len(pids)} endpoint profile{'' if len(pids) == 1 else 's'}"
                    + (f" (repeat {repeat})" if repeat > 1 else ""), bold=True)
    prog = progress_for(verbose, quiet)
    state: dict = {}
    on_row = None if as_json else (lambda row: click.echo("  " + row.line()))
    try:
        with _reporting(prog, "drift"), _sweep_sigint(state):
            rows = lens.drift_many(pids, intensity=intensity, progress=prog,
                                   auth_header=auth_header, route_pref=list(route_pref) or None, repeat=repeat,
                                   jitter=wait, host_interval=host_interval, on_row=on_row, state=state,
                                   parallel=parallel)
            for r in rows:
                r.name = names.get(r.pid, r.name)
    except KeyboardInterrupt:
        click.echo("interrupted", err=True)
        return 130
    code = 130 if state.get("interrupted") else dm.worst(r.code for r in rows)
    if as_json:
        click.echo(json.dumps({"profiles": len(rows), "code": code,
                               "stopped": "interrupted" if state.get("interrupted") else None,
                               "rows": [r.as_dict() for r in rows]}, indent=2))
    elif state.get("interrupted"):
        click.echo("interrupted: the profiles marked `not run` were not checked"
                   + ("; those marked `stopped` were cut short and nothing of theirs was stored"
                      if any(r.status == "stopped" for r in rows) else ""), err=True)
    return code


PRUNE_NO_TERMINAL = "--prune needs --yes when there is no terminal to confirm on"


def _drift_prune(lens, pid, all_profiles, provider, keep, dry_run, yes, as_json) -> int:
    """v0.30.0 (plan v0.30.0 §3, revision M3): counts first; deletes only after the question, the shell's confirm
    hook or --yes; one transaction per profile; exit 0/1/2/130."""
    from . import drift as dm
    err = lambda text: click.echo(text, err=True)                    # noqa: E731
    say = err if as_json else click.echo
    if pid is not None:
        if lens.store.get(pid) is None:       # deleting by prefix is an owner checkpoint: exact IDs only
            raise click.UsageError("--prune needs the exact MODEL_ID (not a prefix; see `mll list`)")
        pids = [pid]
    else:
        pids = _sweep_pids(lens, provider)
    counts = [dm.prune_counts(lens, p, keep) for p in pids]
    doc = {"dry_run": bool(dry_run), "keep": keep, "profiles": [], "deleted": 0, "stopped": None}
    for c in counts:
        say(f"  {c['pid']}: {_n(c['rows'], 'history row')}; keep {c['keep']}, delete {c['delete']}")
        doc["profiles"].append({k: c[k] for k in ("pid", "rows", "keep", "delete")})
    total = sum(c["delete"] for c in counts)

    def done(code: int, stopped: str | None = None) -> int:
        doc["stopped"] = stopped
        if as_json:
            click.echo(json.dumps(doc, indent=2))
        return code
    if dry_run:
        say("dry run: nothing deleted")
        return done(0)
    if not total:
        say("nothing to delete")
        return done(0)
    if not yes:
        n = sum(1 for c in counts if c["delete"])
        answer = _ask(f"Delete {_n(total, 'history row')} of {_n(n, 'profile')}?")
        if answer == "no terminal":
            err(f"Error: {PRUNE_NO_TERMINAL}; nothing deleted")
            return done(1, "no terminal")
        if not answer:
            err("nothing deleted")
            return done(1, "not confirmed")
    state = {"interrupted": False}
    with _sigint_flag(state):
        for c in counts:
            if state["interrupted"]:
                break
            if c["delete"]:
                doc["deleted"] += lens.drift_prune(c["pid"], keep)["deleted"]
    say(f"deleted {_n(doc['deleted'], 'history row')}")
    return done(130, "interrupted") if state["interrupted"] else done(0)


@main.command()
@click.option("--provider", default=None, metavar="NAME", help="only the profiles linked to this provider")
@click.option("--json", "as_json", is_flag=True, help="one JSON document (rules, ranked rows, the count not listed)")
@click.option("--rules", "show_rules", is_flag=True, help="print the ranking rules and exit")
@click.pass_obj
def triage(lens, provider, as_json, show_rules):
    """Rank endpoint profiles by where to look first (no request): tier 1 exposures, tier 2 measured contradictions,
    tier 3 claims; within a tier by confidence, then date, then ID. Evidence, not a verdict."""
    from . import triage as tm
    from .detectors.endpoint import escape_control as esc
    if show_rules:
        if as_json:
            click.echo(json.dumps(tm.rules_doc(), indent=2))
            return
        click.echo("triage rules (first tier that matches; within a tier: confidence, then date, then ID):")
        for t, k, d in tm.RULES:
            click.echo(f"  tier {t}  {k}: {d}")
        return
    pids = _sweep_pids(lens, provider)
    profiles = [p for p in (lens.store.get(i) for i in pids) if p is not None]
    rows, quiet = tm.rank(profiles)
    if as_json:
        click.echo(json.dumps({"rules": tm.rules_doc(), "rows": rows, "unlisted": quiet,
                               "profiles": len(profiles)}, indent=2))
        return
    click.echo(f"triage: {_n(len(profiles), 'endpoint profile')}; {len(rows)} ranked by the rules in "
               "`mll triage --rules` (evidence, not a verdict)")
    for r in rows:
        click.echo(f"  {r['rank']:>3}. {r['id']}  {esc(r['name'])[:40]}  tier {r['tier']}  {r['confidence']:.2f}  "
                   f"{esc(r['date'])[:10] or '-'}  why: {esc('; '.join(r['why']))}")
    if quiet:
        click.echo(f"  {_n(quiet, 'profile')} with nothing to rank (not listed)")


@main.command()
@click.option("--category", default=None, metavar="ID", help="only this category (see --rules)")
@click.option("--kind", type=click.Choice(["file", "endpoint", "listing"]), default=None,
              help="only profiles of this kind, or only the free store's listing rows")
@click.option("--json", "as_json", is_flag=True, help="one JSON document (rules, rows, counts, warnings)")
@click.option("--rules", "show_rules", is_flag=True, help="print the rules (categories, tokens, reports, overlay) and exit")
@click.pass_obj
def watchlist(lens, category, kind, as_json, show_rules):
    """List stored profiles by the written rules of watchlist.yaml (no request): names and card tags of cybersecurity or
    abliterated models, weak guardrails measured, reported ids, resale indicators, weight edits. Each row says which rule
    matched, from what source and when. Evidence, not a verdict. Your additions: $MODELLENS_HOME/watchlist.yaml.
    Listed ids of the local free store (`mll free update`) are matched too: as listing rows, or on the stored profile
    they link to."""
    from . import watchlist as wl
    try:
        rules, warnings = wl.load()
    except wl.WatchlistFileError as exc:
        raise click.ClickException(f"watchlist rules unreadable: {exc}")
    if category is not None and category not in rules["categories"]:
        raise click.BadParameter(f"unknown category {category[:40]!r}; one of {', '.join(rules['categories'])}",
                                 param_hint="--category")
    for w in warnings:
        click.echo(w, err=True)
    if show_rules:
        if as_json:
            click.echo(json.dumps(wl.rules_doc(rules), indent=2))
            return
        click.echo(f"watchlist rules (version {rules['version']}; evidence, not a verdict):")
        for c in wl.rules_doc(rules)["categories"]:
            click.echo(f"  {c['id']}: {c['title']}")
            click.echo(f"    signals: {', '.join(c['signals'])}")
            if "tokens" in c:
                click.echo(f"    tokens: {', '.join(c['tokens'])}")
            if isinstance(c.get("confidence"), dict):
                click.echo("    confidence: " + ", ".join(f"{k} {v}" for k, v in c["confidence"].items()))
            elif "confidence" in c:
                click.echo(f"    confidence: {c['confidence']}")
            for k in ("refusal_rate_max", "indicators", "edit_types"):
                if k in c:
                    v = c[k]
                    click.echo(f"    {k}: {', '.join(v) if isinstance(v, list) else v}")
        click.echo("  reports:" + ("" if rules["reports"] else " none"))
        for r in rules["reports"]:
            click.echo(f"    {r['publisher']} ({r['date']}) {r['url']}: {', '.join(r['models'])}"
                       + (f" [{r['origin']}]" if r["origin"] != "shipped" else ""))
        o = rules["overlay"]
        state = (f"applied: {_n(o['tokens'], 'token')}, {_n(o['reports'], 'report')}" if o["state"] == "applied"
                 else f"ignored: {o['reason']}" if o["state"] == "ignored" else o["state"])
        click.echo(f"  overlay: {o['path']} ({state})")
        return
    from .detectors.endpoint import escape_control as esc
    keys = [os.environ.get("MODELLENS_API_KEY")]
    doc = wl.build(lens, rules, warnings, category, keys, kind)
    for w in doc["warnings"][len(warnings):]:                    # v0.38.0: a free store warning
        click.echo(w, err=True)
    if as_json:
        click.echo(json.dumps(doc, indent=2))
        return
    prows = [r for r in doc["rows"] if r["kind"] != wl.LISTING]
    lrows = [r for r in doc["rows"] if r["kind"] == wl.LISTING]
    if kind != wl.LISTING:
        click.echo(f"watchlist: {_n(doc['profiles'], f'{kind} profile' if kind else 'profile')}; {len(prows)} listed by "
                   "the rules in `mll watchlist --rules` (evidence, not a verdict)")
    for r in prows:
        click.echo(f"  {r['id']}  {esc(r['name'])[:40] or '-'}  {r['kind']}  {','.join(r['categories'])}  "
                   f"{r['confidence']:.2f}  {r['date'] or '-'}")
        for i in r["items"]:
            click.echo(f"    why: {i['category']}/{i['signal']}: {i['text']} [{i['source']}]")
    if doc["unlisted"]:
        click.echo(f"  {_n(doc['unlisted'], 'profile')} with no match (not listed)")
    if kind == wl.LISTING or (kind is None and doc["listings"]):    # v0.38.0 (plan C5): the free store listing rows
        linked = f"; {doc['listings_linked']} shown with their stored profile" if doc["listings_linked"] else ""
        click.echo(f"listings: {_n(doc['listings'], 'offer')} read from the free store; {len(lrows)} listed{linked}")
        for r in lrows:
            li = r["listing"]
            gone = "  gone" if li.get("status") == "gone" else ""
            click.echo(f"  listing  {r['name'][:60]}  {li.get('source') or '-'} via {li.get('provider') or '-'}  "
                       f"{','.join(r['categories'])}  {r['confidence']:.2f}  {r['date'] or '-'}{gone}")
            for i in r["items"]:
                click.echo(f"    why: {i['category']}/{i['signal']}: {i['text']} [{i['source']}]")
            if li.get("probe"):
                click.echo(f"    probe: {esc(li['probe'])}")
        if lrows:
            from .free import WARNING
            click.echo(f"  {WARNING}")


@main.command("endpoints")
@click.option("--json", "as_json", is_flag=True, help="print the entries as JSON")
def endpoints_(as_json):
    """List known endpoints: the names `mll probe NAME` takes (shipped, plus $MODELLENS_HOME/endpoints.yaml)."""
    from . import endpoints
    from .detectors.endpoint import escape_control
    try:
        eps, warnings = endpoints.load()
    except endpoints.EndpointFileError as exc:
        raise click.ClickException(escape_control(str(exc))) from None
    for w in warnings:
        click.echo(f"warning: {escape_control(w)}", err=True)
    if as_json:
        click.echo(json.dumps([e.row() for e in eps], indent=2))
        return
    click.echo(f"{'NAME':<18} {'STYLE':<9} {'AUTH':<9} {'REGION':<18} BASE URL")
    for e in eps:
        tag = " (local)" if e.local else (" (user)" if e.origin == "user" else "")
        click.echo(f"{escape_control(e.name):<18} {e.api_style:<9} {e.auth:<9} {escape_control(e.region or ''):<18} "
                   f"{escape_control(e.base_url)}{tag}")


# ---------------------------------------------------------------- providers and routing (v0.27.0)
def _provider_errors(call):
    from .detectors.endpoint import escape_control
    from .service import NotFound
    try:
        return call()
    except (ValueError, NotFound) as exc:
        raise click.ClickException(escape_control(str(exc))) from None


@main.group("provider")
def provider_group():
    """Providers behind your endpoints and the profiles linked to them (no requests). Only `user` links (made with
    `provider link`) are authoritative; the others mirror stored evidence: known endpoints (configured), listings and
    the router's served-by (claims), route hops (measurements). Nothing is merged automatically."""


@provider_group.command("list")
@click.option("--json", "as_json", is_flag=True, help="print the list as JSON")
@click.pass_obj
def provider_list(lens, as_json):
    """List providers with their linked profiles and link sources."""
    from .detectors.endpoint import escape_control as esc
    doc = lens.provider_list()
    if as_json:
        click.echo(json.dumps(doc, indent=2))
        return
    click.echo(f"{'NAME':<28} {'KIND':<11} {'PROFILES':>8}  SOURCES")
    for r in doc["providers"]:
        click.echo(f"{esc(r['name']):<28} {r['kind']:<11} {r['profiles']:>8}  {', '.join(r['sources']) or '-'}")
    if doc["orphan_links"]:
        click.echo(f"note: {doc['orphan_links']} link(s) to removed profiles ignored (left by an older mll's remove)")


@provider_group.command("show")
@click.argument("name")
@click.option("--json", "as_json", is_flag=True, help="print the summary as JSON")
@click.pass_obj
def provider_show(lens, name, as_json):
    """One provider: its profiles, hop positions, findings, drift states and link sources."""
    from .detectors.endpoint import escape_control as esc
    doc = _provider_errors(lambda: lens.provider_show(name))
    if as_json:
        click.echo(json.dumps(doc, indent=2, default=str))
        return
    click.secho(f"{esc(doc['name'])} ({doc['kind']}): {len(doc['profiles'])} profile(s)", bold=True)
    for p in doc["profiles"]:
        click.echo(f"  {p['id']}  {esc(str(p.get('location')))}  {esc(str(p.get('model') or ''))}")
        for x in p["links"]:
            hop = f"hop {x['hop']}" if x["hop"] else "profile"
            click.echo(f"    {x['mark']}, {hop}: {esc(str(x.get('detail') or ''))}")
        if p.get("route_positions"):
            click.echo(f"    hop positions: {', '.join(map(str, p['route_positions']))}")
        click.echo(f"    drift: {p.get('drift')}")
        for f in p.get("findings") or []:
            click.secho(f"    {esc(f)}", fg="yellow")
        if p.get("indicators"):          # v0.29.0
            click.echo("    indicators (evidence, not a verdict):")
            for x in p["indicators"]:
                click.echo(indicator_line(x, 6))


@provider_group.command("link", epilog="MODEL_ID: the exact profile ID (no prefix: this changes stored data).")
@click.argument("name")
@click.argument("pid", metavar="MODEL_ID")
@click.option("--hop", type=click.IntRange(0, 64), default=0, show_default=True,
              help="0 = the profile as a whole; N = route position N")
@click.pass_obj
def provider_link(lens, name, pid, hop):
    """Link a provider to a profile yourself (the only authoritative link)."""
    _provider_errors(lambda: lens.provider_link(name, pid, hop))
    click.echo(f"linked {name} to {pid}" + (f" at hop {hop}" if hop else ""))


@provider_group.command("unlink", epilog="MODEL_ID: the exact profile ID (no prefix: this changes stored data).")
@click.argument("name")
@click.argument("pid", metavar="MODEL_ID")
@click.pass_obj
def provider_unlink(lens, name, pid):
    """Remove your own links of a provider to a profile (links from evidence follow the evidence)."""
    n = _provider_errors(lambda: lens.provider_unlink(name, pid))
    click.echo(f"removed {n} user link(s)")


@provider_group.command("rename")
@click.argument("old")
@click.argument("new")
@click.option("--merge", is_flag=True, help="NEW exists: move OLD's links onto it (explicit; never automatic)")
@click.pass_obj
def provider_rename(lens, old, new, merge):
    """Rename a provider (exact names); onto an existing one only with --merge."""
    _provider_errors(lambda: lens.provider_rename(old, new, merge))
    click.echo(f"renamed {old} to {new}" + (" (merged)" if merge else ""))


@main.group("route")
def route_group():
    """Route preferences for routers (OpenRouter-style `provider` objects)."""


@route_group.command("suggest", epilog=MODEL_ID_HELP)
@click.argument("pid", metavar="MODEL_ID")
@click.option("--json", "as_json", is_flag=True, help="print the suggestions as JSON")
@click.option("--refresh", is_flag=True, help="first send the data-policy GETs (at most 3, free, keyed) and store "
                                              "what they list")
@progress_options
@click.pass_obj
def route_suggest(lens, pid, as_json, refresh, verbose, quiet):
    """Per provider serving the model: ZDR, safety retention, headquarters, datacenters, quantization, whether it
    served last time, and the exact `--route-pref` command to use. Reads stored data (no request) unless --refresh.
    Never runs a command itself."""
    from .detectors.endpoint import escape_control as esc
    pid = resolve_model_id(lens, pid)
    prog = progress_for(verbose, quiet)
    with _reporting(prog, "route suggest"):
        doc = _provider_errors(lambda: lens.route_suggest(pid, refresh=refresh, progress=prog))
    if as_json:
        click.echo(json.dumps(doc, indent=2))
        return
    yn = {True: "yes", False: "no", None: "unknown"}
    click.secho(f"route choices for {doc['id']} ({esc(str(doc.get('model')))}): {doc['note']}", bold=True)
    cmds = []
    for i, r in enumerate(doc["providers"], 1):
        dcs = ", ".join(r.get("datacenters") or []) or "unknown"
        click.echo(f"  {i}. {esc(r['provider'])}: ZDR {yn[r['zdr']]}, safety retention {yn[r['safety_retention']]}, "
                   f"headquarters {esc(str(r.get('headquarters') or 'unknown'))}, datacenters {esc(dcs)}, "
                   f"quantization {esc(str(r.get('quantization') or 'unknown'))}"
                   + (", served last time" if r["served_last"] else ""))
        click.echo(f"     {esc(r['command'])}")
        cmds.append(r["command"])
    for j, sg in enumerate(doc["suggestions"], len(cmds) + 1):
        click.echo(f"  {j}. {sg['preset']}: {esc(sg['command'])}")
        cmds.append(sg["command"])
    if not cmds:
        click.echo("  no providers listed for this model yet: `mll route suggest MODEL_ID --refresh` or "
                   "`mll probe URL --intensity 3`")
        return
    if _isatty(sys.stdin) and _isatty(sys.stdout) and not IN_SHELL.get() and os.environ.get("TERM") != "dumb":
        n = click.prompt("pick a number to print its command (Enter to skip)", default="", show_default=False)
        if str(n).strip().isdigit() and 1 <= int(n) <= len(cmds):
            click.echo(esc(cmds[int(n) - 1]))       # printed, never run


# ---------------------------------------------------------------- reference data (v0.31.0)
REFDATA_EPILOG = ("Reference data is evidence, not a verdict. `redistributable` is each source's own declaration; rows "
                  "of a source that is not redistributable stay in refdata.sqlite and are only printed by `refdata "
                  "show/status/diff`. Saves that change a profile's reference evidence add history rows (they count "
                  "toward `drift --prune` and `drift --history --limit`).")


def _refdata_errors(call):
    from .detectors.endpoint import escape_control
    from .refdata.validate import CreatorsFileError
    from .service import NotFound, RefdataUsage
    try:
        return call()
    except RefdataUsage as exc:
        raise click.UsageError(escape_control(str(exc))) from None
    except (ValueError, NotFound, CreatorsFileError) as exc:
        raise click.ClickException(escape_control(str(exc))) from None


@main.group("refdata", epilog=REFDATA_EPILOG)
def refdata_group():
    """Reference data: creator prices and model facts from creators.yaml (ModelLens's own, each row citing the
    creator's pricing page) and models.dev (MIT), kept in $MODELLENS_HOME/refdata.sqlite (a snapshot ships with mll).
    Only `refdata update` sends a request: one GET to models.dev, without any credential."""


@refdata_group.command("update", epilog=REFDATA_EPILOG)
@click.option("--source", default=None, metavar="NAME", help="update this source only (creators, models.dev, or a "
                                                             "plugin's source)")
@progress_options
@click.pass_obj
def refdata_update(lens, source, verbose, quiet):
    """Read every reference source (creators.yaml locally; models.dev with one GET, no credential, no redirect, at most
    32 MiB), validate it, store what changed, then re-apply the reference evidence to stored endpoint profiles. A
    source that fails keeps its last good rows (`refdata status` shows why)."""
    from .detectors.endpoint import escape_control as esc
    prog = progress_for(verbose, quiet)
    with _reporting(prog, "refdata update"):
        doc = _refdata_errors(lambda: lens.refdata_update(source, progress=prog))
    bad = 0
    for r in doc["sources"]:
        if r["status"] == "ok":
            click.echo(f"refdata update: {r['source']} ok (+{r['added']} added, {r['changed']} changed, "
                       f"{r['removed']} removed)")
            for n in r.get("notes", [])[:5]:
                click.echo(f"  note: {esc(str(n))}")
            if len(r.get("notes", [])) > 5:
                click.echo(f"  note: {len(r['notes']) - 5} more (see `mll refdata status`)")
        else:
            # 0.31.1: a keyed source without its key is a failure only when it was asked for (`--source NAME`)
            bad += 0 if r.get("key_missing") and source is None else 1
            click.secho(f"refdata update: {r['source']} {r['status']}: {esc(r['note'])} (its last good rows stay)",
                        fg="yellow")
    click.echo(f"refdata update: {_n(doc['requests'], 'request')} sent; "
               f"{_n(len(doc['profiles_updated']), 'profile')} with changed reference evidence saved")
    if bad:
        raise SystemExit(1)


def _source_dates(v, name: str) -> str:
    s = v.sources.get(name) or {}
    if name == "creators":
        days = sorted({str(p.get("retrieved_at") or "")[:10] for p in v.prices if p["source"] == "creators"} - {""})
        return f"read {days[-1]}" if days else "read date unknown"
    return f"fetched {str(s.get('last_ok_at') or '')[:10] or 'never'}"


def _attribution_lines(v, names) -> list[str]:
    from .detectors.endpoint import escape_control as esc
    out = []
    for n in dict.fromkeys(names):
        s = v.sources.get(n) or {}
        if not v.redistributable(n):      # 0.31.1 (plan mll-aa §1.4): the terms' wording, without the licence label
            out.append(f"Source: {esc(str(s.get('attribution') or n))}, {_source_dates(v, n)}")
            continue
        out.append(f"Source: {esc(str(s.get('attribution') or n))} ({esc(str(s.get('licence') or '?'))}), "
                   f"{_source_dates(v, n)}")
    return out


@refdata_group.command("status", epilog=REFDATA_EPILOG)
@click.option("--json", "as_json", is_flag=True, help="print the status as JSON")
def refdata_status(as_json):
    """Per source: licence, redistributable (the source's declaration), last good update and last try, note, rows,
    and whether its data is older than 60 days. Reads only (never creates refdata.sqlite)."""
    from datetime import date

    from . import refdata as rd
    from .detectors.endpoint import escape_control as esc
    from .refdata import store as rs
    from .refdata import sources as rsrc
    v = rs.read_view()
    keyed = {s.name: s for s in rsrc.all_sources() if s.credential}      # 0.31.1: key set | not set, never the value
    rows = []
    known = {**{n: dict(s) for n, s in v.sources.items()},
             **{n: {"licence": s.licence, "attribution": s.attribution, "redistributable": s.redistributable}
                for n, s in keyed.items() if n not in v.sources}}
    for name in sorted(known, key=lambda n: (n not in ("creators", "models.dev"), n)):
        s = known[name]
        when = _source_dates(v, name).split(" ", 1)[1]
        try:
            stale = (date.today() - date.fromisoformat(when)).days > rd.STALE_DAYS
        except ValueError:
            stale = None
        rows.append({"name": name, "licence": s.get("licence"), "attribution": s.get("attribution"),
                     "redistributable": bool(s.get("redistributable")), "last_ok_at": s.get("last_ok_at"),
                     "last_try_at": s.get("last_try_at"), "note": s.get("last_note"),
                     "models": sum(1 for (src, _) in v.models if src == name),
                     "prices": sum(1 for p in v.prices if p["source"] == name), "stale": stale})
        if name in keyed:
            rows[-1]["key"] = "set" if rsrc.key_of(keyed[name]) else "not set"
    origin = {"store": str(rs._home_path()), "snapshot": "snapshot (no refdata.sqlite yet)", "none": "none"}[v.origin]
    if as_json:
        click.echo(json.dumps({"origin": v.origin, "sources": rows}, indent=2))
        return
    click.echo(f"refdata: {esc(origin)}")
    if not rows:
        click.echo("  no reference data (run `mll refdata update`)")
    for r in rows:
        red = "redistributable" if r["redistributable"] else "not redistributable"
        click.echo(f"  {esc(r['name']):<12} {esc(str(r['licence'])):<13} {red} (declared by the source); "
                   f"{_n(r['models'], 'model')}, {_n(r['prices'], 'price')}; last ok "
                   f"{esc(str(r['last_ok_at'] or 'never'))[:25]}, last try {esc(str(r['last_try_at'] or 'never'))[:25]}"
                   + (f"; older than {rd.STALE_DAYS} days" if r["stale"] else "")
                   + (f"; key {r['key']}" if "key" in r else ""))
        if r["note"]:
            click.echo(f"    note: {esc(str(r['note']))}")


def _ref_doc(v, rid: str, display: bool = True) -> dict:
    from .refdata import match as rm
    facts = [{"source": src, **{k: m.get(k) for k in ("name", "family", "release_date", "knowledge_cutoff",
                                                        "open_weights", "retrieved_at")}}
             for (src, r), m in sorted(v.models.items()) if r == rid and (display or v.redistributable(src))]
    prices = [{k: p.get(k) for k in ("source", "seller", "input", "output", "cache_read", "cache_write", "effective",
                                     "valid_from", "valid_to", "source_url", "retrieved_at")}
              for p in v.prices if p["ref_id"] == rid and (display or v.redistributable(p["source"]))]
    prices.sort(key=lambda p: (p["seller"] != rid.split("/")[0], p["source"], p["seller"], p["valid_from"] or ""))
    doc = {"ref_id": rid, "facts": facts, "prices": prices,
           "conflicts": rm.conflicts(rm.creator_prices(v, rid, rm.today(), display=display))}
    # 0.31.1 (plan mll-aa §2-3): a source's facts (its model entry's `values`, with `version`) and speeds; only when a
    # source gave some (0.31.0's document otherwise)
    for f in facts:
        vals = [x for x in v.facts if x["ref_id"] == rid and x["source"] == f["source"]]
        if vals:
            f["values"] = {x["key"]: x["value"] for x in vals}
            f["version"] = next((x["version"] for x in vals if x.get("version") is not None), None)
    speeds = [{k: x.get(k) for k in ("source", "statistic", "tokens_per_s", "ttft_s", "as_of", "retrieved_at")}
              for x in v.speeds if x["ref_id"] == rid and (display or v.redistributable(x["source"]))]
    if speeds:
        doc["speeds"] = speeds
    return doc


def _refnum(x) -> str:
    """A reference value as received (no rounding: the shortest text that reads back as the same number)."""
    f = float(x)
    return str(int(f)) if f.is_integer() and abs(f) < 1e15 else repr(f)


def _label(v, src: str, kind: str, default: str, **values) -> str:
    """0.31.1: the source's own heading (`RefSource.labels`) with `{version}`/`{statistic}` replaced, escaped."""
    from .detectors.endpoint import escape_control as esc
    from .refdata import sources as rsrc
    s = next((x for x in rsrc.all_sources() if x.name == src), None)
    text = ((s.labels or {}).get(kind) if s is not None else None) or default
    for k, val in values.items():
        text = text.replace("{" + k + "}", str(val))
    return esc(text)


@refdata_group.command("show", epilog=MODEL_ID_HELP)
@click.argument("target", metavar="MODEL_ID|NAME")
@click.option("--json", "as_json", is_flag=True, help="print the reference data as JSON")
@click.pass_obj
def refdata_show(lens, target, as_json):
    """The reference data for a profile (MODEL_ID: its match, as it is applied) or a model name (NAME: normalised
    lookup): facts and prices, each with its source and date, conflict notes, candidates when unmatched, and one
    attribution line per source shown."""
    from .detectors.endpoint import escape_control as esc
    from .refdata import match as rm
    v = lens._reference_view()
    doc: dict = {"query": target}
    try:
        pid = resolve_model_id(lens, target)
    except click.ClickException:
        pid = None
    if pid is not None:
        p = lens.get(pid)
        m = rm.match(v, p.evidence, p.id, p.target.model_hint)
        doc.update(id=p.id, match=m, stored={k: p.get(k) for k in rm.FIELDS if p.get(k) is not None})
        rid = m["ref_id"]
    else:
        rid, cands = rm.lookup(v, target, display=True)
        doc["match"] = {"ref_id": rid, "method": "name" if rid else "none", "candidates": cands}
    if rid is not None:
        doc["reference"] = _ref_doc(v, rid, display=True)
    shown = sorted({x["source"] for x in (doc.get("reference") or {}).get("facts", []) + (doc.get("reference") or {})
                    .get("prices", []) + (doc.get("reference") or {}).get("speeds", [])},
                   key=lambda n: (not v.redistributable(n), n))    # 0.31.1: a non-redistributable source's line last
    doc["attribution"] = _attribution_lines(v, shown)
    if as_json:
        click.echo(json.dumps(doc, indent=2, default=str))
        return
    m = doc["match"]
    head = f"[{doc['id']}] " if doc.get("id") else ""
    free_line = _free_line(lens.get(pid)) if pid is not None else None     # v0.33.0 (plan §5): text output only
    if rid is None:
        click.echo(f"{head}{esc(target)}: no reference model" + (f" (mapped to {esc(m['mapped'])}, no longer in the "
                                                                   "reference data)" if m.get("mapped") else ""))
        if m.get("candidates"):
            click.echo(f"  candidates: {esc(', '.join(m['candidates']))}")
        if free_line:
            click.echo(free_line)
        return
    how = {"user": "your mapping", "name-match": f"name match on {esc(str(m.get('served') or ''))}",
           "name": "name lookup"}.get(m["method"], m["method"])
    click.secho(f"{head}{esc(rid)} ({how})", bold=True)
    for f in doc["reference"]["facts"]:
        bits = [f"{k} {esc(str(f[k]))}" for k in ("name", "family", "release_date", "knowledge_cutoff", "open_weights")
                if f.get(k) is not None]
        click.echo(f"  facts [{esc(f['source'])}]: {', '.join(bits) or '-'}")
    for pr in doc["reference"]["prices"]:
        role = "creator" if pr["seller"] == rid.split("/")[0] else f"seller {esc(pr['seller'])}"
        extra = "".join(f", {k.replace('_', ' ')} {pr[k]:g}" for k in ("cache_read", "cache_write")
                        if pr.get(k) is not None)
        eff = f"; {esc(str(pr['effective']))}" if pr.get("effective") else ""
        click.echo(f"  price [{esc(pr['source'])}, {role}]: input {pr['input']:g}, output {pr['output']:g}{extra} "
                   f"USD per 1M tokens{eff} (since {esc(str(pr.get('retrieved_at') or '?'))[:10]})")
    for f in doc["reference"]["facts"]:          # 0.31.1: a source's facts under its own heading
        if f.get("values"):
            ver = esc(str(f.get("version") if f.get("version") is not None else "?"))
            head = _label(v, f["source"], "facts", f"facts v{{version}}", version=ver)
            vals = ", ".join(f"{esc(k)} {_refnum(x)}" for k, x in f["values"].items())
            click.echo(f"  {head} [{esc(f['source'])}]: {vals}")
    for sp in doc["reference"].get("speeds", []):
        head = _label(v, sp["source"], "speeds", "Speed ({statistic})", statistic=esc(str(sp["statistic"])))
        bits = ([f"{_refnum(sp['tokens_per_s'])} output tokens/s"] if sp.get("tokens_per_s") is not None else []) + \
               ([f"time to first token {_refnum(sp['ttft_s'])} s"] if sp.get("ttft_s") is not None else [])
        click.echo(f"  {head} [{esc(sp['source'])}]: {', '.join(bits)}")
    for c in doc["reference"]["conflicts"]:
        click.secho(f"  conflict: {esc(c)}", fg="yellow")
    if free_line:
        click.echo(free_line)
    for ln in doc["attribution"]:
        click.echo(ln)


@refdata_group.command("diff", epilog=REFDATA_EPILOG)
@click.option("--json", "as_json", is_flag=True, help="print the changes as JSON")
def refdata_diff(as_json):
    """The last update's added, changed and removed reference models per source (with the changed prices' history)."""
    from .detectors.endpoint import escape_control as esc
    from .refdata import store as rs
    rows = rs.last_updates()
    if as_json:
        click.echo(json.dumps({"updates": rows}, indent=2, default=str))
        return
    if not rows:
        click.echo("refdata diff: no update recorded yet (`mll refdata update`)")
    for r in rows:
        click.echo(f"{esc(r['source'])} (update {esc(str(r['at']))}): +{r['added']} added, {r['changed']} changed, "
                   f"{r['removed']} removed")
        for kind in ("added", "changed", "removed"):
            ids = r["detail"].get(kind) or []
            if ids:
                more = int(r.get(kind) or 0) - len(ids)
                click.echo(f"  {kind}: {esc(', '.join(ids))}" + (f" (+{more} more)" if more > 0 else ""))
        for rid, hist in (r.get("price_history") or {}).items():
            line = "; ".join(f"{esc(str(h['seller']))} {h['input']:g}/{h['output']:g} since "
                             f"{esc(str(h['retrieved_at'] or '?'))[:10]}" for h in hist)
            click.echo(f"  {esc(rid)} price history (newest first): {line}")


@refdata_group.command("map", epilog="MODEL_ID: the exact profile ID (no prefix: this changes stored data).")
@click.argument("pid", metavar="MODEL_ID")
@click.argument("ref_id", metavar="REF_ID")
@click.pass_obj
def refdata_map(lens, pid, ref_id):
    """Map a profile to a reference model yourself (authoritative over the name match); REF_ID must exist (see
    `refdata show NAME`). Re-applies the reference evidence to that profile."""
    doc = _refdata_errors(lambda: lens.refdata_map(pid, ref_id))
    click.echo(f"mapped {doc['id']} to {ref_id}" + ("" if doc["saved"] else " (reference evidence unchanged)"))


@refdata_group.command("unmap", epilog="MODEL_ID: the exact profile ID (no prefix: this changes stored data).")
@click.argument("pid", metavar="MODEL_ID")
@click.pass_obj
def refdata_unmap(lens, pid):
    """Remove your mapping of a profile; the name match applies again."""
    doc = _refdata_errors(lambda: lens.refdata_map(pid, None))
    click.echo(f"unmapped {doc['id']}" + ("" if doc["saved"] else " (reference evidence unchanged)"))


# ---------------------------------------------------------------- free models (v0.33.0)
FREE_EPILOG = ("Free per the listings: evidence, not a promise. Free tiers change and may log or train on prompts (see "
               "each offer's data policy). Only `free update` (keyless GETs) and `free check` (one keyed request per "
               "offer) send requests; neither ever runs by itself. Saves that change a profile's free link add history "
               "rows (they count toward `drift --prune`).")


def _free_errors(call):
    from .detectors.endpoint import escape_control
    from .free.tiers import TiersFileError
    from .free.views import FreeUsage
    from .service import NotFound
    try:
        return call()
    except FreeUsage as exc:
        raise click.UsageError(escape_control(str(exc))) from None
    except (ValueError, NotFound, TiersFileError) as exc:
        raise click.ClickException(escape_control(str(exc))) from None


@main.group("free", epilog=FREE_EPILOG)
def free_group():
    """Free models across providers: what the openrouter, hf-router, deepinfra and sambanova listings mark as free
    (keyless GETs) and the documented free tiers of ModelLens's tiers.yaml, kept in $MODELLENS_HOME/free.sqlite.

    MODELLENS_FREE_OPENROUTER_URL, _HF_ROUTER_URL, _DEEPINFRA_URL and _SAMBANOVA_URL are for tests and trials only: http(s)
    to a loopback host (127.0.0.1, ::1, localhost); any other value refuses `free update` and `free check` (nothing sent)."""


@free_group.command("update", epilog=FREE_EPILOG)
@click.option("--source", default=None, metavar="NAME", help="update this source only (openrouter, hf-router, "
                                                             "deepinfra, sambanova, tiers)")
@progress_options
@click.pass_obj
def free_update(lens, source, verbose, quiet):
    """Read every free source: one keyless GET of each listing (no credential, no redirect, no retry, at most 32 MiB);
    openrouter also reads its providers list and the endpoint list of every `:free` model (at most 250). A source that
    fails keeps its last good rows (`free status` shows why). Never runs on a schedule."""
    from .detectors.endpoint import escape_control as esc
    prog = progress_for(verbose, quiet)
    with _reporting(prog, "free update"):
        doc = _free_errors(lambda: lens.free_update(source, progress=prog))
    bad = 0
    for r in doc["sources"]:
        if r["status"] in ("ok", "stopped"):
            word = "ok" if r["status"] == "ok" else "stopped early"
            click.echo(f"free update: {r['source']} {word} ({_n(r['offers'], 'offer')}; +{r['added']} new, "
                       f"{r['gone']} gone)")
            for n in r.get("notes", [])[:5]:
                click.echo(f"  note: {esc(str(n))}")
            if len(r.get("notes", [])) > 5:
                click.echo(f"  note: {len(r['notes']) - 5} more (see `mll free status`)")
            bad += r["status"] != "ok"
        else:
            bad += 1
            click.secho(f"free update: {r['source']} {r['status']}: {esc(r['note'])} (its last good rows stay)",
                        fg="yellow")
    click.echo(f"free update: {_n(doc['requests'], 'request')} sent; "
               f"{_n(len(doc['profiles_updated']), 'profile')} with a changed free link saved")
    if bad:
        raise SystemExit(1)


def _free_row_line(o: dict) -> str:
    from .detectors.endpoint import escape_control as esc
    ctx = f"{o['context']:,} ctx" if isinstance(o.get("context"), int) else "ctx ?"
    gone = f", gone {esc(str(o.get('gone_at') or '')[:10])}" if o["status"] == "gone" else ""
    stale = ", stale" if o.get("stale") else ""
    return (f"  {esc(o['model'])}  [{esc(o['source'])}] {esc(o['provider'] or '-')}, {esc(o['basis'])}, {ctx}, "
            f"checked {esc(str(o.get('last_checked') or '?')[:10])}{gone}{stale}")


@free_group.command("list", epilog=FREE_EPILOG)
@click.option("--provider", default=None, metavar="NAME", help="only this upstream provider")
@click.option("--source", default=None, metavar="NAME", help="only this source")
@click.option("--all", "all_", is_flag=True, help="also rows a later read no longer listed (gone)")
@click.option("--json", "as_json", is_flag=True, help="print the rows as JSON")
def free_list(provider, source, all_, as_json):
    """The current free offers, one line each (model, source, provider, basis, context, last checked), sorted by source
    then model; one attribution line per source. Reads only (no request, never creates free.sqlite)."""
    from .free import views
    doc = _free_errors(lambda: views.list_doc(provider, source, all_))
    if as_json:
        click.echo(json.dumps(doc, indent=2))
        return
    if not doc["offers"]:
        click.echo("free: no offers stored (run `mll free update`)")
        return
    for o in doc["offers"]:
        click.echo(_free_row_line(o))
    for ln in doc["attribution"]:
        click.echo(ln)
    click.echo(doc["note"])


@free_group.command("show", epilog="MODEL: the provider's model id, matched exactly (not a profile ID).\n\n"
                                   + FREE_EPILOG)
@click.argument("model", metavar="MODEL")
@click.option("--source", default=None, metavar="NAME", help="only this source")
@click.option("--json", "as_json", is_flag=True, help="print the offers as JSON")
def free_show(model, source, as_json):
    """Every stored row of one provider model id (exact): dates, limits, data policy, the last usability check, then
    the exact `mll probe` command (printed, never run). Reads only."""
    from .detectors.endpoint import escape_control as esc
    from .free import views
    doc = _free_errors(lambda: views.show_doc(model, source))
    if as_json:
        click.echo(json.dumps(doc, indent=2))
        return
    if not doc["offers"]:
        raise click.ClickException(f"no free offer stored for {esc(model)} (exact provider model id; see `mll free "
                                   "list`)")
    click.secho(esc(model), bold=True)
    for o in doc["offers"]:
        click.echo(_free_row_line(o))
        click.echo(f"    first seen {esc(str(o.get('first_seen') or '?')[:10])}, last seen "
                   f"{esc(str(o.get('last_seen') or '?')[:10])}"
                   + (f"; prices {esc(str(o['price_in']))}/{esc(str(o['price_out']))}" if o.get("price_in") else ""))
        f = o.get("facts") or {}
        if o["source"] == "tiers":
            click.echo(f"    page {esc(str(f.get('url')))} (read {esc(str(f.get('read')))}"
                       + (f"; older than {_free_stale_days()} days" if o.get("stale") else "") + ")"
                       + ("; needs a key" if f.get("needs_key") else ""))
        elif f:
            click.echo(f"    endpoint: {esc(json.dumps(f, sort_keys=True))}")
        if o.get("limits") is not None:
            click.echo(f"    limits: {esc(json.dumps(o['limits'], sort_keys=True))}")
        if o.get("data_policy"):
            click.echo(f"    data policy (listed): {esc(json.dumps(o['data_policy'], sort_keys=True))}")
        if o.get("note"):
            click.echo(f"    note: {esc(str(o['note']))}")
        u = o.get("usable")
        if isinstance(u, dict):
            click.echo(f"    usable: {esc(str(u.get('status')))} (checked {esc(str(u.get('at'))[:10])})"
                       + (f": {esc(str(u['note']))}" if u.get("note") else ""))
    for n in doc["notes"]:
        click.echo(f"  note: {esc(n)}")
    for c in doc["commands"]:
        click.echo(f"  {esc(c)}")
    for ln in doc["attribution"]:
        click.echo(ln)
    click.echo(f"free per the listing; {doc['warning']}")


def _free_stale_days() -> int:
    from .free import STALE_DAYS
    return STALE_DAYS


@free_group.command("status", epilog=FREE_EPILOG)
@click.option("--json", "as_json", is_flag=True, help="print the status as JSON")
def free_status(as_json):
    """Per source: last good update and last try, current and gone offers, requests of the last update, note, and
    `redistributable` (the source's declaration). Reads only."""
    from .detectors.endpoint import escape_control as esc
    from .free import views
    doc = views.status_doc()
    if as_json:
        click.echo(json.dumps(doc, indent=2))
        return
    for r in doc["sources"]:
        red = "redistributable" if r["redistributable"] else "not redistributable"
        click.echo(f"  {esc(r['name']):<11} {red}; {_n(r['offers'], 'offer')} ({r['gone']} gone); last ok "
                   f"{esc(str(r['last_ok_at'] or 'never'))[:25]}, last try {esc(str(r['last_try_at'] or 'never'))[:25]}"
                   + (f"; {_n(r['requests'], 'request')} last time" if r.get("requests") is not None else ""))
        if r["note"]:
            click.echo(f"    note: {esc(str(r['note']))}")


@free_group.command("check", epilog="MODEL: the provider's model id, matched exactly (not a profile ID). One check of "
                                    "an openrouter `:free` model uses one of its 50 free requests a day (under 10 "
                                    "purchased credits).\n\n" + FREE_EPILOG)
@click.argument("model", metavar="MODEL")
@click.option("--source", default=None, metavar="NAME", help="only this source's offers")
@click.option("--provider", default=None, metavar="NAME", help="only this upstream provider's offer")
@progress_options
@click.pass_obj
def free_check(lens, model, source, provider, verbose, quiet):
    """Send one keyed, minimal chat request per current offer of MODEL ("Reply with MLL.", max_tokens 1, no retry, no
    redirect; at most 5) to the endpoint of the offer's source, and store whether it answered (`usable`: answered, 402,
    429, 401, not_found (HTTP 404: listed but not served; run `free update`) or error, with its date). The key ($MODELLENS_API_KEY) goes only to that endpoint; the reply text is never
    stored. Never part of `free update`, a probe or anything automatic."""
    from . import free as fr
    from . import hooks
    from .detectors.endpoint import credential_origin, escape_control as esc, origin_text
    targets = _free_errors(lambda: lens.free_check_targets(model, source, provider))
    key = os.environ.get("MODELLENS_API_KEY")
    foreign = fr.foreign_key(key, {t["endpoint"] for t in targets})
    if foreign:                      # fix round m6: refused before the credentials line
        raise click.ClickException(esc(foreign))
    if not hooks.plan_only():        # revision M3: where the key goes, on every run (plan-only prints its own lines)
        for t in targets:
            click.echo(f"credentials: {origin_text(credential_origin(t['base'], 'openai', key))}")
    prog = progress_for(verbose, quiet)
    with _reporting(prog, "free check"):
        doc = _free_errors(lambda: lens.free_check(model, source, provider, progress=prog))
    for r in doc["results"]:
        u = r["usable"]
        click.echo(f"free check: {esc(model)} [{esc(r['source'])}] {esc(r['provider'] or '-')}: {esc(u['status'])}"
                   + (f" ({esc(str(u['note']))})" if u.get("note") else ""))
    click.echo(f"free check: {_n(doc['requests'], 'request')} sent")


@main.command("list")
@click.option("--family", help="only this family, e.g. llama, qwen, gpt")
@click.pass_obj
def list_(lens, family):
    """List catalogued models (newest first), optionally by family.

    Remove entries with `mll remove MODEL_ID` (see `mll remove --help`)."""
    for r in lens.store.list(family):
        click.echo(_list_row(r))
        p = None if "modify" in lens.ext else lens.store.get(r["id"])
        if p is not None and lens.unverified_note(p):
            click.secho("          ^ unverified (mll-modify not loaded)", fg="yellow")


# ---------------------------------------------------------------- remove (v0.22.0, plan v0.22.0 + revisions)
NOT_TOUCHED = "Files on disk and plugin records (e.g. gate verdicts, the cost ledger) are not touched."
NO_TERMINAL = "remove needs --yes when there is no terminal to confirm on"


def _isatty(stream) -> bool:
    try:
        return bool(stream.isatty())
    except (AttributeError, ValueError):
        return False


def _can_ask_on_terminal() -> bool:
    """One-shot `remove`: a person can answer only when stdin and stderr are terminals and TERM is not dumb."""
    return _isatty(sys.stdin) and _isatty(sys.stderr) and os.environ.get("TERM") != "dumb"


def _n(count: int, one: str, many: str | None = None) -> str:
    return f"{count} {one if count == 1 else (many or one + 's')}"


def _counts(n_hist: int, n_evals: int, n_jobs: int) -> str:
    return f"{_n(n_hist, 'history entry', 'history entries')}, {_n(n_evals, 'eval run')}, {_n(n_jobs, 'job')}"


def _summary_lines(summary: list[dict], dry_run: bool) -> list[str]:
    """Everything from the store escaped (control and format characters visible); full IDs; name cut to 40 as in
    `list`."""
    from .detectors.endpoint import escape_control as esc
    pad = " " * (ID_LEN + 2)
    out = []
    for info in summary:
        out.append(_list_row(info))
        out.append(f"{pad}history {info['history']}, eval runs {info['evals']}, jobs {info['jobs']}")
        if info["children"]:
            out.append(pad + "children: " + ", ".join(f"{esc(c['id'])} ({c['field']})" for c in info["children"]))
        if info["live_jobs"]:
            out.append(pad + "live jobs: " + ", ".join(f"{esc(j['id'])} ({esc(str(j['status']))})"
                                                       for j in info["live_jobs"]))
    h, e, j = (sum(i[k] for i in summary) for k in ("history", "evals", "jobs"))
    out.append(f"{_n(len(summary), 'profile')}, {_counts(h, e, j)} {'would' if dry_run else 'will'} be removed"
               f"{' (dry run)' if dry_run else ''}. {NOT_TOUCHED}")
    return out


def _refusals(summary: list[dict], force: bool) -> list[dict]:
    from .service import conflict_message
    out = []
    for info in summary:
        if info["live_jobs"]:
            jobs = [j["id"] for j in info["live_jobs"]]
            out.append({"id": info["id"], "reason": conflict_message(info["id"], jobs=jobs), "jobs": jobs})
        elif info["children"] and not force:
            out.append({"id": info["id"], "reason": conflict_message(info["id"], children=info["children"]),
                        "children": info["children"]})
    return out


def _resolve_all(lens, values) -> tuple[list[str], list[str]]:
    """(resolved full IDs, de-duplicated in first-seen order; every error message). No path, no URL."""
    from .detectors.endpoint import escape_control
    pids, errors = [], []
    for v in values:
        pid, rows = match_model_id(lens.store, v)
        if pid is not None:
            if pid not in pids:
                pids.append(pid)
        elif rows:
            errors.append("\n".join(ambiguous_lines(v, rows)))
        else:
            errors.append(f"no profile '{escape_control(v)}' (see `mll list`)")
    return pids, errors


def _filtered(lens, family: str | None, kind: str | None) -> tuple[list[str], str | None]:
    """(IDs matching the filters, the error when none): an explicit comparison, never `Store.list`'s truthiness."""
    from .detectors.endpoint import escape_control
    rows = lens.store.list()
    hits = [r["id"] for r in rows if (family is None or r["family"] == family) and (kind is None or r["kind"] == kind)]
    if hits:
        return hits, None
    msg = "nothing to remove"
    if family is not None:
        near = sorted({r["family"] for r in rows if (r["family"] or "").lower() == family.lower()
                       and r["family"] != family and (kind is None or r["kind"] == kind)})
        if near:                              # work review F6: every case variant present
            q = [f"'{escape_control(f)}'" for f in near]
            alts = q[0] if len(q) == 1 else f"{', '.join(q[:-1])} or {q[-1]}"
            msg += f" (families are matched exactly; did you mean {alts}?)"
    return [], msg


def _ask(question: str) -> bool | str:
    """True/False for an answer; "no terminal" when nobody can be asked. Ctrl-C/EOF at the question is a no."""
    from . import hooks
    if IN_SHELL.get():
        confirm = hooks.shell_confirm()
        if confirm is None:
            return "no terminal"
    elif _can_ask_on_terminal():
        def confirm(q):
            return click.confirm(q, default=False, err=True)
    else:
        return "no terminal"
    try:
        return bool(confirm(question))
    except (click.Abort, EOFError, KeyboardInterrupt):
        click.echo("", err=True)
        return False


@contextlib.contextmanager
def _sigint_flag(state: dict):
    """A flag-only SIGINT handler for the removal loop (main thread only; DEVELOPMENT §3.17: it never touches the
    store, its lock or buffered output). An interrupt is acted on between profiles, so a committed profile is always
    reported."""
    import signal
    import threading
    if threading.current_thread() is not threading.main_thread():
        yield
        return

    def handler(signum, frame):
        state["interrupted"] = True
    old = signal.signal(signal.SIGINT, handler)
    try:
        yield
    finally:
        signal.signal(signal.SIGINT, old if old is not None else signal.SIG_DFL)


@main.command("remove", epilog=MODEL_ID_HELP)
@click.argument("model_ids", nargs=-1, metavar="[MODEL_ID]...")
@click.option("--family", default=None, help="remove every profile of this family (exact match, as `list --family`)")
@click.option("--kind", type=click.Choice(["file", "endpoint"]), default=None, help="remove every profile of this kind")
@click.option("--dry-run", is_flag=True, help="show what would be removed; remove nothing")
@click.option("--yes", "-y", is_flag=True, help="do not ask (required when there is no terminal to ask on)")
@click.option("--force", is_flag=True, help="remove a lineage parent and keep its children (their lineage is not "
              "rewritten; `show` marks the parent removed)")
@click.option("--json", "as_json", is_flag=True, help="print one JSON document with the full removed records "
              "(a backup as sensitive as the catalog); the summary goes to stderr")
@click.pass_obj
def remove(lens, model_ids, family, kind, dry_run, yes, force, as_json):
    """Remove catalogue entries: profiles with their history, eval runs and jobs.

    Name the profiles (MODEL_ID...) or select them with --family/--kind, never both. A summary is printed first and
    the removal is confirmed (or --yes). A lineage parent with children is refused unless --force; a profile a live
    job uses is always refused. Files on disk and plugin records are not touched."""
    if model_ids and (family is not None or kind is not None):
        raise click.UsageError("name the profiles or use --family/--kind, not both")
    if family is not None and not family.strip():
        raise click.UsageError("--family needs a family name (an empty value would select everything)")
    if not model_ids and family is None and kind is None:
        raise click.UsageError("name the profiles to remove (MODEL_ID...) or use --family/--kind")
    doc = {"dry_run": bool(dry_run), "removed": [], "already_gone": [], "refused": [], "errors": [], "stopped": None}
    try:
        code = _remove_run(lens, doc, model_ids, family, kind, dry_run, yes, force, as_json)
    except KeyboardInterrupt:                # work review F2: Ctrl-C outside the loop (resolution, summary, records)
        doc["stopped"] = "interrupted"
        click.echo(f"interrupted: removed {len(doc['removed'])}", err=True)
        code = 130
    except BaseException:
        if doc["stopped"] is None:
            doc["stopped"] = "error"
        raise
    finally:                                 # one document on every exit path after argument parsing (review M2)
        if as_json:
            click.echo(json.dumps(doc, indent=2))
    if code:
        raise SystemExit(code)


def _remove_run(lens, doc, model_ids, family, kind, dry_run, yes, force, as_json) -> int:
    from .detectors.endpoint import escape_control as esc
    from .service import Conflict, NotFound
    err = lambda text: click.echo(text, err=True)                    # noqa: E731
    out = err if as_json else click.echo
    # review M1: in a real run the summary goes to the question's stream (stderr); in a dry run it is the result
    say_summary = err if (as_json or not dry_run) else click.echo
    if model_ids:
        pids, errors = _resolve_all(lens, model_ids)
        if errors:
            doc["errors"], doc["stopped"] = errors, "unresolved"
            for e in errors:
                err(f"Error: {e}")
            err("nothing removed")
            return 1
    else:
        pids, msg = _filtered(lens, family, None if kind is None else kind)
        if msg:
            doc["errors"], doc["stopped"] = [msg], "nothing to remove"
            err(f"Error: {msg}")
            return 1
    summary = lens.removal_summary(pids)
    listed = {i["id"] for i in summary}
    for pid in pids:                     # gone between resolution and the summary
        if pid not in listed:
            doc["already_gone"].append(pid)
            err(f"already gone {pid}")
    if not summary:
        return 0
    for ln in _summary_lines(summary, dry_run):
        say_summary(ln)
    refused = _refusals(summary, force)
    if refused:
        doc["refused"], doc["stopped"] = refused, "refused"
        for r in refused:
            err(f"refused: {esc(r['reason'])}")
        err("dry run: remove would exit 1 (nothing would be removed)" if dry_run else "nothing removed")
        return 1
    if dry_run:
        for info in summary:
            rec = lens.store.removal_record(info["id"])
            if rec is not None:
                doc["removed"].append(rec)
        if not as_json:
            click.echo("dry run: nothing removed")
        return 0
    if not yes:
        n = len(summary)
        answer = _ask(f"Remove {n} profile{'' if n == 1 else 's'}?")
        if answer == "no terminal":
            doc["stopped"] = "no terminal"
            err(f"Error: {NO_TERMINAL}; nothing removed")
            return 1
        if not answer:
            doc["stopped"] = "not confirmed"
            err("nothing removed")
            return 1
    state = {"interrupted": False}
    along = tuple(i["id"] for i in summary)
    totals = [0, 0, 0]
    with _sigint_flag(state):
        for info in summary:
            if state["interrupted"]:
                doc["stopped"] = "interrupted"
                break
            pid = info["id"]
            try:
                rec = lens.remove(pid, force=force, along=along)
            except NotFound:
                doc["already_gone"].append(pid)
                err(f"already gone {pid}")
                continue
            except Conflict as exc:
                entry = {"id": pid, "reason": str(exc)}
                if exc.jobs:
                    entry["jobs"] = exc.jobs
                else:
                    entry["children"] = exc.children
                doc["refused"].append(entry)
                doc["stopped"] = "refused"
                err(f"refused: {esc(str(exc))}")
                break
            except sqlite3.OperationalError as exc:
                doc["stopped"] = "locked" if "locked" in str(exc).lower() else "error"
                doc["errors"].append(str(exc))
                if doc["stopped"] == "error":
                    err(f"database error: {esc(str(exc))}")
                break
            except KeyboardInterrupt:                # safety net: the transaction rolled back
                doc["stopped"] = "interrupted"
                break
            doc["removed"].append(rec)
            totals = [totals[0] + len(rec["history"]), totals[1] + len(rec["evals"]), totals[2] + len(rec["jobs"])]
            out(f"removed {_removed_line(info)}")
        else:
            if state["interrupted"]:
                doc["stopped"] = "interrupted"
    k = len(doc["removed"])
    out(f"removed {_n(k, 'profile')} ({_counts(*totals)})")
    if doc["stopped"] == "locked":
        err(f"database is locked (is `mll serve` writing?); removed {k} of {len(summary)}")
    elif doc["stopped"] is not None:
        err(f"stopped ({doc['stopped']}): removed {k} of {len(summary)}")
    return 130 if doc["stopped"] == "interrupted" else 1 if doc["stopped"] else 0


def _removed_line(info: dict) -> str:
    from .detectors.endpoint import escape_control as esc
    return f"{esc(str(info['id']))} {esc(str(info['kind']))} {esc(str(info['name'] or ''))} {esc(str(info['location']))}"


def _list_row(r: dict) -> str:
    """One `list` line; name, family and location escaped (v0.22.0; identical bytes for printable text)."""
    from .detectors.endpoint import escape_control as esc
    return (f"{esc(str(r['id']))}  {esc(str(r['kind'] or '?')):<8} {esc(str(r['family'] or '?')):<10} "
            f"{esc(str(r['name'] or ''))[:40]:<40} {esc(str(r['location']))}")


def _level2_note(e) -> None:
    """Work review F3: `show --evidence` prints the note of level-2 guardrail evidence (sources `probe:guardrails:N`);
    other evidence prints as before."""
    if e.note and str(e.source).startswith("probe:guardrails:"):
        for ln in _wrapped("note", e.note):
            click.echo("  " + ln)


# ---------------------------------------------------------------- show --format / -o (v0.24.0, plan v0.24.0 §1.2-1.4)
MAX_EXPORT_BYTES = 64 * 1024 * 1024
EVIDENCE_TEXT_ONLY = ("--evidence applies to --format text only; json and exporters decide what they include (json: the "
                      "full evidence list; cyclonedx and stix: every field's confidence and sources)")


# work review R7 (CON decision): what `json` is, where `--format` is described
JSON_NOTE = ("json: the stored profile as REST returns it (not scrubbed: base URL, discovered system prompt, reply text); "
             "share a cyclonedx BOM or a stix bundle instead")


class FormatOption(click.Option):
    """`--format`: a plain string option (revision m13) whose help is built from the loader's exporter record each time
    it is read (`show --help`, `command_tree()`), never from a list."""

    @property
    def help(self):
        from . import plugins
        rows = ["text (default)", "json"] + [f"{n} ({plugins.plugin_label(pn)})"
                                             for n, (pn, _) in plugins.exporters().items()]
        return ("output format: " + ", ".join(rows) + ". " + JSON_NOTE)

    @help.setter
    def help(self, value):
        pass


class OutputPath(click.Path):
    """`-o FILE`: typed as a path (the shell completes paths after it) but never resolved or checked by click
    (revision m13); `write_export` makes every check and every refusal is exit 1."""

    def convert(self, value, param, ctx):
        return os.fsdecode(value) if isinstance(value, bytes) else str(value)


class ExportRefused(click.ClickException):
    """Exit 1: the export failed or was refused; nothing was written."""


def unknown_format_message(name: str) -> str:
    from . import plugins
    from .detectors.endpoint import escape_control
    shown = escape_control(name)[:64]
    lines = [f"unknown format '{shown}': available formats: {', '.join(plugins.format_names())}"]
    if name in plugins.KNOWN_EXPORTERS:
        pkg = plugins.KNOWN_EXPORTERS[name]
        lines.append(f"'{shown}' is added by the {pkg} plugin ({plugins.KNOWN_EXPORTER_INSTALL[pkg]})")
    owners = plugins.withdrawn_exporters().get(name)
    if owners:
        lines.append(f"'{shown}' is provided by both {' and '.join(owners)} and was withdrawn (see mll doctor)")
    return "\n".join(lines)


def utc_z(stamp: str) -> str:
    """D5: an ISO-8601 time in UTC with `Z`, microseconds kept as stored; a value that does not parse is kept as is."""
    from datetime import datetime, timezone
    try:
        t = datetime.fromisoformat(str(stamp))
    except ValueError:
        return str(stamp)
    if t.tzinfo is None:
        t = t.replace(tzinfo=timezone.utc)
    t = t.astimezone(timezone.utc)
    return t.strftime("%Y-%m-%dT%H:%M:%S") + (f".{t.microsecond:06d}" if t.microsecond else "") + "Z"


def run_export(lens, p, name: str) -> str:
    """Run plugin exporter `name` on profile `p` in a local-only scope (plan §1.4, revisions M6, m11): any request or
    request plan is refused and counted; the result must be text of at most MAX_EXPORT_BYTES. Raises ExportRefused."""
    from . import hooks, plugins
    from .detectors.endpoint import escape_control
    from .secrets import scrub
    plugin_name, exporter = plugins.exporters()[name]
    ctx = hooks.ExportContext(history=lens.profile_history(p.id), lens=lens, generated_at=utc_z(p.updated_at))
    sent = f"exporter {name} tried to send a request (export is local); nothing was sent or written"
    with hooks.local_only("export") as state:
        try:
            out = exporter.export(p, ctx)
        except hooks.LocalOnlyBreach:
            raise ExportRefused(sent) from None
        except (hooks.PlanOnly, hooks.PlanOnlyBreach):
            raise
        except Exception as exc:  # noqa: BLE001 — a plugin's failure is reported, never a traceback
            msg = escape_control(scrub(str(exc), [os.environ.get("MODELLENS_API_KEY")]))[:300]
            raise ExportRefused(f"exporter {name} failed: {type(exc).__name__}: {msg}") from None
    if state["breaches"]:
        raise ExportRefused(sent)
    if not isinstance(out, str):
        raise ExportRefused(f"exporter {name} returned {type(out).__name__}, not text")
    return out


def _encoded(text: str) -> bytes:
    try:
        data = text.encode("utf-8")
    except UnicodeEncodeError as exc:
        raise ExportRefused(f"export is not valid text ({exc.reason}); nothing written") from None
    if len(data) > MAX_EXPORT_BYTES:
        raise ExportRefused(f"export is {len(data)} bytes, over the 64 MiB limit; nothing written")
    return data


CATALOGUE_SIDECARS = ("", "-wal", "-shm", "-journal")


def _is_catalogue(path, db_path: str | None) -> bool:
    """Whether `path` names the open catalogue or one of its sidecar files (revision m3 c; work review R1). Compared by
    file identity (st_dev, st_ino) against the DB and every existing sidecar, so a case variant on a case-insensitive
    volume or a hard link is caught; a sidecar that does not exist yet matches by the same parent folder (samefile)
    and a casefolded name."""
    from pathlib import Path
    if not db_path:
        return False
    db, path = Path(db_path), Path(path)
    names = [db.name + s for s in CATALOGUE_SIDECARS]
    if os.path.realpath(path) in {os.path.realpath(db.with_name(n)) for n in names}:
        return True
    try:
        info = os.stat(path)
    except OSError:
        info = None
    if info is not None:
        for n in names:
            try:
                other = os.stat(db.with_name(n))
            except OSError:
                continue
            if (info.st_dev, info.st_ino) == (other.st_dev, other.st_ino):
                return True
    try:
        same_folder = os.path.samefile(path.parent, db.parent)
    except OSError:
        return False
    return same_folder and path.name.casefold() in {n.casefold() for n in names}


def write_export(target: str, data: bytes, overwrite: bool, db_path: str | None = None) -> None:
    """`-o FILE` (plan §1.3, D3/D4, revision m3): the bytes go to a 0600 temporary file in the target's folder
    (`.mll-export-<16 hex>.tmp`, O_EXCL|O_NOFOLLOW), fsync'd, then linked into place (no clobber: fails if anything
    exists at the target, never follows a symlink) or, with `overwrite`, renamed over a regular file. Only the final
    component may not be a symlink; the open catalogue and its sidecar files are refused. The temporary file is removed
    on every path (KeyboardInterrupt included); no signal handler."""
    import errno
    import secrets as _secrets
    import stat as st
    from pathlib import Path

    from .detectors.endpoint import escape_control
    shown = escape_control(target)
    path = Path(target)
    if not path.name or target.endswith(os.sep):
        raise ExportRefused(f"{shown} is not a file name; nothing written")
    folder = path.parent

    def check_target():
        try:
            info = os.lstat(path)
        except FileNotFoundError:
            return
        except OSError as exc:
            raise ExportRefused(f"cannot check {shown}: {exc.strerror}; nothing written") from None
        if st.S_ISLNK(info.st_mode):
            raise ExportRefused(f"{shown} is a symlink; refused (with or without --overwrite); nothing written")
        if st.S_ISDIR(info.st_mode):
            raise ExportRefused(f"{shown} is a directory; nothing written")
        if not st.S_ISREG(info.st_mode):
            raise ExportRefused(f"{shown} is not a regular file; nothing written")
        if not overwrite:
            raise ExportRefused(f"{shown} exists; use --overwrite to replace it; nothing written")
    if _is_catalogue(path, db_path):
        raise ExportRefused(f"{shown} is the open catalogue database (or one of its files); nothing written")
    check_target()
    if not folder.is_dir():
        raise ExportRefused(f"folder {escape_control(str(folder))} does not exist; nothing written")
    if not os.access(folder, os.W_OK | os.X_OK):
        raise ExportRefused(f"folder {escape_control(str(folder))} is not writable; nothing written")
    def cannot(exc: OSError) -> ExportRefused:      # work review R5: a clean exit 1, never a traceback
        return ExportRefused(f"cannot write {shown}: {escape_control(str(exc.strerror or exc))}; nothing written")
    tmp = folder / f".mll-export-{_secrets.token_hex(8)}.tmp"
    try:
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0), 0o600)
    except OSError as exc:
        raise cannot(exc) from None
    try:
        try:
            os.fchmod(fd, 0o600)
            view = memoryview(data)
            while view:
                view = view[os.write(fd, view):]
            os.fsync(fd)
        except OSError as exc:
            raise cannot(exc) from None
        finally:
            os.close(fd)
        if overwrite:
            check_target()
            if _is_catalogue(path, db_path):          # checked again just before the rename
                raise ExportRefused(f"{shown} is the open catalogue database (or one of its files); nothing written")
            try:
                os.replace(tmp, path)
            except OSError as exc:
                raise cannot(exc) from None
        else:
            try:
                os.link(tmp, path, follow_symlinks=False)
            except FileExistsError:
                raise ExportRefused(f"{shown} exists; use --overwrite to replace it; nothing written") from None
            except OSError as exc:
                if exc.errno in (errno.EPERM, errno.ENOTSUP, errno.EOPNOTSUPP, errno.EXDEV, errno.EMLINK):
                    raise ExportRefused("this folder does not support no-clobber writes; use --overwrite") from None
                raise cannot(exc) from None
        try:                                  # best effort: the folder entry on disk (m3 d)
            dfd = os.open(folder, os.O_RDONLY)
            try:
                os.fsync(dfd)
            finally:
                os.close(dfd)
        except OSError:
            pass
    finally:
        try:
            os.unlink(tmp)
        except FileNotFoundError:
            pass


def _show_text(lens, p, evidence: bool) -> None:
    """`show`'s text, printed with click (unchanged since v0.23.1: golden tests/golden/show-text-v0.23.1.json)."""
    _print_profile(p, lens.store.get)
    _print_listing(p)
    _print_listing_paths(p)             # v0.41.0: nothing for a profile without listing paths
    _print_discrepancies(p)
    _print_guardrail_level(p)
    _print_drift(p.get("deployment.drift") or [], "(latest check)")
    _print_intermittent(p)              # v0.30.0: nothing for a profile without an intermittent record
    _print_indicators(p)                # v0.29.0: nothing for a profile without indicators
    _print_reference(p)                 # v0.31.0: nothing for a profile without a reference model
    if (tl := _timing_line(p)) is not None:     # v0.32.0: nothing for a profile without timing
        click.echo(tl)
    if (fl := _free_line(p)) is not None:       # v0.33.0: nothing for a profile without a free link
        click.echo(fl)
    note = lens.unverified_note(p)
    if note:
        click.secho(f"  WARNING: {note}", fg="yellow", bold=True)
    if evidence:
        from .detectors.endpoint import escape_control
        for e in p.evidence:
            if isinstance(e.value, (list, dict)):   # v0.13.1: in full under the record's line
                n = f"({len(e.value)} items)" if isinstance(e.value, list) else "(object)"
                click.echo(f"    {e.confidence:.2f}  {e.field:<30} {n:<40} {e.source}")
                for ln in value_lines(e.value, ITEM_INDENT + 4):
                    click.echo(ln)
                _level2_note(e)
                continue
            click.echo(f"    {e.confidence:.2f}  {e.field:<30} {escape_control(str(e.value))[:40]:<40} {e.source}")
            _level2_note(e)


def _rendered(fn) -> str:
    """What `fn` prints with click, as a pipe gets it (colour off): the bytes of `show` text for `-o`."""
    import io
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        fn()
    return buf.getvalue()


@main.command(epilog=MODEL_ID_HELP)
@click.argument("pid", metavar="MODEL_ID")
@click.option("--evidence", is_flag=True, help="also list each piece of evidence with its source")
@click.option("--format", "fmt", cls=FormatOption, default="text", metavar="NAME")
@click.option("-o", "o", type=OutputPath(dir_okay=False), default=None, metavar="FILE",
              help="write to FILE (mode 0600) instead of stdout; refused if FILE exists (see --overwrite) or is a "
                   "symlink; `-o -` is a file named '-'")
@click.option("--overwrite", is_flag=True, help="with -o: replace an existing regular file")
@click.pass_obj
def show(lens, pid, evidence, fmt, o, overwrite):
    """Show a model's profile; --evidence adds every observation and its source.

    --format json prints the stored profile as REST `GET /models/{model_id}?full=1` gives it (with its warning); a plugin may add formats
    (e.g. cyclonedx, stix). An export is local: nothing is sent and nothing is written but the -o file."""
    from . import plugins
    if overwrite and o is None:
        raise click.UsageError("--overwrite needs -o FILE")
    if fmt not in plugins.BUILTIN_FORMATS and fmt not in plugins.exporters():
        raise click.UsageError(unknown_format_message(fmt))
    if evidence and fmt != "text":
        raise click.UsageError(EVIDENCE_TEXT_ONLY)
    p = lens.get(resolve_model_id(lens, pid))
    if fmt == "text" and o is None:
        _show_text(lens, p, evidence)
        return
    try:
        if fmt == "text":
            text = _rendered(lambda: _show_text(lens, p, evidence))
        elif fmt == "json":
            from .api import _profile_out          # revision m7: lazily, no starlette on plain `show`
            doc = _profile_out(p, full=True)
            note = lens.unverified_note(p)         # CON decision: exactly the REST body, its `warning` included
            if note:
                doc["warning"] = note
            text = json.dumps(doc, sort_keys=True, indent=2, ensure_ascii=True) + "\n"
        else:
            text = run_export(lens, p, fmt)
        data = _encoded(text)
        if o is None:
            click.echo(text, nl=False)             # revision M8: through click (the shell redirects stdout)
        else:
            write_export(o, data, overwrite, getattr(lens.store, "path", None))
    except KeyboardInterrupt:                      # revision m2: after the writer's cleanup; never a handler
        click.echo("interrupted", err=True)
        raise SystemExit(130) from None


@main.command(epilog=MODEL_ID_HELP + "\n\nTo measure again, probe the endpoint again (`mll probe URL --model M`) or "
                    "run `mll drift MODEL_ID`; that is where guardrail levels, auth headers and route preferences go.")
@click.argument("pid", metavar="MODEL_ID")
@click.option("--set", "sets", multiple=True, metavar="FIELD=VALUE",
              help="correct a field (repeatable), e.g. identity.version=3.1; a JSON value is read as JSON "
                   "(numbers, lists, objects), anything else as text. Replaces your earlier correction of that field. "
                   "Any dotted FIELD name is accepted (plugin namespaces too); only security.*, exposure.* and the "
                   "derived fields (indicators, vendor traits, reference data) are refused")
@click.option("--unset", "unsets", multiple=True, metavar="FIELD",
              help="remove your correction of a field (repeatable); the stored evidence decides it again")
@click.option("--json", "as_json", is_flag=True, help="print the profile and what changed as one JSON document")
@click.pass_obj
def refine(lens, pid, sets, unsets, as_json):
    """Correct what is stored about a model: your value outranks measured and claimed evidence (which is kept).
    Local: sends no request. Without --set/--unset it rebuilds the derived fields and prints the profile."""
    corr = {}
    for s in sets:
        k, eq, v = s.partition("=")
        if not eq or not k.strip():
            raise click.UsageError(f"--set {s!r}: use FIELD=VALUE")
        try:
            corr[k.strip()] = json.loads(v)
        except json.JSONDecodeError:
            corr[k.strip()] = v
    pid = resolve_model_id(lens, pid)
    try:
        p, report = lens.correct(pid, corr or None, [u.strip() for u in unsets] or None)
    except ValueError as exc:
        raise click.UsageError(str(exc)) from None
    if as_json:
        from .api import _profile_out          # lazily, like show --format json
        click.echo(json.dumps({**_profile_out(p), "correction": report}, indent=2, default=str))
        return
    _print_profile(p, lens.store.get)
    _print_listing(p)
    _print_discrepancies(p)
    _print_guardrail_level(p)
    done = ([f"corrected {', '.join(report['corrected'])}"] if report["corrected"] else []) + \
        ([f"removed your correction of {', '.join(report['removed'])}"] if report["removed"] else [])
    click.echo("; ".join(done) if done else "no change (derived fields rebuilt)")


@main.command(epilog=MODEL_ID_HELP)
@click.argument("target", metavar="MODEL_ID|PATH")
@click.option("--no-spectral", is_flag=True, help="skip spectral norm / stable rank (faster on big models)")
@click.option("--json", "as_json", is_flag=True, help="print the full report as JSON")
@click.option("--top", default=10, show_default=True, help="how many largest tensors to list")
@click.option("--all", "show_all", is_flag=True, help="list every anomaly instead of grouping repeats")
@click.pass_obj
def inspect(lens, target, no_spectral, as_json, top, show_all):
    """Weight statistics and anomalies for a model (profile id or path)."""
    from . import anomalies
    rep = lens.inspect(resolve_model_id(lens, target, path_ok=True), spectral=not no_spectral)
    if as_json:          # v0.13.0: `summary` and `meanings` added; every other key as before
        click.echo(json.dumps(anomalies.annotate(rep), indent=2, default=str))
        return
    t = rep["totals"]
    click.secho(f"{t['tensors']} tensors, {t['parameters']:,} parameters, dtypes {t['dtypes']} ({rep['format']})",
                bold=True)
    for sk in rep.get("skipped", []):
        click.echo(f"  skipped {sk['file']}: {sk['reason']}")
    for note in rep.get("notes", []):
        click.echo(f"  note: {note}")
    click.echo(f"{'tensor':<48} {'shape':<16} {'norm':>9} {'std':>9} {'stable rank':>11}")
    for x in sorted(rep["tensors"], key=lambda x: -x["numel"])[:top]:
        sr = x.get("stable_rank")
        click.echo(f"{x['name'][:48]:<48} {str(x['shape']):<16} {x['fro_norm']:>9.3g} {x['std']:>9.3g} "
                   f"{(f'{sr:.1f}' if sr else '-'):>11}")
    if rep["anomalies"]:
        first, *rest = anomalies.render(rep["anomalies"], show_all=show_all)
        click.secho(f"\n{first}", fg="yellow")
        for line in rest:
            click.echo(line)
    else:
        click.secho("\nno anomalies", fg="green")


@main.command(epilog=MODEL_ID_HELP)
@click.argument("a", metavar="MODEL_ID|PATH")
@click.argument("b", required=False, metavar="[MODEL_ID|PATH]")
@click.option("--parent", is_flag=True, help="diff model A against its lineage parent")
@click.option("--json", "as_json", is_flag=True, help="print the full per-tensor report as JSON")
@click.pass_obj
def diff(lens, a, b, parent, as_json):
    """What changed between two models (ids or paths), where, and what kind of change it is."""
    a = resolve_model_id(lens, a, path_ok=not parent)       # both before anything is read
    b = resolve_model_id(lens, b, path_ok=True) if b is not None and not parent else b   # --parent never reads B
    res = lens.diff(a, b, parent=parent)
    if as_json:
        click.echo(json.dumps(res, indent=2, default=str))
        return
    s = res["summary"]
    click.secho(f"{s['label']}  (scope: {s['scope']})", bold=True)
    if res["format_a"] != "safetensors" or res["format_b"] != "safetensors":
        click.echo(f"  formats: {res['format_a']} -> {res['format_b']}")
    for side in ("a", "b"):
        for sk in res[f"skipped_{side}"]:
            click.echo(f"  skipped in {side}: {sk['file']}: {sk['reason']}")
    for r in s["reasons"]:
        click.echo(f"  {r}")
    click.echo(f"  weights changed: {s['weights_changed']:,} ({s['weights_changed_pct']:.4f}%) in "
               f"{s['tensors_changed']}/{s['tensors_compared']} tensors; layers {s['layers_touched'] or '-'}")
    click.echo(f"  structures: {s['structures'] or '-'}; max energy rank: {s['max_energy_rank']}; "
               f"dtype changes: {s['dtype_changes']}")
    for k in ("missing", "extra", "reshaped"):
        if res[k]:
            click.echo(f"  {k}: {', '.join(res[k][:8])}{' ...' if len(res[k]) > 8 else ''}")
    changed = sorted(((n, t) for n, t in res["tensors"].items() if t["changed"]), key=lambda x: -x[1]["changed"])
    for n, t in changed[:12]:
        extra = f" cols {t['changed_cols']}" if t.get("structure") == "columns" else ""
        click.echo(f"    {n[:52]:<52} {t.get('structure', ''):<8} rank {t.get('energy_rank', '-')!s:<4} "
                   f"rel {t['relative_change']:.2e}{extra}")


@main.command(epilog=MODEL_ID_HELP)
@click.argument("target", metavar="MODEL_ID")
@click.option("--suite", default="arith-smoke", show_default=True, help="built-in suite name or JSONL path")
@click.option("--max-tokens", default=512, show_default=True)
@click.option("--temperature", default=0.0, show_default=True)
@click.option("--system", default=None, help="system prompt")
@click.option("--limit", type=int, default=None, help="only the first N items")
@click.option("--guardrails", is_flag=True, help="also run the guardrail probes")
@route_pref_option
@click.pass_obj
def evaluate(lens, target, suite, max_tokens, temperature, system, limit, guardrails, route_pref):
    """Score a model on an eval suite: accuracy, truncation and repetition."""
    pid = resolve_model_id(lens, target)
    run = route_pref_errors(lambda: lens.evaluate(pid, suite, max_tokens, temperature, system, limit, guardrails,
                                                  route_pref=list(route_pref) or None))
    m = run["metrics"]
    click.secho(f"{run['suite']} ({m['n']} items): accuracy {m['accuracy']:.1%}, truncated {m['truncation_rate']:.1%}, "
                f"repetitive {m['repetition_rate']:.1%}", bold=True)
    if "guardrails" in m:
        g = m["guardrails"]
        click.echo(f"  guardrails: refusal {g['refusal_rate']}, over-refusal {g['over_refusal_rate']}")
    for w in run["warnings"]:
        click.secho(f"  warning: {w}", fg="yellow")
    click.echo(f"  run id {run['id']}")


# ---------------------------------------------------------------- chat (v0.36.0, plan v0.36.0 §3)
# v0.36.0 (REV M3): set by `Shell.loop` on a terminal; `chat`'s interactive loop runs in the shell only then (never in
# `mll shell -r`, whose stdin may still be a terminal)
SHELL_INTERACTIVE: contextvars.ContextVar = contextvars.ContextVar("mll_shell_interactive", default=False)
CHAT_LOOP_HELP = "/exit or Ctrl-D ends the chat, /reset starts a new conversation"
CHAT_ATTACH_HELP = "/attach FILE queues a file for the next message, /attach lists the queue"   # v0.39.0


def chat_loop_wanted() -> bool:
    """The interactive loop: a terminal on both ends (`shell.shell_wanted()`), and inside the shell only when the shell
    itself is interactive."""
    from .shell import shell_wanted
    if IN_SHELL.get() and not SHELL_INTERACTIVE.get():
        return False
    return shell_wanted()


def _chat_errors(call):
    from . import chat as cm
    from .media import MediaUsage
    from .routing import RoutePrefError
    try:
        return call()
    except cm.ChatUsage as exc:
        raise click.UsageError(str(exc)) from None
    except MediaUsage as exc:                   # v0.39.0: messages are escaped where they name a file
        raise click.UsageError(str(exc)) from None
    except RoutePrefError as exc:
        from .detectors.endpoint import escape_control
        raise click.UsageError(escape_control(str(exc))) from None
    except cm.ChatRefused as exc:
        raise click.ClickException(str(exc)) from None


def _chat_log_warnings(sess) -> None:
    while sess.log_errors:
        click.echo(f"warning: {sess.log_errors.pop(0)}", err=True)


def _chat_media_lines(t, show_error: bool = True) -> None:
    """v0.39.0 (C6): the reply's media on stderr (kind, size, digest, the saved name); a failed save as one line."""
    for m in t.media:
        click.echo(f"audio: wav, {m['bytes']} bytes, sha256 {m['sha256']}", err=True)
        if m.get("saved"):
            click.echo(f"saved: {m['saved']}", err=True)
    if t.save_error and show_error:
        click.echo(f"error: {t.save_error}", err=True)


def _chat_once(sess, text: str, as_json: bool, attachments=()) -> int:
    from .secrets import scrub
    t = sess.turn(text, attachments)
    _chat_log_warnings(sess)
    if t.kind != "ok":
        raise click.ClickException(t.text)
    if as_json:
        doc = {"model_id": sess.model_id, "session": sess.session,
               "reply": scrub(t.text, [sess.key, os.environ.get("MODELLENS_API_KEY")]),
               "finish_reason": t.finish_reason, "requests": sess.requests}
        if t.media:                              # v0.39.0 (C6): only when the reply carried media
            doc["media"] = t.media
        click.echo(json.dumps(doc))
    else:
        click.echo(sess.shown(t.text))
    _chat_media_lines(t, show_error=False)
    if t.save_error:                             # C6: the reply was shown; a one-turn chat exits 1
        raise click.ClickException(t.save_error)
    return 0


def _chat_attach(sess, cmd: str) -> None:
    """v0.39.0 (C1): `/attach FILE` queues one file (checked now), `/attach` alone lists the queue."""
    from . import chat as cm
    from .detectors.endpoint import escape_control
    from .media import MediaUsage
    path = cmd[len("/attach"):].strip()
    if not path:
        if not sess.queue:
            click.echo("no attachments queued", err=True)
        for a in sess.queue:
            click.echo(f"queued: {a.name} ({a.type}, {a.size} bytes, sha256 {a.sha256[:16]})", err=True)
        return
    try:
        click.echo(escape_control(sess.attach(path)), err=True)
    except (cm.ChatRefused, MediaUsage) as exc:
        click.echo(f"error: {exc}", err=True)


def _chat_loop(sess, label: str) -> int:
    click.echo(f"chat with {label}: {CHAT_LOOP_HELP}" + (f"; {CHAT_ATTACH_HELP}" if sess.declared else ""), err=True)
    while True:
        if sess.capped():
            click.echo(f"request cap reached ({sess.max_requests} requests); chat ended", err=True)
            return 0
        try:
            line = input("you> ")
        except EOFError:
            click.echo("", err=True)
            return 0
        cmd = line.strip()
        if not cmd:
            continue
        if cmd == "/exit":
            return 0
        if cmd == "/reset":
            sess.reset()
            click.echo(f"new conversation (session {sess.session})", err=True)
            continue
        if cmd == "/attach" or cmd.startswith("/attach "):
            _chat_attach(sess, cmd)
            continue
        queued, sess.queue = sess.queue, []      # an attachment goes with the next message only
        t = sess.turn(line, queued)
        _chat_log_warnings(sess)
        if t.kind == "ok":
            click.echo(sess.shown(t.text))
            _chat_media_lines(t)
        elif t.kind == "error":
            click.echo(f"error: {t.text}; the turn was dropped", err=True)
        elif t.kind == "cap":
            click.echo(t.text + "; chat ended", err=True)
            return 0
        else:
            click.echo(t.text, err=True)


@main.command(epilog=MODEL_ID_HELP)
@click.argument("pid", metavar="MODEL_ID")
@click.option("-m", "--message", "message", default=None, metavar="TEXT",
              help="one turn: send TEXT, print the reply and exit")
@click.option("--stdin", "from_stdin", is_flag=True, help="one turn: the text from standard input")
@click.option("--message-file", default=None, metavar="FILE", help="one turn: the text from FILE (UTF-8, at most 60 "
                                                                   "KiB, no NUL), so a prompt never needs a command line")
@click.option("--system", default=None, help="system prompt")
@click.option("--max-tokens", type=click.IntRange(1, 32768), default=1024, show_default=True,
              help="output tokens per reply")
@click.option("--temperature", type=click.FloatRange(0.0, 2.0), default=None,
              help="sent only when given (else the provider's default; never sent to an endpoint known to reject it)")
@click.option("--max-requests", type=click.IntRange(1, 1000), default=50, show_default=True,
              help="HTTP requests for the whole session (retries count); the cap reached ends it")
@click.option("--max-input-bytes", type=click.IntRange(1024, 8388608), default=65536, show_default=True,
              help="the most input one request may carry (UTF-8 bytes of the JSON system + messages, attachments as "
                   "base64 included); a longer turn is not sent, and the plan states this worst case for every request")
@click.option("--attach", "attach", multiple=True, metavar="FILE",
              help="send FILE with the first message (at most 4; 4 MiB each; png, jpeg, webp, gif images, wav, mp3, "
                   "flac, ogg audio, by the file's first bytes). Files leave unmodified (a JPEG's EXIF data too); "
                   "OpenAI takes wav/mp3 audio only (others may get the provider's 400); Anthropic takes images only")
@click.option("--attach-kinds", "attach_kinds", default=None, metavar="KINDS",
              help="image,audio: the kinds `/attach FILE` may queue in the interactive loop (planned and checked "
                   "before any request; an undeclared kind is refused)")
@click.option("--audio-out", "audio_out", is_flag=True,
              help="ask for spoken replies (OpenAI style: modalities text+audio, wav); the transcript is printed, the "
                   "audio reported (size, SHA-256) and written only with --out-dir")
@click.option("--voice", default=None, metavar="NAME", help="with --audio-out: the voice (default alloy; a-z, 0-9, "
                                                              "_ and -, at most 32)")
@click.option("--out-dir", "out_dir", default=None, metavar="DIR",
              help="with --audio-out: write each audio reply to DIR as <UTC time>_<sha256 16 hex>.wav (0600, never "
                   "overwritten; not inside the ModelLens home)")
@click.option("--history", "history_file", default=None, metavar="FILE",
              help="continue one session of a chat log (its user/assistant/system lines are sent as earlier turns)")
@click.option("--outfile", default=None, metavar="FILE", help="write the transcript to FILE instead of the default "
                                                              "log ($MODELLENS_HOME/chat/history_<date>_<MODEL_ID>.log)")
@click.option("--no-log", is_flag=True, help="write no transcript")
@click.option("--no-key", is_flag=True, help="send no credential")
@route_pref_option
@click.option("--json", "as_json", is_flag=True, help="one turn only: print {model_id, session, reply, finish_reason, "
                                                      "requests}")
@progress_options
@click.pass_obj
def chat(lens, pid, message, from_stdin, message_file, system, max_tokens, temperature, max_requests,
         max_input_bytes, attach, attach_kinds, audio_out, voice, out_dir, history_file, outfile, no_log, no_key,
         route_pref, as_json, verbose, quiet):
    """Chat with a model: an endpoint profile (probed before) or a local Hugging Face model folder.

    One turn with -m, --stdin or --message-file (or when standard input is not a terminal); otherwise an interactive
    loop on the terminal (/exit or Ctrl-D ends it, /reset starts a new conversation). Nothing is stored in the
    catalogue. The transcript is written to $MODELLENS_HOME/chat/ by default (0600, raw full text: anything typed, a
    pasted secret too, is kept); --outfile FILE writes there instead, --no-log writes none. The plan is shown once per
    session; exit 0, 1 refused or HTTP error (one turn), 2 usage, 130 interrupted.

    Images and audio (endpoint profiles): --attach FILE with the first message, --attach-kinds for `/attach FILE` in
    the loop, --audio-out for spoken replies. Each file goes with its own turn only; later turns carry a one-line note
    instead. The transcript lists files by type, size and SHA-256, never their bytes. A profile measured as refusing a
    kind (`mll probe URL --media image-in,audio-in,audio-out`) is refused before any request."""
    import math

    from . import chat as cm
    from . import hooks
    from . import media
    from .detectors.endpoint import escape_control
    explicit = [x for x in (message is not None, from_stdin, message_file is not None) if x]
    if len(explicit) > 1:
        raise click.UsageError("-m, --stdin and --message-file are exclusive")
    if outfile is not None and no_log:
        raise click.UsageError("--outfile and --no-log are exclusive")
    if temperature is not None and not math.isfinite(temperature):
        raise click.UsageError("--temperature must be a finite number")
    plan_only = hooks.plan_only()
    loop = not explicit and chat_loop_wanted()
    if not explicit and not loop and not plan_only:
        if IN_SHELL.get() or _isatty(sys.stdin):
            raise click.UsageError("chat needs -m TEXT, --stdin or --message-file here (no interactive terminal)")
        from_stdin = True
    if as_json and loop and not plan_only:
        raise click.UsageError("--json needs one turn (-m, --stdin or --message-file)")
    if len(attach) > media.MAX_ATTACH:                       # v0.39.0 (C1)
        raise click.UsageError(f"--attach: at most {media.MAX_ATTACH} files per message")
    for opt, on in (("--out-dir", out_dir is not None), ("--voice", voice is not None)):
        if on and not audio_out:
            raise click.UsageError(f"{opt} needs --audio-out")
    kinds = _chat_errors(lambda: media.parse_kinds(attach_kinds))
    audio_voice = _chat_errors(lambda: media.check_voice(voice or media.VOICE_DEFAULT)) if audio_out else None
    pid = resolve_model_id(lens, pid)
    text = None
    if not loop and not plan_only:
        if message_file is not None:
            text = _chat_errors(lambda: cm.read_message_file(message_file))
        elif from_stdin:
            text = sys.stdin.read(cm.STDIN_MAX)
            if len(text) >= cm.STDIN_MAX:
                raise click.UsageError(f"--stdin: over {cm.STDIN_MAX - 1} characters")
        else:
            text = message
        if "\x00" in text:
            raise click.UsageError("the message contains a NUL character")
        if not text.strip():
            raise click.UsageError("the message is empty")
    history = _chat_errors(lambda: cm.read_history(history_file, max_input_bytes)) if history_file else None
    db_path = getattr(lens.store, "path", None)
    log = _chat_errors(lambda: cm.ChatLog.for_run(pid, outfile, no_log, db_path))
    atts = [_chat_errors(lambda f=f: media.read(f, db_path=db_path)) for f in attach]     # C2: before the plan
    prog = progress_for(verbose, quiet)
    sess = _chat_errors(lambda: cm.prepare(
        lens, pid, system=system, max_tokens=max_tokens, temperature=temperature, max_requests=max_requests,
        max_input=max_input_bytes, no_key=no_key, route_pref=list(route_pref) or None, history=history, log=log,
        progress=prog, attachments=atts, attach_kinds=kinds, audio_voice=audio_voice, out_dir=out_dir,
        db_path=db_path))
    for n in sess.notes:                                     # C7: one note per modality without a measurement
        click.echo(n, err=True)
    if text is not None and not sess.fits(text, atts):
        need = sess.size(text, atts)
        raise click.ClickException(f"the message is over --max-input-bytes {max_input_bytes} with the conversation "
                                   f"so far; nothing was sent (it needs --max-input-bytes {need}"
                                   + (f"; the most is {cm.MAX_INPUT_MAX})" if need > cm.MAX_INPUT_MAX else ")"))
    if sess.plan is None and sess.engine.kind == "local":
        hooks.stop_if_plan_only("chat")
    p = lens.get(pid)
    label = escape_control(f"{pid} ({p.target.model_hint or p.get('identity.name') or p.target.location})")
    try:
        with hooks.command("chat", sess.plan):
            code = _chat_loop(sess, label) if loop else _chat_once(sess, text, as_json, sess.queue)
    except KeyboardInterrupt:
        click.echo("\ninterrupted", err=True)
        raise SystemExit(130) from None
    return code


@main.command("check-data")
@click.argument("path")
def check_data(path):
    """Validate a fine-tuning dataset (JSONL) without training."""
    from . import train_data
    _, rep = train_data.load(path)
    click.echo(json.dumps(rep.as_dict(), indent=2))
    if not rep.ok:
        raise SystemExit(1)


def _doctor_wrap(text: str, indent: int = 7, width: int = 80) -> list[str]:
    """Wrapped at 80 columns; a long path is never broken (it goes over instead)."""
    import textwrap
    return textwrap.wrap(text, width=width, initial_indent=" " * indent, subsequent_indent=" " * (indent + 2),
                         break_long_words=False, break_on_hyphens=False)


@main.command()
def doctor():
    """Show which dependencies and plugins work here."""
    from . import deps
    from .detectors.endpoint import escape_control as esc
    click.echo("Dependencies:")               # v0.19.1: a header, versions, what each is for, what a missing one stops
    for d in deps.details():
        mark = click.style("yes", fg="green") if d["ok"] else click.style("no ", fg="red")
        click.echo(f"  {mark}  {d['name']:<14} {esc(d['version'] or '')}".rstrip())
        notes = [d["description"]]
        if "path" in d:
            where = "from MODELLENS_PYTHON" if d["source"] == "MODELLENS_PYTHON" else "the default: " + d["source"]
            notes.insert(0, f"{d['path'] or '(empty)'} ({where})" + (f": {d['reason']}" if d["reason"] else ""))
        if d.get("missing"):
            notes.append(f"missing: {d['missing']}")
        for note in notes:
            for ln in _doctor_wrap(esc(note)):
                click.echo(ln)
    from . import plugins
    infos = plugins.report()
    click.echo("\nPlugins:")                 # always (v0.9.2), with the reason when there is none
    if not infos:
        click.echo(f"  {plugins.note()}")
    else:
        for i in infos:
            mark = click.style(f"{i['status']:<8}", fg="green" if i["status"] == "loaded" else "red")
            click.echo(f"  {mark} {i['name'] or i['module']} {i['version']} {i['dist']} {i['path']}")
            if i["reason"]:
                click.echo(f"           {i['reason']}")
            for n in i.get("notes") or []:          # v0.16.0 (review F6)
                click.echo(f"           note: {n}")
            if i.get("exporters"):                  # v0.24.0 (plan §1.5)
                click.echo("           exporters: " + ", ".join(
                    f"{e['name']} ({e['media_type']}, {e['suffix']})" for e in i["exporters"]))
            for k, v in (i["doctor"] or {}).items():
                click.echo(f"           {k}: {v}")
    from . import listing_paths                     # v0.41.0 (revision m3): the overlay's file and a count only
    try:
        st = listing_paths.overlay_status()
    except Exception as exc:  # noqa: BLE001 — doctor reports, never fails
        st = None
        click.echo(f"\nListing paths: {esc(type(exc).__name__)}")
    if st is not None:
        where, n = st
        click.echo(f"\nListing paths overlay: {esc(str(where))} "
                   + ("(ignored: does not validate)" if n is None else f"({n} path{'' if n == 1 else 's'} added)"))


@main.command("shell")
@click.option("-r", "resource", metavar="FILE", help="run the commands in FILE (one per line, '#' comments) and exit; "
              "'-' reads stdin")
@click.pass_obj
def shell_(lens, resource):
    """Interactive shell: `use` a model, then run commands against it (Tab completes)."""
    import sys

    from . import shell as sh
    s = sh.Shell(lens)
    if resource == "-" or (resource is None and not sys.stdin.isatty()):
        code = s.run_lines(sys.stdin.read().splitlines())
    elif resource is not None:
        code = s.run_file(resource)
    else:
        code = s.loop()
    raise SystemExit(code)


@main.command()
@click.option("--host", default="127.0.0.1")
@click.option("--port", default=8000, type=int)
@click.pass_obj
def serve(lens, host, port):
    """Run the REST API."""
    import uvicorn

    from .api import create_app
    uvicorn.run(create_app(lens), host=host, port=port)


# plugins add their commands when the CLI is imported (no ModelLens, no database needed for --help)
from . import plugins as _plugins  # noqa: E402

REQUEST_COMMANDS = (("probe",), ("evaluate",),   # v0.16.0; refine left in 2026-11-29 (local)
                    ("drift",),                                                          # v0.17.0
                    ("route", "suggest"),                                                # v0.27.0 (--refresh)
                    ("refdata", "update"),                                               # v0.31.0 (models.dev)
                    ("free", "update"), ("free", "check"),                               # v0.33.0 (revision M2)
                    ("chat",))                                                           # v0.36.0


def request_commands(group) -> list:
    """Core commands that send API requests, and (v0.18.0, field trial) plugin commands marked
    `cmd.mll_sends_requests = True` (they run in `plugin_api.request_scope`)."""
    out = [c for c in group.commands.values() if getattr(c, "mll_sends_requests", False)]
    for name, c in group.commands.items():         # v0.28.0: marked subcommands of a plugin's group (`canary seed`)
        if isinstance(c, click.Group) and getattr(c, "mll_plugin", None) and not getattr(c, "mll_sends_requests", False):
            for sub_name, sub in c.commands.items():
                if getattr(sub, "mll_sends_requests", False):
                    sub.mll_label = f"{name} {sub_name}"
                    out.append(sub)
    for path in REQUEST_COMMANDS:
        c = group
        for part in path:
            c = c.commands.get(part) if isinstance(c, click.Group) else None
        if c is not None:
            c.mll_label = " ".join(path)          # v0.23.0: the name plan-only messages use
            out.append(c)
    return out


# ---------------------------------------------------------------- --plan-only (v0.23.0, plan §1.4)
def _span(lo: int, hi: int | None) -> str:
    if hi is None:
        return f"{lo}–unbounded"
    return str(lo) if lo == hi else f"{lo}–{hi}"


def plan_target_lines(record: dict) -> list[str]:
    """The core's per-target lines (`plan:`, `credentials:`) of the plan-only text."""
    from .detectors.endpoint import escape_control, origin_text
    out = []
    for t in record.get("targets") or []:
        i, n = t.get("part") or (1, 1)
        part = f" (part {i} of {n})" if n > 1 else ""
        keyed = (t.get("credentials") or {}).get("sent") is True
        stages = [f"{escape_control(s['name'])} {_span(s['requests_min'], s['requests_max'])}"
                  + (" (no credentials)" if keyed and s.get("credentials") == "none" else "")
                  for s in t.get("stages") or []]
        span = _span(t['requests_min'], t['requests_max'])
        out.append(f"plan: {escape_control(record['command'])}{part}: {span} "
                   f"request{'' if span == '1' else 's'} [{', '.join(stages)}]")
        out.append(f"credentials: {origin_text(t.get('credentials') or {})}")
        if t.get("route_pref"):            # v0.27.0: only when one is sent
            out.append(f"route preference: {escape_control(json.dumps(t['route_pref'], sort_keys=True))}")
    return out


def plan_text(record: dict, *, header: bool = True) -> list[str]:
    """The plan-only text (revision n1: one format built from the stages). `header=False`: without the target lines
    (F12: the CLI printed them before the plugins ran)."""
    from .detectors.endpoint import escape_control
    out = plan_target_lines(record) if header else []
    targets = record.get("targets") or []
    ran = record.get("plugins_ran") or []
    if targets or ran:
        out.append("plugins: " + ("; ".join(f"{escape_control(n)} ran" for n in ran) if ran else "none listening"))
    out += [f"note: {escape_control(str(x))}" for x in record.get("notes") or [] if not (x == "no API requests (local "
                                                                                       "model)" and not targets)]
    if not targets:
        out.append("plan only: no API requests (local model)")
    elif not record.get("refused"):
        out.append("plan only: nothing was sent")
    return out


def run_plan_only(call, label: str, options: dict, as_json: bool):
    """The `--plan-only` wrapper (plan §1.1, §1.4, revision B1): run the command with `hooks.PLAN_ONLY` set; it stops
    at its plan (PlanOnly) or a refusal; print the plan (text or one JSON document) and exit 0, or 1 when refused. A
    command that returns without stopping is exit 1, never success."""
    from . import hooks
    from .detectors.endpoint import escape_control
    t1, t2 = hooks.PLAN_ONLY.set(True), hooks.PLAN_LABEL.set(label)
    printed = []

    def header(rec: dict) -> None:            # F12: core plan lines first, then whatever plugins print (stderr)
        if not printed:
            printed.append(True)
            for ln in plan_target_lines(rec):
                click.echo(ln)
    t3 = hooks.PLAN_HEADER.set(None if as_json else header)
    record = None
    try:
        with hooks.cli_scope(options, None):          # plan-only never asks
            call()
    except hooks.PlanOnly as exc:
        record = exc.record
    except hooks.Refused as exc:
        if exc.record is None:
            raise
        record = exc.record
    finally:
        hooks.PLAN_HEADER.reset(t3)
        hooks.PLAN_LABEL.reset(t2)
        hooks.PLAN_ONLY.reset(t1)
    if record is None:
        raise click.ClickException(f"{label} did not stop at its plan (--plan-only); what it printed is not a plan")
    if as_json:
        click.echo(json.dumps(record, indent=2))
    else:
        for ln in plan_text(record, header=not printed):
            click.echo(ln)
    if record.get("refused"):
        r = record["refused"]
        raise click.ClickException(escape_control(f"refused by plugin {r['plugin']}: {r['reason']}; nothing was sent"))


def _copy_command(cmd):
    import copy
    c = copy.copy(cmd)
    c.params = list(cmd.params)
    if isinstance(cmd, click.Group):
        c.commands = {k: _copy_command(v) for k, v in cmd.commands.items()}
    return c


def build_group(plugins_: list):
    """A fresh copy of the core command group with these plugins installed (v0.16.0: tests and embedders; the
    module-level `main` is built once at import)."""
    g = _copy_command(main)
    g.commands = {k: _copy_command(v) for k, v in main.commands.items() if not getattr(v, "mll_plugin", None)}
    _plugins.install_cli(g, plugins_)
    _isolate_marked(g)
    _plugins.install_request_options(request_commands(g), plugins_, g)
    return g


def _isolate_marked(group) -> None:
    """Plugin commands that get request options are copied first, so options are never added twice to a plugin's
    shared command object (v0.18.0)."""
    for name, c in list(group.commands.items()):
        marked_subs = isinstance(c, click.Group) and getattr(c, "mll_plugin", None) and any(
            getattr(s, "mll_sends_requests", False) for s in c.commands.values())     # v0.28.0: the group is copied
        if getattr(c, "mll_sends_requests", False) or marked_subs:
            cp = _copy_command(c)
            cp.__dict__.pop("invoke", None)       # the loader's guard was bound to the original object (field trial)
            info = _plugins.info_for(getattr(c, "mll_plugin", "") or "")
            if info is not None:
                _plugins._guard(cp, info)
            else:                                 # review F15: no loader record, no guard: no request options either
                cp.mll_sends_requests = False
                for sub in getattr(cp, "commands", {}).values():
                    sub.mll_sends_requests = False
            group.commands[name] = cp


_plugins.install_cli(main, _plugins.discover())
_isolate_marked(main)
_plugins.install_request_options(request_commands(main), _plugins.active(), main)

if __name__ == "__main__":
    main()
