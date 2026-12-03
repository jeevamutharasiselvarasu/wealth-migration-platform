"""Data flow: source columns -> canonical fields -> live columns, drawn from the generator's own column lineage."""
import re

from control_plane.services import data_flow as df
from tests.test_xodus_pipelines import RAW, build


def _flow():
    pkg = build()
    return pkg, df.build_flow(pkg["lineage"], pkg["manifest"], RAW)


def test_the_build_returns_the_lineage_it_writes_to_the_column_map_without_changing_the_package():
    pkg = build()
    assert len(pkg["lineage"]) == pkg["manifest"]["columnMapRows"] and pkg["lineage"]
    assert all(len(r) == 9 and r[0] in ("canonical", "mirror") for r in pkg["lineage"])
    assert build()["version"] == pkg["version"]  # exposing the rows adds nothing to the hash that names the package version


def test_each_entity_traces_file_columns_to_canonical_fields_to_live_columns():
    _, flow = _flow()
    assert [e["entity"] for e in flow["entities"]] == ["Household", "Account"]
    acct = next(e for e in flow["entities"] if e["entity"] == "Account")
    src = acct["sources"][0]
    assert src["file"] == "corecap_accounts.csv" and set(src["used"]) == {"AccountNumber", "CustodianName", "RepCode", "HouseholdId"} and src["unused"] == []
    by_field = {f["field"]: f for f in acct["fields"]}
    assert by_field["ACCT_NUM"]["from"] == [{"file": "corecap_accounts.csv", "column": "AccountNumber", "expression": "DIRECT_COPY"}]
    assert by_field["REP_CODE"]["from"][0]["expression"] == "TRIM"
    assert by_field["CUSTODIAN_CODE"]["from"] == [] and by_field["CUSTODIAN_CODE"]["steps"][0]["step"] == "DERIVATION"  # no file column: derived
    assert {m["column"]: m["field"] for m in acct["mirror"]} == {"ACCOUNT_NUMBER": "ACCT_NUM", "CUSTODIAN": "CUSTODIAN_CODE"}
    assert acct["live_table"] == "ORION_MCL_ACCOUNT" and acct["canonical_table"].endswith("_Account")
    assert acct["unfilled_live"] == ["OPEN_DATE"]  # its target mapping is still only proposed, so nothing fills it


def test_columns_a_file_has_but_no_mapping_reads_are_listed_as_unused():
    pkg = build()
    wide = [{"file_name": "corecap_households.csv", "columns": ["AdvisorId", "Id", "HouseholdName", "Notes", "InternalFlag"]}, RAW[1]]
    flow = df.build_flow(pkg["lineage"], pkg["manifest"], wide)
    hh = next(e for e in flow["entities"] if e["entity"] == "Household")
    assert hh["sources"][0]["unused"] == ["Notes", "InternalFlag"]
    assert df.entity_summary(hh)["unused_columns"] == 2


def test_the_svg_has_a_box_per_column_a_line_per_mapping_and_escapes_names():
    _, flow = _flow()
    acct = next(e for e in flow["entities"] if e["entity"] == "Account")
    svg = df.render_svg(acct)
    assert svg.startswith("<svg") and svg.endswith("</svg>") and "AccountNumber" in svg and "ORION_MCL_ACCOUNT" in svg
    assert svg.count('class="dfe dfd"') + svg.count('class="dfe dfr"') == 4 + 2 and 'class="dfe dfr"' in svg  # 4 file columns + 2 live columns; TRIM is a rule
    assert "derived" in svg  # the derivation shows on its canonical field
    hostile = {**acct, "entity": '<script>x</script>', "fields": [{"field": '"><img src=x>', "from": [{"file": "f", "column": "<b>", "expression": "DIRECT_COPY"}], "steps": []}], "mirror": []}
    out = df.render_svg(hostile)
    assert "<script>" not in out and "<img" not in out and "<b>" not in out


def test_pick_falls_back_to_the_first_entity_and_summary_counts_rules():
    _, flow = _flow()
    assert df.pick(flow, "Nope")["entity"] == "Household" and df.pick(flow, "Account")["entity"] == "Account"
    s = df.entity_summary(df.pick(flow, "Account"))
    assert s["canonical_fields"] == 5 and s["live_columns"] == 2 and s["rules"] >= 2


def test_no_record_values_exist_in_the_flow():
    _, flow = _flow()
    text = repr(flow)
    assert not re.search(r"@\w+\.\w+|\b\d{3}-\d{2}-\d{4}\b", text)
