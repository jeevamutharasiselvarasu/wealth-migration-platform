"""One guided migration: the files a person adds, what the platform understood from them, and the run that follows.

Flow: add files -> analyze (rules from the notes, mappings from names) -> a person approves -> run -> vendor round trip -> results.
Only APPROVED proposals ever run. The language model is optional: with none connected the page can replay a saved model response for the
bundled demo notes (and says so), or fall back to the sentence-pattern reader.
"""
from __future__ import annotations

import base64
import csv
import hashlib
import io
import json
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

from control_plane.services import demo_target, mapping_proposals, migration_engine as eng, rule_proposals as rp

DEMO_DIR = Path(__file__).resolve().parents[2] / "demo_data"
ROLES = ("source", "rules", "reference", "schema", "vendor")
MAX_FILE_BYTES = 8 * 1024 * 1024
DOC_SUFFIXES = {".txt", ".md", ".docx", ".pdf", ".pptx"}

_DDL = [
    """CREATE TABLE IF NOT EXISTS dmw_files (
        workspace TEXT NOT NULL, name TEXT NOT NULL, role TEXT NOT NULL, content TEXT NOT NULL, size INTEGER NOT NULL, sha1 TEXT NOT NULL,
        uploaded_by TEXT NOT NULL, uploaded_utc TEXT NOT NULL, PRIMARY KEY (workspace, name))""",
    """CREATE TABLE IF NOT EXISTS dmw_runs (
        run_id INTEGER NOT NULL, workspace TEXT NOT NULL, created_by TEXT NOT NULL, created_utc TEXT NOT NULL,
        approved_rules INTEGER NOT NULL, summary_json TEXT NOT NULL, result_json TEXT NOT NULL, PRIMARY KEY (workspace, run_id))""",
    """CREATE TABLE IF NOT EXISTS dmw_loads (
        load_id INTEGER NOT NULL, workspace TEXT NOT NULL, run_id INTEGER NOT NULL, loaded_by TEXT NOT NULL, loaded_utc TEXT NOT NULL,
        ok INTEGER NOT NULL, detail_json TEXT NOT NULL, PRIMARY KEY (workspace, load_id))""",
]


def ensure_tables(conn) -> None:
    for ddl in _DDL:
        conn.execute(ddl)
    rp.ensure_tables(conn)


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


# ----------------------------------------------------------------------------------------------------------- files
def guess_role(name: str) -> str:
    n, suffix = name.lower(), Path(name).suffix.lower()
    if n.startswith("vendor"):
        return "vendor"
    if suffix == ".json" and "schema" in n:
        return "schema"
    if suffix in DOC_SUFFIXES:
        return "rules"
    if suffix == ".xlsx" and any(w in n for w in ("crosswalk", "lookup", "reference", "mapping")):
        return "reference"
    return "source"


def add_file(conn, ws: str, name: str, content: bytes, actor: str, role: str = "") -> Dict[str, Any]:
    ensure_tables(conn)
    base = Path(name).name
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9 ._()\-]{0,120}", base):
        raise ValueError(f"{base!r} is not an allowed file name.")
    if not content:
        raise ValueError(f"{base} is empty.")
    if len(content) > MAX_FILE_BYTES:
        raise ValueError(f"{base} is larger than {MAX_FILE_BYTES // 1024 // 1024} MB.")
    role = role or guess_role(base)
    if role not in ROLES:
        raise ValueError("Unknown file role.")
    if role == "schema":
        try:
            if not rp.target_columns(json.loads(content.decode("utf-8-sig"))):
                raise ValueError("The target schema has no tables.")
        except (UnicodeDecodeError, json.JSONDecodeError, KeyError, TypeError):
            raise ValueError("The target schema must be JSON like {\"tables\": [{\"name\": ..., \"columns\": [{\"name\": ...}]}]}.")
    if role in ("source", "vendor", "reference"):
        suffix = Path(base).suffix.lower()
        if suffix not in (".csv", ".xlsx"):
            raise ValueError(f"{base}: data files must be .csv or .xlsx.")
    conn.execute("DELETE FROM dmw_files WHERE workspace = ? AND name = ?", (ws, base))
    conn.execute("INSERT INTO dmw_files (workspace, name, role, content, size, sha1, uploaded_by, uploaded_utc) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                 (ws, base, role, base64.b64encode(content).decode("ascii"), len(content), hashlib.sha1(content).hexdigest(), actor, _now()))
    return {"name": base, "role": role, "size": len(content)}


def remove_file(conn, ws: str, name: str) -> None:
    ensure_tables(conn)
    conn.execute("DELETE FROM dmw_files WHERE workspace = ? AND name = ?", (ws, name))


def file_rows(conn, ws: str) -> List[Dict[str, Any]]:
    ensure_tables(conn)
    out = []
    for r in conn.execute("SELECT name, role, size, uploaded_by, uploaded_utc, content FROM dmw_files WHERE workspace = ? ORDER BY role, name", (ws,)).fetchall():
        item = {"name": r["name"], "role": r["role"], "size": r["size"], "uploaded_by": r["uploaded_by"], "uploaded_utc": r["uploaded_utc"], "rows": None, "columns": []}
        if r["role"] in ("source", "vendor"):
            raw = base64.b64decode(r["content"])
            cat = rp.catalog_from_files({r["name"]: raw})
            item["columns"] = next(iter(cat.values()), [])
            item["rows"] = len(eng.read_files({r["name"]: raw}).get(r["name"], []))
        out.append(item)
    return out


def contents(conn, ws: str, roles: Optional[tuple] = None) -> Dict[str, bytes]:
    ensure_tables(conn)
    rows = conn.execute("SELECT name, role, content FROM dmw_files WHERE workspace = ?", (ws,)).fetchall()
    return {r["name"]: base64.b64decode(r["content"]) for r in rows if not roles or r["role"] in roles}


def load_demo(conn, ws: str, actor: str, with_vendor: bool = False) -> int:
    """The bundled demo: legacy source files, the notes, the crosswalk workbook and the demo target schema (the vendor's file only on request)."""
    n = 0
    for sub in ("source", "reference"):
        for p in sorted((DEMO_DIR / sub).iterdir()):
            if p.is_file():
                add_file(conn, ws, p.name, p.read_bytes(), actor)
                n += 1
    add_file(conn, ws, "target_schema.json", (DEMO_DIR / "target_schema.json").read_bytes(), actor, "schema")
    if with_vendor:
        add_vendor_demo(conn, ws, actor)
    return n + 1


def add_vendor_demo(conn, ws: str, actor: str) -> None:
    add_file(conn, ws, "vendor_return.csv", (DEMO_DIR / "vendor" / "vendor_return.csv").read_bytes(), actor, "vendor")


def is_demo(conn, ws: str) -> bool:
    ensure_tables(conn)
    r = conn.execute("SELECT sha1 FROM dmw_files WHERE workspace = ? AND name = 'migration_notes.txt'", (ws,)).fetchone()
    p = DEMO_DIR / "reference" / "migration_notes.txt"
    return bool(r and p.exists() and r["sha1"] == hashlib.sha1(p.read_bytes()).hexdigest())


# ------------------------------------------------------------------------------------------------------------ model
def demo_replay() -> Callable[[str, str], str]:
    """A saved model response for the bundled notes: it answers each section from demo_data/expected/golden_rules.json, as a good model would."""
    golden = json.loads((DEMO_DIR / "expected" / "golden_rules.json").read_text(encoding="utf-8"))

    def complete(system: str, user: str) -> str:
        section = re.search(r"^SECTION: (.*)$", user, re.M).group(1)
        ids = {m.group(2): m.group(1) for m in re.finditer(r"^\[(S\d+)\] (.*)$", user, re.M)}
        rules = []
        for g in golden.get(section, []):
            r = {k: v for k, v in g.items() if k != "evidence"}
            r["evidence"] = [{"segment": ids[e["segment_text"]], "quote": e["quote"]} for e in g["evidence"] if e["segment_text"] in ids]
            rules.append(r)
        return json.dumps({"rules": rules})
    return complete


def engine_mode(conn, ws: str) -> Dict[str, Any]:
    """Which reader can run now: a connected model, a saved response (bundled demo notes only), or the sentence-pattern reader."""
    from control_plane.services import ai_connection
    cfg = ai_connection.get_config(conn)
    if cfg and cfg.get("status") == "CONNECTED" and cfg.get("key_present"):
        return {"mode": "model", "label": f"Language model ({cfg['provider_label']}, {cfg['deployment']})"}
    if is_demo(conn, ws):
        return {"mode": "replay", "label": "Saved model response for the demo notes (no model connected)"}
    return {"mode": "offline", "label": "Sentence-pattern reader only (no model connected)"}


# ----------------------------------------------------------------------------------------------------------- analyze
def _rules_text(conn, ws: str) -> Dict[str, Any]:
    docs = [(r["name"], base64.b64decode(r["content"])) for r in conn.execute("SELECT name, content FROM dmw_files WHERE workspace = ? AND role = 'rules' ORDER BY name", (ws,)).fetchall()]
    if not docs:
        raise ValueError("Add the business-rules document first.")
    return {"name": ", ".join(n for n, _ in docs), "text": "\n\n".join(rp.load_document_text(n, c) for n, c in docs)}


def target_schema(conn, ws: str) -> Optional[Dict[str, Any]]:
    c = contents(conn, ws, ("schema",))
    return json.loads(next(iter(c.values())).decode("utf-8-sig")) if c else None


def analyze(conn, ws: str, actor: str) -> Dict[str, Any]:
    """Infer rules from the notes and propose mappings for the rest. Everything is stored as PROPOSED for a person to decide."""
    ensure_tables(conn)
    schema = target_schema(conn, ws)
    if not schema:
        raise ValueError("Add the target schema first.")
    if not contents(conn, ws, ("source",)):
        raise ValueError("Add at least one source file first.")
    doc = _rules_text(conn, ws)
    catalog = rp.catalog_from_files(contents(conn, ws, ("source", "reference")))
    mode = engine_mode(conn, ws)
    completer = {"model": lambda: rp.model_completer(conn), "replay": demo_replay, "offline": lambda: None}[mode["mode"]]()
    result = rp.infer_rules(doc["text"], catalog, schema, completer)
    if mode["mode"] == "model" and result["errors"] and not result["rules"]:
        raise ValueError("The model could not be used: " + result["errors"][0]["error"])
    maps = mapping_proposals.propose(catalog, rp.target_columns(schema), result["rules"])
    result["rules"] = result["rules"] + maps["mappings"]
    result["unmapped"] = maps["unmapped"]
    result["mode"] = mode["mode"]
    run_id = rp.save_run(conn, ws, doc["name"], doc["text"], result, actor)
    return {"run_id": run_id, "mode": mode, "rules": len(result["rules"]), "rejected": len(result["rejected"]), "uncovered": len(result["uncovered"]),
            "unmapped": len(maps["unmapped"]), "coverage": result["coverage"]}


def latest_analysis(conn, ws: str) -> Optional[Dict[str, Any]]:
    ensure_tables(conn)
    row = conn.execute("SELECT * FROM rule_proposal_runs WHERE migration_id = ? ORDER BY run_id DESC LIMIT 1", (ws,)).fetchone()
    if not row:
        return None
    data = json.loads(row["result_json"])
    return {"run_id": row["run_id"], "document": row["document_name"], "created_by": row["created_by"], "created_utc": row["created_utc"], "rule_count": row["rule_count"], **data}


def review_board(conn, ws: str) -> Dict[str, Any]:
    """Proposals grouped by target table, with the fields each table still lacks."""
    schema = target_schema(conn, ws) or {"tables": []}
    cols = rp.target_columns(schema)
    props = rp.list_proposals(conn, ws)
    tables = []
    for t, fields in cols.items():
        rules = [p for p in props if p["target_table"] == t]
        by_field: Dict[str, List[Dict[str, Any]]] = {}
        for p in rules:
            by_field.setdefault(p["target_field"], []).append(p)
        covered = [f for f in fields if f in by_field]
        tables.append({"name": t, "fields": fields, "rules": rules, "entity_rules": by_field.get("*", []), "by_field": {f: by_field[f] for f in fields if f in by_field},
                       "missing": [f for f in fields if f not in by_field], "covered": len(covered),
                       "approved": sum(1 for p in rules if p["status"] == "APPROVED"), "open": sum(1 for p in rules if p["status"] == "PROPOSED")})
    other = [p for p in props if p["target_table"] not in cols]
    summary = {"total": len(props), "approved": sum(1 for p in props if p["status"] == "APPROVED"), "rejected": sum(1 for p in props if p["status"] == "REJECTED"),
               "verified_open": sum(1 for p in props if p["state"] == "VERIFIED" and p["status"] == "PROPOSED"),
               "review_open": sum(1 for p in props if p["state"] == "NEEDS_REVIEW" and p["status"] == "PROPOSED")}
    return {"tables": tables, "other": other, "summary": summary}


# --------------------------------------------------------------------------------------------------------------- run
def run_migration(conn, ws: str, actor: str) -> Dict[str, Any]:
    ensure_tables(conn)
    approved = [p for p in rp.list_proposals(conn, ws) if p["status"] == "APPROVED"]
    if not approved:
        raise ValueError("Approve at least one rule first.")
    schema = target_schema(conn, ws)
    files = contents(conn, ws, ("source", "reference", "vendor"))
    out = eng.run(approved, files, schema)
    summary = {"counts": out["counts"], "exceptions": len(out["exceptions"]), "waiting_on_vendor": out["waiting_on_vendor"], "approved_rules": len(approved)}
    run_id = int(conn.execute("SELECT COALESCE(MAX(run_id), 0) + 1 AS n FROM dmw_runs WHERE workspace = ?", (ws,)).fetchone()["n"])
    conn.execute("INSERT INTO dmw_runs (run_id, workspace, created_by, created_utc, approved_rules, summary_json, result_json) VALUES (?, ?, ?, ?, ?, ?, ?)",
                 (run_id, ws, actor, _now(), len(approved), json.dumps(summary), json.dumps(out)))
    return {"run_id": run_id, **summary}


def latest_run(conn, ws: str) -> Optional[Dict[str, Any]]:
    ensure_tables(conn)
    row = conn.execute("SELECT * FROM dmw_runs WHERE workspace = ? ORDER BY run_id DESC LIMIT 1", (ws,)).fetchone()
    if not row:
        return None
    return {"run_id": row["run_id"], "created_by": row["created_by"], "created_utc": row["created_utc"], "approved_rules": row["approved_rules"], **json.loads(row["result_json"])}


def results_view(conn, ws: str, run: Dict[str, Any]) -> Dict[str, Any]:
    """Per table: source rows, loaded rows, problems by kind; plus the answer-key check when the demo files are loaded."""
    src_counts = {}
    for name, rows in eng.read_files(contents(conn, ws, ("source",))).items():
        if "::" not in name:
            src_counts[name] = len(rows)
    by_table: Dict[str, Dict[str, int]] = {}
    for e in run["exceptions"]:
        by_table.setdefault(e["table"], {}).setdefault(e["kind"], 0)
        by_table[e["table"]][e["kind"]] += 1
    tables = [{"name": t, "rows": n, "problems": by_table.get(t, {})} for t, n in run["counts"].items()]
    check = None
    if is_demo(conn, ws) and (DEMO_DIR / "expected").exists():
        check = []
        for t, n in run["counts"].items():
            p = DEMO_DIR / "expected" / f"{t}.csv"
            if not p.exists():
                continue
            want = list(csv.DictReader(io.StringIO(p.read_text(encoding="utf-8"))))
            norm = lambda r: tuple(sorted((k, _num(v)) for k, v in r.items()))  # noqa: E731
            got = {norm(r) for r in run["tables"][t]}
            exp = {norm(r) for r in want}
            check.append({"table": t, "expected": len(want), "got": n, "match": got == exp, "different": len(got ^ exp)})
    return {"tables": tables, "source_files": src_counts, "check": check,
            "exceptions": sorted(run["exceptions"], key=lambda e: (e["kind"], e["table"], e["key"]))}


def _num(v: str) -> str:
    try:
        from decimal import Decimal
        return format(Decimal(v).normalize(), "f")  # 50 and 50.00 are the same amount
    except Exception:
        return v


def table_csv(run: Dict[str, Any], table: str) -> bytes:
    rows = run["tables"].get(table)
    if rows is None:
        raise KeyError(table)
    buf = io.StringIO()
    w = csv.writer(buf)
    cols = list(rows[0].keys()) if rows else []
    w.writerow(cols)
    for r in rows:
        w.writerow([_safe(r[c]) for c in cols])
    return buf.getvalue().encode("utf-8")


def exceptions_csv(run: Dict[str, Any]) -> bytes:
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["KIND", "TABLE", "FIELD", "KEY", "SOURCE_FILE", "SOURCE_ROW", "REASON", "RULE"])
    for e in run["exceptions"]:
        w.writerow([e["kind"], e["table"], e["field"], _safe(e["key"]), e["file"], e["row"], _safe(e["reason"]), e["rule_id"]])
    return buf.getvalue().encode("utf-8")


def vendor_request_csv(run: Dict[str, Any], index: int = 0) -> bytes:
    req = run["vendor_requests"][index]
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(req["columns"])
    for r in req["rows"]:
        w.writerow([_safe(c) for c in r])
    return buf.getvalue().encode("utf-8")


def _safe(v: Any) -> str:
    """Keep a spreadsheet from running a value as a formula when someone opens the download."""
    s = "" if v is None else str(v)
    return "'" + s if s[:1] in ("=", "+", "@") or (s[:1] == "-" and not re.fullmatch(r"-?\d+(\.\d+)?", s)) else s


# ------------------------------------------------------------------------------------------------------ target load
def load_target(conn, ws: str, actor: str) -> Dict[str, Any]:
    """Load the latest run into the demo target database, then read it back and check it. The result is kept as a log."""
    ensure_tables(conn)
    run = latest_run(conn, ws)
    if not run:
        raise ValueError("Run the migration first.")
    if run["waiting_on_vendor"]:
        raise ValueError("The vendor's file is still missing, so rep IDs are blank. Add it and run again before loading.")
    schema = target_schema(conn, ws)
    approved = [p for p in rp.list_proposals(conn, ws) if p["status"] == "APPROVED"]
    loaded = demo_target.load(run, schema)
    check = demo_target.verify(run, schema, approved)
    detail = {**loaded, **check}
    load_id = int(conn.execute("SELECT COALESCE(MAX(load_id), 0) + 1 AS n FROM dmw_loads WHERE workspace = ?", (ws,)).fetchone()["n"])
    conn.execute("INSERT INTO dmw_loads (load_id, workspace, run_id, loaded_by, loaded_utc, ok, detail_json) VALUES (?, ?, ?, ?, ?, ?, ?)",
                 (load_id, ws, run["run_id"], actor, _now(), 1 if check["ok"] else 0, json.dumps(detail)))
    return {"load_id": load_id, "run_id": run["run_id"], "ok": check["ok"], "tables": len(loaded["loaded"])}


def latest_load(conn, ws: str) -> Optional[Dict[str, Any]]:
    ensure_tables(conn)
    row = conn.execute("SELECT * FROM dmw_loads WHERE workspace = ? ORDER BY load_id DESC LIMIT 1", (ws,)).fetchone()
    if not row:
        return None
    return {"load_id": row["load_id"], "run_id": row["run_id"], "loaded_by": row["loaded_by"], "loaded_utc": row["loaded_utc"], "ok": bool(row["ok"]), **json.loads(row["detail_json"])}
