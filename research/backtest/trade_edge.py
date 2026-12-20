"""Does a strategy's trade beat SPY held over the same days? Reads results/<name>/trades.csv.

    python trade_edge.py sigma_u2015_all3 [more result names...]

For every trade: its return, SPY's return from the same entry to the same exit, and the difference.
A trade still open at the end is marked "open" (judge.py closes it at the last price for the table).
A high win rate means little on its own if SPY rose just as much over the same days.
"""
from __future__ import annotations

import os
import sys
from typing import Any

import pandas as pd

HERE = os.path.dirname(os.path.abspath(__file__))


def spy_close() -> pd.Series:
    df = pd.read_csv(os.path.join(HERE, "data", "SPY_D1.csv"))
    t = pd.to_datetime(df["time"], utc=True) + pd.Timedelta(days=1)  # bar stamped the evening before
    return pd.Series(
        df["close"].values,
        index=t.dt.tz_convert("America/New_York").dt.normalize().dt.tz_localize(None),
    )


def load_result_trades(name: str, results_dir: str | None = None) -> pd.DataFrame:
    """Trades for one result folder, park rows removed."""
    root = results_dir or os.path.join(HERE, "results")
    tr = pd.read_csv(os.path.join(root, name, "trades.csv"))
    return tr[tr["tag"] != "park"].copy()


def add_spy_excess(tr: pd.DataFrame, spy: pd.Series) -> pd.DataFrame:
    """Add trade return, SPY return over the same days, excess, hold days, and entry date."""
    out = tr.copy()
    ent = pd.to_datetime(out["entry_time_utc"]).dt.normalize()
    ext = pd.to_datetime(out["exit_time_utc"]).dt.normalize()
    out["ret"] = out["exit_price"] / out["entry_price"] - 1
    out["spy"] = [spy.asof(b) / spy.asof(a) - 1 for a, b in zip(ent, ext, strict=True)]
    out["excess"] = out["ret"] - out["spy"]
    out["days"] = (ext - ent).dt.days
    out["entry"] = ent.dt.date
    return out


def edge_summary(tr: pd.DataFrame) -> dict[str, Any]:
    """Headline excess-vs-SPY numbers for a frame already passed through add_spy_excess."""
    return {
        "n": int(len(tr)),
        "trade_return_median": float(tr["ret"].median()),
        "trade_return_mean": float(tr["ret"].mean()),
        "trade_return_worst": float(tr["ret"].min()),
        "spy_median": float(tr["spy"].median()),
        "spy_mean": float(tr["spy"].mean()),
        "excess_median": float(tr["excess"].median()),
        "excess_mean": float(tr["excess"].mean()),
        "beat_spy_share": float((tr["excess"] > 0).mean()),
        "days_median": float(tr["days"].median()),
        "days_max": float(tr["days"].max()),
    }


def main(names: list[str]) -> int:
    spy = spy_close()
    for name in names:
        tr = add_spy_excess(load_result_trades(name), spy)
        print(f"\n=== {name}: {len(tr)} trades")
        print(
            f"  trade return   median {tr['ret'].median():+.1%}   mean {tr['ret'].mean():+.1%}   "
            f"worst {tr['ret'].min():+.1%}"
        )
        print(f"  SPY same days  median {tr['spy'].median():+.1%}   mean {tr['spy'].mean():+.1%}")
        print(
            f"  excess vs SPY  median {tr['excess'].median():+.1%}   mean {tr['excess'].mean():+.1%}   "
            f"beat SPY in {(tr['excess'] > 0).mean():.0%} of trades"
        )
        print(f"  days held      median {tr['days'].median():.0f}   max {tr['days'].max():.0f}")
        worst = tr.sort_values("ret").head(5)
        print(
            "  worst trades:",
            "; ".join(
                f"{m} {e} {r:+.0%} ({d}d)"
                for m, e, r, d in zip(
                    worst["market"], worst["entry"], worst["ret"], worst["days"], strict=True
                )
            ),
        )
        best = tr.sort_values("excess", ascending=False).head(5)
        print(
            "  best vs SPY :",
            "; ".join(
                f"{m} {e} {x:+.0%}"
                for m, e, x in zip(best["market"], best["entry"], best["excess"], strict=True)
            ),
        )
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
