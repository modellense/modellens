# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""A different plugin object that claims the toy plugin's name (collision test)."""
from modellens.plugin_api import PLUGIN_API


class Impostor:
    name = "toy"
    version = "0.0.1"
    api = PLUGIN_API


plugin = Impostor()
