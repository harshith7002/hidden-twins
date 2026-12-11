"""Render an investor's hidden-twin graph as a standalone HTML page.

    python -m hidden_twins.viz Aarav            # -> docs/graph-Aarav.html

The page shows Investor -> Fund -> Stock, keeping only the stocks that two or more of
the investor's funds hold (the hidden overlap), plus the OVERLAPS edges between the funds.
It uses Relate's own `relate.viz` helper on top of neo4j-viz.
"""

from __future__ import annotations

import sys
from pathlib import Path

from relate.viz import to_visualization_graph

from . import queries as Q

ROOT = Path(__file__).resolve().parent.parent

GRAPH = """
MATCH (i:Investor {name: $name})-[x:INVESTS]->(f:Fund)-[h:HOLDS]->(s:Stock)
WITH i, s, collect({f: f, x: x, h: h}) AS paths
WHERE size(paths) >= $min_funds
UNWIND paths AS p
RETURN i, p.x AS invests, p.f AS fund, p.h AS holds, s
"""

FUND_LINKS = """
MATCH (i:Investor {name: $name})-[:INVESTS]->(a:Fund)-[o:OVERLAPS]->(b:Fund)<-[:INVESTS]-(i)
RETURN a, o, b
"""


def render(name: str, min_funds: int = 3, out: Path | None = None) -> Path:
    conn = Q.connect()
    rows = conn.execute(GRAPH, {"name": name, "min_funds": min_funds}).fetchall()
    rows += conn.execute(FUND_LINKS, {"name": name}).fetchall()
    conn.close()
    if not rows:
        raise SystemExit(f"No graph for investor '{name}'")
    vg = to_visualization_graph(rows, node_caption={"Investor": "name", "Fund": "name", "Stock": "name"})
    for node in vg.nodes:
        labels = node.properties.get("labels", [])
        node.size = 40 if "Investor" in labels else 28 if "Fund" in labels else 14
    for rel in vg.relationships:
        props = rel.properties
        if props.get("type") == "OVERLAPS":
            rel.caption = f"overlap {props.get('pct')}%"
        elif props.get("type") == "HOLDS":
            rel.caption = f"{props.get('pct'):.1f}%"
    html = vg.render(height="85vh").data
    title = (f"<div style='font:14px system-ui;padding:8px 12px'><b>Hidden Twins: {name}</b>. "
             f"Stocks held by {min_funds}+ of {name}'s funds, and the overlap between those funds. "
             f"Source: official fund-house portfolio disclosures, 30 Nov 2026.</div>")
    out = out or ROOT / "docs" / f"graph-{name}.html"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text("<!DOCTYPE html><html><head><meta charset='utf-8'><title>Hidden Twins: "
                   f"{name}</title></head><body style='margin:0'>{title}{html}</body></html>", encoding="utf-8")
    return out


if __name__ == "__main__":
    who = sys.argv[1] if len(sys.argv) > 1 else "Aarav"
    k = int(sys.argv[2]) if len(sys.argv) > 2 else 3
    print(render(who, k))
