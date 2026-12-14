"""The guided flow end to end, without a browser: add files, analyze, approve, run, vendor round trip, results."""
import sqlite3

import pytest

from control_plane.services import dm_workspace as ws
from control_plane.services import rule_proposals as rp

W = "MIG-T"


@pytest.fixture()
def conn():
    c = sqlite3.connect(":memory:")
    c.row_factory = sqlite3.Row
    return c


def test_file_roles_are_guessed_from_names():
    assert ws.guess_role("vendor_return.csv") == "vendor" and ws.guess_role("notes.docx") == "rules" and ws.guess_role("crosswalks.xlsx") == "reference"
    assert ws.guess_role("accounts.csv") == "source" and ws.guess_role("target_schema.json") == "schema"


def test_bad_uploads_are_refused(conn):
    for name, data in (("bad;name.csv", b"a\n1"), ("x.exe", b"MZ"), ("empty.csv", b""), ("big.csv", b"a" * (ws.MAX_FILE_BYTES + 1))):
        with pytest.raises(ValueError):
            ws.add_file(conn, W, name, data, "a@example.test")
    with pytest.raises(ValueError):
        ws.add_file(conn, W, "target_schema.json", b"not json", "a@example.test")


def test_analyze_needs_files_first(conn):
    with pytest.raises(ValueError, match="target schema"):
        ws.analyze(conn, W, "a@example.test")


def test_the_whole_demo_flow(conn):
    ws.load_demo(conn, W, "analyst@example.test")
    assert ws.is_demo(conn, W) and ws.engine_mode(conn, W)["mode"] == "replay"
    a = ws.analyze(conn, W, "analyst@example.test")
    assert a["mode"]["mode"] == "replay" and a["rules"] == 41 + 18 and a["rejected"] == 0 and a["unmapped"] == 0
    board = ws.review_board(conn, W)
    assert board["summary"]["approved"] == 0 and board["summary"]["verified_open"] == 57 and board["summary"]["review_open"] == 2
    assert all(not t["missing"] for t in board["tables"]), [(t["name"], t["missing"]) for t in board["tables"] if t["missing"]]
    with pytest.raises(ValueError, match="Approve"):
        ws.run_migration(conn, W, "analyst@example.test")
    assert rp.approve_all_verified(conn, W, "lead@example.test") == 57
    for p in [p for p in rp.list_proposals(conn, W) if p["status"] == "PROPOSED"]:   # the two name-only guesses: a person looks and agrees
        rp.decide(conn, W, p["rule_id"], "APPROVED", "lead@example.test", "Checked the column; same meaning")

    first = ws.run_migration(conn, W, "analyst@example.test")           # no vendor file yet
    assert first["waiting_on_vendor"] and first["counts"]["TARGET_ACCOUNT"] == 121
    run = ws.latest_run(conn, W)
    req = ws.vendor_request_csv(run).decode().splitlines()
    assert req[0] == "ACCT_NO,BRANCH_CD" and len(req) > 100

    ws.add_vendor_demo(conn, W, "analyst@example.test")
    second = ws.run_migration(conn, W, "analyst@example.test")
    assert second["run_id"] == 2 and not second["waiting_on_vendor"]
    view = ws.results_view(conn, W, ws.latest_run(conn, W))
    assert view["check"] and all(c["match"] for c in view["check"]), [c for c in view["check"] if not c["match"]]
    assert {t["name"]: t["rows"] for t in view["tables"]}["TARGET_TRANSACTION"] == 663
    kinds = {e["kind"] for e in view["exceptions"]}
    assert kinds == {"REJECTED", "BLANKED", "GROUP_HELD", "HELD_BACK"}


def test_unapproved_proposals_never_run(conn):
    ws.load_demo(conn, W, "a@example.test", with_vendor=True)
    ws.analyze(conn, W, "a@example.test")
    only = [p for p in rp.list_proposals(conn, W) if p["target_table"] == "TARGET_MODEL"][0]
    rp.decide(conn, W, only["rule_id"], "APPROVED", "lead@example.test", "ok")
    out = ws.run_migration(conn, W, "a@example.test")
    assert out["approved_rules"] == 1 and out["counts"].get("TARGET_ACCOUNT", 0) == 0


def test_without_a_model_or_demo_notes_the_pattern_reader_is_used(conn):
    ws.add_file(conn, W, "t.csv", b"A_COL\n1\n", "a@example.test")
    ws.add_file(conn, W, "target_schema.json", b'{"tables":[{"name":"T","columns":[{"name":"A"}]}]}', "a@example.test")
    ws.add_file(conn, W, "notes.txt", b"HEADING\nDefault to Unknown if the value is blank.\n", "a@example.test")
    assert ws.engine_mode(conn, W)["mode"] == "offline"
    a = ws.analyze(conn, W, "a@example.test")
    assert a["mode"]["mode"] == "offline" and a["rules"] >= 1


def test_downloads_neutralise_formulas():
    run = {"tables": {"T": [{"A": "=SUM(1)", "B": "-5", "C": "-x"}]}, "exceptions": [], "vendor_requests": []}
    row = ws.table_csv(run, "T").decode().splitlines()[1]
    assert row == "'=SUM(1),-5,'-x"
