# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""`modellens/free/tiers.yaml` (v0.33.0, plan §4b): documented free tiers, ModelLens's own file, read strictly (any
problem is an error, never a silent drop: a test catches it before a release). 0 requests.

    tiers:
      - provider: gemini              # a shipped endpoints.yaml name
        models: [gemini-2.5-flash]    # provider model ids, or `all`
        limits: "quoted from the page, at most 300 characters"
        url: https://...              # the provider's own page (https)
        read: 2026-11-27              # the day CON read it
        needs_key: true               # optional: a keyed-only tier ("needs a key")
        note: "..."                   # optional, at most 300 characters

Rows are never written from memory: CON reads each page on the day; a page that cannot be read is left out.
"""
from __future__ import annotations

import os
from pathlib import Path
from typing import Any

from . import NOTE_CHARS

HERE = Path(__file__).resolve().parent
TIERS_PATH = HERE / "tiers.yaml"
KEYS = {"provider", "models", "limits", "url", "read", "note", "needs_key"}
REQUIRED = ("provider", "models", "limits", "url", "read")
TEXT_CHARS = 300
MAX_ROWS = 200
MAX_MODELS = 200
MAX_FILE = 64 * 1024


class TiersFileError(ValueError):
    """tiers.yaml does not validate (mll's own file)."""


def path() -> Path:
    """The shipped file; `MODELLENS_FREE_TIERS_FILE` names another one (tests and field trials only)."""
    v = os.environ.get("MODELLENS_FREE_TIERS_FILE")
    return Path(v) if v else TIERS_PATH


def read_doc(p: Path | None = None) -> Any:
    import yaml

    from ..endpoints import EndpointFileError, _anchors
    p = p or path()
    try:
        raw = p.read_bytes()
    except OSError as exc:
        raise TiersFileError(f"{p.name}: cannot read: {exc}") from None
    if len(raw) > MAX_FILE:
        raise TiersFileError(f"{p.name}: larger than {MAX_FILE} bytes")
    try:
        text = raw.decode("utf-8")
        _anchors(text, p.name)                 # endpoints.yaml's rule: no anchors or aliases
        return yaml.safe_load(text)
    except (UnicodeDecodeError, EndpointFileError, yaml.YAMLError) as exc:
        raise TiersFileError(str(exc)) from None


def _text(v: Any, where: str, what: str, optional: bool = False) -> str | None:
    from ..detectors.endpoint import escape_control
    if v is None and optional:
        return None
    if not isinstance(v, str) or not v.strip() or len(v) > TEXT_CHARS or escape_control(v) != v:
        raise TiersFileError(f"{where}: {what} must be text of 1-{TEXT_CHARS} characters without control characters")
    return v.strip()


def rows(doc: Any) -> list[dict]:
    """The tiers as offer rows (source `tiers`, basis `documented`); raises TiersFileError on any problem."""
    from .. import endpoints
    from ..refdata.validate import ok_date, ok_id
    if not isinstance(doc, dict) or set(doc) != {"tiers"} or not isinstance(doc["tiers"], list):
        raise TiersFileError("tiers.yaml: a top-level `tiers` list is required (and nothing else)")
    if len(doc["tiers"]) > MAX_ROWS:
        raise TiersFileError(f"tiers.yaml: at most {MAX_ROWS} tiers")
    shipped = {e.name: e for e in endpoints.load(user=False)[0]}
    out: list[dict] = []
    seen: set = set()
    for i, t in enumerate(doc["tiers"]):
        where = f"tiers.yaml tiers[{i}]"
        if not isinstance(t, dict) or set(t) - KEYS:
            raise TiersFileError(f"{where}: keys {', '.join(sorted(KEYS))} only")
        missing = [k for k in REQUIRED if t.get(k) in (None, "")]
        if missing:
            raise TiersFileError(f"{where}: {', '.join(missing)} required")
        prov = t["provider"]
        if not isinstance(prov, str) or prov not in shipped:
            raise TiersFileError(f"{where}: provider {str(prov)[:40]!r} is not a shipped endpoints.yaml name")
        models = t["models"]
        if models == "all":
            ids = ["all"]
        elif isinstance(models, list) and models and len(models) <= MAX_MODELS and all(ok_id(m) for m in models):
            ids = list(dict.fromkeys(models))
        else:
            raise TiersFileError(f"{where}: models must be `all` or a list of model ids")
        url = t["url"]
        if not isinstance(url, str) or not url.startswith("https://") or len(url) > TEXT_CHARS or any(
                c.isspace() for c in url):
            raise TiersFileError(f"{where}: url must be the provider's https page")
        read = t["read"]
        if hasattr(read, "isoformat"):          # YAML reads an unquoted date as a date
            read = read.isoformat()
        if not isinstance(read, str) or len(read) != 10 or ok_date(read) is None:
            raise TiersFileError(f"{where}: read must be the YYYY-MM-DD the page was read")
        limits = _text(t["limits"], where, "limits")
        note = _text(t.get("note"), where, "note", optional=True)
        nk = t.get("needs_key", False)
        if not isinstance(nk, bool):
            raise TiersFileError(f"{where}: needs_key must be true or false")
        for m in ids:
            if (m, prov) in seen:
                raise TiersFileError(f"{where}: {m} on {prov} listed twice")
            seen.add((m, prov))
            out.append({"source": "tiers", "model": m, "provider": prov, "endpoint": prov, "basis": "documented",
                        "limits": {"text": limits}, "facts": {"url": url, "read": read, "needs_key": nk},
                        "note": (note or "")[:NOTE_CHARS] or None})
    return out


def load() -> list[dict]:
    return rows(read_doc())
