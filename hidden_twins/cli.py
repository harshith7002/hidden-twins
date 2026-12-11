"""hidden-twins: see what your mutual funds actually own, together.

  python -m hidden_twins xray Aarav                 # full report for an investor in the graph
  python -m hidden_twins xray --portfolio my.json   # your own funds: {"<fund name>": amount, ...}
  python -m hidden_twins twins "parag parikh flexi"
  python -m hidden_twins why "HDFC Flexi Cap Fund" "SBI Large Cap Fund"
  python -m hidden_twins holders "HDFC Bank"
  python -m hidden_twins funds small
  python -m hidden_twins investors | stats
Add --json for machine-readable output, --show-cypher to print each query.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from . import queries as Q

SHOW_CYPHER = False
AS_JSON = False


def _rupees(x: float) -> str:
    x = float(x)
    if x >= 1e7:
        return f"Rs {x / 1e7:.2f} cr"
    if x >= 1e5:
        return f"Rs {x / 1e5:.2f} L"
    return f"Rs {x:,.0f}"


def _table(rows: list[dict], cols: list[tuple[str, str, int]]):
    """cols: (key, header, width); negative width = right-aligned."""
    line = "  ".join(h.rjust(-w) if w < 0 else h.ljust(w) for _, h, w in cols)
    print(line)
    print("-" * len(line))
    for r in rows:
        cells = []
        for k, _, w in cols:
            v = r.get(k, "")
            if k in ("rupees", "invested"):
                v = f"{float(v):,.0f}"
            elif isinstance(v, float):
                v = f"{v:.2f}"
            v = str(v)
            width = abs(w)
            v = v if len(v) <= width else v[: width - 1] + "~"
            cells.append(v.rjust(width) if w < 0 else v.ljust(width))
        print("  ".join(cells))


def _out(title: str, rows_cypher, cols):
    rows, cypher = rows_cypher
    if AS_JSON:
        return {"title": title, "rows": rows, "cypher": cypher.strip()}
    print(f"\n== {title}")
    if SHOW_CYPHER:
        print("\n".join("   | " + ln for ln in cypher.strip().splitlines()))
    if rows:
        _table(rows, cols)
    else:
        print("(no rows)")
    return None


def _load_portfolio(conn, args) -> tuple[str, list[dict]]:
    if args.portfolio:
        raw = json.loads(Path(args.portfolio).read_text(encoding="utf-8"))
        funds = raw.get("funds", raw) if isinstance(raw, dict) else raw
        pf = [{"fund": Q.resolve_fund(conn, k), "amount": float(v)} for k, v in funds.items()]
        return Path(args.portfolio).stem, pf
    if not args.investor:
        raise SystemExit("Give an investor name (see `investors`) or --portfolio file.json")
    return args.investor, Q.investor_portfolio(conn, args.investor)


def cmd_xray(conn, args):
    who, pf = _load_portfolio(conn, args)
    funds = [p["fund"] for p in pf]
    total = sum(p["amount"] for p in pf)
    pos = Q.distinct_stocks(conn, funds)[0][0]
    out = []
    if not AS_JSON:
        print(f"\nHidden Twins x-ray for {who}: {len(pf)} funds, {_rupees(total)} invested "
              f"(holdings as of 30 Nov 2026, from official fund-house disclosures)")
        for p in pf:
            print(f"  {_rupees(p['amount']):>12}  {p['fund']}")
        print(f"\nYour {len(pf)} funds report {pos['positions']} positions, "
              f"but only {pos['distinct_stocks']} different companies.")
    out.append(_out("Your real top holdings (look-through across all funds)", Q.exposure(conn, pf, args.limit),
                    [("stock", "Stock", 34), ("rupees", "Rupees", -10), ("pct_of_portfolio", "% of you", -8),
                     ("n_funds", "via # funds", -11)]))
    out.append(_out("Hidden twins inside your portfolio (overlap between your funds)", Q.pairwise(conn, funds),
                    [("fund_a", "Fund A", 34), ("fund_b", "Fund B", 34), ("overlap_pct", "Overlap %", -9),
                     ("common", "Shared", -6)]))
    out.append(_out("Sector concentration", Q.sectors(conn, pf, 8),
                    [("sector", "Sector", 34), ("rupees", "Rupees", -10), ("pct_of_portfolio", "% of you", -8)]))
    idx = []
    for f in funds:
        rows, _ = Q.index_twin(conn, f)
        if rows and "index" not in f.lower():
            idx.append({"fund": f, **rows[0]})
    out.append(_out("How much of each active fund is just a Nifty 50 index fund?", (idx, Q.INDEX_TWIN),
                    [("fund", "Active fund", 34), ("index_fund", "Index twin", 30), ("overlap_pct", "Overlap %", -9)]))
    if AS_JSON:
        print(json.dumps({"investor": who, "portfolio": pf, "positions": pos, "sections": out}, indent=2))
    else:
        print("\nOverlap % = sum over shared stocks of the smaller weight. 100% would mean identical portfolios.")
        print("This shows what you own. It is not investment advice.")


def main(argv=None):
    global SHOW_CYPHER, AS_JSON
    ap = argparse.ArgumentParser(prog="hidden-twins", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--store", default=str(Q.STORE), help="Relate store file (default: data/hidden_twins.rl)")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--show-cypher", action="store_true")
    sub = ap.add_subparsers(dest="cmd", required=True)
    x = sub.add_parser("xray", help="look-through report for a portfolio")
    x.add_argument("investor", nargs="?")
    x.add_argument("--portfolio", help='JSON file: {"Fund name": amount, ...}')
    x.add_argument("--limit", type=int, default=12)
    t = sub.add_parser("twins", help="funds that overlap most with a fund")
    t.add_argument("fund")
    t.add_argument("--category")
    t.add_argument("--limit", type=int, default=10)
    w = sub.add_parser("why", help="shared stocks behind an overlap")
    w.add_argument("fund_a")
    w.add_argument("fund_b")
    h = sub.add_parser("holders", help="which funds hold a stock")
    h.add_argument("stock")
    h.add_argument("--limit", type=int, default=15)
    f = sub.add_parser("funds", help="search fund names")
    f.add_argument("query", nargs="?", default="")
    sub.add_parser("investors", help="example investors stored in the graph")
    sub.add_parser("stats", help="node counts")
    args = ap.parse_args(argv)
    SHOW_CYPHER, AS_JSON = args.show_cypher, args.json

    conn = Q.connect(args.store)
    res = None
    if args.cmd == "xray":
        cmd_xray(conn, args)
    elif args.cmd == "twins":
        fund = Q.resolve_fund(conn, args.fund)
        res = _out(f"Hidden twins of {fund}", Q.twins(conn, fund, args.category, args.limit),
                   [("twin", "Twin fund", 44), ("amc", "Fund house", 24), ("category", "Category", 17),
                    ("overlap_pct", "Overlap %", -9), ("common_stocks", "Shared", -6)])
    elif args.cmd == "why":
        a, b = Q.resolve_fund(conn, args.fund_a), Q.resolve_fund(conn, args.fund_b)
        res = _out(f"Why {a} and {b} overlap", Q.why(conn, a, b),
                   [("stock", "Shared stock", 34), ("pct_in_a", "% in A", -7), ("pct_in_b", "% in B", -7),
                    ("shared", "Counts", -7)])
    elif args.cmd == "holders":
        res = _out(f"Funds holding '{args.stock}'", Q.holders(conn, args.stock, args.limit),
                   [("stock", "Stock", 28), ("fund", "Fund", 44), ("pct", "% of fund", -9)])
    elif args.cmd == "funds":
        res = _out("Funds", Q.find_funds(conn, args.query),
                   [("fund", "Fund", 50), ("amc", "Fund house", 24), ("category", "Category", 17),
                    ("holdings", "Stocks", -6)])
    elif args.cmd == "investors":
        res = _out("Example investors", (conn.execute(
            "MATCH (i:Investor)-[x:INVESTS]->(f:Fund) RETURN i.name AS investor, count(f) AS funds, "
            "sum(x.amount) AS invested, i.note AS note ORDER BY investor").fetchall(), ""),
            [("investor", "Investor", 10), ("funds", "Funds", -5), ("invested", "Rupees", -9), ("note", "Note", 70)])
    elif args.cmd == "stats":
        res = _out("Graph contents", Q.stats(conn), [("label", "Label", 10), ("c", "Count", -6)])
    if AS_JSON and res is not None:
        print(json.dumps(res, indent=2))
    conn.close()


if __name__ == "__main__":
    sys.exit(main())
