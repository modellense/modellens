# Contributing data to ModelLens

This covers data rather than code: new service-probe signatures or the contribution bundles `mll probe` writes for unknown endpoints.

1. **Licence.** Everything you submit is contributed under ModelLens's licence, the Apache License 2.0
   ([LICENSE](LICENSE)).
2. **Your right to submit it.** By submitting, you confirm that you have the right to contribute the
   data under that licence: you collected it yourself, or its licence allows redistribution under
   Apache-2.0 and you include its notice and attribution.
3. **What a bundle records.** Your stated name (or "anonymous"), the date, and what was collected:
   the protocol, the endpoint type and the model id as the API reported it. mll scrubs API keys and
   personal data (cookies, organisation and account ids, host names) before it writes a bundle; check
   the file before you send it. Scrubbing finds known shapes and the key you used. It does **not**
   find: ids inside reply bodies that have no known shape, other host names a server mentions, keys a
   server already masked (`sk-proj-abcd***WXYZ`), and keys in base64, URL-encoded or JSON-escaped form.
4. **Not accepted.** Data without a licence (unless its author's written permission is recorded),
   copyleft data (GPL, LGPL, AGPL, CC-BY-SA, ODbL, ...), and data under non-commercial, research-only
   or custom model-use terms.
5. **Signatures come from recorded replies** (v0.21.0). A service-probe signature is `verified` only when a record
   under `tests/fixtures/fld/` holds the reply it matches: the request (method and URL as mll sends it, e.g. `/v1/models` for
   Anthropic-style bases), the status, the headers the rule reads, and the body with request ids, uuids and other
   per-request values masked. Without such a record a signature is `unverified: true` with a `source:` saying where
   its shape comes from. Anchor regexes on stable parts only (error codes and types, fixed phrases); never on request
   ids, dates, hex ids or an echoed user agent. A recorded open listing is kept as its shape only (top-level keys,
   per-model key set, counts, at most 3 example ids), never the catalogue, descriptions or prices.
6. **Reviewers of signature files:** the validator refuses regexes that capture request ids, ids or the user agent,
   and capture groups that no field uses, but it checks the regex's structure, not its meaning, and some disguised
   forms still pass (backlog F9 of 0.21.0). Read every capture group in a contributed rule and ask what value it
   stores; keyless rules (`models_nokey`) need none.
7. **Watchlist rows** (v0.37.0, `modellens/watchlist.yaml`; try them first in your own overlay,
   `$MODELLENS_HOME/watchlist.yaml`). A report row needs the publisher, the report's title, its **public https URL**, the
   date (YYYY-MM-DD) and the model ids **as the report names them** (1-50 per row); an optional note. Nothing invented or
   inferred: no row without a URL you can open, no id the report does not name, no date from memory. A token for the
   `cyber` or `abliterated` category is a whole word or a space-separated phrase of words `[a-z0-9]+` (3-40 characters a
   word); it matches whole tokens of a name, never a part of one, so prefer the spelling models actually carry and
   avoid words with everyday meanings. Rows and tokens are contributed under Apache-2.0 like everything else here; the
   validator refuses the file on any problem and names the row, and a shipped row stays evidence (the output says which
   token or id matched, from what source and when), never a verdict about a model or its provider.
