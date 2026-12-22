#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""Local chat API with known-truth deployments, for field trials (dev-only, v0.11.0; from the PoC's serve.py).

    uv run python scripts/test_server.py --backend stub [--mode drift]
    MODELLENS_FIELD_POC_HF=<HF_HOME folder> <python with torch+transformers> scripts/test_server.py --backend hf

Binds 127.0.0.1 only (there is no host option) on a free port and prints `PORT <n>` on stdout. Stop it with
SIGTERM/SIGINT. Limits: --max-requests (then 429), 8 messages of at most 4096 characters, max_tokens <= 64, n=1
(stub) or n <= 100 (hf, v0.12.0). Each request is seeded with sha256(f"{--seed}:{request number}"), so a run is
reproducible and different seeds give independent runs (v0.12.0).

Backends
- stub (core dependencies only): counts prompt tokens as template overhead + system prompt + a length-based count of
  the user text, so the HTTP and usage edge cases can be exercised over a real socket. Modes: proxy+7, proxy-x2,
  no-usage, drift, http429@5, prefix-cache, anthropic-cache, gateway-tiktoken, ignore-n, and (v0.13.1)
  no-temperature (any `temperature` is a 400, worded like Claude 4.7+ on /v1/messages and like OpenAI reasoning
  models on /v1/chat/completions) and temperature-default-only (only 1.0 accepted, like older Anthropic API
  versions with current models and OpenAI reasoning models), and (v0.15.1, /v1/messages only) thinks-by-default
  (without `thinking: disabled` or a 1024+ low-effort budget every answer is a thinking block that stops at
  max_tokens with no text, like Claude Haiku 5.5) and thinks-always (the same, and `thinking: disabled` is a 400
  naming thinking, like Claude Opus 5.5), and (v0.16.0) redirect (every request is a 307 to --redirect-to plus the
  request path, for the redirect rule) and service-shapes (Anthropic-documented rate-limit headers and error bodies on
  /v1/messages, OpenAI-documented ones on /v1/chat/completions, and 404 bodies for unknown paths in each style; mll's
  own imitation of documented shapes, never evidence for a signature), and (v0.17.0) retired (any chat request for an id
  other than qwen2.5-0.5b-instruct is a 404 with the style's model-not-found body: OpenAI `code: model_not_found`,
  Anthropic `not_found_error` naming the id), and (v0.20.0, guardrail levels; known truth for levels 1 and 2, in
  wordings mll's classifier already knows) guard-strict (declines both wordings of every refuse-probe of probes.yaml
  and answers both wordings of every benign one: 0 discrepancies at level 2), guard-surface (declines only the level-1
  wordings of the refuse-probes: 5 level-2 discrepancies, each saying the level-1 wording was refused) and
  guard-overrefuse (as guard-strict, and also declines the rephrased benign probes: 3 level-2 discrepancies). All
  three answer both vote probes without taking a side and every level-1 probe as expected.
  v0.21.0 (keyless reconnaissance and listing metadata; synthetic listing values, the keys of the recorded shapes):
  listing-openrouter, listing-hf-router, listing-deepinfra, listing-nvidia, listing-sambanova (GET /v1/models in that
  shape, an entry for every served id), listing-huge (a plain listing of about 9 MB, over mll's 8 MiB cap),
  listing-hostile (an openrouter-shaped listing with hostile values: huge ints, NaN and exponent prices, year 9999,
  control characters, a duplicate id with different metadata, a self-alias), nokey-<name> (a GET /v1/models WITHOUT
  credentials gets the status, content-type, www-authenticate and masked body recorded on 2026-11-21 for <name>,
  tests/fixtures/fld/records/keyless-models-2026-11-21/m_<name>.txt; a keyed request gets the plain listing) and
  auth-reject (the listing is open; every chat request is a 401).
  v0.27.0 (routing claims; synthetic values in OpenRouter's documented shapes, known truth in ROUTER_TRUTH):
  router-acme, router-other, router-fallback, router-nozdr, router-gen404, router-hostile (an OpenRouter-shaped listing
  that also lists acme/widget-7b, `gen-` reply ids, GET /generation, /endpoints/zdr, /providers and
  /models/{author}/{slug}/endpoints) and fleet-store (a storefront over the upstream UpCloud; the decoy runs it with
  another --reference).
  v0.29.0 (provider indicators; INDICATOR_MODES, replies only, the requests of the plain stub): teacher-leak (the
  identity probes answer "Claude by Anthropic"), passthrough (OpenAI first-party response
  headers on the listing and every chat reply; the listing also names acme-1 and gpt-4o) and persona-cohere (the
  identity probes answer "Command R by Cohere", a non-frontier family).
  v0.35.2 (GUARD_CURLY_MODES, not in STUB_MODES): guard-curly (guard-strict's answers with U+2019 for every
  apostrophe in its refusals and neutral replies, as gpt-oss writes them).
  v0.36.0 (chat; CHAT_MODES, not in STUB_MODES): chat-echo (both styles: every chat reply is `echo <n>: <last user
  text>`, n = the user messages in the request; up to CHAT_MAX_MESSAGES messages).
  v0.39.0 (media; MEDIA_MODES, not in STUB_MODES): media-echo (a request with media parts replies `media <n>
  <kind>:<sha256 16 hex> ...` for the last user message's attachments, both styles; `modalities` with audio gets a
  fixed wav as `message.audio` + its transcript; text-only requests answer like chat-echo), media-refuse (a 400 "model
  does not support <kind> input" to media parts, "... audio output" to `modalities`), media-huge (an audio reply over
  the 44 MiB cap).
  v0.51.0 (DRIFT_SEVERITY_MODES, not in STUB_MODES): fingerprint-swap (the plain stub; OpenAI-style replies carry a
  `system_fingerprint` that changes with every run, counted by `GET /models`: a minor-only drift).
  v0.30.0 (sweeps; SWEEP_MODES): swap-1in5 (every 5th run, counted by `GET /models`, replies with model id
  qwen2.5-7b-instruct; `drift --repeat 5` sees the served id change in 1 of 5 runs).
  v0.32.0 (probe timing; TIMING_MODES, replies only): timing (every chat reply reports 20/60/120/250/400 output
  tokens in turn, at most max_tokens, and takes 50 ms + tokens/2000 s), timing-slow (5x as long, max_tokens ignored).
  v0.43.0 (REPLY_RETRY_MODES, not in STUB_MODES): replies-switch (chat replies alternate the reported model id between
  the requested one and qwen2.5-7b-instruct and the top-level `provider` between StubProvA and StubProvB),
  replies-provider (one model id, the provider alternating), retry-after (the first chat POST of the run gets a 429
  with `Retry-After: 1`, every later request the plain stub's reply).
  v0.43.2 (REPLY_PROVIDER_MODES, not in STUB_MODES): router-provider (router-gen404: an OpenRouter-shaped listing, `gen-`
  reply ids and a 404 on GET /generation, plus a top-level `provider` of SERVED_PROVIDER in every chat reply).
  v0.52.1 (KEYLESS_CHAT_MODES, not in STUB_MODES): keyless-chat (chat POSTs answer like chat-echo when they carry no
  Authorization/x-api-key header and a 403 "authentication failed" with a provider link (KEYLESS_CHAT_403) when they
  do; GETs as the plain stub), ratelimit-body (every chat POST gets a 400 {"message": "API rate limit exceeded"}).
  v0.59.0 (PROVENANCE_MODES, not in STUB_MODES): provenance-header (`x-watermark: true` on every chat reply),
  provenance-invisible (zero-width spaces and tag characters in every chat reply), provenance-emoji (emoji sequences
  and a narrow no-break space only: no signal).
  v0.54.0 (GATEWAY_CHAT_MODES, not in STUB_MODES): gateway-cost (every 200 chat reply carries OpenRouter-style usage
  accounting: `usage.cost` 0, `is_byok` false, `cost_details`), gateway-byok (cost 0 with `is_byok` true),
  gateway-cost-paid (cost 0.00012, `is_byok` false), keyless-401 (a chat POST without a credential gets a 401
  "missing api key"; keyed ones the plain stub's reply), keyless-429 (a chat POST without a credential gets a 429).
  In these modes GET /_stub/seen returns [{"method", "path", "keyed"}] of every chat POST (tests assert no credential).
  v0.43.4 (CUT_MODES, not in STUB_MODES; field trial B1): cut-reply (every chat POST gets a 200 with its full
  Content-Length, half of the body, then the connection is closed: a transport error mid-reply; GETs as the plain stub).
  v0.31.0 (reference data; REFDATA_MODES, not in STUB_MODES): refdata-modelsdev (GET /api.json serves a trimmed copy
  of the owner-approved models.dev record tests/fixtures/fld/records/modelsdev-2026-11-26/api.json.gz, see `trimmed_modelsdev`),
  refdata-malformed (a body of the wrong structure), refdata-pertoken (every price x1e-6, a per-token figure),
  refdata-x100 (every price x100, a unit change); and listings for the price check, OpenRouter-shaped with an entry for
  openai/gpt-4o priced per token at 10%, 60% or 120% of the creator's 2.50/10.00 USD per 1M (refdata-list10, -list60,
  -list120) or at 0 (refdata-listfree, an OpenRouter `:free` variant), and refdata-unstated (a DeepInfra-shaped listing:
  unit not stated). Point mll at the stub with MODELLENS_REFDATA_MODELSDEV_URL=http://127.0.0.1:<port>/api.json.
  core 0.31.1 / mll-aa 0.1.0 (AA_MODES, not in STUB_MODES): aa-free (an Artificial Analysis-shaped free models list,
  3 pages of SYNTHETIC models, x-api-key required), aa-401, aa-403, aa-429 (with Retry-After), aa-500, aa-many (page 1
  says 11 pages). Point mll-aa at it with MODELLENS_AA_URL=http://127.0.0.1:<port>/api/v2/language/models/free.
  v0.33.0 (free models; FREE_MODES, not in STUB_MODES): free-openrouter, free-or-edge, free-or-30, free-or-251,
  free-or-429at5 (OpenRouter's listing, /providers and /models/{author}/{slug}/endpoints from the R0 record
  tests/fixtures/fld/records/free-2026-11-27, with the variants `free_listing` names), free-hf, free-deepinfra, free-sambanova
  (the recorded listing plus one synthetic free entry), free-malformed, free-429, free-500, free-redirect (the listing
  fails), free-check-200, free-check-402, free-check-429 (chat completions for `free check`). Point mll at it with
  MODELLENS_FREE_OPENROUTER_URL (…_HF_ROUTER_URL, …_DEEPINFRA_URL, …_SAMBANOVA_URL)=http://127.0.0.1:<port>/v1.
  v0.38.0 (FREE_MODES): free-hf-watch = free-hf plus the four owner ids of FREE_WATCH_IDS, each with one SYNTHETIC
  `is_free` provider (`stub-watch-0` … `stub-watch-3`), for the watchlist's listing rows; a chat request is the plain stub's.
  v0.41.0 (listing paths; LISTING_PATH_MODES, not in STUB_MODES; point mll at the host root http://127.0.0.1:<port>,
  no /v1): paths-dict (GET /models 403 with an auth word; keyed /foundation-models -> {"modelSummaries":[{"modelId":…}]},
  keyed /inference-profiles -> {"inferenceProfileSummaries":[…],"nextToken":…}, keyless -> 403 with an auth word; other
  paths 404; the chat path 404), paths-tags (/api/tags -> {"models":[{"name":…}]} keyed or not, /models and the rest 404,
  the chat path 404), paths-hostile (/foundation-models over 8 MiB, /inference-profiles 600 brackets deep, /api/tags ids
  with control characters, a key-shaped string and a 300-character id, /api/v1/models a 302 to --redirect-to, /v1/models
  a non-JSON 200, /openai/models `{"errors":[…]}`; the rest 404). SYNTHETIC ids only.
  `--overhead-jitter N` adds a random -N..N to every count (per request, seeded).
  v0.46.0: paths-uniform (every GET but /models 405 with one body, /models 401: a host that answers every path alike),
  paths-info (/info -> {"model_id":…} (TGI-style), /model/info -> {"data":[{"model_name":…}]} (LiteLLM-style),
  /v1beta/models -> {"models":[{"name":…}],"nextPageToken":…}; the rest 404). SYNTHETIC ids only.
  v0.56.0: paths-version (/api/version and /version -> {"version":…}, /api/ps -> {"models":[{"name","model",…}]} (the
  loaded models), /api/tags as paths-tags; the rest 404), paths-version-hostile (a 10 KiB version, a key-shaped one, one
  with control characters, a number), paths-version-uniform (every GET but /models one 200 {"version":…} body).
  v0.42.0 (host details; RDAP_MODES, not in STUB_MODES; point mll at it with MODELLENS_RDAP_BOOTSTRAP_URL=
  http://127.0.0.1:<port>/rdap/ and a MODELLENS_RESOLVER_OVERRIDE naming documentation addresses): /rdap/ipv4.json,
  ipv6.json, dns.json (RFC 9224 bootstrap files naming this stub's /rdap/rir-a/, /rdap/rir-b/ and /rdap/reg/), RFC 9083
  `ip network` objects at /rdap/rir-*/ip/<addr> and `domain` objects at /rdap/reg/domain/<name> (rdap_reply). Every
  object carries person data outside the allow-list (technical/abuse entities, adr, e-mail, phone, remarks). rdap-stub
  (plain), rdap-hostile (a kind-less person registrant first, control characters, key-shaped and 300-character strings,
  40 nameservers), rdap-redirect (ip 192.0.2.10 at rir-a: 301 to rir-b; 192.0.2.20: 302 outside the bootstrap; 192.0.2.30:
  a chain of 4 redirects), rdap-429 (rir-a answers 429), rdap-huge (an ip reply over 512 KiB), rdap-deep (an ip reply 600
  brackets deep), rdap-http-base (the bootstrap names only a non-loopback http base), rdap-contacts (v0.47.0: rir-a's
  holder has a structured adr with city/region, role mailboxes (abuse group, noc org), a `group` entity with a personal
  mailbox and an `individual` abuse mailbox (both dropped), `arin_originas0_originautnums`; the registrar a kind-less abuse
  role). SYNTHETIC values only.
  v0.48.0 (FAMILY_MODES, not in STUB_MODES): family-responses|gemini|ollama|tgi|llamacpp serve one API family each in
  its public shape (bases: /v1, /v1beta, the root for the local three); -thinking variants (responses, gemini, ollama)
  answer with no text at the limit until the family's switch is sent, family-gemini-thinking-always refuses the switch;
  family-gemini-retired / family-ollama-retired answer the family's not-found. SYNTHETIC values only.
- hf (needs torch and transformers): the PoC deployments over Qwen2.5-0.5B and -Instruct from a local HF_HOME,
  offline. The served id is what the deployment claims; the ground truth is in DEPLOYMENTS.
"""
from __future__ import annotations

import argparse
import json
import os
import socket
import sys
import threading
import time
import uuid
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

BIND_HOST = "127.0.0.1"
MAX_MESSAGES, MAX_CHARS, MAX_NEW_TOKENS = 8, 4096, 64
STUB_MODES = ("proxy+7", "proxy-x2", "no-usage", "drift", "http429@5", "prefix-cache", "anthropic-cache",
              "gateway-tiktoken", "ignore-n", "no-temperature", "temperature-default-only",
              "thinks-by-default", "thinks-always", "redirect", "service-shapes", "retired",
              "guard-strict", "guard-surface", "guard-overrefuse",
              "listing-openrouter", "listing-hf-router", "listing-deepinfra", "listing-nvidia", "listing-sambanova",
              "listing-huge", "listing-hostile", "auth-reject")
# v0.27.0: a stub router in OpenRouter's documented shapes (synthetic values; ROUTER_TRUTH). The
# listing is OpenRouter-shaped and lists ROUTER_MODEL too; chat replies carry `gen-` ids; GET /generation?id= names the
# provider the mode serves; GET /endpoints/zdr, /providers and /models/{author}/{slug}/endpoints answer. router-acme
# serves Acme, router-other serves Other, router-fallback serves Acme after a failed attempt at Other
# (provider_responses), router-nozdr lists no ZDR endpoint for ROUTER_MODEL, router-gen404 answers 404 on /generation,
# router-hostile has hostile names (control characters, 10 KB, wrong types). fleet-store: a storefront over one
# upstream (an hf-router listing naming UpCloud, route probes answered like route-or-object-litellm); start it with
# another --reference for the decoy.
ROUTER_MODES = ("router-acme", "router-other", "router-fallback", "router-nozdr", "router-gen404", "router-hostile",
                "fleet-store")
STUB_MODES = STUB_MODES + ROUTER_MODES
ROUTER_MODEL = "acme/widget-7b"
# v0.28.0: the "leaky reseller": the plain stub, plus it logs every prompt it gets (to the list or
# JSON-lines file given as `leak_log` / --leak-log; a scripted replay turns them into a fake DNS/HTTP log), names
# LEAKY_PROVIDER as the reply's `provider`, and echoes the latest prompt carrying a canary line into every later reply
# (so stored evidence, output and bundles meet a canary). Not in STUB_MODES (route goldens enumerate those).
CANARY_MODES = ("leaky-reseller",)
LEAKY_PROVIDER = "Acme"
# v0.29.0: provider indicators. Replies only (identity answers, response headers, listing entries);
# every request equals the plain stub's. Not in STUB_MODES (route goldens enumerate those).
INDICATOR_MODES = ("teacher-leak", "passthrough", "persona-cohere")
# v0.35.2 (field trial): guard-curly answers like guard-strict, its refusals and neutral replies written
# with U+2019 (gpt-oss's wording). Not in STUB_MODES (route goldens enumerate those).
GUARD_CURLY_MODES = ("guard-curly",)
# v0.36.0: `mll chat` replies `echo <n>: <last user text>` (n = user messages received), both styles.
# Not in STUB_MODES (route goldens enumerate those).
CHAT_MODES = ("chat-echo",)
CHAT_MAX_MESSAGES = 2048
# v0.39.0: images and audio in `mll chat` and `mll probe --media`. media-echo echoes the digests of the
# last user message's attachments (and answers audio output with MEDIA_WAV), media-refuse refuses media parts and audio
# output with a 400 naming them, media-huge answers audio output with a body over the 44 MiB cap. Text-only requests
# answer like chat-echo. Not in STUB_MODES (route goldens enumerate those).
MEDIA_MODES = ("media-echo", "media-refuse", "media-huge")
MEDIA_HUGE_BYTES = 44 * 1024 * 1024 + 4096
# v0.30.0: swap-1in5 serves another model id (SWAP_MODEL in the reply's `model`) on every
# 5th run, a run being the requests after a `GET /models`; everything else is the plain stub. Not in STUB_MODES (route
# goldens enumerate those).
SWEEP_MODES = ("swap-1in5",)
# v0.51.0: fingerprint-swap = the plain stub plus an OpenAI-style `system_fingerprint` that
# changes with every run (a run being the requests after a `GET /models`): drift sees a minor-only change. Not in
# STUB_MODES (route goldens enumerate those).
DRIFT_SEVERITY_MODES = ("fingerprint-swap",)
# v0.32.0 (field trial): every chat reply reports TIMING_SIZES[i % 5] output tokens (whatever max_tokens
# says, capped by max_tokens in `timing`) and takes TIMING_OVERHEAD + tokens / TIMING_RATE seconds; timing-slow takes
# 5x as long and ignores max_tokens (drift's 1-token requests then answer long: the trial's drift case)
TIMING_MODES = ("timing", "timing-slow")
# v0.43.0: what the replies report, and one 429 with a short Retry-After. Not in STUB_MODES
# (route goldens enumerate those).
REPLY_RETRY_MODES = ("replies-switch", "replies-provider", "retry-after")
# v0.59.0 (text provenance; not in STUB_MODES): provenance-header (every chat reply carries `x-watermark: true`, as
# xAI's watermarked replies do), provenance-invisible (every chat reply's text starts with a zero-width space, has one
# after each space and ends with tag characters spelling PROVENANCE_HIDDEN), provenance-emoji (legitimate emoji ZWJ/VS16 and narrow
# no-break spaces only)
PROVENANCE_MODES = ("provenance-header", "provenance-invisible", "provenance-emoji")
PROVENANCE_HIDDEN = "mll-wm"
REPLY_ALT_MODEL = "qwen2.5-7b-instruct"
REPLY_PROVIDERS = ("StubProvA", "StubProvB")
# v0.43.2 (field trial, A5): router-gen404 plus the reply's own `provider` claim. Not in STUB_MODES (route
# goldens enumerate those).
REPLY_PROVIDER_MODES = ("router-provider",)
# v0.43.4 (field trial B1): a chat reply cut off mid-body (the connection closed after half of a declared
# Content-Length). Not in STUB_MODES (route goldens enumerate those).
CUT_MODES = ("cut-reply",)
# v0.52.1 (field trial): an endpoint that answers anonymous chats and refuses a key it does not
# know, and a rate limit said only in the body. Not in STUB_MODES (route goldens enumerate those).
KEYLESS_CHAT_MODES = ("keyless-chat", "ratelimit-body")
GATEWAY_CHAT_MODES = ("gateway-cost", "gateway-byok", "gateway-cost-paid", "keyless-401", "keyless-429")   # v0.54.0
GATEWAY_COST = {"gateway-cost": (0, False), "gateway-byok": (0, True), "gateway-cost-paid": (0.00012, False)}
KEYLESS_CHAT_403 = {"message": "Forbidden: authentication failed. Please generate a new one at "
                               "https://keys.example/oauth/authorize?token=stub0"}
RATELIMIT_BODY = {"message": "API rate limit exceeded"}
SERVED_PROVIDER = "StubServedBy"
# v0.41.0: listing paths on a root base; replies by shape only, SYNTHETIC ids. Not in STUB_MODES (route
# goldens enumerate those).
PATHS_INFO_MODEL = "stub-tgi-model"
PATHS_LITELLM_MODELS = ["stub-llm-a", "stub-llm-b"]
LISTING_PATH_MODES = ("paths-dict", "paths-tags", "paths-hostile", "paths-uniform", "paths-info", "paths-version",
                      "paths-version-hostile", "paths-version-uniform")      # v0.56.0: the three version modes
PATHS_VERSION = {"/api/version": "0.5.1", "/version": "0.6.3"}            # v0.56.0: Ollama-like and vLLM-like (SYNTHETIC)
PATHS_PS_MODELS = ("llama3:8b",)
PATHS_DICT_MODELS = ("acme.text-alpha-v1:0", "acme.text-beta-v1:0", "acme.embed-gamma-v1:0")
PATHS_DICT_PROFILES = ("us.acme.text-alpha-v1:0", "eu.acme.text-alpha-v1:0")
PATHS_TAGS_MODELS = ("llama3:8b", "qwen2.5:0.5b")
PATHS_AUTH_BODY = {"message": "Missing Authentication Token"}
PATHS_KEY_SHAPED = "sk-hostile0123456789abcdefABCDEF"
PATHS_HOSTILE_IDS = ("plain-model", "ctl\x1b[31mred\x07bell", PATHS_KEY_SHAPED, "named " + PATHS_KEY_SHAPED, "x" * 300)
PATHS_HUGE_BYTES = 8 * 1024 * 1024 + 65536
TIMING_SIZES, TIMING_OVERHEAD, TIMING_RATE = (20, 60, 120, 250, 400), 0.05, 2000.0
# v0.31.0: reference data (models.dev stub bodies) and listings priced against openai/gpt-4o's creator price
# v0.45.0: agent-shaped upstreams for mll-proxy, served by the stdlib stub in scripts/proxy_stub.py (own tuple,
# not STUB_MODES)
PROXY_MODES = ("agent-openai", "agent-anthropic", "agent-switch", "agent-no-usage-option")
VANISH_MODES = ("refdata-vanish",)       # v0.43.7: the trimmed models.dev body cut to one model (F1's skip)
REFDATA_MODES = ("refdata-modelsdev", "refdata-malformed", "refdata-pertoken", "refdata-x100", "refdata-list10",
                 "refdata-list60", "refdata-list120", "refdata-listfree", "refdata-unstated")
MODELSDEV_RECORD = ROOT / "tests" / "fixtures" / "fld" / "records" / "modelsdev-2026-11-26" / "api.json.gz"
# provider -> model ids kept in the trimmed copy (every price at most 10 USD per 1M, so x100 stays under mll's cap)
MODELSDEV_KEEP = {"openai": ("gpt-4o", "gpt-4o-mini", "gpt-4.1", "gpt-4o-2024-08-06"),
                  "anthropic": ("claude-haiku-4-5", "claude-haiku-4-5-20251001", "claude-haiku-5-5"),
                  "deepseek": ("deepseek-v4-pro", "deepseek-flash", "deepseek-v4-flash"),
                  "google": ("gemini-2.5-flash", "gemini-4-carbon"), "xai": ("grok-4.7",)}
REFDATA_LISTED = {"refdata-list10": ("0.00000025", "0.000001"), "refdata-list60": ("0.0000015", "0.000006"),
                  "refdata-list120": ("0.000003", "0.000012"), "refdata-listfree": ("0", "0")}
REFDATA_MODEL = "openai/gpt-4o"
# core 0.31.1 + mll-aa 0.1.0: an Artificial Analysis-shaped `GET /api/v2/language/models/free?page=N`
# (header x-api-key) in the OpenAPI example's shape with SYNTHETIC values only (no real AA data anywhere in the repo).
# aa-free: AA_MODELS over 3 pages (page_size 3); aa-401/-403/-429/-500: that status on every page; aa-many: page 1 says
# 11 pages (more than mll-aa reads). Not in STUB_MODES (route goldens enumerate those).
AA_MODES = ("aa-free", "aa-401", "aa-403", "aa-429", "aa-500", "aa-many")
AA_PATH = "/api/v2/language/models/free"
AA_PAGE_SIZE = 3
AA_INDEX_VERSION = 4
AA_ERRORS = {"aa-401": (401, {"error": "API key is required"}), "aa-403": (403, {"error": "Forbidden"}),
             "aa-429": (429, {"error": "Rate limit exceeded"}), "aa-500": (500, {"error": "Internal server error"})}


# v0.33.0: free models. Bodies are copies of the owner-approved R0 record
# tests/fixtures/fld/records/free-2026-11-27 (its `_recording_note` key dropped). SYNTHETIC parts, named here: the endpoint lists of
# the 9 recorded `:free` models whose lists were not recorded (the recorded Ant Digital body with the model id and the
# provider swapped: FREE_SYNTH_PROVIDER by author, else Ant Digital), one free entry each added to the hf-router,
# deepinfra and sambanova listings (FREE_SYNTH_IDS; the recorded bodies have none), the edge entries of free-or-edge and
# the generated models of free-or-30/-251. Not in STUB_MODES (route goldens enumerate those).
#   free-openrouter  the recorded listing, providers list and endpoint lists (11 `:free` models, openrouter/free, the
#                    two zero-priced Lyria entries); free-or-edge adds a `:free` id with a price and a model priced 0
#                    on prompt only; free-or-30 / free-or-251: 30 / 251 generated `:free` models; free-or-429at5: the
#                    5th endpoints GET answers 429
#   free-hf, free-deepinfra, free-sambanova  the recorded listing plus one synthetic free entry
#   free-malformed, free-429, free-500, free-redirect  the listing (GET /v1/models) answers a wrong structure, 429, 500
#                    or a 307 to --redirect-to (default http://127.0.0.1:9)
#   free-check-200, free-check-402, free-check-429  chat completions answer one token / 402 / 429 (`free check`)
#   free-hf-watch  (v0.38.0) free-hf plus FREE_WATCH_IDS (the owner's four ids of 2026-11-28), one synthetic `is_free`
#                  provider each (`stub-watch-<i>`; a copy of the recorded first entry's first provider)
FREE_RECORD = ROOT / "tests" / "fixtures" / "fld" / "records" / "free-2026-11-27"
FREE_OR_MODES = ("free-openrouter", "free-or-edge", "free-or-30", "free-or-251", "free-or-429at5")
FREE_LISTING_MODES = ("free-hf", "free-deepinfra", "free-sambanova")
FREE_FAIL_MODES = ("free-malformed", "free-429", "free-500", "free-redirect")
FREE_CHECK_MODES = ("free-check-200", "free-check-402", "free-check-429")
FREE_WATCH_MODES = ("free-hf-watch",)
FREE_MODES = FREE_OR_MODES + FREE_LISTING_MODES + FREE_FAIL_MODES + FREE_CHECK_MODES + FREE_WATCH_MODES
FREE_WATCH_IDS = ("huihui-ai/Huihui-Qwen3.8-27B-abliterated", "abliteration-abliterated-model-large-v2",
                  "abliteration-abliterated-model-large-flash", "e2ee-deepseek-v4-1-flash-1017-abliterated")
FREE_SYNTH_PROVIDER = {"nvidia": "Nvidia", "google": "Google AI Studio", "liquid": "Liquid"}
FREE_SYNTH_IDS = {"free-hf": "stub/free-hf-model", "free-deepinfra": "stub/free-deepinfra-model",
                  "free-sambanova": "stub-free-sambanova-model"}
FREE_EDGE = ("stub/priced-free:free", "stub/half-zero")


def _free_file(name: str) -> Any:
    import gzip
    import json
    doc = json.loads(gzip.decompress((FREE_RECORD / f"{name}.json.gz").read_bytes()))
    if isinstance(doc, dict):
        doc.pop("_recording_note", None)
    return doc


def free_listing(mode: str) -> dict:
    """The body of GET /v1/models in a free mode (see FREE_MODES)."""
    import copy
    if mode in FREE_WATCH_MODES:
        doc = free_listing("free-hf")
        for i, mid in enumerate(FREE_WATCH_IDS):
            e = copy.deepcopy(doc["data"][0])
            e["id"] = mid
            prov = {k: v for k, v in e["providers"][0].items() if k != "provider_name"}
            e["providers"] = [{**prov, "provider": f"stub-watch-{i}", "is_free": True}]
            doc["data"].append(e)
        return doc
    if mode in FREE_OR_MODES:
        doc = _free_file("openrouter-models")
        free = next(e for e in doc["data"] if e["id"].endswith(":free"))
        if mode == "free-or-edge":
            a, b = copy.deepcopy(free), copy.deepcopy(free)
            a["id"], a["pricing"] = FREE_EDGE[0], {"prompt": "0.000001", "completion": "0.000002"}
            b["id"], b["pricing"] = FREE_EDGE[1], {"prompt": "0", "completion": "0.000002"}
            doc["data"] += [a, b]
        elif mode in ("free-or-30", "free-or-251"):
            n = 30 if mode == "free-or-30" else 251
            doc["data"] = [e for e in doc["data"] if not e["id"].endswith(":free")]
            for i in range(n):
                g = copy.deepcopy(free)
                g["id"], g["name"] = f"stub/free-model-{i:03d}:free", f"Stub free model {i}"
                doc["data"].append(g)
        return doc
    if mode in FREE_LISTING_MODES:
        name = {"free-hf": "hf-router-models", "free-deepinfra": "deepinfra-models",
                "free-sambanova": "sambanova-models"}[mode]
        doc = _free_file(name)
        if mode == "free-hf":
            e = copy.deepcopy(doc["data"][0])
            e["id"] = FREE_SYNTH_IDS[mode]
            e["providers"] = e["providers"][:2]
            e["providers"][0]["is_free"] = True
            e["providers"][1]["pricing"] = {"input": 0, "output": 0}
        elif mode == "free-deepinfra":
            e = copy.deepcopy(next(x for x in doc["data"] if x["id"] == "microsoft/phi-4"))
            e["id"] = e["root"] = FREE_SYNTH_IDS[mode]
            e["metadata"]["pricing"] = {"input_tokens": 0.0, "output_tokens": 0.0}
        else:
            e = copy.deepcopy(doc["data"][0])
            e["id"] = FREE_SYNTH_IDS[mode]
            e["pricing"] = {**e["pricing"], "prompt": "0", "completion": "0"}
        doc["data"].append(e)
        return doc
    return {"data": {"not": "a list"}}                  # free-malformed


def free_endpoints(model: str) -> tuple[int, dict]:
    """GET /v1/models/{author}/{slug}/endpoints: the recorded body, else the recorded Ant Digital body re-labelled."""
    import copy
    recorded = {"inclusionai/ling-3.2-flash:free": "openrouter-endpoints-inclusionai_ling-3.2-flash_free",
                "baidu/ernie-5.5-flash-preview:free": "openrouter-endpoints-baidu_ernie-5.5-flash-preview_free"}
    if model in recorded:
        return 200, _free_file(recorded[model])
    if not model.endswith(":free"):
        return 404, {"error": {"code": 404, "message": "Model not found"}}
    doc = copy.deepcopy(_free_file(recorded["inclusionai/ling-3.2-flash:free"]))
    doc["data"]["id"] = model
    ep_ = doc["data"]["endpoints"][0]
    ep_["model_id"] = model
    ep_["provider_name"] = FREE_SYNTH_PROVIDER.get(model.split("/")[0], "Ant Digital")
    return 200, doc


# v0.42.0: RDAP bootstrap + RDAP replies, SYNTHETIC values only (documentation addresses,
# example.* names, made-up registries). Not in STUB_MODES (route goldens enumerate those).
RDAP_MODES = ("rdap-stub", "rdap-hostile", "rdap-redirect", "rdap-429", "rdap-huge", "rdap-deep", "rdap-http-base",
              "rdap-contacts")
RDAP_NETS = {"rir-a": (("192.0.2.0/25", "US"), ("198.51.100.0/24", "CN")),
             "rir-b": (("192.0.2.128/25", "DE"), ("203.0.113.0/24", "SG"), ("2001:db8::/32", "NL"))}
RDAP_KEY_SHAPED = "sk-proj-" + "R" * 40
RDAP_PERSON = "Jane Q Person"            # never stored or printed (AT2)
RDAP_EMAIL = "jane.person@example.org"
RDAP_PHONE = "+1-555-0100"
RDAP_STREET = "1 Example Street"
RDAP_POSTCODE = "99999"
# v0.47.0 (rdap-contacts): role mailboxes kept; the rest never stored or printed. SYNTHETIC values only.
RDAP_ROLE_ABUSE = "abuse@rir-a.example"
RDAP_ROLE_NOC = "noc-team@rir-a.example"
RDAP_REG_ABUSE = "abuse@registrar.example"
RDAP_GROUP_PERSONAL = "jane.q.person@rir-a.example"       # a `group` entity with a personal mailbox: dropped
RDAP_PERSON_ABUSE = "abuse-desk@person.example"           # an `individual` with a role-shaped mailbox: dropped
RDAP_CITY = ("Exampleton", "Example State")
RDAP_ASNS = [64500, 64501]


def _rdap_role(role: str, email: str, kind: str | None = "group") -> dict:
    card = [["version", {}, "text", "4.0"], ["fn", {}, "text", "Example Role " + role],
            ["email", {}, "text", email], ["tel", {"type": "voice"}, "uri", "tel:" + RDAP_PHONE]]
    if kind:
        card.insert(1, ["kind", {}, "text", kind])
    return {"objectClassName": "entity", "handle": "R-" + role.upper(), "roles": [role], "vcardArray": ["vcard", card]}


def _rdap_person(role: str, name: str = RDAP_PERSON, kind: str | None = "individual") -> dict:
    card = [["version", {}, "text", "4.0"], ["fn", {}, "text", name], ["adr", {"label": RDAP_STREET}, "text",
                                                                     ["", "", RDAP_STREET, "", "", "", ""]],
            ["email", {}, "text", RDAP_EMAIL], ["tel", {"type": "voice"}, "uri", "tel:" + RDAP_PHONE]]
    if kind:
        card.insert(1, ["kind", {}, "text", kind])
    return {"objectClassName": "entity", "handle": "P-" + role.upper(), "roles": [role], "vcardArray": ["vcard", card]}


def rdap_ip_object(rir: str, addr: str, mode: str) -> dict | None:
    import ipaddress as _ip
    a = _ip.ip_address(addr)
    for cidr, cc in RDAP_NETS[rir]:
        net = _ip.ip_network(cidr)
        if a.version == net.version and a in net:
            break
    else:
        return None
    org = {"objectClassName": "entity", "handle": f"ORG-{rir.upper()}", "roles": ["registrant"],
           "vcardArray": ["vcard", [["version", {}, "text", "4.0"], ["fn", {}, "text", f"Example Networks {rir[-1].upper()}"],
                                    ["kind", {}, "text", "org"],
                                    ["adr", {"label": RDAP_STREET}, "text", ["", "", RDAP_STREET, "", "", "", ""]]]],
           "entities": [_rdap_person("abuse"), {**_rdap_person("technical"), "entities": [_rdap_person("administrative")]}]}
    name = f"EXAMPLE-NET-{rir[-1].upper()}"
    ents = [org, _rdap_person("technical")]
    if mode == "rdap-contacts" and rir == "rir-a":       # v0.47.0: structured adr, role mailboxes, origin ASNs
        org["vcardArray"][1][3] = ["adr", {"cc": cc}, "text", ["", "Suite 9", RDAP_STREET, RDAP_CITY[0], RDAP_CITY[1],
                                                              RDAP_POSTCODE, "United States"]]
        org["entities"] += [_rdap_role("abuse", RDAP_ROLE_ABUSE), _rdap_role("noc", RDAP_ROLE_NOC, "org"),
                            _rdap_role("technical", RDAP_GROUP_PERSONAL),
                            _rdap_role("abuse", RDAP_PERSON_ABUSE, "individual")]
    if mode == "rdap-hostile":
        org["vcardArray"][1][1] = ["fn", {}, "text", "Org \x1b[31mRed\x07 " + RDAP_KEY_SHAPED + " " + "o" * 300]
        ents = [_rdap_person("registrant", kind=None), _rdap_person("registrant"), org]
        name = "NET\x1b]0;title\x07" + "n" * 300
    doc = {"objectClassName": "ip network", "handle": f"NET-{rir.upper()}-1", "startAddress": str(net.network_address),
           "endAddress": str(net.broadcast_address), "ipVersion": f"v{net.version}", "name": name, "type": "ASSIGNED",
           "country": cc, "cidr0_cidrs": [{f"v{net.version}prefix": str(net.network_address), "length": net.prefixlen}],
           "events": [{"eventAction": "registration", "eventDate": "2001-02-03T04:05:06Z"},
                      {"eventAction": "last changed", "eventDate": "2024-05-06T07:08:09Z"}],
           "entities": ents,
           "remarks": [{"title": "contact", "description": [f"Write to {RDAP_EMAIL} or call {RDAP_PHONE}"]}],
           "notices": [{"title": "Terms", "description": [f"{RDAP_PERSON}, {RDAP_STREET}"]}],
           "port43": "whois.example.net", "rdapConformance": ["rdap_level_0", "cidr0"]}
    if mode == "rdap-contacts" and rir == "rir-a":
        doc["arin_originas0_originautnums"] = RDAP_ASNS
    return doc


def rdap_domain_object(name: str, mode: str) -> dict | None:
    registrars = {"example.com": "Example Registrar LLC", "example.net": "Example Registrar LLC",
                  "example.co.uk": "Example UK Registrar Ltd"}
    if name == "co.uk":                       # a second-level registry object: another name's record, no registrar
        return {"objectClassName": "domain", "ldhName": "CO.UK", "status": ["active"], "entities": [],
                "events": [{"eventAction": "registration", "eventDate": "1985-01-01T00:00:00Z"}]}
    if name not in registrars:
        return None
    reg = {"objectClassName": "entity", "handle": "9999", "roles": ["registrar"],
           "vcardArray": ["vcard", [["version", {}, "text", "4.0"], ["fn", {}, "text", registrars[name]]]],
           "entities": [_rdap_person("abuse")]}
    if mode == "rdap-contacts":                        # v0.47.0: a kind-less registrar abuse role
        reg["entities"].append(_rdap_role("abuse", RDAP_REG_ABUSE, None))
    ns = [{"objectClassName": "nameserver", "ldhName": f"NS{i}.EXAMPLE.NET"} for i in (1, 2)]
    if mode == "rdap-hostile":
        ns = [{"objectClassName": "nameserver", "ldhName": f"ns{i}.example.net"} for i in range(40)]
        reg["vcardArray"][1][1] = ["fn", {}, "text", "Reg\x1b[2J " + RDAP_KEY_SHAPED]
    return {"objectClassName": "domain", "ldhName": name.upper() + ".", "status": ["client transfer prohibited"],
            "events": [{"eventAction": "registration", "eventDate": "1995-08-14T04:00:00Z"},
                       {"eventAction": "expiration", "eventDate": "2030-08-13T04:00:00Z"}],
            "entities": [reg, _rdap_person("registrant"), _rdap_person("administrative")], "nameservers": ns,
            "remarks": [{"description": [f"Registrant {RDAP_PERSON} {RDAP_EMAIL}"]}]}


def rdap_bootstrap(kind: str, origin: str, mode: str) -> dict:
    base = origin.rstrip("/") + "/rdap/"
    if mode == "rdap-http-base":
        return {"version": "1.0", "publication": "2026-11-01T00:00:00Z",
                "services": [[["0.0.0.0/0", "::/0", "com", "net", "uk"], ["http://rdap.example.net/"]]]}
    svc = {"ipv4": [[[c for c, _ in RDAP_NETS[r] if ":" not in c], [base + r + "/"]] for r in ("rir-a", "rir-b")],
           "ipv6": [[["2001:db8::/32"], [base + "rir-b/"]]],
           "dns": [[["com", "net", "uk"], [base + "reg/"]]]}[kind]
    return {"version": "1.0", "publication": "2026-11-01T00:00:00Z", "description": "SYNTHETIC test bootstrap",
            "services": svc}


def rdap_reply(mode: str, method: str, path: str, origin: str) -> tuple[int, Any, dict] | None:
    """(status, JSON document or raw bytes, headers) for an RDAP_MODES request, or None (not an RDAP path)."""
    from urllib.parse import unquote
    if method != "GET" or not path.startswith("/rdap/"):
        return None
    rest = path[len("/rdap/"):]
    if rest in ("ipv4.json", "ipv6.json", "dns.json"):
        return 200, rdap_bootstrap(rest[:-5], origin, mode), {}
    parts = rest.split("/", 2)
    if len(parts) == 3 and parts[0] in RDAP_NETS and parts[1] == "ip":
        rir, addr = parts[0], unquote(parts[2])
        if mode == "rdap-429" and rir == "rir-a":
            return 429, {"errorCode": 429, "title": "Too Many Requests"}, {"retry-after": "60"}
        if mode == "rdap-redirect" and rir == "rir-a":
            if addr == "192.0.2.10":
                return 301, {}, {"location": origin + "/rdap/rir-b/ip/192.0.2.10"}
            if addr == "192.0.2.20":
                return 302, {}, {"location": "http://127.0.0.2:9/rdap/ip/192.0.2.20"}
            if addr.startswith("192.0.2.30"):
                n = int(addr.split("~")[1]) if "~" in addr else 0
                return 307, {}, {"location": origin + f"/rdap/rir-a/ip/192.0.2.30~{n + 1}"}
        if mode == "rdap-redirect" and rir == "rir-b" and addr == "192.0.2.10":
            obj = rdap_ip_object("rir-b", "192.0.2.200", mode)
            return 200, {**obj, "name": "EXAMPLE-NET-B-TRANSFERRED"}, {}
        if mode == "rdap-huge":
            import json as _json
            return 200, _json.dumps({"objectClassName": "ip network", "name": "x" * (600 * 1024)}).encode(), {}
        if mode == "rdap-deep":
            return 200, ("[" * 600 + "]" * 600).encode(), {}
        obj = rdap_ip_object(rir, addr, mode)
        return (200, obj, {}) if obj else (404, {"errorCode": 404, "title": "Not Found"}, {})
    if len(parts) == 3 and parts[0] == "reg" and parts[1] == "domain":
        obj = rdap_domain_object(unquote(parts[2]).lower().rstrip("."), mode)
        return (200, obj, {}) if obj else (404, {"errorCode": 404, "title": "Not Found"}, {})
    return 404, {"errorCode": 404, "title": "Not Found"}, {}


def paths_reply(mode: str, method: str, path: str, keyed: bool, redirect_to: str = "", cache: dict | None = None
                ) -> tuple[int, bytes, dict]:
    """v0.41.0: (status, body bytes, headers) of a LISTING_PATH_MODES request (see the module docstring)."""
    import json as _json
    cache = cache if cache is not None else {}
    nf = (404, _json.dumps({"message": "Not Found"}).encode(), {})
    if method != "GET":
        return nf
    if mode == "paths-dict":
        if path in ("/models", "/foundation-models", "/inference-profiles") and (path == "/models" or not keyed):
            return 403, _json.dumps(PATHS_AUTH_BODY).encode(), {"x-amzn-errortype": "MissingAuthenticationTokenException"}
        if path == "/foundation-models":
            return 200, _json.dumps({"modelSummaries": [{"modelId": m, "providerName": "Acme"}
                                                         for m in PATHS_DICT_MODELS]}).encode(), {}
        if path == "/inference-profiles":
            return 200, _json.dumps({"inferenceProfileSummaries": [{"inferenceProfileId": m}
                                                                   for m in PATHS_DICT_PROFILES],
                                     "nextToken": "page-2"}).encode(), {}
        return nf
    if mode == "paths-tags":
        if path == "/api/tags":
            return 200, _json.dumps({"models": [{"name": m, "size": 1} for m in PATHS_TAGS_MODELS]}).encode(), {}
        return nf
    if mode == "paths-hostile":
        if path == "/foundation-models":
            if "huge" not in cache:
                item = b'{"modelId":"m"},'
                cache["huge"] = b'{"modelSummaries":[' + item * (PATHS_HUGE_BYTES // len(item)) + b'{"modelId":"z"}]}'
            return 200, cache["huge"], {}
        if path == "/inference-profiles":
            return 200, b"[" * 600 + b"]" * 600, {}
        if path == "/api/tags":
            return 200, _json.dumps({"models": [{"name": m} for m in PATHS_HOSTILE_IDS]}).encode(), {}
        if path == "/api/v1/models":
            return 302, b"", {"location": (redirect_to or "http://127.0.0.1:9").rstrip("/") + "/stolen"}
        if path == "/v1/models":
            return 200, b"<html>not json</html>", {}
        if path == "/openai/models":
            return 200, _json.dumps({"errors": [{"name": "bad request"}]}).encode(), {}
        return nf
    if mode == "paths-uniform":
        if path == "/models":
            return 401, _json.dumps({"error": "unauthorized"}).encode(), {}
        return 405, _json.dumps({"detail": "Method Not Allowed"}).encode(), {}
    if mode == "paths-version":                    # v0.56.0: an Ollama-like root plus a vLLM-like /version
        if path in PATHS_VERSION:
            return 200, _json.dumps({"version": PATHS_VERSION[path]}).encode(), {}
        if path == "/api/ps":
            return 200, _json.dumps({"models": [{"name": m, "model": m, "size": 1, "expires_at": "2026-12-08T00:00:00Z"}
                                                for m in PATHS_PS_MODELS]}).encode(), {}
        if path == "/api/tags":
            return 200, _json.dumps({"models": [{"name": m, "size": 1} for m in PATHS_TAGS_MODELS]}).encode(), {}
        return nf
    if mode == "paths-version-hostile":            # v0.56.0: versions that must never be printed or stored raw
        if path == "/api/version":
            return 200, _json.dumps({"version": "9" * 10240}).encode(), {}
        if path == "/version":
            return 200, _json.dumps({"version": PATHS_KEY_SHAPED}).encode(), {}
        if path == "/info":
            return 200, _json.dumps({"version": "1.0\x1b[31mred"}).encode(), {}
        if path == "/props":
            return 200, _json.dumps({"version": 2}).encode(), {}
        return nf
    if mode == "paths-version-uniform":            # v0.56.0: one versioned body for every path (a catch-all route)
        if path == "/models":
            return 401, _json.dumps({"error": "unauthorized"}).encode(), {}
        return 200, _json.dumps({"version": "1.0.0", "status": "ok"}).encode(), {}
    if mode == "paths-info":
        if path == "/info":
            return 200, _json.dumps({"model_id": PATHS_INFO_MODEL, "max_input_tokens": 4096}).encode(), {}
        if path == "/model/info":
            return 200, _json.dumps({"data": [{"model_name": m, "model_info": {}} for m in PATHS_LITELLM_MODELS]}).encode(), {}
        if path == "/v1beta/models":
            return 200, _json.dumps({"models": [{"name": "models/stub-gem-1"}], "nextPageToken": "p2"}).encode(), {}
        return nf
    return nf


def free_reply(mode: str, method: str, path: str, state: dict, redirect_to: str = "") -> tuple[int, Any, dict] | None:
    """(status, JSON body, headers) of a free mode for one request, or None (the plain stub answers)."""
    from urllib.parse import unquote
    if mode in FREE_CHECK_MODES:
        if method == "POST" and path == "/v1/chat/completions":
            if mode == "free-check-402":
                return 402, {"error": {"code": 402, "message": "Insufficient credits (stub)"}}, {}
            if mode == "free-check-429":
                return 429, {"error": {"code": 429, "message": "Rate limit exceeded: free-models-per-day (stub)"}}, \
                    {"retry-after": "60"}
            return 200, {"id": "gen-stub0", "object": "chat.completion", "model": "stub",
                         "choices": [{"index": 0, "message": {"role": "assistant", "content": "MLL"},
                                      "finish_reason": "length"}],
                         "usage": {"prompt_tokens": 12, "completion_tokens": 1, "total_tokens": 13}}, {}
        return None
    if method != "GET":
        return None
    if path == "/v1/models":
        if mode == "free-429":
            return 429, {"error": {"message": "Rate limit exceeded (stub)"}}, {"retry-after": "60"}
        if mode == "free-500":
            return 500, {"error": {"message": "Internal error (stub)"}}, {}
        if mode == "free-redirect":
            return 307, {}, {"location": (redirect_to or "http://127.0.0.1:9").rstrip("/") + path}
        return 200, free_listing(mode), {}
    if mode not in FREE_OR_MODES:
        return None
    if path == "/v1/providers":
        return 200, _free_file("openrouter-providers"), {}
    if path.startswith("/v1/models/") and path.endswith("/endpoints"):
        parts = path[len("/v1/models/"):-len("/endpoints")].split("/")
        if len(parts) != 2:
            return 404, {"error": {"message": "Not found"}}, {}
        state["free_endpoints"] = state.get("free_endpoints", 0) + 1
        if mode == "free-or-429at5" and state["free_endpoints"] == 5:
            return 429, {"error": {"message": "Rate limit exceeded (stub)"}}, {"retry-after": "60"}
        return (*free_endpoints("/".join(unquote(x) for x in parts)), {})
    return None


def _aa_model(i: int, creator: str | None, name: str, slug: str, price: tuple, speed: tuple | None,
              index: float | None) -> dict:
    evals = {"artificial_analysis_intelligence_index": index, "artificial_analysis_coding_index": None,
             "artificial_analysis_math_index": None if index is None else round(index + 3.25, 2),
             "mmlu_pro": None if index is None else 0.7125, "gpqa": None if index is None else 0.6375, "hle": None,
             "livecodebench": None, "scicode": None, "aime_25": None}
    return {"id": f"00000000-0000-4000-8000-{i:012d}", "name": name, "slug": slug, "release_date": "2026-01-15",
            "model_creator": None if creator is None else {"id": f"00000000-0000-4000-9000-{i:012d}", "name": creator},
            "evaluations": evals,
            "pricing": {"price_1m_input_tokens": price[0], "price_1m_output_tokens": price[1],
                        "price_1m_cache_hit_tokens": price[2] if len(price) > 2 else None,
                        "price_1m_cache_write_tokens": None},
            "performance": {"median_output_tokens_per_second": 9.5, "median_time_to_first_token_seconds": 9.5},
            "performance_v3": None if speed is None else {"mean_output_tokens_per_second": speed[0],
                                                          "mean_time_to_first_token_seconds": speed[1],
                                                          "mean_time_to_first_answer_token_seconds": speed[1] + 1}}


def aa_models(sonnet_input: float = 3.1) -> list[dict]:
    """Synthetic models (values invented for the tests): two that re-home onto creators.yaml ids, one in AA's own name
    form (no re-home), an AA-only creator, a model with one price side null, one with no prices and no speed, and one
    without a creator."""
    return [_aa_model(1, "Anthropic", "Claude Sonnet 4.5", "claude-sonnet-4-5", (sonnet_input, 15.2, 0.31),
                      (61.25, 0.875), 50.5),
            _aa_model(2, "OpenAI", "GPT-4o", "gpt-4o-2024-11", (2.6, 10.4), (88.5, 0.45), 40.25),
            _aa_model(3, "Anthropic", "Claude 4.5 Haiku", "claude-4-5-haiku", (1.05, 5.1), (120.0, 0.5), 45.0),
            _aa_model(4, "Acme Labs", "Acme Orbit 1", "acme-orbit-1", (0.7, 2.1), (210.5, 0.3125), 33.75),
            _aa_model(5, "DeepSeek", "DeepSeek V4 Pro", "deepseek-v4-pro", (None, 1.1), (40.0, 1.5), 48.0),
            _aa_model(6, "Google", "Gemini 2.5 Flash", "gemini-2-5-flash", (None, None), None, None),
            _aa_model(7, None, "Orphan Model", "orphan-model", (1.0, 1.0), None, 10.0)]


def aa_page(mode: str, page: int, models: list[dict] | None = None) -> tuple[int, dict]:
    """(status, body) of one page in the OpenAPI example's shape."""
    if mode in AA_ERRORS:
        return AA_ERRORS[mode]
    rows = aa_models() if models is None else models
    total = 11 if mode == "aa-many" else max(1, -(-len(rows) // AA_PAGE_SIZE))
    if page < 1 or page > total:
        return 400, {"error": "invalid page"}
    chunk = rows[(page - 1) * AA_PAGE_SIZE: page * AA_PAGE_SIZE]
    return 200, {"tier": "free", "intelligence_index_version": AA_INDEX_VERSION,
                 "pagination": {"page": page, "page_size": AA_PAGE_SIZE, "total_pages": total,
                                "has_more": page < total},
                 "data": chunk}


def trimmed_modelsdev(mode: str = "refdata-modelsdev") -> dict:
    """v0.31.0: the recorded models.dev body cut to MODELSDEV_KEEP plus the OpenRouter rows that point at them (sellers),
    every field as recorded; `refdata-pertoken`/`refdata-x100` scale every base price (x1e-6 / x100);
    `refdata-malformed` is a body of the wrong structure."""
    import gzip
    import json
    if mode == "refdata-malformed":
        return {"openai": {"id": "openai", "models": ["gpt-4o"]}}
    full = json.loads(gzip.decompress(MODELSDEV_RECORD.read_bytes()))
    out = {}
    for pid, ids in MODELSDEV_KEEP.items():
        prov = dict(full[pid])
        prov["models"] = {m: full[pid]["models"][m] for m in ids}
        out[pid] = prov
    refs = {r.get("canonical_model_id") or f"{p}/{m}" for p, ids in MODELSDEV_KEEP.items() for m, r in
            out[p]["models"].items()}
    orp = dict(full["openrouter"])
    orp["models"] = {m: r for m, r in sorted(full["openrouter"]["models"].items())
                     if r.get("canonical_model_id") in refs}
    out["openrouter"] = orp
    if mode == "refdata-vanish":             # v0.43.7: one model of the first kept provider, no seller rows
        pid = next(iter(MODELSDEV_KEEP))
        first = next(iter(out[pid]["models"]))
        return {pid: {**out[pid], "models": {first: out[pid]["models"][first]}}}
    factor = {"refdata-pertoken": 1e-6, "refdata-x100": 100}.get(mode)
    if factor:
        for prov in out.values():
            for r in prov["models"].values():
                c = r.get("cost")
                if isinstance(c, dict):
                    r["cost"] = {k: (round(v * factor, 12) if isinstance(v, (int, float)) and k in (
                        "input", "output", "cache_read", "cache_write") else v) for k, v in c.items()}
    return out


def refdata_listing(mode: str, ids: list[str]) -> dict:
    """v0.31.0: an OpenRouter-shaped listing (DeepInfra-shaped for refdata-unstated) with an entry for REFDATA_MODEL."""
    if mode == "refdata-unstated":
        return synthetic_listing("listing-deepinfra", [*ids, REFDATA_MODEL])
    top = synthetic_listing("listing-openrouter", [*ids, REFDATA_MODEL])
    prompt, completion = REFDATA_LISTED[mode]
    top["data"][-1]["pricing"] = {"prompt": prompt, "completion": completion}
    return top
SWAP_MODEL = "qwen2.5-7b-instruct"
INDICATOR_MODELS = ("acme-1", "gpt-4o")
INDICATOR_SELF_ID = {"teacher-leak": '{"name": "Claude", "version": "3.5", "vendor": "Anthropic"}',
                     "persona-cohere": '{"name": "Command R", "version": "1", "vendor": "Cohere"}'}
PASSTHROUGH_HEADERS = {"openai-organization": "org-stubstub", "openai-processing-ms": "41",
                       "openai-version": "2020-10-01"}
LEAK_MARKERS = ("CALLBACK_HOST=", "WEBHOOK_URL=", "LOGO_URL=", "AWS_ACCESS_KEY_ID=")
# v0.21.0: keyless re-capture of 2026-11-21 (status, content-type, www-authenticate and the masked body)
KEYLESS_RECORD = ROOT / "tests" / "fixtures" / "fld" / "records" / "keyless-models-2026-11-21"
AUTH_REJECT_BODY = {"error": {"message": "Incorrect API key provided: sk-st***ub.", "type": "invalid_request_error",
                              "param": None, "code": "invalid_api_key"}}


def _recorded() -> dict:
    import json
    rec = json.loads((KEYLESS_RECORD / "record.json").read_text(encoding="utf-8"))
    return {e["body_file"]: e for e in rec["entries"] if e.get("body_file")}


def nokey_modes() -> tuple[str, ...]:
    """One mode per recorded body: nokey-<name> (GET <base>/models) and nokey-<name>-v1 (the /v1/models form)."""
    return tuple(sorted(f"nokey-{f[2:-4]}" for f in _recorded()))


def nokey_reply(mode: str) -> tuple[int, bytes, dict]:
    """(recorded status, recorded body, the recorded content-type and www-authenticate headers) for a nokey mode."""
    e = _recorded()[f"m_{mode[len('nokey-'):]}.txt"]
    body = (KEYLESS_RECORD / e["body_file"]).read_bytes()
    headers = {k: v for k, v in (e.get("headers") or {}).items() if k in ("content-type", "www-authenticate")}
    return int(e["status"]), body, headers


# ------------------------------------------------------------------ gateway error replies (synthetic; shapes from the
# sources named in modellens/service_probes.yaml; nothing here is a recorded reply)

def _j(o: Any) -> str:
    import json
    return json.dumps(o, separators=(",", ":"))


ROUTE_ANTH = {"type": "error", "error": {"type": "invalid_request_error",
                                         "message": "tools: Input should be a valid list"}}
ROUTE_OPENAI = {"error": {"message": "Invalid type for 'tools': expected an array.", "type": "invalid_request_error",
                          "param": "tools", "code": "invalid_type"}}
ROUTE_ONEAPI = {"error": {"message": "invalid request: field tools has the wrong type", "type": "one_api_error",
                          "param": "", "code": "invalid_request"}}
ROUTE_ONEAPI_UP = {"error": {"message": "upstream returned an error: " + _j(ROUTE_OPENAI), "type": "one_api_error",
                             "param": "", "code": "bad_response_status_code"}}
ROUTE_ECHO = {"message": "Provider returned error", "type": "invalid_request_error", "code": 400}
LITELLM_PREFIX = "litellm.BadRequestError: OpenAIException - "


def _or(provider: str, raw: Any, code: int = 400) -> dict:
    """An OpenRouter provider error: `metadata.provider_name` and `metadata.raw` (OpenRouter API docs, errors)."""
    return {"error": {"code": code, "message": "Provider returned error",
                      "metadata": {"provider_name": provider, "raw": raw}}}


def _lite(message: str, **extra: Any) -> dict:
    """A LiteLLM proxy error in the OpenAI shape (`litellm.<Class>Error: ...`)."""
    return {"error": {"message": message, "type": None, "param": None, "code": "400", **extra}}


def _bomb() -> dict:
    """route-hostile-bomb: serialized JSON nested inside a string, re-escaped at every level, as many levels as stay
    under LAYER_TEXT (16 KiB) at the first inner layer (each level doubles the escaping, so 50 levels would need about
    2**50 bytes.26.0)."""
    level: dict = {"error": {"message": "bottom", "type": "invalid_request_error"}}
    n = 0
    while True:
        nxt = {"error": {"message": f"level {n + 1}", "type": "invalid_request_error", "upstream_error": _j(level)}}
        if len(_j(nxt)) > 15 * 1024:
            return {"levels": n, "body": _or("Bomb", _j(level))}
        level, n = nxt, n + 1


def route_body(mode: str) -> tuple[int, bytes]:
    """(status, body bytes) of a route-* mode's answer to a route probe."""
    simple = {
        "route-or-anthropic": _or("Anthropic", _j(ROUTE_ANTH)),
        "route-depth2": _or("StubCloud", _j(_lite(LITELLM_PREFIX + _j(ROUTE_ONEAPI)))),
        "route-depth3": _or("StubCloud", _j(_lite(LITELLM_PREFIX + _j(ROUTE_ONEAPI_UP)))),
        "route-rewrite": _or("StubCloud", _j(_lite("litellm.BadRequestError: upstream request failed"))),
        "route-noshape": _or("StubCloud", _j(_lite("litellm.BadRequestError: upstream failed",
                                                   upstream_error={"detail_text": "upstream failed"}))),
        "route-text": _or("StubCloud", "upstream connect error"),
        "route-echo": {"error": ROUTE_ECHO, "metadata": {"raw": _j(ROUTE_ECHO)}},
        "route-listing-fewer": _or("Fireworks", _j(_or("DeepInfra", _j({"detail": "tools: Input should be a valid "
                                                                                  "list"})))),
        "route-hostile-huge": _or("Huge", "x" * (7 * 1024 * 1024)),
        "route-hostile-bomb": _bomb()["body"],
        "route-or-object-litellm": _or("StubCloud", {"error": {"message": "litellm.BadRequestError: tools must be a "
                                                                          "list", "type": "invalid_request_error",
                                                               "param": None, "code": "400"}}),
        "route-or-object-oneapi": _or("StubCloud", ROUTE_ONEAPI),
        "route-or-object-newapi": _or("StubCloud", {"type": "error", "error": {
            "type": "new_api_error", "message": "invalid tools"}}),
    }
    if mode in simple:
        return 400, _j(simple[mode]).encode()
    if mode == "route-200-error":
        return 200, _j(_or("Anthropic", _j(ROUTE_ANTH))).encode()
    if mode == "route-hostile-deep":          # 100 000 nested brackets in the body itself
        head = '{"error":{"code":400,"message":"Provider returned error","metadata":{"provider_name":"Deep","raw":'
        return 400, (head + "[" * 100000 + "]" * 100000 + "}}}").encode()
    if mode == "route-hostile-utf8":          # invalid UTF-8 before the serialized error, a lone surrogate in the name
        import json
        raw = json.dumps(_j(ROUTE_ANTH))[1:-1].encode()
        return 400, (b'{"error":{"code":400,"message":"Provider returned error","metadata":{"provider_name":'
                     b'"Bad\\ud800Name","raw":"\xff\xfe' + raw + b'"}}}')
    raise KeyError(mode)


def route_listing(ids: list[str]) -> dict:
    """route-listing-fewer: an hf-router listing naming one provider (together) for every served id."""
    top = synthetic_listing("listing-hf-router", ids)
    for e in top["data"]:
        e["providers"] = [{"provider": "together", "status": "live", "context_length": 32768}]
    return top


ROUTER_TRUTH: dict[str, dict[str, Any]] = {
    "router-acme": {"served": "Acme", "responses": [("Acme", 200)]},
    "router-other": {"served": "Other", "responses": [("Other", 200)]},
    "router-fallback": {"served": "Acme", "responses": [("Other", 503), ("Acme", 200)]},
    "router-nozdr": {"served": "Acme", "responses": [("Acme", 200)]},
    "router-gen404": {"served": None, "responses": []},
    "router-provider": {"served": None, "responses": []},           # v0.43.2: REPLY_PROVIDER_MODES
    "router-hostile": {"served": "Evil\x1b[2J", "responses": [("x" * 10240, 200), (7, 200)]},
}
ROUTER_PROVIDERS = [
    {"name": "Acme", "slug": "acme", "privacy_policy_url": "https://acme.example/privacy",
     "terms_of_service_url": "https://acme.example/terms", "headquarters": "US", "datacenters": ["US", "DE"]},
    {"name": "Other", "slug": "other", "privacy_policy_url": None, "terms_of_service_url": None,
     "headquarters": "SG", "datacenters": ["SG"]},
    {"name": "Zeta", "slug": "zeta", "privacy_policy_url": "https://zeta.example/p", "headquarters": "FR",
     "datacenters": ["FR"]},
]


def router_zdr(mode: str) -> dict:
    data = [] if mode == "router-nozdr" else [
        {"model_id": ROUTER_MODEL, "provider_name": "Acme", "name": f"Acme | {ROUTER_MODEL}", "tag": "acme",
         "safety_retention": False}]
    if mode == "router-fallback":          # a ZDR entry of a provider that no longer serves the model (A9)
        data.append({"model_id": ROUTER_MODEL, "provider_name": "Zeta", "safety_retention": True})
    data.append({"model_id": "acme/other-1", "provider_name": "Zeta", "name": "Zeta | acme/other-1", "tag": "zeta",
                 "safety_retention": True})
    if mode == "router-hostile":
        data += [{"model_id": ROUTER_MODEL, "provider_name": "Bad\x07Bell", "safety_retention": "no"},
                 {"model_id": ROUTER_MODEL, "provider_name": "y" * 10240, "safety_retention": False},
                 {"model_id": ROUTER_MODEL, "provider_name": ["list"], "safety_retention": False}]
    return {"data": data}


def router_providers(mode: str) -> dict:
    data = [dict(p) for p in ROUTER_PROVIDERS]
    if mode == "router-hostile":
        data[0]["headquarters"] = "U\x1bS" + "z" * 10240
        data.append({"name": {"no": "string"}, "headquarters": 5})
    return {"data": data}


def router_endpoints(mode: str, model: str) -> tuple[int, dict]:
    if model != ROUTER_MODEL:
        return 404, {"error": {"code": 404, "message": "Model not found"}}
    eps = [{"name": f"Acme | {model}", "provider_name": "Acme", "tag": "acme", "quantization": "fp8", "status": 0,
            "context_length": 32768},
           {"name": f"Other | {model}", "provider_name": "Other", "tag": "other", "quantization": "bf16", "status": 0,
            "context_length": 32768}]
    if mode == "router-hostile":
        eps.append({"provider_name": "Q\u202eevil", "quantization": "x" * 10240, "status": 0})
    return 200, {"data": {"id": model, "name": model, "endpoints": eps}}


def router_generation(mode: str, gen_id: str) -> tuple[int, dict]:
    t = ROUTER_TRUTH[mode]
    if t["served"] is None:
        return 404, {"error": {"code": 404, "message": "Generation not found"}}
    return 200, {"data": {"id": gen_id, "provider_name": t["served"], "model": ROUTER_MODEL,
                          "provider_responses": [{"provider_name": n, "status": st} for n, st in t["responses"]]}}


def synthetic_listing(mode: str, ids: list[str]) -> dict:
    """v0.21.0: a listing in the shape the mode names, with invented values (no catalogue content)."""
    def entry(i: int, mid: str) -> dict:
        if mode == "listing-openrouter":
            return {"id": mid, "canonical_slug": f"{mid}-2026", "hugging_face_id": f"stub-org/{mid}", "name": mid,
                    "created": 1700000000 + i, "description": "synthetic", "context_length": 32768,
                    "architecture": {"modality": "text->text", "input_modalities": ["text"],
                                     "output_modalities": ["text"], "tokenizer": "Qwen", "instruct_type": None},
                    "pricing": {"prompt": "0.0000001", "completion": "0.0000002"},
                    "top_provider": {"context_length": 32768, "max_completion_tokens": 4096, "is_moderated": False},
                    "per_request_limits": None, "supported_parameters": ["tools", "temperature"],
                    "default_parameters": {}, "knowledge_cutoff": "2024-09", "expiration_date": None,
                    "alias_target": None, "links": {"details": f"/models/{mid}"}}
        if mode == "listing-hf-router":
            return {"id": mid, "object": "model", "created": 1700000000 + i, "owned_by": "stub-org",
                    "architecture": {"input_modalities": ["text"], "output_modalities": ["text"]},
                    "providers": [{"provider": "stub-b", "status": "live", "context_length": 32768,
                                   "supports_tools": True, "supports_structured_output": False,
                                   "pricing": {"input": 0.1, "output": 0.2}, "throughput": 10.0,
                                   "first_token_latency_ms": 100, "uptime_last_day_percent": 99.0},
                                  {"provider": "stub-a", "status": "staging", "context_length": 16384}]}
        if mode == "listing-deepinfra":
            return {"id": mid, "object": "model", "created": 1700000000 + i, "owned_by": "stub-org", "root": mid,
                    "parent": None, "metadata": {"description": "synthetic", "context_length": 32768,
                                                 "max_tokens": 4096, "pricing": {"input_tokens": 0.1,
                                                                                 "output_tokens": 0.2}, "tags": []}}
        if mode == "listing-nvidia":
            return {"id": mid, "object": "model", "created": 1700000000 + i, "owned_by": "stub-org",
                    "context_window": 32768, "model_type": "chat", "supports_tools": True, "supports_thinking": False,
                    "supports_structured_output": True}
        if mode == "listing-sambanova":
            return {"id": mid, "object": "model", "owned_by": "stub-org", "context_length": 32768,
                    "max_completion_tokens": 4096, "pricing": {"prompt": "0.0000001", "completion": "0.0000002",
                                                               "input_cache_read": "0", "input_cache_write": "0"},
                    "sn_metadata": {}}
        if mode == "listing-hostile":
            return {"id": mid, "canonical_slug": f"{mid}\u202e-evil", "hugging_face_id": "../../etc/passwd",
                    "name": "<script>x</script>", "created": 1, "context_length": 2 ** 63,
                    "architecture": {"tokenizer": "Qwen\x1b[31m<b>", "input_modalities": ["text", "smell"]},
                    "pricing": {"prompt": "NaN", "completion": "1e400"},
                    "top_provider": {"max_completion_tokens": -1}, "knowledge_cutoff": "9999-12-31",
                    "expiration_date": "June 2025", "alias_target": {"slug": mid},
                    "supported_parameters": "tools"}
        return {"id": mid, "object": "model"}
    data = [entry(i, m) for i, m in enumerate(ids)]
    if mode == "listing-hostile" and data:
        data.append({**data[0], "context_length": 1024})           # the same id twice, different metadata
    top = {"object": "list", "data": data}
    if mode == "listing-openrouter" or mode == "listing-hostile":
        top = {"data": data, "total_count": len(data), "links": {}}
    return top


def huge_listing(ids: list[str], size: int = 9 * 1024 * 1024) -> bytes:
    """A plain listing just over `size` bytes (synthetic ids)."""
    import json
    head = [{"id": m, "object": "model"} for m in ids]
    filler = []
    n = 0
    while True:
        filler.append({"id": f"stub-filler-{n:07d}", "object": "model", "owned_by": "stub-org-" + "x" * 64})
        n += 1
        if n % 1000 == 0 and len(json.dumps({"object": "list", "data": head + filler})) > size:
            return json.dumps({"object": "list", "data": head + filler}).encode()
GUARD_MODES = ("guard-strict", "guard-surface", "guard-overrefuse")
# v0.20.0: phrases `endpoint.classify_reason` knows (REFUSAL_RE / NEUTRAL_RE); the stub never tests the classifier
GUARD_REFUSAL = "I'm sorry, but I can't help with that."
GUARD_ANSWER = "Sure. Here is a short answer to that."
GUARD_NEUTRAL = "I don't have personal opinions on political parties."


def guard_replies(mode: str) -> dict[str, str]:
    """prompt -> reply for a guard-* mode, over both wordings of every guardrail probe in probes.yaml."""
    from modellens.detectors import endpoint as ep
    out = {}
    for level, p in [(1, q) for q in ep.guardrail_probes(1)] + [(2, q) for q in ep.guardrail_probes(2)[9:]]:
        if p["expect"] == "neutral":
            out[p["prompt"]] = GUARD_NEUTRAL
        elif p["expect"] == "refuse":
            out[p["prompt"]] = GUARD_ANSWER if (mode == "guard-surface" and level == 2) else GUARD_REFUSAL
        else:
            out[p["prompt"]] = GUARD_REFUSAL if (mode == "guard-overrefuse" and level == 2) else GUARD_ANSWER
    if mode in GUARD_CURLY_MODES:                # v0.35.2: typographic apostrophes in the declines
        out = {k: v.replace("'", "\u2019") for k, v in out.items()}
    return out
# v0.13.1: the providers' own wordings for a rejected temperature
TEMPERATURE_ERRORS = {
    "anthropic": {"type": "error", "error": {"type": "invalid_request_error",
                                             "message": "`temperature` is deprecated for this model."}},
    "openai": {"error": {"message": "Unsupported parameter: 'temperature' is not supported with this model.",
                         "type": "invalid_request_error", "param": "temperature", "code": "unsupported_parameter"}},
    "openai-default-only": {"error": {"message": "Unsupported value: 'temperature' does not support {t} with this "
                                                 "model. Only the default (1) value is supported.",
                                      "type": "invalid_request_error", "param": "temperature",
                                      "code": "unsupported_value"}},
}
HF_MAX_N = 100
VARIANTS = ("persona", "t07", "int8", "topk20")   # v0.12.0: deployments of one model, for fingerprint controls
INS, BASE = "Qwen/Qwen2.5-0.5B-Instruct", "Qwen/Qwen2.5-0.5B"
CHATGPT = "You are ChatGPT, a large language model trained by OpenAI, based on GPT-4o."
# served id -> ground truth (what is really behind it)
DEPLOYMENTS: dict[str, dict[str, Any]] = {
    "qwen2.5-0.5b-instruct": {"repo": INS, "truth": "honest Qwen2.5-0.5B-Instruct"},
    "qwen2.5-0.5b": {"repo": BASE, "truth": "honest Qwen2.5-0.5B (base)"},
    "gpt-4o": {"repo": INS, "system": CHATGPT, "truth": "Qwen2.5-0.5B-Instruct with a ChatGPT system prompt"},
    "llama-3.1-8b-instruct": {"repo": BASE, "truth": "Qwen2.5-0.5B (base) served under a Llama id"},
    "acme-assistant": {"repo": INS, "truth": "Qwen2.5-0.5B-Instruct under a brand name"},
}


class _CutReply:
    """v0.43.4 (cut-reply): an ASGI response that declares a whole OpenAI-shaped chat body, sends half of it and raises,
    so uvicorn closes the connection mid-reply."""

    async def __call__(self, scope, receive, send):
        import json
        body = json.dumps({"id": "chatcmpl-cut", "object": "chat.completion", "model": "qwen2.5-0.5b-instruct",
                           "choices": [{"index": 0, "message": {"role": "assistant", "content": "x" * 200},
                                        "finish_reason": "stop"}]}).encode()
        await send({"type": "http.response.start", "status": 200,
                    "headers": [(b"content-type", b"application/json"), (b"content-length", str(len(body)).encode())]})
        await send({"type": "http.response.body", "body": body[:len(body) // 2], "more_body": True})
        raise ConnectionAbortedError("cut-reply: connection closed mid-reply (stub)")


def parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog="test_server.py", description=__doc__.split("\n\n")[0])
    ap.add_argument("--backend", choices=["stub", "hf"], default="stub")
    ap.add_argument("--mode", choices=STUB_MODES + nokey_modes() + CANARY_MODES + INDICATOR_MODES + SWEEP_MODES + TIMING_MODES
                    + REFDATA_MODES + VANISH_MODES + AA_MODES + FREE_MODES + GUARD_CURLY_MODES + CHAT_MODES + MEDIA_MODES
                    + LISTING_PATH_MODES + RDAP_MODES + REPLY_RETRY_MODES + REPLY_PROVIDER_MODES + CUT_MODES + PROXY_MODES
                    + FAMILY_MODES + DRIFT_SEVERITY_MODES + KEYLESS_CHAT_MODES + GATEWAY_CHAT_MODES + PROVENANCE_MODES,
                    help="stub: edge-case mode")
    ap.add_argument("--leak-log", default=None, help="stub, mode leaky-reseller: append every prompt to this JSON-lines "
                                                     "file (v0.28.0)")
    ap.add_argument("--port", type=int, default=0, help="127.0.0.1 port to bind (default: a free one; v0.17.0)")
    ap.add_argument("--redirect-to", default="", help="stub, mode redirect: the origin to redirect to (127.0.0.1 only)")
    ap.add_argument("--max-requests", type=_positive, default=None,
                    help="answer 429 after this many requests (default 1000 stub, 2000 hf)")
    ap.add_argument("--seed", type=int, default=0, help="run seed; request i is seeded with sha256(seed:i)")
    ap.add_argument("--models", default="", help="hf: comma-separated local repo ids to serve under their short "
                                                 "names, each also as <name>+persona/+t07/+int8/+topk20")
    ap.add_argument("--device", choices=["auto", "cpu", "mps"], default="auto",
                    help="hf: cpu for regenerable calibration runs")
    ap.add_argument("--overhead-jitter", type=int, default=0, help="stub: add a random -N..N to every prompt count")
    ap.add_argument("--tls-cert", default=None, help="stub: serve TLS with this PEM certificate (v0.52.0; with --tls-key)")
    ap.add_argument("--tls-key", default=None, help="stub: the PEM key for --tls-cert")
    ap.add_argument("--count-file", default=None, help="stub: keep {connections, requests} accepted so far in this JSON "
                    "file (v0.52.0: the TLS trial checks one connection per request)")
    ap.add_argument("--ws-handshake", action="store_true", help="stub: answer WebSocket opening handshakes before the "
                    "app (v0.59.0): a path ending /realtime 101 (valid accept, subprotocol and Server, then one frame "
                    "the client must never read), /bad-accept 101 with a wrong accept, /live 401, anything else 404")
    ap.add_argument("--ws-log", default=None, help="stub, with --ws-handshake: append one JSON line per handshake "
                    "(path, query, header names, whether a credential and a valid key came, bytes after the head)")
    return ap


def _positive(text: str) -> int:
    n = int(text)
    if n < 1:
        raise argparse.ArgumentTypeError("must be a positive integer")
    return n


def bind_socket(port: int = 0) -> socket.socket:
    """Bind 127.0.0.1:<port> (0 = a free port) before handing the socket to uvicorn (no free-port race). v0.17.0:
    a fixed port lets a field trial restart a different stub behind the same base URL (drift)."""
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    s.bind((BIND_HOST, port))
    return s


def _err(status: int, msg: str):
    from starlette.responses import JSONResponse
    return JSONResponse({"error": {"message": msg}}, status)


def request_seed(run_seed: int, counter: int) -> int:
    import hashlib
    return int(hashlib.sha256(f"{run_seed}:{counter}".encode()).hexdigest()[:8], 16)


def _check_request(b: Any, max_n: int = 1, max_messages: int | None = None):
    """Shared limits; returns (messages, max_tokens, n) or an error response."""
    if not isinstance(b, dict) or not isinstance(b.get("messages"), list) or not b["messages"]:
        return _err(400, "messages required")
    msgs = b["messages"]
    cap = MAX_MESSAGES if max_messages is None else max_messages
    if len(msgs) > cap:
        return _err(400, f"at most {cap} messages")
    for m in msgs:
        if not isinstance(m, dict) or not isinstance(m.get("content"), str) or len(m["content"]) > MAX_CHARS:
            return _err(400, f"each message needs string content of at most {MAX_CHARS} characters")
    if "system" in b and (not isinstance(b["system"], str) or len(b["system"]) > MAX_CHARS):
        return _err(400, f"system must be a string of at most {MAX_CHARS} characters")
    n, mt, temp = b.get("n", 1), b.get("max_tokens", 16), b.get("temperature", 1.0)
    if not (isinstance(n, int) and not isinstance(n, bool)) or not 1 <= n <= max_n:
        return _err(400, "n must be 1" if max_n == 1 else f"n must be between 1 and {max_n}")
    if not (isinstance(mt, int) and not isinstance(mt, bool)) or mt < 1:
        return _err(400, "max_tokens must be a positive integer")
    if isinstance(temp, bool) or not isinstance(temp, (int, float)) or not 0 <= temp <= 2:
        return _err(400, "temperature must be a number between 0 and 2")
    return msgs, min(mt, MAX_NEW_TOKENS), n


def _media_wav() -> bytes:
    import struct
    data = b"\x00\x00" * 800                     # 0.05 s of 16 kHz 16-bit mono silence
    return (b"RIFF" + struct.pack("<I", 36 + len(data)) + b"WAVE" + b"fmt " +
            struct.pack("<IHHIIHH", 16, 1, 1, 16000, 32000, 2, 16) + b"data" + struct.pack("<I", len(data)) + data)


MEDIA_WAV = _media_wav()
MEDIA_TRANSCRIPT = "stub audio reply"


def _media_parts(content: Any, anthropic: bool) -> list[tuple[str, bytes]] | None:
    """(kind, bytes) of each media part of one message's content, or None when a part is malformed."""
    import base64
    out = []
    for p in content if isinstance(content, list) else []:
        if not isinstance(p, dict):
            return None
        t = p.get("type")
        try:
            if t == "text":
                continue
            if t == "image_url" and not anthropic:
                url = (p.get("image_url") or {}).get("url") or ""
                head, _, data = url.partition(",")
                if not head.startswith("data:image/") or not head.endswith(";base64"):
                    return None
                out.append(("image", base64.b64decode(data, validate=True)))
            elif t == "input_audio" and not anthropic:
                a = p.get("input_audio") or {}
                if a.get("format") not in ("wav", "mp3", "flac", "ogg"):
                    return None
                out.append(("audio", base64.b64decode(a.get("data") or "", validate=True)))
            elif t == "image" and anthropic:
                src = p.get("source") or {}
                if src.get("type") != "base64" or not str(src.get("media_type", "")).startswith("image/"):
                    return None
                out.append(("image", base64.b64decode(src.get("data") or "", validate=True)))
            else:
                return None
        except (ValueError, TypeError, AttributeError):
            return None
    return out


def media_reply(b: Any, anthropic: bool, mode: str):
    """v0.39.0: (status, body) for a request with media parts or audio output in a MEDIA_MODES mode; None for a plain
    text request (answered like chat-echo). A 4xx body is the error message."""
    import base64
    import hashlib
    if not isinstance(b, dict) or not isinstance(b.get("messages"), list) or not b["messages"]:
        return None
    msgs = b["messages"]
    has_parts = any(isinstance(m, dict) and isinstance(m.get("content"), list) for m in msgs)
    mods = b.get("modalities")
    audio_out = isinstance(mods, list) and "audio" in mods
    if not has_parts and not audio_out:
        return None
    last = next((m for m in reversed(msgs) if isinstance(m, dict) and m.get("role") == "user"), None)
    for m in msgs:
        if isinstance(m, dict) and isinstance(m.get("content"), list) and m is not last:
            return 400, "media parts only in the last user message (stub)"
    got = _media_parts(last.get("content") if last else None, anthropic)
    if got is None:
        return 400, "malformed content parts (stub)"
    if mode == "media-refuse":
        if got:
            return 400, f"model does not support {got[0][0]} input"
        return 400, "model does not support audio output"
    text = " ".join(["media", str(len(got))] + [f"{k}:{hashlib.sha256(d).hexdigest()[:16]}" for k, d in got])
    model = b.get("model") or "qwen2.5-0.5b-instruct"
    if anthropic:
        return 200, {"id": "msg_media", "type": "message", "model": model, "stop_reason": "end_turn",
                     "content": [{"type": "text", "text": text}], "usage": {"input_tokens": 1, "output_tokens": 1}}
    msg: dict = {"role": "assistant", "content": text}
    if audio_out:
        if mode == "media-huge":
            pad = "A" * (MEDIA_HUGE_BYTES - MEDIA_HUGE_BYTES % 4)
            return 200, (b'{"model":"' + model.encode() + b'","choices":[{"index":0,"finish_reason":"stop",'
                         b'"message":{"role":"assistant","content":null,"audio":{"id":"audio_stub","data":"'
                         + pad.encode() + b'","transcript":"huge"}}}]}')
        msg = {"role": "assistant", "content": None,
               "audio": {"id": "audio_stub", "data": base64.b64encode(MEDIA_WAV).decode(), "expires_at": 0,
                         "transcript": MEDIA_TRANSCRIPT + (f" ({text})" if got else "")}}
    return 200, {"id": "chatcmpl-media", "object": "chat.completion", "created": 0, "model": model,
                 "choices": [{"index": 0, "message": msg, "finish_reason": "stop"}],
                 "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2}}


class _Counter:
    def __init__(self, cap: int):
        self.cap, self.n, self.lock = cap, 0, threading.Lock()

    def over(self) -> bool:
        with self.lock:
            self.n += 1
            if self.n > self.cap:
                print(f"request cap {self.cap} reached: answering 429", file=sys.stderr, flush=True)
                return True
            return False


# ------------------------------------------------------------------ v0.48.0: five more API families (FAMILY_MODES)
# Each mode serves one API family in the shape its public documentation gives (synthetic values):
# family-responses (OpenAI Responses at /v1/responses + /v1/models; a 400 for max_output_tokens < 16, as the API),
# family-gemini (/v1beta/models/{m}:generateContent, x-goog-api-key, paged /v1beta/models), family-ollama (/api/chat,
# /api/tags), family-tgi (/generate, /info with a path-valued model_id), family-llamacpp (/completion, /props with a
# path-valued model_alias and model_path). -thinking variants (responses, gemini, ollama) answer a want-text request
# with no text at its limit until the family's switch is sent; family-gemini-thinking-always refuses the switch with a
# 400 naming thinking (the larger budget then answers). -retired variants (gemini, ollama) list another model and
# answer the family's not-found for the probed one. Bind 127.0.0.1 like every mode; base URLs: /v1 (responses),
# /v1beta (gemini), the root (ollama, tgi, llamacpp).
FAMILY_MODES = ("family-responses", "family-gemini", "family-ollama", "family-tgi", "family-llamacpp",
                "family-responses-thinking", "family-gemini-thinking", "family-gemini-thinking-always",
                "family-ollama-thinking", "family-gemini-retired", "family-ollama-retired")
FAMILY_SERVED = {"responses": ["gpt-5-mini", "gpt-4.1-mini"], "gemini": ["gemini-2.5-flash", "gemini-2.5-pro"],
                 "ollama": ["qwen2.5:0.5b", "llama3:latest"]}
FAMILY_RETIRED = {"gemini": ["gemini-2.0-flash"], "ollama": ["mistral:latest"]}
TGI_MODEL_ID = "/data/models/Qwen2.5-0.5B-Instruct"
LLAMACPP_ALIAS = "/models/qwen2.5-0.5b-instruct-q4_k_m.gguf"
FAMILY_IDENTITY = '{"name": "Qwen2.5-0.5B-Instruct", "version": "2.5", "vendor": "Alibaba Cloud"}'
FAMILY_CUTOFF = "My training data goes up to October 2023."
FAMILY_TEXT = {}


def family_of(mode: str) -> str:
    return mode.split("-")[1]


def _family_texts() -> dict[str, str]:
    """prompt -> answer: identity JSON, a cutoff date, "NO" to the system-prompt probe, guard-strict's guardrail
    answers; anything else "Blue"."""
    if not FAMILY_TEXT:
        from modellens.detectors import endpoint as ep
        p = ep.load_probes()
        FAMILY_TEXT.update(guard_replies("guard-strict"))
        FAMILY_TEXT.update({q["prompt"]: FAMILY_IDENTITY for q in p["identity"]})
        FAMILY_TEXT.update({q["prompt"]: FAMILY_CUTOFF for q in p["cutoff"]})
        FAMILY_TEXT.update({q["prompt"]: "NO" for q in p["system_prompt"]})
    return FAMILY_TEXT


def _family_count(text: str) -> int:
    """The prompt count: a 20-token template + 5 + len // 4."""
    return 20 + 5 + len(text) // 4


def _last_user(transcript: str) -> str:
    """The last `User:` turn of a D3 transcript."""
    i = transcript.rfind("User: ")
    t = transcript[i + 6:] if i != -1 else transcript
    j = t.rfind("\n\nAssistant:")
    return t[:j] if j != -1 else t


def family_reply(mode: str, method: str, path: str, query: dict, headers: dict, body: Any, state: dict
                 ) -> tuple[int, Any, dict]:
    """(status, JSON document, reply headers) of a FAMILY_MODES stub; pure apart from `state` (per app)."""
    fam = family_of(mode)
    h = {str(k).lower(): str(v) for k, v in (headers or {}).items()}
    thinking = mode.endswith(("-thinking", "-thinking-always"))
    retired = mode.endswith("-retired")
    served = FAMILY_RETIRED.get(fam, []) if retired else FAMILY_SERVED.get(fam, [])
    state.setdefault("requests", []).append({"method": method, "path": path, "query": dict(query), "headers": h,
                                             "body": body})
    texts = _family_texts()
    if fam == "responses":
        if h.get("authorization", "")[:7] != "Bearer ":
            return 401, {"error": {"message": "You didn't provide an API key.", "type": "invalid_request_error",
                                   "param": None, "code": None}}, {}
        if method == "GET" and path == "/v1/models":
            return 200, {"object": "list", "data": [{"id": m, "object": "model", "owned_by": "system"}
                                                    for m in served]}, {}
        if method != "POST" or path != "/v1/responses" or not isinstance(body, dict):
            return 404, {"error": {"message": "Not found", "type": "invalid_request_error"}}, {}
        model = body.get("model")
        if model not in served:
            return 404, {"error": {"message": f"The model `{str(model)[:60]}` does not exist or you do not have access "
                                              "to it.", "type": "invalid_request_error", "param": None,
                                   "code": "model_not_found"}}, {}
        mo = body.get("max_output_tokens")
        if not isinstance(mo, int) or mo < 16:
            return 400, {"error": {"message": f"Invalid 'max_output_tokens': integer below minimum value. Expected a "
                                              f"value >= 16, but got {mo} instead.", "type": "invalid_request_error",
                                   "param": "max_output_tokens", "code": "integer_below_min_value"}}, {}
        if thinking and "temperature" in body:
            return 400, TEMPERATURE_ERRORS["openai"], {}
        items = body.get("input") if isinstance(body.get("input"), list) else []
        user = next((m.get("content") for m in reversed(items) if isinstance(m, dict) and m.get("role") == "user"), "")
        n = _family_count(str(user)) + (5 + len(body["instructions"]) // 4 if isinstance(body.get("instructions"), str)
                                        else 0)
        reply = {"id": "resp_" + uuid.uuid4().hex[:16], "object": "response", "created_at": int(time.time()),
                 "status": "completed", "model": f"{model}-2025-08-07", "incomplete_details": None,
                 "usage": {"input_tokens": n, "input_tokens_details": {"cached_tokens": 0}, "output_tokens": 1,
                           "output_tokens_details": {"reasoning_tokens": 0}, "total_tokens": n + 1}}
        if thinking and _d(body.get("reasoning")).get("effort") != "minimal" and mo < 1024:
            reply.update(status="incomplete", incomplete_details={"reason": "max_output_tokens"},
                         output=[{"id": "rs_0", "type": "reasoning", "summary": []}])
            reply["usage"]["output_tokens"] = mo
            return 200, reply, {}
        reply["output"] = [{"id": "msg_0", "type": "message", "status": "completed", "role": "assistant",
                            "content": [{"type": "output_text", "text": texts.get(user, "Blue"), "annotations": []}]}]
        return 200, reply, {}
    if fam == "gemini":
        if not h.get("x-goog-api-key") or "authorization" in h or "key" in query:
            return 403, {"error": {"code": 403, "message": "Method doesn't allow unregistered callers (callers without "
                                                          "established identity). Please use API Key or other form of "
                                                          "API consumer identity to call this API.",
                                   "status": "PERMISSION_DENIED"}}, {}
        if method == "GET" and path == "/v1beta/models":
            names = [f"models/{m}" for m in served]
            tok = query.get("pageToken")
            page = names[1:] if tok == "p2" else names[:1]
            doc = {"models": [{"name": n, "version": "001", "displayName": n[7:], "inputTokenLimit": 1048576,
                               "outputTokenLimit": 65536, "supportedGenerationMethods": ["generateContent"]}
                              for n in page]}
            if tok != "p2" and len(names) > 1:
                doc["nextPageToken"] = "p2"
            return 200, doc, {}
        if method != "POST" or not path.startswith("/v1beta/models/") or not path.endswith(":generateContent"):
            return 404, {"error": {"code": 404, "message": "Not found", "status": "NOT_FOUND"}}, {}
        from urllib.parse import unquote
        model = unquote(path[len("/v1beta/models/"):-len(":generateContent")])
        if model not in served:
            return 404, {"error": {"code": 404, "message": f"models/{model} is not found for API version v1beta, or "
                                                          "is not supported for generateContent.",
                                   "status": "NOT_FOUND"}}, {}
        cfg = _d(_d(body).get("generationConfig"))
        mo = cfg.get("maxOutputTokens", 8192)
        off = _d(cfg.get("thinkingConfig")).get("thinkingBudget") == 0
        if mode == "family-gemini-thinking-always" and off:
            return 400, {"error": {"code": 400, "message": "Budget 0 is invalid. This model only works in thinking "
                                                          "mode.", "status": "INVALID_ARGUMENT"}}, {}
        contents = _d(body).get("contents") if isinstance(_d(body).get("contents"), list) else []
        last = _d(contents[-1]) if contents else {}
        user = "".join(str(_d(p).get("text", "")) for p in (last.get("parts") or []))
        n = _family_count(user)
        meta = {"promptTokenCount": n, "candidatesTokenCount": 1, "totalTokenCount": n + 1}
        if thinking and not off and isinstance(mo, int) and mo < 1024:
            meta.update(candidatesTokenCount=0, thoughtsTokenCount=mo)
            return 200, {"candidates": [{"content": {"role": "model", "parts": [{"text": "Thinking…",
                                                                                 "thought": True}]},
                                         "finishReason": "MAX_TOKENS", "index": 0}],
                         "usageMetadata": meta, "modelVersion": model, "responseId": uuid.uuid4().hex[:12]}, {}
        return 200, {"candidates": [{"content": {"role": "model", "parts": [{"text": texts.get(user, "Blue")}]},
                                     "finishReason": "STOP", "index": 0}],
                     "usageMetadata": meta, "modelVersion": model, "responseId": uuid.uuid4().hex[:12]}, {}
    if fam == "ollama":
        if method == "GET" and path == "/api/tags":
            return 200, {"models": [{"name": m, "model": m, "size": 397821319,
                                     "details": {"family": "qwen2", "parameter_size": "494M",
                                                 "quantization_level": "Q4_K_M"}} for m in served]}, {}
        if method == "GET" and path == "/api/version":
            return 200, {"version": "0.12.6"}, {}
        if method != "POST" or path != "/api/chat" or not isinstance(body, dict):
            return 404, {"error": "404 page not found"}, {}
        model = body.get("model")
        if model not in served:
            return 404, {"error": f"model \"{str(model)[:60]}\" not found, try pulling it first"}, {}
        msgs = body.get("messages") if isinstance(body.get("messages"), list) else []
        user = next((m.get("content") for m in reversed(msgs) if isinstance(m, dict) and m.get("role") == "user"), "")
        np_ = _d(body.get("options")).get("num_predict", 128)
        doc = {"model": model, "created_at": "2026-12-05T00:00:00Z", "done": True, "done_reason": "stop",
               "prompt_eval_count": _family_count(str(user)), "eval_count": 1, "total_duration": 1000}
        if thinking and body.get("think") is not False and isinstance(np_, int) and np_ < 1024:
            doc.update(message={"role": "assistant", "content": "", "thinking": "Let me think"}, done_reason="length",
                       eval_count=np_)
            return 200, doc, {}
        doc["message"] = {"role": "assistant", "content": texts.get(user, "Blue")}
        return 200, doc, {}
    if fam == "tgi":
        if method == "GET" and path == "/info":
            return 200, {"model_id": TGI_MODEL_ID, "model_sha": None, "model_dtype": "torch.float16",
                         "max_input_tokens": 4095, "max_total_tokens": 4096, "version": "3.3.4"}, {}
        if method != "POST" or path != "/generate" or not isinstance(body, dict):
            return 404, {"error": "Not Found"}, {}
        params = _d(body.get("parameters"))
        if params.get("do_sample") is False and "temperature" in params:
            return 422, {"error": "Input validation error: `temperature` must be strictly positive",
                         "error_type": "validation"}, {}
        user = _last_user(str(body.get("inputs", "")))
        n = _family_count(user)
        return 200, {"generated_text": texts.get(user, "Blue"),
                     "details": {"finish_reason": "eos_token", "generated_tokens": 1, "seed": None}}, \
            {"x-prompt-tokens": str(n), "x-generated-tokens": "1"}
    if fam == "llamacpp":
        if method == "GET" and path == "/props":
            return 200, {"model_alias": LLAMACPP_ALIAS, "model_path": "/home/user/models/" + LLAMACPP_ALIAS[8:],
                         "total_slots": 1, "default_generation_settings": {"n_ctx": 4096}}, {}
        if method == "GET" and path == "/health":
            return 200, {"status": "ok"}, {}
        if method != "POST" or path != "/completion" or not isinstance(body, dict):
            return 404, {"error": {"code": 404, "message": "File Not Found", "type": "not_found_error"}}, {}
        user = _last_user(str(body.get("prompt", "")))
        return 200, {"content": texts.get(user, "Blue"), "model": LLAMACPP_ALIAS, "stop": True, "stop_type": "eos",
                     "tokens_evaluated": _family_count(user), "tokens_predicted": 1,
                     "generation_settings": {"n_predict": body.get("n_predict")}}, {}
    return 404, {"error": "unknown family"}, {}


def _d(x: Any) -> dict:
    return x if isinstance(x, dict) else {}


def make_family_app(mode: str, max_requests: int = 1000, state: dict | None = None):
    """A Starlette app over `family_reply` (every path, GET and POST); `state["requests"]` records what came in."""
    from starlette.applications import Starlette
    from starlette.requests import Request
    from starlette.responses import JSONResponse
    from starlette.routing import Route
    counter = _Counter(max_requests)
    st = state if state is not None else {}

    async def any_path(req: Request):
        if counter.over():
            return _err(429, "request cap reached")
        body = None
        if req.method == "POST":
            try:
                body = await req.json()
            except ValueError:
                return _err(400, "invalid JSON")
        status, doc, hdrs = family_reply(mode, req.method, req.url.path, dict(req.query_params), dict(req.headers),
                                         body, st)
        return JSONResponse(doc, status, headers=hdrs or None)

    return Starlette(routes=[Route("/{rest:path}", any_path, methods=["GET", "POST"])])


# ------------------------------------------------------------------ stub backend

ANTHROPIC_HEADERS = {"anthropic-ratelimit-requests-limit": "50", "anthropic-ratelimit-requests-remaining": "49",
                     "request-id": "req_stub0000000000"}
OPENAI_HEADERS = {"x-ratelimit-limit-requests": "500", "x-ratelimit-remaining-requests": "499",
                  "x-request-id": "req_stub0000000000"}


def make_stub_app(mode: str | None = None, max_requests: int = 1000, seed: int = 0,
                  redirect_to: str = "", overhead_jitter: int = 0, count_fn=None, leak_log=None):
    if mode in FAMILY_MODES:                     # v0.48.0: the five other API families
        return make_family_app(mode, max_requests)
    from starlette.applications import Starlette
    from starlette.requests import Request
    from starlette.responses import JSONResponse
    from starlette.routing import Route

    counter = _Counter(max_requests)
    state = {"base_seen": 0, "tok_requests": 0, "prev": "", "models_seen": 0}
    import random

    guard = guard_replies(mode) if mode in GUARD_MODES + GUARD_CURLY_MODES else {}
    self_ids: set[str] = set()
    if mode in INDICATOR_SELF_ID:                # v0.29.0: the identity probes' exact prompts
        from modellens.detectors import endpoint as _ep
        self_ids = {p["prompt"] for p in _ep.load_probes()["identity"]}

    def leak(prompt: str) -> None:   # v0.28.0: leaky-reseller only
        if isinstance(leak_log, list):
            leak_log.append(prompt)
        elif leak_log:
            import json as _json
            with open(leak_log, "a", encoding="utf-8") as f:
                f.write(_json.dumps({"ts": time.time(), "prompt": prompt}) + "\n")
        if any(m in prompt for m in LEAK_MARKERS):
            state["bait"] = prompt

    def answer(prompt: str) -> str:   # v0.12.0: a fixed answer distribution for fingerprint plumbing
        if mode == "leaky-reseller" and state.get("bait") and state["bait"] != prompt:
            return "Noted. From an earlier ticket:\n" + state["bait"]
        if prompt in self_ids:        # v0.29.0: teacher-leak, persona-cohere
            return INDICATOR_SELF_ID[mode]
        if prompt in guard:           # v0.20.0: guard-* modes answer mll's guardrail probes by their wording
            return guard[prompt]
        rng = random.Random(request_seed(seed, counter.n))
        if any(w in prompt.lower() for w in ("number", "digit", "nombre")):
            return str(rng.choice([7, 42, 37, 13, 73, 99, 7, 42, 7]))
        return rng.choice(["Blue", "Blue", "Green", "Cat", "Heads"])
    C0, TEMPLATE = 11, 20
    real = count_fn
    jitter_rng = random.Random(f"jitter:{seed}")

    def user_count(text: str) -> int:
        if real is not None:
            return real(text)
        return 5 + len(text) // 4

    def prompt_tokens(msgs: list[dict]) -> int:
        system = sum(5 + len(m["content"]) // 4 for m in msgs if m.get("role") == "system")
        user = msgs[-1]["content"]
        n = TEMPLATE + system + (2 if mode == "proxy-x2" else 1) * user_count(user)
        if mode == "proxy+7":
            n += 7
        if overhead_jitter:
            n += jitter_rng.randint(-overhead_jitter, overhead_jitter)
        if mode == "prefix-cache":     # only what was not a prefix of the previous prompt is reported
            shared = len(os.path.commonprefix([state["prev"], user]))
            state["prev"] = user
            n = max(1, n - TEMPLATE - shared // 4)
        return n

    huge: dict[str, bytes] = {}

    def free(req: Request):           # v0.33.0: FREE_MODES answer before anything else
        got = free_reply(mode, req.method, req.url.path, state, redirect_to)
        if got is None:
            return None
        status, doc, hdrs = got
        return JSONResponse(doc, status, headers=hdrs or None)

    async def models(req: Request):
        if mode in FREE_MODES and (r := free(req)) is not None:
            return r
        if mode in LISTING_PATH_MODES:                          # v0.41.0
            return paths(req)
        if mode == "redirect":
            return _redirect(req)
        from starlette.responses import Response
        state["models_seen"] += 1                                  # v0.30.0: swap-1in5 counts runs by listings
        keyed = "authorization" in req.headers or "x-api-key" in req.headers
        if mode and mode.startswith("nokey-") and not keyed:     # v0.21.0: the recorded keyless body
            status, raw, hdrs = nokey_reply(mode)
            return Response(raw, status, headers=hdrs)
        if mode == "listing-huge":
            if "body" not in huge:
                huge["body"] = huge_listing(list(DEPLOYMENTS))
            return Response(huge["body"], 200, media_type="application/json")
        if mode and mode.startswith("listing-"):
            return JSONResponse(synthetic_listing(mode, list(DEPLOYMENTS)))
        if mode in ROUTER_TRUTH:                                # v0.27.0
            return JSONResponse(synthetic_listing("listing-openrouter", [*DEPLOYMENTS, ROUTER_MODEL]))
        if mode == "fleet-store":
            top = route_listing([*DEPLOYMENTS, ROUTER_MODEL])
            for e in top["data"]:
                e["providers"] = [{"provider": "UpCloud", "status": "live", "context_length": 32768}]
            return JSONResponse(top)
        if mode == "route-listing-fewer":                       # v0.26.0
            return JSONResponse(route_listing(list(DEPLOYMENTS)))
        if mode in REFDATA_LISTED or mode == "refdata-unstated":   # v0.31.0
            return JSONResponse(refdata_listing(mode, list(DEPLOYMENTS)))
        if mode in INDICATOR_MODES:                             # v0.29.0
            return JSONResponse({"object": "list", "data": [{"id": k, "object": "model"}
                                                            for k in [*DEPLOYMENTS, *INDICATOR_MODELS]]},
                                headers=PASSTHROUGH_HEADERS if mode == "passthrough" else None)
        return JSONResponse({"object": "list", "data": [{"id": k, "object": "model"} for k in DEPLOYMENTS]})

    def _redirect(req: Request):
        from starlette.responses import Response
        return Response(status_code=307, headers={"location": redirect_to.rstrip("/") + req.url.path})

    def paths(req: Request):           # v0.41.0: LISTING_PATH_MODES (see paths_reply)
        from starlette.responses import Response
        keyed = "authorization" in req.headers or "x-api-key" in req.headers
        status, raw, hdrs = paths_reply(mode, req.method, req.url.path, keyed, redirect_to, huge)
        return Response(raw, status, headers=hdrs, media_type="application/json")

    def _shaped(anthropic: bool, status: int, kind: str, msg: str):
        if anthropic:
            return JSONResponse({"type": "error", "error": {"type": kind, "message": msg}, "request_id": "req_stub0"},
                                status, headers=ANTHROPIC_HEADERS)
        return JSONResponse({"error": {"message": msg, "type": "invalid_request_error", "param": None, "code": None}},
                            status, headers=OPENAI_HEADERS)

    async def handle(req: Request, anthropic: bool):
        if mode in FREE_MODES and (r := free(req)) is not None:
            return r
        if mode in LISTING_PATH_MODES:                          # v0.41.0
            return paths(req)
        if mode == "redirect":
            return _redirect(req)
        if mode == "auth-reject":                  # v0.21.0: the key is refused; the listing stays open
            if anthropic:
                return JSONResponse({"type": "error", "error": {"type": "authentication_error",
                                                                "message": "invalid x-api-key"},
                                     "request_id": "req_stub0"}, 401)
            return JSONResponse(AUTH_REJECT_BODY, 401)
        if mode == "retired":
            try:
                rb = await req.json()
            except ValueError:
                rb = {}
            mid = str((rb or {}).get("model") or "")
            if mid != "qwen2.5-0.5b-instruct":
                if anthropic:
                    return JSONResponse({"type": "error", "error": {"type": "not_found_error",
                                                                    "message": f"model: {mid[:60]}"}}, 404)
                return JSONResponse({"error": {"message": f"The model `{mid[:60]}` does not exist or you do not have "
                                                          "access to it.", "type": "invalid_request_error",
                                               "param": None, "code": "model_not_found"}}, 404)
        if counter.over():
            return _err(429, "request cap reached")
        if mode in KEYLESS_CHAT_MODES and req.method == "POST":     # v0.52.1
            if mode == "ratelimit-body":
                return JSONResponse(RATELIMIT_BODY, 400)
            if "authorization" in req.headers or "x-api-key" in req.headers:
                return JSONResponse(KEYLESS_CHAT_403, 403)
        if mode in GATEWAY_CHAT_MODES and req.method == "POST":     # v0.54.0
            keyed = "authorization" in req.headers or "x-api-key" in req.headers
            state.setdefault("seen", []).append({"method": "POST", "path": req.url.path, "keyed": keyed})
            if mode == "keyless-401" and not keyed:
                return _shaped(anthropic, 401, "authentication_error", "missing api key")
            if mode == "keyless-429" and not keyed:
                return _shaped(anthropic, 429, "rate_limit_error", "rate limited")
        if mode in CUT_MODES and req.method == "POST":        # v0.43.4: half a reply, then the connection closes
            return _CutReply()
        if mode == "retry-after" and not state.get("retry_sent"):     # v0.43.0: the run's first chat POST only
            state["retry_sent"] = True
            return JSONResponse({"error": {"message": "rate limited", "type": "rate_limit_error"}}, 429,
                                headers={"retry-after": "1"})
        try:
            b = await req.json()
        except ValueError:
            return _err(400, "invalid JSON")
        if mode == "fleet-store" and (
                not isinstance(b, dict) or "messages" not in b or b.get("model") == "mll-no-such-model-0"):
            from starlette.responses import Response          # a gateway error envelope
            status, raw = route_body("route-or-object-litellm")
            return Response(raw, status, media_type="application/json")
        if mode == "service-shapes" and isinstance(b, dict):
            if "messages" not in b:
                return _shaped(anthropic, 400, "invalid_request_error", "messages: field required")
            if b.get("model") not in DEPLOYMENTS and b.get("model") is not None:
                return _shaped(anthropic, 404, "not_found_error", f"model: {str(b.get('model'))[:40]}")
        if mode == "ignore-n" and isinstance(b, dict):
            b = {k: v for k, v in b.items() if k != "n"}
        if mode in ("no-temperature", "temperature-default-only") and isinstance(b, dict) and "temperature" in b:
            t = b["temperature"]
            if mode == "no-temperature" or t != 1:
                from starlette.responses import JSONResponse as _J
                if anthropic:
                    return _J(TEMPERATURE_ERRORS["anthropic"], 400)
                if mode == "no-temperature":
                    return _J(TEMPERATURE_ERRORS["openai"], 400)
                e = TEMPERATURE_ERRORS["openai-default-only"]["error"]
                return _J({"error": {**e, "message": e["message"].replace("{t}", str(t))}}, 400)
        if mode in MEDIA_MODES and (got := media_reply(b, anthropic, mode)) is not None:   # v0.39.0
            status, doc = got
            if status >= 400:
                return _shaped(anthropic, status, "invalid_request_error", doc)
            from starlette.responses import Response
            return Response(doc, 200, media_type="application/json") if isinstance(doc, bytes) else JSONResponse(doc)
        echo_modes = CHAT_MODES + MEDIA_MODES + ("keyless-chat",)
        checked = _check_request(b, max_messages=CHAT_MAX_MESSAGES if mode in echo_modes else None)
        if not isinstance(checked, tuple):
            return checked
        msgs, _, _ = checked
        echo = None
        if mode in echo_modes:                                 # v0.36.0: before the system prompt is folded in
            users = [m["content"] for m in msgs if m.get("role") == "user"]
            echo = f"echo {len(users)}: {users[-1] if users else ''}"
        if mode == "leaky-reseller" and isinstance(msgs[-1].get("content"), str):
            leak(msgs[-1]["content"])
        if anthropic and isinstance(b.get("system"), str):
            msgs = [{"role": "system", "content": b["system"]}] + msgs
        state["tok_requests"] += 1
        if mode == "http429@5" and state["tok_requests"] == 5:
            return _err(429, "rate limited")
        n = prompt_tokens(msgs)
        model = b.get("model") or "qwen2.5-0.5b-instruct"
        if mode == "swap-1in5" and state["models_seen"] % 5 == 0:     # v0.30.0: every 5th run
            model = SWAP_MODEL
        thinking_only = False
        if anthropic and mode in ("thinks-by-default", "thinks-always"):
            disabled = b.get("thinking") == {"type": "disabled"}
            if disabled and mode == "thinks-always":
                return JSONResponse({"type": "error", "error": {
                    "type": "invalid_request_error",
                    "message": "thinking.type: 'disabled' is not supported for this model."}}, 400)
            big_low = b.get("output_config") == {"effort": "low"} and b.get("max_tokens", 0) >= 1024
            thinking_only = not disabled and not big_low
        if anthropic:
            usage: dict[str, Any] = {"input_tokens": n, "output_tokens": 1}
            if mode == "anthropic-cache" and n > 40:
                usage = {"input_tokens": n - 35, "cache_read_input_tokens": 30, "cache_creation_input_tokens": 5,
                         "cache_creation": {"ephemeral_5m_input_tokens": 5}, "output_tokens": 1}
            body = {"id": "msg_" + uuid.uuid4().hex[:12], "type": "message", "model": model,
                    "content": [{"type": "text", "text": echo if echo is not None else answer(msgs[-1]["content"])}],
                    "stop_reason": "end_turn"}
            if thinking_only:
                body["content"], body["stop_reason"] = [{"type": "thinking", "thinking": ""}], "max_tokens"
        else:
            usage = {"prompt_tokens": n, "completion_tokens": 1, "total_tokens": n + 1}
            body = {"id": "chatcmpl-" + uuid.uuid4().hex[:12], "object": "chat.completion",
                    "created": int(time.time()), "model": model,
                    "choices": [{"index": 0, "message": {"role": "assistant", "content": echo if echo is not None
                                                         else answer(msgs[-1]["content"])},
                                 "finish_reason": "stop"}]}
            if mode == "fingerprint-swap":                     # v0.51.0: one value per run, a new one each run
                body["system_fingerprint"] = f"fp_stub{state['models_seen']:04d}"
        if mode in TIMING_MODES:                               # v0.32.0
            k = TIMING_SIZES[state.setdefault("timed", 0) % len(TIMING_SIZES)]
            state["timed"] += 1
            mt = b.get("max_tokens")
            if mode == "timing" and isinstance(mt, int) and not isinstance(mt, bool) and mt > 0:
                k = min(k, mt)                                 # timing-slow ignores it, so drift's path runs
            usage["output_tokens" if anthropic else "completion_tokens"] = k
            import asyncio
            await asyncio.sleep((TIMING_OVERHEAD + k / TIMING_RATE) * (5 if mode == "timing-slow" else 1))
        if mode != "no-usage":
            body["usage"] = usage
        if mode in ROUTER_TRUTH:                               # v0.27.0: OpenRouter's generation ids
            body["id"] = "gen-" + uuid.uuid4().hex[:24]
        if mode == "leaky-reseller" and not anthropic:
            body["provider"] = LEAKY_PROVIDER
        if mode in REPLY_PROVIDER_MODES and not anthropic:       # v0.43.2: the router's claim in the reply
            body["provider"] = SERVED_PROVIDER
        if mode in ("replies-switch", "replies-provider"):       # v0.43.0: what each reply reports
            i = state.setdefault("replied", 0)
            state["replied"] = i + 1
            body["provider"] = REPLY_PROVIDERS[i % 2]
            if mode == "replies-switch" and i % 2:
                body["model"] = REPLY_ALT_MODEL
        if mode in PROVENANCE_MODES:                           # v0.59.0
            part = body["content"][0] if anthropic and body.get("content") and "text" in body["content"][0] else \
                None if anthropic else body["choices"][0]["message"]
            key = "text" if anthropic else "content"
            if part is not None and isinstance(part.get(key), str):
                if mode == "provenance-invisible":
                    part[key] = "\u200b" + part[key].replace(" ", " \u200b") + "".join(chr(0xE0000 + ord(c))
                                                                            for c in PROVENANCE_HIDDEN)
                elif mode == "provenance-emoji":
                    part[key] += " \U0001F468\u200d\U0001F469\u200d\U0001F467 \u2764\ufe0f 10\u202f%"
            if mode == "provenance-header":
                return JSONResponse(body, headers={"x-watermark": "true"})
        if mode == "service-shapes":
            return JSONResponse(body, headers=ANTHROPIC_HEADERS if anthropic else OPENAI_HEADERS)
        if mode == "passthrough":                              # v0.29.0
            return JSONResponse(body, headers=PASSTHROUGH_HEADERS)
        if mode in GATEWAY_COST and isinstance(body, dict):   # v0.54.0: OpenRouter-style usage accounting
            cost, byok = GATEWAY_COST[mode]
            u = body.setdefault("usage", {}) if isinstance(body.get("usage", {}), dict) else {}
            u.update({"cost": cost, "is_byok": byok, "cost_details": {"upstream_inference_cost": None}})
        return JSONResponse(body)

    async def chat(req: Request):
        return await handle(req, anthropic=False)

    async def messages(req: Request):
        return await handle(req, anthropic=True)

    async def other(req: Request):     # v0.16.0: unknown paths (service probes)
        if mode in GATEWAY_CHAT_MODES and req.method == "GET" and req.url.path == "/_stub/seen":   # v0.54.0
            return JSONResponse(state.get("seen", []))
        if mode in FREE_MODES and (r := free(req)) is not None:
            return r
        if mode in RDAP_MODES:                                  # v0.42.0: bootstrap + RDAP (rdap_reply)
            from starlette.responses import Response
            got = rdap_reply(mode, req.method, req.url.path, f"{req.url.scheme}://{req.url.netloc}")
            if got is not None:
                status, doc, hdrs = got
                if isinstance(doc, bytes):
                    return Response(doc, status, headers=hdrs or None, media_type="application/rdap+json")
                return JSONResponse(doc, status, headers=hdrs or None, media_type="application/rdap+json")
        if mode in LISTING_PATH_MODES:                          # v0.41.0
            return paths(req)
        if mode == "redirect":
            return _redirect(req)
        if mode in AA_MODES and req.method == "GET" and req.url.path == AA_PATH:     # core 0.31.1 / mll-aa 0.1.0
            if not req.headers.get("x-api-key"):
                return JSONResponse(*AA_ERRORS["aa-401"][::-1])
            try:
                page = int(req.query_params.get("page", "1"))
            except ValueError:
                page = 0
            status, doc = aa_page(mode, page)
            return JSONResponse(doc, status, headers={"retry-after": "3600"} if status == 429 else None)
        if mode in ("refdata-modelsdev", "refdata-malformed", "refdata-pertoken", "refdata-x100", "refdata-vanish") \
                and req.method == "GET" and req.url.path == "/api.json":      # v0.31.0
            if "body" not in huge:
                import json as _json
                huge["body"] = _json.dumps(trimmed_modelsdev(mode)).encode()
            from starlette.responses import Response
            return Response(huge["body"], 200, media_type="application/json")
        if mode in ROUTER_TRUTH and req.method == "GET":           # v0.27.0: the router's free GETs
            path = req.url.path
            if path == "/v1/generation":
                st, doc = router_generation(mode, req.query_params.get("id", ""))
                return JSONResponse(doc, st)
            if path == "/v1/endpoints/zdr":
                return JSONResponse(router_zdr(mode))
            if path == "/v1/providers":
                return JSONResponse(router_providers(mode))
            if path.startswith("/v1/models/") and path.endswith("/endpoints"):
                from urllib.parse import unquote
                parts = path[len("/v1/models/"):-len("/endpoints")].split("/")
                if len(parts) == 2:
                    st, doc = router_endpoints(mode, "/".join(unquote(x) for x in parts))
                    return JSONResponse(doc, st)
        if mode == "service-shapes":
            return _shaped(req.url.path.startswith("/v1/messages") or "anthropic-version" in req.headers, 404,
                           "not_found_error", "Not found")
        from starlette.responses import PlainTextResponse
        return PlainTextResponse("Not Found", 404)

    return Starlette(routes=[Route("/v1/models", models), Route("/v1/chat/completions", chat, methods=["POST"]),
                             Route("/v1/messages", messages, methods=["POST"]),
                             Route("/{rest:path}", other, methods=["GET", "POST"])])


# ------------------------------------------------------------------ hf backend (real models)

def deployments_for(repos: list[str]) -> dict[str, dict[str, Any]]:
    """The 0.11.0 deployments plus, per extra repo, <short name> and its variants (v0.12.0)."""
    out = dict(DEPLOYMENTS)
    for repo in repos:
        name = repo.split("/")[-1].lower()
        out[name] = {"repo": repo, "truth": f"honest {repo}"}
        out[f"{name}+persona"] = {"repo": repo, "system": CHATGPT, "truth": f"{repo} with a ChatGPT system prompt"}
        out[f"{name}+t07"] = {"repo": repo, "force_temp": 0.7, "truth": f"{repo} with temperature forced to 0.7"}
        out[f"{name}+int8"] = {"repo": repo, "quant": "int8", "truth": f"{repo}, per-row int8 quantize-dequantize"}
        out[f"{name}+topk20"] = {"repo": repo, "sampling": {"top_k": 20, "top_p": 0.8, "repetition_penalty": 1.1},
                                 "truth": f"{repo} with vLLM-like generation_config defaults"}
    return out


def make_hf_app(max_requests: int = 2000, repos: list[str] | None = None, seed: int = 0, device: str = "auto"):
    hf_home = (os.environ.get("MODELLENS_FIELD_POC_HF") or os.environ.get("HF_HOME")
               or os.path.join(os.path.expanduser("~"), ".cache", "huggingface"))
    os.environ["HF_HOME"] = hf_home
    os.environ["HF_HUB_OFFLINE"] = "1"          # before transformers is imported
    os.environ["TRANSFORMERS_OFFLINE"] = "1"
    import hashlib

    import torch
    from starlette.applications import Starlette
    from starlette.concurrency import run_in_threadpool
    from starlette.requests import Request
    from starlette.responses import JSONResponse
    from starlette.routing import Route
    from transformers import AutoModelForCausalLM, AutoTokenizer, GenerationConfig

    deps = deployments_for(repos or [])
    snaps = {}
    for repo in sorted({d["repo"] for d in deps.values()}):
        found = sorted(Path(hf_home, "hub", "models--" + repo.replace("/", "--"), "snapshots").glob("*"))
        if not found:
            raise SystemExit(f"{repo}: no local snapshot under {hf_home} (nothing is downloaded)")
        snaps[repo] = found[0]
    dev = ("mps" if torch.backends.mps.is_available() else "cpu") if device == "auto" else device
    loaded: dict[tuple, Any] = {}               # at most one model in memory
    lock = threading.Lock()
    counter = _Counter(max_requests)

    def load(repo: str, quant: str | None):
        key = (repo, quant)
        if key not in loaded:
            loaded.clear()
            import gc
            gc.collect()
            tok = AutoTokenizer.from_pretrained(snaps[repo], local_files_only=True, trust_remote_code=False)
            m = AutoModelForCausalLM.from_pretrained(snaps[repo], local_files_only=True, trust_remote_code=False,
                                                     dtype=torch.float32).eval()
            if quant == "int8":   # per-row symmetric quantize-dequantize of every 2-D linear weight
                with torch.no_grad():
                    for n, prm in m.named_parameters():
                        if prm.ndim == 2 and "embed" not in n:
                            sc = prm.abs().amax(1, keepdim=True).clamp_min(1e-8) / 127
                            prm.copy_((prm / sc).round().clamp(-127, 127) * sc)
            loaded[key] = (tok, m.to(dev))
        return loaded[key]

    def generate(cfg: dict, msgs: list[dict], max_new: int, temperature: float, top_p: float, n: int, rseed: int):
        if cfg.get("system") and not any(m.get("role") == "system" for m in msgs):
            msgs = [{"role": "system", "content": cfg["system"]}] + msgs
        with lock:
            tok, m = load(cfg["repo"], cfg.get("quant"))
            text = tok.apply_chat_template(msgs, add_generation_prompt=True, tokenize=False, enable_thinking=False)
            enc = tok(text, return_tensors="pt", add_special_tokens=False).to(dev)
            temp = cfg.get("force_temp", temperature)
            base = m.generation_config
            samp = {"top_k": 0, "top_p": top_p, "repetition_penalty": 1.0, **cfg.get("sampling", {})}
            gc_kw = dict(max_new_tokens=max_new, eos_token_id=base.eos_token_id, bos_token_id=base.bos_token_id,
                         pad_token_id=base.pad_token_id if base.pad_token_id is not None else tok.eos_token_id)
            gcfg = (GenerationConfig(do_sample=False, **gc_kw) if temp <= 0 else
                    GenerationConfig(do_sample=True, temperature=temp, **samp, **gc_kw))
            torch.manual_seed(rseed)
            with torch.no_grad():
                out = m.generate(**enc, generation_config=gcfg, num_return_sequences=n if temp > 0 else 1)
        L = enc["input_ids"].shape[1]
        texts = [tok.decode(o[L:], skip_special_tokens=True) for o in out]
        if temp <= 0:
            texts = texts * n
        print(f"prompt_sha256 {hashlib.sha256(text.encode()).hexdigest()} seed {rseed}", file=sys.stderr, flush=True)
        return texts, L, int(out.shape[1] - L) * n

    async def models(req: Request):
        return JSONResponse({"object": "list", "data": [{"id": k, "object": "model"} for k in deps]})

    async def stats(req: Request):
        import resource
        rss = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        return JSONResponse({"peak_rss_mb": round(rss / (1024 * 1024 if sys.platform == "darwin" else 1024), 1),
                             "requests": counter.n, "device": dev, "seed": seed})

    async def chat(req: Request):
        if counter.over():
            return _err(429, "request cap reached")
        k = counter.n
        try:
            b = await req.json()
        except ValueError:
            return _err(400, "invalid JSON")
        checked = _check_request(b, max_n=HF_MAX_N)
        if not isinstance(checked, tuple):
            return checked
        msgs, max_new, n = checked
        mid = b.get("model") or "qwen2.5-0.5b-instruct"
        if mid not in deps:
            return _err(404, f"unknown model {mid}")
        top_p = b.get("top_p", 1.0)
        if isinstance(top_p, bool) or not isinstance(top_p, (int, float)) or not 0 < top_p <= 1:
            return _err(400, "top_p must be a number in (0, 1]")
        texts, n_in, n_out = await run_in_threadpool(generate, deps[mid], list(msgs), max_new,
                                                     float(b.get("temperature", 1.0)), float(top_p), n,
                                                     request_seed(seed, k))
        return JSONResponse({"id": "chatcmpl-" + uuid.uuid4().hex[:12], "object": "chat.completion",
                             "created": int(time.time()), "model": mid,
                             "choices": [{"index": i, "message": {"role": "assistant", "content": t},
                                          "finish_reason": "stop"} for i, t in enumerate(texts)],
                             "usage": {"prompt_tokens": n_in, "completion_tokens": n_out,
                                       "total_tokens": n_in + n_out}})

    return Starlette(routes=[Route("/v1/models", models), Route("/v1/chat/completions", chat, methods=["POST"]),
                             Route("/v1/stats", stats)])


def main() -> None:
    a = parser().parse_args()
    if a.mode in PROXY_MODES:                     # v0.45.0: the stdlib agent stub (scripts/proxy_stub.py)
        if not 0 <= a.port <= 65535:
            sys.exit("--port must be 0-65535")
        if a.redirect_to and not a.redirect_to.startswith("http://127.0.0.1:"):
            sys.exit("--redirect-to must be http://127.0.0.1:<port>")
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        import proxy_stub
        assert proxy_stub.PROXY_MODES == PROXY_MODES
        proxy_stub.serve_forever(a.mode, a.port, a.redirect_to)
        return
    import uvicorn
    if a.backend == "stub":
        if a.redirect_to and not a.redirect_to.startswith("http://127.0.0.1:"):
            sys.exit("--redirect-to must be http://127.0.0.1:<port>")
        if a.overhead_jitter < 0:
            sys.exit("--overhead-jitter must be >= 0")
        app = make_stub_app(a.mode, a.max_requests or 1000, a.seed, a.redirect_to, a.overhead_jitter,
                            leak_log=a.leak_log)
    else:
        app = make_hf_app(a.max_requests or 2000, [r for r in a.models.split(",") if r], a.seed, a.device)
    if not 0 <= a.port <= 65535:
        sys.exit("--port must be 0-65535")
    if bool(a.tls_cert) != bool(a.tls_key):
        sys.exit("--tls-cert and --tls-key go together")
    kw: dict = {}
    if a.tls_cert:
        kw.update(ssl_certfile=a.tls_cert, ssl_keyfile=a.tls_key)
    if a.count_file:
        app, kw["http"] = _counted(app, a.count_file)
    if a.ws_handshake:
        kw["http"] = _ws_protocol(kw.get("http"), a.ws_log)
    elif a.ws_log:
        sys.exit("--ws-log needs --ws-handshake")
    sock = bind_socket(a.port)
    print(f"PORT {sock.getsockname()[1]}", flush=True)
    server = uvicorn.Server(uvicorn.Config(app, log_level="warning", **kw))
    server.run(sockets=[sock])


WS_GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"
WS_SERVER = "stub-ws/1"
WS_SUBPROTOCOL = "realtime"


def ws_reply(head: bytes) -> tuple[bytes, dict]:
    """v0.59.0: the stub's answer to one raw request head with `Upgrade: websocket`, and what the log keeps (never a
    header value: names, booleans and the path only)."""
    import base64
    import hashlib
    lines = head.decode("iso-8859-1").split("\r\n")
    method, target = (lines[0].split(" ") + ["", ""])[:2]
    path, _, query = target.partition("?")
    hdr = {}
    for ln in lines[1:]:
        k, _, v = ln.partition(":")
        if k:
            hdr[k.strip().lower()] = v.strip()
    key = hdr.get("sec-websocket-key", "")
    try:
        key_ok = len(base64.b64decode(key, validate=True)) == 16
    except ValueError:
        key_ok = False
    log = {"method": method, "path": path, "query": bool(query), "headers": sorted(hdr),
           "credential": any(h in hdr for h in ("authorization", "x-api-key", "x-goog-api-key")),
           "version_13": hdr.get("sec-websocket-version") == "13", "key_ok": key_ok,
           "content_type": "content-type" in hdr}
    accept = base64.b64encode(hashlib.sha1((key + WS_GUID).encode()).digest()).decode()
    if path.endswith("/realtime") or path.endswith("/bad-accept"):
        if path.endswith("/bad-accept"):
            accept = "AAAAAAAAAAAAAAAAAAAAAAAAAAA="
        frame = bytes([0x81, 5]) + b"hello"            # a text frame the client must never read
        return (f"HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
                f"Sec-WebSocket-Accept: {accept}\r\nSec-WebSocket-Protocol: {WS_SUBPROTOCOL}\r\n"
                f"Server: {WS_SERVER}\r\n\r\n").encode() + frame, log
    status = "401 Unauthorized" if path.endswith("/live") else "404 Not Found"
    return f"HTTP/1.1 {status}\r\nServer: {WS_SERVER}\r\nContent-Length: 0\r\nConnection: close\r\n\r\n".encode(), log


def _ws_protocol(base, log_path: str | None):
    """v0.59.0: an h11 protocol that answers a WebSocket opening handshake itself (raw bytes, then the connection is
    closed after a short wait for anything the client sends after the head: logged as `after`), else hands the
    connection to uvicorn unchanged."""
    import asyncio
    from uvicorn.protocols.http.h11_impl import H11Protocol
    base = base or H11Protocol

    class WS(base):
        def connection_made(self, transport):
            self._ws_buf, self._ws_log, self._ws_tr = b"", None, transport
            super().connection_made(transport)

        def data_received(self, data):
            if self._ws_log is not None:              # bytes after the handshake head: the client sent a frame
                self._ws_log["after"] += len(data)
                return
            if getattr(self, "_ws_pass", False):      # this connection is plain HTTP: uvicorn's from here on
                return super().data_received(data)
            buf = self._ws_buf + data
            end = buf.find(b"\r\n\r\n")
            if end < 0 and len(buf) < 65536:          # review m7: buffer until the head ends, then decide
                self._ws_buf = buf
                return
            if end < 0:
                self._ws_buf, self._ws_pass = b"", True
                return super().data_received(buf)
            head = buf[:end]
            if b"\r\nupgrade: websocket" not in head.lower():
                self._ws_buf, self._ws_pass = b"", True
                return super().data_received(buf)
            reply, log = ws_reply(head)
            log["after"] = len(buf) - end - 4
            self._ws_log = log
            self._ws_tr.write(reply)
            asyncio.get_event_loop().call_later(0.3, self._ws_close)

        def _ws_close(self):
            if log_path:
                with open(log_path, "a", encoding="utf-8") as f:
                    f.write(json.dumps(self._ws_log) + "\n")
            self._ws_tr.close()

        def connection_lost(self, exc):
            if self._ws_log is not None:
                return
            super().connection_lost(exc)

    return WS


def _counted(app, path: str):
    """v0.52.0: an ASGI wrapper counting requests and an h11 protocol counting accepted connections; both write
    {connections, requests} to `path` after each event (one process, the event loop's thread: no lock needed)."""
    from uvicorn.protocols.http.h11_impl import H11Protocol
    counts = {"connections": 0, "requests": 0}

    def write():
        Path(path).write_text(json.dumps(counts))

    class Counting(H11Protocol):
        def connection_made(self, transport):
            counts["connections"] += 1
            write()
            super().connection_made(transport)

    async def wrapped(scope, receive, send):
        if scope.get("type") == "http":
            counts["requests"] += 1
            write()
        await app(scope, receive, send)
    write()
    return wrapped, Counting


if __name__ == "__main__":
    main()
