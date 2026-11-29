# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""Fill a throwaway catalogue with synthetic models for trying the GUI (no files, no requests).

    uv run python scripts/demo_catalogue.py /path/to/demo.db [--count N] [--listings F] [--append]

An existing file is refused (it may be a real catalogue) unless --append is given (v0.40.0, plan review m6).

--listings F: the share of models that are keyless listing endpoints with no family (default 0 up to 200 models,
0.85 above, like a real catalogue built mostly from `mll probe NAME --no-key` listings).
"""
import random
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from modellens.schemas import FieldResult, ModelProfile, Target  # noqa: E402
from modellens.store import Store  # noqa: E402

FAMILIES = {
    "llama": ["Llama-3.1-8B", "Llama-3.1-70B", "Llama-3.2-3B", "Llama-3.3-70B-Instruct"],
    "qwen": ["Qwen2.5-7B", "Qwen2.5-14B", "Qwen2.5-Coder-32B", "Qwen3-8B", "Qwen3-30B-A3B"],
    "mistral": ["Mistral-7B-v0.3", "Mixtral-8x7B", "Mistral-Small-24B", "Ministral-8B"],
    "gemma": ["gemma-2-9b", "gemma-2-27b", "gemma-3-12b"],
    "phi": ["Phi-3-mini", "Phi-3.5-MoE", "Phi-4"],
    "deepseek": ["DeepSeek-V3", "DeepSeek-R1-Distill-Qwen-7B", "deepseek-coder-6.7b"],
    "whisper": ["whisper-small", "whisper-large-v3"],
    "claude": ["claude-haiku-4-5", "claude-sonnet-4-5"],
    "gpt": ["gpt-4o-mini", "gpt-4.1"],
}
HOSTS = {"openrouter": "https://openrouter.ai/api/v1", "deepinfra": "https://api.deepinfra.com/v1/openai",
         "together": "https://api.together.xyz/v1", "local-vllm": "http://127.0.0.1:8000/v1",
         "groq": "https://api.groq.com/openai/v1"}
VENDORS = {"llama": "meta", "qwen": "alibaba", "mistral": "mistral", "gemma": "google", "phi": "microsoft",
           "deepseek": "deepseek", "whisper": "openai", "claude": "anthropic", "gpt": "openai"}
LISTING_HOSTS = {"openrouter": "https://openrouter.ai/api/v1", "hf-router": "https://router.huggingface.co/v1",
                 "deepinfra": "https://api.deepinfra.com/v1/openai", "nvidia": "https://integrate.api.nvidia.com/v1",
                 "sambanova": "https://api.sambanova.ai/v1", "together": "https://api.together.xyz/v1",
                 "groq": "https://api.groq.com/openai/v1", "fireworks": "https://api.fireworks.ai/inference/v1"}
LISTING_WEIGHTS = [40, 22, 12, 9, 4, 6, 3, 4]
LISTING_ORGS = ["meta-llama", "qwen", "mistralai", "google", "microsoft", "deepseek-ai", "nvidia", "cohere", "01-ai",
                "nousresearch", "thudm", "ibm-granite", "allenai", "moonshotai", "z-ai", "minimax", "baidu", "tencent"]
LISTING_WORDS = ["instruct", "chat", "coder", "vision", "base", "turbo", "preview", "mini", "large", "small", "reasoning",
                 "fp8", "awq", "distill", "math", "embed", "guard", "rerank"]
MODS = ["abliterated", "lora-merge", "q4_k_m", "int8", "persona", "ablate-loop"]


def fr(v, c=0.9, src="demo"):
    return FieldResult(value=v, confidence=c, sources=[src])


def flags(p, rnd):
    """Sometimes mark an endpoint so the map's badges show: indicators, drift."""
    x = rnd.random()
    if x < 0.03:
        p.fields["deployment.rogue_indicators"] = fr([{"kind": "resale", "text": "listing names another provider",
                                                       "source": "demo", "confidence": 0.6}], 0.6)
    elif x < 0.08:
        p.fields["deployment.drift"] = fr([{"field": "served id", "before": "a", "after": "b"}], 0.9)


def specials(st, rnd, made, n):
    """Models for the Special view: free offers, local servers without keys (some with measured image input),
    watchlist names (abliterated, uncensored, cyber)."""
    for i in range(n):
        x = rnd.random()
        if x < 0.35:                      # a free offer on OpenRouter (as `free update` + a probe would link it)
            slug = f"{rnd.choice(LISTING_ORGS)}/{rnd.choice(['m', 'nova', 'v'])}{rnd.randrange(1, 40)}-{rnd.choice([3, 8, 70])}b:free"
            p = ModelProfile(target=Target(kind="endpoint", location=LISTING_HOSTS["openrouter"], model_hint=slug, api_style="openai"))
            p.fields = {"identity.name": fr(slug, 0.5, "listing"),
                        "deployment.free_offer": fr({"source": "openrouter", "providers": ["demo"], "basis": "listing",
                                                     "as_of": "2026-11-27", "status": "current"}, 0.6, "free:openrouter")}
        elif x < 0.6:                     # a local server that takes no key
            base = rnd.choice(["http://127.0.0.1:11434/v1", "http://127.0.0.1:1234/v1"])
            name = rnd.choice(["llava-1.6-7b", "qwen2.5-vl-7b", "llama3.2-vision-11b", "gemma-3-4b", "phi-4-mini"])
            p = ModelProfile(target=Target(kind="endpoint", location=base, model_hint=name, api_style="openai"))
            p.fields = {"identity.name": fr(name, 0.6, "listing")}
            if "v" in name.split("-")[0][-2:] or "vision" in name or "vl" in name:
                p.fields["deployment.media_support"] = fr({"image-in": {"status": "supported", "date": "2026-11-28"}}, 0.9, "probe:media")
        else:                             # a watchlist name
            word = rnd.choice(["abliterated", "uncensored", "pentest", "whiterabbitneo", "redteam"])
            slug = f"{rnd.choice(LISTING_ORGS)}/{rnd.choice(['llama-3.1-8b', 'qwen2.5-7b', 'mistral-7b'])}-{word}"
            p = ModelProfile(target=Target(kind="endpoint", location=LISTING_HOSTS["hf-router"], model_hint=slug, api_style="openai"))
            p.fields = {"identity.name": fr(slug, 0.5, "listing")}
        st.save(p)
        made.append((p, None, p.target.model_hint, None))


def main():
    if len(sys.argv) < 2 or sys.argv[1].startswith("-"):
        sys.exit(__doc__)
    if Path(sys.argv[1]).exists() and "--append" not in sys.argv:
        print(f"demo_catalogue.py: {sys.argv[1]} exists; synthetic models go into a new file only "
              "(--append adds them to an existing one)", file=sys.stderr)
        sys.exit(2)
    count = int(sys.argv[sys.argv.index("--count") + 1]) if "--count" in sys.argv else 60
    share = float(sys.argv[sys.argv.index("--listings") + 1]) if "--listings" in sys.argv else (0.85 if count > 200 else 0.0)
    rnd = random.Random(7)
    st = Store(sys.argv[1])
    made = []
    while len(made) < count:
        if rnd.random() < share:          # a keyless listing: endpoint, no family, no provider link
            host = rnd.choices(list(LISTING_HOSTS), LISTING_WEIGHTS)[0]
            slug = (f"{rnd.choice(LISTING_ORGS)}/{rnd.choice(['m', 'x', 'nova', 'astra', 'v'])}{rnd.randrange(1, 40)}-"
                    f"{rnd.choice([1, 3, 7, 8, 14, 32, 70, 405])}b-{rnd.choice(LISTING_WORDS)}")
            p = ModelProfile(target=Target(kind="endpoint", location=LISTING_HOSTS[host], model_hint=slug, api_style="openai"))
            p.fields = {"identity.name": fr(slug, 0.5, "listing")}
            flags(p, rnd)
            st.save(p)
            made.append((p, None, slug, None))
            continue
        fam = rnd.choice(list(FAMILIES))
        name = rnd.choice(FAMILIES[fam])
        if fam in ("claude", "gpt") or rnd.random() < 0.4:
            prov = rnd.choice(list(HOSTS)) if fam not in ("claude", "gpt") else ("openrouter" if rnd.random() < .5 else "groq")
            p = ModelProfile(target=Target(kind="endpoint", location=HOSTS[prov], model_hint=name.lower(), api_style="openai"))
        else:
            prov = None
            p = ModelProfile(target=Target(kind="file", location=f"/Users/demo/models/{fam}/{name}"))
        p.fields = {"identity.name": fr(name), "identity.family": fr(fam, 0.85),
                    "deployment.reference_model": fr({"ref_id": f"{VENDORS[fam]}/{name.lower()}"}, 0.6)}
        if p.target.kind == "endpoint":
            flags(p, rnd)
        st.save(p)
        if prov:
            st.link_user(prov, p.id)
        made.append((p, fam, name, prov))
        # sometimes derive a child (and grandchild) from a local model
        if p.target.kind == "file" and rnd.random() < 0.45 and len(made) < count:
            parent = p
            for _ in range(rnd.choice([1, 1, 2, 3])):
                mod = rnd.choice(MODS)
                c = ModelProfile(target=Target(kind="file", location=f"/Users/demo/models/{fam}/out/{name}-{mod}-{rnd.randrange(999)}"))
                c.fields = {"identity.name": fr(f"{name}-{mod}"), "identity.family": fr(fam, 0.8),
                            "lineage.parent": fr(parent.id, 1.0, "lineage:modify"), "lineage.modifier": fr(mod, 1.0)}
                st.save(c)
                made.append((c, fam, name, None))
                if rnd.random() < 0.5:
                    parent = c
    specials(st, random.Random(11), made, max(6, count // 50))
    print(f"{len(made)} models in {sys.argv[1]}")


if __name__ == "__main__":
    main()
