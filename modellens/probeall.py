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
  (the `--targets` reader's identity, `service.target_identity`), anonymous lines that would send nothing."""
from __future__ import annotations

import hashlib
import json
import os

from .detectors import endpoint as ep

MAX_LINES = 256                  # cli.TARGETS_MAX
MAX_BYTES = 60 * 1024            # mll-gui's TARGETS_MAX (below the core's 64 KiB)
VERSION = 1
DUPS_SHOWN = 50                  # mll-gui 0.41.0: duplicate rows named (the count is always whole)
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


def _part_hosts(lines: list) -> list[dict]:
    """[{host, lines}] of a part, most lines first: the host name, `:port` only when not the scheme's default, an IPv6
    address in brackets."""
    seen: dict[str, int] = {}
    for ln in lines:
        ho = origin(ln.split(" ", 1)[0])
        if ho:
            name = f"[{ho[1]}]" if ":" in ho[1] else ho[1]
            h = name + ("" if ho[2] == (443 if ho[0] == "https" else 80) else f":{ho[2]}")
        else:
            h = "?"
        seen[h] = seen.get(h, 0) + 1
    return [{"host": h, "lines": n} for h, n in sorted(seen.items(), key=lambda x: (-x[1], x[0]))]


def _cut_hosts(lines: list[str]) -> list[list[str]]:
    """mll-gui 0.41.0: `_cut`, keeping a host's lines in one part where they fit: hosts in origin order;
    a host that does not fit in the part being filled starts the next part; only a host bigger than a part is cut across
    parts (from a part of its own)."""
    groups: dict[str, list[str]] = {}
    for ln in sorted(lines):
        o = origin(ln.split(" ", 1)[0])
        groups.setdefault(origin_text(o) if o else "", []).append(ln)
    out, cur, size = [], [], 0
    for key in sorted(groups):
        g = groups[key]
        gb = sum(len(x.encode("utf-8")) + 1 for x in g)
        if cur and (len(cur) + len(g) > MAX_LINES or size + gb > MAX_BYTES):
            out.append(cur)
            cur, size = [], 0
        for ln in g:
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


def build(lens, *, keyed: bool = True, key: str | None = None, hosts=()) -> dict:
    """The parts of one Probe all.

    v0.60.0 (check ladder): every profile goes in; the key of each origin is `keys.pick`'s (a vendor variable
    on its vendor's hosts, a vendor-shaped MODELLENS_API_KEY on its vendor's hosts, MODELLENS_API_KEY on the hosts bound
    with `mll keys bind`), only for profiles mll measured with a key there; every other line runs the anonymous tiers.
    `hosts` is accepted for older callers and changes no pick (a tick is stored with `keys.bind` first, so the CLI part
    picks the same key). `key_hosts` lists the origins an unshaped MODELLENS_API_KEY could be bound to (offered, never
    assumed; `bound` when already bound). `keyed=False` runs everything anonymous. `key` is
    accepted for older callers and decides only `key_set`."""
    from . import drift as dm
    from . import keys as km
    from . import listing_paths as lp
    from . import service_probes as sp
    env = (key if key is not None else os.environ.get("MODELLENS_API_KEY") or "").strip() or None
    key_set = bool(env) or any((os.environ.get(v) or "").strip() for v, _n in km.VARS)
    use_key = bool(keyed and key_set)
    vendor = key_vendor(env) if use_key else None
    spec = sp.load()
    lpaths = lp.load()[0]
    skipped = {r: 0 for r in SKIP_REASONS}
    key_elsewhere = 0
    ticked = {str(h) for h in hosts or ()}
    candidates: dict[str, int] = {}
    seen: dict = {}
    dups: list[dict] = []                 # mll-gui 0.41.0: which profile each duplicate repeats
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
        from .service import target_identity
        dup = target_identity(loc, model, style)       # v0.60.0: the CLI's own rule, after the chat-path cut
        if o is None or dup in seen:
            skipped["duplicate" if o is not None else "unclean"] += 1
            if o is not None and len(dups) < DUPS_SHOWN:
                k = seen[dup]
                dups.append({"id": p.id, "location": loc, "model": model, "kept": k[0], "kept_location": k[1]})
            continue
        seen[dup] = (p.id, loc)
        eligible = use_key and measured_with_key(p)
        picked = km.pick(loc, env_value=env or "") if eligible else None   # stored bindings only: the CLI part picks the same
        if eligible and env and (picked is None or picked.var == km.ENV):
            if vendor is not None and picked is None:
                key_elsewhere += 1                      # a vendor-shaped key never goes to another vendor's host
            elif vendor is None:                        # an unshaped key: offered per host, bound by the person
                candidates[origin_text(o)] = candidates.get(origin_text(o), 0) + 1
        if picked is not None:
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
        # mll-gui 0.41.0: lines of one host stay together, so a part holds a few hosts, not all of them
        for chunk in _cut_hosts(anon[style]):
            parts.append({"kind": "anonymous", "style": style, "origin": None, "auth_header": None, "lines": chunk,
                          "chat_ok": style in chatcheck.STYLES})
    for (o, style, header) in sorted(keyed_groups, key=lambda g: (origin_text(g[0]), g[1], g[2])):
        for chunk in _cut(keyed_groups[(o, style, header)]):
            parts.append({"kind": "keyed", "style": style, "origin": origin_text(o), "auth_header": header or None,
                          "lines": chunk, "chat_ok": False, "key_var": getattr(km.pick(origin_text(o) + "/", env_value=env or ""), "var",
                                                                None)})
    for i, part in enumerate(parts, 1):
        part["n"] = i
        part["count"] = len(part["lines"])
        part["with_model"] = sum(1 for ln in part["lines"] if " " in ln)
        part["hosts"] = _part_hosts(part["lines"])    # mll-gui 0.41.0: the hosts a part holds, most lines first
    bound = set(km.bound())
    chosen = sorted(h for h in bound if h in candidates)
    digest = hashlib.sha256(json.dumps({"parts": parts, "hosts": chosen}, sort_keys=True,
                                       separators=(",", ":")).encode("utf-8")).hexdigest()
    return {"probe_all_version": VERSION, "keyed": use_key, "key_set": key_set, "key_vendor": vendor,
            "profiles": profiles, "parts": parts, "skipped": skipped, "key_elsewhere": key_elsewhere,
            "duplicates": dups,
            "key_hosts": [{"origin": h, "profiles": candidates[h], "ticked": h in bound,
                           "bound": h in bound} for h in sorted(candidates)],
            "hosts": chosen, "digest": digest}


def summary(doc: dict) -> dict:
    """`build`'s document without the lines (what a page shows)."""
    out = {k: v for k, v in doc.items() if k != "parts"}
    out["parts"] = [{k: v for k, v in p.items() if k != "lines"} for p in doc.get("parts", [])]
    return out


def text(part: dict) -> str:
    """A part's `--targets` file text."""
    return "\n".join(part["lines"]) + "\n"
