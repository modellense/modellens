# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""Route preferences and routing claims (v0.27.0).

`--route-pref` maps one-to-one onto a router's documented `provider` request object (OpenRouter provider routing):
`order`, `only` (provider names), `allow_fallbacks`, `zdr` (true/false), `data_collection` (allow/deny). Presets expand
into the same keys: `strict-privacy`, `same-as-last` (the stored `deployment.served_by`) and `pin:<name>` (resolved
against the providers mll has listed for the model). Everything is checked before any request; a value that is not
allowed is a usage error (`RoutePrefError`, exit 2).

What the router says about a request (`GET /generation`: the provider that served it) is a claim
(`deployment.served_by`, source `endpoint:served_by`), compared with the preference as findings (text), never verdicts.
Provider names from API text go through `clean_name` (M6). No regex here runs on more than 10 KB of API text before
a length check (lesson 46).
"""
from __future__ import annotations

import difflib
import re
import unicodedata
from dataclasses import dataclass, field
from typing import Any

from .detectors.endpoint import escape_control
from .schemas import Evidence
from .secrets import scrub

NAME_RE = re.compile(r"^[A-Za-z0-9 ._-]{1,64}$")         # a provider name the user may send
GEN_ID_RE = re.compile(r"^gen-[A-Za-z0-9_-]{1,128}$")      # the generation id the lookup may carry
MAX_NAMES = 16
NAME_CHARS = 64                                            # M6: longer names are dropped, never cut into a new name
MAX_LINKS = 64
LIST_KEYS = ("order", "only")
BOOL_KEYS = ("allow_fallbacks", "zdr")
CHOICE_KEYS = {"data_collection": ("allow", "deny")}
KEYS = (*LIST_KEYS, *BOOL_KEYS, *CHOICE_KEYS)
PRESETS = ("strict-privacy", "same-as-last")
PIN = "pin:"
STRICT = {"zdr": True, "data_collection": "deny", "allow_fallbacks": False}
SOURCE = "endpoint:route_pref"
SERVED_SOURCE = "endpoint:served_by"
FIELD = "deployment.route_pref_used"
SERVED_FIELD = "deployment.served_by"
POLICY_FIELD = "deployment.data_policy"
SERVED_CONF = 0.8
FINDING = "routing: "


class RoutePrefError(ValueError):
    """A `--route-pref` value mll cannot send, or a preset it cannot satisfy; nothing was sent (exit 2)."""


@dataclass
class Request:
    """What the user typed, checked: raw keys, at most one preset, or `none` (clear the stored preference)."""
    keys: dict = field(default_factory=dict)
    preset: str | None = None
    pin: str | None = None
    clear: bool = False


def _names(key: str, value: str) -> list[str]:
    names = [n.strip() for n in value.split(",")]
    if not names or any(not n for n in names):
        raise RoutePrefError(f"--route-pref {key}= needs a comma list of provider names")
    if len(names) > MAX_NAMES:
        raise RoutePrefError(f"--route-pref {key}: at most {MAX_NAMES} names")
    for n in names:
        if not NAME_RE.fullmatch(n):
            raise RoutePrefError(f"--route-pref {key}: {escape_control(n)[:70]!r} is not a provider name (letters, "
                                 "digits, space, . _ -; at most 64)")
    return names


def check_name(n: str, what: str = "pin") -> str:
    if not isinstance(n, str) or not NAME_RE.fullmatch(n):
        raise RoutePrefError(f"--route-pref {what}: {escape_control(str(n))[:70]!r} is not a provider name")
    return n


def parse(values: list[str] | tuple | None) -> Request | None:
    """The repeated `--route-pref` values, checked (exit 2 on anything else). None when not given."""
    if not values:
        return None
    req = Request()
    for v in values:
        if not isinstance(v, str):
            raise RoutePrefError("--route-pref takes KEY=VALUE, a preset or none")
        v = v.strip()
        if v == "none":
            req.clear = True
            continue
        if v in PRESETS or v.startswith(PIN):
            if req.preset is not None:
                raise RoutePrefError("--route-pref: one preset at a time")
            if v.startswith(PIN):
                req.pin = check_name(v[len(PIN):].strip())
                req.preset = PIN
            else:
                req.preset = v
            continue
        key, eq, value = v.partition("=")
        key = key.strip()
        if not eq or key not in KEYS:
            raise RoutePrefError(f"--route-pref {escape_control(v)[:70]!r}: use KEY=VALUE with KEY one of "
                                 f"{', '.join(KEYS)}, a preset ({', '.join(PRESETS)}, pin:<name>) or none")
        if key in req.keys:
            raise RoutePrefError(f"--route-pref {key} given twice")
        value = value.strip()
        if key in LIST_KEYS:
            req.keys[key] = _names(key, value)
        elif key in BOOL_KEYS:
            if value not in ("true", "false"):
                raise RoutePrefError(f"--route-pref {key} must be true or false")
            req.keys[key] = value == "true"
        else:
            if value not in CHOICE_KEYS[key]:
                raise RoutePrefError(f"--route-pref {key} must be one of {', '.join(CHOICE_KEYS[key])}")
            req.keys[key] = value
    if req.clear and (req.keys or req.preset):
        raise RoutePrefError("--route-pref none clears the stored preference; give nothing else with it")
    if req.preset is not None:
        sets = set(STRICT) if req.preset == "strict-privacy" else {"only", "allow_fallbacks"}
        both = sorted(sets & set(req.keys))
        if both:
            raise RoutePrefError(f"--route-pref: the preset already sets {', '.join(both)}")
    return req


def valid_provider(obj: Any) -> dict | None:
    """A stored or built provider object, re-checked (None when anything is off)."""
    if not isinstance(obj, dict) or not obj or set(obj) - set(KEYS):
        return None
    for k, v in obj.items():
        if k in LIST_KEYS:
            if not isinstance(v, list) or not v or len(v) > MAX_NAMES or not all(
                    isinstance(n, str) and NAME_RE.fullmatch(n) for n in v):
                return None
        elif k in BOOL_KEYS:
            if not isinstance(v, bool):
                return None
        elif v not in CHOICE_KEYS[k]:
            return None
    return dict(obj)


def stored(profile: Any) -> dict | None:
    """`deployment.route_pref_used` of a stored profile, re-checked: {"provider": {...}, "preset": ...} or None."""
    if profile is None:
        return None
    from . import families
    if families.is_family(getattr(getattr(profile, "target", None), "api_style", None)):
        return None                                 # v0.48.0 (R1): never reused by another API family
    v = profile.get(FIELD)
    if not isinstance(v, dict) or valid_provider(v.get("provider")) is None:
        return None
    return {"provider": dict(v["provider"]), "preset": v.get("preset") if isinstance(v.get("preset"), str) else None}


def norm(name: Any) -> str:
    """Provider names compared across sources: lower case, alphanumerics only (plan, risks)."""
    return "".join(ch for ch in str(name).lower() if ch.isalnum())


def listed_for_model(profile: Any) -> tuple[list[str], list[str]]:
    """(the providers mll has listed as serving this model, other names it knows). Serving: the model's endpoints
    from `model_endpoints` when stored, else the ZDR endpoints, the listing's upstream providers and `served_by`.
    Others: names known from elsewhere (the providers list, ZDR entries when endpoints are known)."""
    if profile is None:
        return [], []
    dp = profile.get(POLICY_FIELD) if isinstance(profile.get(POLICY_FIELD), dict) else {}
    eps = [e.get("provider") for e in dp.get("endpoints") or [] if isinstance(e, dict)]
    zdr = [e.get("provider") for e in dp.get("zdr_endpoints") or [] if isinstance(e, dict)]
    up = [e.get("provider") for e in profile.get("deployment.upstream_providers") or [] if isinstance(e, dict)]
    sb = profile.get(SERVED_FIELD)
    known = [*(dp.get("providers") or {})]
    if "endpoints" in dp:
        serving, other = eps, [*zdr, *up, *([sb] if sb else []), *known]
    else:
        serving, other = [*zdr, *up, *([sb] if sb else [])], known
    clean = lambda xs: list(dict.fromkeys(x for x in xs if isinstance(x, str) and NAME_RE.fullmatch(x)))  # noqa: E731
    return clean(serving), clean(other)


def resolve(req: Request | None, profile: Any, style: str) -> dict | str | None:
    """The preference a command uses: a dict {"provider": {...}, "preset": ...}, "none" (clear), or None (not given).
    Presets are expanded against the stored profile; refused (RoutePrefError) before any request when they cannot be
    satisfied. Anthropic style never takes one (M3)."""
    if req is None:
        return None
    if style == "anthropic":
        raise RoutePrefError("--route-pref is for OpenAI-style routers (the `provider` request object); an "
                             "Anthropic-style endpoint does not take it")
    if style != "openai":                       # v0.48.0 (D8, R1): no other API family takes it either
        raise RoutePrefError(f"--route-pref is not available for --style {style} (OpenAI-style routers only); "
                             "nothing was sent")
    if req.clear:
        return "none"
    keys = dict(req.keys)
    preset = req.preset
    if preset == "strict-privacy":
        dp = profile.get(POLICY_FIELD) if profile is not None else None
        zdr = (dp or {}).get("zdr_endpoints") if isinstance(dp, dict) else None
        if not zdr:
            raise RoutePrefError("--route-pref strict-privacy: no ZDR endpoint is listed for this model (probe it "
                                 "with --intensity 3, or `mll route suggest MODEL_ID --refresh`)")
        keys.update(STRICT)
    elif preset == "same-as-last":
        sb = profile.get(SERVED_FIELD) if profile is not None else None
        if not isinstance(sb, str) or not NAME_RE.fullmatch(sb):
            raise RoutePrefError("--route-pref same-as-last: no stored served_by for this model (a probe with a "
                                 "route preference records it)")
        keys.update({"only": [sb], "allow_fallbacks": False})
    elif preset == PIN:
        serving, other = listed_for_model(profile)
        want = norm(req.pin)
        hit = next((n for n in serving if norm(n) == want), None)
        if hit is None:
            if any(norm(n) == want for n in other):
                raise RoutePrefError(f"--route-pref pin:{req.pin}: the provider no longer serves this model (not "
                                     "among the providers listed for it)")
            if not serving:
                raise RoutePrefError(f"--route-pref pin:{req.pin}: no providers are listed for this model yet (probe "
                                     "it with --intensity 3, or `mll route suggest MODEL_ID --refresh`)")
            close = difflib.get_close_matches(want, [norm(n) for n in serving], n=3, cutoff=0.6)
            names = [next(n for n in serving if norm(n) == c) for c in close]
            hint = f"; did you mean {', '.join(names)}" if names else ""
            raise RoutePrefError(f"--route-pref pin:{req.pin}: not a provider listed for this model{hint}")
        keys.update({"only": [hit], "allow_fallbacks": False})
        preset = f"{PIN}{hit}"
    prov = valid_provider(keys)
    if prov is None:
        raise RoutePrefError("--route-pref: nothing to send")
    return {"provider": prov, "preset": preset}


def effective(explicit: dict | str | None, profile: Any) -> dict | None:
    """The preference a client sends: the explicit one, else the profile's stored one; "none" sends none."""
    if explicit == "none":
        return None
    if isinstance(explicit, dict):
        return explicit
    return stored(profile)


def evidence(pref: dict | None) -> list[Evidence]:
    if not pref:
        return []
    return [Evidence(field=FIELD, value={"provider": pref["provider"], "preset": pref.get("preset")}, confidence=0.9,
                     source=SOURCE, note="chosen with --route-pref; drift and evaluate reuse it "
                                         "(`--route-pref none` clears it)")]


def replace_stored(evidence_list: list[Evidence], explicit: dict | str | None) -> list[Evidence]:
    """An explicit choice replaces the stored one (none removes it); not given keeps it."""
    if explicit is None:
        return list(evidence_list)
    rest = [e for e in evidence_list if e.source != SOURCE]
    return rest + (evidence(explicit) if isinstance(explicit, dict) else [])


# ---------------------------------------------------------------- untrusted names (M6)

def clean_name(v: Any, key: str | None, what: str, notes: list[str]) -> str | None:
    """A provider name from API text: a string, scrubbed with the key in use, NFC, no control or format characters
    (escape_control would change it), 1-64 characters. Anything else is dropped with a finding."""
    if not isinstance(v, str):
        notes.append(f"dropped {what}: provider name not a string")
        return None
    if len(v) > 4 * NAME_CHARS:
        notes.append(f"dropped {what}: provider name longer than {NAME_CHARS} characters")
        return None
    s = unicodedata.normalize("NFC", scrub(v, [key])).strip()
    if escape_control(s) != s:
        notes.append(f"dropped {what}: provider name with control characters")
        return None
    if not s or len(s) > NAME_CHARS:
        notes.append(f"dropped {what}: provider name empty or longer than {NAME_CHARS} characters")
        return None
    return s


def clean_short(v: Any, key: str | None, what: str, notes: list[str], limit: int = 40) -> str | None:
    """A short text value (headquarters, a datacenter, a quantization): the same rule as names, `limit` characters."""
    if not isinstance(v, (str, int)) or isinstance(v, bool):
        notes.append(f"dropped {what}: not a text")
        return None
    s = unicodedata.normalize("NFC", scrub(str(v), [key])).strip() if len(str(v)) <= 4 * limit else None
    if s is None or not s or len(s) > limit or escape_control(s) != s:
        notes.append(f"dropped {what}: control characters, empty or longer than {limit} characters")
        return None
    return s


# ---------------------------------------------------------------- the generation lookup

def generation_path(gen_id: Any) -> str | None:
    return f"/generation?id={gen_id}" if isinstance(gen_id, str) and GEN_ID_RE.fullmatch(gen_id) else None


def read_generation(status: int | None, data: Any, key: str | None, notes: list[str]) -> tuple[str | None, list[str]]:
    """(the provider that served the request, other providers the router tried), both cleaned; (None, []) when not
    reported (any failure: no retry, no wait)."""
    if status != 200 or not isinstance(data, dict) or not isinstance(data.get("data"), dict):
        return None, []
    d = data["data"]
    served = clean_name(d["provider_name"], key, "generation provider_name", notes) if "provider_name" in d else None
    others: list[str] = []
    resp = d.get("provider_responses")
    if isinstance(resp, list):
        for r in resp[:MAX_LINKS]:
            if not isinstance(r, dict):
                continue
            raw = r.get("provider_name", r.get("provider"))
            n = clean_name(raw, key, "generation provider_responses", notes) if raw is not None else None
            if n is not None:
                others.append(n)
    return served, list(dict.fromkeys(others))


def served_evidence(served: str | None) -> list[Evidence]:
    if not served:
        return []
    return [Evidence(field=SERVED_FIELD, value=served, confidence=SERVED_CONF, source=SERVED_SOURCE,
                     note="the provider the router says served the sampling check (a claim by the router)")]


# ---------------------------------------------------------------- findings

def _pinned(pref: dict) -> str | None:
    only = pref.get("only") or []
    if len(only) == 1:
        return only[0]
    order = pref.get("order") or []
    if order and pref.get("allow_fallbacks") is False:
        return order[0]
    return None


def findings(pref: dict | None, served: str | None, others: list[str], policy: Any) -> list[str]:
    """Text findings from this run's preference against what the router reported (names compared normalised, both raw
    names quoted). Each only when its inputs exist."""
    if not pref:
        return []
    out: list[str] = []
    e = lambda s: escape_control(str(s))[:NAME_CHARS]  # noqa: E731
    pin = _pinned(pref)
    if pin and served and norm(pin) != norm(served):
        out.append(f"{FINDING}pinned {e(pin)} but served by {e(served)}")
    if pref.get("allow_fallbacks") is False:
        ref = pin or served
        seen = list(others)
        extra = [n for n in dict.fromkeys(seen) if ref is not None and norm(n) and norm(n) != norm(ref)]
        if extra:
            out.append(f"{FINDING}fallbacks off but another provider seen ({', '.join(e(n) for n in extra)})")
    if pref.get("zdr") is True and served and isinstance(policy, dict) and isinstance(policy.get("zdr_endpoints"),
                                                                                       list):
        names = {norm(z.get("provider")) for z in policy["zdr_endpoints"] if isinstance(z, dict)}
        if norm(served) not in names:
            out.append(f"{FINDING}ZDR asked for but {e(served)} is not listed as a ZDR endpoint for this model")
    return out


def with_routing_findings(ev: list[Evidence], items: list[str]) -> list[Evidence]:
    """`ev` with its `deployment.listing_findings` item's earlier routing findings replaced by `items`."""
    from . import listings
    have = [x for e in ev if e.field == listings.FINDINGS_FIELD and isinstance(e.value, list) for x in e.value]
    keep = [x for x in have if not str(x).startswith(FINDING)] + list(items)
    rest = [e for e in ev if e.field != listings.FINDINGS_FIELD]
    return rest + [listings.findings_evidence(keep)] if keep else rest


def shown(pref: dict) -> str:
    """`pin:Acme` or the keys as compact JSON (escaped): how a reused preference is named on stderr."""
    import json
    return escape_control(pref.get("preset") or json.dumps(pref.get("provider"), sort_keys=True))
