"""Follow the dashboard's own signal labels (web_dashboard/signals/signal_engine.py) as a portfolio.

Every Friday the real SignalEngine is run on the last 126 daily bars of each stock (as jobs_signals.py does
with 6 months of data), with fundamentals=None. Orders fill at Monday's open.
  - Buy a stock labelled BUY, highest confidence first, SLOT_PCT each, at most MAX_SLOTS at once.
  - Hold it while it is labelled BUY or WATCH. Sell when it turns HOLD or SELL.
  - PARK="SPY": idle cash sits in SPY.
"""
import os
import sys

import pandas as pd

from universes import UNIVERSES

_REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
for _p in (_REPO, os.path.join(_REPO, "web_dashboard")):
    if _p not in sys.path:
        sys.path.insert(0, _p)
from web_dashboard.signals.signal_engine import SignalEngine  # noqa: E402

WINDOW = 126
KEEP = ("BUY", "WATCH")


def build(universe, slot_pct=10.0, max_slots=10, park=None):
    stocks = UNIVERSES[universe][0]
    data = [(s, "D1") for s in stocks]
    if park:
        data.append((park, "D1"))
    eng = SignalEngine()

    def on_bar(ctx):
        b0 = ctx.bars(stocks[0], "D1")
        # The bar stamped Thursday 17:00 New York is Friday's session: decide once a week, on Friday's close.
        if not len(b0) or pd.Timestamp(b0.time[-1]).tz_localize("UTC").tz_convert("America/New_York").weekday() != 3:
            return
        eq = ctx.equity
        held = {s for s in stocks if ctx.positions(s)}
        exits, cands = [], []
        for s in stocks:
            b = ctx.bars(s, "D1")
            if len(b) < WINDOW:
                continue
            f = b.frame(WINDOW).rename(columns=str.capitalize)
            sig = eng.evaluate(s, f)
            label = sig["overall_signal"]
            if s in held:
                if label not in KEEP:
                    exits.append(s)
            elif label == "BUY":
                cands.append((-sig["confidence"], s))
        free = max_slots - (len(held) - len(exits))
        buys = [s for _, s in sorted(cands)[:max(free, 0)]]
        if not exits and not buys:
            return
        for s in exits:
            ctx.close(s)
        for s in buys:
            ctx.buy(s, size_pct=slot_pct, tag="signal")
        if park:
            stay = held - set(exits)
            stock_pct = sum(t.units * ctx.price(t.market) for s in stay for t in ctx.positions(s)) / eq * 100
            target = 100.0 - stock_pct - slot_pct * len(buys)
            ctx.close(park)
            if target > 1.0:
                ctx.buy(park, size_pct=target, tag="park")

    return f"Dashboard signals {universe}{' park=' + park if park else ''}", data, on_bar
