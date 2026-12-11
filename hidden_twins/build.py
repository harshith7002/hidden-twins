"""Build the Hidden Twins graph into a single-file Relate store.

    python -m hidden_twins.build            # -> data/hidden_twins.rl

Graph model
    (:AMC)-[:MANAGES]->(:Fund)-[:HOLDS {pct}]->(:Stock)-[:IN_SECTOR]->(:Sector)
    (:Fund)-[:OVERLAPS {pct, common}]->(:Fund)       computed by Relate at build time
    (:Investor)-[:INVESTS {amount}]->(:Fund)         example portfolios (data/portfolios.json)
"""

from __future__ import annotations

import json
import re
import sys
import time
from collections import Counter, defaultdict
from pathlib import Path

import relate

from .parse import parse_dir

ROOT = Path(__file__).resolve().parent.parent
RAW = ROOT / "data" / "raw" / "2026-11"
STORE = ROOT / "data" / "hidden_twins.rl"
PORTFOLIOS = ROOT / "data" / "portfolios.json"
AS_OF = "2026-11-30"
MIN_EQUITY_PCT = 65.0  # equity-oriented schemes only
MIN_OVERLAP_PCT = 20.0  # store OVERLAPS edges at or above this


def category(name: str) -> str:
    n = name.lower()
    rules = [
        (r"\betf\b|bees", "ETF"),
        (r"index|nifty|sensex|bse ", "Index Fund"),
        (r"elss|tax saver|long term equity", "ELSS"),
        (r"small ?cap", "Small Cap"),
        (r"large (&|and) mid|large ?& ?mid|large mid", "Large & Mid Cap"),
        (r"mid ?cap", "Mid Cap"),
        (r"large ?cap|bluechip", "Large Cap"),
        (r"flexi", "Flexi Cap"),
        (r"multi ?cap", "Multi Cap"),
        (r"focused", "Focused"),
        (r"value|contra|dividend yield", "Value / Contra"),
        (r"hybrid|balanced|equity savings|arbitrage|asset allocation|retirement|children", "Hybrid / Solution"),
        (r"bank|financ|pharma|health|tech|consum|infra|power|psu|commodit|energy|esg|innovation|"
         r"manufactur|business cycle|quant|special|opportunit|momentum|quality|low vol|psu|auto", "Thematic / Factor"),
    ]
    for pat, cat in rules:
        if re.search(pat, n):
            return cat
    return "Other Equity"


def canonical_stock_name(names: list[str]) -> str:
    def norm(s: str) -> str:
        s = re.sub(r"\bLtd\.?$", "Limited", s.strip())
        s = re.sub(r"\bLtd\.?\b", "Limited", s)
        return s.strip(" .")
    return Counter(norm(n) for n in names).most_common(1)[0][0]


def build(store: Path = STORE) -> dict:
    t0 = time.time()
    # Arbitrage / equity-savings funds hold hedged equity (net exposure ~0), so they are left out.
    schemes = [s for s in parse_dir(RAW, AS_OF)
               if s.equity_pct >= MIN_EQUITY_PCT and not re.search(r"arbitrage|equity savings", s.name, re.I)]
    # A few fund houses publish the same scheme twice (e.g. two sheets); keep the first.
    seen, unique = set(), []
    for s in schemes:
        if s.name not in seen:
            seen.add(s.name)
            unique.append(s)
    schemes = unique

    names, industries = defaultdict(list), defaultdict(list)
    for s in schemes:
        for h in s.holdings:
            names[h.isin].append(h.name)
            industries[h.isin].append(h.industry)

    stocks = [{"isin": i, "name": canonical_stock_name(n),
               "sector": Counter(industries[i]).most_common(1)[0][0]} for i, n in names.items()]
    funds = [{"name": s.name, "amc": s.amc, "category": category(s.name), "as_of": s.as_of,
              "equity_pct": s.equity_pct, "n_holdings": len(s.holdings),
              "source": f"{s.source_file}#{s.sheet}"} for s in schemes]
    holds = [{"fund": s.name, "isin": h.isin, "pct": h.pct} for s in schemes for h in s.holdings]

    for p in (store, Path(str(store) + "-wal"), Path(str(store) + "-shm")):
        if p.exists():
            p.unlink()
    conn = relate.connect(str(store))
    ex = conn.execute
    ex("UNWIND $rows AS r MERGE (a:AMC {name: r.amc})", {"rows": funds})
    ex("UNWIND $rows AS r MATCH (a:AMC {name: r.amc}) "
       "CREATE (a)-[:MANAGES]->(:Fund {name: r.name, category: r.category, as_of: r.as_of, "
       "equity_pct: r.equity_pct, n_holdings: r.n_holdings, source: r.source})", {"rows": funds})
    ex("UNWIND $rows AS r MERGE (:Sector {name: r.sector})", {"rows": stocks})
    ex("UNWIND $rows AS r MATCH (sec:Sector {name: r.sector}) "
       "CREATE (:Stock {isin: r.isin, name: r.name})-[:IN_SECTOR]->(sec)", {"rows": stocks})
    for i in range(0, len(holds), 2000):
        ex("UNWIND $rows AS r MATCH (f:Fund {name: r.fund}), (s:Stock {isin: r.isin}) "
           "CREATE (f)-[:HOLDS {pct: r.pct}]->(s)", {"rows": holds[i:i + 2000]})

    # Overlap between two funds = sum over common stocks of min(weight in A, weight in B).
    # This is the standard portfolio-overlap measure; Relate computes it by traversal.
    ex("MATCH (a:Fund)-[ha:HOLDS]->(s:Stock)<-[hb:HOLDS]-(b:Fund) WHERE a.name < b.name "
       "WITH a, b, sum(CASE WHEN ha.pct < hb.pct THEN ha.pct ELSE hb.pct END) AS overlap, count(s) AS common "
       "WHERE overlap >= $min "
       "CREATE (a)-[:OVERLAPS {pct: round(overlap * 100) / 100.0, common: common}]->(b)",
       {"min": MIN_OVERLAP_PCT})

    if PORTFOLIOS.exists():
        for inv in json.loads(PORTFOLIOS.read_text(encoding="utf-8")):
            ex("CREATE (:Investor {name: $name, note: $note})", {"name": inv["name"], "note": inv.get("note", "")})
            for fund, amount in inv["funds"].items():
                r = ex("MATCH (i:Investor {name: $i}), (f:Fund {name: $f}) "
                       "CREATE (i)-[:INVESTS {amount: $a}]->(f) RETURN f.name AS f",
                       {"i": inv["name"], "f": fund, "a": float(amount)}).fetchall()
                if not r:
                    print(f"warning: {inv['name']}: fund not found: {fund}", file=sys.stderr)

    counts = {}
    for label in ("AMC", "Fund", "Stock", "Sector", "Investor"):
        counts[label] = ex(f"MATCH (n:{label}) RETURN count(n) AS c").single()["c"]
    for rel in ("MANAGES", "HOLDS", "IN_SECTOR", "OVERLAPS", "INVESTS"):
        counts[rel] = ex(f"MATCH ()-[r:{rel}]->() RETURN count(r) AS c").single()["c"]
    conn.close()
    counts["seconds"] = round(time.time() - t0, 1)
    return counts


if __name__ == "__main__":
    print(json.dumps(build(), indent=2))
