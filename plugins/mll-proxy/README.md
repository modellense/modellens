# mll-proxy

An optional ModelLens plugin: a local proxy between an agent framework (any program that talks to an OpenAI Chat or
Anthropic Messages API) and its LLM API. It forwards the agent's requests unchanged, with the agent's own key, to one
upstream, and measures what passes through: tokens and cache use, timing, the models that answered, tool calls, repeated
calls and loops. Standard library only; it imports only `modellens.plugin_api` and needs ModelLens 0.45.0 or later.

```
uv sync --extra proxy
mll proxy run --upstream anthropic                 # a known endpoint name (mll endpoints)
mll proxy run --upstream https://api.example.com/v1 --style openai --session run1
# mll proxy: http://127.0.0.1:53211/v1 -> https://api.example.com/v1 (session run1; Ctrl-C stops it)
export OPENAI_BASE_URL=http://127.0.0.1:53211/v1   # give the printed base URL to the agent; its key stays its own
mll proxy sessions
mll proxy report run1 [--json]
mll proxy remove run1 [run2 ...] | --all [--force] [--dry-run] [--yes] [--json]
```

The printed base URL is `http://127.0.0.1:<port>/v1` for OpenAI style (SDKs append `/chat/completions`) and
`http://127.0.0.1:<port>` for Anthropic style (SDKs append `/v1/messages`). A request path under `/v1` is forwarded to
the upstream base URL (for Anthropic style: the base with `/v1` once) plus the rest of the path; the query goes along
unchanged and is never stored. An agent may name a session per request with the header `X-MLL-Session:
[a-z0-9][a-z0-9_-]{0,39}` (stripped before forwarding); such a session ends when the run that served it stops,
and a later run that serves it again reopens it. Claude Code can send the header itself: start it with
`ANTHROPIC_BASE_URL=http://127.0.0.1:<port>` (an Anthropic-style run) and `ANTHROPIC_CUSTOM_HEADERS='X-MLL-Session: run1'`
(Claude Code's format is `Name: Value`, one header per line). Past 32 open connections a new one gets a 503 `busy` reply (past 8 such replies at once it is closed without
one); either way it is recorded as `busy`.

## What it does to traffic: nothing

- Request and reply bytes pass through unchanged. Streamed replies (SSE) are forwarded as they arrive. Every reply is
  close-delimited (`Connection: close`); hop-by-hop headers, `Host`, `Expect` and `X-MLL-Session` are not forwarded.
- mll never adds a key: the agent's own `Authorization`, `x-api-key`, `api-key` or `x-goog-api-key` header goes to the
  upstream and nowhere else. Redirects are never followed (a 3xx becomes a 502), so the key never follows a `Location`.
- A streamed OpenAI-style reply carries usage only when the agent asks for it (`stream_options: {"include_usage":
  true}`); mll-proxy never adds that, so such replies count as "usage not reported" and the report says so.
- Refused before anything is sent (a small JSON error with a fixed code): a `Host` other than `127.0.0.1:<port>` or
  `localhost:<port>`, any `Origin` header or `Sec-Fetch-Site` other than `none` (a web page must not drive it), methods
  other than GET and POST, absolute-form targets, paths with `.`/`..`/empty segments, encoded dots or slashes,
  backslashes or control characters, POST without `Content-Length`, bodies over 32 MiB, more than 32 open connections.
- The upstream: https, or http only to a loopback host (the key never crosses a network in clear); no user info, query
  or fragment in its URL.

## What it keeps

`MODELLENS_HOME/plugins/proxy/proxy.sqlite` (0600) and a random salt beside it: per request the time, duration and time
to first byte, status, outcome, the path without its query (scrubbed), stream flag, the four usage counts, the request
and reply model and the reply provider; per tool call its name, a salted HMAC-SHA-256 of its arguments and whether that
name and those arguments were seen before in the session. A conversation is a salted hash of its system prompt and first
two messages. Never a prompt, reply, argument or result text, never a query, never a key (a session keeps the key's salted
alias). With mll-cost loaded, every forwarded request is also a ledger row (command `proxy`), so `mll cost` counts agent
traffic and the report prices it.

## Removing sessions

`mll proxy remove SESSION... | --all` deletes sessions with their request and tool-call rows in one transaction, then
compacts the file so no removed hash stays on disk. It asks first on a terminal (default no); without a terminal and
inside the shell it needs `--yes`. A session with no end time is refused unless `--force` (a proxy may still be writing
it: stop it first). Unknown names remove nothing. mll-cost's ledger rows stay: they carry no session. Deleting
`$MODELLENS_HOME/plugins/proxy/` removes every session and the salt.

## Warning: single-user machines only

While `mll proxy run` runs, any local process that can reach 127.0.0.1:<port> can send requests through it to the
upstream with its own key. Browsers are refused (`Origin`, `Sec-Fetch-Site`, no CORS), but other local programs are not.
Measure only agents you are authorised to run; mll-proxy only measures, it never blocks or changes anything.

## Licence

Apache-2.0, like ModelLens ([LICENSE](LICENSE), [NOTICE](NOTICE)). Copyright 2026 Filip Palian. Developed by Filip Palian with
LLM/AI assistance.
