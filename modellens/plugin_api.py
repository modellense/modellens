# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""The public surface plugins may use (v0.8.0). Plugins import only from here.

Raise PLUGIN_API when a name below is removed or changes incompatibly; plugins declare the value they
were written for and are refused on a mismatch. A core contract test (tests/test_contracts.py) checks
that every name exists.
"""
from __future__ import annotations

PLUGIN_API = 2
# v0.16.0: version 2 only adds names (request hooks, evidence namespaces), so plugins written for 1 still load.
# A plugin must declare 2 to have its v2 hooks called.
SUPPORTED_APIS = (1, 2)

# modules
from . import deps, forensics, paths, procs, quantformat, refine, tensorio, train_data  # noqa: E402
from .detectors import endpoint, files  # noqa: E402
from .evals import evaluators, runner, scoring, suites  # noqa: E402
# names
from .procs import Cancelled, Context, run_streaming, run_worker  # noqa: E402
from .refine import rebuild  # noqa: E402
from .schemas import Evidence, ModelProfile, Target  # noqa: E402
from .service import ModelLens, NotFound, redact  # noqa: E402
from .store import Store  # noqa: E402
# v0.16.0 (plugin_api 2)
from .hooks import PlannedStage, RequestPlan, RequestRecord, Veto, guard, request_scope  # noqa: E402
from .paths import mll_home  # noqa: E402
# v0.19.0: plugin data folders, read-only core references
from .paths import PluginDataError, data_dir  # noqa: E402
# v0.23.0: plan-only, command introspection, scrubbing
from .hooks import PlanOnly, plan_only, stop_if_plan_only  # noqa: E402
from .secrets import scrub  # noqa: E402
# v0.24.0: the exporter hook (`exporters -> dict[str, Exporter]` on an api-2 plugin). The export
# runs in the core's local-only scope, which covers the exporter's own context only (not threads it starts, not direct
# urllib/requests use; plugins are trusted code)
from .hooks import ExportContext, Exporter  # noqa: E402
# v0.28.0: route preferences for plugin requests, a campaign's cost cap, exposure findings
from . import routing  # noqa: E402
from .hooks import cap_option as cap_request_option  # noqa: E402
# v0.31.0: reference data sources (`refdata_sources -> list[RefSource]` on an api-2 plugin); the
# core validates what `load` returns, and `redistributable` is the source's own declaration
from .refdata.sources import RefSource  # noqa: E402
from .refdata.validate import RefRows  # noqa: E402
# v0.67.0: a plugin's own settings (`settings -> list[Setting]` on an api-2 plugin), as data
from .plugin_settings import Setting, SettingError  # noqa: E402

__all__ = ["PLUGIN_API", "deps", "forensics", "paths", "procs", "quantformat", "refine", "tensorio", "train_data",
           "endpoint", "files", "evaluators", "runner", "scoring", "suites", "Cancelled", "Context", "run_streaming",
           "run_worker", "rebuild", "Evidence", "ModelProfile", "Target", "ModelLens", "NotFound", "redact", "Store",
           "require_ext",
           "SUPPORTED_APIS", "RequestPlan", "PlannedStage", "RequestRecord", "Veto", "guard", "mll_home",
           "request_scope",   # v0.18.0
           "data_dir", "PluginDataError", "signature_families",   # v0.19.0
           "PlanOnly", "plan_only", "stop_if_plan_only", "command_tree", "in_shell", "scrub",   # v0.23.0
           "Exporter", "ExportContext",   # v0.24.0
           "core_version",   # v0.25.0
           "routing", "cap_request_option", "add_exposure",   # v0.28.0
           "known_values",   # v0.30.1
           "RefSource", "RefRows",   # v0.31.0
           "free_providers",   # v0.35.1
           "watchlist_stamp",   # v0.38.0
           "watchlist_rules", "watchlist_items", "special_context",   # v0.40.0
           "media_sniff", "MEDIA_MAX_FILE", "MEDIA_MAX_ATTACH", "MEDIA_KINDS",   # v0.41.1
           "host_details", "host_stamp", "HOST_REGION_NOTE",   # v0.42.1
           "host_details_status",                             # v0.46.1
           "endpoint_stats_status",                           # v0.47.0
           "KEYLESS_AUTH_NOT_LEARNED",                        # v0.47.1
           "prompt_set_names",   # v0.44.0
           "endpoint_kind",      # v0.44.2
           "passive_record", "usage_fields", "key_alias",   # v0.45.0
           "stored_key", "key_scope", "withheld_key_note",      # v0.68.0
           "profile_verdicts",   # v0.50.0
           "profile_inputs", "special_categories", "endpoint_saved_counts", "location_key",     # v0.54.0
           "host_groups",        # v0.66.0
           "Setting", "SettingError", "plugin_settings", "plugin_settings_doc", "set_plugin_setting",
           "reset_plugin_setting"]                                                                      # v0.67.0

# v0.41.1: the chat media limits (read-only copies of `media`'s; one source)
from .media import KINDS as MEDIA_KINDS  # noqa: E402
from .media import MAX_ATTACH as MEDIA_MAX_ATTACH  # noqa: E402
from .media import MAX_FILE as MEDIA_MAX_FILE  # noqa: E402


def media_sniff(data: bytes) -> dict | None:
    """v0.41.1 (api 2 addition, read-only): a file's kind from its magic bytes only, exactly as
    `mll chat --attach` decides it (`media.sniff`): `{"kind": image|audio, "type": media type, "ext": ".png" …}`, or
    None when it is no supported image or audio file."""
    from . import media
    got = media.sniff(bytes(data))
    return None if got is None else {"kind": got[0], "type": got[1], "ext": "." + got[2]}


def targets_check(text: str) -> dict:
    """v0.52.0 (api 2 addition, read-only, never raises): a `mll probe --targets` text checked exactly as the
    CLI parses it (`service.parse_targets`, the CLI's limits): `{"ok": bool, "line": int | None, "problem": str | None,
    "targets": [{"line", "target", "model", "keyless"}]}`. `problem` carries no "line N:" prefix (`line` names it; None
    for a whole-file problem such as the size or no targets). A line without MODEL is the keyless check of its host."""
    import re
    from . import cli, service
    from .detectors import endpoint as ep
    if not isinstance(text, str):
        return {"ok": False, "line": None, "problem": "the targets list is not text", "targets": []}
    try:
        rows = service.parse_targets(text.encode("utf-8"), cli.TARGETS_MAX, cli.TARGETS_BYTES)
    except Exception as exc:  # noqa: BLE001 — every refusal is a result, never raised
        msg = ep.escape_control(str(exc))[:300]
        m = re.match(r"line (\d+): (.*)", msg, re.S)
        return {"ok": False, "line": int(m.group(1)) if m else None, "problem": m.group(2) if m else msg, "targets": []}
    return {"ok": True, "line": None, "problem": None,
            "targets": [{"line": n, "target": t, "model": m, "keyless": m is None} for n, t, m in rows]}


def probe_all(lens, keyed: bool = True, hosts=()) -> dict:
    """v0.57.0 (api 2 addition, read-only): every stored endpoint profile as `--targets` parts
    (`probeall.build`): anonymous parts (`--no-key`) and, when `keyed` and MODELLENS_API_KEY is set, keyed parts of one
    credential origin each, only for the origins in `hosts` the person ticked among `key_hosts` (profiles mll measured
    with a key; a key whose shape names a vendor: that vendor's origins only). Sends nothing; the key is read here and
    never returned. v0.60.0: the key per origin is `keys.pick`'s (vendor variables, `mll keys bind`); `keyed` defaults
    to True and `hosts` changes no pick (`probeall.build`)."""
    from . import probeall
    return probeall.build(lens, keyed=bool(keyed), hosts=tuple(hosts or ()))


def core_version() -> str:
    """v0.25.0: the core's version (`modellens.__version__`). A function, so a plugin
    can test for it with `getattr(plugin_api, "core_version", None)` and degrade on an older core."""
    from . import __version__
    return __version__


def add_exposure(lens, pid: str, findings, *, plugin: str, campaign: str, confidence: float = 0.9):
    """v0.28.0: the one way to write `exposure.findings` (a core field no plugin
    can write through add_evidence and no user correction hides). Replaces this plugin's findings for `campaign` on
    profile `pid`; other campaigns and plugins keep theirs (the merge is a union). Returns the rebuilt profile.
    v0.28.0: `confidence` 0.1-0.9 (default 0.9; lower for an ambiguous measurement); the field takes the
    highest of its sources."""
    return lens.add_exposure(pid, findings, plugin=plugin, campaign=campaign, confidence=confidence)


def signature_families() -> frozenset:
    """v0.19.0: the family names in signatures.yaml."""
    from . import signatures
    return frozenset(signatures.load()["families"])


def known_values() -> dict:
    """v0.30.1: values the CLI accepts that are known locally, for pick-lists (read-only; no
    request, no file outside mll's own data): built-in `--suite` names, `--route-pref` forms (presets, `pin:`,
    `KEY=` per router key, `none`), `show --format` names and the tokenizer families of signatures.yaml.
    v0.35.1 (C4): `free_sources`, the core's free source names (`free ... --source`).
    v0.48.0: `api_styles` (every `--style` name, `families.STYLES` order) and `thinking_styles` (the styles whose
    want-text requests may get a thinking retry, so a plan's worst case adds `THINKING_HEADROOM`).
    v0.54.0: `keyless_stages` (`hooks.KEYLESS_STAGES`: plan stages sent without any credential; an
    unkeyed request bills nobody, so mll-cost prices them 0)."""
    from . import families, plugins, routing
    from . import hooks as _hooks
    from .evals import suites
    from .free import sources as free_sources
    return {"suites": suites.builtin(),
            "route_pref": [*routing.PRESETS, "pin:", *(f"{k}=" for k in routing.KEYS), "none"],
            "formats": plugins.format_names(),
            "families": sorted(signature_families()),
            "free_sources": [s.name for s in free_sources.all_sources()],
            "api_styles": list(families.STYLES),
            "thinking_styles": list(families.THINKING_STYLES),
            "keyless_stages": list(_hooks.KEYLESS_STAGES),
            "intensity_levels": intensity_levels()}          # v0.60.0


def free_providers() -> list[str]:
    """v0.35.1 (C4, review M2): the distinct provider names of the stored free offers (`free ... --provider`), sorted;
    read-only under free.store's rules (plain `mode=ro`; 0.44.2: no `immutable`); `[]` and nothing created when
    free.sqlite or its table does not exist."""
    import sqlite3

    from .free import store as free_store
    from .refdata import store as refdata_store
    path = free_store._home_path()
    if not path.is_file():
        return []
    con = refdata_store.connect_ro(path)
    try:
        if not con.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'free_offer'").fetchone():
            return []
        return [r[0] for r in con.execute("SELECT DISTINCT provider FROM free_offer WHERE provider IS NOT NULL "
                                          "AND provider != '' ORDER BY provider")]
    except sqlite3.Error:
        return []
    finally:
        con.close()


def watchlist_stamp() -> tuple:
    """v0.38.0: what `mll watchlist` reads besides the profiles, as a stamp that changes when any of it
    does: ((name, (inode, size, mtime_ns) or None), …) for `free.sqlite`, its `-wal` and the user's watchlist overlay.
    `os.stat` only: nothing is opened or created."""
    import os

    from . import watchlist
    from .free import store as free_store
    db = free_store._home_path()
    out = []
    for name, p in (("free.sqlite", db), ("free.sqlite-wal", db.with_name(db.name + "-wal")),
                    ("watchlist.yaml", watchlist.user_path())):
        try:
            st = os.stat(p)
            out.append((name, (st.st_ino, st.st_size, st.st_mtime_ns)))
        except OSError:
            out.append((name, None))
    return tuple(out)


# v0.42.1: host details for the GUI, read-only (hostinfo.sqlite never created)
from .hostinfo import REGION_NOTE as HOST_REGION_NOTE  # noqa: E402

# v0.47.1 (backlog 187): the text `mll probe` prints in its keyless line when that stage learned no auth (read-only;
# mll-gui finds the state by it, so the core and the GUI share one string)
from .detectors.endpoint import KEYLESS_AUTH_NOT_LEARNED  # noqa: E402


def host_details(location: str) -> dict | None:
    """v0.42.1 (api 2 addition, read-only): `mll endpoints show --json`'s document (`endpoint`, `host`, `details`,
    `measured`, `note`) for a URL or a known endpoint name; None for a local path, a local endpoint, an unknown name, a
    host never looked up, or any read error (never raises). A URL's host is read as `mll show` reads it."""
    from . import hostinfo
    return hostinfo.details(location)


def host_details_status(location: str) -> dict:
    """0.46.1 (api 2 addition, read-only; backlog 172): {"doc": host_details's document or None, "unreadable": bool}.
    `unreadable` is True only when the host-details store could not be read now (locked past its read timeout, a hot
    journal, damage), so "not looked up" is never claimed for it. Never raises."""
    from . import hostinfo
    doc, unreadable = hostinfo.details_status(location)
    return {"doc": doc, "unreadable": unreadable}


def endpoint_stats_status() -> dict:
    """v0.47.0 (api 2 addition, read-only;, review M5): {"doc": `mll endpoints stats --json`'s document or None,
    "unreadable": bool} (True only when the host-details store could not be read now). Never raises."""
    from . import hostinfo
    try:
        doc, unreadable = hostinfo.stats_status()
    except Exception:  # noqa: BLE001 — a reader for plugins: never an exception
        return {"doc": None, "unreadable": False}
    return {"doc": doc, "unreadable": unreadable}


def profile_verdicts(profile) -> dict:
    """v0.50.0 (api 2 addition, read-only): {"answering": ..., "exposure": ...}, the two summaries
    `mll show` prints at the top of a profile (`modellens.verdict`), as plain JSON (scrubbed, cut, not escaped); each
    None when nothing about it is stored. Evidence, not a verdict. Never raises; reads no store."""
    from . import verdict
    return {"answering": verdict.answering(profile), "exposure": verdict.exposure(profile)}


def opaque_row(profile) -> dict | None:
    """v0.58.0 (review 4; api 2 addition, read-only): one inventory row for an opaque file profile, else None:
    {"id", "name", "name_from_manifest", "format", "entropy", "size_bytes", "sha256" (None when too large to hash), "container" (v0.64.0: the v3 section listing, or None),
    "location", "folder"}. Stored values only (scrubbed and cut, not escaped). Never raises; reads no store."""
    try:
        import os
        from .detectors.opaque import SOURCE_MANIFEST, is_opaque_profile
        if not is_opaque_profile(profile):
            return None
        loc = str(profile.target.location)
        manifest = next((e.value for e in reversed(profile.evidence)
                         if e.field == "identity.name" and e.source == SOURCE_MANIFEST and isinstance(e.value, str)), None)
        name = profile.get("identity.name") if manifest else None
        stem = os.path.basename(loc)
        size, sha = profile.get("file.size_bytes"), profile.get("file.sha256")
        return {"id": profile.id, "name": str(name or manifest or stem)[:120], "name_from_manifest": bool(manifest),
                "format": str(profile.get("architecture.format") or "")[:120], "entropy": profile.get("file.entropy"),
                "size_bytes": size if isinstance(size, int) else None,
                "sha256": sha if isinstance(sha, str) and len(sha) == 64 else None,
                "container": profile.get("file.container") if isinstance(profile.get("file.container"), dict) else None,
                "location": loc, "folder": os.path.dirname(loc)}
    except Exception:  # noqa: BLE001 — never raises (any other object)
        return None


def profile_inputs(profile) -> list[dict]:
    """v0.54.0 (api 2 addition, read-only): what the model takes as input, derived at read time
    (`modellens.inputs`): [{"kind": "text"|"image"|"audio"|"video"|"pdf", "state": "yes"|"no", "source":
    <reference source name, e.g. "models.dev">|"measured"|"chat"}] in that kind order; [] when nothing is known. Listed
    kinds come from the reference model's modality rows (refdata.sqlite read-only, else the shipped snapshot), measured
    ones from `deployment.media_support` (they win per kind; a "no" is only ever measured). Evidence, not a verdict.
    Never raises; writes nothing."""
    from . import inputs
    return inputs.profile_inputs(profile)


def special_categories(profile, ctx: dict | None = None, rules=None, runs=None) -> list[dict]:
    """v0.54.0 (api 2 addition, read-only): the profile's special categories, the one rule set
    (`modellens.special`): [{"id", "label", "reason", "source"}] in priority order (nokey_media, nokey_chat,
    nokey_listing, free, watch:<category>). `ctx` = `special_context` and `rules`/`runs` =
    `watchlist_rules`'s first two; each read here when None (a caller listing many profiles passes them once).
    Evidence, not a verdict. Never raises; writes nothing."""
    from . import special
    try:
        if ctx is None:
            ctx = special_context()
        if rules is None:
            rules, runs, _ = watchlist_rules()
    except Exception:  # noqa: BLE001
        return []
    return special.categories(profile, ctx, rules, runs)


def endpoint_saved_counts(profiles) -> dict:
    """v0.54.0 (api 2 addition, read-only; v0.61.0: keyed by `endpoint.base_key`): {key: number of the given
    stored endpoint profiles there} (the caller passes the catalogue's profiles; the Endpoints view looks a known
    endpoint up by `location_key` of its URL). Never raises; reads no store."""
    from . import special
    try:
        return special.saved_counts(profiles)
    except Exception:  # noqa: BLE001
        return {}


def endpoint_suggestions(store) -> dict:
    """v0.60.0 (api 2 addition, read-only; v0.61.0: keyed by `endpoint.base_key`): {key: suggested entry} for the
    stored endpoint profiles no known endpoint names: `name`, `base_url`, `api_style`, `auth`, `local`, `problem` (None or
    why `mll endpoints add` would refuse it). Reads the given store only; never raises ({} on any failure)."""
    from . import endpoints
    try:
        return {r["location_key"]: {k: r[k] for k in ("name", "base_url", "api_style", "auth", "local", "problem")}
                for r in endpoints.unnamed_in(store)}
    except Exception:  # noqa: BLE001
        return {}


def location_key(url) -> str | None:
    """v0.54.0 (api 2 addition, read-only): `endpoint.location_key` (default port, one trailing `/`, scheme/host case
    folded), the key of `endpoint_saved_counts`. None for anything it cannot read."""
    from .detectors.endpoint import location_key as lk
    try:
        return lk(url)
    except Exception:  # noqa: BLE001
        return None


def endpoint_base_key(url) -> str | None:
    """v0.61.0 (api 2 addition, read-only): `endpoint.base_key`: `location_key` after a full OpenAI/Anthropic chat path is
    cut (style-free), the key of `endpoint_saved_counts` and `endpoint_suggestions`. None for anything it cannot read."""
    from .detectors.endpoint import base_key
    try:
        return base_key(url)
    except Exception:  # noqa: BLE001
        return None


def endpoint_kind(name: str) -> str | None:
    """v0.44.2 (api 2 addition, read-only): "local" or "remote" for a known endpoint name (shipped + the user's
    endpoints.yaml, exact name; a broken user file falls back to the shipped entries, as `host_details`), None for an
    unknown name or anything else. Never raises; reads no store."""
    from . import hostinfo
    return hostinfo.kind(name)


def host_groups(locations) -> dict:
    """v0.66.0 (B; api 2 addition, read-only): what kind of host answers at each base URL, from
    host_groups.yaml (shipped, and the user's in the home, whose match wins): `{"groups": [{"id", "label", "help"}], "hosts":
    {location: {"groups": [lab|cloud|inference|router, at most two], "local", "name", "why", "basis", "source"}}, "digest",
    "warnings"}`. No row = `groups` []: never guessed. A sorting aid, not a measurement. Never raises for strings; sends nothing."""
    from . import hostgroups
    return hostgroups.lookup(locations)


def plugin_settings(name: str) -> dict:
    """v0.67.0 (api 2 addition, read-only): {key: value} of the settings plugin `name` declares, the user's
    values over its defaults. Read it inside a command or `setup`: {} while the plugin is still being loaded. Never raises
    for trouble with the file (the defaults); sends nothing, creates nothing."""
    from . import plugin_settings as ps
    return ps.values(name)


def plugin_settings_doc() -> dict:
    """v0.67.0 (api 2 addition, read-only): every loaded plugin's settings with their values, for a page
    (`plugin_settings.document`)."""
    from . import plugin_settings as ps
    return ps.document()


def set_plugin_setting(name: str, key: str, value):
    """v0.67.0 (api 2 addition): keep the user's value for one setting; the value as kept. SettingError (a ValueError) with the
    reason when it does not fit, looks like a secret, or the file cannot be used."""
    from . import plugin_settings as ps
    return ps.set_value(name, key, value)


def reset_plugin_setting(name: str, key: str):
    """v0.67.0 (api 2 addition): back to the default, which is returned."""
    from . import plugin_settings as ps
    return ps.reset(name, key)


def host_stamp() -> tuple:
    """v0.42.1 (api 2 addition): a stamp of what `host_details` reads (hostinfo.sqlite, its -wal/-journal, the user's
    endpoints.yaml), like `watchlist_stamp()`: `os.stat` only, nothing opened or created."""
    from . import hostinfo
    return hostinfo.stamp()


def watchlist_rules() -> tuple:
    """v0.40.0 (api 2 addition, read-only): (rules, compiled runs, digest) of the watchlist, shipped file + the user's
    overlay; digest = 12 hex characters of the rules document (changes with the overlay). (None, None, "") when the
    shipped file cannot be read: a bad rule never breaks a caller."""
    import hashlib
    import json

    from . import watchlist
    try:
        rules, _ = watchlist.load()
        doc = json.dumps(watchlist.rules_doc(rules), sort_keys=True, default=str)
        return rules, watchlist.compile_rules(rules), hashlib.sha256(doc.encode()).hexdigest()[:12]
    except Exception:  # noqa: BLE001 — degrade, as the GUI's catalogue did
        return None, None, ""


def watchlist_items(profile, rules: dict, runs: list | None = None) -> list[dict]:
    """v0.40.0 (api 2 addition, read-only): the watchlist items of one stored profile (`mll watchlist`'s own items:
    category, signal, text, source, confidence, date), with `runs` from `watchlist_rules()` (compiled once per caller)."""
    from . import watchlist
    return watchlist.items_of(profile, rules, runs=runs)


def special_context() -> dict:
    """v0.40.0 (api 2 addition, read-only): `{"nokey": set of request bases, "offers": {(request base, model id):
    usable}, "tiers": [(request base, model id | "all" | None, tag | None, access, free, short limits)], "digest": 12 hex,
    "warnings": [str]}` (v0.54.0: `tiers` = tiers.yaml's `access: anonymous` and `models_tagged` rows) (0.44.2:
    `warnings` = an unreadable Free store, so a caller does not
    cache that read). `nokey`: the known endpoints (endpoints.yaml, shipped + user) that take no key
    (`auth: none`); `offers`: the current Free-store offers of redistributable sources by the offer endpoint's request
    base and the listed model id (free.sqlite read-only; no file = none, nothing created). Request bases come from
    `endpoint.request_base`, so a profile's `request_base(location, style)` compares directly."""
    import hashlib
    import json

    from . import endpoints, watchlist
    from .free import link

    def base(url, style="openai"):
        try:
            return endpoint.request_base(url, style or "openai") if url else None
        except Exception:  # noqa: BLE001
            return None
    nokey: set = set()
    try:
        for e in endpoints.load()[0]:
            if e.auth == "none" and (b := base(e.base_url, e.api_style)):
                nokey.add(b)
    except Exception:  # noqa: BLE001 — a bad user endpoints file: no no-key bases
        pass
    from .free import tiers as ftiers
    offers: dict = {}
    srcs, rows, warnings = watchlist.free_offers()
    bases: dict = {}
    for o in rows:
        if o.get("status") != "current" or not (srcs.get(o.get("source")) or {}).get("redistributable"):
            continue
        if not ftiers.is_free(o):          # v0.54.0: a `free: false` tiers row is anonymous only, never a free offer
            continue
        b = link.offer_base(o, bases)
        b = base(b) if b else None
        if b and o.get("model"):
            offers.setdefault((b, str(o["model"])), o.get("usable"))
    tier_rows: list = []
    try:                                   # v0.54.0: the shipped tiers.yaml rows (anonymous and tagged), no store read
        doc = ftiers.read_doc()
        for o in ftiers.rows(doc):
            if (b := base(link.offer_base(o, bases))) and (ftiers.is_anonymous(o)):
                tier_rows.append((b, o["model"], None, "anonymous", ftiers.is_free(o),
                                  ftiers.limits_short(o.get("limits"))))
        for t in ftiers.tagged(doc):
            if b := base(link.offer_base({"endpoint": t["provider"]}, bases)):
                tier_rows.append((b, None, t["tag"], t["access"], t["free"], ftiers.limits_short(t["limits"])))
    except Exception:  # noqa: BLE001 — mll's own file (a test catches a bad one): no tiers rows
        pass
    digest = hashlib.sha256(json.dumps([sorted(nokey), sorted(map(list, offers)), tier_rows]).encode()
                            ).hexdigest()[:12]
    return {"nokey": nokey, "offers": offers, "tiers": tier_rows, "digest": digest, "warnings": list(warnings)}


def require_ext(lens, name: str):
    """The plugin's state on this lens, or a one-line error saying why the plugin is not loaded."""
    import click

    from . import plugins
    ext = getattr(lens, "ext", {}).get(name)
    if ext is None:
        info = plugins.info_for(name)
        why = f": {info.reason}" if info and info.reason else ""
        raise click.ClickException(f"plugin {name} is not loaded{why} (see `mll doctor`)")
    return ext


# ---------------------------------------------------------------- v0.23.0: command introspection
SECRET_NAMES = ("api_key", "token", "secret", "password")


def is_secret(param) -> bool:
    """Revision M5: `mll_secret = True` on the param, or a non-flag param named api_key/token/secret/password or ending
    in _api_key/_token/_secret/_password. Flags never take secrets (`--no-key` is not one)."""
    if getattr(param, "mll_secret", False) is True:
        return True
    if getattr(param, "is_flag", False) or getattr(param, "count", False):
        return False
    name = str(getattr(param, "name", "") or "").lower()
    return name in SECRET_NAMES or name.endswith(tuple("_" + n for n in SECRET_NAMES))


def _param_kind(q) -> str:
    import click
    t = q.type
    if getattr(q, "is_flag", False) or isinstance(t, click.types.BoolParamType):
        return "flag"
    if getattr(q, "multiple", False) or q.nargs == -1:
        return "multiple"
    if isinstance(t, click.Choice):
        return "choice"
    if isinstance(t, (click.types.IntParamType, click.IntRange)):
        return "int"
    if isinstance(t, (click.types.FloatParamType, click.FloatRange)):
        return "float"
    if isinstance(t, (click.Path, click.File)):
        return "path"
    return "text"


def _plain(v):
    import json
    try:
        json.dumps(v)
    except (TypeError, ValueError):
        return None
    return v


def _param_entry(q) -> dict:
    import click

    from .detectors.endpoint import escape_control
    t = q.type
    default = None if callable(q.default) else _plain(q.default)     # click's unset sentinel is not JSON: None
    entry = {"name": q.name, "opts": list(getattr(q, "opts", [])),
             "secondary_opts": list(getattr(q, "secondary_opts", [])),     # v0.23.0 F10: the off form, kept apart
             "param": q.param_type_name, "kind": _param_kind(q),
             "choices": [str(c) for c in t.choices] if isinstance(t, click.Choice) else None,
             "default": default, "required": bool(q.required), "nargs": q.nargs, "metavar": q.metavar,
             "help": escape_control(getattr(q, "help", None) or "") or None, "hidden": bool(getattr(q, "hidden", False)),
             "secret": is_secret(q), "plan_json": bool(getattr(q, "mll_plan_json", False))}
    if isinstance(t, (click.IntRange, click.FloatRange)):
        entry["min"], entry["max"] = t.min, t.max
    return entry


def _tree_entry(path: list, cmd, sends: set, parent) -> dict:
    from .detectors.endpoint import escape_control
    entry = {"path": list(path), "help": escape_control(cmd.help or "") or None,
             "epilog": escape_control(cmd.epilog or "") or None, "plugin": getattr(cmd, "mll_plugin", None),
             "sends_requests": id(cmd) in sends, "params": [_param_entry(q) for q in cmd.params]}
    if parent is not None:          # v0.49.1: the parent group's help only, never its epilog
        entry["group_help"] = escape_control(parent.help or "") or None
    return entry


def _tree_commands(path: list, cmd, sends: set, parent=None) -> list:
    import click

    if isinstance(cmd, click.Group):
        out = []
        if getattr(cmd, "invoke_without_command", False):    # v0.42.0: a group that also runs alone (`endpoints`)
            out.append(_tree_entry(path, cmd, sends, parent))
        for name in sorted(cmd.commands):
            sub = cmd.commands[name]
            if not getattr(sub, "hidden", False):
                out += _tree_commands([*path, name], sub, sends, cmd)
        return out
    return [_tree_entry(path, cmd, sends, parent)]


def command_tree() -> list[dict]:
    """v0.23.0: the help groups exactly as `mll --help` shows them (Core, then each loaded plugin with its
    version, from the loader's record), as plain data. Each command: path, help, epilog, plugin, `sends_requests` and
    params (name, opts, param, kind text|choice|flag|int|float|path|multiple, choices, default, required, nargs,
    metavar, help, hidden, `secret`, `plan_json` (the core-added plan `--json`), min/max for
    ranges). Group commands are flattened into their subcommands (path [group, sub]); hidden commands are left out.
    v0.49.1 (api 2 addition, keys only added): each group has `about` (`cli.group_about`: the Core sentence, or the
    plugin distribution's metadata Summary, escaped, at most 300 characters, "" when unknown) and each subcommand
    `group_help` (its parent group's help, escaped; never the group's epilog). Imports the CLI lazily (plugin_api stays click-free at import)."""
    from . import cli
    g = cli.main
    sends = {id(c) for c in cli.request_commands(g)}
    return [{"group": head, "about": cli.group_about(rows),
             "commands": [c for name, cmd, _ in rows for c in _tree_commands([name], cmd, sends)]}
            for head, rows in cli.command_groups(g)]


def in_shell() -> bool:
    """v0.23.0: True while the interactive shell (or `shell -r`) runs the current line."""
    from . import cli
    return bool(cli.IN_SHELL.get())


def prompt_set_names() -> list[dict]:
    """v0.44.0 (api 2 addition, read-only; plan revision): the user's usable prompt sets as {name, sha256, probes}
    sorted by name, never their text (mll-gui reads a set's text through `mll prompts show NAME --json`). A damaged
    set or folder is left out; reading creates nothing."""
    from . import prompt_sets as ps
    try:
        good, _ = ps.summaries()
    except ps.PromptSetError:
        return []
    return [{"name": d["name"], "sha256": d["sha256"], "probes": d["probes"]} for d in good]


# v0.45.0: traffic mll did not send (mll-proxy), delivered to `after_request` listeners
from .detectors.endpoint import record_usage as usage_fields  # noqa: E402
from .hooks import key_alias as _key_alias  # noqa: E402

import re as _re  # noqa: E402

_PASSIVE_COMMAND = _re.compile(r"[a-z][a-z0-9-]{0,31}")
_CORE_NAMES: frozenset | None = None


def key_alias(key: str | None) -> str:
    """v0.45.0 (api 2 addition): the salted alias every request record carries (`key-` + 12 hex, `no-key`); creates the
    salt file like any keyed command. Never the key."""
    return _key_alias(key)


def _core_command_names() -> frozenset:
    global _CORE_NAMES
    if _CORE_NAMES is None:
        from . import cli
        _CORE_NAMES = frozenset({"library", *(k for k, v in cli.main.commands.items()
                                              if not getattr(v, "mll_plugin", None))})
    return _CORE_NAMES


def stored_key(profile) -> str | None:
    """v0.68.0 (api 2 addition): the key a plugin may send to this stored endpoint profile, by the core's one rule
    (`keys.pick_stored`, as drift, chat and evaluate): bound to its origin, its vendor's variable, or MODELLENS_API_KEY for
    the one named target mll measured with a key, never an unbound local host. None = send none. Use it for the plan and
    the client; never read the variable instead. Inside `key_scope` with several origins only bound keys are given."""
    from . import keys
    if profile is None:
        return None
    picked = keys.pick_stored(profile)
    return picked.key if picked else None


def key_scope(profiles, auth: str = "auto"):
    """v0.68.0 (api 2 addition): a context manager for one command over several stored profiles; `stored_key` and
    `evaluator_for` inside it follow the sweep's rule (MODELLENS_API_KEY to an unbound host only when all share one).
    Choose the keys on the calling thread: a thread started inside does not inherit the scope. `auth` (v0.69.1): the
    command's `--auth`, as on `mll chat`: "anonymous" gives no key; "key" also gives a loopback or private profile's, for
    this scope only, and raises ValueError before anything is sent when a profile that may take a key gets none."""
    from . import keys
    return keys.scope(list(profiles), auth)


def withheld_key_note(profile, auth_option: bool = False) -> str | None:
    """v0.68.0 (api 2 addition): the one line to print when `stored_key` withholds a set MODELLENS_API_KEY; else None.
    `auth_option` (v0.69.1): the command has `--auth key`, so the note names it. Inside `key_scope(…, "key")`: the line
    to print when the key goes to another machine over plain http."""
    from . import keys
    return keys.withheld_note(profile, auth_option=auth_option)


def passive_record(command: str, *, provider: str, model: str | None, key: str | None, host_class: str | None,
                   method: str, path: str, status: int | None, usage: dict | None = None,
                   error: str | None = None) -> None:
    """v0.45.0 (api 2 addition): deliver one record of a request mll did not send (no plan, no
    ChatClient) to every `after_request` listener, through the delivery `hooks.after` uses (one lock, a failure warned
    once, never raises). The core builds the record: `key_alias(key)` (never the key), path and error scrubbed with
    the key, escaped and cut, the outcome from the status (None = transport_error, >= 400 = http_error, else ok), the
    token fields from `usage` (keys input_tokens, output_tokens, cache_read_tokens, cache_write_tokens).
    `host_class` is the caller's class name (loopback, private, public or a provider host, as plans carry).
    Refused (ValueError, nothing delivered): a `command` not matching `[a-z][a-z0-9-]{0,31}` or naming a core command,
    a path that is not a string or holds `?` or `#` (pass the path without its query). Under LOCAL_ONLY it raises
    LocalOnlyBreach."""
    from . import hooks as _hooks
    from .detectors.endpoint import PATH_SHOWN, _count, escape_control
    _hooks.check_local("record passive traffic")
    if not isinstance(command, str) or not _PASSIVE_COMMAND.fullmatch(command) or command in _core_command_names():
        raise ValueError("passive_record: command must match [a-z][a-z0-9-]{0,31} and must not be a core command")
    if not isinstance(path, str) or "?" in path or "#" in path:
        raise ValueError("passive_record: path must be a string without a query or fragment")

    def make() -> RequestRecord:
        keys = [key] if key else []
        u = usage if isinstance(usage, dict) else {}
        outcome = "transport_error" if status is None else "http_error" if status >= 400 else "ok"
        return RequestRecord(
            command=command, provider=str(provider),
            model=None if model is None else escape_control(scrub(str(model), keys))[:120],
            key_alias=_key_alias(key), method=str(method)[:16],
            path=escape_control(scrub(path, keys))[:PATH_SHOWN], status=status, outcome=outcome,
            input_tokens=_count(u.get("input_tokens")), output_tokens=_count(u.get("output_tokens")),
            cache_read_tokens=_count(u.get("cache_read_tokens")), cache_write_tokens=_count(u.get("cache_write_tokens")),
            error=escape_control(scrub(str(error), keys))[:300] if error else None,
            host_class=None if host_class is None else str(host_class)[:64])
    _hooks.deliver_passive(make)


# ---------------------------------------------------------------- v0.60.0 (api 2 additions, read-only)
def intensity_levels() -> dict:
    """The one description of `--intensity` 0-9 (`endpoint.INTENSITY_LEVELS`): today every level runs every check; 1-9
    are reserved for later extra behaviour. Keys are strings ("0".."9") for JSON."""
    from .detectors.endpoint import INTENSITY_LEVELS
    return {str(k): v for k, v in INTENSITY_LEVELS.items()}


def key_status() -> dict:
    """`mll keys --json`: which key variables are set, where each may go, the bound hosts; never a value."""
    from . import keys
    return keys.status()


def evidence_tier(source: str) -> str:
    """The check-ladder tier of an evidence source (`keys.tier_of`): "0 anonymous", "1 chat check", "2 full probe",
    or correction, imported, reference, derived."""
    from . import keys
    return keys.tier_of(source)


def key_bind(host: str) -> tuple[str, bool]:
    """v0.60.0: bind MODELLENS_API_KEY to one origin (`mll keys bind`; stores the origin only, never a value). Returns
    (origin text, changed); ValueError for a host that cannot be read."""
    from . import keys
    return keys.bind(host)


def key_unbind(host: str) -> tuple[str, bool]:
    """v0.60.0: `mll keys unbind` (the origin only)."""
    from . import keys
    return keys.unbind(host)
