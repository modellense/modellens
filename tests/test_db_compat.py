# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""The core creates only its own tables; plugin tables are the plugin's (v0.8.0)."""
import shutil
import sqlite3
from pathlib import Path

from modellens.service import ModelLens


def test_fresh_core_db_has_no_plugin_tables(tmp_path):
    ModelLens(tmp_path / "new.db", tmp_path / "out")
    c = sqlite3.connect(tmp_path / "new.db")
    tables = {r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert {"profiles", "history", "jobs", "evals"} <= tables
    assert not tables & {"gates", "fingerprints"}


# v0.27.0 (plan v0.27.0 A8, revision M5): a DB written by tag v0.26.2's code (tests/fixtures/db-v0.26.2.txt)
ROOT = Path(__file__).resolve().parents[1]
FIXTURE = ROOT / "tests" / "fixtures" / "db-v0.26.2.sqlite"



def _all_rows(db):
    c = sqlite3.connect(db)
    try:
        return {t: sorted(map(tuple, c.execute(f"SELECT * FROM {t}").fetchall()))
                for t in ("profiles", "history", "evals", "jobs")}
    finally:
        c.close()


def test_a8_v0262_db_migrates_and_keeps_every_row(tmp_path):
    db = tmp_path / "old.sqlite"
    shutil.copy(FIXTURE, db)
    c = sqlite3.connect(db)
    assert not {"providers", "provider_links"} & {r[0] for r in c.execute("SELECT name FROM sqlite_master")}
    c.close()
    before = _all_rows(db)
    assert len(before["profiles"]) == 3 and before["history"] and before["evals"] and before["jobs"]
    lz = ModelLens(db, tmp_path / "out")
    assert {x["id"] for x in lz.store.list()} == {r[0] for r in before["profiles"]}
    lz.close()
    after = _all_rows(db)
    assert after["profiles"] == before["profiles"] and after["history"] == before["history"]
    assert after["evals"] == before["evals"]
    assert [r[:6] for r in after["jobs"]] == [r[:6] for r in before["jobs"]]
    c = sqlite3.connect(db)
    tables = {r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert {"providers", "provider_links"} <= tables
    c.close()


def test_a8_fixture_untouched():
    import hashlib
    note = (ROOT / "tests" / "fixtures" / "db-v0.26.2.txt").read_text()
    assert hashlib.sha256(FIXTURE.read_bytes()).hexdigest() in note
