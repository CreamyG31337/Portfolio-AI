"""Daily prices for every ticker in the exported congress trades and ETF holdings, plus benchmarks.

    python make_event_prices.py         (from this folder, after the prod export in data/prod/)

Writes data/<TICKER>_D1.csv (judge.py format, dividend-adjusted) for tickers not already there, and
data/prod/price_coverage.csv: one row per ticker with first/last date, or "missing" (yfinance has no data,
mostly delisted or renamed symbols, which are survivorship holes the studies must report).
"""
import os
import re
import sys
import time

import pandas as pd
import yfinance as yf

from make_data import DATA, write_feed

PROD = os.path.join(DATA, "prod")
BENCH = ["SPY", "QQQ", "IWM", "XLK", "XLF", "XLV", "XLE", "XLI", "XLY", "XLP", "XLU", "XLB", "XLRE", "XLC"]
VALID = re.compile(r"^[A-Z][A-Z0-9.\-]{0,9}$")


def tickers():
    ct = pd.read_csv(os.path.join(PROD, "congress_trades.csv"), usecols=["ticker"])
    eh = pd.read_csv(os.path.join(PROD, "etf_holdings.csv"), usecols=["holding_ticker"])
    raw = set(ct["ticker"].dropna().astype(str)) | set(eh["holding_ticker"].dropna().astype(str))
    out = {t.strip().upper().replace(".", "-") for t in raw}
    return sorted(t for t in out if VALID.match(t)) + BENCH


def main():
    want = [t for t in dict.fromkeys(tickers()) if not os.path.exists(os.path.join(DATA, f"{t}_D1.csv"))]
    print(f"{len(want)} tickers to download", file=sys.stderr)
    for i in range(0, len(want), 80):
        chunk = want[i:i + 80]
        try:
            df = yf.download(chunk, start="2021-06-01", auto_adjust=True, progress=False, group_by="ticker", threads=True)
        except Exception as e:
            print("batch failed:", e, file=sys.stderr)
            continue
        for t in chunk:
            try:
                d = df[t].dropna(how="all") if len(chunk) > 1 else df.dropna(how="all")
            except KeyError:
                continue
            if len(d) >= 20:
                d.columns = [c[0].lower() if isinstance(c, tuple) else c.lower() for c in d.columns]
                write_feed(t, d)
        print(f"  {min(i + 80, len(want))}/{len(want)}", file=sys.stderr)
        time.sleep(1)
    rows = []
    for t in dict.fromkeys(tickers()):
        p = os.path.join(DATA, f"{t}_D1.csv")
        if os.path.exists(p):
            d = pd.read_csv(p, usecols=["time"])
            rows.append((t, d["time"].iloc[0][:10], d["time"].iloc[-1][:10]))
        else:
            rows.append((t, "missing", ""))
    pd.DataFrame(rows, columns=["ticker", "first", "last"]).to_csv(os.path.join(PROD, "price_coverage.csv"), index=False)
    print(f"have {sum(r[1] != 'missing' for r in rows)} of {len(rows)} tickers")
    return 0


if __name__ == "__main__":
    sys.exit(main())
