#!/usr/bin/env python3
"""Currency display helpers shared by Flask and Streamlit (no Streamlit dependency)."""

from __future__ import annotations

import logging
from datetime import datetime
from typing import Dict, List, Optional

from dashboard_data_clients import get_user_scoped_supabase_client
from flask_cache_utils import cache_data

logger = logging.getLogger(__name__)


def get_user_display_currency() -> str:
    """User's preferred display currency code (default CAD)."""
    try:
        from user_preferences import get_user_currency

        currency = get_user_currency()
        return currency if currency else "CAD"
    except ImportError:
        return "CAD"


def get_exchange_rate_for_display(
    from_currency: str,
    to_currency: str,
    date: Optional[datetime] = None,
) -> Optional[float]:
    """Exchange rate between two currencies (direct or inverse)."""
    if from_currency == to_currency:
        return 1.0

    client = get_user_scoped_supabase_client()
    if not client:
        return None

    try:
        if date is None:
            rate = client.get_latest_exchange_rate(from_currency, to_currency)
        else:
            rate = client.get_exchange_rate(date, from_currency, to_currency)

        if rate is not None:
            return float(rate)

        if date is None:
            inverse_rate = client.get_latest_exchange_rate(to_currency, from_currency)
        else:
            inverse_rate = client.get_exchange_rate(date, to_currency, from_currency)

        if inverse_rate is not None and inverse_rate != 0:
            return 1.0 / float(inverse_rate)

        return None
    except Exception as e:
        logger.warning("Error getting exchange rate %s→%s: %s", from_currency, to_currency, e)
        return None


def convert_to_display_currency(
    value: float,
    from_currency: str,
    date: Optional[datetime] = None,
    display_currency: Optional[str] = None,
) -> float:
    """Convert a value into the user's display currency."""
    if display_currency is None:
        display_currency = get_user_display_currency()

    if from_currency.upper() == display_currency.upper():
        return value

    rate = get_exchange_rate_for_display(from_currency, display_currency, date)

    if rate is None:
        if from_currency.upper() == "USD" and display_currency.upper() == "CAD":
            rate = 1.35
        elif from_currency.upper() == "CAD" and display_currency.upper() == "USD":
            rate = 1.0 / 1.35
        else:
            logger.warning(
                "No exchange rate for %s→%s, returning original value",
                from_currency,
                display_currency,
            )
            return value

    return value * float(rate)


@cache_data(ttl=3600)
def _fetch_latest_rates_bulk_cached(currencies: List[str], target_currency: str) -> Dict[str, float]:
    """Cached lookup. Raises on failure so a fallback rate is never cached for an hour."""
    from portfolio_summary_math import query_latest_fx_rates

    return query_latest_fx_rates(get_user_scoped_supabase_client(), currencies, target_currency)


def fetch_latest_rates_bulk(currencies: List[str], target_currency: str) -> Dict[str, float]:
    """Latest FX rates for many currencies into one target currency."""
    unique = sorted({str(c).upper() for c in currencies if c} - {target_currency.upper()})
    if not unique:
        return {}
    try:
        return _fetch_latest_rates_bulk_cached(unique, target_currency.upper())
    except Exception as e:
        from portfolio_summary_math import fallback_fx_rates

        logger.error("Error in fetch_latest_rates_bulk, using fallback rates: %s", e)
        return fallback_fx_rates(unique, target_currency)
