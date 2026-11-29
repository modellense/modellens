# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""v0.39.0 (plan v0.39.0 C8): writes `tests/golden/media-probe-v0.39.0.json`, the `mll probe --media` request bodies
(`python tests/media_probe_capture.py OUT.json`). `tests/test_v0390_media.py` compares the current bodies with it;
changing the bodies, the text or the fixed media is an owner checkpoint."""
from __future__ import annotations

import hashlib
import json
import sys

from modellens import media


def document() -> dict:
    doc = {"_note": "v0.39.0 `mll probe --media` request bodies with model MODEL (plan v0.39.0 C8): the pinned "
                    "free-check text with mll's own fixed media (1x1 PNG, 0.1 s 16 kHz silent wav); changing them is "
                    "an owner checkpoint",
           "prompt": media.PROBE_TEXT, "bodies": {}, "sha256": {},
           "media_sha256": {"png": hashlib.sha256(media.PROBE_PNG).hexdigest(),
                            "wav": hashlib.sha256(media.PROBE_WAV).hexdigest()}}
    for style, names in (("openai", list(media.PROBE_NAMES)), ("anthropic", ["image-in"])):
        for n in names:
            path, body = media.probe_body(n, style, "MODEL")
            doc["bodies"].setdefault(style, {})[n] = {"path": path, "body": body}
            doc["sha256"].setdefault(style, {})[n] = hashlib.sha256(
                json.dumps(body, sort_keys=True).encode()).hexdigest()
    return doc


if __name__ == "__main__":
    with open(sys.argv[1], "w", encoding="utf-8") as f:
        json.dump(document(), f, indent=2)
        f.write("\n")
