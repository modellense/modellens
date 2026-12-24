# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""Orchestration used by both the API and the CLI."""
from __future__ import annotations

import json

import os
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any


from . import drift as drift_mod
from . import families
from . import hooks
from . import keys
from .detectors import endpoint as ep
from .detectors import files
from .refine import INDICATORS_SOURCE, build_profile, rebuild
from .jobs import JobRunner
from .schemas import Evidence, ModelProfile, Target
from .store import Store

SECRET_KEYS = ("api_key", "token", "password", "secret")
# evidence that a rescan of the same files cannot reproduce, so it is kept
KEEP_ON_RESCAN = ("user", "forensics:", "eval:", "gate:", "modellens:",
                  "aimap:")      # v0.49.0: imported scan data stays until the next import replaces it
TLS_SOURCE = "measure:tls"                           # v0.52.0: tlsinfo.SOURCE
COST_SOURCE = "measure:cost"                         # v0.54.0: endpoint.COST_SOURCE
ROUTES_SOURCE = "measure:api_routes"                 # v0.59.0: api_routes.SOURCE
PROVENANCE_SOURCE = "measure:provenance"             # v0.59.0: provenance.SOURCE
CUSTOM_PREFIX = "probe:custom:"                      # v0.44.0: prompt_sets.SOURCE_PREFIX
MAX_EXPOSURE, EXPOSURE_CHARS = 200, 300            # v0.28.0: exposure findings per source, characters per finding
_CAMPAIGN_CHARS = frozenset("abcdefghijklmnopqrstuvwxyz0123456789-")


def redact(params: dict) -> dict:
    return {k: ("***" if any(s in k.lower() for s in SECRET_KEYS) else v) for k, v in params.items()}


def _hf_repo_id(path: str) -> str | None:
    """The repo id of a Hugging Face cache snapshot (.../models--org--name/snapshots/<rev>), followed through a
    symlink to it; None for any other folder (0.12.1, N-F1, review R2)."""
    p = Path(os.path.realpath(path))
    if p.parent.name == "snapshots" and p.parent.parent.name.startswith("models--"):
        return p.parent.parent.name[len("models--"):].replace("--", "/", 1)
    return None


class NotServed(Exception):
    """v0.17.0: the probed model id is no longer served; its existing profile recorded the status (exit 4)."""

    def __init__(self, pid: str, status: dict, message: str):
        super().__init__(f"{message}; recorded on profile {pid} (deployment.model_status)")
        self.pid, self.status = pid, status


class EndpointNameError(RuntimeError):
    """v0.35.0: `probe`'s URL|NAME is neither a URL nor a known endpoint (or the endpoints file is broken); nothing sent."""


@dataclass
class ProbePrep:
    """v0.35.0: one probe's checked arguments, stages and plan inputs, before any request."""
    base_url: str
    model: str | None
    api_style: str | None              # as given (or the known endpoint's); `style` is the one in use
    api_key: str | None
    intensity: int
    auth_header: str | None
    written: str                       # the target as the user wrote it (URL or NAME)
    style: str
    no_key: bool
    stages: list
    listed_price: dict | None
    plan_text: str                     # the progress plan line (printed by detect_* for a single target)
    level: int = 0
    guardrails: bool = False
    pref: dict | None = None
    contribute: str | None = None
    contributor: str | None = None
    media: tuple = ()                  # v0.39.0: `--media` names
    lpaths: tuple | None = None        # v0.41.0: the command's listing paths, read once
    host: str | None = None            # v0.42.0: the host whose details the last stage looks up (intensity >= 2)
    custom: Any = None                 # v0.44.0: the user's prompt set (`prompt_sets.PromptSet`), read once
    keyless_reason: str | None = None  # v0.52.0 (U): "keyless check: no MODEL on line N" (a URL-only line)
    chat_check: bool = False           # v0.54.0: `--no-key --chat-check`: the anonymous check, last
    ladder: dict | None = None         # v0.60.0: {anonymous, chat_check, keyed: {var, origin} | None, why}
    key_rule: str | None = None        # v0.69.1: the `keys.Picked.rule` of a key picked without `auth`
    key_note: str | None = None        # v0.69.1: why a set MODELLENS_API_KEY is not sent (never a value)

    @property
    def key(self) -> str | None:
        return self.api_key            # v0.69.1: the caller's or the picked one, never the raw variable


@dataclass
class ProbeRow:
    """v0.35.0: one target's outcome in a multi-target probe."""
    index: int
    total: int
    target: str                        # as written; cleaned and escaped only when shown
    model: str | None
    status: str                        # ok | error | not served | stopped | not run
    code: int
    pid: str | None = None
    calls: int | None = None
    reason: str | None = None
    requests_sent: int | None = None   # v0.35.1 (C2): a `stopped` row's requests (cut by Ctrl-C; nothing stored)

    def line(self, key: str | None = None) -> str:
        """`i/N  <model_id|->  status  <target>  <model>  (<calls> API calls)[: reason]`: the target without user info,
        query or fragment; every API- or user-supplied text scrubbed (with the key) and escaped."""
        from .secrets import scrub
        esc = ep.escape_control

        def clean(t: Any) -> str:
            return esc(scrub(str(t), [key]))
        calls = (f"  ({self.calls} API calls)" if isinstance(self.calls, int)
                 else f"  ({self.requests_sent} request{'' if self.requests_sent == 1 else 's'} sent)"   # review m3
                 if isinstance(self.requests_sent, int) else "")
        tail = f": {clean(self.reason)[:120]}" if self.reason else ""
        return (f"{self.index}/{self.total}  {self.pid or '-'}  {self.status}  {clean(shown_target(self.target))[:120]}"
                f"  {clean(self.model)[:80] if self.model else '(keyless check)'}{calls}{tail}")    # v0.52.0 (U2)

    def as_dict(self) -> dict:
        return dict(self.__dict__)


def parse_targets(data: bytes, max_targets: int, max_bytes: int) -> list[tuple[int, str, str | None]]:
    """v0.35.0: a `--targets` file: UTF-8, at most `max_bytes`; one `URL|NAME MODEL` per line, `#` comment
    lines and blank lines ignored; at most `max_targets` targets. v0.52.0: a line without MODEL gives model
    None (the keyless check of that host: never the key, never a listing-picked model). Returns (line number, target,
    model); ValueError naming the line otherwise."""
    if len(data) > max_bytes:
        raise ValueError(f"the file is larger than {max_bytes // 1024} KiB")
    try:
        text = data.decode("utf-8").removeprefix("\ufeff")      # a leading BOM is not a target
    except UnicodeDecodeError as exc:
        line = data[:exc.start].count(b"\n") + 1
        raise ValueError(f"line {line}: not UTF-8") from None
    import re
    import unicodedata
    out = []
    for n, raw in enumerate(text.split("\n"), 1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        odd = next((c for c in line if c not in " \t" and (unicodedata.category(c)[0] in "CZ")), None)
        if odd is not None:                     # U re-check: CR, U+2028, NBSP, VT … never inside a line
            raise ValueError(f"line {n}: holds the character U+{ord(odd):04X}; separate the fields with spaces or tabs")
        parts = [x for x in re.split(r"[ \t]+", line) if x]   # fields split on spaces and tabs only
        if len(parts) > 2:                      # v0.52.0: `URL|NAME` alone is the keyless check of that host
            raise ValueError(f"line {n}: expected `URL|NAME` or `URL|NAME MODEL`, got {len(parts)} fields")
        if (what := ep.url_credential_problem(parts[0])) is not None:      # v0.43.3
            raise ep.CredentialURLError(f"line {n}: {ep.url_problem_text(what)}")
        if "://" in parts[0]:                   # v0.35.1 (C1): an invalid port is refused here, before any plan
            from urllib.parse import urlsplit
            try:
                urlsplit(parts[0]).port
            except ValueError:
                raise ValueError(f"line {n}: the port is not a number from 0 to 65535") from None
        out.append((n, parts[0], parts[1] if len(parts) == 2 else None))
        if len(out) > max_targets:
            raise ValueError(f"line {n}: more than {max_targets} targets")
    if not out:
        raise ValueError("no targets in the file")
    return out


def target_identity(location: str, model: str | None, api_style: str | None) -> tuple:
    """v0.60.0: the one identity `mll probe --targets` compares two lines by: the base after
    `endpoint.chat_url_base` (as `prepare_probe` cuts it), its `location_key`, and the model as a family checks it. Probe
    all dedupes on it, so a part never holds two lines the CLI refuses as the same target."""
    from . import families
    fam = families.get(api_style)
    if fam is not None and model is not None:
        try:
            model = fam.check_model(fam.canonical_model(model))
        except Exception:  # noqa: BLE001 — the CLI refuses that line itself
            pass
    loc = str(location)
    cut = ep.chat_url_base(loc, api_style)
    base = cut if cut is not None else loc
    return (ep.location_key(base) or base, model)


def shown_target(target: str) -> str:
    """v0.35.0 (review minor): a target URL without user info, query or fragment (a NAME stays as written)."""
    from urllib.parse import urlsplit, urlunsplit
    if "://" not in target:
        return target
    try:
        u = urlsplit(target)
        host = u.hostname or ""
        host = f"[{host}]" if ":" in host else host
        port = f":{u.port}" if u.port is not None else ""
    except ValueError:
        return target.split("://", 1)[0] + "://(unparsable)"
    return urlunsplit((u.scheme, host + port, u.path, "", ""))


class RefdataUsage(Exception):
    """v0.31.0: a usage error of `mll refdata` (exit 2)."""


def _refdata_note(text: str, keys=()) -> str:
    from .detectors.endpoint import escape_control
    from .secrets import scrub
    return escape_control(scrub(text, [os.environ.get("MODELLENS_API_KEY"), *keys]))[:500]


def _same_origin(origin: str, url: str) -> bool:
    """0.31.1: `url` has `origin`'s scheme, host and port and its path (or a path below it)."""
    from urllib.parse import urlsplit
    try:
        a, b = urlsplit(origin), urlsplit(url)
        pa, pb = a.port, b.port
    except ValueError:
        return False
    dflt = {"https": 443, "http": 80}
    if a.scheme.lower() != b.scheme.lower() or (a.hostname or "").lower() != (b.hostname or "").lower():
        return False
    if (pa or dflt.get(a.scheme.lower())) != (pb or dflt.get(b.scheme.lower())) or b.username or b.password:
        return False
    from urllib.parse import unquote
    # fix: no dot segment, plain or percent-encoded (the key must not reach another path on the host)
    if any(seg in (".", "..") for p in (b.path, unquote(b.path)) for seg in p.split("/")):
        return False
    prefix = a.path or "/"
    return b.path == prefix or b.path.startswith(prefix.rstrip("/") + "/")


class RefClient:
    """v0.31.0: what a reference source's `fetch` gets. `get(url) -> (status, data)`: one GET through the core's own
    client: no redirect followed (a 3xx is an error), no retry, decoded body capped at MAX_REFDATA_BYTES, inside the
    command's request scope.

    Core 0.31.1: one client per source, bound to that source's declared `requests`
    (`limit`) and its declared URL (`origin`: scheme, host, port, path); a GET beyond either raises RequestBudget (the
    source stores nothing). A keyed source's client sends `credential = (header, key)` on its GETs only, never on a URL
    outside the origin, and only over https or http to a loopback host."""

    def __init__(self, transport=None, progress=None, *, limit: int | None = None, origin: str | None = None,
                 credential: tuple | None = None):
        from . import refdata as rd
        self.transport, self.progress, self.sent = transport, progress, 0
        self.limit = rd.REQUEST_CAP if limit is None else int(limit)
        self.origin, self.credential = origin, credential

    def get(self, url: str) -> tuple[int, Any]:
        from urllib.parse import urlsplit

        from .refdata.sources import key_allowed
        from .refdata.validate import SourceSkipped
        u = urlsplit(str(url))
        if u.scheme not in ("https", "http") or not u.hostname or u.username or u.password:
            raise SourceSkipped(f"not an http(s) URL without user info: {str(url)[:80]!r}")
        if self.sent >= self.limit:
            raise ep.RequestBudget(f"at most {self.limit} requests for this source")
        if self.origin is not None and not _same_origin(self.origin, str(url)):
            raise ep.RequestBudget("a GET outside the source's declared URL")
        transport = self.transport or ep.requests_transport
        key = None
        if self.credential:
            header, key = self.credential
            if key_allowed(f"{u.scheme}://{u.netloc}{u.path}") is not None:
                raise SourceSkipped("refusing to send the key over plain http to a host that is not loopback")
            inner = transport

            def transport(method, url_, headers, body, **kw):
                return inner(method, url_, {**headers, header: key}, body, **kw)
        # api_key only for scrubbing what the client reports (progress, plugin records); auth=False: never sent by it
        c = ep.ChatClient(f"{u.scheme}://{u.netloc}", None, "openai", key, transport, progress=self.progress)
        from . import refdata as rd
        try:
            status, _, data = c._http("GET", u.path or "/", None, follow=False, url=url, auth=False,
                                      max_bytes=rd.MAX_REFDATA_BYTES)
        finally:
            self.sent += c.http_requests
        if 300 <= status < 400:
            raise SourceSkipped(f"HTTP {status}: redirect not followed")
        return status, data


class NotFound(Exception):
    pass


class Conflict(Exception):
    """v0.22.0: a profile `remove` keeps: children outside the removal set without force (`children`: [{id, field}])
    or a live job (`jobs`: ids; force does not help). A plain Exception (not ValueError), so no route's ValueError
    handling can swallow it (review m5)."""

    def __init__(self, message: str, *, pid: str, children: list | None = None, jobs: list | None = None):
        super().__init__(message)
        self.pid, self.children, self.jobs = pid, list(children or []), list(jobs or [])


CORRECTION_CONFLICT = "the profile changed while correcting it; try again"


class CorrectionConflict(Exception):
    """v0.44.3 (H1, review M1): `correct` lost its compare-and-swap twice; nothing of it was written (CLI exit 1, REST
    409 with its own body). Not `Conflict` (the removal refusal) and not a ValueError (a usage error)."""


FIELD_WORDS = {"lineage.parent": "lineage parent", "lineage.base_profile": "lineage base profile"}


def conflict_message(pid: str, *, children=(), jobs=(), how: str = "--force") -> str:
    """The one wording of a removal refusal; `how` names the caller's override: `--force` (CLI, shell) or
    `?force=true` (REST)."""
    if jobs:
        return (f"{pid} has a live job ({', '.join(jobs)}): wait for it to finish or cancel it; {how} does not "
                "remove a profile a running job uses")
    kids = "; ".join(f"the {FIELD_WORDS.get(c['field'], c['field'])} of {c['id']}" for c in children)
    if all(c["field"] == "lineage.parent" for c in children):
        keep = "keep the children with a removed parent"
    else:                       # a base_profile link is not a parent/child relation
        keep = "keep the profiles that name it as lineage.parent/base_profile"
    return f"{pid} is {kids} (use {how} to {keep})"


def removal_order(pids: list[str], links: dict[str, list[str]]) -> list[str]:
    """Children first: a profile goes once no remaining member of the set names it as its parent/base. The given
    order breaks ties; a cycle (corrupt data) leaves the remaining members in the given order."""
    import heapq
    index = {p: i for i, p in enumerate(pids)}
    named_by = {p: 0 for p in pids}                  # how many remaining members name p
    targets = {p: {t for t in links.get(p, ()) if t in index and t != p} for p in pids}
    for p in pids:
        for t in targets[p]:
            named_by[t] += 1
    ready = [index[p] for p in pids if not named_by[p]]
    heapq.heapify(ready)
    out, done = [], set()
    while ready:
        p = pids[heapq.heappop(ready)]
        out.append(p)
        done.add(p)
        for t in targets[p]:
            named_by[t] -= 1
            if not named_by[t]:
                heapq.heappush(ready, index[t])
    return out + [p for p in pids if p not in done]


def _plugin_source(source: str) -> bool:
    """Evidence written by a plugin (`<prefix>:...` with a prefix the core does not use)."""
    from .refine import CORE_SOURCE_PREFIXES
    head = str(source).split(":", 1)[0]
    return ":" in str(source) and head not in CORE_SOURCE_PREFIXES


def checked_plugin_evidence(evidence, plugin: str) -> list[Evidence]:
    """The checks of `ModelLens.add_evidence` (v0.16.0): prefix, method vocabulary, field namespace, cap.
    Raises ValueError for the first item refused."""
    from . import plugins
    from .refine import PLUGIN_CONFIDENCE_CAP, PLUGIN_METHODS
    prefixes = plugins.prefixes_of(plugin)
    if not prefixes:
        raise ValueError(f"plugin {plugin} is not loaded with api 2 or declares no source_prefixes")
    out = []
    for e in evidence:
        if not isinstance(e, Evidence):
            raise ValueError("plugin evidence must be plugin_api.Evidence")
        parts = str(e.source).split(":")
        if len(parts) < 3 or parts[0] not in prefixes or not parts[1]:
            raise ValueError(f"evidence source {e.source!r} is not `<prefix>:<lineage>:<method>` with a prefix of "
                             f"plugin {plugin} ({', '.join(sorted(prefixes))})")
        if parts[2] not in PLUGIN_METHODS:
            raise ValueError(f"evidence method {parts[2]!r} is not one of {', '.join(PLUGIN_METHODS)}")
        if not str(e.field).startswith(f"{parts[0]}."):
            raise ValueError(f"plugin evidence may only write fields under {parts[0]}. (got {e.field})")
        out.append(e.model_copy(update={"confidence": min(float(e.confidence), PLUGIN_CONFIDENCE_CAP)}))
    return out


def _plan_pref(resolved) -> dict | None:
    """v0.27.0: what a plan shows: the explicit provider object, {} when cleared, None = the profile's stored one."""
    if resolved == "none":
        return {}
    return resolved["provider"] if isinstance(resolved, dict) else None


def _same_state(a: ModelProfile, b: ModelProfile) -> bool:
    """v0.40.0 (review m2): two profiles hold the same evidence and fields (save time aside)."""
    def dump(p):
        return (sorted(e.model_dump_json() for e in p.evidence), {k: v.model_dump() for k, v in p.fields.items()})
    return dump(a) == dump(b)


class ModelLens:
    def __init__(self, db_path: str | Path | None = None, output_dir: str | Path | None = None):
        self.store = Store(db_path or os.environ.get("MODELLENS_DB", "modellens.db"))
        # v0.43.3: (count cleaned, skipped) of the start-up cleaning; only the CLI and the shell print it
        self.cleaned_locations = self.store.clean_credential_locations()
        self.output_dir = Path(output_dir or os.environ.get("MODELLENS_OUTPUT", "modellens_output"))
        self.store.interrupt_stale_jobs()
        self.path_guard = None  # set by the API: every file path used on behalf of a request is checked
        self.jobs = JobRunner(self.store)
        self.jobs.start_heartbeat()
        self.ext: dict = {}                      # plugin state, by plugin name (v0.8.0)
        # in-process hooks (never settable from the API or CLI): tests and field trials plug in
        # evaluators and activation sources that need no torch
        self.evaluator_factory = None            # callable(profile) -> evaluator
        self.activation_source_factory = None    # callable(profile, ctx) -> activations source (mll-modify)
        # Hooks live on the lens; plugin state objects (lens.ext[...]) read them from here (review m5).
        from . import plugins
        plugins.setup_all(self)                  # last: plugins see a fully built lens

    def close(self) -> None:
        """Stop the heartbeat, the job pool and the catalog connection (v0.9.2: the `--version` probe)."""
        self.jobs.stop_heartbeat()
        self.jobs.pool.shutdown(wait=True, cancel_futures=True)
        self.store.close()

    def upsert(self, target: Target, evidence) -> ModelProfile:
        return self._upsert(target, evidence)

    def _upsert(self, target: Target, evidence, keep=None, scope=None, before_save=None) -> ModelProfile:
        """`keep(e)`: further earlier evidence to keep (v0.19.0: plugin evidence a probe did not replace). `scope`
        (v0.23.1): applied to the kept + new list of an existing profile (`probe` passes `_recon_scoped`).
        `before_save(p)` (v0.55.0): the merged profile just before it is saved; returns the profile to save."""
        existing = self.store.find_by_target(target.kind, target.location, target.model_hint,
                                             api_style=target.api_style)
        if existing:  # a rescan replaces automated evidence but keeps user corrections
            if existing.target.location != target.location:   # 0.43.5 (R1, review m2): the stored spelling stays
                target = target.model_copy(update={"location": existing.target.location})
            new_custom = {e.source for e in evidence if e.source.startswith(CUSTOM_PREFIX)}
            new_tls = any(e.source == TLS_SOURCE for e in evidence)
            new_cost = any(e.source == COST_SOURCE for e in evidence)
            new_routes = any(e.source == ROUTES_SOURCE for e in evidence)
            new_prov = any(e.source == PROVENANCE_SOURCE for e in evidence)
            kept = [e for e in existing.evidence if e.source.startswith(KEEP_ON_RESCAN) or (keep and keep(e))
                    or e.field.startswith("exposure.")        # v0.28.0: exposure findings survive every rescan
                    # v0.44.0: a set's answers stay until a run that sent the whole set replaces them
                    or (e.source.startswith(CUSTOM_PREFIX) and e.source not in new_custom)
                    # v0.52.0: TLS details stay until a probe that kept facts replaces them
                    or (e.source == TLS_SOURCE and not new_tls)
                    # v0.54.0: the reported cost stays until a run whose replies carried the field
                    or (e.source == COST_SOURCE and not new_cost)
                    # v0.59.0: API-route rows stay until a probe that sent the stage replaces them
                    or (e.source == ROUTES_SOURCE and not new_routes)
                    # v0.59.0: text provenance stays until a probe that scanned a chat reply replaces it
                    or (e.source == PROVENANCE_SOURCE and not new_prov)
                    or e.source == INDICATORS_SOURCE]         # v0.29.0: lends its first-seen dates to the rebuild
            merged = kept + list(evidence)
            merged = scope(merged) if scope else merged
            p = build_profile(target, self._with_reference(target, merged, existing.id, prior=existing.evidence))
            p.id, p.created_at, p.refinement_rounds = existing.id, existing.created_at, existing.refinement_rounds
        else:
            p = build_profile(target, self._with_reference(target, list(evidence), None))
        if before_save is not None:
            p = before_save(p)
        return self.store.save(p)

    # ---- v0.31.0: reference data
    @staticmethod
    def _reference_view():
        """The reference data view (refdata.sqlite read-only, else the snapshot). A damaged file gives an empty view:
        a probe save never fails on reference data."""
        import sqlite3

        from .refdata import store as rs
        try:
            return rs.read_view()
        except (sqlite3.Error, OSError, ValueError, KeyError, TypeError):
            return rs.View()

    @staticmethod
    def _readable_view():
        """0.43.7 (F3, backlog 36): the reference view for a save, or None when an existing refdata.sqlite cannot be
        read (damaged, locked): then the save keeps the profile's `refdata:*` evidence as it is. An absent file is the
        snapshot, as in `_reference_view`."""
        import sqlite3

        from .refdata import store as rs
        try:
            return rs.read_view()
        except (sqlite3.Error, OSError, ValueError, KeyError, TypeError):
            return None

    def _with_reference(self, target: Target, evidence: list, pid: str | None, view=None, now: str | None = None,
                        prior: list | None = None):
        """Endpoint profiles: every earlier `refdata:*` item replaced by the current reference evidence (none without a
        match). Other targets unchanged. 0.43.7 (F3): when a store cannot be read, the stored profile's (`prior`)
        `refdata:*` / `free:*` items are kept as they were."""
        if target.kind != "endpoint":
            return evidence
        from .free import link
        from .refdata import match as rm
        view = view or self._readable_view()
        if view is not None:
            evidence = rm.replace(evidence, rm.reference_evidence(view, evidence, pid, target.model_hint, now))[0]
        elif prior is not None:
            evidence = [e for e in evidence if not e.source.startswith(rm.SOURCE_PREFIX)] + \
                [e for e in prior if e.source.startswith(rm.SOURCE_PREFIX)]
        free = self._readable_free()
        if free is None:
            if prior is not None:
                evidence = [e for e in evidence if not e.source.startswith(link.SOURCE_PREFIX)] + \
                    [e for e in prior if e.source.startswith(link.SOURCE_PREFIX)]
            return evidence
        return self._with_free(target, evidence, free)[0]

    @staticmethod
    def _free_rows() -> tuple[dict, list]:
        """v0.33.0: (free sources, free offers) read-only; a damaged file gives none (a save never fails on them)."""
        import sqlite3

        from .free import store as fst
        try:
            srcs, offers, _ = fst.read()
            return srcs, offers
        except (sqlite3.Error, OSError, ValueError, KeyError, TypeError):
            return {}, []

    @staticmethod
    def _readable_free():
        """0.43.7 (F3): the free rows for a save, or None when an existing free.sqlite cannot be read (then the save
        keeps the profile's `free:*` evidence as it is). An absent file gives no rows, as in `_free_rows`."""
        import sqlite3

        from .free import store as fst
        try:
            srcs, offers, _ = fst.read()
            return srcs, offers
        except (sqlite3.Error, OSError, ValueError, KeyError, TypeError):
            return None

    def _with_free(self, target: Target, evidence: list, free=None) -> tuple[list, bool]:
        """v0.33.0: every earlier `free:*` item replaced by the current link (none without a matching row).
        0.43.7 (F3): an unreadable free.sqlite keeps the earlier items."""
        if target.kind != "endpoint":
            return evidence, False
        from .free import link
        free = free if free is not None else self._readable_free()
        if free is None:
            return evidence, False
        srcs, offers = free
        return link.replace(evidence, link.evidence(offers, srcs, target.location, target.model_hint))

    def _apply_reference(self, p: ModelProfile, view=None, free=None) -> tuple[ModelProfile, bool]:
        """Re-apply the reference evidence (v0.33.0: and the free link) to a stored profile; rebuilt only when it
        changed (the caller saves)."""
        if p.target.kind != "endpoint":
            return p, False
        from .refdata import match as rm
        view = view or self._readable_view()
        ev, changed = p.evidence, False
        if view is not None:                          # 0.43.7 (F3): an unreadable store changes nothing
            ev, changed = rm.replace(p.evidence, rm.reference_evidence(view, p.evidence, p.id, p.target.model_hint))
        ev, fchanged = self._with_free(p.target, ev, free)
        if changed or fchanged:
            p.evidence = ev
            rebuild(p)
        return p, changed or fchanged

    def refdata_apply_all(self, view=None) -> list[str]:
        """Re-apply the reference evidence (v0.33.0: and the free link) to every stored endpoint profile; saves (a
        history row each) only the profiles whose evidence changed. Returns their IDs."""
        view = view or self._readable_view()             # 0.43.7 (F3): None (unreadable) leaves refdata items alone
        free = self._readable_free()
        out = []
        for row in self.store.list():
            if row.get("kind") != "endpoint":
                continue
            p = self.store.get(row["id"])
            if p is None:
                continue
            p, changed = self._apply_reference(p, view, free)
            if changed:
                self.store.save(p)
                out.append(p.id)
        return sorted(out)

    def refdata_update(self, source: str | None = None, *, transport=None, progress=None) -> dict:
        """`mll refdata update [--source NAME]`: every source, or one, then the reference evidence re-applied.
        Network sources send their GETs in one plan (one stage per source, at most REQUEST_CAP), without any
        credential; a source that fails or is skipped keeps its last good rows."""
        import contextlib
        from datetime import datetime, timezone

        from . import refdata as rd
        from .refdata import sources as rsrc
        from .refdata import store as rs
        from .refdata import validate as rv
        allsrc = rsrc.all_sources()
        chosen = [s for s in allsrc if source is None or s.name == source]
        if not chosen:
            raise RefdataUsage(f"unknown refdata source {source!r} (known: {', '.join(s.name for s in allsrc)})")
        net = [s for s in chosen if s.requests]
        total = sum(s.requests for s in net)
        if total > rd.REQUEST_CAP:
            raise ValueError(f"refdata update would send {total} requests; at most {rd.REQUEST_CAP} (use --source)")
        keys = {s.name: rsrc.key_of(s) for s in net if s.credential}       # read once, at send time; never stored
        secrets_ = [k for k in keys.values() if k]
        if net:
            # 0.31.1: one plan part per network source, each with its own host and credential origin; a
            # single models.dev source gives 0.31.0's one plan unchanged
            plans = []
            for i, s in enumerate(net):
                part = (i + 1, len(net))
                if s.credential and not keys[s.name]:
                    plans.append(hooks.make_plan("refdata update", s.url, "openai", None, None,
                                                 [hooks.stage(f"refdata:{s.name}", 0, 0)], part,
                                                 no_key=f"{s.credential[1]} not set"))
                elif s.credential:
                    plans.append(hooks.make_plan("refdata update", s.url, "openai", None, keys[s.name],
                                                 [hooks.stage(f"refdata:{s.name}", s.fewest, s.requests)], part,
                                                 creds=ep.source_origin(s.url, s.credential[0])))
                else:
                    plans.append(hooks.make_plan("refdata update", s.url, "openai", None, None,
                                                 [hooks.stage(f"refdata:{s.name}", s.fewest, s.requests)], part,
                                                 no_key=rd.NO_KEY_REASON))
            scope = hooks.command_parts("refdata update", plans)
        else:
            hooks.stop_if_plan_only("refdata update")
            scope = contextlib.nullcontext()
        results = []
        sent = 0
        with scope:
            con = rs.connect_rw()
            try:
                for s in chosen:
                    at = datetime.now(timezone.utc).isoformat(timespec="seconds")
                    if progress is not None:
                        span = f"{s.requests} request" if s.fewest == s.requests else f"{s.fewest}–{s.requests} requests"
                        progress.stage(f"refdata: {s.name}" + (f" ({span})" if s.requests else ""))
                    if s.credential and not keys.get(s.name):
                        note = f"key not set ({s.credential[1]}); nothing sent"
                        rs.record_failure(con, s, at, note)
                        results.append({"source": s.name, "status": "skipped", "note": note, "key_missing": True})
                        continue
                    client = RefClient(transport, progress, limit=s.requests, origin=s.url if s.requests else None,
                                       credential=(s.credential[0], keys[s.name]) if s.credential else None)
                    try:
                        rows = rv.check_rows(s.load(s.fetch(client)), s.name)
                        r = rs.update_source(con, s, rows, at)
                        results.append({"source": s.name, "status": "ok", **r})
                    except (hooks.PlanOnly, hooks.PlanOnlyBreach, hooks.LocalOnlyBreach):
                        raise
                    except rv.SourceSkipped as exc:
                        note = _refdata_note(str(exc), secrets_)
                        rs.record_failure(con, s, at, note)
                        results.append({"source": s.name, "status": "skipped", "note": note})
                    except Exception as exc:  # noqa: BLE001 — a failing source keeps its last good rows
                        note = _refdata_note(f"{s.name}: {type(exc).__name__}: {exc}", secrets_)
                        rs.record_failure(con, s, at, note)
                        results.append({"source": s.name, "status": "failed", "note": note})
                    finally:
                        sent += client.sent
            finally:
                con.close()
        updated = self.refdata_apply_all()
        return {"sources": results, "requests": sent, "profiles_updated": updated}

    def refdata_map(self, pid: str, ref_id: str | None) -> dict:
        """`refdata map MODEL_ID REF_ID` / `unmap` (ref_id None): exact profile ID; REF_ID must have a row from a
        redistributable source. Re-applies the reference evidence to that profile."""
        from datetime import datetime, timezone

        from .refdata import match as rm
        from .refdata import store as rs
        p = self.get(pid)
        if p.target.kind != "endpoint":
            raise ValueError("reference data applies to endpoint profiles")
        if ref_id is not None and ref_id not in rm._eligible(self._reference_view()):
            raise ValueError(f"unknown reference model {ref_id!r} (see `mll refdata show NAME`)")
        con = rs.connect_rw()
        try:
            rs.set_mapping(con, p.id, ref_id, datetime.now(timezone.utc).isoformat(timespec="seconds"))
        finally:
            con.close()
            rs._CACHE.clear()
        p, changed = self._apply_reference(self.get(pid))
        if changed:
            self.store.save(p)
        return {"id": p.id, "ref_id": ref_id, "saved": changed}

    # ---- v0.33.0: free models across providers (c)
    def free_chat_targets(self, chosen: list, offers: list, now: float) -> tuple[list[dict], int]:
        """v0.54.0: the anonymous checks of one `free update`: current offers stored before
        the run of the chosen sources, at a shipped OpenAI/Anthropic-style endpoint, one per (request base, model), due
        (`chatcheck.due`), oldest first, at most FREE_CHAT_MAX. Returns ([{key, model, base, style}], deferred)."""
        from . import chatcheck as cc
        from .free import link
        names = {s.name for s in chosen}
        bases: dict = {}
        cands = []
        for o in offers:
            if o.get("status") != "current" or o.get("source") not in names or not o.get("model") \
                    or o["model"] == "all":
                continue
            style = cc.offer_style(o)
            base = link.offer_base(o, bases)
            if base is None or not cc.checkable(style):
                continue
            key = cc.base_key(base, style)
            cands.append(({"key": key, "model": o["model"], "base": base, "style": style}, key, o["model"]))
        return cc.pick(cands, cc.Index(self, offers), now, cc.FREE_CHAT_MAX)

    def free_update(self, source: str | None = None, *, transport=None, progress=None,
                    chat_check: bool = True) -> dict:
        """`mll free update [--source NAME]` (of S3): every free source, or one, then the free
        link re-applied to stored endpoint profiles. Network sources send keyless GETs, one plan part each (stage
        `free:<name>`, the expected count from the last good update to the source's guard); a source that fails or is
        skipped keeps its last good rows."""
        import contextlib
        from datetime import datetime, timezone

        from . import free as fr
        from .free import sources as fsrc
        from .free import store as fst
        from .free.views import check_source
        from .refdata.validate import SourceSkipped
        check_source(source)
        chosen = [s for s in fsrc.all_sources() if source is None or s.name == source]
        net = [s for s in chosen if s.endpoint]
        from . import chatcheck as cc
        try:
            known, stored = fst.read()[:2]
        except Exception:  # noqa: BLE001 — a damaged file: the recorded count
            known, stored = {}, []
        spans = {s.name: fsrc.expected_requests(s.name, (known.get(s.name) or {}).get("free_models")) for s in net}
        # v0.54.0: the anonymous checks are chosen from the offers stored before the run (the plan counts them
        # exactly); offers new in this run wait for the next update
        checks, deferred = (self.free_chat_targets(chosen, stored, time.time()) if chat_check and net else ([], 0))
        by_base: dict[str, list] = {}
        for c in checks:
            by_base.setdefault(c["base"], []).append(c)
        n_parts = len(net) + len(by_base)
        if net:
            plans = [hooks.make_plan("free update", fsrc.base_url(s.endpoint), "openai", None, None,
                                     [hooks.stage(f"free:{s.name}", *spans[s.name])], (i + 1, n_parts),
                                     no_key=fr.NO_KEY_REASON) for i, s in enumerate(net)]
            plans += [hooks.make_plan("free update", b, cs[0]["style"], None, None,
                                      [hooks.stage(cc.FREE_STAGE, len(cs), len(cs), [fr.CHECK_PROMPT],
                                                   fr.CHECK_MAX_TOKENS)], (len(net) + j + 1, n_parts),
                                      no_key=fr.NO_KEY_REASON) for j, (b, cs) in enumerate(by_base.items())]
            scope = hooks.command_parts("free update", plans)
        else:
            hooks.stop_if_plan_only("free update")
            scope = contextlib.nullcontext()
        results, sent = [], 0
        with scope:
            con = fst.connect_rw()
            try:
                for s in chosen:
                    at = datetime.now(timezone.utc).isoformat(timespec="seconds")
                    if progress is not None:
                        lo, hi = spans.get(s.name, (0, 0))
                        progress.stage(f"free: {s.name}" + (f" ({lo}–{hi} requests)" if s.endpoint else ""))
                    base = fsrc.base_url(s.endpoint) if s.endpoint else None
                    client = RefClient(transport, progress, limit=spans[s.name][1], origin=base) if s.endpoint else None
                    try:
                        prev, _ = fst.previous(con, s.name)
                        read = fsrc.READERS[s.reader](client, base, prev)
                        r = fst.update_source(con, s, read, at, client.sent if client else 0)
                        results.append({"source": s.name, "status": "ok" if read.stopped is None else "stopped",
                                        **r})
                    except (hooks.PlanOnly, hooks.PlanOnlyBreach, hooks.LocalOnlyBreach):
                        raise
                    except SourceSkipped as exc:
                        note = _refdata_note(str(exc))
                        fst.record_failure(con, s, at, note, client.sent if client else 0)
                        results.append({"source": s.name, "status": "skipped", "note": note})
                    except Exception as exc:  # noqa: BLE001 — a failing source keeps its last good rows
                        note = _refdata_note(f"{s.name}: {type(exc).__name__}: {exc}")
                        fst.record_failure(con, s, at, note, client.sent if client else 0)
                        results.append({"source": s.name, "status": "failed", "note": note})
                    finally:
                        sent += client.sent if client else 0
            finally:
                con.close()
            chat = self._free_chat_send(checks, transport, progress) if checks else []
        updated = self.refdata_apply_all()
        doc = {"sources": results, "requests": sent, "profiles_updated": updated}
        if chat_check and net:
            doc["keyless_chat"] = {"checked": len(chat), "results": chat, "deferred": deferred,
                                   "requests": sum(1 for r in chat if r.get("sent"))}
        return doc

    def _free_chat_send(self, checks: list[dict], transport, progress) -> list[dict]:
        """Send `free update`'s anonymous checks (no credential; `chatcheck.send`), then write each result to the
        matching offers' `nokey` and to the stored profiles of that base and model (both places)."""
        from datetime import datetime, timezone

        from . import chatcheck as cc
        from . import service_probes as sp
        from .free import store as fst
        if progress is not None:
            progress.stage(f"free: anonymous check ({len(checks)} request{'s' if len(checks) != 1 else ''})")
        try:
            spec = sp.load()
        except Exception:  # noqa: BLE001
            spec = None
        out = []
        for c in checks:
            client = cc.client(c["base"], c["model"], c["style"], transport, progress)
            res = cc.send(client, datetime.now(timezone.utc).timestamp())
            v = cc.value(res)
            try:
                offers = fst.read()[1]
            except Exception:  # noqa: BLE001
                offers = []
            rows = cc.record_offers(c["key"], c["model"], v, offers)
            saved = cc.apply_profiles(self, c["key"], c["model"], res, spec)
            out.append({"model": c["model"], "outcome": v["outcome"], "status": v["status"], "offers": rows,
                        "profiles": saved, "sent": client.http_requests > 0})
        return out

    def free_check_targets(self, model: str, source: str | None = None, provider: str | None = None) -> list[dict]:
        """The offers `free check` would send to (c): current rows of `model` (exact id), each at
        its source's shipped endpoints.yaml entry (style openai; the URL override in tests), at most FREE_CHECK_CAP.
        Raises NotFound / ValueError before any request."""
        from . import free as fr
        from .free import sources as fsrc
        from .free.views import check_source
        from .routing import norm
        check_source(source)
        _, offers = self._free_rows()
        rows = [o for o in offers if o["status"] == "current" and o["model"] == model and model != "all"
                and (source is None or o["source"] == source)
                and (provider is None or norm(o["provider"]) == norm(provider))]
        if not rows:
            raise NotFound(f"no current free offer for {model!r} (see `mll free list`)")
        if len(rows) > fr.FREE_CHECK_CAP:
            raise ValueError(f"free check would send {len(rows)} requests; at most {fr.FREE_CHECK_CAP} per run (use "
                             "--source or --provider)")
        out = []
        for o in rows:
            e = fsrc.shipped_endpoint(o.get("endpoint"))
            if e is None or e.api_style != "openai":
                raise ValueError(f"{o['source']}: {o.get('endpoint')} is not a shipped OpenAI-style endpoint; nothing "
                                 "sent")
            # the provider's `/providers` slug (the `pin:` value `free show` prints); none without one
            pin = o.get("pin") if (o["source"] == "openrouter" and o["basis"] == "free_id" and o["provider"]
                                   and not o["provider"].startswith(fr.NOT_CHECKED)) else None
            from .free.views import anonymous_kind
            out.append({"source": o["source"], "model": o["model"], "provider": o["provider"],
                        "endpoint": e.name, "base": fsrc.base_url(e.name), "pin": pin,
                        # v0.57.0: an offer known to answer without a key gets the anonymous check
                        "anonymous": anonymous_kind(o) is not None,
                        "needs_key": bool((o.get("facts") or {}).get("needs_key"))})
        return out

    @staticmethod
    def free_check_mode(target: dict, key: str | None) -> str:
        """v0.57.0: "anonymous" (no credential of any kind) without a key or for an offer known anonymous,
        else "keyed" (the key only to the offer's own endpoint)."""
        if not key and target.get("needs_key") and not target.get("anonymous"):
            return "needs_key"                # review minor: the tier says a key is needed; nothing is sent
        return "anonymous" if not key or target.get("anonymous") else "keyed"

    @staticmethod
    def free_check_key(target: dict, targets: list[dict], auth: str = "auto", api_key: str | None = None
                       ) -> str | None:
        """v0.60.0: the key one offer's check may carry: the caller's (REST, tests), none with --auth
        anonymous, else the key bound to the offer's origin (`keys.pick`; an unshaped MODELLENS_API_KEY only when every
        offer is on one origin)."""
        if api_key is not None:
            return api_key or None
        if auth == "anonymous":
            return None
        origins = {keys.origin(t["base"]) for t in targets}
        picked = keys.pick(target["base"], explicit=len(origins) == 1)
        return picked.key if picked else None

    def free_check(self, model: str, source: str | None = None, provider: str | None = None, *,
                   api_key: str | None = None, transport=None, progress=None, auth: str = "auto") -> dict:
        """`mll free check MODEL` (c, owner O-P): one keyed chat request per offer ("Reply with MLL.",
        `max_tokens` 1, no temperature/thinking, no retry, no redirect), the key only to the offer's endpoint
        (`client_for`); stores `usable = {status, at, note}` on the row, never the reply text."""
        from datetime import datetime, timezone

        from . import free as fr
        from .free import store as fst
        from . import chatcheck as cc
        targets = self.free_check_targets(model, source, provider)
        kmap = {id(t): self.free_check_key(t, targets, auth, api_key) for t in targets}   # never inside `t`
        for t in targets:
            t["mode"] = self.free_check_mode(t, kmap[id(t)])
            if auth == "key" and t["mode"] != "keyed":
                raise ValueError(keys.why_not(t["base"]) + "; nothing was sent")
        for t in targets:
            if t["mode"] == "keyed" and (foreign := fr.foreign_key(kmap[id(t)], {t["endpoint"]})):
                raise ValueError(foreign)
        skipped = [{**t, "usable": None, "nokey": None} for t in targets if t["mode"] == "needs_key"]
        targets = [t for t in targets if t["mode"] != "needs_key"]
        if not targets:
            raise ValueError("no key is bound to the hosts of this model's offers and every offer needs a key "
                             "(`mll keys`); nothing sent")
        # the anonymous check carries no provider pin, so one request per request base answers for every
        # offer of that base and model (as `free update` does); keyed checks stay one per offer (each pinned)
        units: list[tuple[str, dict]] = []
        bases: set = set()
        for t in targets:
            if t["mode"] == "keyed":
                units.append(("keyed", t))
            elif t["base"] not in bases:
                bases.add(t["base"])
                units.append(("anonymous", t))
        plans = [hooks.make_plan("free check", t["base"], "openai", model, kmap[id(t)],
                                 [hooks.stage("free:check", 1, 1, [fr.CHECK_PROMPT], fr.CHECK_MAX_TOKENS)],
                                 (i + 1, len(units))) if kind == "keyed" else
                 hooks.make_plan("free check", t["base"], "openai", model, None,
                                 [hooks.stage(cc.FREE_STAGE, 1, 1, [fr.CHECK_PROMPT], fr.CHECK_MAX_TOKENS)],
                                 (i + 1, len(units)), no_key="anonymous check")     # trial 0.57.0: never "--no-key"
                 for i, (kind, t) in enumerate(units)]
        results, sent = [], 0
        with hooks.command_parts("free check", plans):
            anon = [t for t in targets if t["mode"] == "anonymous"]
            if anon:
                results += self._free_check_anonymous(anon, model, transport, progress)
                sent += sum(1 for r in results if r.get("sent"))
            for t in targets:
                if t["mode"] != "keyed":
                    continue
                body = fr.check_body(model)
                if t["pin"]:
                    body["provider"] = {"only": [t["pin"]], "allow_fallbacks": False}
                key = kmap[id(t)]
                client = ep.client_for(t["base"], model, "openai", key, transport, progress=progress)
                status, data, note = None, None, None
                try:
                    status, _, data = client._http("POST", "/chat/completions", body, follow=False)
                except (hooks.PlanOnly, hooks.PlanOnlyBreach, hooks.LocalOnlyBreach):
                    raise
                except Exception as exc:  # noqa: BLE001 — a transport error is a result ("error"), not a crash
                    note = type(exc).__name__
                finally:
                    sent += client.http_requests
                usable = fr.usable_of(status, data, note, key,
                                      datetime.now(timezone.utc).isoformat(timespec="seconds"))
                results.append({**t, "usable": usable})
            con = fst.connect_rw()
            try:
                for r in results:
                    if r["mode"] == "keyed":
                        fst.set_usable(con, r["source"], r["model"], r["provider"], r["usable"])
            finally:
                con.close()
        return {"model": model, "results": [{k: r.get(k) for k in ("source", "provider", "endpoint", "mode", "usable",
                                                                    "nokey")} for r in results + skipped],
                "requests": sent}

    def _free_check_anonymous(self, targets: list[dict], model: str, transport, progress) -> list[dict]:
        """v0.57.0: the anonymous check of each target (`chatcheck.send`: no credential, the pinned body, 1
        output token, no redirect, no retry, no provider pin), written as `free update` writes it: the offer's `nokey`
        and the stored profiles of that base and model; never `usable`."""
        from datetime import datetime, timezone

        from . import chatcheck as cc
        from . import service_probes as sp
        from .free import store as fst
        try:
            spec = sp.load()
        except Exception:  # noqa: BLE001
            spec = None
        out = []
        groups: dict[str, list[dict]] = {}
        for t in targets:                     # one request per request base (no provider pin)
            groups.setdefault(t["base"], []).append(t)
        for base, group in groups.items():
            client = cc.client(base, model, "openai", transport, progress)
            res = cc.send(client, datetime.now(timezone.utc).timestamp())
            v = cc.value(res)
            con = fst.connect_rw()
            try:
                fst.set_nokey(con, [(t["source"], t["model"], t["provider"]) for t in group], v)
            finally:
                con.close()
            cc.apply_profiles(self, cc.base_key(base, "openai"), model, res, spec)
            out += [{**t, "usable": None, "nokey": v, "sent": k == 0 and client.http_requests > 0} for k, t in enumerate(group)]
        return out

    # ---- v0.49.0: imported scan data (plan)
    @staticmethod
    def _aimap_evidence(rec, model: str | None) -> list[Evidence]:
        from . import aimap
        scan = dict(rec.scan, model=({"name": model, **rec.meta.get(model, {})} if model else None))
        ev = []
        if rec.models:
            ev.append(Evidence(field="deployment.available_models", value=list(rec.models),
                               confidence=aimap.CONFIDENCE, source=aimap.SOURCE))
        if rec.scan.get("framework"):
            ev.append(Evidence(field="deployment.server", value=rec.scan["framework"], confidence=aimap.CONFIDENCE,
                               source=aimap.SOURCE))
        ev.append(Evidence(field="deployment.external_scan", value=scan, confidence=aimap.CONFIDENCE,
                           source=aimap.SOURCE, note="imported from AIMap: evidence, not a verdict"))
        return ev

    def import_aimap(self, loaded, *, dry_run: bool = False, max_profiles: int = 10_000) -> dict:
        """C1: one profile per (endpoint, model) of the LLM records in `loaded` (`aimap.load`). An existing profile
        (`Store.find_by_target`) gets its `aimap:` items replaced; equal items = unchanged (no save); a record older
        than the stored one is skipped (E4). Runs in a local-only scope: nothing is sent. `dry_run` writes nothing."""
        from . import aimap
        from .refine import EXTERNAL_PREFIXES
        from .store import StaleProfile
        skipped = dict(loaded.skipped)

        def skip(reason: str) -> None:
            skipped[reason] = skipped.get(reason, 0) + 1

        def newer(a: str | None, b: str | None) -> bool:     # review m3: a missing date is older than any
            return a is not None and (b is None or a > b)

        chosen: dict[tuple, tuple] = {}
        for rec in loaded.records:
            for model in rec.models or [None]:
                key = (ep.location_key(rec.location), model, rec.api_style)
                if key in chosen:
                    skip("duplicate")
                    if newer(chosen[key][0].last_seen, rec.last_seen):
                        continue
                chosen[key] = (rec, model)
        counts = {"new": 0, "updated": 0, "unchanged": 0}
        rows: list[dict] = []
        from .providers import endpoints_once
        with hooks.local_only("import"), endpoints_once():     # endpoints.yaml read once
            for rec, model in chosen.values():
                target = Target(kind="endpoint", location=rec.location, model_hint=model, api_style=rec.api_style)
                ev = self._aimap_evidence(rec, model)
                existing = self.store.find_by_target("endpoint", rec.location, model, api_style=rec.api_style)
                status, p = "new", None
                if existing is not None:
                    old = [e for e in existing.evidence if e.source.startswith(EXTERNAL_PREFIXES)]
                    stored = next((e.value for e in reversed(old) if e.field == "deployment.external_scan"
                                   and isinstance(e.value, dict)), None)
                    if stored is not None and stored.get("last_seen") and newer(stored["last_seen"], rec.last_seen):
                        skip("older than stored")
                        continue
                    if [e.model_dump() for e in old] == [e.model_dump() for e in ev]:
                        counts["unchanged"] += 1
                        rows.append({"status": "unchanged", "id": existing.id, "location": existing.target.location,
                                     "model": model})
                        continue
                    status = "updated"
                if counts["new"] + counts["updated"] >= max_profiles:
                    skip("over --max")
                    continue
                if not dry_run:
                    if existing is None:
                        p = self.store.save(build_profile(target, ev))
                    else:
                        was = existing.updated_at
                        existing.evidence = [e for e in existing.evidence
                                             if not e.source.startswith(EXTERNAL_PREFIXES)] + ev
                        try:
                            p = self.store.save(rebuild(existing), expect_updated_at=was)
                        except StaleProfile:
                            skip("changed meanwhile")
                            continue
                counts[status] += 1
                rows.append({"status": status, "id": (p.id if p else (existing.id if existing else None)),
                             "location": (existing.target.location if existing else rec.location), "model": model})
        return {"aimap_import_version": 1, "tool": aimap.TOOL, "dry_run": dry_run, "sha256": loaded.sha256,
                "files": loaded.files,
                "records": loaded.documents, "counts": counts, "skipped": dict(sorted(skipped.items())),
                "profiles": rows}

    # ---- detection
    def scan(self, path: str, opaque: bool = True, progress=None) -> list[ModelProfile]:
        # absolute, not resolve(): HF cache snapshot files are symlinks into blobs/, and the
        # cache path (models--org--name/snapshots/rev) is evidence we must keep
        root = Path(os.path.abspath(Path(path).expanduser()))
        if not root.exists():
            raise NotFound(f"path not found: {root}")
        out = []
        self.last_scan_errors = []
        self.last_scan_stats = {}         # v0.58.0 (review 8): {"tokenizer": N} files skipped as tokenizer files
        files.clear_checkpoint_cache()  # results never carry over between scans
        for unit in files.discover(root, opaque=opaque, stats=self.last_scan_stats):
            try:  # one unreadable model never aborts a scan (review M1)
                ev = files.detect_path(unit, opaque=opaque, progress=progress)
            except Exception as exc:  # noqa: BLE001
                err = f"{type(exc).__name__}: {str(exc)[:200]}"
                self.last_scan_errors.append(f"{unit}: {err}")
                try:
                    ev = files.failed_unit_evidence(unit, err)
                except OSError:
                    ev = []
            if ev:
                target = Target(kind="file", location=str(unit))
                same = self._opaque_unchanged(target, ev)    # v0.58.0 (review 3): an unchanged opaque file writes nothing
                out.append(same if same is not None else self.upsert(target, ev))
        return out

    def _opaque_unchanged(self, target: Target, evidence) -> ModelProfile | None:
        """v0.58.0 (review 3): the stored opaque profile when this scan's evidence equals its automated
        evidence (field, value, source, confidence, note); None otherwise (it is then saved as any rescan)."""
        from .detectors.opaque import is_opaque_profile
        if not any(e.field == "file.opaque" for e in evidence):
            return None
        existing = self.store.find_by_target("file", target.location, None)
        if existing is None or not is_opaque_profile(existing):
            return None
        auto = sorted(e.source for e in existing.evidence    # 1: derived:* is rebuilt from the compared items
                      if not e.source.startswith(("opaque:", "hf_cache:", "user", "derived:")))
        if auto and not all(s.startswith(KEEP_ON_RESCAN) for s in auto):
            return None
        key = lambda e: (e.field, repr(e.value), e.source, e.confidence, e.note)    # noqa: E731
        old = sorted(key(e) for e in existing.evidence if e.source.startswith(("opaque:", "hf_cache:")))
        return existing if old == sorted(key(e) for e in evidence) else None

    def resolve_endpoint_name(self, value: str, note=None):
        """v0.21.0 (owner checkpoint 3), moved from the CLI in v0.35.0: an argument containing `://` is a URL
        (always wins); otherwise a known endpoint name (exact, lower case); otherwise EndpointNameError before any
        request. Returns (base URL, entry or None); warnings go to `note`."""
        from . import endpoints
        if "://" in value:
            return value, None
        try:
            entry, warnings = endpoints.find(value)
        except endpoints.EndpointFileError as exc:
            raise EndpointNameError(ep.escape_control(str(exc))) from None
        for w in warnings:
            (note or (lambda s: None))(f"warning: {ep.escape_control(w)}")
        if entry is None:
            raise EndpointNameError(f"not a URL or known endpoint '{ep.escape_control(value)[:80]}' (see mll endpoints)")
        return entry.base_url, entry

    def prepare_probe(self, base_url: str, model: str | None = None, api_style: str | None = None,
                      api_key: str | None = None, guardrails: bool = True, *,
                      guardrail_level: int | None = None, intensity: int = 0, contribute: str | None = None,
                      contributor: str | None = None, no_key: bool = False, auth_header: str | None = None,
                      route_pref: list[str] | None = None, names: bool = False, note=None,
                      media: tuple = (), lpaths: tuple | None = None, prompts: str | None = None,
                      chat_check: bool = False, auth: str | None = None, skip: tuple = (),
                      explicit: bool = True, run_bound: tuple | frozenset = (), chat_index: Any = None,
                      chat_now: float | None = None, lenient: bool = False, bound_only: bool = False) -> "ProbePrep":
        """v0.44.0: `prompts` names a prompt set (`mll prompts`), read and checked here, once (the plan's hash is what
        is sent). v0.35.0: every check and choice of one probe before any request, on the
        caller's thread: with `names` (the CLI) the endpoint name is resolved and the CLI's notes are given to `note`
        in their 0.34.0 order; then the argument checks, the route preference against the stored profile, the stages
        and the listed price. Raises on any refusal (nothing sent, nothing written)."""
        from . import routing
        from . import service_probes as sp
        say = note or (lambda s: None)
        ep.check_url(base_url)      # v0.43.3: before any note, plan, request or write
        intensity = ep.checks_level(intensity)    # v0.60.0: every level runs every check
        if auth is not None:                # v0.60.0: the ladder decides the key and the check below
            if auth not in keys.AUTH_MODES:
                raise ValueError(f"--auth is one of {', '.join(keys.AUTH_MODES)}")
            if no_key:
                auth = "anonymous"
            no_key, chat_check, api_key = auth == "anonymous", False, None
        typed_header = auth_header
        if chat_check and not no_key:       # v0.54.0: opt-in, unkeyed only
            raise ep.NoKeyError("--chat-check sends one chat without any credential: it goes with --no-key")
        written = base_url
        withhold = False            # v0.43.0 (review M5): a remote `auth: none` endpoint named by NAME gets no key
        if names:
            base_url, known = self.resolve_endpoint_name(base_url, say)
            if known is not None:
                api_style = api_style or known.api_style
                if auth_header is None and known.auth == "bearer" and api_style == "anthropic" and not no_key:
                    auth_header = "bearer"  # the default for keyed runs; only a typed one is refused
                remote = hooks.host_class(base_url) not in ("loopback", "private")
                if known.auth == "none" and remote and not no_key:
                    if auth_header is not None:
                        raise ep.AuthHeaderError(f"endpoint {known.name} takes no key when named: --auth-header needs "
                                                 f"its URL ({ep.escape_control(base_url)[:120]})")
                    withhold = True
                    if os.environ.get("MODELLENS_API_KEY") or api_key:
                        say(f"note: endpoint {known.name} expects no key; none is sent (to use your own key, probe "
                            f"its URL: mll probe {ep.escape_control(base_url)[:120]} …)")
                elif known.auth == "none" and not no_key and os.environ.get("MODELLENS_API_KEY"):
                    kfam = families.get(api_style)
                    if kfam is not None and kfam.header == ep.NO_AUTH:      # v0.48.1 (backlog 198): ollama/tgi/llamacpp
                        say(f"note: endpoint {known.name} expects no key; " + (
                            "the key is sent as a bearer token (--auth-header bearer)" if auth_header == "bearer" else
                            f"none is sent ({kfam.name} style sends a key only with --auth-header bearer)"))
                    else:
                        say(f"note: endpoint {known.name} expects no key; the key is sent with the style's default "
                            "header (use --no-key to send none)")
        if api_style is not None and api_style not in ep.STYLES:       # v0.48.0 (D1): REST takes any string
            raise ep.FamilyRefused(f"unknown API style {ep.escape_control(str(api_style))[:40]!r} (one of "
                                   f"{', '.join(ep.STYLES)}); nothing was sent")
        fam = families.get(api_style)
        if fam is not None:                 # v0.48.0 (D8): refused before any note, plan or request
            for what, on in (("--route-pref", bool(route_pref)), ("--media", bool(media)),
                             ("--chat-check", chat_check)):
                if on:
                    raise families.refuse(fam.name, what)
            model = fam.check_model(fam.canonical_model(model))      # D5, m4: before the store is asked about it
        if (cut := ep.chat_url_base(base_url, api_style)) is not None:     # v0.43.0: before the rest
            say(f"note: {ep.CHAT_URL_NOTE.format(base=ep.escape_control(cut)[:200])}")
            base_url = cut
        ladder = None
        if bound_only and explicit and self._stored_target(base_url, model):
            explicit = False                # owner item 5: a stored target follows the ladder (mll-gui)
        if auth is not None:                # v0.60.0: the check ladder of this target
            ladder, no_key, api_key, chat_check = self._ladder(base_url, model, api_style, fam, auth, skip, explicit,
                                                               run_bound, withhold, auth_header, chat_index, chat_now,
                                                               say)
            if no_key and typed_header is None:
                auth_header = None          # an endpoint name's default header goes with a key only
        key_rule = key_note = None
        if auth is None and not api_key and not no_key and not withhold:
            # v0.69.1: REST and library callers get the rule of a URL typed after `mll probe`, never the raw variable
            picked = keys.pick(base_url, explicit=explicit, run_bound=run_bound)
            if picked is not None:
                api_key, key_rule = picked.key, picked.rule
            elif os.environ.get(keys.ENV) and ep.effective_auth_header(ep.style_for(base_url, api_style), auth_header,
                                                                       None) != ep.NO_AUTH:
                key_note = f"note: {keys.ENV} is not sent: {keys.why_not(base_url)}"
                say(key_note)
        if fam is not None and intensity >= 1 and not no_key:
            say(f"note: {fam.name} style: no {families.SKIPPED} (OpenAI and Anthropic style only)")
        if names:
            if not route_pref and not no_key and (api_style or "openai") == "openai" \
                    and "anthropic.com" not in base_url:
                stored_pref = routing.stored(self.store.find_by_target("endpoint", base_url, model))
                if stored_pref:              # say so before any request when a choice is reused
                    say(f"route preference: {routing.shown(stored_pref)} (stored)")
        req = routing.parse(route_pref)                  # v0.27.0: usage errors before anything else
        from . import listing_paths as lp
        if lpaths is None:                  # v0.41.0 (m2): read once per command; a multi-target caller passes its own
            lpaths, warns = lp.load()
            for w in warns:
                say(f"warning: {ep.escape_control(w)}")
        common = dict(base_url=base_url, model=model, api_style=api_style, api_key=api_key,
                      intensity=intensity, auth_header=auth_header, written=written, lpaths=tuple(lpaths),
                      key_rule=key_rule, key_note=key_note)
        if no_key and ladder is not None and auth == "auto":
            # v0.60.0: the ladder chose the anonymous checks (no key bound to this host): the options that
            # need a key are refused for one target, dropped with a note on a --targets line (`lenient`)
            needs = [name for name, on in (("--route-pref", req is not None), ("--contribute", contribute),
                                           ("--auth-header", auth_header is not None),
                                           ("--guardrail-level", guardrail_level not in (None, 0)),
                                           ("--media", bool(media)), ("--prompts", bool(prompts))) if on]
            if needs and not lenient:
                raise ep.NoKeyError(f"{keys.why_not(base_url)}: {', '.join(needs)} needs a key; nothing was sent")
            if needs:
                say(f"note: no key bound to this host: {', '.join(needs)} not applied (anonymous checks only)")
                req = None
                contribute = False
                auth_header = guardrail_level = None
                media, prompts = (), None
                common.update(auth_header=None)
        if no_key:
            if req is not None:
                raise ep.NoKeyError("--no-key sends no chat request: --route-pref cannot be used with it")
            bad = [name for name, on in (("--contribute", contribute), ("--auth-header", auth_header is not None),
                                         ("--guardrail-level", guardrail_level not in (None, 0)),
                                         ("--media", bool(media)), ("--prompts", bool(prompts))) if on]
            if bad:
                raise ep.NoKeyError(f"--no-key sends no chat request: {', '.join(bad)} cannot be used with it")
            style = ep.style_for(base_url, api_style)
            from . import chatcheck
            if chat_check and not chatcheck.checkable(style):       # v0.54.0: before any plan
                raise ep.NoKeyError(chatcheck.FAMILY_TEXT.format(style=style))
            if chat_check and not model:    # the check asks one model
                raise ep.NoKeyError("--chat-check needs --model (the anonymous check asks one model)")
            n = len(sp.keyless_probes(sp.load(), intensity, style, model, no_key=True))
            n_lp = len(lp.parts(lpaths, base_url, style, intensity, keyed=False, no_key=True)[0])
            if not n and not n_lp and not chat_check:     # v0.48.1 (backlog 196): never a profile stored after 0 requests
                raise ep.NoKeyError(ep.NOKEY_NOTHING_TEXT.format(style=style))
            stages = [hooks.stage("keyless", n, n)] + ([hooks.stage(lp.STAGE_NOKEY, n_lp, n_lp)] if n_lp else [])
            if chat_check:
                from . import free as fr
                stages.append(hooks.stage(chatcheck.STAGE, 1, 1, [fr.CHECK_PROMPT], fr.CHECK_MAX_TOKENS))
            host = self._host_stage(stages, base_url, intensity)
            return ProbePrep(**common, style=style, no_key=True, stages=stages,
                             listed_price=self._listed_price(base_url, model, style),
                             plan_text=ep.keyless_plan_text(n, n_lp, 1 if chat_check else 0),
                             host=host, chat_check=bool(chat_check), ladder=ladder)
        # v0.20.0: 0 none, 1 today's probes, 2 adds the rephrasings; None = 1, or 0 with guardrails=False
        level = ep.resolve_guardrail_level(guardrails, guardrail_level)
        guardrails = level > 0
        if contribute:                                  # refuse bad arguments before any request
            sp.check_bundle_args(contribute, contributor)
        style = ep.style_for(base_url, api_style)
        ep.check_auth_header(style, auth_header)        # v0.21.0: before any request
        if withhold:                                    # v0.43.0 (review M5): client_for and the plan withhold the key
            auth_header = common["auth_header"] = ep.NO_AUTH
        if style == "anthropic" and any(n != "image-in" for n in media):     # v0.39.0
            from .media import MediaUsage
            raise MediaUsage("Anthropic style measures image-in only (--media audio-in/audio-out are OpenAI style)")
        # v0.27.0: presets expand against the stored profile of this target, refused before any request
        known = self.store.find_by_target("endpoint", base_url, model, api_style=style)     # v0.48.0 (R1)
        if req is not None and req.preset == routing.PIN:    # v0.33.0: a first probe pins against the free rows
            from .free.link import PinContext, pin_context
            ctx = pin_context(known, base_url, model)
            resolved = routing.resolve(req, ctx, style)
            if isinstance(ctx, PinContext):              # field trial F1: the slug `free check` sends
                resolved = ctx.to_slug(resolved)
        else:
            resolved = routing.resolve(req, known, style)
        if resolved is None and style == "openai":      # a re-probe reuses the stored choice (R1)
            resolved = routing.stored(known)
        pref = resolved if isinstance(resolved, dict) else None
        custom = None
        if prompts:                                     # v0.44.0: read once; a prompt holding the key refuses
            from . import prompt_sets as psets
            custom = psets.load(prompts)
            if (why := psets.key_problem(custom, api_key or os.environ.get("MODELLENS_API_KEY"))) is not None:
                raise psets.PromptSetError(why)
        spec = sp.load()
        n_kl = len(sp.keyless_probes(spec, intensity, style))
        n_dp = len(sp.data_policy_probes(spec, intensity, style))
        keyed = bool(api_key) and not withhold      # v0.69.1
        # v0.48.0 (R3): ollama/tgi/llamacpp send no key by default; v0.48.1: from the typed header only,
        # as the probe's client and its plan's credential line (a probe never reuses a stored header)
        if fam is not None and ep.effective_auth_header(style, auth_header, None) == ep.NO_AUTH:
            keyed = False
        lp_n = tuple(len(x) for x in lp.parts(lpaths, base_url, style, intensity, keyed))
        from . import api_routes as ar      # v0.59.0
        n_rt = ar.count(spec.api_routes, base_url, style, intensity, keyed)
        stages = ep.probe_stages(guardrails, style, sp.count(intensity, style), level,
                                 keyless=n_kl, data_policy=n_dp, generation=pref is not None,
                                 media=tuple(media), paths_nokey=lp_n[0], paths_key=lp_n[1], custom=custom,
                                 routes=n_rt)
        if chat_check:                      # v0.60.0: tier 1 of a keyed probe, sent without any credential
            from . import chatcheck
            from . import free as fr
            stages.append(hooks.stage(chatcheck.STAGE, 1, 1, [fr.CHECK_PROMPT], fr.CHECK_MAX_TOKENS))
        host = self._host_stage(stages, base_url, intensity)
        return ProbePrep(**common, style=style, no_key=False, stages=stages, host=host, ladder=ladder,
                         chat_check=bool(chat_check),
                         listed_price=self._listed_price(base_url, model, style),
                         plan_text=ep.plan_line("probe", ep.probe_expected(spec, style, guardrails,
                                                                           intensity, level, pref is not None,
                                                                           tuple(media), lp_n,
                                                                           len(custom.probes) if custom else 0,
                                                                           n_rt)),
                         level=level, guardrails=guardrails, pref=pref, contribute=contribute,
                         contributor=contributor, media=tuple(media), custom=custom)

    def _stored_target(self, base_url, model) -> bool:
        """Owner item 5: a stored endpoint profile of this target (`find_by_target`: every spelling `location_key`
        folds), as resolved here (after NAME resolution and the chat-path cut)."""
        try:
            return self.stored_at(base_url) is not None
        except Exception:  # noqa: BLE001 — unreadable = treat as stored (the safe side)
            return True

    def stored_at(self, url):
        """Re-check 2 (M1, M2): the newest stored endpoint profile at this location by `location_key` alone (any model,
        any style), or None."""
        from .detectors.endpoint import location_key
        k = location_key(str(url))
        if not k:
            return None
        for r in self.store.list():               # newest updated_at first
            if r.get("kind") == "endpoint" and location_key(str(r.get("location") or "")) == k:
                return self.store.get(r["id"])
        return None

    def _ladder(self, base_url, model, api_style, fam, auth, skip, explicit, run_bound, withhold, auth_header,
                chat_index, chat_now, say) -> tuple:
        """v0.60.0: (ladder info, no_key, api_key, chat_check) of one target. A key only from `keys.pick` for
        this origin; without one a remote host gets the anonymous probe (tiers 0+1) and a loopback/private host, a NAME
        of an `auth: none` endpoint or a keyless family the full probe without a key (as before). The anonymous check
        (tier 1) when a model is known, the style is OpenAI/Anthropic, the host is remote, it is due (once a day) and not skipped."""
        import time as _time

        from . import chatcheck
        style = ep.style_for(base_url, api_style)
        picked = None
        if auth != "anonymous" and not withhold:
            picked = keys.pick(base_url, explicit=explicit, run_bound=run_bound)
        if auth == "key" and picked is None:
            raise ep.NoKeyError(keys.why_not(base_url) + "; nothing was sent")
        local = hooks.host_class(base_url) in ("loopback", "private")
        fam_nokey = fam is not None and ep.effective_auth_header(style, auth_header, None) == ep.NO_AUTH
        no_key = picked is None and (auth == "anonymous" or not (local or withhold or fam_nokey))
        env = os.environ.get(keys.ENV)
        if picked is None and auth == "auto" and env and keys.shape_vendor(env) and not withhold:
            say(f"note: MODELLENS_API_KEY looks like a {keys.shape_vendor(env)} key: not sent to "
                f"{keys.origin_text(keys.origin(base_url)) if keys.origin(base_url) else 'this host'} (`mll keys bind "
                "HOST` to send it there)")
        why = None
        chat = False
        if "chat-check" in skip:
            why = "skipped"
        elif not model:
            why = "no model"
        elif fam is not None or not chatcheck.checkable(style):
            why = f"{style} style"
        elif local:                         # tier 1 runs by itself on remote hosts only
            why = "local host"
        else:
            index = chat_index if chat_index is not None else chatcheck.Index(self)
            now = chat_now if chat_now is not None else _time.time()
            chat = chatcheck.due(index, chatcheck.base_key(base_url, style), model, now)
            why = None if chat else "checked in the last 24 h"
        info = {"anonymous": True, "chat_check": chat, "chat_check_why": why,
                "keyed": {"var": picked.var, "origin": picked.origin, "rule": picked.rule} if picked else None,
                "full_without_key": picked is None and not no_key}
        return info, no_key, (picked.key if picked else None), chat

    @staticmethod
    def _host_stage(stages: list, base_url: str, intensity: int) -> str | None:
        """v0.42.0: at intensity >= 2 on a remote host, the last stage `host details` (DNS + RDAP, keyless,
        to the resolver and the registries); the host, or None."""
        from . import hostinfo
        got = hostinfo.probe_span(base_url, intensity)
        if got is None:
            return None
        host, lo, hi = got
        stages.append(hooks.stage(hostinfo.STAGE, lo, hi))
        return host

    def _host_details(self, preps: list, transport=None, progress=None) -> dict:
        """v0.42.0: the `host details` stage of these probes, once per distinct host (main thread, inside the scope)."""
        from . import hostinfo
        hosts = [p.host for p in preps if p.host]
        if not hosts:
            return {}
        return hostinfo.probe_lookup(hosts, transport=transport, progress=progress)

    @staticmethod
    @keys.ladder()                      # v0.69.1: plan and requests use the picked key or none
    def probe_plan(prep: "ProbePrep", part: tuple[int, int] = (1, 1)):
        """The probe's request plan (part i of n of one guarded command); main thread."""
        if prep.no_key:
            return hooks.make_plan("probe", prep.base_url, prep.style, prep.model, None, prep.stages, part,
                                   listed_price=prep.listed_price, no_key=prep.keyless_reason or True,
                                   ladder=prep.ladder)
        return hooks.make_plan("probe", prep.base_url, prep.style, prep.model, prep.key, prep.stages, part,
                               listed_price=prep.listed_price, auth_header=prep.auth_header,
                               route_pref=prep.pref["provider"] if prep.pref else None, ladder=prep.ladder)

    @keys.ladder()
    def measure_probe(self, prep: "ProbePrep", transport=None, *, progress=None,
                      plan_shown: bool = False) -> tuple[list[Evidence], dict]:
        """v0.35.0: the probe's requests only (`detect_endpoint` / `detect_keyless`); never the store and no plugin code
        besides the guarded hooks, so a worker thread may run it inside the command's scope. AuthRejected,
        ModelNotServed and other errors are raised for the caller to store on its own thread."""
        if prep.no_key:
            return ep.detect_keyless(prep.base_url, prep.model, prep.style, transport, progress=progress,
                                     intensity=prep.intensity, plan_shown=plan_shown, lpaths=prep.lpaths,
                                     chat_check=prep.chat_check)
        from .secrets import scrub_evidence
        ev, details = ep.detect_endpoint(prep.base_url, prep.model, prep.api_style, prep.api_key, prep.guardrails,
                                         transport, progress=progress, intensity=prep.intensity,
                                         guardrail_level=prep.level, auth_header=prep.auth_header, route_pref=prep.pref,
                                         plan_shown=plan_shown, media=prep.media, lpaths=prep.lpaths, custom=prep.custom)
        if prep.chat_check:                 # v0.60.0: tier 1, last, through a client that holds no key
            from . import chatcheck
            c = chatcheck.client(prep.base_url, details.get("model") or prep.model, prep.style, transport,
                                 progress=progress)
            res = chatcheck.send(c)
            ev += chatcheck.evidence(res)
            details["chat_check"] = chatcheck.value(res)
            details["calls"] = (details.get("calls") or 0) + c.http_requests
        # v0.52.1: a served id or header that echoes the key is never stored
        return scrub_evidence(ev, [prep.key, prep.api_key, os.environ.get("MODELLENS_API_KEY")]), details

    def _store_rejected(self, prep: "ProbePrep", exc: ep.AuthRejected) -> None:
        """v0.21.0: keep what was learned before a 401/403; sets `exc.profile_id`."""
        note = exc.stop_note                # v0.41.0 (M2): ChatNotFound says no chat API answered at this base
        tgt = Target(kind="endpoint", location=prep.base_url, model_hint=exc.details.get("model"),
                     api_style=exc.details.get("api_style") or prep.style)
        from .secrets import scrub_evidence     # v0.52.1
        ev = [e.model_copy(update={"note": f"{e.note}; {note}" if e.note else note}) for e in
              scrub_evidence(exc.evidence, [prep.key, prep.api_key, os.environ.get("MODELLENS_API_KEY")])]
        exc.profile_id = self._store_partial(tgt, ev, exc.details.get("keyless"), exc.details, prep.key).id

    def _store_not_served(self, prep: "ProbePrep", exc: ep.ModelNotServed):
        """v0.17.0: a known profile records it (M6) and NotServed is raised; otherwise the error itself."""
        existing = self.store.find_by_target("endpoint", prep.base_url, exc.model, api_style=prep.style)   # v0.48.0
        if existing is None:
            raise exc
        st = drift_mod.record_not_served(self, existing, exc, drift_mod._now(), "drift:probe")
        raise NotServed(existing.id, st, str(exc)) from None

    def _store_keyless(self, prep: "ProbePrep", ev: list[Evidence], details: dict) -> tuple[ModelProfile, dict]:
        target = Target(kind="endpoint", location=prep.base_url, model_hint=prep.model, api_style=prep.style)
        return self._store_partial(target, ev, details.get("keyless"), details), details

    def probe(self, base_url: str, model: str | None = None, api_style: str | None = None,
              api_key: str | None = None, guardrails: bool = True, transport=None, *,
              guardrail_level: int | None = None, progress=None, intensity: int = 0,
              contribute: str | None = None, contributor: str | None = None, no_key: bool = False,
              auth_header: str | None = None, route_pref: list[str] | None = None, names: bool = False,
              note=None, media: tuple = (), prompts: str | None = None,
              chat_check: bool = False, auth: str | None = None, skip: tuple = (),
              bound_only: bool = False) -> tuple[ModelProfile, dict]:
        """v0.21.0: `no_key` sends no credential at all (keyless reconnaissance only); `auth_header`
        (Anthropic style) x-api-key or bearer. A keyed probe whose first chat gets 401/403 stores what it
        learned before (stage-wise) and re-raises `endpoint.AuthRejected` with `profile_id` set.
        v0.35.0: prepare (`prepare_probe`; `names`/`note` are the CLI's endpoint names and notes) → `run_probe`."""
        prep = self.prepare_probe(base_url, model, api_style, api_key, guardrails, guardrail_level=guardrail_level,
                                  intensity=intensity, contribute=contribute, contributor=contributor,
                                  no_key=no_key, auth_header=auth_header, route_pref=route_pref,
                                  names=names, note=note, media=media, prompts=prompts, chat_check=chat_check,
                                  auth=auth, skip=tuple(skip), bound_only=bound_only)
        return self.run_probe(prep, transport, progress=progress)

    @keys.ladder()
    def run_probe(self, prep: "ProbePrep", transport=None, *, progress=None) -> tuple[ModelProfile, dict]:
        """One prepared target: one guarded command, its requests, then the store (0.34.0's single probe)."""
        plan = self.probe_plan(prep)
        if prep.no_key:                                 # `mll probe --no-key`
            with hooks.command("probe", plan):
                ev, details = self.measure_probe(prep, transport, progress=progress)
                if (hd := self._host_details([prep], transport, progress)):
                    details["host_details"] = hd
            details["no_key"] = True            # v0.60.0: the ladder may choose this path by itself
            if prep.ladder:
                details["ladder"] = prep.ladder
            return self._store_keyless(prep, ev, details)
        with hooks.command("probe", plan):   # v0.16.0: plugins may price or refuse it before any request
            try:
                ev, details = self.measure_probe(prep, transport, progress=progress)
            except ep.AuthRejected as exc:       # v0.21.0: keep what was learned, re-raise
                self._store_rejected(prep, exc)
                exc.add_reason(prep.key_note)    # v0.69.1
                raise
            except ep.ModelNotServed as exc:     # v0.17.0: a known profile records it (M6); otherwise an error
                self._store_not_served(prep, exc)
            if (hd := self._host_details([prep], transport, progress)):     # v0.42.0: last, keyless
                details["host_details"] = hd
        if prep.key_note:
            details["key_note"] = prep.key_note          # v0.69.1
        return self.store_probe(prep, ev, details)

    def store_probe(self, prep: "ProbePrep", ev: list[Evidence], details: dict) -> tuple[ModelProfile, dict]:
        """v0.35.0: a keyed probe's measured evidence into its profile (main thread): drift on a re-probe, kept
        guardrail findings, keyless and routing evidence, the upsert, then a `--contribute` bundle."""
        from . import service_probes as sp
        base_url, intensity, level, pref = prep.base_url, prep.intensity, prep.level, prep.pref
        spd = details.get("service_probe") or {}
        replies = spd.pop("_replies", {})               # raw replies never leave this method (review M9)
        target = Target(kind="endpoint", location=base_url, model_hint=details["model"],
                        api_style=details["api_style"])
        key = prep.key
        if spd.get("summary"):                          # v0.17.0: only with a stored summary
            ev.append(Evidence(field="deployment.sigprobe_intensity", value=intensity, confidence=0.9,
                               source="drift:probe"))
        existing = self.store.find_by_target("endpoint", base_url, details["model"], api_style=details["api_style"])
        from . import listings                              # v0.70.0
        ev = drift_mod.own_entry(existing, lambda: drift_mod._history(self, existing.id), ev, ev)
        ev = ev + listings.read_time(ev, drift_mod._now())
        dev = drift_mod.on_probe(self, existing, ev, details["model"], key, intensity,
                                 spd.get("summary"))
        if dev:                                         # v0.17.0: a re-probe warns when cheap signals changed
            ev += dev
            details["drift"] = next((e.value for e in dev if e.field == "deployment.drift"), [])
        if existing is not None:                        # v0.20.0 (owner: keep them): a lower level never erases level 2
            ev = ep.carry_guardrails(existing.evidence, level, ev, drifted=bool(details.get("drift")))
            if (kept := ep.kept_findings(ev)):
                if level >= 2:          # this run's level-2 results were not stored; say what they were
                    kept["rerun"] = ep.rerun_counts(details.get("guardrail_results", []), level)
                details["guardrail_kept"] = kept
        if level >= 2 and "guardrail_kept" not in details:      # a stopped run with nothing earlier
            note = ep.level_note(ev)
            if note and ep.not_good(note[1]):
                details["guardrail_stopped"] = note[1]
        from . import chatcheck as _cc      # v0.60.0: this run's anonymous check follows chatcheck.merge
        chat_new = [e for e in ev if _cc.is_chat_source(e.source)]
        ev, keep_keyless = self._keyless_kept(existing, ev, details.get("keyless"))
        if chat_new:
            old_chat = [e for e in (existing.evidence if existing else []) if _cc.is_chat_source(e.source)]
            merged_chat = _cc.merge(old_chat, chat_new)
            ev = ev + merged_chat
            prev_keep = keep_keyless
            keep_keyless = (lambda e, _k=prev_keep: False if _cc.is_chat_source(e.source) else _k(e))
        ev, keep_policy = self._routing_kept(existing, ev, details, pref)
        ev, keep_media = self._media_kept(existing, ev, details.get("media"))
        replaced = {e.source for e in ev}
        from . import listing_paths as lp   # v0.41.0 (M4): rows per auth part, catalogue ids by part or /models
        keep_paths = (lambda e: e.source.startswith(lp.SOURCE_PREFIX) and not lp.replaced(e, replaced))
        profile = self._upsert(target, ev,
                               lambda e: (_plugin_source(e.source) and e.source not in replaced) or keep_keyless(e)
                               or keep_policy(e) or keep_media(e) or keep_paths(e),
                               scope=self._recon_scoped,
                               before_save=drift_mod.probe_exposure(self, existing, key, details))
        if prep.contribute:                           # CLI only (`--contribute DIR`)
            from . import __version__
            try:
                doc = sp.bundle(replies, base_url=base_url, api_style=details["api_style"], model=details["model"],
                                key=key, matched=spd.get("matched", []),
                                softmatched=spd.get("softmatched", []), contributor=prep.contributor,
                                mll_version=__version__)
            except sp.BundleRefused as exc:
                raise sp.BundleRefused(f"{exc} (the probe's profile saved as {profile.id})") from None
            details["contribution"] = str(sp.write_bundle(prep.contribute, doc))
        return profile, details

    @keys.ladder()
    def probe_many(self, preps: list["ProbePrep"], *, transport=None, progress=None, parallel: int = 8,
                   host_interval: float = 0.0, state: dict | None = None, on_row=None, rng=None,
                   host_note=None) -> list["ProbeRow"]:
        """v0.35.0: several prepared targets as parts of one guarded `probe` command
        (every plan shown to plugins before any request; plan-only stops with all parts), the plan lines printed here,
        then measured per host by the shared engine (one worker and one open request per host, paced by
        `host_interval`) and stored on this thread as results arrive; rows returned (and emitted) in input order.
        `state["interrupted"]` (the CLI's Ctrl-C flag) stops every target before its next request."""
        import random as _random
        from . import parallel as par
        from .progress import Progress
        if not 1 <= parallel <= drift_mod.PARALLEL_MAX:
            raise ValueError(f"--parallel is 1-{drift_mod.PARALLEL_MAX}")
        state = state if state is not None else {}
        n = len(preps)
        named = {keys.origin(p.base_url) for p in preps if p.key_rule == "explicit"}
        if len(named) > 1:                  # v0.69.1: "the one named target" holds for one origin only
            raise ValueError(f"{keys.ENV} is not sent to several hosts at once: bind each (`mll keys bind HOST`), or pass "
                             "api_key; nothing was sent")
        plans = [self.probe_plan(p, (i + 1, n)) for i, p in enumerate(preps)]
        prog = Progress.null() if (progress is None or hooks.plan_only()) else progress
        aborts = drift_mod.ABORTS

        def measure_one(i: int, tr, w) -> tuple:
            if w.stopping():
                return "stopped", 0
            try:
                return "ok", self.measure_probe(preps[i], tr, progress=progress, plan_shown=True)
            except par.SweepStopped:
                return "stopped", w.sent
            except aborts:
                raise
            except Exception as exc:  # noqa: BLE001 — one target's failure is its row (stored on the main thread)
                return "error", exc

        def not_run(i: int) -> ProbeRow:
            return ProbeRow(i + 1, n, preps[i].written, preps[i].model, "not run", drift_mod.EXIT_ERROR,
                            reason="interrupted")

        def finish(i: int, payload) -> ProbeRow:
            kind, val = payload
            prep, row = preps[i], not_run(i)
            if kind == "stopped":                   # v0.35.1 (C2): cut after sending something = `stopped`
                if val:
                    row.status, row.requests_sent = "stopped", val
                return row
            row.status, row.code, row.reason = "error", drift_mod.EXIT_ERROR, None
            try:
                if kind == "ok":
                    ev, details = val
                    p, details = (self._store_keyless(prep, ev, details) if prep.no_key
                                  else self.store_probe(prep, ev, details))
                    row.status, row.code, row.pid, row.calls = "ok", drift_mod.EXIT_OK, p.id, details.get("calls")
                elif isinstance(val, ep.AuthRejected):  # partial store, an error row
                    row.calls = (val.details or {}).get("calls")
                    self._store_rejected(prep, val)
                    row.pid = val.profile_id
                    row.reason = f"{val.stop_note}; what it learned before is stored"
                elif isinstance(val, ep.ModelNotServed):
                    try:
                        self._store_not_served(prep, val)
                    except NotServed as ns:         # a known profile: recorded, exit 4
                        row.status, row.code, row.pid, row.reason = ("not served", drift_mod.EXIT_NOT_SERVED, ns.pid,
                                                                     str(val))
                    except ep.ModelNotServed:       # review minor: no stored profile = an error row
                        row.reason = str(val)
                else:
                    row.reason = str(val) if isinstance(val, RuntimeError) else f"{type(val).__name__}: {val}"
            except Exception as exc:  # noqa: BLE001 — a store failure is this target's row
                row.status, row.code, row.reason = "error", drift_mod.EXIT_ERROR, f"{type(exc).__name__}: {exc}"
            return row

        with hooks.command_parts("probe", plans):
            for i, p in enumerate(preps):               # review minor: every plan line here, before any request
                prog.plan(f"{i + 1}/{n} {p.plan_text}")
            rows = par.run_parallel(
                n, location_of=lambda i: preps[i].base_url,
                weight=lambda i: sum(s.requests_min for s in preps[i].stages), measure=measure_one, finish=finish,
                not_run=not_run, on_row=on_row, state=state, rng=rng or _random.Random(), parallel=parallel,
                host_interval=host_interval, transport=transport, prog=prog, aborts=aborts, stop_on_interrupt=True)
            # v0.42.0 (review M4): host details after the workers, on this thread, each host and address once
            done = [preps[r.index - 1] for r in rows if r.status not in ("not run", "stopped")]
            if done and not state.get("interrupted"):
                hd = self._host_details(done, transport, prog)
                if hd and hd.get("note") and host_note is not None:
                    host_note(f"note: host details: {ep.escape_control(str(hd['note']))}")
            return rows

    @staticmethod
    def _routing_kept(existing: ModelProfile | None, ev: list[Evidence], details: dict, pref: dict | None):
        """v0.27.0: the route preference used (stored only when given), the routing findings of this run, and whether
        the earlier `deployment.data_policy` is kept: only when this run sent no data-policy stage and its listing is
        still OpenRouter-shaped (listing metadata a run did not re-read is kept, never re-dated)."""
        from . import routing
        ev = list(ev) + routing.evidence(pref)
        ran = "data_policy" in details
        shape = ep.listing_shape_of(ev)
        old = [e for e in (existing.evidence if existing else []) if e.field == routing.POLICY_FIELD]
        keep_old = bool(old) and not ran and shape == "openrouter"
        policy = next((e.value for e in reversed(ev) if e.field == routing.POLICY_FIELD), None)
        if policy is None and keep_old:
            policy = old[-1].value
        g = details.get("generation_detail") or {}
        items = routing.findings(pref["provider"] if pref else None, ep.served_claim(g.get("served_by"), ev),
                                 g.get("others") or [], policy)     # v0.43.2 (A5): from either claim
        if items:
            ev = routing.with_routing_findings(ev, [*[x for e in ev if e.field == "deployment.listing_findings"
                                                      for x in (e.value or []) if str(x).startswith(routing.FINDING)],
                                                    *items])
        return ev, (lambda e: keep_old and e.field == routing.POLICY_FIELD and e.source == "listing:openrouter")

    # ---- v0.21.0: keyless reconnaissance and partial runs
    def _listed_price(self, base_url: str, model: str | None, style: str | None = None) -> dict | None:
        """mll-cost 0.1.1 (2): the stored profile's `deployment.listed_price` with the profile's date, for
        `RequestPlan.listed_price`; never fetched."""
        p = self.store.find_by_target("endpoint", base_url, model, api_style=style)   # v0.48.0
        lp = p.get("deployment.listed_price") if p is not None else None
        return {**lp, "as_of": str(p.updated_at)[:10]} if isinstance(lp, dict) else None

    PARTIAL_STAGES = ("keyless:", "listing:", "endpoint:GET /models", "catalogue:")    # v0.41.0 (M4): listing paths

    def _store_partial(self, target: Target, evidence: list[Evidence], kdet: dict | None = None,
                       details: dict | None = None, key: str | None = None) -> ModelProfile:
        """Revision B1: a `--no-key` run or a keyed run stopped by 401/403 is partial. A new target is stored as it is.
        On an existing profile only the stages of PARTIAL_STAGES count: the keyless stage, the listing and its metadata;
        each one that ran replaces that stage's earlier evidence, everything else is kept (identity, sampling,
        service probes, guardrails; the matches on a rejected chat are not stored over a measured profile).
        User corrections are never replaced. Drift compares the listing's own signals only (v0.70.0:
        `drift.on_partial`; the changes go to `details["drift"]`).
        v0.44.3: a keyless stage that ran (`kdet`, the run's `details["keyless"]`) without an answer
        keeps the earlier `keyless:*` items (`keyless:auth` and the keyless signatures, as `_keyless_kept`); this run's
        own keyless items are not stored over them (only its `keyless:recon` marker)."""
        from . import listings
        evidence = [*evidence, *listings.read_time(evidence, drift_mod._now())]     # v0.70.0 (W1)
        from . import chatcheck             # v0.54.0: the check's items follow chatcheck.merge only
        chat_new = [e for e in evidence if chatcheck.is_chat_source(e.source)]
        evidence = [e for e in evidence if not chatcheck.is_chat_source(e.source)]
        existing = self.store.find_by_target(target.kind, target.location, target.model_hint,
                                             api_style=target.api_style)
        if existing is None:
            return self.store.save(build_profile(target, self._recon_scoped(evidence + chat_new)))
        new = [e for e in evidence if e.source.startswith(self.PARTIAL_STAGES)]
        if kdet is not None and not ep.keyless_answered(kdet.get("status")):
            new = [e for e in new if not e.source.startswith("keyless:") or e.source == "keyless:recon"]
        srcs = {e.source for e in new}
        ran = [x for x in ("keyless:", "listing:") if any(s.startswith(x) and s != "keyless:recon" for s in srcs)]
        if {"endpoint:GET /models", "keyless:GET /models"} & srcs and "listing:" not in ran:
            ran.append("listing:")                        # a listing was read: its earlier metadata is replaced
        from . import listing_paths as lp   # v0.41.0 (M4): each part replaces its own rows; catalogue ids as in store_probe
        listing_read = "endpoint:GET /models" in srcs or any(s.startswith("listing:") for s in srcs)
        kept = [e for e in existing.evidence
                if not (listing_read and e.source == self.KEYLESS_LISTING)   # 0.46.1 (backlog 174): as _keyless_kept
                and (e.source == "user" or chatcheck.is_chat_source(e.source)
                     or (e.source.startswith(lp.SOURCE_PREFIX) and not lp.replaced(e, srcs))
                     or not (e.source in srcs or e.source.startswith(tuple(ran))
                             or e.source.startswith(lp.SOURCE_PREFIX)))]
        dev, changes = drift_mod.on_partial(self, existing, new, key)
        if dev:
            kept = [e for e in kept if e.field != "deployment.drift"]
        if details is not None and changes:
            details["drift"] = changes
        existing.evidence = self._recon_scoped(chatcheck.merge(kept + new + dev, chat_new))
        return self.store.save(rebuild(existing))

    KEYLESS_LISTING = "keyless:GET /models"

    @staticmethod
    def _keyless_kept(existing: ModelProfile | None, evidence: list[Evidence],
                      kdet: dict | None) -> tuple[list[Evidence], Any]:
        """v0.23.1: what a full keyed probe keeps of an existing profile's
        `keyless:*` evidence. Returns this run's evidence and a keep predicate for the earlier entries.
        The keyless stage ran when this run's details say so (`kdet`, i.e. `details["keyless"]`) and its models_nokey
        request got a reply (a status that is not an unfollowed 3xx): then it replaces every earlier `keyless:*` entry.
        A stage with no reply (transport error, unfollowed redirect, 429 or 5xx) keeps the earlier entries and its own `keyless:*`
        evidence is not stored over them (a failed stage keeps its evidence). A stage that did not run keeps them.
        `keyless:GET /models` belongs to the listing stage and the keyless stage (as in `_store_partial`): kept only
        when this run read no listing and its keyless stage did not answer with an auth other than "public listing". `keyless:recon` is dropped by `_recon_scoped`, not here."""
        if existing is None:
            return evidence, lambda e: False
        from . import chatcheck as _cc
        evidence = [e for e in evidence if not _cc.is_chat_source(e.source)]
        srcs = {e.source for e in evidence}
        listing_read = "endpoint:GET /models" in srcs or any(s.startswith("listing:") for s in srcs)
        # a 429 or 5xx is no answer either (never learn a 429/5xx; a failed stage keeps its evidence)
        answered = ep.keyless_answered((kdet or {}).get("status"))
        ran = kdet is not None and answered
        fresh_auth = ran and (kdet or {}).get("auth") != "public listing"
        if kdet is not None and not answered and any(
                e.source.startswith("keyless:") and e.source != ModelLens.KEYLESS_LISTING for e in existing.evidence):
            evidence = [e for e in evidence if not e.source.startswith("keyless:")]

        from . import chatcheck

        def keep(e: Evidence) -> bool:
            if chatcheck.is_chat_source(e.source):         # v0.54.0: a keyed probe never sends the check
                return True
            if e.source == ModelLens.KEYLESS_LISTING:      # a fresh non-listing answer drops it too
                return not listing_read and not fresh_auth
            return e.source.startswith("keyless:") and not ran
        return evidence, keep

    @staticmethod
    def _media_kept(existing: ModelProfile | None, evidence: list[Evidence], results: dict | None):
        """v0.39.0: earlier `probe:media` evidence is kept unless this run had a media stage; a media
        run writes one item, the earlier dict with its own modalities replaced (a partial store keeps it anyway)."""
        from . import media as md
        old = [e for e in (existing.evidence if existing else []) if e.source == md.SOURCE and e.field == md.FIELD]
        if not results:
            return evidence, (lambda e: e.source == md.SOURCE and e.field == md.FIELD)
        prev = old[-1].value if old and isinstance(old[-1].value, dict) else {}
        merged = {k: prev[k] for k in md.PROBE_NAMES if k in prev and k not in results}
        merged.update(results)
        merged = {k: merged[k] for k in md.PROBE_NAMES if k in merged}
        evidence = [e for e in evidence if e.source != md.SOURCE] + [
            Evidence(field=md.FIELD, value=merged, confidence=0.9, source=md.SOURCE)]
        return evidence, (lambda e: False)

    KEYED_STAGES = ("endpoint:", "probe:", "measure:", "sigprobe:",
                    "catalogue:paths:key")                                       # v0.41.0: keyed listing paths

    @classmethod
    def _recon_scoped(cls, evidence: list[Evidence]) -> list[Evidence]:
        """Work review F3: `deployment.recon = keyless` ("keyless findings only") is kept only while the profile holds
        no evidence of a keyed stage (a request that carried the key: listing, sampling check, probes,
        service probes). A keyless look at a measured profile, or a key sent later (a 401 run), drops it."""
        if any(e.source.startswith(cls.KEYED_STAGES) for e in evidence):
            return [e for e in evidence if e.source != "keyless:recon"]
        return list(evidence)

    # ---- the key of a stored profile (v0.68.0)
    @staticmethod
    def _stored_key(p: ModelProfile, auth: str = "auto", api_key: str | None = None) -> str | None:
        """The key evaluate and route suggest send to a stored profile: the caller's own, else
        `keys.pick_stored`'s (chat's and drift's rule). `auth` "key" without one is refused before any plan."""
        if auth not in keys.AUTH_MODES:
            raise ValueError("auth is auto, anonymous or key")
        if auth == "anonymous":
            return None
        if api_key:
            return api_key
        picked = keys.pick_stored(p, auth_key=auth == "key")
        if picked is None and auth == "key":
            raise ep.NoKeyError(keys.why_not_stored(p) + "; nothing was sent")
        return picked.key if picked else None

    # ---- endpoint clients
    def _client(self, url: str, model: str | None, style: str | None, api_key: str | None, transport,
                temperature_ok: bool | None = None, *, progress=None, auth_header: str | None = None, profile=None,
                route_pref=None):
        style = style or ("anthropic" if "anthropic.com" in url else "openai")
        c = ep.client_for(url, model, style, api_key or keys.env_key(),
                          transport or ep.requests_transport, auth_header=auth_header, profile=profile,
                          temperature_ok=temperature_ok, progress=progress, route_pref=route_pref)
        if not c.model:
            models = c.list_models()
            c.model = ep.first_model(models, c.api_style, c.api_key) if models else None   # 0.52.1 (review M1, m1)
        return c




    # ---- corrections: what `mll refine`, REST /refine and the GUI's inline editing run
    def correct(self, pid: str, corrections: dict[str, Any] | None = None, unset: list[str] | None = None) -> tuple[ModelProfile, dict]:
        """Local only, no request: `corrections` (field -> value) become user evidence (each replaces the user's earlier
        correction of that field), `unset` drops the user's corrections of those fields; the profile is rebuilt (derived
        fields) and saved. Refuses, before any write: security/exposure findings, the derived-only fields, a field both
        set and unset, and an unset of a field that has no correction."""
        from .refine import (DERIVED_ONLY, MEASURED_ONLY, MEASURED_ONLY_PREFIXES, NO_USER_OVERRIDE,
                             add_user_corrections, remove_user_corrections, user_corrected)
        corrections, unset = dict(corrections or {}), list(unset or [])
        names = list(corrections) + unset
        # v0.40.0: leading/trailing whitespace is refused (" security.x" would dodge the prefix check
        # and be stored as a look-alike field; the CLI strips before it gets here)
        if bad := sorted({repr(k) if isinstance(k, str) and k != k.strip() else str(k) for k in names
                          if not isinstance(k, str) or not k.strip() or k != k.strip() or "=" in k}):
            raise ValueError(f"not a field name: {', '.join(bad)}")
        if bad := sorted(k for k in names if k.startswith(NO_USER_OVERRIDE)):
            raise ValueError(f"cannot correct {', '.join(bad)}: security and exposure findings are measurements "
                             "no user correction overrides")
        if bad := sorted(k for k in names if k in MEASURED_ONLY):     # v0.41.0: set and unset
            raise ValueError(f"cannot correct {', '.join(bad)}: measured bookkeeping (probe or scan again)")
        if bad := sorted(k for k in names if k.startswith(MEASURED_ONLY_PREFIXES)):      # v0.44.0
            raise ValueError(f"cannot correct {', '.join(bad)}: answers to your prompt sets are measured (probe again "
                             "with --prompts)")
        if bad := sorted(k for k in corrections if k in DERIVED_ONLY):
            raise ValueError(f"cannot correct {', '.join(bad)}: indicators and vendor traits come from stored evidence only")
        if both := sorted(set(corrections) & set(unset)):
            raise ValueError(f"both set and unset: {', '.join(both)}")
        from .store import StaleProfile
        report = {"corrected": sorted(corrections), "removed": sorted(unset)}
        for attempt in (1, 2):                   # v0.44.3 (H1): a compare-and-swap, redone once on a conflict
            stored = self.get(pid)               # review M1: one read; `p` is a copy (rebuild stamps it in place)
            expect = stored.updated_at
            if missing := sorted(set(unset) - user_corrected(stored)):
                raise ValueError(f"no correction stored for {', '.join(missing)}")
            p = stored.model_copy(deep=True)
            if unset:
                p = remove_user_corrections(p, unset)
            if corrections:
                p = add_user_corrections(p, corrections)
            else:
                rebuild(p)
            p, _ = self._apply_reference(p)      # v0.31.0: a save carries the current reference evidence
            if _same_state(p, stored):           # v0.40.0 (review m2): nothing changed, no save and no history row
                return stored, report
            try:
                self.store.save(p, expect_updated_at=expect)
            except StaleProfile as exc:
                if exc.gone:                     # removed meanwhile: never re-inserted
                    raise NotFound(f"no profile {pid}") from None
                if attempt == 2:
                    raise CorrectionConflict(CORRECTION_CONFLICT) from None
                continue
            return p, report
        raise AssertionError("unreachable")      # pragma: no cover

    # ---- plugin evidence (v0.16.0, plugin_api 2)
    def add_evidence(self, pid: str, evidence: list[Evidence], *, plugin: str, replace: bool = False) -> ModelProfile:
        """Add a plugin's evidence to a profile and rebuild it. Every source must be `<prefix>:<lineage>:<method>[:...]`
        with one of the plugin's declared prefixes and a method from `refine.PLUGIN_METHODS`; every field must be under
        `<prefix>.` (core fields are not open to plugins in 0.16.0); confidence is capped at PLUGIN_CONFIDENCE_CAP.
        Nothing is stored when any item is refused. v0.19.0: `replace=True` first removes the
        profile's earlier evidence with any of the new items' sources (latest wins within a source)."""
        out = checked_plugin_evidence(evidence, plugin)
        p = self.get(pid)
        if replace:
            sources = {e.source for e in out}
            p.evidence = [e for e in p.evidence if e.source not in sources]
        p.evidence += out
        return self.store.save(rebuild(p))

    # ---- exposure findings (v0.28.0): the only writer of exposure.*
    def add_exposure(self, pid: str, findings, *, plugin: str, campaign: str,
                     confidence: float = 0.9) -> ModelProfile:
        """Replace this plugin's findings for `campaign` on profile `pid` (source `<prefix>:exposure:<campaign>`, the
        plugin's first declared prefix): a list of at most MAX_EXPOSURE strings, each scrubbed, escaped and cut to
        EXPOSURE_CHARS; an empty list removes that source's entries. Other sources (other campaigns, other plugins)
        are untouched; merge takes the union and no user correction hides it. Raises ValueError before any write."""
        from . import plugins
        from .refine import EXPOSURE_CONFIDENCE, EXPOSURE_FIELD
        if isinstance(confidence, bool) or not isinstance(confidence, (int, float)) or \
                not 0.1 <= confidence <= EXPOSURE_CONFIDENCE:
            raise ValueError(f"confidence must be 0.1-{EXPOSURE_CONFIDENCE} (lower when ambiguous)")
        prefixes = plugins.prefixes_of(plugin)
        if not prefixes:
            raise ValueError(f"plugin {plugin} is not loaded with api 2 or declares no source_prefixes")
        if not isinstance(campaign, str) or not 1 <= len(campaign) <= 40 or set(campaign) - _CAMPAIGN_CHARS:
            raise ValueError("campaign must be 1-40 characters of a-z, 0-9 and '-'")
        if not isinstance(findings, (list, tuple)) or len(findings) > MAX_EXPOSURE or \
                not all(isinstance(f, str) for f in findings):
            raise ValueError(f"findings must be a list of at most {MAX_EXPOSURE} strings")
        from .secrets import scrub
        items = sorted({ep.escape_control(scrub(f)).strip()[:EXPOSURE_CHARS] for f in findings} - {""})
        source = f"{sorted(prefixes)[0]}:exposure:{campaign}"
        p = self.get(pid)
        p.evidence = [e for e in p.evidence if e.source != source]
        if items:
            p.evidence.append(Evidence(field=EXPOSURE_FIELD, value=items, confidence=round(float(confidence), 3),
                                       source=source))
        return self.store.save(rebuild(p))



    # ---- drift (v0.17.0)
    def drift(self, pid: str, *, intensity: int | None = None, transport=None,
              api_key: str | None = None, auth_header: str | None = None,
              route_pref: list[str] | None = None, progress=None, ladder: dict | None = None,
              chat_now: float | None = None):
        """Re-measure the cheap signals of an endpoint profile and compare them with the previous ones."""
        return drift_mod.run(self, pid, intensity=intensity, transport=transport,
                             api_key=api_key, progress=progress, auth_header=auth_header, route_pref=route_pref,
                             ladder=ladder, chat_now=chat_now)

    def drift_many(self, pids: list[str], *, intensity: int | None = None, transport=None,
                   api_key: str | None = None, auth_header: str | None = None, route_pref: list[str] | None = None,
                   repeat: int = 1, jitter: float = 0.0, host_interval: float | None = None, progress=None,
                   on_row=None, state: dict | None = None, strict: bool = False, parallel: int = 1, on_note=None,
                   chat: dict | None = None, ladder: dict | None = None):
        """v0.30.0: drift over several endpoint profiles and/or `repeat` runs each, guarded once as parts of one
        command (exact IDs; the CLI resolves prefixes). Returns one `drift.SweepRow` per profile."""
        return drift_mod.run_many(self, list(pids), intensity=intensity, transport=transport,
                                  api_key=api_key, auth_header=auth_header, route_pref=route_pref, repeat=repeat,
                                  jitter=jitter, host_interval=host_interval, progress=progress, on_row=on_row,
                                  state=state, strict=strict, parallel=parallel, on_note=on_note, chat=chat,
                                  ladder=ladder)

    def drift_prune(self, pid: str, keep: int, *, dry_run: bool = False) -> dict:
        """v0.30.0: keep the newest `keep` history rows plus every change row, its predecessor and each stage's
        newest row (`drift.prune_selection`); delete the rest in one transaction unless `dry_run`. Exact ID."""
        self.get(pid)
        c = drift_mod.prune_counts(self, pid, keep)
        c["deleted"] = 0 if dry_run or not c["rowids"] else self.store.delete_history_rows(pid, c["rowids"])
        return c

    def profile_history(self, pid: str, *, limit: int | None = None) -> list[tuple[str, ModelProfile]]:
        """(ts, profile) per stored run, oldest first; read-only (plugin_api 2 addition)."""
        self.get(pid)
        return self.store.history_profiles(pid, limit)

    # ---- providers (v0.27.0, Part B): exact names, exact profile IDs (M6)
    @staticmethod
    def _provider_name(name: str) -> str:
        from . import routing
        if not isinstance(name, str) or not routing.NAME_RE.fullmatch(name.strip()):
            raise ValueError(f"not a provider name: {ep.escape_control(str(name))[:70]!r} (letters, digits, space, "
                             ". _ -; at most 64)")
        return name.strip()

    def provider_link(self, name: str, pid: str, hop: int = 0) -> None:
        """A user link (authoritative). `pid` is an exact profile ID, never a prefix."""
        name = self._provider_name(name)
        if not isinstance(hop, int) or hop < 0:
            raise ValueError("--hop must be 0 (the profile) or a route position >= 1")
        self.get(pid)
        try:
            self.store.link_user(name, pid, hop, "router" if hop == 1 else "upstream")
        except KeyError:
            raise NotFound(f"no profile {pid}") from None

    def provider_unlink(self, name: str, pid: str) -> int:
        self.get(pid)
        return self.store.unlink_user(self._provider_name(name), pid)

    def provider_rename(self, old: str, new: str, merge: bool = False) -> None:
        try:
            self.store.rename_provider(self._provider_name(old), self._provider_name(new), merge)
        except KeyError:
            raise NotFound(f"no provider {ep.escape_control(old)[:70]}") from None

    def provider_list(self) -> dict:
        rows, orphans = self.store.providers()
        return {"providers": rows, "orphan_links": orphans}

    def provider_show(self, name: str) -> dict:
        from . import providers
        row, links = self.store.provider(name)
        if row is None:
            raise NotFound(f"no provider {ep.escape_control(str(name))[:70]}")
        return providers.summary(row["name"], row["kind"], links, self.store.get)

    # ---- route suggest (v0.27.0)
    def route_suggest(self, pid: str, *, refresh: bool = False, transport=None, api_key: str | None = None,
                      progress=None, auth: str = "auto") -> dict:
        """Per provider serving the model (stored data; `refresh` first sends the data-policy GETs, at most 3, free,
        keyed as the profile's commands are, never following a redirect): ZDR, safety retention, headquarters,
        datacenters, quantization, whether it served last time, and the exact `--route-pref` command to use."""
        import shlex

        from . import routing
        from . import service_probes as sp
        p = self.get(pid)
        if p.target.kind != "endpoint":
            raise ValueError("route suggest works on endpoint profiles")
        ep.check_stored_location(p)                       # v0.43.3 (review M2): before any plan or printed command
        style = p.target.api_style or "openai"
        sent = 0
        if refresh:
            if style != "openai":
                raise ValueError("route suggest --refresh: only OpenAI-style routers list a data policy")
            if p.get("deployment.listing_shape") != "openrouter":
                raise ValueError("route suggest --refresh needs a profile whose listing is OpenRouter-shaped (probe "
                                 "it first)")
            sp.model_path(p.target.model_hint)           # A10: a hostile model id is refused before any request
            probes = sp.data_policy_probes(sp.load(), 9, style)
            key = self._stored_key(p, auth, api_key)      # v0.68.0
            plan = hooks.make_plan("route suggest", p.target.location, style, p.target.model_hint, key,
                                   [hooks.stage("data policy", 0, len(probes))], profile=p,
                                   no_key=auth == "anonymous")
            with hooks.command("route suggest", plan):
                client = ep.client_for(p.target.location, p.target.model_hint, style, key,
                                       transport or ep.requests_transport, profile=p, progress=progress)
                up = [u.get("provider") for u in p.get("deployment.upstream_providers") or [] if isinstance(u, dict)]
                dev, det = ep.data_policy_stage(client, probes, up)
                sent = client.http_requests
            new = [e for e in dev if e.field == routing.POLICY_FIELD]
            if new:
                p.evidence = [e for e in p.evidence if e.field != routing.POLICY_FIELD] + new
                notes = [x for e in dev if e.field != routing.POLICY_FIELD for x in (e.value or [])]
                if notes:
                    from . import listings
                    have = [x for e in p.evidence if e.field == listings.FINDINGS_FIELD for x in (e.value or [])]
                    p.evidence = [e for e in p.evidence if e.field != listings.FINDINGS_FIELD] + [
                        listings.findings_evidence(have + notes)]
                p = self.store.save(rebuild(p))
        else:
            hooks.stop_if_plan_only("route suggest")
        dp = p.get(routing.POLICY_FIELD) if isinstance(p.get(routing.POLICY_FIELD), dict) else {}
        serving, _ = routing.listed_for_model(p)
        zdr = {routing.norm(z.get("provider")): z for z in dp.get("zdr_endpoints") or [] if isinstance(z, dict)}
        eps = {routing.norm(e.get("provider")): e for e in dp.get("endpoints") or [] if isinstance(e, dict)}
        provs = {routing.norm(k): v for k, v in (dp.get("providers") or {}).items() if isinstance(v, dict)}
        last = routing.norm(p.get(routing.SERVED_FIELD) or "")
        loc = shlex.quote(p.target.location)
        base_cmd = f"mll probe {loc}" + (f" --model {shlex.quote(p.target.model_hint)}" if p.target.model_hint else "")
        rows = []
        for name in serving:
            k = routing.norm(name)
            z, e, info = zdr.get(k), eps.get(k), provs.get(k, {})
            rows.append({"provider": name, "zdr": (z is not None) if "zdr_endpoints" in dp else None,
                         "safety_retention": z.get("safety_retention") if z else None,
                         "headquarters": info.get("headquarters"), "datacenters": info.get("datacenters"),
                         "privacy_policy_url": info.get("privacy_policy_url"),
                         "quantization": e.get("quantization") if e else None, "served_last": bool(last) and k == last,
                         "command": f"{base_cmd} --route-pref {shlex.quote(routing.PIN + name)}"})
        sugg = []
        if zdr:
            sugg.append({"preset": "strict-privacy", "command": f"{base_cmd} --route-pref strict-privacy"})
        if last:
            sugg.append({"preset": "same-as-last", "command": f"{base_cmd} --route-pref same-as-last"})
        return {"id": p.id, "model": p.target.model_hint, "providers": rows, "suggestions": sugg, "requests": sent,
                "note": "listed by the router (claims); training use, retention period and logging are not published"}

    # ---- catalog
    def get(self, pid: str) -> ModelProfile:
        p = self.store.get(pid)
        if not p:
            raise NotFound(f"no profile {pid}")
        return p

    def removal_summary(self, pids: list[str]) -> list[dict]:
        """v0.22.0, read-only (adds no write): per existing profile, in the order of removal (children first), the
        list row, counts of history/evals/jobs, `children` outside the set ([{id, field}]), `live_jobs` and `order`.
        Profiles that do not exist are left out (the caller reports them as already gone)."""
        pids = list(dict.fromkeys(pids))
        infos = {}
        for pid in pids:
            info = self.store.removal_info(pid, exclude=pids)
            if info is not None:
                infos[pid] = info
        order = removal_order(list(infos), {p: i["links"] for p, i in infos.items()})
        return [{**infos[p], "order": n} for n, p in enumerate(order)]

    def remove(self, pid: str, *, force: bool = False, along=()) -> dict:
        """v0.22.0: remove one profile with its history, eval runs and jobs in one transaction; returns the removed
        record {profile, history, evals, jobs}. `along`: the other IDs removed by the same command (their lineage
        links do not count as children). Raises NotFound (gone) or Conflict (children without force, a live job).
        Files on disk and plugin tables are never touched."""
        from .store import RemovalRefused
        try:
            rec = self.store.remove_profile(pid, force=force, along=tuple(along))
        except RemovalRefused as exc:
            raise Conflict(conflict_message(pid, children=exc.children, jobs=exc.jobs), pid=pid,
                           children=exc.children, jobs=exc.jobs) from None
        if rec is None:
            raise NotFound(f"no profile {pid}")
        return rec

    # ---- modification

    # ---- forensics (v0.3.0)
    def _weights_path(self, ref: str) -> tuple[str, ModelProfile | None]:
        """A profile id or a filesystem path -> (path, profile or None)."""
        p = self.store.get(ref)
        if p:
            if p.target.kind != "file":
                raise ValueError("forensics needs weight files; this profile is an endpoint")
            if p.get("file.opaque"):        # v0.58.0: an inventory entry, nothing to inspect
                raise ValueError("this file's format cannot be read (opaque): nothing to inspect")
            return p.target.location, p
        if Path(ref).expanduser().exists():
            # absolute, not resolve(): an HF cache snapshot file is a symlink to an extension-less blob, and
            # forensics picks the reader by name (v0.10.0 review W1; scan does the same)
            return os.path.abspath(Path(ref).expanduser()), None
        raise NotFound(f"no profile or path {ref}")

    def inspect(self, ref: str, spectral: bool = True) -> dict:
        from . import forensics
        path, p = self._weights_path(ref)
        rep = forensics.inspect(path, spectral=spectral)
        if p:
            ev = [Evidence(field="forensics.anomalies", value=len(rep["anomalies"]), confidence=1.0,
                           source=f"forensics:inspect")]
            p.evidence = [e for e in p.evidence if e.source != "forensics:inspect"] + ev
            self.store.save(rebuild(p))
        return rep

    def inspect_profile(self, pid: str, spectral: bool = True) -> dict:
        """Inspect by profile id only (used by the API route, which must not accept paths)."""
        self.get(pid)
        return self.inspect(pid, spectral)

    def diff(self, a: str, b: str | None = None, parent: bool = False, attach: bool | None = None) -> dict:
        """Diff two models (ids or paths). With parent=True, `a` is a child diffed against its lineage parent."""
        from . import forensics
        if parent:
            child = self.get(a)
            pid = child.get("lineage.parent")
            if not pid:
                raise ValueError("this profile has no lineage parent; pass two models")
            a, b = pid, child.id
        if b is None:
            raise ValueError("diff needs two models (or --parent)")
        pa, prof_a = self._weights_path(a)
        pb, prof_b = self._weights_path(b)
        res = forensics.diff(pa, pb)
        if attach is None:  # default: attach only to a lineage child diffed against its parent
            attach = bool(prof_a and prof_b and prof_b.get("lineage.parent") == prof_a.id)
        if attach and prof_b:
            self.attach_forensics(prof_b, prof_a.id if prof_a else pa, res["summary"])
        return res

    def attach_forensics(self, prof_b: ModelProfile, compared_to: str, s: dict) -> None:
        if True:
            src = f"forensics:{compared_to}"
            vals = {"forensics.edit_type": s["label"], "forensics.scope": s["scope"],
                    "forensics.weights_changed": s["weights_changed"],
                    "forensics.weights_changed_pct": s["weights_changed_pct"],
                    "forensics.tensors_changed": s["tensors_changed"],
                    "forensics.layers_touched": s["layers_touched"],
                    "forensics.compared_to": compared_to}
            if s.get("max_energy_rank") is not None:
                vals["forensics.max_energy_rank"] = s["max_energy_rank"]
            prof_b.evidence = [e for e in prof_b.evidence if not e.source.startswith("forensics:") or
                               e.source == "forensics:inspect"]
            prof_b.evidence += [Evidence(field=k, value=v, confidence=1.0, source=src) for k, v in vals.items()]
            self.store.save(rebuild(prof_b))

    # ---- evaluation and gate (v0.4.0)
    def evaluator_for(self, p: ModelProfile, transport=None):
        return self._evaluator_for(p, transport)

    def _evaluator_for(self, p: ModelProfile, transport=None, route_pref=None, retry_budget: int = 0, *,
                       key: str | None | bool = True):
        """v0.27.0: `evaluator_for` (plugin_api signature unchanged) plus an explicit route preference. v0.43.0:
        `retry_budget` (retries after a 429's Retry-After) only from `evaluate` (review M4). v0.68.0: `key` =
        the key already chosen for `p` (None = none); True (a plugin's evaluators) chooses it here."""
        from .evals.evaluators import EndpointEvaluator, LocalHFEvaluator
        if self.evaluator_factory is not None:
            ev = self.evaluator_factory(p)
            if ev is not None:
                return ev
        if p.target.kind == "endpoint":
            sc = p.fields.get("deployment.sampling_control")   # v0.13.1 review F2: do not re-learn a rejection
            known = {"temperature accepted": True}.get(sc.value) if sc else None
            if sc and str(sc.value).startswith("temperature not accepted"):
                known = False
            from . import routing
            eff = routing.effective(route_pref, p)          # v0.27.0: the explicit choice, else the stored one
            if key is True:
                key = self._stored_key(p)
            with keys.ladder():                             # v0.68.0: no env fallback adds a key back
                return EndpointEvaluator(
                    p.target.location, p.target.model_hint, p.target.api_style, api_key=key, transport=transport,
                    temperature_ok=known,
                    # v0.52.1: evaluate gets no key either
                    # v0.60.0: nor an imported-only profile (mll never measured it)
                    auth_header=ep.NO_AUTH if (ep.keyless_profile(p) or drift_mod.imported_only(p))
                    else ep.stored_auth_header(p),
                    route_pref=eff if eff else "none", retry_budget=retry_budget)
        loc = Path(p.target.location)
        if not (loc.is_dir() and (loc / "config.json").exists()):
            raise ValueError("local evaluation needs a Hugging Face model folder (config.json + weights)")
        return LocalHFEvaluator(str(loc))

    def lineage_datasets(self, p: ModelProfile) -> list[str]:
        paths, seen, cur = [], set(), p
        while cur and cur.id not in seen:
            seen.add(cur.id)
            ds = cur.get("training.datasets") or []
            paths += [str(x) for x in (ds if isinstance(ds, list) else [ds])]
            parent = cur.get("lineage.parent")
            cur = self.store.get(parent) if parent else None
        return list(dict.fromkeys(paths))

    def evaluate(self, pid: str, suite: str, max_tokens: int = 512, temperature: float = 0.0,
                 system: str | None = None, limit: int | None = None, guardrails: bool = False,
                 transport=None, evaluator=None, route_pref: list[str] | None = None, *, auth: str = "auto") -> dict:
        """v0.68.0: `auth` as in `mll chat`: the key is `keys.pick_stored`'s, never the raw variable. `route_pref` (v0.27.0): for this run only (else the profile's stored choice); not stored."""
        from . import routing
        from .evals import runner, suites
        req = routing.parse(route_pref)
        p = self.get(pid)
        ep.check_stored_location(p)                       # v0.43.3 (review M2): before the evaluator and the plan
        resolved = None
        if req is not None:
            if p.target.kind != "endpoint":
                raise routing.RoutePrefError("--route-pref is for endpoint profiles")
            resolved = routing.resolve(req, p, p.target.api_style or "openai")
        s = suites.load(suite)
        # v0.43.0 (review M4): only `evaluate` gives its endpoint evaluator the Retry-After budget
        key = self._stored_key(p, auth) if p.target.kind == "endpoint" else None
        ev = evaluator or self._evaluator_for(p, transport, route_pref=resolved, retry_budget=ep.RETRY_BUDGET, key=key)
        plan = None
        if getattr(ev, "kind", None) == "endpoint":
            items = s.items[:limit] if limit else s.items
            stages = [hooks.stage("suite", len(items), len(items) + 3, [str(getattr(i, "prompt", "")) for i in items],
                                  max_tokens)]
            if guardrails:
                g = [q["prompt"] for q in ep.guardrail_probes()]
                stages.append(hooks.stage("guardrails", len(g), len(g), g, 250))
            if (rs := ep.retry_stage(stages, p.target.api_style or "openai")) is not None:     # v0.43.0 (M4)
                stages.append(rs)
            plan = hooks.make_plan("evaluate", p.target.location, p.target.api_style or "openai", p.target.model_hint,
                                   key, stages, no_key=auth == "anonymous",
                                   listed_price=self._listed_price(p.target.location, p.target.model_hint),
                                   profile=p, route_pref=_plan_pref(resolved))
        with hooks.command("evaluate", plan):
            run = runner.run_suite(ev, s, max_tokens, temperature, system, limit)
            if guardrails:
                run["metrics"]["guardrails"] = runner.measure_guardrails(ev)
        warnings = runner.overlap_warnings(s, self.lineage_datasets(p))
        stored = self.store.save_eval(pid, run, warnings)
        src = f"eval:{stored['id']}"
        m = run["metrics"]
        k = suites.key(s)
        stored["suite_key"] = k
        ev_list = [Evidence(field=f"eval.{k}.accuracy", value=m["accuracy"], confidence=0.9, source=src),
                   Evidence(field=f"behavior.{k}.truncation_rate", value=m["truncation_rate"], confidence=0.9, source=src),
                   Evidence(field=f"behavior.{k}.repetition_rate", value=m["repetition_rate"], confidence=0.9, source=src)]
        p = self.get(pid)
        p.evidence += ev_list
        self.store.save(rebuild(p))
        return stored

    # ---- children of mll-modify when the plugin is not loaded
    def unverified_note(self, p: ModelProfile) -> str | None:
        """Without mll-modify, nothing sweeps contrast children left mid-gate; mark them, read-only (v0.8.0 #2)."""
        if "modify" in self.ext or p.target.kind != "file" or p.get("lineage.status") not in ("candidate", "gating"):
            return None
        rec = Path(p.target.location) / "edit_program.json"
        try:
            if not (rec.is_file() and json.loads(rec.read_text()).get("uses_contrast") is True):
                return None
        except (OSError, ValueError):
            return None
        return "unverified (mll-modify not loaded): an activation-derived edit without a gate verdict; do not use it"

    # ---- modification stack (mll-modify plugin, v0.8.0): thin delegations, unchanged signatures
    def _modify_ext(self):
        ext = self.ext.get("modify")
        if ext is None:
            from . import plugins
            info = plugins.info_for("modify")
            why = f" ({info.reason})" if info and info.reason else ""
            raise ValueError(f"this needs the mll-modify plugin, which is not loaded{why}; "
                             "install it with `uv sync --extra modify` (see `mll doctor`)")
        return ext

    def modifiers_for(self, pid: str) -> list[dict]:
        return self._modify_ext().modifiers_for(pid)

    def plan(self, pid: str, name: str, params: dict[str, Any]) -> dict:
        return self._modify_ext().plan(pid, name, params)

    def modify(self, pid: str, name: str, params: dict[str, Any], dry_run: bool = True,
               background: bool | None = None, on_progress=None) -> dict:
        return self._modify_ext().modify(pid, name, params, dry_run, background, on_progress)

    def compare(self, child_id: str, parent_id: str | None = None, suite: str = "arith-smoke",
                policy: dict | None = None, max_tokens: int = 512, temperature: float = 0.0,
                system: str | None = None, limit: int | None = None, transports: dict | None = None,
                evaluators: dict | None = None, item_ids: list[str] | None = None, *, auth: str = "auto") -> dict:
        extra = {} if auth == "auto" else {"auth": auth}      # v0.69.1: `--auth`
        return self._modify_ext().compare(child_id, parent_id, suite, policy, max_tokens, temperature, system, limit,
                                          transports, evaluators, item_ids, **extra)

    def edit_search(self, pid: str, candidates, suite: str = "arith-smoke", budget: int = 10,
                    margin: float | None = None, dev_share: float = 0.5, max_tokens: int = 512,
                    scorer=None) -> dict:
        return self._modify_ext().edit_search(pid, candidates, suite, budget, margin, dev_share, max_tokens, scorer)

    def fingerprint(self, path) -> str:
        return self._modify_ext().fingerprint(path)

    def find_directions(self, pid: str, positive: str, negative: str, layers: list[int], position: str = "last",
                        label: str | None = None, background: bool | None = None, on_progress=None) -> dict:
        return self._modify_ext().find_directions(pid, positive, negative, layers, position, label, background, on_progress)

    def cancel(self, jid: str) -> bool:
        return self._modify_ext().cancel(jid)
