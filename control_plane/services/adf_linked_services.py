"""The fixed linked services of the Data Factory the pipelines run in, written from a form.

A new factory has none of them, and the pipelines (generic and per migration) only reference them by name: LS_BLOB (the data lake),
LS_SQL_Target (the XODUS database) and LS_SQL_Simplicity (the live database). A person fills in the non-secret settings once; the ADF export
then carries a ready linkedService/*.json for each. No password, key or connection string with credentials is ever accepted or written:
the factory's managed identity signs in, or the SQL connection string is a Key Vault secret reference (LS_KeyVault).
"""
from __future__ import annotations

import json
import re
import sqlite3
from datetime import datetime, timezone
from typing import Any, Dict, Optional

from control_plane.services import sql_target

LS_BLOB, LS_XODUS, LS_LIVE, LS_KV = "LS_BLOB", "LS_SQL_Target", "LS_SQL_Simplicity", "LS_KeyVault"
PLACEHOLDER = "CHANGE-ME"
FIELDS = ("storage_account", "xodus_server", "xodus_database", "live_server", "live_database", "sql_auth",
          "key_vault_url", "kv_secret_xodus", "kv_secret_live")
AUTH = ("managed", "keyvault")
_DDL = """
CREATE TABLE IF NOT EXISTS adf_linked_services (
    config_id INTEGER PRIMARY KEY CHECK (config_id = 1),
    storage_account TEXT NOT NULL, xodus_server TEXT NOT NULL, xodus_database TEXT NOT NULL, live_server TEXT NOT NULL, live_database TEXT NOT NULL,
    sql_auth TEXT NOT NULL, key_vault_url TEXT NOT NULL, kv_secret_xodus TEXT NOT NULL, kv_secret_live TEXT NOT NULL,
    configured_by TEXT NOT NULL, configured_utc TEXT NOT NULL
)
"""
STORAGE = re.compile(r"^[a-z0-9]{3,24}$")
VAULT = re.compile(r"^https://[a-z0-9][a-z0-9-]{1,22}[a-z0-9]\.vault\.azure\.net/?$")
SECRET = re.compile(r"^[A-Za-z0-9-]{1,127}$")


def ensure_table(conn: sqlite3.Connection) -> None:
    conn.execute(_DDL)


def validate(values: Dict[str, str]) -> Dict[str, str]:
    v = {k: str(values.get(k, "")).strip() for k in FIELDS}
    v["storage_account"] = v["storage_account"].lower()
    v["xodus_server"], v["live_server"] = v["xodus_server"].lower(), v["live_server"].lower()
    v["sql_auth"] = v["sql_auth"] or "managed"
    if not STORAGE.match(v["storage_account"]):
        raise ValueError("Storage account is the account name only: 3 to 24 lower-case letters and digits.")
    for label, srv, db in (("XODUS", v["xodus_server"], v["xodus_database"]), ("Live", v["live_server"], v["live_database"])):
        if not sql_target.SERVER.match(srv):
            raise ValueError(f"{label} server must look like name.database.windows.net.")
        if not sql_target.NAME.match(db):
            raise ValueError(f"{label} database name is not valid.")
    if v["sql_auth"] not in AUTH:
        raise ValueError("Sign-in must be the factory's managed identity or a Key Vault secret.")
    if v["sql_auth"] == "keyvault":
        if not VAULT.match(v["key_vault_url"]):
            raise ValueError("Key Vault URL must look like https://name.vault.azure.net/.")
        for k in ("kv_secret_xodus", "kv_secret_live"):
            if not SECRET.match(v[k]):
                raise ValueError("A Key Vault secret NAME is letters, digits and dashes. Never type the secret value here.")
    else:
        v["key_vault_url"] = v["kv_secret_xodus"] = v["kv_secret_live"] = ""
    return v


def get_config(conn: sqlite3.Connection) -> Optional[Dict[str, Any]]:
    ensure_table(conn)
    row = conn.execute("SELECT * FROM adf_linked_services WHERE config_id = 1").fetchone()
    return dict(row) if row else None


def save(conn: sqlite3.Connection, actor: str, values: Dict[str, str]) -> Dict[str, Any]:
    ensure_table(conn)
    v = validate(values)
    conn.execute("DELETE FROM adf_linked_services WHERE config_id = 1")
    conn.execute("INSERT INTO adf_linked_services (config_id, " + ", ".join(FIELDS) + ", configured_by, configured_utc) VALUES (1, "
                 + ", ".join("?" for _ in FIELDS) + ", ?, ?)", (*[v[k] for k in FIELDS], actor, datetime.now(timezone.utc).isoformat()))
    return get_config(conn)


def defaults(azure_cfg: Optional[Dict[str, Any]], sql_cfg: Optional[Dict[str, Any]], live_cfg: Optional[Dict[str, Any]], storage_account: str = "") -> Dict[str, str]:
    """Form values to start from: what the Azure, target database and live database pages already hold."""
    a, s, l = azure_cfg or {}, sql_cfg or {}, live_cfg or {}
    return {"storage_account": a.get("storage_account") or storage_account or "", "xodus_server": s.get("server", ""), "xodus_database": s.get("database_name", ""),
            "live_server": l.get("server", ""), "live_database": l.get("database_name", ""), "sql_auth": "managed", "key_vault_url": "",
            "kv_secret_xodus": "", "kv_secret_live": ""}


def _sql(server: str, database: str, auth: str, vault: str, secret: str) -> Dict[str, Any]:
    if auth == "keyvault":
        conn: Any = {"type": "AzureKeyVaultSecret", "store": {"referenceName": LS_KV, "type": "LinkedServiceReference"}, "secretName": secret}
    else:  # no credentials in the string: Data Factory signs in with its managed identity
        conn = f"Data Source={server};Initial Catalog={database};Encrypt=True;TrustServerCertificate=False;Connection Timeout=30"
    return {"type": "AzureSqlDatabase", "typeProperties": {"connectionString": conn}}


def build_files(cfg: Optional[Dict[str, Any]], fallback: Optional[Dict[str, str]] = None) -> Dict[str, Any]:
    """{"files": {"linkedService/LS_*.json": text, "LINKED_SERVICES.txt": text}, "unresolved": [names still holding CHANGE-ME]}."""
    c = {**(fallback or {}), **{k: v for k, v in (cfg or {}).items() if k in FIELDS and v}}
    ph = lambda k, default=PLACEHOLDER: c.get(k) or default  # noqa: E731
    auth = c.get("sql_auth") or "managed"
    acct = ph("storage_account", PLACEHOLDER.lower().replace("-", ""))
    items = {LS_BLOB: {"type": "AzureBlobStorage", "typeProperties": {"serviceEndpoint": f"https://{acct}.blob.core.windows.net", "accountKind": "StorageV2"}},
             LS_XODUS: _sql(ph("xodus_server", f"{PLACEHOLDER}.database.windows.net"), ph("xodus_database"), auth, c.get("key_vault_url", ""), ph("kv_secret_xodus")),
             LS_LIVE: _sql(ph("live_server", f"{PLACEHOLDER}.database.windows.net"), ph("live_database"), auth, c.get("key_vault_url", ""), ph("kv_secret_live"))}
    if auth == "keyvault":
        items[LS_KV] = {"type": "AzureKeyVault", "typeProperties": {"baseUrl": ph("key_vault_url", f"https://{PLACEHOLDER.lower()}.vault.azure.net/")}}
    files = {f"linkedService/{n}.json": json.dumps({"name": n, "properties": p}, indent=2) for n, p in items.items()}
    unresolved = sorted(n for n, p in items.items() if PLACEHOLDER in json.dumps(p) or PLACEHOLDER.lower().replace("-", "") in json.dumps(p))
    who = ("the factory's managed identity (give it the db_datareader, db_datawriter and EXECUTE rights it needs, and Storage Blob Data Contributor on the lake)"
           if auth == "managed" else f"Key Vault secrets (the factory needs Get on secrets in {c.get('key_vault_url')})")
    files["LINKED_SERVICES.txt"] = (
        "Linked services the pipelines in this package reference. A new factory has none of them: create them before running any pipeline.\n\n"
        f"  {LS_BLOB:<18} the data lake (Azure Blob storage {acct}); the source files, canonical files and ready file are read from it\n"
        f"  {LS_XODUS:<18} the XODUS database (raw, canonical, mirror tables and the run log)\n"
        f"  {LS_LIVE:<18} the Simplicity live database (promotion)\n"
        + (f"  {LS_KV:<18} Key Vault holding the SQL connection strings\n" if auth == "keyvault" else "") +
        f"\nEach is in linkedService/<name>.json. Import them in Data Factory (Manage > Linked services > Create, JSON), or publish them with the package.\nSign-in is {who}.\n"
        "No password or key is stored in this package.\n" + (f"\nStill to fill in (placeholders): {', '.join(unresolved)}\n" if unresolved else ""))
    return {"files": files, "unresolved": unresolved}
