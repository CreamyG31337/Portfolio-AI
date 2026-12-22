"""Shared portfolio KPI math for dashboard API and outbound digest (single source of truth)."""

from __future__ import annotations

import logging
from typing import Any, Dict

import pandas as pd

logger = logging.getLogger(__name__)


def compute_core_summary_metrics(
    positions_df: pd.DataFrame,
    cash_balances: Dict[str, float],
    rate_map: Dict[str, float],
    display_currency: str,
) -> Dict[str, Any]:
    """Compute totals, day change, unrealized P&L, and optional 5-day position P&L (FX to display_currency).

    Mirrors the numeric core of ``get_dashboard_summary`` in dashboard_routes (period change excluded).
    """
    target = str(display_currency or "CAD").upper()

    def get_rate(curr: str) -> float:
        c = str(curr or "CAD").upper()
        if c == target:
            return 1.0
        return float(rate_map.get(c, 1.0))

    portfolio_value_no_cash = 0.0
    total_pnl = 0.0
    day_pnl = 0.0
    five_day_pnl = 0.0

    if not positions_df.empty:
        rates = positions_df["currency"].fillna("CAD").astype(str).str.upper().map(get_rate)
        portfolio_value_no_cash = float((positions_df["market_value"].fillna(0) * rates).sum())
        total_pnl = float((positions_df["unrealized_pnl"].fillna(0) * rates).sum())
        if "daily_pnl" in positions_df.columns:
            day_pnl = float((positions_df["daily_pnl"].fillna(0) * rates).sum())
        if "five_day_pnl" in positions_df.columns:
            five_day_pnl = float((positions_df["five_day_pnl"].fillna(0) * rates).sum())

    total_cash = 0.0
    for curr, amount in (cash_balances or {}).items():
        if amount and amount > 0:
            total_cash += float(amount) * get_rate(str(curr))

    total_value = portfolio_value_no_cash + total_cash

    day_pnl_pct = 0.0
    if (total_value - day_pnl) > 0:
        day_pnl_pct = (day_pnl / (total_value - day_pnl)) * 100

    unrealized_pnl_pct = 0.0
    cost_basis = portfolio_value_no_cash - total_pnl
    if cost_basis > 0:
        unrealized_pnl_pct = (total_pnl / cost_basis) * 100

    five_day_pnl_pct = 0.0
    denom = total_value - five_day_pnl
    if denom > 0:
        five_day_pnl_pct = (five_day_pnl / denom) * 100

    return {
        "total_value": total_value,
        "cash_balance": total_cash,
        "day_change": day_pnl,
        "day_change_pct": day_pnl_pct,
        "unrealized_pnl": total_pnl,
        "unrealized_pnl_pct": unrealized_pnl_pct,
        "five_day_change": five_day_pnl,
        "five_day_change_pct": five_day_pnl_pct,
        "display_currency": target,
        "holdings_count": len(positions_df) if not positions_df.empty else 0,
    }


def fallback_fx_rates(currencies: list[str], target_currency: str) -> Dict[str, float]:
    """Approximate rates for when the database has none (never 1.0 for USD/CAD)."""
    target = target_currency.upper()
    static = {("USD", "CAD"): 1.35, ("CAD", "USD"): 1.0 / 1.35}
    unique = {str(c).upper() for c in currencies if c} - {target}
    return {curr: static.get((curr, target), 1.0) for curr in unique}


def query_latest_fx_rates(
    client: Any,
    currencies: list[str],
    target_currency: str,
) -> Dict[str, float]:
    """Latest stored FX rates into ``target_currency`` (direct, else inverse, else fallback).

    Raises when nothing can be read, so callers that cache do not store a fallback.
    """
    target = target_currency.upper()
    result = fallback_fx_rates(currencies, target)
    if not result:
        return {}
    if not client:
        raise RuntimeError("No Supabase client available for exchange rates")

    from datetime import datetime, timedelta, timezone

    thirty_days_ago = (datetime.now(timezone.utc) - timedelta(days=30)).strftime("%Y-%m-%d")
    relevant_currencies = [*result, target]
    response = (
        client.supabase.table("exchange_rates")
        .select("from_currency,to_currency,timestamp,rate")
        .gte("timestamp", thirty_days_ago)
        .in_("from_currency", relevant_currencies)
        .in_("to_currency", relevant_currencies)
        .execute()
    )
    if not response.data:
        raise RuntimeError(f"No exchange rates to {target} stored in the last 30 days")

    latest_rates: Dict[tuple[str, str], tuple[Any, float]] = {}
    for row in response.data:
        key = (row["from_currency"].upper(), row["to_currency"].upper())
        ts = row["timestamp"]
        if key not in latest_rates or ts > latest_rates[key][0]:
            latest_rates[key] = (ts, float(row["rate"]))

    for curr in result:
        direct = latest_rates.get((curr, target))
        inverse = latest_rates.get((target, curr))
        if direct:
            result[curr] = direct[1]
        elif inverse and inverse[1] != 0:
            result[curr] = 1.0 / inverse[1]
    return result


def fetch_latest_rates_bulk_with_client(
    client: Any,
    currencies: list[str],
    target_currency: str,
) -> Dict[str, float]:
    """Latest FX rates using any Supabase client wrapper; approximate rates on failure."""
    try:
        return query_latest_fx_rates(client, currencies, target_currency)
    except Exception as e:
        logger.warning("Using fallback exchange rates to %s: %s", target_currency, e)
        return fallback_fx_rates(currencies, target_currency)
