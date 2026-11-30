# Changelog (mll-stix)

## [Unreleased]

<!-- DRAFT from upstream v0.44.1: review before release -->
## [0.1.3] - 2026-11-30
Packaging alignment only (the community edition has always been Apache-2.0).
### Changed
- Packaging aligned with the upstream project: LICENSE and NOTICE texts and `license`/`license-files` metadata as before (the community edition has always been Apache-2.0); no change in behaviour.
- Extension-definition version 1.0.1 (`modified` 2026-11-30, `created` unchanged): its plain-text schema and the shipped JSON schema (`mll_stix/schemas/mll-model-profile-1.0.1.json`, replacing 1.0.0) name Apache-2.0; nothing else in a bundle changes.

## [0.1.2] - 2026-11-29

First public community release, under the Apache License 2.0. `mll show --format stix`: a STIX 2.1 JSON bundle of a profile.
