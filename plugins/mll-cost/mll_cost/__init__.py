# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""mll-cost: cost estimates before API requests, a `--max-cost` cap, a confirmation in the shell, and a local monthly
ledger of the usage APIs report. Built only on `modellens.plugin_api` 2 (request hooks)."""
from __future__ import annotations

__version__ = "0.1.11"
PLUGIN_API = 2


class CostState(dict):
    """0.1.8 (core): `lens.ext["cost"]`, still equal to 0.1.7's `{"ready": True}`, plus `read_api`."""

    def read_api(self):
        from . import read_api
        return read_api


class CostPlugin:
    name = "cost"
    version = __version__
    api = PLUGIN_API

    def __init__(self):
        self.ready = False            # set by setup; --max-cost refuses while False
        self.lens = None

    def setup(self, lens):
        self.lens = lens              # nothing here can fail
        self.ready = True
        return CostState(ready=True)

    def commands(self):
        from .cli import commands
        return commands(self)

    def request_options(self):
        from .core import max_cost_option
        return [max_cost_option(self)]

    def before_requests(self, plan):
        from .core import before
        return before(self, plan)        # 0.1.2: the estimate as data (the core shows it in a plan-only document)

    def after_request(self, record):
        from .core import after
        after(self, record)

    def doctor(self):
        from .core import doctor
        return doctor()


plugin = CostPlugin()
