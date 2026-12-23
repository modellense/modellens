# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""Read-only catalogue views. Only the `gui` command's own lens (click pass_obj) is
used, through its store's read methods (`get`, `list`, `find_by_target`, `ids_with_prefix`, `history_profiles`; 0.2.4:
`providers`), behind
one lock; no ModelLens or Store is ever constructed here, and nothing is written."""
from __future__ import annotations

import hashlib
import json
import os
import re
import threading
from urllib.parse import urlsplit

import modellens.plugin_api as plugin_api

HEX_PREFIX = re.compile(r"^[0-9a-f]{4,11}$")
ID_LEN = 12
SIG_SOURCES = ("keyless:nokey-", "keyless:nf-")


def clean_location(url) -> str:
    """scheme://host[:port]/path: no user info, query or fragment. Text without a scheme is returned as is.
    0.18.2: the scheme's default port is never added (and an explicit default one is dropped), so a re-probe or a
    copied command from the page uses the stored base, not a second spelling of it."""
    s = str(url or "")
    if "://" not in s:
        return s
    try:
        u = urlsplit(s)
        port = u.port if u.port != DEFAULT_PORTS.get(u.scheme.lower()) else None
        host = u.hostname or ""
    except ValueError:
        return "(unreadable URL)"
    if ":" in host:
        host = f"[{host}]"
    return f"{u.scheme.lower()}://{host}{f':{port}' if port else ''}{u.path}"


DEFAULT_PORTS = {"http": 80, "https": 443}


def norm_url(url) -> str | None:
    """0.17.0 (review M5d): a base URL as one comparable string, from the stored text only (no DNS, no file
    system): scheme lower-case, host IDNA-encoded and lower-case, the scheme's default port dropped (http 80, https 443),
    one trailing `/` dropped, path and query case kept, user info and fragment never kept. None when it is not a URL."""
    s = str(url or "")
    if "://" not in s:
        return None
    try:
        u = urlsplit(s)
        host = u.hostname or ""
        port = u.port
    except ValueError:
        return None
    scheme = u.scheme.lower()
    if not scheme or not host:
        return None
    try:
        host = host.encode("idna").decode("ascii").lower()
    except UnicodeError:
        host = host.lower()
    if ":" in host:
        host = f"[{host}]"
    path = u.path[:-1] if u.path.endswith("/") else u.path
    keep = f":{port}" if port is not None and port != DEFAULT_PORTS.get(scheme) else ""
    return f"{scheme}://{host}{keep}{path}" + (f"?{u.query}" if u.query else "")


def _count(v) -> int:
    return v if isinstance(v, int) and not isinstance(v, bool) and v >= 0 else 0


def _field_count(p) -> int:
    """0.18.2 (R2): distinct fields with evidence in a stored profile; 0 when it is missing or unreadable."""
    try:
        return len({e.field for e in p.evidence}) if p is not None else 0
    except (AttributeError, TypeError):
        return 0


def endpoint_key(location) -> str | None:
    """0.41.0: the core's `endpoint_base_key` (style-free: a full chat URL counts as its base, so `…/v1`
    and `…/v1/chat/completions` are one endpoint), else `location_key` on an older core."""
    fn = getattr(plugin_api, "endpoint_base_key", None)
    if fn is not None:
        return fn(location)
    lk = getattr(plugin_api, "location_key", None)
    return lk(location) if lk is not None else None


def duplicate_sets(rows: list[dict]) -> list[dict]:
    """0.17.0 (review M5): sets of >= 2 catalogue rows with the same kind and target, from stored values only.
    Endpoints: the same `norm_url` base and the same model hint (None only with None); files: the same stored location
    string. `kept` = 0.18.2 (R2, owner): the member with the most distinct evidence fields (`fields`, user corrections
    included; unreadable = 0), ties by the newest creation (`created_at`, then the larger model ID), never `updated_at`;
    members with a child in the catalogue are `held` (remove would refuse them); `remove` = the rest, in that order.
    rows: {model_id, kind, location, model_hint, created_at, parent_model_id, lineage_refs, fields}."""
    groups: dict = {}
    for r in rows:
        if r.get("kind") == "endpoint":
            base = endpoint_key(r.get("location")) or norm_url(r.get("location"))   # 0.41.0: a chat URL = its base
            if base is None:
                continue
            key = ("endpoint", base, r.get("model_hint") or None)
        else:                                # 0.18.1 (C2): files by location and model hint too
            key = (str(r.get("kind")), str(r.get("location") or ""), r.get("model_hint") or None)
            if not key[1]:
                continue
        groups.setdefault(key, []).append(r)
    parents = {r.get("parent_model_id") for r in rows if r.get("parent_model_id")}
    parents |= {ref for r in rows for ref in (r.get("lineage_refs") or ())}         # 0.18.1 (C2): both fields
    out = []
    for key, members in groups.items():
        if len(members) < 2:
            continue
        members = sorted(members, key=lambda r: (_count(r.get("fields")), str(r.get("created_at") or ""), r["model_id"]),
                         reverse=True)
        kept = members[0]["model_id"]
        held = [m["model_id"] for m in members[1:] if m["model_id"] in parents]
        label = key[1] + (f" · {key[2]}" if key[2] else "")
        out.append({"kind": key[0], "label": label, "model_hint": key[2], "kept": kept,
                    "fields": {m["model_id"]: _count(m.get("fields")) for m in members},
                    "members": [m["model_id"] for m in members], "held": held,
                    "remove": [m["model_id"] for m in members[1:] if m["model_id"] not in held]})
    out.sort(key=lambda d: (d["kind"], d["label"]))
    return out


class Reads:
    def __init__(self, lens, lock: threading.Lock | None = None):
        self.store = lens.store
        self.lock = lock or threading.Lock()

    def models(self) -> list[dict]:
        with self.lock:
            rows = self.store.list()
        return [{"id": r["id"], "kind": r["kind"], "family": r["family"], "name": r["name"],
                 "location": clean_location(r["location"]), "updated_at": r["updated_at"]} for r in rows]

    def ids(self) -> set:
        with self.lock:
            return {r["id"] for r in self.store.list()}

    def resolve(self, value: str, metavar=None) -> str:
        """A hand-typed ID prefix → the full ID, by the CLI's rule: an exact ID; a URL, or an existing path
        where the argument takes one, stays; else a unique 4-11 hex prefix (stripped, lower-cased). Anything else, an
        ambiguous prefix included, is passed through for the CLI to refuse."""
        if not isinstance(value, str) or "://" in value:
            return value
        if "PATH" in re.findall(r"[A-Z_]+", str(metavar or "")) and os.path.exists(value):
            return value
        with self.lock:
            if self.store.get(value) is not None:
                return value
            v = value.strip().lower()
            if len(v) == ID_LEN and self.store.get(v) is not None:
                return v
            if not HEX_PREFIX.fullmatch(v):
                return value
            rows = self.store.ids_with_prefix(v)
        return rows[0]["id"] if len(rows) == 1 else value

    def list_values(self) -> dict:
        """0.2.4: the stored values pick-lists offer, through one more store read method
        (`providers`): provider names and stored families."""
        with self.lock:
            provs, _ = self.store.providers()
            rows = self.store.list()
        return {"providers": [p.get("name") for p in provs],
                "families": sorted({r["family"] for r in rows if r.get("family")})}

    def free_providers(self) -> list:
        """0.4.2 (G7, core C4): the stored free offers' provider names, through `plugin_api.free_providers()` (read-only,
        creates nothing); [] on a core without it."""
        import modellens.plugin_api as plugin_api
        fn = getattr(plugin_api, "free_providers", None)
        try:
            return list(fn()) if fn is not None else []
        except Exception:  # noqa: BLE001 — a pick-list never fails the page
            return []

    def prompt_sets(self) -> list:
        """0.19.0 (contract v0.44.0): the stored prompt sets' names through `plugin_api.prompt_set_names()` (read-only,
        no text); [] on a core without it or when it fails."""
        fn = getattr(plugin_api, "prompt_set_names", None)
        try:
            rows = list(fn()) if fn is not None else []
        except Exception:  # noqa: BLE001 — a pick-list never fails the page
            return []
        return [r.get("name") for r in rows if isinstance(r, dict) and isinstance(r.get("name"), str)]

    def corrections(self, pid: str) -> int:
        """0.17.0 (review M5c): how many user corrections (`refine --set`) the profile carries."""
        with self.lock:
            p = self.store.get(pid)
        user = plugin_api.refine.USER
        return 0 if p is None else sum(1 for e in p.evidence if e.source == user)

    def fields(self, pid: str) -> int:
        """0.18.3 (E4): distinct evidence fields of a stored profile (the Deduplicate measure); 0 when missing."""
        with self.lock:
            p = self.store.get(pid)
        return _field_count(p)

    def stored_auth(self, pid: str):
        with self.lock:
            p = self.store.get(pid)
        return None if p is None else p.get("deployment.auth")

    def keyless_result(self, base_url: str, model, since: str, style: str | None = None) -> dict | None:
        """Revision m9: the profile a keyless check wrote, only when its newest history row is not older than the
        check's start (`since`, ISO UTC); None otherwise."""
        with self.lock:
            p = self.store.find_by_target("endpoint", base_url, model or None, api_style=style)
            if p is None:
                return None
            rows = self.store.history_profiles(p.id, limit=1)
        if not rows or str(rows[0][0]) < since:
            return None
        sigs = keyless_sigs(p)
        listed = p.get("deployment.available_models")
        listing = {}
        for e in p.evidence:
            if str(e.source).startswith("listing:"):
                listing[e.field] = p.get(e.field, e.value)
        auth = p.get("deployment.auth")
        return {"profile_id": p.id, "auth": auth, "signatures": sigs, "listing_public": auth == "public listing",
                "model_listed": (model in listed) if (model and isinstance(listed, list)) else None,
                "listing": listing}


def keyless_sigs(p) -> list[str]:
    """The stored keyless signature rule ids (`keyless:nokey-*`, `keyless:nf-*` sources), sorted: what W2 compares."""
    return sorted({e.source.split(":", 1)[1] for e in p.evidence if str(e.source).startswith(SIG_SOURCES)})


# 0.28.0: an endpoint profile with no name and no model hint whose stored deployment.auth is
# the core's "public listing" (endpoint.AUTH_VALUES[0]) is shown as "public listing": a display label, never written
PUBLIC_LISTING = "public listing"


def display_label(p) -> str | None:
    # 0.38.0 (browser check): an opaque file with no name shows its file name, not its model ID (a display label only)
    if p is not None and p.target.kind == "file" and not p.get("identity.name") and _opaque(p):
        return os.path.basename(str(p.target.location))[:120] or None
    if p is None or p.target.kind != "endpoint" or p.target.model_hint or p.get("identity.name"):
        return None
    return PUBLIC_LISTING if p.get("deployment.auth") == PUBLIC_LISTING else None


def display_id(p) -> str | None:
    """0.43.0 (core C): what tells one "public listing" from another: host[:port] and path
    of the cleaned location, without the usual `/v1`; a bare root reads `host/`, so two bases of one host stay apart. Only
    for a profile with that label; shown, never stored."""
    if display_label(p) != PUBLIC_LISTING:
        return None
    loc = clean_location(p.target.location)
    if "://" not in loc:
        return None
    host, _, path = loc.split("://", 1)[1].partition("/")
    path = path.rstrip("/")
    return host if path == "v1" else f"{host}/{path}"


def _verdicts(p) -> dict:
    """0.31.0: `{"verdicts": {"answering", "exposure"}}` through `plugin_api.profile_verdicts` (core
    0.50.0, read-only, never raises); `{}` on an older core without it (capability check, no version string)."""
    fn = getattr(plugin_api, "profile_verdicts", None)
    if fn is None:
        return {}
    try:
        v = fn(p)
    except Exception:  # noqa: BLE001 — a summary for display: never a failed model read
        return {}
    return {"verdicts": v} if isinstance(v, dict) else {}


# ---------------------------------------------------------------- 0.2.0: the workbench's reads
ID_RE = re.compile(r"^[0-9a-f]{12}$")
MAX_EVIDENCE = 500
MAX_SAMPLES = 500
MAX_LOG = 1000


class NotInCatalogue(LookupError):
    """404 "not in this catalogue" (or another named thing that is not there)."""


def _ref_vendor(p) -> str | None:
    """0.7.0: the vendor of the stored reference model (`deployment.reference_model` ref_id "vendor/…")."""
    v = p.get("deployment.reference_model") if p is not None else None
    rid = v.get("ref_id") if isinstance(v, dict) else None
    if isinstance(rid, str) and "/" in rid and not rid.startswith("/"):
        return rid.split("/", 1)[0][:64]
    return None


def _lineage(p) -> tuple[str | None, str | None]:
    for f in ("lineage.parent", "lineage.base_profile"):
        v = p.get(f)
        if isinstance(v, str) and v:
            return v, f
    return None, None


def _lineage_refs(p) -> tuple:
    """0.18.1 (row C2): every profile this one names as its parent, through either lineage field (remove refuses a
    profile any child names, whichever field)."""
    out = []
    for f in ("lineage.parent", "lineage.base_profile"):
        v = p.get(f)
        if isinstance(v, str) and v and v not in out:
            out.append(v)
    return tuple(out)


def _badges(p, rules, runs) -> tuple[list[str], dict]:
    """Map view markers from one profile: indicators present, drift detected, watchlist hit.
    Each is a flag for a closer look, never a verdict. Also the profile's own part of the "special" categories
    (`_special`): a linked free offer, measured media support, watchlist categories."""
    out = []
    ind = p.get("deployment.rogue_indicators")
    if isinstance(ind, list) and any(isinstance(x, dict) for x in ind):
        out.append("indicators")
    d = p.get("deployment.drift")
    if isinstance(d, list) and d:
        out.append("drift")
    cats: list[str] = []
    if rules is not None:
        try:
            for it in plugin_api.watchlist_items(p, rules, runs=runs):
                if it.get("category") not in cats:
                    cats.append(it.get("category"))
        except Exception:                # a bad rule must not break the catalogue
            pass
    if cats:
        out.append("watchlist")
    ms = p.get("deployment.media_support")
    media = sorted(k for k, v in ms.items() if k.endswith("-in") and isinstance(v, dict) and v.get("status") == "supported") \
        if isinstance(ms, dict) else []
    return out, {"free": isinstance(p.get("deployment.free_offer"), dict), "media": media, "watch": cats}


# "special" categories (Special view, map cluster): evidence for a closer look, never a verdict. Order = priority
# for the map's one-cluster-per-model grouping.
# 0.35.0 (core 0.54.0): `nokey_listing` (the models listing answered without a key); the same order and
# labels as the core's `special.ORDER`, which decides the categories when `plugin_api.special_categories` is there
# 13:50-13:53: "Anonymous" (no credentials at all) and "Free" (no cost) are the only two words shown
# and never mixed; nokey_listing stays in the data and is never offered as a filter (specialcat.js)
SPECIAL = (("nokey_media", "Anonymous"), ("nokey_chat", "Anonymous"),
           ("nokey_listing", "Lists models without a key"), ("free", "Free"),
           ("watch:abliterated", "watchlist: abliterated / uncensored"), ("watch:cyber", "watchlist: cyber"),
           ("watch:reported", "watchlist: reported"), ("watch:weak_guardrails", "watchlist: weak guardrails"),
           ("watch:resale", "watchlist: resale"), ("watch:weight_edited", "watchlist: weight-edited"))


def _base(location, style="openai") -> str | None:
    import modellens.plugin_api as plugin_api
    try:
        return plugin_api.endpoint.request_base(location, style or "openai") if location else None
    except Exception:
        return None


# 0.19.2 (G3): the last good special_context() and its stamp. Module-level, no lock: two readers racing both read and
# the later one's result stays, which is the same value for the same stamp (a benign race).
_SPECIAL_CACHE: dict = {}


def _special_stamp():
    try:
        return (str(plugin_api.mll_home()), plugin_api.watchlist_stamp(), plugin_api.host_stamp())
    except Exception:  # noqa: BLE001 — no stamp: no caching
        return None


def _special_context() -> dict:
    """What the per-request part of `_special` needs (0.12.0: through `plugin_api.special_context()`, read-only): the
    request bases of known endpoints that take no key, and the current Free-store offers by (request base, model id).
    0.19.2 (G3): cached by `(watchlist_stamp(), host_stamp())` (os.stat only: free.sqlite + -wal, the user's
    endpoints.yaml); a changed stamp re-reads. A fallback (exception) or a read with warnings is never cached: a busy
    read followed by a writer's rollback leaves the stamp as it was. The shipped endpoints.yaml changes only with an
    upgrade (a restart)."""
    stamp = _special_stamp()
    hit = _SPECIAL_CACHE.get("entry")
    if stamp is not None and hit is not None and hit[0] == stamp:
        return hit[1]
    try:
        ctx = plugin_api.special_context()
    except Exception:  # noqa: BLE001 — a broken source never fails the catalogue
        return {"nokey": set(), "offers": {}, "digest": ""}
    if stamp is not None and not ctx.get("warnings"):
        _SPECIAL_CACHE["entry"] = (stamp, ctx)
    return ctx


def _special(r, prof: dict, badges: list[str], sctx: dict) -> list[str]:
    """The model's special categories, in `SPECIAL` order."""
    have = set()
    base = _base(r["location"]) if r["kind"] == "endpoint" else None
    hint = r.get("model_hint") if hasattr(r, "get") else None
    if prof.get("free") or (base and ((base, hint) in sctx["offers"] or (base, "all") in sctx["offers"])):
        have.add("free")
    if base and base in sctx["nokey"]:
        have.add("nokey_chat")
        if prof.get("media"):
            have.add("nokey_media")
    for c in prof.get("watch") or []:
        have.add("watch:" + str(c))
    return [k for k, _ in SPECIAL if k in have]


def _core_special(p, sctx: dict, rules, runs) -> list[dict] | None:
    """0.35.0 (core 0.54.0): the profile's special categories through `plugin_api.special_categories`
    (the core's one rule set: [{id, label, reason, source}]); None on an older core without it (capability check: the
    caller keeps the old rule). `rules` None (a watchlist that cannot load) passes an empty rule set, so the core does not
    read it again for every profile."""
    fn = getattr(plugin_api, "special_categories", None)
    if fn is None or p is None:
        return None
    try:
        cats = fn(p, sctx, rules if rules is not None else {}, runs)
    except Exception:  # noqa: BLE001 — a summary for display: never a failed catalogue
        return []
    return [{"id": str(c["id"]), "label": str(c.get("label") or c["id"]), "reason": str(c.get("reason") or "")}
            for c in cats or [] if isinstance(c, dict) and isinstance(c.get("id"), str)]


def _opaque(p) -> bool:
    """0.38.0 (core): True for an opaque file profile (`plugin_api.opaque_row` gives a row); False on an
    older core without the accessor (capability check) or for any other profile."""
    fn = getattr(plugin_api, "opaque_row", None)
    return fn is not None and p is not None and fn(p) is not None


def _inputs(p) -> list | None:
    """0.35.0 (core 0.54.0): `plugin_api.profile_inputs` ([{kind, state, source}], derived at read time,
    never stored); None on an older core without it (capability check)."""
    fn = getattr(plugin_api, "profile_inputs", None)
    if fn is None or p is None:
        return None
    try:
        items = fn(p)
    except Exception:  # noqa: BLE001
        return []
    return [{"kind": str(i["kind"]), "state": str(i["state"]), "source": str(i.get("source") or "")}
            for i in items or [] if isinstance(i, dict) and isinstance(i.get("kind"), str) and i.get("state") in ("yes", "no")]


def _refdata_stamp():
    """0.35.0: what `profile_inputs` reads besides the profile (refdata.sqlite and its -wal/-journal): `os.stat` only,
    like `plugin_api.watchlist_stamp()`, so a `refdata update` refreshes the cached rows' inputs. Nothing is opened."""
    try:
        base = os.path.join(str(plugin_api.mll_home()), "refdata.sqlite")
    except Exception:  # noqa: BLE001
        return None
    out = []
    for suffix in ("", "-wal", "-journal"):
        try:
            s = os.stat(base + suffix)
            out.append((suffix, s.st_mtime_ns, s.st_size, s.st_ino))
        except OSError:
            out.append((suffix, None))
    return tuple(out)


class _Target:
    kind = "endpoint"

    def __init__(self, location):
        self.location = location


class _Row:
    """The two attributes `endpoint_saved_counts` reads of a profile (target.kind, target.location), from a store
    `list()` row: no profile is loaded for a count."""

    def __init__(self, location):
        self.target = _Target(location)


def saved_endpoint_rows(store, lock, endpoints: list[dict]) -> tuple[dict | None, list | None]:
    """0.35.0: ({location_key: saved endpoint profiles there} through `plugin_api.endpoint_saved_counts`,
    the "Saved endpoints" rows: [{location, location_key, saved}] for the keys no listed endpoint has), or (None, None) on
    an older core. Only the store's `list` is read (kind and location of each row), under the one lock."""
    count = getattr(plugin_api, "endpoint_saved_counts", None)
    key = endpoint_key if getattr(plugin_api, "location_key", None) is not None else None
    if count is None or key is None:
        return None, None
    with lock:
        rows = store.list()
    # the cleaned location (no user info, query or fragment) is what the page ever sees, so it is what is counted
    locs = [clean_location(r["location"]) for r in rows if r["kind"] == "endpoint"]
    counts = count([_Row(loc) for loc in locs])
    listed = {key(clean_location(e.get("base_url"))) for e in endpoints}
    shown: dict = {}
    base = getattr(plugin_api, "location_key", None)
    for loc in locs:
        k = key(loc)
        if not k or k in listed:
            continue
        # 0.41.0 (work check 2026-12-15): the row shows, and Save writes, the base: a stored spelling that is a base,
        # else the base key itself (a URL: the chat path cut, default port and trailing `/` dropped), never a chat URL
        is_base = base is not None and base(loc) == k
        if k not in shown or (is_base and shown[k] == k):
            shown[k] = loc if is_base else k
    saved = [{"location": loc, "location_key": k, "saved": int(counts.get(k, 0))} for k, loc in shown.items()]
    suggest = getattr(plugin_api, "endpoint_suggestions", None)       # core 0.60.0: Save to endpoints.yaml
    if suggest is not None and saved:
        with lock:
            sug = suggest(store)
        for r in saved:
            g = sug.get(r["location_key"])
            if isinstance(g, dict):
                r["suggest"] = {k: g.get(k) for k in ("name", "api_style", "auth", "problem")}
    saved.sort(key=lambda x: (-x["saved"], x["location"]))
    return counts, saved


def _editable(field: str, p) -> dict:
    """Owner (2026-11-29): inline editing. `user`: the field carries the user's correction (Revert drops it);
    `editable`: `mll refine --set` takes it (never security/exposure findings or the derived-only fields); `locked`:
    why not, in the core's words."""
    import modellens.plugin_api as plugin_api
    r = plugin_api.refine
    user = any(e.source == r.USER and e.field == field for e in p.evidence)
    if field.startswith(r.NO_USER_OVERRIDE):
        return {"user": user, "editable": False, "locked": "a measurement no user correction overrides"}
    if field in r.DERIVED_ONLY:
        return {"user": user, "editable": False, "locked": "derived from stored evidence on every rebuild"}
    # 0.38.0: the measured-only fields (listing paths, reply models, TLS, custom prompts, an opaque file's size, hash,
    # entropy and flag): `refine` refuses them, so the page offers no edit (it did, then refine exited 2)
    if field in getattr(r, "MEASURED_ONLY", ()) or field.startswith(tuple(getattr(r, "MEASURED_ONLY_PREFIXES", ()))):
        return {"user": user, "editable": False, "locked": "a measurement: probe or scan again to change it"}
    return {"user": user, "editable": True}


def _watch_rules():
    """(rules, compiled runs, digest) of the watchlist (shipped + overlay), or (None, None, "") when it cannot load
    (0.12.0: `plugin_api.watchlist_rules()`)."""
    try:
        return plugin_api.watchlist_rules()
    except Exception:  # noqa: BLE001
        return None, None, ""


HOST_BASIS = {"page": "from its own page", "listing": "from its model list", "known": "general knowledge"}


def _host_groups(locations) -> dict | None:
    """0.48.0 (core C): `plugin_api.host_groups`'s document for these cleaned locations, or None (older core)."""
    fn = getattr(plugin_api, "host_groups", None)
    return None if fn is None else fn(locations)


def _host_why(h: dict) -> str | None:
    """"OpenRouter: one interface to many hosts (from its own page)"; None for a host without a row."""
    if not h.get("groups"):
        return None
    note = "from your host_groups.yaml" if h.get("source") == "user" else HOST_BASIS.get(h.get("basis"))
    return str(h.get("name")) + (f": {h['why']}" if h.get("why") else "") + (f" ({note})" if note else "")


def _source_method(source) -> str:
    return str(source or "").split(":", 1)[0]


def page_args(offset, limit, *, default: int, hi: int) -> tuple[int, int]:
    """(offset, limit) checked: integers, offset >= 0, 1 <= limit <= hi; ValueError names the bad one."""
    def num(name, v, d):
        if v is None:
            return d
        try:
            n = int(v)
        except (TypeError, ValueError):
            raise ValueError(f"{name} must be an integer") from None
        return n
    o, n = num("offset", offset, 0), num("limit", limit, default)
    if o < 0:
        raise ValueError("offset must be 0 or more")
    if not 1 <= n <= hi:
        raise ValueError(f"limit must be 1..{hi}")
    return o, n


def _job_view(j: dict) -> dict:
    res = j.get("result") if isinstance(j.get("result"), dict) else {}
    return {"job_id": j.get("id"), "model_id": j.get("profile_id"), "modifier": j.get("modifier"),
            "status": j.get("status"), "progress": j.get("progress"), "message": j.get("message"),
            "params": j.get("params"), "created_at": j.get("created_at"), "updated_at": j.get("updated_at"),
            "child_model_ids": list(res.get("registered") or []) if isinstance(res, dict) else [],
            "error": res.get("error") if isinstance(res, dict) else None}


class Workbench:
    """The 0.2.0 read views, on the same store and lock as `Reads` (O2): only store read methods (`list`, `get`,
    `history_profiles`, `ids_with_prefix`, `removal_children`, `list_evals`, `get_eval`, `list_jobs`, `get_job`), each
    call under the one lock; nothing is written. The lineage map is cached per (model_id, updated_at)."""

    def __init__(self, reads: Reads, keys=lambda: []):
        self.reads = reads
        self.keys = keys
        self._lin: dict[str, tuple] = {}    # id -> (updated_at, parent, field, vendor, watchlist digest, badges)
        self._opq: dict[str, tuple] = {}    # 0.38.0: id -> (updated_at, opaque row or None)
        self._cache_lock = threading.Lock()

    @property
    def store(self):
        return self.reads.store

    @property
    def lock(self):
        return self.reads.lock

    def _get(self, pid: str):
        with self.lock:
            p = self.store.get(pid)
        if p is None:
            raise NotInCatalogue("not in this catalogue")
        return p

    # ---- 0.38.0 (core, review 4): Discover → Unreadable models
    def opaque(self) -> dict:
        """Rows from `plugin_api.opaque_row` over the stored profiles (stored values only, no file access), cached per
        profile by `updated_at`; {"available": False} with a core that lacks the accessor."""
        row_of = getattr(plugin_api, "opaque_row", None)
        if row_of is None:
            return {"available": False, "rows": []}
        with self.lock:
            rows = [r for r in self.store.list() if r["kind"] == "file"]
        out = []
        with self._cache_lock:
            ids = {r["id"] for r in rows}
            for k in [k for k in self._opq if k not in ids]:
                del self._opq[k]
            for r in rows:
                hit = self._opq.get(r["id"])
                if hit is None or hit[0] != r["updated_at"]:
                    with self.lock:
                        p = self.store.get(r["id"])
                    hit = (r["updated_at"], row_of(p) if p is not None else None)
                    self._opq[r["id"]] = hit
                if hit[1] is not None:
                    out.append(dict(hit[1], location=clean_location(hit[1]["location"]),
                                    folder=clean_location(hit[1]["folder"])))
        return {"available": True, "rows": out, "home": os.path.expanduser("~")}

    # ---- catalogue
    def catalogue(self) -> dict:
        with self.lock:
            rows = self.store.list()
        ids = {r["id"] for r in rows}
        newest = max((str(r["updated_at"]) for r in rows), default="")
        rules, runs, wdig = _watch_rules()
        sctx = _special_context()
        ckey = (sctx.get("digest"), _refdata_stamp())
        labels = dict(SPECIAL)
        hgs = _host_groups({clean_location(r["location"]) for r in rows if r["kind"] == "endpoint"})      # 0.48.0
        out = []
        with self._cache_lock:
            for k in [k for k in self._lin if k not in ids]:
                del self._lin[k]
            for r in rows:
                hit = self._lin.get(r["id"])
                if hit is None or hit[0] != r["updated_at"] or hit[4] != wdig or hit[12] != ckey:
                    with self.lock:
                        p = self.store.get(r["id"])
                    par, field = _lineage(p) if p is not None else (None, None)
                    bp = _badges(p, rules, runs) if p is not None else ([], {})
                    hit = (r["updated_at"], par, field, _ref_vendor(p), wdig, bp[0], bp[1],
                           p.target.model_hint if p is not None else None,
                           p.created_at if p is not None else None,         # 0.17.0: duplicates keep the newest created
                           _lineage_refs(p) if p is not None else (),       # 0.18.1 (C2): every lineage field
                           _field_count(p),                                 # 0.18.2 (R2): duplicates keep the richest
                           display_label(p),                                # 0.28.0 (D9, review m4): decided here
                           ckey,                                            # 0.35.0: special context + refdata stamp
                           _core_special(p, sctx, rules, runs),             # 0.35.0 (S4): None = the old rule
                           _inputs(p),                                      # 0.35.0 (S5)
                           _opaque(p),                                      # 0.38.0 (core)
                           display_id(p))                                   # 0.43.0: which public listing
                    self._lin[r["id"]] = hit
                out.append({"model_id": r["id"], "kind": r["kind"], "family": r["family"], "name": r["name"],
                            "location": clean_location(r["location"]), "updated_at": r["updated_at"],
                            "created_at": hit[8],          # 0.32.0: the stored first-save time (the list's Added sort)
                            "parent_model_id": hit[1], "parent_field": hit[2],
                            "parent_missing": bool(hit[1]) and hit[1] not in ids})
                if hit[3]:                       # 0.7.0 (N4): the monogram's fallback, only when there is one
                    out[-1]["vendor"] = hit[3]
                if len(hit) > 11 and hit[11]:    # 0.28.0 (D9): the display label, only when the rule holds
                    out[-1]["display_label"] = hit[11]
                if len(hit) > 16 and hit[16]:
                    out[-1]["display_id"] = hit[16]
                if len(hit) > 15 and hit[15]:    # 0.38.0: an opaque file (no Weights tab, the map's "?" badge)
                    out[-1]["opaque"] = True
                badges = list(hit[5]) + (["parent_removed"] if out[-1]["parent_missing"] else []) \
                    + (["opaque"] if out[-1].get("opaque") else [])
                if badges:                       # map view markers (experimental)
                    out[-1]["badges"] = badges
                if hit[13] is not None:          # 0.35.0 (S4): the core's rule set, each category with its reason
                    spec = [x["id"] for x in hit[13]]
                    for x in hit[13]:
                        labels.setdefault(x["id"], x["label"])
                    if spec:
                        out[-1]["special_why"] = {x["id"]: x["reason"] for x in hit[13]}
                else:
                    spec = _special({"location": r["location"], "kind": r["kind"], "model_hint": hit[7]}, hit[6], badges, sctx)
                if spec:                         # Special view and the map's Special cluster
                    out[-1]["special"] = spec
                if hit[14]:                      # 0.35.0 (S5): the input kinds, only when something is known
                    out[-1]["inputs"] = hit[14]
                if r["kind"] == "endpoint":   # 0.35.0: the Endpoints view's "saved" filter; 0.41.0: the base's key
                    k = endpoint_key(clean_location(r["location"]))
                    if k:
                        out[-1]["location_key"] = k
                    hg = hgs and hgs["hosts"].get(out[-1]["location"])      # 0.48.0: [] = not classified
                    if hg:
                        out[-1]["host_groups"] = ["local"] if hg["local"] else hg["groups"]
                        if why := _host_why(hg):
                            out[-1]["host_why"] = why
        # 0.17.0: duplicate sets from the stored values of these rows (no file-system access)
        hints = {k: (v[7], v[8]) for k, v in self._lin.items()}
        locs = {r["id"]: r["location"] for r in rows}
        lin_refs = lambda pid: (self._lin.get(pid) or ())[9] if len(self._lin.get(pid) or ()) > 9 else ()  # noqa: E731
        n_fields = lambda pid: (self._lin.get(pid) or ())[10] if len(self._lin.get(pid) or ()) > 10 else 0  # noqa: E731
        dups = duplicate_sets([{"model_id": m["model_id"], "kind": m["kind"], "location": locs.get(m["model_id"]),
                                "model_hint": hints.get(m["model_id"], (None, None))[0],
                                "created_at": hints.get(m["model_id"], (None, None))[1],
                                "parent_model_id": m["parent_model_id"],
                                "lineage_refs": lin_refs(m["model_id"]), "fields": n_fields(m["model_id"])}
                               for m in out])
        dup_of = {pid: (i, d) for i, d in enumerate(dups) for pid in d["members"]}
        for m in out:
            hit = dup_of.get(m["model_id"])
            if hit is not None:
                i, d = hit
                m["dup"] = {"set": i, "kept": m["model_id"] == d["kept"], "held": m["model_id"] in d["held"]}
        # 0.3.0 (review M6): provider links, read on every request (they change without a profile
        # save), and the home folder for the tree's `~`
        links = self.provider_links()
        for m in out:
            if m["kind"] == "endpoint" and m["model_id"] in links:
                m["provider"] = links[m["model_id"]]
        digest = hashlib.sha256(json.dumps(sorted((k, v["name"], v["kind"]) for k, v in links.items())).encode())
        doc = {"version": f"{len(rows)}:{newest}:{digest.hexdigest()[:12]}:{wdig}:{sctx['digest']}", "models": out,
               "home": os.path.expanduser("~"), "special": [{"id": k, "label": v} for k, v in labels.items()],
               "duplicates": dups}
        if hgs:                                  # 0.48.0: the groups' labels and help, and a refused user file
            doc["version"] += ":" + hgs["digest"]
            doc["host_groups"] = hgs["groups"]
            if hgs["warnings"]:
                doc["host_group_note"] = "; ".join(hgs["warnings"])
        return doc

    def provider_links(self) -> dict:
        """{profile id: {name, kind}} through the store's provider reads: the hop-0 link, else the lowest hop."""
        best: dict = {}
        with self.lock:
            provs, _ = self.store.providers()
            for p in provs:
                row, links = self.store.provider(p["name"])
                if row is None:
                    continue
                for ln in links:
                    pid, hop = ln.get("profile_id"), ln.get("hop") or 0
                    if pid not in best or hop < best[pid][0]:
                        best[pid] = (hop, {"name": row["name"], "kind": row["kind"]})
        return {k: v[1] for k, v in best.items()}

    # ---- one model
    def model(self, pid: str) -> dict:
        p = self._get(pid)
        fields = [{"field": name, "value": fr.value, "confidence": fr.confidence, "sources": list(fr.sources),
                   "conflicts": [{"value": a.get("value"), "score": a.get("score"), "sources": a.get("sources")}
                                 for a in fr.alternatives],
                   **_editable(name, p)} for name, fr in sorted(p.fields.items())]
        parent, pfield = _lineage(p)
        with self.lock:
            missing = bool(parent) and self.store.get(parent) is None
            children = self.store.removal_children(pid)
            for c in children:      # 0.56.0: each child's modifier (the Original | Abliterated switch)
                cp = self.store.get(c["id"])
                c["modifier"] = cp.get("lineage.modifier") if cp is not None else None
                c["created_at"] = cp.created_at if cp is not None else None
        t = p.target
        return {"model_id": p.id, "kind": t.kind, "location": clean_location(t.location), "model_hint": t.model_hint,
                "api_style": t.api_style, "name": p.get("identity.name"), "family": p.get("identity.family"),
                "created_at": p.created_at, "updated_at": p.updated_at, "refinement_rounds": p.refinement_rounds,
                "fields": fields, "flags": {f["field"]: f["value"] for f in fields
                                            if f["field"].startswith("deployment.")},
                "lineage": {"parent_model_id": parent, "parent_field": pfield, "parent_missing": missing,
                            "status": p.get("lineage.status"), "modifier": p.get("lineage.modifier"),
                            "children": [{"model_id": c["id"], "field": c["field"], "modifier": c.get("modifier"),
                                          "created_at": c.get("created_at")} for c in children]},
                "evidence_count": len(p.evidence),
                **({"display_label": lab} if (lab := display_label(p)) else {}),
                **({"display_id": did} if (did := display_id(p)) else {}),
                **_verdicts(p),
                **({"opaque": True} if _opaque(p) else {}),
                **({"inputs": ins} if (ins := _inputs(p)) is not None else {})}

    def evidence(self, pid: str, offset=None, limit=None) -> dict:
        o, n = page_args(offset, limit, default=200, hi=MAX_EVIDENCE)
        p = self._get(pid)
        rows = [{"field": e.field, "value": e.value, "source": e.source, "method": _source_method(e.source),
                 "confidence": e.confidence, "note": e.note} for e in p.evidence]
        return {"model_id": p.id, "updated_at": p.updated_at, "total": len(rows), "offset": o, "limit": n,
                "rows": rows[o:o + n]}

    def history(self, pid: str, a=None, b=None) -> dict:
        p = self._get(pid)
        with self.lock:
            hist = self.store.history_profiles(pid)
        points = [{"ts": ts, "rounds": hp.refinement_rounds, "fields": len(hp.fields)} for ts, hp in hist]
        out = {"model_id": p.id, "updated_at": p.updated_at, "points": points}
        if a is not None or b is not None:
            by = {ts: hp for ts, hp in hist}
            if a not in by or b not in by:
                raise NotInCatalogue("no such history point")
            pa, pb = by[a], by[b]
            changes = []
            for f in sorted(set(pa.fields) | set(pb.fields)):
                va, vb = pa.get(f), pb.get(f)
                if va != vb:
                    changes.append({"field": f, "a": va, "b": vb})
            out.update({"a": a, "b": b, "changes": changes})
        return out

    def evals(self, pid: str) -> dict:
        p = self._get(pid)
        with self.lock:
            rows = self.store.list_evals(pid)
        return {"model_id": p.id, "updated_at": p.updated_at,
                "evals": [{("eval_id" if k == "id" else "model_id" if k == "profile_id" else k): v
                           for k, v in r.items()} for r in rows]}

    def eval(self, eid: str, offset=None, limit=None) -> dict:
        o, n = page_args(offset, limit, default=200, hi=MAX_SAMPLES)
        with self.lock:
            r = self.store.get_eval(eid)
        if r is None:
            raise NotInCatalogue("no such evaluation")
        samples = r.pop("samples", []) or []
        out = {("eval_id" if k == "id" else "model_id" if k == "profile_id" else k): v for k, v in r.items()}
        out.update({"samples_total": len(samples), "offset": o, "limit": n, "samples": samples[o:o + n]})
        return out

    def jobs(self, pid: str) -> dict:
        p = self._get(pid)
        with self.lock:
            rows = self.store.list_jobs(pid)
        return {"model_id": p.id, "updated_at": p.updated_at, "jobs": [_job_view(j) for j in rows]}

    def job(self, jid: str, offset=None, limit=None) -> dict:
        with self.lock:
            j = self.store.get_job(jid, with_log=True)
        if j is None:
            raise NotInCatalogue("no such job")
        from .jobs import clean_line
        keys = list(self.keys())
        lines = [clean_line(x, keys) for x in str(j.get("log") or "").splitlines()]
        total = len(lines)
        if offset is None:
            n = page_args(None, limit, default=200, hi=MAX_LOG)[1]
            o = max(0, total - n)
        else:
            o, n = page_args(offset, limit, default=200, hi=MAX_LOG)
        out = _job_view(j)
        out.update({"result": j.get("result"), "log_total": total, "offset": o, "limit": n, "log": lines[o:o + n]})
        return out

    def resolve_count(self, prefix: str) -> dict:
        if not HEX_PREFIX.fullmatch(prefix or ""):
            raise ValueError("prefix must be 4 to 11 lowercase hex characters")
        with self.lock:
            rows = self.store.ids_with_prefix(prefix)
        if not rows:
            raise NotInCatalogue("not in this catalogue")
        return {"model_id": rows[0]["id"]} if len(rows) == 1 else {"ambiguous": len(rows)}

    def updated_at(self, pid: str) -> str | None:
        with self.lock:
            p = self.store.get(pid)
        return None if p is None else p.updated_at

    def profile(self, pid: str):
        with self.lock:
            return self.store.get(pid)
