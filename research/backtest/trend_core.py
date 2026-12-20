"""Trend filter on a fixed list of stocks: hold each one only while it closes above its N-day average.

Each stock has an equal slot (100% / number of stocks). It is bought at the next open after a close above
its N-day simple average, and sold at the next open after a close below it. Cash in an empty slot earns
nothing. Used by portfolio_study.py to ask whether a simple timing rule beats holding the same stocks.
"""


def build_trend(markets, name, n=200):
    data = [(m, "D1") for m in markets]
    slot = 99.9 / len(markets)

    def on_bar(ctx):
        for m in markets:
            b = ctx.bars(m, "D1")
            if len(b) < n + 1:
                continue
            above = b.close[-1] > b.close[-n:].mean()
            held = bool(ctx.positions(m))
            if above and not held:
                ctx.buy(m, size_pct=slot, tag="trend")
            elif held and not above:
                ctx.close(m)

    return name, data, on_bar
