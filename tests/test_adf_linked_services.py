import json
import sqlite3

import pytest

from control_plane.services import adf_linked_services as ls, data_flow

GOOD = {"storage_account": "stdm", "dm_server": "x.database.windows.net", "dm_database": "dm", "live_server": "l.database.windows.net",
        "live_database": "target", "sql_auth": "managed", "key_vault_url": "", "kv_secret_dm": "", "kv_secret_live": ""}


def test_managed_identity_files_carry_no_secret_and_name_the_three_services():
    out = ls.build_files(GOOD)
    assert sorted(out["files"]) == ["LINKED_SERVICES.txt", "linkedService/LS_BLOB.json", "linkedService/LS_SQL_Live.json", "linkedService/LS_SQL_Target.json"]
    sql = json.loads(out["files"]["linkedService/LS_SQL_Target.json"])["properties"]["typeProperties"]["connectionString"]
    assert "x.database.windows.net" in sql and "Password" not in sql and "User ID" not in sql and out["unresolved"] == []


def test_key_vault_option_adds_the_vault_and_references_secrets_by_name():
    out = ls.build_files({**GOOD, "sql_auth": "keyvault", "key_vault_url": "https://kv-x.vault.azure.net/", "kv_secret_dm": "sx", "kv_secret_live": "sl"})
    assert "linkedService/LS_KeyVault.json" in out["files"]
    assert json.loads(out["files"]["linkedService/LS_SQL_Live.json"])["properties"]["typeProperties"]["connectionString"]["secretName"] == "sl"


def test_blank_form_exports_placeholders_and_lists_them():
    out = ls.build_files(None)
    assert set(out["unresolved"]) == {"LS_BLOB", "LS_SQL_Live", "LS_SQL_Target"}


@pytest.mark.parametrize("bad", [{"storage_account": "Bad Name"}, {"dm_server": "evil.example.com"}, {"sql_auth": "password"},
                                 {"sql_auth": "keyvault", "key_vault_url": "http://x"}])
def test_validation_refuses_bad_values(bad):
    with pytest.raises(ValueError):
        ls.validate({**GOOD, **bad})


def test_save_round_trips():
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    ls.save(conn, "Ann", GOOD)
    assert ls.get_config(conn)["dm_database"] == "dm"


def test_data_flow_diagram_shows_the_source_file_beside_each_source_column():
    flow = {"entity": "Client", "live_table": "T", "fields": [{"field": "A", "steps": [], "from": [{"file": "legacy_clients.csv", "column": "Name", "expression": "DIRECT_COPY"}]}],
            "mirror": [{"column": "a", "field": "A", "expression": "DIRECT_COPY"}]}
    svg = data_flow.render_svg(flow)
    assert 'class="dff"' in svg and "legacy_clients.csv" in svg
