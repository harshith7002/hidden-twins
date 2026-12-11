"""Check the graph against the raw disclosure files, computed independently in Python.

    python -m pytest -q
"""

from pathlib import Path

import pytest

from hidden_twins import queries as Q
from hidden_twins.build import AS_OF, RAW
from hidden_twins.parse import parse_dir


@pytest.fixture(scope="module")
def schemes():
    return {s.name: s for s in parse_dir(RAW, AS_OF)}


@pytest.fixture(scope="module")
def conn():
    c = Q.connect()
    yield c
    c.close()


def weights(s):
    return {h.isin: h.pct for h in s.holdings}


def py_overlap(a, b):
    wa, wb = weights(a), weights(b)
    return sum(min(wa[i], wb[i]) for i in wa.keys() & wb.keys())


def test_store_is_a_single_file():
    assert Q.STORE.is_file() and Q.STORE.suffix == ".rl"


def test_known_value_from_hdfc_file(schemes):
    # HDFC Flexi Cap Fund, 30 Nov 2026 disclosure: ICICI Bank Ltd. (INE090A01021) = 9.64% of NAV.
    assert weights(schemes["HDFC Flexi Cap Fund"])["INE090A01021"] == pytest.approx(9.64)


def test_fraction_files_are_converted_to_percent(schemes):
    # PPFAS publishes 0.0859 for HDFC Bank; we store 8.59.
    assert weights(schemes["Parag Parikh Flexi Cap Fund"])["INE040A01034"] == pytest.approx(8.59)


@pytest.mark.parametrize("a,b", [
    ("HDFC Flexi Cap Fund", "HDFC ELSS - Tax Saver Fund"),
    ("Nippon India Large Cap Fund", "SBI Large Cap Fund"),
    ("Parag Parikh Flexi Cap Fund", "Parag Parikh ELSS Tax Saver Fund"),
    ("HDFC Small Cap Fund", "Nippon India Small Cap Fund"),
])
def test_relate_overlap_matches_python(schemes, conn, a, b):
    rows, _ = Q.pairwise(conn, [a, b])
    assert rows, f"no overlap row for {a} / {b}"
    assert rows[0]["overlap_pct"] == pytest.approx(py_overlap(schemes[a], schemes[b]), abs=0.01)


def test_overlaps_edges_match_python(schemes, conn):
    rows = conn.execute("MATCH (a:Fund)-[o:OVERLAPS]->(b:Fund) RETURN a.name AS a, b.name AS b, o.pct AS p "
                        "ORDER BY p DESC LIMIT 25").fetchall()
    for r in rows:
        assert r["p"] == pytest.approx(py_overlap(schemes[r["a"]], schemes[r["b"]]), abs=0.01)


def test_lookthrough_exposure_matches_python(schemes, conn):
    pf = Q.investor_portfolio(conn, "Aarav")
    total = sum(p["amount"] for p in pf)
    expected = {}
    for p in pf:
        for isin, w in weights(schemes[p["fund"]]).items():
            expected[isin] = expected.get(isin, 0) + p["amount"] * w / 100
    top_isin = max(expected, key=expected.get)
    rows, _ = Q.exposure(conn, pf, 1)
    name = conn.execute("MATCH (s:Stock {isin: $i}) RETURN s.name AS n", {"i": top_isin}).single()["n"]
    assert rows[0]["stock"] == name
    assert rows[0]["rupees"] == pytest.approx(expected[top_isin], abs=1)
    assert rows[0]["pct_of_portfolio"] == pytest.approx(100 * expected[top_isin] / total, abs=0.01)


def test_every_fund_has_provenance(conn):
    rows = conn.execute("MATCH (f:Fund) WHERE f.source IS NULL OR f.as_of <> '2026-11-30' RETURN count(f) AS c").single()
    assert rows["c"] == 0
    for r in conn.execute("MATCH (f:Fund) RETURN DISTINCT split(f.source, '#')[0] AS file").fetchall():
        assert (RAW / r["file"]).exists()
