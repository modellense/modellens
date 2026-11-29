# Free-model listings, recorded replies (2026-11-26 UTC) (CON)

Agent: CON

Owner approval 2026-11-27 (plan v0.33.0, R0). Seven keyless GETs (cap 8) at 2026-11-26T16:39:37–39Z: no credential,
cookie, netrc or proxy; no redirect followed; one attempt; 30 s timeout. All answered HTTP 200. `record.json` holds,
per request, the URL, time, status, byte count, the SHA-256 of the whole body and the headers (cookies and reporting
headers dropped, request/trace ids masked). Never re-fetched by a script; the stubs serve copies built from these files.

| File | Request | Bytes | Kept |
|---|---|---|---|
| `openrouter-models.json.gz` | `GET https://openrouter.ai/api/v1/models` | 925,049 | 79 of 476 entries: the 14 with prompt and completion price 0, each with 3 neighbours on either side |
| `hf-router-models.json.gz` | `GET https://router.huggingface.co/v1/models` | 162,364 | first 3 of 107 entries (none free) |
| `deepinfra-models.json.gz` | `GET https://api.deepinfra.com/v1/openai/models` | 119,781 | 14 of 176 entries: 2 with a zero price, plus neighbours |
| `sambanova-models.json.gz` | `GET https://api.sambanova.ai/v1/models` | 986 | first 3 of 4 entries (none free) |
| `openrouter-endpoints-*.json.gz` | `GET …/models/{author}/{slug}/endpoints` for `inclusionai/ling-3.2-flash:free` and `baidu/ernie-5.5-flash-preview:free` (the slug encoded whole, as `service_probes.model_path` does) | 1,466 / 1,437 | whole |
| `openrouter-providers.json.gz` | `GET https://openrouter.ai/api/v1/providers` | 29,322 | whole (124 providers) |

The script that sent the requests is kept in the session scratchpad, not in the repository.

## What the bodies show
- **OpenRouter listing:**
  - 11 `:free` ids, each priced `{"prompt": "0", "completion": "0"}`, are the 11 listed when this record was taken.
  - Three more entries have zero prices without the suffix:
    - `openrouter/free`: a router that picks a free model at random.
    - `google/lyria-3-pro-preview` and `google/lyria-3-clip-preview`: music models whose descriptions give per-song
      and per-clip prices, so a zero token price is not "free".
  - `per_request_limits` is null on every free entry. `endpoints` lists API paths, not providers.
- **OpenRouter endpoints:** one entry per provider, with `provider_name` (Ant Digital, Baidu), `pricing` (0/0,
  `discount`), `status` 0, `quantization`, `tag`, context/max tokens and uptime. The bodies have no data-policy fields.
- **OpenRouter providers:** `name`, `slug` (the `pin:` value, e.g. `antdigital`, `google-ai-studio`), `headquarters`,
  `datacenters`, and the URLs of the privacy policy, terms and status page. They have no training or retention flags.
  Every provider of the 11 free models is in the list.
- **HF router:** `providers[].is_free` is false everywhere, and no price is 0. The source gives no free rows today.
- **DeepInfra:** prices in `metadata.pricing` (`input_tokens`, `output_tokens`, `cache_read_tokens`, USD per 1M). Two
  TTS models are priced `{"input_characters": 0.0}`, and they are not chat models. No free chat model.
- **SambaNova:** `pricing` as strings, USD per token. All 4 models are priced, so none is free.
