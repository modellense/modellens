# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""Build the CycloneDX 1.7 BOM of one stored profile (plan v0.24.0 §3 and its revisions).

Deterministic: the same profile, neighbours, history and plugin version give the same bytes. `serialNumber` is a
uuid5 of the canonical document without it (M1); `metadata.timestamp` is the latest `updated_at` of the profiles in
the BOM (M1, D5). Every string from a profile, evidence, history or the store is scrubbed (secret shapes, and
MODELLENS_API_KEY when set) then control-escaped; structured values are cleaned element by element, then written as
canonical ASCII JSON (M2). Nothing is cut. Nothing is read but the profile, its history and the store (never a weight
file), and nothing is sent or written.
"""
from __future__ import annotations

import ipaddress
import json
import os
import re
import uuid
from datetime import datetime, timezone
from urllib.parse import quote, urlsplit

from . import check, lineage, mapping

MLL_CDX_NAMESPACE = uuid.UUID("2aca9fca-d8dc-4534-9dbd-f37a8a49103a")      # fixed (generated once, committed)
SCHEMA_NOTE = ("structural check at export time; the output format is tested against the CycloneDX 1.7 JSON schema "
               "(CycloneDX/specification 5fee6af) with a standard-library validator, not with a reference validator")
TIMESTAMP_BASIS = "latest updated_at of the profiles in this BOM"
EXPERIMENTAL_NOTE = "experimental fields never identify a model"
PATH_RE = re.compile(r"^(/|~/|~$|[A-Za-z]:[\\/]|\\\\|file:)", re.IGNORECASE)
HF_CACHE = "hf_cache:path"


# ---------------------------------------------------------------- cleaning (§3.7, M2, m14)
class Cleaner:
    def __init__(self):
        from modellens.plugin_api import endpoint, scrub
        self._scrub, self._escape = scrub, endpoint.escape_control
        key = os.environ.get("MODELLENS_API_KEY")       # read at export time, never stored (REV note C7)
        self.keys = [key] if key else []

    def s(self, value) -> str:
        """A plain string: scrubbed, then control characters escaped; never cut."""
        return self._escape(self._scrub(str(value), self.keys))

    def tree(self, value):
        """Every string inside a list/dict (keys and values) cleaned; other JSON scalars kept."""
        if isinstance(value, dict):
            return {self.s(k): self.tree(v) for k, v in value.items()}
        if isinstance(value, (list, tuple)):
            return [self.tree(v) for v in value]
        if isinstance(value, str):
            return self.s(value)
        if value is None or isinstance(value, (bool, int, float)):
            return value
        return self.s(value)

    def text(self, value) -> str:
        """A field value as a property value: strings cleaned; numbers/bools/None as JSON; lists and dicts as canonical
        ASCII JSON of the cleaned tree."""
        if isinstance(value, str):
            return self.s(value)
        if value is None or isinstance(value, (bool, int, float)):
            return json.dumps(value)
        return canonical(self.tree(value))


def canonical(value) -> str:
    return json.dumps(value, sort_keys=True, ensure_ascii=True, separators=(",", ":"))


def is_path(value) -> bool:
    return isinstance(value, str) and bool(PATH_RE.match(value))


def last_component(value: str) -> str:
    v = value[5:] if value.lower().startswith("file:") else value
    parts = [x for x in re.split(r"[\\/]+", v) if x and x != "~"]
    return parts[-1] if parts else ""


def source_text(src) -> str:
    """A source with a local path after its first ':' reduced to the last part (`forensics:<path>`, R3/M4)."""
    head, sep, rest = str(src).partition(":")
    return f"{head}:{last_component(rest)}" if sep and is_path(rest) else str(src)


NUMERIC_LABEL = re.compile(r"0[xX][0-9a-fA-F]*|[0-9]+")


def inet_aton(host: str):
    """The IPv4 spellings HTTP clients accept through inet_aton (work review R2): one to four labels, each decimal,
    0x-hex or 0-octal (`127.1`, `2130706433`, `0x7f000001`, `0177.0.0.1`). None when the host is not all numeric
    labels; False when it is but no address results (doubtful: callers fail closed)."""
    parts = host.split(".")
    if not all(NUMERIC_LABEL.fullmatch(x) for x in parts):
        return None
    if len(parts) > 4:
        return False
    vals = []
    for x in parts:
        if x[:2].lower() == "0x":
            vals.append(int(x[2:] or "0", 16))
        elif len(x) > 1 and x[0] == "0":
            if not re.fullmatch(r"[0-7]+", x):
                return False
            vals.append(int(x, 8))
        else:
            vals.append(int(x))
    *head, last = vals
    if any(v > 255 for v in head) or last >= 256 ** (4 - len(head)):
        return False
    return ipaddress.IPv4Address(sum(v << (8 * (3 - i)) for i, v in enumerate(head)) + last)


def alternatives(alts: list) -> list:
    """Alternatives with the path rule on `value` and on every source (work review R4)."""
    out = []
    for a in alts:
        if isinstance(a, dict):
            a = dict(a)
            if is_path(a.get("value")):
                a["value"] = last_component(a["value"])
            if isinstance(a.get("sources"), list):
                a["sources"] = [source_text(x) if isinstance(x, str) else x for x in a["sources"]]
            if isinstance(a.get("source"), str):
                a["source"] = source_text(a["source"])
        out.append(a)
    return out


def host_class(location: str) -> str:
    """loopback (localhost, *.localhost, loopback IPs), private (private, link-local, shared, unspecified or any other
    non-global IP), else public. From the URL's host only, no DNS, no provider names; never the URL, host, port, path,
    user info, query or fragment. One trailing dot is ignored; inet_aton spellings and IPv4-mapped IPv6 are read as
    the address they name (work review R2; the same code in mll-cyclonedx and mll-stix, pinned by S13)."""
    try:
        host = (urlsplit(location).hostname or "").lower()
    except ValueError:
        return "public"
    if host.endswith("."):
        host = host[:-1]
    if host == "localhost" or host.endswith(".localhost"):
        return "loopback"
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        ip = inet_aton(host) or None
    if ip is None:
        return "public"
    if ip.version == 6 and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped
    if ip.is_loopback:
        return "loopback"
    return "private" if ip.is_private or ip.is_link_local or not ip.is_global else "public"


def utc_z(stamp) -> str:
    try:
        t = datetime.fromisoformat(str(stamp))
    except ValueError:
        return str(stamp)
    if t.tzinfo is None:
        t = t.replace(tzinfo=timezone.utc)
    t = t.astimezone(timezone.utc)
    return t.strftime("%Y-%m-%dT%H:%M:%S") + (f".{t.microsecond:06d}" if t.microsecond else "") + "Z"


def _sort_key(stamp: str):
    try:
        return (0, datetime.fromisoformat(stamp[:-1] + "+00:00" if stamp.endswith("Z") else stamp))
    except ValueError:
        return (1, stamp)


# ---------------------------------------------------------------- the model component (§3.2)
def _name(p, c: Cleaner) -> tuple[str, str, bool]:
    """(name, name source, path-reduced)."""
    candidates = (("identity.name", p.get("identity.name")),
                  ("model_hint", p.target.model_hint if p.target.kind == "endpoint" else None),
                  ("file-name", last_component(p.target.location) if p.target.kind == "file" else None))
    for src, v in candidates:
        if v is None or str(v) == "":
            continue
        v = str(v)
        reduced = is_path(v)
        if reduced:
            v = last_component(v)
        v = c.s(v)
        if v:
            return v, src, reduced
    return "unknown", "none", False


def _qualifies(p, field: str) -> bool:
    r = p.fields.get(field)
    return r is not None and r.confidence >= 0.5 and mapping.kind_of(field)[0] == mapping.VALUE


def _purl(p) -> str | None:
    """D10, m12: only for a file profile whose merged identity.name equals its `hf_cache:path` value (`org/name`), with
    publisher evidence from the same source."""
    if p.target.kind != "file":
        return None
    name = p.get("identity.name")
    hf_names = [e.value for e in p.evidence if e.field == "identity.name" and e.source == HF_CACHE]
    if not isinstance(name, str) or name not in hf_names or name.count("/") != 1:
        return None
    if not any(e.field == "identity.publisher" and e.source == HF_CACHE for e in p.evidence):
        return None
    org, model = name.split("/")
    if not org or not model:
        return None
    purl = f"pkg:huggingface/{quote(org, safe='')}/{quote(model, safe='')}"
    rev = next((e.value for e in reversed(p.evidence) if e.field == "identity.revision" and e.source == HF_CACHE), None)
    if isinstance(rev, str) and rev:
        purl += "@" + quote(rev.lower(), safe="")
    return purl


def _model_card(p, c: Cleaner) -> dict | None:
    mp: dict = {}
    fam = p.fields.get("identity.family")
    if _qualifies(p, "identity.family") and isinstance(fam.value, str):
        mp["architectureFamily"] = c.s(fam.value)
    arch = p.fields.get("architecture.type")
    if _qualifies(p, "architecture.type") and isinstance(arch.value, str):
        mp["modelArchitecture"] = c.s(arch.value)
    ds = p.fields.get("training.datasets")
    if _qualifies(p, "training.datasets") and isinstance(ds.value, list):
        names = [c.s(last_component(x) if is_path(x) else x) for x in ds.value if isinstance(x, (str, int, float))]
        if names:
            mp["datasets"] = [{"type": "dataset", "name": n} for n in names]
    return {"modelParameters": mp} if mp else None


class Props:
    def __init__(self):
        self.items: list[tuple[str, str]] = []

    def add(self, name: str, value: str) -> None:
        self.items.append((name, value))

    def out(self) -> list[dict]:
        return [{"name": n, "value": v} for n, v in sorted(set(self.items))]


def _field_props(p, c: Cleaner, props: Props, doc_notes: Props) -> None:
    """One mechanism for every field (D12): value, confidence, sources (one canonical JSON list in stored order, M9),
    alternatives; excluded/unmapped/plugin fields: presence, confidence and sources only."""
    any_experimental = False
    for f in sorted(p.fields):
        r = p.fields[f]
        fc = c.s(f)
        kind, _ = mapping.kind_of(f)
        conf = "%.4f" % float(r.confidence)
        sources = canonical([c.s(source_text(x)) for x in r.sources])
        if kind == mapping.EXPERIMENTAL:
            any_experimental = True
            props.add(f"mll:experimental:{fc}", c.text(r.value))
            props.add(f"mll:experimental:confidence:{fc}", conf)
            props.add(f"mll:experimental:source:{fc}", sources)
            continue
        props.add(f"mll:confidence:{fc}", conf)
        props.add(f"mll:source:{fc}", sources)
        user_host = f == "deployment.host" and bool(r.sources) and r.sources[0] == "user"
        if kind == mapping.EXCLUDED or user_host:
            props.add(f"mll:present:{fc}", "true")
            if f == "guardrails.discrepancies":
                items = r.value if isinstance(r.value, list) else [r.value]
                props.add("mll:guardrails:discrepancy-count", str(len(items)))
                cats = sorted({c.s(x.get("category")) for x in items if isinstance(x, dict) and x.get("category")})
                if cats:
                    props.add("mll:guardrails:discrepancy-categories", canonical(cats))
            continue
        if kind == mapping.UNMAPPED:
            props.add(f"mll:unmapped:{fc}", "present")
            continue
        if kind == mapping.PLUGIN:
            props.add(f"mll:plugin-field:{fc}", "present")
            continue
        value = r.value
        if is_path(value):                    # M4: a local path names the user's folders
            value = last_component(value)
            props.add(f"mll:path-reduced:{fc}", "true")
        elif f in mapping.PATH_ELEMENT_FIELDS and isinstance(value, list) and any(is_path(x) for x in value):
            value = [last_component(x) if is_path(x) else x for x in value]      # R4: as in modelCard
            props.add(f"mll:path-reduced:{fc}", "true")
        props.add(f"mll:field:{fc}", c.text(value))
        if r.alternatives:
            props.add(f"mll:alternatives:{fc}", c.text(alternatives(r.alternatives)))
    if any_experimental:
        doc_notes.add("mll:note:experimental", EXPERIMENTAL_NOTE)


def _drift_props(history, c: Cleaner, props: Props) -> None:
    """D13, m10: one `mll:drift:check` per history row whose `deployment.drift_checked_at` differs from the previous
    row's; `at` is the history row's ts (never a field value or now)."""
    previous = None
    for ts, hp in history:
        checked = hp.get("deployment.drift_checked_at")
        if checked is not None and checked != previous:
            props.add("mll:drift:check", canonical({"at": c.s(ts),
                                                    "changes": c.tree(hp.get("deployment.drift") or []),
                                                    "model_status": c.tree(hp.get("deployment.model_status"))}))
        previous = checked
    return None


def _component(p, c: Cleaner, props: Props) -> dict:
    name, name_src, reduced = _name(p, c)
    comp = {"type": "machine-learning-model", "bom-ref": ref(p.id, c), "name": name}
    props.add("mll:name-source", name_src)
    if reduced:
        props.add("mll:path-reduced:name", "true")
    for field, key in (("identity.version", "version"), ("identity.publisher", "publisher")):
        v = p.get(field)
        if v is not None and str(v) != "":
            comp[key] = c.s(last_component(v) if is_path(v) else v)
    vendor = p.get("identity.vendor")
    if vendor is not None and str(vendor) != "":
        comp["supplier"] = {"name": c.s(vendor)}
    return comp


def _reduced(value: str) -> str:
    """0.1.1 (plan v0.25.0 work review R13): a path-valued lineage reference reduced to its last part."""
    return last_component(value) if is_path(value) else value


def ref(pid: str, c: Cleaner) -> str:
    return f"mll:profile:{c.s(pid)}"


def _neighbour(p, roles: set, c: Cleaner) -> dict:
    props = Props()
    name, _, _ = _name(p, c)
    comp = {"type": "machine-learning-model", "bom-ref": ref(p.id, c), "name": name}
    v = p.get("identity.version")
    if v is not None and str(v) != "":
        comp["version"] = c.s(last_component(v) if is_path(v) else v)
    props.add("mll:profile-id", c.s(p.id))
    props.add("mll:lineage:role", ",".join(sorted(roles)))
    comp["properties"] = props.out()
    return comp


def build(p, ctx, version: str) -> dict:
    """The BOM as a dict (before serialisation); raises ValueError when the structural check fails."""
    c = Cleaner()
    props, doc_notes = Props(), Props()
    doc_notes.add("mll:schema-validation", SCHEMA_NOTE)
    doc_notes.add("mll:timestamp-basis", TIMESTAMP_BASIS)
    comp = _component(p, c, props)
    purl = _purl(p)
    if purl:
        comp["purl"] = purl
    card = _model_card(p, c)
    if card:
        comp["modelCard"] = card
    _field_props(p, c, props, doc_notes)
    props.add("mll:profile-id", c.s(p.id))
    props.add("mll:target:kind", c.s(p.target.kind))
    if p.target.api_style:
        props.add("mll:target:api-style", c.s(p.target.api_style))
    if p.target.kind == "endpoint":
        props.add("mll:endpoint:host-class", host_class(p.target.location))
        if p.target.model_hint:
            props.add("mll:endpoint:model-id", c.s(p.target.model_hint))
    else:
        props.add("mll:file:name", c.s(last_component(p.target.location)))
    props.add("mll:profile:created-at", c.s(p.created_at))
    props.add("mll:profile:updated-at", c.s(p.updated_at))
    props.add("mll:profile:refinement-rounds", str(int(p.refinement_rounds)))
    _drift_props(ctx.history, c, props)

    lin = lineage.read(p, ctx.lens.store)
    me = ref(p.id, c)
    deps: dict[str, set] = {me: set()}
    if lin.parent_id is not None:
        if lin.parent_status == "cycle":
            props.add("mll:lineage:parent", c.s(_reduced(lin.parent_id)))
            props.add("mll:lineage:parent-status", "cycle: the stored parent is this profile")
        elif lin.parent_status == "removed":
            props.add("mll:lineage:parent", c.s(_reduced(lin.parent_id)))
            props.add("mll:lineage:parent-status", "not in the catalogue (removed)")
        else:
            deps[me].add(ref(lin.parent_id, c))
            modifier, job, status = (p.get(f"lineage.{k}") for k in ("modifier", "job", "status"))
            comp["pedigree"] = {"notes": c.s(f"made by {modifier or 'an unknown modifier'} from {_reduced(lin.parent_id)} "
                                             f"(job {job or 'unknown'}, status {status or 'unknown'})")}
    for cid in lin.children:
        deps.setdefault(ref(cid, c), set()).add(me)
    if lin.cycle:
        doc_notes.add("mll:warning:lineage-cycle", "the parent of this profile is also its child (stored lineage)")
    if lin.base_profile is not None:
        props.add("mll:lineage:base-profile", c.s(_reduced(lin.base_profile)))
        props.add("mll:lineage:base-profile-status",
                  "in the catalogue" if lin.base_profile_found else "not in the catalogue")
    components = [_neighbour(np, roles, c) for _, (np, roles) in lin.neighbours.items()]
    components.sort(key=lambda x: x["bom-ref"])
    comp["properties"] = props.out()

    stamps = [utc_z(p.updated_at), *(utc_z(np.updated_at) for np, _ in lin.neighbours.values())]
    doc = {
        "bomFormat": "CycloneDX",
        "specVersion": "1.7",
        "version": 1,
        "metadata": {
            "timestamp": c.s(max(stamps, key=_sort_key)),
            "tools": {"components": _tools(version)},
            "component": comp,
            "properties": doc_notes.out(),
        },
        "components": components,
        "dependencies": [{"ref": r, "dependsOn": sorted(on)} for r, on in sorted(deps.items())],
    }
    doc["serialNumber"] = serial(doc)
    problems = check.structure(doc)
    if problems:
        raise ValueError("structural check failed: " + "; ".join(problems[:5]))
    return doc


def _tools(version: str) -> list[dict]:
    """metadata.tools.components: mll-cyclonedx, plus the core (`ModelLens`, plugin_api.core_version()) when the core
    has the accessor (0.1.1, plan v0.25.0 X1, owner answer O3; gate on capability: an older core leaves it out)."""
    import modellens.plugin_api as plugin_api
    tools = [{"type": "application", "name": "mll-cyclonedx", "version": version}]
    core_version = getattr(plugin_api, "core_version", None)
    if callable(core_version):
        tools.append({"type": "application", "name": "ModelLens", "version": str(core_version())})
    return sorted(tools, key=lambda t: t["name"])


def serial(doc: dict) -> str:
    """M1: urn:uuid of the canonical document without serialNumber."""
    body = {k: v for k, v in doc.items() if k != "serialNumber"}
    return f"urn:uuid:{uuid.uuid5(MLL_CDX_NAMESPACE, canonical(body))}"


def dumps(doc: dict) -> str:
    return json.dumps(doc, sort_keys=True, indent=2, ensure_ascii=True) + "\n"


def export(p, ctx, version: str) -> str:
    return dumps(build(p, ctx, version))
