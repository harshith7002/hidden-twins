# Hidden Twins

**You own five mutual funds. You think you're diversified. Hidden Twins shows what those funds really own, together, using a Relate graph built from the funds' official holdings disclosures.**

```text
Hidden Twins x-ray for Aarav: 5 funds, Rs 2.50 L invested (holdings as of 30 Nov 2026)

Your 5 funds report 324 positions, but only 187 different companies.

== Your real top holdings (look-through across all funds)
Stock                                   Rupees  % of you  via # funds
HDFC Bank Limited                       21,409      8.56            5
ICICI Bank Limited                      19,965      7.99            5
Axis Bank Limited                       10,928      4.37            5
Kotak Mahindra Bank Limited             10,618      4.25            5

== Hidden twins inside your portfolio (overlap between your funds)
HDFC ELSS - Tax Saver Fund     HDFC Flexi Cap Fund             63.29 %   39 shared stocks
Nippon India Large Cap Fund    SBI Large Cap Fund              52.02 %   24 shared stocks

== Sector concentration
Banks                                   70,969     28.39 %
```

Aarav bought funds from four different fund houses. More than a quarter of his money still ends up in banks, and the
same four banks sit in all five funds. Two of his funds are 63% the same portfolio.

## Use case

Millions of Indians invest through mutual funds, and many hold several equity funds. Each fund's factsheet looks fine on its own.
What nobody shows you is the **connections between funds**:

- the same stocks repeated across funds from *different* fund houses,
- an "active" fund that is mostly the Nifty 50 index (the cheaper index fund is its twin),
- one bad month for one sector hitting every fund you own at once.

These are relationship questions. The answer is never stored in one fund's record. It comes from paths:
`Investor → Fund → Stock → Sector`, and `Fund → Stock ← Fund`.

**Who benefits:** a retail investor (or their advisor) checking whether a new fund adds anything new, a student learning
how portfolios overlap, and agents that answer "what do I actually own?" with sources instead of guesses.

**What connects to what**

```
(:AMC)-[:MANAGES]->(:Fund)-[:HOLDS {pct}]->(:Stock)-[:IN_SECTOR]->(:Sector)
(:Fund)-[:OVERLAPS {pct, common}]->(:Fund)        computed by Relate at build time
(:Investor)-[:INVESTS {amount}]->(:Fund)          example portfolios
```

| | Count |
|---|---|
| Fund houses (AMC) | 4: PPFAS, HDFC, SBI, Nippon India |
| Equity-oriented funds | 133 |
| Stocks | 987 |
| HOLDS edges | 8,205 |
| OVERLAPS edges (≥ 20% overlap) | 2,069 |
| Example investors | 3 (Aarav, Meera, Kabir) |

## How it uses Relate

- **Mode: single file** (`data/hidden_twins.rl`, about 1.8 MB).
- **Why this mode:** the whole graph is one file that sits in git next to the code. Judges can open it without building
  anything, and every tool (CLI, MCP server, tests, viz) opens it **read-only** in-process, so an agent can't change it.
  Rebuilding from the raw disclosures takes about 5 seconds.
- **What the graph models:** the holdings of every equity-oriented scheme of four fund houses at the end of November 2026,
  each holding weighted by % of the fund's net assets.

Where Relate does the work:

| Question | How the graph answers it |
|---|---|
| What do I really own? | `UNWIND $portfolio … MATCH (f:Fund)-[h:HOLDS]->(s:Stock)` sums `amount × pct` over every Investor→Fund→Stock path |
| Which of my funds are twins? | `(a:Fund)-[ha:HOLDS]->(s)<-[hb:HOLDS]-(b:Fund)`, sum of `min(ha.pct, hb.pct)` |
| Which funds overlap most with this one, across all 133? | `OVERLAPS` edges that Relate computed in one Cypher statement at build time |
| Is my active fund a closet index fund? | `OVERLAPS` edge to a Nifty 50 index fund |
| Why do two funds overlap? | the shared `Stock` nodes on the two-hop path, with both weights |
| If HDFC Bank falls, which funds feel it? | reverse traversal `(s:Stock)<-[:HOLDS]-(f:Fund)` |
| Show me | `relate.viz.to_visualization_graph` renders Investor→Fund→Stock paths as an interactive HTML graph |
| Let an agent ask | an MCP server exposes these queries plus read-only `run_cypher` |

Every query is in [`hidden_twins/queries.py`](hidden_twins/queries.py). Add `--show-cypher` to any CLI command to print
the query it ran.

## Setup and run

Prerequisites: Python 3.11+ and git. No database server and no API keys.

```bash
git clone https://github.com/harshith7002/hidden-twins
cd hidden-twins
python -m venv .venv
# Windows: .venv\Scripts\activate      macOS/Linux: source .venv/bin/activate
pip install -e ".[dev]"
```

First result (uses the committed graph, nothing to build):

```bash
hidden-twins xray Aarav              # the report at the top of this page
hidden-twins investors               # the three example investors
```

Your own funds: save a JSON file `mine.json` that maps fund name (or a unique part of it) to rupees:

```json
{"parag parikh flexi": 100000, "HDFC Flexi Cap Fund": 50000, "Nippon India Small Cap": 50000}
```

```bash
hidden-twins xray --portfolio mine.json
hidden-twins funds small             # find fund names
```

More questions:

```bash
hidden-twins twins "parag parikh flexi"                     # its closest twins among 133 funds
hidden-twins twins "HDFC Flexi Cap" --category "Index Fund"  # cheaper index twins
hidden-twins why "HDFC Flexi Cap Fund" "HDFC ELSS"          # the shared stocks behind 63%
hidden-twins holders "HDFC Bank"                            # who holds it, by weight
hidden-twins --json xray Meera                              # machine-readable, includes the Cypher
```

See the graph:

```bash
python -m hidden_twins.viz Aarav     # writes docs/graph-Aarav.html, open it in a browser
```

Pre-rendered pages are in `docs/` (`graph-Aarav.html`, `graph-Meera.html`, `graph-Kabir.html`).

Rebuild the graph from the raw disclosures and check it:

```bash
python -m hidden_twins.build         # parses data/raw/2026-11/*, writes data/hidden_twins.rl
python -m pytest -q                  # 10 tests: Relate's answers vs. an independent Python calculation
```

### Use it from an agent (MCP)

`.mcp.json` in this repo registers the server for Claude Code. Open the folder with the venv active, then ask things like
*"x-ray Meera's portfolio"* or *"which index fund is the closest twin of Parag Parikh Flexi Cap, and why?"*

For any other MCP client (Claude Desktop, Cursor, …), add:

```json
{ "mcpServers": { "hidden-twins": { "command": "/path/to/hidden-twins/.venv/bin/hidden-twins-mcp" } } }
```

(On Windows the command is `...\.venv\Scripts\hidden-twins-mcp.exe`.)

Tools: `graph_schema`, `find_funds`, `portfolio_xray`, `investor_xray`, `fund_twins`, `why_overlap`, `stock_holders`,
and `run_cypher` (read-only). Every answer includes the Cypher that produced it, so the agent can show its sources.
`python tests/mcp_smoke.py` starts the server over stdio and calls a tool, the same way an agent does.

## Where the data lives

| Path | What |
|---|---|
| `data/hidden_twins.rl` | **The persistent Relate store**: one file, open it read-only with `relate.connect("data/hidden_twins.rl", read_only=True)` |
| `data/raw/2026-11/` | The official monthly portfolio disclosures (as of 30 Nov 2026) the graph is built from, unmodified |
| `data/portfolios.json` | The three example investors (made-up amounts in real funds) |
| `docs/graph-*.html` | Interactive graph views rendered with `relate.viz` |

Every `Fund` node has a `source` property (`file#sheet`) pointing to the exact spreadsheet it came from.

**Data sources.** SEBI requires every fund house to publish each scheme's full portfolio every month. The files were
downloaded from the fund houses' own websites: [PPFAS](https://amc.ppfas.com/downloads/portfolio-disclosure/),
[HDFC](https://www.hdfcfund.com/statutory-disclosure/portfolio/monthly-portfolio),
[SBI](https://www.sbimf.com/portfolios),
[Nippon India](https://mf.nipponindiaim.com/investor-service/downloads/factsheet-portfolio-and-other-disclosures).

## Method and limits

- **Overlap** between two funds = sum over shared stocks of the smaller of the two weights. 100% = identical portfolios.
  This is the standard portfolio-overlap measure.
- **Look-through exposure** = rupees in each fund × that fund's weight in each stock, summed over all your funds.
- Only the **equity** section of each disclosure is used (debt, cash, REITs, derivatives are excluded). Funds with less than
  65% equity, and arbitrage / equity-savings funds (whose equity is hedged), are left out.
- Stocks are matched by **ISIN**, so "HDFC Bank Ltd." and "HDFC Bank Limited" from different fund houses are the same node.
- Sectors use each fund house's own industry label (most common label per stock). Fund houses don't all use the same
  taxonomy, so sector totals are approximate.
- Four fund houses, one month. Other fund houses' disclosures use the same structure and can be added to `data/raw/`.
- **This is information about what you own, not investment advice.**

## Built for the Relate by Neo4j Hackathon

All of this project was started and built during the contest period (Dec 2026).

**Relate capabilities used:** embedded Python library (`relate-db` 1.6), single-file store, Cypher with parameters and
`UNWIND`, aggregation over multi-hop paths, read-only connections, and `relate.viz` (with `neo4j-viz`).
**Third-party:** pandas and openpyxl (spreadsheet parsing), the MCP Python SDK, pytest.
**AI tools:** the code and README were written with substantial help from Claude Code (Anthropic). The author picked the idea
from options Claude suggested, approved the data sources, and reviewed the results.

## License

MIT
