# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""Dependency discovery: what is installed here, what each dependency is for, and whether the worker interpreter runs
(`mll doctor`, GET /doctor)."""
from __future__ import annotations

import importlib.util
import os
import shutil
import sys
from pathlib import Path


def has(*modules: str) -> bool:
    return all(importlib.util.find_spec(m) is not None for m in modules)


def missing(*modules: str) -> list[str]:
    return [m for m in modules if importlib.util.find_spec(m) is None]


def python() -> str:
    """Interpreter for worker subprocesses ($MODELLENS_PYTHON): local generation and plugin workers
    (can point at a GPU venv)."""
    return os.environ.get("MODELLENS_PYTHON", sys.executable)


def llama_cpp() -> dict[str, str | None]:
    """Locate llama.cpp tools: $LLAMA_CPP_DIR first, then PATH."""
    root = os.environ.get("LLAMA_CPP_DIR")
    found: dict[str, str | None] = {"convert": None, "quantize": None}
    if root:
        r = Path(root)
        for c in (r / "convert_hf_to_gguf.py", r / "convert-hf-to-gguf.py"):
            if c.exists():
                found["convert"] = str(c)
                break
        for q in (r / "build" / "bin" / "llama-quantize", r / "llama-quantize", r / "build" / "bin" / "quantize",
                  r / "quantize"):
            if q.exists():
                found["quantize"] = str(q)
                break
    found["quantize"] = found["quantize"] or shutil.which("llama-quantize")
    found["convert"] = found["convert"] or shutil.which("convert_hf_to_gguf.py")
    return found


def report() -> dict:
    """What each backend can use on this machine (shown by `modellens doctor`)."""
    return {
        "numpy": has("numpy"),
        "torch": has("torch"),
        "transformers": has("transformers"),
        "worker_python": python(),          # was training_python before 0.9.2
    }


# v0.19.1: one table for `mll doctor` and GET /doctor. `needed_for` comes from the code: the modules that import the
# package and the `deps.has`/`deps.missing` call sites (service.fingerprint_build, evals.evaluators, workers.py,
# mll-modify's workers). `missing` is None for a required dependency.
TRAIN_EXTRA = ("`uv sync --extra train` (together with the extras you already use, e.g. `--extra modify`: uv removes "
               "the ones you leave out), or point MODELLENS_PYTHON at an environment that has it")
DESCRIPTIONS: dict[str, dict] = {
    "numpy": {
        "what": "array maths",
        "needed_for": "weight inspect and diff (safetensors and checkpoints)",
        "missing": None},
    "torch": {
        "what": "PyTorch tensor library",
        "needed_for": "local generation in the worker (evaluate on model folders), plugin workers",
        "missing": "evaluate on local model folders stops (endpoints and weight forensics do not need it); add it "
                   "with " + TRAIN_EXTRA},
    "transformers": {
        "what": "Hugging Face model and tokenizer loading",
        "needed_for": "local generation in the worker, with torch",
        "missing": "evaluate on local model folders stops; add it with " + TRAIN_EXTRA},
    "worker_python": {
        "what": "the interpreter for worker subprocesses",
        "needed_for": "local generation and plugin workers ($MODELLENS_PYTHON, default the current interpreter)",
        "missing": None},
}
CHECK_TIMEOUT = 5.0
_CHECK = ("import sys, json, importlib.util as u; "
          "print(json.dumps({m: u.find_spec(m) is not None for m in ('torch', 'transformers')}))")


def version_of(module: str) -> str | None:
    """The installed version from the package metadata; nothing is imported."""
    try:
        from importlib.metadata import version
        return version(module)
    except Exception:  # noqa: BLE001 — no metadata (a plain module on the path): installed, version unknown
        return None


def check_python(path: str, timeout: float = CHECK_TIMEOUT) -> tuple[bool, str | None, dict]:
    """(runs, the reason when it does not, {module: importable there}). The path must exist, be an executable file
    and run a one-line `import sys` within `timeout` seconds; a bare command name is looked up on PATH."""
    import json
    import subprocess
    if not path:
        return False, "not found", {}
    found = path if os.path.sep in path or (os.path.altsep and os.path.altsep in path) else shutil.which(path)
    if not found or not os.path.exists(found):
        return False, "not found", {}
    if os.path.isdir(found):
        return False, "a directory, not an interpreter", {}
    if not os.access(found, os.X_OK):
        return False, "not executable", {}
    try:         # bytes, decoded leniently: a program that is not Python may print anything (work review F2)
        r = subprocess.run([found, "-c", _CHECK], capture_output=True, timeout=timeout, stdin=subprocess.DEVNULL)
    except subprocess.TimeoutExpired:
        return False, f"timed out after {timeout:g} s", {}
    except OSError as exc:
        return False, f"could not be started ({exc.strerror or type(exc).__name__})", {}
    if r.returncode:
        return False, f"exit status {r.returncode}", {}
    try:         # the answer is the proof that it ran Python (work review F3: `true` exits 0 too)
        mods = json.loads(r.stdout.decode("utf-8", "replace").strip().splitlines()[-1])
        if not isinstance(mods, dict) or set(mods) != {"torch", "transformers"}:
            raise ValueError
        mods = {k: bool(v) for k, v in mods.items()}
    except (ValueError, IndexError):
        return False, "did not answer as a Python interpreter", {}
    return True, None, mods


def details() -> list[dict]:
    """v0.19.1: one record per dependency, in `report()`'s order: name, ok, version, description, reason, source, and
    `missing` (what stops and how to add it) for an optional dependency that is not installed. "ok" for a package means
    installed (its import spec exists); doctor never imports it. `worker_python` is ok only when it runs."""
    path = python()
    from_env = "MODELLENS_PYTHON" in os.environ
    runs, reason, mods = check_python(path)
    # as service.py and evaluators.py decide it: by the path as given. A venv's bin/python is a symlink to its base
    # interpreter, so resolving it would take another environment for this one (work review F1).
    other = path != sys.executable
    out = []
    for name, d in DESCRIPTIONS.items():
        rec = {"name": name, "ok": True, "version": None, "description": f"{d['what']}: {d['needed_for']}",
               "reason": None, "source": None, "missing": None}
        if name == "worker_python":
            rec.update(ok=runs, reason=reason, path=path, modules=mods,
                       source="MODELLENS_PYTHON" if from_env else "the current interpreter")
        else:
            rec["ok"] = has(name)
            rec["version"] = version_of(name) if rec["ok"] else None
            if not rec["ok"]:
                rec["reason"] = "not installed"
                rec["missing"] = d["missing"]
                if rec["missing"] and runs and other and mods.get(name):
                    rec["missing"] = ("not in this environment, but worker_python has it, so local generation works; "
                                      "to add it here: " + TRAIN_EXTRA)
        out.append(rec)
    return out
