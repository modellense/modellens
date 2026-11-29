# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""The helper scripts must explain themselves, even outside the project environment."""
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def run(*args, python=sys.executable):
    return subprocess.run([python, *args], cwd=ROOT, capture_output=True, text=True)


# ---------------------------------------------------------------- v0.40.0 (plan revision M2): --removed FILE

def _split_module():
    import importlib.util
    spec = importlib.util.spec_from_file_location("check_test_split", ROOT / "scripts" / "check_test_split.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_check_test_split_removed_file_reasons_and_stale_names(tmp_path):
    import collections
    m = _split_module()
    f = tmp_path / "removed.txt"
    f.write_text("# comment\n\ntest_gone\trefine no longer re-asks (0.40.0)\ntest_gone_too[a-1]\tsame\n")
    assert m.read_removed(f) == {"test_gone": "refine no longer re-asks (0.40.0)", "test_gone_too[a-1]": "same"}
    before = collections.Counter(["test_kept", "test_gone", "test_gone_too[a-1]", "test_old"])
    now = collections.Counter(["test_kept", "test_new"])
    code, text = m.compare(before, now, {"test_old": "test_new"}, m.read_removed(f))
    assert code == 0 and "removed on purpose (2)" in text and "no test lost" in text
    code, text = m.compare(before, now, {}, m.read_removed(f))
    assert code == 1 and "test_old" in text.split("MISSING")[1]
    code, text = m.compare(before, collections.Counter(["test_kept", "test_gone", "test_new"]), {"test_old": "test_new"},
                           m.read_removed(f))
    assert code == 2 and "STILL EXISTS" in text and "test_gone" in text
    for bad in ("test_x\n", "test_x\t   \n", "\treason only\n"):
        f.write_text(bad)
        try:
            m.read_removed(f)
        except SystemExit as exc:
            assert exc.code == 2 or "reason" in str(exc)
        else:
            raise AssertionError(bad)


def test_check_test_split_line_without_a_reason_exits_2_before_collecting(tmp_path):
    f = tmp_path / "removed.txt"
    f.write_text("test_x\n")
    r = run("scripts/check_test_split.py", "v0.39.0", "--removed", str(f))
    assert r.returncode == 2 and "reason" in r.stderr and "Traceback" not in r.stderr


def test_check_test_split_ignores_the_checkout_path_in_parameter_ids():
    m = _split_module()
    out = "tests/a.py::test_p[/x/ref]\ntests/a.py::test_q\n"
    assert m.names(out, Path("/x/ref")) == ["test_p[<ROOT>]", "test_q"]


# ---------------------------------------------------------------- v0.40.0 (plan revision M4): superseded trials

# ---------------------------------------------------------------- v0.40.0 (plan review m6): demo_catalogue.py

def test_demo_catalogue_refuses_an_existing_file_unless_append(tmp_path):
    db = tmp_path / "catalogue.db"
    db.write_bytes(b"not mine to fill")
    r = run("scripts/demo_catalogue.py", str(db), "--count", "3")
    assert r.returncode == 2 and "exists" in r.stderr and db.read_bytes() == b"not mine to fill"
    new = tmp_path / "demo.db"
    r = run("scripts/demo_catalogue.py", str(new), "--count", "3")
    assert r.returncode == 0 and new.exists(), r.stderr
    size = new.stat().st_size
    assert run("scripts/demo_catalogue.py", str(new), "--count", "3").returncode == 2
    r = run("scripts/demo_catalogue.py", str(new), "--count", "3", "--append")
    assert r.returncode == 0 and new.stat().st_size >= size, r.stderr
