# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""The hooks: estimate, cap, confirmation, ledger."""
from __future__ import annotations

import contextvars
import math
import os
import sys
from pathlib import Path

import click

from modellens.plugin_api import Veto, endpoint, mll_home

from . import estimate as est
from . import ledger, prices

# (command, host_class, model) of the current guarded command, for ledger rows
CURRENT: contextvars.ContextVar[tuple | None] = contextvars.ContextVar("mll_cost_current", default=None)


def paths(create: bool = True) -> dict[str, Path]:
    """0.1.2: `create=False` for reading (estimates, doctor, plan-only): the cost folder is never created."""
    d = ledger.cost_dir(mll_home(), create=create)
    return {"dir": d, "prices": d / "prices.yaml", "config": d / "config.yaml", "ledger": d / "ledger.sqlite"}


def requests_text(lo: int, hi: int | None) -> str:
    """0.1.5 (core): a request range with its noun; equal ends print once ("1 request", "3 requests"),
    an open end "N+ requests"."""
    if hi is None:
        return f"{lo}+ requests"
    if hi == lo:
        return f"{lo} request{'' if lo == 1 else 's'}"
    return f"{lo}–{hi} requests"


def esc(v) -> str:
    return endpoint.escape_control(str(v))


def max_cost_option(plugin) -> click.Option:
    def check(ctx, param, value):
        if value is None:
            return None
        if not plugin.ready:
            raise click.BadParameter("mll-cost is not loaded: --max-cost cannot be checked (see `mll doctor`)")
        if not math.isfinite(value) or value <= 0:
            raise click.BadParameter("must be a finite amount of USD above 0")
        return value
    return click.Option(["--max-cost"], type=float, default=None, callback=check, metavar="USD",
                        help="[mll-cost] refuse to start when the estimated cost may exceed USD (needs a price on file)")


def _visible(plan, cap) -> bool:
    if plan.options.get("cost") is None:          # REST and library: the CLI always passes the plugin's options
        return False
    if cap is not None or getattr(plan, "plan_only", False):     # 0.1.2: a plan-only run prints, terminal or not
        return True
    try:
        return sys.stderr.isatty() and os.environ.get("TERM") != "dumb"
    except (AttributeError, ValueError):
        return False


def _say(text: str) -> None:
    try:
        sys.stderr.write(text + "\n")
        sys.stderr.flush()
    except (OSError, ValueError):
        pass


def month_to_date(p: dict, table) -> float:
    total = 0.0
    for r in ledger.rows(p["ledger"], ledger.this_month()):
        pr, _ = prices.lookup(table, r["provider"] or "", r["model"], r["host_class"])
        if pr is not None and (r["input_tokens"] is not None or r["output_tokens"] is not None):
            total += prices.cost(pr, r["provider"] or "", r["input_tokens"] or 0, r["output_tokens"] or 0,
                                 r["cache_read_tokens"] or 0, r["cache_write_tokens"] or 0)
    return total


def _token_requests_max(plan) -> int | None:
    """The plan's maximum over stages that carry tokens (review F5: a paged listing is free and does not make every
    Anthropic-style run "unbounded"). Core 0.43.0: the core's `retry after` stage (0-4 retries sent only after a 429
    with a short Retry-After) is priced in the high bound but not counted here, so a default probe is still not asked."""
    total = 0
    retry = getattr(endpoint, "RETRY_STAGE", None)
    keyless = est.keyless_stages()
    for s in plan.stages:
        if not est.priced_stage(s, keyless):
            continue
        if retry is not None and s.name == retry:
            continue
        if s.requests_max is None:
            return None
        total += s.requests_max
    return total


def _token_free(plan) -> bool:
    """0.1.1 (core 0.21.0 review m6): every stage carries no prompt and no output tokens (a keyless run, a listing):
    it costs $0 whatever the price table says, so it is priced and a cap never refuses it. 0.1.11: a stage sent without
    any credential (the anonymous check) counts as token-free."""
    keyless = est.keyless_stages()
    return not any(est.priced_stage(s, keyless) for s in plan.stages)


def listed_line(lp) -> str | None:
    """0.1.1 (2 of): the endpoint's own listed price, as stored by a probe, for display only;
    never used for the range, --max-cost, the budget or the ledger."""
    if not isinstance(lp, dict):
        return None
    return (f"cost: endpoint reports: prompt {esc(lp.get('prompt'))}, completion {esc(lp.get('completion'))} "
            f"{esc(lp.get('unit') or 'not stated')} (listing, " + (f"{esc(lp['as_of'])} UTC" if lp.get("as_of") else "undated")
            + ")")


def before(plugin, plan) -> dict | None:
    opts = plan.options.get("cost") or {}
    cap = opts.get("max_cost")
    i, n = getattr(plan, "part", (1, 1))
    group = CURRENT.get() if i > 1 else None
    if not (isinstance(group, dict) and group.get("command") == plan.command and len(group["plans"]) == i - 1):
        group = {"command": plan.command, "plans": [], "lo": 0.0, "hi": 0.0, "priced": True, "why": [], "req_lo": 0,
                 "req_hi": 0, "tok_max": 0, "in": [0, 0], "out": [0, 0], "notes": [], "listed": [], "free": True,
                 "media": set()}
    group["plans"].append((plan.provider, plan.model, plan.host_class))
    group.setdefault("listed_raw", [])
    CURRENT.set(group)                                    # review F1: attribution and totals per target
    show = _visible(plan, cap)
    plan_only = bool(getattr(plan, "plan_only", False))
    confirm = None if plan_only else plan.confirm         # 0.1.2: plan-only never asks
    try:
        p = paths(create=False)                           # 0.1.2: an estimate never needs the folder
        e = est.bounds(plan)
        try:
            table = prices.load(p["prices"])
            pr, why = prices.lookup(table, plan.provider, plan.model, plan.host_class)
            as_of = table.as_of
        except prices.TableError as exc:
            table, pr, why, as_of = None, None, f"no usable price table: {exc}", None
        rng = est.cost_range(e, pr)
        free = _token_free(plan)
        if rng is None and free:                          # m6: no tokens, nothing to price
            rng = (0.0, 0.0)
        cfg = prices.load_config(p["config"])
    except Exception as exc:  # noqa: BLE001 —: refuse only when a cap or a question depends on it
        if cap is not None or confirm is not None:
            raise Veto(f"estimate failed ({type(exc).__name__}: {esc(exc)})") from None
        if show:
            _say(f"cost: estimate unavailable ({type(exc).__name__}: {esc(exc)})")
        return _unavailable(f"estimate unavailable ({type(exc).__name__}: {esc(exc)})", cap) if i == n else None
    group["req_lo"] += e.requests_lo
    group["req_hi"] = None if group["req_hi"] is None or e.requests_hi is None else group["req_hi"] + e.requests_hi
    tm = _token_requests_max(plan)
    group["tok_max"] = None if group["tok_max"] is None or tm is None else group["tok_max"] + tm
    group["in"] = [group["in"][0] + e.in_lo, group["in"][1] + e.in_hi]
    group["out"] = [group["out"][0] + e.out_lo, group["out"][1] + e.out_hi]
    group["notes"] = sorted(set(group["notes"]) | set(e.notes))
    group["free"] = group["free"] and free
    if (ll := listed_line(getattr(plan, "listed_price", None))) is not None:
        group["listed"].append(ll)
        lp = plan.listed_price
        group["listed_raw"].append({k: lp.get(k) for k in ("prompt", "completion", "unit", "as_of")})
    if rng is None:
        group["priced"] = False
        group["why"].append(esc(why))
    else:
        group["lo"] += rng[0]
        group["hi"] += rng[1]
    media = media_of(plan)
    if media:                                             # 0.1.3 (core): no price rule for media
        group["priced"] = False
        group["media"] |= set(media)
        group["why"].append(f"media ({', '.join(media)}): not estimated (no price rule)")
    if i < n:
        return None                                       # decided on the last part, on the total
    priced, lo, hi = group["priced"], group["lo"], group["hi"]
    rq = group["req_hi"]
    reqs = requests_text(group["req_lo"], rq)
    money = (f"${lo:.4f}–${hi:.4f} (" + ("no tokens: no price needed" if group["free"] else
                                         f"prices as of {as_of or 'undated'}") + ")"
             if priced else "; ".join(group["why"]))
    notes = f"; {', '.join(group['notes'])}" if group["notes"] else ""
    parts = f" over {n} targets" if n > 1 else ""
    if show:
        _say(f"cost: {reqs}{parts}, ~{group['in'][0]}–{group['in'][1]} input + ~{group['out'][0]}–"
             f"{group['out'][1]} output tokens, {money} [estimate: UTF-8 bytes + {est.TEMPLATE_ALLOWANCE} per "
             f"request{notes}]")
        for ll in group["listed"]:
            _say(ll)
    if show and table is not None and cfg.monthly_budget_usd and priced and p["ledger"].exists():
        try:                                              # review F2: a broken ledger never blocks a command
            spent = month_to_date(p, table)               # 0.1.2: read-only, never created
            if spent + hi >= cfg.warn_at_fraction * cfg.monthly_budget_usd:
                _say(f"cost: warning: ${spent:.4f} spent this month (UTC) + up to ${hi:.4f} now, budget "
                     f"${cfg.monthly_budget_usd:.2f} (warning at {cfg.warn_at_fraction:.0%})")
        except Exception as exc:  # noqa: BLE001
            _say(f"cost: budget check unavailable ({type(exc).__name__})")
    gmedia = sorted(group["media"])
    if cap is not None:
        if gmedia:                                        # 0.1.3 (K1): fail closed, before the generic refusal
            raise Veto("media has no price rule; run without --max-cost to accept")
        if not priced:
            raise Veto(f"cannot check --max-cost: {money}")
        if hi > cap:
            raise Veto(f"estimated up to ${hi:.4f}, above --max-cost ${cap}")
    result = {"requests_min": group["req_lo"], "requests_max": rq, "input_tokens": list(group["in"]),
              "output_tokens": list(group["out"]), "priced": priced, "usd": [lo, hi] if priced else None,
              "why_unpriced": None if priced else "; ".join(group["why"]),
              "prices_as_of": as_of if priced and not group["free"] else None, "token_free": group["free"],
              "notes": list(group["notes"]), "listed": list(group["listed_raw"]), "max_cost": cap}
    if gmedia:                                            # 0.1.3 (K1): only on a media plan (text-only unchanged)
        result["media_unpriced"] = True
    if confirm is not None:
        if priced:
            ask = hi > cfg.confirm_above_usd
            q = f"This may cost up to ${hi:.4f} ({reqs}). Continue?"
        else:
            most = group["tok_max"]                     # review F5: requests that carry tokens
            hosts = {h for _, _, h in group["plans"]}
            ask = bool(hosts - {"loopback", "private"}) and (bool(gmedia) or most is None
                                                             or most > cfg.confirm_above_requests)
            q = (f"No price rule for media ({', '.join(gmedia)}); this may send {reqs} to a paid API. "
                 "Continue?" if gmedia else f"No price on file; this may send {reqs} to a paid API. Continue?")
        if ask:
            try:
                ok = confirm(q)
            except (click.Abort, EOFError, KeyboardInterrupt):
                ok = False
            if not ok:
                raise Veto("not confirmed")
    return result


def media_of(plan) -> list[str]:
    """0.1.3: the media modalities a plan's stages carry (`PlannedStage.media`, core 0.39.0; absent before)."""
    return sorted({str(m) for s in plan.stages for m in (getattr(s, "media", ()) or ())})


def _unavailable(why: str, cap) -> dict:
    return {"requests_min": None, "requests_max": None, "input_tokens": None, "output_tokens": None, "priced": False,
            "usd": None, "why_unpriced": why, "prices_as_of": None, "token_free": False, "notes": [], "listed": [],
            "max_cost": cap}


def after(plugin, r) -> None:
    group = CURRENT.get()
    host = "unknown"
    if isinstance(group, dict) and r.command != "library" and group.get("command") == r.command:
        same = [h for prov, model, h in group["plans"] if prov == r.provider and model == r.model]
        hosts = set(same) or ({group["plans"][0][2]} if len(group["plans"]) == 1 else set())
        host = hosts.pop() if len(hosts) == 1 else "unknown"   # review F1: each target's own host class
    elif getattr(r, "host_class", None):
        host = r.host_class        # 0.1.8 (core): a passive record (mll-proxy) names its own
    ledger.append(paths(create=True)["ledger"], {
        "provider": r.provider, "host_class": host, "key_alias": r.key_alias, "model": r.model, "command": r.command,
        "method": r.method, "path": r.path, "status": r.status, "outcome": r.outcome, "input_tokens": r.input_tokens,
        "output_tokens": r.output_tokens, "cache_read_tokens": r.cache_read_tokens,
        "cache_write_tokens": r.cache_write_tokens})


def doctor() -> dict:
    """0.1.2 (core): read-only; creates nothing."""
    try:
        p = paths(create=False)
    except OSError as exc:
        return {"cost folder": str(exc)}
    if not p["dir"].is_dir():
        return {"cost folder": "not set up (run `mll cost init`)"}
    try:
        t = prices.load(p["prices"])
        table = f"{len(t.entries)} entries, as of {t.as_of or 'undated'}"
    except prices.TableError as exc:
        table = str(exc)
    return {"price table": table, "ledger": str(p["ledger"])}


def summary(month: str) -> dict:
    p = paths(create=False)
    try:
        table = prices.load(p["prices"])
        as_of = table.as_of
    except prices.TableError:
        table, as_of = None, None
    groups: dict[tuple, dict] = {}
    for r in ledger.rows(p["ledger"], month):
        g = groups.setdefault((r["provider"], r["key_alias"], r["host_class"]),
                              {"provider": r["provider"], "key_alias": r["key_alias"], "host_class": r["host_class"],
                               "requests": 0, "input_tokens": 0, "output_tokens": 0,
                                                                 "cost_usd": 0.0, "unpriced": 0, "no_usage": 0})
        g["requests"] += 1
        if r["input_tokens"] is None and r["output_tokens"] is None:
            g["no_usage"] += 1
            continue
        g["input_tokens"] += r["input_tokens"] or 0
        g["output_tokens"] += r["output_tokens"] or 0
        pr = prices.lookup(table, r["provider"] or "", r["model"], r["host_class"])[0] if table else None
        if pr is None:
            g["unpriced"] += 1
        else:
            g["cost_usd"] += prices.cost(pr, r["provider"] or "", r["input_tokens"] or 0, r["output_tokens"] or 0,
                                         r["cache_read_tokens"] or 0, r["cache_write_tokens"] or 0)
    return {"month": month, "timezone": "UTC", "prices_as_of": as_of, "groups": list(groups.values())}
