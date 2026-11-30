# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""The free sources (v0.33.0,, recorded shape, of S3; core-internal, D3).

Four keyless listings and mll's own tiers.yaml. A network source reads through `service.RefClient` (origin-bound, no
redirect, no retry, 32 MiB, the nest pre-scan of `endpoint.parse_body`) and returns `Read` (offers, notes, the models
whose earlier rows it keeps, why it stopped). Bodies are untrusted: a wrong structure, or more than `BAD_SHARE` of
rows whose named price keys fail, skips the source whole (`SourceSkipped`: nothing new is stored). Only the named price
keys count (M6): openrouter `prompt`+`completion` (+`request`/`image` when present; `overrides`, `discount` and cache
prices are ignored), hf-router `input`+`output`, deepinfra `input_tokens`+`output_tokens`, sambanova
`prompt`+`completion`. Free means every named side is 0.
"""
from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from typing import Any

from . import FREE_ENDPOINTS_MAX, LIMITS_BYTES, NOT_CHECKED, RECORDED_OPENROUTER, ROUTER_PROVIDER

MAX_ENTRIES = 50_000            # refdata's MAX_MODELS: a sanity cap on one listing
URL_CHARS = 200


@dataclass(frozen=True)
class FreeSource:
    name: str
    endpoint: str | None          # the shipped endpoints.yaml name (None: tiers, whose rows name their own)
    env: str | None               # the URL override (tests and trials only; loopback only, fix round R1)
    licence: str
    attribution: str
    redistributable: bool         # owner O-R (2026-11-27): every shipped source is shareable
    reader: str                   # which reader below


SOURCES: list[FreeSource] = [
    FreeSource("openrouter", "openrouter", "MODELLENS_FREE_OPENROUTER_URL", "OpenRouter terms (public API)",
               "OpenRouter models, endpoints and providers listings (openrouter.ai)", True, "openrouter"),
    FreeSource("hf-router", "hf-router", "MODELLENS_FREE_HF_ROUTER_URL", "Hugging Face terms (public API)",
               "Hugging Face router models listing (router.huggingface.co)", True, "hf-router"),
    FreeSource("deepinfra", "deepinfra", "MODELLENS_FREE_DEEPINFRA_URL", "DeepInfra terms (public API)",
               "DeepInfra models listing (api.deepinfra.com)", True, "deepinfra"),
    FreeSource("sambanova", "sambanova", "MODELLENS_FREE_SAMBANOVA_URL", "SambaNova terms (public API)",
               "SambaNova models listing (api.sambanova.ai)", True, "sambanova"),
    FreeSource("tiers", None, None, "Apache-2.0",
               "ModelLens tiers.yaml (each row cites the provider's own page)", True, "tiers"),
]


def all_sources() -> list[FreeSource]:
    return list(SOURCES)


def by_name(name: str) -> FreeSource | None:
    return next((s for s in all_sources() if s.name == name), None)


def shipped_endpoint(name: str | None):
    """The shipped endpoints.yaml entry (never the user file:)."""
    if not name:
        return None
    from .. import endpoints
    return next((e for e in endpoints.load(user=False)[0] if e.name == name), None)


LOOPBACK = ("127.0.0.1", "::1", "localhost")


def check_override(var: str, url: str) -> str:
    """A `MODELLENS_FREE_*_URL` value (tests and trials only, fix round R1): http(s) to a loopback host, without user
    info, query or fragment; anything else raises ValueError before any request (`free check` would send the key)."""
    from urllib.parse import urlsplit
    why = f"{var} is for tests and trials only: http(s) to a loopback host (127.0.0.1, ::1, localhost); nothing sent"
    from ..detectors.endpoint import raw_url_problem
    if raw_url_problem(url):                      # 0.43.7 (F4): whitespace or a control character anywhere
        raise ValueError(why)
    try:
        u = urlsplit(url)
        host = (u.hostname or "").lower()
        u.port
    except ValueError:
        raise ValueError(why) from None
    if u.scheme not in ("http", "https") or host not in LOOPBACK or u.username is not None or \
            u.password is not None or u.query or u.fragment or "?" in url or "#" in url:
        raise ValueError(why)
    return url


def base_url(endpoint: str | None) -> str | None:
    """The effective base URL of an endpoints.yaml name: a source's override variable when it is set (M8; tests and
    trials only, loopback only: `check_override` raises otherwise), else the shipped entry's URL."""
    for s in all_sources():
        if s.endpoint == endpoint and s.env and os.environ.get(s.env):
            return check_override(s.env, os.environ[s.env]).rstrip("/")
    e = shipped_endpoint(endpoint)
    return e.base_url.rstrip("/") if e else None


def overridden(endpoint: str | None) -> bool:
    return any(s.endpoint == endpoint and s.env and os.environ.get(s.env) for s in all_sources())


def expected_requests(name: str, prev_free: int | None) -> tuple[int, int]:
    """(fewest, most) GETs of a network source's plan part (of S3): openrouter's expected count comes
    from the last good update (else the recording's 13), the guard is the maximum."""
    if name == "openrouter":
        lo = 2 + prev_free if prev_free is not None else RECORDED_OPENROUTER
        return min(lo, 2 + FREE_ENDPOINTS_MAX), 2 + FREE_ENDPOINTS_MAX
    return 1, 1


# ---------------------------------------------------------------- readers
@dataclass
class Read:
    offers: list = field(default_factory=list)
    notes: list = field(default_factory=list)
    carried: set = field(default_factory=set)       # models whose earlier rows stay as they are (not reached)
    stopped: str | None = None                      # why the endpoint step stopped (the run exits 1)
    free_models: int | None = None                  # openrouter: free models in the listing (the next plan's count)


def _price(v: Any) -> Decimal | None:
    """A listed price (a string or a number): finite and >= 0, else None."""
    if isinstance(v, bool) or not isinstance(v, (str, int, float)) or (isinstance(v, str) and len(v) > 40):
        return None
    try:
        d = Decimal(str(v).strip())
    except (InvalidOperation, ValueError):
        return None
    return d if d.is_finite() and d >= 0 else None


def _sides(pricing: Any, required: tuple, optional: tuple = ()) -> dict | None:
    """The named price sides of one row ({key: Decimal}); None when a required key is missing or any named key fails."""
    if not isinstance(pricing, dict):
        return None
    out = {}
    for k in required:
        p = _price(pricing.get(k))
        if p is None:
            return None
        out[k] = p
    for k in optional:
        if k in pricing and pricing[k] is not None:
            p = _price(pricing[k])
            if p is None:
                return None
            out[k] = p
    return out


def _variable(pricing: Any) -> bool:
    """OpenRouter's variable price: prompt and completion both exactly "-1" (its routers, in the R0 record)."""
    return isinstance(pricing, dict) and pricing.get("prompt") == "-1" and pricing.get("completion") == "-1"


def _text(v: Any) -> str | None:
    from ..refdata.validate import clean
    return clean(v, 64) if isinstance(v, str) else None


def _int(v: Any) -> int | None:
    return v if isinstance(v, int) and not isinstance(v, bool) and 0 < v < 2 ** 31 else None


def _url(v: Any) -> str | None:
    from ..detectors.endpoint import escape_control
    from ..secrets import scrub
    if not isinstance(v, str) or not v.startswith("https://") or len(v) > URL_CHARS or any(c.isspace() for c in v):
        return None
    return v if escape_control(scrub(v)) == v else None


def _limits(v: Any, notes: list, mid: str) -> dict | None:
    if v is None:
        return None
    try:
        text = json.dumps(v, sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False)
    except (TypeError, ValueError):
        notes.append(f"{mid}: limits not JSON; dropped")
        return None
    if len(text) > LIMITS_BYTES:
        notes.append(f"{mid}: limits longer than {LIMITS_BYTES} bytes; dropped")
        return None
    from ..secrets import scrub
    return json.loads(scrub(text)) if scrub(text) == text else None


def _name(v: Any, notes: list, what: str) -> str | None:
    from ..providers import ok_name
    from ..routing import clean_name
    n = clean_name(v, None, what, notes)
    return ok_name(n) if n is not None else None


def _entries(body: Any, src: str) -> list:
    from ..refdata.validate import SourceSkipped
    data = body.get("data") if isinstance(body, dict) else None
    if not isinstance(data, list):
        raise SourceSkipped(f"{src}: the listing is not a {{\"data\": [...]}} object (or over 32 MiB); nothing read")
    return data[:MAX_ENTRIES]


def _listing(client, base: str, src: str) -> Any:
    from ..refdata.validate import SourceSkipped
    status, body = client.get(f"{base}/models")
    if status != 200:
        raise SourceSkipped(f"{src}: listing HTTP {status}; nothing read")
    return body


def _bad_share(bad: int, total: int, src: str) -> None:
    from ..refdata.validate import BAD_SHARE, SourceSkipped
    if total and bad / total > BAD_SHARE:
        raise SourceSkipped(f"{src}: {bad} of {total} rows failed their price keys (more than {BAD_SHARE:.0%}); "
                            "nothing read")


def _offer(src: str, endpoint: str, mid: str, provider: str, basis: str, sides: dict | None, **kw) -> dict:
    vals = list((sides or {}).values())
    return {"source": src, "model": mid, "provider": provider, "endpoint": endpoint, "basis": basis,
            "price_in": str(vals[0]) if vals else None, "price_out": str(vals[1]) if len(vals) > 1 else None, **kw}


def _paged(body: Any, notes: list) -> None:
    links = body.get("links") if isinstance(body, dict) else None
    if isinstance(links, dict) and links.get("next") is not None:
        notes.append("listing paged: only the first page read")      # M6: links.next is never followed


def read_openrouter(client, base: str, prev: dict[str, list[dict]]) -> Read:
    """1 listing, 1 providers list, one endpoint list per `:free` model (of S3; FREE_ENDPOINTS_MAX)."""
    from ..refdata.validate import SourceSkipped, ok_id
    out = Read()
    body = _listing(client, base, "openrouter")
    entries = _entries(body, "openrouter")
    _paged(body, out.notes)
    free, routers, zero_other, bad = [], [], 0, 0
    for e in entries:
        mid = e.get("id") if isinstance(e, dict) else None
        if isinstance(mid, str) and mid.startswith("~") and ok_id(mid[1:]):
            continue                    # an alias of another entry (`~author/name-latest`, recorded): never free
        if not ok_id(mid):
            bad += 1
            continue
        if _variable(e.get("pricing")):
            continue                    # a router priced "-1" (variable, recorded): not free, not a failed row
        sides = _sides(e.get("pricing"), ("prompt", "completion"), ("request", "image"))
        if sides is None:
            bad += 1
            continue
        zero = all(v == 0 for v in sides.values())
        if mid.endswith(":free"):
            if zero:
                free.append((e, sides))
            else:
                out.notes.append(f"{mid}: a `:free` id with a non-zero price; not counted")
        elif mid == "openrouter/free" and zero:
            routers.append((e, sides))
        elif zero:
            zero_other += 1
    _bad_share(bad, len(entries), "openrouter")
    if zero_other:
        out.notes.append(f"{zero_other} zero-priced entries not counted (no `:free` id)")
    if len(free) > FREE_ENDPOINTS_MAX:
        raise SourceSkipped(f"listing names {len(free)} free models, more than {FREE_ENDPOINTS_MAX}; not read")
    out.free_models = len(free)
    client.limit = min(client.limit, client.sent + 1 + len(free))      # the guard: exactly the GETs still needed
    for e, sides in routers:
        out.offers.append(_offer("openrouter", "openrouter", e["id"], ROUTER_PROVIDER, "router", sides,
                                 context=_int(e.get("context_length")),
                                 limits=_limits(e.get("per_request_limits"), out.notes, e["id"])))
    if not free:
        return out
    providers, stop = _providers(client, base, out.notes)
    for i, (e, sides) in enumerate(free):
        mid = e["id"]
        listed = {"context": _int(e.get("context_length")),
                  "limits": _limits(e.get("per_request_limits"), out.notes, mid)}
        if stop is not None:
            _not_reached(out, mid, sides, listed, prev, stop)
            continue
        from ..service_probes import model_path
        try:
            a, s = model_path(mid)
        except ValueError:
            out.notes.append(f"{mid}: id not usable in a path; endpoints not requested")
            out.offers.append(_offer("openrouter", "openrouter", mid, f"{NOT_CHECKED} (id not usable in a path)",
                                     "free_id", sides, **listed))
            continue
        status, eb, stop = _get(client, f"{base}/models/{a}/{s}/endpoints")
        if stop is not None:
            out.notes.append(f"endpoint step stopped at {stop} (model {i + 1} of {len(free)}); the models not reached "
                             "keep their provider from the last good update")
            _not_reached(out, mid, sides, listed, prev, stop)
            continue
        if status != 200:
            out.notes.append(f"{mid}: endpoints HTTP {status}; provider not checked")
            out.offers.append(_offer("openrouter", "openrouter", mid, f"{NOT_CHECKED} (HTTP {status})", "free_id",
                                     sides, **listed))
            continue
        out.offers += _endpoint_rows(mid, sides, eb, listed, providers, out.notes)
    out.stopped = stop
    return out


def _get(client, url: str) -> tuple[int | None, Any, str | None]:
    """(status, body, why the step stops): a 429/5xx, a 3xx or a transport error stops it; RequestBudget and plan-only
    breaches pass through (the source stores nothing new)."""
    from .. import hooks
    from ..detectors.endpoint import RequestBudget
    from ..refdata.validate import SourceSkipped
    try:
        status, body = client.get(url)
    except (RequestBudget, hooks.PlanOnly, hooks.PlanOnlyBreach, hooks.LocalOnlyBreach):
        raise
    except SourceSkipped:
        return None, None, "a redirect"
    except Exception as exc:  # noqa: BLE001 — a transport error stops the step; what was read is kept
        return None, None, type(exc).__name__
    if status == 429 or status >= 500:
        return status, body, f"HTTP {status}"
    return status, body, None


def _not_reached(out: Read, mid: str, sides: dict, listed: dict, prev: dict, stop: str) -> None:
    if prev.get(mid):
        out.carried.add(mid)
    else:
        out.offers.append(_offer("openrouter", "openrouter", mid, f"{NOT_CHECKED} (stopped at {stop})", "free_id",
                                 sides, **listed))


def _providers(client, base: str, notes: list) -> tuple[dict, str | None]:
    """{provider name: {slug, data policy}} from `/providers`; a stop reason when it was a 429/5xx/transport error."""
    from ..routing import NAME_RE
    status, body, stop = _get(client, f"{base}/providers")
    if stop is not None:
        notes.append(f"providers list: {stop}; endpoint step not run")
        return {}, stop
    data = body.get("data") if isinstance(body, dict) else None
    if status != 200 or not isinstance(data, list):
        notes.append(f"providers list not read (HTTP {status}); no pins or data policy")
        return {}, None
    out: dict[str, dict] = {}
    for p in data[:4096]:
        if not isinstance(p, dict):
            continue
        name = _name(p.get("name"), [], "providers name")
        if name is None or name in out:
            continue
        slug = p.get("slug")
        pol: dict[str, Any] = {}
        hq = _text(p.get("headquarters"))
        if hq:
            pol["headquarters"] = hq
        dcs = p.get("datacenters")
        if isinstance(dcs, list):
            pol["datacenters"] = [d for d in (_text(x) for x in dcs[:32]) if d]
        for k in ("privacy_policy_url", "terms_of_service_url", "status_page_url"):
            if (u := _url(p.get(k))) is not None:
                pol[k] = u
        out[name] = {"slug": slug if isinstance(slug, str) and NAME_RE.fullmatch(slug) else None, "policy": pol}
    return out, None


def _endpoint_rows(mid: str, sides: dict, body: Any, listed: dict, providers: dict, notes: list) -> list[dict]:
    data = body.get("data") if isinstance(body, dict) else None
    eps = data.get("endpoints") if isinstance(data, dict) else None
    if not isinstance(eps, list) or data.get("id") not in (mid, None):
        notes.append(f"{mid}: endpoint list not readable; provider not checked")
        return [_offer("openrouter", "openrouter", mid, f"{NOT_CHECKED} (endpoint list not readable)", "free_id",
                       sides, **listed)]
    rows, seen = [], set()
    for ep_ in eps[:64]:
        if not isinstance(ep_, dict):
            continue
        name = _name(ep_.get("provider_name"), notes, f"{mid} provider_name")
        es = _sides(ep_.get("pricing"), ("prompt", "completion"), ("request", "image"))
        if name is None or name in seen:
            continue
        if es is None or any(v != 0 for v in es.values()):
            notes.append(f"{mid} via {name}: priced; not counted")
            continue
        seen.add(name)
        facts: dict[str, Any] = {}
        if isinstance(ep_.get("status"), int) and not isinstance(ep_.get("status"), bool):
            facts["status"] = ep_["status"]
        if (q := _text(ep_.get("quantization"))) is not None:
            facts["quantization"] = q
        up = ep_.get("uptime_last_1d")
        if isinstance(up, (int, float)) and not isinstance(up, bool) and 0 <= up <= 100:
            facts["uptime_last_1d"] = up
        if (c := _int(ep_.get("context_length"))) is not None:
            facts["context_length"] = c
        prov = providers.get(name)
        if prov is None:
            notes.append(f"{mid} via {name}: not in the providers list; no pin")
        rows.append(_offer("openrouter", "openrouter", mid, name, "free_id", es, context=listed["context"],
                           limits=listed["limits"], pin=(prov or {}).get("slug"),
                           data_policy=(prov or {}).get("policy") or None, facts=facts or None))
    if not rows:
        notes.append(f"{mid}: no provider listed with a zero price")
        rows.append(_offer("openrouter", "openrouter", mid, "", "free_id", sides, **listed))
    return rows


def read_hf_router(client, base: str, prev: dict) -> Read:
    """`providers[].is_free` true (basis flag), or both token prices 0 (basis price_zero)."""
    from ..refdata.validate import ok_id
    out = Read()
    body = _listing(client, base, "hf-router")
    entries = _entries(body, "hf-router")
    _paged(body, out.notes)
    bad = total = 0
    for e in entries:
        mid = e.get("id") if isinstance(e, dict) else None
        provs = e.get("providers") if isinstance(e, dict) else None
        if not ok_id(mid) or not isinstance(provs, list):
            bad, total = bad + 1, total + 1
            continue
        for p in provs[:64]:
            total += 1
            if not isinstance(p, dict):
                bad += 1
                continue
            sides = _sides(p["pricing"], ("input", "output")) if p.get("pricing") is not None else {}
            if sides is None:
                bad += 1
                continue
            flag = p.get("is_free") is True
            if not flag and not (sides and all(v == 0 for v in sides.values())):
                continue
            name = _name(p.get("provider_name") or p.get("provider"), out.notes, f"{mid} provider") or ""
            facts = {k: v for k, v in (("status", _text(p.get("status"))), ("quantization", _text(p.get(
                "quantization")))) if v}
            out.offers.append(_offer("hf-router", "hf-router", mid, name, "flag" if flag else "price_zero", sides,
                                     context=_int(p.get("context_length")), facts=facts or None))
    _bad_share(bad, total, "hf-router")
    return out


def read_deepinfra(client, base: str, prev: dict) -> Read:
    """`metadata.pricing` with `input_tokens` and `output_tokens` both 0; a model priced only by characters or images
    is not a chat offer."""
    from ..refdata.validate import ok_id
    out = Read()
    body = _listing(client, base, "deepinfra")
    entries = _entries(body, "deepinfra")
    _paged(body, out.notes)
    bad = total = 0
    for e in entries:
        md = e.get("metadata") if isinstance(e, dict) else None
        pr = md.get("pricing") if isinstance(md, dict) else None
        if not isinstance(pr, dict) or "input_tokens" not in pr or "output_tokens" not in pr:
            continue
        total += 1
        mid = e.get("id")
        sides = _sides(pr, ("input_tokens", "output_tokens"))
        if not ok_id(mid) or sides is None:
            bad += 1
            continue
        if all(v == 0 for v in sides.values()):
            out.offers.append(_offer("deepinfra", "deepinfra", mid, "", "price_zero", sides,
                                     context=_int(md.get("context_length"))))
    _bad_share(bad, total, "deepinfra")
    return out


def read_sambanova(client, base: str, prev: dict) -> Read:
    """`pricing` `prompt` and `completion` both 0."""
    from ..refdata.validate import ok_id
    out = Read()
    body = _listing(client, base, "sambanova")
    entries = _entries(body, "sambanova")
    _paged(body, out.notes)
    bad = 0
    for e in entries:
        mid = e.get("id") if isinstance(e, dict) else None
        sides = _sides(e.get("pricing"), ("prompt", "completion")) if isinstance(e, dict) else None
        if not ok_id(mid) or sides is None:
            bad += 1
            continue
        if all(v == 0 for v in sides.values()):
            out.offers.append(_offer("sambanova", "sambanova", mid, "", "price_zero", sides,
                                     context=_int(e.get("context_length"))))
    _bad_share(bad, len(entries), "sambanova")
    return out


def read_tiers(client, base, prev) -> Read:
    from . import tiers
    return Read(offers=tiers.load())


READERS = {"openrouter": read_openrouter, "hf-router": read_hf_router, "deepinfra": read_deepinfra,
           "sambanova": read_sambanova, "tiers": read_tiers}
