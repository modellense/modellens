# STIX 2.1 JSON schemas (vendored test data, BSD-3-Clause)

Agent: CON

Downloaded once on 2026-11-25 (UTC) with the owner's standing approval in the mll-stix 0.1.0 round prompt ("OASIS
schemas: download them"). Test data only: never shipped, never fetched at run time, no jsonschema dependency.

- Source: https://github.com/oasis-open/cti-stix2-json-schemas, branch `stix2.1`, head commit
  `c4f8d589acf2bdb3783655c89e0ffb6e150006ae` (committed 2026-01-19, "Merge updates from master branch into stix2.1
  branch"). Files fetched from
  `https://raw.githubusercontent.com/oasis-open/cti-stix2-json-schemas/c4f8d589acf2bdb3783655c89e0ffb6e150006ae/`
  (pinned by commit, so no branch drift between the commit lookup and the fetch). Two GitHub API reads named the
  branches and the commit; nothing else was fetched.
- Licence: BSD-3-Clause, "Copyright (c) [2016], OASIS Open" (`LICENSE`, fetched from the same commit; GitHub reports
  the repository licence as BSD-3-Clause). Permissive: kept with attribution, listed in THIRD_PARTY_NOTICES.
- Selection: the schemas for the object types the plan may use (`bundle`, `extension-definition`, `identity`,
  `infrastructure`, `note`, `observed-data`, `grouping`, `relationship`, `software`, `url`, `file`) and the closure of
  their `$ref`s (`file.json` and `observed-data.json` reference the other observable types, so those came along).
  `bundle.json`'s `objects` list also references SDO/SRO schemas outside this set (attack-pattern … vulnerability,
  sighting); they were **not** fetched. The test loader resolves a `$ref` to an unstaged object schema to a stub that
  only checks `type` equals that file's type name (so `bundle.json`'s `oneOf` counts stay exact for the types mll
  emits), and validates each object against its own type's schema as well (plan v0.25.0 §4 and revision B1).
- Known upstream defect (plan review v0.25.0 B1): `bundle.json` rejects a `note` or an `extension-definition` object,
  because both match both branches of its custom-object `oneOf` (`core.json`, `cyber-observable-core.json`). Tests
  assert exactly those errors at the bundle level and validate such objects against their own schemas.
- Layout kept as in the repository (`schemas/common`, `schemas/sdos`, `schemas/sros`, `schemas/observables`) so the
  relative `$ref`s (`../common/core.json`) resolve. Every file is kept byte for byte as fetched, never edited. No
  remote `$ref` occurs in these files; the `$id` URLs are left as they are and only ever mapped to local paths by the
  test loader.
- Dialect: `$schema` draft 2020-12. Keywords used across the set: `$id $ref $schema additionalProperties allOf anyOf
  const contains definitions description enum format if items maxLength maximum minItems minLength minProperties
  minimum not oneOf pattern patternProperties properties propertyNames required then title type`; formats `email`,
  `idn-hostname`, `uri`.

| File | Bytes | SHA-256 |
|---|---|---|
| `LICENSE` | 1490 | `6a23b2cdf8fc03e855944a1edcce357100c4fa5d14cb0274bab1aaf85f4c44a5` |
| `schemas/common/binary.json` | 695 | `18d0faef9f42579d5c7f337659ae6f72334029209035c05f21583ae2be17bf25` |
| `schemas/common/bundle.json` | 6457 | `49cc034e8bb0d59ae01f902ad76c3009c996bf3149cfbfcec249c14629d8a494` |
| `schemas/common/core.json` | 4646 | `e8562aa1dd674249c33a640d1d972183256e491b9af81eaa78d102da1c473ffb` |
| `schemas/common/cyber-observable-core.json` | 2835 | `3196a7124b2f77be48bce4552b9cd9dc826bab642e0dfd5b7663f28a37eca0e0` |
| `schemas/common/dictionary.json` | 805 | `4984a232a664bd54d2fb99a49c052a38da2ce90e43995a007a9e5fa8d208c116` |
| `schemas/common/extension-definition.json` | 2749 | `07fc8d42b40f7079d95718468470c1c23dba7659494b1e149a8eeefff1766c39` |
| `schemas/common/extension.json` | 701 | `e4537cf608b709597ede2ad39027defa979df9ad79666b15643d625ac260f15d` |
| `schemas/common/external-reference.json` | 2879 | `ade5360f0e7b0863ad933d34a54802e7ac9e85d1e0db53cf449e43465ba81127` |
| `schemas/common/granular-marking.json` | 1318 | `24c51ff9d99f1902b156e6e04e360e23ea01cded49d07a83fca709cef26884c0` |
| `schemas/common/hashes-type.json` | 1928 | `6493e13b08fbf0ced26e956166e03ab37011ae1bb2c26d80a449ea7c81155c50` |
| `schemas/common/hex.json` | 616 | `d079f4141f68615424756bd74d16b4a47b9a7388dd836845849595db6e59f253` |
| `schemas/common/identifier.json` | 558 | `662be3c490c8f3b2aa82100d1dc41ec1acf93c04d099c857cc2f88217d688524` |
| `schemas/common/kill-chain-phase.json` | 621 | `0ed76e8debb9eb358938e7454953e9fe28865b7941cabbbbf0d134fe7c7a2d7f` |
| `schemas/common/language-content.json` | 1615 | `325b864ce11ec020c6a50d343124cb14d4f08477ddb20088be4b7a25e4179128` |
| `schemas/common/marking-definition.json` | 9274 | `8259e1185380600436986164c401af2ac0d02e7e445957982cb4fd784b1f4f39` |
| `schemas/common/properties.json` | 861 | `ccb1920b6d2c9a80856d36e870163b3b298cf9c3ca42742f3f63dfbc87295754` |
| `schemas/common/timestamp.json` | 510 | `e816ad77e8f46b66aaaacac6b7f5f14dcd9d320c01d992455a7958481337d4d9` |
| `schemas/common/url-regex.json` | 301 | `88a22341762c7b039a1ce349d808a1ed4e0b560af11dbc911532eeb580026115` |
| `schemas/observables/artifact.json` | 3473 | `95b85955aa4fcc118d09f43cb8ee7ccbf19abe63c05d60ca664cfdde10c84db0` |
| `schemas/observables/autonomous-system.json` | 1311 | `bca1d23f58f4dd338afb6c0a0f3d5d6f1e148e1b1471edadb917841d7ba0b98c` |
| `schemas/observables/directory.json` | 1898 | `e2860b91eb26fbdc5868a5d18cfce63af278607b684199e9f18e26cba6cfcdec` |
| `schemas/observables/domain-name.json` | 1228 | `b55ee99bb81a7761f87491bb9b99e6ef50d5fd60086b3371edcf69f1a0108a3d` |
| `schemas/observables/email-addr.json` | 1352 | `8611e65a9be3d67a30150083cd4e7e60f910d316d71680023fa613417d811587` |
| `schemas/observables/email-message.json` | 6417 | `ee56f712c0552fa0750b5e510a89fbdbd11dec15379eacb37a4dd541731dd228` |
| `schemas/observables/file.json` | 21461 | `46fa0ace60a632600d85cb92c69970f3d1219f0d41b1bf1f767e3cc804bc8834` |
| `schemas/observables/ipv4-addr.json` | 1691 | `b49b75c2b47497b71329e7c2162205504daed7a85e411b501f94ec03709f5355` |
| `schemas/observables/ipv6-addr.json` | 2612 | `927d9947761fcb88c9c38529c2ff7b9118047070306db9242cc79952062e6a18` |
| `schemas/observables/mac-addr.json` | 982 | `3b7a9b12f1417351b309ea70c8288023d165977672a59c24e7f4b438e2512079` |
| `schemas/observables/mutex.json` | 869 | `f798fd910c8d7f7c42b10a853db7fdc24318f5a45563715d8414ff2ae06b46b6` |
| `schemas/observables/network-traffic.json` | 11576 | `23d2d00e1a79b7a8e29ae6f5c1c67ac59cc6520a711b6cb9cd5af9c649c0c49a` |
| `schemas/observables/process.json` | 10028 | `b215ea31a2b51329f9fa5ccabdf43f6b0ca2043f6cbb83705b3a48a20da68f39` |
| `schemas/observables/software.json` | 2445 | `63faf92104ffae8e63bbac86beb48803932bdfe5509e14af212f487c2ed03a99` |
| `schemas/observables/url.json` | 868 | `668c7f14ace177984fc9eaed514e1583ddb3c77133f1427e324ad060f05483d2` |
| `schemas/observables/user-account.json` | 6435 | `d51b4e7cb2abba5980eff2e0cee32b34434a40df8d790e9d1cc8d809c100727d` |
| `schemas/observables/windows-registry-key.json` | 3198 | `b86625b39f87766de9895471c9292cc79ec4fe2ab4f11443a94b72d999c3e3ec` |
| `schemas/observables/x509-certificate.json` | 8502 | `c0d0239b2f355325c4557902b0766f68e9e9c41f0c53ac723b24ec852a268369` |
| `schemas/sdos/grouping.json` | 1773 | `4c268d9de42161af4aa910cf92d3e1c2cb45f1657820c94fc356aedbb7d7e42c` |
| `schemas/sdos/identity.json` | 3212 | `c41996dd4c6467465f89bddc3b1c85f64bd70bce8606976a9e40ab19f89831dd` |
| `schemas/sdos/infrastructure.json` | 2730 | `8ac849f0b836ee40df028c2ea24aadf651b4b671469dc8383f0ca369b74a3d45` |
| `schemas/sdos/note.json` | 1627 | `8c5dd42b66f78a8d1a25a022d3d35a0a36980a9b78b7d6bc90104df1201290bc` |
| `schemas/sdos/observed-data.json` | 5708 | `4e69375e7e3e34910f12173d35abb9cb528ebed963f9e90642e39d8833509573` |
| `schemas/sros/relationship.json` | 2839 | `f70c0124084e8d22fc25998e4cae12c19dc96093a152bd93967aa2c7abe84cfc` |
