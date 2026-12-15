"""Does a strategy's trade beat SPY held over the same days? Reads results/<name>/trades.csv.

    python trade_edge.py sigma_u2015_all3 [more result names...]

For every trade: its return, SPY's return from the same entry to the same exit, and the difference.
A trade still open at the end is marked "open" (judge.py closes it at the last price for the table).
A high win rate means little on its own if SPY rose just as much over the same days.
"""
import os
import sys

import pandas as pd

HERE = os.path.dirname(os.path.abspath(__file__))


def spy_close():
    df = pd.read_csv(os.path.join(HERE, "data", "SPY_D1.csv"))
    t = pd.to_datetime(df["time"], utc=True) + pd.Timedelta(days=1)   # bar stamped the evening before
    return pd.Series(df["close"].values, index=t.dt.tz_convert("America/New_York").dt.normalize().dt.tz_localize(None))


def main(names):
    spy = spy_close()
    for name in names:
        tr = pd.read_csv(os.path.join(HERE, "results", name, "trades.csv"))
        tr = tr[tr["tag"] != "park"].copy()
        ent = pd.to_datetime(tr["entry_time_utc"]).dt.normalize()
        ext = pd.to_datetime(tr["exit_time_utc"]).dt.normalize()
        tr["ret"] = tr["exit_price"] / tr["entry_price"] - 1
        tr["spy"] = [spy.asof(b) / spy.asof(a) - 1 for a, b in zip(ent, ext)]
        tr["excess"] = tr["ret"] - tr["spy"]
        tr["days"] = (ext - ent).dt.days
        tr["entry"] = ent.dt.date
        print(f"\n=== {name}: {len(tr)} trades")
        print(f"  trade return   median {tr['ret'].median():+.1%}   mean {tr['ret'].mean():+.1%}   "
              f"worst {tr['ret'].min():+.1%}")
        print(f"  SPY same days  median {tr['spy'].median():+.1%}   mean {tr['spy'].mean():+.1%}")
        print(f"  excess vs SPY  median {tr['excess'].median():+.1%}   mean {tr['excess'].mean():+.1%}   "
              f"beat SPY in {(tr['excess'] > 0).mean():.0%} of trades")
        print(f"  days held      median {tr['days'].median():.0f}   max {tr['days'].max():.0f}")
        worst = tr.sort_values("ret").head(5)
        print("  worst trades:", "; ".join(f"{m} {e} {r:+.0%} ({d}d)" for m, e, r, d in
                                         zip(worst["market"], worst["entry"], worst["ret"], worst["days"])))
        best = tr.sort_values("excess", ascending=False).head(5)
        print("  best vs SPY :", "; ".join(f"{m} {e} {x:+.0%}" for m, e, x in
                                          zip(best["market"], best["entry"], best["excess"])))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
