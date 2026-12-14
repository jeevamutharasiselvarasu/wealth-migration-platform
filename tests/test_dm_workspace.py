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


def test_target_load_is_blocked_until_the_vendor_file_is_in_and_catches_bad_data(conn, tmp_path, monkeypatch):
    import control_plane.db as cdb
    from control_plane.services import demo_target
    monkeypatch.setattr(cdb, "DB_PATH", tmp_path / "t.db")
    ws.load_demo(conn, W, "a@example.test")
    ws.analyze(conn, W, "a@example.test")
    rp.approve_all_verified(conn, W, "l@example.test")
    for p in [p for p in rp.list_proposals(conn, W) if p["status"] == "PROPOSED"]:
        rp.decide(conn, W, p["rule_id"], "APPROVED", "l@example.test", "ok")
    with pytest.raises(ValueError, match="Run the migration"):
        ws.load_target(conn, W, "a@example.test")
    ws.run_migration(conn, W, "a@example.test")
    with pytest.raises(ValueError, match="vendor"):
        ws.load_target(conn, W, "a@example.test")
    ws.add_vendor_demo(conn, W, "a@example.test")
    ws.run_migration(conn, W, "a@example.test")
    out = ws.load_target(conn, W, "a@example.test")
    assert out["ok"] and out["tables"] == 8
    log = ws.latest_load(conn, W)
    assert log["run_id"] == 2 and all(c["ok"] for c in log["checks"]) and "password" not in str(log).lower()
    # break the target on purpose: the read-back must notice
    t = demo_target._connect()
    t.execute("DELETE FROM TARGET_CLIENT WHERE CLIENT_ID = 'CL-1001'")
    t.commit()
    t.close()
    run = ws.latest_run(conn, W)
    bad = demo_target.verify(run, ws.target_schema(conn, W), [p for p in rp.list_proposals(conn, W) if p["status"] == "APPROVED"])
    failed = {(c["table"], c["check"]) for c in bad["checks"] if not c["ok"]}
    assert ("TARGET_CLIENT", "Rows") in failed and ("TARGET_ACCOUNT", "CLIENT_ID exists in TARGET_CLIENT") in failed
    demo_target.load(run, ws.target_schema(conn, W))                                          # a reload repairs it: the target equals the last run
    assert demo_target.verify(run, ws.target_schema(conn, W), [p for p in rp.list_proposals(conn, W) if p["status"] == "APPROVED"])["ok"]


def test_the_target_url_never_carries_secrets_into_the_description(monkeypatch):
    import control_plane.db as cdb
    from control_plane.services import demo_target
    monkeypatch.setenv("DATABASE_URL", "postgresql://user:SECRETPW@dbhost:5432/dm")
    assert "SECRETPW" not in demo_target.describe() and "dm_demo" in demo_target.describe()
    monkeypatch.setenv("DATABASE_URL", "mssql://u:p@h/db")
    with pytest.raises(ValueError, match="Azure SQL"):
        demo_target.kind()


def test_read_back_handles_both_row_styles():
    from control_plane.services import demo_target
    assert demo_target._vals({"n": 5}) == [5] and demo_target._vals((5,)) == [5] and demo_target._vals({"total": 3, "uniq": 3}) == [3, 3]
