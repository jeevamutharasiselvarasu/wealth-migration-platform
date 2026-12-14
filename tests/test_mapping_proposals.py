"""One-to-one mapping proposals: names only, never over a field that a rule already covers."""
import json
from pathlib import Path

import pytest

from control_plane.services import mapping_proposals as mp
from control_plane.services import rule_proposals as rp
from tests.test_rule_proposals import CATALOG, SCHEMA

DEMO = Path(__file__).resolve().parents[1] / "demo_data"
GOLDEN = [x for v in json.loads((DEMO / "expected" / "golden_rules.json").read_text(encoding="utf-8")).values() for x in v]
TARGET = rp.target_columns(SCHEMA)


def _key(m):
    return m["target_table"], m["target_field"], tuple(sorted((s["file"], s["column"]) for s in m["sources"]))


def test_every_reference_mapping_is_recovered_and_nothing_else_is_proposed():
    got = mp.propose(CATALOG, TARGET, GOLDEN)
    want = json.loads((DEMO / "expected" / "golden_mappings.json").read_text(encoding="utf-8"))
    assert sorted(map(_key, got["mappings"])) == sorted(map(_key, want))
    assert got["unmapped"] == []


def test_a_field_with_a_rule_is_never_mapped_by_name():
    got = mp.propose(CATALOG, TARGET, GOLDEN)
    ruled = {(r["target_table"], r["target_field"]) for r in GOLDEN}
    assert not any((m["target_table"], m["target_field"]) in ruled for m in got["mappings"])


def test_without_rules_names_alone_find_the_obvious_and_leave_the_rest():
    got = mp.propose(CATALOG, TARGET, [])
    mapped = {(m["target_table"], m["target_field"]) for m in got["mappings"]}
    assert ("TARGET_ACCOUNT", "ACCOUNT_ID") in mapped and ("TARGET_MODEL", "MODEL_NAME") in mapped
    assert all(m["steps"] == [{"kind": "COPY", "params": {}}] and m["evidence"] == [] and m["origin"] == "mapping" for m in got["mappings"])
    assert got["unmapped"]  # e.g. REP_ID has no column in any file


@pytest.mark.parametrize("column,field,ok", [("ACCT_NO", "ACCOUNT_ID", True), ("FNAME", "FIRST_NAME", True), ("Unit Price", "PRICE", True), ("Shares", "QUANTITY", True),
                                              ("ST", "STATE", True), ("EMAIL", "PHONE", False), ("OPEN_DT", "CLOSED_ON", False)])
def test_name_scores(column, field, ok):
    assert (mp.score(column, field) >= mp.THRESHOLD) is ok


def test_the_proposals_run_through_the_engine_with_the_reference_rules():
    from control_plane.services import migration_engine as eng
    from tests.test_migration_engine import _files, SCHEMA as S
    maps = mp.propose(CATALOG, TARGET, GOLDEN)["mappings"]
    rules = [{**g, "rule_id": rp.rule_id(g["target_table"], g["target_field"], g["steps"], g["sources"])} for g in GOLDEN] + maps
    out = eng.run(rules, _files(), S)
    assert out["counts"]["TARGET_ACCOUNT"] == 121 and out["counts"]["TARGET_TRANSACTION"] == 663 and not out["unmapped_fields"]
