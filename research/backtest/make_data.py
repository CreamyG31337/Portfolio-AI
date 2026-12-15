"""Download daily prices from yfinance into judge.py's format, and write data/markets.csv.

    python make_data.py            (from this folder, with the bot's venv)

Prices are dividend-adjusted (auto_adjust=True), so every result here is a total return.
judge.py's format: the bar of a trading day is stamped 17:00 New York of the day before, in UTC,
so that it closes at 17:00 New York on the trading day itself.

Costs written to markets.csv: a 0.05% spread on every buy (large caps trade at about 0.01-0.02%;
the rest covers slippage), no commission, no financing (no leverage is used).
"""
import os
import sys

import pandas as pd
import yfinance as yf

from universes import BENCHMARKS, UNIVERSES

HERE = os.path.dirname(os.path.abspath(__file__))
DATA = os.path.join(HERE, "data")
START = "2000-01-01"
SPREAD_PCT = 0.05


def write_feed(sym, df):
    day = pd.DatetimeIndex(df.index).tz_localize(None).normalize()
    stamp = (day - pd.Timedelta(days=1) + pd.Timedelta(hours=17)).tz_localize("America/New_York").tz_convert("UTC")
    out = pd.DataFrame({"time": stamp.strftime("%Y-%m-%d %H:%M:%S"), "open": df["open"].values,
                        "high": df["high"].values, "low": df["low"].values, "close": df["close"].values,
                        "volume": df["volume"].values}).dropna()
    out = out[(out[["open", "high", "low", "close"]] > 0).all(axis=1)]
    out.to_csv(os.path.join(DATA, f"{sym}_D1.csv"), index=False)
    return len(out)


def main():
    os.makedirs(DATA, exist_ok=True)
    syms = sorted({s for u, _ in UNIVERSES.values() for s in u} | set(BENCHMARKS))
    rows, missing = [], []
    for sym in syms:
        df = yf.download(sym, start=START, auto_adjust=True, progress=False)
        if df is None or df.empty:
            missing.append(sym)
            continue
        df.columns = [c[0].lower() if isinstance(c, tuple) else c.lower() for c in df.columns]
        n = write_feed(sym, df)
        rows.append({"market": sym, "name": sym, "group": "US stock", "quote": "USD", "spread_fixed": 0.0,
                     "spread_pct": SPREAD_PCT, "commission_usd_per_lot": 0.0, "lot_size": 0,
                     "financing_long_pct_per_day": 0.0, "financing_short_pct_per_day": 0.0, "triple_day": "Fri"})
        print(f"{sym:6s} {n:5d} bars  {df.index[0].date()} -> {df.index[-1].date()}")
    pd.DataFrame(rows).to_csv(os.path.join(DATA, "markets.csv"), index=False)
    if missing:
        print("NO DATA:", ", ".join(missing), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
