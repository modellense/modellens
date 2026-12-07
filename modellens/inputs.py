# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""What a model takes as input (v0.54.0). Derived at read time, never stored.

- listed: the input kinds of the profile's reference model (`deployment.reference_model.ref_id`) in the reference data
  (refdata.sqlite read-only, else the shipped snapshot; an existing refdata.sqlite from before 0.54.0 has no modality
  rows until the next `refdata update`). Redistributable sources only.
- measured: `deployment.media_support` (`image-in`, `audio-in`): supported = yes, refused = no; unknown says nothing.
  Measured wins per kind.
- text: listed, else yes when a chat was answered (the latest probe's counted replies or the anonymous check).

`profile_inputs` returns [{kind, state: "yes"|"no", source: <refdata source name>|"measured"|"chat"}] in KINDS order.
Pure: reads the profile and the reference view only, never raises, writes nothing. Evidence, not a verdict: a "no" is
only ever measured.
"""
from __future__ import annotations

from typing import Any

KINDS = ("text", "image", "audio", "video", "pdf")         # = refdata.validate.MODALITY_KINDS
MEASURED = {"image-in": "image", "audio-in": "audio"}       # `mll probe --media` names
STATES = {"supported": "yes", "refused": "no"}
MEASURED_SOURCE = "measured"
CHAT_SOURCE = "chat"


def _view():
    from .refdata import store as rs
    return rs.read_view()


def ref_id_of(profile: Any) -> str | None:
    try:
        rm = profile.get("deployment.reference_model")
    except Exception:  # noqa: BLE001 — never raises
        return None
    rid = rm.get("ref_id") if isinstance(rm, dict) else None
    return rid if isinstance(rid, str) and rid else None


def listed(view: Any, ref_id: str | None, side: str = "input") -> list[tuple[str, str]]:
    """[(kind, source)] of `ref_id` on `side` from redistributable sources, in KINDS order; the first source by name
    wins per kind."""
    return _listed(view, ref_id, side, display=False)


def _listed(view: Any, ref_id: str | None, side: str, display: bool) -> list[tuple[str, str]]:
    if not ref_id or view is None:
        return []
    found: dict[str, str] = {}
    try:
        rows = sorted((x for x in getattr(view, "modalities", None) or [] if isinstance(x, dict)
                       and x.get("ref_id") == ref_id and x.get("side") == side and x.get("kind") in KINDS),
                      key=lambda x: str(x.get("source")))
        for x in rows:
            src = str(x.get("source"))
            if display or view.redistributable(src):
                found.setdefault(x["kind"], src)
    except Exception:  # noqa: BLE001 — never raises
        return []
    return [(k, found[k]) for k in KINDS if k in found]


def listed_display(view: Any, ref_id: str | None, side: str) -> list[tuple[str, str]]:
    """`refdata show`'s rows: every source (as its facts and prices are shown)."""
    return _listed(view, ref_id, side, display=True)


def _measured(profile: Any) -> dict[str, str]:
    try:
        val = profile.get("deployment.media_support")
    except Exception:  # noqa: BLE001
        return {}
    out: dict[str, str] = {}
    if isinstance(val, dict):
        for name, kind in MEASURED.items():
            e = val.get(name)
            if isinstance(e, dict) and e.get("status") in STATES:
                out[kind] = STATES[e["status"]]
    return out


def _chat_answered(profile: Any) -> bool:
    try:
        rm = profile.get("deployment.reply_models")
        kc = profile.get("deployment.keyless_chat")
    except Exception:  # noqa: BLE001
        return False
    if isinstance(rm, dict) and isinstance(rm.get("replies"), int) and not isinstance(rm["replies"], bool) \
            and rm["replies"] > 0:
        return True
    return isinstance(kc, dict) and kc.get("outcome") == "answered"


def profile_inputs(profile: Any, view: Any = None) -> list[dict]:
    """[{kind, state, source}] for a stored profile (see the module text); [] when nothing is known. Never raises."""
    try:
        rid = ref_id_of(profile)
        if rid is not None and view is None:
            try:
                view = _view()
            except Exception:  # noqa: BLE001 — a damaged or locked refdata.sqlite: no listed kinds
                view = None
        lst = dict(listed(view, rid))
        meas = _measured(profile)
        chat = _chat_answered(profile)
        out = []
        for k in KINDS:
            if k in meas:
                out.append({"kind": k, "state": meas[k], "source": MEASURED_SOURCE})
            elif k in lst:
                out.append({"kind": k, "state": "yes", "source": lst[k]})
            elif k == "text" and chat:
                out.append({"kind": k, "state": "yes", "source": CHAT_SOURCE})
        return out
    except Exception:  # noqa: BLE001 — never raises
        return []


def line(items: list[dict]) -> str | None:
    """`mll show`'s `inputs:` line, or None  unless a listed or measured kind is in it: a chat alone never
    prints it. Kinds and sources come from allow-lists and validated source names."""
    if not any(i.get("source") != CHAT_SOURCE for i in items):
        return None
    from .detectors.endpoint import escape_control as esc
    parts = []
    for i in items:
        word = i["kind"] if i["state"] == "yes" else f"no {i['kind']}"
        parts.append(f"{word} ({esc(str(i['source']))[:40]})")
    return f"  inputs: {', '.join(parts)} (evidence, not a verdict)"
