"""Run the dashboard's SignalEngine on every stock for every day, as production would have on that day.

    python signal_cache.py U2015            (from this folder, with the bot's venv, after make_data.py)
    python signal_cache.py U2015 --verify   (recompute a random sample from data cut at each date)

Production (web_dashboard/scheduler/jobs_signals.py) calls SignalEngine.evaluate() on 6 months of
dividend-adjusted daily bars. Here every day gets the WINDOW bars up to and including that day, nothing later.
Fundamentals are None (no point-in-time history exists), which the engine treats as a neutral 0.5.

Output: results/signals_<universe>.parquet with one row per (ticker, date): label, confidence and the
component fields, plus fwd_<n> = the stock's return over the next n trading days minus SPY's over the same days.
The forward columns are for scoring only; they are never fed back into the signal.
"""
import argparse
import os
import random
import sys
from concurrent.futures import ProcessPoolExecutor

import numpy as np
import pandas as pd

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(HERE))
DATA = os.path.join(HERE, "data")
RESULTS = os.path.join(HERE, "results")
WINDOW = 126          # ~6 months of trading days, as fetch_price_data(period="6mo")
HORIZONS = (5, 20, 60)
STARTS = {"U2010": "2011-01-01", "U2015": "2016-01-01"}


def _engine():
    for p in (REPO, os.path.join(REPO, "web_dashboard")):
        if p not in sys.path:
            sys.path.insert(0, p)
    from web_dashboard.signals.signal_engine import SignalEngine
    return SignalEngine()


def load(sym):
    df = pd.read_csv(os.path.join(DATA, f"{sym}_D1.csv"))
    # The bar is stamped 17:00 New York of the day before; the trading day is the next calendar day.
    t = pd.to_datetime(df.pop("time"), utc=True).dt.tz_convert("America/New_York") + pd.Timedelta(days=1)
    df.index = pd.DatetimeIndex(t.dt.normalize().dt.tz_localize(None), name="Date")
    return df.rename(columns=str.capitalize)


def _row(sym, day, sig):
    s, tm, fr, mo = sig["structure"], sig["timing"], sig["fear_risk"], sig["momentum"]
    return {"ticker": sym, "date": day, "label": sig["overall_signal"], "confidence": sig["confidence"],
            "trend": s.get("trend"), "pullback": s.get("pullback"), "breakout": s.get("breakout"),
            "timing_ok": tm.get("timing_ok"), "fear_level": fr.get("fear_level"),
            "risk_score": fr.get("risk_score"), "momentum": mo.get("composite_score")}


def run_one(args):
    sym, start = args
    eng = _engine()
    df = load(sym)
    i0 = max(WINDOW, int(df.index.searchsorted(pd.Timestamp(start))))
    rows = [_row(sym, df.index[i], eng.evaluate(sym, df.iloc[i - WINDOW + 1:i + 1]))
            for i in range(i0, len(df))]
    return pd.DataFrame(rows)


def add_forward(out):
    spy = load("SPY")["Close"]
    parts = []
    for sym, g in out.groupby("ticker"):
        c = load(sym)["Close"]
        s = spy.reindex(c.index).ffill()
        g = g.set_index("date")
        for n in HORIZONS:
            ex = (c.shift(-n) / c - 1) - (s.shift(-n) / s - 1)
            g[f"fwd_{n}"] = ex.reindex(g.index).values
        parts.append(g.reset_index())
    return pd.concat(parts, ignore_index=True)


def verify(universe, out, n=60):
    """Recompute random (ticker, date) rows from data that ends on that date. Any difference is look-ahead."""
    sys.path.insert(0, HERE)
    eng = _engine()
    random.seed(1)
    bad = 0
    for _, r in out.sample(n, random_state=1).iterrows():
        df = load(r["ticker"])
        cut = df[df.index <= r["date"]]
        sig = eng.evaluate(r["ticker"], cut.iloc[-WINDOW:])
        if sig["overall_signal"] != r["label"] or abs(sig["confidence"] - r["confidence"]) > 1e-9:
            bad += 1
            print("MISMATCH", r["ticker"], r["date"].date(), r["label"], sig["overall_signal"])
    print(f"{'PASS' if not bad else 'FAIL'}  {n - bad}/{n} sampled rows identical when recomputed from cut data")
    return 0 if not bad else 1


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("universe", choices=sorted(STARTS))
    ap.add_argument("--verify", action="store_true")
    ap.add_argument("--workers", type=int, default=max(1, (os.cpu_count() or 2) - 2))
    a = ap.parse_args()
    sys.path.insert(0, HERE)
    from universes import UNIVERSES
    path = os.path.join(RESULTS, f"signals_{a.universe.lower()}.parquet")
    if a.verify:
        return verify(a.universe, pd.read_parquet(path))
    os.makedirs(RESULTS, exist_ok=True)
    jobs = [(s, STARTS[a.universe]) for s in UNIVERSES[a.universe][0]]
    with ProcessPoolExecutor(a.workers) as ex:
        frames = list(ex.map(run_one, jobs))
    out = add_forward(pd.concat(frames, ignore_index=True))
    out.to_parquet(path, index=False)
    print(f"{len(out):,} rows -> {path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
