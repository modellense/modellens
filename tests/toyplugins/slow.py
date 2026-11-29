# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""v0.9.0 shell tests: a command that runs a slow worker under a job (as mll-modify's foreground runs do),
and a command that runs a worker with no job (as `evaluate` on a local model does)."""
import sys

import click

from modellens.plugin_api import PLUGIN_API, Cancelled, run_streaming

WORKER = ("import os, sys, time\nprint('PID', os.getpid(), flush=True)\n"
          "while True:\n    print('tick', flush=True) if sys.argv[1] == 'chatty' else None\n    time.sleep(0.05)\n")


class Slow:
    name = "slow"
    version = "0.0.1"
    api = PLUGIN_API
    pids: list = []

    def commands(self):
        @click.command("slow-job")
        @click.option("--mode", default="quiet")
        @click.pass_obj
        def slow_job(lens, mode):
            """Run a sleeping worker under a job; ends cancelled when the job is cancelled."""
            job = lens.store.create_job("p", "slow", {}, "queued", {})
            jid = job["id"]
            ctx = lens.jobs.context(jid, lens)
            ctx._log = lambda m: (Slow.pids.append(int(m.split()[1])) if m.startswith("PID ") else None,
                                  lens.store.update_job(jid, log_line=m))
            lens.store.update_job(jid, status="running")
            try:
                run_streaming([sys.executable, "-c", WORKER, mode], ctx)
                lens.store.update_job(jid, status="done")
            except Cancelled:
                lens.store.update_job(jid, status="cancelled", message="cancelled")
            click.echo(f"job {jid} {lens.store.get_job(jid)['status']}")

        @click.command("slow-nojob")
        def slow_nojob():
            """Run a sleeping worker with no job."""
            from modellens.plugin_api import Context
            ctx = Context(log=lambda m: Slow.pids.append(int(m.split()[1])) if m.startswith("PID ") else None)
            run_streaming([sys.executable, "-c", WORKER, "quiet"], ctx)
        return [slow_job, slow_nojob]


plugin = Slow()
