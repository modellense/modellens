# Contributing to ModelLens

Thanks for helping. Issues and pull requests are welcome.

## Before you open a pull request

1. **Open an issue first** for anything larger than a small fix, so we can agree on the approach.
2. **Tests first.** Add or extend a failing test, then the code. The suites must pass:
   ```bash
   uv sync --all-packages
   uv run pytest                              # core
   uv run python scripts/run_suites.py        # core and every plugin, in parallel
   ```
3. **Never commit secrets, real API keys, endpoint URLs carrying tokens, or private data.** Tests use synthetic values
   and loopback stubs only; they never send requests to real services.
4. **Keep changes small and focused**, with a short entry under `## [Unreleased]` in the relevant `CHANGELOG.md`.

## Licence of contributions

ModelLens is licensed under the Apache License 2.0. By contributing you agree that your contribution is licensed
under the same terms, and you confirm you have the right to submit it. Before the first outside contribution is merged,
contributors will be asked to sign a Contributor Licence Agreement (CLA).

Data contributions (service-probe signatures, contribution bundles, watchlist rows) follow
[CONTRIBUTING-DATA.md](CONTRIBUTING-DATA.md).

## Code style

- Python 3.10+, standard library first; new dependencies need a reason in the pull request.
- Every string that reaches output from a remote reply goes through `escape_control`, and keys through `secrets.scrub`.
- Files on disk are only ever read; nothing writes into a user's model folders.
