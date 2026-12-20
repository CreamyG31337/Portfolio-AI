# Backtests: Revelio Trading strategies and the dashboard's own signals (2026-12-15)

Revelio Trading (youtube.com/@RevelioTrading) is a YouTube channel that tests other traders' strategies,
often with AI agents. This page records what we took from it, what we tested and what we learned, so the
same ground does not have to be covered again. The last part tests the dashboard's own BUY/SELL signals. The code and how to rerun it are in `research/backtest/`. Later honesty checks taken from
BacktestAI (sample size, year table, concentration, compounded-percent shuffle) are in
`docs/research/BACKTESTAI_BACKTEST_IDEAS.md`.

## What the channel offers

- **GitHub `Revelio-Trading`**: three repos, and only one has code.
  - `ai-trading-contest`: `judge.py`, a ~1,100-line event-driven backtester (MIT), plus the four strategies
    from the video "I put ChatGPT, Claude, Gemini and Grok in a Trading Tournament". **We vendored
    `judge.py` into `research/backtest/`.**
  - `hermes-vibecoding`: one prompt (`prompt-n1.txt`) that makes an agent interview you about a strategy,
    download data, backtest it and write a report. No code.
  - `tori-trades-backtest`: a README only.
- **Videos.** Most review day-trading strategies on futures and forex (TJR, fxalexg, Trades By Sci, Fair
  Value Gaps, Tori Trades). Those don't fit this portfolio. Three were relevant:
  - "The simple stock investing strategy that beats the market" (`xhSbYE7X4ZA`): the sigma channel, tested below.
  - "He turned $400 into $200M, so I stole his Strategy" (`H_w4c63UF2c`): the Turtle breakout, tested below.
  - "I trained an AI to improve a trading strategy" (`g4m8clvzcRs`): an XGBoost model that decides which of
    a strategy's setups to take or skip, retrained once a year on past setups only. This is not tested here,
    but see idea 3 at the end.
- Transcripts were fetched with the bot's own tool (`scripts/yt_caption_poc.py`). Raw `yt-dlp` from a
  workstation IP was rate-limited by YouTube (HTTP 429).

## judge.py: why it's worth keeping

- **No look-ahead by construction.** Prices sit in private arrays, and a bar becomes readable only once it
  has closed. Orders are filled at the next bar's open.
- **`check` command.** It reruns the strategy on copies of the data cut at three dates and requires
  identical orders before each cut. It also runs a fresh account started mid-history, and a static scan
  flags strategy code that opens files, uses the network or uses `shift(-…)`.
- **Realistic accounting.** Costs come from `markets.csv`, the account is valued daily at 17:00 New York,
  and each run saves `summary.json`, `equity_daily.csv` and `trades.csv`.
- **Reproduced.** Grok's QQQ strategy from the contest gave exactly the published numbers on our yfinance
  data: $20,811, +13.2% a year, 14.3% max drawdown, Calmar 0.92, 130 trades, 2021 to 27 Nov 2026.
- **Limits.** Market orders and stops only, one account per run, no interest on cash.

## Setup of our tests

- **Point-in-time universes** (`research/backtest/universes.py`). Roughly the 50 largest US companies at
  end-2010 (tested from 2011-01-01) and at end-2015 (tested from 2016-01-01), losers included (GE, IBM,
  INTC, XOM, SLB, C, BAC…). A universe of today's largest companies would only contain the winners.
- **Data.** yfinance, dividend-adjusted, so every figure is a total return. Data runs to 2026-12-14.
- **Costs.** 0.05% spread on every buy, no commission. No leverage, and nothing is earned on cash.
- **Look-ahead check.** Both strategies pass `judge.py check`.
- **Score.** Calmar = annual return ÷ max drawdown, the contest's own score.

## Strategy 1: the sigma channel (buy large caps far below their 10-year trend)

The video's rules:
- **Universe:** stocks over $50B.
- **Channel:** a 2,500-day linear regression channel.
- **Buy:** at −3σ for the ten largest companies, −4σ for the rest. Skip a stock if the channel slopes down,
  if the buy line is below zero, or if it has less than 10 years of history.
- **Exit:** no stop; sell at the regression line.
- **Sizing:** 10% per stock.
- **Not tested:** the video also requires an LLM check before buying ("Is the drop temporary? Is there a
  bankruptcy risk?"), re-run every 3 months. That check cannot be backtested, because the model already
  knows how things turned out. So the test covers the indicator alone.

| Test from | Variant | Return a year | Max DD | Calmar | Trades |
|---|---|---|---|---|---|
| 2011 | video rules (−3σ top 10 / −4σ rest) | 4.2% | 26.3% | 0.16 | 28 |
| 2011 | video rules, idle cash in SPY | 13.4% | 35.6% | 0.38 | 28 |
| 2011 | everything at −2σ, idle cash in SPY | 11.6% | 41.0% | 0.28 | 77 |
| 2011 | **SPY, bought and held** | **13.2%** | **33.7%** | **0.39** | |
| 2011 | equal-weight universe, held | 13.1% | 32.1% | 0.41 | |
| 2016 | video rules | 4.7% | 23.2% | 0.20 | 25 |
| 2016 | video rules, idle cash in SPY | 8.0% | 32.5% | 0.25 | 25 |
| 2016 | everything at −2σ, idle cash in SPY | 14.3% | 36.6% | 0.39 | 66 |
| 2016 | **SPY, bought and held** | **13.8%** | **33.7%** | **0.41** | |
| 2016 | QQQ, bought and held | 18.1% | 35.1% | 0.52 | |

The full grid (−3σ, −2σ, log-price channel, both universes) is in `research/backtest/results/table.txt`
after a run.

**What it means:**
- **No variant beats buy-and-hold.** On their own, the rules sit mostly in cash: there are only 2–6
  signals a year across 50 megacaps.
- **The 85–93% win rate is an illusion.** With no stop, every trade is held until it climbs back to the
  line. That takes about a year (median), and the market rises meanwhile. Compared with SPY over the same
  days (`trade_edge.py`), the median video-rules trade *lagged* SPY by −0.5% (2011 universe) and −6.1%
  (2016 universe), and beat it in only 36–39% of trades.
- **The losers are slow.** GE, SLB, OXY, MMM and DIS were held 2–5 years. These are the "lasting damage"
  cases the LLM check is meant to filter out. So if this signal has an edge, it comes from the
  fundamental check, not from the channel.
- **The video's claimed result** ($10k → $99.9k since 2016) is his own account, self-reported. It
  includes his judgement and the check, and the technical rules alone do not reproduce it.

## Strategy 2: the Turtle breakout

The rules:
- **Entry:** buy when the day closes above the highest high of the previous 20 days.
- **Exits:** a fixed stop 2×ATR(20) below the entry, or sell when the day closes below the lowest low of
  the previous 10 days.
- **Sizing:** long only, 10% per stock, at most 10 at once.
- **The video's own test:** indices, gold, silver and Bitcoin. He reported +27% a year with a 38%
  drawdown, and said it looked "incredibly good" on stocks after a quick look.

| Test from | Variant | Return a year | Max DD | Calmar | Trades |
|---|---|---|---|---|---|
| 2011 | Turtle on the 2010 universe | 9.4% | 20.4% | 0.46 | 1,493 |
| 2011 | Turtle on SPY alone | 7.0% | 10.2% | 0.69 | 75 |
| 2016 | Turtle on the 2015 universe | 9.9% | 19.6% | 0.51 | 1,055 |
| 2016 | Turtle on SPY alone | 8.2% | 10.2% | 0.81 | 53 |
| 2016 | Turtle on QQQ alone | 9.2% | 13.3% | 0.69 | 51 |

**What it means:**
- **On stocks it is not "incredibly good".** Its Calmar is about the same as buy-and-hold, with ~4 points
  a year less return. Its trades beat SPY over the same days only 33–35% of the time, with a mean excess
  of −0.3% to −0.5% a trade.
- **On an index it works as a trend filter.** It gave up ~5–6 points a year against SPY, but cut the max
  drawdown from 34% to 10%. Its best years were 2020 (+25%) and 2022 (−0.3% against SPY's −18%). Grok's
  three-average QQQ rule from the contest behaves the same way.
- **The Calmar ranking leans on two crashes, 2020 and 2022.** With a different drawdown history the
  ranking could change.

## Lessons for this project

1. **Judge a signal by its return against a benchmark over the same holding period, never by its win rate.**
   Both strategies show win rates that would look excellent on a dashboard, yet neither beats SPY over the
   same days. `jobs_stance_outcomes.py` already scores stances as excess return over a per-ticker
   benchmark. Keep it that way, and make any new signal surface that number first.
2. **A "far below its trend" rule is not an edge on large caps by itself.** If the bot ever adds a
   below-trend signal, its value has to come from the LLM's fundamental check (temporary drop, or lasting
   damage?). That check can only be scored going forward: record each signal, the LLM's verdict and the
   later excess return, so the zero-review design can tell whether the verdicts filter out the GE/SLB-type
   losers.
3. **Meta-labeling is the useful idea from the XGBoost video.** Keep the signal; train a model on its past
   occurrences to decide "take or skip", retrained once a year on past data only. The bot's stance history
   (features at the time + excess return later) is exactly that dataset once it is big enough.
4. **Use trend filters only to manage risk, not to improve returns.** Turtle-on-SPY and Grok's three
   averages cut drawdowns by about two-thirds and cost roughly 5 points a year. That matters only if the
   portfolio's goal becomes drawdown control.
5. **Before trusting any backtest here, run `judge.py check` and build the universe point-in-time.** A
   universe of today's largest companies, or a stock list with delisted names missing, flatters
   buy-the-dip rules. WBA, taken private in 2025 after a long fall, had to be left out because yfinance
   has no data for it.

## Caveats

- The universes were written from memory of each year's market-cap rankings, not from an index file.
  EMC, CELG and AGN (acquired at a premium) and WBA (collapsed) are missing because yfinance has no data
  for them.
- No interest on cash. The video-rule sigma lines sit mostly in cash, so a 2–4% T-bill yield would add a
  couple of points a year. That still doesn't close the gap to SPY.
- One period (2011 or 2016 to 2026), mostly a bull market, and the channel's author designed his rules
  with this history in view. Nothing here is an out-of-sample test of the video's rules.

## The dashboard's own signals (2026-12-15)

The real `SignalEngine` (`web_dashboard/signals/signal_engine.py`) was run the way `jobs_signals.py` runs
it: on the last 126 daily bars (6 months, dividend-adjusted), for every stock in both universes, on every
trading day. That is 334,189 stock-days, 2011–2026. `fundamentals=None`, because no point-in-time
fundamentals exist; the engine treats that as a neutral 0.5.

- `research/backtest/signal_cache.py` computes the labels. Its `--verify` mode recomputes 60 random rows per
  universe from data cut off at that date; all 120 rows were identical, so there is no look-ahead.
- `label_study.py` scores the labels. For each label it reports the return over the next 5/20/60 days minus
  SPY's, and the **spread**: the label's average minus the average of all stocks that day. The t-stat uses
  one spread every 20 trading days, so the 20-day windows don't overlap.

### No large edge in the labels (see "Test power" below for what that rules out)

| Universe | Label | Share of days | Next 20 days vs SPY | Spread vs all stocks | t |
|---|---|---|---|---|---|
| 2015 list, 2016–2026 | BUY | 4% | −0.22% | −0.10% | −0.1 |
| | WATCH | 75% | −0.03% | +0.00% | +1.1 |
| | HOLD | 21% | −0.06% | −0.05% | −1.2 |
| | SELL | 0.2% | −0.75% | −1.22% | +0.1 |
| 2010 list, 2011–2026 | BUY | 4% | −0.07% | −0.12% | +0.3 |
| | WATCH | 74% | +0.05% | +0.01% | −0.3 |
| | HOLD | 21% | −0.01% | −0.03% | −0.7 |
| | SELL | 0.2% | −0.62% | −1.35% | +0.2 |

- **BUY does not beat the other stocks.** It is slightly behind at 20 and 60 days in both universes, beats
  SPY in 48% of cases (the same as any stock), and has a positive spread in only 5 of 11 and 5 of 16 years.
- **SELL is followed by underperformance (−1.2 to −1.35 points over 20 days),** but it fires on 0.2% of
  days (~700 times in 334k) and is not statistically distinguishable from noise.
- **No component helps either** (uptrend, breakout, pullback, timing_ok, the fear levels, momentum).
  The only t-value past 2 is fear HIGH/EXTREME in the 2010 universe (−0.63 points over 20 days, t −3.2);
  in the 2015 universe the same signal gives t −0.9.
- **This measures the price-based part only.** It covers large caps, not micro caps. With fundamentals
  absent, the fundamental score can't push a label either way.

### Following the labels as a portfolio

`signals_core.py` runs the real engine inside `judge.py` every Friday: it buys BUY stocks (highest
confidence first, 10% each, at most 10 at once), holds them while they are BUY or WATCH, and sells on HOLD
or SELL. (`judge.py check` was not run on this one, because the engine makes each run take ~7 minutes. The
cached labels above passed their own look-ahead check, and the strategy only reads `ctx.bars`.)

| Test from | Variant | Return a year | Max DD | Calmar | Trades | Beat SPY over the same days |
|---|---|---|---|---|---|---|
| 2011 | follow the labels | 7.9% | 33.9% | 0.23 | 1,138 | 43% of trades, mean +0.1% |
| 2011 | same, idle cash in SPY | 13.8% | 35.8% | 0.38 | 1,138 | |
| 2011 | SPY, bought and held | 13.2% | 33.7% | 0.39 | | |
| 2016 | follow the labels | 6.9% | 31.0% | 0.22 | 768 | 42% of trades, mean −0.1% |
| 2016 | same, idle cash in SPY | 14.0% | 32.6% | 0.43 | 768 | |
| 2016 | SPY, bought and held | 13.8% | 33.7% | 0.41 | | |

With idle cash in SPY it lands on SPY's numbers. On its own it trails, with the same drawdown as buying
and holding, and its trades are a coin flip against SPY.

### Design problems found on the way

1. **The momentum score barely moves.** 98% of values fall between 0.40 and 0.63, but the rules that use
   it trigger at > 0.65, < 0.35 and < 0.30. So "upgrade WATCH to BUY" and "downgrade HOLD to WATCH" almost
   never fire, and momentum only nudges confidence.
2. **Confidence is mostly a constant.** BUY confidence is 0.53–0.70 with a median of 0.56. SELL is always
   exactly 0.80. Higher-confidence BUYs did no better.
3. **WATCH covers opposite situations.** It is the label both for "uptrend, timing not confirmed" and for
   "downtrend, low risk", so it is 75% of all days and means nothing on its own.
4. **SELL almost never fires** (0.2% of days), because it needs a DOWNTREND with risk ≥ 50, or extreme fear.

### What to do with this

- **Do not present BUY/SELL as advice,** and do not let other features weight them, until a version is
  shown to beat "all stocks that day" with the same `label_study.py` run. Re-run that whenever the
  engine's thresholds change.
- **If the signals are reworked, score each candidate rule here first.** Rules that predicted nothing
  ten years back won't predict anything going forward either. The cheapest win would be to calibrate the
  momentum thresholds to the score's real range (its 5th/95th percentiles are 0.45/0.61).
- **The useful part may be risk, not direction.** Fear HIGH/EXTREME was the only signal with a hint of
  meaning. It is worth retesting on its own as a "reduce position" flag rather than a sell.

### Can a recalibration fix it? No (`recalibrate.py`)

18 candidate rules were built only from fields the engine already computes, using daily cross-sectional
ranks so a threshold means the same in every market: momentum top/bottom deciles, risk-score buckets, the
fear levels, and trend combined with momentum, breakout or pullback. Each was scored on a **discovery** set
(the 2010 list, 2011–2018). Any rule with |t| ≥ 2 there was then checked once on a **holdout** (the 2015
list, 2019–2026).

- Only one rule reached |t| ≥ 2 in discovery: "downtrend + bottom-20% momentum", −0.61 points over 20 days
  (t −2.3). On the holdout it **reversed** to +0.45 (t +2.4). That is noise, not a signal.
- Re-ranking momentum by percentile does nothing (top decile −0.10, t −0.1). The fear and risk buckets
  lean negative in discovery (t −0.8 to −1.4) but never reach significance.
- **Conclusion:** none of the price-based components showed an edge this test can detect (see "Test
  power" below: roughly 11%+ a year). Retuning thresholds is not a way to find a small edge either.

### Production change: the labels now score themselves

`jobs_signals.py` records every label change in `stance_history` (source `signal_engine`: BUY → BULLISH,
SELL → BEARISH; WATCH and HOLD are kept only to end an episode). `jobs_stance_outcomes.py` scores the
directional ones against each ticker's benchmark at 7/30/90 days, on the real watchlist (micro caps
included, which this backtest did not cover). Confidence is stored in metadata, not as the dedupe key, so
its nightly drift does not write a row per ticker per day.

## Test power: what these tests can and cannot see (2026-12-15)

A result of "no edge" only means something if the test could have seen one. It mostly could not.

**The dashboard labels.** Over 20-day windows, the spread between BUY stocks and all stocks has a standard
error of 0.42% (2010 list) and 0.53% (2015 list). So the test only rules out a BUY edge above about
**11–13% a year**. SELL fired on 6–8 independent dates, so its test rules out only an edge above about
50–60% a year: it was effectively untested. The labels did not show a large edge. A small one could still
exist.

**12-1 momentum** (`momentum_core.py`, `momentum_study.py`). This is the best-documented price signal in
finance: hold last year's winners, skipping the last month. It showed nothing:
- 50-stock lists: top minus bottom +0.18%/month (t +0.4) in 2011–2018, −0.06% (t −0.1) in 2019–2026.
- Point-in-time S&P 500 members (`make_sp500.py`): −0.06%/month (t −0.2) and −0.06% (t −0.1).

This fits published work, which finds US large-cap momentum weak since 2009. It is still not proof of
absence, because of the next point.

**Why more stocks did not help** (`power_check.py`). Momentum's monthly top-minus-bottom spread swings by
about 6% whether the universe is 50 or 500 stocks. A real signal tends to pick stocks that move together
(say, all of tech in 2020), so the noise does not average away. With 8 years of monthly data, a signal
like that must be worth about **15% a year** to reach t = 2. Published factor premia are a few percent a
year, which is why academic studies use 50–90 years of data.

**The bench itself works.** A planted signal (the future return plus noise) worth 8% a year was found at
t +5.0, and one worth 14% a year at t +7.3. When a test here shows nothing, it is because the effect is
small next to market noise, not because the code is broken.

**What follows for this project:**
- **Only large edges can be confirmed** from 2011–2026 data on US large caps. Treat "no edge found" as "no
  large edge".
- **To see smaller effects, remove common noise.** Compare a stock with its own sector, or with what its
  market beta predicts, instead of with all stocks. That can cut the noise several-fold. It is the next
  improvement for the bench.
- **The same limit applies to live scoring.** `jobs_stance_outcomes.py` will need many independent calls
  before any source's record means anything. A track record should show its uncertainty (a standard error,
  or "not enough calls yet"), not just an average.

**S&P 500 data caveat.** `make_sp500.py` uses membership from github.com/fja05680/sp500 (MIT) and yfinance
prices, which do not include delisted symbols. Coverage of members is 65% in 2011, 82% in 2019 and 97% in
2026. Bought-out and bankrupt companies are missing, mostly in the early years.

## Congress trades and ETF holdings: event studies (2026-12-15)

Design from GPT-6.3 Astra (asked as an oracle; ~1% of the monthly Cursor budget), implemented by Gemini 4 Neon,
reviewed here. Scripts: `research/backtest/event_study.py` (engine), `congress_study.py`, `etf_study.py`,
`make_event_prices.py`. Data: a read-only export of production (`data/prod/`, gitignored).

**Method.** Each trade or holdings change is an event. Entry is at the close of the first session after it
became public (disclosure date + 1 day; ETF file date + 1 day). Returns run 20 sessions (primary) and 5
(secondary). Abnormal return = the stock's daily return minus beta × SPY, with beta estimated on the 252
sessions before the trade (no look-ahead). Inference: daily residuals of all open events are summed by
calendar day and the calendar is block-bootstrapped (40-day blocks), so overlapping trades and shared market
shocks are not counted as independent. With very few events (under ~10) the interval is degenerate and
means nothing.

### Congress (House and Senate, stock trades by self/spouse/joint, 2023-01 to 2026-10)

59k rows → 13,331 events after the filters, lot collapse and a 28-day cooldown (5,924 purchases,
6,966 sales with prices). Hypotheses were fixed before the run:

| Test | n | 20-day abnormal return | 95% CI |
|---|---|---|---|
| H1: the member picked by a rule frozen on 2025 data, purchases Jan–Oct 2026 | 5 | −3.2% | too few to judge |
| H2: purchases reported within 7 days minus those reported after 30+ days | 68 vs 2,294 | +0.22 pts | −1.8 to +2.2 |
| H3: purchases ≥ $15,001 minus smaller ones | 1,225 vs 4,383 | +0.08 pts | −0.6 to +0.9 |
| Sales (negative = they avoided losses) | 6,966 | −0.10% | −0.7 to +0.4 |
| Suspicion score: top fifth minus bottom fifth (granite3.3:8b, 2025–26 purchases) | 217 vs 167 | +0.98 pts | −0.9 to +3.7 |

- **The selection rule** (≥12 purchases on ≥6 dates in 2025, one in Q4, ≤50 tickers, median lag ≤21 days)
  left only Shelley Moore Capito, with 5 holdout purchases. Nobody else trades often, concentrated and
  promptly enough. The rule stays frozen for a genuine forward test.
- **Nothing reaches significance.** This matches the literature: congressional outperformance found in
  early studies has not held up once trades are dated by when the public could see them.
- **The suspicion score points the right way but is untested in practice.** Only 401 of the 2025–26
  purchases have a granite score (granite mostly scored Trump's and Khanna's trades). Its within-politician
  slope is ~0. It is worth logging prospectively with one fixed model.

### ETF holdings (2026-01 to 2026-12, 11 months)

Fund flows were removed by dividing each holding's share change by that day's median change across the
fund. Decisions = adds or trims of more than 5% that are at least 0.1% of the fund, plus new positions and
exits. ARK funds are pooled; index and thematic funds are controls.

| Group | n | 20-day abnormal return | 95% CI |
|---|---|---|---|
| ARK buys (adds + new positions) | 216 | −1.2% | −3.1 to +0.7 |
| ARK sells | 202 | +0.3% | −1.5 to +3.7 |
| ARK new positions only | 27 | −0.8% | −4.0 to +4.0 |
| Controls: buys | 785 | −0.5% | −3.3 to +2.4 |
| Controls: sells | 719 | −1.8% | −4.1 to −0.1 |

- **Following ARK's buys did not pay** over these 11 months. If anything, they lagged.
- **The control funds' sells** (stocks leaving index and thematic funds) are the only interval excluding
  zero. With about 20 intervals across these two studies, one that barely excludes zero is expected by
  chance, so treat it as a lead to retest, not a finding.
- **The detectable effect is about 2–3 points per trade over 20 days** (standard error ~1%). Eleven months
  cannot show modest skill.

### Data problems found on the way (production)

1. **Congress collection is thin since October 2026.** The hourly fetch uses FMP's free API, which returns
   only the newest 10 trades per chamber per call. The large volumes before came from the manual scraper
   (`scrape_congress_trades`), which has not run since about October.
2. **Trump's 22.5k executive-branch trades have disclosure_date = transaction_date.** His real filings
   come weeks or months later. Anything that treats his trades as public on the trade day is using
   information nobody had. He is excluded here, and not worth following anyway.
3. **Suspicion scores come from 12 different models** with different average levels. Only scores from
   one model are comparable; the studies use granite3.3:8b only.
4. **`etf_holdings_log.market_value` is null on every row.** Weights and shares are logged, values are not.
5. **The signal scan skipped Mondays and scored each ticker 3 times.** Fixed in `c9e7eb32`.

### Congress scraper outage and repair (2026-12-16)

- **Broken from about 2026-11-03 to 2026-12-16.** capitoltrades changed its pages: trade data moved into an
  HTML table (100 rows per page). The embedded Next.js data now holds only a repeating 12-trade "latest"
  widget, which uses `$<id>` references. The old parser mapped 1 trade in 12 and never stopped.
- **Fixed in `e048d692`, `d43deb6e`, `a47a87b4`, `edf226b0`.** The table is now the source. Dates are
  self-calibrated: the table renders in the scraping browser's time zone, which put traded dates one day
  early and "Today" one day late. Bonds are skipped without failing. Pages served without a table are
  retried, then re-fetched in 25-row pieces. "Sept" dates parse. The run fails loudly instead of looping.
  It now runs daily at 04:30 PT with months_back=1.
- **Backfill so far:** disclosures for November went from 79 to 214 and for December from 32 to 450.
  Pages 15 and up (September trades disclosed in October and November) are not collected yet. Runs kept
  stopping on pages served without a table. I first blamed throttling, but that was wrong: the same pages
  failed again after a day's rest. The page fills its table client-side ("Loading trades..."), and
  FlareSolverr returned it before the table about half the time. A probe got 0 of 6 tables without a
  wait and 6 of 6 with `waitInSeconds=5`, which the scraper now sends (2026-12-17). To finish, run once
  with `start_page=15, months_back=3`.
- **The event studies above used data through October 2026**, which the outage does not affect.
