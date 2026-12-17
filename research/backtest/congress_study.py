"""Congressional stock disclosure event study (offline research).

Run from ``research/backtest/`` with the repo venv:
    ..\\..\\venv\\Scripts\\python.exe congress_study.py

Writes a compact report to ``results/congress_study.txt`` and prints it to stdout.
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
    contrast_bootstrap,
    event_residuals_with_reason,
    load_spy_returns,
)

HERE = os.path.dirname(os.path.abspath(__file__))
PROD_DIR = os.path.join(HERE, "data", "prod")
RESULTS_DIR = os.path.join(HERE, "results")

TRADES_CSV = os.path.join(PROD_DIR, "congress_trades.csv")
ANALYSIS_CSV = os.path.join(PROD_DIR, "congress_analysis.csv")
OUTPUT_TXT = os.path.join(RESULTS_DIR, "congress_study.txt")

ALL_START = pd.Timestamp("2023-01-01")
ALL_END = pd.Timestamp("2026-10-31")
SEL_START = pd.Timestamp("2025-01-01")
SEL_END = pd.Timestamp("2025-12-31")
Q4_START = pd.Timestamp("2025-10-01")
HOLDOUT_START = pd.Timestamp("2026-01-01")
HOLDOUT_END = pd.Timestamp("2026-10-31")
CONFLICT_START = pd.Timestamp("2025-01-01")
CONFLICT_END = pd.Timestamp("2026-10-31")
LATE_FILING_DAYS = 45

_FIRST_NUM_RE = re.compile(r"(\d[\d,]*)")


def parse_amount_lower_bound(raw: Any) -> float:
    """Remove spaces and parse the first integer in an amount range string."""
    if raw is None or (isinstance(raw, float) and np.isnan(raw)):
        return float("nan")
    cleaned = str(raw).replace(" ", "")
    m = _FIRST_NUM_RE.search(cleaned)
    if not m:
        return float("nan")
    return float(int(m.group(1).replace(",", "")))


def _fmt_pct(val: float) -> str:
    if val is None or np.isnan(val):
        return "   nan"
    return f"{val * 100:+6.2f}%"


def _fmt_boot(label: str, events: list[dict[str, Any]], boot: dict[str, Any]) -> str:
    n = boot["n"]
    if n == 0:
        return f"  {label:<34} n=    0  (no events)"
    mean_raw = float(np.mean([e["raw"] for e in events]))
    mean_ex = float(np.mean([e["excess_spy"] for e in events]))
    return (
        f"  {label:<34} n={n:5d}  raw={_fmt_pct(mean_raw)}  ex_spy={_fmt_pct(mean_ex)}  "
        f"resid={_fmt_pct(boot['mean'])}  95%CI=[{_fmt_pct(boot['lo'])}, {_fmt_pct(boot['hi'])}]  "
        f"se={_fmt_pct(boot['se'])}"
    )


def _fmt_contrast(label: str, boot: dict[str, Any]) -> str:
    if boot["n_a"] == 0 or boot["n_b"] == 0:
        return f"  {label:<34} n_a={boot['n_a']:5d}  n_b={boot['n_b']:5d}  (insufficient events)"
    return (
        f"  {label:<34} n_a={boot['n_a']:5d} ({_fmt_pct(boot['mean_a'])})  "
        f"n_b={boot['n_b']:5d} ({_fmt_pct(boot['mean_b'])})  "
        f"diff={_fmt_pct(boot['mean'])}  95%CI=[{_fmt_pct(boot['lo'])}, {_fmt_pct(boot['hi'])}]  "
        f"se={_fmt_pct(boot['se'])}"
    )


def load_granite_scores(path: str) -> pd.DataFrame:
    """Load latest granite3.3:8b conflict_score per trade_id."""
    ca = pd.read_csv(path, low_memory=False)
    total_rows = len(ca)
    ca = ca[ca["model_used"] == "granite3.3:8b"].copy()
    granite_rows = len(ca)
    ca["analyzed_at_ts"] = pd.to_datetime(ca["analyzed_at"], utc=True, errors="coerce")
    ca["conflict_score"] = pd.to_numeric(ca["conflict_score"], errors="coerce")
    ca = ca.sort_values("analyzed_at_ts", kind="mergesort")
    ca = ca.drop_duplicates(subset=["trade_id"], keep="last")
    ca = ca[["trade_id", "conflict_score"]].rename(
        columns={"conflict_score": "granite_conflict_score"}
    )
    ca.attrs["total_rows"] = total_rows
    ca.attrs["granite_rows"] = granite_rows
    return ca


def apply_cooldown(events: pd.DataFrame, cooldown_days: int = 28) -> pd.DataFrame:
    """For each (politician, ticker, type), drop events within cooldown_days of last kept event."""
    events = events.sort_values(
        ["politician", "ticker", "type", "disclosure_date"], kind="mergesort"
    )
    keep_mask = np.zeros(len(events), dtype=bool)
    last_kept: dict[tuple[str, str, str], pd.Timestamp] = {}

    for idx, row in enumerate(events.itertuples(index=False)):
        key = (row.politician, row.ticker, row.type)
        prev = last_kept.get(key)
        if prev is not None and (row.disclosure_date - prev).days <= cooldown_days:
            continue
        keep_mask[idx] = True
        last_kept[key] = row.disclosure_date

    return events.loc[keep_mask].copy()


def select_member_2025(events: pd.DataFrame) -> tuple[pd.DataFrame, str | None]:
    """Apply frozen 2025 selection rule on purchase events (no return info used)."""
    p25 = events[
        (events["type"] == "Purchase")
        & (events["disclosure_date"] >= SEL_START)
        & (events["disclosure_date"] <= SEL_END)
    ].copy()
    if p25.empty:
        return pd.DataFrame(), None

    p25["in_q4"] = p25["disclosure_date"] >= Q4_START
    stats = (
        p25.groupby("politician", as_index=False)
        .agg(
            n_events=("ticker", "size"),
            n_dates=("disclosure_date", "nunique"),
            n_tickers=("ticker", "nunique"),
            median_lag=("median_lag", "median"),
            q4_events=("in_q4", "sum"),
        )
    )
    eligible = stats[
        (stats["n_events"] >= 12)
        & (stats["n_dates"] >= 6)
        & (stats["q4_events"] >= 1)
        & (stats["n_tickers"] <= 50)
        & (stats["median_lag"] <= 21.0)
    ].copy()
    eligible = eligible.sort_values(
        ["n_dates", "median_lag", "politician"],
        ascending=[False, True, True],
        kind="mergesort",
    ).reset_index(drop=True)
    selected = str(eligible.iloc[0]["politician"]) if not eligible.empty else None
    return eligible, selected


def attach_residuals(
    events: pd.DataFrame,
    spy_ret: pd.Series,
    horizon: int,
    entry_offset_days: int,
) -> tuple[list[dict[str, Any]], Counter]:
    """Compute event_residuals for each row; return list of enriched dicts and drop counter."""
    kept: list[dict[str, Any]] = []
    drops: Counter = Counter()
    offset = pd.Timedelta(days=entry_offset_days)

    for row in events.itertuples(index=False):
        res, reason = event_residuals_with_reason(
            ticker=row.ticker,
            est_end=row.transaction_date,
            entry=row.disclosure_date + offset,
            horizon=horizon,
            spy_ret=spy_ret,
        )
        if res is None:
            drops[reason or "unknown"] += 1
            continue
        rec = {
            "politician": row.politician,
            "ticker": row.ticker,
            "disclosure_date": row.disclosure_date,
            "transaction_date": row.transaction_date,
            "type": row.type,
            "amount_lb": row.amount_lb,
            "min_lag": row.min_lag,
            "median_lag": row.median_lag,
            "late_filing": bool(row.late_filing),
            "granite_conflict_score": row.granite_conflict_score,
            **res,
        }
        kept.append(rec)
    return kept, drops


def run_conflict_score_analysis(
    scored_events: list[dict[str, Any]],
) -> list[str]:
    """Demeaned within-politician OLS slope + top-vs-bottom quintile contrast bootstrap."""
    lines: list[str] = []
    sub = [
        e
        for e in scored_events
        if e["type"] == "Purchase"
        and CONFLICT_START <= e["disclosure_date"] <= CONFLICT_END
        and not np.isnan(e["granite_conflict_score"])
    ]
    lines.append(
        f"  Purchases with granite3.3:8b score (2025-01-01..2026-10-31): n={len(sub)}"
    )
    if not sub:
        return lines

    df = pd.DataFrame(
        {
            "politician": [e["politician"] for e in sub],
            "score": [float(e["granite_conflict_score"]) for e in sub],
            "resid": [float(e["resid"]) for e in sub],
        }
    )

    pol_counts = df["politician"].value_counts().head(10)
    lines.append("  Top 10 politicians by scored purchase count:")
    for pol, cnt in pol_counts.items():
        lines.append(f"    {pol:<32} n={int(cnt):4d}")

    df["score_dm"] = df["score"] - df.groupby("politician")["score"].transform("mean")
    df["resid_dm"] = df["resid"] - df.groupby("politician")["resid"].transform("mean")

    x = df["score_dm"].to_numpy(dtype=float)
    y = df["resid_dm"].to_numpy(dtype=float)
    sxx = float(np.dot(x, x))
    if sxx > 0.0:
        slope = float(np.dot(x, y) / sxx)
        lines.append(
            f"  Within-politician demeaned OLS slope (resid on score): {slope:+.4f} "
            f"({slope * 100:+.2f}% per +1.0 score)"
        )
    else:
        lines.append("  Within-politician demeaned OLS slope: undefined (zero within-politician variance)")

    q20 = float(np.quantile(df["score"], 0.20))
    q80 = float(np.quantile(df["score"], 0.80))
    top_q = [e for e in sub if float(e["granite_conflict_score"]) >= q80]
    bot_q = [e for e in sub if float(e["granite_conflict_score"]) <= q20]
    if q20 == q80:
        # Strict separation fallback if tied at boundary
        top_q = [e for e in sub if float(e["granite_conflict_score"]) > q80]
        bot_q = [e for e in sub if float(e["granite_conflict_score"]) < q20]
    c_boot = contrast_bootstrap(top_q, bot_q)
    lines.append(f"  Quintile cutoffs: bottom <= {q20:.3f}, top >= {q80:.3f}")
    lines.append(_fmt_contrast("Top quintile vs Bottom quintile", c_boot))
    return lines


def main() -> None:
    lines: list[str] = []

    def out(msg: str = "") -> None:
        lines.append(msg)

    out("=" * 88)
    out("CONGRESSIONAL DISCLOSURE EVENT STUDY")
    out("=" * 88)

    # 1. Load & filter trades
    out("\n1. TRADE FILTERING & ATTRITION")
    raw = pd.read_csv(TRADES_CSV, low_memory=False)
    out(f"  Raw rows loaded:                          {len(raw):7d}")

    df = raw[raw["chamber"].isin(["House", "Senate"])].copy()
    out(f"  After chamber in {{House, Senate}}:        {len(df):7d}")

    df = df[df["asset_type"] == "Stock"].copy()
    out(f"  After asset_type == 'Stock':              {len(df):7d}")

    df = df[df["type"].isin(["Purchase", "Sale"])].copy()
    out(f"  After type in {{Purchase, Sale}}:          {len(df):7d}")

    df = df[df["owner"].isin(["Self", "Spouse", "Joint"])].copy()
    out(f"  After owner in {{Self, Spouse, Joint}}:    {len(df):7d}")

    df = df[df["quality_status"] == "ok"].copy()
    out(f"  After quality_status == 'ok':             {len(df):7d}")

    df["transaction_date"] = pd.to_datetime(df["transaction_date"], errors="coerce")
    df["disclosure_date"] = pd.to_datetime(df["disclosure_date"], errors="coerce")
    df = df[
        df["transaction_date"].notna()
        & df["disclosure_date"].notna()
        & (df["disclosure_date"] >= df["transaction_date"])
    ].copy()
    out(f"  After disclosure_date >= transaction_date:{len(df):7d}")

    df["politician"] = df["politician"].astype(str).str.strip()
    df["ticker"] = df["ticker"].astype(str).str.strip().str.upper()
    df = df[
        (df["politician"] != "")
        & (df["politician"].str.lower() != "nan")
        & (df["ticker"] != "")
        & (df["ticker"].str.lower() != "nan")
    ].copy()
    out(f"  After non-empty politician & ticker:      {len(df):7d}")

    df["amount_lb"] = df["amount"].map(parse_amount_lower_bound)
    df["lag"] = (df["disclosure_date"] - df["transaction_date"]).dt.days
    df["late_filing"] = df["lag"] > LATE_FILING_DAYS
    out(f"  Late filings (lag > {LATE_FILING_DAYS}d):                 {int(df['late_filing'].sum()):7d}")

    # 6 (joined before step 2). Granite conflict score
    ca = load_granite_scores(ANALYSIS_CSV)
    df = df.merge(ca, left_on="id", right_on="trade_id", how="left")
    out(
        f"  Analysis rows: {ca.attrs['total_rows']} total -> "
        f"{ca.attrs['granite_rows']} granite3.3:8b -> {len(ca)} unique trade_ids "
        f"(matched {int(df['granite_conflict_score'].notna().sum())} filtered trades)"
    )

    # 2. Collapse lots
    out("\n2. LOT COLLAPSE & CONFLICTING-DIRECTION REMOVAL")
    dir_counts = df.groupby(["politician", "ticker", "disclosure_date"])["type"].nunique()
    mixed_keys = dir_counts[dir_counts > 1].index
    n_mixed_keys = len(mixed_keys)
    if n_mixed_keys > 0:
        mi = pd.MultiIndex.from_frame(df[["politician", "ticker", "disclosure_date"]])
        df = df[~mi.isin(mixed_keys)].copy()
    out(
        f"  Dropped mixed Purchase+Sale keys:         {n_mixed_keys:7d} keys "
        f"({len(df)} trade rows remaining)"
    )

    events = (
        df.groupby(["politician", "ticker", "disclosure_date", "type"], as_index=False)
        .agg(
            amount_lb=("amount_lb", "max"),
            owners=("owner", lambda s: ",".join(sorted(set(s)))),
            granite_conflict_score=("granite_conflict_score", "mean"),
            min_lag=("lag", "min"),
            median_lag=("lag", "median"),
            late_filing=("late_filing", "any"),
            transaction_date=("transaction_date", "min"),
        )
    )
    out(f"  Collapsed to unique events:               {len(events):7d}")

    # 3. Cooldown
    out("\n3. 28-DAY SAME-DIRECTION COOLDOWN")
    before_cd = len(events)
    events = apply_cooldown(events, cooldown_days=28)
    out(
        f"  After 28-day cooldown:                    {len(events):7d} "
        f"(dropped {before_cd - len(events)})"
    )
    out(
        f"    Purchases: {int((events['type'] == 'Purchase').sum()):6d}   "
        f"Sales: {int((events['type'] == 'Sale').sum()):6d}"
    )

    # 5. Frozen 2025 selection rule (before any return computation)
    out("\n4. FROZEN 2025 SELECTION RULE (PURCHASES ONLY, NO RETURNS USED)")
    eligible, selected_member = select_member_2025(events)
    out(f"  Eligible members in 2025: {len(eligible)}")
    if not eligible.empty:
        out(
            f"  {'Rank':<4} {'Politician':<28} {'Events':>6} {'Dates':>6} "
            f"{'Tickers':>7} {'MedLag':>6} {'Q4':>4}"
        )
        for rank, row in enumerate(eligible.head(10).itertuples(index=False), start=1):
            out(
                f"  {rank:<4} {row.politician:<28} {int(row.n_events):6d} "
                f"{int(row.n_dates):6d} {int(row.n_tickers):7d} "
                f"{row.median_lag:6.1f} {int(row.q4_events):4d}"
            )
    out(f"  SELECTED MEMBER: {selected_member}")

    # 4. Compute event residuals (entry = disclosure_date + 1d, plus +2d robustness)
    spy_ret = load_spy_returns()
    ev_20_d1, drops_20_d1 = attach_residuals(events, spy_ret, horizon=20, entry_offset_days=1)
    ev_5_d1, drops_5_d1 = attach_residuals(events, spy_ret, horizon=5, entry_offset_days=1)
    ev_20_d2, drops_20_d2 = attach_residuals(events, spy_ret, horizon=20, entry_offset_days=2)
    ev_5_d2, _ = attach_residuals(events, spy_ret, horizon=5, entry_offset_days=2)

    out("\n5. PRICE COVERAGE & ATTRITION")
    out(
        f"  Primary (H=20, entry=+1d): kept={len(ev_20_d1):5d}  "
        f"no_price_file={drops_20_d1['no_price_file']:5d}  "
        f"short_estimation={drops_20_d1['short_estimation']:5d}  "
        f"not_mature={drops_20_d1['not_mature']:5d}"
    )
    out(
        f"  Secondary (H=5, entry=+1d): kept={len(ev_5_d1):5d}  "
        f"no_price_file={drops_5_d1['no_price_file']:5d}  "
        f"short_estimation={drops_5_d1['short_estimation']:5d}  "
        f"not_mature={drops_5_d1['not_mature']:5d}"
    )
    out(
        f"  Robustness (H=20, entry=+2d): kept={len(ev_20_d2):5d}  "
        f"no_price_file={drops_20_d2['no_price_file']:5d}  "
        f"short_estimation={drops_20_d2['short_estimation']:5d}  "
        f"not_mature={drops_20_d2['not_mature']:5d}"
    )

    def _run_suite(
        title: str,
        ev_20: list[dict[str, Any]],
        ev_5: list[dict[str, Any]],
    ) -> None:
        out(f"\n{title}")

        # H1: Selected member purchases in 2026 holdout
        h1_20 = [
            e
            for e in ev_20
            if e["politician"] == selected_member
            and e["type"] == "Purchase"
            and HOLDOUT_START <= e["disclosure_date"] <= HOLDOUT_END
        ]
        h1_5 = [
            e
            for e in ev_5
            if e["politician"] == selected_member
            and e["type"] == "Purchase"
            and HOLDOUT_START <= e["disclosure_date"] <= HOLDOUT_END
        ]
        out(f"  -- H1: Selected member ({selected_member}) purchases, holdout 2026-01-01..2026-10-31 --")
        out(_fmt_boot("H1 (20d resid)", h1_20, calendar_bootstrap(h1_20)))
        out(_fmt_boot("H1 (5d resid)", h1_5, calendar_bootstrap(h1_5)))

        # H2: All members, all years 2023-01-01..2026-10-31, lag <= 7 vs lag >= 30
        p_all_20 = [
            e
            for e in ev_20
            if e["type"] == "Purchase"
            and ALL_START <= e["disclosure_date"] <= ALL_END
        ]
        p_all_5 = [
            e
            for e in ev_5
            if e["type"] == "Purchase"
            and ALL_START <= e["disclosure_date"] <= ALL_END
        ]
        out("  -- H2: Purchases lag <= 7 vs lag >= 30 (2023-01-01..2026-10-31) --")
        out(
            _fmt_contrast(
                "H2 (20d: lag<=7 vs lag>=30)",
                contrast_bootstrap(
                    [e for e in p_all_20 if e["median_lag"] <= 7],
                    [e for e in p_all_20 if e["median_lag"] >= 30],
                ),
            )
        )
        out(
            _fmt_contrast(
                "H2 (5d:  lag<=7 vs lag>=30)",
                contrast_bootstrap(
                    [e for e in p_all_5 if e["median_lag"] <= 7],
                    [e for e in p_all_5 if e["median_lag"] >= 30],
                ),
            )
        )

        # H3: All members, all years, amount_lb >= 15001 vs < 15001
        out("  -- H3: Purchases amount >= $15,001 vs < $15,001 (2023-01-01..2026-10-31) --")
        out(
            _fmt_contrast(
                "H3 (20d: >=15001 vs <15001)",
                contrast_bootstrap(
                    [e for e in p_all_20 if not np.isnan(e["amount_lb"]) and e["amount_lb"] >= 15001],
                    [e for e in p_all_20 if not np.isnan(e["amount_lb"]) and e["amount_lb"] < 15001],
                ),
            )
        )
        out(
            _fmt_contrast(
                "H3 (5d:  >=15001 vs <15001)",
                contrast_bootstrap(
                    [e for e in p_all_5 if not np.isnan(e["amount_lb"]) and e["amount_lb"] >= 15001],
                    [e for e in p_all_5 if not np.isnan(e["amount_lb"]) and e["amount_lb"] < 15001],
                ),
            )
        )

        # Sales (secondary): all members, all years, 20-day resid vs zero
        s_all_20 = [
            e
            for e in ev_20
            if e["type"] == "Sale"
            and ALL_START <= e["disclosure_date"] <= ALL_END
        ]
        s_all_5 = [
            e
            for e in ev_5
            if e["type"] == "Sale"
            and ALL_START <= e["disclosure_date"] <= ALL_END
        ]
        out("  -- Sales (secondary): all members 2023-01-01..2026-10-31 (negative = avoided losses) --")
        out(_fmt_boot("Sales (20d resid)", s_all_20, calendar_bootstrap(s_all_20)))
        out(_fmt_boot("Sales (5d resid)", s_all_5, calendar_bootstrap(s_all_5)))

    _run_suite(
        "6. PRIMARY RESULTS — ALL FILINGS (entry = disclosure_date + 1 day)",
        ev_20_d1,
        ev_5_d1,
    )
    ev_20_d1_timely = [e for e in ev_20_d1 if not e["late_filing"]]
    ev_5_d1_timely = [e for e in ev_5_d1 if not e["late_filing"]]
    _run_suite(
        f"6b. PRIMARY RESULTS — EXCLUDING LATE FILINGS (lag <= {LATE_FILING_DAYS}d, entry = disclosure_date + 1 day)",
        ev_20_d1_timely,
        ev_5_d1_timely,
    )

    out("\n7. CONFLICT SCORE ANALYSIS (secondary, H=20, entry = disclosure_date + 1 day)")
    for line in run_conflict_score_analysis(ev_20_d1):
        out(line)

    _run_suite("8. ROBUSTNESS RESULTS (entry = disclosure_date + 2 days)", ev_20_d2, ev_5_d2)

    report = "\n".join(lines) + "\n"
    os.makedirs(RESULTS_DIR, exist_ok=True)
    with open(OUTPUT_TXT, "w", encoding="utf-8") as f:
        f.write(report)
    print(report, end="")


if __name__ == "__main__":
    main()
