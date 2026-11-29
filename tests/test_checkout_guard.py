# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""v0.33.1 A1 (plan step 1, revision M1/M2): the checkout guard fails a test that opens or changes a modellens.db in
the checkout root or a plugins/* folder, in process and from a child process; sentinel files stay byte-equal."""
import hashlib
import shutil
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest

import mll_checkout_guard as guard

HERE = Path(__file__).resolve().parent


def tree(tmp_path, test_body):
    root = tmp_path / "checkout"
    (root / "tests").mkdir(parents=True)
    (root / "plugins" / "mll-x").mkdir(parents=True)
    shutil.copy(HERE / "mll_checkout_guard.py", root / "tests" / "mll_checkout_guard.py")
    (root / "tests" / "conftest.py").write_text("import mll_checkout_guard\nmll_checkout_guard.load_into(globals())\n")
    (root / "tests" / "test_it.py").write_text(textwrap.dedent(test_body))
    return root


def run(root):
    r = subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", "--strict-markers",
                        "-o", "pythonpath=tests", "tests"], cwd=root, capture_output=True, text=True, timeout=120)
    return r.returncode, r.stdout + r.stderr


def digest(root):
    out = {}
    for d in (root, root / "plugins" / "mll-x"):
        for n in guard.NAMES:
            p = d / n
            out[str(p)] = hashlib.sha256(p.read_bytes()).hexdigest() if p.exists() else None
    return out


def test_a1_store_on_the_checkout_default_fails_the_test(tmp_path):
    root = tree(tmp_path, """
        from modellens.store import Store
        def test_default_db():
            try:
                Store("modellens.db")          # cwd = the checkout root: the owner's catalogue
            except Exception:
                pass                           # swallowed: the guard still fails the test
        def test_fine(tmp_path):
            Store(tmp_path / "ok.db").close()
    """)
    code, out = run(root)
    assert code == 1 and "1 error" in out, out
    assert "checkout guard" in out and "test_default_db" in out
    assert not (root / "modellens.db").exists()


def test_a1_a_child_process_writing_a_plugin_folder_db_fails_the_test(tmp_path):
    root = tree(tmp_path, """
        import sqlite3, subprocess, sys
        from pathlib import Path
        def test_child():
            subprocess.run([sys.executable, "-c",
                            "import sqlite3; sqlite3.connect('plugins/mll-x/modellens.db').execute('create table t(x)')"],
                           check=True)
    """)
    code, out = run(root)
    assert code == 1 and "checkout guard" in out and "plugins/mll-x/modellens.db" in out, out


def test_a1_m2_sentinels_unchanged_and_absent_files_stay_absent(tmp_path):
    root = tree(tmp_path, """
        import sqlite3
        def test_reads_its_own(tmp_path):
            sqlite3.connect(tmp_path / "modellens.db").execute("create table t(x)")
    """)
    (root / "modellens.db").write_bytes(b"sentinel-root")
    (root / "plugins" / "mll-x" / "modellens.db").write_bytes(b"sentinel-plugin")
    before = digest(root)
    code, out = run(root)
    assert code == 0, out
    assert digest(root) == before


def test_a1_sentinel_touched_fails_the_session(tmp_path):
    root = tree(tmp_path, """
        from pathlib import Path
        def test_touch():
            pass
    """)
    (root / "tests" / "conftest.py").write_text(
        "import mll_checkout_guard, os\nmll_checkout_guard.load_into(globals())\n"
        "import pytest\n@pytest.fixture(scope='session', autouse=True)\n"
        "def _late():\n    yield\n    open('modellens.db-wal', 'wb').write(b'x')\n")
    code, out = run(root)
    assert code == 1 and "checkout guard" in out and "modellens.db-wal" in out, out


@pytest.mark.parametrize("path,want", [("modellens.db", True), ("plugins/mll-x/modellens.db", True),
                                       ("tests/modellens.db", False), ("other.db", False), (":memory:", False)])
def test_a1_protected_paths(tmp_path, monkeypatch, path, want):
    root = tmp_path / "r"
    (root / "plugins" / "mll-x").mkdir(parents=True)
    (root / "tests").mkdir()
    monkeypatch.chdir(root)
    assert guard.protected(path, root) is want
