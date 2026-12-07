# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""Drift detection (v0.17.0): has the deployment behind an endpoint + model id changed since it was last measured?

per-stage design B1-B2, M1-M11. Drift re-measures only cheap,
deterministic stages and compares each with its previous value: from the current profile, else from the newest
history row that holds that stage. A stage that fails keeps its evidence and is "not compared". Dates come from the
history: a value's date is the first row of the newest unbroken run of that value (R5).
"""
from __future__ import annotations

import json
import os
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

from . import hooks
from . import parallel as parallel_mod
from .detectors import endpoint as ep
from .refine import _key, rebuild
from .schemas import Evidence, ModelProfile
from .secrets import scrub

SOURCE = "drift:check"
PROBE_SOURCE = "drift:probe"
# stage -> evidence sources it produces (one table, review M1)
STAGES: dict[str, tuple[str, ...]] = {
    "listing": ("endpoint:GET /models",),
    "sampling": ("endpoint:response.model", "endpoint:requested_model", "endpoint:usage.prompt_tokens",
                 "endpoint:system_fingerprint", "endpoint:header:", ep.SAMPLING_SOURCE, "endpoint:port",
                 "endpoint:served_by",              # v0.27.0 (M1): measured from the sampling check's reply
                 ep.REPLY_PROVIDER_SOURCE),         # v0.43.2 (A5): replaced by each sampling check, never compared
    "service": ("sigprobe:",),
}
SIGNALS = {"listing": ("listed",),
           "sampling": ("served id", "sampling control", "prompt tokens", "system fingerprint", "host", "server"),
           "service": ("service",)}
EXIT_OK, EXIT_ERROR, EXIT_DRIFT, EXIT_NOT_SERVED = 0, 1, 3, 4
VALUE_CHARS = 200
# v0.51.0: the one severity table. major: the model or its path may have changed; minor:
# the serving around it changed. `tokenizer` is minor only when both sides matched the same reference (see
# `severity_of`); a signal not listed here counts as major (fail safe).
SEVERITY: dict[str, str] = {
    "listed": "major", "served id": "major", "prompt tokens": "major", "route": "major", "tokenizer": "major",
    "system fingerprint": "minor", "host": "minor", "server": "minor", "sampling control": "minor", "service": "minor",
}
FAIL_ON = ("any", "major")
MINOR_ONLY_LINE = "minor changes only (exit 0 under --fail-on major)"


def severity_of(signal: str, a: Any = None, b: Any = None) -> str:
    """"major" or "minor" for one change of `signal` from `a` to `b` (raw signal values). Unknown signals are major; a
    tokenizer change is minor only when both sides matched the same reference id (deltas within its tolerance)."""
    if signal == "tokenizer":
        same = isinstance(a, dict) and isinstance(b, dict) and a.get("id") and a.get("id") == b.get("id")
        return "minor" if same else "major"
    return SEVERITY.get(signal, "major")


def stage_of(source: str) -> str | None:
    for stage, prefixes in STAGES.items():
        if source.startswith(prefixes):
            return stage
    return None


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _latest(ev: list[Evidence], field_: str, source_prefix: str | tuple = "") -> Any:
    hits = [e for e in ev if e.field == field_ and e.source.startswith(source_prefix)]
    return hits[-1].value if hits else None


def signals(stage: str, ev: list[Evidence], model: str | None) -> dict[str, Any]:
    """Signal values of one stage, from that stage's evidence only (never merged fields or user corrections). A signal
    the evidence does not hold is absent (not compared)."""
    out: dict[str, Any] = {}
    if stage == "listing":
        ids = _latest(ev, "deployment.available_models")
        capped = _latest(ev, "deployment.available_models_capped")
        if isinstance(ids, list) and ids and not capped and model:
            out["listed"] = model in ids
            out["_ids"] = sorted(map(str, ids))
    elif stage == "sampling":
        sid = _latest(ev, "identity.name", "endpoint:response.model")
        if sid is not None:
            out["served id"] = str(sid)                            # exact (review m3)
        for sig, f in (("sampling control", "deployment.sampling_control"),
                       ("prompt tokens", "deployment.token_fingerprint"),
                       ("system fingerprint", "deployment.system_fingerprint")):
            v = _latest(ev, f)
            if v is not None:
                out[sig] = v
        hosts = sorted({str(e.value) for e in ev if e.field == "deployment.host"})
        if hosts:
            out["host"] = hosts
        srv = _latest(ev, "deployment.server", "endpoint:header:server")
        if srv is not None:
            out["server"] = str(srv)
    elif stage == "service":
        vals = {e.field: e.value for e in ev if e.source.startswith("sigprobe:") and e.source != "sigprobe:summary"}
        out["service"] = json.dumps(vals, sort_keys=True) if vals else None
    return out


def answered_all(ev: list[Evidence]) -> tuple[str, ...] | None:
    """Work review R4 / field trial F1 (R12): the service probes that answered in the run that stored this evidence
    (the summary's note); None when not recorded (intensity 0, or stored before this record existed)."""
    from .service_probes import answered_of
    hits = [e for e in ev if e.source == "sigprobe:summary"]
    return answered_of(hits[-1].note) if hits else None


def _record_since(rows, service_ev: list[Evidence]) -> str | None:
    """Re-check N2: the first history row of the newest unbroken run holding this service-probe record."""
    note = next((e.note for e in reversed(service_ev) if e.source == "sigprobe:summary"), None)
    start = None
    for ts, p in reversed(rows):
        n = next((e.note for e in reversed(p.evidence) if e.source == "sigprobe:summary"), None)
        if n != note:
            break
        start = ts
    return start


def stage_failed(stage: str, ev: list[Evidence], client: ep.ChatClient | None = None) -> bool:
    if stage == "listing":
        return client is not None and client.models_status == "failed"
    return False


def _of_stage(ev: list[Evidence], stage: str) -> list[Evidence]:
    return [e for e in ev if stage_of(e.source) == stage]


def _history(lens, pid: str) -> list[tuple[str, ModelProfile]]:
    try:
        return lens.store.history_profiles(pid)
    except Exception:  # noqa: BLE001
        return []


def previous(profile: ModelProfile, rows: list[tuple[str, ModelProfile]], stage: str) -> list[Evidence]:
    """The stage's evidence in the profile, else in the newest history row that holds it (review M3)."""
    ev = _of_stage(profile.evidence, stage)
    if ev or stage == "service":
        # every probe and drift run matches service probes (at least intensity 0), and a run that
        # matched nothing leaves no evidence; falling back to an old match would report the same loss forever
        return ev
    for _, p in reversed(rows):
        ev = _of_stage(p.evidence, stage)
        if ev:
            return ev
    return []


def since(rows: list[tuple[str, ModelProfile]], stage: str, sig: str, value: Any, model: str | None) -> str | None:
    """The first history row of the newest unbroken run of this value (R5); rows without the stage do not break a
    run; None when no row holds it ("unknown date")."""
    start = None
    for ts, p in reversed(rows):
        ev = _of_stage(p.evidence, stage)
        if not ev:
            continue
        v = signals(stage, ev, model).get(sig, "<absent>")
        if v == value:
            start = ts
        else:
            break
    return start


def effective_intensity(profile: ModelProfile) -> int | None:
    """The intensity of the profile's last service-probe run. Not stored means a probe at 0 that matched nothing  only when the profile was measured and holds no service-probe evidence at all; otherwise unknown (a 0.16.0 profile that matched at 2 must not read as 0)."""
    v = profile.get("deployment.sigprobe_intensity")
    if isinstance(v, int) and not isinstance(v, bool):
        return v
    if _of_stage(profile.evidence, "sampling") and not _of_stage(profile.evidence, "service"):
        return 0
    return None


def service_change(prev: Any, prev_intensity: Any, now: Any, now_intensity: Any) -> str:
    """Re-check R1: how a service-probe result compares across runs at possibly different intensities."""
    if prev == now:
        return "unchanged"
    if not isinstance(prev_intensity, int) or not isinstance(now_intensity, int):
        return "not comparable"
    if prev_intensity == now_intensity:
        return "drift"
    if prev is not None and now is None:
        return "drift" if now_intensity >= prev_intensity else "not comparable"
    if prev is None and now is not None:
        return "drift" if now_intensity <= prev_intensity else "not comparable"
    return "not comparable"


def _shown(v: Any, key: str | None) -> Any:
    """A value for the record: scrubbed of the key and cut; lists of ids never stored whole (review m7, 12)."""
    if isinstance(v, (dict, list)):                # never cut (review F6)
        return scrub(json.dumps(v, sort_keys=True, ensure_ascii=False), [key])
    text = scrub(str(v), [key])
    return text if len(text) <= VALUE_CHARS else text[:VALUE_CHARS] + " …[cut]"


@dataclass
class Comparison:
    changes: list[dict] = field(default_factory=list)
    unchanged: list[str] = field(default_factory=list)
    not_compared: list[str] = field(default_factory=list)
    listing_info: dict = field(default_factory=dict)
    notes: list[str] = field(default_factory=list)


def compare(profile: ModelProfile, rows, now: dict[str, list[Evidence] | None], model: str | None,
            now_intensity: Any, key: str | None, measured_at: str) -> Comparison:
    """`now`: stage -> this run's evidence, or None when the stage was not run or failed."""
    out = Comparison()
    prev_intensity = effective_intensity(profile)
    for stage, sigs in SIGNALS.items():
        cur = now.get(stage)
        if cur is None:
            out.not_compared += list(sigs)
            continue
        pev = previous(profile, rows, stage)
        a, b = signals(stage, pev, model), signals(stage, cur, model)
        if stage == "listing" and "_ids" in a and "_ids" in b:
            out.listing_info = {"added": len(set(b["_ids"]) - set(a["_ids"])),
                                "removed": len(set(a["_ids"]) - set(b["_ids"]))}   # information only (review M7)
        for sig in sigs:
            if stage == "service":
                verdict = service_change(a.get(sig), prev_intensity, b.get(sig), now_intensity)
                if verdict == "unchanged":
                    out.unchanged.append(sig)
                elif verdict == "not comparable":
                    out.not_compared.append(sig)
                else:
                    out.changes.append(_change(rows, stage, sig, a.get(sig), b.get(sig), model, key, measured_at))
                continue
            if sig not in a or sig not in b:
                out.not_compared.append(sig)
            elif _key(a[sig]) == _key(b[sig]) and a[sig] == b[sig]:
                out.unchanged.append(sig)
            else:
                out.changes.append(_change(rows, stage, sig, a[sig], b[sig], model, key, measured_at))
    return out


def _change(rows, stage, sig, a, b, model, key, measured_at) -> dict:
    ts = since(rows, stage, sig, a, model)
    sev = severity_of(sig, a, b)
    return {"signal": sig, "stage": stage, "from": _shown(a, key), "to": _shown(b, key),
            "previous_since": ts or "unknown date", "measured_at": measured_at, "severity": sev}


@dataclass
class Result:
    pid: str
    code: int
    changes: list[dict]
    unchanged: list[str]
    not_compared: list[str]
    listing_info: dict
    model_status: dict | None = None
    requests: int = 0
    notes: list[str] = field(default_factory=list)
    repeat: dict | None = None             # v0.30.0: {runs, signals: {sig: {changed, compared}}, stored} (--repeat)
    fail_on: str = "any"                   # v0.51.0 (D3): decides only `exit`; `code` stays the raw result

    def _extra(self) -> list[str]:
        """--repeat signals that changed but have no change entry (the intermittent `model status`)."""
        seen = {c.get("signal") for c in self.changes if isinstance(c, dict)}
        sigs = (self.repeat or {}).get("signals") or {}
        return [s for s, v in sigs.items() if isinstance(v, dict) and v.get("changed") and s not in seen]

    @property
    def severity(self) -> str | None:
        """v0.51.0 (D2): "major" when any change is major (a change without a severity, stored before
        0.51.0, counts as major), "minor" when every change is minor, None without changes."""
        extra = self._extra()
        if not self.changes and not extra:
            return None
        minor = bool(self.changes) and all(isinstance(c, dict) and c.get("severity") == "minor" for c in self.changes) \
            and all(severity_of(s) == "minor" for s in extra)
        return "minor" if minor else "major"

    @property
    def exit(self) -> int:
        """The process exit after --fail-on: 3 becomes 0 only under `major` with non-empty, all-minor changes."""
        if self.fail_on == "major" and self.code == EXIT_DRIFT and self.severity == "minor":
            return EXIT_OK
        return self.code

    def as_dict(self) -> dict:
        out = {k: getattr(self, k) for k in ("pid", "code", "changes", "unchanged", "not_compared", "listing_info",
                                             "model_status", "requests")}
        if self.notes:                             # v0.26.0 (R3): only when there is one; earlier keys unchanged
            out["notes"] = list(self.notes)
        if self.repeat is not None:                # v0.30.0: only with --repeat N > 1
            out["repeat"] = self.repeat
        out["severity"] = self.severity            # v0.51.0 (D2, M2): additive keys
        out["exit"] = self.exit
        return out


def replace_stages(profile: ModelProfile, now: dict[str, list[Evidence] | None]) -> None:
    """Every stage that ran replaces all its earlier evidence; `derived:*` is dropped and rebuilt (review M1)."""
    ran = {s for s, ev in now.items() if ev is not None}
    from . import listing_paths as lp       # v0.41.0: ids from a listing path go once /models lists ids
    listed = lp.has_models(now.get("listing") or [])
    kept = [e for e in profile.evidence if stage_of(e.source) not in ran and (
        not e.source.startswith("derived:") or e.source == "derived:indicators")     # v0.29.0: its first-seen dates
        and not (listed and lp.models_source(e.source))]
    profile.evidence = kept + [e for s in STAGES if now.get(s) for e in now[s]]


def _status(status: str, http: int | None, at: str) -> dict:
    return {"status": status, "http": http, "at": at}


BOOKKEEPING = ("deployment.drift", "deployment.drift_checked_at", "deployment.sigprobe_intensity",
               "deployment.model_status", "deployment.drift_intermittent")     # v0.30.0


def _replace_fields(profile: ModelProfile, new: list[Evidence]) -> None:
    """Latest-wins bookkeeping: earlier entries of the fields being written go."""
    fields = {e.field for e in new}
    profile.evidence = [e for e in profile.evidence if e.field not in fields] + list(new)


def record_not_served(lens, profile: ModelProfile, exc: ep.ModelNotServed, at: str, source: str) -> dict:
    """Append the status to the stored profile, keep everything else (review M6)."""
    st = _status("not served", exc.status, at)
    new = [Evidence(field="deployment.model_status", value=st, confidence=0.9, source=source,
                    note="retired or renamed, or not available to this key")]
    if source == SOURCE:
        new.append(Evidence(field="deployment.drift_checked_at", value=at, confidence=0.9, source=SOURCE))  # F10
    _replace_fields(profile, new)
    lens.store.save(rebuild(profile))
    return st


@dataclass
class Prepared:
    """v0.30.0: what one drift run of one profile needs before any request: the stored profile (the
    baseline), the run's options resolved exactly as a single `drift` resolves them, and the plan inputs."""
    pid: str
    profile: ModelProfile
    style: str
    resolved: Any
    eff: Any
    pref_changed: bool
    gen: bool
    plan_pref: Any
    key: str | None
    n_int: int
    spec: Any
    rows: list
    auth_header: str | None
    stages: list
    listed_price: dict | None
    nokey: bool = False                 # v0.34.0 (C3): no key and a remote host: the models stage only, never stored
    # v0.54.0: `drift --every` adds the anonymous check (one per run, after the drift
    # stages, on the same host worker); `check_only` = a keyless-only profile: the check alone, no drift stage, no key
    chat: bool = False
    check_only: bool = False
    chat_now: float | None = None
    chat_result: dict | None = None
    chat_applied: bool = False


@dataclass
class Measurement:
    """v0.30.0: one run's measurements, not yet compared or stored."""
    measured_at: str
    now: dict
    stored_service: Any = None
    run_notes: list = field(default_factory=list)
    gdet: dict = field(default_factory=dict)
    gnotes: list = field(default_factory=list)
    requests: int = 0
    not_served: Any = None              # ep.ModelNotServed when the model id is no longer served
    timings: list = field(default_factory=list)   # v0.32.0: the run's timed chat replies (never a signal)
    cost: list = field(default_factory=list)      # v0.54.0: `deployment.reported_cost` (never a signal)


class NothingPlanned(ValueError):
    """0.43.6 (E3): a plan-only sweep in which every profile failed preparation (each an error row): exit 1."""


def _reason(error) -> str:
    """v0.44.3 (H5, review m4): a preparation failure as printed: scrubbed, escaped, cut (as `SweepRow.line`)."""
    from .secrets import scrub
    return ep.escape_control(scrub(str(error or ""), [os.environ.get("MODELLENS_API_KEY")]))[:200]


def prepare(lens, pid: str, *, intensity: int | None = None, api_key: str | None = None,
            auth_header: str | None = None, route_pref: list[str] | None = None) -> Prepared:
    from . import routing
    from . import service_probes as sp
    profile = lens.get(pid)
    t = profile.target
    if t.kind != "endpoint":
        raise ValueError(f"drift works on endpoint profiles; {pid} is a {t.kind} model (use `mll diff`)")
    ep.check_stored_location(profile)      # v0.43.3 (review M2, m9): a sweep makes it the profile's error row
    style = t.api_style or ep.style_for(t.location, None)
    if auth_none(profile):                 # v0.43.2 (A1): no key is sent, so no header applies (the CLI refuses it for
        auth_header = None                 # one profile; a sweep names the profiles it skipped)
    ep.check_auth_header(style, auth_header)          # v0.21.0: before any request
    # v0.27.0: the run's preference (explicit, else stored); a changed one is a new baseline
    resolved = routing.resolve(routing.parse(route_pref), profile, style)
    old_pref = routing.stored(profile)
    eff = routing.effective(resolved, profile)
    pref_changed = resolved is not None and (eff or {}).get("provider") != (old_pref or {}).get("provider")
    gen = eff is not None and style == "openai"          # v0.48.0 (R1): the generation lookup is OpenRouter's
    plan_pref = {} if resolved == "none" else resolved["provider"] if isinstance(resolved, dict) else None
    key = api_key or os.environ.get("MODELLENS_API_KEY")
    prev_int = profile.get("deployment.sigprobe_intensity")
    n_int = intensity if intensity is not None else (prev_int if isinstance(prev_int, int) else 0)
    spec = sp.load()
    n_sp = len(sp.select(spec, n_int, style, []))
    rows = _history(lens, pid)
    lp = profile.get("deployment.listed_price")
    # v0.43.2 (A4): a stored `auth: none` profile needs no key, so its full plan runs (and is stored) without one
    nokey = not auth_none(profile) and no_key_remote(key, t.location)
    stages = ep.drift_stages(style, n_sp, generation=gen)
    if nokey:                                      # v0.34.0 (C3): the keyed stages cannot answer without a key
        stages = [s for s in stages if s.name == "models"]
    return Prepared(pid, profile, style, resolved, eff, pref_changed, gen, plan_pref, key, n_int, spec, rows,
                    auth_header, stages,
                    {**lp, "as_of": str(profile.updated_at)[:10]} if isinstance(lp, dict) else None, nokey)


def auth_none(profile: ModelProfile) -> bool:
    """v0.43.2 (A1, A4): the profile stores `auth: none` (a NAME probe of a remote `auth: none` endpoint): no run of it
    sends a key."""
    return ep.stored_auth_header(profile) == ep.NO_AUTH


AUTH_NONE_REFUSAL = ("this profile sends no key (auth: none, stored by a NAME probe): drop --auth-header, or probe its "
                     "URL to use a key")
# v0.48.1 (backlog 198): every ollama/tgi/llamacpp profile probed without --auth-header bearer stores `none` too
AUTH_NONE_STYLE_REFUSAL = ("this profile sends no key ({style} style stores none unless it was probed with --auth-header "
                           "bearer): drop --auth-header, or probe its URL again with --auth-header bearer to use a key")


def auth_none_refusal(profile: ModelProfile) -> str:
    """The usage error for `--auth-header` on a profile that stores `auth: none`, naming why it stores it."""
    from . import families
    fam = families.get(profile.target.api_style)
    if fam is not None and fam.header == ep.NO_AUTH:
        return AUTH_NONE_STYLE_REFUSAL.format(style=fam.name)
    return AUTH_NONE_REFUSAL


def no_key_remote(key: str | None, location: str) -> bool:
    """v0.34.0: no key at all and a host that is neither loopback nor private (keyless local servers keep
    the full plan)."""
    return not key and hooks.host_class(location) not in ("loopback", "private")


NOKEY_ROW = "(no key: listing only, not stored)"      # on every no-key sweep row
NOKEY_NOTE = ("no key: the listing was compared and reported, not stored; sampling and service not "
              "compared (set MODELLENS_API_KEY for a full check)")


def plan_for(prep: Prepared, part: tuple[int, int] = (1, 1), listing_shared: bool = False, last: bool = True):
    """The run's request plan, part i of n of one guarded command (B1: a sweep's parts equal single `drift` plans;
    v0.34.0 (C2): a part whose listing another part of the sweep reads plans `models` 0, so a part <= its single plan).
    v0.54.0 (m4): the anonymous check is planned in the profile's `last` repeat part only (one check per run)."""
    t = prep.profile.target
    stages = list(prep.stages)
    if listing_shared:
        stages = [hooks.stage("models", 0, 0 if s.requests_max is not None else None) if s.name == "models" else s
                  for s in stages]
    if prep.chat and last:
        stages.append(chat_stage())
    return hooks.make_plan("drift", t.location, prep.style, t.model_hint, None if prep.check_only else prep.key,
                           stages, part=part, listed_price=prep.listed_price, auth_header=prep.auth_header,
                           profile=prep.profile, route_pref=prep.plan_pref)


def chat_stage():
    from . import chatcheck
    from . import free as fr
    return hooks.stage(chatcheck.STAGE, 1, 1, [fr.CHECK_PROMPT], fr.CHECK_MAX_TOKENS)


# ---------------------------------------------------------------- v0.54.0: the anonymous check in drift --every

CHECK_ONLY_NOTE = "anonymous check only (first probed without a key: no drift stage, no key)"


def chat_candidate(p) -> tuple | None:
    """(base key, model) of a profile the check may ask (OpenAI/Anthropic style, a model hint, a clean location)."""
    from . import chatcheck
    t = p.target
    if t.kind != "endpoint" or not t.model_hint:
        return None
    style = t.api_style or ep.style_for(t.location, None)
    if not chatcheck.checkable(style):
        return None
    try:
        ep.check_stored_location(p)
    except Exception:  # noqa: BLE001 — a location that cannot be sent to is that profile's own row
        return None
    key = chatcheck.profile_key(p)                 # one key rule with Index and apply_profiles
    return (key, str(t.model_hint)) if key else None


def chat_targets(lens, pids: list[str], check_only: list[str], now: float, cap: int | None = None
                 ) -> tuple[set, list[str], int]:
    """(pids of `pids` to check, pids of `check_only` to check, how many due ones wait): the profiles whose
    (request base, model) has no check in the last 24 h (`chatcheck.due`), never-checked first then
    oldest, at most `cap` (KEYLESS_CHAT_MAX) in all."""
    from . import chatcheck
    cap = chatcheck.KEYLESS_CHAT_MAX if cap is None else cap
    index = chatcheck.Index(lens)
    cands = []
    for pid in list(pids) + list(check_only):
        p = lens.store.get(pid)
        c = chat_candidate(p) if p is not None else None
        if c is not None:
            cands.append((pid, c[0], c[1]))
    chosen, deferred = chatcheck.pick(cands, index, now, cap)
    picked = set(chosen)
    return {p for p in pids if p in picked}, [p for p in check_only if p in picked], deferred


def prepare_check_only(lens, pid: str) -> Prepared:
    """M4: a keyless-only profile with a model hint: the check stage only (no key, no drift stage, never stored as a
    drift run)."""
    profile = lens.get(pid)
    style = profile.target.api_style or ep.style_for(profile.target.location, None)
    return Prepared(pid, profile, style, None, None, False, False, None, None, 0, None, [], auth_header=None, stages=[],
                    listed_price=None, nokey=True, chat=True, check_only=True)


def send_chat(prep: Prepared, transport) -> None:
    """The check of one prepared profile through `transport` (a sweep worker's, paced per host); the result is kept on
    `prep` for the main thread to store."""
    from . import chatcheck
    t = prep.profile.target
    c = chatcheck.client(t.location, t.model_hint, prep.style, transport)
    prep.chat_result = chatcheck.send(c, prep.chat_now)


def _apply_chat(prep: Prepared, profile: ModelProfile) -> None:
    from . import chatcheck
    if prep.chat_result is None or prep.chat_applied:
        return
    profile.evidence = chatcheck.merge(profile.evidence, chatcheck.evidence(prep.chat_result, prep.spec))
    prep.chat_applied = True


def store_chat(lens, prep: Prepared) -> None:
    """The check's result into the profile when the run's own save did not carry it (a not-served, no-key, error or
    check-only run), then into any linked free offer's `nokey` (both places). Main thread only."""
    from . import chatcheck
    if prep.chat_result is None:
        return
    if not prep.chat_applied:
        p = lens.store.get(prep.pid)
        if p is not None:
            _apply_chat(prep, p)
            lens.store.save(rebuild(p))
    t = prep.profile.target
    # the other profiles of the same key get it in `_spread_chat`, after the sweep stored them all
    chatcheck.record_offers(chatcheck.profile_key(prep.profile), t.model_hint, chatcheck.value(prep.chat_result))


def _print_plan(prog, prep: Prepared) -> None:
    def shown(s) -> str:
        if s.name == ep.RETRY_STAGE:      # v0.43.2 (A2): named with its bounds, as the --json plan has it
            return f"{s.requests_min}-{s.requests_max}"
        return str(s.requests_min) + ("+" if s.requests_max is None or s.requests_max > s.requests_min else "")
    prog.plan(ep.plan_line("drift", {s.name: (s.requests_min, shown(s)) for s in prep.stages}))


def measure(lens, prep: Prepared, *, transport=None, progress=None, prog=None, measured_at: str | None = None,
            listing_share=None) -> Measurement:
    """One run's requests; call it inside the guarded scope of the command (`hooks.command` or `command_parts`). Never
    stores anything (v0.30.0). v0.52.1: every stage's evidence comes back scrubbed of the key
    in use (a served id, listing id or header that echoes it never reaches the comparison, the profile or history)."""
    from .secrets import scrub_evidence
    m = _measure(lens, prep, transport=transport, progress=progress, prog=prog, measured_at=measured_at,
                 listing_share=listing_share)
    keys = [prep.key, os.environ.get("MODELLENS_API_KEY")]
    m.now = {k: scrub_evidence(v, keys) if isinstance(v, list) else v for k, v in m.now.items()}
    return m


def _measure(lens, prep: Prepared, *, transport=None, progress=None, prog=None, measured_at: str | None = None,
             listing_share=None) -> Measurement:
    from . import routing
    from . import service_probes as sp
    from .progress import Progress
    profile, t, spec, n_int, style = prep.profile, prep.profile.target, prep.spec, prep.n_int, prep.style
    rows = prep.rows
    prog = prog if prog is not None else Progress.null()
    m = Measurement(measured_at or _now(), {})
    if prep.check_only:                            # v0.54.0 (M4): the check is sent by the sweep worker, nothing here
        return m
    run_notes = m.run_notes
    names = [s.name for s in prep.stages if s.name != ep.RETRY_STAGE]    # v0.43.0: no step line of its own

    def step(name: str) -> None:
        if name in names:
            prog.stage(f"[{names.index(name) + 1}/{len(names)}] {name}")
    client = ep.client_for(t.location, t.model_hint, style, prep.key, transport or ep.requests_transport,
                           auth_header=prep.auth_header, profile=profile, progress=progress, route_pref=prep.resolved,
                           listing_share=listing_share, retry_budget=ep.RETRY_BUDGET)
    if prep.nokey:                                 # v0.34.0 (C3): the listing alone; no chat is sent
        step("models")
        lev = ep.listing_only(client)
        m.now = {"listing": None if stage_failed("listing", lev, client) else lev}
        m.requests = client.http_requests
        return m
    try:
        step("models")
        meta = ep.probe_metadata(client, lambda: step("sampling check"))
    except ep.ModelNotServed as exc:
        m.not_served, m.requests = exc, client.http_requests
        return m
    now: dict[str, list[Evidence] | None] = {"listing": _of_stage(meta, "listing"),
                                             "sampling": _of_stage(meta, "sampling")}
    m.now = now
    if stage_failed("listing", now["listing"], client):
        now["listing"] = None
    step("service probes")
    sp_ev, spd = sp.run(client, n_int, spec)
    now["service"] = [e for e in sp_ev if stage_of(e.source) == "service"]
    old_service = _of_stage(profile.evidence, "service")
    stored_service = now["service"]
    prev_ans, now_ans = answered_all(old_service), answered_all(now["service"])
    asked = {q.id for q in sp.select(spec, n_int, style, [])}         # only probes this run sent count
    stage_failed_now = prev_ans is not None and bool((set(prev_ans) & asked) - set(now_ans or ()))
    prev_eff = effective_intensity(profile)
    a_sig = signals("service", old_service, t.model_hint)
    b_sig = signals("service", now["service"], t.model_hint)
    verdict = service_change(a_sig.get("service"), prev_eff, b_sig.get("service"), n_int)
    if stage_failed_now:
        # field trial F1 (R12): a service probe that answered before got no answer now (429, 5xx, 3xx, no reply):
        # the stage failed, so it is not compared and keeps its evidence: say which and since when
        gone = [i for i in prev_ans if i in asked and i not in set(now_ans or ())]
        since_ts = _record_since(rows, old_service)
        run_notes.append(f"service: {', '.join(gone)} answered on {str(since_ts)[:10] if since_ts else 'an unknown date'}"
                         " and got no answer now (429, 5xx, redirect or no reply): stage failed, evidence kept; "
                         "run `mll probe` again to set a new baseline")
        now["service"] = None
    elif verdict == "not comparable" and prev_eff is not None and n_int < prev_eff:
        # a run that cannot be compared with a stronger earlier one keeps that result; an unknown
        # baseline (F17) is reported "not comparable" once and replaced by this run
        # (and its intensity) as the baseline; a run at a higher intensity becomes the new baseline
        now["service"] = None
    if prep.gen:                                   # v0.27.0 (M1): as in probe, after the cheap stages
        step("generation")
        if client.listing is not None and ep.listing_shape_of(ep._listing_evidence(client, None)) == "openrouter":
            gev, m.gdet = ep.generation_stage(client)
            if now.get("sampling") is not None:     # v0.43.2 (A5): the lookup's answer drops the reply's claim
                now["sampling"] = ep.drop_reply_provider(now["sampling"] + [e for e in gev
                                                                            if e.field == routing.SERVED_FIELD])
            m.gnotes = [x for e in gev if e.field != routing.SERVED_FIELD for x in (e.value or [])]
    m.stored_service = stored_service
    m.requests = client.http_requests
    m.timings = list(client.timings)
    m.cost = ep.cost_evidence(client, m.measured_at)        # v0.54.0
    return m


def timing_evidence(samples: list, at: str) -> list[Evidence]:
    """v0.32.0: the timing field when the run has enough usable replies, else nothing (the stored one
    stays). Never compared: no stage produces `measure:timing` and `signals` never reads it."""
    from . import timing
    if len(timing.usable(samples)) < timing.MIN_REPLIES:
        return []
    return [timing.evidence(samples, at)]


def _compare(prep: Prepared, m: Measurement) -> tuple[Comparison, list[str]]:
    """The run's comparison with the baseline (the profile as prepared) and its notes; mutates nothing."""
    cmp_now = dict(m.now)
    notes = list(m.run_notes)
    if prep.pref_changed:                          # M1: another pin measures another route: not compared
        cmp_now["sampling"] = cmp_now["service"] = None
        notes.append("sampling and service: not compared (route preference changed); this run is the new "
                     "baseline")
    cmp = compare(prep.profile, prep.rows, cmp_now, prep.profile.target.model_hint, prep.n_int, prep.key,
                  m.measured_at)
    return cmp, notes


def store(lens, prep: Prepared, m: Measurement) -> Result:
    """Compare one run with the baseline and store it (the single-run rule, unchanged since v0.27.0)."""
    from . import routing
    profile, pid = prep.profile, prep.pid
    if prep.check_only:                            # v0.54.0 (M4): the check's evidence only, never a drift run
        _apply_chat(prep, profile)
        if prep.chat_applied:
            lens.store.save(rebuild(profile))
        return Result(pid, EXIT_OK, [], [], [], {}, None, m.requests, notes=[CHECK_ONLY_NOTE])
    if m.not_served is not None:
        st = record_not_served(lens, profile, m.not_served, m.measured_at, SOURCE)
        return Result(pid, EXIT_NOT_SERVED, [], [], [], {}, st, m.requests)
    now, measured_at = m.now, m.measured_at
    cmp, run_notes = _compare(prep, m)
    if prep.nokey:                                 # v0.34.0: reported, never stored (keyless rule)
        code = EXIT_DRIFT if cmp.changes else EXIT_OK if (cmp.changes or cmp.unchanged) else EXIT_ERROR
        return Result(pid, code, cmp.changes, cmp.unchanged, cmp.not_compared, cmp.listing_info, None, m.requests,
                      notes=run_notes + cmp.notes + [NOKEY_NOTE])
    if now.get("service") is not None:
        now["service"] = m.stored_service
    replace_stages(profile, now)
    profile.evidence = routing.replace_stored(profile.evidence, prep.resolved)
    eff = prep.eff
    if prep.gen or m.gnotes or prep.pref_changed:  # v0.27.0: this run's routing findings replace the earlier ones
        items = routing.findings(eff["provider"] if eff else None,
                                 ep.served_claim(m.gdet.get("served_by"), now.get("sampling") or []),     # v0.43.2 (A5)
                                 m.gdet.get("others") or [],
                                 profile.get(routing.POLICY_FIELD))
        profile.evidence = routing.with_routing_findings(profile.evidence, [*items, *m.gnotes]) if (items or m.gnotes or any(
            str(x).startswith(routing.FINDING) for x in profile.get("deployment.listing_findings") or [])) \
            else profile.evidence
    compared = len(cmp.changes) + len(cmp.unchanged)
    extra = [Evidence(field="deployment.drift_checked_at", value=measured_at, confidence=0.9, source=SOURCE)]
    extra += timing_evidence(m.timings, measured_at)
    extra += m.cost                                # v0.54.0: never compared, latest wins
    if compared:                                   # review F11: nothing compared is not "no drift"
        extra.append(Evidence(field="deployment.drift", value=cmp.changes, confidence=0.9, source=SOURCE))
    if now.get("service") is not None:             # F15: the stored result and its intensity move together
        extra.append(Evidence(field="deployment.sigprobe_intensity", value=prep.n_int, confidence=0.9, source=SOURCE))
    st = None
    old = profile.get("deployment.model_status")
    if isinstance(old, dict) and old.get("status") == "not served":
        st = _status("served", None, measured_at)
        extra.append(Evidence(field="deployment.model_status", value=st, confidence=0.9, source=SOURCE))
    if any(e.field == INTERMITTENT for e in profile.evidence):     # v0.30.0: a run that stored replaces the record
        profile.evidence = [e for e in profile.evidence if e.field != INTERMITTENT]
    _replace_fields(profile, extra)
    _apply_chat(prep, profile)                     # v0.54.0: stored with the drift result, never compared
    lens.store.save(rebuild(profile))
    code = EXIT_DRIFT if cmp.changes else EXIT_OK if compared else EXIT_ERROR
    return Result(pid, code, cmp.changes, cmp.unchanged, cmp.not_compared, cmp.listing_info, st, m.requests,
                  notes=run_notes + cmp.notes)


def run(lens, pid: str, *, intensity: int | None = None, transport=None,
        api_key: str | None = None, auth_header: str | None = None,
        route_pref: list[str] | None = None, progress=None) -> Result:
    prep = prepare(lens, pid, intensity=intensity, api_key=api_key, auth_header=auth_header,
                   route_pref=route_pref)
    plan = plan_for(prep)
    measured_at = _now()
    from .progress import Progress
    prog = Progress.null() if (progress is None or hooks.plan_only()) else progress   # v0.23.0 (n1)
    _print_plan(prog, prep)
    with hooks.command("drift", plan):
        m = measure(lens, prep, transport=transport, progress=progress, prog=prog, measured_at=measured_at)
    return store(lens, prep, m)


# ---------------------------------------------------------------- v0.30.0: repeats and sweeps (Part A)
INTERMITTENT = "deployment.drift_intermittent"
HOST_INTERVAL = 1.0
ListingShare = ep.ListingShare             # v0.34.0: one listing per group per sweep round (endpoint.py)
MAX_REPEAT = 20
MAX_JITTER = 3600.0
SLEEP = time.sleep                                 # tests replace it; looked up at call time


def parse_duration(text: str) -> float:
    """`30s`, `5m`, `1h` or plain seconds; at most MAX_JITTER. ValueError otherwise (no regex: digits and one unit)."""
    t = str(text).strip().lower()
    unit = 1.0
    if t[-1:] in ("s", "m", "h"):
        unit = {"s": 1.0, "m": 60.0, "h": 3600.0}[t[-1]]
        t = t[:-1]
    if not t.isdigit() or len(t) > 7:
        raise ValueError(f"not a duration: {str(text)[:20]!r} (e.g. 30s, 5m, 1h)")
    v = int(t) * unit
    if v > MAX_JITTER:
        raise ValueError("--jitter is at most 1h")
    return v


class HostPacer:
    """At least `interval` seconds between two requests to the same scheme+host+port (from the end of one to the start
    of the next; monotonic clock); requests to other hosts are never delayed. Wraps a transport.

    v0.35.1 (C3): `sleep` returning True means the wait was cut short (Ctrl-C): the pacer then raises SweepStopped, so
    the request is never sent and pacing is never skipped. `time.sleep` returns None (never cut)."""

    def __init__(self, interval: float, *, clock=time.monotonic, sleep=None):
        self.interval, self.clock, self._sleep = float(interval), clock, sleep
        self.last: dict[tuple, float] = {}

    @staticmethod
    def host_key(url: str) -> tuple:
        from urllib.parse import urlsplit
        u = urlsplit(url)
        port = u.port or {"http": 80, "https": 443}.get(u.scheme)
        return (u.scheme, (u.hostname or "").lower(), port)

    def wrap(self, transport):
        """v0.35.0: the wait is also offered as `pre_send(url)`, which `ChatClient` calls before its
        timer starts, so a stored timing never counts the pacing; the transport then sends without waiting again."""
        waited: set = set()

        def wait(k: tuple) -> None:
            if k in self.last:
                left = self.last[k] + self.interval - self.clock()
                if left > 0 and (self._sleep or SLEEP)(left):
                    raise SweepStopped()      # v0.35.1 (C3): a wait cut by Ctrl-C never sends without its full gap

        def pre_send(url: str) -> None:
            k = self.host_key(url)
            wait(k)
            waited.add(k)

        def paced(method, url, headers, body, **kw):
            k = self.host_key(url)
            if k in waited:
                waited.discard(k)
            else:
                wait(k)
            try:
                return (transport or ep.requests_transport)(method, url, headers, body, **kw)
            finally:
                self.last[k] = self.clock()
        paced.pre_send = pre_send
        return paced


@dataclass
class SweepRow:
    pid: str
    name: str
    status: str                        # no drift | drift | not served | error | stopped | not run
    code: int
    result: Result | None = None
    error: str | None = None
    requests_sent: int | None = None   # v0.35.1 (C2): a `stopped` row's requests (cut by Ctrl-C; nothing stored)

    def line(self) -> str:
        esc = ep.escape_control
        head = f"{self.pid}  {esc(self.name)[:40]}".rstrip()
        if self.status == "drift" and self.result is not None:
            sigs = list(dict.fromkeys(c["signal"] for c in self.result.changes))
            rep = (self.result.repeat or {}).get("signals") or {}
            inter = [f"{s} {v['changed']}/{v['compared']}" for s, v in rep.items() if 0 < v["changed"] < v["compared"]]
            if inter:
                return f"{head}  drift (intermittent): {', '.join(inter)}"
            tail = f" {NOKEY_ROW}" if NOKEY_NOTE in self.result.notes else ""
            return f"{head}  drift: {', '.join(sigs) or 'model status'}{tail}"
        if self.status == "error":
            return f"{head}  error: {esc(str(self.error or ''))[:80]}"
        if self.status == "stopped":
            n = self.requests_sent
            return f"{head}  stopped ({n} request{'' if n == 1 else 's'} sent)"
        if self.result is not None and NOKEY_NOTE in self.result.notes:
            return f"{head}  {self.status} {NOKEY_ROW}"
        return f"{head}  {self.status}"

    @property
    def exit(self) -> int:
        """v0.51.0: the row's exit after --fail-on (its result's), else its code."""
        return self.result.exit if self.result is not None else self.code

    def as_dict(self) -> dict:
        return {"pid": self.pid, "name": self.name, "status": self.status, "code": self.code, "line": self.line(),
                "result": self.result.as_dict() if self.result is not None else None, "error": self.error,
                "requests_sent": self.requests_sent, "exit": self.exit}


def _status_of(r: Result) -> str:
    return {EXIT_OK: "no drift", EXIT_DRIFT: "drift", EXIT_NOT_SERVED: "not served"}.get(r.code, "error")


def worst(codes) -> int:
    """1 > 4 > 3 > 0."""
    order = {EXIT_ERROR: 3, EXIT_NOT_SERVED: 2, EXIT_DRIFT: 1, EXIT_OK: 0}
    return max(codes, key=lambda c: order.get(c, 3), default=EXIT_OK)


def store_repeated(lens, prep: Prepared, ms: list[Measurement]) -> Result:
    """Revision M2: N runs compared with the baseline as it stood before the command; per signal k changed of the M
    repeats in which it was compared. k = 0 everywhere: stored as a normal run (the last); every k = M: a consistent
    change, stored as a normal run (the latest that compared every changed signal); some 0 < k < M: the baseline
    evidence is kept and one history row records `deployment.drift_intermittent` ({signal: "k/M"}); exit 3."""
    n = len(ms)
    served = [m for m in ms if m.not_served is None]
    counts: dict[str, list[int]] = {}
    cmps = []
    for m in served:
        cmp, notes = _compare(prep, m)
        cmps.append((m, cmp, notes))
        for c in cmp.changes:
            k = counts.setdefault(c["signal"], [0, 0])
            k[0] += 1
            k[1] += 1
        for sig in cmp.unchanged:
            counts.setdefault(sig, [0, 0])[1] += 1
    if len(served) < n:
        counts["model status"] = [n - len(served), n]
    order = [s for sigs in SIGNALS.values() for s in sigs] + ["model status"]
    sig_info = {s: {"changed": counts[s][0], "compared": counts[s][1]} for s in order if s in counts}
    intermittent = {s: f"{v['changed']}/{v['compared']}" for s, v in sig_info.items() if 0 < v["changed"] < v["compared"]}
    total = sum(m.requests for m in ms)
    pooled = [t for m in served for t in m.timings]     # v0.32.0: --repeat collects timing samples
    for m in served:
        m.timings = pooled
    if not served:
        res, stored = store(lens, prep, ms[-1]), "not served"
    elif not intermittent:
        changed = {s for s, v in sig_info.items() if v["changed"]}
        pick = next((m for m, cmp, _ in reversed(cmps)
                     if changed <= {c["signal"] for c in cmp.changes} | set(cmp.unchanged)), cmps[-1][0])
        res = store(lens, prep, pick)
        stored = "replaced" if changed else "normal"
    else:
        last_m, last_cmp, last_notes = cmps[-1]
        seen, changes = set(), []
        for _, cmp, _ in cmps:
            for c in cmp.changes:
                if (c["signal"], c["to"]) not in seen:
                    seen.add((c["signal"], c["to"]))
                    changes.append(c)
        profile = prep.profile
        _replace_fields(profile, [
            Evidence(field="deployment.drift_checked_at", value=last_m.measured_at, confidence=0.9, source=SOURCE),
            Evidence(field=INTERMITTENT, value=intermittent, confidence=0.9, source=SOURCE),
            *timing_evidence(pooled, last_m.measured_at)])
        if not prep.nokey:                     # v0.34.0 (C3): a no-key run is reported, never stored
            _apply_chat(prep, profile)         # v0.54.0
            lens.store.save(rebuild(profile))  # the baseline evidence plus bookkeeping: one history row
        unchanged = [s for s, v in sig_info.items() if v["compared"] and not v["changed"] and s != "model status"]
        not_compared = [s for s in order[:-1] if s not in sig_info or not sig_info[s]["compared"]]
        res = Result(prep.pid, EXIT_DRIFT, changes, unchanged, not_compared, last_cmp.listing_info, None, 0,
                     notes=last_notes + last_cmp.notes)
        stored = "intermittent"
    res.requests = total
    if prep.nokey and stored == "intermittent":    # minor: reported only, like every no-key run
        stored = "not stored (no key)"
        res.notes = [*res.notes, NOKEY_NOTE]
    res.repeat = {"runs": n, "signals": sig_info, "stored": stored}
    return res


PARALLEL_DEFAULT = 8                               # v0.34.0: hosts measured at once; one connection each
PARALLEL_MAX = 32


SweepStopped = parallel_mod.SweepStopped          # v0.35.0: the engine moved to parallel.py (shared with probes)
interrupt = parallel_mod.interrupt


def _listing_groups(preps: list[Prepared]) -> list[str]:
    """v0.34.0 (C2): each part's listing group (exact base URL + keyed headers, as its client will send them)."""
    from . import families
    out = []
    for p in preps:
        t = p.profile.target
        if (fam := families.get(p.style)) is not None and not fam.shared_listing:
            out.append(f"unshared:{len(out)}")        # v0.48.0 (review m8): its listing is not under /models
            continue
        c = ep.client_for(t.location, t.model_hint, p.style, p.key, lambda *a, **k: None, auth_header=p.auth_header,
                          profile=p.profile, route_pref=p.resolved)
        out.append(ep.listing_group(c))
    return out


def _finish(lens, prep: Prepared, name: str, ms: list, err: str | None, interrupted: bool, repeat: int,
            strict: bool, sent: int = 0) -> SweepRow:
    """One profile's row from its measurements (stores; main thread only). v0.35.1 (C2): a profile cut by Ctrl-C
    after sending something is `stopped` (its request count; nothing stored), one that sent nothing `not run`."""
    if interrupted and len(ms) < repeat:
        if strict:
            raise KeyboardInterrupt
        if sent:
            return SweepRow(prep.pid, name, "stopped", EXIT_ERROR, error="interrupted", requests_sent=sent)
        return SweepRow(prep.pid, name, "not run", EXIT_ERROR, error="interrupted")
    if err is not None:
        _store_chat_safe(lens, prep)
        return SweepRow(prep.pid, name, "error", EXIT_ERROR, error=err)
    try:
        res = store(lens, prep, ms[0]) if repeat == 1 else store_repeated(lens, prep, ms)
    except Exception as exc:  # noqa: BLE001
        if strict:
            raise
        _store_chat_safe(lens, prep)
        return SweepRow(prep.pid, name, "error", EXIT_ERROR, error=f"{type(exc).__name__}: {exc}")
    _store_chat_safe(lens, prep)
    if prep.check_only:
        return SweepRow(prep.pid, name, "chat check", EXIT_OK, result=res)
    return SweepRow(prep.pid, name, _status_of(res), res.code, result=res)


def _store_chat_safe(lens, prep: Prepared) -> None:
    """v0.54.0: a failure to store the check never changes the row (the check is never an exit code)."""
    try:
        store_chat(lens, prep)
    except Exception:  # noqa: BLE001
        pass


def chat_note(row: SweepRow, prep: Prepared | None) -> str:
    """The stderr note of a check-only profile (never a row, an alert or an exit code)."""
    v = (prep.chat_result or {}) if prep is not None else {}
    what = v.get("outcome") or row.status
    st = f" (HTTP {v['status']})" if isinstance(v.get("status"), int) else ""
    return f"note: {row.pid} anonymous check: {ep.escape_control(str(what))}{st}; {CHECK_ONLY_NOTE}"


ABORTS = (hooks.PlanOnly, hooks.Refused, hooks.PlanOnlyBreach, hooks.LocalOnlyBreach)


def run_many(lens, pids: list[str], *, intensity: int | None = None, transport=None,
             api_key: str | None = None, auth_header: str | None = None, route_pref: list[str] | None = None,
             repeat: int = 1, jitter: float = 0.0, host_interval: float | None = None, progress=None,
             on_row=None, state: dict | None = None, names: dict | None = None, strict: bool = False,
             rng=None, parallel: int = 1, on_note=None, chat: dict | None = None) -> list[SweepRow]:
    """v0.30.0: `repeat` runs of each profile, every plan built in core and guarded once as
    parts of one `drift` command (part i of n), then measured and stored profile by profile. A profile that fails
    never stops the others (unless `strict`: the single-profile `--repeat`); `state["interrupted"]` (set by the CLI's
    SIGINT flag) stops between runs. `jitter`: a uniform random wait before each run after the first. `host_interval`:
    the per-host pacing of the transport (sweeps only).

    v0.34.0: one listing per group (base URL + keyed headers) per repeat round (`ListingShare`);
    `parallel` > 1 measures up to that many hosts at once, one worker per host (its requests serial and paced), stores
    each result on this thread as it arrives and returns/emits the rows in plan order.

    v0.54.0: `chat` = {"pids": profiles of `pids` that get the anonymous check,
    "check_only": keyless-only profiles that get only the check, "now": the loop clock}; one check per profile per run,
    after its drift stages, on its host worker. Check-only profiles give a note (`on_note`), never a row."""
    import random as _random
    from .progress import Progress
    if not 1 <= repeat <= MAX_REPEAT:
        raise ValueError(f"--repeat is 1-{MAX_REPEAT}")
    if not 1 <= parallel <= PARALLEL_MAX:
        raise ValueError(f"--parallel is 1-{PARALLEL_MAX}")
    state = state if state is not None else {}
    rng = rng or _random.Random()
    names = names or {}
    early: list[SweepRow] = []
    preps: list[Prepared] = []
    for pid in pids:
        try:
            preps.append(prepare(lens, pid, intensity=intensity, api_key=api_key,
                                 auth_header=auth_header, route_pref=route_pref))
        except Exception as exc:  # noqa: BLE001 — no request scope is open here; the row says why
            if strict:
                raise
            early.append(SweepRow(pid, names.get(pid, ""), "error", EXIT_ERROR, error=f"{type(exc).__name__}: {exc}"))
    # v0.44.3 (H5): the rows of profiles that failed preparation are held until planning ends. A plan-only run prints
    # each as one `note:` (`on_note`, stderr; none under --json), never a loose row; a real sweep emits them as rows.
    if hooks.plan_only() and early and not preps:     # 0.43.6 (E3, backlog 158): nothing to plan is not a plan
        first = early[0]
        why = _reason(first.error)
        tail = "" if "nothing was sent" in why else "; nothing was sent"      # said once
        raise NothingPlanned(f"no profile could be planned (every profile failed its checks; {first.pid}: {why}){tail}")
    for row in early:
        if hooks.plan_only():
            if on_note:
                on_note(f"note: {row.pid} not planned: {_reason(row.error)}")
        elif on_row:
            on_row(row)
    chat = chat or {}
    chat_pids = set(chat.get("pids") or ())
    for p in preps:
        if p.pid in chat_pids:
            p.chat, p.chat_now = True, chat.get("now")
    for pid in chat.get("check_only") or ():
        try:
            cp = prepare_check_only(lens, pid)
        except Exception:  # noqa: BLE001 — a profile gone meanwhile: nothing to check
            continue
        cp.chat_now = chat.get("now")
        preps.append(cp)
    only = {p.pid: p for p in preps if p.check_only}
    if only:
        user_row = on_row

        def on_row(row, _user=user_row):              # noqa: F811 — check-only profiles: a note, never a row
            if row.pid in only:
                if on_note and not hooks.plan_only():
                    on_note(chat_note(row, only[row.pid]))
            elif _user:
                _user(row)
    groups = _listing_groups(preps)
    shared = []
    for r in range(repeat):
        seen: set = set()
        shared.append([g in seen or seen.add(g) for g in groups])        # True when an earlier part reads it
    n_parts = len(preps) * repeat
    plans = [plan_for(p, (i * repeat + r + 1, n_parts), listing_shared=shared[r][i], last=r == repeat - 1)
             for i, p in enumerate(preps) for r in range(repeat)]
    prog = Progress.null() if (progress is None or hooks.plan_only()) else progress
    shares = [ep.ListingShare() for _ in range(repeat)]
    left = {}
    for r in range(repeat):
        for g in groups:
            left[(r, g)] = left.get((r, g), 0) + 1

    def done_with(i: int, r: int) -> None:            # frees a group's listing once its last part has run
        k = (r, groups[i])
        left[k] -= 1
        if left[k] == 0:
            shares[r].release(groups[i])

    def name_of(prep: Prepared) -> str:
        return names.get(prep.pid, str(prep.profile.get("identity.name") or ""))
    with hooks.command_parts("drift", plans):
        if parallel > 1 and not strict and len(preps) > 1:
            rows = _run_parallel(lens, preps, groups, shares, done_with, name_of, transport=transport,
                                 progress=progress, prog=prog, repeat=repeat, jitter=jitter,
                                 host_interval=host_interval, on_row=on_row, state=state, rng=rng, parallel=parallel)
            _spread_chat(lens, preps)
            return early + [r for r in rows if r.pid not in only]
        rows = list(early)

        def paced_sleep(seconds: float) -> bool:
            """v0.35.1 (C3, review M1): the serial pacing wait, cut by the first Ctrl-C like the jitter wait (the
            handler raises KeyboardInterrupt while `waiting`); True = cut (the pacer then raises SweepStopped)."""
            if state.get("interrupted"):
                return True
            try:                                  # no gap between `waiting` and the handler's raise
                state["waiting"] = True
                if state.get("interrupted"):      # a flag-only Ctrl-C that came just before `waiting`
                    return True
                SLEEP(seconds)
            except KeyboardInterrupt:
                state["interrupted"] = True
                return True
            finally:
                state["waiting"] = False
            return False
        tr = HostPacer(host_interval, sleep=paced_sleep).wrap(transport) if host_interval else transport
        tr = parallel_mod.Counted(tr)             # v0.35.1 (C2): requests per profile, for a `stopped` row
        tr.wait = paced_sleep                     # v0.43.0 (review M3): a Retry-After wait, cut by the first Ctrl-C
        first = True
        for i, prep in enumerate(preps):
            name = name_of(prep)
            if state.get("interrupted"):
                row = SweepRow(prep.pid, name, "not run", EXIT_ERROR, error="interrupted")
                rows.append(row)
                if on_row:
                    on_row(row)
                continue
            ms: list[Measurement] = []
            err = None
            cut = False
            tr.sent = 0
            for r in range(repeat):
                if not first and jitter:
                    state["waiting"] = True
                    try:
                        SLEEP(rng.uniform(0.0, jitter))
                    except KeyboardInterrupt:
                        state["interrupted"] = True
                    finally:
                        state["waiting"] = False
                first = False
                if state.get("interrupted"):
                    break
                measured_at = _now()
                if not prep.check_only:
                    _print_plan(prog, prep)
                try:
                    ms.append(measure(lens, prep, transport=tr, progress=progress, prog=prog, measured_at=measured_at,
                                      listing_share=shares[r]))
                except SweepStopped:          # v0.35.1 (C3): its pacing wait was cut by Ctrl-C
                    cut = True
                    break
                except ABORTS:
                    raise
                except Exception as exc:  # noqa: BLE001 — inside the scope: one profile's failure is its row
                    if strict:
                        raise
                    err = f"{type(exc).__name__}: {exc}"
                    break
                finally:
                    done_with(i, r)
            if cut:
                for rr in range(r + 1, repeat):
                    done_with(i, rr)
            if prep.chat and not cut and not state.get("interrupted"):     # v0.54.0: after the drift stages
                try:
                    send_chat(prep, tr)
                except SweepStopped:
                    cut = True
            row = _finish(lens, prep, name, ms, err, cut or bool(state.get("interrupted")), repeat, strict, tr.sent)
            rows.append(row)
            if on_row:
                on_row(row)
    _spread_chat(lens, preps)
    return [r for r in rows if r.pid not in only]


def _spread_chat(lens, preps: list) -> None:
    """Each check's result into every other stored profile of the same (request base, model), after
    every profile of the sweep is stored (a profile stored later from its plan-time copy would drop it). Main thread;
    a failure never changes a row."""
    from . import chatcheck
    for prep in preps:
        if prep.chat_result is None:
            continue
        try:
            chatcheck.apply_profiles(lens, chatcheck.profile_key(prep.profile), prep.profile.target.model_hint,
                                     prep.chat_result, prep.spec, skip=prep.pid)
        except Exception:  # noqa: BLE001
            pass


_host_label = parallel_mod.host_label


def _run_parallel(lens, preps, groups, shares, done_with, name_of, *, transport, progress, prog, repeat, jitter,
                  host_interval, on_row, state, rng, parallel) -> list[SweepRow]:
    """v0.34.0: one daemon worker thread per host at a time (at most `parallel`), each in its
    own copy of the command's context; workers measure, never store; this thread stores each result as it arrives and
    emits rows in plan order. A refusal or breach in any worker stops every worker before its next request and is
    raised here; Ctrl-C's flag stops new profiles; a second Ctrl-C (KeyboardInterrupt here) stops at once. v0.35.0: the
    engine is `parallel.run_parallel` (shared with multi-target probes); this is drift's measure/finish around it."""
    def measure_one(i: int, tr, w) -> tuple:
        prep = preps[i]
        ms, err = [], None
        for r in range(repeat):
            if not w.first and jitter and not state.get("interrupted"):
                w.wait(w.rng.uniform(0.0, jitter))
            w.first = False
            if w.stopping():
                for rr in range(r, repeat):
                    done_with(i, rr)
                break
            try:
                ms.append(measure(lens, prep, transport=tr, progress=progress, prog=prog,
                                  measured_at=_now(), listing_share=shares[r]))
            except SweepStopped:
                err = "stopped"
            except ABORTS:                          # the engine stops every worker and raises it on the main thread
                raise
            except Exception as exc:  # noqa: BLE001 — one profile's failure is its row
                err = f"{type(exc).__name__}: {exc}"
            finally:
                done_with(i, r)
            if err is not None:
                for rr in range(r + 1, repeat):
                    done_with(i, rr)
                break
        stopped = err == "stopped" or (len(ms) < repeat and err is None)
        if prep.chat and not stopped and not w.stopping():      # v0.54.0: after the drift stages, same worker
            try:
                send_chat(prep, tr)
            except SweepStopped:
                stopped = True
        return ms, None if stopped else err, stopped, w.sent

    def finish(i: int, payload) -> SweepRow:
        ms, err, stopped, sent = payload
        return _finish(lens, preps[i], name_of(preps[i]), ms, err, stopped, repeat, False, sent)

    return parallel_mod.run_parallel(
        len(preps), location_of=lambda i: preps[i].profile.target.location,
        weight=lambda i: sum(s.requests_min for s in preps[i].stages) * repeat, measure=measure_one, finish=finish,
        not_run=lambda i: SweepRow(preps[i].pid, name_of(preps[i]), "not run", EXIT_ERROR, error="interrupted"),
        on_row=on_row, state=state, rng=rng, parallel=parallel, host_interval=host_interval, transport=transport,
        prog=prog, aborts=ABORTS)


# v0.49.0: a profile holding only these sources was imported, never measured by mll (a sweep skips it)
IMPORTED_ONLY_SOURCES = ("aimap:", "user", "derived:", "refdata:", "free:")


def imported_only(p) -> bool:
    """True when every evidence item of `p` is imported (`aimap:`) or bookkeeping on top of it, and at least one is
    imported: mll never measured this endpoint, so a sweep must not send to it."""
    return any(e.source.startswith("aimap:") for e in p.evidence) and \
        all(e.source.startswith(IMPORTED_ONLY_SOURCES) for e in p.evidence)


def keyless_only(p) -> bool:
    """v0.52.0 (plan U): a profile that holds only keyless recon (`deployment.recon` = keyless, kept only
    while no keyed stage ran) and is not stored `auth: none`: no key was ever sent there, so a sweep never starts to."""
    return ep.keyless_profile(p)          # v0.52.1: one rule, in endpoint


# v0.52.1: the one text for `drift MODEL_ID`'s refusal and the sweep's skip note
KEYLESS_PROBE_FIRST = "probe its URL with a MODEL (and MODELLENS_API_KEY set if it needs a key) first"
KEYLESS_DRIFT_REFUSAL = f"{ep.KEYLESS_PROFILE_REASON}: nothing sent; {KEYLESS_PROBE_FIRST}"


def sweep_targets(lens, provider: str | None = None) -> list[str]:
    """Every endpoint profile (or every one linked to `provider` via provider_links), sorted by ID."""
    if provider is None:
        return sorted(r["id"] for r in lens.store.list() if r.get("kind") == "endpoint")
    row, links = lens.store.provider(provider)
    if row is None:
        raise KeyError(provider)
    out = set()
    for ln in links:
        p = lens.store.get(ln["profile_id"])
        if p is not None and p.target.kind == "endpoint":
            out.add(p.id)
    return sorted(out)


# ---------------------------------------------------------------- v0.30.0: prune

def prune_selection(rows: list[tuple[int, str, ModelProfile | None]], keep: int, model: str | None) -> set[int]:
    """The history rowids to keep: the newest `keep` rows; for each change `history` reports, the change row and the
    previous row holding that signal; the newest row of each stage (so `previous()` keeps a baseline); every row that
    does not parse (never delete what cannot be read). `rows` in rowid order."""
    kept: set[int] = {rid for rid, _, _ in rows[-keep:]} if keep else set()
    last: dict[str, tuple[Any, int]] = {}
    newest: dict[str, int] = {}
    for rid, _, prof in rows:
        if prof is None:
            kept.add(rid)
            continue
        for stage, sigs in SIGNALS.items():
            ev = _of_stage(prof.evidence, stage)
            if not ev:
                continue
            newest[stage] = rid
            vals = signals(stage, ev, model)
            for sig in sigs:
                if sig not in vals:
                    continue
                if sig in last and last[sig][0] != vals[sig]:
                    kept.update((rid, last[sig][1]))
                last[sig] = (vals[sig], rid)
    kept.update(newest.values())
    return kept


def prune_counts(lens, pid: str, keep: int) -> dict:
    rows = lens.store.history_rows(pid)
    p = lens.get(pid)
    kept = prune_selection(rows, keep, p.target.model_hint)
    gone = [rid for rid, _, _ in rows if rid not in kept]
    return {"pid": pid, "rows": len(rows), "keep": len(rows) - len(gone), "delete": len(gone), "rowids": gone}


def on_probe(lens, existing: ModelProfile | None, new_ev: list[Evidence], model: str | None, key: str | None,
             intensity: int, service_summary: Any, *, ran: set | None = None) -> list[Evidence]:
    """`probe` of a profile that exists: compare the stages it measured with the stored ones. Returns the
    drift evidence to store (nothing for a new profile or when nothing changed). v0.19.0: `ran`
    names the drift stages this probe ran (None: all of them); a stage that did not run compares as None."""
    if existing is None:
        return []
    out: list[Evidence] = []
    old = existing.get("deployment.model_status")
    if isinstance(old, dict) and old.get("status") == "not served":     # review F10: served again
        out.append(Evidence(field="deployment.model_status", value=_status("served", None, _now()), confidence=0.9,
                            source=PROBE_SOURCE))
    rows = _history(lens, existing.id)
    now: dict[str, list[Evidence] | None] = {s: _of_stage(new_ev, s) for s in ("listing", "sampling", "service")}
    if ran is not None:
        now = {s: (v if s in ran else None) for s, v in now.items()}
    at = _now()
    cmp = compare(existing, rows, now, model, intensity, key, at)
    if cmp.changes:
        out.append(Evidence(field="deployment.drift", value=cmp.changes, confidence=0.9, source=PROBE_SOURCE))
    return out


def history(lens, pid: str, limit: int | None = None) -> list[dict]:
    """Each signal's value changes over the stored runs, with the date of the run that first showed the new value.
    No request is sent."""
    rows = lens.store.history_profiles(pid, limit)
    p = lens.get(pid)
    model = p.target.model_hint
    out, last = [], {}
    for ts, prof in rows:
        for stage, sigs in SIGNALS.items():
            ev = _of_stage(prof.evidence, stage)
            if not ev:
                continue
            vals = signals(stage, ev, model)
            for sig in sigs:
                if sig not in vals:
                    continue
                v = vals[sig]
                if sig in last and last[sig] != v:
                    a, b = last[sig], v
                    out.append({"signal": sig, "from": _shown(a, None), "to": _shown(b, None), "at": ts})
                last[sig] = v
    return out


def format_report(r: Result) -> str:
    esc = ep.escape_control
    lines = []
    if r.code == EXIT_NOT_SERVED and r.model_status:
        lines.append(f"  model not served: HTTP {r.model_status.get('http')} at {r.model_status.get('at')} "
                     "(retired or renamed, or not available to this key)")
        return "\n".join(lines)
    if r.changes:
        lines.append("  drift:")
        for c in r.changes:
            sev = c.get("severity") if isinstance(c.get("severity"), str) else "major"     # v0.51.0 (D2)
            lines.append(f"    {sev}: {c['signal']}: {esc(str(c['from']))} (since {c['previous_since']}) -> "
                         f"{esc(str(c['to']))} (now)")
        stages = {}
        for c in r.changes:
            stages.setdefault(c["stage"], []).append(c["signal"])
        together = [", ".join(v) for v in stages.values() if len(v) > 1]
        for t in together:
            lines.append(f"    changed together (one cause may show as several signals): {t}")
    else:
        lines.append("  no drift" if r.code == EXIT_OK else "  nothing could be compared")
    if r.unchanged:
        lines.append(f"  unchanged: {', '.join(r.unchanged)}")
    if r.not_compared:
        lines.append(f"  not compared: {', '.join(dict.fromkeys(r.not_compared))}")
    if r.listing_info and any(r.listing_info.values()):
        lines.append(f"  listing: {r.listing_info['added']} id(s) added, {r.listing_info['removed']} removed "
                     "(information only)")
    if r.model_status and r.model_status.get("status") == "served":
        lines.append("  model served again")
    for n in r.notes:
        lines.append(f"  note: {n}")
    if r.exit != r.code:                           # v0.51.0 (D3): --fail-on major lowered a minor-only drift
        lines.append(f"  {MINOR_ONLY_LINE}")
    if r.repeat:                                   # v0.30.0: --repeat N (k of n is a lower bound)
        runs = r.repeat.get("runs")
        lines.append(f"  repeats: {runs} run")
        for sig, v in (r.repeat.get("signals") or {}).items():
            if v.get("changed"):
                lines.append(f"    {sig}: changed in {v['changed']} of {v['compared']} compared ({runs} run)")
        if r.repeat.get("stored") == "intermittent":
            lines.append("  intermittent: the baseline is kept; deployment.drift_intermittent records k/n (a lower "
                         "bound: rarer swaps can go unseen)")
    return "\n".join(lines)
