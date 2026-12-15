# Backtests of strategies from the Revelio Trading channel (2026-12-15)

Revelio Trading (youtube.com/@RevelioTrading) is a YouTube channel that tests other traders' strategies,
often with AI agents. This page records what we took from it, what we tested and what we learned, so the
same ground does not have to be covered again. The code and how to rerun it are in `research/backtest/`.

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
