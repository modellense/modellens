# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""Layer numbers and tensor kinds from tensor names (v0.13.0: moved out of forensics so presentation code needs no
numpy). `forensics` re-exports these names."""
from __future__ import annotations

import re

LAYER_RE = re.compile(r"(?:^|\.)(?:layers|h|blocks?|blk|layer)\.(\d+)\.")


def layer_of(name: str) -> int | None:
    m = LAYER_RE.search(name)
    return int(m.group(1)) if m else None


def kind_of(name: str) -> str:
    return LAYER_RE.sub(lambda m: m.group(0).replace(m.group(1), "*"), name)


def stack_of(name: str) -> str | None:
    """The name prefix before the layer number (`encoder.blocks` in `encoder.blocks.7.mlp1.weight`)."""
    m = LAYER_RE.search(name)
    return name[:m.start(1)].strip(".") if m else None
