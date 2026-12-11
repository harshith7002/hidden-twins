"""MCP server: lets a coding/chat agent (Claude Code, Claude Desktop, Cursor, ...) explore the
Hidden Twins graph. The Relate store is opened read-only, in-process: no database server.

    python -m hidden_twins.mcp_server          # stdio transport

Tools return JSON rows plus the Cypher that produced them, so the agent can show its work.
"""

from __future__ import annotations

import re

from mcp.server.mcpserver import MCPServer

from . import queries as Q

mcp = MCPServer("hidden-twins", instructions="Look-through analysis of Indian mutual fund portfolios stored in a Relate graph. Start with graph_schema.")
_conn = None


def conn():
    global _conn
    if _conn is None:
        _conn = Q.connect()
    return _conn


def _res(rows_cypher):
    rows, cypher = rows_cypher
    return {"rows": rows, "cypher": cypher.strip()}


def _portfolio(funds: dict[str, float]) -> list[dict]:
    return [{"fund": Q.resolve_fund(conn(), k), "amount": float(v)} for k, v in funds.items()]


@mcp.tool()
def graph_schema() -> dict:
    """Describe the graph: node labels, relationship types, properties, counts and data date."""
    return {
        "nodes": {
            "AMC": "fund house {name}",
            "Fund": "scheme {name, category, as_of, equity_pct, n_holdings, source}",
            "Stock": "company {isin, name}",
            "Sector": "{name}",
            "Investor": "example investor {name, note}",
        },
        "relationships": {
            "(AMC)-[:MANAGES]->(Fund)": "",
            "(Fund)-[:HOLDS {pct}]->(Stock)": "pct = % of the fund's net assets (0-100)",
            "(Stock)-[:IN_SECTOR]->(Sector)": "",
            "(Fund)-[:OVERLAPS {pct, common}]->(Fund)": "portfolio overlap >= 20%, stored once per pair",
            "(Investor)-[:INVESTS {amount}]->(Fund)": "rupees",
        },
        "counts": _res(Q.stats(conn()))["rows"],
        "data": "Official monthly portfolio disclosures as of 2026-11-30 from PPFAS, HDFC, SBI and Nippon India.",
    }


@mcp.tool()
def find_funds(query: str) -> dict:
    """Search funds by part of their name, e.g. 'small cap' or 'parag'."""
    return _res(Q.find_funds(conn(), query))


@mcp.tool()
def portfolio_xray(funds: dict[str, float], limit: int = 15) -> dict:
    """Look-through analysis of a portfolio. `funds` maps fund name (or unique part of it) to rupees.
    Returns real stock exposure, pairwise overlap between the funds, sector concentration,
    and how many distinct companies the portfolio really owns."""
    pf = _portfolio(funds)
    names = [p["fund"] for p in pf]
    return {
        "portfolio": pf,
        "positions": Q.distinct_stocks(conn(), names)[0][0],
        "top_stocks": _res(Q.exposure(conn(), pf, limit)),
        "fund_overlap": _res(Q.pairwise(conn(), names)),
        "sectors": _res(Q.sectors(conn(), pf, 10)),
        "note": "Overlap = sum of the smaller weight over shared stocks. Information, not investment advice.",
    }


@mcp.tool()
def investor_xray(name: str) -> dict:
    """Same as portfolio_xray for an example investor stored in the graph (Aarav, Meera, Kabir)."""
    pf = Q.investor_portfolio(conn(), name)
    return portfolio_xray({p["fund"]: p["amount"] for p in pf})


@mcp.tool()
def fund_twins(fund: str, category: str | None = None, limit: int = 10) -> dict:
    """Funds whose holdings overlap most with `fund` (optionally only one category, e.g. 'Index Fund')."""
    return _res(Q.twins(conn(), Q.resolve_fund(conn(), fund), category, limit))


@mcp.tool()
def why_overlap(fund_a: str, fund_b: str, limit: int = 10) -> dict:
    """The shared stocks behind the overlap of two funds, with each fund's weight."""
    return _res(Q.why(conn(), Q.resolve_fund(conn(), fund_a), Q.resolve_fund(conn(), fund_b), limit))


@mcp.tool()
def stock_holders(stock: str, limit: int = 15) -> dict:
    """Which funds hold a stock (name part or ISIN), largest weight first."""
    return _res(Q.holders(conn(), stock, limit))


_WRITE = re.compile(r"\b(CREATE|MERGE|DELETE|DETACH|SET|REMOVE|DROP|LOAD|CALL)\b", re.I)


@mcp.tool()
def run_cypher(query: str, params: dict | None = None, limit: int = 100) -> dict:
    """Run a read-only Cypher query against the graph (for questions the other tools don't cover).
    Results are capped at `limit` rows."""
    if _WRITE.search(query):
        return {"error": "Only read queries are allowed. The store is opened read-only."}
    rows = conn().execute(query, params or {}).fetchmany(limit)
    return {"rows": rows, "row_limit": limit}


def main():
    global _conn
    try:
        mcp.run()
    finally:
        # Close before interpreter shutdown; otherwise Relate's native handle is freed too late.
        if _conn is not None:
            _conn.close()
            _conn = None


if __name__ == "__main__":
    main()
