"""Parse the official monthly portfolio disclosures published by Indian fund houses.

Every SEBI-regulated fund house must publish each scheme's full holdings every month.
The layouts differ (PPFAS, HDFC, SBI and Nippon each use their own), so this parser
looks for the things they all share: a header row with an ISIN column and a
"% to NAV / Net Assets / AUM" column, and an "Equity & Equity related" section.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

import pandas as pd

ISIN_RE = re.compile(r"^[A-Z]{2}[A-Z0-9]{9}[0-9]$")
# Indian ISIN security-type codes (chars 8-9) that are debt / money-market paper.
NON_EQUITY_INE_TYPES = {"07", "08", "14", "16"}


@dataclass
class Holding:
    isin: str
    name: str
    industry: str
    pct: float  # percent of the scheme's net assets, 0-100


@dataclass
class Scheme:
    name: str
    amc: str
    source_file: str
    sheet: str
    as_of: str
    holdings: list[Holding] = field(default_factory=list)

    @property
    def equity_pct(self) -> float:
        return round(sum(h.pct for h in self.holdings), 2)


def _clean(v) -> str:
    if v is None or (isinstance(v, float) and pd.isna(v)):
        return ""
    s = "".join(ch for ch in str(v) if ch.isprintable() and ch != "�").replace("\xa0", " ")
    return re.sub(r"\s+", " ", s).strip()


def _scheme_name(raw: str) -> str:
    raw = _clean(raw)
    raw = re.sub(r"\s*\(.*$", "", raw)  # drop "(An open ended equity scheme ...)"
    raw = re.sub(r"\s+", " ", raw).strip(" -")
    # Normalise ALL-CAPS names (Nippon uses both) to title case.
    if raw.isupper():
        raw = raw.title().replace("Etf", "ETF").replace("Elss", "ELSS").replace("Psu", "PSU").replace("Bse", "BSE").replace("Sbi ", "SBI ").replace("Hdfc ", "HDFC ").replace("Cpse", "CPSE")
    return raw


def _find_header(df: pd.DataFrame):
    for i in range(min(len(df), 20)):
        cells = [_clean(c).lower() for c in df.iloc[i].tolist()]
        isin = next((j for j, c in enumerate(cells) if c == "isin"), None)
        pct = next((j for j, c in enumerate(cells) if c.startswith("% to")), None)
        if isin is not None and pct is not None:
            name = next(j for j, c in enumerate(cells) if "name of the instrument" in c)
            ind = next(j for j, c in enumerate(cells) if "industry" in c or "rating" in c)
            return i, isin, name, ind, pct
    return None


def _find_name(df: pd.DataFrame, header_row: int) -> str:
    rows = [[_clean(c) for c in df.iloc[i].tolist()] for i in range(header_row)]
    for row in rows:
        for j, c in enumerate(row):
            if c.upper().startswith("SCHEME NAME"):  # SBI: value is in the next cell
                nxt = next((x for x in row[j + 1:] if x), "")
                return _scheme_name(nxt)
    for row in rows:
        for c in row:
            if re.search(r"\b(fund|etf|plan)\b", c, re.I) and not c.lower().endswith("mutual fund"):
                return _scheme_name(c)
    return ""


def parse_sheet(df: pd.DataFrame, amc: str, source_file: str, sheet: str, as_of: str,
                name_override: str | None = None) -> Scheme | None:
    hdr = _find_header(df)
    if hdr is None:
        return None
    h, c_isin, c_name, c_ind, c_pct = hdr
    name = name_override or _find_name(df, h)
    if not name:
        return None
    scheme = Scheme(name=name, amc=amc, source_file=source_file, sheet=sheet, as_of=as_of)

    in_equity = False
    for i in range(h + 1, len(df)):
        row = df.iloc[i].tolist()
        label = " ".join(_clean(c) for c in row[: c_pct]).lower()
        isin = _clean(row[c_isin]).upper()
        if not ISIN_RE.match(isin):
            if "equity & equity related" in label or "equity and equity related" in label:
                in_equity = True
            elif re.search(r"debt instruments|money market|reit|invit|units of mutual|mutual fund units|"
                           r"derivatives|gold|silver|treps|cash|government securit|preference shares", label):
                in_equity = False
            continue
        if not in_equity or isin.startswith("INF"):
            continue
        if isin.startswith("IN") and isin[7:9] in NON_EQUITY_INE_TYPES:
            continue
        try:
            pct = float(row[c_pct])
        except (TypeError, ValueError):
            continue
        scheme.holdings.append(Holding(isin=isin, name=_clean(row[c_name]).rstrip("$#*^ ").strip(),
                                       industry=_clean(row[c_ind]).rstrip("#*^$ ").strip() or "Unclassified", pct=pct))

    if not scheme.holdings:
        return None
    # PPFAS and Nippon publish fractions (0.0859), HDFC and SBI percents (8.59).
    if sum(x.pct for x in scheme.holdings) <= 1.5:
        for x in scheme.holdings:
            x.pct *= 100
    # The same ISIN can appear twice (e.g. listed + awaiting listing); merge.
    merged: dict[str, Holding] = {}
    for x in scheme.holdings:
        if x.isin in merged:
            merged[x.isin].pct += x.pct
        else:
            merged[x.isin] = x
    for x in merged.values():
        x.pct = round(x.pct, 4)
    scheme.holdings = sorted(merged.values(), key=lambda x: -x.pct)
    return scheme


AMC_BY_PREFIX = {
    "ppfas": "PPFAS Mutual Fund",
    "hdfc": "HDFC Mutual Fund",
    "sbi": "SBI Mutual Fund",
    "nippon": "Nippon India Mutual Fund",
}


def parse_file(path: Path, as_of: str) -> list[Scheme]:
    amc = AMC_BY_PREFIX[path.name.split("_")[0]]
    book = pd.read_excel(path, sheet_name=None, header=None)
    # Nippon names schemes only in its Index sheet (code -> full name).
    index_names: dict[str, str] = {}
    if "Index" in book and amc.startswith("Nippon"):
        for _, r in book["Index"].iterrows():
            code, full = _clean(r.iloc[0]), _clean(r.iloc[1]) if len(r) > 1 else ""
            if code and full:
                index_names[code] = _scheme_name(full)
    out = []
    for sheet, df in book.items():
        if sheet.lower() == "index":
            continue
        s = parse_sheet(df, amc, path.name, sheet, as_of, index_names.get(sheet))
        if s:
            out.append(s)
    return out


def parse_dir(raw_dir: Path, as_of: str) -> list[Scheme]:
    schemes: list[Scheme] = []
    for p in sorted(raw_dir.glob("*.xls*")):
        schemes.extend(parse_file(p, as_of))
    return schemes
