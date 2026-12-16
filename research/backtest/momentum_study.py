"""Does 12-1 momentum predict next month's return in our universes? Discovery 2011-2018 vs holdout 2019-2026.

    python momentum_study.py            the two 50-stock universes
    python momentum_study.py sp500      point-in-time S&P 500 members (run make_sp500.py first)

Each month-start: rank the universe by 12-1 momentum (see momentum_core.py), then measure each stock's return
over the next 21 trading days. Spread = the group's average minus the whole universe's average that month.
Months do not overlap, so the t-stat is a plain one over months. The same split as recalibrate.py:
discovery = the 2010 list, 2011-2018; holdout = the 2015 list, 2019-2026.
"""
import os
import sys

import numpy as np
import pandas as pd

from momentum_core import LOOKBACK, SKIP
from signal_cache import load
from universes import UNIVERSES
from make_data import DATA

HOLD = 21


def panel(stocks):
    close = pd.DataFrame({s: load(s)["Close"] for s in stocks}).sort_index()
    mom = close.shift(SKIP) / close.shift(LOOKBACK) - 1
    fwd = close.shift(-HOLD) / close - 1
    return mom, fwd


def sp500_mask(index, columns):
    """True where the ticker was an S&P 500 member that day and yfinance has prices from before then."""
    m = pd.read_csv(os.path.join(DATA, "sp500_members.csv"), parse_dates=["start_date", "end_date", "data_from"])
    mask = pd.DataFrame(False, index=index, columns=columns)
    for _, r in m.dropna(subset=["data_from"]).iterrows():
        if r["ticker"] not in mask.columns:
            continue
        lo = max(r["start_date"], r["data_from"])
        hi = r["end_date"] if pd.notna(r["end_date"]) else index[-1]
        mask.loc[(index >= lo) & (index <= hi), r["ticker"]] = True
    return mask


def study(universe, lo, hi):
    if universe == "SP500":
        m = pd.read_csv(os.path.join(DATA, "sp500_members.csv")).dropna(subset=["data_from"])
        stocks = sorted(set(m["ticker"]))
        mom, fwd = panel(stocks)
        member = sp500_mask(mom.index, mom.columns)
        mom = mom.where(member)
    else:
        mom, fwd = panel(UNIVERSES[universe][0])
    days = mom.index[(mom.index >= lo) & (mom.index < hi)]
    firsts = [d for i, d in enumerate(days) if i == 0 or d.month != days[i - 1].month]
    rows = []
    for d in firsts:
        m, f = mom.loc[d], fwd.loc[d]
        ok = m.notna() & f.notna()
        if ok.sum() < 20:  # need a real cross-section
            continue
        m, f = m[ok], f[ok]
        q = m.rank(pct=True)
        rows.append({"date": d, "top": f[q > 0.8].mean() - f.mean(), "bottom": f[q <= 0.2].mean() - f.mean(),
                     "top_minus_bottom": f[q > 0.8].mean() - f[q <= 0.2].mean(),
                     "ic": m.rank().corr(f.rank())})
    return pd.DataFrame(rows).set_index("date")


def show(title, r):
    print(f"\n-- {title}: {len(r)} months")
    for c in ("top", "bottom", "top_minus_bottom", "ic"):
        x = r[c]
        t = x.mean() / (x.std(ddof=1) / np.sqrt(len(x)))
        yrs = x.groupby(x.index.year).mean()
        unit = "" if c == "ic" else "%"
        scale = 1 if c == "ic" else 100
        print(f"  {c:17s} mean {x.mean() * scale:+.3f}{unit}/month   t {t:+.1f}   "
              f"positive in {(yrs > 0).sum()}/{len(yrs)} years")


def main():
    if sys.argv[1:] == ["sp500"]:
        show("discovery: S&P 500 members, 2011-2018", study("SP500", "2011-01-01", "2019-01-01"))
        show("holdout: S&P 500 members, 2019-2026", study("SP500", "2019-01-01", "2027-01-01"))
        return 0
    show("discovery: 2010 list, 2011-2018", study("U2010", "2011-01-01", "2019-01-01"))
    show("holdout: 2015 list, 2019-2026", study("U2015", "2019-01-01", "2027-01-01"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
