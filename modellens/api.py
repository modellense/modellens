# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""REST API (Starlette + uvicorn).

Env:
  MODELLENS_DB          sqlite path (default modellens.db)
  MODELLENS_OUTPUT      where modified copies are written
  MODELLENS_SCAN_ROOTS  colon-separated folders the API may scan (default: cwd)
  MODELLENS_TOKEN       if set, requests need  Authorization: Bearer <token>
  MODELLENS_API_KEY     key for probing endpoints, only where `mll keys` allows it (never stored)
"""
from __future__ import annotations

import functools

import hmac
import os
import sqlite3
from pathlib import Path
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, StrictInt, ValidationError, field_validator
from starlette.applications import Starlette
from starlette.middleware import Middleware
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.concurrency import run_in_threadpool
from starlette.requests import Request
from starlette.responses import JSONResponse as _JSONResponse
from starlette.routing import Route

from . import __version__, deps
from .secrets import registered, scrub, scrub_registered


class JSONResponse(_JSONResponse):
    """v0.28.0: every core REST response is scrubbed of the registered secrets (canary token
    forms as <canary>, literals as ***) on output; the masks contain no JSON metacharacter, so the body stays valid."""

    def render(self, content) -> bytes:
        body = super().render(content)
        extras = registered()
        if not any(extras):
            return body
        return scrub_registered(body.decode("utf-8"), extras).encode("utf-8")
from .hooks import Refused, host_class
from .detectors.endpoint import HOST_PORT_PARTS, AuthHeaderError, GuardrailLevelError, url_credential_problem
from .detectors import endpoint as ep_mod
from .service_probes import SignatureFileError
from .service import Conflict, CorrectionConflict, ModelLens, NotFound, NotServed


class ScanReq(BaseModel):
    path: str


class ProbeReq(BaseModel):
    base_url: str
    model: str | None = None
    api_style: str | None = None
    api_key: str | None = None
    guardrails: bool = True
    # v0.20.0: 0-2 (400 otherwise, and for `guardrails: false` with a level > 0); a strict integer (
    # `true`, "2" and 2.0 are a 422, as the route's other type errors are)
    guardrail_level: StrictInt | None = None
    auth_header: str | None = None       # v0.21.0: Anthropic style, x-api-key or bearer (400 otherwise)
    plan_only: bool = False              # v0.23.0: the plan document, nothing sent or stored

    @field_validator("base_url")
    @classmethod
    def _no_credential(cls, v: str) -> str:
        """v0.43.3: a URL with user info, a query, a fragment or another scheme is a 422 naming the field
        and the error kind only (`validation_message`), never the value."""
        if (what := url_credential_problem(v)) is not None:
            if set(what.split(", ")) <= set(HOST_PORT_PARTS):        # v0.43.4 (B3): its own sentence
                raise ValueError("the URL's host or port is not valid")
            raise ValueError("the URL carries a credential or parameters")
        return v


class RefineReq(BaseModel):
    """Owner (2026-11-29): corrections only, local, no request (re-measuring is POST /probe). The removed fields
    (threshold, guardrail_rerun, api_key, auth_header, plan_only) are refused (422), never ignored: a plan_only
    request must not become a write."""
    model_config = ConfigDict(extra="forbid")
    corrections: dict | None = None
    unset: list[str] | None = None


class DiffReq(BaseModel):
    a: str
    b: str | None = None
    parent: bool = False


class EvalReq(BaseModel):
    suite: str = "arith-smoke"
    max_tokens: int = 512
    temperature: float = 0.0
    system: str | None = None
    limit: int | None = None
    guardrails: bool = False
    plan_only: bool = False              # v0.23.0


def _plan_only_call(fn, *args, **kwargs) -> dict:
    """v0.23.0: run a service call with `hooks.PLAN_ONLY` set inside the worker thread; it stops at its plan
    (the document) or a refusal (the 409 handler, with the document's `refused`). Never a profile, history row or job."""
    from . import hooks
    tok = hooks.PLAN_ONLY.set(True)
    try:
        fn(*args, **kwargs)
    except hooks.PlanOnly as exc:
        return exc.record
    finally:
        hooks.PLAN_ONLY.reset(tok)
    raise _Http(500, "the command did not stop at its plan (plan_only); nothing it did is a plan")


def _call(plan_only: bool, fn, *args, **kwargs):
    return functools.partial(_plan_only_call, fn, *args, **kwargs) if plan_only else functools.partial(fn, *args,
                                                                                                         **kwargs)


def validation_message(exc: ValidationError) -> str:
    """v0.40.0: a 422 names the refused field(s) and the error kind only, never an input value (an old
    client's `{"api_key": ...}` must not come back in a response or a log of it)."""
    parts = []
    for err in exc.errors(include_url=False, include_input=False, include_context=False):
        loc = ".".join(str(x) for x in err.get("loc", ())) or "(body)"
        parts.append(f"{loc}: {err.get('type', 'invalid')}")
    return "invalid request: " + "; ".join(sorted(set(parts)))


def _profile_out(p, full: bool = False):
    d = {"id": p.id, "target": p.target.model_dump(), "profile": p.summary(),
         "refinement_rounds": p.refinement_rounds, "updated_at": p.updated_at,
         "low_confidence": p.low_confidence_fields()}
    if full:
        d["fields"] = {k: v.model_dump() for k, v in p.fields.items()}
        d["evidence"] = [e.model_dump() for e in p.evidence]
    return d


def browser_refusal(origin: str | None, host: str | None, loopback: bool) -> str | None:
    """v0.69.1: why a request without a token is refused, or None. A web page open in the user's browser can post to
    this server and have it send the user's key to a URL the page names; a browser always sends `Origin` with such a
    request, so any `Origin` but this server's own is refused. On a loopback address the `Host` must be loopback too
    (a page whose DNS name was pointed at 127.0.0.1 is its own origin). Programs send no `Origin`: unchanged."""
    host = (host or "").strip().lower()
    if origin is not None:
        try:
            own = urlsplit(origin.strip()).netloc.lower()
        except ValueError:
            own = ""
        if not own or own != host:
            return "a request from another web page is refused (Origin); set MODELLENS_TOKEN to allow other clients"
    if loopback and host_class(f"http://{host}/") != "loopback":
        return "this server answers to 127.0.0.1 and localhost only (Host); set MODELLENS_TOKEN to use another name"
    return None


def create_app(lens: ModelLens | None = None, *, loopback: bool = False) -> Starlette:
    """`loopback` (v0.69.1): the server listens on a loopback address (`mll serve`'s default)."""
    lens = lens or ModelLens()
    roots = [Path(r).resolve() for r in os.environ.get("MODELLENS_SCAN_ROOTS", os.getcwd()).split(":") if r]
    from .paths import root_guard
    lens.path_guard = root_guard(roots)  # also enforced deep inside programs and expanded grids
    token = os.environ.get("MODELLENS_TOKEN")

    async def body(req: Request, model):
        try:
            data = await req.json() if await req.body() else {}
        except ValueError:
            raise _Http(422, "the request body is not valid JSON") from None
        try:
            return model.model_validate(data)
        except ValidationError as exc:
            raise _Http(422, validation_message(exc)) from None
        except ValueError:
            raise _Http(422, "the request body is not valid for this route") from None

    def check_path(ref: str) -> None:
        """Profile ids pass; anything else must be a path under MODELLENS_SCAN_ROOTS."""
        if lens.store.get(ref):
            return
        path = Path(ref).expanduser().resolve()
        if not any(path == root or root in path.parents for root in roots):
            raise _Http(403, f"path outside MODELLENS_SCAN_ROOTS: {path}")

    PATH_KEYS: set[str] = set()           # core routes check their paths directly; plugins add keys
    from . import plugins
    PATH_KEYS |= plugins.path_keys()      # merged before any check runs (v0.8.0 review #9)

    def check_param_paths(obj) -> None:
        """Every file path inside request params goes through the scan-root check."""
        if isinstance(obj, dict):
            for k, v in obj.items():
                if k in PATH_KEYS and isinstance(v, str):
                    if not plugins.path_exception(k, v, lens):
                        check_path(v)
                else:
                    check_param_paths(v)
        elif isinstance(obj, list):
            for v in obj:
                check_param_paths(v)

    async def health(req):
        return JSONResponse({"status": "ok", "version": __version__})

    async def scan(req):
        r = await body(req, ScanReq)
        path = Path(r.path).expanduser().resolve()
        if not any(path == root or root in path.parents for root in roots):
            raise _Http(403, f"path outside MODELLENS_SCAN_ROOTS: {path}")
        # roots are checked on the resolved path; the scan keeps the given path so HF cache
        # symlink names (models--org--name/snapshots/rev) survive (review M5)
        profiles = await run_in_threadpool(lens.scan, os.path.abspath(Path(r.path).expanduser()))
        return JSONResponse({"count": len(profiles), "models": [_profile_out(p) for p in profiles]})

    async def probe(req):
        r = await body(req, ProbeReq)

        def said(exc) -> str:           # v0.69.1: an endpoint's error text may repeat a key
            return ep_mod.escape_control(scrub(str(exc), [r.api_key]))
        try:
            out = await run_in_threadpool(_call(
                r.plan_only, lens.probe, r.base_url, r.model, r.api_style, r.api_key, r.guardrails, None,
                guardrail_level=r.guardrail_level, auth_header=r.auth_header))
        except (SignatureFileError, ep_mod.ProbesFileError) as exc:   # v0.44.3: a malformed shipped file; nothing sent
            raise _Http(503, ep_mod.shipped_file_text(exc))
        except (GuardrailLevelError, AuthHeaderError) as exc:   # v0.20.0: a level outside 0-2; nothing was sent
            raise _Http(400, said(exc))
        except NotServed as exc:          # v0.17.0 (review F3): recorded on the profile; the id is gone
            raise _Http(410, said(exc))
        except RuntimeError as exc:
            raise _Http(502, said(exc))
        if r.plan_only:
            return JSONResponse(out)
        p, details = out
        return JSONResponse({**_profile_out(p), "probe": details})

    async def list_models(req):
        rows = lens.store.list(req.query_params.get("family"))
        if "modify" not in lens.ext:             # contrast children without a verdict
            for r in rows:
                p = lens.store.get(r["id"])
                note = p and lens.unverified_note(p)
                if note:
                    r["warning"] = note
        return JSONResponse({"models": rows})

    async def list_providers(req):          # v0.27.0: read side only (exact names)
        return JSONResponse(lens.provider_list())

    async def get_provider(req):
        return JSONResponse(lens.provider_show(req.path_params["name"]))

    # v0.33.0: free offers, read-only (the same documents as `free list/show/status --json`); model ids
    # carry `/` and `:`, so the offer is a query, not a path parameter. No update route (it sends requests).
    def _endpoint_profiles() -> list:        # v0.54.0: the saved part of `free list`
        out = []
        for r in lens.store.list():
            if r.get("kind") == "endpoint" and (p := lens.store.get(r["id"])) is not None:
                out.append(p)
        return out

    def _free_doc(call):
        try:
            return JSONResponse(call())
        except ValueError as exc:          # FreeUsage, or an off-loopback override (fix round R1)
            raise _Http(400, str(exc)) from None

    async def free_list(req):
        from .free import views
        q = req.query_params
        return _free_doc(lambda: views.list_doc(q.get("provider"), q.get("source"),
                                                q.get("all") in ("1", "true"), profiles=_endpoint_profiles()))

    async def free_offer(req):
        from .free import views
        q = req.query_params
        if not q.get("model"):
            raise _Http(400, "model is required")
        return _free_doc(lambda: views.show_doc(q["model"], q.get("source")))

    async def free_status(req):
        from .free import views
        return _free_doc(views.status_doc)

    async def watchlist_doc(req):           # v0.37.0: the `mll watchlist --json` document; read-only
        from . import watchlist as wl
        try:
            rules, warnings = wl.load()
        except wl.WatchlistFileError as exc:
            raise _Http(503, f"watchlist rules unreadable: {exc}") from None
        cat = req.query_params.get("category")
        if cat is not None and cat not in rules["categories"]:
            raise _Http(400, f"unknown category; one of {', '.join(rules['categories'])}")
        keys = [os.environ.get("MODELLENS_API_KEY")]
        return JSONResponse(wl.build(lens, rules, warnings, cat, keys))     # v0.38.0: with the free store rows

    async def get_model(req):
        p = lens.get(req.path_params["model_id"])
        out = _profile_out(p, full=req.query_params.get("full") == "1")
        note = lens.unverified_note(p)
        if note:
            out["warning"] = note
        return JSONResponse(out)

    async def delete_model(req):
        """v0.22.0: the same service method as `mll remove` (exact ID; evals and jobs go too); `?force=true|1` keeps
        children with a removed parent; 409 for children without force or a live job; 503 on a locked catalog."""
        mid = req.path_params["model_id"]
        force = req.query_params.get("force", "") in ("true", "1")
        try:
            rec = await run_in_threadpool(functools.partial(lens.remove, mid, force=force))
        except sqlite3.OperationalError as exc:
            if "locked" in str(exc).lower():
                raise _Http(503, "database is locked")
            raise
        return JSONResponse({"deleted": mid, "history": len(rec["history"]), "evals": len(rec["evals"]),
                             "jobs": len(rec["jobs"])})

    async def history(req):
        lens.get(req.path_params["model_id"])
        return JSONResponse({"history": lens.store.history(req.path_params["model_id"])})

    async def refine(req):
        r = await body(req, RefineReq)
        try:
            p, report = await run_in_threadpool(lens.correct, req.path_params["model_id"], r.corrections, r.unset)
        except ValueError as exc:
            raise _Http(400, str(exc))
        except CorrectionConflict as exc:     # v0.44.3 (H1): its own 409 body (not the removal wording)
            raise _Http(409, str(exc))
        return JSONResponse({**_profile_out(p), "correction": report})

    async def inspect_model(req):
        try:
            rep = await run_in_threadpool(lens.inspect_profile, req.path_params["model_id"],
                                          req.query_params.get("spectral", "1") != "0")
        except ValueError as exc:
            raise _Http(400, str(exc))
        return JSONResponse(rep)

    async def diff(req):
        r = await body(req, DiffReq)
        for ref in (r.a, r.b):
            if ref:
                check_path(ref)
        try:
            res = await run_in_threadpool(lens.diff, r.a, r.b, r.parent)
        except ValueError as exc:
            raise _Http(400, str(exc))
        return JSONResponse(res)

    def check_suite(suite: str) -> None:
        from .evals import suites
        if suite in suites.builtin():
            return
        check_path(suite)

    async def evaluate(req):
        r = await body(req, EvalReq)
        check_suite(r.suite)
        try:
            run = await run_in_threadpool(_call(r.plan_only, lens.evaluate, req.path_params["model_id"], r.suite,
                                                r.max_tokens, r.temperature, r.system, r.limit, r.guardrails))
        except (ValueError, FileNotFoundError) as exc:
            raise _Http(400, str(exc))
        return JSONResponse(run)

    async def list_evals(req):
        lens.get(req.path_params["model_id"])
        return JSONResponse({"runs": lens.store.list_evals(req.path_params["model_id"])})

    async def doctor(req):
        from . import plugins
        details = await run_in_threadpool(deps.details)     # v0.19.1 (additive): starts the worker interpreter once
        return JSONResponse({"version": __version__, "dependencies": deps.report(),
                             "dependency_details": details,
                             "plugins": plugins.report(), "plugins_note": plugins.note()})

    routes = [
        Route("/health", health),
        Route("/scan", scan, methods=["POST"]),
        Route("/probe", probe, methods=["POST"]),
        Route("/models", list_models),
        Route("/models/{model_id}", get_model),            # v0.23.0: every path parameter is model_id
        Route("/models/{model_id}", delete_model, methods=["DELETE"]),      # v0.22.0 (owner: named model_id)
        Route("/models/{model_id}/history", history),
        Route("/models/{model_id}/refine", refine, methods=["POST"]),
        Route("/doctor", doctor),
        Route("/models/{model_id}/inspect", inspect_model),
        Route("/diff", diff, methods=["POST"]),
        Route("/models/{model_id}/evaluate", evaluate, methods=["POST"]),
        Route("/models/{model_id}/evals", list_evals),
        Route("/providers", list_providers),                    # v0.27.0
        Route("/providers/{name}", get_provider),
        Route("/free", free_list),                              # v0.33.0
        Route("/free/offer", free_offer),
        Route("/free/status", free_status),
        Route("/watchlist", watchlist_doc),                     # v0.37.0
    ]

    async def on_http(req, exc):
        return JSONResponse({"error": exc.detail}, status_code=exc.status)

    async def on_forbidden(req, exc):
        return JSONResponse({"error": str(exc)}, status_code=403)

    async def on_notfound(req, exc):
        return JSONResponse({"error": str(exc)}, status_code=404)

    async def on_refused(req, exc):   # v0.16.0: a plugin refused the requests before any was sent
        body = {"error": str(exc)}
        if getattr(exc, "record", None) is not None:      # v0.23.0: plan_only: the document's refusal and the plan
            body["refused"], body["plan"] = exc.record["refused"], exc.record
        return JSONResponse(body, status_code=409)

    async def on_conflict(req, exc):  # v0.22.0: a removal refused (children without force, or a live job)
        from .service import conflict_message
        body = {"error": conflict_message(exc.pid, children=exc.children, jobs=exc.jobs, how="?force=true")}
        if exc.jobs:
            body["jobs"] = exc.jobs
        else:
            body["children"] = exc.children
        return JSONResponse(body, status_code=409)

    async def auth(request, call_next):
        if token and request.url.path != "/health" and \
                not hmac.compare_digest(request.headers.get("authorization", ""), f"Bearer {token}"):
            return JSONResponse({"error": "unauthorized"}, status_code=401)
        if not token and (why := browser_refusal(request.headers.get("origin"), request.headers.get("host"), loopback)):
            return JSONResponse({"error": why}, status_code=403)
        return await call_next(request)

    class _Api:  # what plugin routes may use
        pass
    api = _Api()
    api.check_path, api.check_param_paths, api.check_suite, api.body = check_path, check_param_paths, check_suite, body
    api.Http, api.NotFound, api.run_in_threadpool, api.roots = _Http, NotFound, run_in_threadpool, roots
    routes += plugins.routes_for(lens, api, routes)   # inside the auth middleware below

    app = Starlette(routes=routes, exception_handlers={_Http: on_http, NotFound: on_notfound,
                                                                  PermissionError: on_forbidden, Refused: on_refused,
                                                                  Conflict: on_conflict},
                    middleware=[Middleware(BaseHTTPMiddleware, dispatch=auth)])

    app.state.lens = lens
    return app


class _Http(Exception):
    def __init__(self, status: int, detail: str):
        self.status, self.detail = status, detail
