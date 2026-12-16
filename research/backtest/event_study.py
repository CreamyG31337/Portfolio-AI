"""Shared event-study engine for offline disclosure research.

Uses daily dividend-adjusted prices via ``signal_cache.load`` (``data/<TICKER>_D1.csv``)
and moving-block calendar-time bootstrap for inference under overlapping holding windows.
"""

from __future__ import annotations

from typing import Any

import numpy as np
import pandas as pd

from signal_cache import load

_CLOSE_CACHE: dict[str, pd.Series | None] = {}
_RET_CACHE: dict[str, pd.Series | None] = {}


def normalize_ticker(ticker: str) -> str:
    """Normalize a ticker symbol to match price filenames: upper-case, '.' -> '-'."""
    return str(ticker).strip().upper().replace(".", "-")


def load_close(ticker: str) -> pd.Series | None:
    """Load and cache sorted daily Close series for a ticker, or None if unavailable."""
    sym = normalize_ticker(ticker)
    if not sym:
        return None
    if sym not in _CLOSE_CACHE:
        try:
            df = load(sym)
        except FileNotFoundError:
            _CLOSE_CACHE[sym] = None
            _RET_CACHE[sym] = None
            return None
        if df is None or df.empty or "Close" not in df.columns:
            _CLOSE_CACHE[sym] = None
            _RET_CACHE[sym] = None
            return None
        close = pd.to_numeric(df["Close"], errors="coerce").dropna()
        close = close[close > 0]
        close = close[~close.index.duplicated(keep="last")].sort_index()
        if close.empty:
            _CLOSE_CACHE[sym] = None
            _RET_CACHE[sym] = None
            return None
        _CLOSE_CACHE[sym] = close
        _RET_CACHE[sym] = close.pct_change().dropna()
    return _CLOSE_CACHE[sym]


def load_returns(ticker: str) -> pd.Series | None:
    """Load and cache daily simple returns for a ticker, or None if unavailable."""
    sym = normalize_ticker(ticker)
    if sym not in _RET_CACHE:
        load_close(sym)
    return _RET_CACHE.get(sym)


def load_spy_returns() -> pd.Series:
    """Load daily simple returns for SPY (the market benchmark)."""
    ret = load_returns("SPY")
    if ret is None or ret.empty:
        raise FileNotFoundError("SPY_D1.csv is missing or empty")
    return ret


def event_residuals_with_reason(
    ticker: str,
    est_end: pd.Timestamp,
    entry: pd.Timestamp,
    horizon: int,
    spy_ret: pd.Series,
) -> tuple[dict[str, Any] | None, str | None]:
    """Compute market-model event residuals, returning ``(result, drop_reason)``.

    Drop reasons when ``result`` is None:
    - ``"no_price_file"``: ticker price file missing or empty
    - ``"short_estimation"``: fewer than 126 paired estimation sessions (or zero market variance)
    - ``"not_mature"``: entry date past available prices or fewer than ``horizon`` sessions after entry
    """
    close = load_close(ticker)
    if close is None:
        return None, "no_price_file"

    stock_ret = load_returns(ticker)
    if stock_ret is None or stock_ret.empty:
        return None, "short_estimation"

    est_end_ts = pd.Timestamp(est_end)
    # 252 trading sessions ending the session strictly BEFORE est_end
    est_stock = stock_ret[stock_ret.index < est_end_ts].iloc[-252:]
    if len(est_stock) < 126:
        return None, "short_estimation"

    common_est = est_stock.index.intersection(spy_ret.index)
    if len(common_est) < 126:
        return None, "short_estimation"

    r_est = est_stock.loc[common_est].to_numpy(dtype=float)
    m_est = spy_ret.loc[common_est].to_numpy(dtype=float)
    m_mean = float(np.mean(m_est))
    r_mean = float(np.mean(r_est))
    m_centered = m_est - m_mean
    var_m = float(np.dot(m_centered, m_centered))
    if var_m <= 0.0:
        return None, "short_estimation"
    beta = float(np.dot(m_centered, r_est - r_mean) / var_m)

    entry_ts = pd.Timestamp(entry)
    idx = close.index
    pos = int(idx.searchsorted(entry_ts, side="left"))
    if pos >= len(idx) or pos + horizon >= len(idx):
        return None, "not_mature"

    entry_date = idx[pos]
    exit_date = idx[pos + horizon]
    hold_dates = idx[pos + 1 : pos + horizon + 1]

    c_vals = close.iloc[pos : pos + horizon + 1].to_numpy(dtype=float)
    raw = float(c_vals[-1] / c_vals[0] - 1.0)
    r_hold = c_vals[1:] / c_vals[:-1] - 1.0

    m_hold = spy_ret.reindex(hold_dates).fillna(0.0).to_numpy(dtype=float)
    spy_comp = float(np.prod(1.0 + m_hold) - 1.0)
    excess_spy = raw - spy_comp

    # Market-model prediction with alpha = 0
    daily_vals = r_hold - beta * m_hold
    daily = pd.Series(daily_vals, index=hold_dates, dtype=float)
    resid = float(np.sum(daily_vals))

    return {
        "entry_date": entry_date,
        "exit_date": exit_date,
        "raw": raw,
        "spy": spy_comp,
        "excess_spy": excess_spy,
        "resid": resid,
        "beta": beta,
        "daily": daily,
    }, None


def event_residuals(
    ticker: str,
    est_end: pd.Timestamp,
    entry: pd.Timestamp,
    horizon: int,
    spy_ret: pd.Series,
) -> dict[str, Any] | None:
    """Compute pre-event market-model beta and holding-period residuals for one event."""
    res, _ = event_residuals_with_reason(ticker, est_end, entry, horizon, spy_ret)
    return res


def _aggregate_daily(events: list[dict[str, Any]]) -> pd.Series:
    """Aggregate per-event daily residual contributions divided by N."""
    if not events:
        return pd.Series(dtype=float)
    n = float(len(events))
    totals: dict[pd.Timestamp, float] = {}
    for ev in events:
        daily = ev.get("daily")
        if daily is None or len(daily) == 0:
            continue
        for dt, val in daily.items():
            ts = pd.Timestamp(dt)
            totals[ts] = totals.get(ts, 0.0) + float(val)
    if not totals:
        return pd.Series(dtype=float)
    s = pd.Series(totals, dtype=float).sort_index()
    return s / n


def _mbb_stats(arr: np.ndarray, n_boot: int, block: int, seed: int) -> tuple[float, float, float, float]:
    """Moving-block bootstrap on a 1D daily-contribution array; returns (mean, lo, hi, se)."""
    t_len = len(arr)
    if t_len == 0:
        return float("nan"), float("nan"), float("nan"), float("nan")
    mean_val = float(np.sum(arr))
    eff_block = max(1, min(int(block), t_len))
    n_blocks = int(np.ceil(t_len / eff_block))
    max_start = t_len - eff_block + 1

    rng = np.random.default_rng(seed)
    starts = rng.integers(0, max_start, size=(n_boot, n_blocks))
    offsets = np.arange(eff_block, dtype=np.int64)
    idx = (starts[:, :, None] + offsets[None, None, :]).reshape(n_boot, -1)[:, :t_len]
    draws = arr[idx].sum(axis=1)

    lo = float(np.percentile(draws, 2.5))
    hi = float(np.percentile(draws, 97.5))
    se = float(np.std(draws, ddof=1)) if n_boot > 1 else 0.0
    return mean_val, lo, hi, se


def calendar_bootstrap(
    events: list[dict[str, Any]],
    n_boot: int = 2000,
    block: int = 40,
    seed: int = 7,
) -> dict[str, Any]:
    """Moving-block calendar-time bootstrap for mean event residual."""
    n = len(events)
    if n == 0:
        return {
            "n": 0,
            "mean": float("nan"),
            "lo": float("nan"),
            "hi": float("nan"),
            "se": float("nan"),
        }
    agg = _aggregate_daily(events)
    if agg.empty:
        return {
            "n": n,
            "mean": float("nan"),
            "lo": float("nan"),
            "hi": float("nan"),
            "se": float("nan"),
        }
    full_idx = pd.bdate_range(agg.index.min(), agg.index.max())
    arr = agg.reindex(full_idx, fill_value=0.0).to_numpy(dtype=float)
    mean_val, lo, hi, se = _mbb_stats(arr, n_boot=n_boot, block=block, seed=seed)
    return {"n": n, "mean": mean_val, "lo": lo, "hi": hi, "se": se}


def contrast_bootstrap(
    events_a: list[dict[str, Any]],
    events_b: list[dict[str, Any]],
    n_boot: int = 2000,
    block: int = 40,
    seed: int = 7,
) -> dict[str, Any]:
    """Paired moving-block calendar-time bootstrap for mean(events_a) - mean(events_b)."""
    n_a, n_b = len(events_a), len(events_b)
    if n_a == 0 or n_b == 0:
        return {
            "n": n_a + n_b,
            "n_a": n_a,
            "n_b": n_b,
            "mean_a": float("nan"),
            "mean_b": float("nan"),
            "mean": float("nan"),
            "lo": float("nan"),
            "hi": float("nan"),
            "se": float("nan"),
        }
    agg_a = _aggregate_daily(events_a)
    agg_b = _aggregate_daily(events_b)
    if agg_a.empty or agg_b.empty:
        return {
            "n": n_a + n_b,
            "n_a": n_a,
            "n_b": n_b,
            "mean_a": float("nan"),
            "mean_b": float("nan"),
            "mean": float("nan"),
            "lo": float("nan"),
            "hi": float("nan"),
            "se": float("nan"),
        }
    min_dt = min(agg_a.index.min(), agg_b.index.min())
    max_dt = max(agg_a.index.max(), agg_b.index.max())
    full_idx = pd.bdate_range(min_dt, max_dt)
    arr_a = agg_a.reindex(full_idx, fill_value=0.0).to_numpy(dtype=float)
    arr_b = agg_b.reindex(full_idx, fill_value=0.0).to_numpy(dtype=float)
    diff_arr = arr_a - arr_b
    mean_val, lo, hi, se = _mbb_stats(diff_arr, n_boot=n_boot, block=block, seed=seed)
    return {
        "n": n_a + n_b,
        "n_a": n_a,
        "n_b": n_b,
        "mean_a": float(np.sum(arr_a)),
        "mean_b": float(np.sum(arr_b)),
        "mean": mean_val,
        "lo": lo,
        "hi": hi,
        "se": se,
    }
