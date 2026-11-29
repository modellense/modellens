# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""A stand-in for `mll` in subprocess tests (analysis slot, document jobs). Controlled by the JSON file named in
FAKE_CTL: {"mode": doc|block|big|fail|stderr, "n": tensors or bytes, "fifo": path}. Every call appends its argv to
FAKE_LOG. `block` waits on a FIFO the test opens (no sleep, no loop). 0.4.2: `trap0` blocks like `block` but answers
SIGINT by printing `text` and exiting 0 (a run that finishes cleanly after Stop)."""
import json
import os
import sys

args = sys.argv[1:]
with open(os.environ["FAKE_LOG"], "a") as f:
    f.write(json.dumps(args) + "\n")
ctl = json.load(open(os.environ["FAKE_CTL"]))
mode = ctl.get("mode", "doc")
print("progress: started", file=sys.stderr, flush=True)
if mode == "trap0":
    import signal

    def _done(*_):
        sys.stdout.write(ctl["text"])
        sys.stdout.flush()
        os._exit(0)
    signal.signal(signal.SIGINT, _done)
    print("progress: trapping", file=sys.stderr, flush=True)
if mode in ("block", "trap0"):
    with open(ctl["fifo"]) as fifo:          # blocks until the test (or a kill) ends it
        fifo.read()
if mode == "fail":
    print("Error: no such model", file=sys.stderr)
    sys.exit(1)
if mode == "big":
    sys.stdout.write("x" * int(ctl["n"]))
    sys.exit(0)
if mode == "raw":
    sys.stdout.write(ctl["text"])
    sys.exit(int(ctl.get("code", 0)))
n = int(ctl.get("n", 3))
doc = {"path": "/m", "format": "safetensors", "tensors": [{"name": f"model.layers.{i % 40}.t{i}", "numel": n - i,
                                                           "layer": i % 40} for i in range(n)],
       "anomalies": [{"kind": "outlier", "tensor": f"t{i}"} for i in range(min(n, 5))], "totals": {"tensors": n},
       "argv": args, "secret": os.environ.get("MODELLENS_API_KEY", "")}
print(json.dumps(doc))
print("progress: done", file=sys.stderr, flush=True)
