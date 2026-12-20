# BacktestAI: what we took for the research bench (2026-12-20)

BacktestAI (youtube.com/@backtestai_io and https://backtestai.io/) is a product channel for a
no-code MT5 backtester. Wick, its agent, turns a plain-language idea into an Expert Advisor,
tests it on tick data, and reports the result. This page records what we took from the
channel and the site, and what we left, so the same ground does not have to be covered again.
The code lives in `research/backtest/`. Earlier strategy tests are in
`docs/research/REVELIO_TRADING_BACKTESTS.md`.

Transcripts were fetched with `ytcap` from the separate `C:\Projects\ytcap` project.

## What the channel and site offer

- **Lab / Wick.** Describe a strategy, approve a plan, compile an EA, test on MT5 ticks.
- **Studio.** Candle-by-candle replay, journal, Wick Watcher.
- **Prop-firm simulator.** Replay a finished test from every start day under challenge rules.
- **Reading a test** (docs): net result, max drawdown, profit factor, win rate, trade count,
  years apart, 2,000 reshuffles of the same trades for drawdown luck, chance of losing 20% or
  50%, test-on-chart. `n/a` is never replaced with a guess.
- **Videos.** Almost every case study is the London / Asian-range breakout on gold. Useful
  process moments: unseen-years check (Gemini run: in-sample PF 1.26, unseen PF 1.08, verdict
  did not hold); year-by-year split (Astra +31.7% overall, 2025 a losing year); five best
  trades carrying a 49-trade result; Wick adding a trend filter the prompt never asked for.

## What we already had

`research/backtest/` already had look-ahead `check`, point-in-time universes, `trade_edge.py`
versus SPY, discovery/holdout on signal studies, and `power_check.py`. `judge.py` already
writes `summary.json` `by_year`, `trades.csv` and `equity_daily.csv`.

## What we took

Process, not the gold/MT5 product:

1. **Honesty report** (`honesty_report.py`) after a `judge.py` run: sample-size flag, calendar
   year returns, profit factor, excess vs SPY, concentration, shuffled drawdown, losing streak.
2. **Concentration in two cuts.** Top 5 trades (small samples) and top 5% (`ceil(0.05 * n)`),
   so a 200-trade run drops 10 trades.
3. **Shuffle on percents, not dollars.** Each closed trade becomes
   `net_result_usd / equity_at_entry` from `equity_daily.csv`, then 2,000 paths compound those
   percents. Dollar P&L on a flat $10,000 account would put late, larger losses against an
   early small balance.
4. **Later-start pass.** `run_all.py --later 2019-01-01` starts a new account on that date and
   writes `results/later_2019-01-01/`. For Turtle and sigma the rules came from videos, so this
   is a later-period robustness check, not a fitted-parameter out-of-sample test.
5. **Missing stays missing.** Absent files or fields print `n/a`.

## What we left

- London breakout on gold, Expert Advisors, MQL5, prop-challenge pass rates, Studio replay.
- Community listings that quote "best of 4 tests" or a Sharpe on a few dozen trades.
- Dashboard pages, scheduler jobs, tick data, Phase J event backtests.
- Letting an LLM draft strategies. If that ever happens, the report should list every rule
  the model added that the prompt did not ask for, and score the strategy with and without it.

## Smoke results (2026-12-20)

`honesty_report.py` on the existing full-period result folders. Closed trades only
(open-at-end rows dropped). Shuffle uses entry-date percents, seed 7, 2,000 paths.

| Result | Closed trades | PF | Losing years | Top 5 remaining | Top 5% remaining | Beat SPY | Longest loss streak |
|---|---|---|---|---|---|---|---|
| `turtle_u2015_stocks` | 1,049 | 1.37 | 2018 −6.4%, 2022 −4.3% | $10,030 | **−$12,506 (carried)** | 33% | 16 losses, −5.6%, recover 42 trades |
| `signals_u2015` | 763 | 1.49 | 2018 −0.2%, 2020 −12.7%, 2022 −14.6% | $7,467 | **−$2,759 (carried)** | 42% | 10 losses, −5.3%, recover 19 trades |

On both runs the top 5 trades do **not** carry the profit; the top 5% **does**. That is why
the 5% cut exists. Excess vs SPY matches `trade_edge.py` on the closed-trade subset of Turtle
(median −2.1%, beat SPY in 33%). The shuffle's actual compounded-percent drawdown is milder
than `judge.py`'s mark-to-market max DD (Turtle 14.4% vs 19.6%) because the shuffle treats
trades as sequential and ignores overlapping positions.
