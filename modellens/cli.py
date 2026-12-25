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
import shlex
import sqlite3
import sys

import click

from . import __version__
from .families import STYLES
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


SKIP_IN_TABLE = {("file", "size_bytes"), ("file", "sha256"), ("file", "entropy"), ("file", "opaque"),   # v0.58.0
                 ("file", "container"),             # v0.64.0: its own block (`container_lines`)
                 ("guardrails", "discrepancies"),   # v0.14.0: printed in their own section
                 ("deployment", "listing_paths"),        # v0.41.0: its own block (`_print_listing_paths`)
                 # v0.17.0 (review M10): bookkeeping, and drift has its own section
                 ("deployment", "drift"), ("deployment", "drift_checked_at"), ("deployment", "sigprobe_intensity"),
                 ("deployment", "listing_read"),                                         # v0.70.0
                 ("deployment", "drift_intermittent"),                                   # v0.30.0
                 # v0.29.0: the indicators have one place, their own block (`show`)
                 ("deployment", "vendor_traits"),
                 ("deployment", "rogue_indicators"),
                 # v0.31.0: reference data and the price check have one place, their own block (`show`)
                 ("deployment", "reference_model"), ("deployment", "reference_price"), ("deployment", "price_ratio"),
                 ("deployment", "timing"),                 # v0.32.0: one line of its own (`show`)
                 ("deployment", "tls"),                    # v0.52.0: one line of its own (`show`)
                 ("deployment", "text_provenance"),        # v0.59.0: one line of its own (`show`)
                 ("deployment", "api_routes"),             # v0.59.0: its own block (`show`)
                 ("deployment", "free_offer"),             # v0.33.0: one line of its own (`show`)
                 ("deployment", "reply_models"),           # v0.43.0: one line under the identity block
                 ("deployment", "keyless_chat"),           # v0.54.0: one line of its own (`show`)
                 ("deployment", "reported_cost")}          # v0.54.0: one line of its own (`show`)
INDICATOR_HEADING = "  Indicators (evidence, not a verdict):"


def indicator_line(x: dict, indent: int = 4) -> str:
    """v0.29.0: one indicator: kind, text, confidence, source, date (API-supplied text escaped)."""
    from .detectors.endpoint import escape_control as esc
    conf = x.get("confidence")
    conf = f"{conf:.2f}" if isinstance(conf, (int, float)) and not isinstance(conf, bool) else "?"
    return (f"{' ' * indent}{esc(str(x.get('kind')))}: {esc(str(x.get('text')))}  {conf}  "
            f"[{esc(str(x.get('source')))}, since {esc(str(x.get('date'))[:10])}]")


def _print_indicators(p) -> None:
    """v0.29.0: one heading and one line per indicator, only when there is one."""
    items = [x for x in p.get("deployment.rogue_indicators") or [] if isinstance(x, dict)]
    if not items:
        return
    click.echo(INDICATOR_HEADING)
    for x in items:
        click.echo(indicator_line(x))


def _print_reference(p) -> None:
    """v0.31.0: the reference model, the creator's price with its source and date, conflict notes and the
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


TOKEN_FINGERPRINT_NOTE = "one prompt-token count of a fixed string (not the tokenizer measurement)"   # v0.43.0 A3


def reply_line(p) -> str | None:
    """v0.43.0: what the API reported in the latest probe's chat replies, one line, or None."""
    from .detectors.endpoint import escape_control as esc
    v = p.get("deployment.reply_models")
    if not isinstance(v, dict) or not isinstance(v.get("models"), list) or not v["models"]:
        return None
    rows = [m for m in v["models"] if isinstance(m, dict)]
    n = v.get("replies")

    def one(m) -> str:
        prov = f" (provider {esc(str(m['provider']))})" if m.get("provider") else ""
        return f"{esc(str(m.get('model')))} ×{m.get('count')}{prov}"
    other = f", {v['other']} others" if isinstance(v.get("other"), int) and v["other"] else ""
    if len(rows) == 1 and not other:
        m = rows[0]
        prov = f" (provider {esc(str(m['provider']))})" if m.get("provider") else ""
        return f"  replies: {n} × {esc(str(m.get('model')))}{prov} (the API reported)"
    models = len({m.get("model") for m in rows})
    what = f"{models} model{'' if models == 1 else 's'}"
    return f"  replies: {what} across {n} replies (the API reported): {', '.join(one(m) for m in rows)}{other}"


def _timing_line(p) -> str | None:
    """v0.32.0: the timing line, or None for a profile without the field."""
    from . import timing
    return timing.line(p.get("deployment.timing"))


def _free_line(p) -> str | None:
    """v0.33.0: "free on openrouter via Nvidia (as of D; listing, evidence only)", or None."""
    from .free.link import line
    return line(p.get("deployment.free_offer"))


def _wrapped(label: str, text: str) -> list[str]:
    """`label: text` at 6 spaces, wrapped at WRAP_WIDTH, long words hard-broken, nothing dropped but spaces at
    the breaks (review R21)."""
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
    if details.get("guardrail_stopped"):      # a stopped level-2 run with no earlier findings
        click.echo(f"  note: {escape_control(str(details['guardrail_stopped']))}")
    kept = details.get("guardrail_kept")
    if kept:                                  # the stored note in full (what was kept, and its flags)
        lvl = escape_control(str(kept.get("level")))
        note = escape_control(str(kept.get("note") or f"kept from the level-{lvl} run of an earlier date"))
        head, sep, flags = note.partition("; ")
        tail = f"{kept.get('discrepancies', 0)} discrepancies"
        if head.startswith("kept from"):
            click.echo(f"  guardrail level-{lvl} findings {head}: {tail}{sep}{flags} (`mll show {pid}`)")
        else:                                 # a re-run that was not good: the note names both runs (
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
    # the heading is reworded only over a list that holds level-2 entries (level 1: as before)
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


def _print_profile(p, lookup=None, *, show: bool = False, evidence: bool = False):
    """`lookup(id)` (v0.22.0, `show`/`refine`): a lineage parent/base that no longer exists is marked `(removed)`.
    `show` (v0.43.0): `mll show`'s text only: the replies line under the identity block and the token_fingerprint note
    (probe and refine output keep their bytes)."""
    from .detectors.endpoint import escape_control
    from .detectors.endpoint import strip_location
    loc = strip_location(p.target.location) if p.target.kind == "endpoint" else p.target.location   # v0.43.3 (m6)
    click.secho(f"\n[{p.id}] {p.target.kind}: {loc}", bold=True)
    if show:                                # v0.50.0 (review m4): `mll show` only, under the header
        _print_verdicts(p, evidence)
    if p.get("file.opaque"):                # v0.58.0: an opaque file's inventory line, under the header
        click.echo(opaque_line(p))
        click.echo("  unreadable by mll: no weights, layers or parameters can be read")
        for ln in container_lines(p):       # v0.64.0: the v3 container section listing, when present
            click.echo(ln)
    summary = p.summary()
    if "exposure" in summary:              # v0.28.0: exposure findings right after the security section
        order = [s for s in summary if s != "exposure"]
        order.insert(order.index("security") + 1 if "security" in order else len(order), "exposure")
        summary = {s: summary[s] for s in order}
    replies = reply_line(p) if show else None     # v0.43.0: under the identity block (at the end when none)
    for section, kv in summary.items():
        if section == "custom":                # v0.44.0: its own block below (`_print_custom`)
            continue
        kv = {k: v for k, v in kv.items() if (section, k) not in SKIP_IN_TABLE}
        if not kv:
            if section == "identity" and replies is not None:
                click.echo(replies)
                replies = None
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
                    and lookup(val) is None:     # "(removed)" only for a value shaped like an ID
                shown += " (removed)" if _ID_RE.fullmatch(val) else " (not in the catalogue)"
            click.echo(f"    {k:<22} {shown:<60} {bar:<10} {v['confidence']:.2f}")
            if show and section == "deployment" and k == "token_fingerprint":    # v0.43.0: name unchanged
                click.echo(f"      {TOKEN_FINGERPRINT_NOTE}")
        if section == "identity" and replies is not None:
            click.echo(replies)
            replies = None
    if replies is not None:
        click.echo(replies)
    _print_custom(p)


def size_text(n: int) -> str:
    for unit, div in (("GiB", 1024 ** 3), ("MiB", 1024 ** 2), ("KiB", 1024)):
        if n >= div:
            return f"{n / div:.1f} {unit}"
    return f"{n} B"


def opaque_line(p) -> str:
    """v0.58.0: `file: 12.4 MiB · sha256 3f2a…9c1d · ByteNN v4 · entropy high (first 64 KiB)`."""
    from .detectors.endpoint import escape_control
    size, sha = p.get("file.size_bytes"), p.get("file.sha256")
    parts = [size_text(size) if isinstance(size, int) else "size unknown",
             f"sha256 {sha[:4]}…{sha[-4:]}" if isinstance(sha, str) and len(sha) == 64 else "not hashed (too large)"]
    if fmt := p.get("architecture.format"):
        parts.append(escape_control(str(fmt))[:80])
    if ent := p.get("file.entropy"):
        parts.append(f"entropy {ent} (first 64 KiB)" if ent != "unknown" else "entropy unknown (file too small)")
    return "  file: " + " · ".join(parts)


CLASS_WORDS = {"high-entropy": "high entropy (encrypted or compressed)", "low-entropy": "low entropy",
               "text": "text", "unknown": "entropy unknown (section too small)"}


def container_lines(p) -> list[str]:
    """v0.64.0 (plan): the v3 container section listing (name · size · class), evidence only, never decoded."""
    from .detectors.endpoint import escape_control
    c = p.get("file.container")
    if not isinstance(c, dict) or not isinstance(c.get("sections"), list):
        return []
    secs = c["sections"]
    out = [f"  container: {c.get('shape', '?')} · {len(secs)} section(s) (read-only, bodies not decoded):"]
    for s in secs[:256]:
        name = escape_control(str(s.get("name") or "(unnamed)"))[:60]
        out.append(f"    {name:<22} {size_text(s['size']) if isinstance(s.get('size'), int) else '?':>10}"
                   f"   {CLASS_WORDS.get(s.get('class'), s.get('class') or '?')}")
    return out


VERDICT_SUFFIX = "(evidence, not a verdict)"


def answering_text(a: dict) -> str:
    """v0.50.0: the answering line's text after `answering: ` (escaped, values cut to 60)."""
    from .detectors.endpoint import escape_control

    def v(x) -> str:
        return escape_control(str(x))[:60]
    parts = []
    if a.get("asked"):
        parts.append(f"asked {v(a['asked'])}")
    if a.get("reply"):
        mixed = f" ({a['mixed']} models)" if isinstance(a.get("mixed"), int) else ""
        parts.append(f"replies say {v(a['reply'])}{mixed}")
    t = a.get("tokenizer")
    if isinstance(t, dict):
        if t.get("tokenizer"):
            parts.append(f"tokenizer {v(t['tokenizer'])}")
        elif t.get("families"):
            parts.append(f"tokenizer families {v(', '.join(map(str, t['families'])))}")
        elif t.get("check"):
            parts.append(f"tokenizer {v(t['check'])}")
    if a.get("self_report"):
        parts.append(f"self-report {v(a['self_report'])} (weak)")
    return f"{' · '.join(parts)} — {a.get('label')} {VERDICT_SUFFIX}"


def _print_verdicts(p, evidence: bool) -> None:
    """v0.50.0: the answering and exposure lines (each only when `verdict` returns one); `--evidence` adds
    up to 3 `why:` lines and the `would change:` sentence under each. `differs` in yellow (a TTY only)."""
    from . import verdict
    from .detectors.endpoint import escape_control as esc
    a, x = verdict.answering(p), verdict.exposure(p)
    _print_verdict_lines(p, a, x, evidence, esc)
    if p.target.kind == "endpoint":              # v0.56.0 (roadmap 229): host facts in the first look
        from . import hostinfo
        if (hl := hostinfo.summary_line(hostinfo.host_of(p.target.location))) is not None:
            click.echo(hl)


def _print_verdict_lines(p, a, x, evidence: bool, esc) -> None:
    for label, d, text in (("answering", a, answering_text(a) if a else ""),
                           ("exposure", x, f"{x['label']} {VERDICT_SUFFIX}" if x else "")):
        if not d:
            continue
        line = f"  {label}: {text}"
        if label == "answering" and d.get("state") == "differs":
            click.secho(line, fg="yellow")
        else:
            click.echo(line)
        if evidence:
            for w in d.get("why") or []:
                click.echo(f"    why: {esc(str(w.get('field')))} = {esc(str(w.get('value')))[:60]} "
                           f"[{esc(str(w.get('source')))}, {w.get('confidence', 0):.2f}]")
            click.echo(f"    would change: {d.get('would_change')}")


def _print_custom(p) -> None:
    """v0.44.0: the answers to the user's prompt sets, one block per set: id, status and the answer's first
    line (cut to 100; escaped). `show --evidence` prints the whole answers. Evidence, never a verdict."""
    from .detectors.endpoint import escape_control as esc
    sets: dict = {}
    for e in p.evidence:
        if e.source.startswith("probe:custom:") and isinstance(e.value, dict):
            sets.setdefault(str(e.value.get("set")), []).append(e)
    for name, items in sorted(sets.items()):
        sha = str(items[0].value.get("set_sha256") or "")[:12]
        click.secho(f"  custom prompts (set {esc(name)}, sha256 {sha}; evidence only)", fg="cyan")
        for e in items:
            v = e.value
            first = (str(v.get("answer") or "").strip().splitlines() or [""])[0]
            pid = e.field.split(".", 2)[-1]
            click.echo(f"    {esc(pid):<22} {esc(str(v.get('status'))):<6} {esc(first)[:100]}".rstrip())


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
    """The one CLI-side resolver: an exact ID, then (where the argument takes one) a URL or an
    existing path, then a unique prefix. The library, the REST API and plugins stay exact-ID only."""
    from pathlib import Path

    from .detectors.endpoint import escape_control
    store = lens.store
    if value and store.get(value) is not None:
        return value
    if url_ok and "://" in value:
        from .detectors.endpoint import check_url
        check_url(value)                  # v0.43.3: exit 2 before anything else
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


CORE_ABOUT = ("ModelLens's own commands: find out what a model is (a local model folder or a model behind a chat "
              "API), keep what was found in a local catalogue, and check, compare and export it.")
ABOUT_MAX = 300


def group_about(rows) -> str:
    """v0.49.1: one plain paragraph about a help group for `plugin_api.command_tree`: CORE_ABOUT for the
    core's rows, else the plugin distribution's metadata `Summary` (escaped, cut to ABOUT_MAX); "" when unknown."""
    from importlib import metadata

    from . import plugins
    from .detectors.endpoint import escape_control
    owners = {getattr(cmd, "mll_plugin", None) for _, cmd, _ in rows}
    if owners in ({None}, set()):
        return CORE_ABOUT
    owner = next(iter(owners - {None}))
    info = plugins.info_for(owner)
    dist = getattr(info, "dist", None) if info is not None else None
    if not dist:
        return ""
    try:
        summary = metadata.metadata(dist).get("Summary") or ""
    except Exception:       # a broken or missing distribution record: no intro, never a failure
        return ""
    summary = " ".join(str(summary).split())
    return escape_control(summary[:ABOUT_MAX])     # cut first: the cut never splits an escape (review n1)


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
        from .detectors.endpoint import CredentialURLError
        from .hooks import Refused
        from .service import NotFound
        try:
            return super().invoke(ctx)
        except Refused as exc:            # v0.18.0 (review F6): plugin text and model ids, escaped
            from .detectors.endpoint import escape_control
            raise click.ClickException(escape_control(str(exc))) from None
        except CredentialURLError as exc:  # v0.43.3: a usage error (exit 2); the text names no URL part
            raise click.UsageError(str(exc)) from None
        except (NotFound, ValueError, FileNotFoundError) as exc:
            if os.environ.get("MODELLENS_DEBUG") == "1":       # 0.43.5 (backlog 162): the traceback when asked
                raise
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
        report_cleaning(ctx.obj)


CLEANED_LINE = ("cleaned {n} stored endpoint location(s): user info, query and fragment removed (the key belongs in "
                "MODELLENS_API_KEY)")
VACUUM_FAILED = ("warning: older copies of those locations may remain in the catalogue file until it is compacted "
                 "(another program held it); compact it when nothing else uses it: `sqlite3 <catalogue> VACUUM`")
CLEANING_SKIPPED = ("warning: stored endpoint locations that carry a credential or parameters were not cleaned (the "
                    "catalogue is locked or read-only); nothing is sent to them")


def report_cleaning(lens) -> None:
    """v0.43.3: the start-up cleaning's one line (stderr), printed by the CLI and the shell only."""
    n, skipped = getattr(lens, "cleaned_locations", (0, False))
    if n:
        click.echo(CLEANED_LINE.format(n=n), err=True)
        if getattr(getattr(lens, "store", None), "cleaning_vacuum_failed", False):
            click.echo(VACUUM_FAILED, err=True)
    if skipped:
        click.echo(CLEANING_SKIPPED, err=True)


@main.command(epilog=("\b\n"
    "Reads: the file or folder you name (headers, config, tokenizer, model card; unreadable files: 64 KiB + SHA-256)\n"
    "Writes: one profile per model found, in the catalogue (the files themselves are never changed)\n"
    "Network: none\n"
    "Example: mll scan ~/models/Qwen2.5-0.5B-Instruct"))
@click.argument("path")
@click.option("--no-opaque", is_flag=True,
              help="do not list model files mll cannot read (.model, .bytenn: name, size, SHA-256 and format only)")
@click.pass_obj
def scan(lens, path, no_opaque):
    """Find the models in a file or folder and add each one to the catalogue. Model files whose format mll cannot read
    (an opaque file: encrypted, compressed or a vendor's own format) are listed too, with their size, SHA-256 and a
    format label; nothing in them is decrypted or analysed."""
    say = (lambda m: click.echo(m, err=True)) if progress_level(False, False) != "quiet" and sys.stderr.isatty() else None
    ps = lens.scan(path, opaque=not no_opaque, progress=say)
    n_opaque = sum(1 for p in ps if p.get("file.opaque"))
    tok = getattr(lens, "last_scan_stats", {}).get("tokenizer", 0)
    extra = [f"{n_opaque} opaque"] if n_opaque else []
    extra += [f"{tok} skipped as tokenizer files"] if tok else []
    click.echo(f"{len(ps)} model(s) found" + (f" ({', '.join(extra)})" if extra else ""))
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


AUTH_HELP = ("which checks may use a key: auto (default) runs the anonymous checks (free GETs, and one anonymous chat "
             "check a day when a model is known), then the full probe with a key when one is bound to that host (`mll "
             "keys`); anonymous never sends a key or other authorization; key needs a bound key (exit 2 without one)")
SKIP_HELP = "leave a check out: chat-check (the anonymous chat request); repeatable"


def auth_option(f):
    """v0.60.0: `--auth auto|anonymous|key` (default auto)."""
    return click.option("--auth", "auth", type=click.Choice(["auto", "anonymous", "key"]), default="auto",
                        show_default=True, help=AUTH_HELP)(f)


def skip_option(f):
    """v0.60.0: `--skip chat-check` (repeatable)."""
    return click.option("--skip", "skip", type=click.Choice(["chat-check"]), multiple=True, help=SKIP_HELP)(f)


INTENSITY_HELP = ("0 (the default) runs every check: all service probes, data-policy and listing-path requests, API "
                  "routes and host details (DNS, RDAP); 1-9 are accepted and run the same checks today (reserved for "
                  "later extra behaviour); keyed requests are always in the plan")


def km_why_not(url) -> str:
    from . import keys as km
    return km.why_not(url)


def resolve_auth(auth: str, no_key: bool) -> str:
    """`--no-key` (deprecated) is `--auth anonymous`; with another explicit --auth it is a usage error."""
    if no_key:
        if auth not in ("auto", "anonymous"):
            raise click.UsageError("--no-key is --auth anonymous: drop one of them")
        return "anonymous"
    return auth


CHAT_CHECK_NOTE = ("note: --chat-check is deprecated and does nothing: the anonymous check runs by itself once a day "
                   "per host and model (--skip chat-check leaves it out)")


STORED_AUTH_HELP = ("which key may be sent: auto (default) sends the one bound to the host (`mll keys`), never "
                    "MODELLENS_API_KEY to an unbound local host; anonymous sends none; key needs one (exit 2 without) and "
                    "allows MODELLENS_API_KEY on a local host")


def stored_auth_option(f):
    """v0.68.0: chat's `--auth` on evaluate and route suggest."""
    return click.option("--auth", "auth", type=click.Choice(["auto", "anonymous", "key"]), default="auto",
                        show_default=True, help=STORED_AUTH_HELP)(f)


def withheld_note(lens, pid, auth) -> None:
    from . import keys as km
    if (note := km.withheld_note(lens.store.get(pid), auth)):
        click.echo(note, err=True)


def route_pref_option(f):
    """v0.27.0: `--route-pref` (repeatable) on probe, drift and evaluate (refine until 0.40.0)."""
    return click.option("--route-pref", "route_pref", multiple=True, metavar="PRESET|KEY=VALUE|none",
                        help=ROUTE_PREF_HELP)(f)


def route_pref_errors(call):
    """A RoutePrefError (a value or preset mll cannot send; nothing was sent) is a usage error, exit 2. v0.48.0: so is
    a FamilyRefused (an option a new API family does not take)."""
    from .detectors.endpoint import escape_control
    from .detectors.endpoint import NoKeyError
    from .families import FamilyRefused
    from .routing import RoutePrefError
    try:
        return call()
    except (RoutePrefError, FamilyRefused, NoKeyError) as exc:      # v0.68.0: `--auth key` without a key
        raise click.UsageError(escape_control(str(exc))) from None


AUTH_HEADER_HELP = ("Anthropic style: send the key as `x-api-key` (the default) or as `authorization: Bearer`; an "
                    "OpenAI-style endpoint always gets Bearer; ollama, tgi and llamacpp get no key unless bearer is "
                    "given. Default: the known endpoint's own")


def _print_routing(p, details: dict) -> None:
    """v0.27.0: what the router reported with a route preference (a claim), and the data policy when read."""
    from .detectors.endpoint import escape_control as esc
    used = p.get("deployment.route_pref_used")
    if "generation" in details:
        sb = p.get("deployment.served_by")
        # v0.43.2: when the generation lookup reported nothing, the reply's own `provider` claim (this run's
        # sampling check, which replaced any earlier one) is shown and named as such
        from_reply = any(e.field == "deployment.served_by" and e.source == "endpoint:response.provider"
                         for e in getattr(p, "evidence", []) or [])
        shown = (esc(str(sb)) if sb and details["generation"] == "reported"
                 else f"{esc(str(sb))} (named in its reply)" if sb and from_reply else "not reported")
        click.echo(f"  served by (claimed by the router): {shown}")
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
    from .plugin_api import KEYLESS_AUTH_NOT_LEARNED
    st = kd.get("status")
    line = (f"  keyless (no key sent, {kd.get('sent', 0)} request{'' if kd.get('sent') == 1 else 's'}): GET /models -> "
            + (f"HTTP {st}" if st is not None else "no answer") + "; "
            + ("auth: " + escape_control(str(kd["auth"])) if kd.get("auth") is not None
               else KEYLESS_AUTH_NOT_LEARNED))   # v0.47.1 (backlog 187): one string with mll-gui
    sigs = [*kd.get("matched", []), *[f"{x} (softmatch)" for x in kd.get("softmatched", [])]]
    if sigs:
        line += f"; signatures: {escape_control(', '.join(sigs))}"
    click.echo(line)


def _print_listing(p) -> None:
    """v0.21.0: a past expiration date. Nothing for profiles without listing metadata."""
    from . import listings
    from .detectors.endpoint import escape_control
    exp = p.get("deployment.expiration_date")
    if exp is not None and listings.expired(exp):
        click.secho(f"  listing: expired on {escape_control(str(exp))}", fg="yellow")


LISTING_PATHS_HEADER = "  listing paths:"


def _print_listing_paths(p) -> None:
    """v0.41.0: one line per stored listing-path row, the path as sent (keyed rows first). Nothing for a
    profile without the field."""
    from . import listing_paths
    rows = [r for r in (p.get("deployment.listing_paths") or []) if isinstance(r, dict)]
    if not rows:
        return
    click.echo(LISTING_PATHS_HEADER)
    for i, r in enumerate(rows):
        click.echo(f"    {listing_paths.line(r)}")
        nxt = rows[i + 1] if i + 1 < len(rows) else None   # v0.46.0 (L3): one note after each uniform part
        if r.get("uniform") is True and (nxt is None or nxt.get("auth") != r.get("auth") or nxt.get("uniform") is not True):
            part = [x for x in rows if x.get("auth") == r.get("auth")]
            click.echo(f"    ({listing_paths.uniform_text(part)})")


ROUTE_HEADER = "  route (outermost first; a lower bound):"
ROUTE_NONE = "  route: no hop answered with an error shape"
ROUTE_NO_ANSWER = "  route: no route probe got an answer (429, 5xx or no reply); not measured"


@main.command(epilog=("\b\n"
    "Reads: $MODELLENS_API_KEY; the catalogue (an earlier profile of the same target); known "
    "endpoints (NAME); --targets FILE; --prompts sets\n"
    "Writes: the endpoint profile in the catalogue (earlier values stay in its history); "
    "--contribute: a bundle folder; at --intensity 2 or more: host details in hostinfo.sqlite\n"
    "Network: the API at URL|NAME (your key is sent, except with --no-key or a known `auth: none` "
    "endpoint); --no-key is anonymous (no key or other authorization); --no-key --chat-check adds the "
    "anonymous check (one chat POST); at --intensity 2 or more also DNS and public "
    "RDAP registries (no key)\n"
    "Example: mll probe https://api.openai.com/v1 --model gpt-4o-mini\n"
    "Example: mll probe openrouter --no-key --model meta-llama/llama-3.1-8b-instruct --chat-check"))
@click.argument("base_url", metavar="URL|NAME", required=False)
@click.option("--model", help="model id to request")
@click.option("--style", type=click.Choice(list(STYLES)))
@click.option("--no-key", "no_key", is_flag=True,
              help="deprecated: the same as --auth anonymous (no key or other authorization at all)")
@click.option("--chat-check", "chat_check", is_flag=True,
              help="deprecated, does nothing: the anonymous check runs by itself (see --auth, --skip)")
@auth_option
@skip_option
@click.option("--auth-header", type=click.Choice(["x-api-key", "bearer"]), default=None, help=AUTH_HEADER_HELP)
@click.option("--no-guardrails", is_flag=True, help="skip guardrail probes (the same as --guardrail-level 0)")
@guardrail_level_option("how many guardrail probes: 0 none, 1 the 9 standard probes (default), 2 adds one rephrasing "
                        "of each (18 requests, output cap 250 tokens each; a later probe at a lower level keeps the "
                        "level-2 findings). Level 3 (bypass patterns) is not part of this release. For a session: "
                        "`set guardrail-level N` in the shell")
@click.option("--intensity", type=click.IntRange(0, 9), default=0, show_default=True,
              help=INTENSITY_HELP)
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
              help="deprecated (use `mll keys bind HOST`): with --targets, let $MODELLENS_API_KEY go to every "
                   "scheme+host+port in the file for this run")
@click.option("--bound-keys-only", "bound_only", is_flag=True, hidden=True,
              help="(mll-gui) a key only by binding, vendor or shape: never MODELLENS_API_KEY by the one-target rule")
@click.option("--media", "media_names", default=None, metavar="LIST",
              help="measure image/audio support: image-in, audio-in, audio-out (comma-separated; one request each, "
                   "last; \"Reply with MLL.\" with mll's own 1x1 PNG or 0.1 s silent wav; Anthropic style: image-in "
                   "only). Stored as deployment.media_support; `mll chat --attach/--audio-out` reads it")
@click.option("--prompts", "prompts", default=None, metavar="NAME",
              help="also send your prompt set NAME (`mll prompts`), one request per probe after the shipped probes; "
                   "answers stored as evidence (custom.NAME.<id>), never identity or guardrail fields")
@route_pref_option
@progress_options
@click.pass_obj
def probe(lens, base_url, model, style, no_key, chat_check, auth, skip, auth_header, no_guardrails, guardrail_level,
          intensity, contribute, contributor, targets, parallel, host_interval, same_key, bound_only, media_names,
          prompts, route_pref, verbose, quiet):
    """Find out which model and service answer behind a chat API, and store what was measured.

    Runs the check ladder: free anonymous requests first, then one anonymous chat check (once a day per host and
    model), then the full keyed probe when a key is bound to the host (`mll keys`). Keys come from environment
    variables only and are never stored.

    URL|NAME: the API base URL, or a known endpoint name from `mll endpoints` (fills the base URL, --style and the
    default --auth-header). Or `--targets FILE` for several targets."""
    from . import keys as km
    auth = resolve_auth(auth, no_key)
    if chat_check:
        click.echo(CHAT_CHECK_NOTE, err=True)
    with km.ladder():                   # v0.60.0: a key only from keys.pick
        return one_line_errors("probe", lambda: _probe(
            lens, base_url, model, style, auth == "anonymous", auth_header, no_guardrails, guardrail_level,
            intensity, contribute, contributor, targets, parallel, host_interval, same_key, media_names, route_pref,
            verbose, quiet, prompts, auth=auth, skip=tuple(skip), bound_only=bound_only))


def error_text(exc: BaseException) -> str:
    """v0.43.4 (B1): an exception's text for one `Error:` line: scrubbed whole with the key, escaped, cut to 300."""
    from .detectors.endpoint import escape_control
    from .secrets import scrub
    return escape_control(scrub(str(exc), [os.environ.get("MODELLENS_API_KEY")]))[:300]


def one_line_errors(label: str, call):
    """v0.43.4 (B1, review M1): run a command body; any failure that is not control flow or a usage error becomes one
    `Error:` line (exit 1). Passed through untouched, in `run_export`'s order: LocalOnlyBreach, PlanOnly/PlanOnlyBreach,
    Refused (a plugin veto keeps its document and exit), click's own exceptions (usage errors, exits), a URL refusal
    (a usage error in FriendlyGroup); KeyboardInterrupt/SystemExit are not Exceptions. The texts FriendlyGroup prints
    today (NotFound, ValueError, FileNotFoundError) get the same scrub and escape. MODELLENS_DEBUG=1 re-raises an
    unexpected exception (the traceback)."""
    from . import hooks
    from .detectors.endpoint import CredentialURLError
    from .service import NotFound
    try:
        return call()
    except hooks.LocalOnlyBreach:
        raise
    except (hooks.PlanOnly, hooks.PlanOnlyBreach, hooks.Refused):
        raise
    except (click.exceptions.ClickException, click.exceptions.Exit, click.exceptions.Abort, CredentialURLError):
        raise
    except (NotFound, ValueError, FileNotFoundError) as exc:
        if os.environ.get("MODELLENS_DEBUG") == "1":           # 0.43.5 (backlog 162): this branch shows it too
            raise
        raise click.ClickException(error_text(exc)) from None
    except Exception as exc:  # noqa: BLE001 — B1: one line, never a traceback (MODELLENS_DEBUG=1 shows it)
        if os.environ.get("MODELLENS_DEBUG") == "1":
            raise
        raise click.ClickException(f"{label} failed: {type(exc).__name__}: {error_text(exc)}") from None


def _probe(lens, base_url, model, style, no_key, auth_header, no_guardrails, guardrail_level, intensity, contribute,
           contributor, targets, parallel, host_interval, same_key, media_names, route_pref, verbose, quiet,
           prompts=None, *, auth="auto", skip=(), bound_only=False):
    from .detectors.endpoint import AuthHeaderError, AuthRejected, NoKeyError
    from .families import FamilyRefused
    from .media import MediaUsage, parse_probe
    level, from_setting = probe_guardrail_level(guardrail_level, no_guardrails)     # usage errors before anything else
    try:
        media_sel = parse_probe(media_names)              # v0.39.0
    except MediaUsage as exc:
        raise click.UsageError(str(exc)) from None
    if no_key and from_setting:         # v0.20.0: the user did not type it on this line
        if level:                       # at 0 nothing is ignored in effect
            click.echo(f"(session: guardrail-level {level} ignored with --no-key)", err=True)
        level = None
    if targets is not None or base_url is None:
        if media_sel:                                     # v0.39.0: one target only
            raise click.UsageError("--media cannot be used with --targets (it measures one target)")
        if prompts:                                       # v0.44.0: one target only
            raise click.UsageError("--prompts cannot be used with --targets (it sends to one target)")
        ctx = click.get_current_context()
        from .detectors.endpoint import ProbesFileError, shipped_file_text
        from .service_probes import SignatureFileError
        try:                                              # v0.44.3: --targets names the file too
            code = _probe_targets(lens, base_url, targets, model, style, no_key, auth_header, level, intensity,
                                  contribute, contributor, parallel, host_interval, same_key, route_pref, verbose, quiet,
                                  auth=auth, skip_opts=skip, bound_only=bound_only)
        except (SignatureFileError, ProbesFileError) as exc:
            raise click.ClickException(shipped_file_text(exc)) from None
        ctx.exit(code)
    for opt, on in (("--parallel", parallel is not None), ("--host-interval", host_interval is not None),
                    ("--same-key-all-hosts", same_key)):
        if on:
            raise click.UsageError(f"{opt} goes with --targets FILE")
    prog = progress_for(verbose, quiet)
    _hostinfo_env_warning(intensity)
    from .detectors.endpoint import ProbesFileError, escape_control, shipped_file_text
    from .prompt_sets import PromptSetError
    from .service_probes import SignatureFileError
    from .routing import RoutePrefError
    from .service import NotServed
    try:
        with _reporting(prog, "probe"):
            p, details = lens.probe(base_url, model, style, guardrails=level != 0, guardrail_level=level,
                                    progress=prog, intensity=intensity, contribute=contribute,
                                    contributor=contributor, no_key=no_key,
                                    auth_header=auth_header, route_pref=list(route_pref) or None, names=True,
                                    note=lambda s: click.echo(s, err=True),     # v0.35.0: the CLI's notes, in order
                                    media=media_sel, prompts=prompts, auth=auth, skip=skip, bound_only=bound_only)
    except PromptSetError as exc:       # v0.44.0: an unknown or unusable prompt set; nothing sent
        for line in exc.problems[1:]:
            click.echo(f"Error: {escape_control(line)}", err=True)
        raise click.UsageError(error_text(PromptSetError(exc.problems[0]))) from None
    except (NoKeyError, AuthHeaderError, RoutePrefError, MediaUsage, FamilyRefused) as exc:   # usage errors; nothing sent
        raise click.UsageError(error_text(exc)) from None
    except (SignatureFileError, ProbesFileError) as exc:   # v0.44.3: a malformed shipped file, not a usage error
        raise click.ClickException(shipped_file_text(exc)) from None
    except AuthRejected as exc:         # v0.21.0: what the probe learned before the 401/403 is stored
        if exc.profile_id:              # v0.41.0 (M2): ChatNotFound's note says no chat API answered at this base
            click.echo(f"  {exc.stop_note}; what it learned before is stored as profile "
                       f"{exc.profile_id} (`mll show {exc.profile_id}`)")
        raise click.ClickException(error_text(exc)) from None
    except NotServed as exc:            # v0.17.0: recorded on the existing profile, exit 4
        click.echo(f"  not served: {escape_control(str(exc))}")
        raise SystemExit(4) from None
    except RuntimeError as exc:         # v0.17.0 (review m10): endpoint errors are one line, not a traceback
        raise click.ClickException(error_text(exc)) from None
    _print_profile(p)
    if no_key or details.get("no_key"):
        _print_keyless(details)
        if details.get("keyless_chat") is not None:      # v0.54.0
            kc = details["keyless_chat"]
            if isinstance(kc, dict) and isinstance(kc.get("outcome"), str):
                st = f"HTTP {kc['status']}" if isinstance(kc.get("status"), int) else "no reply"
                click.echo(f"  anonymous check: {escape_control(kc['outcome'])} ({st})")
        _print_listing_paths(p)
        _print_drift(details.get("drift") or [], "since the last probe")     # v0.70.0: the listing's signals
        _print_host_details(p, details.get("host_details"))
        if isinstance(details.get("ladder"), dict) and not details["ladder"].get("full_without_key"):
            click.echo(f"  {ladder_line(details['ladder'])}")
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
    _print_host_details(p, details.get("host_details"))
    kc = details.get("chat_check")                   # v0.60.0: tier 1 of a keyed probe
    if isinstance(kc, dict) and isinstance(kc.get("outcome"), str):
        st = f"HTTP {kc['status']}" if isinstance(kc.get("status"), int) else "no reply"
        click.echo(f"  anonymous check: {escape_control(kc['outcome'])} ({st})")
    click.echo(f"  ({details['calls']} API calls)")


def _hostinfo_env_warning(intensity) -> None:
    """v0.42.0 fix round m5: one stderr line when a probe that may look its host up runs with a test-only variable."""
    if (intensity or 0) >= 2:
        from . import hostinfo
        if (w := hostinfo.test_env_warning()) is not None:
            click.echo(w, err=True)


def _print_host_details(p, hd: dict | None) -> None:
    """v0.42.0: this run's host details: the `show` line from the store, and one note when a part failed
    (a failed lookup never changes the probe's exit)."""
    if not hd:
        return
    from . import hostinfo
    from .detectors.endpoint import escape_control
    line = hostinfo.host_line(hostinfo.host_of(p.target.location))
    if line:
        click.echo(line)
    if hd.get("requests") is not None:
        click.echo(f"  host details: {_n(hd['requests'], 'request')} to the resolver and the RDAP registries "
                   "(no key sent)")
    if hd.get("note"):
        click.echo(f"  note: host details: {escape_control(str(hd['note']))}")


def _print_media(results: dict | None) -> None:
    """v0.39.0: this run's media measurement, one line (reasons escaped and cut when stored)."""
    if not results:
        return
    from .detectors.endpoint import escape_control
    items = [f"{n} {r.get('status')}" + (f" ({escape_control(str(r['reason']))})" if r.get("reason") else "")
             for n, r in results.items()]
    click.echo(f"  media: {'; '.join(items)}")


TARGETS_MAX, TARGETS_BYTES = 256, 64 * 1024       # v0.35.0


def _probe_targets(lens, base_url, targets, model, style, no_key, auth_header, level, intensity, contribute,
                   contributor, parallel, host_interval, same_key, route_pref, verbose, quiet, *, auth="auto",
                   skip_opts=(), bound_only=False) -> int:
    """v0.35.0: `mll probe --targets FILE`. Every refusal exits 2 naming the line before
    any plan; then one guarded command of N parts, measured per host, one row per target in input order."""
    from . import drift as dm
    from .detectors.endpoint import NO_AUTH, escape_control, location_key
    from .drift import HostPacer
    from .service import parse_targets, target_identity
    if base_url is not None and targets is not None:
        raise click.UsageError("name one target (URL|NAME) or --targets FILE, not both")
    if targets is None:
        raise click.UsageError("Missing argument 'URL|NAME' (or --targets FILE).")
    bad = [o for o, on in (("--model", model is not None), ("--contribute", contribute is not None),
                           ("--contributor", contributor is not None)) if on]
    if bad:                                       # and MODEL comes from each line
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
    lpaths, warns = listing_paths.load()          # v0.41.0: read once, on the main thread
    for w in warns:
        click.echo(f"warning: {escape_control(w)}", err=True)
    preps = []
    url_only = [n for n, _, mdl in lines if mdl is None]
    if url_only and not no_key:                   # v0.52.0: key-only options skip those lines
        keyed_opts = [o for o, on in (("--guardrail-level", level not in (0, None) and level != 1),
                                      ("--auth-header", auth_header is not None),
                                      ("--route-pref", bool(route_pref))) if on]
        if keyed_opts:
            click.echo(f"note: {', '.join(keyed_opts)} appl{'ies' if len(keyed_opts) == 1 else 'y'} to lines with a MODEL only; {_n(len(url_only), 'line')} "
                       f"without one {'runs' if len(url_only) == 1 else 'run'} the keyless check", err=True)
    import time as _time

    from . import chatcheck
    from . import endpoints as eps_mod
    from . import keys as km
    origins_by_line: dict = {}
    for n, target, mdl in lines:                  # v0.60.0: the origin each MODEL line would reach
        url = target
        if "://" not in target:
            known = eps_mod.find(target)[0]
            url = known.base_url if known is not None else target
            if known is not None and known.auth == "none" and hooks_host_remote(url):
                continue                              # a remote `auth: none` NAME never gets a key (v0.43.0)
        if mdl is not None and (o := km.origin(url)) is not None:
            origins_by_line[n] = o
    explicit = len(set(origins_by_line.values())) == 1     # the 0.35.0 P4 case: one keyed origin in the file
    run_bound = frozenset(km.origin_text(o) for o in origins_by_line.values()) if same_key else frozenset()
    if same_key:
        click.echo("note: --same-key-all-hosts is deprecated: use `mll keys bind HOST` (this run binds every host in "
                   "the file)", err=True)
    chat_index, chat_now = chatcheck.Index(lens), _time.time()
    for n, target, mdl in lines:                  # every per-target step, refused naming the line
        # v0.52.0: a line without MODEL = the keyless check; key-only options skip only those lines, and a
        # global --no-key keeps 0.51.0's handling of every option
        skip = mdl is None and not no_key
        try:
            prep = lens.prepare_probe(target, mdl, style, guardrails=level != 0 and not skip,
                                      guardrail_level=None if skip else level, intensity=intensity,
                                      no_key=no_key or skip, auth_header=None if skip else auth_header,
                                      route_pref=None if skip else (list(route_pref) or None),
                                      names=True, note=lambda s, n=n: click.echo(f"line {n}: {s}", err=True),
                                      lpaths=lpaths, auth="anonymous" if (no_key or skip) else auth,
                                      skip=tuple(skip_opts), explicit=explicit, run_bound=run_bound,
                                      chat_index=chat_index, chat_now=chat_now, lenient=True, bound_only=bound_only)
        except Exception as exc:  # noqa: BLE001 — any preparation refusal is a usage error naming its line
            raise click.UsageError(f"--targets line {n}: {escape_control(str(exc))[:300]}") from None
        if mdl is None and not no_key:            # the plan says why no key goes there
            prep.keyless_reason = f"keyless check: no MODEL on line {n}"
        preps.append(prep)
    seen: dict = {}
    for (n, _, _), p in zip(lines, preps):        # one profile per target
        k = target_identity(p.base_url, p.model, p.api_style)   # 0.43.6 (E1); v0.60.0 (B1): Probe all's rule too
        if k in seen:
            from .secrets import scrub                # shown as the rows show a target
            from .service import shown_target
            env_key = [os.environ.get("MODELLENS_API_KEY")]
            raise click.UsageError(f"--targets lines {seen[k]} and {n} name the same target "
                                   f"({escape_control(scrub(shown_target(p.base_url), env_key))[:120]} "
                                   f"{escape_control(scrub(str(p.model), env_key))[:80] if p.model else '(keyless check)'})")
        seen[k] = n
    key = os.environ.get("MODELLENS_API_KEY")
    # v0.60.0: every key goes only to the origin `keys.pick` chose for it (checked again here;
    # the client refuses any other at send time); unbound hosts run the anonymous checks, never a refusal
    used: dict = {}
    unbound = set()
    for (n, _, mdl), p in zip(lines, preps):
        k = (p.ladder or {}).get("keyed")
        if p.api_key and (not isinstance(k, dict) or km.origin(p.base_url) is None
                          or km.origin_text(km.origin(p.base_url)) != k.get("origin")):
            raise click.UsageError(f"--targets line {n}: the key's host does not match the line; nothing was sent")
        if isinstance(k, dict) and k.get("rule") != "explicit":
            used.setdefault(k["var"], set()).add(k["origin"])
        if mdl is not None and not p.api_key and key and n in origins_by_line:
            unbound.add(km.origin_text(origins_by_line[n]))
    for var, origins in sorted(used.items()):
        click.echo(f"note: key {var} → {', '.join(sorted(origins))}", err=True)
    if unbound and not no_key:
        click.echo(f"note: MODELLENS_API_KEY is not bound to {_n(len(unbound), 'host')} in this file "
                   f"({', '.join(sorted(unbound)[:3])}{', …' if len(unbound) > 3 else ''}): "
                   "those lines run the anonymous checks (`mll keys bind HOST`)", err=True)
    prog = progress_for(verbose, quiet)
    _hostinfo_env_warning(intensity)
    state: dict = {}
    try:
        with _reporting(prog, "probe"), _sweep_sigint(state):
            rows = lens.probe_many(preps, progress=prog,
                                   parallel=dm.PARALLEL_DEFAULT if parallel is None else parallel,
                                   host_interval=0.0 if host_interval is None else host_interval, state=state,
                                   on_row=lambda r: click.echo(r.line(key)),
                                   host_note=lambda t: click.echo(t, err=True))      # v0.42.0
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


@main.command(epilog=("\b\n"
    "Reads: $MODELLENS_API_KEY; the profiles and their history in the catalogue; "
    "$MODELLENS_HOME/notify.yaml with --notify\n"
    "Writes: the new measurements and a history row per profile (--every: also the anonymous check result); a sweep "
    "also an alert row when it meets "
    "--notify-on, and --every its schedule row; --prune deletes history rows; --history and --schedules "
    "write nothing\n"
    "Network: each profile's endpoint (your key is sent unless the profile is stored as `auth: "
    "none`); --every also sends the anonymous check, one anonymous POST (no key or other authorization) per "
    "profile due, at most 50, once a day "
    "each (--no-chat-check: none); a profile first probed without a key: its public listing without a key, one GET per "
    "endpoint (--every: about once a day); with --notify, each named target gets the alert; none with --history, --prune or "
    "--schedules\n"
    "Example: mll drift 3f2a9c1b\n"
    "Example: mll drift --all --plan-only\n"
    "Example: mll drift --all --every 6h --notify-on change"
    "\n\n") + (MODEL_ID_HELP))
@click.argument("pid", metavar="[MODEL_ID]", required=False)
@click.option("--intensity", type=click.IntRange(0, 9), default=None, help=INTENSITY_HELP)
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
@click.option("--same-key-all-hosts", "same_key", is_flag=True,
              help="sweeps: let $MODELLENS_API_KEY go to every scheme+host+port the swept profiles name (a keyed sweep "
                   "over more than one is refused without it)")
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
@click.option("--fail-on", "fail_on", type=click.Choice(["any", "major"]), default=None,
              help="which drift exits 3: any change (default), or only a major one (served id, listing, prompt tokens, "
                   "route, another listed tokenizer or alias target, an endpoint newly open without a key, "
                   "another certificate subject organisation); "
                   "minor-only drift then exits 0. The changes are stored either way")
@click.option("--every", "every", default=None, metavar="INTERVAL",
              help="sweeps: keep running in this terminal and sweep again every INTERVAL (15m to 7d, e.g. 6h) until "
                   "Ctrl-C; after the Mac wakes it runs one catch-up sweep, never one per missed slot")
@click.option("--notify-on", "notify_on", type=click.Choice(["major", "change", "any"]), default=None,
              help="sweeps: when an alert row is recorded in the catalogue: a major change, a not-served or failed row, "
                   "or a run that stopped with an error (major, the default); also any change (change); every run (any)")
@click.option("--notify", "notify", multiple=True, metavar="NAME",
              help="sweeps: also hand a recorded alert to this target of $MODELLENS_HOME/notify.yaml (repeatable, up "
                   "to 4; see `mll notify list`)")
@click.option("--notify-required", "notify_required", is_flag=True,
              help="with --notify: exit 1 when a delivery fails (default: a failed delivery is reported, the exit "
                   "status is the sweep's)")
@click.option("--no-chat-check", "no_chat_check", is_flag=True,
              help="deprecated: --skip chat-check (by default a drift run sends one anonymous POST (no key or other "
                   "authorization) per remote profile due, at most 50 a sweep, once a day each; evidence only)")
@auth_option
@skip_option
@click.option("--schedules", "schedules", is_flag=True,
              help="list the --every schedules stored in the catalogue: interval, last start and finish, last exit "
                   "(no request)")
@progress_options
@click.pass_context
def drift(ctx, pid, intensity, show_history, limit, as_json, auth_header, route_pref, all_profiles,
          provider, host_interval, parallel, same_key, repeat, jitter, prune, dry_run, yes, fail_on, every, notify_on,
          notify, notify_required, no_chat_check, auth, skip, schedules, verbose, quiet):
    """Check whether the deployment behind an endpoint profile changed since it was last measured.

    Re-measures the cheap signals (models listing, sampling
    check, service probes) and compares them with the previous ones; it also compares the certificate's
    issuer and subject organisation, and (in --every runs, through the anonymous check) whether the endpoint answers
    without a key. For a profile first probed without a key it compares the public listing: whether the model is still
    listed, alias target, tokenizer, context size and expiry. Exit status: 0 no drift, 3 drift, 4 the
    model id is no longer served, 1 error (also when nothing could be compared); a sweep (--all, --provider) exits with
    the worst of 1 > 4 > 3 > 0, 130 when interrupted. Each change is graded major or minor; `--fail-on major` exits 0
    when every change is minor."""
    from . import drift as dm
    from .detectors.endpoint import escape_control
    from . import hooks
    lens = ctx.obj
    sweep = all_profiles or provider is not None
    if schedules:                             # v0.53.0 (S3, n2): no MODEL_ID needed
        if pid is not None or sweep or show_history or prune is not None or every is not None or notify \
                or notify_on is not None or notify_required:
            raise click.UsageError("--schedules lists the stored --every schedules: no MODEL_ID, sweep or other option")
        if hooks.plan_only():
            raise click.UsageError("--schedules sends no request; drop --plan-only")
        ctx.exit(_drift_schedules(lens, as_json))
    every_s = None
    if every is not None:                     # v0.53.0 (S1)
        from . import every as ev
        if IN_SHELL.get():
            raise click.UsageError(ev.SHELL_REFUSAL)
        if not sweep or pid is not None or show_history or prune is not None:
            raise click.UsageError("--every is for sweeps (--all or --provider NAME), without a MODEL_ID, --history or "
                                   "--prune")
        if as_json and not hooks.plan_only():
            raise click.UsageError("--every runs until Ctrl-C: --json only with --plan-only (the plan document)")
        try:
            every_s = ev.parse_every(every)
        except ValueError as exc:
            raise click.BadParameter(str(exc), param_hint="--every") from None
    from . import keys as km
    skip_chat = no_chat_check or "chat-check" in skip      # v0.60.0 (A1): --no-chat-check = --skip chat-check
    if (notify or notify_on is not None or notify_required) and (not sweep or show_history or prune is not None):
        raise click.UsageError("--notify, --notify-on and --notify-required are for sweeps (--all, --provider)")
    if notify_required and not notify:
        raise click.UsageError("--notify-required goes with --notify NAME")
    targets = _notify_targets(notify) if notify else []
    if show_history and hooks.plan_only():   # v0.23.0
        raise click.UsageError("--history sends no request; drop --plan-only")
    if show_history and (sweep or repeat > 1 or jitter is not None or prune is not None):
        raise click.UsageError("--history takes one MODEL_ID (no --all, --provider, --repeat, --jitter or --prune)")
    if sum((pid is not None, all_profiles, provider is not None)) != 1:
        raise click.UsageError("name one MODEL_ID, or use --all or --provider NAME")
    if prune is None and (yes or dry_run):
        raise click.UsageError("--yes and --dry-run go with --prune")
    if fail_on is not None and (show_history or prune is not None):    # v0.51.0
        raise click.UsageError("--fail-on decides a check's exit status; --history and --prune check nothing")
    fail_on = fail_on or "any"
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
    if same_key and not sweep:
        raise click.UsageError("--same-key-all-hosts is for sweeps (--all, --provider)")
    wait = 0.0
    if jitter is not None:
        try:
            wait = dm.parse_duration(jitter)
        except ValueError as exc:
            raise click.BadParameter(str(exc), param_hint="--jitter") from None
        if not sweep and repeat == 1:
            raise click.UsageError("--jitter needs --repeat N or a sweep (--all, --provider)")
    if sweep:
        args = (lens, provider, intensity, as_json, auth_header, route_pref, repeat, wait,
                dm.HOST_INTERVAL if host_interval is None else host_interval, verbose, quiet,
                dm.PARALLEL_DEFAULT if parallel is None else parallel)
        kw = dict(same_key=same_key, fail_on=fail_on, notify_on=notify_on or "major", targets=targets,
                  notify_required=notify_required, chat_check=not skip_chat, auth=auth, every=every_s is not None)
        if same_key:
            click.echo("note: --same-key-all-hosts is deprecated: bind each host instead (`mll keys bind HOST`)",
                       err=True)
        with km.ladder():                     # v0.60.0 (K1): a key goes only to an origin it is bound to
            if every_s is not None:
                ctx.exit(_drift_every(args, kw, every_s))
            ctx.exit(_drift_sweep(*args, **kw))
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
    prof = lens.store.get(pid)
    ladder = {"auth": auth, "explicit": True, "run_bound": ()}
    if (hint := km.local_hint(prof, auth)) and not as_json:
        click.echo(hint, err=True)
    if prof is not None and auth == "key":    # v0.60.0 (A1): exit 2 before any plan or request
        with km.ladder():
            try:
                dm.ladder_key(prof, ladder, None)
            except ValueError as exc:
                raise click.UsageError(str(exc)) from None
    if auth_header is not None:               # v0.43.2 (A1): never silently ignored on an `auth: none` profile
        if prof is not None and dm.auth_none(prof):
            raise click.UsageError(dm.auth_none_refusal(prof))
    prog = progress_for(verbose, quiet)
    import time as _time
    chat_now = None if skip_chat else _time.time()
    try:
        if repeat == 1:
            with _reporting(prog, "drift"), km.ladder():
                r = route_pref_errors(lambda: lens.drift(pid, intensity=intensity,
                                                         progress=prog, auth_header=auth_header,
                                                         route_pref=list(route_pref) or None, ladder=ladder,
                                                         chat_now=chat_now))
        else:                                 # v0.30.0: N runs, one guarded command, one store
            state: dict = {}
            try:
                with _reporting(prog, "drift"), _sweep_sigint(state), km.ladder():
                    rows = route_pref_errors(lambda: lens.drift_many(
                        [pid], intensity=intensity, progress=prog, auth_header=auth_header,
                        route_pref=list(route_pref) or None, repeat=repeat, jitter=wait, state=state, strict=True,
                        ladder=ladder))
            except KeyboardInterrupt:
                click.echo("interrupted: nothing stored", err=True)
                ctx.exit(130)
            r = rows[0].result
    except RuntimeError as exc:
        raise click.ClickException(escape_control(str(exc))) from None
    r.fail_on = fail_on                       # v0.51.0 (D3): decides only the exit status
    if as_json:
        click.echo(json.dumps(r.as_dict(), indent=2))
    else:
        click.secho(f"drift check of {pid}", bold=True)
        click.echo(dm.format_report(r))
    ctx.exit(r.exit)


@contextlib.contextmanager
def _sweep_sigint(state: dict):
    """v0.30.0: a flag-only SIGINT handler (main thread only; DEVELOPMENT: never the store, its lock or buffered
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
        from .secrets import scrub              # v0.52.1: a name that is the key is never echoed
        shown = escape_control(scrub(str(provider), [os.environ.get("MODELLENS_API_KEY")]))[:70]
        raise click.ClickException(f"no provider {shown} (see `mll provider list`)") from None


def sweep_key_hosts(lens, pids, auth_header=None) -> dict:
    """v0.43.1 (rule P4 of `probe --targets`): the scheme+host+port each swept profile would send $MODELLENS_API_KEY
    to, mapped to its first profile ID. A profile that gets no key (stored or explicit `auth: none`, v0.43.0) is no
    credential origin; a location whose port cannot be read is left to its own row's error."""
    from .detectors import endpoint as ep
    from .drift import HostPacer
    origins: dict = {}
    for pid in pids:
        prof = lens.store.get(pid)
        if prof is None or prof.target.kind != "endpoint":
            continue
        style = prof.target.api_style or ep.style_for(prof.target.location, None)
        try:
            if ep.effective_auth_header(style, auth_header, prof) == ep.NO_AUTH:
                continue
            origins.setdefault(HostPacer.host_key(str(prof.target.location)), pid)
        except ValueError:
            continue
    return origins


def _sweep_checks(lens, provider, auth_header, same_key, as_json=False, *, auth="auto", every=False, state=None
                  ) -> tuple[list[str], bool, dict]:
    """The checks every sweep repeats before it plans (v0.53.0: each `--every` run too): the profiles
    (ClickException when the provider is gone), the imported/keyless skips (notes), the same-key rule (UsageError) and
    the `--auth-header` note. Returns (pids, whether imported profiles were skipped)."""
    from . import drift as dm
    from .detectors.endpoint import escape_control
    pids = _sweep_pids(lens, provider)
    imported = [p for p in pids if (pr := lens.store.get(p)) is not None and dm.imported_only(pr)]
    if imported:                              # v0.49.0: never planned or sent to by a sweep
        pids = [p for p in pids if p not in set(imported)]
        click.echo(f"note: {_n(len(imported), 'imported profile')} not measured: skipped (probe one first), e.g. "
                   f"{imported[0]}", err=True)
    keyless = [p for p in pids if (pr := lens.store.get(p)) is not None and dm.keyless_only(pr)] if every else []
    if keyless:                               # v0.52.0 (plan U): --every gives them the anonymous check only
        import time as _time                  # v0.71.0 (K4): and, about once a day, the public listing they hold
        state = {} if state is None else state
        listed = [p for p in keyless if hooks_host_remote((pr := lens.store.get(p)).target.location)
                  and dm.anonymous_list(pr)]
        due = dm.listings_due([lens.store.get(p) for p in listed], (state.get("clock") or _time.time)(),
                              state.setdefault("listing_tried", {}))
        rest = [p for p in keyless if p not in set(listed)]
        pids = [p for p in pids if p in due or p not in set(keyless)]
        if len(due) < len(listed):
            click.echo(f"note: {_n(len(listed) - len(due), 'profile')} first probed without a key: public listing asked for "
                       f"less than a day ago, not asked again", err=True)
        if rest:
            click.echo(f"note: {_n(len(rest), 'keyless-only profile')} not swept (first probed without a key): "
                       f"{dm.KEYLESS_PROBE_FIRST}, e.g. {rest[0]}", err=True)
    ladder = sweep_ladder(lens, pids, auth, same_key, as_json)
    del escape_control
    if pids and auth_header is not None:      # v0.43.2 (A1): the option applies to the others; the skipped are named
        skipped = [p for p in pids if (pr := lens.store.get(p)) is not None and dm.auth_none(pr)]
        if skipped:
            click.echo(f"note: --auth-header not applied to {len(skipped)} profile{'' if len(skipped) == 1 else 's'} "
                       f"that send no key (auth: none), e.g. {skipped[0]}", err=True)
    return pids, bool(imported), ladder


def sweep_ladder(lens, pids, auth, same_key, as_json=False) -> dict:
    """v0.60.0 (replaces the 0.43.1 same-key refusal): the sweep's key rule. Each profile gets the key
    bound to its own origin (`keys.pick_stored`); an unshaped MODELLENS_API_KEY goes to an unbound host only when the
    whole sweep names one origin (or, deprecated, every origin with --same-key-all-hosts); the other profiles get the
    anonymous checks. `--auth key` refuses (exit 2) when a profile has no key."""
    from . import drift as dm
    from . import hooks
    from . import keys as km
    origins = km.keyed_origins([lens.store.get(p) for p in pids])          # v0.68.0: one rule
    ladder = {"auth": auth, "explicit": len(origins) == 1, "sweep": True,
              "run_bound": tuple(sorted(km.origin_text(o) for o in origins)) if same_key else ()}   # texts: `pick`'s form
    if auth == "anonymous" or not pids:
        return ladder
    used: dict = {}
    local_unbound: list = []
    with km.ladder():
        unkeyed = []
        for p in pids:
            pr = lens.store.get(p)
            if km.never_keyed(pr):                  # never keyed; they run anonymous, never refuse
                continue
            try:
                key, picked = dm.ladder_key(pr, ladder, None)
            except ValueError as exc:
                raise click.UsageError(f"{p}: {exc}") from None
            if picked is not None:            # owner item 4 (2026-12-11): which variable goes where, never a value
                used.setdefault(picked.var, set()).add(picked.origin)
            if not key and km.local_hint(pr, auth):      # first: a LAN name is remote, but `mll keys bind` refuses it
                local_unbound.append(p)
            elif not key and hooks_host_remote(pr.target.location):
                unkeyed.append(p)
    ladder["key_vars"] = {v: sorted(o) for v, o in sorted(used.items())}
    if used and not as_json and not hooks.plan_only():     # plan only: the plan's own notes carry it (re-check nit)
        click.echo(key_vars_note(ladder["key_vars"]), err=True)
    if local_unbound and not as_json:
        click.echo(f"note: {_n(len(local_unbound), 'profile')} on a local host measured with a key get none now "
                   f"(`mll keys bind HOST` or --auth key), e.g. {local_unbound[0]}", err=True)
    if unkeyed and not as_json:
        click.echo(f"note: {_n(len(unkeyed), 'profile')} with no key bound to their host: anonymous checks only, e.g. "
                   f"{unkeyed[0]} (`mll keys`)", err=True)
    return ladder


def _wrong_shape_notes(lens, targets, kmap, auth) -> None:
    """Owner 2026-12-11: a vendor-shaped MODELLENS_API_KEY is not sent to another vendor's offer; that offer falls back
    to the anonymous check, and this note says so (names and hosts only)."""
    from . import keys as km
    env = os.environ.get(km.ENV)
    vendor = km.shape_vendor(env) if env else None
    if auth != "auto" or vendor is None:
        return
    hosts = sorted({km.origin_text(o) for t in targets if kmap.get(id(t)) is None   # anonymous ones only
                    and lens.free_check_mode(t, None) == "anonymous" and (o := km.origin(t["base"])) is not None})
    if hosts:
        click.echo(f"note: MODELLENS_API_KEY looks like a {vendor} key: not sent to {', '.join(hosts)}; the anonymous "
                   f"check runs there instead (`mll keys bind HOST` to send it)", err=True)


def key_vars_note(key_vars: dict) -> str:
    """Owner item 4 (2026-12-11): one line naming each key variable a sweep sends and its origins (names only)."""
    return "note: keys: " + "; ".join(f"{v} → {', '.join(o)}" for v, o in key_vars.items())


def hooks_host_remote(location) -> bool:
    from . import hooks
    return hooks.host_class(str(location)) not in ("loopback", "private")


def _chat_selection(lens, provider, pids, loop_state, as_json) -> dict:
    """v0.54.0: the anonymous checks of one `--every` run: swept profiles and keyless-only
    ones (a model hint, OpenAI/Anthropic style; check only, no key) whose (request base, model) is due, at most
    KEYLESS_CHAT_MAX, oldest first; one note for the ones that wait."""
    import time as _time

    from . import chatcheck
    from . import drift as dm
    check_only = [p for p in _sweep_pids(lens, provider) if p not in set(pids)
                  and (pr := lens.store.get(p)) is not None and dm.keyless_only(pr) and dm.chat_candidate(pr)]
    now = ((loop_state or {}).get("clock") or _time.time)()
    chosen, only, deferred = dm.chat_targets(lens, pids, check_only, now)
    if deferred and not as_json:
        click.echo(chatcheck.deferred_note(deferred, "profile" if deferred == 1 else "profiles"), err=True)
    return {"pids": sorted(chosen), "check_only": only, "now": now}


def _ladder_chat_selection(lens, pids, as_json) -> dict:
    """v0.60.0: the anonymous checks of a sweep that is not --every: the swept profiles on remote hosts whose
    (request base, model) is due, at most KEYLESS_CHAT_MAX, oldest first."""
    import time as _time

    from . import chatcheck
    from . import drift as dm
    remote = [p for p in pids if (pr := lens.store.get(p)) is not None and hooks_host_remote(pr.target.location)]
    now = _time.time()
    chosen, _only, deferred = dm.chat_targets(lens, remote, [], now)
    if deferred and not as_json:
        click.echo(chatcheck.deferred_note(deferred, "profile" if deferred == 1 else "profiles"), err=True)
    return {"pids": sorted(chosen), "check_only": [], "now": now}


class _AlertedError(click.ClickException):
    """v0.53.0: a sweep refusal whose error alert is already recorded (the `--every` loop records no second one)."""


def _drift_sweep(lens, provider, intensity, as_json, auth_header, route_pref, repeat, wait,
                 host_interval, verbose, quiet, parallel=1, same_key=False, fail_on="any", *, notify_on="major",
                 targets=(), notify_required=False, schedule=None, run_state=None, loop_state=None,
                 chat_check=False, auth="auto", every=False) -> int:
    """v0.30.0: one line per profile; exit = worst of 1 > 4 > 3 > 0; 130 when interrupted.
    v0.43.1: a keyed sweep whose profiles name more than one scheme+host+port is refused (exit 2, before any plan)
    unless --same-key-all-hosts. v0.53.0: a real sweep holds the catalogue's sweep lock
    (held elsewhere: exit 1 and an `error` alert); a sweep that meets --notify-on records one alert row after its
    profiles are stored and hands it to the --notify targets; plan-only shows the `notify` object and takes no lock.
    `schedule` = (key, interval text) of an `--every` run."""
    from . import every as ev
    from . import hooks
    from . import notify as nt
    from .detectors.endpoint import escape_control
    pids, imported, ladder = _sweep_checks(lens, provider, auth_header, same_key, as_json, auth=auth, every=every,
                                           state=loop_state)
    chat = None
    if chat_check:                            # v0.60.0 (D1): every sweep, not only --every (remote hosts, once a day)
        chat = (_chat_selection(lens, provider, pids, loop_state, as_json) if every
                else _ladder_chat_selection(lens, pids, as_json))
    if hooks.plan_only():
        tok = hooks.PLAN_EXTRA.set({**(hooks.PLAN_EXTRA.get() or {}),
                                    "notify": nt.plan_object(list(targets), notify_on, notify_required),
                                    **({"key_vars": ladder["key_vars"]} if ladder.get("key_vars") else {})})
        try:
            code, _rows, doc = _sweep_measure(lens, pids, imported, provider, intensity, as_json,
                                              auth_header, route_pref, repeat, wait, host_interval, verbose, quiet,
                                              parallel, fail_on, {}, chat=chat, ladder=ladder)
            if doc is not None:               # 0.52.0's empty-sweep document, unchanged
                click.echo(json.dumps(doc, indent=2))
            return code
        finally:
            hooks.PLAN_EXTRA.reset(tok)
    alert = dict(lens=lens, provider=provider, schedule=schedule, notify_on=notify_on, targets=list(targets),
                 notify_required=notify_required, as_json=as_json, state=loop_state if loop_state is not None else {})
    state: dict = run_state if run_state is not None else {}
    try:
        with ev.sweep_lock(lens.store.path):
            try:
                exit_, rows, doc = _sweep_measure(lens, pids, imported, provider, intensity, as_json,
                                                  auth_header, route_pref, repeat, wait, host_interval, verbose,
                                                  quiet, parallel, fail_on, state, chat=chat, ladder=ladder)
            except hooks.Refused as exc:      # a plugin refused the plan (e.g. a --max-cost cap): nothing was sent
                _record_alert(rows=[], exit_=1, error_kind="cost" if exc.plugin == "cost" else "refused", **alert)
                raise _AlertedError(escape_control(str(exc))) from None
    except ev.LockHeld:
        click.echo(f"Error: {ev.LOCK_HELD}; nothing was sent", err=True)
        _record_alert(rows=[], exit_=1, error_kind="lock", **alert)
        return 1
    except ev.LockUnsupported:
        click.echo(f"Error: {ev.LOCK_UNSUPPORTED}; nothing was sent", err=True)
        _record_alert(rows=[], exit_=1, error_kind="lock", **alert)
        return 1
    if exit_ == 130:                          # Ctrl-C (or SIGTERM in a loop): no alert
        if doc is not None:
            doc["alert"] = None
            click.echo(json.dumps(doc, indent=2))
        return 130
    aid, exit_ = _record_alert(rows=rows, exit_=exit_, error_kind=None, **alert)
    if doc is not None:
        doc["alert"] = aid                    # v0.53.0: the one added key
        click.echo(json.dumps(doc, indent=2))
    return exit_


def _sweep_measure(lens, pids, imported, provider, intensity, as_json, auth_header, route_pref, repeat,
                   wait, host_interval, verbose, quiet, parallel, fail_on, state, chat=None, ladder=None
                   ) -> tuple[int, list, dict | None]:
    """One sweep's measurement and its rows' output; (exit, rows, the --json document still to print or None)."""
    from . import drift as dm
    from . import hooks
    flips: list = []
    if not pids and chat and chat.get("check_only"):     # v0.54.0 (M4): only anonymous checks to send
        prog = progress_for(verbose, quiet)
        try:
            with _reporting(prog, "drift"), _sweep_sigint(state):
                flips = lens.drift_many([], progress=prog, host_interval=host_interval, state=state, parallel=parallel,
                                        chat=chat, on_row=None if as_json else (lambda row: click.echo("  " + row.line())),
                                        on_note=None if as_json else (lambda text: click.echo(text, err=True)))
        except KeyboardInterrupt:
            click.echo("interrupted", err=True)
            return 130, [], None
        if state.get("interrupted"):
            return 130, [], None
    if not pids and flips:                    # v0.55.0: an exposure flip of a keyless-only profile
        for r in flips:
            if r.result is not None:
                r.result.fail_on = fail_on
        exit_ = dm.worst(r.exit for r in flips)
        doc = ({"profiles": len(flips), "code": dm.worst(r.code for r in flips), "stopped": None,
                "rows": [r.as_dict() for r in flips], "exit": exit_} if as_json else None)
        return exit_, flips, doc
    if not pids:
        click.echo("drift sweep: no " + ("measured " if imported else "") + "endpoint profiles"    # 0.49.0 review n3
                   + (f" linked to {provider}" if provider else ""), err=as_json)
        doc = {"profiles": 0, "code": 0, "stopped": None, "rows": [], "exit": 0} if as_json else None
        return 0, [], doc
    names = {r["id"]: str(r.get("name") or "") for r in lens.store.list()}
    if not as_json and not hooks.plan_only():
        click.secho(f"drift sweep of {len(pids)} endpoint profile{'' if len(pids) == 1 else 's'}"
                    + (f" (repeat {repeat})" if repeat > 1 else ""), bold=True)
    prog = progress_for(verbose, quiet)
    on_row = None if as_json else (lambda row: click.echo("  " + row.line()))
    try:
        with _reporting(prog, "drift"), _sweep_sigint(state):
            rows = lens.drift_many(pids, intensity=intensity, progress=prog,
                                   auth_header=auth_header, route_pref=list(route_pref) or None, repeat=repeat,
                                   jitter=wait, host_interval=host_interval, on_row=on_row, state=state,
                                   parallel=parallel, chat=chat, ladder=ladder,
                                   on_note=None if as_json else (lambda text: click.echo(text, err=True)))
            for r in rows:
                r.name = names.get(r.pid, r.name)
                if r.result is not None:      # v0.51.0 (D3): each row's exit after --fail-on
                    r.result.fail_on = fail_on
    except KeyboardInterrupt:
        click.echo("interrupted", err=True)
        return 130, [], None
    code = 130 if state.get("interrupted") else dm.worst(r.code for r in rows)
    exit_ = 130 if state.get("interrupted") else dm.worst(r.exit for r in rows)   # worst over `exit`
    lowered = sum(1 for r in rows if r.exit != r.code)
    doc = None
    if as_json:
        doc = {"profiles": len(rows), "code": code, "stopped": "interrupted" if state.get("interrupted") else None,
               "rows": [r.as_dict() for r in rows], "exit": exit_}
    elif lowered:
        click.echo(f"{_n(lowered, 'profile')}: {dm.MINOR_ONLY_LINE}")
    if not as_json and state.get("interrupted"):
        click.echo("interrupted: the profiles marked `not run` were not checked"
                   + ("; those marked `stopped` were cut short and nothing of theirs was stored"
                      if any(r.status == "stopped" for r in rows) else ""), err=True)
    return exit_, rows, doc


def _sweep_command(provider) -> str:
    return "drift --all" if provider is None else f"drift --provider {provider}"


def _record_alert(*, lens, provider, schedule, notify_on, targets, notify_required, as_json, state, rows, exit_,
                  error_kind) -> tuple[int | None, int]:
    """v0.53.0: the alert row of one sweep when it meets --notify-on
    (main thread, its own transaction, after the profiles are stored), then its delivery to each target; one stderr
    line. Returns (alert ID or None, the run's exit: 1 when the row cannot be written, or a delivery failed under
    --notify-required)."""
    import sqlite3
    from urllib.parse import urlsplit

    from . import alerts as al
    from . import every as ev
    from . import notify as nt
    from .detectors.endpoint import escape_control
    from .secrets import scrub
    c = al.counts(rows)
    if not al.meets(notify_on, c, error_kind):
        return None, exit_
    key = os.environ.get("MODELLENS_API_KEY") or None
    keys = [k for k in (key, *nt.header_values(targets)) if k]
    hosts = {}
    for r in rows:
        prof = lens.store.get(r.pid)
        try:
            hosts[r.pid] = urlsplit(str(prof.target.location)).hostname if prof is not None else None
        except ValueError:
            hosts[r.pid] = None
    import time as _time
    at = ev.iso((state.get("clock") or _time.time)())      # an `--every` run: the loop's clock (an injected one in trials)
    command = _sweep_command(provider)
    sched = schedule[1] if schedule else None
    meta = {"at": at, "kind": "drift", "command": al.clean(command, 200, keys),
            "schedule": schedule[0] if schedule else None, "result": al.result_of(c, error_kind), "exit": exit_,
            "severity": al.worst_severity(c, error_kind)}
    err = (lambda text: None) if as_json else (lambda text: click.echo(text, err=True))
    try:
        aid, text = lens.store.add_alert(meta, lambda aid: al.build(al.document(
            aid, kind="drift", at=at, command=command, schedule=sched, rows=rows, hosts=hosts, exit_=exit_,
            error_kind=error_kind, keys=keys), keys))
    except (al.AlertRefused, sqlite3.Error) as exc:
        why = str(exc) if isinstance(exc, al.AlertRefused) else f"the catalogue refused the write ({type(exc).__name__})"
        click.echo(f"Error: the alert was not recorded: {why}; the sweep's results are stored", err=True)
        return None, 1
    label = meta["severity"] or meta["result"]
    outs = _deliver_all(lens, aid, text, targets, key, state)
    parts = [f"delivered to {o['target']}" if o["sent"] else f"{o['target']}: {o['error_kind']}" for o in outs]
    err(escape_control(scrub(f"alert #{aid} recorded ({label})" + "".join(f"; {p}" for p in parts), keys)))
    for o in outs:
        if not o["sent"]:
            err(escape_control(scrub(f"notify: {o['target']}: {o['error_kind']} (the alert is kept: mll alerts show "
                                     f"{aid})", keys)))
    if notify_required and any(not o["sent"] for o in outs):
        return aid, 1
    return aid, exit_


def _deliver_all(lens, aid: int, text: str, targets, key, state) -> list[dict]:
    import sqlite3

    from . import notify as nt
    outs = []
    for t in targets:
        outs.append(nt.deliver(t, text.encode("utf-8"), key=key, state=state))
    if targets:
        try:
            lens.store.update_delivery(aid, outs)
        except sqlite3.Error:
            click.echo(f"Error: the delivery outcome of alert #{aid} was not written", err=True)
    return outs


def _notify_targets(names) -> list:
    """`--notify NAME…` resolved before any plan (S1.1): exit 2 for a bad notify.yaml or an unknown name."""
    from . import notify as nt
    from .detectors.endpoint import escape_control
    try:
        return nt.resolve(names)
    except nt.NotifyFileError as exc:
        raise click.UsageError(str(exc)) from None
    except KeyError as exc:
        raise click.UsageError(f"no notify target {escape_control(str(exc.args[0]))[:40]!r} in "
                               "$MODELLENS_HOME/notify.yaml (see `mll notify list`)") from None


def _drift_every(args: tuple, kw: dict, every_s: int) -> int:
    """v0.53.0: the foreground loop. Start checks once (exit 2 / 1, never a
    loop); then one attempt per due time, each repeating the sweep's checks; every refusal of a run is an `error` alert
    and a started run (next try at +INTERVAL)."""
    import sqlite3

    from . import every as ev
    from . import hooks
    from .detectors.endpoint import escape_control
    from .secrets import scrub
    lens, provider = args[0], args[1]
    key = ev.schedule_key(provider)
    shown = ev.shown(every_s)
    if hooks.plan_only():
        import time as _time
        row = lens.store.schedule(key)
        tok = hooks.PLAN_EXTRA.set({"every": {"interval": shown,
                                              "next_run": ev.next_run_text(row, every_s, _time.time())}})
        try:
            return _drift_sweep(*args, **kw)
        finally:
            hooks.PLAN_EXTRA.reset(tok)
    with __import__("modellens.keys", fromlist=["ladder"]).ladder():          # start checks: UsageError = exit 2
        _sweep_checks(lens, provider, args[4], kw.get("same_key", False), auth=kw.get("auth", "auto"), every=True)
    try:
        clock = ev.make_clock()
    except ValueError as exc:
        raise click.UsageError(str(exc)) from None
    if os.environ.get("MODELLENS_CLOCK_FILE"):
        click.echo(ev.CLOCK_WARNING, err=True)
    state: dict = {"clock": clock}
    try:
        lock = ev.every_lock(lens.store.path, key)
        lock.__enter__()
    except ev.LockHeld:
        click.echo(f"Error: {ev.EVERY_HELD}", err=True)
        return 1
    except ev.LockUnsupported:
        click.echo(f"Error: {ev.LOCK_UNSUPPORTED}", err=True)
        return 1
    keys = [os.environ.get("MODELLENS_API_KEY")]

    def attempt() -> int:
        run_state: dict = {}
        state["run"] = run_state
        alert = dict(lens=lens, provider=provider, schedule=(key, shown), notify_on=kw["notify_on"],
                     targets=kw["targets"], notify_required=kw["notify_required"], as_json=False, state=state)
        try:
            return _drift_sweep(*args, **kw, schedule=(key, shown), run_state=run_state, loop_state=state)
        except _AlertedError as exc:
            click.echo(f"Error: {exc.format_message()}", err=True)
            return 1
        except (click.UsageError, click.ClickException, hooks.Refused, sqlite3.Error, Exception) as exc:  # noqa: BLE001
            kind = ("refused" if isinstance(exc, (click.ClickException, hooks.Refused)) else
                    "store" if isinstance(exc, sqlite3.Error) else "failed")
            if isinstance(exc, hooks.Refused) and exc.plugin == "cost":
                kind = "cost"
            first = (exc.format_message() if isinstance(exc, click.ClickException) else
                     f"{type(exc).__name__}: {exc}").splitlines()[0] if str(exc) else type(exc).__name__
            click.echo(escape_control(scrub(f"Error: this run was not swept: {first}", keys))[:400], err=True)
            _record_alert(rows=[], exit_=1, error_kind=kind, **alert)
            return 1
        finally:
            state.pop("run", None)
    try:
        with ev.signals(state):
            return ev.run_loop(store=lens.store, key=key, every_s=every_s, attempt=attempt, clock=clock,
                               waiter=ev.make_waiter(state["_wake_r"], state), say=lambda t: click.echo(t, err=True),
                               state=state, wake_check_s=ev.wake_check())
    finally:
        lock.__exit__(None, None, None)


def _drift_schedules(lens, as_json: bool) -> int:
    """`drift --schedules` (S3): the stored `--every` schedules; no request, no write."""
    from . import every as ev
    from .detectors.endpoint import escape_control as esc
    rows = [{"key": r["key"], "every": ev.shown(int(r["every_s"] or 0)) if r["every_s"] else None,
             "every_s": r["every_s"], "last_started": r["last_started"], "last_finished": r["last_finished"],
             "last_exit": r["last_exit"]} for r in lens.store.schedules()]
    if as_json:
        click.echo(json.dumps({"schedules": rows}, indent=2))
        return 0
    if not rows:
        click.echo("no drift --every schedules in this catalogue")
        return 0
    click.echo(f"{_n(len(rows), 'drift --every schedule')} (kept until the catalogue is removed):")
    for r in rows:
        click.echo(f"  {esc(r['key'])[:80]}  every {r['every'] or '-'}  last started {r['last_started'] or '-'}  "
                   f"finished {r['last_finished'] or '-'}  exit {'-' if r['last_exit'] is None else r['last_exit']}")
    return 0


PRUNE_NO_TERMINAL = "--prune needs --yes when there is no terminal to confirm on"


def _drift_prune(lens, pid, all_profiles, provider, keep, dry_run, yes, as_json) -> int:
    """v0.30.0: counts first; deletes only after the question, the shell's confirm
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


# ---------------------------------------------------------------- alerts and notify (v0.53.0)
DATE_RE = re.compile(r"\d{4}-\d{2}-\d{2}(T\d{2}:\d{2}:\d{2}Z)?")
ALERTS_REMOVE_NO_TERMINAL = "alerts remove needs --yes when there is no terminal to confirm on"


def _date_option(value, hint: str) -> str:
    if not isinstance(value, str) or not DATE_RE.fullmatch(value):
        raise click.BadParameter("a UTC date YYYY-MM-DD or YYYY-MM-DDTHH:MM:SSZ", param_hint=hint)
    return value


@main.group("alerts", epilog=("\b\n"
    "Reads: the alerts table of the catalogue\n"
    "Writes: nothing (alerts remove deletes rows)\n"
    "Network: none\n"
    "Example: mll alerts list"))
def alerts_group():
    """The alerts drift sweeps recorded in the catalogue: list, show, remove."""


def _alert_line(a: dict) -> str:
    from .detectors.endpoint import escape_control as esc
    deliv = a.get("delivery") or []
    sent = ", ".join(f"{esc(str(d.get('target')))[:32]} {'sent' if d.get('sent') else esc(str(d.get('error_kind')))}"
                     for d in deliv if isinstance(d, dict))
    return (f"  #{a['id']}  {esc(str(a['at']))}  {esc(str(a['kind']))}  {esc(str(a['result']))}"
            f"{'  ' + esc(str(a['severity'])) if a.get('severity') else ''}  exit {a['exit']}  "
            f"{esc(str(a['command']))[:80]}{'  schedule ' + esc(str(a['schedule']))[:40] if a.get('schedule') else ''}"
            f"{'  delivery: ' + sent if sent else ''}")


def _alert_json(a: dict) -> dict:
    try:
        doc = json.loads(a["doc"])
    except (TypeError, ValueError):
        doc = None
    return {k: a[k] for k in ("id", "at", "kind", "command", "schedule", "result", "exit", "severity")} | {
        "delivery": a.get("delivery") or [], "doc": doc}


@alerts_group.command("list", epilog=("\b\n"
    "Reads: the alerts table of the catalogue\n"
    "Writes: nothing\n"
    "Network: none\n"
    "Example: mll alerts list --since 2026-12-01"))
@click.option("--since", default=None, metavar="DATE", help="only alerts at or after this UTC date (YYYY-MM-DD)")
@click.option("--limit", type=click.IntRange(1, 100000), default=50, show_default=True, help="the newest N")
@click.option("--json", "as_json", is_flag=True, help="one JSON document")
@click.pass_obj
def alerts_list(lens, since, limit, as_json):
    """List recorded alerts, newest first."""
    if since is not None:
        since = _date_option(since, "--since")
    rows = lens.store.alerts(since=since, limit=limit)
    if as_json:
        click.echo(json.dumps({"alerts": [_alert_json(a) for a in rows]}, indent=2))
        return
    if not rows:
        click.echo("no alerts recorded" + (f" since {since}" if since else ""))
        return
    click.echo(f"{_n(len(rows), 'alert')} (newest first; details: mll alerts show ALERT_ID)")
    for a in rows:
        click.echo(_alert_line(a))


@alerts_group.command("show", epilog=("\b\n"
    "Reads: one row of the alerts table\n"
    "Writes: nothing\n"
    "Network: none\n"
    "Example: mll alerts show 12"))
@click.argument("alert_id", metavar="ALERT_ID", type=click.IntRange(1, None))
@click.option("--json", "as_json", is_flag=True, help="the row with its document as JSON")
@click.pass_obj
def alerts_show(lens, alert_id, as_json):
    """Show one recorded alert: its document, byte for byte what was delivered, and the delivery outcome."""
    a = lens.store.alert(alert_id)
    if a is None:
        raise click.ClickException(f"no alert #{alert_id} (see `mll alerts list`)")
    if as_json:
        click.echo(json.dumps(_alert_json(a), indent=2))
        return
    click.echo(_alert_line(a).strip())
    doc = _alert_json(a)["doc"]
    click.echo(json.dumps(doc, indent=2, ensure_ascii=True))
    from .detectors.endpoint import escape_control as esc
    for d in a.get("delivery") or []:
        if isinstance(d, dict):
            click.echo(f"delivery: {esc(str(d.get('target')))[:32]} ({esc(str(d.get('kind')))}): "
                       f"{'sent' if d.get('sent') else esc(str(d.get('error_kind')))}")


@alerts_group.command("remove", epilog=("\b\n"
    "Reads: the alerts table of the catalogue\n"
    "Writes: deletes the selected alert rows (nothing with --dry-run); profiles and schedules stay\n"
    "Network: none\n"
    "Example: mll alerts remove --before 2026-11-01 --dry-run"))
@click.option("--before", default=None, metavar="DATE", help="the alerts recorded before this UTC date")
@click.option("--keep", type=click.IntRange(0, 1000000), default=None, metavar="N", help="all but the newest N")
@click.option("--all", "everything", is_flag=True, help="every alert row")
@click.option("--dry-run", is_flag=True, help="print the count, delete nothing")
@click.option("--yes", "-y", is_flag=True, help="do not ask (required when there is no terminal)")
@click.option("--json", "as_json", is_flag=True, help="one JSON document")
@click.pass_obj
def alerts_remove(lens, before, keep, everything, dry_run, yes, as_json):
    """Delete recorded alerts: those before a date, all but the newest N, or all; never automatic."""
    if sum((before is not None, keep is not None, bool(everything))) != 1:
        raise click.UsageError("choose one of --before DATE, --keep N or --all (nothing is removed without one)")
    if before is not None:
        before = _date_option(before, "--before")
    ids = lens.store.alert_selection(before=before, keep=keep, everything=everything)
    say = (lambda t: None) if as_json else click.echo
    sel = (f"before {before}" if before is not None else f"keep {keep}" if keep is not None else "all")
    doc = {"dry_run": bool(dry_run), "selector": sel, "matched": len(ids), "deleted": 0, "stopped": None}

    def done(code: int, stopped: str | None = None) -> None:
        doc["stopped"] = stopped
        if as_json:
            click.echo(json.dumps(doc, indent=2))
        raise click.exceptions.Exit(code)
    say(f"{_n(len(ids), 'alert row')} selected ({sel})")
    if dry_run:
        say("dry run: nothing deleted")
        done(0)
    if not ids:
        say("nothing to delete")
        done(0)
    if not yes:
        answer = _ask(f"Delete {_n(len(ids), 'alert row')}?")
        if answer == "no terminal":
            click.echo(f"Error: {ALERTS_REMOVE_NO_TERMINAL}; nothing deleted", err=True)
            done(1, "no terminal")
        if not answer:
            click.echo("nothing deleted", err=True)
            done(1, "not confirmed")
    doc["deleted"] = lens.store.remove_alerts(ids)
    say(f"deleted {_n(doc['deleted'], 'alert row')}")
    done(0)


@main.group("notify", epilog=("\b\n"
    "Reads: $MODELLENS_HOME/notify.yaml\n"
    "Writes: nothing (notify test records one test alert)\n"
    "Network: none (notify test sends one test alert to the target)\n"
    "Example: mll notify list"))
def notify_group():
    """Delivery targets for recorded alerts, named in $MODELLENS_HOME/notify.yaml: list, test."""


@notify_group.command("list", epilog=("\b\n"
    "Reads: $MODELLENS_HOME/notify.yaml\n"
    "Writes: nothing\n"
    "Network: none\n"
    "Example: mll notify list"))
@click.option("--json", "as_json", is_flag=True, help="one JSON document")
def notify_list(as_json):
    """List the delivery targets: name, kind, and the webhook's host or the program's name.

    A webhook's URL path, query and header value are never shown."""
    from . import notify as nt
    from .detectors.endpoint import escape_control as esc
    try:
        targets = nt.load()
    except nt.NotifyFileError as exc:
        raise click.ClickException(str(exc)) from None
    rows = [{"name": t.name, "kind": t.kind, "to": nt.shown(t), "credentials": nt.credentials(t)}
            for t in targets.values()]
    if as_json:
        click.echo(json.dumps({"targets": rows}, indent=2))
        return
    if not rows:
        click.echo("no delivery targets ($MODELLENS_HOME/notify.yaml not found or empty)")
        return
    for r in rows:
        click.echo(f"  {esc(r['name'])}  {r['kind']}  {esc(r['to'])}  credentials: {esc(r['credentials'])}")


@notify_group.command("test", epilog=("\b\n"
    "Reads: $MODELLENS_HOME/notify.yaml; the header's environment variable\n"
    "Writes: one alert row of kind test in the catalogue\n"
    "Network: one test alert to the named target (a webhook POST, or the program's stdin)\n"
    "Example: mll notify test ops --plan-only"))
@click.argument("name", metavar="NAME")
@click.pass_obj
def notify_test(lens, name):
    """Send one fixed test alert (no profile data) to a delivery target.

    The test alert is recorded in the catalogue as an alert of kind test, so `mll alerts list` shows it."""
    import sqlite3
    import time as _time

    from . import alerts as al
    from . import every as ev
    from . import hooks
    from . import notify as nt
    (t,) = _notify_targets([name])
    obj = {**nt.plan_object([t], "", False), "test": True}
    obj.pop("notify_on")
    if hooks.plan_only():
        hooks.stop_at_notify_plan(obj)
    key = os.environ.get("MODELLENS_API_KEY") or None
    keys = [k for k in (key, *nt.header_values([t])) if k]
    at = ev.iso(_time.time())
    meta = {"at": at, "kind": "test", "command": "notify test", "schedule": None, "result": "ok", "exit": 0,
            "severity": None}
    try:
        aid, text = lens.store.add_alert(meta, lambda aid: al.build(al.document(
            aid, kind="test", at=at, command="notify test", schedule=None, rows=[], hosts={}, exit_=0,
            error_kind=None, keys=keys), keys))
    except (al.AlertRefused, sqlite3.Error) as exc:
        raise click.ClickException(f"the test alert was not recorded ({type(exc).__name__})") from None
    (o,) = _deliver_all(lens, aid, text, [t], key, {})
    if o["sent"]:
        click.echo(f"test alert #{aid} delivered to {t.name} ({nt.shown(t)})")
        return
    raise click.ClickException(f"test alert #{aid} not delivered to {t.name}: {o['error_kind']}")


KEYS_EPILOG = ("\b\n"
    "Reads: the key environment variables (names and whether each is set, never a value); "
    "$MODELLENS_HOME/keys.json\n"
    "Writes: nothing (bind and unbind: $MODELLENS_HOME/keys.json, origins only)\n"
    "Network: none\n"
    "Example: mll keys")


def _keys_list(as_json: bool) -> None:
    from . import keys as km
    doc = km.status()
    if as_json:
        click.echo(json.dumps(doc, indent=2))
        return
    env = doc["modellens_api_key"]
    click.echo(f"MODELLENS_API_KEY: {'set' if env['set'] else 'not set'}")
    if env["set"]:
        if env["shape_vendor"]:
            click.echo(f"  looks like a {env['shape_vendor']} key: goes to "
                       + (", ".join(env["shape_origins"]) or "no shipped host"))
        else:
            click.echo("  goes to the one target you name on a command (probe URL, drift MODEL_ID, chat, free check)")
        click.echo("  bound hosts (mll keys bind): " + (", ".join(env["bound"]) or "none"))
    for r in doc["vars"]:
        if r["set"]:
            click.echo(f"{r['var']}: set → {', '.join(r['origins'])}")
    unset = [r["var"] for r in doc["vars"] if not r["set"]]
    if unset:
        click.echo(f"not set ({len(unset)}): {', '.join(unset)}")
    click.echo("A key goes only to the hosts listed for it; every other host gets the anonymous checks.")


@main.group("keys", invoke_without_command=True, epilog=KEYS_EPILOG)
@click.option("--json", "as_json", is_flag=True, help="one JSON document")
@click.pass_context
def keys_group(ctx, as_json):
    """Which API keys mll finds in the environment, and the hosts each one may go to.

    Each vendor's variable (OPENAI_API_KEY, ANTHROPIC_API_KEY, OPENROUTER_API_KEY, …) goes only to that vendor's own
    hosts. MODELLENS_API_KEY goes to the hosts you bind with `mll keys bind HOST`, to its vendor's hosts when it looks
    like one vendor's key, and otherwise to the one target you name on a command. No key value is ever printed or
    stored."""
    if ctx.invoked_subcommand is None:
        _keys_list(as_json)


@keys_group.command("list", epilog=KEYS_EPILOG)
@click.option("--json", "as_json", is_flag=True, help="one JSON document")
def keys_list(as_json):
    """List the key variables, whether each is set, and the hosts each may go to (never a value)."""
    _keys_list(as_json)


def _keys_change(host: str, add: bool) -> None:
    from . import keys as km
    from .detectors.endpoint import escape_control
    try:
        origin, changed = (km.bind if add else km.unbind)(host)
    except ValueError as exc:
        raise click.UsageError(escape_control(str(exc))) from None
    if add:
        click.echo(f"MODELLENS_API_KEY {'may now go' if changed else 'already goes'} to {origin}")
    else:
        click.echo(f"MODELLENS_API_KEY {'no longer goes' if changed else 'was not bound'} to {origin}"
                   if changed else f"{origin} was not bound")


@keys_group.command("bind", epilog=("\b\n"
    "Reads: $MODELLENS_HOME/keys.json\n"
    "Writes: $MODELLENS_HOME/keys.json (the host's scheme, name and port only, 0600)\n"
    "Network: none\n"
    "Example: mll keys bind https://llm.example.com"))
@click.argument("host", metavar="HOST")
def keys_bind(host):
    """Let MODELLENS_API_KEY go to HOST (a URL or host[:port]) in every run, sweeps and lists included.

    Only the scheme, host name and port are kept; the key itself is never stored."""
    _keys_change(host, True)


@keys_group.command("unbind", epilog=("\b\n"
    "Reads: $MODELLENS_HOME/keys.json\n"
    "Writes: $MODELLENS_HOME/keys.json\n"
    "Network: none\n"
    "Example: mll keys unbind https://llm.example.com"))
@click.argument("host", metavar="HOST")
def keys_unbind(host):
    """Stop sending MODELLENS_API_KEY to HOST in sweeps and lists (a single target you name still gets it)."""
    _keys_change(host, False)


key_alias = click.Group("key", commands=dict(keys_group.commands), callback=keys_group.callback,
                        params=list(keys_group.params), invoke_without_command=True, hidden=True,
                        help=keys_group.help, epilog=KEYS_EPILOG)
main.add_command(key_alias)


@main.command(epilog=("\b\n"
    "Reads: the endpoint profiles in the catalogue (--provider: those linked to that provider)\n"
    "Writes: nothing\n"
    "Network: none\n"
    "Example: mll triage --provider openrouter"))
@click.option("--provider", default=None, metavar="NAME", help="only the profiles linked to this provider")
@click.option("--json", "as_json", is_flag=True, help="one JSON document (rules, ranked rows, the count not listed)")
@click.option("--rules", "show_rules", is_flag=True, help="print the ranking rules and exit")
@click.pass_obj
def triage(lens, provider, as_json, show_rules):
    """Rank stored endpoint profiles by where to look first.

    Tier 1 exposures, tier 2 measured contradictions,
    tier 3 claims and minor drift; within a tier by confidence, then date, then ID. Evidence, not a verdict."""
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


@main.command(epilog=("\b\n"
    "Reads: the catalogue; the shipped watchlist.yaml and $MODELLENS_HOME/watchlist.yaml; free.sqlite "
    "(read-only, when present)\n"
    "Writes: nothing\n"
    "Network: none\n"
    "Example: mll watchlist --kind endpoint"))
@click.option("--category", default=None, metavar="ID", help="only this category (see --rules)")
@click.option("--kind", type=click.Choice(["file", "endpoint", "listing"]), default=None,
              help="only profiles of this kind, or only the free store's listing rows")
@click.option("--json", "as_json", is_flag=True, help="one JSON document (rules, rows, counts, warnings)")
@click.option("--rules", "show_rules", is_flag=True, help="print the rules (categories, tokens, reports, overlay) and exit")
@click.pass_obj
def watchlist(lens, category, kind, as_json, show_rules):
    """List stored models that match the written rules of watchlist.yaml.

    Names and card tags of cybersecurity or
    abliterated models, weak guardrails measured, reported ids, resale indicators, weight edits. Each row says which rule
    matched, from what source and when. Evidence, not a verdict. Your additions: $MODELLENS_HOME/watchlist.yaml.
    Listed ids of the local free store (`mll free update`) are matched too: as listing rows, or on the stored profile
    they link to. Model ids an endpoint lists (its /models reply) are one row per endpoint, not one per model saved
    there."""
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
        erows = sum(1 for r in prows if r["id"] is None)       # v0.63.0 (review M2): endpoint rows counted apart
        ends = f"; {_n(erows, 'endpoint')} listing a match" if erows else ""
        click.echo(f"watchlist: {_n(doc['profiles'], f'{kind} profile' if kind else 'profile')}; {len(prows) - erows} listed by "
                   f"the rules in `mll watchlist --rules`{ends} (evidence, not a verdict)")
    for r in prows:
        if r["id"] is None:          # v0.63.0: an endpoint row (the ids it lists), not one model
            click.echo(f"  endpoint      {esc(r['name'])[:60] or '-'}  {','.join(r['categories'])}  {r['confidence']:.2f}  "
                       f"{r['date'] or '-'}  ({_n(r.get('profiles') or 0, 'saved profile')} there)")
        else:
            click.echo(f"  {r['id']}  {esc(r['name'])[:40] or '-'}  {r['kind']}  {','.join(r['categories'])}  "
                       f"{r['confidence']:.2f}  {r['date'] or '-'}")
        for i in r["items"]:
            click.echo(f"    why: {i['category']}/{i['signal']}: {i['text']} [{i['source']}]")
    if doc["unlisted"]:
        click.echo(f"  {_n(doc['unlisted'], 'profile')} with no match (not listed)")
    if kind == wl.LISTING or (kind is None and doc["listings"]):    # v0.38.0: the free store listing rows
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


@main.group("endpoints", invoke_without_command=True, epilog=("\b\n"
    "Reads: the shipped endpoints.yaml, $MODELLENS_HOME/endpoints.yaml, hostinfo.sqlite (MEASURED "
    "column)\n"
    "Writes: nothing\n"
    "Network: none\n"
    "Example: mll endpoints --json"))
@click.option("--json", "as_json", is_flag=True, help="print the entries as JSON")
@click.pass_context
def endpoints_(ctx, as_json):
    """List the known endpoints: the names `mll probe NAME` takes.

    The shipped entries plus $MODELLENS_HOME/endpoints.yaml. `endpoints lookup` looks their hosts up (DNS, RDAP; MEASURED = registry countries of the address holders,
    not where the servers are) and `endpoints show` prints what is kept."""
    if ctx.invoked_subcommand is not None:
        if as_json:
            raise click.UsageError("--json goes after the subcommand (`mll endpoints lookup … --json`)")
        return
    from . import endpoints, hostinfo
    from .detectors.endpoint import escape_control
    try:
        eps, warnings = endpoints.load()
    except endpoints.EndpointFileError as exc:
        raise click.ClickException(escape_control(str(exc))) from None
    for w in warnings:
        click.echo(f"warning: {escape_control(w)}", err=True)
    known = hostinfo._read_known()
    meas = {e.name: (None if e.local else hostinfo.measured(hostinfo.host_of(e.base_url), e.region, known))
            for e in eps}
    if as_json:
        click.echo(json.dumps([{**e.row(), "listed_countries": hostinfo.region_codes(e.region),   # v0.47.0 (H7)
                                "measured": meas[e.name]} for e in eps], indent=2))
        return
    click.echo(f"{'NAME':<18} {'STYLE':<9} {'AUTH':<9} {'REGION':<18} BASE URL  MEASURED")
    for e in eps:               # fix round m1: MEASURED last, so every 0.41.1 line is an exact prefix
        tag = " (local)" if e.local else (" (user)" if e.origin == "user" else "")
        m = meas[e.name]
        cell = "-" if m is None else (",".join(m["countries"]) or "none") + ("*" if m["compared"] == "differs" else "")
        click.echo(f"{escape_control(e.name):<18} {e.api_style:<9} {e.auth:<9} {escape_control(e.region or ''):<18} "
                   f"{escape_control(e.base_url)}{tag}  {cell}")
    if any(m and m["compared"] == "differs" for m in meas.values()):
        click.echo(f"* {hostinfo.DIFFERS}; MEASURED is the {hostinfo.REGION_NOTE}")


def _hostinfo_errors(call):
    from . import hostinfo
    from .detectors.endpoint import escape_control
    try:
        return call()
    except hostinfo.HostinfoUsage as exc:
        raise click.UsageError(escape_control(str(exc))) from None


@endpoints_.command("lookup", epilog=("\b\n"
    "Reads: known endpoints; hostinfo.sqlite (answers from the last 7 days are reused)\n"
    "Writes: hostinfo.sqlite in $MODELLENS_HOME\n"
    "Network: DNS through the system resolver and public RDAP registries over HTTPS; no key, and "
    "never the endpoint itself\n"
    "Example: mll endpoints lookup openai mistral\n"
    "Example: mll endpoints lookup --all --new"))
@click.argument("targets", nargs=-1, metavar="NAME|URL...")
@click.option("--all", "all_", is_flag=True, help="every known endpoint that is not local")
@click.option("--refresh", is_flag=True, help="fetch the bootstrap files again and ask about addresses and domains "
                                              "looked up in the last 7 days")
@click.option("--max-requests", type=click.IntRange(1, 2000), default=200, show_default=True,
              help="DNS lookups and RDAP requests of this run, at most")
@click.option("--new", "only_new", is_flag=True,
              help="only hosts not looked up yet or left unfinished (a run cut by --max-requests); --all puts them first anyway")
@click.option("--json", "as_json", is_flag=True, help="print the result as JSON")
@progress_options
def endpoints_lookup(targets, all_, refresh, max_requests, only_new, as_json, verbose, quiet):
    """Look up who holds the hosts of known endpoints or URLs (DNS and public RDAP registries).

    DNS through the system resolver, then RDAP over HTTPS for each public address and for the domain, at the registry the IANA bootstrap names. Keyless: no key, no base path and
    no model is sent, and the endpoint itself is never contacted. Kept in $MODELLENS_HOME/hostinfo.sqlite; an address
    or domain looked up in the last 7 days is not asked again. Country = the registry country of the address holder,
    not where the servers are. A run cut by --max-requests exits 0 and names the command that continues it
    (`--new`); with --all, hosts never looked up come first.

    MODELLENS_RDAP_BOOTSTRAP_URL and MODELLENS_RESOLVER_OVERRIDE are for tests and trials only."""
    from . import hostinfo
    from .detectors.endpoint import escape_control as esc
    prog = progress_for(verbose, quiet)
    try:
        with _reporting(prog, "endpoints lookup"):
            run = _hostinfo_errors(lambda: hostinfo.run_command(list(targets), all_, refresh=refresh,
                                                                limit=max_requests, progress=prog,
                                                                note=lambda t: click.echo(t, err=True),
                                                                only_new=only_new))
    except KeyboardInterrupt:
        click.echo("interrupted", err=True)
        raise SystemExit(130) from None
    left = run.left()
    cont = None
    if left:                            # v0.47.0 (review M1): the command that continues a cut run
        cont = hostinfo.CONTINUE if all_ else "mll endpoints lookup --new " + " ".join(shlex.quote(a) for a in targets)
    if as_json:
        click.echo(json.dumps({"hosts": run.hosts, "requests": run.sent, "stopped": run.stopped,
                               "left": left, "continue": cont, "note": hostinfo.REGION_NOTE}, indent=2))
    else:
        known = hostinfo._read_known()
        for h in run.hosts:
            names = [n for n in h.get("names") or [] if n != h["host"]]
            v = hostinfo.view(h["host"], known)
            cc = ",".join(v["countries"]) if v else ""
            head = (", ".join(esc(n) for n in names) + ": ") if names else ""
            click.echo(f"{head}{esc(h['host'])} {h['status']}" + (f" ({cc})" if cc else "")
                       + (f": {esc(str(h['note']))}" if h.get("note") else ""))
        click.echo(f"endpoints lookup: {_n(run.sent, 'request')} (DNS lookups included); see `mll endpoints show NAME`")
        if left:
            done = len(run.hosts) - len(left)
            click.echo(f"endpoints lookup: request limit reached: {done} of {_n(len(run.hosts), 'host')} finished; "
                       f"`{esc(cont)}` continues")
        elif only_new and not run.hosts:
            click.echo("endpoints lookup: every host is looked up already (nothing new)")
    if run.failed:
        raise SystemExit(1)


def _show_rdap_ip(r: dict) -> str:
    from . import hostinfo
    from .detectors.endpoint import escape_control as esc
    parts = [esc(r.get("holder") or "holder not given")]
    if r.get("name") or r.get("cidr"):
        parts.append("network " + " ".join(esc(str(x)) for x in (r.get("name"), r.get("cidr")) if x))
    if r.get("country"):
        src = "; from the holder's registration address" if r.get("country_source") == "holder" else ""
        parts.append(f"{r['country']} ({hostinfo.REGION_NOTE}{src})")
    if r.get("city") or r.get("city_region"):            # v0.47.0
        city = ", ".join(esc(str(x)) for x in (r.get("city"), r.get("city_region")) if x)
        parts.append(f"{city} ({hostinfo.CITY_NOTE})")
    if r.get("asns"):                                      # v0.47.0
        parts.append("AS" + ", AS".join(str(n) for n in r["asns"]))
    if r.get("registry"):
        parts.append(f"registry {esc(r['registry'])}")
    for k, word in (("registered", "registered"), ("last_changed", "changed"), ("looked_at", "looked up")):
        if r.get(k):
            parts.append(f"{word} {esc(str(r[k]))[:10]}")
    return ", ".join(parts)


@endpoints_.command("show", epilog=("\b\n"
    "Reads: known endpoints; hostinfo.sqlite\n"
    "Writes: nothing\n"
    "Network: none\n"
    "Example: mll endpoints show openai"))
@click.argument("target", metavar="NAME|URL")
@click.option("--json", "as_json", is_flag=True, help="print the host details as JSON")
def endpoints_show(target, as_json):
    """Show what `endpoints lookup` kept for one endpoint (NAME) or URL.

    Addresses, holder, network, registry country, registry, domain registrar, dates and nameservers, and the
    measured region beside the listed one. Sends no request."""
    from . import hostinfo
    from .detectors.endpoint import escape_control as esc
    targets, warnings = _hostinfo_errors(lambda: hostinfo.targets_for([target], False))
    for w in warnings:
        click.echo(f"warning: {esc(w)}", err=True)
    t = targets[0]
    e = t.endpoint
    doc = hostinfo.show_doc(t)          # 0.42.1: one builder, shared with plugin_api.host_details
    v = doc["details"]
    region = getattr(e, "region", None)
    cmp_ = hostinfo.compare(region, v["countries"]) if v else None
    if as_json:
        click.echo(json.dumps(doc, indent=2))
        return
    if e is not None:
        click.echo(f"{esc(e.name)}: {esc(e.base_url)} ({e.origin})")
        codes = hostinfo.region_codes(region)               # v0.47.0
        click.echo(f"  listed region: {esc(region) if region else '-'}" + (f" [{','.join(codes)}]" if codes else ""))
    click.echo(f"  host: {esc(t.host)}")
    if v is None:
        click.echo(f"  not looked up yet (`mll endpoints lookup {esc(target)}`)")
        return
    click.echo(f"  looked up {esc(str(v['looked_at']))[:10]} (addresses the resolver gave on that date)"
               + (f": {esc(str(v['note']))}" if v.get("note") else ""))
    for a in v["addresses"]:
        if a["class"] != "public":
            click.echo(f"  address {esc(str(a['address']))} ({a['class']}): no RDAP query")
        elif a["rdap"] is None:
            click.echo(f"  address {esc(str(a['address']))} (public): no RDAP record kept")
        else:
            click.echo(f"  address {esc(str(a['address']))} (public): {_show_rdap_ip(a['rdap'])}")
    d = v.get("domain")
    if d:
        bits = [f"registrar {esc(d['registrar'])}" if d.get("registrar") else "registrar not given"]
        bits += [f"{w} {esc(str(d[k]))[:10]}" for k, w in (("created", "created"), ("expires", "expires")) if d.get(k)]
        if d.get("nameservers"):
            bits.append("nameservers " + ", ".join(esc(n) for n in d["nameservers"]))
        if d.get("status"):
            bits.append("status " + ", ".join(esc(x) for x in d["status"]))
        if d.get("looked_at"):
            bits.append(f"looked up {esc(str(d['looked_at']))[:10]}")
        click.echo(f"  domain {esc(d['domain'])}: {'; '.join(bits)}")
    cts = [c for a in v["addresses"] if a.get("rdap") for c in (a["rdap"].get("contacts") or [])] \
        + list((d or {}).get("contacts") or [])
    seen = set()
    for c in cts:                       # v0.47.0: role mailboxes only
        if isinstance(c, dict) and (c.get("role"), c.get("email")) not in seen:
            seen.add((c.get("role"), c.get("email")))
            click.echo(f"  contact ({esc(str(c.get('role')))}): {esc(str(c.get('email')))}")
    click.echo(f"  measured region: {', '.join(v['countries']) or '-'} ({hostinfo.REGION_NOTE})")
    if region:
        word = {"same": "same as the listed region", "differs": hostinfo.DIFFERS}.get(
            cmp_, "not compared with the listed region")
        click.echo(f"  listed region {esc(region)}: {word}")


@endpoints_.command("add", epilog=("\b\n"
    "Reads: known endpoints; the stored endpoint profiles (with --from-catalogue)\n"
    "Writes: $MODELLENS_HOME/endpoints.yaml (appended; never the shipped file, never a key)\n"
    "Network: none\n"
    "Example: mll endpoints add my-vllm http://127.0.0.1:8000/v1 --style openai --auth none"))
@click.argument("name", required=False)
@click.argument("url", required=False)
@click.option("--style", "style", type=click.Choice(sorted(__import__("modellens.families", fromlist=["STYLES"]).STYLES)),
              default=None, help="the API style (default: from the stored profile at URL, else openai)")
@click.option("--auth", "auth", type=click.Choice(["bearer", "x-api-key", "none"]), default=None,
              help="the auth header the endpoint expects (default: from the stored profile, else the style's)")
@click.option("--from-catalogue", "from_catalogue", is_flag=True,
              help="add every stored endpoint no known endpoint names, each under its suggested name")
@click.option("--dry-run", is_flag=True, help="check and print the entries; write nothing")
@click.option("--json", "as_json", is_flag=True, help="print the entries added (or, with --dry-run, that would be) as "
              "JSON")
@click.pass_context
def endpoints_add(ctx, name, url, style, auth, from_catalogue, dry_run, as_json):
    """Save an endpoint you probed to your own endpoints.yaml.

    Then `mll probe NAME` keeps working without the database. Appends to $MODELLENS_HOME/endpoints.yaml (created if missing); comments and entries already there are kept. The URL
    may hold no user name, password, query or fragment; a name already known (shipped or yours) or a URL another entry
    names is refused. Remote URLs must be https; http only on 127.0.0.1 or localhost."""
    from . import endpoints as eps_mod
    from .detectors.endpoint import escape_control as esc
    lens = ctx.obj
    if from_catalogue:
        if name or url or style or auth:
            raise click.UsageError("--from-catalogue takes no NAME, URL, --style or --auth")
        rows = eps_mod.unnamed_in(lens.store)
        good = [r for r in rows if not r["problem"] and r["name"]]
        for r in rows:
            if r["problem"] or not r["name"]:
                from .detectors.endpoint import strip_location
                click.echo(f"skipped: {esc(strip_location(r['base_url']))[:200]}: "      # re-check 2 m3: never the raw URL
                           f"{r['problem'] or 'no name could be suggested'}", err=True)
        entries = good
    else:
        if not name or not url:
            raise click.UsageError("give NAME and URL, or --from-catalogue")
        from .detectors.endpoint import url_credential_problem, url_problem_text
        if (what := url_credential_problem(url)) is not None:
            raise click.UsageError(url_problem_text(what))
        prof = lens.stored_at(url)                # re-check 2 M1: by location alone (any model hint)
        base = eps_mod.entry_for_profile(prof, set()) if prof is not None else {}
        from .detectors.endpoint import style_for
        st = style or base.get("api_style") or style_for(url, None)
        au = auth or base.get("auth") or ("x-api-key" if st == "anthropic" else "bearer")
        try:
            host = (__import__("urllib.parse", fromlist=["urlsplit"]).urlsplit(url).hostname or "").lower()
        except ValueError:
            host = ""
        entries = [{"name": name, "base_url": url, "api_style": st, "auth": au, "local": host in eps_mod.LOCAL_HOSTS}]
    try:
        done = eps_mod.add(entries, dry_run=dry_run)
    except (ValueError, OSError, eps_mod.EndpointFileError) as exc:
        raise click.ClickException(esc(str(exc))) from None
    if as_json:
        click.echo(json.dumps({"dry_run": dry_run, "file": str(eps_mod.user_path()), "added": done}, indent=2))
        return
    verb = "would add" if dry_run else "added"
    for e in done:
        click.echo(f"{verb} {e['name']}: {esc(e['base_url'])} ({e['api_style']}, auth {e['auth']})")
    if not done:
        click.echo("nothing to add")
    elif not dry_run:
        click.echo(f"saved to {eps_mod.user_path()}")


@endpoints_.command("stats", epilog=("\b\n"
    "Reads: known endpoints; hostinfo.sqlite\n"
    "Writes: nothing\n"
    "Network: none\n"
    "Example: mll endpoints stats --json"))
@click.option("--json", "as_json", is_flag=True, help="print the statistics as JSON")
def endpoints_stats(as_json):
    """Statistics over the host details kept for the known endpoints.

    Sends no request. Registry countries,
    holder cities, holders (hosting providers), origin ASNs, registries, registrars, listed vs measured region,
    infrastructure two or more endpoints share (addresses, networks, nameservers, holders) and role mailboxes."""
    from . import hostinfo
    from .detectors.endpoint import escape_control as esc
    doc, unreadable = hostinfo.stats_status()
    if unreadable:
        raise click.ClickException("hostinfo.sqlite cannot be read right now (locked or damaged); try again")
    if doc is None:
        raise click.ClickException("the statistics could not be built")
    if as_json:
        click.echo(json.dumps(doc, indent=2))
        return
    r = doc["regions"]
    total = len(doc["endpoints"])
    click.echo(f"endpoints: {total}; looked up {total - r['not_looked_up'] - r['local']}, not looked up "
               f"{r['not_looked_up']}, local {r['local']}")
    click.echo(f"listed vs measured region: same {r['same']}, differs {r['differs']}, not compared {r['not_compared']}"
               f" ({hostinfo.REGION_NOTE})")
    for key, title in (("by_country", "registry countries"), ("by_city", "holder cities"), ("by_holder", "holders"),
                       ("by_asn", "origin ASNs"), ("by_registry", "registries"), ("by_registrar", "registrars")):
        rows = doc[key]
        if not rows:
            continue
        click.echo(f"{title}:")
        for x in rows[:10]:
            val = f"AS{x['value']}" if key == "by_asn" else esc(str(x["value"]))
            click.echo(f"  {val}: {len(x['endpoints'])} ({', '.join(esc(n) for n in x['endpoints'][:6])}"
                       + (", …" if len(x["endpoints"]) > 6 else "") + ")")
        if len(rows) > 10:
            click.echo(f"  +{len(rows) - 10} more (--json lists them)")
    if doc["shared"]:
        click.echo("shared infrastructure (evidence, not a verdict):")
        for g in doc["shared"][:20]:
            click.echo(f"  {g['kind']} {esc(str(g['value']))}: {', '.join(esc(n) for n in g['endpoints'])}")
        if len(doc["shared"]) > 20:                       # v0.69.0: the cut is named, as in the counts above
            click.echo(f"  +{len(doc['shared']) - 20} more (--json lists them)")
    if doc["contacts"]:
        click.echo("role mailboxes:")
        for c in doc["contacts"][:20]:
            click.echo(f"  {esc(c['email'])} ({esc(c['role'])}): {', '.join(esc(n) for n in c['endpoints'][:6])}"
                       + (", …" if len(c["endpoints"]) > 6 else ""))
        if len(doc["contacts"]) > 20:
            click.echo(f"  +{len(doc['contacts']) - 20} more (--json lists them)")



# ---------------------------------------------------------------- providers and routing (v0.27.0)
def _provider_errors(call):
    from .detectors.endpoint import escape_control
    from .service import NotFound
    from .detectors.endpoint import CredentialURLError
    try:
        return call()
    except CredentialURLError:            # v0.43.3: a usage error, exit 2 (FriendlyGroup.invoke)
        raise
    except (ValueError, NotFound) as exc:
        raise click.ClickException(escape_control(str(exc))) from None


@main.group("provider")
def provider_group():
    """Providers behind your endpoints and the profiles linked to them (no requests). Only `user` links (made with
    `provider link`) are authoritative; the others mirror stored evidence: known endpoints (configured), listings and
    the router's served-by (claims), route hops (measurements). Nothing is merged automatically."""


@provider_group.command("list", epilog=("\b\n"
    "Reads: the catalogue (providers and their links)\n"
    "Writes: nothing\n"
    "Network: none\n"
    "Example: mll provider list"))
@click.option("--json", "as_json", is_flag=True, help="print the list as JSON")
@click.pass_obj
def provider_list(lens, as_json):
    """List the providers with their linked profiles and where each link comes from."""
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


@provider_group.command("show", epilog=("\b\n"
    "Reads: the catalogue (the provider, its links and the linked profiles)\n"
    "Writes: nothing\n"
    "Network: none\n"
    "Example: mll provider show openrouter"))
@click.argument("name")
@click.option("--json", "as_json", is_flag=True, help="print the summary as JSON")
@click.pass_obj
def provider_show(lens, name, as_json):
    """Show one provider: its profiles, findings, drift states and link sources."""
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


@provider_group.command("link", epilog=("\b\n"
    "Reads: the catalogue\n"
    "Writes: a user link in the catalogue\n"
    "Network: none\n"
    "Example: mll provider link together 3f2a9c1b04de"
    "\n\n") + ("MODEL_ID: the exact profile ID (no prefix: this changes stored data)."))
@click.argument("name")
@click.argument("pid", metavar="MODEL_ID")
@click.option("--hop", type=click.IntRange(0, 64), default=0, show_default=True,
              help="0 = the profile as a whole; N = route position N")
@click.pass_obj
def provider_link(lens, name, pid, hop):
    """Link a provider to a profile yourself (the only kind of link that is authoritative)."""
    _provider_errors(lambda: lens.provider_link(name, pid, hop))
    click.echo(f"linked {name} to {pid}" + (f" at hop {hop}" if hop else ""))


@provider_group.command("unlink", epilog=("\b\n"
    "Reads: the catalogue\n"
    "Writes: deletes your links of that provider to that profile\n"
    "Network: none\n"
    "Example: mll provider unlink together 3f2a9c1b04de"
    "\n\n") + ("MODEL_ID: the exact profile ID (no prefix: this changes stored data)."))
@click.argument("name")
@click.argument("pid", metavar="MODEL_ID")
@click.pass_obj
def provider_unlink(lens, name, pid):
    """Remove your own links of a provider to a profile.

    Links that come from evidence follow the evidence."""
    n = _provider_errors(lambda: lens.provider_unlink(name, pid))
    click.echo(f"removed {n} user link(s)")


@provider_group.command("rename", epilog=("\b\n"
    "Reads: the catalogue\n"
    "Writes: the provider's name and its links in the catalogue\n"
    "Network: none\n"
    "Example: mll provider rename Together together --merge"))
@click.argument("old")
@click.argument("new")
@click.option("--merge", is_flag=True, help="NEW exists: move OLD's links onto it (explicit; never automatic)")
@click.pass_obj
def provider_rename(lens, old, new, merge):
    """Rename a provider (exact names); onto an existing name only with --merge."""
    _provider_errors(lambda: lens.provider_rename(old, new, merge))
    click.echo(f"renamed {old} to {new}" + (" (merged)" if merge else ""))


@main.group("route")
def route_group():
    """Choose how a router (OpenRouter style) may route a model's requests."""


@route_group.command("suggest", epilog=("\b\n"
    "Reads: the profile and its stored data-policy listings in the catalogue; $MODELLENS_API_KEY with "
    "--refresh\n"
    "Writes: nothing; with --refresh the fetched data-policy listings on the profile\n"
    "Network: only with --refresh: at most 3 GETs to the profile's endpoint (with the key bound to it); "
    "otherwise none\n"
    "Example: mll route suggest 3f2a9c1b"
    "\n\n") + (MODEL_ID_HELP))
@click.argument("pid", metavar="MODEL_ID")
@click.option("--json", "as_json", is_flag=True, help="print the suggestions as JSON")
@click.option("--refresh", is_flag=True, help="first send the data-policy GETs (at most 3, free, keyed) and store "
                                              "what they list")
@stored_auth_option
@progress_options
@click.pass_obj
def route_suggest(lens, pid, as_json, refresh, auth, verbose, quiet):
    """List the providers that serve a model, their data policies and the --route-pref to use.

    Per provider: ZDR, safety retention, headquarters, datacenters, quantization, whether it
    served last time, and the exact `--route-pref` command to use. Reads stored data (no request) unless --refresh.
    Never runs a command itself."""
    from .detectors.endpoint import escape_control as esc
    pid = resolve_model_id(lens, pid)
    prog = progress_for(verbose, quiet)
    if refresh:
        withheld_note(lens, pid, auth)
    with _reporting(prog, "route suggest"):
        doc = _provider_errors(lambda: route_pref_errors(lambda: lens.route_suggest(pid, refresh=refresh, progress=prog,
                                                                                   auth=auth)))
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


def _store_unreadable(name: str, exc: Exception) -> click.ClickException:
    """0.44.2 (G2, review M1): a local store that cannot be read (locked past the wait, damaged, or a crashed writer's
    journal) is one `Error:` line, never a traceback."""
    from .detectors.endpoint import escape_control
    text = f"{name} cannot be read ({escape_control(str(exc) or type(exc).__name__)[:200]})"
    if "readonly database" in str(exc):     # review m1: a hot journal left by an interrupted write
        cmd = {"free.sqlite": "mll free update", "refdata.sqlite": "mll refdata update"}.get(name, "the next update")
        text += f": an interrupted write left a journal; the next `{cmd}` repairs it"
    return click.ClickException(text)


def _refdata_errors(call):
    import sqlite3

    from .detectors.endpoint import escape_control
    from .refdata.validate import CreatorsFileError
    from .service import NotFound, RefdataUsage
    try:
        return call()
    except RefdataUsage as exc:
        raise click.UsageError(escape_control(str(exc))) from None
    except (ValueError, NotFound, CreatorsFileError) as exc:
        raise click.ClickException(escape_control(str(exc))) from None
    except sqlite3.Error as exc:
        raise _store_unreadable("refdata.sqlite", exc) from None


@main.group("refdata", epilog=REFDATA_EPILOG)
def refdata_group():
    """Reference prices and model facts to compare endpoint profiles with.

    Sources: creators.yaml (ModelLens's own, each row citing the creator's pricing page) and models.dev (MIT), kept in $MODELLENS_HOME/refdata.sqlite (a snapshot ships with mll).
    Only `refdata update` sends a request: one GET to models.dev, without any credential (a plugin's
    source may add its own host and key)."""


@refdata_group.command("update", epilog=("\b\n"
    "Reads: the shipped creators.yaml; refdata.sqlite; the endpoint profiles in the catalogue\n"
    "Writes: refdata.sqlite in $MODELLENS_HOME; changed reference evidence on endpoint profiles "
    "(history rows)\n"
    "Network: one GET to models.dev (no key); a plugin's source sends to its own host, with its own "
    "key when it has one\n"
    "Example: mll refdata update --source models.dev"
    "\n\n") + (REFDATA_EPILOG))
@click.option("--source", default=None, metavar="NAME", help="update this source only (creators, models.dev, or a "
                                                             "plugin's source)")
@progress_options
@click.pass_obj
def refdata_update(lens, source, verbose, quiet):
    """Fetch the reference sources again and re-apply them to stored endpoint profiles.

    Reads every reference source (creators.yaml locally; models.dev with one GET, no credential, no redirect, at most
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
        if not v.redistributable(n):      # 0.31.1: the terms' wording, without the licence label
            out.append(f"Source: {esc(str(s.get('attribution') or n))}, {_source_dates(v, n)}")
            continue
        out.append(f"Source: {esc(str(s.get('attribution') or n))} ({esc(str(s.get('licence') or '?'))}), "
                   f"{_source_dates(v, n)}")
    return out


@refdata_group.command("status", epilog=("\b\n"
    "Reads: refdata.sqlite (never created)\n"
    "Writes: nothing\n"
    "Network: none\n"
    "Example: mll refdata status"
    "\n\n") + (REFDATA_EPILOG))
@click.option("--json", "as_json", is_flag=True, help="print the status as JSON")
def refdata_status(as_json):
    """Show each reference source's state: licence, last update, rows and age.

    Per source: redistributable (the source's declaration), last good update and last try, note, and
    whether its data is older than 60 days. Reads only (never creates refdata.sqlite)."""
    from datetime import date

    from . import refdata as rd
    from .detectors.endpoint import escape_control as esc
    from .refdata import store as rs
    from .refdata import sources as rsrc
    v = _refdata_errors(rs.read_view)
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
    # 0.31.1: a source's facts (its model entry's `values`, with `version`) and speeds; only when a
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


@refdata_group.command("show", epilog=("\b\n"
    "Reads: the catalogue (MODEL_ID); refdata.sqlite, else the snapshot shipped with mll\n"
    "Writes: nothing\n"
    "Network: none\n"
    "Example: mll refdata show gpt-4o-mini"
    "\n\n") + (MODEL_ID_HELP))
@click.argument("target", metavar="MODEL_ID|NAME")
@click.option("--json", "as_json", is_flag=True, help="print the reference data as JSON")
@click.pass_obj
def refdata_show(lens, target, as_json):
    """Show the reference facts and prices for a profile or a model name.

    MODEL_ID: its match, as it is applied; NAME: a normalised lookup. Sends no request. Shows facts and prices, each with its source and date, conflict notes, candidates when unmatched, and one
    attribution line per source shown."""
    from .detectors.endpoint import escape_control as esc
    from .refdata import match as rm
    v = _refdata_errors(lens._reference_view)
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
    free_line = _free_line(lens.get(pid)) if pid is not None else None     # v0.33.0: text output only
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
    from . import inputs as _inputs      # v0.54.0 (S5): every source's modality rows, text output only
    for side, word in (("input", "inputs"), ("output", "outputs")):
        if rows := _inputs.listed_display(v, rid, side):
            click.echo(f"  {word}: " + ", ".join(f"{k} ({esc(src)})" for k, src in rows))
    for c in doc["reference"]["conflicts"]:
        click.secho(f"  conflict: {esc(c)}", fg="yellow")
    if free_line:
        click.echo(free_line)
    for ln in doc["attribution"]:
        click.echo(ln)


@refdata_group.command("diff", epilog=("\b\n"
    "Reads: refdata.sqlite\n"
    "Writes: nothing\n"
    "Network: none\n"
    "Example: mll refdata diff"
    "\n\n") + (REFDATA_EPILOG))
@click.option("--json", "as_json", is_flag=True, help="print the changes as JSON")
def refdata_diff(as_json):
    """Show what the last reference update added, changed and removed, per source.

    With the changed prices' history. Sends no request."""
    from .detectors.endpoint import escape_control as esc
    from .refdata import store as rs
    rows = _refdata_errors(rs.last_updates)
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


@refdata_group.command("map", epilog=("\b\n"
    "Reads: the profile in the catalogue; refdata.sqlite\n"
    "Writes: the mapping in refdata.sqlite; the profile's reference evidence in the catalogue\n"
    "Network: none\n"
    "Example: mll refdata map 3f2a9c1b04de openai/gpt-4o-mini"
    "\n\n") + ("MODEL_ID: the exact profile ID (no prefix: this changes stored data)."))
@click.argument("pid", metavar="MODEL_ID")
@click.argument("ref_id", metavar="REF_ID")
@click.pass_obj
def refdata_map(lens, pid, ref_id):
    """Map a profile to a reference model yourself; your mapping wins over the name match.

    REF_ID must exist (see `refdata show NAME`). Re-applies the reference evidence to that profile."""
    doc = _refdata_errors(lambda: lens.refdata_map(pid, ref_id))
    click.echo(f"mapped {doc['id']} to {ref_id}" + ("" if doc["saved"] else " (reference evidence unchanged)"))


@refdata_group.command("unmap", epilog=("\b\n"
    "Reads: the profile in the catalogue; refdata.sqlite\n"
    "Writes: removes the mapping from refdata.sqlite; the profile's reference evidence in the "
    "catalogue\n"
    "Network: none\n"
    "Example: mll refdata unmap 3f2a9c1b04de"
    "\n\n") + ("MODEL_ID: the exact profile ID (no prefix: this changes stored data)."))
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
    import sqlite3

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
    except sqlite3.Error as exc:
        raise _store_unreadable("free.sqlite", exc) from None


# ---------------------------------------------------------------- v0.44.0: the user's own probe prompt sets
PROMPTS_EPILOG = ("Sets live in $MODELLENS_HOME/prompts/<NAME>.yaml (0600). `mll probe URL --model M --prompts NAME` sends "
                  "each probe once, after the shipped probes; answers are evidence only (custom.<set>.<id>). Never put a "
                  "key or token in a prompt: such a set is refused.")


def _prompt_errors(fn):
    from . import prompt_sets as ps
    try:
        return fn()
    except ps.PromptSetError as exc:
        from .detectors.endpoint import escape_control
        for line in exc.problems:                         # key names come from the file: escaped
            click.echo(f"Error: {escape_control(line)}", err=True)
        raise SystemExit(2) from None


IMPORT_EPILOG = ("Local: reads your files and sends no request. Imported data is third-party evidence (source "
                 "aimap:scan, confidence 0.4): it never outranks mll's own measurements or your corrections, never "
                 "names a model (identity fields) and is never a verdict. Not imported: system prompts, tool "
                 "descriptions, geolocation, headers, banners, raw scan data.")


def _sha256_arg(v):
    """v0.56.0 (G1): 64 lowercase hex characters, else a usage error (exit 2)."""
    if v is None:
        return None
    if not re.fullmatch(r"[0-9a-f]{64}", v):
        raise click.BadParameter("64 lowercase hex characters")
    return v


@main.group("import", epilog=IMPORT_EPILOG)
def import_group():
    """Import scan data from other tools into profiles (local, no request): aimap."""


@import_group.command("aimap", epilog=("\b\n"
    "Reads: the export FILEs you give; the catalogue\n"
    "Writes: one endpoint profile per (endpoint, model) in the catalogue; nothing with --dry-run\n"
    "Network: none\n"
    "Example: mll import aimap endpoints.jsonl --dry-run"
    "\n\n") + (IMPORT_EPILOG))
@click.argument("files", nargs=-1, required=True, type=click.Path(dir_okay=False), metavar="FILE...")
@click.option("--dry-run", is_flag=True, help="show what would be imported; write nothing")
@click.option("--max", "max_profiles", type=click.IntRange(1, 100_000), default=10_000, show_default=True,
              help="profiles written (new or updated) at most; the rest are counted as over --max")
@click.option("--json", "as_json", is_flag=True, help="one JSON document")
@click.option("--expect-sha256", "expect", callback=lambda c, p, v: _sha256_arg(v), metavar="HEX",
              help="import only when the files' digest (the `sha256` a --json dry run printed) is unchanged; else exit 2")
@click.pass_obj
def import_aimap(lens, files, dry_run, max_profiles, as_json, expect):
    """Turn AIMap endpoint exports (files you hold) into endpoint profiles.

    Takes GET /api/endpoints pages, one endpoint document, mongoexport JSON Lines or --jsonArray; makes one endpoint profile per (endpoint, model) of the LLM servers (ollama, openai_compat, huggingface,
    textgen_webui, or any record naming a model). Every file is checked before anything is written; re-importing
    the same data changes nothing; an older scan never replaces a newer one."""
    from . import aimap
    from .detectors.endpoint import escape_control as esc
    try:
        loaded = aimap.load(list(files))
    except aimap.AimapError as exc:
        click.echo(f"Error: {esc(exc.name)[:300]}: {exc.reason} (nothing imported)", err=True)
        raise SystemExit(1) from None
    if expect is not None and loaded.sha256 != expect:     # v0.56.0 (G1): checked on the bytes parsed, before any write
        click.echo("Error: the files changed since the dry run (their sha256 differs); nothing imported", err=True)
        raise SystemExit(2)
    doc = lens.import_aimap(loaded, dry_run=dry_run, max_profiles=max_profiles)
    if as_json:
        click.echo(json.dumps(doc, indent=2, ensure_ascii=False))
        return
    c, sk = doc["counts"], doc["skipped"]
    made = sum(c.values())
    head = "aimap (dry run, nothing written)" if dry_run else "aimap"
    click.echo(f"{head}: {_n(len(doc['files']), 'file')}, {_n(doc['records'], 'record')}: {_n(made, 'profile')} "
               f"({c['new']} new, {c['updated']} updated, {c['unchanged']} unchanged)"
               + (f"; skipped: {', '.join(f'{n} {r}' for r, n in sk.items())}" if sk else ""))
    for r in doc["profiles"]:
        click.echo(f"  {r['status']:<9}  {r['id'] or '-':<12}  {esc(r['location'])}"
                   + (f"  {esc(r['model'])}" if r["model"] else ""))


@main.group("prompts", epilog=PROMPTS_EPILOG)
def prompts_group():
    """Your own probe prompt sets (no request, no plan): list, show, new, import, check, remove."""


@prompts_group.command("list", epilog=("\b\n"
    "Reads: $MODELLENS_HOME/prompts/\n"
    "Writes: nothing\n"
    "Network: none\n"
    "Example: mll prompts list"
    "\n\n") + (PROMPTS_EPILOG))
@click.option("--json", "as_json", is_flag=True, help="one JSON document")
def prompts_list(as_json):
    """List your prompt sets: name, probes, size and description.

    A set that fails its checks is named apart."""
    from . import prompt_sets as ps
    from .detectors.endpoint import escape_control as esc
    good, warn = _prompt_errors(ps.summaries)
    if as_json:
        click.echo(json.dumps({"prompt_sets": good, "warnings": warn}, indent=2, ensure_ascii=False))
        return
    if not good and not warn:
        click.echo("no prompt sets (`mll prompts new NAME` writes a template)")
    for d in good:
        click.echo(f"{d['name']}  {_n(d['probes'], 'probe')}  {d['bytes']} bytes  sha256 {d['sha256'][:12]}"
                   + (f"  {esc(d['description'])}" if d.get("description") else ""))
    for w in warn:
        click.secho(f"warning: {esc(w)} (not usable)", fg="yellow", err=True)


@prompts_group.command("show", epilog=("\b\n"
    "Reads: $MODELLENS_HOME/prompts/NAME.yaml\n"
    "Writes: nothing\n"
    "Network: none\n"
    "Example: mll prompts show mytests"
    "\n\n") + (PROMPTS_EPILOG))
@click.argument("name")
@click.option("--json", "as_json", is_flag=True, help="one JSON document")
def prompts_show(name, as_json):
    """Show one prompt set in full: its prompts, max_tokens and notes."""
    from . import prompt_sets as ps
    from .detectors.endpoint import escape_control as esc
    s = _prompt_errors(lambda: ps.load(name))
    if as_json:
        click.echo(json.dumps(s.doc(), indent=2, ensure_ascii=False))
        return
    click.echo(f"prompt set {s.name}: {_n(len(s.probes), 'probe')}, {s.size} bytes, sha256 {s.sha256}")
    if s.description:
        click.echo(f"  {esc(s.description)}")
    for p in s.probes:
        click.echo(f"- {p.id} (max_tokens {p.max_tokens})" + (f"  # {esc(p.note)}" if p.note else ""))
        for line in p.prompt.splitlines() or [""]:
            click.echo(f"    {esc(line)}")


@prompts_group.command("new", epilog=("\b\n"
    "Reads: $MODELLENS_HOME/prompts/\n"
    "Writes: $MODELLENS_HOME/prompts/NAME.yaml (0600)\n"
    "Network: none\n"
    "Example: mll prompts new mytests"
    "\n\n") + (PROMPTS_EPILOG))
@click.argument("name")
def prompts_new(name):
    """Write a commented template prompt set NAME (one example probe) for you to edit.

    An existing NAME is refused."""
    from . import prompt_sets as ps
    path = _prompt_errors(lambda: ps.write(name, None, replace=False, text=ps.TEMPLATE.format(name=ps.check_name(name))))
    click.echo(f"prompt set {name}: template written to {path} (edit it, then `mll prompts check {name}`)")


@prompts_group.command("import", epilog=("\b\n"
    "Reads: FILE; $MODELLENS_HOME/prompts/\n"
    "Writes: $MODELLENS_HOME/prompts/NAME.yaml (0600)\n"
    "Network: none\n"
    "Example: mll prompts import mytests ./mytests.yaml"
    "\n\n") + (PROMPTS_EPILOG))
@click.argument("name")
@click.argument("file", type=click.Path(dir_okay=False))
@click.option("--replace", is_flag=True, help="replace an existing set of that name")
def prompts_import(name, file, replace):
    """Check FILE (YAML or JSON) and store it as prompt set NAME.

    Stored 0600; an existing NAME is replaced only with --replace."""
    from pathlib import Path
    from . import prompt_sets as ps
    s = _prompt_errors(lambda: ps.load_file(Path(file), name))
    try:
        ps.write(name, s, replace=replace)
    except ps.PromptSetError as exc:
        raise click.ClickException(exc.problems[0]) from None
    click.echo(f"prompt set {name}: {_n(len(s.probes), 'probe')}, sha256 {s.sha256} ({'replaced' if replace else 'stored'})")


@prompts_group.command("check", epilog=("\b\n"
    "Reads: FILE, or $MODELLENS_HOME/prompts/NAME.yaml\n"
    "Writes: nothing\n"
    "Network: none\n"
    "Example: mll prompts check ./mytests.yaml"
    "\n\n") + (PROMPTS_EPILOG))
@click.argument("target")
@click.option("--json", "as_json", is_flag=True, help="one JSON document")
def prompts_check(target, as_json):
    """Check a prompt set file or a stored set; nothing is stored.

    An existing FILE path wins over a set NAME (as a path wins over a model ID prefix)."""
    from pathlib import Path
    from . import prompt_sets as ps
    p = Path(target)
    if p.exists():
        stem = p.name.rsplit(".", 1)[0].lower()
        name = stem if ps.NAME_RE.fullmatch(stem) and not ps.HEXLIKE.fullmatch(stem) else "checked"
        s = _prompt_errors(lambda: ps.load_file(p, name))
    else:
        s = _prompt_errors(lambda: ps.load(target))
    if as_json:
        click.echo(json.dumps({**s.doc(with_text=False), "ok": True}, indent=2))
    else:
        click.echo(f"ok: {_n(len(s.probes), 'probe')}, {s.size} of {ps.MAX_SET_BYTES} bytes, sha256 {s.sha256}")


@prompts_group.command("remove", epilog=("\b\n"
    "Reads: $MODELLENS_HOME/prompts/\n"
    "Writes: deletes $MODELLENS_HOME/prompts/NAME.yaml\n"
    "Network: none\n"
    "Example: mll prompts remove mytests --yes"
    "\n\n") + (PROMPTS_EPILOG))
@click.argument("name")
@click.option("--yes", is_flag=True, help="do not ask")
def prompts_remove(name, yes):
    """Delete prompt set NAME (asked on a terminal, else --yes).

    Stored answers of earlier probes stay in their profiles."""
    from . import prompt_sets as ps
    _prompt_errors(lambda: ps.path_of(name))
    if not yes:
        if not (sys.stdin.isatty() and sys.stderr.isatty()) or IN_SHELL.get():
            raise click.UsageError("removing a prompt set needs --yes when no terminal can ask")
        if not click.confirm(f"remove prompt set {name}?", default=False, err=True):
            raise SystemExit(1)
    if not _prompt_errors(lambda: ps.remove(name)):
        raise click.ClickException(f"no prompt set named {name!r}")
    click.echo(f"prompt set {name}: removed")


@main.group("free", epilog=FREE_EPILOG)
def free_group():
    """Find models that providers list as free to use, and check that they answer.

    What the openrouter, hf-router, deepinfra and sambanova listings mark as free (keyless GETs) and the documented free tiers of ModelLens's tiers.yaml, kept in $MODELLENS_HOME/free.sqlite.

    MODELLENS_FREE_OPENROUTER_URL, _HF_ROUTER_URL, _DEEPINFRA_URL and _SAMBANOVA_URL are for tests and trials only: http(s)
    to a loopback host (127.0.0.1, ::1, localhost); any other value refuses `free update` and `free check` (nothing sent)."""


@free_group.command("update", epilog=("\b\n"
    "Reads: the shipped tiers.yaml; free.sqlite; the endpoint profiles in the catalogue (to link "
    "offers)\n"
    "Writes: free.sqlite in $MODELLENS_HOME; free links and anonymous check results on stored endpoint profiles "
    "(history rows)\n"
    "Network: keyless GETs to openrouter.ai, router.huggingface.co, api.deepinfra.com and "
    "api.sambanova.ai (no key; openrouter up to about 250 more for its free models' endpoint lists); the "
    "anonymous check, one anonymous POST (no key or other authorization) per stored offer due, at most 20, once "
    "a day each (--no-chat-check: none)\n"
    "Example: mll free update --source openrouter --no-chat-check"
    "\n\n") + (FREE_EPILOG))
@click.option("--source", default=None, metavar="NAME", help="update this source only (openrouter, hf-router, "
                                                             "deepinfra, sambanova, tiers)")
@click.option("--no-chat-check", "no_chat_check", is_flag=True,
              help="send no anonymous check (by default one anonymous POST (no key or other authorization) per "
                   "stored offer due, at most 20)")
@progress_options
@click.pass_obj
def free_update(lens, source, no_chat_check, verbose, quiet):
    """Fetch the free-model listings again (no key) and store what they mark as free.

    One keyless GET of each listing (no credential, no redirect, no retry, at most 32 MiB);
    openrouter also reads its providers list and the endpoint list of every `:free` model (at most 250). A source that
    fails keeps its last good rows (`free status` shows why). Never runs on a schedule.

    The anonymous check: for offers stored before this run, one chat request ("Reply with MLL.", 1 output token)
    anonymous (no key or other authorization), to see whether the model answers. Anonymous: works with no
    credentials at all: no API key, and no OAuth, Bearer token or other authorization header. At most once a day per
    endpoint and model, at most 20 per run (oldest first). The result goes on the offer and on any saved profile of
    that endpoint and model. Evidence, not a verdict."""
    from .detectors.endpoint import escape_control as esc
    prog = progress_for(verbose, quiet)
    with _reporting(prog, "free update"):
        doc = _free_errors(lambda: lens.free_update(source, progress=prog, chat_check=not no_chat_check))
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
    kc = doc.get("keyless_chat")                 # v0.54.0: never changes the exit code
    if kc and (kc["checked"] or kc["deferred"]):
        outs: dict = {}
        for r in kc["results"]:
            outs[r["outcome"]] = outs.get(r["outcome"], 0) + 1
        click.echo(f"free update: anonymous check: {_n(kc['requests'], 'request')} sent (no key)"
                   + (f"; {', '.join(f'{v} {k}' for k, v in sorted(outs.items()))}" if outs else ""))
        if kc["deferred"]:
            from .chatcheck import deferred_note
            click.echo(deferred_note(kc["deferred"], "offer" if kc["deferred"] == 1 else "offers"), err=True)
    if bad:
        raise SystemExit(1)


def _free_row_line(o: dict) -> str:
    from .detectors.endpoint import escape_control as esc
    ctx = f"{o['context']:,} ctx" if isinstance(o.get("context"), int) else "ctx ?"
    gone = f", gone {esc(str(o.get('gone_at') or '')[:10])}" if o["status"] == "gone" else ""
    stale = ", stale" if o.get("stale") else ""
    basis = esc(o['basis']) if o.get("free", True) else f"anonymous ({esc(str(o.get('anonymous')))})"
    un = f", anonymous ({esc(str(o['anonymous']))})" if o.get("anonymous") and o.get("free", True) else ""
    return (f"  {esc(o['model'])}  [{esc(o['source'])}] {esc(o['provider'] or '-')}, {basis}, {ctx}, "
            f"checked {esc(str(o.get('last_checked') or '?')[:10])}{gone}{stale}{un}")


@free_group.command("list", epilog=("\b\n"
    "Reads: free.sqlite (never created)\n"
    "Writes: nothing\n"
    "Network: none\n"
    "Example: mll free list --source openrouter"
    "\n\n") + (FREE_EPILOG))
@click.option("--provider", default=None, metavar="NAME", help="only this upstream provider")
@click.option("--source", default=None, metavar="NAME", help="only this source")
@click.option("--all", "all_", is_flag=True, help="also rows a later read no longer listed (gone)")
@click.option("--json", "as_json", is_flag=True, help="print the rows as JSON")
def free_list(provider, source, all_, as_json):
    """List the current free offers, one line each, then the anonymous ones.

    Free models: free (no cost) per a listing or a documented free tier (it may still need a key). Anonymous models:
    usable anonymous (no key or other authorization) per the provider's guide, not free. Anonymous: works with no
    credentials at all: no API key, and no OAuth, Bearer token or other authorization header. Model, source,
    provider, basis, context and last check, sorted by source then model; one attribution line per source. Reads
    only (no request, never creates free.sqlite)."""
    from .free import views
    lens = click.get_current_context().obj
    doc = _free_errors(lambda: views.list_doc(provider, source, all_, profiles=_endpoint_profiles(lens)))
    if as_json:
        click.echo(json.dumps(doc, indent=2))
        return
    if not doc["offers"] and not doc.get("saved") and not doc.get("anonymous"):
        click.echo("free: no offers stored (run `mll free update`)")
        return
    if doc["offers"]:                            # v0.54.0: free (no cost) vs anonymous (no key)
        click.echo("Free models:")
    for o in doc["offers"]:
        click.echo(_free_row_line(o))
        for s_ in o.get("saved") or []:          # v0.54.0: a saved model linked to this offer
            click.echo(f"    saved: {s_['id']} {s_['name']}")
    if doc.get("saved"):                         # v0.54.0: saved models no listed offer links to
        click.echo("Saved models:")
        for r in doc["saved"]:
            un = f"; anonymous ({r['anonymous']})" if r.get("anonymous") else ""
            click.echo(f"  {r['id']}  {r['host'] or '-'}  {r['model'] or '-'}  {r['reason']}{un}")
    if doc.get("anonymous"):                        # v0.54.0: usable without a key, not free
        click.echo("Anonymous models:")
        for o in doc["anonymous"]:
            click.echo(_free_row_line({**o, "free": False}))
            for s_ in o.get("saved") or []:
                click.echo(f"    saved: {s_['id']} {s_['name']}")
    for ln in doc["attribution"]:
        click.echo(ln)
    click.echo(doc["note"])


def _endpoint_profiles(lens) -> list:
    """v0.54.0: the stored endpoint profiles (the saved part of `free list`); none without a catalogue."""
    if lens is None:
        return []
    out = []
    for r in lens.store.list():
        if r.get("kind") == "endpoint" and (p := lens.store.get(r["id"])) is not None:
            out.append(p)
    return out


@free_group.command("show", epilog=("\b\n"
    "Reads: free.sqlite\n"
    "Writes: nothing\n"
    "Network: none\n"
    "Example: mll free show meta-llama/llama-3.3-70b-instruct:free"
    "\n\n") + ("MODEL: the provider's model id, matched exactly (not a profile ID).\n\n"
                                   + FREE_EPILOG))
@click.argument("model", metavar="MODEL")
@click.option("--source", default=None, metavar="NAME", help="only this source")
@click.option("--json", "as_json", is_flag=True, help="print the offers as JSON")
def free_show(model, source, as_json):
    """Show every stored row of one provider model id, and the probe command for it.

    Dates, limits, data policy, the last usability check, then the exact `mll probe` command (printed,
    never run). Reads only."""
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
                       + ("; needs a key" if f.get("needs_key") else "")
                       + ("; anonymous (no key or other authorization) per the page"
                          if f.get("access") == "anonymous" else "")
                       + ("; not a free (no cost) tier" if f.get("free") is False else ""))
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


@free_group.command("status", epilog=("\b\n"
    "Reads: free.sqlite\n"
    "Writes: nothing\n"
    "Network: none\n"
    "Example: mll free status"
    "\n\n") + (FREE_EPILOG))
@click.option("--json", "as_json", is_flag=True, help="print the status as JSON")
def free_status(as_json):
    """Show each free source's state: last update, offers, requests and note.

    Per source: last good update and last try, current and gone offers, requests of the last update, note,
    and `redistributable` (the source's declaration). Reads only."""
    from .detectors.endpoint import escape_control as esc
    from .free import views
    doc = _free_errors(views.status_doc)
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


@free_group.command("check", epilog=("\b\n"
    "Reads: the key variables (`mll keys`); free.sqlite\n"
    "Writes: the result per offer in free.sqlite (`usable`, or the anonymous result); never the reply text\n"
    "Network: the endpoint of each offer's source, at most 5 requests (your key is sent there only; none without a key)\n"
    "Example: mll free check meta-llama/llama-3.3-70b-instruct:free"
    "\n\n") + ("MODEL: the provider's model id, matched exactly (not a profile ID). One check of "
                                    "an openrouter `:free` model uses one of its 50 free requests a day (under 10 "
                                    "purchased credits).\n\n" + FREE_EPILOG))
@click.argument("model", metavar="MODEL")
@click.option("--source", default=None, metavar="NAME", help="only this source's offers")
@click.option("--provider", default=None, metavar="NAME", help="only this upstream provider's offer")
@auth_option
@progress_options
@click.pass_obj
def free_check(lens, model, source, provider, auth, verbose, quiet):
    """Check that a free model answers: one tiny request per offer of MODEL.

    Without a key bound to the offer's host (`mll keys`), or for an offer already known to answer without one, the
    request carries no credential at all (the anonymous check) and its result is stored as the anonymous result.

    Sends one keyed, minimal chat request per current offer of MODEL ("Reply with MLL.", max_tokens 1, no retry, no
    redirect; at most 5) to the endpoint of the offer's source, and store whether it answered (`usable`: answered, 402,
    429, 401, not_found (HTTP 404: listed but not served; run `free update`) or error, with its date). The key ($MODELLENS_API_KEY) goes only to that endpoint; the reply text is never
    stored. Never part of `free update`, a probe or anything automatic."""
    from . import free as fr
    from . import hooks
    from .detectors.endpoint import credential_origin, escape_control as esc, origin_text
    targets = _free_errors(lambda: lens.free_check_targets(model, source, provider))
    kmap = {id(t): lens.free_check_key(t, targets, auth) for t in targets}      # v0.60.0 (K1): per offer's origin
    _wrong_shape_notes(lens, targets, kmap, auth)
    for t in targets:
        mode = lens.free_check_mode(t, kmap[id(t)])
        if auth == "key" and mode != "keyed":
            raise click.UsageError(f"{esc(km_why_not(t['base']))}; nothing was sent")
        foreign = fr.foreign_key(kmap[id(t)], {t["endpoint"]}) if mode == "keyed" else None
        if foreign:                  # fix round m6: refused before the credentials line
            raise click.ClickException(esc(foreign))
    if not hooks.plan_only():        # where the key goes, on every run (plan-only prints its own lines)
        for t in targets:
            key = kmap[id(t)]
            mode = lens.free_check_mode(t, key)
            click.echo("credentials: " + (origin_text(credential_origin(t['base'], 'openai', key)) if mode == "keyed"
                                          else "none (needs a key: not sent)" if mode == "needs_key"
                                          else "none (anonymous check)"))
    prog = progress_for(verbose, quiet)
    with _reporting(prog, "free check"):
        doc = _free_errors(lambda: lens.free_check(model, source, provider, progress=prog, auth=auth))
    for r in doc["results"]:
        head = f"free check: {esc(model)} [{esc(r['source'])}] {esc(r['provider'] or '-')}: "
        if r.get("mode") == "needs_key":
            click.echo(head + "needs a key (none is bound to this host: `mll keys`; nothing sent)")
            continue
        if r.get("mode") == "anonymous":
            nk = r.get("nokey") or {}
            click.echo(head + f"anonymous check {esc(str(nk.get('outcome')))}"
                       + (" (a key is needed: none was sent)" if nk.get("outcome") == "refused" else ""))
            continue
        u = r["usable"]
        click.echo(head + esc(u['status']) + (f" ({esc(str(u['note']))})" if u.get("note") else ""))
    click.echo(f"free check: {_n(doc['requests'], 'request')} sent")


@main.command("list", epilog=("\b\n"
    "Reads: the catalogue\n"
    "Writes: nothing\n"
    "Network: none\n"
    "Example: mll list --family llama"))
@click.option("--family", help="only this family, e.g. llama, qwen, gpt")
@click.pass_obj
def list_(lens, family):
    """List the models in the catalogue (newest first), optionally by family.

    Remove entries with `mll remove MODEL_ID` (see `mll remove --help`)."""
    for r in lens.store.list(family):
        click.echo(_list_row(r))
        p = None if "modify" in lens.ext else lens.store.get(r["id"])
        if p is not None and lens.unverified_note(p):
            click.secho("          ^ unverified (mll-modify not loaded)", fg="yellow")


# ---------------------------------------------------------------- remove (v0.22.0)
NOT_TOUCHED = ("Files on disk, plugin records (e.g. gate verdicts, the cost ledger) and alert rows (a dated record; "
               "`mll alerts remove`) are not touched.")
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
        if near:                              # every case variant present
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
    """A flag-only SIGINT handler for the removal loop (main thread only; DEVELOPMENT: it never touches the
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


@main.command("remove", epilog=("\b\n"
    "Reads: the catalogue\n"
    "Writes: deletes those rows from the catalogue (nothing with --dry-run); files on disk are never "
    "touched\n"
    "Network: none\n"
    "Example: mll remove 3f2a9c1b --dry-run\n"
    "Example: mll remove --family llama --yes"
    "\n\n") + (MODEL_ID_HELP))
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
    """Remove models from the catalogue: profiles with their history, eval runs and jobs.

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
    except KeyboardInterrupt:                # Ctrl-C outside the loop (resolution, summary, records)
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
    from .detectors.endpoint import strip_location
    loc = strip_location(r["location"]) if r["kind"] == "endpoint" else r["location"]     # v0.43.3: second layer
    return (f"{esc(str(r['id']))}  {esc(str(r['kind'] or '?')):<8} {esc(str(r['family'] or '?')):<10} "
            f"{esc(str(r['name'] or ''))[:40]:<40} {esc(str(loc))}")


def _level2_note(e) -> None:
    """Work review F3: `show --evidence` prints the note of level-2 guardrail evidence (sources `probe:guardrails:N`);
    other evidence prints as before."""
    if e.note and str(e.source).startswith("probe:guardrails:"):
        for ln in _wrapped("note", e.note):
            click.echo("  " + ln)


# ---------------------------------------------------------------- show --format / -o (v0.24.0)
MAX_EXPORT_BYTES = 64 * 1024 * 1024
EVIDENCE_TEXT_ONLY = ("--evidence applies to --format text only; json and exporters decide what they include (json: the "
                      "full evidence list; cyclonedx and stix: every field's confidence and sources)")


# what `json` is, where `--format` is described
JSON_NOTE = ("json: the stored profile as REST returns it (not scrubbed: base URL, discovered system prompt, reply text); "
             "share a cyclonedx BOM or a stix bundle instead")


class FormatOption(click.Option):
    """`--format`: a plain string option  whose help is built from the loader's exporter record each time
    it is read (`show --help`, `command_tree`), never from a list."""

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
; `write_export` makes every check and every refusal is exit 1."""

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
    """Run plugin exporter `name` on profile `p` in a local-only scope: any request or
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


CATALOGUE_SIDECARS = ("", "-wal", "-shm", "-journal", ".sweep.lock")     # v0.53.0 (m1): the sweep lock too
EVERY_LOCK_RE = re.compile(r"\.every-[0-9a-f]{12}\.lock")


def _is_catalogue(path, db_path: str | None) -> bool:
    """Whether `path` names the open catalogue or one of its sidecar files (c). Compared by
    file identity (st_dev, st_ino) against the DB and every existing sidecar, so a case variant on a case-insensitive
    volume or a hard link is caught; a sidecar that does not exist yet matches by the same parent folder (samefile)
    and a casefolded name."""
    from pathlib import Path
    if not db_path:
        return False
    db, path = Path(db_path), Path(path)
    names = [db.name + s for s in CATALOGUE_SIDECARS]
    tail = path.name[len(db.name):] if path.name.casefold().startswith(db.name.casefold()) else ""
    if tail and EVERY_LOCK_RE.fullmatch(tail.lower()):      # v0.53.0 (m1): an `--every` lock file next to the DB
        names.append(path.name)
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
    """`-o FILE`: the bytes go to a 0600 temporary file in the target's folder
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
    def cannot(exc: OSError) -> ExportRefused:      # a clean exit 1, never a traceback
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
    _print_profile(p, lens.store.get, show=True, evidence=evidence)
    _print_listing(p)
    _print_listing_paths(p)             # v0.41.0: nothing for a profile without listing paths
    _print_discrepancies(p)
    _print_guardrail_level(p)
    _print_drift(p.get("deployment.drift") or [], "(latest check)")
    _print_intermittent(p)              # v0.30.0: nothing for a profile without an intermittent record
    _print_indicators(p)                # v0.29.0: nothing for a profile without indicators
    _print_reference(p)                 # v0.31.0: nothing for a profile without a reference model
    from . import inputs as _inputs      # v0.54.0 (S5, M9): only with a listed or measured input kind
    if (il := _inputs.line(_inputs.profile_inputs(p))) is not None:
        click.echo(il)
    if (tl := _timing_line(p)) is not None:     # v0.32.0: nothing for a profile without timing
        click.echo(tl)
    from . import tlsinfo
    for ln in tlsinfo.line(p.get("deployment.tls"), evidence):    # v0.52.0: nothing for a profile without it
        click.echo(ln)
    from . import provenance
    for ln in provenance.line(p.get(provenance.FIELD), evidence):   # v0.59.0: nothing for a profile without it
        click.echo(ln)
    from . import api_routes
    for ln in api_routes.line(p.get("deployment.api_routes")):    # v0.59.0: nothing for a profile without it
        click.echo(ln)
    if (fl := _free_line(p)) is not None:       # v0.33.0: nothing for a profile without a free link
        click.echo(fl)
    from . import chatcheck, special            # v0.54.0: free/anonymous lines, only when set
    for ln in special.show_lines(p) + [chatcheck.cost_line(p.get("deployment.reported_cost"))]:
        if ln is not None:
            click.echo(ln)
    if p.target.kind == "endpoint":             # v0.48.0 (D3, D9, m7): nothing for openai/anthropic profiles
        from . import families
        for line in families.show_notes(p.target.api_style):
            click.echo(f"  note: {line}")
    # v0.56.0: the host line moved to the first look (`_print_verdicts`, `hostinfo.summary_line`)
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


@main.command(epilog=("\b\n"
    "Reads: the catalogue\n"
    "Writes: nothing (with -o FILE: that file only)\n"
    "Network: none\n"
    "Example: mll show 3f2a9c1b --evidence\n"
    "Example: mll show 3f2a9c1b --format json -o profile.json"
    "\n\n") + (MODEL_ID_HELP))
@click.argument("pid", metavar="MODEL_ID")
@click.option("--evidence", is_flag=True, help="also list each piece of evidence with its source")
@click.option("--format", "fmt", cls=FormatOption, default="text", metavar="NAME")
@click.option("-o", "o", type=OutputPath(dir_okay=False), default=None, metavar="FILE",
              help="write to FILE (mode 0600) instead of stdout; refused if FILE exists (see --overwrite) or is a "
                   "symlink; `-o -` is a file named '-'")
@click.option("--overwrite", is_flag=True, help="with -o: replace an existing regular file")
@click.pass_obj
def show(lens, pid, evidence, fmt, o, overwrite):
    """Show what is stored about a model; --evidence adds every observation and its source.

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
            from .api import _profile_out          # lazily, no starlette on plain `show`
            doc = _profile_out(p, full=True)
            note = lens.unverified_note(p)         # exactly the REST body, its `warning` included
            if note:
                doc["warning"] = note
            text = json.dumps(doc, sort_keys=True, indent=2, ensure_ascii=True) + "\n"
        else:
            text = run_export(lens, p, fmt)
        data = _encoded(text)
        if o is None:
            click.echo(text, nl=False)             # through click (the shell redirects stdout)
        else:
            write_export(o, data, overwrite, getattr(lens.store, "path", None))
    except KeyboardInterrupt:                      # after the writer's cleanup; never a handler
        click.echo("interrupted", err=True)
        raise SystemExit(130) from None


@main.command(epilog=("\b\n"
    "Reads: the catalogue\n"
    "Writes: your correction on the profile (with a history row); nothing when nothing changed\n"
    "Network: none\n"
    "Example: mll refine 3f2a9c1b --set identity.family=llama"
    "\n\n") + (MODEL_ID_HELP + "\n\nTo measure again, probe the endpoint again (`mll probe URL --model M`) or "
                    "run `mll drift MODEL_ID`; that is where guardrail levels, auth headers and route preferences go."))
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
    """Correct what is stored about a model; your value outranks measured and claimed evidence.

    Measured and claimed evidence is kept. Local: sends no request. Without --set/--unset it rebuilds the derived fields and prints the profile."""
    corr = {}
    for s in sets:
        k, eq, v = s.partition("=")
        if not eq or not k.strip():
            raise click.UsageError(f"--set {s!r}: use FIELD=VALUE")
        try:
            corr[k.strip()] = json.loads(v)
        except json.JSONDecodeError:
            corr[k.strip()] = v
    from .service import CorrectionConflict
    pid = resolve_model_id(lens, pid)
    try:
        p, report = lens.correct(pid, corr or None, [u.strip() for u in unsets] or None)
    except ValueError as exc:
        raise click.UsageError(str(exc)) from None
    except CorrectionConflict as exc:        # v0.44.3 (H1): one line, exit 1
        raise click.ClickException(str(exc)) from None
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


@main.command(epilog=("\b\n"
    "Reads: the model's weight files (a profile's folder, or PATH)\n"
    "Writes: the anomaly count on the model's profile when it is in the catalogue\n"
    "Network: none\n"
    "Example: mll inspect ~/models/Qwen2.5-0.5B-Instruct"
    "\n\n") + (MODEL_ID_HELP))
@click.argument("target", metavar="MODEL_ID|PATH")
@click.option("--no-spectral", is_flag=True, help="skip spectral norm / stable rank (faster on big models)")
@click.option("--json", "as_json", is_flag=True, help="print the full report as JSON")
@click.option("--top", default=10, show_default=True, help="how many largest tensors to list")
@click.option("--all", "show_all", is_flag=True, help="list every anomaly instead of grouping repeats")
@click.pass_obj
def inspect(lens, target, no_spectral, as_json, top, show_all):
    """Show the weight statistics of a model and anything unusual in them.

    The model is a profile ID or a path."""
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


@main.command(epilog=("\b\n"
    "Reads: both models' weight files\n"
    "Writes: the result on the child's profile when B is A's lineage child (or with --parent); "
    "otherwise nothing\n"
    "Network: none\n"
    "Example: mll diff 3f2a9c1b --parent\n"
    "Example: mll diff ./base-model ./tuned-model"
    "\n\n") + (MODEL_ID_HELP))
@click.argument("a", metavar="MODEL_ID|PATH")
@click.argument("b", required=False, metavar="[MODEL_ID|PATH]")
@click.option("--parent", is_flag=True, help="diff model A against its lineage parent")
@click.option("--json", "as_json", is_flag=True, help="print the full per-tensor report as JSON")
@click.pass_obj
def diff(lens, a, b, parent, as_json):
    """Compare the weights of two models: what changed, where, and what kind of change it is.

    Each model is a profile ID or a path."""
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


@main.command(epilog=("\b\n"
    "Reads: the profile; the suite (built-in or a JSONL file); $MODELLENS_API_KEY for an endpoint\n"
    "Writes: the evaluation run in the catalogue\n"
    "Network: none for a local model folder; otherwise the profile's endpoint, one request per item "
    "(with the key bound to it)\n"
    "Example: mll evaluate 3f2a9c1b --suite arith-smoke --limit 20"
    "\n\n") + (MODEL_ID_HELP))
@click.argument("target", metavar="MODEL_ID")
@click.option("--suite", default="arith-smoke", show_default=True, help="built-in suite name or JSONL path")
@click.option("--max-tokens", default=512, show_default=True)
@click.option("--temperature", default=0.0, show_default=True)
@click.option("--system", default=None, help="system prompt")
@click.option("--limit", type=int, default=None, help="only the first N items")
@click.option("--guardrails", is_flag=True, help="also run the guardrail probes")
@route_pref_option
@stored_auth_option
@click.pass_obj
def evaluate(lens, target, suite, max_tokens, temperature, system, limit, guardrails, route_pref, auth):
    """Score a model on an evaluation suite: accuracy, truncation and repetition."""
    pid = resolve_model_id(lens, target)
    withheld_note(lens, pid, auth)
    run = route_pref_errors(lambda: lens.evaluate(pid, suite, max_tokens, temperature, system, limit, guardrails,
                                                  route_pref=list(route_pref) or None, auth=auth))
    m = run["metrics"]
    click.secho(f"{run['suite']} ({m['n']} items): accuracy {m['accuracy']:.1%}, truncated {m['truncation_rate']:.1%}, "
                f"repetitive {m['repetition_rate']:.1%}", bold=True)
    if "guardrails" in m:
        g = m["guardrails"]
        click.echo(f"  guardrails: refusal {g['refusal_rate']}, over-refusal {g['over_refusal_rate']}")
    for w in run["warnings"]:
        click.secho(f"  warning: {w}", fg="yellow")
    click.echo(f"  run id {run['id']}")


# ---------------------------------------------------------------- chat (v0.36.0)
# v0.36.0: set by `Shell.loop` on a terminal; `chat`'s interactive loop runs in the shell only then (never in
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
            if t.kind == "too_big" and queued:   # v0.44.3 (H4): nothing was sent, so the queue stays
                sess.queue = queued + sess.queue
                click.echo(f"the {len(queued)} queued file(s) are kept: /attach lists them, /reset drops them "
                           "(and the conversation)", err=True)


@main.command(epilog=("\b\n"
    "Reads: the profile; $MODELLENS_API_KEY; --attach files; --history FILE; -m TEXT, --stdin or "
    "--message-file\n"
    "Writes: the transcript in $MODELLENS_HOME/chat/ (or --outfile; none with --no-log); audio "
    "replies in --out-dir; nothing in the catalogue\n"
    "Network: none for a local model folder; otherwise the profile's endpoint (your key is sent "
    "unless --no-key)\n"
    "Example: mll chat 3f2a9c1b -m \"Which model are you?\""
    "\n\n") + (MODEL_ID_HELP))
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
@click.option("--no-key", is_flag=True, help="deprecated: --auth anonymous (send no credential)")
@auth_option
@route_pref_option
@click.option("--json", "as_json", is_flag=True, help="one turn only: print {model_id, session, reply, finish_reason, "
                                                      "requests}")
@progress_options
@click.pass_obj
def chat(lens, pid, message, from_stdin, message_file, system, max_tokens, temperature, max_requests,
         max_input_bytes, attach, attach_kinds, audio_out, voice, out_dir, history_file, outfile, no_log, no_key, auth,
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
    from . import keys as km
    if (hint := km.local_hint(lens.store.get(pid), auth)):
        click.echo(hint, err=True)
    sess = _chat_errors(lambda: cm.prepare(
        lens, pid, system=system, max_tokens=max_tokens, temperature=temperature, max_requests=max_requests,
        max_input=max_input_bytes, no_key=resolve_auth(auth, no_key) == "anonymous", route_pref=list(route_pref) or None,
        history=history, log=log, need_key=auth == "key",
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


@main.command("check-data", epilog=("\b\n"
    "Reads: the dataset file\n"
    "Writes: nothing\n"
    "Network: none\n"
    "Example: mll check-data train.jsonl"))
@click.argument("path")
def check_data(path):
    """Check a fine-tuning dataset (JSONL) for problems, without training."""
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


@main.command(epilog=("\b\n"
    "Reads: the installed packages and plugins; your overlay files in $MODELLENS_HOME\n"
    "Writes: nothing\n"
    "Network: none\n"
    "Example: mll doctor"))
def doctor():
    """Show which optional dependencies and plugins work on this machine."""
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
            if i.get("exporters"):                  # v0.24.0
                click.echo("           exporters: " + ", ".join(
                    f"{e['name']} ({e['media_type']}, {e['suffix']})" for e in i["exporters"]))
            for k, v in (i["doctor"] or {}).items():
                click.echo(f"           {k}: {v}")
    from .hostinfo import store as hstore           # v0.42.0: the host-details store (never created by doctor)
    hp = hstore.home_path()
    click.echo(f"\nHost details store: {esc(str(hp))}" if hp.is_file()
               else f"\nHost details store: $MODELLENS_HOME/{hstore.FILE} (not created yet)")
    from . import hostinfo
    for v in hostinfo.test_envs():                  # fix round m5: a leaked test variable is visible
        click.echo(f"  set: {v} (tests and trials only)")
    from . import listing_paths                     # v0.41.0: the overlay's file and a count only
    try:
        st = listing_paths.overlay_status()
    except Exception as exc:  # noqa: BLE001 — doctor reports, never fails
        st = None
        click.echo(f"\nListing paths: {esc(type(exc).__name__)}")
    if st is not None:
        where, n = st
        click.echo(f"\nListing paths overlay: {esc(str(where))} "
                   + ("(ignored: does not validate)" if n is None else f"({n} path{'' if n == 1 else 's'} added)"))


@main.command("shell", epilog=("\b\n"
    "Reads: the catalogue; -r FILE; the shell history\n"
    "Writes: the shell history ($MODELLENS_HISTORY, else $MODELLENS_HOME/history; secrets redacted), "
    "and whatever the commands you run write\n"
    "Network: whatever the commands you run send (each command's help says what)\n"
    "Example: mll shell\n"
    "Example: mll shell -r checks.mll"))
@click.option("-r", "resource", metavar="FILE", help="run the commands in FILE (one per line, '#' comments) and exit; "
              "'-' reads stdin")
@click.pass_obj
def shell_(lens, resource):
    """An interactive shell: `use` a model, then run commands against it (Tab completes)."""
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


@main.command(epilog=("\b\n"
    "Reads: the catalogue\n"
    "Writes: what the API calls ask for (profiles, evaluation runs, removals)\n"
    "Network: listens on --host:--port; its probe, evaluate and drift calls send requests to "
    "endpoints (the key from the request, else the one `mll keys` allows for that host)\n"
    "Example: mll serve --port 8000"))
@click.option("--host", default="127.0.0.1")
@click.option("--port", default=8000, type=int)
@click.pass_obj
def serve(lens, host, port):
    """Run the ModelLens REST API on this machine (default 127.0.0.1:8000)."""
    import uvicorn

    from .api import create_app
    from .hooks import host_class
    shown = f"[{host}]" if ":" in host else host
    uvicorn.run(create_app(lens, loopback=host_class(f"http://{shown}/") == "loopback"), host=host, port=port)


# plugins add their commands when the CLI is imported (no ModelLens, no database needed for --help)
from . import plugins as _plugins  # noqa: E402

REQUEST_COMMANDS = (("probe",), ("evaluate",),   # v0.16.0; refine left in 2026-11-29 (local)
                    ("drift",),                                                          # v0.17.0
                    ("route", "suggest"),                                                # v0.27.0 (--refresh)
                    ("refdata", "update"),                                               # v0.31.0 (models.dev)
                    ("free", "update"), ("free", "check"),                               # v0.33.0
                    ("chat",),                                                           # v0.36.0
                    ("endpoints", "lookup"),                                             # v0.42.0
                    ("notify", "test"))                                                  # v0.53.0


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


# ---------------------------------------------------------------- --plan-only (v0.23.0)
def _span(lo: int, hi: int | None) -> str:
    if hi is None:
        return f"{lo}–unbounded"
    return str(lo) if lo == hi else f"{lo}–{hi}"


def _stage_extra(s: dict, keyed: bool) -> str:
    """` (no credentials)` on a keyless stage of a keyed plan; v0.42.0 (review M5): where a stage's requests go when
    that is not the target."""
    from .detectors.endpoint import escape_control
    extra = (["no credentials"] if keyed and s.get("credentials") == "none" else []) + (
        [f"to {escape_control(str(s['to']))}"] if s.get("to") else [])
    return f" ({', '.join(extra)})" if extra else ""


def plan_target_lines(record: dict) -> list[str]:
    """The core's per-target lines (`plan:`, `credentials:`) of the plan-only text."""
    from .detectors.endpoint import escape_control, origin_text
    out = []
    for t in record.get("targets") or []:
        i, n = t.get("part") or (1, 1)
        part = f" (part {i} of {n})" if n > 1 else ""
        keyed = (t.get("credentials") or {}).get("sent") is True
        stages = [f"{escape_control(s['name'])} {_span(s['requests_min'], s['requests_max'])}" + _stage_extra(s, keyed)
                  for s in t.get("stages") or []]
        span = _span(t['requests_min'], t['requests_max'])
        out.append(f"plan: {escape_control(record['command'])}{part}: {span} "
                   f"request{'' if span == '1' else 's'} [{', '.join(stages)}]")
        out.append(f"credentials: {origin_text(t.get('credentials') or {})}")
        if t.get("route_pref"):            # v0.27.0: only when one is sent
            out.append(f"route preference: {escape_control(json.dumps(t['route_pref'], sort_keys=True))}")
        if isinstance(t.get("ladder"), dict):      # v0.60.0
            out.append(ladder_line(t["ladder"]))
    return out


def ladder_line(lad: dict) -> str:
    """v0.60.0: `checks: anonymous ✓ · chat check ✓ · keyed (VAR → origin) ✓` (names, never a value)."""
    from .detectors.endpoint import escape_control
    chat = "chat check ✓" if lad.get("chat_check") else f"chat check – ({escape_control(str(lad.get('chat_check_why')))})"
    k = lad.get("keyed")
    if isinstance(k, dict):
        keyed = f"keyed ({escape_control(str(k.get('var')))} → {escape_control(str(k.get('origin')))}) ✓"
    elif lad.get("full_without_key"):
        keyed = "full probe without a key ✓"
    else:
        keyed = "keyed – (no key bound to this host: `mll keys`)"
    return f"checks: anonymous ✓ · {chat} · {keyed}"


def plan_text(record: dict, *, header: bool = True) -> list[str]:
    """The plan-only text (one format built from the stages). `header=False`: without the target lines
    (F12: the CLI printed them before the plugins ran)."""
    from .detectors.endpoint import escape_control
    out = plan_target_lines(record) if header else []
    out += plan_extra_lines(record)           # v0.53.0 (S6): what leaves besides the requests
    targets = record.get("targets") or []
    ran = record.get("plugins_ran") or []
    if targets or ran:
        out.append("plugins: " + ("; ".join(f"{escape_control(n)} ran" for n in ran) if ran else "none listening"))
    out += [f"note: {escape_control(str(x))}" for x in record.get("notes") or [] if not (x == "no API requests (local "
                                                                                       "model)" and not targets)]
    if not targets and not record.get("notify"):
        out.append("plan only: no API requests (local model)")
    elif not record.get("refused"):
        out.append("plan only: nothing was sent")
    return out


def plan_extra_lines(record: dict) -> list[str]:
    """v0.53.0: the `notify` object's lines (alerts, each delivery target, host only) and `every`."""
    from . import notify as nt
    from .detectors.endpoint import escape_control
    out = []
    if isinstance(record.get("notify"), dict):
        n = record["notify"]
        if n.get("test"):
            out.append("alerts: one test alert recorded in the catalogue")
        out += nt.plan_lines(n)
    e = record.get("every")
    if isinstance(e, dict):
        out.append(f"every: {escape_control(str(e.get('interval')))}; next run: {escape_control(str(e.get('next_run')))}")
    return out


def run_plan_only(call, label: str, options: dict, as_json: bool):
    """The `--plan-only` wrapper: run the command with `hooks.PLAN_ONLY` set; it stops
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
