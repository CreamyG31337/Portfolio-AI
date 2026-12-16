"""Do the dashboard's signal labels predict anything? Reads results/signals_<universe>.parquet.

    python label_study.py U2015 U2010

For each label (BUY / WATCH / HOLD / SELL) and component field, the stock's return over the next n trading days
minus SPY's (fwd_n), and the SPREAD: the label's average minus the average of every stock on the same day. The
spread removes the market and the universe's own drift, so it is the cleanest measure of what a label adds.

Significance: daily rows overlap (a 20-day return is shared by 20 consecutive rows) and stocks on the same day
move together, so row counts overstate certainty. The t-stat here uses one cross-sectional spread per date,
sampled every 20 trading days so the 20-day windows do not overlap.
"""
import os
import sys

import numpy as np
import pandas as pd

HERE = os.path.dirname(os.path.abspath(__file__))
STEP = 20


def spread_stats(df, mask, col="fwd_20"):
    """Mean per-date spread (group minus all stocks that day), its t-stat on non-overlapping dates, and the
    share of calendar years in which the spread was positive."""
    d = df.dropna(subset=[col])
    day_all = d.groupby("date")[col].mean()
    day_grp = d[mask.reindex(d.index, fill_value=False)].groupby("date")[col].mean()
    sp = (day_grp - day_all.reindex(day_grp.index)).dropna()
    dates = sorted(d["date"].unique())[::STEP]
    s = sp.reindex(dates).dropna()
    t = s.mean() / (s.std(ddof=1) / np.sqrt(len(s))) if len(s) > 2 else np.nan
    yearly = sp.groupby(sp.index.year).mean()
    return sp.mean(), t, (yearly > 0).mean(), len(yearly)


def table(df, groups):
    out = []
    for name, mask in groups:
        g = df[mask]
        if len(g) < 200:
            continue
        m, t, yrs, ny = spread_stats(df, mask)
        out.append({"group": name, "share": len(g) / len(df),
                    "fwd5": g["fwd_5"].mean(), "fwd20": g["fwd_20"].mean(), "fwd60": g["fwd_60"].mean(),
                    "beat_spy20": (g["fwd_20"] > 0).mean(),
                    "spread20": m, "t": t, "yrs_pos": f"{yrs * ny:.0f}/{ny}"})
    return pd.DataFrame(out)


def fmt(t):
    t = t.copy()
    for c in ("fwd5", "fwd20", "fwd60", "spread20"):
        t[c] = t[c].map(lambda x: f"{x * 100:+.2f}%")
    t["share"] = t["share"].map(lambda x: f"{x:.0%}")
    t["beat_spy20"] = t["beat_spy20"].map(lambda x: f"{x:.0%}")
    t["t"] = t["t"].map(lambda x: f"{x:+.1f}")
    return t.to_string(index=False)


def main(universes):
    for u in universes:
        df = pd.read_parquet(os.path.join(HERE, "results", f"signals_{u.lower()}.parquet"))
        df["date"] = pd.to_datetime(df["date"])
        L = df["label"]
        conf = df["confidence"]
        print(f"\n######## {u}: {len(df):,} stock-days, {df['date'].min().date()} -> {df['date'].max().date()}")
        print("\n-- labels (fwd = stock minus SPY over the next n days; spread20 = label minus all stocks that day)")
        print(fmt(table(df, [("ALL", L.notna())] + [(x, L == x) for x in ("BUY", "WATCH", "HOLD", "SELL")])))
        print("\n-- BUY by confidence")
        print(fmt(table(df, [(f"BUY conf {lo:.2f}-{hi:.2f}", (L == "BUY") & (conf >= lo) & (conf < hi))
                             for lo, hi in ((0, 0.55), (0.55, 0.62), (0.62, 0.68), (0.68, 1.01))])))
        print("\n-- components")
        print(fmt(table(df, [("trend UPTREND", df["trend"] == "UPTREND"),
                             ("trend DOWNTREND", df["trend"] == "DOWNTREND"),
                             ("breakout", df["breakout"] == True),
                             ("pullback", df["pullback"] == True),
                             ("timing_ok", df["timing_ok"] == True),
                             ("fear LOW", df["fear_level"] == "LOW"),
                             ("fear HIGH/EXTREME", df["fear_level"].isin(["HIGH", "EXTREME"])),
                             ("momentum > 0.65", df["momentum"] > 0.65),
                             ("momentum < 0.35", df["momentum"] < 0.35)])))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:] or ["U2015"]))
