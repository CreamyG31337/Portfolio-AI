"""Cross-sectional 12-1 momentum: once a month, hold the stocks with the best 12-month return, skipping the
last month (Jegadeesh & Titman 1993; the standard academic momentum factor).

  - Score = close 21 trading days ago / close 252 trading days ago - 1. Skipping the last month avoids the
    short-term reversal that would otherwise cancel part of the effect.
  - On the first trading day of each month (decided at its close, filled at the next open), hold the TOP
    stocks with the highest score, SLOT_PCT each; stocks that drop out are sold, new ones bought.
    Positions that stay are not resized.
  - side="bottom" holds the worst instead: the mirror test. If momentum is real, bottom should lag.
"""
import pandas as pd

from universes import UNIVERSES

LOOKBACK, SKIP = 252, 21


def _day(b, i):
    """Trading date of bar i: a bar is stamped 17:00 New York the evening before."""
    return (pd.Timestamp(b.time[i]).tz_localize("UTC").tz_convert("America/New_York") + pd.Timedelta(days=1)).date()


def build(universe, top=10, side="top"):
    stocks = UNIVERSES[universe][0]
    slot = 99.0 / top
    data = [(s, "D1") for s in stocks]

    def on_bar(ctx):
        b0 = ctx.bars("SPY" if "SPY" in stocks else stocks[0], "D1")
        if len(b0) < 2 or _day(b0, -1).month == _day(b0, -2).month:
            return
        scores = []
        for s in stocks:
            b = ctx.bars(s, "D1")
            if len(b) > LOOKBACK:
                scores.append((b.close[-1 - SKIP] / b.close[-1 - LOOKBACK] - 1, s))
        scores.sort(reverse=(side == "top"))
        want = {s for _, s in scores[:top]}
        held = {s for s in stocks if ctx.positions(s)}
        for s in held - want:
            ctx.close(s)
        for s in sorted(want - held):
            ctx.buy(s, size_pct=slot, tag="mom")

    return f"Momentum 12-1 {side} {top} {universe}", data, on_bar
