# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""Read-only catalogue views (owner answer O2, revision m12). Only the `gui` command's own lens (click pass_obj) is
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
    """scheme://host:port/path: no user info, query or fragment (§4.6). Text without a scheme is returned as is."""
    s = str(url or "")
    if "://" not in s:
        return s
    try:
        u = urlsplit(s)
        port = u.port or {"https": 443, "http": 80}.get(u.scheme.lower())
        host = u.hostname or ""
    except ValueError:
        return "(unreadable URL)"
    if ":" in host:
        host = f"[{host}]"
    return f"{u.scheme.lower()}://{host}{f':{port}' if port else ''}{u.path}"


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
        """A hand-typed ID prefix → the full ID (revision M4), by the CLI's rule: an exact ID; a URL, or an existing path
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
        """0.2.4 (plan v0.30.1 item 5): the stored values pick-lists offer, through one more store read method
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

    def stored_auth(self, pid: str):
        with self.lock:
            p = self.store.get(pid)
        return None if p is None else p.get("deployment.auth")

    def keyless_result(self, base_url: str, model, since: str) -> dict | None:
        """Revision m9: the profile a keyless check wrote, only when its newest history row is not older than the
        check's start (`since`, ISO UTC); None otherwise."""
        with self.lock:
            p = self.store.find_by_target("endpoint", base_url, model or None)
            if p is None:
                return None
            rows = self.store.history_profiles(p.id, limit=1)
        if not rows or str(rows[0][0]) < since:
            return None
        sigs = sorted({e.source.split(":", 1)[1] for e in p.evidence if str(e.source).startswith(SIG_SOURCES)})
        listed = p.get("deployment.available_models")
        listing = {}
        for e in p.evidence:
            if str(e.source).startswith("listing:"):
                listing[e.field] = p.get(e.field, e.value)
        auth = p.get("deployment.auth")
        return {"profile_id": p.id, "auth": auth, "signatures": sigs, "listing_public": auth == "public listing",
                "model_listed": (model in listed) if (model and isinstance(listed, list)) else None,
                "listing": listing}


# ---------------------------------------------------------------- 0.2.0: the workbench's reads (plan §3.3)
ID_RE = re.compile(r"^[0-9a-f]{12}$")
MAX_EVIDENCE = 500
MAX_SAMPLES = 500
MAX_LOG = 1000


class NotInCatalogue(LookupError):
    """404 "not in this catalogue" (or another named thing that is not there)."""


def _ref_vendor(p) -> str | None:
    """0.7.0 (plan N4): the vendor of the stored reference model (`deployment.reference_model` ref_id "vendor/…")."""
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
SPECIAL = (("nokey_media", "media without a key"), ("nokey_chat", "chat without a key"), ("free", "free offer"),
           ("watch:abliterated", "watchlist: abliterated / uncensored"), ("watch:cyber", "watchlist: cyber"),
           ("watch:reported", "watchlist: reported"), ("watch:weak_guardrails", "watchlist: weak guardrails"),
           ("watch:resale", "watchlist: resale"), ("watch:weight_edited", "watchlist: weight-edited"))


def _base(location, style="openai") -> str | None:
    import modellens.plugin_api as plugin_api
    try:
        return plugin_api.endpoint.request_base(location, style or "openai") if location else None
    except Exception:
        return None


def _special_context() -> dict:
    """What the per-request part of `_special` needs (0.12.0: through `plugin_api.special_context()`, read-only): the
    request bases of known endpoints that take no key, and the current Free-store offers by (request base, model id)."""
    try:
        return plugin_api.special_context()
    except Exception:  # noqa: BLE001 — a broken source never fails the catalogue
        return {"nokey": set(), "offers": {}, "digest": ""}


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
    return {"user": user, "editable": True}


def _watch_rules():
    """(rules, compiled runs, digest) of the watchlist (shipped + overlay), or (None, None, "") when it cannot load
    (0.12.0: `plugin_api.watchlist_rules()`)."""
    try:
        return plugin_api.watchlist_rules()
    except Exception:  # noqa: BLE001
        return None, None, ""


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

    # ---- catalogue
    def catalogue(self) -> dict:
        with self.lock:
            rows = self.store.list()
        ids = {r["id"] for r in rows}
        newest = max((str(r["updated_at"]) for r in rows), default="")
        rules, runs, wdig = _watch_rules()
        sctx = _special_context()
        out = []
        with self._cache_lock:
            for k in [k for k in self._lin if k not in ids]:
                del self._lin[k]
            for r in rows:
                hit = self._lin.get(r["id"])
                if hit is None or hit[0] != r["updated_at"] or hit[4] != wdig:
                    with self.lock:
                        p = self.store.get(r["id"])
                    par, field = _lineage(p) if p is not None else (None, None)
                    bp = _badges(p, rules, runs) if p is not None else ([], {})
                    hit = (r["updated_at"], par, field, _ref_vendor(p), wdig, bp[0], bp[1], p.target.model_hint if p is not None else None)
                    self._lin[r["id"]] = hit
                out.append({"model_id": r["id"], "kind": r["kind"], "family": r["family"], "name": r["name"],
                            "location": clean_location(r["location"]), "updated_at": r["updated_at"],
                            "parent_model_id": hit[1], "parent_field": hit[2],
                            "parent_missing": bool(hit[1]) and hit[1] not in ids})
                if hit[3]:                       # 0.7.0 (N4): the monogram's fallback, only when there is one
                    out[-1]["vendor"] = hit[3]
                badges = list(hit[5]) + (["parent_removed"] if out[-1]["parent_missing"] else [])
                if badges:                       # map view markers (experimental)
                    out[-1]["badges"] = badges
                spec = _special({"location": r["location"], "kind": r["kind"], "model_hint": hit[7]}, hit[6], badges, sctx)
                if spec:                         # Special view and the map's Special cluster
                    out[-1]["special"] = spec
        # 0.3.0 (plan v0.32.0 G4, review M6): provider links, read on every request (they change without a profile
        # save), and the home folder for the tree's `~`
        links = self.provider_links()
        for m in out:
            if m["kind"] == "endpoint" and m["model_id"] in links:
                m["provider"] = links[m["model_id"]]
        digest = hashlib.sha256(json.dumps(sorted((k, v["name"], v["kind"]) for k, v in links.items())).encode())
        return {"version": f"{len(rows)}:{newest}:{digest.hexdigest()[:12]}:{wdig}:{sctx['digest']}", "models": out,
                "home": os.path.expanduser("~"), "special": [{"id": k, "label": v} for k, v in SPECIAL]}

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
        t = p.target
        return {"model_id": p.id, "kind": t.kind, "location": clean_location(t.location), "model_hint": t.model_hint,
                "api_style": t.api_style, "name": p.get("identity.name"), "family": p.get("identity.family"),
                "created_at": p.created_at, "updated_at": p.updated_at, "refinement_rounds": p.refinement_rounds,
                "fields": fields, "flags": {f["field"]: f["value"] for f in fields
                                            if f["field"].startswith("deployment.")},
                "lineage": {"parent_model_id": parent, "parent_field": pfield, "parent_missing": missing,
                            "status": p.get("lineage.status"), "modifier": p.get("lineage.modifier"),
                            "children": [{"model_id": c["id"], "field": c["field"]} for c in children]},
                "evidence_count": len(p.evidence)}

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
