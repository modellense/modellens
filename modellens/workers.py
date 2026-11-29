# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""Heavy tasks run in a separate Python process: `python -m modellens.workers <task> <config.json>`.

Keeping torch out of the service process means a crash or an out-of-memory
error kills the job, not the API, and lets MODELLENS_PYTHON point at a GPU env.
Progress is reported on stdout as `MODELLENS_PROGRESS <0..1> <message>`;
the result is written as JSON to config["_result_path"].
"""
from __future__ import annotations

import json
import sys
from pathlib import Path


def progress(frac: float, msg: str = "") -> None:
    print(f"MODELLENS_PROGRESS {frac:.4f} {msg}", flush=True)


def _read_jsonl(path):
    with open(path, encoding="utf-8") as f:
        return [json.loads(line) for line in f if line.strip()]


# ------------------------------------------------------------------ generation (evals, guardrails)

def hf_generate(cfg: dict) -> dict:
    """Generate replies with a local HF model. `overlay` (optional) is a folder of safetensors
    whose tensors replace the base model's (used by edit search to try candidates cheaply).
    The model is loaded once per call; callers batch all prompts of a run into one call."""
    import torch
    from transformers import AutoModelForCausalLM, AutoTokenizer

    trc = bool(cfg.get("trust_remote_code", False))
    torch.manual_seed(int(cfg.get("seed", 0)))  # sampled runs are repeatable
    cuda = torch.cuda.is_available()
    dtype = torch.bfloat16 if cuda and torch.cuda.is_bf16_supported() else (torch.float16 if cuda else torch.float32)
    tok = AutoTokenizer.from_pretrained(cfg["model_path"], trust_remote_code=trc)
    if tok.pad_token is None:
        tok.pad_token = tok.eos_token
    model = AutoModelForCausalLM.from_pretrained(cfg["model_path"], torch_dtype=dtype, trust_remote_code=trc)
    if cfg.get("overlay"):
        from safetensors.torch import load_file
        sd = {}
        for f in sorted(Path(cfg["overlay"]).glob("*.safetensors")):
            sd.update(load_file(str(f)))
        res = model.load_state_dict(sd, strict=False)
        if res.unexpected_keys:
            raise ValueError(f"overlay tensors not in model: {res.unexpected_keys[:5]}")
    model.to("cuda" if cuda else "cpu").eval()
    eos = tok.eos_token_id
    out = []
    prompts = cfg.get("prompts") or []
    k = int(cfg.get("num_return_sequences", 1) or 1)       # v0.12.0: fingerprints sample k answers per prompt
    gen_cfg = None
    if cfg.get("generation"):   # v0.12.0: exactly these sampling settings, never the model's generation_config
        from transformers import GenerationConfig
        base = model.generation_config
        gen_cfg = GenerationConfig(**cfg["generation"], max_new_tokens=cfg["max_new_tokens"],
                                   eos_token_id=base.eos_token_id, bos_token_id=base.bos_token_id,
                                   pad_token_id=base.pad_token_id if base.pad_token_id is not None else tok.pad_token_id)
    tmpl_kw = dict(cfg.get("chat_template_kwargs") or {})
    conversation = cfg.get("messages")       # v0.36.0 (`mll chat`): one whole conversation, one reply
    if conversation is not None:
        if not getattr(tok, "chat_template", None):
            raise ValueError("this model's tokenizer has no chat template: local chat needs one")
        prompts = [None]
    for i, p in enumerate(prompts):
        msgs = list(conversation) if conversation is not None else \
            ([{"role": "system", "content": cfg["system"]}] if cfg.get("system") else []) + [{"role": "user", "content": p}]
        if getattr(tok, "chat_template", None):
            text = tok.apply_chat_template(msgs, add_generation_prompt=True, tokenize=False, **tmpl_kw)
            enc = tok(text, return_tensors="pt", add_special_tokens=False)
        else:
            text = p
            enc = tok(p, return_tensors="pt")
        enc = {key: v.to(model.device) for key, v in enc.items()}  # input_ids + attention_mask
        if gen_cfg is not None:
            kw = {"generation_config": gen_cfg}
        else:
            kw = {"max_new_tokens": cfg["max_new_tokens"], "pad_token_id": tok.pad_token_id}
            if cfg.get("temperature", 0) > 0:
                kw.update(do_sample=True, temperature=cfg["temperature"])
            else:
                kw.update(do_sample=False)
        if k > 1:
            kw["num_return_sequences"] = k
        with torch.no_grad():
            rows = model.generate(**enc, **kw)[:, enc["input_ids"].shape[1]:]
        texts, finishes = [], []
        for gen in rows:
            ids = gen.tolist()
            hit_eos = eos is not None and eos in ids
            finishes.append("stop" if hit_eos or len(ids) < cfg["max_new_tokens"] else "length")
            texts.append(tok.decode(gen, skip_special_tokens=True))
        item = {"text": texts[0], "finish_reason": finishes[0]}
        if k > 1 or cfg.get("generation"):
            import hashlib
            item.update(texts=texts, finish_reasons=finishes,
                        prompt_sha256=hashlib.sha256(text.encode("utf-8")).hexdigest())
        out.append(item)
        progress((i + 1) / len(prompts), f"generated {i + 1}/{len(prompts)}")
    return {"generations": out}


TASKS = {"hf_generate": hf_generate}


def main(argv: list[str]) -> int:
    if len(argv) != 3 or argv[1] not in TASKS:
        print(f"usage: python -m modellens.workers {{{'|'.join(TASKS)}}} config.json", file=sys.stderr)
        return 2
    cfg = json.loads(Path(argv[2]).read_text())
    result = TASKS[argv[1]](cfg)
    Path(cfg["_result_path"]).write_text(json.dumps(result, default=str))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
