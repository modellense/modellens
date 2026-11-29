# Security policy

## Reporting a vulnerability

Please report security problems **privately**, not in a public issue: email **fp@pwn.au** with a description, the
version (`mll --version`) and steps to reproduce. You will get an acknowledgement within 7 days.

Examples of what to report: a key sent to a host other than the endpoint's own origin, a request sent despite
`--plan-only`, a secret written to disk or output unscrubbed, code execution from a model file, or a way to reach the
`mll gui` or `mll serve` API from another machine.

## Supported versions

Only the latest release receives fixes.

## Scope notes

- ModelLens reads model files and never unpickles them. A report that a crafted file runs code is in scope.
- `mll gui` binds to 127.0.0.1 and is meant for a single-user machine; see its README for its security model.
