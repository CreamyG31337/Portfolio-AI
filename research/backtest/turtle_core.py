"""The Turtle breakout, as adapted in Revelio Trading's video
"He turned $400 into $200M, so I stole his Strategy" (youtube.com/watch?v=H_w4c63UF2c).

His version: long only, on the S&P 500, Nasdaq, gold, silver and Bitcoin.
  - Buy when the price breaks above the highest high of the last 20 days.
  - Two exits, whichever comes first: a fixed stop 2 x ATR(20) below the entry, and a trailing exit at
    the lowest low of the last 10 days.
  - 2% risk per trade on the high-water mark.
He reported +27.3% a year with a 37.6% max drawdown, roughly 2015-2026, and said it looked "incredibly good"
on individual stocks after a quick look.

How it is done here (judge.py has market orders only, filled at the next open):
  - Entry: the day closes above the highest high of the 20 days before it; buy at the next open.
  - Fixed stop: 2 x ATR(20) below that close, held by judge.py as a real stop order.
  - Trailing exit: the day closes below the lowest low of the 10 days before it; sell at the next open.
  - Size: SLOT_PCT of the account per stock, at most MAX_SLOTS at once (no leverage). When more stocks
    break out than there are free slots, the ones furthest above their 20-day high go first.
"""
import numpy as np

from universes import UNIVERSES

ENTRY_N, EXIT_N, ATR_N, ATR_K = 20, 10, 20, 2.0


def _atr(b, n):
    h, l, c = b.high[-n:], b.low[-n:], b.close[-n - 1:-1]
    tr = np.maximum(h - l, np.maximum(np.abs(h - c), np.abs(l - c)))
    return float(tr.mean())


def build(markets, name, slot_pct=10.0, max_slots=10, park=None):
    if isinstance(markets, str):
        markets = UNIVERSES[markets][0]
    data = [(m, "D1") for m in markets]
    if park and park not in markets:
        data.append((park, "D1"))

    def on_bar(ctx):
        eq = ctx.equity
        held = {m for m in markets if ctx.positions(m)}
        exits, cands = [], []
        for m in markets:
            b = ctx.bars(m, "D1")
            if len(b) < ENTRY_N + 2:
                continue
            c = b.close[-1]
            if m in held:
                if c < b.low[-EXIT_N - 1:-1].min():
                    exits.append(m)
                continue
            top = b.high[-ENTRY_N - 1:-1].max()
            if c > top:
                cands.append((-(c / top), m, c - ATR_K * _atr(b, ATR_N)))
        # A position closed by its stop since the last call is no longer held, so it frees a slot here.
        free = max_slots - (len(held) - len(exits))
        buys = sorted(cands)[:max(free, 0)]
        if not exits and not buys:
            return
        for m in exits:
            ctx.close(m)
        for _, m, stop in buys:
            ctx.buy(m, size_pct=slot_pct, stop=stop, tag="turtle")
        if park:
            stay = held - set(exits)
            stock_pct = sum(t.units * ctx.price(t.market) for s in stay for t in ctx.positions(s)) / eq * 100
            target = 100.0 - stock_pct - slot_pct * len(buys)
            ctx.close(park)
            if target > 1.0:
                ctx.buy(park, size_pct=target, tag="park")

    return name, data, on_bar
