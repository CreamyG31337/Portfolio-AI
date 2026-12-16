"""Can any recalibration of the dashboard's signal components predict returns? Discovery vs holdout.

    python recalibrate.py

Discovery: the 2010 universe, 2011-2018. Holdout: the 2015 universe, 2019-2026 (a different point-in-time
list and later years). Every candidate is scored on discovery first. Only those that look useful there
(|t| >= 2) are then checked once on holdout. A rule that only works in discovery is noise.

Candidates use only fields already computed by the engine (results/signals_<u>.parquet), so a passing rule
could be shipped by changing thresholds in signal_engine.py, without new data.
Score = spread: the group's 20-day return minus all stocks that day (see label_study.py), t on dates every 20 days.
"""
import os
import sys

import pandas as pd

from label_study import spread_stats

HERE = os.path.dirname(os.path.abspath(__file__))


def load(u, lo, hi):
    df = pd.read_parquet(os.path.join(HERE, "results", f"signals_{u}.parquet"))
    df["date"] = pd.to_datetime(df["date"])
    df = df[(df["date"] >= lo) & (df["date"] < hi)].reset_index(drop=True)
    # Cross-sectional ranks per day, so a threshold means the same thing in every market.
    df["mom_rank"] = df.groupby("date")["momentum"].rank(pct=True)
    df["risk_rank"] = df.groupby("date")["risk_score"].rank(pct=True)
    return df


def candidates(df):
    m, r = df["mom_rank"], df["risk_rank"]
    up, down = df["trend"] == "UPTREND", df["trend"] == "DOWNTREND"
    fear_hi = df["fear_level"].isin(["HIGH", "EXTREME"])
    out = [(f"momentum rank top {q:.0%}", m >= 1 - q) for q in (0.1, 0.2)]
    out += [(f"momentum rank bottom {q:.0%}", m <= q) for q in (0.1, 0.2)]
    out += [(f"risk rank top {q:.0%}", r >= 1 - q) for q in (0.05, 0.1, 0.2)]
    out += [(f"risk rank bottom {q:.0%}", r <= q) for q in (0.1, 0.2)]
    out += [("fear HIGH/EXTREME", fear_hi), ("fear EXTREME", df["fear_level"] == "EXTREME"),
            ("fear MODERATE", df["fear_level"] == "MODERATE"),
            ("uptrend + momentum top 20%", up & (m >= 0.8)), ("downtrend + momentum bottom 20%", down & (m <= 0.2)),
            ("uptrend + breakout", up & (df["breakout"] == True)), ("uptrend + pullback", up & (df["pullback"] == True)),
            ("downtrend + risk top 20%", down & (r >= 0.8)), ("BUY as today", df["label"] == "BUY")]
    return out


def score(df, rows):
    res = []
    for name, mask in rows:
        if mask.sum() < 500:
            continue
        m, t, yrs, ny = spread_stats(df, mask)
        res.append((name, mask.mean(), m, t, f"{yrs * ny:.0f}/{ny}"))
    return res


def show(title, res):
    print(f"\n-- {title}")
    print(f"{'rule':34s} {'share':>6s} {'spread20':>9s} {'t':>6s} {'years>0':>8s}")
    for name, share, m, t, yrs in res:
        print(f"{name:34s} {share:6.1%} {m * 100:+8.2f}% {t:+6.1f} {yrs:>8s}")


def main():
    disc = load("u2010", "2011-01-01", "2019-01-01")
    hold = load("u2015", "2019-01-01", "2027-01-01")
    d = score(disc, candidates(disc))
    show("discovery: 2010 list, 2011-2018", d)
    keep = {name for name, _, _, t, _ in d if abs(t) >= 2}
    if not keep:
        print("\nNothing reached |t| >= 2 in discovery: no rule to carry to holdout.")
        return 0
    h = score(hold, [(n, msk) for n, msk in candidates(hold) if n in keep])
    show("holdout: 2015 list, 2019-2026 (only rules with |t| >= 2 in discovery)", h)
    return 0


if __name__ == "__main__":
    sys.exit(main())
