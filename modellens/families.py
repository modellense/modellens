# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""v0.48.0 (review R1-R3): the API families beyond OpenAI Chat Completions and Anthropic
Messages: OpenAI Responses (`responses`), Gemini `generateContent` (`gemini`), Ollama `/api/chat` (`ollama`), TGI
`/generate` (`tgi`) and the llama.cpp server's `/completion` (`llamacpp`).

One table per family: request path and body, the want-text thinking switch, the reply parser, usage, the prompt count,
the served id, the listing and the not-found rule. Pure (no request, no file, no import of the rest of mll) and never
raises on a reply: a reply of another shape gives empty text and no usage, never a wrong value. `openai` and `anthropic`
are not in this table: their code paths in `detectors/endpoint.py` are unchanged (goldens pin their bodies).

Shapes follow each API's public documentation as of 2026-12 (stubs in `scripts/test_server.py` follow the same); text
only (no media, tools, streaming, `n`, seed or logprobs).
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any
from urllib.parse import quote

# D1: the one table of style names (endpoints.yaml, the CLI's --style, schemas, REST read it)
STYLES = ("openai", "anthropic", "responses", "gemini", "ollama", "tgi", "llamacpp")
CORE_STYLES = ("openai", "anthropic")
NO_AUTH = "none"                       # = endpoint.NO_AUTH (no key sent)
STOP = ["\nUser:"]                     # D3: the transcript's stop list
GEMINI_PAGE = 1000                     # F2: `pageSize` of a Gemini listing page
MAX_LISTED = 1000                      # = endpoint.MAX_MODELS (a test pins them equal)
WEIGHT_SUFFIXES = (".gguf", ".bin", ".safetensors", ".pt", ".pth", ".ggml")
_GEMINI_ID = re.compile(r"[A-Za-z0-9._-]{1,128}")
_DRIVE = re.compile(r"[A-Za-z]:[\\/]")
GEMINI_BLOCKED = ("SAFETY", "PROHIBITED_CONTENT", "BLOCKLIST", "SPII", "RECITATION", "IMAGE_SAFETY")


class FamilyRefused(ValueError):
    """D8: an option this API family does not take (fingerprints, packs, route preferences, media, canaries), or a
    model id it cannot put in its request path; a usage error (exit 2), raised before any plan or request."""


def get(style: str | None) -> "Family | None":
    """The family of `style`, or None for openai, anthropic and anything unknown."""
    return FAMILIES.get(style) if isinstance(style, str) else None


def is_family(style: str | None) -> bool:
    return get(style) is not None


def refuse(style: str, what: str) -> FamilyRefused:
    return FamilyRefused(f"{what} is not available for --style {style} (OpenAI or Anthropic style only); nothing was sent")


def _count(x: Any) -> int | None:
    return x if isinstance(x, int) and not isinstance(x, bool) and x >= 0 else None


def _d(x: Any) -> dict:
    return x if isinstance(x, dict) else {}


def _l(x: Any) -> list:
    return x if isinstance(x, list) else []


def _s(x: Any) -> str | None:
    return x if isinstance(x, str) and x else None


def path_reduced(v: Any, *, repo_ids: bool = False) -> str | None:
    """R2 (review M2c): a served id that looks like a local path cut to its last component (as exporters cut local
    paths): a leading `/`, `~` or `./`, any `\\`, a drive letter, or a weights suffix; `repo_ids` False also treats more
    than one `/` as a path (an HF repo id `org/name` has one). Anything not a non-empty string is None."""
    if not isinstance(v, str) or not v:
        return None
    s = v.strip()
    looks = (s.startswith(("/", "~", "./", "../")) or "\\" in s or _DRIVE.match(s) is not None
             or s.lower().endswith(WEIGHT_SUFFIXES) or (not repo_ids and s.count("/") > 1))
    if not looks:
        return s or None
    last = re.split(r"[\\/]", s.rstrip("/\\"))[-1]
    return last or None


def transcript(system: str | None, messages: list[dict]) -> str:
    """D3: the neutral transcript a raw-completion API gets (no chat template, no extra request)."""
    parts = [f"System: {system}"] if system else []
    for m in messages:
        role = "Assistant" if m.get("role") == "assistant" else "User"
        parts.append(f"{role}: {m.get('content')}")
    return "\n\n".join(parts) + "\n\nAssistant:"


def strip_think(text: str) -> str:
    """m4: `<think>…</think>` blocks removed from a reply's content (older Ollama, thinking models without `think`); an
    unclosed block is thinking to the end. Linear (str.find), no regex over the reply."""
    if "<think>" not in text:
        return text
    out, i = [], 0
    while True:
        j = text.find("<think>", i)
        if j == -1:
            out.append(text[i:])
            break
        out.append(text[i:j])
        k = text.find("</think>", j + 7)
        if k == -1:
            break
        i = k + 8
    return "".join(out).strip()


@dataclass
class Parsed:
    text: str = ""
    model: str | None = None
    finish: str | None = None          # normalised: "max_tokens" at the limit, "refusal", "content_filter", else raw
    prompt_tokens: int | None = None
    blocked_by: str | None = None      # why a moderation layer stopped it (finish_reason/blockReason), else None


class Family:
    name = ""
    thinks = False             # a want-text thinking switch (D6): retries and THINKING_HEADROOM in plans
    min_output = 1             # R2: the smallest output cap the API takes
    header = "bearer"          # the default credential header: "bearer", "x-goog-api-key" or "none" (R3)
    root = False               # F3: the server root is the base (a trailing /api or /v1 is dropped)
    single = False             # D7: one model per server; the served id comes from its info route
    exact_count = False        # D9: the prompt count is exact (tokenizer stage, token_fingerprint)
    completion = False         # D3: a raw-completion API (plain transcript)
    shared_listing = False     # m8: the listing lives under /models (a sweep may share it)
    switch_words: tuple = ()   # m6: a 400 naming one of these refused the thinking switch
    listing_path = "/models"
    openai_listing = False     # the listing is OpenAI's `GET /models` (`data[].id`), read by the core's own code
    max_pages = 1              # listing pages at most (R1h: Gemini's page cap)
    show_note: str | None = None
    model_in_path = False      # v0.48.1 (backlog 199): the model id goes in the chat path (never a placeholder)

    # ---- requests
    def chat_path(self, model: str | None) -> str:
        raise NotImplementedError

    def is_chat_path(self, path: str) -> bool:
        return path == self.chat_path(None)

    def check_model(self, model: str | None) -> str | None:
        return model

    def canonical_model(self, model: str | None) -> str | None:
        return model

    def body(self, model: str | None, system: str | None, messages: list[dict], max_tokens: int,
             temperature: float | None) -> dict:
        raise NotImplementedError

    def with_thinking(self, body: dict, mode: str | None, headroom: int) -> dict:
        return body

    def temperature_of(self, body: dict) -> Any:
        return body.get("temperature")

    def without_temperature(self, body: dict) -> dict:
        return {k: v for k, v in body.items() if k != "temperature"}

    def max_tokens_of(self, body: dict) -> Any:
        return None

    def headers(self, key: str | None) -> dict:
        h = {"content-type": "application/json"}
        if key:
            h["authorization"] = f"Bearer {key}"
        return h

    # ---- replies (never raise)
    def parse(self, data: Any) -> Parsed:
        try:
            return self._parse(_d(data))
        except Exception:  # noqa: BLE001 — a shape this table does not know is no answer, never a crash
            return Parsed()

    def _parse(self, d: dict) -> Parsed:
        return Parsed()

    def usage(self, data: Any, headers: dict | None = None) -> dict:
        try:
            u = self._usage(_d(data), {str(k).lower(): v for k, v in _d(headers).items()})
        except Exception:  # noqa: BLE001
            u = {}
        return {k: _count(u.get(k)) for k in ("input_tokens", "output_tokens", "cache_read_tokens", "cache_write_tokens")}

    def _usage(self, d: dict, headers: dict) -> dict:
        return {}

    def prompt_count(self, data: Any) -> int | None:
        return self.usage(data)["input_tokens"] if self.exact_count else None

    def output_tokens(self, data: Any) -> int | None:
        return self.usage(data)["output_tokens"]

    def served(self, data: Any) -> str | None:
        try:
            return _s(_d(data).get("model"))
        except Exception:  # noqa: BLE001
            return None

    def blocked(self, data: Any) -> bool:
        p = self.parse(data)
        return p.blocked_by is not None or p.finish == "content_filter"

    def not_found(self, status: int, data: Any, model: str | None) -> bool | None:
        """True/False decided here; None = the generic rule (`endpoint.model_not_found`, OpenAI's codes)."""
        return None

    # ---- listing
    def listing_request(self, token: str | None) -> str:
        return self.listing_path

    def listing_page(self, data: Any) -> tuple[list[str] | None, str | None]:
        """(ids, next page token); ids None = not a listing of this family."""
        return None, None


class Responses(Family):
    """F2: OpenAI Responses (`POST {base}/responses`); D4 `store: false` on every request; R2 output cap >= 16."""
    name = "responses"
    thinks = True
    min_output = 16
    exact_count = True
    shared_listing = True
    openai_listing = True
    switch_words = ("reasoning", "effort")

    def chat_path(self, model):
        return "/responses"

    def body(self, model, system, messages, max_tokens, temperature):
        b: dict[str, Any] = {"model": model, "input": [{"role": m["role"], "content": m["content"]} for m in messages]}
        if system:
            b["instructions"] = system
        b["max_output_tokens"] = max(int(max_tokens), self.min_output)
        if temperature is not None:
            b["temperature"] = temperature
        b["store"] = False
        return b

    def with_thinking(self, body, mode, headroom):
        if mode == "disabled":
            return {**body, "reasoning": {"effort": "minimal"}}
        if mode == "budget":
            return {**body, "max_output_tokens": body["max_output_tokens"] + headroom, "reasoning": {"effort": "low"}}
        return body

    def max_tokens_of(self, body):
        return body.get("max_output_tokens")

    def _parse(self, d):
        text, refusal = [], False
        for item in _l(d.get("output")):
            if not isinstance(item, dict) or item.get("type") != "message":
                continue
            for part in _l(item.get("content")):
                if not isinstance(part, dict):
                    continue
                if part.get("type") == "output_text" and isinstance(part.get("text"), str):
                    text.append(part["text"])
                elif part.get("type") == "refusal":
                    refusal = True
        why = _d(d.get("incomplete_details")).get("reason")
        status = d.get("status") if isinstance(d.get("status"), str) else None
        if why == "content_filter":
            finish = "content_filter"
        elif refusal and not "".join(text).strip():
            finish = "refusal"
        elif why == "max_output_tokens":
            finish = "max_tokens"
        else:
            finish = status
        return Parsed("".join(text), _s(d.get("model")), finish, _count(_d(d.get("usage")).get("input_tokens")))

    def _usage(self, d, headers):
        u = _d(d.get("usage"))
        return {"input_tokens": u.get("input_tokens"), "output_tokens": u.get("output_tokens"),
                "cache_read_tokens": _d(u.get("input_tokens_details")).get("cached_tokens")}


class Gemini(Family):
    """F2: Gemini `POST {base}/models/{model}:generateContent`; D5 key only in `x-goog-api-key`, the model id checked
    before it goes in the path (`tunedModels/…` is out of scope)."""
    name = "gemini"
    thinks = True
    exact_count = True
    header = "x-goog-api-key"
    shared_listing = True
    model_in_path = True
    max_pages = 1 + MAX_LISTED // GEMINI_PAGE
    switch_words = ("thinking",)
    show_note = ("gemini style: probes ask for temperature 0 (Gemini 3 recommends 1.0 and may loop at 0; a known "
                 "limit)")

    def check_model(self, model):
        if model is None:
            return None
        m = model[len("models/"):] if isinstance(model, str) and model.startswith("models/") else model
        if not isinstance(m, str) or not _GEMINI_ID.fullmatch(m) or set(m) == {"."}:
            raise FamilyRefused("--style gemini: the model id must be 1-128 of A-Z a-z 0-9 . _ - (an optional leading "
                                "models/ is dropped; tunedModels/ ids are not supported); nothing was sent")
        return m

    def canonical_model(self, model):
        return model[len("models/"):] if isinstance(model, str) and model.startswith("models/") else model

    def chat_path(self, model):
        m = self.check_model(model) if model is not None else "MODEL"
        return f"/models/{quote(m, safe='')}:generateContent"

    def is_chat_path(self, path):
        return path.startswith("/models/") and path.endswith(":generateContent") and "?" not in path

    def headers(self, key):
        h = {"content-type": "application/json"}
        if key:
            h["x-goog-api-key"] = key
        return h

    def body(self, model, system, messages, max_tokens, temperature):
        b: dict[str, Any] = {"contents": [{"role": "model" if m["role"] == "assistant" else "user",
                                           "parts": [{"text": m["content"]}]} for m in messages]}
        if system:
            b["systemInstruction"] = {"parts": [{"text": system}]}
        cfg: dict[str, Any] = {"maxOutputTokens": int(max_tokens)}
        if temperature is not None:
            cfg["temperature"] = temperature
        b["generationConfig"] = cfg
        return b

    def with_thinking(self, body, mode, headroom):
        cfg = dict(body.get("generationConfig") or {})
        if mode == "disabled":
            return {**body, "generationConfig": {**cfg, "thinkingConfig": {"thinkingBudget": 0}}}
        if mode == "budget":
            cfg.pop("thinkingConfig", None)
            return {**body, "generationConfig": {**cfg, "maxOutputTokens": cfg.get("maxOutputTokens", 0) + headroom}}
        return body

    def temperature_of(self, body):
        return _d(body.get("generationConfig")).get("temperature")

    def without_temperature(self, body):
        cfg = {k: v for k, v in _d(body.get("generationConfig")).items() if k != "temperature"}
        return {**body, "generationConfig": cfg}

    def max_tokens_of(self, body):
        return _d(body.get("generationConfig")).get("maxOutputTokens")

    def _parse(self, d):
        cands = _l(d.get("candidates"))
        c0 = _d(cands[0]) if cands else {}
        text = "".join(p["text"] for p in _l(_d(c0.get("content")).get("parts"))
                       if isinstance(p, dict) and isinstance(p.get("text"), str) and p.get("thought") is not True)
        fin = c0.get("finishReason") if isinstance(c0.get("finishReason"), str) else None
        block = _d(d.get("promptFeedback")).get("blockReason")
        blocked = None
        if isinstance(block, str) and block:
            # an enum (BLOCK_REASON_UNSPECIFIED, SAFETY, OTHER, …) as written; any other text is never
            # cut or printed (the scrub-then-cut rule): it reads "other"
            ok = len(block) <= 40 and all(c == "_" or ("A" <= c <= "Z") for c in block)
            blocked = f"promptFeedback.blockReason '{block if ok else 'other'}'"
        elif fin in GEMINI_BLOCKED:
            blocked = f"finishReason '{fin}'"
        finish = "max_tokens" if fin == "MAX_TOKENS" else fin
        return Parsed(text, _s(d.get("modelVersion")), finish,
                      _count(_d(d.get("usageMetadata")).get("promptTokenCount")), blocked)

    def _usage(self, d, headers):
        u = _d(d.get("usageMetadata"))
        out = _count(u.get("candidatesTokenCount"))
        th = _count(u.get("thoughtsTokenCount"))
        if out is not None and th is not None:
            out += th
        elif out is None:
            out = th
        return {"input_tokens": u.get("promptTokenCount"), "output_tokens": out,
                "cache_read_tokens": u.get("cachedContentTokenCount")}

    def served(self, data):
        return _s(_d(data).get("modelVersion"))

    def not_found(self, status, data, model):
        """m2: a 404 whose `error.status` is NOT_FOUND and whose message names the model (`models/<id>`): a wrong base
        path says NOT_FOUND too, without the id."""
        if status not in (404, 410) or not model:
            return False
        err = _d(_d(data).get("error"))
        msg = err.get("message") if isinstance(err.get("message"), str) else ""
        return err.get("status") == "NOT_FOUND" and f"models/{self.canonical_model(model)}" in msg

    def listing_request(self, token):
        return f"/models?pageSize={GEMINI_PAGE}" + (f"&pageToken={quote(token, safe='')}" if token else "")

    def listing_page(self, data):
        d = _d(data)
        if not isinstance(d.get("models"), list):
            return None, None
        ids = []
        for m in d["models"]:
            n = _d(m).get("name")
            if isinstance(n, str) and n:
                ids.append(n[len("models/"):] if n.startswith("models/") else n)
        nxt = d.get("nextPageToken")
        return ids, nxt if isinstance(nxt, str) and nxt else None


class Ollama(Family):
    """F2: Ollama `POST {root}/api/chat` (`stream: false`); `message.thinking` is never read; R3 no key by default."""
    name = "ollama"
    thinks = True
    header = NO_AUTH
    root = True
    switch_words = ("think",)
    listing_path = "/api/tags"

    def chat_path(self, model):
        return "/api/chat"

    def canonical_model(self, model):
        """m4: `llama3` is `llama3:latest` (what /api/tags lists)."""
        if isinstance(model, str) and model and ":" not in model.rsplit("/", 1)[-1]:
            return model + ":latest"
        return model

    def body(self, model, system, messages, max_tokens, temperature):
        msgs = ([{"role": "system", "content": system}] if system else []) + [
            {"role": m["role"], "content": m["content"]} for m in messages]
        opts: dict[str, Any] = {"num_predict": int(max_tokens)}
        if temperature is not None:
            opts["temperature"] = temperature
        return {"model": model, "messages": msgs, "stream": False, "options": opts}

    def with_thinking(self, body, mode, headroom):
        if mode == "disabled":
            return {**body, "think": False}
        if mode == "budget":
            opts = dict(body.get("options") or {})
            return {**body, "options": {**opts, "num_predict": opts.get("num_predict", 0) + headroom}}
        return body

    def temperature_of(self, body):
        return _d(body.get("options")).get("temperature")

    def without_temperature(self, body):
        return {**body, "options": {k: v for k, v in _d(body.get("options")).items() if k != "temperature"}}

    def max_tokens_of(self, body):
        return _d(body.get("options")).get("num_predict")

    def _parse(self, d):
        content = _d(d.get("message")).get("content")
        text = strip_think(content) if isinstance(content, str) else ""
        why = d.get("done_reason") if isinstance(d.get("done_reason"), str) else None
        return Parsed(text, path_reduced(d.get("model"), repo_ids=True), "max_tokens" if why == "length" else why)

    def _usage(self, d, headers):
        return {"input_tokens": d.get("prompt_eval_count"), "output_tokens": d.get("eval_count")}

    def served(self, data):
        return path_reduced(_d(data).get("model"), repo_ids=True)

    def listing_page(self, data):
        d = _d(data)
        if not isinstance(d.get("models"), list):
            return None, None
        return [n for m in d["models"] if isinstance(n := _d(m).get("name"), str) and n], None


class TGI(Family):
    """F2: Hugging Face TGI `POST {root}/generate`; D3 transcript; D7 served id from `GET /info` `model_id`; D10 never
    temperature 0 (`do_sample: false` instead)."""
    name = "tgi"
    header = NO_AUTH
    root = True
    single = True
    completion = True
    listing_path = "/info"
    show_note = ("completion API: prompts sent as a plain transcript (no chat template); self-reports are weaker "
                 "evidence")
    greedy_note = "greedy (do_sample false)"

    def chat_path(self, model):
        return "/generate"

    def body(self, model, system, messages, max_tokens, temperature):
        params: dict[str, Any] = {"max_new_tokens": int(max_tokens)}
        hot = isinstance(temperature, (int, float)) and not isinstance(temperature, bool) and temperature > 0
        params["do_sample"] = bool(hot)
        if hot:
            params["temperature"] = temperature
        params.update({"stop": list(STOP), "details": True, "return_full_text": False})
        return {"inputs": transcript(system, messages), "parameters": params}

    def temperature_of(self, body):
        return _d(body.get("parameters")).get("temperature")

    def without_temperature(self, body):
        p = {k: v for k, v in _d(body.get("parameters")).items() if k != "temperature"}
        p["do_sample"] = False
        return {**body, "parameters": p}

    def max_tokens_of(self, body):
        return _d(body.get("parameters")).get("max_new_tokens")

    def _one(self, data: Any) -> dict:
        if isinstance(data, list) and data:
            return _d(data[0])
        return _d(data)

    def parse(self, data):
        try:
            d = self._one(data)
            t = d.get("generated_text")
            text = t if isinstance(t, str) else ""
            for s in STOP:
                if text.endswith(s):
                    text = text[:-len(s)]
            why = _d(d.get("details")).get("finish_reason")
            why = why if isinstance(why, str) else None
            return Parsed(text, None, "max_tokens" if why == "length" else why)
        except Exception:  # noqa: BLE001
            return Parsed()

    def usage(self, data, headers=None):
        try:
            d = self._one(data)
            h = {str(k).lower(): v for k, v in _d(headers).items()}

            def num(v):
                return int(v) if isinstance(v, str) and v.isdigit() and len(v) <= 12 else None
            out = _count(_d(d.get("details")).get("generated_tokens"))
            out = out if out is not None else num(h.get("x-generated-tokens"))
            return {"input_tokens": num(h.get("x-prompt-tokens")), "output_tokens": out,
                    "cache_read_tokens": None, "cache_write_tokens": None}
        except Exception:  # noqa: BLE001
            return {"input_tokens": None, "output_tokens": None, "cache_read_tokens": None, "cache_write_tokens": None}

    def served(self, data):
        return None

    def not_found(self, status, data, model):
        return False

    def listing_page(self, data):
        mid = path_reduced(_d(data).get("model_id"))
        return ([mid] if mid else None), None


class LlamaCpp(Family):
    """F2: the llama.cpp server's `POST {root}/completion`; D3 transcript; D7 served id from `GET /props` `model_alias`
    only (never `model_path`, never the reply's `model`: either may be a local path)."""
    name = "llamacpp"
    header = NO_AUTH
    root = True
    single = True
    completion = True
    listing_path = "/props"
    show_note = TGI.show_note

    def chat_path(self, model):
        return "/completion"

    def body(self, model, system, messages, max_tokens, temperature):
        b: dict[str, Any] = {"prompt": transcript(system, messages), "n_predict": int(max_tokens)}
        if temperature is not None:
            b["temperature"] = temperature
        b["stop"] = list(STOP)
        return b

    def max_tokens_of(self, body):
        return body.get("n_predict")

    def _parse(self, d):
        t = d.get("content")
        text = t if isinstance(t, str) else ""
        st = d.get("stop_type") if isinstance(d.get("stop_type"), str) else None
        limit = st == "limit" or d.get("stopped_limit") is True
        return Parsed(text, None, "max_tokens" if limit else st)

    def _usage(self, d, headers):
        return {"input_tokens": d.get("tokens_evaluated"), "output_tokens": d.get("tokens_predicted")}

    def served(self, data):
        return None

    def not_found(self, status, data, model):
        return False

    def listing_page(self, data):
        d = _d(data)
        if "model_alias" not in d and "default_generation_settings" not in d:
            return None, None
        mid = path_reduced(d.get("model_alias"))
        return ([mid] if mid else []), None


FAMILIES: dict[str, Family] = {f.name: f for f in (Responses(), Gemini(), Ollama(), TGI(), LlamaCpp())}
FAMILY_STYLES = tuple(FAMILIES)
THINKING_STYLES = ("anthropic",) + tuple(n for n, f in FAMILIES.items() if f.thinks)
# D8 (one line in notes): what a new family never sends
SKIPPED = "service probes, route probes, data policy, generation lookup and the keyless signature stage"
NOT_EXACT_NOTE = "tokenizer: not measured ({style} style: its prompt counts are not exact)"


def show_notes(style: str | None) -> list[str]:
    """The `mll show` notes for a profile of this style (none for openai/anthropic)."""
    fam = get(style)
    if fam is None:
        return []
    return [fam.show_note] if fam.show_note else []


def root_base(url: str) -> str | None:
    """F3: a root family's base without a trailing `/api` or `/v1` (one trailing `/` allowed), or None when it has
    neither."""
    base = url.rstrip("/")
    for tail in ("/api", "/v1"):
        if base.endswith(tail):
            return base[:-len(tail)]
    return None


def chat_suffix(style: str, path: str) -> str | None:
    """F3: the chat path a pasted full chat URL of this family ends with (cut by `endpoint.chat_url_base`), or None."""
    fam = get(style)
    if fam is None:
        return None
    if fam.name == "gemini":
        i = path.rfind("/models/")
        if i == -1 or not path.endswith(":generateContent") or "/" in path[i + len("/models/"):]:
            return None
        return path[i:] if len(path) - i > len("/models/:generateContent") else None
    tail = fam.chat_path(None)
    return tail if path.endswith(tail) else None
