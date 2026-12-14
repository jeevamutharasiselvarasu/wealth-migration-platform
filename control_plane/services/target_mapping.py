"""Canonical-to-target mapping (forward direction only; P0 entities).

Proposals are generated deterministically from the confirmed, inferred target model's canonical hints, then a human
approves or rejects each one. Approved mappings may use an approved governed transformation rule.
Preview is read-only and returns counts and findings, never record values. Nothing is loaded
into any target system.
"""
import sqlite3
import uuid
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple

from control_plane.services import transformation_rules

_DDL = """
CREATE TABLE IF NOT EXISTS target_mappings (
    target_mapping_id TEXT PRIMARY KEY,
    migration_id TEXT NOT NULL,
    entity_name TEXT NOT NULL,
    target_field TEXT NOT NULL,
    canonical_field TEXT,
    transformation_expression TEXT NOT NULL DEFAULT 'DIRECT_COPY',
    status TEXT NOT NULL DEFAULT 'PROPOSED',
    reviewer TEXT,
    review_comments TEXT,
    reviewed_utc TEXT,
    spec_version TEXT NOT NULL,
    created_utc TEXT NOT NULL,
    UNIQUE (migration_id, entity_name, target_field)
)
"""

_HISTORY_DDL = """
CREATE TABLE IF NOT EXISTS target_mapping_history (
    history_id TEXT PRIMARY KEY,
    target_mapping_id TEXT NOT NULL,
    prior_status TEXT NOT NULL,
    prior_expression TEXT,
    prior_reviewer TEXT,
    prior_comments TEXT,
    prior_reviewed_utc TEXT,
    revised_by TEXT NOT NULL,
    revision_reason TEXT NOT NULL,
    revised_utc TEXT NOT NULL
)
"""


def ensure_table(conn: sqlite3.Connection) -> None:
    conn.execute(_DDL)
    conn.execute(_HISTORY_DDL)


def _source(field: Dict[str, Any]) -> Optional[str]:
    """Canonical field a target field draws from: the inferred match, else the name a change request would add."""
    return field.get("canonical_hint") or field.get("suggested_canonical_field")


def gap_report(spec: Dict[str, Any], canonical_fields: Dict[str, List[str]]) -> Dict[str, Any]:
    """Compare the target with the canonical model (deterministic; no record data).

    missing: target fields whose canonical source does not exist yet (candidates for a canonical change
    request). unused: canonical fields no target field draws from. code_lists: fields where the target
    enforces its own code list, which a governed value-map rule must translate.
    """
    missing, unused, code_lists = [], [], []
    for entity, body in spec["entities"].items():
        known = list(canonical_fields.get(entity, []))
        hints = {_source(f) for f in body["fields"] if _source(f)}
        for f in body["fields"]:
            if _source(f) not in known:
                missing.append({"entity": entity, "target_field": f["name"], "required": f["required"], "type": f["type"],
                                "suggested_canonical_field": _source(f)})
            if f.get("code_list"):
                code_lists.append({"entity": entity, "target_field": f["name"], "canonical_field": _source(f), "codes": f["codes"]})
        unused.extend({"entity": entity, "canonical_field": c} for c in known if c not in hints)
    return {"missing": missing, "unused": unused, "code_lists": code_lists}


def coverage(spec: Optional[Dict[str, Any]], mappings: List[Dict[str, Any]]) -> Dict[str, Dict[str, Any]]:
    """Per-entity target coverage split by how each field is populated. Only APPROVED mappings count.

    direct: approved DIRECT_COPY. transformed: approved with a governed rule. effective = direct + transformed.
    pending: still PROPOSED (never counted). unmapped: no approved mapping. Required fields are counted separately.
    """
    out: Dict[str, Dict[str, Any]] = {}
    for entity, body in (spec or {"entities": {}})["entities"].items():
        by_field = {m["target_field"]: m for m in mappings if m["entity_name"] == entity}
        row = {"total": 0, "direct": 0, "transformed": 0, "pending": 0, "unmapped": 0, "required_total": 0, "required_effective": 0}
        for f in body["fields"]:
            m = by_field.get(f["name"])
            state = "unmapped"
            if m and m["status"] == "APPROVED":
                state = "direct" if m["transformation_expression"] == "DIRECT_COPY" else "transformed"
            elif m and m["status"] == "PROPOSED":
                state = "pending"
            row["total"] += 1
            row[state] += 1
            if f.get("required"):
                row["required_total"] += 1
                row["required_effective"] += state in ("direct", "transformed")
        row["effective"] = row["direct"] + row["transformed"]
        row["effective_pct"] = round(100 * row["effective"] / row["total"]) if row["total"] else 0
        out[entity] = row
    return out


def propose(conn: sqlite3.Connection, migration_id: str, canonical_fields: Dict[str, List[str]],
            spec: Dict[str, Any]) -> int:
    """Create PROPOSED rows for target fields not yet proposed. Idempotent. Returns rows created."""
    ensure_table(conn)
    now = datetime.now(timezone.utc).isoformat()
    created = 0
    version = str(spec["spec_version"])
    for entity, body in spec["entities"].items():
        # A mapping made against an earlier target model carries forward when its target field is still in the confirmed model. It goes back to
        # PROPOSED: the approval was given against the earlier model, so a person approves it again. The earlier state is kept in the history.
        for field in body["fields"]:
            for old in conn.execute("SELECT * FROM target_mappings WHERE migration_id = ? AND entity_name = ? AND target_field = ? AND spec_version <> ?",
                                    (migration_id, entity, field["name"], version)).fetchall():
                conn.execute("INSERT INTO target_mapping_history (history_id, target_mapping_id, prior_status, prior_expression, prior_reviewer, prior_comments, "
                             "prior_reviewed_utc, revised_by, revision_reason, revised_utc) VALUES (?, ?, ?, ?, ?, ?, ?, 'Data Migration', ?, ?)",
                             ("THIST-" + uuid.uuid4().hex[:12].upper(), old["target_mapping_id"], old["status"], old["transformation_expression"], old["reviewer"],
                              old["review_comments"], old["reviewed_utc"], f"Carried forward from target model {old['spec_version']} to {version}; approve it again", now))
                conn.execute("UPDATE target_mappings SET spec_version = ?, status = 'PROPOSED', reviewer = NULL, review_comments = NULL, reviewed_utc = NULL "
                             "WHERE target_mapping_id = ?", (version, old["target_mapping_id"]))
        known = set(canonical_fields.get(entity, []))
        for field in body["fields"]:
            hint = _source(field)
            canonical = hint if hint in known else None  # never guess when the canonical field does not exist
            cur = conn.execute(
                "INSERT INTO target_mappings (target_mapping_id, migration_id, entity_name, target_field, canonical_field, "
                "transformation_expression, status, spec_version, created_utc) VALUES (?, ?, ?, ?, ?, 'DIRECT_COPY', 'PROPOSED', ?, ?) ON CONFLICT DO NOTHING",
                ("TGT-" + uuid.uuid4().hex[:12].upper(), migration_id, entity, field["name"], canonical, str(spec["spec_version"]), now))
            created += cur.rowcount
            if canonical and not cur.rowcount:
                conn.execute("UPDATE target_mappings SET canonical_field = ? WHERE migration_id = ? AND entity_name = ? "
                             "AND target_field = ? AND canonical_field IS NULL AND status = 'PROPOSED' AND spec_version = ?",
                             (canonical, migration_id, entity, field["name"], str(spec["spec_version"])))
    return created


def list_mappings(conn: sqlite3.Connection, migration_id: str, spec: Optional[Dict[str, Any]]) -> List[Dict[str, Any]]:
    ensure_table(conn)
    if not spec:
        return []
    # Rows from an earlier target specification version stay in the table for audit but are not current mappings.
    rows = conn.execute("SELECT * FROM target_mappings WHERE migration_id = ? AND spec_version = ? ORDER BY entity_name, target_field",
                        (migration_id, str(spec["spec_version"]))).fetchall()
    # A mapping of an entity the confirmed target model no longer has (a canonical entity was replaced) is history, not a current mapping.
    out = [dict(r) for r in rows if r["entity_name"] in (spec.get("entities") or {})]
    latest = {}
    for h in conn.execute("SELECT * FROM target_mapping_history ORDER BY revised_utc").fetchall():
        entry = latest.setdefault(h["target_mapping_id"], {"count": 0})
        entry.update({"count": entry["count"] + 1, "by": h["revised_by"], "reason": h["revision_reason"],
                      "was": h["prior_status"], "was_expression": h["prior_expression"], "utc": h["revised_utc"]})
    for row in out:
        row["revision"] = latest.get(row["target_mapping_id"])
    return out


def revise(conn: sqlite3.Connection, target_mapping_id: str, reviewer: str, reason: str) -> Dict[str, Any]:
    """Reopen an approved or rejected mapping for a new decision (for example to apply a rule approved later).
    The earlier decision is kept in the history table; the mapping goes back to PROPOSED and needs review again."""
    ensure_table(conn)
    row = conn.execute("SELECT * FROM target_mappings WHERE target_mapping_id = ?", (target_mapping_id,)).fetchone()
    if row is None:
        raise LookupError("Target mapping not found.")
    if row["status"] not in ("APPROVED", "REJECTED"):
        raise ValueError(f"Only an approved or rejected mapping can be reopened; this one is {row['status']}.")
    if not str(reason or "").strip():
        raise ValueError("A reason is required to reopen a decided mapping.")
    now = datetime.now(timezone.utc).isoformat()
    conn.execute(
        "INSERT INTO target_mapping_history (history_id, target_mapping_id, prior_status, prior_expression, prior_reviewer, "
        "prior_comments, prior_reviewed_utc, revised_by, revision_reason, revised_utc) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        ("THI-" + uuid.uuid4().hex[:12].upper(), target_mapping_id, row["status"], row["transformation_expression"], row["reviewer"],
         row["review_comments"], row["reviewed_utc"], reviewer, reason.strip(), now))
    conn.execute(
        "UPDATE target_mappings SET status = 'PROPOSED', transformation_expression = 'DIRECT_COPY', reviewer = NULL, "
        "review_comments = NULL, reviewed_utc = NULL "
        "WHERE target_mapping_id = ? AND status IN ('APPROVED', 'REJECTED')", (target_mapping_id,))
    return dict(conn.execute("SELECT * FROM target_mappings WHERE target_mapping_id = ?", (target_mapping_id,)).fetchone())


def review(conn: sqlite3.Connection, target_mapping_id: str, decision: str, reviewer: str,
           comments: str, rule_override: str = "", canonical_override: str = "",
           known_fields: Optional[List[str]] = None) -> Dict[str, Any]:
    from agents.discovery.schema_mapper_agent import SchemaMapperAgent
    ensure_table(conn)
    row = conn.execute("SELECT * FROM target_mappings WHERE target_mapping_id = ?", (target_mapping_id,)).fetchone()
    if row is None:
        raise LookupError("Target mapping not found.")
    if row["status"] != "PROPOSED":
        raise ValueError(f"Target mapping is already {row['status']}.")
    decision = decision.strip().upper()
    if decision not in {"APPROVED", "REJECTED"}:
        raise ValueError("Decision must be APPROVED or REJECTED.")
    if decision == "REJECTED" and not comments.strip():
        raise ValueError("A rejection reason is required.")
    expression = row["transformation_expression"]
    canonical = row["canonical_field"]
    comments = comments.strip()
    if decision == "APPROVED":
        new_canonical = (canonical_override or "").strip()
        if new_canonical and new_canonical != canonical:
            if known_fields is not None and new_canonical not in known_fields:
                raise ValueError(f"'{new_canonical}' is not a canonical {row['entity_name']} field.")
            comments = f"Canonical source changed from {canonical or 'none'} to {new_canonical}. {comments}".strip()
            canonical = new_canonical
        if not canonical:
            raise ValueError("No canonical source field is proposed for this target field; choose one to approve it.")
        override = rule_override.strip().upper()
        if override:
            from control_plane.services import transformation_rules
            exact = (transformation_rules.approved_rule_for_expression(override) is not None
                     if transformation_rules.parse_expression(override)
                     else override in SchemaMapperAgent.SUPPORTED_APPROVED_TRANSFORMS)
            if not exact:
                raise ValueError(f"'{override}' is not a registered transformation. Pick one from the list, or author and approve it "
                                 "first on the Transformation Rules page; typed text is never executed.")
            expression = override
    conn.execute(
        "UPDATE target_mappings SET status = ?, reviewer = ?, review_comments = ?, reviewed_utc = ?, transformation_expression = ?, "
        "canonical_field = ? WHERE target_mapping_id = ? AND status = 'PROPOSED'",
        (decision, reviewer, comments, datetime.now(timezone.utc).isoformat(), expression, canonical, target_mapping_id))
    return dict(conn.execute("SELECT * FROM target_mappings WHERE target_mapping_id = ?", (target_mapping_id,)).fetchone())


def _blank(value: Any) -> bool:
    return value is None or str(value).strip() == ""


def merge_by_key(rows_by_file: List[List[Dict[str, Any]]], key_field: Optional[str]) -> Dict[str, Any]:
    """Join an entity's files on its canonical key: one row per key, first non-blank value wins.

    Rows without the key (or from files that do not carry it) stay separate and are counted, so
    a field living in a different file is not reported as blank for the wrong rows. Conflicting
    non-blank values for the same key are counted, never silently overwritten.
    """
    merged: Dict[str, Dict[str, Any]] = {}
    unkeyed: List[Dict[str, Any]] = []
    conflicts = 0
    for rows in rows_by_file:
        for row in rows:
            key = None if not key_field or _blank(row.get(key_field)) else str(row[key_field]).strip()
            if key is None:
                unkeyed.append(dict(row))
                continue
            target = merged.setdefault(key, {})
            for field, value in row.items():
                if _blank(value):
                    target.setdefault(field, value)
                elif _blank(target.get(field)):
                    target[field] = value
                elif str(target[field]) != str(value):
                    conflicts += 1
    return {"rows": list(merged.values()) + unkeyed, "keyed_rows": len(merged), "unkeyed_rows": len(unkeyed), "conflicts": conflicts}


def preview(spec: Dict[str, Any], approved: List[Dict[str, Any]], canonical_rows: Dict[str, List[Dict[str, Any]]],
            join_info: Optional[Dict[str, Dict[str, int]]] = None) -> Dict[str, Any]:
    """Read-only dry run over canonical rows. Returns coverage, blank counts and rule warnings; no values."""
    from agents.discovery.schema_mapper_agent import SchemaMapperAgent
    out: Dict[str, Any] = {}
    for entity, body in spec["entities"].items():
        rows = canonical_rows.get(entity, [])
        by_target = {m["target_field"]: m for m in approved if m["entity_name"] == entity and m["status"] == "APPROVED"}
        rule_cache: Dict[str, Any] = {}
        warnings: Dict[str, int] = {}
        fields = []
        for field in body["fields"]:
            m = by_target.get(field["name"])
            blanks = 0
            if m:
                expr = m["transformation_expression"]
                rule = rule_cache.get(expr) or transformation_rules.approved_rule_for_expression(expr)
                rule_cache[expr] = rule
                for row in rows:
                    value = row.get(m["canonical_field"])
                    if rule:
                        value, warning = transformation_rules.apply_rule(rule["rule_type"], rule["params"], value, row)
                        if warning:
                            note = f"{m['target_field']} ({expr}): {warning}"
                            warnings[note] = warnings.get(note, 0) + 1
                    elif SchemaMapperAgent.supports_transformation(expr):
                        value = SchemaMapperAgent._apply_approved_transformation(value, expr)
                    if value is None or str(value).strip() == "":
                        blanks += 1
            fields.append({"target_field": field["name"], "required": bool(field.get("required")), "type": field.get("type"),
                           "canonical_field": m["canonical_field"] if m else None, "approved": bool(m),
                           "rule": m["transformation_expression"] if m else None, "blank_values": blanks if m else None})
        out[entity] = {
            "target_table": body.get("target_table"), "row_count": len(rows), "fields": fields,
            "join": (join_info or {}).get(entity),
            "uncovered_required": [f["target_field"] for f in fields if f["required"] and not f["approved"]],
            "blank_required": [f["target_field"] for f in fields if f["required"] and f["approved"] and f["blank_values"]],
            "warnings": [f"{note} ({n} value{'s' if n != 1 else ''})" for note, n in sorted(warnings.items())][:10],
        }
    return out


def apply_hints(conn: sqlite3.Connection, migration_id: str, spec: Dict[str, Any], hints: List[Dict[str, Any]], resolve, rule_expression,
                actor: str, known: Optional[Dict[str, List[str]]] = None) -> Dict[str, Any]:
    """Make target mappings follow the business-rules statements ('Target Fund Name comes from Account CustodianName').
    `resolve(entity, source_field)` gives the canonical field the migration's approved source mapping puts that source field in;
    `rule_expression(statement)` gives the approved 'RULE:id@n' expression for a quoted rule statement, or None.
    A PROPOSED row is updated; an APPROVED or REJECTED row that disagrees is reopened first (history kept). Nothing is approved here:
    a person approves every row. Returns counts and the hints that could not be applied, with the reason."""
    ensure_table(conn)
    rows = {(m["entity_name"], m["target_field"]): m for m in list_mappings(conn, migration_id, spec)}
    by_field: Dict[str, List[Tuple[str, str]]] = {}
    for entity, field in rows:
        by_field.setdefault(field.split(".")[-1], []).append((entity, field))
    applied = reopened = 0
    skipped: List[Dict[str, str]] = []
    for h in hints:
        wanted = h["target_field"]
        keys = [k for fld, ks in by_field.items() if fld == wanted or fld.endswith("_" + wanted) or wanted.endswith("_" + fld) for k in ks]
        keys = [k for k in keys if k[1] == wanted] or keys
        if len(keys) != 1:
            skipped.append({"statement": h["statement"], "reason": "no target field of that name" if not keys else "the target field name is ambiguous"})
            continue
        canonical = resolve(h["entity"], h["source_field"])
        if not canonical:
            skipped.append({"statement": h["statement"], "reason": f"{h['entity']} {h['source_field']} has no approved source mapping yet"})
            continue
        expr = "DIRECT_COPY"
        if h.get("rule_statement"):
            expr = rule_expression(h["rule_statement"])
            if not expr:
                skipped.append({"statement": h["statement"], "reason": "the rule it names is not an approved rule yet"})
                continue
        m = rows[keys[0]]
        if known is not None and canonical not in known.get(m["entity_name"], []):
            skipped.append({"statement": h["statement"], "reason": f"{canonical} is not a canonical field of {m['entity_name']}"})
            continue
        if m["canonical_field"] == canonical and m["transformation_expression"] == expr and m["status"] == "APPROVED":
            continue
        if m["status"] in ("APPROVED", "REJECTED"):
            revise(conn, m["target_mapping_id"], actor, "Business rules say: " + h["statement"])
            reopened += 1
        conn.execute("UPDATE target_mappings SET canonical_field = ?, transformation_expression = ? WHERE target_mapping_id = ? AND status = 'PROPOSED'",
                     (canonical, expr, m["target_mapping_id"]))
        applied += 1
    return {"applied": applied, "reopened": reopened, "skipped": skipped}
