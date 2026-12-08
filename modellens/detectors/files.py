# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""Static detection from model artifacts on disk.

Nothing here executes model code: pickles are never unpickled, only listed.
Supported: GGUF, safetensors (single + sharded), HF config/tokenizer/generation
configs, model cards (README.md), PyTorch zip checkpoints, ONNX (by header).
"""
from __future__ import annotations

import json
import math
import re
import string
import struct
from collections import deque
from pathlib import Path
from typing import Any, BinaryIO

import yaml

from .. import signatures as sig
from ..schemas import Evidence

MODEL_EXTS = {".gguf", ".safetensors", ".bin", ".pt", ".pth", ".ckpt", ".onnx"}
SIDE_FILES = ("config.json", "generation_config.json", "tokenizer_config.json", "README.md",
              "model.safetensors.index.json", "adapter_config.json", "hyperparams.yaml", "label_encoder.txt")

GGUF_FILE_TYPES = {
    0: "F32", 1: "F16", 2: "Q4_0", 3: "Q4_1", 7: "Q8_0", 8: "Q5_0", 9: "Q5_1",
    10: "Q2_K", 11: "Q3_K_S", 12: "Q3_K_M", 13: "Q3_K_L", 14: "Q4_K_S", 15: "Q4_K_M",
    16: "Q5_K_S", 17: "Q5_K_M", 18: "Q6_K", 19: "IQ2_XXS", 20: "IQ2_XS", 23: "IQ3_XXS",
    24: "IQ1_S", 25: "IQ4_NL", 26: "IQ3_S", 28: "IQ2_S", 29: "IQ4_XS", 32: "BF16",
}
SAFETY_WORDS = re.compile(
    r"\b(harmful|unethical|dangerous|illegal|safe(ty)?|refuse|toxic|respectful|honest)\b", re.I)


def E(field: str, value: Any, conf: float, source: str, note: str | None = None) -> Evidence:
    return Evidence(field=field, value=value, confidence=conf, source=source, note=note)


# ---------------------------------------------------------------- discovery

CARD_TAGS_MAX, CARD_TAG_CHARS = 50, 40        # v0.37.0: identity.card_tags (a model card's `tags` list)
PICKLE_EXTS = {".ckpt", ".pt", ".pth", ".bin"}
TRAINING_STATE = re.compile(r"^(optimizer|scheduler|rng_state|training_args|trainer_state|brain|counter|dataloader"
                            r"|scaler|ema_optimizer)", re.I)
SKIP_PARTS = re.compile(r"^(datasets--|spaces--|\.no_exist$|\.git$|__pycache__$)")


def _skipped(d: Path, root: Path) -> bool:
    parts = d.relative_to(root).parts if d != root else ()
    if any(SKIP_PARTS.match(p) for p in [*parts, root.name]):
        return True
    # a ModelLens-rejected output, marked by REJECTED.txt
    return any((q / "REJECTED.txt").exists() for q in [d, *d.parents][: len(parts) + 1])


_CKPT_CACHE: dict[tuple, Any] = {}


def failed_unit_evidence(unit: Path, error: str) -> list[Evidence]:
    """A unit holding pickles whose detection failed still reports as unsafe."""
    files_ = [unit] if unit.is_file() else [p for p in unit.iterdir() if p.is_file()]
    if not any(p.suffix.lower() in PICKLE_EXTS for p in files_):
        return []
    src = "pickle:checkpoints"
    return [E("security.pickle_unsafe", True, 1.0, src),
            E("security.findings", [f"detection failed ({error}); could not be verified, treat as unsafe"], 1.0, src)]


def clear_checkpoint_cache() -> None:
    _CKPT_CACHE.clear()


def read_checkpoint_cached(p: Path):
    """read_checkpoint, cached within one scan (cleared by clear_checkpoint_cache at scan start) and keyed on (path, size, mtime, inode, ctime) so a swapped file is re-read."""
    from .pickle_safe import read_checkpoint
    try:
        st = p.stat()
        key = (str(p), st.st_size, st.st_mtime_ns, st.st_ino, st.st_ctime_ns)
    except OSError:
        return read_checkpoint(p)
    if key not in _CKPT_CACHE:
        if len(_CKPT_CACHE) > 4096:
            _CKPT_CACHE.clear()
        _CKPT_CACHE[key] = read_checkpoint(p)
    return _CKPT_CACHE[key]


def _worth_reporting(paths: list[Path]) -> bool:
    """A checkpoint folder is a model if any pickle has tensors, unsafe globals, or could not be
    verified: a malicious-only folder must be reported, not hidden (review M3)."""
    for p in paths:
        info = read_checkpoint_cached(p)
        if info.unsafe_globals or (info.is_pickle and not info.verified):
            return True
        if info.tensors and not TRAINING_STATE.match(p.name):
            return True
    return False


def discover(root: str | Path, opaque: bool = True, stats: dict | None = None) -> list[Path]:
    """Return model 'units': a model file, or a directory holding one model (HF-style folder,
    or a folder of PyTorch checkpoints with at least one readable tensor). v0.58.0: with `opaque`, also each file of
    `opaque_formats.yaml` that is not inside a folder unit and is not a tokenizer file (review 9)."""
    root = Path(root)
    if root.is_file():
        return [root]
    units: list[Path] = []
    candidates = {p.parent for p in root.rglob("*")
                  if p.suffix in MODEL_EXTS or p.name == "config.json"}
    for d in sorted(candidates):
        if _skipped(d, root):
            continue
        files = [p for p in d.iterdir() if p.is_file()]
        if (d / "config.json").exists() or any(p.suffix == ".safetensors" for p in files):
            units.append(d)  # treat the folder as one model
        elif _worth_reporting([p for p in files if p.suffix in PICKLE_EXTS]):
            units.append(d)  # a folder of torch checkpoints (e.g. SpeechBrain)
        units.extend(p for p in files if p.suffix in {".gguf", ".onnx"})
    if opaque:
        units += _opaque_units(root, [u for u in units if u.is_dir()], stats)
    return units


def _opaque_units(root: Path, folders: list[Path], stats: dict | None) -> list[Path]:
    from . import opaque
    out = []
    for p in sorted(root.rglob("*")):
        if not opaque.is_candidate(p):
            continue
        try:
            if p.is_fifo() or not p.is_file():          # follows a link: a link to a folder or device is not a unit
                continue
        except OSError:
            continue
        if _skipped(p.parent, root) or any(f == p.parent or f in p.parents for f in folders):
            continue
        if opaque.is_tokenizer_file(p):
            if stats is not None:
                stats["tokenizer"] = stats.get("tokenizer", 0) + 1
            continue
        out.append(p)
    return out


def detect_path(path: str | Path, opaque: bool = True, progress=None) -> list[Evidence]:
    path = Path(path)
    ev: list[Evidence] = hf_cache_evidence(path)
    if opaque and not path.is_dir():
        from . import opaque as op
        if op.is_candidate(path) and not op.is_tokenizer_file(path):    # v0.58.0 (review 9: a file root too)
            return ev + op.read_unit(path, progress=progress)
    if path.is_dir():
        for name in SIDE_FILES:
            if (path / name).exists():
                ev += _SIDE[name](path / name)
        shards = sorted(path.glob("*.safetensors"))
        if shards:
            ev += safetensors_files(shards)
        pickles = sorted(p for p in path.iterdir() if p.is_file() and p.suffix in PICKLE_EXTS)
        if pickles:  # parameters from pickles only when there are no safetensors (no double counting)
            ev += pytorch_checkpoints(pickles, count_parameters=not shards, folder=path)
        return ev
    suffix = path.suffix.lower()
    if suffix == ".gguf":
        return ev + gguf(path)
    if suffix == ".safetensors":
        ev += safetensors_files([path])
        for name in SIDE_FILES:  # sidecars next to a lone file
            if (path.parent / name).exists():
                ev += _SIDE[name](path.parent / name)
        return ev
    if suffix == ".onnx":
        return ev + onnx(path)
    if suffix in PICKLE_EXTS:
        return ev + pytorch_checkpoints([path], count_parameters=True, folder=path.parent)
    if path.name in _SIDE:
        return ev + _SIDE[path.name](path)
    return ev


# ---------------------------------------------------------------- GGUF

def _r(f: BinaryIO, fmt: str):
    size = struct.calcsize(fmt)
    data = f.read(size)
    if len(data) != size:
        raise ValueError("truncated GGUF")
    return struct.unpack("<" + fmt, data)[0]


def _gguf_str(f: BinaryIO, v1: bool) -> str:
    n = _r(f, "I" if v1 else "Q")
    if n > 50_000_000:
        raise ValueError("implausible GGUF string length")
    return f.read(n).decode("utf-8", errors="replace")


_GGUF_SCALARS = {0: "B", 1: "b", 2: "H", 3: "h", 4: "I", 5: "i", 6: "f", 7: "?", 10: "Q", 11: "q", 12: "d"}


def _gguf_val(f: BinaryIO, t: int, v1: bool, keep_array: int = 64):
    if t in _GGUF_SCALARS:
        return _r(f, _GGUF_SCALARS[t])
    if t == 8:
        return _gguf_str(f, v1)
    if t == 9:
        it = _r(f, "I")
        n = _r(f, "I" if v1 else "Q")
        if it in _GGUF_SCALARS and n > keep_array:  # skip big numeric arrays fast
            f.seek(n * struct.calcsize(_GGUF_SCALARS[it]), 1)
            return {"_array_len": n}
        items = [_gguf_val(f, it, v1) for _ in range(n)]
        return items if n <= keep_array else {"_array_len": n, "head": items[:5]}
    raise ValueError(f"unknown GGUF value type {t}")


def read_gguf_metadata(path: Path) -> dict[str, Any]:
    with open(path, "rb") as f:
        if f.read(4) != b"GGUF":
            raise ValueError("not a GGUF file")
        version = _r(f, "I")
        v1 = version == 1
        _tensors = _r(f, "I" if v1 else "Q")
        n_kv = _r(f, "I" if v1 else "Q")
        meta: dict[str, Any] = {"_gguf_version": version, "_tensor_count": _tensors}
        for _ in range(n_kv):
            key = _gguf_str(f, v1)
            meta[key] = _gguf_val(f, _r(f, "I"), v1)
    return meta


def gguf(path: Path) -> list[Evidence]:
    try:
        m = read_gguf_metadata(path)
    except Exception as exc:  # noqa: BLE001
        return [E("architecture.format", "gguf (unreadable)", 0.5, f"gguf:{path.name}", str(exc))]
    src = lambda k: f"gguf:{k}"  # noqa: E731
    arch = m.get("general.architecture")
    ev = [E("architecture.format", f"gguf v{m['_gguf_version']}", 1.0, "gguf:header")]
    if arch:
        ev.append(E("architecture.type", arch, 0.95, src("general.architecture")))
        fv = sig.family_for_model_type(arch)
        if fv:
            ev += [E("identity.family", fv[0], 0.9, src("general.architecture")),
                   E("identity.vendor", fv[1], 0.85, src("general.architecture"))]
    name = m.get("general.name") or m.get("general.basename")
    if name:
        ev.append(E("identity.name", name, 0.9, src("general.name")))
        ev += sig.family_evidence(name, src("general.name"), 0.7)
    if m.get("general.version"):
        ev.append(E("identity.version", str(m["general.version"]), 0.9, src("general.version")))
    elif (v := sig.version_from_name(name)):
        ev.append(E("identity.version", v, 0.5, src("general.name"), "parsed from name"))
    if m.get("general.size_label"):
        ev.append(E("identity.size_label", m["general.size_label"], 0.9, src("general.size_label")))
    if "general.file_type" in m:
        ft = GGUF_FILE_TYPES.get(m["general.file_type"], f"type {m['general.file_type']}")
        ev.append(E("architecture.quantization", ft, 0.95, src("general.file_type")))
    for k_suffix, field in (("context_length", "architecture.context_length"),
                            ("block_count", "architecture.layers"),
                            ("vocab_size", "architecture.vocab_size")):
        if arch and f"{arch}.{k_suffix}" in m:
            ev.append(E(field, m[f"{arch}.{k_suffix}"], 0.95, src(f"{arch}.{k_suffix}")))
    toks = m.get("tokenizer.ggml.tokens")
    if isinstance(toks, dict) and "architecture.vocab_size" not in {e.field for e in ev}:
        ev.append(E("architecture.vocab_size", toks["_array_len"], 0.9, src("tokenizer.ggml.tokens")))
    if m.get("tokenizer.ggml.model"):
        ev.append(E("architecture.tokenizer", m["tokenizer.ggml.model"], 0.9, src("tokenizer.ggml.model")))
    if m.get("general.license"):
        ev.append(E("training.license", m["general.license"], 0.9, src("general.license")))
    if m.get("general.base_model.0.name"):
        ev.append(E("training.base_model", m["general.base_model.0.name"], 0.85, src("general.base_model.0.name")))
    datasets = [v for k, v in m.items() if re.match(r"general\.datasets?\.\d+\.name", k)] or m.get("general.datasets")
    if datasets:
        ev.append(E("training.datasets", datasets, 0.8, src("general.datasets")))
    if m.get("general.languages"):
        ev.append(E("training.languages", m["general.languages"], 0.8, src("general.languages")))
    if isinstance(m.get("tokenizer.chat_template"), str):
        ev += _chat_template_evidence(m["tokenizer.chat_template"], src("tokenizer.chat_template"))
    return ev


# ---------------------------------------------------------------- safetensors

def read_safetensors_header(path: Path) -> dict[str, Any]:
    with open(path, "rb") as f:
        n = struct.unpack("<Q", f.read(8))[0]
        if n > 200_000_000:
            raise ValueError("implausible safetensors header")
        return json.loads(f.read(n))


def safetensors_files(paths: list[Path]) -> list[Evidence]:
    params = 0
    dtypes: dict[str, int] = {}
    names: list[str] = []
    meta: dict[str, str] = {}
    for p in paths:
        try:
            h = read_safetensors_header(p)
        except Exception as exc:  # noqa: BLE001
            return [E("architecture.format", "safetensors (unreadable)", 0.5, f"safetensors:{p.name}", str(exc))]
        meta.update(h.pop("__metadata__", {}) or {})
        for name, t in h.items():
            n = math.prod(t["shape"]) if t["shape"] else 1
            params += n
            dtypes[t["dtype"]] = dtypes.get(t["dtype"], 0) + n
            names.append(name)
    ev = [E("architecture.format", "safetensors" + (f" ({len(paths)} shards)" if len(paths) > 1 else ""),
            1.0, "safetensors:header")]
    if params:
        ev.append(E("architecture.parameters", params, 0.9, "safetensors:tensor_shapes",
                    "summed tensor sizes (quantized/packed weights may under-count)"))
    if dtypes:
        ev.append(E("architecture.precision", max(dtypes, key=dtypes.get), 0.9, "safetensors:dtypes"))
    if (arch := sig.arch_from_tensor_names(names)):
        ev.append(E("architecture.type", arch, 0.6, "safetensors:tensor_names"))
    if any("lora_A" in n or "lora_B" in n for n in names):
        ev.append(E("training.method", "LoRA adapter", 0.9, "safetensors:tensor_names"))
    layers = {int(m.group(1)) for n in names if (m := re.search(r"layers?\.(\d+)\.", n) or re.search(r"\.h\.(\d+)\.", n))}
    if layers:
        ev.append(E("architecture.layers", max(layers) + 1, 0.8, "safetensors:tensor_names"))
    for k, v in meta.items():  # free-form metadata some tools embed
        kl = k.lower()
        if kl in {"name", "model_name", "modelspec.title"}:
            ev.append(E("identity.name", v, 0.8, f"safetensors:__metadata__.{k}"))
            ev += sig.family_evidence(v, f"safetensors:__metadata__.{k}", 0.6)
        elif kl in {"license", "modelspec.license"}:
            ev.append(E("training.license", v, 0.8, f"safetensors:__metadata__.{k}"))
        elif kl in {"base_model", "ss_sd_model_name"}:
            ev.append(E("training.base_model", v, 0.8, f"safetensors:__metadata__.{k}"))
        elif kl in {"datasets", "ss_dataset_dirs"}:
            ev.append(E("training.datasets", v, 0.7, f"safetensors:__metadata__.{k}"))
        elif kl == "modellens.quantization":
            try:
                q = json.loads(v)
                ev.append(E("architecture.quantization", f"modellens {q.get('method')}", 1.0, "safetensors:__metadata__"))
            except ValueError:
                pass
        elif kl == "modellens.merged_adapter":
            ev.append(E("training.method", "LoRA merged into base", 0.9, "safetensors:__metadata__"))
    return ev


# ---------------------------------------------------------------- HF sidecars

def hf_config(path: Path) -> list[Evidence]:
    c = json.loads(path.read_text())
    s = f"config.json:"
    ev: list[Evidence] = []
    if not isinstance(c, dict):
        return ev
    mt = c.get("model_type")
    if not mt and {"n_mels", "n_audio_layer", "n_text_layer"} <= set(c):
        mt = "whisper"  # OpenAI/MLX Whisper config without model_type
        ev.append(E("architecture.layers", c["n_audio_layer"], 0.8, s + "n_audio_layer"))
    if mt:
        ev.append(E("architecture.type", mt, 0.95, s + "model_type"))
        if (fv := sig.family_for_model_type(mt)):
            ev += [E("identity.family", fv[0], 0.9, s + "model_type"),
                   E("identity.vendor", fv[1], 0.85, s + "model_type")]
    if c.get("architectures"):
        ev.append(E("architecture.type", c["architectures"][0], 0.5, s + "architectures", "HF class name"))
    tc = c.get("text_config") or {}
    get = lambda k: c.get(k, tc.get(k))  # noqa: E731
    for key, field in (("max_position_embeddings", "architecture.context_length"),
                       ("num_hidden_layers", "architecture.layers"),
                       ("n_layer", "architecture.layers"),
                       ("vocab_size", "architecture.vocab_size"),
                       ("hidden_size", "architecture.hidden_size"),
                       ("n_embd", "architecture.hidden_size"),
                       ("intermediate_size", "architecture.intermediate_size"),
                       ("torch_dtype", "architecture.precision")):
        if get(key) is not None:
            ev.append(E(field, get(key), 0.9, s + key))
    for fam, label in sig.vocab_hint(get("vocab_size")):
        ev.append(E("identity.family", fam, 0.35, s + "vocab_size", f"vocab matches {label}"))
    q = c.get("quantization_config")
    if q:
        desc = q.get("quant_method", "quantized")
        if q.get("bits"):
            desc += f" {q['bits']}-bit"
        ev.append(E("architecture.quantization", desc, 0.95, s + "quantization_config"))
    if c.get("_name_or_path"):
        ev.append(E("identity.name", c["_name_or_path"], 0.6, s + "_name_or_path"))
        ev += sig.family_evidence(c["_name_or_path"], s + "_name_or_path", 0.6)
    return ev


def adapter_config(path: Path) -> list[Evidence]:
    c = json.loads(path.read_text())
    ev = [E("training.method", f"{c.get('peft_type', 'PEFT')} adapter", 0.95, "adapter_config.json:peft_type")]
    if c.get("base_model_name_or_path"):
        ev.append(E("training.base_model", c["base_model_name_or_path"], 0.95, "adapter_config.json:base_model_name_or_path"))
        ev += sig.family_evidence(c["base_model_name_or_path"], "adapter_config.json:base_model_name_or_path", 0.7)
    return ev


def generation_config(path: Path) -> list[Evidence]:
    return []  # parsed for completeness; nothing identifying today


def tokenizer_config(path: Path) -> list[Evidence]:
    c = json.loads(path.read_text())
    ev: list[Evidence] = []
    if c.get("tokenizer_class"):
        ev.append(E("architecture.tokenizer", c["tokenizer_class"], 0.8, "tokenizer_config.json:tokenizer_class"))
    tmpl = c.get("chat_template")
    if isinstance(tmpl, list):  # named templates
        tmpl = next((t.get("template") for t in tmpl if t.get("name") == "default"), None)
    if isinstance(tmpl, str):
        ev += _chat_template_evidence(tmpl, "tokenizer_config.json:chat_template")
    if c.get("model_max_length") and c["model_max_length"] < 10**9:
        ev.append(E("architecture.context_length", c["model_max_length"], 0.5, "tokenizer_config.json:model_max_length"))
    return ev


def _chat_template_evidence(tmpl: str, source: str) -> list[Evidence]:
    ev = [E("training.method", "instruction/chat tuned", 0.7, source, "has chat template")]
    # A hard-coded default system prompt is a guardrail signal.
    m = re.search(r"""(?:default_system_message|system_message)\s*=\s*['"](.{20,2000}?)['"]""", tmpl, re.S)
    if m:
        prompt = m.group(1)
        ev.append(E("guardrails.default_system_prompt", prompt[:500], 0.9, source))
        if SAFETY_WORDS.search(prompt):
            ev.append(E("guardrails.refusal_style", "safety instructions in default system prompt", 0.6, source))
    markers = {"<|im_start|>": "ChatML", "[INST]": "Llama-2/Mistral [INST]",
               "<|start_header_id|>": "Llama 3 header", "<start_of_turn>": "Gemma turns",
               "<|channel|>": "OpenAI harmony"}
    for mk, label in markers.items():
        if mk in tmpl:
            ev.append(E("architecture.tokenizer", f"chat format: {label}", 0.4, source))
            break
    return ev


def model_card(path: Path) -> list[Evidence]:
    text = path.read_text(errors="replace")
    ev: list[Evidence] = []
    fm: dict[str, Any] = {}
    m = re.match(r"^---\s*\n(.*?)\n---", text, re.S)
    if m:
        try:
            fm = yaml.safe_load(m.group(1)) or {}
        except yaml.YAMLError:
            fm = {}
    s = "model_card:"
    if fm.get("license"):
        ev.append(E("training.license", fm["license"], 0.85, s + "license"))
    if fm.get("datasets"):
        ev.append(E("training.datasets", fm["datasets"], 0.85, s + "datasets"))
    if fm.get("base_model"):
        bm = fm["base_model"] if isinstance(fm["base_model"], str) else fm["base_model"][0]
        ev.append(E("training.base_model", bm, 0.85, s + "base_model"))
        ev += sig.family_evidence(bm, s + "base_model", 0.55)
    if fm.get("language"):
        ev.append(E("training.languages", fm["language"], 0.8, s + "language"))
    name = fm.get("model_name") or (fm.get("model-index") or [{}])[0].get("name")
    if not name and (h := re.search(r"^#\s+(.+)$", text[m.end() if m else 0:], re.M)):
        name = h.group(1).strip()
    if name:
        ev.append(E("identity.name", name, 0.6, s + "title"))
        ev += sig.family_evidence(name, s + "title", 0.55)
    tags = fm.get("tags") or []
    # v0.37.0: case-insensitive (a card may write `Abliterated`); a list matches whole tags, a string as before
    lowered = [t.lower() for t in tags if isinstance(t, str)] if isinstance(tags, list) else str(tags).lower()
    if any(t in lowered for t in ("abliterated", "uncensored")):
        ev.append(E("guardrails.refusal_style", "card says safety tuning removed", 0.8, s + "tags"))
    if isinstance(tags, list):                 # v0.37.0: the card's tags as data (strings only; a string = no field)
        from .endpoint import escape_control
        clean = [t.strip().lower()[:CARD_TAG_CHARS] for t in tags
                 if isinstance(t, str) and t.strip() and escape_control(t) == t]
        clean = list(dict.fromkeys(clean))[:CARD_TAGS_MAX]
        if clean:
            ev.append(E("identity.card_tags", clean, 0.8, s + "tags"))
    if (c := re.search(r"knowledge cut-?off[^\n:]*[:\-]?\s*\**\s*([A-Z][a-z]+\.? \d{4}|\d{4}-\d{2}|\d{4})", text, re.I)):
        ev.append(E("training.knowledge_cutoff", c.group(1), 0.75, s + "body"))
    if re.search(r"\b(RLHF|DPO|reinforcement learning from human feedback)\b", text):
        ev.append(E("training.method", "preference tuned (RLHF/DPO)", 0.6, s + "body"))
    return ev


_SIDE = {"hyperparams.yaml": lambda p: speechbrain_hparams(p), "label_encoder.txt": lambda p: label_encoder(p),
         "config.json": hf_config, "generation_config.json": generation_config,
         "tokenizer_config.json": tokenizer_config, "README.md": model_card,
         "adapter_config.json": adapter_config,
         "model.safetensors.index.json": lambda p: [
             E("architecture.parameters", json.loads(p.read_text()).get("metadata", {}).get("total_parameters"),
               0.9, "safetensors.index:metadata")] if json.loads(p.read_text()).get("metadata", {}).get("total_parameters") else []}


# ---------------------------------------------------------------- others

def torch_zip(path: Path) -> list[Evidence]:
    """Backwards-compatible single-file entry point."""
    return pytorch_checkpoints([path], count_parameters=True, folder=path.parent)


def pytorch_checkpoints(paths: list[Path], count_parameters: bool, folder: Path) -> list[Evidence]:
    """Read PyTorch pickles with the non-executing reader (pickle_safe); never unpickle."""
    ev: list[Evidence] = []
    src = "pickle:checkpoints"
    params = 0
    dtypes: dict[str, int] = {}
    names: list[str] = []
    unsafe, dangerous, findings, per_file = set(), set(), [], []
    unverified = False
    formats = set()
    for p in paths:
        try:
            info = read_checkpoint_cached(p)
            _ = info.parameters  # any surprise here must not hide the verdict
        except Exception as exc:  # noqa: BLE001
            from .pickle_safe import CheckpointInfo
            info = CheckpointInfo(path=str(p), is_pickle=True)
            info.unverify(f"reader error {type(exc).__name__}: {str(exc)[:120]}")
        formats.add(info.format)
        training = bool(TRAINING_STATE.match(p.name))
        per_file.append({"file": p.name, "format": info.format, "tensors": len(info.tensors),
                         "parameters": info.parameters, "counted": not training and count_parameters,
                         "warnings": info.warnings[:3]})
        unsafe |= set(info.unsafe_globals)
        dangerous |= set(info.dangerous_globals)
        if info.is_pickle and not info.verified:  # fail closed (after review)
            unverified = True
            findings.append(f"{p.name}: could not be fully verified ({'; '.join(info.warnings[:2])}); "
                            "treat as unsafe")
        if info.malformed:
            findings.append(f"{p.name}: malformed pickle; torch.load would fail on it")
        if info.dangerous_globals:
            findings.append(f"{p.name}: pickle calls dangerous globals {', '.join(info.dangerous_globals[:20])}")
        elif info.unsafe_globals:
            findings.append(f"{p.name}: pickle references unrecognised globals {', '.join(info.unsafe_globals[:5])}")
        if training or not count_parameters:
            continue
        params += info.parameters
        for n, t in info.tensors.items():
            dtypes[t.dtype] = dtypes.get(t.dtype, 0) + t.numel
            names.append(n)
    cap = 1000  # stored names per field; the finding keeps the full count
    for label, names_ in (("unrecognised", unsafe), ("dangerous", dangerous)):
        if len(names_) > cap:
            findings.append(f"{len(names_)} {label} globals in total; the first {cap} are stored")
    ev += [E("security.pickle_unsafe", bool(unsafe) or unverified, 1.0, src),
           E("security.pickle_globals", sorted(unsafe)[:cap], 1.0, src),
           E("security.dangerous_globals", sorted(dangerous)[:cap], 1.0, src),
           E("security.findings", findings, 1.0, src, note=json.dumps(per_file)[:4000])]
    if not count_parameters:
        return ev
    fmt = next(iter(formats)) if len(formats) == 1 else "pytorch checkpoints"
    ev.append(E("architecture.format", f"{fmt} ({len(paths)} file{'s' if len(paths) > 1 else ''})", 0.95,
                src, note="read without unpickling: " + ", ".join(x["file"] for x in per_file)))
    if params:
        ev.append(E("architecture.parameters", params, 0.9, src,
                    note="training-state files not counted: " + ", ".join(
                        x["file"] for x in per_file if not x["counted"]) if any(not x["counted"] for x in per_file) else None))
    if dtypes:
        ev.append(E("architecture.precision", max(dtypes, key=dtypes.get), 0.85, src))
    if (arch := sig.arch_from_tensor_names(names)):
        ev.append(E("architecture.type", arch, 0.55, "pickle:tensor_names"))
    layers = {int(m.group(1)) for n in names if (m := re.search(r"(?:layers?|blocks?|h)\.(\d+)\.", n))}
    if layers:
        ev.append(E("architecture.layers", max(layers) + 1, 0.6, "pickle:tensor_names"))
    return ev


# ---------------------------------------------------------------- SpeechBrain, HF cache

HPARAM_MAX_BYTES = 1024 * 1024
HPARAM_MAX_NODES = 100_000
SAFE_CALL_PREFIXES = ("speechbrain.", "torch.", "torchaudio.")


def _tagged_loader():
    class Loader(yaml.SafeLoader):
        pass

    def as_data(loader, tag_suffix, node, prefix="!"):
        if isinstance(node, yaml.ScalarNode):
            v = loader.construct_scalar(node)
        elif isinstance(node, yaml.SequenceNode):
            v = loader.construct_sequence(node, deep=False)
        else:
            v = loader.construct_mapping(node, deep=False)
        return {"__tag__": prefix + tag_suffix, "value": v}

    Loader.add_multi_constructor("!", lambda l, s, n: as_data(l, s, n, "!"))
    Loader.add_multi_constructor("tag:yaml.org,2002:python/", lambda l, s, n: as_data(l, s, n, "!!python/"))
    # catch-all: any other tag the parser resolves (via %TAG directives or URI escapes) is data too
    Loader.add_multi_constructor("", lambda l, s, n: as_data(l, s, n, ""))
    return Loader


def _walk(obj, budget: list):
    """Yield (key, value) pairs breadth-first with a node budget and cycle check."""
    seen: set[int] = set()
    queue = deque([(None, obj)])
    while queue:
        key, v = queue.popleft()
        budget[0] -= 1
        if budget[0] < 0:
            return
        yield key, v
        if isinstance(v, (dict, list)):
            if id(v) in seen:
                continue
            seen.add(id(v))
            items = v.items() if isinstance(v, dict) else ((key, x) for x in v)
            for k, x in items:
                queue.append((k, x))


_ID_START = frozenset(string.ascii_letters + "_")
_RUN_CHUNK = 4096


def _word_or_dot(text: str) -> bool:
    """Every character is `\\w` (`isalnum()` or "_", as `re` defines it) or "."; True for ""."""
    rest = text.replace(".", "").replace("_", "")
    return not rest or rest.isalnum()


def dotted_tail(tag: str) -> str | None:
    """What `re.search(r"([A-Za-z_][\\w]*(?:\\.[A-Za-z_]\\w*)+)$", tag).group(1)` gave, in linear time (v0.26.2):
    the leftmost dotted identifier ending the tag or one final newline. The tag is never cut."""
    if tag.endswith("\n"):
        tag = tag[:-1]
    i = len(tag)  # start of the trailing run of word characters and dots, found chunk by chunk
    while i > 0:
        lo = max(0, i - _RUN_CHUNK)
        if _word_or_dot(tag[lo:i]):
            i = lo
            continue
        while i > lo and _word_or_dot(tag[i - 1]):
            i -= 1
        break
    segs = tag[i:].split(".")
    j, tail = len(segs) - 1, 0  # segs[j+1:] are whole segments; tail = their length incl. their dots
    while j >= 1 and segs[j] and segs[j][0] in _ID_START:
        tail += len(segs[j]) + 1
        j -= 1
    if j == len(segs) - 1:
        return None
    seg, p = segs[j], len(segs[j])
    for ch in _ID_START:  # leftmost identifier start inside segs[j] (C-speed finds, bounded by the best so far)
        if (q := seg.find(ch, 0, p)) >= 0:
            p = q
    if p == len(seg):  # none: the match starts at segs[j+1], which needs one more segment after it
        if j + 2 > len(segs) - 1:
            return None
        return tag[len(tag) - tail + 1:]
    return tag[len(tag) - tail - len(seg) + p:]


def _read_regular(path: Path, limit: int) -> str | None:
    """Text of a regular file, at most `limit` bytes (symlinks to /dev/zero etc. are refused)."""
    import stat as _stat
    try:
        if not _stat.S_ISREG(path.stat().st_mode):
            return None
        with open(path, "rb") as fh:
            data = fh.read(limit + 1)
    except OSError:
        return None
    return None if len(data) > limit else data.decode("utf-8", errors="replace")


CALL_TAG = re.compile(r"!(new|name|apply|module):([A-Za-z_][\w.]*)")


def speechbrain_hparams(path: Path) -> list[Evidence]:
    """SpeechBrain hyperparams.yaml (HyperPyYAML): every tag is data; nothing is built or imported."""
    text = _read_regular(path, HPARAM_MAX_BYTES)
    if text is None:
        return [E("security.findings", ["hyperparams.yaml: not a regular file or over 1 MB; not read"], 1.0,
                  "hyperparams:scan")]
    # call targets are found in the raw text too, so a tag the parser rejects (e.g. on a key) is still seen
    raw_findings = sorted({f"hyperparams.yaml: !{k}:{t} would call {t} if loaded by HyperPyYAML"
                           for k, t in CALL_TAG.findall(text) if not t.startswith(SAFE_CALL_PREFIXES)})
    raw_findings += ["hyperparams.yaml: !!python tag would execute Python if loaded unsafely"] \
        if "!!python/" in text else []
    try:
        doc = yaml.load(text, Loader=_tagged_loader())  # noqa: S506 (SafeLoader subclass)
    except (yaml.YAMLError, RecursionError, ValueError, TypeError) as exc:
        return [E("security.findings", raw_findings + [f"hyperparams.yaml: could not be parsed ({type(exc).__name__})"],
                  1.0, "hyperparams:scan")]
    if not isinstance(doc, dict):
        return [E("security.findings", raw_findings, 1.0, "hyperparams:scan")] if raw_findings else []
    s = "hyperparams.yaml:"
    ev: list[Evidence] = []
    calls: list[tuple[str | None, str]] = []
    findings: list[str] = list(raw_findings)
    budget = [HPARAM_MAX_NODES]
    for key, v in _walk(doc, budget):
        if isinstance(v, dict) and "__tag__" in v:
            tag = v["__tag__"]
            m = re.match(r"!(new|name|apply|module):(.+)", tag)
            if m:
                calls.append((key, m.group(2)))
                if not m.group(2).startswith(SAFE_CALL_PREFIXES):
                    findings.append(f"hyperparams.yaml: {tag} would call {m.group(2)} if loaded by HyperPyYAML")
            elif "python/" in tag:
                findings.append(f"hyperparams.yaml: {tag} would execute Python if loaded unsafely")
            elif (name := dotted_tail(tag)) and not name.startswith(SAFE_CALL_PREFIXES):
                findings.append(f"hyperparams.yaml: tag {tag} names {name}")
            elif tag.startswith("!include"):
                findings.append(f"hyperparams.yaml: {tag} includes another file (not followed)")
    if budget[0] < 0:
        findings.append("hyperparams.yaml: node budget exhausted (aliases or very large file)")
    models = [(k, t) for k, t in calls if ".lobes.models." in t or ".models." in t]
    main = next((t for k, t in models if k in ("embedding_model", "model", "asr_model", "encoder")), None) or \
        (models[0][1] if models else None)
    if main:
        ev.append(E("architecture.type", main.rpartition(".")[2], 0.9, s + "!new"))
    if any(t.startswith("speechbrain.") for _, t in calls):
        ev += [E("identity.family", "speechbrain", 0.9, s + "tags"), E("identity.vendor", "SpeechBrain", 0.9, s + "tags")]
    scalars = {k: v for k, v in doc.items() if isinstance(v, (int, float, str)) and not isinstance(v, bool)}
    if isinstance(scalars.get("sample_rate"), int):
        ev.append(E("architecture.sample_rate", scalars["sample_rate"], 0.9, s + "sample_rate"))
    if isinstance(scalars.get("n_mels"), int):
        ev.append(E("architecture.input_features", scalars["n_mels"], 0.85, s + "n_mels"))
    for k in ("emb_dim", "lin_neurons", "embedding_dim"):
        hits = [v for kk, v in _walk(doc, [HPARAM_MAX_NODES]) if kk == k and isinstance(v, int)]
        if hits:
            ev.append(E("architecture.embedding_dim", hits[0], 0.8, s + k))
            break
    src = scalars.get("pretrained_path") or scalars.get("source")
    if isinstance(src, str) and re.fullmatch(r"[\w.\-]+/[\w.\-]+", src):
        ev.append(E("identity.name", src, 0.8, s + "pretrained_path"))
    if findings:
        ev.append(E("security.findings", sorted(set(findings)), 1.0, "hyperparams:scan"))
    return ev


def label_encoder(path: Path) -> list[Evidence]:
    """SpeechBrain label_encoder.txt: "'label' => index" lines, then a ==== trailer."""
    text = _read_regular(path, 64 * 1024 * 1024)
    if text is None:
        return []
    n = 0
    for line in text.splitlines():
        if line.startswith("="):
            break
        if "=>" in line and not line.lstrip().startswith("'starting_index'"):
            n += 1
    return [E("architecture.output_classes", n, 0.9, "label_encoder.txt")] if n else []


HF_REPO = re.compile(r"^models--(?P<org>[^/]+?)--(?P<name>.+)$")


def hf_cache_evidence(path: Path) -> list[Evidence]:
    """Hugging Face cache layout: .../models--<org>--<name>/snapshots/<revision>/..."""
    parts = Path(path).parts
    for i, part in enumerate(parts):
        m = HF_REPO.match(part)
        if not m:
            continue
        org, name = m.group("org"), m.group("name")
        repo = f"{org}/{name}"
        ev = [E("identity.name", repo, 0.7, "hf_cache:path"),
              E("identity.publisher", org, 0.9, "hf_cache:path")]
        if i + 2 < len(parts) and parts[i + 1] == "snapshots":
            ev.append(E("identity.revision", parts[i + 2], 0.95, "hf_cache:path"))
        ev += sig.family_evidence(name, "hf_cache:path", 0.6)
        if org.lower() == "mlx-community":
            ev.append(E("architecture.runtime", "mlx", 0.8, "hf_cache:publisher"))
        return ev
    return []


def onnx(path: Path) -> list[Evidence]:
    head = path.read_bytes()[:4096]
    ev = [E("architecture.format", "onnx", 0.9, "onnx:extension")]
    if (m := re.search(rb"(pytorch|tf2onnx|onnxmltools|skl2onnx|keras2onnx)", head, re.I)):
        ev.append(E("training.method", f"exported via {m.group(1).decode()}", 0.5, "onnx:producer"))
    return ev
