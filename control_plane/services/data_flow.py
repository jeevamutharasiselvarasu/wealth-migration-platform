"""How the data of a migration moves: source file column -> canonical field -> live table column, one entity at a time.

Built from the column lineage the pipeline generator already writes for every approved mapping, rule and code set, so the picture
is exactly what the generated procedures do, not a second description of it. Structure only: file names, column names, rule
expressions and table names. No record values are read or shown (the platform never shows personal data in lineage or previews).
"""
from __future__ import annotations

import html
from typing import Any, Dict, List, Optional, Tuple

DIRECT = "DIRECT_COPY"
# lineage row: (layer, entity, table, column, source_file, source_column, step, expression, mapping_id)
STEP_LABEL = {"MAPPING": "mapping", "DERIVATION": "derived", "CODE_MAP": "code set"}


def _short(text: Any, n: int = 28) -> str:
    s = str(text or "")
    return s if len(s) <= n else s[: n - 1] + "…"


def build_flow(lineage: List[Tuple], manifest: Dict[str, Any], raw_files: List[Dict[str, Any]]) -> Dict[str, Any]:
    """{"layers": [...], "entities": [per-entity flow]} from the generator's lineage rows, manifest and raw file columns."""
    columns_of = {f["file_name"]: list(f["columns"]) for f in raw_files}
    raw_tables = {r["file"]: r["table"] for r in manifest.get("rawFiles", [])}
    canon = manifest.get("canonical") or {}
    live = {t["entity"]: t for t in manifest.get("liveTables", [])}
    waves = manifest.get("waves")
    out: List[Dict[str, Any]] = []
    for entity in manifest.get("loadOrder") or sorted(canon):
        c_rows = [r for r in lineage if r[0] == "canonical" and r[1] == entity]
        m_rows = [r for r in lineage if r[0] == "mirror" and r[1] == entity]
        fields: Dict[str, Dict[str, Any]] = {}
        for _, _, _, col, fn, src, step, expr, _ in c_rows:
            f = fields.setdefault(col, {"field": col, "from": [], "steps": []})
            if step == "MAPPING" and fn:
                f["from"].append({"file": fn, "column": src, "expression": expr})
            else:
                f["steps"].append({"step": step, "expression": expr, "input": src})
        files: Dict[str, Dict[str, Any]] = {}
        for f in fields.values():
            for s in f["from"]:
                files.setdefault(s["file"], {"file": s["file"], "table": raw_tables.get(s["file"], ""), "used": set()})["used"].add(s["column"])
        sources = []
        for fn, info in sorted(files.items()):
            used = [c for c in columns_of.get(fn, []) if c in info["used"]] or sorted(info["used"])
            sources.append({"file": fn, "table": info["table"], "used": used, "unused": [c for c in columns_of.get(fn, []) if c not in info["used"]]})
        mirror_cols = [{"column": col, "field": src, "expression": expr} for _, _, _, col, _, src, _, expr, _ in m_rows]
        lt = live.get(entity) or {}
        filled = {m["column"] for m in mirror_cols}
        wave = (waves.get(entity) if isinstance(waves, dict) else None)
        out.append({"entity": entity, "wave": wave, "sources": sources, "canonical_table": (canon.get(entity) or {}).get("table", ""),
                    "derived": (canon.get(entity) or {}).get("derived"), "fields": list(fields.values()), "mirror": mirror_cols,
                    "mirror_table": lt.get("mirror_table", ""), "live_table": lt.get("live_table", ""),
                    "unfilled_live": [c for c in lt.get("all_columns", []) if c not in filled],
                    "key": (canon.get(entity) or {}).get("key")})
    layers = [
        {"name": "Source files", "detail": f"{len(raw_files)} file(s) in the landing folder", "where": manifest.get("container", "")},
        {"name": "Raw tables", "detail": "loaded as received, plus file name and row number", "where": "Data Migration database · dm_raw"},
        {"name": "Canonical", "detail": "mapped, rules and code sets applied", "where": "Data Migration database · dm_canonical"},
        {"name": "Mirror", "detail": "shaped like the live tables, checked by stage 10", "where": "Data Migration database · dm_mirror"},
        {"name": "Live tables", "detail": "merged after sign-off", "where": f"Target · {manifest.get('liveSchema', '')}"},
    ]
    return {"layers": layers, "entities": out}


ROW_H, NODE_H, COL_W, GAP = 30, 22, 350, 90


def render_svg(flow: Dict[str, Any]) -> str:
    """One entity's flow as an SVG: source columns on the left, canonical fields in the middle, live-table columns on the right."""
    fields = flow["fields"]
    order = {f["field"]: i for i, f in enumerate(fields)}
    srcs: List[Tuple[str, str]] = []
    for f in fields:
        for s in f["from"]:
            key = (s["file"], s["column"])
            if key not in srcs:
                srcs.append(key)
    srcs.sort(key=lambda k: min((order[f["field"]] for f in fields for s in f["from"] if (s["file"], s["column"]) == k), default=0))
    mirror = sorted(flow["mirror"], key=lambda m: order.get(m["field"], 10**6))
    rows = max(len(srcs), len(fields), len(mirror), 1)
    h = rows * ROW_H + 52
    x_a, x_b, x_c = 8, 8 + COL_W + GAP, 8 + 2 * (COL_W + GAP)
    w = x_c + COL_W + 8
    parts = [f'<svg class="dfv" viewBox="0 0 {w} {h}" role="img" aria-label="Data flow for {html.escape(flow["entity"])}" xmlns="http://www.w3.org/2000/svg">']
    for x, label in ((x_a, "Source column · file"), (x_b, "Canonical field"), (x_c, f"Live table {flow['live_table']}" if flow["live_table"] else "Live table column")):
        parts.append(f'<text class="dfh" x="{x}" y="14">{html.escape(_short(label, 40))}</text>')

    def y(i: int) -> float:
        return 28 + i * ROW_H

    def edge(x1: float, y1: float, x2: float, y2: float, cls: str, tip: str) -> str:
        mx = (x1 + x2) / 2
        return (f'<path class="dfe {cls}" d="M{x1:.1f},{y1 + NODE_H / 2:.1f} C{mx:.1f},{y1 + NODE_H / 2:.1f} {mx:.1f},{y2 + NODE_H / 2:.1f} {x2:.1f},{y2 + NODE_H / 2:.1f}">'
                f'<title>{html.escape(tip)}</title></path>')
    e_parts: List[str] = []
    src_index = {k: i for i, k in enumerate(srcs)}
    for f in fields:
        for s in f["from"]:
            expr = str(s["expression"] or DIRECT)
            cls = "dfd" if expr.upper() == DIRECT else "dfr"
            e_parts.append(edge(x_a + COL_W, y(src_index[(s["file"], s["column"])]), x_b, y(order[f["field"]]), cls,
                                f'{s["file"]}.{s["column"]} → {f["field"]}' + ("" if cls == "dfd" else f" · rule {expr}")))
    for i, m in enumerate(mirror):
        if m["field"] in order:
            expr = str(m["expression"] or DIRECT)
            cls = "dfd" if expr.upper() == DIRECT else "dfr"
            e_parts.append(edge(x_b + COL_W, y(order[m["field"]]), x_c, y(i), cls, f'{m["field"]} → {m["column"]}' + ("" if cls == "dfd" else f" · rule {expr}")))
    parts += e_parts

    def node(x: float, yy: float, text: str, tip: str, cls: str = "", side: str = "") -> str:
        # side = the source file, right-aligned inside the box (muted), so every source column shows the file it is read from
        limit = 18 if side else 36
        right = (f'<text class="dff" x="{x + COL_W - 8}" y="{yy + 15}" text-anchor="end">{html.escape(_short(side, 34))}</text>' if side else "")
        return (f'<g class="dfn {cls}"><rect x="{x}" y="{yy}" width="{COL_W}" height="{NODE_H}" rx="5"/>'
                f'<text x="{x + 8}" y="{yy + 15}">{html.escape(_short(text, limit))}</text>{right}<title>{html.escape(tip)}</title></g>')
    for i, (fn, col) in enumerate(srcs):
        parts.append(node(x_a, y(i), f"{col}", f"{fn} · {col}", "dfs", side=fn))
    for i, f in enumerate(fields):
        tags = sorted({STEP_LABEL.get(s["step"], s["step"].lower()) for s in f["steps"]})
        label = f["field"] + (f"  · {', '.join(tags)}" if tags else "")
        tip = f["field"] + "".join(f" · {s['step']} {s['expression']}" for s in f["steps"])
        parts.append(node(x_b, y(i), label, tip, "dfx" if tags else ""))
    for i, m in enumerate(mirror):
        parts.append(node(x_c, y(i), m["column"], f'{flow["live_table"]}.{m["column"]}', "dfl"))
    parts.append("</svg>")
    return "".join(parts)


def entity_summary(flow: Dict[str, Any]) -> Dict[str, int]:
    return {"source_columns": sum(len(s["used"]) for s in flow["sources"]), "unused_columns": sum(len(s["unused"]) for s in flow["sources"]),
            "canonical_fields": len(flow["fields"]), "live_columns": len(flow["mirror"]), "unfilled_live": len(flow["unfilled_live"]),
            "rules": sum(1 for f in flow["fields"] for s in f["from"] if str(s["expression"] or DIRECT).upper() != DIRECT)
                     + sum(len(f["steps"]) for f in flow["fields"])}


def pick(flow: Dict[str, Any], entity: Optional[str]) -> Optional[Dict[str, Any]]:
    ents = flow["entities"]
    return next((e for e in ents if e["entity"] == entity), ents[0] if ents else None)
