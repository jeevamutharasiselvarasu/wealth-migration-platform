"""The demo dataset is deterministic, internally consistent, and its answer key matches the business notes."""
import csv
import importlib.util
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1] / "demo_data"


def _gen():
    spec = importlib.util.spec_from_file_location("demo_generate", ROOT / "generate.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _rows(path):
    with open(path, newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def test_generator_reproduces_the_committed_files(tmp_path):
    g = _gen()
    g.HERE = tmp_path
    g.SOURCE, g.REFERENCE, g.VENDOR, g.EXPECTED = (tmp_path / n for n in ("source", "reference", "vendor", "expected"))
    g.main()
    for sub in ("source", "vendor", "expected"):
        for f in (tmp_path / sub).glob("*.csv"):
            assert f.read_bytes() == (ROOT / sub / f.name).read_bytes(), f"{sub}/{f.name} differs from the committed copy"
    assert (tmp_path / "target_schema.json").read_bytes() == (ROOT / "target_schema.json").read_bytes()


def test_six_entities_arrive_in_awkward_shapes():
    src = {p.name for p in (ROOT / "source").iterdir()}
    assert {"hh_master.csv", "hh_members.csv", "clients_individuals.csv", "clients_entities.csv", "advisors_system_a.csv", "advisors_system_b.csv",
            "accounts.csv", "account_owners.csv", "models.csv", "model_weights.csv", "transactions_2024.csv", "transactions_2025.xlsx"} <= src
    assert (ROOT / "reference" / "migration_notes.txt").is_file() and (ROOT / "reference" / "crosswalks.xlsx").is_file()


def test_answer_key_is_consistent_and_reports_the_planted_problems():
    exp = ROOT / "expected"
    clients = {r["CLIENT_ID"] for r in _rows(exp / "TARGET_CLIENT.csv")}
    households = {r["HOUSEHOLD_ID"] for r in _rows(exp / "TARGET_HOUSEHOLD.csv")}
    advisors = {r["ADVISOR_ID"] for r in _rows(exp / "TARGET_ADVISOR.csv")}
    models = {r["MODEL_ID"] for r in _rows(exp / "TARGET_MODEL.csv")} | {"UNMANAGED"}
    accounts = _rows(exp / "TARGET_ACCOUNT.csv")
    assert accounts and all(a["CLIENT_ID"] in clients and a["HOUSEHOLD_ID"] in households and a["ADVISOR_ID"] in advisors and a["MODEL_ID"] in models for a in accounts)
    ids = {a["ACCOUNT_ID"] for a in accounts}
    assert all(t["ACCOUNT_ID"] in ids for t in _rows(exp / "TARGET_TRANSACTION.csv"))
    assert all(o["ACCOUNT_ID"] in ids for o in _rows(exp / "TARGET_ACCOUNT_OWNER.csv"))
    reasons = " | ".join(r["REASON"] for r in _rows(exp / "exceptions.csv"))
    for needle in ("XYZ", "does not exist in either client file", "no rep ID", "sum to 99", "not migrated"):
        assert needle in reasons
    assert sum(1 for a in accounts if not a["REP_ID"]) == 3


def test_rep_id_comes_from_the_vendor_column_named_in_the_notes():
    notes = (ROOT / "reference" / "migration_notes.txt").read_text(encoding="utf-8")
    assert "X_REF_CD" in notes
    vendor = {(r["LOOKUP_ACCT"], r["LOOKUP_BRANCH"]): r["X_REF_CD"] for r in _rows(ROOT / "vendor" / "vendor_return.csv")}
    sent = {r["ACCT_NO"]: r["BRANCH_CD"] for r in _rows(ROOT / "vendor" / "vendor_request_expected.csv")}
    for a in _rows(ROOT / "expected" / "TARGET_ACCOUNT.csv"):
        assert a["REP_ID"] == vendor.get((a["ACCOUNT_ID"], sent[a["ACCOUNT_ID"]]), "")


def test_target_schema_matches_the_answer_key_columns():
    schema = json.loads((ROOT / "target_schema.json").read_text(encoding="utf-8"))
    for t in schema["tables"]:
        header = list(_rows(ROOT / "expected" / f"{t['name']}.csv")[0].keys())
        assert header == [c["name"] for c in t["columns"]], t["name"]


def test_regenerating_gives_identical_files_including_workbooks():
    import hashlib
    import subprocess
    import sys
    root = Path(__file__).resolve().parents[1] / "demo_data"
    names = [*sorted((root / "source").iterdir()), *sorted((root / "reference").iterdir())]
    before = {p.name: hashlib.sha1(p.read_bytes()).hexdigest() for p in names}
    subprocess.run([sys.executable, str(root / "generate.py")], check=True, capture_output=True)
    assert {p.name: hashlib.sha1(p.read_bytes()).hexdigest() for p in names} == before
