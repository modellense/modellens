# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""mll's own reference data (v0.31.0): creator prices and model facts from `creators.yaml` (ours) and
models.dev (MIT), kept in `MODELLENS_HOME/refdata.sqlite` (store.py), shipped as `snapshot.json` (built by
`scripts/refdata_snapshot.py` from a recorded body, no fetch). Sources: sources.py; validation: validate.py; matching
and the reference evidence on profiles: match.py. The price check itself is pure and lives in `refine.rebuild`.
"""
from __future__ import annotations

MAX_REFDATA_BYTES = 32 * 1024 * 1024   # decoded bytes read from a reference source's reply (the client's per-call cap)
REQUEST_CAP = 20                       # GETs of one `refdata update`, every source together (0.31.1: 20, was 10)
SOURCE_REQUEST_CAP = 10                # GETs one source may declare (`RefSource.requests`); its client stops past it
STALE_DAYS = 60                        # reference data older than this is said to be so (owner-approved)
REFRESH_DAYS = STALE_DAYS // 2                  # 0.43.7 (F2): a moving as_of alone re-saves a profile after this
PRICE_RATIO = 0.5                      # listed below half the creator's price: the indicator (owner-approved)
PRICE_CONFIDENCE = 0.4                 # a claim compared with a claim
NO_KEY_REASON = "reference data needs none"
