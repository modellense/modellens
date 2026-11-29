# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""The workbench's modify flows (plan mll-gui 0.2.0 §3.6, §3.7; revisions B1, M1, M4, M5, M8, m1-m3, m5; owner D6).

- Modify: dry run (`mll modify … --params <canonical JSON> --json` in the run slot, its document read at exit) → a
  one-time token for exactly what was reviewed → apply (`… --apply --expect-plan-sha256 <digest> --json`). The GUI
  checks in-process only what a store read answers (the profile is still there, `updated_at` unchanged); the digest
  is recomputed by mll-modify itself in the applying process, which refuses before any job exists (B1).
- Edit search: run (`edit-search … --json`) → token with the chosen program's SHA-256 → apply (same arguments +
  `--apply --expect-chosen <sha>`; the search runs again and the budget is spent again).
- Directions: dry run with no subprocess (paths from the accessor's `directions_outputs`) → confirm.

Params are decoded exactly as mll-modify decodes them (`read_api().parse_params`), then N1 (§3.7): any key that
case-folds and strips to base_url/api_key/api_base/endpoint/url, or a `backend` naming a remote backend, anywhere in
the decoded document (depth <= 32, <= 10 000 values, else unreadable), is refused: "sends data to a remote API: use the
terminal". Any `modify --apply` on an endpoint profile is refused (m1). Secret-looking keys are refused. Declared params
are checked by the accessor's `validate`; `type: path` params by `paths.check`. Tokens follow 0.1.0: peek → check →
take → start → restore when the slot is busy."""
from __future__ import annotations

import json
import re

from . import argv as argv_mod
from . import modaccess, paths
from .flows import REMOTE_MODIFY, Refusal, Tokens
from .jobs import Busy

REMOTE_KEYS = {"base_url", "api_key", "api_base", "endpoint", "url"}
MAX_DEPTH = 32
MAX_NODES = 10_000
MAX_PARAMS = 64 * 1024
HEX64 = re.compile(r"^[0-9a-f]{64}$")
LABEL = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
MAX_LAYERS = 64
SEARCH_NOTE = ("Apply runs the same search again with --apply (the evaluation budget is spent again) and writes a "
               "child only if it accepts the same program (--expect-chosen); otherwise nothing is written.")


def canonical(doc) -> str:
    return json.dumps(doc, sort_keys=True, separators=(",", ":"), ensure_ascii=True)


def walk(doc):
    """Every (key, value) pair of `doc`, depth-first; ValueError when deeper than MAX_DEPTH or larger than MAX_NODES."""
    out, stack, nodes = [], [(doc, 0)], 0
    while stack:
        d, depth = stack.pop()
        nodes += 1
        if depth > MAX_DEPTH or nodes > MAX_NODES:
            raise ValueError("params unreadable (nested deeper than 32 or more than 10000 values)")
        if isinstance(d, dict):
            for k, v in d.items():
                out.append((k, v))
                stack.append((v, depth + 1))
        elif isinstance(d, list):
            stack.extend((v, depth + 1) for v in d)
    return out


def _fold(x) -> str:
    """Case-folded, whitespace and quote characters stripped (`"openai"` in a JSON string is still openai here)."""
    s, prev = str(x).casefold(), None
    while s != prev:
        prev, s = s, s.strip().strip("\"'`")
    return s


def remote_backends(info: dict | None) -> set:
    """Backends whose requirements name a provider (`provider API key …`): they send data and the key away."""
    out = {"openai"}
    for b, reqs in ((info or {}).get("backends") or {}).items():
        req_list = reqs.get("requires") if isinstance(reqs, dict) else reqs
        if any(str(r).lower().startswith("provider") for r in (req_list or [])):
            out.add(_fold(b))
    return out


def remote_reason(decoded: dict, remote: set) -> str | None:
    for k, v in walk(decoded):
        fk = _fold(k)
        if fk in REMOTE_KEYS:
            return f"`{str(k)[:40]}`"
        if fk == "backend" and isinstance(v, str) and _fold(v) in remote:
            return f"backend {str(v)[:40]!r}"
    return None


def secret_key(decoded: dict, spec: dict) -> str | None:
    for k, _ in walk(decoded):
        if argv_mod.SECRET_KEY.search(str(k)) or (spec.get(k) or {}).get("secret"):
            return str(k)
    return None


class ModFlows:
    def __init__(self, runner, wb, lens, tree, lock):
        self.runner, self.wb, self.lens, self.tree, self.lock = runner, wb, lens, tree, lock
        self.tokens = Tokens()

    # ---- shared
    @staticmethod
    def _only(body: dict, allowed: set) -> None:
        extra = sorted(str(k) for k in body if k not in allowed)
        if extra:
            raise Refusal(400, f"unexpected field(s): {', '.join(x[:40] for x in extra)}")

    def _ra(self):
        with self.lock:
            ra, why = modaccess.accessor(self.lens, self.tree)
        if ra is None:
            raise Refusal(409, why)
        return ra

    def _model(self, mid):
        from .reads import ID_RE
        if not isinstance(mid, str) or not ID_RE.match(mid):
            raise Refusal(400, "model_id must be 12 lowercase hex characters")
        p = self.wb.profile(mid)
        if p is None:
            raise Refusal(404, "not in this catalogue")
        return p

    def _start(self, args, path, before_done, *, tok=None, entry=None):
        try:
            job = self.runner.start(args, path, "modify", doc=True, before_done=before_done)
        except Busy as exc:
            if tok is not None:
                self.tokens.restore(tok, entry)
            raise Refusal(409, str(exc)) from None
        return {"job": job.id, "cmdline": job.cmdline}

    def _peek(self, body: dict, kind: str) -> tuple[str, dict]:
        self._only(body, {"token"})
        tok = body.get("token")
        entry = self.tokens.peek(tok)
        if entry is None or entry.get("kind") != kind:
            raise Refusal(409, "token unknown, used or expired: run the dry run again")
        return tok, entry

    def _unchanged(self, tok: str, entry: dict):
        p = self.wb.profile(entry["model_id"])
        if p is None:
            self.tokens.drop(tok)
            raise Refusal(409, "removed from this catalogue since the dry run; nothing was run")
        if p.updated_at != entry["updated_at"]:
            self.tokens.drop(tok)
            raise Refusal(409, "the model changed since the dry run; review again")
        return p

    def _take(self, tok: str):
        if self.runner.busy():
            raise Refusal(409, "a job is running (stop it or wait for it)")
        if self.tokens.take(tok) is None:
            raise Refusal(409, "token unknown, used or expired: run the dry run again")

    # ---- params (decode, N1, secrets, spec, paths)
    def decode(self, ra, modifier: str, body: dict) -> dict:
        params, text, sets = body.get("params"), body.get("params_json"), body.get("sets", [])
        if params is not None and text is not None:
            raise Refusal(400, "send params or params_json, not both")
        if params is not None and not isinstance(params, dict):
            raise Refusal(400, "params must be a JSON object")
        if text is not None and not isinstance(text, str):
            raise Refusal(400, "params_json must be text")
        if not isinstance(sets, list) or not all(isinstance(x, str) for x in sets):
            raise Refusal(400, "sets must be a list of key=value texts")
        for x in sets:
            if any(ch in x for ch in "\x00\r\n"):
                raise Refusal(400, "sets: NUL, CR and LF are not allowed")
        base = canonical(params) if params is not None else (text if text is not None else "{}")
        try:
            with self.lock:
                decoded = ra.parse_params(base, tuple(sets))
        except TypeError:
            raise Refusal(400, "params must be a JSON object") from None
        except ValueError:
            raise Refusal(400, "params: not valid JSON") from None
        except RecursionError:                                   # R3 (work review): nested too deep to read
            raise Refusal(400, "params unreadable") from None
        if not isinstance(decoded, dict):
            raise Refusal(400, "params must be a JSON object")
        return decoded

    def check_params(self, ra, modifier: str, decoded: dict, info: dict | None) -> dict:
        try:
            why = remote_reason(decoded, remote_backends(info))
        except ValueError as exc:
            raise Refusal(400, str(exc)) from None
        if why:
            raise Refusal(409, f"{why}: {REMOTE_MODIFY}")
        with self.lock:
            spec = ra.params_spec(modifier) or {}
        sk = secret_key(decoded, spec)
        if sk:
            raise Refusal(400, f"params: `{sk[:40]}` takes a secret: use the terminal")
        with self.lock:
            problems = ra.validate(modifier, decoded)
        if problems:
            raise Refusal(400, "; ".join(problems), problems=problems)
        out = dict(decoded)
        for k, s in spec.items():
            types = s.get("type") if isinstance(s.get("type"), list) else [s.get("type")]
            if "path" in types and isinstance(out.get(k), str):
                try:
                    out[k] = paths.check(out[k], folder_ok=bool(s.get("folder")), name=k)
                except paths.PathRefused as exc:
                    raise Refusal(400, str(exc)) from None
        return out

    def _modifier_info(self, ra, mid: str, modifier) -> dict:
        if not isinstance(modifier, str):
            raise Refusal(400, "modifier must be text")
        with self.lock:
            infos = ra.modifiers_for(mid)
        info = next((m for m in infos if m.get("name") == modifier), None)
        if info is None:
            raise Refusal(409, f"{str(modifier)[:40]} does not apply to this model")
        return info

    # ---- modify: dry run → apply
    def dry_run(self, body: dict) -> dict:
        self._only(body, {"model_id", "modifier", "params", "params_json", "sets"})
        ra = self._ra()
        p = self._model(body.get("model_id"))
        mid, modifier = p.id, body.get("modifier")
        info = self._modifier_info(ra, mid, modifier)
        params = self.check_params(ra, modifier, self.decode(ra, modifier, body), info)
        canon = canonical(params)
        if len(canon.encode()) > MAX_PARAMS:
            raise Refusal(400, "params larger than 64 KiB: put the program in a file and use program_path")
        updated_at, endpoint = p.updated_at, p.target.kind == "endpoint"

        def done(job):
            doc = job.result
            if job.returncode != 0 or not isinstance(doc, dict):
                job.extra["error"] = job.failure(job.end_text("the dry run") + "; no token")
                return
            if doc.get("dry_run") is not True or not HEX64.match(str(doc.get("plan_sha256") or "")):
                job.extra["error"] = "the dry run's document has no plan digest; no token"
                return
            if doc.get("model_id") != mid or doc.get("modifier") != modifier:
                job.extra["error"] = "the dry run's document names another model or modifier; no token"
                return
            if endpoint:
                job.extra["apply_refused"] = f"`modify --apply` on an endpoint profile {REMOTE_MODIFY}"
                return
            if self.wb.updated_at(mid) != updated_at:
                job.extra["error"] = "the model changed during the dry run; no token: run it again"
                return
            job.extra["token"] = self.tokens.issue({"kind": "modify", "model_id": mid, "modifier": modifier,
                                                    "params": params, "updated_at": updated_at,
                                                    "plan_sha256": doc["plan_sha256"], "info": info})
        args = ["modify", f"--params={canon}", "--json", "--", mid, modifier]
        return self._start(args, ["modify"], done)

    def apply(self, body: dict) -> dict:
        tok, entry = self._peek(body, "modify")
        ra = self._ra()
        p = self._unchanged(tok, entry)
        if p.target.kind == "endpoint":
            self.tokens.drop(tok)
            raise Refusal(409, f"`modify --apply` on an endpoint profile {REMOTE_MODIFY}")
        try:
            params = self.check_params(ra, entry["modifier"], entry["params"], entry.get("info"))
        except Refusal:
            self.tokens.drop(tok)
            raise
        self._take(tok)
        mid = entry["model_id"]

        def done(job):
            doc = job.result
            if job.returncode != 0 or not isinstance(doc, dict):
                job.extra["error"] = job.failure(job.end_text("apply"))
                return
            kids = doc.get("child_model_ids") if isinstance(doc.get("child_model_ids"), list) else []
            if kids:
                job.extra["child_model_id"] = kids[0]
            job.extra["status"] = doc.get("status")
        args = ["modify", f"--params={canonical(params)}", "--json", "--apply",
                f"--expect-plan-sha256={entry['plan_sha256']}", "--", mid, entry["modifier"]]
        return self._start(args, ["modify"], done, tok=tok, entry=entry)

    # ---- edit search: run → apply
    def _search_opts(self, body: dict) -> list[str]:
        out = []
        suite = body.get("suite")
        if suite not in (None, ""):
            if not isinstance(suite, str) or any(ch in suite for ch in "\x00\r\n") or len(suite) > argv_mod.MAX_VALUE:
                raise Refusal(400, "suite: text without NUL/CR/LF")
            if suite.startswith(("/", "~", ".")):
                try:
                    suite = paths.check(suite, max_bytes=paths.FILE_MAX, name="suite")
                except paths.PathRefused as exc:
                    raise Refusal(400, str(exc)) from None
            out.append(f"--suite={suite}")
        for name, opt, cast, lo, hi in (("budget", "--budget", int, 2, 10000), ("margin", "--margin", float, 0, 1),
                                        ("dev_share", "--dev-share", float, 0.01, 0.99)):
            v = body.get(name)
            if v is None or v == "":
                continue
            if isinstance(v, bool) or not isinstance(v, (int, float)) or (cast is int and not float(v).is_integer()) \
                    or not lo <= v <= hi:
                raise Refusal(400, f"{name}: a number {lo}..{hi}")
            out.append(f"{opt}={cast(v)}")
        return out

    def search_run(self, body: dict) -> dict:
        self._only(body, {"model_id", "candidates", "suite", "budget", "margin", "dev_share"})
        self._ra()
        p = self._model(body.get("model_id"))
        if p.target.kind != "file":
            raise Refusal(409, "edit search needs local weights (a file model)")
        try:
            cand = paths.check(body.get("candidates"), max_bytes=paths.FILE_MAX, name="candidates")
        except paths.PathRefused as exc:
            raise Refusal(400, str(exc)) from None
        opts = self._search_opts(body)
        mid, updated_at = p.id, p.updated_at

        def done(job):
            doc = job.result
            if job.returncode != 0 or not isinstance(doc, dict):
                job.extra["error"] = job.failure(job.end_text("the search"))
                return
            if doc.get("model_id") != mid:
                job.extra["error"] = "the report names another model; no token"
                return
            if doc.get("accepted") is not True or not HEX64.match(str(doc.get("chosen_sha256") or "")):
                job.extra["note"] = "no program was accepted: nothing to apply"
                return
            job.extra["apply_note"] = SEARCH_NOTE
            job.extra["token"] = self.tokens.issue({"kind": "search", "model_id": mid, "candidates": cand,
                                                    "opts": opts, "updated_at": updated_at,
                                                    "chosen_sha256": doc["chosen_sha256"]})
        return self._start(["edit-search", *opts, "--json", "--", mid, cand], ["edit-search"], done)

    def search_apply(self, body: dict) -> dict:
        tok, entry = self._peek(body, "search")
        self._ra()
        self._unchanged(tok, entry)
        try:
            cand = paths.check(entry["candidates"], max_bytes=paths.FILE_MAX, name="candidates")
        except paths.PathRefused as exc:
            self.tokens.drop(tok)
            raise Refusal(409, f"{exc}; review again") from None
        self._take(tok)

        def done(job):
            doc = job.result
            if job.returncode != 0 or not isinstance(doc, dict):
                job.extra["error"] = job.failure(job.end_text("apply"))
                return
            ap = doc.get("apply") if isinstance(doc.get("apply"), dict) else {}
            kids = ap.get("child_model_ids") if isinstance(ap.get("child_model_ids"), list) else []
            if kids:
                job.extra["child_model_id"] = kids[0]
        args = ["edit-search", *entry["opts"], "--json", "--apply", f"--expect-chosen={entry['chosen_sha256']}", "--",
                entry["model_id"], cand]
        return self._start(args, ["edit-search"], done, tok=tok, entry=entry)

    # ---- directions: dry run (no subprocess) → confirm
    def directions_dry_run(self, body: dict) -> dict:
        self._only(body, {"model_id", "positive", "negative", "layers", "position", "label"})
        ra = self._ra()
        p = self._model(body.get("model_id"))
        if p.target.kind != "file":
            raise Refusal(409, "directions need local weights (a file model)")
        try:
            pos = paths.check(body.get("positive"), max_bytes=paths.FILE_MAX, name="positive")
            neg = paths.check(body.get("negative"), max_bytes=paths.FILE_MAX, name="negative")
        except paths.PathRefused as exc:
            raise Refusal(400, str(exc)) from None
        layers = body.get("layers")
        if not isinstance(layers, list) or not 1 <= len(layers) <= MAX_LAYERS or \
                not all(isinstance(x, int) and not isinstance(x, bool) and 0 <= x <= 10000 for x in layers):
            raise Refusal(400, f"layers: a list of 1..{MAX_LAYERS} integers")
        position = body.get("position") or "last"
        if position not in ("last", "mean"):
            raise Refusal(400, "position: last or mean")
        label = body.get("label") or None
        if label is not None and not (isinstance(label, str) and LABEL.match(label)):
            raise Refusal(400, "label: letters, digits, '_' and '-' (1-64 characters)")
        try:
            with self.lock:
                outputs = ra.directions_outputs(p.id, label, list(layers), position)
        except ValueError as exc:
            raise Refusal(400, str(exc)) from None
        entry = {"kind": "directions", "model_id": p.id, "positive": pos, "negative": neg, "layers": list(layers),
                 "position": position, "label": label, "updated_at": p.updated_at}
        tok = self.tokens.issue(entry)
        return {"token": tok, "outputs": outputs, "cmdline": argv_mod.cmdline(self._dir_args(entry)),
                "note": "nothing has run yet; Confirm runs it once (writes the files above and attaches "
                        "analysis.directions to this model)"}

    @staticmethod
    def _dir_args(e: dict) -> list[str]:
        a = ["directions", f"--positive={e['positive']}", f"--negative={e['negative']}",
             f"--layers={','.join(str(x) for x in e['layers'])}", f"--position={e['position']}"]
        if e["label"]:
            a.append(f"--label={e['label']}")
        return [*a, "--json", "--", e["model_id"]]

    def directions_confirm(self, body: dict) -> dict:
        tok, entry = self._peek(body, "directions")
        self._ra()
        self._unchanged(tok, entry)
        try:
            for k in ("positive", "negative"):
                paths.check(entry[k], max_bytes=paths.FILE_MAX, name=k)
        except paths.PathRefused as exc:
            self.tokens.drop(tok)
            raise Refusal(409, f"{exc}; review again") from None
        self._take(tok)

        def done(job):
            if job.returncode != 0 or not isinstance(job.result, dict):
                job.extra["error"] = job.failure(job.end_text("directions"))
        return self._start(self._dir_args(entry), ["directions"], done, tok=tok, entry=entry)
