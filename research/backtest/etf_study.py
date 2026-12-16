"""ETF holdings disclosure event study (offline research).

Run from ``research/backtest/`` with the repo venv:
    ..\\..\\venv\\Scripts\\python.exe etf_study.py

Writes a compact report to ``results/etf_study.txt`` and prints it to stdout.
"""

from __future__ import annotations

import os
import re
from collections import Counter
from typing import Any

import numpy as np
import pandas as pd

from event_study import (
    calendar_bootstrap,
    event_residuals_with_reason,
    load_spy_returns,
)

HERE = os.path.dirname(os.path.abspath(__file__))
PROD_DIR = os.path.join(HERE, "data", "prod")
RESULTS_DIR = os.path.join(HERE, "results")

HOLDINGS_CSV = os.path.join(PROD_DIR, "etf_holdings.csv")
OUTPUT_TXT = os.path.join(RESULTS_DIR, "etf_study.txt")

ARK_FUNDS = {"ARKK", "ARKW", "ARKQ", "ARKF", "ARKG", "ARKX"}
_EQUITY_TICKER_RE = re.compile(r"^[A-Z][A-Z0-9.\-]{0,9}$")
_NON_EQUITY_EXACT = {"USD", "CASH"}


def _fmt_pct(val: float) -> str:
    if val is None or np.isnan(val):
        return "   nan"
    return f"{val * 100:+6.2f}%"


def _fmt_boot(label: str, events: list[dict[str, Any]], boot: dict[str, Any]) -> str:
    n = boot["n"]
    if n == 0:
        return f"  {label:<32} n=    0  (no events)"
    mean_raw = float(np.mean([e["raw"] for e in events]))
    mean_ex = float(np.mean([e["excess_spy"] for e in events]))
    return (
        f"  {label:<32} n={n:5d}  raw={_fmt_pct(mean_raw)}  ex_spy={_fmt_pct(mean_ex)}  "
        f"resid={_fmt_pct(boot['mean'])}  95%CI=[{_fmt_pct(boot['lo'])}, {_fmt_pct(boot['hi'])}]  "
        f"se={_fmt_pct(boot['se'])}"
    )


def extract_fund_events(
    df_group: pd.DataFrame,
) -> tuple[pd.DataFrame, dict[str, int]]:
    """Extract flow-adjusted decision events for all funds in ``df_group``."""
    stats = {
        "funds": 0,
        "snapshot_pairs_total": 0,
        "pairs_gap_gt_4d": 0,
        "pairs_incomplete_lt_80pct": 0,
        "pairs_lt_5_continuing": 0,
        "pairs_used": 0,
        "raw_add": 0,
        "raw_trim": 0,
        "raw_new": 0,
        "raw_exit": 0,
    }
    records: list[dict[str, Any]] = []

    for fund, g in df_group.groupby("etf_ticker", sort=True):
        stats["funds"] += 1
        shares_piv = g.pivot(index="date", columns="holding_ticker", values="shares_held").sort_index()
        weight_piv = g.pivot(index="date", columns="holding_ticker", values="weight_percent").reindex(
            index=shares_piv.index, columns=shares_piv.columns
        )
        has_mv = g["market_value"].notna().any()
        mv_piv = (
            g.pivot(index="date", columns="holding_ticker", values="market_value").reindex(
                index=shares_piv.index, columns=shares_piv.columns
            )
            if has_mv
            else None
        )

        dates = list(shares_piv.index)
        for i in range(1, len(dates)):
            d0, d1 = dates[i - 1], dates[i]
            stats["snapshot_pairs_total"] += 1
            if (d1 - d0).days > 4:
                stats["pairs_gap_gt_4d"] += 1
                continue

            s0 = shares_piv.iloc[i - 1]
            s1 = shares_piv.iloc[i]
            w0 = weight_piv.iloc[i - 1]
            w1 = weight_piv.iloc[i]

            held0 = s0.notna() & (s0 > 0)
            held1 = s1.notna() & (s1 > 0)
            n0 = int(held0.sum())
            n1 = int(held1.sum())
            both = held0 & held1
            n_both = int(both.sum())

            if n0 == 0 or n1 == 0 or n_both < 0.80 * n0 or n_both < 0.80 * n1:
                stats["pairs_incomplete_lt_80pct"] += 1
                continue

            if n_both < 5:
                stats["pairs_lt_5_continuing"] += 1
                continue

            ratios = s1[both] / s0[both]
            flow = float(ratios.median())
            if not np.isfinite(flow) or flow <= 0.0:
                stats["pairs_lt_5_continuing"] += 1
                continue

            stats["pairs_used"] += 1

            # Determine whether market_value is usable on d1, else use weight_percent
            use_mv_d1 = False
            nav_d1 = 0.0
            mv1 = None
            if mv_piv is not None:
                mv1 = mv_piv.iloc[i]
                nav_d1 = float(mv1[held1].sum(skipna=True))
                use_mv_d1 = np.isfinite(nav_d1) and nav_d1 > 0.0

            # Continuing names: add / trim
            norm = ratios / flow
            for ticker, norm_val in norm.items():
                if not (norm_val >= 1.05 or norm_val <= 0.95):
                    continue
                sh0 = float(s0[ticker])
                sh1 = float(s1[ticker])
                delta_sh = sh1 - sh0 * flow

                if use_mv_d1 and mv1 is not None and pd.notna(mv1[ticker]) and float(mv1[ticker]) > 0:
                    price_d1 = float(mv1[ticker]) / sh1
                    signed_val = delta_sh * price_d1
                    pct_nav = abs(signed_val) / nav_d1 * 100.0
                else:
                    wt1 = w1[ticker]
                    if pd.isna(wt1) or float(wt1) <= 0.0:
                        continue
                    # Algebraically identical: |sh1 - sh0*flow| * (mv1/sh1) / NAV
                    #   = |sh1 - sh0*flow| / sh1 * weight_percent_d1 (in % of NAV)
                    signed_val = (delta_sh / sh1) * float(wt1)
                    pct_nav = abs(signed_val)

                if pct_nav < 0.10:
                    continue

                if norm_val >= 1.05:
                    stats["raw_add"] += 1
                    records.append(
                        {
                            "etf_ticker": fund,
                            "ticker": ticker,
                            "d1": d1,
                            "event_type": "add",
                            "direction": "buy",
                            "signed_val": abs(signed_val),
                        }
                    )
                else:
                    stats["raw_trim"] += 1
                    records.append(
                        {
                            "etf_ticker": fund,
                            "ticker": ticker,
                            "d1": d1,
                            "event_type": "trim",
                            "direction": "sell",
                            "signed_val": -abs(signed_val),
                        }
                    )

            # New positions: held d1 not d0 with weight_percent_d1 >= 0.10
            new_mask = held1 & ~held0
            for ticker in s1.index[new_mask]:
                wt1 = w1[ticker]
                if pd.isna(wt1) or float(wt1) < 0.10:
                    continue
                if use_mv_d1 and mv1 is not None and pd.notna(mv1[ticker]) and float(mv1[ticker]) > 0:
                    signed_val = float(mv1[ticker])
                else:
                    signed_val = float(wt1)
                stats["raw_new"] += 1
                records.append(
                    {
                        "etf_ticker": fund,
                        "ticker": ticker,
                        "d1": d1,
                        "event_type": "new",
                        "direction": "buy",
                        "signed_val": abs(signed_val),
                    }
                )

            # Exits: held d0 not d1 with weight_percent_d0 >= 0.10 (d1 complete by pair check)
            exit_mask = held0 & ~held1
            for ticker in s0.index[exit_mask]:
                wt0 = w0[ticker]
                if pd.isna(wt0) or float(wt0) < 0.10:
                    continue
                signed_val = -float(wt0)
                if mv_piv is not None:
                    mv0 = mv_piv.iloc[i - 1]
                    if pd.notna(mv0[ticker]) and float(mv0[ticker]) > 0:
                        signed_val = -float(mv0[ticker])
                stats["raw_exit"] += 1
                records.append(
                    {
                        "etf_ticker": fund,
                        "ticker": ticker,
                        "d1": d1,
                        "event_type": "exit",
                        "direction": "sell",
                        "signed_val": signed_val,
                    }
                )

    return pd.DataFrame(records), stats


def collapse_and_cooldown(
    raw_events: pd.DataFrame,
    cooldown_days: int = 10,
) -> tuple[pd.DataFrame, dict[str, int]]:
    """Collapse across funds by (ticker, d1), drop conflicting signs, apply cooldown."""
    cstats = {
        "raw_fund_events": len(raw_events),
        "conflicting_keys_dropped": 0,
        "after_collapse": 0,
        "cooldown_dropped": 0,
        "after_cooldown": 0,
    }
    if raw_events.empty:
        return pd.DataFrame(columns=["ticker", "d1", "direction", "signed_val", "has_new"]), cstats

    collapsed_rows: list[dict[str, Any]] = []
    for (ticker, d1), g in raw_events.groupby(["ticker", "d1"], sort=True):
        has_pos = bool((g["signed_val"] > 0).any())
        has_neg = bool((g["signed_val"] < 0).any())
        if has_pos and has_neg:
            cstats["conflicting_keys_dropped"] += 1
            continue
        total_val = float(g["signed_val"].sum())
        if total_val == 0.0:
            cstats["conflicting_keys_dropped"] += 1
            continue
        direction = "buy" if total_val > 0 else "sell"
        has_new = bool((g["event_type"] == "new").any())
        collapsed_rows.append(
            {
                "ticker": ticker,
                "d1": d1,
                "direction": direction,
                "signed_val": total_val,
                "has_new": has_new,
            }
        )

    col_df = pd.DataFrame(collapsed_rows)
    cstats["after_collapse"] = len(col_df)
    if col_df.empty:
        return col_df, cstats

    col_df = col_df.sort_values(["ticker", "direction", "d1"], kind="mergesort")
    keep_mask = np.zeros(len(col_df), dtype=bool)
    last_kept: dict[tuple[str, str], pd.Timestamp] = {}

    for idx, row in enumerate(col_df.itertuples(index=False)):
        key = (row.ticker, row.direction)
        prev = last_kept.get(key)
        if prev is not None and (row.d1 - prev).days <= cooldown_days:
            continue
        keep_mask[idx] = True
        last_kept[key] = row.d1

    kept_df = col_df.loc[keep_mask].copy()
    cstats["cooldown_dropped"] = len(col_df) - len(kept_df)
    cstats["after_cooldown"] = len(kept_df)
    return kept_df, cstats


def attach_residuals(
    events: pd.DataFrame,
    spy_ret: pd.Series,
    horizon: int,
) -> tuple[list[dict[str, Any]], Counter]:
    """Compute event_residuals for each ETF decision event (entry = d1 + 1d, est_end = d1)."""
    kept: list[dict[str, Any]] = []
    drops: Counter = Counter()
    one_day = pd.Timedelta(days=1)

    for row in events.itertuples(index=False):
        res, reason = event_residuals_with_reason(
            ticker=row.ticker,
            est_end=row.d1,
            entry=row.d1 + one_day,
            horizon=horizon,
            spy_ret=spy_ret,
        )
        if res is None:
            drops[reason or "unknown"] += 1
            continue
        kept.append(
            {
                "ticker": row.ticker,
                "d1": row.d1,
                "direction": row.direction,
                "has_new": row.has_new,
                **res,
            }
        )
    return kept, drops


def run_group(
    name: str,
    df_group: pd.DataFrame,
    spy_ret: pd.Series,
) -> list[str]:
    """Run full ETF event-study pipeline for one fund group (ARK or Controls)."""
    lines: list[str] = []
    lines.append(f"\n{'=' * 88}")
    lines.append(f"GROUP: {name}")
    lines.append(f"{'=' * 88}")

    raw_events, fstats = extract_fund_events(df_group)
    lines.append(f"  Funds in group:                  {fstats['funds']:7d}")
    lines.append(f"  Consecutive snapshot pairs:      {fstats['snapshot_pairs_total']:7d}")
    lines.append(f"    Dropped (gap > 4d):            {fstats['pairs_gap_gt_4d']:7d}")
    lines.append(f"    Dropped (incomplete < 80%):    {fstats['pairs_incomplete_lt_80pct']:7d}")
    lines.append(f"    Dropped (< 5 continuing):      {fstats['pairs_lt_5_continuing']:7d}")
    lines.append(f"    Pairs used:                    {fstats['pairs_used']:7d}")
    lines.append(
        f"  Raw fund-level events:           {len(raw_events):7d} "
        f"(add={fstats['raw_add']}, trim={fstats['raw_trim']}, "
        f"new={fstats['raw_new']}, exit={fstats['raw_exit']})"
    )

    events, cstats = collapse_and_cooldown(raw_events, cooldown_days=10)
    lines.append(
        f"  After fund collapse (ticker,d1): {cstats['after_collapse']:7d} "
        f"(dropped {cstats['conflicting_keys_dropped']} conflicting keys)"
    )
    lines.append(
        f"  After 10-day cooldown:           {cstats['after_cooldown']:7d} "
        f"(dropped {cstats['cooldown_dropped']})"
    )
    if not events.empty:
        n_buy = int((events["direction"] == "buy").sum())
        n_sell = int((events["direction"] == "sell").sum())
        n_new = int(((events["direction"] == "buy") & events["has_new"]).sum())
        lines.append(f"    Buys: {n_buy:5d} (of which new positions: {n_new:5d})   Sells: {n_sell:5d}")

    ev_20, drops_20 = attach_residuals(events, spy_ret, horizon=20)
    ev_5, drops_5 = attach_residuals(events, spy_ret, horizon=5)

    lines.append(
        f"  Price coverage (H=20): kept={len(ev_20):5d}  "
        f"no_price_file={drops_20['no_price_file']:5d}  "
        f"short_estimation={drops_20['short_estimation']:5d}  "
        f"not_mature={drops_20['not_mature']:5d}"
    )
    lines.append(
        f"  Price coverage (H=5):  kept={len(ev_5):5d}  "
        f"no_price_file={drops_5['no_price_file']:5d}  "
        f"short_estimation={drops_5['short_estimation']:5d}  "
        f"not_mature={drops_5['not_mature']:5d}"
    )

    for label_h, ev_list in [("PRIMARY (H=20, entry = d1 + 1d)", ev_20), ("SECONDARY (H=5, entry = d1 + 1d)", ev_5)]:
        buys = [e for e in ev_list if e["direction"] == "buy"]
        sells = [e for e in ev_list if e["direction"] == "sell"]
        new_pos = [e for e in buys if e["has_new"]]
        lines.append(f"\n  -- {label_h} --")
        lines.append(_fmt_boot(f"{name} pooled buys", buys, calendar_bootstrap(buys)))
        lines.append(_fmt_boot(f"{name} pooled sells", sells, calendar_bootstrap(sells)))
        lines.append(_fmt_boot(f"{name} new positions only", new_pos, calendar_bootstrap(new_pos)))

    return lines


def main() -> None:
    lines: list[str] = []

    def out(msg: str = "") -> None:
        lines.append(msg)

    out("=" * 88)
    out("ETF HOLDINGS DISCLOSURE EVENT STUDY")
    out("=" * 88)

    raw = pd.read_csv(HOLDINGS_CSV, low_memory=False)
    out("\n1. DATA LOADING & CLEANING")
    out(f"  Raw rows loaded:                 {len(raw):7d}")

    df = raw.copy()
    df["etf_ticker"] = df["etf_ticker"].astype(str).str.strip().str.upper()
    df["holding_ticker"] = df["holding_ticker"].astype(str).str.strip().str.upper()
    df["date"] = pd.to_datetime(df["date"], errors="coerce")
    df["shares_held"] = pd.to_numeric(df["shares_held"], errors="coerce")
    df["weight_percent"] = pd.to_numeric(df["weight_percent"], errors="coerce")
    df["market_value"] = pd.to_numeric(df["market_value"], errors="coerce")

    valid_ticker = df["holding_ticker"].map(
        lambda t: bool(_EQUITY_TICKER_RE.match(t)) and t not in _NON_EQUITY_EXACT
    )
    df = df[valid_ticker].copy()
    out(f"  After equity-like ticker filter: {len(df):7d}")

    df = df[df["date"].notna() & df["shares_held"].notna() & (df["shares_held"] > 0)].copy()
    out(f"  After valid date & shares > 0:   {len(df):7d}")

    mv_present = int(df["market_value"].notna().sum())
    if mv_present == 0:
        out(
            "  Note: market_value is null on all rows; traded value as % of NAV uses "
            "algebraically equivalent |shares_d1 - shares_d0*flow| / shares_d1 * weight_percent_d1."
        )
    else:
        out(f"  Rows with market_value populated: {mv_present}")

    ark_df = df[df["etf_ticker"].isin(ARK_FUNDS)].copy()
    ctrl_df = df[~df["etf_ticker"].isin(ARK_FUNDS)].copy()
    out(f"  ARK active funds rows:           {len(ark_df):7d}  ({sorted(ark_df['etf_ticker'].unique())})")
    out(f"  Control funds rows:              {len(ctrl_df):7d}  ({len(ctrl_df['etf_ticker'].unique())} funds)")

    spy_ret = load_spy_returns()
    lines.extend(run_group("ARK", ark_df, spy_ret))
    lines.extend(run_group("CONTROLS", ctrl_df, spy_ret))

    report = "\n".join(lines) + "\n"
    os.makedirs(RESULTS_DIR, exist_ok=True)
    with open(OUTPUT_TXT, "w", encoding="utf-8") as f:
        f.write(report)
    print(report, end="")


if __name__ == "__main__":
    main()
