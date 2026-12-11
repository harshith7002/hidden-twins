"""The questions Hidden Twins answers, each one a Cypher query run by Relate in-process.

Every function returns (rows, cypher) so the CLI can show the query it ran.
A "portfolio" is a list of {"fund": <exact fund name>, "amount": <rupees>}.
"""

from __future__ import annotations

from pathlib import Path

import relate

STORE = Path(__file__).resolve().parent.parent / "data" / "hidden_twins.rl"


def connect(store: Path | str = STORE):
    return relate.connect(str(store), read_only=True)


def _run(conn, cypher: str, params: dict | None = None):
    return conn.execute(cypher, params or {}).fetchall(), cypher


# --- lookup -----------------------------------------------------------------

FIND_FUNDS = """
MATCH (a:AMC)-[:MANAGES]->(f:Fund)
WHERE toLower(f.name) CONTAINS toLower($q)
RETURN f.name AS fund, a.name AS amc, f.category AS category, f.n_holdings AS holdings
ORDER BY fund
"""


def find_funds(conn, q: str):
    return _run(conn, FIND_FUNDS, {"q": q})


def resolve_fund(conn, q: str) -> str:
    rows = conn.execute("MATCH (f:Fund) WHERE toLower(f.name) = toLower($q) RETURN f.name AS n", {"q": q}).fetchall()
    if rows:
        return rows[0]["n"]
    rows, _ = find_funds(conn, q)
    if len(rows) == 1:
        return rows[0]["fund"]
    if not rows:
        raise SystemExit(f"No fund matches '{q}'. Try: hidden-twins funds <word>")
    names = "\n  ".join(r["fund"] for r in rows[:15])
    raise SystemExit(f"'{q}' matches {len(rows)} funds; be more specific:\n  {names}")


INVESTOR_PORTFOLIO = """
MATCH (i:Investor {name: $name})-[x:INVESTS]->(f:Fund)
RETURN f.name AS fund, x.amount AS amount ORDER BY amount DESC
"""


def investor_portfolio(conn, name: str) -> list[dict]:
    rows = conn.execute(INVESTOR_PORTFOLIO, {"name": name}).fetchall()
    if not rows:
        raise SystemExit(f"No investor '{name}' in the graph. Try: hidden-twins investors")
    return [{"fund": r["fund"], "amount": r["amount"]} for r in rows]


# --- the core question: what do I actually own? ------------------------------

# Look-through exposure: rupees in each fund x that fund's weight in each stock,
# summed over every path Investor -> Fund -> Stock.
EXPOSURE = """
UNWIND $portfolio AS p
MATCH (f:Fund {name: p.fund})-[h:HOLDS]->(s:Stock)-[:IN_SECTOR]->(sec:Sector)
WITH s, sec, sum(p.amount * h.pct / 100.0) AS rupees, collect(DISTINCT f.name) AS via
RETURN s.name AS stock, sec.name AS sector, round(rupees) AS rupees,
       round(10000.0 * rupees / $total) / 100.0 AS pct_of_portfolio,
       size(via) AS n_funds, via
ORDER BY rupees DESC LIMIT $limit
"""


def exposure(conn, portfolio: list[dict], limit: int = 15):
    total = sum(p["amount"] for p in portfolio)
    return _run(conn, EXPOSURE, {"portfolio": portfolio, "total": total, "limit": limit})


SECTORS = """
UNWIND $portfolio AS p
MATCH (f:Fund {name: p.fund})-[h:HOLDS]->(:Stock)-[:IN_SECTOR]->(sec:Sector)
WITH sec, sum(p.amount * h.pct / 100.0) AS rupees
RETURN sec.name AS sector, round(rupees) AS rupees,
       round(10000.0 * rupees / $total) / 100.0 AS pct_of_portfolio
ORDER BY rupees DESC LIMIT $limit
"""


def sectors(conn, portfolio: list[dict], limit: int = 10):
    total = sum(p["amount"] for p in portfolio)
    return _run(conn, SECTORS, {"portfolio": portfolio, "total": total, "limit": limit})


# Pairwise overlap between the funds in a portfolio, computed live by traversal.
PAIRWISE = """
UNWIND $funds AS a_name
UNWIND $funds AS b_name
WITH a_name, b_name WHERE a_name < b_name
MATCH (a:Fund {name: a_name})-[ha:HOLDS]->(s:Stock)<-[hb:HOLDS]-(b:Fund {name: b_name})
WITH a, b, sum(CASE WHEN ha.pct < hb.pct THEN ha.pct ELSE hb.pct END) AS overlap, count(s) AS common
RETURN a.name AS fund_a, b.name AS fund_b, round(100 * overlap) / 100.0 AS overlap_pct, common
ORDER BY overlap_pct DESC
"""


def pairwise(conn, funds: list[str]):
    return _run(conn, PAIRWISE, {"funds": funds})


# How many distinct stocks the portfolio really owns vs. the sum of fund holdings.
DISTINCT_STOCKS = """
UNWIND $funds AS name
MATCH (f:Fund {name: name})-[:HOLDS]->(s:Stock)
RETURN count(*) AS positions, count(DISTINCT s) AS distinct_stocks
"""


def distinct_stocks(conn, funds: list[str]):
    return _run(conn, DISTINCT_STOCKS, {"funds": funds})


# --- fund-level questions -----------------------------------------------------

# Twins come from OVERLAPS edges that Relate computed at build time.
TWINS = """
MATCH (f:Fund {name: $fund})-[o:OVERLAPS]-(t:Fund)<-[:MANAGES]-(a:AMC)
WHERE $category IS NULL OR t.category = $category
RETURN t.name AS twin, a.name AS amc, t.category AS category, o.pct AS overlap_pct, o.common AS common_stocks
ORDER BY overlap_pct DESC LIMIT $limit
"""


def twins(conn, fund: str, category: str | None = None, limit: int = 10):
    return _run(conn, TWINS, {"fund": fund, "category": category, "limit": limit})


# Closet indexing: how much of an active fund is just a Nifty 50 index fund?
INDEX_TWIN = """
MATCH (f:Fund {name: $fund})-[o:OVERLAPS]-(i:Fund)
WHERE i.category IN ['Index Fund', 'ETF'] AND i.name =~ '(?i).*nifty 50.*' AND NOT i.name =~ '(?i).*(value|shariah|equal|next).*'
RETURN i.name AS index_fund, o.pct AS overlap_pct, o.common AS common_stocks
ORDER BY overlap_pct DESC LIMIT 1
"""


def index_twin(conn, fund: str):
    return _run(conn, INDEX_TWIN, {"fund": fund})


# Why do two funds overlap? The shared stocks, with both weights.
WHY = """
MATCH (a:Fund {name: $a})-[ha:HOLDS]->(s:Stock)<-[hb:HOLDS]-(b:Fund {name: $b})
RETURN s.name AS stock, ha.pct AS pct_in_a, hb.pct AS pct_in_b,
       CASE WHEN ha.pct < hb.pct THEN ha.pct ELSE hb.pct END AS shared
ORDER BY shared DESC LIMIT $limit
"""


def why(conn, a: str, b: str, limit: int = 10):
    return _run(conn, WHY, {"a": a, "b": b, "limit": limit})


# Who holds a stock? (e.g. "if HDFC Bank falls 10%, which funds feel it?")
HOLDERS = """
MATCH (s:Stock)<-[h:HOLDS]-(f:Fund)<-[:MANAGES]-(a:AMC)
WHERE toLower(s.name) CONTAINS toLower($q) OR s.isin = toUpper($q)
RETURN s.name AS stock, f.name AS fund, a.name AS amc, h.pct AS pct
ORDER BY pct DESC LIMIT $limit
"""


def holders(conn, q: str, limit: int = 15):
    return _run(conn, HOLDERS, {"q": q, "limit": limit})


STATS = """
MATCH (n) WITH labels(n)[0] AS label, count(*) AS c RETURN label, c ORDER BY c DESC
"""


def stats(conn):
    return _run(conn, STATS)
