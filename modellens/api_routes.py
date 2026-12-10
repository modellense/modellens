# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""API routes (v0.59.0): which of the OpenAI-style API routes besides chat a host serves.

`mll probe` (OpenAI style, with a key, at `--intensity >= 2`) sends one request per route of `service_probes.yaml`'s
`api_routes:` section, after a control request to a path no API has (` TROL_PATH`). A `POST` route gets the empty
JSON object `{}` as its whole body (no model, no input: nothing can be generated or billed); a `GET` route a plain GET.
A `WEBSOCKET` route (`/realtime`, `/live`) gets the RFC 6455 opening handshake only (`wshandshake`: status line and
headers read, the socket closed at once, never a frame), after a handshake control to the same unknown path, so a
WebSocket row is compared with a handshake and never with the POST control. No retry, no redirect followed, not
timed, replies never kept for the service probes. The key goes only where the chat requests go: the request base's
own origin, under its path (every URL is checked with `prepared_under_base`), never in a URL.

A reply is classified by its status only, never by vendor (`classify`, pure, never raises): a 404/410 is `not found`; a
4xx that says the request was unusable (400, 405, 415, 422, 426, ...) or any 2xx is `present`, unless its control got
the same status, which makes the row `inconclusive` (the host answers unknown paths that way). A handshake is
`present` only on a 101 with a valid `Sec-WebSocket-Accept` (`websocket: accepted`); a 401/403 is `auth required`
(the route exists, the key is not enough), a 404/410 `not found`, any other status `inconclusive`. Stored as
`deployment.api_routes` (source `measure:api_routes`): kept until a later probe that sent the stage replaces it. A
handshake row keeps only the `Server` header and the subprotocol offered back (scrubbed, escaped, cut), never a key
or a query string. What a vendor answers to a handshake without a model is not verified against real hosts.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlsplit, urlunsplit

from .schemas import Evidence

FIELD = "deployment.api_routes"
SOURCE = "measure:api_routes"
STAGE = "api routes"
CONFIDENCE = 0.8
MIN_INTENSITY = 2
ID_RE = re.compile(r"^[a-z0-9_]{1,40}$")
PATH_RE = re.compile(r"^/[A-Za-z0-9/_.-]{1,79}$")
LABEL_RE = re.compile(r"^[A-Za-z0-9 ()/.-]{1,40}$")
WEBSOCKET = "WEBSOCKET"            # = endpoint.WEBSOCKET: the opening handshake (wshandshake)
METHODS = ("POST", "GET", WEBSOCKET)
ENTRY_KEYS = {"id", "path", "method", "label"}
MAX_ROUTES = 24
CONTROL_ID = "control"
CONTROL_PATH = "/mll-route-probe-not-found"
WS_CONTROL_ID = "control_ws"                # the handshake control: same unknown path, sent before the first WS route
KEPT_CUT = 60                               # Server / subprotocol characters kept
BODY: dict = {}                     # the whole body of every POST route: nothing to generate from
CLASSES = ("present", "not found", "inconclusive", "auth required", "rate limited", "redirect", "error", "no reply")
ABSENT = (404, 410)


class ApiRouteError(ValueError):
    """An `api_routes` entry does not validate; the message names it."""


@dataclass(frozen=True)
class ApiRoute:
    id: str
    path: str
    method: str
    label: str


@dataclass(frozen=True)
class Planned:
    id: str
    method: str
    path: str               # as sent: the request base's path + the route's path
    url: str
    label: str


# ---------------------------------------------------------------- validation

def check_entry(d: Any, where: str) -> ApiRoute:
    if not isinstance(d, dict) or set(d) - ENTRY_KEYS or not {"id", "path", "method", "label"} <= set(d):
        raise ApiRouteError(f"{where}: an entry holds id, path, method and label")
    rid, path, method, label = d.get("id"), d.get("path"), d.get("method"), d.get("label")
    if not isinstance(rid, str) or not ID_RE.fullmatch(rid) or rid in (CONTROL_ID, WS_CONTROL_ID):
        raise ApiRouteError(f"{where}: id must be 1-40 of a-z, 0-9, _ (not {CONTROL_ID} or {WS_CONTROL_ID})")
    if not isinstance(path, str) or not PATH_RE.fullmatch(path):
        raise ApiRouteError(f"{where} ({rid}): path must start with /, be at most 80 characters of A-Z a-z 0-9 / _ . -")
    segs = path.split("/")[1:]
    if "//" in path or any(s in ("", ".", "..") for s in segs):
        raise ApiRouteError(f"{where} ({rid}): path has an empty, . or .. segment")
    if segs[0] == "models" or path in ("/chat/completions", "/messages", "/completions", CONTROL_PATH):
        raise ApiRouteError(f"{where} ({rid}): {path} is measured by another stage")
    if method not in METHODS:
        raise ApiRouteError(f"{where} ({rid}): method must be POST, GET or WEBSOCKET")
    if not isinstance(label, str) or not LABEL_RE.fullmatch(label):
        raise ApiRouteError(f"{where} ({rid}): label must be 1-40 of letters, digits, spaces and ( ) / . -")
    return ApiRoute(rid, path, method, label)


def validate(raw: Any, where: str = "api_routes") -> list[ApiRoute]:
    if raw is None:
        return []
    if not isinstance(raw, list):
        raise ApiRouteError(f"{where}: must be a list")
    out = [check_entry(d, f"{where}[{i}]") for i, d in enumerate(raw)]
    if len({r.id for r in out}) != len(out):
        raise ApiRouteError(f"{where}: duplicate ids")
    if len({(r.method, r.path) for r in out}) != len(out):
        raise ApiRouteError(f"{where}: duplicate paths")
    if len(out) > MAX_ROUTES:
        raise ApiRouteError(f"{where}: at most {MAX_ROUTES} routes")
    return out


# ---------------------------------------------------------------- which routes are sent

def applies(style: str, intensity: int, keyed: bool) -> bool:
    """OpenAI style only (the routes are OpenAI's), with a key, at --intensity >= 2."""
    return style == "openai" and keyed and intensity >= MIN_INTENSITY


def plan(routes, base_url: str, style: str, intensity: int, keyed: bool) -> list[Planned]:
    """The control request first, then each route, relative to the request base and checked under it (a URL that
    would leave the base is never sent and never counted). [] when the stage does not apply."""
    if not routes or not applies(style, intensity, keyed):
        return []
    from .detectors.endpoint import prepared_under_base, request_base
    try:
        u = urlsplit(request_base(base_url, style))
        netloc = u.netloc.rpartition("@")[2]
    except ValueError:
        return []
    base_path = u.path.rstrip("/")
    base = urlunsplit((u.scheme, netloc, base_path, "", ""))
    out = []
    seq: list[ApiRoute] = [ApiRoute(CONTROL_ID, CONTROL_PATH, "POST", "control")]
    for r in routes:
        if r.method == WEBSOCKET and not any(x.id == WS_CONTROL_ID for x in seq):
            seq.append(ApiRoute(WS_CONTROL_ID, CONTROL_PATH, WEBSOCKET, "control (handshake)"))
        seq.append(r)
    for r in seq:
        url = urlunsplit((u.scheme, netloc, base_path + r.path, "", ""))
        if not prepared_under_base(base, url):
            continue
        out.append(Planned(r.id, r.method, base_path + r.path, url, r.label))
    return out if any(p.id not in (CONTROL_ID, WS_CONTROL_ID) for p in out) else []


def count(routes, base_url: str, style: str, intensity: int, keyed: bool) -> int:
    return len(plan(routes, base_url, style, intensity, keyed))


# ---------------------------------------------------------------- classification

def _int(v: Any) -> bool:
    return isinstance(v, int) and not isinstance(v, bool)


def classify_ws(status: Any, accept: Any = None, control: Any = None, control_accept: Any = None) -> str:
    """One handshake's class (pure; never raises): 101 + a valid accept = present (unless the handshake control was
    accepted too), 401/403 = auth required, 404/410 = not found, 3xx redirect, 429 rate limited, 5xx error, anything
    else (an invalid or missing accept included) inconclusive."""
    if not _int(status):
        return "no reply"
    if status == 101:
        if accept != "valid":
            return "inconclusive"
        return "inconclusive" if control == 101 and control_accept == "valid" else "present"
    if 300 <= status < 400:
        return "redirect"
    if status == 429:
        return "rate limited"
    if status >= 500:
        return "error"
    if status in ABSENT:
        return "not found"
    if status in (401, 403):
        return "inconclusive" if control == status else "auth required"     # an auth wall on every path says nothing
    return "inconclusive"


def ws_kept(headers: Any, accept: Any, key: str | None = None) -> dict:
    """What a handshake row keeps: the accept verdict, the Server header and the subprotocol offered back (scrubbed,
    escaped, cut; never a key, a cookie or a URL)."""
    from . import secrets
    from .detectors.endpoint import escape_control
    out: dict[str, Any] = {}
    if accept in ("valid", "invalid", "missing"):
        out["accept"] = accept
    h = {str(k).lower(): v for k, v in (headers or {}).items()} if isinstance(headers, dict) else {}
    for name, field in (("server", "server"), ("sec-websocket-protocol", "subprotocol")):    # review M1
        v = h.get(name)
        if isinstance(v, str) and v.strip():
            c = escape_control(secrets.scrub(v.strip(), [key] if key else ()))[:KEPT_CUT]
            if c and "://" not in c and "?" not in c:
                out[field] = c
    return out


def classify(status: Any, control: Any = None) -> str:
    """One route's class from its status and the control path's (pure; never raises)."""
    if not isinstance(status, int) or isinstance(status, bool):
        return "no reply"
    if 300 <= status < 400:
        return "redirect"
    if status == 429:
        return "rate limited"
    if status >= 500:
        return "error"
    if status in ABSENT:
        return "not found"
    if status in (401, 403):            # review m3: an auth wall on every path says nothing (as classify_ws)
        return "inconclusive" if _int(control) and control == status else "auth required"
    if isinstance(control, int) and not isinstance(control, bool) and control == status:
        return "inconclusive"
    if 200 <= status < 500:
        return "present"
    return "error"


# ---------------------------------------------------------------- the stage

def run(client: Any, planned: list[Planned]) -> tuple[list[dict], dict]:
    """Send the control request, then each route (one request each). A 429 ends the stage (the rest is not sent).
    Returns the rows (control excluded) and the stage details."""
    from . import hooks
    rows: list[dict] = []
    control: Any = None
    ws_control: Any = None
    ws_control_accept: Any = None
    sent, notes = 0, []
    from .detectors.endpoint import RequestBudget
    for i, pl in enumerate(planned):
        headers: Any = None
        data: Any = None
        try:
            status, headers, data = client.route_request(pl.method, pl.path, pl.url,
                                                         BODY if pl.method == "POST" else None)
        except (hooks.PlanOnlyBreach, hooks.LocalOnlyBreach):
            raise
        except RequestBudget:               # review m5: nothing was sent; the stage ends here
            notes.append(f"request budget spent; {len(planned) - i} request(s) not sent")
            break
        except Exception:  # noqa: BLE001 — one failed request never ends the stage
            sent += 1
            status = None
        else:
            sent += 1
        accept = data.get("accept") if pl.method == WEBSOCKET and isinstance(data, dict) else None
        if pl.id in (CONTROL_ID, WS_CONTROL_ID):
            if pl.id == CONTROL_ID:
                control = status
            else:
                ws_control, ws_control_accept = status, accept
            if status == 429:
                left = len(planned) - i - 1
                notes.append(f"stopped at HTTP 429 on the {pl.label} request; {left} request(s) not sent")
                break
            continue
        if pl.method == WEBSOCKET:
            cls = classify_ws(status, accept, ws_control, ws_control_accept)
        else:
            cls = classify(status, control)
        row = {"route": pl.id, "label": pl.label, "method": pl.method, "path": pl.path, "status": status,
               "class": cls}
        if pl.method == WEBSOCKET and status is not None:
            if kept := ws_kept(headers, accept, getattr(client, "api_key", None)):
                row["websocket"] = kept
        rows.append(row)
        if cls == "rate limited":
            left = len(planned) - i - 1
            if left:
                notes.append(f"stopped at HTTP 429 on {pl.method} {pl.path}; {left} route(s) not sent")
            break
    if isinstance(control, int) and control not in ABSENT and control != 429:
        notes.append(f"an unknown path answered HTTP {control}; routes answering alike are inconclusive")
    if ws_control == 101 and ws_control_accept == "valid":
        notes.append("an unknown path accepted the WebSocket handshake; handshake rows are inconclusive")
    det = {"sent": sent, "control": control, "notes": notes}
    if any(p.id == WS_CONTROL_ID for p in planned):
        det["control_ws"] = ws_control
    return rows, det


def summary(rows: list[dict]) -> str:
    """`present: Responses, Embeddings; not found: Decisions` (classes in CLASSES order)."""
    by: dict[str, list[str]] = {}
    for r in rows:
        if isinstance(r, dict):
            by.setdefault(str(r.get("class")), []).append(str(r.get("label") or r.get("route")))
    return "; ".join(f"{c}: {', '.join(by[c])}" for c in (*CLASSES, *sorted(set(by) - set(CLASSES))) if c in by)


def evidence(rows: list[dict], details: dict) -> list[Evidence]:
    if not rows:
        return []
    note = "; ".join([summary(rows), *details.get("notes", [])])
    return [Evidence(field=FIELD, value=rows, confidence=CONFIDENCE, source=SOURCE, note=note[:1000])]


def line(value: Any) -> list[str]:
    """`show`'s block, or [] for a profile without the field: one line per class, routes in file order."""
    from .detectors.endpoint import escape_control as esc
    if not isinstance(value, list) or not value:
        return []
    out = ["  api routes:"]
    by: dict[str, list[str]] = {}
    for r in value:
        if not isinstance(r, dict):
            continue
        st = r.get("status")
        name = f"{r.get('label') or r.get('route')} ({r.get('method')} {r.get('path')}"
        name += f", HTTP {st}" if isinstance(st, int) else ""
        ws = r.get("websocket") if isinstance(r.get("websocket"), dict) else {}
        if ws.get("subprotocol"):
            name += f", subprotocol {ws['subprotocol']}"
        if ws.get("server"):
            name += f", server {ws['server']}"
        name += ")"
        by.setdefault(str(r.get("class")), []).append(name)
    for c in (*CLASSES, *sorted(set(by) - set(CLASSES))):
        if c in by:
            out.append(esc(f"    {c}: {', '.join(by[c])}"))
    return out
