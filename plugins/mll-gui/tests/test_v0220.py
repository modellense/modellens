# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""mll-gui 0.22.0: the page's China group equals the core's (core 0.48.2 hostinfo.COUNTRY_GROUPS)."""
import json
import re
from pathlib import Path

from modellens import hostinfo

STATIC = Path(__file__).resolve().parents[1] / "mll_gui" / "static"


def test_country_groups_pinned_to_the_core():
    src = (STATIC / "endpoints.js").read_text(encoding="utf-8")
    m = re.search(r"const COUNTRY_GROUPS = (\{[^;]*\});", src)
    page = json.loads(re.sub(r"(\w+):", r'"\1":', m.group(1)))
    assert page == {k: list(v) for k, v in hostinfo.COUNTRY_GROUPS.items()}
