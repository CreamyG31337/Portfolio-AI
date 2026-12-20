# Portfolio study: what the current holdings are exposed to (2026-12-20)

`research/backtest/portfolio_study.py` reads the live holdings and the daily position history from
Supabase (read-only), downloads prices from yfinance, and writes `results/portfolio_study.txt` and
`.json` (not committed). Run it from `research/backtest` with the bot's venv; `--refresh` re-downloads
prices, `--skip-timing` skips the judge.py runs. Research only: nothing here is a trading instruction.

Why not just backtest the current holdings? They were chosen recently, partly because they had done
well, so "would buying these since 2015 have made money" is answered by hindsight. Each part below is
built so that hindsight does little or no harm.

## Results on 2026-12-20

Holdings: Project Chimera 30 (C$18k), RRSP Lance Webull 72 (C$297k), TFSA 84 (C$18k). The RRSP is
about 90% of the money, so "All funds" is mostly the RRSP. No Yahoo prices: HURA.TO, NERD.

**1. Stress replay** (today's weights, rebalanced daily, through each SPY peak-to-trough; in CAD; the
share of today's weight that had prices then is in brackets):

| Window | Chimera | RRSP | TFSA | SPY | QQQ | XIC |
|---|---|---|---|---|---|---|
| 2018 Q4 | −13.9% (72%) | −17.2% (92%) | −22.9% (90%) | −14.7% | −18.1% | −13.7% |
| 2020 COVID | −29.9% | −28.5% | −27.5% | −27.7% | −21.4% | −37.2% |
| 2022 bear | −5.7% | −19.9% | −34.4% | −16.7% | −28.1% | −9.7% |
| 2025 tariffs | −20.0% | −20.2% | −24.5% | −18.5% | −22.5% | −11.6% |

Last two years: the combined mix swings 24.5% a year against SPY's 18.9%, beta 1.19, and correlates
0.95 with QQQ. The TFSA mix has beta 1.53 and fell 34% in the 2022 replay, more than QQQ.

**2. Concentration** (combined, last two years). 140 holdings act like 62 equal positions by weight,
but after correlation like **2.7 independent bets**. One group of 44 holdings (MU, AMD, VRT, AMAT,
FTXL plus the broad-market ETFs VFV, ZEA, XIC) is 44% of the money and **69% of the risk**. MU alone
is 13.7% of the risk on 5.5% of the money. The other groups are small: gold miners (6% of money),
cybersecurity (6%), defence (5.5%).

**3. Real track record.** The time-weighted return of what each fund actually held each day, from
`portfolio_positions`, in CAD, price only (no dividends on either side), cash left out:

| Fund | Period | Holdings | SPY | QQQ | XIC |
|---|---|---|---|---|---|
| TFSA | 2022-07 to 2026-12 | +134% (21.2%/yr) | +111% (18.3%/yr) | +162% (24.2%/yr) | +86% |
| RRSP | 2025-08 to 2026-12 | +45% (32.6%/yr) | +18% | +23% | +23% |
| Chimera | 2025-09 to 2026-12 | +27% (21.0%/yr) | +17% | +22% | +20% |

The TFSA beat SPY but trailed QQQ over 4.4 years, with wide swings by year against SPY (−15, +16,
−11, +19, +8 points). The RRSP's lead comes from one 16-month stretch (+18 points over SPY in 2026 alone),
while its largest holding, MU, is up 580% on cost and part 2 shows the fund is concentrated in chips.

**4. Timing rules on today's holdings** (judge.py from 2021, the 120 holdings with prices since 2020,
equal weight, local currency). All are flattered by hindsight; only the gaps between them mean anything:

| Rule | Per year | Max drawdown |
|---|---|---|
| Buy and hold | +21.5% | 27.3% |
| 200-day trend filter | +17.2% | 17.0% |
| Turtle breakout | +21.3% | 33.2% |
| (SPY, QQQ hold) | +13.6%, +14.7% | 24.5%, 35.1% |

Same lesson as the large-cap backtests: on these stocks a trend filter cut the worst drop by about a
third and cost about 4 points a year; the Turtle added nothing over holding.

## Data problems found

**TFSA `CRWD` (fixed 2026-12-20).** The TFSA holds the US stock, bought on Wealthsimple in 2022. Its
stored price sat at the purchase price until 2025-10-14, then followed the CRWD.TO CDR (about C$8–16),
and from 2026-07-02 the position was labelled CAD: the 2026-11-17 import recorded the 4:1 split row in
CAD, and position building let the last trade's currency win. The holding showed about C$9 instead of
about C$200. Fixed in code (the opening trade sets a position's currency; the price fetcher picks a
ticker's currency by majority of priced trades) and in the data (both imported split rows, CRWD and
ITA, relabelled USD; all 1,107 TFSA CRWD position rows repriced from the US stock; TFSA
performance_metrics recomputed). Backup: `backups/crwd_fix_20261220/before.json` (not committed).

**TFSA splits (fixed 2026-12-20).** The same import stored pre-split share counts plus a "Stock split
adjustment" trade that added the extra shares on the ex-date, while the position history was priced
from Yahoo's split-adjusted closes. Before each split the holding was undervalued by the split ratio:
NVDA 10× before 2024-06-10, CMG 50× before 2024-06-26, and AVGO, SMCI, SONY, TSCO, CRWD and ITA. The
TFSA was understated by C$470 at the end of 2022, C$870 at the end of 2023 and C$1,280 just before the
NVDA split. All 8 were converted to the codebase's post-split convention (`apply_stock_split()`):
pre-split trades scaled (shares × ratio, price ÷ ratio), the adjustment rows deleted, pre-split
position shares scaled, one `applied` row per split in `corporate_actions`. A rebuild now reproduces
the right values. ITA's post-split rows, labelled CAD at rate 1.0, were relabelled USD. Backup:
`backups/split_fix_20261220/before.json` (not committed). Daily returns (part 3) use price ratios, so
the track record above was not affected.

**TFSA currencies (fixed 2026-12-20).**
- 16 US holdings (AMAT, AOS, ASML, CHD, CMI, COST, DIS, GD, GE, MCHP, MRVL, MU, NOK, RTX, TSM, TXN)
  had one imported row priced in CAD (a 2025 DRIP, or AMAT's opening buy): the US price times
  USD->CAD. Position building flipped each holding to CAD at rate 1.0 for about a quarter,
  undervaluing it ~27%. Those rows were converted to USD at the fund's rate that day, and the
  positions relabelled (BITQ had 2 such rows too).
- CIBR, QCLN and NXTG are the TSX listings (CIBR.TO etc.), held in CAD. The dividend job looked them up
  as the US funds and on 2026-12-11 booked their distributions as USD rows; NXTG's was the US fund's
  $22 capital-gains payout, 2.86 new shares on a 3-share holding. The rows were deleted (the TSX
  listings paid nothing that day) and the positions put back on the TSX price in CAD. The job now
  takes a holding's currency from its opening trade and looks a bare CAD ticker up as `TICKER.TO`.
- Net effect: the TFSA's 2026-12-18 value went from C$17,794 to C$16,633, mostly NXTG (C$-975).
  Backup: `backups/currency_fix_20261220/before.json` (not committed).
- Left alone: HERO (the TSX listing, correctly CAD), GE (Yahoo's history is adjusted for the 2024
  spin-offs, so old trade prices don't match it), and the closed FOOD, QVCAQ and SFGYY.