# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""v0.57.0: "Probe all": every stored endpoint profile as `--targets` lines, cut into parts the
existing list flow plans one at a time. Pure read: sends nothing, writes nothing, never returns the key.

Rules ("the key goes only to the hosts it belongs to", a global keyed / anonymous switch):
- anonymous parts run with `--no-key`: keyless-only profiles, stored `auth: none`, everything when the switch is off or
  no key is set, and keyed-eligible profiles on a host the key does not belong to (a key whose shape names a vendor
  belongs only to that vendor's shipped endpoint origins);
- keyed parts hold one credential origin (scheme+host+port), one style and one stored auth header each, so the core's
  one-key-one-host rule holds without `--same-key-all-hosts`: only for origins the person ticked
  (`hosts`), among the origins of profiles mll measured with a key (an `endpoint:` evidence item);
- skipped: imported-only profiles (mll never measured them), locations that cannot be sent to, duplicates
  (same `location_key` + model), anonymous lines that would send nothing."""
from __future__ import annotations

import hashlib
import json
import os

from .detectors import endpoint as ep

MAX_LINES = 256                  # cli.TARGETS_MAX
MAX_BYTES = 60 * 1024            # mll-gui's TARGETS_MAX (below the core's 64 KiB)
VERSION = 1
SKIP_REASONS = ("imported", "unclean", "duplicate", "nothing_keyless", "not_endpoint")


def key_vendor(key: str | None) -> str | None:
    """The vendor a key's shape names (`free.KEY_VENDORS`), else None. Never returns any part of the key."""
    from .free import KEY_VENDORS
    from .secrets import SHAPES
    if not key or not SHAPES.fullmatch(key.strip()):
        return None
    k = key.strip()
    return next((v for prefix, v in KEY_VENDORS if k.startswith(prefix)), None)


def origin(url: str) -> tuple | None:
    """(scheme, host, port) of a URL, host lower-case and IDNA as `location_key` reads it; None when unreadable."""
    from urllib.parse import urlsplit
    k = ep.location_key(url)
    if k is None:
        return None
    try:
        u = urlsplit(k)
        port = u.port or (443 if u.scheme == "https" else 80)
    except ValueError:
        return None
    return (u.scheme, (u.hostname or "").lower(), port)


def origin_text(o: tuple) -> str:
    return f"{o[0]}://{o[1]}:{o[2]}"


def vendor_origins(vendor: str) -> set:
    """The origins of the shipped endpoints.yaml entry named `vendor` (never the user file)."""
    from .free.sources import shipped_endpoint
    e = shipped_endpoint(vendor)
    o = origin(e.base_url) if e is not None else None
    return {o} if o else set()


def _sends_without_key(base: str, style: str, model: str | None, spec, lpaths) -> bool:
    """The CLI's own test (service.prepare_probe, `--no-key`): a keyless probe or a listing path to send."""
    from . import listing_paths as lp
    from . import service_probes as sp
    try:
        n = len(sp.keyless_probes(spec, 0, style, model, no_key=True))
        n_lp = len(lp.parts(lpaths, base, style, 0, keyed=False, no_key=True)[0])
    except Exception:  # noqa: BLE001 — a line the CLI would refuse is skipped, never a crash
        return False
    return bool(n or n_lp)


def _line(location: str, model: str | None) -> str:
    return f"{location} {model}" if model else location


def _line_ok(location: str, model: str | None) -> bool:
    """Work review m1: the line parses exactly as `mll probe --targets` parses it (a model with a space, a control or
    Unicode space character would make the CLI refuse the whole file)."""
    from . import service
    try:
        rows = service.parse_targets(_line(location, model).encode("utf-8"), 1, MAX_BYTES)
    except Exception:  # noqa: BLE001 — any refusal = a line that cannot be sent
        return False
    return len(rows) == 1 and rows[0][2] == model


def _cut(lines: list[str]) -> list[list[str]]:
    out, cur, size = [], [], 0
    for ln in lines:
        b = len(ln.encode("utf-8")) + 1
        if cur and (len(cur) >= MAX_LINES or size + b > MAX_BYTES):
            out.append(cur)
            cur, size = [], 0
        cur.append(ln)
        size += b
    if cur:
        out.append(cur)
    return out


def measured_with_key(p) -> bool:
    """eligible for the key only when mll measured this profile with a key (a keyed stage's evidence,
    source `endpoint:`), and it is neither keyless-only nor stored `auth: none`."""
    from . import drift as dm
    return (not ep.keyless_profile(p) and not dm.auth_none(p)
            and any(str(e.source).startswith("endpoint:") for e in p.evidence))


def build(lens, *, keyed: bool, key: str | None = None, hosts=()) -> dict:
    """The parts of one Probe all. `key` defaults to MODELLENS_API_KEY; it decides only `key_set` and the vendor rule.
    `hosts`: the origins (`origin_text`) the person ticked for the key; every other origin runs anonymous."""
    from . import drift as dm
    from . import listing_paths as lp
    from . import service_probes as sp
    key = key if key is not None else os.environ.get("MODELLENS_API_KEY")
    key_set = bool(key)
    use_key = bool(keyed and key_set)
    vendor = key_vendor(key) if use_key else None
    allowed = vendor_origins(vendor) if vendor else None
    spec = sp.load()
    lpaths = lp.load()[0]
    skipped = {r: 0 for r in SKIP_REASONS}
    key_elsewhere = 0
    ticked = {str(h) for h in hosts or ()}
    candidates: dict[str, int] = {}
    seen: set = set()
    anon: dict[str, list[str]] = {}
    keyed_groups: dict[tuple, list[str]] = {}
    profiles = 0
    for row in sorted(lens.store.list(), key=lambda r: r["id"]):
        if row.get("kind") != "endpoint":
            continue
        p = lens.store.get(row["id"])
        if p is None or p.target.kind != "endpoint":
            continue
        profiles += 1
        if dm.imported_only(p):
            skipped["imported"] += 1
            continue
        try:
            ep.check_stored_location(p)
        except Exception:  # noqa: BLE001
            skipped["unclean"] += 1
            continue
        loc = str(p.target.location)
        model = str(p.target.model_hint) if p.target.model_hint else None
        style = p.target.api_style or ep.style_for(loc, None)
        if not _line_ok(loc, model):        # a line the CLI would refuse never breaks a whole part
            skipped["unclean"] += 1
            continue
        o = origin(loc)
        dup = (ep.location_key(loc), model)
        if o is None or dup in seen:
            skipped["duplicate" if o is not None else "unclean"] += 1
            continue
        seen.add(dup)
        eligible = use_key and measured_with_key(p)
        if eligible and allowed is not None and o not in allowed:
            eligible = False
            key_elsewhere += 1
        if eligible:
            candidates[origin_text(o)] = candidates.get(origin_text(o), 0) + 1
            eligible = origin_text(o) in ticked
        if eligible:
            header = ep.stored_auth_header(p)
            keyed_groups.setdefault((o, style, header or ""), []).append(_line(loc, model))
            continue
        if not _sends_without_key(loc, style, model, spec, lpaths):
            skipped["nothing_keyless"] += 1
            continue
        anon.setdefault(style, []).append(_line(loc, model))
    from . import chatcheck
    parts = []
    for style in sorted(anon):
        for chunk in _cut(anon[style]):
            parts.append({"kind": "anonymous", "style": style, "origin": None, "auth_header": None, "lines": chunk,
                          "chat_ok": style in chatcheck.STYLES})
    for (o, style, header) in sorted(keyed_groups, key=lambda g: (origin_text(g[0]), g[1], g[2])):
        for chunk in _cut(keyed_groups[(o, style, header)]):
            parts.append({"kind": "keyed", "style": style, "origin": origin_text(o), "auth_header": header or None,
                          "lines": chunk, "chat_ok": False})
    for i, part in enumerate(parts, 1):
        part["n"] = i
        part["count"] = len(part["lines"])
        part["with_model"] = sum(1 for ln in part["lines"] if " " in ln)
    chosen = sorted(h for h in ticked if h in candidates)
    digest = hashlib.sha256(json.dumps({"parts": parts, "hosts": chosen}, sort_keys=True,
                                       separators=(",", ":")).encode("utf-8")).hexdigest()
    return {"probe_all_version": VERSION, "keyed": use_key, "key_set": key_set, "key_vendor": vendor,
            "profiles": profiles, "parts": parts, "skipped": skipped, "key_elsewhere": key_elsewhere,
            "key_hosts": [{"origin": h, "profiles": candidates[h], "ticked": h in ticked} for h in sorted(candidates)],
            "hosts": chosen, "digest": digest}


def summary(doc: dict) -> dict:
    """`build`'s document without the lines (what a page shows)."""
    out = {k: v for k, v in doc.items() if k != "parts"}
    out["parts"] = [{k: v for k, v in p.items() if k != "lines"} for p in doc.get("parts", [])]
    return out


def text(part: dict) -> str:
    """A part's `--targets` file text."""
    return "\n".join(part["lines"]) + "\n"
