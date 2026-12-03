"""A target schema imported from a file (database not reachable from here) behaves like a live read, but is marked offline."""
import json
import sqlite3

import pytest

from control_plane.services import live_target, schema_import, target_connector as tc

CANON = {"Account": {"ACCOUNT_NUMBER": "string", "REGISTRATION_TYPE": "string"}, "Client": {"FIRST_NAME": "string", "LAST_NAME": "string"},
         "Household": {"HOUSEHOLD_NAME": "string"}}
CSV = ("TABLE_SCHEMA,TABLE_NAME,COLUMN_NAME,DATA_TYPE,IS_NULLABLE\n"
       "simplicity,SIMP_ACCOUNT,ACCOUNT_NUMBER,varchar,NO\nsimplicity,SIMP_ACCOUNT,REGISTRATION_TYPE,varchar,YES\nsimplicity,SIMP_ACCOUNT,OPENED_DT,date,YES\n"
       "simplicity,SIMP_CLIENT,FIRST_NAME,varchar,NO\nsimplicity,SIMP_CLIENT,LAST_NAME,varchar,NO\n"
       "simplicity,SIMP_HOUSEHOLD,HOUSEHOLD_NAME,varchar,NO\nother,OTHER_T,X,int,YES\n").encode()
DDL = b"""CREATE TABLE simplicity.SIMP_ACCOUNT (ACCOUNT_NUMBER VARCHAR(20) NOT NULL, REGISTRATION_TYPE VARCHAR(30) NULL, OPENED_DT DATE);
CREATE TABLE simplicity.SIMP_CLIENT (CLIENT_ID INT PRIMARY KEY, FIRST_NAME NVARCHAR(50) NOT NULL, LAST_NAME NVARCHAR(50) NOT NULL);"""


@pytest.fixture
def conn():
    c = sqlite3.connect(":memory:")
    c.row_factory = sqlite3.Row
    live_target.set_current_schema("simplicity")
    yield c
    live_target.set_current_schema("")
    c.close()


def test_csv_export_keeps_only_the_working_schema_and_maps_types():
    schema, info = schema_import.parse("cols.csv", CSV, "simplicity")
    names = {t["name"]: {c["name"]: c for c in t["columns"]} for t in schema["tables"]}
    assert set(names) == {"SIMP_ACCOUNT", "SIMP_CLIENT", "SIMP_HOUSEHOLD"} and info["skipped"] == 1 and info["schemas"] == ["other", "simplicity"]
    assert names["SIMP_ACCOUNT"]["ACCOUNT_NUMBER"]["required"] and not names["SIMP_ACCOUNT"]["REGISTRATION_TYPE"]["required"]
    assert names["SIMP_ACCOUNT"]["OPENED_DT"]["type"] == "date"


def test_json_export_and_ddl_script_give_the_same_shape():
    rows = [{"TABLE_NAME": "T", "COLUMN_NAME": "A", "DATA_TYPE": "int", "IS_NULLABLE": "NO"}]
    schema, info = schema_import.parse("c.json", json.dumps(rows).encode())
    assert info["format"] == "json" and schema["tables"][0]["columns"][0]["type"] == "integer" and schema["tables"][0]["columns"][0]["required"]
    schema, info = schema_import.parse("s.sql", DDL, "simplicity")
    cols = {c["name"]: c for t in schema["tables"] for c in t["columns"]}
    assert info["format"] == "ddl" and cols["ACCOUNT_NUMBER"]["required"] and not cols["REGISTRATION_TYPE"]["required"] and cols["CLIENT_ID"]["required"]
    assert cols["OPENED_DT"]["type"] == "date"


@pytest.mark.parametrize("name,raw,msg", [("x.csv", b"A,B\n1,2\n", "TABLE_NAME"), ("x.sql", b"SELECT 1;", "CREATE TABLE"),
                                          ("x.csv", b"\xff\xfe\x00\x00\x00", "readable"), ("x.json", b"{nope", "JSON")])
def test_unusable_files_are_refused_with_a_reason(name, raw, msg):
    with pytest.raises(ValueError, match=msg):
        schema_import.parse(name, raw)


def test_a_file_without_the_working_schema_is_refused():
    with pytest.raises(ValueError, match="no tables in schema 'nope'"):
        schema_import.parse("c.csv", CSV, "nope")


def test_file_setup_infers_confirms_and_is_marked_offline(conn):
    cfg = tc.configure_from_file(conn, "admin", "SME", [], "cols.csv", CSV)
    assert cfg["status"] == "CONNECTED" and cfg["offline"] and "OFFLINE" in cfg["connection_detail"] and cfg["schema_file"]["verified_utc"] is None
    cfg = tc.infer_model(conn, CANON)
    assert {"Account", "Client", "Household"} <= set(cfg["model"]["entities"])
    tc.review_all(conn, "admin")
    cfg = tc.confirm(conn, "admin")
    assert tc.is_confirmed(cfg) and cfg["offline"] and tc.spec(conn) is not None
    with pytest.raises(ValueError, match="locked"):
        tc.configure_from_file(conn, "admin", "SME", [], "cols.csv", CSV)


def test_verifying_against_the_live_catalog_records_differences(conn):
    live_target.ensure_table(conn)
    conn.execute("INSERT INTO live_target_config (config_id, server, database_name, username, password_env_var, schema_name, status, configured_by, configured_utc) "
                 "VALUES (1, 's.database.windows.net', 'Simplicity', 'u', 'PW', 'simplicity', 'CONFIGURED', 't', 'now')")
    tc.configure_from_file(conn, "admin", "SME", [], "cols.csv", CSV)
    live = {"SIMP_ACCOUNT": {"ACCOUNT_NUMBER": {"type": "varchar", "nullable": False}, "REGISTRATION_TYPE": {"type": "int", "nullable": True},
                             "OPENED_DT": {"type": "date", "nullable": True}, "EXTRA": {"type": "int", "nullable": True}},
            "SIMP_CLIENT": {"FIRST_NAME": {"type": "varchar", "nullable": False}, "LAST_NAME": {"type": "varchar", "nullable": False}}}
    orig = live_target.read_columns
    live_target.read_columns = lambda cfg, connect=None: live
    try:
        cfg = tc.verify_against_live(conn, "admin")
    finally:
        live_target.read_columns = orig
    v = cfg["schema_file"]["verify"]
    assert not v["matches"] and v["missing_in_live"] == ["simp_household"] and v["missing_in_file"] == ["simp_account.extra"]
    assert v["type_differs"] == ["simp_account.registration_type: file varchar, live int"]


def test_verify_is_only_for_file_based_setups(conn):
    with pytest.raises(ValueError, match="schema file"):
        tc.verify_against_live(conn, "admin")
