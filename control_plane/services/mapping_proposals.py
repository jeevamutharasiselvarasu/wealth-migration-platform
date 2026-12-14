"""Propose one-to-one column mappings for target fields that the business notes never mention.

Notes say what is unusual (dates, codes, joins, vendor lookups); they rarely say that MODEL_CD is the model ID. This reads column and
field NAMES only (never values), scores how alike they are, and proposes a plain copy with its confidence. Anything it is not sure of
is left for a person: it never guesses below the threshold and never maps one column onto a field that already has a rule.
"""
from __future__ import annotations

import re
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

from control_plane.services import rule_proposals as rp

# Short forms found in column names, each with what they usually stand for. A short form may stand for several things.
ABBREV: Dict[str, Set[str]] = {
    "acct": {"account"}, "adv": {"advisor"}, "hh": {"household"}, "cust": {"custodian"}, "txn": {"transaction"}, "trans": {"transaction"},
    "dt": {"date"}, "cd": {"code", "id"}, "no": {"id", "number"}, "num": {"number", "id"}, "nm": {"name"}, "fname": {"first", "name"}, "lname": {"last", "name"},
    "st": {"state"}, "qty": {"quantity"}, "shares": {"quantity"}, "units": {"quantity"}, "ticker": {"symbol"}, "sym": {"symbol"}, "amt": {"amount"},
    "desc": {"name"}, "description": {"name"}, "strat": {"strategy"}, "lvl": {"level"}, "pct": {"percent"}, "ref": {"id"}, "flg": {"flag"},
    "addr": {"address"}, "tel": {"phone"}, "mgr": {"manager"}, "emp": {"employee"}, "reg": {"registration"}, "stat": {"status"},
}
MULTI = {"fname", "lname"}  # one short form that stands for two words at once
STOP = {"the", "of", "and"}
THRESHOLD = 0.6


def tokens(name: str) -> List[str]:
    s = re.sub(r"\.[A-Za-z0-9]+$", "", str(name))
    s = re.sub(r"([a-z])([A-Z])", r"\1_\2", s)
    return [t for t in re.split(r"[^A-Za-z]+", s.lower()) if t and t not in STOP]


def _alts(tok: str) -> Set[str]:
    return {tok} | ABBREV.get(tok, set()) | ({tok[:-1]} if tok.endswith("s") and len(tok) > 3 else set())


def score(column: str, field: str) -> float:
    """0..1: how many words of the field the column's words can account for, penalising extra words in the column."""
    ct, ft = tokens(column), tokens(field)
    if not ct or not ft:
        return 0.0
    col_alts = [_alts(t) for t in ct]
    used: Set[int] = set()
    hit = 0
    for f in ft:
        fa = _alts(f)
        for i, ca in enumerate(col_alts):
            if (i not in used or ct[i] in MULTI) and (fa & ca):
                used.add(i)
                hit += 1
                break
    if hit == 0:
        return 0.0
    return round(hit / max(len(ft), len(ct), hit) * 0.5 + hit / len(ft) * 0.5, 3)


def file_affinity(file: str, table: str) -> float:
    ft = [t for t in tokens(Path(file).name) if not t.isdigit()]
    tt = [t for t in tokens(table) if t != "target"]
    if not ft or not tt:
        return 0.0
    fa = [_alts(t) for t in ft]
    return round(sum(1 for t in tt if any(_alts(t) & a for a in fa)) / len(tt), 3)


def propose(catalog: Dict[str, List[str]], target: Dict[str, List[str]], rules: List[Dict[str, Any]]) -> Dict[str, Any]:
    """Mapping proposals as rules (one COPY step, no evidence, origin 'mapping') plus the target fields still unmapped.

    A file belongs to a table when the inferred rules already read it for that table; only when none does, when its name resembles the table's.
    """
    ruled: Dict[str, Set[str]] = {}
    files_by_table: Dict[str, Set[str]] = {}
    for r in rules:
        ruled.setdefault(r["target_table"], set()).add(r["target_field"])
        for s in r.get("sources", []):
            if r["steps"][0]["kind"] not in ("CROSSWALK", "JOIN_LOOKUP", "PICK_FLAGGED", "ENTITY_LOOKUP"):
                files_by_table.setdefault(r["target_table"], set()).add(Path(s["file"]).name)
    plain = {name: cols for name, cols in catalog.items() if "::" not in name}
    out: List[Dict[str, Any]] = []
    unmapped: List[Dict[str, Any]] = []
    for table, fields in target.items():
        # the files the rules already read are the table's row sources; names are only a fallback when no rule reads a file for this table
        candidates = set(files_by_table.get(table, set())) or {f for f in plain if file_affinity(f, table) >= 0.6}
        for fld in fields:
            if fld in ruled.get(table, set()):
                continue
            picks: List[Tuple[str, str, float]] = []
            for f in sorted(candidates):
                best = max(((c, score(c, fld)) for c in plain.get(f, [])), key=lambda x: x[1], default=("", 0.0))
                if best[1] >= THRESHOLD:
                    picks.append((f, best[0], best[1]))
            if not picks:
                unmapped.append({"table": table, "field": fld, "candidates": sorted(candidates)})
                continue
            conf = round(min(p[2] for p in picks), 2)
            sources = [{"file": f, "column": c} for f, c, _ in picks]
            steps = [{"kind": "COPY", "params": {}}]
            out.append({"rule_id": rp.rule_id(table, fld, steps, sources), "target_table": table, "target_field": fld, "sources": sources, "steps": steps,
                        "explanation": "Same meaning by name: " + ", ".join(f"{c} in {f}" for f, c, _ in picks) + " is copied across.",
                        "confidence": conf, "evidence": [], "assumptions": ["Matched by column name only; no sentence in the notes covers this field."],
                        "flags": [], "state": "VERIFIED" if conf >= 0.8 else "NEEDS_REVIEW", "origin": "mapping"})
    return {"mappings": out, "unmapped": unmapped}
