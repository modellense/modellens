# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""v0.13.0 clearer anomaly output for `mll inspect`: acceptance tests from plan v0.13.0 (incl. revisions).

Detection is unchanged; every expected count is taken from forensics.inspect, never typed in (review M1/M2)."""
import json
import subprocess
import sys
from collections import Counter

import numpy as np
import pytest
from click.testing import CliRunner

from modellens import anomalies as an, forensics, tensorio
from modellens.cli import main
from modellens.testing import make_model

RNG = np.random.default_rng(7)
OLD_JSON_KEYS = {"path", "format", "skipped", "tensors", "anomalies", "layers", "totals"}


def write_model(root, tensors):
    root.mkdir(parents=True)
    tensorio.save(root / "model.safetensors", tensors, {n: "F32" for n in tensors})
    (root / "config.json").write_text(json.dumps({"model_type": "llama"}))
    return root


def base(layers=10, stacks=("model.layers",)):
    t = {"model.embed_tokens.weight": RNG.standard_normal((48, 32)).astype(np.float32)}
    for s in stacks:
        for i in range(layers):
            for m, shape in (("self_attn.q_proj", (32, 32)), ("mlp.down_proj", (32, 64))):
                t[f"{s}.{i}.{m}.weight"] = (RNG.standard_normal(shape) * 0.02).astype(np.float32)
    return t


def all_kinds(tmp_path):
    t = base()
    t["model.layers.0.self_attn.q_proj.weight"][3, 3] = np.nan                  # nan_inf
    t["model.layers.1.self_attn.q_proj.weight"][:] = 0                          # all_zero
    t["model.layers.9.self_attn.q_proj.weight"][5] *= 60                        # row
    for i in range(2, 8):                                                       # grouped columns, same index
        t[f"model.layers.{i}.mlp.down_proj.weight"][:, 11] *= 60
    t["model.layers.8.self_attn.q_proj.weight"] *= 20                           # tensor norm
    return write_model(tmp_path / "allkinds", t)


def cli(*args):
    r = CliRunner().invoke(main, list(args), prog_name="mll")
    assert r.exit_code == 0, r.output
    return r.stdout


@pytest.fixture(autouse=True)
def _db(tmp_path, monkeypatch):
    monkeypatch.setenv("MODELLENS_DB", str(tmp_path / "t.db"))
    monkeypatch.setenv("MODELLENS_OUTPUT", str(tmp_path / "out"))


def section(out):
    """The anomaly part of the inspect output (after the tensor table)."""
    lines = out.splitlines()
    start = next(i for i, l in enumerate(lines) if "anomal" in l and not l.startswith(" "))
    return lines[start:]


def listing(lines):
    """The anomaly lines only: before the meanings."""
    return lines[:lines.index("What these mean:")] if "What these mean:" in lines else lines


def counted(lines):
    """Anomalies accounted for: one per listed line, the count on a grouped line."""
    n = Counter()
    for l in listing(lines):
        parts = l.split()
        if not l.startswith("  ") or not parts or parts[0] not in an.KIND_ORDER:
            continue
        n[parts[0]] += int(parts[1][1:]) if parts[1].startswith("×") else 1
    return n


# ------------------------------------------------------------------ 1, 2: summary, grouping, meanings
def test_every_kind_summary_meanings_and_nothing_hidden(tmp_path):
    d = all_kinds(tmp_path)
    rep = forensics.inspect(d, spectral=False)
    kinds = Counter(a["kind"] for a in rep["anomalies"])
    assert set(kinds) == set(an.KIND_ORDER)                      # the fixture triggers every kind
    out = cli("inspect", "--no-spectral", str(d))
    sec = section(out)
    total, tensors = len(rep["anomalies"]), len({a["tensor"] for a in rep["anomalies"]})
    assert sec[0].startswith(f"{total} anomalies in {tensors} tensors: ")
    for k, n in kinds.items():
        assert f"{n} {k}" in sec[0]
    assert counted(sec) == kinds                                 # grouped counts + listed lines == total, per kind
    text = "\n".join(sec)
    assert "What these mean:" in text
    for k in kinds:
        assert text.count(an.MEANINGS[k][:40]) == 1              # once per kind (row/column share one text)


def test_repeated_kind_is_grouped_with_count_layers_and_index(tmp_path):
    d = all_kinds(tmp_path)
    sec = section(cli("inspect", "--no-spectral", str(d)))
    grouped = [l for l in sec if "column_norm_outlier" in l and "×" in l]
    assert len(grouped) == 1
    g = grouped[0]
    assert "×6 in model.layers.*.mlp.down_proj.weight" in g and "layers 2-7" in g and "index 11 ×6" in g
    assert any("add --all (or --json) to list every entry" in l for l in sec)


def test_layer_ranges():
    assert an.layer_ranges([1, 2, 3, 5, 7, 8]) == "1-3, 5, 7-8"
    assert an.layer_ranges([0]) == "0"
    assert an.layer_ranges([4, 2, 2, 3]) == "2-4"
    assert an.layer_ranges([]) == ""


# ------------------------------------------------------------------ 3: NaN / all-zero never grouped (M1)
def test_nan_and_all_zero_are_never_grouped(tmp_path):
    t = base()
    for i in range(5):
        t[f"model.layers.{i}.mlp.down_proj.weight"][0, 0] = np.inf
        t[f"model.layers.{i + 5}.mlp.down_proj.weight"][:] = 0
    t["model.layers.0.self_attn.q_proj.weight"][:] = np.nan           # wholly NaN: also reported all_zero (M1)
    t["model.layers.1.self_attn.q_proj.weight"][:] = 0
    t["model.layers.1.self_attn.q_proj.weight"][0, 0] = np.nan        # partly NaN, rest zero
    d = write_model(tmp_path / "m", t)
    rep = forensics.inspect(d, spectral=False)
    kinds = Counter(a["kind"] for a in rep["anomalies"])
    sec = section(cli("inspect", "--no-spectral", str(d)))
    for k in ("nan_inf", "all_zero"):
        lines = [l for l in listing(sec) if l.split()[:1] == [k]]
        assert len(lines) == kinds[k] and not any("×" in l.split()[1] for l in lines)
    marked = [l for l in sec if l.split()[:1] == ["all_zero"] and "counted as zero" in l]
    assert {l.split()[1] for l in marked} == {"model.layers.0.self_attn.q_proj.weight",
                                             "model.layers.1.self_attn.q_proj.weight"}
    assert counted(sec) == kinds


# ------------------------------------------------------------------ 4, 9: --all, --json
def test_all_lists_every_entry(tmp_path):
    d = all_kinds(tmp_path)
    rep = forensics.inspect(d, spectral=False)
    sec = section(cli("inspect", "--no-spectral", "--all", str(d)))
    entries = [l for l in listing(sec) if l.split()[:1] and l.split()[0] in an.KIND_ORDER and l.startswith("  ")]
    assert len(entries) == len(rep["anomalies"])
    assert not any(l.split()[1].startswith("×") for l in entries)
    assert not any("add --all" in l for l in sec)
    assert "What these mean:" in "\n".join(sec)


def test_json_is_a_superset_and_unchanged(tmp_path):
    d = all_kinds(tmp_path)
    rep = forensics.inspect(d, spectral=False)
    for extra in ([], ["--all"]):
        js = json.loads(cli("inspect", "--no-spectral", "--json", *extra, str(d)))
        assert set(js) == OLD_JSON_KEYS | {"summary", "meanings"}
        assert js["anomalies"] == json.loads(json.dumps(rep["anomalies"]))
        assert js["totals"] == json.loads(json.dumps(rep["totals"]))
        assert set(js["meanings"]) == {a["kind"] for a in rep["anomalies"]}
        s = js["summary"]
        assert s["total"] == len(rep["anomalies"]) and s["by_kind"] == dict(Counter(a["kind"] for a in rep["anomalies"]))
        assert s["layers_involved"] == {"model.layers": sorted({forensics.layer_of(a["tensor"]) for a in rep["anomalies"]})}
        assert sum(g["count"] for g in s["groups"]) <= s["total"]


# ------------------------------------------------------------------ 5: no anomalies unchanged
def test_no_anomalies_output_unchanged(tmp_path):
    d, _ = make_model(tmp_path, layers=2)
    rep = forensics.inspect(d, spectral=False)
    assert rep["anomalies"] == []
    out = cli("inspect", "--no-spectral", str(d))
    # review F5: the whole output equals what v0.12.1 printed (its code, copied here)
    t = rep["totals"]
    old = [f"{t['tensors']} tensors, {t['parameters']:,} parameters, dtypes {t['dtypes']} ({rep['format']})",
           f"{'tensor':<48} {'shape':<16} {'norm':>9} {'std':>9} {'stable rank':>11}"]
    for x in sorted(rep["tensors"], key=lambda x: -x["numel"])[:10]:
        sr = x.get("stable_rank")
        old.append(f"{x['name'][:48]:<48} {str(x['shape']):<16} {x['fro_norm']:>9.3g} {x['std']:>9.3g} "
                   f"{(f'{sr:.1f}' if sr else '-'):>11}")
    assert out == "\n".join(old) + "\n\nno anomalies\n"
    js = json.loads(cli("inspect", "--no-spectral", "--json", str(d)))
    assert js["summary"]["total"] == 0 and js["meanings"] == {}


# ------------------------------------------------------------------ 7 + review: units
def a(kind, tensor, **kw):
    return {"tensor": tensor, "kind": kind, **kw}


def test_grouping_needs_same_kind_and_tensor_kind_at_group_min():
    n = an.GROUP_MIN
    rows = [a("row_norm_outlier", f"model.layers.{i}.mlp.up_proj.weight", index=1, z=20.0) for i in range(n - 1)]
    rows += [a("column_norm_outlier", f"model.layers.{i}.mlp.up_proj.weight", index=1, z=20.0) for i in range(n - 1)]
    assert an.summarize(rows)["groups"] == []
    rows.append(a("row_norm_outlier", f"model.layers.{n}.mlp.up_proj.weight", index=2, z=30.0))
    g = an.summarize(rows)["groups"]
    assert len(g) == 1 and g[0]["kind"] == "row_norm_outlier" and g[0]["count"] == n
    assert g[0]["tensor_kind"] == "model.layers.*.mlp.up_proj.weight" and g[0]["indices"] == {1: n - 1, 2: 1}
    assert (g[0]["z_min"], g[0]["z_max"]) == (20.0, 30.0)


def test_non_layer_tensors_are_not_grouped():
    rows = [a("row_norm_outlier", "lm_head.weight", index=i, z=20.0) for i in range(6)]
    s = an.summarize(rows)
    assert s["groups"] == [] and s["not_in_layer"] == 6 and s["layers_involved"] == {}
    assert "not in a layer" in an.render(rows)[0]


def test_tensor_outliers_split_by_sign_and_show_signed_z():       # review M3
    rows = [a("tensor_norm_outlier", f"model.layers.{i}.mlp.up_proj.weight", z=-9.0 - i,
              compared_with="model.layers.*.mlp.up_proj.weight") for i in range(4)]
    rows += [a("tensor_norm_outlier", f"model.layers.{i}.mlp.up_proj.weight", z=7.0 + i - 10,
               compared_with="model.layers.*.mlp.up_proj.weight") for i in range(10, 14)]
    g = an.summarize(rows)["groups"]
    assert sorted((x["z_min"], x["z_max"]) for x in g) == [(-12.0, -9.0), (7.0, 10.0)]
    lines = an.render(rows)
    assert any("z -12.0 to -9.0" in l for l in lines) and any("z 7.0 to 10.0" in l for l in lines)


def test_layers_are_reported_per_stack():                         # review M5
    rows = [a("row_norm_outlier", f"encoder.blocks.{i}.mlp1.weight", index=1, z=20.0) for i in (0, 1, 2, 31)]
    rows += [a("row_norm_outlier", f"decoder.blocks.{i}.mlp1.weight", index=1, z=20.0) for i in (1, 3)]
    s = an.summarize(rows)
    assert s["layers_involved"] == {"encoder.blocks": [0, 1, 2, 31], "decoder.blocks": [1, 3]}
    assert "(encoder.blocks 0-2, 31; decoder.blocks 1, 3)" in an.render(rows)[0]
    single = an.render(rows[:4])[0]
    assert "(layers 0-2, 31)" in single


def test_nested_names_count_anomalies_and_distinct_outer_layers():   # review m13
    rows = [a("row_norm_outlier", f"blocks.{i}.res2net_block.blocks.{j}.conv.weight", index=1, z=20.0)
            for i in (1, 2) for j in (0, 1, 2)]
    g = an.summarize(rows)["groups"]
    assert len(g) == 1 and g[0]["count"] == 6 and g[0]["layers"] == [1, 2]          # review F9: pinned


def test_order_is_pinned():                                       # review m15
    rows = [a("column_norm_outlier", "x.weight", index=1, z=11.0),
            a("row_norm_outlier", "y.weight", index=1, z=11.0),
            a("column_norm_outlier", "z.weight", index=1, z=11.0),
            a("all_zero", "w.weight"),
            a("nan_inf", "v.weight", count=3)]
    lines = an.render(rows)
    assert lines[0] == "5 anomalies in 5 tensors: 1 nan_inf, 1 all_zero, 2 column_norm_outlier, 1 row_norm_outlier " \
                       "(not in a layer)"
    order = [l.split()[0] for l in listing(lines)[1:] if l.startswith("  ") and l.split()[0] in an.KIND_ORDER]
    assert order == ["nan_inf", "all_zero", "column_norm_outlier", "column_norm_outlier", "row_norm_outlier"]
    labels = [l.split(":")[0].strip() for l in lines[lines.index("What these mean:") + 1:] if not l.startswith("    ")]
    assert labels == ["nan_inf", "all_zero", "row_norm_outlier / column_norm_outlier"]


def test_several_kinds_on_one_tensor_note():                      # review M2
    rows = [a("row_norm_outlier", "model.layers.1.q.weight", index=1, z=20.0),
            a("tensor_norm_outlier", "model.layers.1.q.weight", z=9.0, compared_with="model.layers.*.q.weight")]
    assert an.summarize(rows)["tensors"] == 1
    assert any("one cause can show as several kinds on the same tensor" in l for l in an.render(rows))
    assert not any("several kinds" in l for l in an.render(rows[:1]))


def test_unknown_kind_is_printed_without_meaning():
    rows = [a("future_kind", "x.weight", z=1.0)]
    lines = an.render(rows)
    assert "1 future_kind" in lines[0] and any("future_kind" in l and "x.weight" in l for l in lines[1:])
    assert "What these mean:" not in lines


def test_large_input_stays_compact():                             # n16: sizes, not time
    rows = [a("column_norm_outlier", f"model.layers.{i % 40}.m{i // 40}.weight", index=i % 3, z=12.0)
            for i in range(1000)]
    lines = an.render(rows)
    assert counted(lines) == {"column_norm_outlier": 1000}
    assert len(lines) < 60
    assert len(an.render(rows, show_all=True)) > 1000


def test_meanings_cover_exactly_the_emitted_kinds(tmp_path):      # review M4
    rep = forensics.inspect(all_kinds(tmp_path), spectral=False)
    assert {x["kind"] for x in rep["anomalies"]} == set(an.MEANINGS) == set(an.KIND_ORDER)
    for text in an.MEANINGS.values():
        assert "malicious" not in text.lower() and "attack" not in text.lower()


def test_anomalies_module_imports_without_numpy():                # review m12
    code = "import sys, modellens.anomalies; print('numpy' in sys.modules)"
    r = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True)
    assert r.returncode == 0 and r.stdout.strip() == "False", r.stderr
    assert forensics.kind_of is an.kind_of and forensics.layer_of is an.layer_of


# ------------------------------------------------------------------ 8: the shell
def test_shell_prints_the_same_text(tmp_path):
    import io
    from modellens import shell as sh
    from modellens.service import ModelLens
    d = all_kinds(tmp_path)
    expected = {x: cli("inspect", "--no-spectral", *x, str(d)) for x in ((), ("--all",))}
    lens = ModelLens(tmp_path / "t.db", tmp_path / "out")
    out, err = io.StringIO(), io.StringIO()
    s = sh.Shell(lens, group=main, out=out, err=err)
    for extra, want in expected.items():
        out.seek(0), out.truncate()
        assert s.execute(f"inspect --no-spectral {' '.join(extra)} {d}") == 0
        assert section(out.getvalue()) == section(want)


# ------------------------------------------------------------------ work review fixes
def test_grouped_line_says_how_many_indices_it_does_not_show():   # review F1
    rows = [a("row_norm_outlier", f"model.layers.{i}.m.weight", index=100 + i, z=20.0) for i in range(12)]
    line = next(l for l in an.render(rows) if "×12" in l)
    assert "12 distinct indices" in line and "index 100" not in line
    rows = [a("row_norm_outlier", f"model.layers.{i}.m.weight", index=7 if i < 6 else 100 + i, z=20.0)
            for i in range(12)]
    line = next(l for l in an.render(rows) if "×12" in l)
    assert "index 7 ×6, 106 ×1, 107 ×1 (+4 other indices)" in line
    rows = [a("row_norm_outlier", f"model.layers.{i}.m.weight", index=7, z=20.0) for i in range(4)]
    assert "index 7 ×4  z" in next(l for l in an.render(rows) if "×4" in l)


def test_tensor_outlier_without_numeric_z_does_not_crash():       # review F6
    rows = [a("tensor_norm_outlier", f"model.layers.{i}.m.weight", z=z) for i, z in enumerate((None, "x", 7.0, 8.0))]
    lines = an.render(rows)
    assert counted(lines) == {"tensor_norm_outlier": 4}


def test_singular_wording():                                      # review F7
    rows = [a("row_norm_outlier", "model.layers.0.m.weight", index=1, z=20.0)]
    assert an.render(rows)[0] == "1 anomaly in 1 tensor: 1 row_norm_outlier (layer 0)"
    rows = [a("row_norm_outlier", f"model.layers.{i}.m.weight", index=1, z=20.0) for i in range(4)]
    assert any("4 entries are shown as 1 grouped line;" in l for l in an.render(rows))


def test_shell_completion_offers_all(tmp_path):                   # review F4 (plan test 8)
    import io
    from prompt_toolkit.document import Document
    from modellens import shell as sh
    from modellens.service import ModelLens
    s = sh.Shell(ModelLens(tmp_path / "t.db", tmp_path / "out"), group=main, out=io.StringIO(), err=io.StringIO())
    got = [c.text.strip() for c in sh.make_completer(s).get_completions(Document("inspect --a", 11), None)]
    assert "--all" in got


def test_meaning_wording_is_hedged():                             # review F2, F3
    v = an.MEANINGS["row_norm_outlier"]
    assert "larger norm" in v and "tend to have" in v and "can stand out" in v
    assert "convolution" in v
