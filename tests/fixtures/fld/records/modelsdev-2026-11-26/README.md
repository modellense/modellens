# models.dev recorded reply (2026-11-26) (CON)

Agent: CON

Owner approval 2026-11-26 (plan v0.31.0 revision M8): one `GET https://models.dev/api.json`, no credential, at
2026-11-26T07:04:17Z. HTTP 200, 6,835,690 bytes, `content-type: application/json`, sha256
`0a93fa52761a70bc4f96eaea50586c3e1abe477ec41cc9c99a0b639b8afad4ef`. Kept as `api.json.gz` (gzip -9 -n);
`headers.txt` (cookies and Cloudflare reporting headers removed); `shape.txt` (key counts, samples). Never re-fetched
by a script; the stub serves a trimmed copy built from this file.

Data: models.dev, MIT licence, "Copyright (c) 2025 models.dev" (github.com/anomalyco/models.dev, LICENSE).

## Shape as recorded (differs from the README in two ways that matter)
- 326 providers, 10,049 models; one object keyed by provider id → `models` keyed by model id. No pagination.
- `canonical_model_id` is on 8,772 models only. Creator-provider rows often lack it (`openai/gpt-4o`,
  `anthropic/claude-sonnet-4-5-20250929`), and where present it may point at another id (`google/gemini-pro-latest`
  → `google/gemini-3.1-pro-preview`; `deepseek/deepseek-v4-pro` → `deepseek/deepseek-v4-pro-0813`).
- `cost` (9,599 models): `input`, `output`, optional `cache_read`, `cache_write`, plus `tiers`, `context_over_200k`,
  `reasoning`, audio prices. Input range 0–140, median 0.55, no non-zero value below 0.001 (USD per 1M).
- `knowledge` on 5,733 models (YYYY-MM or YYYY-MM-DD); `family` on 9,774; `open_weights` on all.
- models.dev's `deepseek/deepseek-v4-pro` input is 0.66 (the off-peak price); the creator's page says 1.32 peak.
