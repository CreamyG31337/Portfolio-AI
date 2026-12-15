"""The standard-deviation channel strategy from Revelio Trading's video
"The simple stock investing strategy that beats the market" (youtube.com/watch?v=xhSbYE7X4ZA).

The rules as given in the video:
  - Universe: large, established companies (he uses US stocks above $50B).
  - Indicator: a linear regression channel over the last 2,500 daily closes (about 10 years),
    with lines at -3 and -4 standard deviations. A stock with less than 2,500 bars is skipped.
  - Buy when the close is below -3 sigma for a top-10 company, below -4 sigma for the others.
  - Skip when the channel is flat or pointing down (the stock has not grown in 10 years), and
    skip when the -3/-4 sigma line is below zero.
  - No stop loss. Take profit when the price touches the regression line (he sometimes keeps part).
  - The only reason to sell at a loss is the fundamental check flipping. That check is an LLM
    with web search, and it cannot be backtested honestly, so it is NOT in this test: every
    technical signal is taken. The test shows what the indicator alone did.
  - Size: 5-10% of the portfolio per stock, 10-20 stocks, cash when there is nothing to buy.

Choices made here, not in the video:
  - Sigma is the standard deviation of the residuals around the regression line (what TradingView's
    regression/deviation channels draw). The channel is recomputed every day from past bars only.
  - 10% per stock, at most 10 stocks. When more stocks signal than there are free slots, the ones
    furthest below their line (most negative z) go first.
  - The whole position is sold when the close reaches the regression line.
  - PARK="SPY": idle cash sits in SPY instead of earning nothing (judge.py pays no interest on cash).
    SPY is resized only when the set of stocks held changes.
  - LOG=True fits the channel to log prices instead (a straight line in log space = steady
    percentage growth). The video uses a plain price chart, so LOG=False is the faithful version.
"""
import numpy as np

from universes import UNIVERSES

LENGTH = 2500
SLOT_PCT = 10.0
MAX_SLOTS = 10


def _channel(close, length, log):
    """(z, mid, lower3, slope) for the last bar, from the last `length` closes."""
    y = np.log(close[-length:]) if log else close[-length:]
    n = len(y)
    x = np.arange(n, dtype="float64")
    xm = (n - 1) / 2.0
    ym = y.mean()
    slope = float(((x - xm) * (y - ym)).sum() / (n * (n * n - 1) / 12.0))
    a = ym - slope * xm
    resid = y - (a + slope * x)
    sd = float(np.sqrt((resid * resid).mean()))
    mid = a + slope * (n - 1)
    z = (y[-1] - mid) / sd if sd > 0 else 0.0
    return z, mid, sd, slope


def build(universe, k_top=3.0, k_other=4.0, park=None, log=False, max_slots=MAX_SLOTS, slot_pct=SLOT_PCT):
    stocks, top10 = UNIVERSES[universe]
    top10 = set(top10)
    data = [(s, "D1") for s in stocks]
    if park and park not in stocks:
        data.append((park, "D1"))

    def on_bar(ctx):
        eq = ctx.equity
        held = {s for s in stocks if ctx.positions(s)}
        exits, cands = [], []
        for s in stocks:
            b = ctx.bars(s, "D1")
            if len(b) < LENGTH:
                continue
            z, mid, sd, slope = _channel(b.close, LENGTH, log)
            if s in held:
                if z >= 0:                       # back at the regression line: take the profit
                    exits.append(s)
                continue
            k = k_top if s in top10 else k_other
            if slope <= 0 or z > -k:
                continue
            if not log and mid - k * sd <= 0:    # the buy line is below zero: skip, as in the video
                continue
            cands.append((z, s))
        free = max_slots - (len(held) - len(exits))
        buys = [s for _, s in sorted(cands)[:max(free, 0)]]
        if not exits and not buys:
            return
        for s in exits:
            ctx.close(s)
        for s in buys:
            ctx.buy(s, size_pct=slot_pct, tag="sigma")
        if park:
            stay = held - set(exits)
            stock_pct = sum(t.units * ctx.price(t.market) for s in stay for t in ctx.positions(s)) / eq * 100
            target = 100.0 - stock_pct - slot_pct * len(buys)
            ctx.close(park)
            if target > 1.0:
                ctx.buy(park, size_pct=target, tag="park")

    tag = f"{universe} k={k_top:g}/{k_other:g}{' log' if log else ''}{' park=' + park if park else ''}"
    return f"Sigma channel {tag}", data, on_bar


def build_hold(markets, name):
    """Buy and hold: equal weight in every market on the first call, never rebalanced."""
    data = [(m, "D1") for m in markets]

    def on_bar(ctx):
        if ctx.state.get("done"):
            return
        ctx.state["done"] = True
        live = [m for m in markets if len(ctx.bars(m, "D1"))]
        for m in live:
            ctx.buy(m, size_pct=100.0 / len(live) * 0.999, tag="hold")

    return name, data, on_bar
