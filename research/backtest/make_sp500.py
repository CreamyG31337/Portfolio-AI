"""Point-in-time S&P 500 membership plus yfinance prices for every ticker in it since 2009.

    python make_sp500.py            (from this folder, with the bot's venv)

Membership: sp500_ticker_start_end.csv from github.com/fja05680/sp500 (MIT), one row per membership spell.
Prices: yfinance, dividend-adjusted, written to data/ in judge.py's format by make_data.write_feed.

Writes data/sp500_members.csv (ticker, start, end; end empty = still a member), adds the tickers to
data/markets.csv, and prints coverage: the share of member-days that have a price.

Known holes:
  - yfinance has no prices for delisted symbols, so companies that were bought out or went bust are
    missing. That is survivorship bias, and the coverage number shows how big it is.
  - A reused symbol returns the CURRENT company's prices. A spell is only used from the first date
    yfinance has data for, which removes most of these, but not a symbol reused before the spell began.
"""
import io
import os
import subprocess
import sys

import pandas as pd
import yfinance as yf

from make_data import DATA, SPREAD_PCT, write_feed

SINCE = "2009-01-01"     # 12-month momentum needs a year of prices before a 2010 start
URL_REPO = "fja05680/sp500"
URL_FILE = "sp500_ticker_start_end.csv"


def membership():
    raw = subprocess.run(["gh", "api", f"repos/{URL_REPO}/contents/{URL_FILE}", "-H",
                          "Accept: application/vnd.github.raw"], capture_output=True, text=True, check=True).stdout
    m = pd.read_csv(io.StringIO(raw))
    m["ticker"] = m["ticker"].str.replace(".", "-", regex=False)
    m["start_date"] = pd.to_datetime(m["start_date"])
    m["end_date"] = pd.to_datetime(m["end_date"])
    return m[m["end_date"].isna() | (m["end_date"] >= SINCE)].reset_index(drop=True)


def main():
    os.makedirs(DATA, exist_ok=True)
    m = membership()
    tickers = sorted(m["ticker"].unique())
    print(f"{len(m)} membership spells, {len(tickers)} tickers since {SINCE}")
    have = {}
    for i in range(0, len(tickers), 100):
        chunk = tickers[i:i + 100]
        df = yf.download(chunk, start="2000-01-01", auto_adjust=True, progress=False, group_by="ticker", threads=True)
        for t in chunk:
            try:
                d = df[t].dropna(how="all")
            except KeyError:
                continue
            if len(d) < 30:
                continue
            d.columns = [c.lower() for c in d.columns]
            write_feed(t, d)
            have[t] = d.index[0]
        print(f"  {min(i + 100, len(tickers))}/{len(tickers)} downloaded, {len(have)} with data", file=sys.stderr)

    m["data_from"] = m["ticker"].map(have)
    m[["ticker", "start_date", "end_date", "data_from"]].to_csv(os.path.join(DATA, "sp500_members.csv"), index=False)

    mk_path = os.path.join(DATA, "markets.csv")
    mk = pd.read_csv(mk_path)
    new = [t for t in have if t not in set(mk["market"])]
    add = pd.DataFrame({"market": new, "name": new, "group": "US stock", "quote": "USD", "spread_fixed": 0.0,
                        "spread_pct": SPREAD_PCT, "commission_usd_per_lot": 0.0, "lot_size": 0,
                        "financing_long_pct_per_day": 0.0, "financing_short_pct_per_day": 0.0, "triple_day": "Fri"})
    pd.concat([mk, add], ignore_index=True).to_csv(mk_path, index=False)

    # Coverage on month-starts 2011-2026: members with a price that day / all members that day.
    days = pd.date_range("2011-01-01", "2026-12-01", freq="MS")
    cov = []
    for d in days:
        mem = m[(m["start_date"] <= d) & (m["end_date"].isna() | (m["end_date"] >= d))]
        ok = mem["data_from"].notna() & (mem["data_from"] <= d)
        cov.append((d, len(mem), ok.sum()))
    c = pd.DataFrame(cov, columns=["date", "members", "with_data"]).set_index("date")
    c["share"] = c["with_data"] / c["members"]
    print(c.resample("YS").first().to_string())
    print(f"missing tickers ({len(tickers) - len(have)}): {', '.join(t for t in tickers if t not in have)[:1500]}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
