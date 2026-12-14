"""The engine runs the reference rules on the demo files and must reproduce the answer key exactly, problems included."""
import csv
import json
from decimal import Decimal
from pathlib import Path

import pytest

from control_plane.services import migration_engine as eng
from control_plane.services import rule_proposals as rp

DEMO = Path(__file__).resolve().parents[1] / "demo_data"
SCHEMA = json.loads((DEMO / "target_schema.json").read_text(encoding="utf-8"))
NUMERIC = {"QUANTITY", "PRICE", "AMOUNT", "WEIGHT_PERCENT"}


def _files(include_vendor=True):
    out = {}
    for sub in ("source", "reference", "vendor"):
        for p in (DEMO / sub).iterdir():
            if p.suffix in (".csv", ".xlsx") and (include_vendor or p.name != "vendor_return.csv"):
                out[p.name] = p.read_bytes()
    return out


def _rules():
    golden = json.loads((DEMO / "expected" / "golden_rules.json").read_text(encoding="utf-8"))
    maps = json.loads((DEMO / "expected" / "golden_mappings.json").read_text(encoding="utf-8"))
    rules = []
    for g in [x for v in golden.values() for x in v] + maps:
        rules.append({**g, "rule_id": rp.rule_id(g["target_table"], g["target_field"], g["steps"], g["sources"])})
    return rules


@pytest.fixture(scope="module")
def result():
    return eng.run(_rules(), _files(), SCHEMA)


def _expected(table):
    with open(DEMO / "expected" / f"{table}.csv", newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def _norm(row):
    return tuple((k, str(Decimal(v).quantize(Decimal("0.01"))) if k in NUMERIC and v != "" else v) for k, v in sorted(row.items()))


@pytest.mark.parametrize("table", [t["name"] for t in SCHEMA["tables"]])
def test_every_target_table_matches_the_answer_key(result, table):
    got = sorted(_norm(r) for r in result["tables"][table])
    want = sorted(_norm(r) for r in _expected(table))
    assert len(got) == len(want), f"{table}: {len(got)} rows, expected {len(want)}"
    missing = [w for w in want if w not in got][:2]
    extra = [g for g in got if g not in want][:2]
    assert not missing and not extra, f"{table}\n missing: {missing}\n extra: {extra}"


def test_planted_problems_are_reported_with_their_reasons(result):
    ex = result["exceptions"]
    rejected = {e["key"]: e["reason"] for e in ex if e["kind"] == "REJECTED" and e["table"] == "TARGET_ACCOUNT"}
    expected = {r["KEY"] for r in csv.DictReader(open(DEMO / "expected" / "exceptions.csv", newline="", encoding="utf-8")) if r["ENTITY"] == "ACCOUNT"}
    assert set(rejected) == expected
    assert any("XYZ" in v for v in rejected.values()) and any("CL-9999" in v for v in rejected.values())
    blank_rep = {e["key"] for e in ex if e["kind"] == "BLANKED" and e["field"] == "REP_ID"}
    assert blank_rep == {r["KEY"] for r in csv.DictReader(open(DEMO / "expected" / "exceptions.csv", newline="", encoding="utf-8")) if r["ENTITY"] == "ACCOUNT_REP_ID"}
    held = [e for e in ex if e["kind"] == "GROUP_HELD"]
    assert [h["key"] for h in held] == ["MDL-THEM"] and "99" in held[0]["reason"]
    assert sum(1 for e in ex if e["kind"] == "HELD_BACK" and e["table"] == "TARGET_TRANSACTION") == 25


def test_rejected_rows_trace_back_to_the_source_file_and_row(result):
    e = next(e for e in result["exceptions"] if e["kind"] == "REJECTED" and "XYZ" in e["reason"])
    rows = list(csv.DictReader(open(DEMO / "source" / e["file"], newline="", encoding="utf-8")))
    assert e["file"] == "accounts.csv" and rows[e["row"] - 2]["ACCT_NO"] == e["key"]


def test_every_target_field_names_the_rules_that_produced_it(result):
    assert result["lineage"]["TARGET_ACCOUNT"]["REP_ID"]
    rule = next(r for r in _rules() if r["target_field"] == "REP_ID")
    assert result["lineage"]["TARGET_ACCOUNT"]["REP_ID"] == [rule["rule_id"]]
    assert result["stats"][rule["rule_id"]]["blank"] == 3
    assert not result["unmapped_fields"], result["unmapped_fields"]


def test_the_vendor_request_is_what_the_vendor_expects(result):
    req = result["vendor_requests"][0]
    assert req["columns"] == ["ACCT_NO", "BRANCH_CODE"] or req["columns"] == ["ACCT_NO", "BRANCH_CD"]
    want = {tuple(r.values()) for r in csv.DictReader(open(DEMO / "vendor" / "vendor_request_expected.csv", newline="", encoding="utf-8"))}
    accounts = {r["ACCOUNT_ID"] for r in result["tables"]["TARGET_ACCOUNT"]}
    sent = {tuple(r) for r in req["rows"] if r[0] in accounts}
    assert sent <= want and len(sent) == len(accounts)
    assert not result["waiting_on_vendor"]


def test_without_the_vendor_file_the_run_waits_and_still_produces_the_request():
    out = eng.run(_rules(), _files(include_vendor=False), SCHEMA)
    assert out["waiting_on_vendor"] and out["waiting_on_vendor"][0]["return_file"] == "vendor_return.csv"
    assert len(out["vendor_requests"][0]["rows"]) >= 100
    assert all(r["REP_ID"] == "" for r in out["tables"]["TARGET_ACCOUNT"])
    assert not any(e["field"] == "REP_ID" for e in out["exceptions"])  # waiting is not a per-account problem


def test_the_run_is_deterministic(result):
    again = eng.run(_rules(), _files(), SCHEMA)
    assert again["tables"] == result["tables"] and again["exceptions"] == result["exceptions"]


def test_unknown_step_kinds_are_refused_not_guessed():
    bad = [{"rule_id": "R-X", "target_table": "T", "target_field": "F", "sources": [], "steps": [{"kind": "RUN_PYTHON", "params": {}}]}]
    with pytest.raises(ValueError):
        eng.run(bad, {}, None)


def test_circular_table_lookups_are_reported():
    a = {"rule_id": "A", "target_table": "T1", "target_field": "X", "sources": [], "steps": [{"kind": "FILTER_BY_MIGRATED", "params": {"entity": "T2", "field": "X"}}]}
    b = {"rule_id": "B", "target_table": "T2", "target_field": "X", "sources": [], "steps": [{"kind": "FILTER_BY_MIGRATED", "params": {"entity": "T1", "field": "X"}}]}
    with pytest.raises(ValueError, match="circle"):
        eng.run([a, b], {}, None)


@pytest.mark.parametrize("fmt,value,iso", [("MM/DD/YYYY", "09/01/2015", "2015-09-01"), ("DD-Mon-YYYY", "10-Sep-2021", "2021-09-10"), ("YYYYMMDD", "19610412", "1961-04-12")])
def test_date_layouts(fmt, value, iso):
    assert eng.parse_date(value, [fmt]) == iso


def test_amounts_in_brackets_are_negative():
    assert eng.clean_number("(2,670.08)") == "-2670.08" and eng.clean_number("$6,413.40") == "6413.40" and eng.clean_number(-2670.08) == "-2670.08"
