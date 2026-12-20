"""Honesty checks for one judge.py result folder.

    python honesty_report.py turtle_u2015_stocks [more result names...]

Reads results/<name>/summary.json, trades.csv and equity_daily.csv. Missing files or
fields stay n/a; nothing is filled in with a guess.

The shuffle converts each closed trade to a percent of account value on its entry
date, then compounds those percents. Dollar P&L on a flat $10,000 account would
make late, larger losses look worse than they were.
"""
from __future__ import annotations

import argparse
import json
import math
import os
import sys
from typing import Any

import numpy as np
import pandas as pd

HERE = os.path.dirname(os.path.abspath(__file__))
RESULTS = os.path.join(HERE, "results")
NA = "n/a"
SHUFFLE_N = 2000
DEFAULT_SEED = 7


def _is_na(value: Any) -> bool:
    return value == NA or value is None


def load_closed_trades(folder: str) -> pd.DataFrame | None:
    """Closed, non-park trades. None if trades.csv is missing."""
    path = os.path.join(folder, "trades.csv")
    if not os.path.isfile(path):
        return None
    tr = pd.read_csv(path)
    if "tag" in tr.columns:
        tr = tr[tr["tag"] != "park"].copy()
    if "exit_time_utc" in tr.columns:
        exit_txt = tr["exit_time_utc"].astype(str).str.strip()
        closed = tr["exit_time_utc"].notna() & (exit_txt != "") & (exit_txt != "nan")
        tr = tr[closed].copy()
    return tr.reset_index(drop=True)


def load_equity(folder: str) -> pd.DataFrame | None:
    path = os.path.join(folder, "equity_daily.csv")
    if not os.path.isfile(path):
        return None
    eq = pd.read_csv(path)
    if "time_utc" not in eq.columns or "account_value" not in eq.columns:
        return None
    eq = eq.copy()
    eq["time"] = pd.to_datetime(eq["time_utc"])
    eq["account_value"] = pd.to_numeric(eq["account_value"], errors="coerce")
    eq = eq.dropna(subset=["time", "account_value"]).sort_values("time")
    return eq.reset_index(drop=True)


def load_summary(folder: str) -> dict[str, Any] | None:
    path = os.path.join(folder, "summary.json")
    if not os.path.isfile(path):
        return None
    with open(path, encoding="utf-8") as fh:
        data = json.load(fh)
    return data if isinstance(data, dict) else None


def sample_flag(n: int) -> str:
    if n < 30:
        return "first look"
    if n < 100:
        return "thin"
    return "ok"


def profit_factor(nets: pd.Series) -> float | str:
    wins = float(nets[nets > 0].sum())
    losses = float((-nets[nets < 0]).sum())
    if losses == 0:
        return math.inf if wins > 0 else NA
    return wins / losses


def concentration(nets: pd.Series) -> dict[str, Any]:
    """Profit with the best 5 trades removed, and with the best 5% removed."""
    n = int(len(nets))
    if n == 0:
        return {"n": 0, "top5": NA, "top5pct": NA}
    total = float(nets.sum())
    ranked = nets.sort_values(ascending=False)

    def _cut(k: int) -> dict[str, Any]:
        k = min(max(k, 0), n)
        removed = float(ranked.iloc[:k].sum()) if k else 0.0
        remaining = total - removed
        return {
            "dropped": k,
            "removed_usd": removed,
            "remaining_usd": remaining,
            "carried": bool(total > 0 and remaining <= 0),
        }

    return {
        "n": n,
        "total_usd": total,
        "top5": _cut(min(5, n)),
        "top5pct": _cut(max(1, math.ceil(0.05 * n))),
    }


def trade_percents(trades: pd.DataFrame, equity: pd.DataFrame) -> pd.Series | None:
    """Each closed trade as net_result_usd / account value on its entry date."""
    if trades.empty:
        return pd.Series(dtype="float64")
    left = trades.copy()
    left["_ord"] = np.arange(len(left))
    left["entry_time"] = pd.to_datetime(left["entry_time_utc"])
    left = left.sort_values("entry_time")
    right = equity[["time", "account_value"]].rename(columns={"time": "entry_time"})
    merged = pd.merge_asof(left, right, on="entry_time", direction="backward")
    if merged["account_value"].isna().any() or (merged["account_value"] <= 0).any():
        return None
    merged = merged.sort_values("_ord")
    pct = merged["net_result_usd"].astype(float) / merged["account_value"].astype(float)
    pct.index = trades.index
    return pct


def path_max_drawdown(percents: np.ndarray) -> tuple[float, float]:
    equity = 1.0
    peak = 1.0
    max_dd = 0.0
    for raw in percents:
        equity *= 1.0 + float(raw)
        if equity > peak:
            peak = equity
        if peak > 0:
            dd = (peak - equity) / peak
            if dd > max_dd:
                max_dd = dd
        if equity <= 0:
            return 1.0, 0.0
    return max_dd, equity


def shuffle_drawdowns(
    percents: np.ndarray,
    *,
    n_shuffles: int = SHUFFLE_N,
    seed: int = DEFAULT_SEED,
) -> dict[str, Any]:
    rng = np.random.default_rng(seed)
    dds = np.empty(n_shuffles, dtype="float64")
    lose_20 = 0
    lose_50 = 0
    for i in range(n_shuffles):
        dd, _end_eq = path_max_drawdown(rng.permutation(percents))
        dds[i] = dd
        if dd >= 0.20:
            lose_20 += 1
        if dd >= 0.50:
            lose_50 += 1
    actual_dd, _actual_end = path_max_drawdown(percents)
    return {
        "n_shuffles": n_shuffles,
        "seed": seed,
        "median_max_drawdown": float(np.median(dds)),
        "p95_max_drawdown": float(np.percentile(dds, 95)),
        "share_lose_20": lose_20 / n_shuffles,
        "share_lose_50": lose_50 / n_shuffles,
        "actual_max_drawdown": actual_dd,
    }


def losing_streak(trades: pd.DataFrame, percents: pd.Series | None) -> dict[str, Any]:
    """Longest consecutive losing closed trades, in exit-time order."""
    empty = {
        "length": 0,
        "compounded_pct": 0.0 if percents is not None else NA,
        "recovery_trades": 0,
        "recovered": True if percents is not None else NA,
    }
    if trades.empty:
        return empty
    ordered = trades.copy()
    ordered["exit_time"] = pd.to_datetime(ordered["exit_time_utc"])
    ordered["entry_time"] = pd.to_datetime(ordered["entry_time_utc"])
    sort_cols = ["exit_time", "entry_time"]
    if "id" in ordered.columns:
        sort_cols.append("id")
    ordered = ordered.sort_values(sort_cols)
    nets = ordered["net_result_usd"].astype(float).to_numpy()
    pcts = None if percents is None else percents.reindex(ordered.index).astype(float).to_numpy()

    best_len = 0
    best_start = 0
    cur_len = 0
    cur_start = 0
    for i, net in enumerate(nets):
        if net < 0:
            if cur_len == 0:
                cur_start = i
            cur_len += 1
            if cur_len > best_len:
                best_len = cur_len
                best_start = cur_start
        else:
            cur_len = 0

    if best_len == 0:
        return empty

    compounded: float | str = NA
    recovered: bool | str = NA
    recovery_trades: int | str = NA
    if pcts is not None:
        eq = 1.0
        for p in pcts[best_start : best_start + best_len]:
            eq *= 1.0 + float(p)
        compounded = eq - 1.0
        rec_eq = eq
        steps = 0
        recovered = False
        for p in pcts[best_start + best_len :]:
            rec_eq *= 1.0 + float(p)
            steps += 1
            if rec_eq >= 1.0:
                recovered = True
                break
        recovery_trades = steps if recovered else "did not recover"
    return {
        "length": best_len,
        "compounded_pct": compounded,
        "recovery_trades": recovery_trades,
        "recovered": recovered,
        "start_exit": str(ordered.iloc[best_start]["exit_time_utc"]),
    }


def year_rows(summary: dict[str, Any] | None) -> list[dict[str, Any]] | str:
    if not summary or "by_year" not in summary:
        return NA
    rows: list[dict[str, Any]] = []
    start_cash = 10000.0
    overall = summary.get("overall") or {}
    if isinstance(overall, dict) and overall.get("end_value") and overall.get("total_return") is not None:
        try:
            start_cash = float(overall["end_value"]) / (1.0 + float(overall["total_return"]))
        except (TypeError, ValueError, ZeroDivisionError):
            start_cash = 10000.0
    prev_end = start_cash
    for raw in summary["by_year"]:
        end_value = raw.get("end_value")
        year_return: float | str = NA
        lost = False
        if end_value is not None and prev_end:
            year_return = float(end_value) / float(prev_end) - 1.0
            lost = year_return < 0
        rows.append(
            {
                "year": raw.get("year", NA),
                "end_value": end_value if end_value is not None else NA,
                "year_return": year_return,
                "cagr_from_start": raw.get("cagr", NA),
                "max_drawdown": raw.get("max_drawdown", NA),
                "trades_from_start": raw.get("trades", NA),
                "lost_money": lost,
            }
        )
        if end_value is not None:
            prev_end = float(end_value)
    return rows


def spy_block(trades: pd.DataFrame | None) -> dict[str, Any] | str:
    spy_path = os.path.join(HERE, "data", "SPY_D1.csv")
    if trades is None or trades.empty or not os.path.isfile(spy_path):
        return NA
    try:
        from trade_edge import add_spy_excess, edge_summary, spy_close
    except ImportError:
        return NA
    try:
        scored = add_spy_excess(trades, spy_close())
        if scored["excess"].isna().all():
            return NA
        return edge_summary(scored)
    except (OSError, ValueError, KeyError):
        return NA


def build_report(
    folder: str, *, seed: int = DEFAULT_SEED, n_shuffles: int = SHUFFLE_N
) -> dict[str, Any]:
    summary = load_summary(folder)
    trades = load_closed_trades(folder)
    equity = load_equity(folder)
    report: dict[str, Any] = {
        "folder": os.path.basename(os.path.normpath(folder)),
        "sample": NA,
        "years": year_rows(summary),
        "profit_factor": NA,
        "excess_vs_spy": NA,
        "concentration": NA,
        "shuffle": NA,
        "losing_streak": NA,
    }
    if trades is None:
        return report

    n = int(len(trades))
    report["sample"] = {"trades": n, "flag": sample_flag(n)}
    nets = (
        trades["net_result_usd"].astype(float)
        if n and "net_result_usd" in trades.columns
        else None
    )
    if nets is not None:
        report["profit_factor"] = profit_factor(nets)
        report["concentration"] = concentration(nets)
    report["excess_vs_spy"] = spy_block(trades)

    percents = None
    if equity is not None and nets is not None:
        percents = trade_percents(trades, equity)
    if percents is None:
        report["shuffle"] = NA
        report["losing_streak"] = losing_streak(trades, None) if n else NA
    else:
        report["shuffle"] = shuffle_drawdowns(
            percents.to_numpy(dtype="float64"), n_shuffles=n_shuffles, seed=seed
        )
        report["losing_streak"] = losing_streak(trades, percents)
    return report


def _fmt_pct(value: Any, signed: bool = False) -> str:
    if _is_na(value) or isinstance(value, str):
        return NA
    if isinstance(value, float) and math.isinf(value):
        return "inf"
    return f"{value:+.1%}" if signed else f"{value:.1%}"


def _fmt_num(value: Any) -> str:
    if _is_na(value) or isinstance(value, str):
        return NA
    if isinstance(value, float) and math.isinf(value):
        return "inf"
    return f"{value:.2f}"


def print_report(report: dict[str, Any]) -> None:
    print(f"\n=== {report['folder']}")
    sample = report["sample"]
    if _is_na(sample):
        print("Sample   : n/a")
    else:
        print(f"Sample   : {sample['trades']} closed trades  ({sample['flag']})")

    years = report["years"]
    if _is_na(years):
        print("Years    : n/a")
    else:
        losers = [r for r in years if r.get("lost_money")]
        if losers:
            bits = ", ".join(f"{r['year']} {_fmt_pct(r['year_return'], True)}" for r in losers)
            print(f"Years    : lost money in {bits}")
        else:
            print("Years    : no losing calendar year in the table")
        print("  year    end $     year     from start CAGR   max DD   trades")
        for r in years:
            end = r["end_value"]
            end_txt = f"{end:8,.0f}" if isinstance(end, (int, float)) else f"{NA:>8}"
            print(
                f"  {r['year']}  {end_txt}  {_fmt_pct(r['year_return'], True):>7}  "
                f"{_fmt_pct(r['cagr_from_start'], True):>16}  {_fmt_pct(r['max_drawdown']):>7}  "
                f"{r['trades_from_start']}"
            )

    print(f"PF       : {_fmt_num(report['profit_factor'])}")

    edge = report["excess_vs_spy"]
    if _is_na(edge):
        print("vs SPY   : n/a")
    else:
        print(
            f"vs SPY   : median excess {_fmt_pct(edge['excess_median'], True)}   "
            f"mean {_fmt_pct(edge['excess_mean'], True)}   "
            f"beat SPY in {edge['beat_spy_share']:.0%} of trades"
        )

    conc = report["concentration"]
    if _is_na(conc):
        print("Top 5    : n/a")
        print("Top 5%   : n/a")
    else:
        for label, key in (("Top 5    ", "top5"), ("Top 5%   ", "top5pct")):
            cut = conc[key]
            carried = "  CARRIED by those trades" if cut["carried"] else ""
            print(f"{label}: drop {cut['dropped']}  remaining ${cut['remaining_usd']:,.0f}{carried}")

    sh = report["shuffle"]
    if _is_na(sh):
        print("Shuffle  : n/a")
    else:
        print(f"Shuffle  : {sh['n_shuffles']} compounded percent paths, seed {sh['seed']}")
        print(
            f"           actual DD {_fmt_pct(sh['actual_max_drawdown'])}   "
            f"median {_fmt_pct(sh['median_max_drawdown'])}   "
            f"p95 {_fmt_pct(sh['p95_max_drawdown'])}"
        )
        print(
            f"           lose 20% in {sh['share_lose_20']:.0%} of paths   "
            f"lose 50% in {sh['share_lose_50']:.0%}"
        )

    streak = report["losing_streak"]
    if _is_na(streak):
        print("Streak   : n/a")
    else:
        rec = streak["recovery_trades"]
        rec_txt = rec if isinstance(rec, str) else f"{rec} trades"
        print(
            f"Streak   : {streak['length']} losses   "
            f"compounded {_fmt_pct(streak['compounded_pct'], True)}   "
            f"recover {rec_txt}"
        )


def resolve_folder(name: str) -> str:
    if os.path.isdir(name):
        return name
    return os.path.join(RESULTS, name)


def json_ready(value: Any) -> Any:
    if isinstance(value, float) and math.isinf(value):
        return "inf"
    if isinstance(value, dict):
        return {k: json_ready(v) for k, v in value.items()}
    if isinstance(value, list):
        return [json_ready(v) for v in value]
    return value


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("names", nargs="+", help="result folder name or path")
    parser.add_argument("--seed", type=int, default=DEFAULT_SEED)
    parser.add_argument("--shuffles", type=int, default=SHUFFLE_N)
    args = parser.parse_args(argv)
    for name in args.names:
        folder = resolve_folder(name)
        if not os.path.isdir(folder):
            print(f"Missing  : {folder}")
            return 1
        report = build_report(folder, seed=args.seed, n_shuffles=args.shuffles)
        print_report(report)
        out = os.path.join(folder, "honesty.json")
        with open(out, "w", encoding="utf-8") as fh:
            json.dump(json_ready(report), fh, indent=1)
        print(f"Wrote    : {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
