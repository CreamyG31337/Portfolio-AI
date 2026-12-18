"""Does an independent congressional disclosure confirm the latest one?

Offline study. Run from ``research/backtest/`` with the repo venv::

    ..\\..\\venv\\Scripts\\python.exe congress_agreement.py

Event date is the disclosure date. Entry is the next exchange session's
adjusted close after that date; exit is 20 sessions later. ``Y`` is the stock
total return minus SPY over those same two dates, in percentage points.
A missing bar on either series drops the event.

The primary number is mean(side x Y) for agreement minus disagreement,
computed separately for a latest buy and a latest sale, then averaged 50:50.
"""

from __future__ import annotations

import os
import sys
from collections import Counter
from typing import Any

import numpy as np
import pandas as pd

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

from congress_study import (  # noqa: E402
    LATE_FILING_DAYS,
    RESULTS_DIR,
    TRADES_CSV,
    apply_cooldown,
)
from event_study import load_close, normalize_ticker  # noqa: E402

SP500_CSV = os.path.join(HERE, "data", "sp500_members.csv")
OUTPUT_TXT = os.path.join(RESULTS_DIR, "congress_agreement.txt")

LOOKBACK_DAYS = 30
COOLDOWN_DAYS = 28
HORIZON = 20
BLOCK_SESSIONS = 20
MIN_BLOCKS = 10
N_BOOT = 2000
BOOT_SEED = 7

ARMS = ("agreement", "disagreement", "mixed", "isolated")


def in_lookback(anchor_day: pd.Timestamp, other_day: pd.Timestamp, lookback: int = LOOKBACK_DAYS) -> bool:
    """True when ``other_day`` is 1 to ``lookback`` calendar days before ``anchor_day``."""
    delta = (pd.Timestamp(anchor_day) - pd.Timestamp(other_day)).days
    return 1 <= delta <= lookback


def classify_arm(anchor_type: str, other_types: list[str]) -> str:
    """Same side only, opposite only, both, or nobody else in the window."""
    if not other_types:
        return "isolated"
    kinds = set(other_types)
    if kinds == {anchor_type}:
        return "agreement"
    if anchor_type not in kinds:
        return "disagreement"
    return "mixed"


def prepare_events(raw: pd.DataFrame, *, drop_late: bool) -> tuple[pd.DataFrame, dict[str, int]]:
    """House/Senate filters, mixed-key removal, lot collapse, 28-day cooldown.

    Matches ``congress_study.py`` through the cooldown. Tickers are normalized
    the same way as the price files (``BRK.B`` -> ``BRK-B``).
    """
    stats: dict[str, int] = {"raw": int(len(raw))}
    df = raw[raw["chamber"].isin(["House", "Senate"])].copy()
    stats["house_senate"] = int(len(df))
    df = df[df["asset_type"] == "Stock"].copy()
    df = df[df["type"].isin(["Purchase", "Sale"])].copy()
    df = df[df["owner"].isin(["Self", "Spouse", "Joint"])].copy()
    df = df[df["quality_status"] == "ok"].copy()
    stats["after_quality"] = int(len(df))

    df["transaction_date"] = pd.to_datetime(df["transaction_date"], errors="coerce")
    df["disclosure_date"] = pd.to_datetime(df["disclosure_date"], errors="coerce")
    df = df[
        df["transaction_date"].notna()
        & df["disclosure_date"].notna()
        & (df["disclosure_date"] >= df["transaction_date"])
    ].copy()
    df["politician"] = df["politician"].astype(str).str.strip()
    df["ticker"] = df["ticker"].map(normalize_ticker)
    df = df[
        (df["politician"] != "")
        & (df["politician"].str.lower() != "nan")
        & (df["ticker"] != "")
        & (df["ticker"].str.lower() != "nan")
    ].copy()
    df["lag"] = (df["disclosure_date"] - df["transaction_date"]).dt.days
    df["late_filing"] = df["lag"] > LATE_FILING_DAYS
    stats["late_rows"] = int(df["late_filing"].sum())
    if drop_late:
        df = df.loc[~df["late_filing"]].copy()
    stats["rows_into_collapse"] = int(len(df))

    dir_counts = df.groupby(["politician", "ticker", "disclosure_date"])["type"].nunique()
    mixed_keys = dir_counts[dir_counts > 1].index
    stats["mixed_keys"] = int(len(mixed_keys))
    if len(mixed_keys) > 0:
        mi = pd.MultiIndex.from_frame(df[["politician", "ticker", "disclosure_date"]])
        df = df.loc[~mi.isin(mixed_keys)].copy()

    events = (
        df.groupby(["politician", "ticker", "disclosure_date", "type"], as_index=False)
        .agg(
            late_filing=("late_filing", "any"),
            transaction_date=("transaction_date", "min"),
        )
    )
    stats["collapsed"] = int(len(events))
    events = apply_cooldown(events, cooldown_days=COOLDOWN_DAYS)
    events = events.reset_index(drop=True)
    stats["after_cooldown"] = int(len(events))
    return events, stats


def classify_events(events: pd.DataFrame) -> tuple[pd.DataFrame, dict[str, int]]:
    """Keep ticker-days with one member. Label the prior 1-30 days of other members."""
    stats = {
        "ticker_days": int(events.groupby(["ticker", "disclosure_date"]).ngroups) if len(events) else 0,
    }
    if events.empty:
        stats["multi_member_ticker_days"] = 0
        return _empty_anchors(), stats

    sizes = events.groupby(["ticker", "disclosure_date"]).size()
    n_members = events.groupby(["ticker", "disclosure_date"])["politician"].nunique()
    stats["multi_member_ticker_days"] = int((n_members > 1).sum())
    single = sizes.index[(sizes == 1) & (n_members == 1)]
    if len(single) == 0:
        return _empty_anchors(), stats

    anchors = (
        events.set_index(["ticker", "disclosure_date"]).loc[single].reset_index()
    )
    breadth = (
        events.groupby(["politician", "disclosure_date"])["ticker"]
        .nunique()
        .rename("breadth")
    )
    anchors = anchors.merge(
        breadth,
        left_on=["politician", "disclosure_date"],
        right_index=True,
        how="left",
    )

    arms: list[str] = []
    pools: dict[str, tuple[np.ndarray, np.ndarray, np.ndarray]] = {}
    for ticker, pool in events.groupby("ticker", sort=False):
        pools[str(ticker)] = (
            pool["politician"].to_numpy(),
            pool["disclosure_date"].to_numpy(dtype="datetime64[ns]"),
            pool["type"].to_numpy(),
        )
    for row in anchors.itertuples(index=False):
        politicians, days, types = pools[str(row.ticker)]
        anchor_ns = np.datetime64(pd.Timestamp(row.disclosure_date).to_datetime64())
        delta_days = (anchor_ns - days) / np.timedelta64(1, "D")
        mask = (politicians != row.politician) & (delta_days >= 1) & (delta_days <= LOOKBACK_DAYS)
        arms.append(classify_arm(row.type, types[mask].tolist()))
    anchors = anchors.copy()
    anchors["arm"] = arms
    anchors["side"] = np.where(anchors["type"].to_numpy() == "Purchase", 1, -1).astype(int)
    anchors["breadth"] = anchors["breadth"].fillna(1).astype(int)
    return anchors, stats


def _empty_anchors() -> pd.DataFrame:
    return pd.DataFrame(
        columns=[
            "politician",
            "ticker",
            "disclosure_date",
            "type",
            "late_filing",
            "transaction_date",
            "breadth",
            "arm",
            "side",
        ]
    )


def load_membership(path: str) -> dict[str, list[tuple[pd.Timestamp, pd.Timestamp | None]]]:
    """S&P 500 intervals keyed by normalized ticker. Open end_date means still in."""
    members = pd.read_csv(path, parse_dates=["start_date", "end_date"])
    out: dict[str, list[tuple[pd.Timestamp, pd.Timestamp | None]]] = {}
    for row in members.itertuples(index=False):
        ticker = normalize_ticker(row.ticker)
        if not ticker or pd.isna(row.start_date):
            continue
        end = None if pd.isna(row.end_date) else pd.Timestamp(row.end_date)
        out.setdefault(ticker, []).append((pd.Timestamp(row.start_date), end))
    return out


def member_on(
    intervals: dict[str, list[tuple[pd.Timestamp, pd.Timestamp | None]]],
    ticker: str,
    day: pd.Timestamp,
) -> bool:
    """True when ``ticker`` was an S&P 500 member on ``day``."""
    for start, end in intervals.get(ticker, ()):
        if day >= start and (end is None or day <= end):
            return True
    return False


def paired_excess_pp(
    stock_close: pd.Series,
    spy_close: pd.Series,
    disclosure: pd.Timestamp,
    horizon: int = HORIZON,
) -> tuple[float, pd.Timestamp, pd.Timestamp] | None:
    """Stock minus SPY total return, in pp, on common session endpoints.

    Entry is the first session present in both series strictly after
    ``disclosure``. Exit is ``horizon`` common sessions later. Missing either
    endpoint drops the event (returns None). Never zero-fills.
    """
    # The exchange calendar is SPY. Both series must print the entry and the
    # exit; a missing stock bar on either date drops the event.
    sessions = spy_close.index.sort_values()
    if len(sessions) == 0:
        return None
    pos = int(sessions.searchsorted(pd.Timestamp(disclosure), side="right"))
    exit_pos = pos + horizon
    if exit_pos >= len(sessions):
        return None
    entry = pd.Timestamp(sessions[pos])
    exit_day = pd.Timestamp(sessions[exit_pos])
    if entry not in stock_close.index or exit_day not in stock_close.index:
        return None
    s0 = float(stock_close.loc[entry])
    s1 = float(stock_close.loc[exit_day])
    m0 = float(spy_close.loc[entry])
    m1 = float(spy_close.loc[exit_day])
    if min(s0, s1, m0, m1) <= 0.0:
        return None
    stock_ret = s1 / s0 - 1.0
    spy_ret = m1 / m0 - 1.0
    return (stock_ret - spy_ret) * 100.0, entry, exit_day


def attach_prices(
    anchors: pd.DataFrame,
    spy_close: pd.Series,
) -> tuple[pd.DataFrame, Counter]:
    """Add ``y_pp``, ``signed``, and entry/exit. Count price attrition by arm."""
    drops: Counter = Counter()
    if anchors.empty:
        return anchors.copy(), drops
    closes: dict[str, pd.Series | None] = {}
    rows: list[dict[str, Any]] = []
    n_anchors = len(anchors)
    for n_done, rec in enumerate(anchors.itertuples(index=False), start=1):
        if n_done % 2000 == 0:
            print(f"  priced {n_done}/{n_anchors}", file=sys.stderr)
        ticker = str(rec.ticker)
        if ticker not in closes:
            closes[ticker] = load_close(ticker)
        stock = closes[ticker]
        if stock is None:
            drops["no_price_file"] += 1
            drops[f"no_price_file:{rec.arm}"] += 1
            continue
        got = paired_excess_pp(stock, spy_close, pd.Timestamp(rec.disclosure_date))
        if got is None:
            drops["no_common_endpoint"] += 1
            drops[f"no_common_endpoint:{rec.arm}"] += 1
            continue
        y_pp, entry, exit_day = got
        side = int(rec.side)
        rows.append(
            {
                "politician": rec.politician,
                "ticker": ticker,
                "disclosure_date": pd.Timestamp(rec.disclosure_date),
                "type": rec.type,
                "arm": rec.arm,
                "side": side,
                "breadth": int(rec.breadth),
                "y_pp": y_pp,
                "signed": side * y_pp,
                "entry_date": entry,
                "exit_date": exit_day,
            }
        )
    priced = pd.DataFrame(rows)
    return priced, drops


def side_contrast(signed: np.ndarray, side: np.ndarray, arm: np.ndarray, want_side: int) -> float | None:
    """mean(signed | agreement, side) - mean(signed | disagreement, side)."""
    agree = signed[(side == want_side) & (arm == "agreement")]
    disagree = signed[(side == want_side) & (arm == "disagreement")]
    if len(agree) == 0 or len(disagree) == 0:
        return None
    return float(agree.mean() - disagree.mean())


def primary_estimate(signed: np.ndarray, side: np.ndarray, arm: np.ndarray) -> float | None:
    """50:50 average of the buy contrast and the sale contrast."""
    buy = side_contrast(signed, side, arm, 1)
    sale = side_contrast(signed, side, arm, -1)
    if buy is None or sale is None:
        return None
    return 0.5 * (buy + sale)


def arm_mean(signed: np.ndarray, side: np.ndarray, arm: np.ndarray, want_arm: str) -> float | None:
    """50:50 average of mean(signed) on buys and on sales, for one arm."""
    parts: list[float] = []
    for want_side in (1, -1):
        vals = signed[(side == want_side) & (arm == want_arm)]
        if len(vals) == 0:
            return None
        parts.append(float(vals.mean()))
    return 0.5 * (parts[0] + parts[1])


def equal_day_frame(priced: pd.DataFrame) -> pd.DataFrame:
    """One row per member, filing day, side and arm: the mean signed return that day."""
    if priced.empty:
        return priced.copy()
    grouped = (
        priced.groupby(["politician", "disclosure_date", "side", "arm"], as_index=False)
        .agg(signed=("signed", "mean"), y_pp=("y_pp", "mean"), entry_date=("entry_date", "min"))
    )
    return grouped


def _session_blocks(entry_dates: pd.Series, spy_index: pd.DatetimeIndex, block: int) -> list[pd.DatetimeIndex]:
    if entry_dates.empty or len(spy_index) == 0:
        return []
    lo = int(spy_index.searchsorted(pd.Timestamp(entry_dates.min()), side="left"))
    hi = int(spy_index.searchsorted(pd.Timestamp(entry_dates.max()), side="right"))
    span = spy_index[lo:hi]
    if len(span) == 0:
        return []
    return [span[i : i + block] for i in range(0, len(span), block)]


def block_bootstrap(
    priced: pd.DataFrame,
    spy_index: pd.DatetimeIndex,
    *,
    block: int = BLOCK_SESSIONS,
    n_boot: int = N_BOOT,
    seed: int = BOOT_SEED,
    min_blocks: int = MIN_BLOCKS,
) -> dict[str, Any]:
    """Resample contiguous exchange-session blocks of entry dates.

    Agreement and disagreement in a block stay together. Each draw recomputes
    the 50:50 contrast from the resampled rows (sums and counts both change).
    The interval is omitted when fewer than ``min_blocks`` blocks exist.
    """
    usable = priced[priced["arm"].isin(["agreement", "disagreement"])].copy()
    estimate = None
    if not usable.empty:
        estimate = primary_estimate(
            usable["signed"].to_numpy(dtype=float),
            usable["side"].to_numpy(dtype=int),
            usable["arm"].to_numpy(),
        )
    blocks = _session_blocks(usable["entry_date"] if not usable.empty else pd.Series(dtype="datetime64[ns]"), spy_index, block)
    n_blocks = len(blocks)
    out: dict[str, Any] = {
        "estimate": estimate,
        "n_blocks": n_blocks,
        "lo": None,
        "hi": None,
        "se": None,
        "n_draws": 0,
        "suppressed": n_blocks < min_blocks,
    }
    if out["suppressed"] or estimate is None or usable.empty:
        out["suppressed"] = True
        return out

    entry = usable["entry_date"].to_numpy(dtype="datetime64[ns]")
    signed = usable["signed"].to_numpy(dtype=float)
    side = usable["side"].to_numpy(dtype=int)
    arm = usable["arm"].to_numpy()
    buckets: list[np.ndarray] = []
    for chunk in blocks:
        lo_ns = np.datetime64(chunk[0].to_datetime64())
        hi_ns = np.datetime64(chunk[-1].to_datetime64())
        buckets.append(np.flatnonzero((entry >= lo_ns) & (entry <= hi_ns)))

    rng = np.random.default_rng(seed)
    draws: list[float] = []
    choices = rng.integers(0, n_blocks, size=(n_boot, n_blocks))
    for choice in choices:
        parts = [buckets[int(i)] for i in choice if len(buckets[int(i)])]
        if not parts:
            continue
        ix = np.concatenate(parts)
        est = primary_estimate(signed[ix], side[ix], arm[ix])
        if est is not None:
            draws.append(est)
    out["n_draws"] = len(draws)
    if not draws:
        out["suppressed"] = True
        return out
    arr = np.asarray(draws, dtype=float)
    out["lo"] = float(np.percentile(arr, 2.5))
    out["hi"] = float(np.percentile(arr, 97.5))
    out["se"] = float(np.std(arr, ddof=1)) if len(arr) > 1 else 0.0
    return out


def adjusted_contrast(priced: pd.DataFrame) -> float | None:
    """50:50 of within-side agreement coefficients, controlling for member, month and breadth."""
    coefs: list[float] = []
    sample = priced[priced["arm"].isin(["agreement", "disagreement"])].copy()
    if sample.empty:
        return None
    sample["month"] = sample["disclosure_date"].dt.to_period("M").astype(str)
    for want_side in (1, -1):
        sub = sample[sample["side"] == want_side]
        if sub["arm"].nunique() < 2 or len(sub) < 8:
            return None
        y = sub["signed"].to_numpy(dtype=float)
        agree = (sub["arm"].to_numpy() == "agreement").astype(float)
        breadth = sub["breadth"].to_numpy(dtype=float)
        member_d = pd.get_dummies(sub["politician"], drop_first=True, dtype=float)
        month_d = pd.get_dummies(sub["month"], drop_first=True, dtype=float)
        pieces = [np.ones(len(sub)), agree, breadth]
        if len(member_d.columns):
            pieces.append(member_d.to_numpy(dtype=float))
        if len(month_d.columns):
            pieces.append(month_d.to_numpy(dtype=float))
        x = np.column_stack(pieces)
        coef, *_ = np.linalg.lstsq(x, y, rcond=None)
        coefs.append(float(coef[1]))
    return 0.5 * (coefs[0] + coefs[1])


def _fmt(val: float | None) -> str:
    if val is None or (isinstance(val, float) and np.isnan(val)):
        return "     n/a"
    return f"{val:+8.2f}"


def _interval(boot: dict[str, Any]) -> str:
    if boot.get("suppressed") or boot.get("lo") is None:
        n_blocks = boot.get("n_blocks", 0)
        return f"interval suppressed ({n_blocks} exchange-session blocks; need {MIN_BLOCKS})"
    return (
        f"95% CI [{boot['lo']:+.2f}, {boot['hi']:+.2f}] pp  "
        f"se={boot['se']:.2f}  blocks={boot['n_blocks']}  draws={boot['n_draws']}"
    )


def verdict(estimate: float | None, boot: dict[str, Any], ex_busiest: float | None) -> str:
    """Predeclared bar from the research review: lower bound > 0, estimate >= 1 pp, sign survives."""
    if estimate is None or (isinstance(estimate, float) and np.isnan(estimate)):
        return "Inconclusive: the primary contrast is undefined (a buy or sale arm is empty)."
    if boot.get("suppressed") or boot.get("lo") is None:
        return "Inconclusive: the interval is suppressed (fewer than 10 exchange-session blocks)."
    lo = float(boot["lo"])
    reasons: list[str] = []
    if lo <= 0.0:
        reasons.append("the 95% interval includes zero or is negative")
    if estimate < 1.0:
        reasons.append(f"the estimate is {estimate:+.2f} pp, under the 1 pp bar")
    if ex_busiest is None or ex_busiest <= 0.0:
        reasons.append("dropping the busiest member removes the positive sign")
    if reasons:
        return "Inconclusive: " + "; ".join(reasons) + "."
    return (
        "The headline clears the predeclared bar "
        "(lower bound above zero, estimate at least 1 pp, sign survives dropping the busiest member)."
    )


def _concentration(priced: pd.DataFrame) -> tuple[str, float, str, float]:
    if priced.empty:
        return "n/a", float("nan"), "n/a", float("nan")
    member_counts = priced["politician"].value_counts()
    member = str(member_counts.index[0])
    member_share = float(member_counts.iloc[0] / len(priced))
    day_counts = priced.groupby(["politician", "disclosure_date"]).size()
    day_share = float(day_counts.max() / len(priced))
    top_day = day_counts.idxmax()
    day_label = f"{top_day[0]} {pd.Timestamp(top_day[1]).date()}"
    return member, member_share, day_label, day_share


def render_slice(
    title: str,
    classified: pd.DataFrame,
    priced: pd.DataFrame,
    drops: Counter,
    spy_index: pd.DatetimeIndex,
) -> list[str]:
    lines = [title, "-" * len(title)]
    lines.append("  Classified anchors (before prices):")
    for arm in ARMS:
        for side_name, side in (("buy", 1), ("sale", -1)):
            n = int(((classified["arm"] == arm) & (classified["side"] == side)).sum()) if len(classified) else 0
            lines.append(f"    {arm:<14} {side_name:<4} {n:6d}")
    lines.append("  Price attrition (dropped, not zero-filled):")
    for arm in ARMS:
        missing = int(drops.get(f"no_price_file:{arm}", 0))
        gap = int(drops.get(f"no_common_endpoint:{arm}", 0))
        lines.append(f"    {arm:<14} no_price_file={missing:5d}  no_common_endpoint={gap:5d}")
    lines.append(
        f"    total no_price_file={int(drops.get('no_price_file', 0)):5d}  "
        f"no_common_endpoint={int(drops.get('no_common_endpoint', 0)):5d}"
    )
    if priced.empty:
        lines.append("  No priced events.")
        lines.append("")
        return lines

    lines.append("  Priced events:")
    lines.append(
        f"    {'arm':<14} {'side':<4} {'n':>6} {'disc_dates':>10} {'entry_dates':>11} {'mean(side*Y)':>14}"
    )
    for arm in ARMS:
        for side_name, side in (("buy", 1), ("sale", -1)):
            sub = priced[(priced["arm"] == arm) & (priced["side"] == side)]
            if sub.empty:
                lines.append(f"    {arm:<14} {side_name:<4} {0:6d}")
                continue
            lines.append(
                f"    {arm:<14} {side_name:<4} {len(sub):6d} "
                f"{sub['disclosure_date'].nunique():10d} {sub['entry_date'].nunique():11d} "
                f"{_fmt(float(sub['signed'].mean())):>14}"
            )

    member, member_share, day_label, day_share = _concentration(priced)
    focus = priced[priced["arm"].isin(["agreement", "disagreement"])]
    f_member, f_share, f_day, f_day_share = _concentration(focus)
    lines.append(
        f"  Largest member share of priced anchors: {member} {member_share:.1%} "
        f"(of agreement+disagreement: {f_member} {f_share:.1%})"
    )
    lines.append(
        f"  Largest member-filing-day share: {day_label} {day_share:.1%} "
        f"(of agreement+disagreement: {f_day} {f_day_share:.1%})"
    )

    signed = priced["signed"].to_numpy(dtype=float)
    side = priced["side"].to_numpy(dtype=int)
    arm = priced["arm"].to_numpy()
    buy_c = side_contrast(signed, side, arm, 1)
    sale_c = side_contrast(signed, side, arm, -1)
    estimate = primary_estimate(signed, side, arm)
    boot = block_bootstrap(priced, spy_index)
    lines.append(f"  Buy contrast (agreement - disagreement):  {_fmt(buy_c)} pp")
    lines.append(f"  Sale contrast (agreement - disagreement): {_fmt(sale_c)} pp")
    lines.append(f"  Primary 50:50:                            {_fmt(estimate)} pp")
    lines.append(f"  {_interval(boot)}")
    lines.append(f"  Isolated baseline 50:50 mean(side*Y):     {_fmt(arm_mean(signed, side, arm, 'isolated'))} pp")
    lines.append(f"  Mixed 50:50 mean(side*Y):                 {_fmt(arm_mean(signed, side, arm, 'mixed'))} pp")

    # Drop the member who contributes the most agreement and disagreement events.
    busiest = f_member if len(focus) else member
    held = priced[priced["politician"] != busiest]
    ex_est = None
    if not held.empty:
        ex_est = primary_estimate(
            held["signed"].to_numpy(dtype=float),
            held["side"].to_numpy(dtype=int),
            held["arm"].to_numpy(),
        )
    lines.append(f"  Excluding busiest member ({busiest}):     {_fmt(ex_est)} pp")

    day_rows = equal_day_frame(priced)
    day_est = None
    if not day_rows.empty:
        day_est = primary_estimate(
            day_rows["signed"].to_numpy(dtype=float),
            day_rows["side"].to_numpy(dtype=int),
            day_rows["arm"].to_numpy(),
        )
    lines.append(f"  Equal weight per member-filing-day:       {_fmt(day_est)} pp")
    lines.append(f"  Adjusted for member, month, breadth:      {_fmt(adjusted_contrast(priced))} pp")

    lines.append("  By disclosure year (primary 50:50, interval on that year's entry span):")
    years = sorted(priced["disclosure_date"].dt.year.unique())
    for year in years:
        sub = priced[priced["disclosure_date"].dt.year == year]
        est = primary_estimate(
            sub["signed"].to_numpy(dtype=float),
            sub["side"].to_numpy(dtype=int),
            sub["arm"].to_numpy(),
        )
        year_boot = block_bootstrap(sub, spy_index, n_boot=max(400, N_BOOT // 2))
        n_agree = int((sub["arm"] == "agreement").sum())
        n_dis = int((sub["arm"] == "disagreement").sum())
        lines.append(
            f"    {year}  agree={n_agree:5d}  disagree={n_dis:5d}  "
            f"primary={_fmt(est)} pp  {_interval(year_boot)}"
        )
    lines.append(f"  {verdict(estimate, boot, ex_est)}")
    lines.append("")
    return lines


def mark_membership(
    anchors: pd.DataFrame,
    intervals: dict[str, list[tuple[pd.Timestamp, pd.Timestamp | None]]],
) -> pd.Series:
    if anchors.empty:
        return pd.Series(dtype=bool)
    flags = [
        member_on(intervals, str(ticker), pd.Timestamp(day))
        for ticker, day in zip(anchors["ticker"], anchors["disclosure_date"])
    ]
    return pd.Series(flags, index=anchors.index)


def build_report(
    raw: pd.DataFrame,
    spy_close: pd.Series,
    intervals: dict[str, list[tuple[pd.Timestamp, pd.Timestamp | None]]],
) -> str:
    lines: list[str] = []
    lines.append("CONGRESS AGREE VS DISAGREE")
    lines.append("Dry pass on the Dec 15 export. November 2026 disclosures are mostly missing.")
    lines.append(
        "Event date = disclosure_date. Entry = next common session close after disclosure; "
        f"exit = {HORIZON} common sessions later. Y = stock total return - SPY, in pp."
    )
    lines.append(
        "Common endpoints: a missing stock or SPY bar drops the event. "
        f"Lookback {LOOKBACK_DAYS} calendar days, other members only, same day excluded. "
        f"Cooldown {COOLDOWN_DAYS} calendar days. Late filing = lag > {LATE_FILING_DAYS} days."
    )
    lines.append(
        f"Bootstrap: non-overlapping {BLOCK_SESSIONS}-session blocks of the SPY calendar "
        "spanned by entry dates; arms redrawn jointly; interval suppressed under "
        f"{MIN_BLOCKS} blocks."
    )
    lines.append("")

    slices: list[tuple[str, pd.DataFrame]] = []
    for drop_late, late_label in ((False, "including late filings"), (True, "excluding late filings")):
        events, stats = prepare_events(raw, drop_late=drop_late)
        anchors, class_stats = classify_events(events)
        lines.append(f"Filter counts ({late_label}):")
        for key in (
            "raw",
            "house_senate",
            "after_quality",
            "late_rows",
            "rows_into_collapse",
            "mixed_keys",
            "collapsed",
            "after_cooldown",
        ):
            lines.append(f"  {key:<22} {stats.get(key, 0):7d}")
        lines.append(
            f"  {'ticker_days':<22} {class_stats.get('ticker_days', 0):7d}"
        )
        lines.append(
            f"  {'multi_member_days':<22} {class_stats.get('multi_member_ticker_days', 0):7d}"
        )
        if len(anchors):
            lines.append(
                "  disclosure range        "
                f"{anchors['disclosure_date'].min().date()} .. {anchors['disclosure_date'].max().date()}"
            )
        lines.append("")
        if not anchors.empty:
            anchors = anchors.copy()
            anchors["in_sp500"] = mark_membership(anchors, intervals).to_numpy()
        slices.append((late_label, anchors))

    spy_index = spy_close.index.sort_values()
    for late_label, anchors in slices:
        for universe, mask in (
            ("S&P 500 on the disclosure date", anchors["in_sp500"] if len(anchors) else None),
            ("all tickers", pd.Series(True, index=anchors.index) if len(anchors) else None),
        ):
            chosen = anchors.loc[mask] if mask is not None else anchors.iloc[0:0]
            priced, drops = attach_prices(chosen, spy_close)
            lines.extend(
                render_slice(
                    f"{universe} — {late_label}",
                    chosen,
                    priced,
                    drops,
                    spy_index,
                )
            )
    lines.append(
        "Headline sample: 'S&P 500 on the disclosure date — excluding late filings'. "
        "Its verdict line is the result. The other three slices are sensitivities."
    )
    lines.append("")
    return "\n".join(lines) + "\n"


def main() -> None:
    raw = pd.read_csv(TRADES_CSV, low_memory=False)
    spy = load_close("SPY")
    if spy is None:
        raise FileNotFoundError("SPY price file is missing")
    intervals = load_membership(SP500_CSV)
    report = build_report(raw, spy, intervals)
    os.makedirs(RESULTS_DIR, exist_ok=True)
    with open(OUTPUT_TXT, "w", encoding="utf-8") as handle:
        handle.write(report)
    print(report, end="")


if __name__ == "__main__":
    main()
