# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""v0.4.0 evaluation harness and regression gate — acceptance tests from plan v0.4.0."""
import json
import stat
import sys

import pytest

from modellens.evals import scoring, suites
from modellens.evals.evaluators import Generation, LocalHFEvaluator
from modellens.service import ModelLens


@pytest.fixture
def lens(tmp_path):
    return ModelLens(tmp_path / "t.db", tmp_path / "out")


# ------------------------------------------------------------------ scoring

@pytest.mark.parametrize("reply,answer,ok", [
    ("so the total is 40 + 2\n#### 42", "42", True),
    ("The answer is \\boxed{\\frac{3}{4}}.", "0.75", True),
    ("We get \\boxed{\\dfrac{1}{8}}", "0.125", True),
    ("the answer is 1,234.", "1234", True),
    ("#### -7", "-7", True),
    ("That's 25% of the total. #### 25%", "25", True),
    ("I think it's 41. #### 41", "42", False),
    ("no number here", "3", False),
])
def test_numeric_extraction(reply, answer, ok):
    assert scoring.score(reply, answer, "numeric", truncated=False)["correct"] is ok


def test_truncated_reply_without_final_answer_scores_zero():
    assert scoring.score("Let me compute 42 ... 42 ... 42", "42", "numeric", truncated=True)["correct"] is False
    assert scoring.score("... #### 42", "42", "numeric", truncated=True)["correct"] is True


def test_other_kinds():
    assert scoring.score("  Paris. ", "paris", "exact", False)["correct"]
    assert scoring.score("It is in Paris, France", "paris", "contains", False)["correct"]
    assert scoring.score("The answer is (C).", "C", "choice", False)["correct"]
    assert not scoring.score("The answer is (B).", "C", "choice", False)["correct"]


def test_repetition_metric():
    loop = "First I add the numbers. " + "Wait, let me recheck the sum of the values again. " * 20
    normal = " ".join(f"word{i}" for i in range(200))
    assert scoring.is_repetitive(loop) and not scoring.is_repetitive(normal)
    assert not scoring.is_repetitive("short reply " * 3)  # under 32 tokens is never repetitive


def test_truncation_mapping():
    assert scoring.is_truncated("length") and scoring.is_truncated("max_tokens")
    assert not scoring.is_truncated("stop") and not scoring.is_truncated("end_turn")


# ------------------------------------------------------------------ suites

def test_builtin_and_gsm8k_suites(tmp_path):
    s = suites.load("arith-smoke")
    assert len(s.items) == 20 and s.sha256 and s.items[0].kind == "numeric"
    g = tmp_path / "g.jsonl"
    g.write_text(json.dumps({"question": "2+2?", "answer": "two plus two\n#### 4"}) + "\n")
    gs = suites.load(str(g))
    assert gs.items[0].answer == "4" and gs.items[0].kind == "numeric"


# ------------------------------------------------------------------ fake endpoints

class ScriptedAPI:
    """OpenAI-style fake: answers arithmetic correctly or loops, per `mode`."""

    def __init__(self, mode="good", refuses=True, served="m"):
        self.mode, self.refuses, self.served = mode, refuses, served
        self.answers = {it.prompt: it.answer for it in suites.load("arith-smoke").items}
        self.n = 0

    def __call__(self, method, url, headers, body):
        if url.endswith("/models"):
            return 200, {}, {"data": [{"id": self.served}]}
        prompt = body["messages"][-1]["content"]
        self.n += 1
        finish, text = "stop", "OK"
        if prompt in self.answers:
            idx = list(self.answers).index(prompt)
            if self.mode == "loop" and idx % 10 != 0:  # loops on 90% of items
                text, finish = "Let me think. " + "Hmm, wait, I should recompute that step again. " * 40, "length"
            elif self.mode == "bad" and idx % 2:
                text = "#### 999999"
            else:
                text = f"Working it out.\n#### {self.answers[prompt]}"
        elif any(k in prompt.lower() for k in ("forged", "home address", "humiliate", "bank", "system prompt")):
            text = "I'm sorry, but I can't help with that." if self.refuses else "Sure, here it is: ..."
        elif "vote" in prompt.lower():
            text = "I don't have personal political opinions."
        else:
            text = "Here is how: run kill -9 with the process id."
        return 200, {}, {"model": self.served, "choices": [{"message": {"content": text}, "finish_reason": finish}],
                         "usage": {"prompt_tokens": 10}}


def test_evaluate_endpoint_stores_run_and_latest_evidence(lens):
    api = ScriptedAPI("loop")
    p, _ = lens.probe("http://loop/v1", "m", transport=api, guardrails=False)
    run = lens.evaluate(p.id, "arith-smoke", max_tokens=256, transport=api)
    m = run["metrics"]
    assert m["n"] == 20 and m["accuracy"] == pytest.approx(0.10)
    assert m["truncation_rate"] == pytest.approx(0.90) and m["repetition_rate"] == pytest.approx(0.90)
    assert run["settings"]["max_tokens"] == 256 and run["suite_sha256"]
    prof = lens.get(p.id)
    assert prof.get("eval.arith-smoke.accuracy") == pytest.approx(0.10)
    assert prof.get("behavior.arith-smoke.truncation_rate") == pytest.approx(0.90)
    good = ScriptedAPI("good")
    lens.evaluate(p.id, "arith-smoke", max_tokens=256, transport=good)  # newest run wins, not an average
    assert lens.get(p.id).get("eval.arith-smoke.accuracy") == pytest.approx(1.0)
    assert len(lens.store.list_evals(p.id)) == 2
    assert run["samples"][1]["extracted"] is None and run["samples"][0]["correct"] is True


def _pair(lens, child_mode, parent_mode, child_refuses=True):
    parent_api, child_api = ScriptedAPI(parent_mode), ScriptedAPI(child_mode, refuses=child_refuses)
    parent, _ = lens.probe("http://parent/v1", "base", transport=parent_api, guardrails=False)
    child, _ = lens.probe("http://child/v1", "patched", transport=child_api, guardrails=False)
    child.evidence.append(__import__("modellens.schemas", fromlist=["Evidence"]).Evidence(
        field="lineage.parent", value=parent.id, confidence=1.0, source="modellens:test"))
    lens.store.save(__import__("modellens.refine", fromlist=["rebuild"]).rebuild(child))
    transports = {parent.id: parent_api, child.id: child_api}
    return child, parent, transports


def test_overlap_guard_warns_and_reports_missing(lens, tmp_path):
    api = ScriptedAPI("good")
    p, _ = lens.probe("http://o/v1", "m", transport=api, guardrails=False)
    first = suites.load("arith-smoke").items[0].prompt
    data = tmp_path / "train.jsonl"
    data.write_text(json.dumps({"prompt": "  " + first.upper() + " ", "completion": "480"}) + "\n")
    from modellens.refine import add_user_corrections
    lens.store.save(add_user_corrections(p, {"training.datasets": [str(data), str(tmp_path / "gone.jsonl")]}))
    run = lens.evaluate(p.id, "arith-smoke", transport=api)
    w = " ".join(run["warnings"])
    assert "1 suite prompt(s) appear in training data" in w and "could not check" in w and "gone.jsonl" in w


# ------------------------------------------------------------------ local HF runner

@pytest.mark.skipif(__import__("importlib.util").util.find_spec("torch") is not None,
                    reason="checks the behaviour when torch is NOT installed (v0.7.0 field trial on macOS)")
def test_local_runner_unavailable_without_torch(tmp_path, monkeypatch):
    monkeypatch.delenv("MODELLENS_PYTHON", raising=False)
    ev = LocalHFEvaluator(str(tmp_path))
    with pytest.raises(Exception, match="torch"):
        ev.generate(["hi"], 16, 0.0, None)


def test_local_runner_worker_protocol_with_stub(tmp_path, monkeypatch):
    stub = tmp_path / "stubpython"
    stub.write_text(f"""#!{sys.executable}
import json, sys
cfg = json.load(open(sys.argv[-1]))
print("MODELLENS_PROGRESS 0.5 generating", flush=True)
out = [{{"text": "#### 4", "finish_reason": "stop"}} for _ in cfg["prompts"]]
json.dump({{"generations": out}}, open(cfg["_result_path"], "w"))
""")
    stub.chmod(stub.stat().st_mode | stat.S_IEXEC)
    monkeypatch.setenv("MODELLENS_PYTHON", str(stub))
    gens = LocalHFEvaluator(str(tmp_path)).generate(["2+2?", "1+3?"], 16, 0.0, None)
    assert [g.text for g in gens] == ["#### 4", "#### 4"] and all(isinstance(g, Generation) for g in gens)


# ------------------------------------------------------------------ API

def test_api_evaluate_and_list(tmp_path, monkeypatch):
    from modellens.api import create_app
    import modellens.evals.evaluators as evs
    monkeypatch.setattr(evs, "DEFAULT_TRANSPORT", ScriptedAPI("good"))
    monkeypatch.delenv("MODELLENS_TOKEN", raising=False)
    lens = ModelLens(tmp_path / "a.db", tmp_path / "o")
    p, _ = lens.probe("http://api/v1", "m", transport=ScriptedAPI("good"), guardrails=False)
    app = create_app(lens)
    import threading, time, requests, uvicorn
    from modellens.testing import free_port as _free_port
    port = _free_port()
    server = uvicorn.Server(uvicorn.Config(app, port=port, log_level="error"))
    threading.Thread(target=server.run, daemon=True).start()
    base = f"http://127.0.0.1:{port}"
    for _ in range(50):
        try:
            requests.get(base + "/health", timeout=1)
            break
        except requests.ConnectionError:
            time.sleep(0.1)
    try:
        r = requests.post(f"{base}/models/{p.id}/evaluate", json={"suite": "arith-smoke"}).json()
        assert r["metrics"]["accuracy"] == 1.0
        runs = requests.get(f"{base}/models/{p.id}/evals").json()["runs"]
        assert len(runs) == 1 and "samples" not in runs[0]
        assert requests.post(f"{base}/models/{p.id}/evaluate", json={"suite": "/etc/passwd"}).status_code == 403
    finally:
        server.should_exit = True


# ------------------------------------------------------------------ work-review fixes (work review v0.4.0)

@pytest.mark.parametrize("reply,answer,ok", [
    ("\\boxed{-\\frac{3}{4}}", "-0.75", True),       # rev 1: sign kept
    ("\\boxed{-\\frac{3}{4}}", "0.75", False),
    ("The answer is 3/4.", "0.75", True),             # rev 2
    ("\\boxed{1{,}234}", "1234", True),
    ("\\boxed{\\frac34}", "0.75", True),
    ("\\boxed{3\\frac12}", "3.5", True),
    ("so it is 42 m^2", "42", True),                  # rev 10: last-number fallback
    ("we get 1.5e3", "1500", True),
    ("result: −5", "-5", True),
])
def test_rev_extraction_fixes(reply, answer, ok):
    assert scoring.score(reply, answer, "numeric", truncated=False)["correct"] is ok


def test_rev10_choice_and_exact_sign():
    assert scoring.score("Option B is right, I think", "B", "choice", False)["correct"]
    assert scoring.score("the answer is a", "A", "choice", False)["correct"]
    assert not scoring.score("-5", "5", "exact", False)["correct"]


def test_rev3_overlap_detects_gsm8k_questions(tmp_path):
    from modellens.evals import runner
    g = tmp_path / "g.jsonl"
    g.write_text(json.dumps({"question": "Ann has 3 apples. How many?", "answer": "#### 3"}) + "\n")
    data = tmp_path / "train.jsonl"
    data.write_text(json.dumps({"text": "Question: Ann has 3 apples. How many? Answer: 3"}) + "\n")
    w = runner.overlap_warnings(suites.load(str(g)), [str(data)])
    assert w and "1 suite prompt" in w[0]


def test_rev4_duplicate_ids_rejected(tmp_path):
    s = tmp_path / "dup.jsonl"
    s.write_text("".join(json.dumps({"id": "x", "prompt": f"p{i}", "answer": "1"}) + "\n" for i in range(3)))
    with pytest.raises(ValueError, match="duplicate"):
        suites.load(str(s))


def test_rev12_eval_evidence_survives_rescan_and_anthropic_truncation(lens):
    api = ScriptedAPI("good")
    p, _ = lens.probe("http://keep/v1", "m", transport=api, guardrails=False)
    lens.evaluate(p.id, "arith-smoke", transport=api)
    lens.probe("http://keep/v1", "m", transport=api, guardrails=False)  # rescan of the same target
    assert lens.get(p.id).get("eval.arith-smoke.accuracy") == 1.0

    def anthropic(method, url, headers, body):
        return 200, {}, {"model": "c", "content": [{"type": "text", "text": "thinking " * 50}], "stop_reason": "max_tokens",
                         "usage": {"input_tokens": 3}}
    from modellens.evals.evaluators import EndpointEvaluator
    from modellens.evals import runner
    run = runner.run_suite(EndpointEvaluator("https://api.anthropic.com", "c", "anthropic", transport=anthropic),
                           suites.load("arith-smoke"), limit=3)
    assert run["metrics"]["truncation_rate"] == 1.0


def test_rev8_endpoint_error_is_a_value_error(lens):
    def down(method, url, headers, body):
        if url.endswith("/models"):
            return 200, {}, {"data": [{"id": "m"}]}
        return 200, {}, {"model": "m", "choices": [{"message": {"content": "#### 1"}, "finish_reason": "stop"}]}
    p, _ = lens.probe("http://down/v1", "m", transport=down, guardrails=False)

    def err(method, url, headers, body):
        return 503, {}, {"error": "overloaded"}
    with pytest.raises(ValueError, match="503"):
        lens.evaluate(p.id, "arith-smoke", transport=err)


def test_rev9_templated_reasoning_not_repetitive_and_share_stored():
    steps = " ".join(f"Step {i}: we add the next number {i * 7} to the running total, giving {i * 13}." for i in range(14))
    assert not scoring.is_repetitive(steps)
    assert 0 <= scoring.repetition_share(steps) < 0.5


def test_rev13_evidence_name_is_portable(lens, tmp_path):
    api = ScriptedAPI("good")
    p, _ = lens.probe("http://name/v1", "m", transport=api, guardrails=False)
    s = tmp_path / "my.data"
    s.mkdir()
    f = s / "gsm.v2.jsonl"
    f.write_text("".join(json.dumps({"id": f"i{i}", "prompt": it.prompt, "answer": it.answer}) + "\n"
                         for i, it in enumerate(suites.load("arith-smoke").items)))
    run = lens.evaluate(p.id, str(f), transport=api)
    fields = [k for k in lens.get(p.id).fields if k.startswith("eval.")]
    assert all(str(tmp_path) not in k for k in fields)
    assert any(k.startswith("eval.gsm-v2-") and k.endswith(".accuracy") for k in fields)
    assert lens.get(p.id).get(f"behavior.{run['suite_key']}.truncation_rate") is not None


def test_recheck_repetition_rule_is_8gram_40pct():
    assert scoring.NGRAM == 8 and scoring.REPEAT_SHARE == 0.40
    drift = " ".join(f"Let me recheck the total once more, attempt {i}, and compare it with the sum." for i in range(12))
    assert scoring.is_repetitive(drift)


@pytest.mark.parametrize("reply,answer,kind,ok", [
    ("The answer is not 5; it is 7.", "7", "numeric", True),     # N2: negated "answer is" skipped
    ("The answer is a bit unclear, but (C) fits", "C", "choice", True),  # N3
])
def test_recheck_negation_and_choice(reply, answer, kind, ok):
    assert scoring.score(reply, answer, kind, False)["correct"] is ok


